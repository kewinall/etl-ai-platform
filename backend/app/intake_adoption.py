"""Human adoption of a discovered original into an effective source contract."""
import hashlib
from datetime import date
from uuid import uuid4

from pydantic import Field, StrictBool, model_validator

from app import service, source_contracts, source_intakes, uploads
from app.access import authorize, authorize_data
from app.contracts import DomainError, digest
from app.events import emit
from app.source_contracts import ContractInput, StrictInput


class AdoptInput(StrictInput):
    fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')
    acknowledged: StrictBool
    contract: ContractInput
    business_date: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    batch_code: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')

    @model_validator(mode='after')
    def valid(self):
        date.fromisoformat(self.business_date)
        return self


def snapshot(conn,project_id,intake):
    receipt=conn.execute('''SELECT * FROM intake_validations
        WHERE project_id=%s AND intake_id=%s''',(project_id,intake['id'])).fetchone()
    if intake['status']!='VALID' or not receipt or not receipt['valid']:
        raise DomainError(409,'INTAKE_NOT_VALIDATED','須先完成此原檔的結構分析。')
    parsed=receipt['result'].get('result') or {}
    if (parsed.get('digest')!=intake['expected_digest'] or parsed.get('bytes')!=intake['expected_bytes']
        or parsed.get('format')!=intake['format'] or not isinstance(parsed.get('columns'),list)):
        raise DomainError(409,'INTAKE_RECEIPT_CHANGED','結構收據與原檔不一致。')
    value={'project_id':str(project_id),'job_id':str(intake['job_id']),'intake_id':str(intake['id']),
           'source_digest':intake['expected_digest'],'size_bytes':intake['expected_bytes'],
           'format':intake['format'],'sheet_name':parsed.get('sheet'),
           'header_row':intake['header_row'],'columns':parsed['columns'],
           'discovery_attempt_id':str(receipt['attempt_id']),'discovery_digest':digest(receipt['result'])}
    return value


def context(conn,actor,project_id,intake_id):
    authorize(conn,actor,project_id,roles=uploads.ROLES)
    authorize_data(conn,actor,project_id)
    intake=source_intakes.get(conn,project_id,intake_id)
    state=snapshot(conn,project_id,intake)
    existing=conn.execute('''SELECT id,source_id,contract_revision_id,status FROM source_uploads
        WHERE project_id=%s AND intake_id=%s''',(project_id,intake_id)).fetchone()
    return {'fingerprint':digest(state),'snapshot':state,'adopted_upload':existing,
            'ready':existing is None,'automatic_start':False}


def verify_original(intake):
    try:
        hasher=hashlib.sha256(); size=0
        with source_intakes.path(intake,intake['original_id']).open('rb') as file:
            while chunk:=file.read(65536):
                size+=len(chunk); hasher.update(chunk)
    except OSError:
        raise DomainError(409,'UPLOAD_UNAVAILABLE','原始檔待復原核對。') from None
    if size!=intake['expected_bytes'] or hasher.hexdigest()!=intake['expected_digest']:
        raise DomainError(409,'UPLOAD_INTEGRITY','原始檔完整性檢查失敗。')


def adopt(conn,actor,project_id,intake_id,data):
    initial=source_intakes.get(conn,project_id,intake_id)
    service.job(conn,project_id,initial['job_id'],lock=True)
    intake=source_intakes.get(conn,project_id,intake_id,True)
    authorize(conn,actor,project_id,roles=uploads.ROLES)
    authorize_data(conn,actor,project_id)
    state=snapshot(conn,project_id,intake)
    if digest(state)!=data['fingerprint']:
        raise DomainError(409,'INTAKE_ADOPTION_CHANGED','原檔分析結果已改變，請重新核對。')
    if conn.execute('SELECT 1 FROM source_uploads WHERE project_id=%s AND intake_id=%s',
                    (project_id,intake_id)).fetchone():
        raise DomainError(409,'INTAKE_ALREADY_ADOPTED','此原檔已建立來源契約。')
    contract=data['contract']
    if (contract['format']!=intake['format']
        or [field['name'] for field in contract['fields']]!=state['columns']
        or contract['header_row']!=intake['header_row']
        or (intake['format']=='XLSX' and
            (contract['sheet_name']!=state['sheet_name'] or contract['last_row'] is not None))):
        raise DomainError(422,'INTAKE_CONTRACT_MISMATCH','契約欄位、格式或表單範圍須與已分析的原檔一致。')
    if not contract.get('owner_user_id'):
        raise DomainError(422,'SOURCE_OWNER_REQUIRED','請指定此專案有效的資料負責人。')
    verify_original(intake)
    revision,status=source_contracts.create(conn,actor,project_id,intake['job_id'],contract)
    if status!=201:
        raise DomainError(409,'INTAKE_CONTRACT_FAILED','來源契約無法建立。')
    upload=conn.execute('''INSERT INTO source_uploads(id,project_id,job_id,source_id,contract_revision_id,
        business_date,batch_code,filename,filename_confirmed,expected_bytes,expected_digest,
        received_bytes,status,original_id,created_by,intake_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,true,%s,%s,%s,'QUEUED',%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,intake['job_id'],revision['source_id'],revision['id'],data['business_date'],
         data['batch_code'],intake['filename'],intake['expected_bytes'],intake['expected_digest'],
         intake['expected_bytes'],intake['original_id'],intake['created_by'],intake['id'])).fetchone()
    emit(conn,actor.id,project_id,'source_intake_adopted',upload['id'],
         {'intake_id':str(intake_id),'source_id':str(revision['source_id']),
          'contract_revision_id':str(revision['id']),'source_digest':intake['expected_digest'],
          'automatic_start':False})
    return {'source_revision':revision,'upload':upload,'intake_id':str(intake_id),
            'automatic_start':False},201
