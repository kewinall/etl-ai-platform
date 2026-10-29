"""Durable original-byte staging before a source contract exists.

This module does not create a contract, validation receipt, or ETL work.
"""
import hashlib
import os
from pathlib import Path
from uuid import uuid4

from pydantic import Field, model_validator

from app import service, uploads
from app.access import authorize
from app.contracts import DomainError
from app.events import emit
from app.source_contracts import StrictInput


class IntakeInput(StrictInput):
    filename: str = Field(min_length=1,max_length=200)
    format: str = Field(pattern='^(CSV|XLSX)$')
    sheet_name: str | None = Field(default=None,min_length=1,max_length=31)
    header_row: int = Field(default=1,ge=1,le=1048576)
    size_bytes: int = Field(ge=1,le=500_000_000)
    digest: str = Field(pattern=r'^[0-9a-f]{64}$')

    @model_validator(mode='after')
    def valid(self):
        if any(ord(char)<32 or char in '/\\' for char in self.filename):
            raise ValueError('filename must be a display name')
        if not self.filename.lower().endswith('.'+self.format.lower()):
            raise ValueError('filename extension must match format')
        if self.format=='CSV' and (self.sheet_name is not None or self.header_row!=1):
            raise ValueError('CSV uses first row without sheet name')
        if self.format=='XLSX' and self.size_bytes>100_000_000:
            raise ValueError('XLSX exceeds 100000000 bytes')
        return self


def path(row,object_id):
    root=Path(os.environ.get('ETL_AI_ARTIFACT_ROOT','/var/lib/etl-ai/artifacts'))/'intakes'
    return root/str(row['project_id'])/str(row['job_id'])/str(row['id'])/str(object_id)


def get(conn,project_id,intake_id,lock=False):
    row=conn.execute('''SELECT *, created_at>clock_timestamp()-interval '30 minutes'
        AND last_activity_at>clock_timestamp()-interval '120 seconds' within_window
        FROM source_intakes WHERE project_id=%s AND id=%s'''+(' FOR UPDATE' if lock else ''),
        (project_id,intake_id)).fetchone()
    if not row:
        raise DomainError(404,'INTAKE_NOT_FOUND','找不到此專案的來源檔案。')
    return row


def mutable(conn,actor,project_id,intake_id):
    row=get(conn,project_id,intake_id,True)
    roles=authorize(conn,actor,project_id,roles=uploads.ROLES)
    if row['created_by']!=actor.id and 'project_admin' not in roles:
        raise DomainError(403,'INTAKE_OWNER_REQUIRED','僅原提供者或專案管理員可修改此檔案。')
    if row['status']!='UPLOADING':
        raise DomainError(409,'INTAKE_NOT_OPEN','此來源檔案不再接受資料。',intake_status=row['status'])
    if not row['within_window']:
        raise DomainError(409,'INTAKE_EXPIRED','來源檔案上傳已逾時，請重新開始。')
    return row


def begin(conn,actor,project_id,job_id,data):
    service.job(conn,project_id,job_id,lock=True)
    conn.execute('SELECT pg_advisory_xact_lock(59008001)')
    conn.execute("UPDATE source_uploads SET status='EXPIRED' WHERE status='UPLOADING' AND (created_at<=clock_timestamp()-interval '30 minutes' OR last_activity_at<=clock_timestamp()-interval '120 seconds')")
    conn.execute("UPDATE source_intakes SET status='EXPIRED' WHERE status='UPLOADING' AND (created_at<=clock_timestamp()-interval '30 minutes' OR last_activity_at<=clock_timestamp()-interval '120 seconds')")
    if (conn.execute("SELECT 1 FROM source_uploads WHERE status='UPLOADING'").fetchone() or
        conn.execute("SELECT 1 FROM source_intakes WHERE status='UPLOADING'").fetchone()):
        raise DomainError(429,'UPLOAD_BUSY','目前已有檔案上傳中，請稍後重試。')
    row=conn.execute('''INSERT INTO source_intakes(id,project_id,job_id,filename,format,sheet_name,
        header_row,expected_bytes,expected_digest,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,job_id,data['filename'],data['format'],data.get('sheet_name'),
         data.get('header_row',1),data['size_bytes'],data['digest'],actor.id)).fetchone()
    emit(conn,actor.id,project_id,'source_intake_started',row['id'],
         {'job_id':str(job_id),'format':row['format'],'bytes':row['expected_bytes']})
    return row,201


def append(conn,actor,project_id,intake_id,offset,raw):
    if not 1<=len(raw)<=uploads.CHUNK_BYTES:
        raise DomainError(413,'CHUNK_SIZE_INVALID','分塊大小必須介於 1 與 524288 bytes。')
    row=mutable(conn,actor,project_id,intake_id)
    fingerprint=hashlib.sha256(raw).hexdigest()
    old=conn.execute('SELECT * FROM intake_chunks WHERE intake_id=%s AND byte_offset=%s',
                     (intake_id,offset)).fetchone()
    if old:
        if old['digest']!=fingerprint or old['size_bytes']!=len(raw):
            raise DomainError(409,'CHUNK_MISMATCH','相同位置的分塊內容不同。')
        return {'received_bytes':row['received_bytes'],'accepted_offset':offset},200
    if offset!=row['received_bytes'] or offset+len(raw)>row['expected_bytes']:
        raise DomainError(409,'UPLOAD_OFFSET_CONFLICT','請從伺服器已接收的位置繼續。',
                          received_bytes=row['received_bytes'])
    object_id=uuid4()
    uploads.durable_write(path(row,object_id),[raw])
    conn.execute('INSERT INTO intake_chunks(id,project_id,intake_id,byte_offset,size_bytes,digest) VALUES (%s,%s,%s,%s,%s,%s)',
                 (object_id,project_id,intake_id,offset,len(raw),fingerprint))
    conn.execute('UPDATE source_intakes SET received_bytes=received_bytes+%s,last_activity_at=clock_timestamp() WHERE id=%s',
                 (len(raw),intake_id))
    return {'received_bytes':offset+len(raw),'accepted_offset':offset},200


def finalize(conn,actor,project_id,intake_id):
    initial=get(conn,project_id,intake_id)
    service.job(conn,project_id,initial['job_id'],lock=True)
    row=mutable(conn,actor,project_id,intake_id)
    if row['received_bytes']!=row['expected_bytes']:
        raise DomainError(409,'UPLOAD_INCOMPLETE','檔案尚未完整接收。',received_bytes=row['received_bytes'])
    chunks=conn.execute('SELECT * FROM intake_chunks WHERE intake_id=%s ORDER BY byte_offset',
                        (intake_id,)).fetchall()
    hasher=hashlib.sha256(); size=0
    def original():
        nonlocal size
        for chunk in chunks:
            if chunk['byte_offset']!=size:
                raise DomainError(409,'UPLOAD_INTEGRITY','分塊位置不連續。')
            raw=path(row,chunk['id']).read_bytes()
            if len(raw)!=chunk['size_bytes'] or hashlib.sha256(raw).hexdigest()!=chunk['digest']:
                raise DomainError(409,'UPLOAD_INTEGRITY','分塊完整性檢查失敗。')
            size+=len(raw); hasher.update(raw)
            yield raw
        if size!=row['expected_bytes'] or hasher.hexdigest()!=row['expected_digest']:
            raise DomainError(409,'UPLOAD_DIGEST_MISMATCH','完整檔案摘要與宣告不符。')
    original_id=uuid4()
    try:
        uploads.durable_write(path(row,original_id),original())
    except OSError:
        raise DomainError(409,'UPLOAD_UNAVAILABLE','上傳檔案無法保存，請保留現場核對。') from None
    updated=conn.execute("UPDATE source_intakes SET status='QUEUED',original_id=%s,last_activity_at=clock_timestamp() WHERE id=%s RETURNING *",
                         (original_id,intake_id)).fetchone()
    emit(conn,actor.id,project_id,'source_intake_sealed',intake_id,
         {'digest':row['expected_digest'],'bytes':size,'status':'QUEUED'})
    return updated,200


def cancel(conn,actor,project_id,intake_id):
    row=mutable(conn,actor,project_id,intake_id)
    conn.execute("UPDATE source_intakes SET status='CANCELLED' WHERE id=%s",(intake_id,))
    emit(conn,actor.id,project_id,'source_intake_cancelled',row['id'],{})
    return {'status':'CANCELLED'},200


def storage_manifest(conn):
    blobs=[]
    for intake in conn.execute('SELECT * FROM source_intakes ORDER BY project_id,id').fetchall():
        objects=conn.execute('SELECT id,digest,size_bytes FROM intake_chunks WHERE intake_id=%s ORDER BY byte_offset',
                             (intake['id'],)).fetchall()
        if intake['original_id']:
            objects.append({'id':intake['original_id'],'digest':intake['expected_digest'],
                            'size_bytes':intake['expected_bytes']})
        for obj in objects:
            hasher=hashlib.sha256(); size=0
            with path(intake,obj['id']).open('rb') as file:
                while chunk:=file.read(65536):
                    size+=len(chunk); hasher.update(chunk)
            if size!=obj['size_bytes'] or hasher.hexdigest()!=obj['digest']:
                raise RuntimeError('intake blob integrity mismatch')
            blobs.append({'intake_id':str(intake['id']),'object_id':str(obj['id']),
                          'sha256':obj['digest'],'bytes':size})
    return blobs
