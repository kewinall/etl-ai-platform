"""Human source-owner attestation of one immutable contract and validated upload."""
from uuid import uuid4

from psycopg.types.json import Jsonb

from app import service, source_contracts, uploads
from app.access import authorize, valid_actor
from app.contracts import DomainError, digest
from app.events import emit


def context(conn,actor,project_id,upload_id):
    roles=authorize(conn,actor,project_id)
    upload=uploads.get(conn,project_id,upload_id)
    source=source_contracts.get_source(conn,project_id,upload['source_id'])
    revision=conn.execute('''SELECT * FROM source_revisions
        WHERE project_id=%s AND source_id=%s AND id=%s''',
        (project_id,source['id'],upload['contract_revision_id'])).fetchone()
    if revision is None:
        raise DomainError(409,'SOURCE_CONTRACT_CHANGED','來源契約版本不存在。')
    owner_id=revision['contract'].get('owner_user_id') or str(source['created_by'])
    owner=conn.execute('SELECT id,username,person_id,active FROM users WHERE id=%s',(owner_id,)).fetchone()
    if owner is None:
        raise DomainError(409,'SOURCE_OWNER_INVALID','來源資料負責人不存在。')
    validation=conn.execute('''SELECT * FROM source_validations WHERE project_id=%s AND upload_id=%s''',
                            (project_id,upload_id)).fetchone()
    reason=(None if source['head_revision_id']==revision['id'] and upload['status']=='VALID'
            and validation and validation['valid'] else
            'SOURCE_CONTRACT_CHANGED' if source['head_revision_id']!=revision['id'] else 'SOURCE_NOT_VALIDATED')
    snapshot=None
    if reason is None:
        snapshot={'project_id':str(project_id),'job_id':str(upload['job_id']),'source_id':str(source['id']),
                  'contract_revision_id':str(revision['id']),'contract_digest':revision['digest'],
                  'upload_id':str(upload['id']),'source_digest':upload['expected_digest'],
                  'size_bytes':upload['expected_bytes'],'business_date':str(upload['business_date']),
                  'batch_code':upload['batch_code'],'validation_attempt_id':str(validation['attempt_id']),
                  'validation_digest':digest(validation['result']),'data_owner_id':str(owner['id']),
                  'data_owner_person_id':str(owner['person_id']),
                  'classification_policy':'FIELD_CLASSIFICATION_V1_DEFAULT_INTERNAL',
                  'sample_policy':'MASKED_BY_DEFAULT','ai_sample_sharing':'NONE'}
    fingerprint=digest(snapshot) if snapshot else None
    old=conn.execute('SELECT * FROM source_confirmations WHERE project_id=%s AND upload_id=%s',
                     (project_id,upload_id)).fetchone()
    confirmation=old if snapshot and old and old['fingerprint']==fingerprint and digest(old['snapshot'])==old['fingerprint'] else None
    return {'ready':reason is None,'blocking_reason':reason,'fingerprint':fingerprint,'snapshot':snapshot,
            'owner_id':str(owner['id']),'owner_username':owner['username'],
            'can_confirm':reason is None and actor.id==owner['id'] and owner['active'] and 'source_owner' in roles,
            'confirmation':confirmation}


def confirm(conn,actor,project_id,upload_id,fingerprint):
    upload=uploads.get(conn,project_id,upload_id)
    service.job(conn,project_id,upload['job_id'],lock=True)
    state=context(conn,actor,project_id,upload_id)
    if not state['ready']:
        raise DomainError(409,state['blocking_reason'],'來源契約或上傳驗證已改變，請重新核對。')
    if not state['can_confirm']:
        raise DomainError(403,'SOURCE_OWNER_REQUIRED','只有指定的資料負責人可確認此來源。')
    if state['fingerprint']!=fingerprint:
        raise DomainError(409,'SOURCE_CONFIRMATION_CHANGED','來源快照已改變，請重新核對。')
    if state['confirmation']:
        return state['confirmation'],200
    person=valid_actor(conn,actor)['person_id']
    row=conn.execute('''INSERT INTO source_confirmations(id,project_id,job_id,source_id,
        contract_revision_id,upload_id,fingerprint,snapshot,confirmed_by,confirmer_person_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,upload['job_id'],upload['source_id'],upload['contract_revision_id'],upload['id'],
         fingerprint,Jsonb(state['snapshot']),actor.id,person)).fetchone()
    emit(conn,actor.id,project_id,'source_confirmed',row['id'],
         {'source_id':str(upload['source_id']),'upload_id':str(upload_id),'fingerprint':fingerprint,
          'source_digest':upload['expected_digest'],'automatic_start':False})
    return row,201


def require_current(conn,project_id,upload,source):
    row=conn.execute('''SELECT * FROM source_confirmations WHERE project_id=%s AND upload_id=%s
        AND source_id=%s AND contract_revision_id=%s''',
        (project_id,upload['id'],source['id'],source['head_revision_id'])).fetchone()
    revision=conn.execute('''SELECT digest,contract FROM source_revisions
        WHERE project_id=%s AND source_id=%s AND id=%s''',
        (project_id,source['id'],source['head_revision_id'])).fetchone()
    validation=conn.execute('''SELECT attempt_id,result,valid FROM source_validations
        WHERE project_id=%s AND upload_id=%s''',(project_id,upload['id'])).fetchone()
    snapshot=row['snapshot'] if row else {}
    expected_owner=str(revision['contract'].get('owner_user_id') or source['created_by']) if revision else None
    if (not row or not revision or not validation or not validation['valid']
        or digest(snapshot)!=row['fingerprint']
        or snapshot.get('project_id')!=str(project_id)
        or snapshot.get('source_id')!=str(source['id'])
        or snapshot.get('contract_revision_id')!=str(source['head_revision_id'])
        or snapshot.get('contract_digest')!=revision['digest']
        or snapshot.get('upload_id')!=str(upload['id'])
        or snapshot.get('source_digest')!=upload['expected_digest']
        or snapshot.get('size_bytes')!=upload['expected_bytes']
        or snapshot.get('validation_attempt_id')!=str(validation['attempt_id'])
        or snapshot.get('validation_digest')!=digest(validation['result'])
        or snapshot.get('data_owner_id')!=expected_owner
        or str(row['confirmed_by'])!=snapshot.get('data_owner_id')):
        raise DomainError(409,'SOURCE_OWNER_CONFIRMATION_REQUIRED','須由資料負責人確認目前來源契約與原檔摘要。')
    return row
