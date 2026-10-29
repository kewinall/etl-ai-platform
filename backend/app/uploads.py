"""Resumable original-byte ingress. No parser or ETL execution in request handlers."""
import hashlib
import os
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from app import service, source_contracts
from app.access import authorize
from app.contracts import DomainError
from app.events import emit
from app.source_contracts import StrictInput

ROLES={'source_owner','editor','project_admin'}
CHUNK_BYTES=524288


class UploadInput(StrictInput):
    contract_revision_id: str = Field(pattern=r'^[0-9a-fA-F-]{36}$')
    business_date: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    batch_code: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')
    filename: str = Field(min_length=1,max_length=200)
    filename_confirmed: bool = False
    size_bytes: int = Field(ge=1,le=500_000_000)
    digest: str = Field(pattern=r'^[0-9a-f]{64}$')

    @model_validator(mode='after')
    def valid(self):
        date.fromisoformat(self.business_date)
        self.contract_revision_id=str(UUID(self.contract_revision_id))
        if any(ord(c)<32 or c in '/\\' for c in self.filename):
            raise ValueError('filename must be a display name')
        return self


def path(row,object_id):
    if row.get('intake_id') is not None:
        root=Path(os.environ.get('ETL_AI_ARTIFACT_ROOT','/var/lib/etl-ai/artifacts'))/'intakes'
        return root/str(row['project_id'])/str(row['job_id'])/str(row['intake_id'])/str(object_id)
    root=Path(os.environ.get('ETL_AI_ARTIFACT_ROOT','/var/lib/etl-ai/artifacts'))/'sources'
    return root/str(row['project_id'])/str(row['job_id'])/str(row['source_id'])/str(row['id'])/str(object_id)


def durable_write(target,chunks):
    target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('xb') as file:
        for chunk in chunks:
            file.write(chunk)
        file.flush(); os.fsync(file.fileno())
    os.chmod(target,0o400)
    # Persist all new directory entries down to the artifact volume root.
    root=Path(os.environ.get('ETL_AI_ARTIFACT_ROOT','/var/lib/etl-ai/artifacts'))
    directory=target.parent
    while True:
        fd=os.open(directory,os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        if directory==root:
            break
        directory=directory.parent


def get(conn,project_id,upload_id,lock=False):
    row=conn.execute('''SELECT *, created_at>clock_timestamp()-interval '30 minutes'
        AND last_activity_at>clock_timestamp()-interval '120 seconds' within_window
        FROM source_uploads WHERE project_id=%s AND id=%s'''+(' FOR UPDATE' if lock else ''),
        (project_id,upload_id)).fetchone()
    if not row:
        raise DomainError(404,'UPLOAD_NOT_FOUND','找不到此專案上傳。')
    return row


def mutable(conn,actor,project_id,upload_id):
    row=get(conn,project_id,upload_id,True)
    roles=authorize(conn,actor,project_id,roles=ROLES)
    if row['created_by']!=actor.id and 'project_admin' not in roles:
        raise DomainError(403,'UPLOAD_OWNER_REQUIRED','僅原提供者或專案管理員可修改此上傳。')
    if row['status']!='UPLOADING':
        raise DomainError(409,'UPLOAD_NOT_OPEN','此上傳不再接受資料。',upload_status=row['status'])
    if not row['within_window']:
        raise DomainError(409,'UPLOAD_EXPIRED','上傳已超過閒置或總時間限制，請重新開始。')
    return row


def begin(conn,actor,project_id,source_id,data):
    source=source_contracts.get_source(conn,project_id,source_id)
    service.job(conn,project_id,source['job_id'],lock=True)
    source=source_contracts.get_source(conn,project_id,source_id)
    if str(source['head_revision_id'])!=data['contract_revision_id']:
        raise DomainError(409,'SOURCE_CONTRACT_CHANGED','來源契約已更新，請重新確認。')
    contract=conn.execute('SELECT contract FROM source_revisions WHERE id=%s',(source['head_revision_id'],)).fetchone()['contract']
    if data['size_bytes']>(500_000_000 if contract['format']=='CSV' else 100_000_000):
        raise DomainError(413,'SOURCE_TOO_LARGE','檔案超過來源格式容量限制。')
    expected=f'{source_id}_{data["business_date"].replace("-","")}_{data["batch_code"]}.{contract["format"].lower()}'
    if data['filename']!=expected and not data['filename_confirmed']:
        raise DomainError(409,'FILENAME_CONFIRMATION_REQUIRED','檔名與指定來源／日期／批次不同，請確認選擇。',suggested_filename=expected)
    conn.execute('SELECT pg_advisory_xact_lock(59008001)')
    conn.execute("UPDATE source_uploads SET status='EXPIRED' WHERE status='UPLOADING' AND (created_at<=clock_timestamp()-interval '30 minutes' OR last_activity_at<=clock_timestamp()-interval '120 seconds')")
    conn.execute("UPDATE source_intakes SET status='EXPIRED' WHERE status='UPLOADING' AND (created_at<=clock_timestamp()-interval '30 minutes' OR last_activity_at<=clock_timestamp()-interval '120 seconds')")
    if (conn.execute("SELECT 1 FROM source_uploads WHERE status='UPLOADING'").fetchone() or
        conn.execute("SELECT 1 FROM source_intakes WHERE status='UPLOADING'").fetchone()):
        raise DomainError(429,'UPLOAD_BUSY','目前已有檔案上傳中，請稍後重試。')
    row=conn.execute('''INSERT INTO source_uploads(id,project_id,job_id,source_id,contract_revision_id,
        business_date,batch_code,filename,filename_confirmed,expected_bytes,expected_digest,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,source['job_id'],source_id,source['head_revision_id'],data['business_date'],data['batch_code'],
         data['filename'],data['filename_confirmed'],data['size_bytes'],data['digest'],actor.id)).fetchone()
    emit(conn,actor.id,project_id,'source_upload_started',row['id'],{'source_id':str(source_id),'bytes':data['size_bytes']})
    return row,201


def append(conn,actor,project_id,upload_id,offset,raw):
    if not 1<=len(raw)<=CHUNK_BYTES:
        raise DomainError(413,'CHUNK_SIZE_INVALID','分塊大小必須介於 1 與 524288 bytes。')
    row=mutable(conn,actor,project_id,upload_id)
    fingerprint=hashlib.sha256(raw).hexdigest()
    old=conn.execute('SELECT * FROM source_chunks WHERE upload_id=%s AND byte_offset=%s',(upload_id,offset)).fetchone()
    if old:
        if old['digest']!=fingerprint or old['size_bytes']!=len(raw):
            raise DomainError(409,'CHUNK_MISMATCH','相同位置的分塊內容不同。')
        return {'received_bytes':row['received_bytes'],'accepted_offset':offset},200
    if offset!=row['received_bytes'] or offset+len(raw)>row['expected_bytes']:
        raise DomainError(409,'UPLOAD_OFFSET_CONFLICT','請從伺服器已接收的位置繼續。',received_bytes=row['received_bytes'])
    object_id=uuid4()
    durable_write(path(row,object_id),[raw])
    conn.execute('INSERT INTO source_chunks(id,project_id,upload_id,byte_offset,size_bytes,digest) VALUES (%s,%s,%s,%s,%s,%s)',
                 (object_id,project_id,upload_id,offset,len(raw),fingerprint))
    conn.execute('UPDATE source_uploads SET received_bytes=received_bytes+%s,last_activity_at=clock_timestamp() WHERE id=%s',(len(raw),upload_id))
    return {'received_bytes':offset+len(raw),'accepted_offset':offset},200


def finalize(conn,actor,project_id,upload_id):
    initial=get(conn,project_id,upload_id)
    service.job(conn,project_id,initial['job_id'],lock=True)
    row=mutable(conn,actor,project_id,upload_id)
    source=source_contracts.get_source(conn,project_id,row['source_id'])
    if source['head_revision_id']!=row['contract_revision_id']:
        raise DomainError(409,'SOURCE_CONTRACT_CHANGED','來源契約已更新，請使用新版本重新上傳。')
    if row['received_bytes']!=row['expected_bytes']:
        raise DomainError(409,'UPLOAD_INCOMPLETE','檔案尚未完整接收。',received_bytes=row['received_bytes'])
    chunks=conn.execute('SELECT * FROM source_chunks WHERE upload_id=%s ORDER BY byte_offset',(upload_id,)).fetchall()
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
    original_id=uuid4(); target=path(row,original_id)
    try:
        durable_write(target,original())
    except OSError:
        raise DomainError(409,'UPLOAD_UNAVAILABLE','上傳檔案無法讀取或保存，請保留現場核對。') from None
    updated=conn.execute("UPDATE source_uploads SET status='QUEUED',original_id=%s,last_activity_at=clock_timestamp() WHERE id=%s RETURNING *",
                         (original_id,upload_id)).fetchone()
    emit(conn,actor.id,project_id,'source_upload_sealed',upload_id,{'digest':row['expected_digest'],'bytes':size,'status':'QUEUED'})
    return updated,200


def cancel(conn,actor,project_id,upload_id):
    row=get(conn,project_id,upload_id,True)
    roles=authorize(conn,actor,project_id,roles=ROLES)
    if row['created_by']!=actor.id and 'project_admin' not in roles:
        raise DomainError(403,'UPLOAD_OWNER_REQUIRED','僅原提供者或專案管理員可取消。')
    if row['status']!='UPLOADING':
        raise DomainError(409,'UPLOAD_NOT_OPEN','只有未完成的上傳可取消。')
    conn.execute("UPDATE source_uploads SET status='CANCELLED' WHERE id=%s",(upload_id,))
    emit(conn,actor.id,project_id,'source_upload_cancelled',upload_id,{})
    return {'status':'CANCELLED'},200


def storage_manifest(conn):
    source_blobs=[]
    for upload in conn.execute('SELECT * FROM source_uploads ORDER BY project_id,id').fetchall():
        objects=conn.execute('SELECT id,digest,size_bytes FROM source_chunks WHERE upload_id=%s ORDER BY byte_offset',(upload['id'],)).fetchall()
        if upload['original_id']:
            objects.append({'id':upload['original_id'],'digest':upload['expected_digest'],'size_bytes':upload['expected_bytes']})
        for obj in objects:
            hasher=hashlib.sha256(); size=0
            with path(upload,obj['id']).open('rb') as file:
                while chunk:=file.read(65536):
                    size+=len(chunk); hasher.update(chunk)
            if size!=obj['size_bytes'] or hasher.hexdigest()!=obj['digest']:
                raise RuntimeError('source blob integrity mismatch')
            source_blobs.append({'upload_id':str(upload['id']),'object_id':str(obj['id']),
                                 'sha256':obj['digest'],'bytes':size})
    return source_blobs
