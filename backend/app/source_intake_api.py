"""Project-scoped file-first intake; structure and raw bytes have separate access."""
import asyncio
import hashlib
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from app import intake_adoption, service, source_intakes, uploads
from app.access import Actor, authorize, authorize_data, current_actor
from app.contracts import DomainError
from app.db import connect
from app.parser_api import masked_receipt
from app.upload_api import body_slot

router=APIRouter(prefix='/api/projects/{project_id}',tags=['source intakes'])
Identity=Annotated[Actor,Depends(current_actor)]
Key=Annotated[str | None,Header(alias='Idempotency-Key')]


def command(actor,project_id,key,payload,action):
    value,status=service.command(actor,project_id,key,payload,action,roles=uploads.ROLES)
    return JSONResponse(jsonable_encoder(value),status_code=status)


@router.post('/jobs/{job_id}/intakes',status_code=201)
def begin(project_id: UUID,job_id: UUID,data: source_intakes.IntakeInput,actor: Identity,key: Key=None):
    payload=data.model_dump()
    return command(actor,project_id,key,{'operation':'begin_intake','job_id':str(job_id),**payload},
                   lambda c:source_intakes.begin(c,actor,project_id,job_id,payload))


@router.get('/jobs/{job_id}/intakes')
def history(project_id: UUID,job_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        service.job(conn,project_id,job_id)
        return conn.execute('''SELECT * FROM source_intakes WHERE project_id=%s AND job_id=%s
            ORDER BY created_at DESC,id LIMIT 100''',(project_id,job_id)).fetchall()


@router.get('/intakes/{intake_id}')
def status(project_id: UUID,intake_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        row=source_intakes.get(conn,project_id,intake_id)
        if row['status']=='UPLOADING' and not row['within_window']:
            row['status']='EXPIRED'
        return row


@router.put('/intakes/{intake_id}/chunks/{offset}',openapi_extra={
    'requestBody':{'required':True,'content':{'application/octet-stream':{
        'schema':{'type':'string','format':'binary','maxLength':uploads.CHUNK_BYTES}}}}})
async def chunk(project_id: UUID,intake_id: UUID,offset: int,request: Request,actor: Identity,key: Key=None):
    if offset<0:
        raise DomainError(422,'UPLOAD_OFFSET_INVALID','上傳位置不能小於零。')
    def check():
        with connect() as conn:
            authorize(conn,actor,project_id,roles=uploads.ROLES)
            source_intakes.get(conn,project_id,intake_id)
    await run_in_threadpool(check)
    async def receive():
        raw=bytearray()
        async for part in request.stream():
            if len(raw)+len(part)>uploads.CHUNK_BYTES:
                raise DomainError(413,'CHUNK_SIZE_INVALID','分塊超過 524288 bytes。')
            raw.extend(part)
        return bytes(raw)
    async with body_slot:
        try:
            raw=await asyncio.wait_for(receive(),timeout=120)
        except TimeoutError:
            raise DomainError(408,'UPLOAD_READ_TIMEOUT','分塊接收逾時。') from None
        return await run_in_threadpool(command,actor,project_id,key,
            {'operation':'intake_chunk','intake_id':str(intake_id),'offset':offset,
             'bytes':len(raw),'digest':hashlib.sha256(raw).hexdigest()},
            lambda c:source_intakes.append(c,actor,project_id,intake_id,offset,raw))


@router.post('/intakes/{intake_id}/finalize')
def finalize(project_id: UUID,intake_id: UUID,actor: Identity,key: Key=None):
    return command(actor,project_id,key,{'operation':'finalize_intake','intake_id':str(intake_id)},
                   lambda c:source_intakes.finalize(c,actor,project_id,intake_id))


@router.post('/intakes/{intake_id}/cancel')
def cancel(project_id: UUID,intake_id: UUID,actor: Identity,key: Key=None):
    return command(actor,project_id,key,{'operation':'cancel_intake','intake_id':str(intake_id)},
                   lambda c:source_intakes.cancel(c,actor,project_id,intake_id))


@router.get('/intakes/{intake_id}/discovery')
def discovery(project_id: UUID,intake_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        intake=source_intakes.get(conn,project_id,intake_id)
        attempt=conn.execute('''SELECT id,epoch,status,error_code,started_at,heartbeat_at,finished_at
            FROM parser_attempts WHERE project_id=%s AND intake_id=%s ORDER BY epoch DESC LIMIT 1''',
            (project_id,intake_id)).fetchone()
        receipt=conn.execute('SELECT * FROM intake_validations WHERE project_id=%s AND intake_id=%s',
                             (project_id,intake_id)).fetchone()
        return {'status':'UNKNOWN' if attempt and attempt['status']=='UNKNOWN' else intake['status'],
                'attempt':attempt,'receipt':masked_receipt(receipt) if receipt else None,
                'contract_effect':'NONE_UNTIL_HUMAN_SAVE'}


@router.get('/intakes/{intake_id}/adoption-context')
def adoption_context(project_id: UUID,intake_id: UUID,actor: Identity):
    with connect() as conn:
        return intake_adoption.context(conn,actor,project_id,intake_id)


@router.post('/intakes/{intake_id}/adopt',status_code=201)
def adopt(project_id: UUID,intake_id: UUID,data: intake_adoption.AdoptInput,actor: Identity,key: Key=None):
    if not data.acknowledged:
        raise DomainError(422,'INTAKE_ACKNOWLEDGEMENT_REQUIRED','請先核對原檔、欄位契約與資料負責人。')
    payload=data.model_dump()
    value,status=service.command(actor,project_id,key,
        {'operation':'adopt_intake','intake_id':str(intake_id),**payload},
        lambda conn:intake_adoption.adopt(conn,actor,project_id,intake_id,payload),
        roles=uploads.ROLES,data=True)
    return JSONResponse(jsonable_encoder(value),status_code=status)


@router.get('/intakes/{intake_id}/download')
def download(project_id: UUID,intake_id: UUID,actor: Identity):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        intake=source_intakes.get(conn,project_id,intake_id)
        if intake['original_id'] is None:
            raise DomainError(409,'UPLOAD_NOT_SEALED','原始檔尚未完整保存。')
        file=None
        try:
            file=source_intakes.path(intake,intake['original_id']).open('rb')
            hasher=hashlib.sha256(); size=0
            while data:=file.read(65536):
                size+=len(data); hasher.update(data)
            if size!=intake['expected_bytes'] or hasher.hexdigest()!=intake['expected_digest']:
                raise DomainError(409,'UPLOAD_INTEGRITY','原始檔完整性檢查失敗。')
            file.seek(0)
        except (OSError,DomainError) as error:
            if file is not None:
                file.close()
            if isinstance(error,DomainError):
                raise
            raise DomainError(409,'UPLOAD_UNAVAILABLE','原始檔待復原核對。') from None
    def stream():
        try:
            while data:=file.read(65536):
                yield data
        finally:
            file.close()
    return StreamingResponse(stream(),media_type='application/octet-stream',background=BackgroundTask(file.close),
        headers={'Content-Disposition':'attachment; filename="source.bin"','Content-Length':str(size),
                 'ETag':f'"{intake["expected_digest"]}"'})
