import asyncio
import hashlib
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from app import service, uploads
from app.access import Actor, authorize, authorize_data, current_actor
from app.contracts import DomainError
from app.db import connect

router=APIRouter(prefix='/api/projects/{project_id}',tags=['source uploads'])
Identity=Annotated[Actor,Depends(current_actor)]
Key=Annotated[str | None,Header(alias='Idempotency-Key')]
body_slot=asyncio.Semaphore(1)


def command(actor,project_id,key,payload,action):
    value,status=service.command(actor,project_id,key,payload,action,roles=uploads.ROLES)
    return JSONResponse(jsonable_encoder(value),status_code=status)


@router.post('/sources/{source_id}/uploads',status_code=201)
def begin(project_id: UUID,source_id: UUID,data: uploads.UploadInput,actor: Identity,key: Key=None):
    payload=data.model_dump()
    return command(actor,project_id,key,{'operation':'begin_upload','source_id':str(source_id),**payload},
                   lambda c:uploads.begin(c,actor,project_id,source_id,payload))


@router.get('/uploads/{upload_id}')
def status(project_id: UUID,upload_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        row=uploads.get(conn,project_id,upload_id)
        if row['status']=='UPLOADING' and not row['within_window']:
            row['status']='EXPIRED'
        return row


@router.get('/sources/{source_id}/uploads')
def history(project_id: UUID,source_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        uploads.source_contracts.get_source(conn,project_id,source_id)
        return conn.execute('SELECT * FROM source_uploads WHERE project_id=%s AND source_id=%s ORDER BY created_at DESC,id LIMIT 100',
                            (project_id,source_id)).fetchall()


@router.put('/uploads/{upload_id}/chunks/{offset}',openapi_extra={
    'requestBody':{'required':True,'content':{'application/octet-stream':{
        'schema':{'type':'string','format':'binary','maxLength':uploads.CHUNK_BYTES}}}}})
async def chunk(project_id: UUID,upload_id: UUID,offset: int,request: Request,actor: Identity,key: Key=None):
    if offset<0:
        raise DomainError(422,'UPLOAD_OFFSET_INVALID','上傳位置不能小於零。')
    def check():
        with connect() as conn:
            authorize(conn,actor,project_id,roles=uploads.ROLES)
            uploads.get(conn,project_id,upload_id)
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
            {'operation':'upload_chunk','upload_id':str(upload_id),'offset':offset,'bytes':len(raw),'digest':hashlib.sha256(raw).hexdigest()},
            lambda c:uploads.append(c,actor,project_id,upload_id,offset,raw))


@router.post('/uploads/{upload_id}/finalize')
def finalize(project_id: UUID,upload_id: UUID,actor: Identity,key: Key=None):
    return command(actor,project_id,key,{'operation':'finalize_upload','upload_id':str(upload_id)},
                   lambda c:uploads.finalize(c,actor,project_id,upload_id))


@router.post('/uploads/{upload_id}/cancel')
def cancel(project_id: UUID,upload_id: UUID,actor: Identity,key: Key=None):
    return command(actor,project_id,key,{'operation':'cancel_upload','upload_id':str(upload_id)},
                   lambda c:uploads.cancel(c,actor,project_id,upload_id))


@router.get('/uploads/{upload_id}/download')
def download(project_id: UUID,upload_id: UUID,actor: Identity):
    with connect() as conn:
        authorize_data(conn,actor,project_id)
        row=uploads.get(conn,project_id,upload_id)
        if row['original_id'] is None:
            raise DomainError(409,'UPLOAD_NOT_SEALED','原始檔尚未完整保存。')
        file=None
        try:
            file=uploads.path(row,row['original_id']).open('rb')
            hasher=hashlib.sha256(); size=0
            while data:=file.read(65536):
                size+=len(data); hasher.update(data)
            if size!=row['expected_bytes'] or hasher.hexdigest()!=row['expected_digest']:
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
        headers={'Content-Disposition':'attachment; filename="source.bin"','Content-Length':str(size),'ETag':f'"{row["expected_digest"]}"'})
