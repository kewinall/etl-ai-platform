"""Explicit validated input selection. Readiness never schedules or replays work."""
from datetime import date
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from app import service, source_confirmations, source_contracts, uploads
from app.contracts import DomainError, digest
from app.events import emit
from app.source_contracts import StrictInput


class BatchInput(StrictInput):
    business_date: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    batch_code: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')

    @model_validator(mode='after')
    def valid_date(self):
        date.fromisoformat(self.business_date)
        return self


class SelectionInput(BatchInput):
    upload_id: str = Field(pattern=r'^[0-9a-fA-F-]{36}$')

    @model_validator(mode='after')
    def valid_id(self):
        self.upload_id=str(UUID(self.upload_id))
        return self


def current(conn,project_id,source_id,business_date,batch_code):
    return conn.execute('''SELECT * FROM active_sources WHERE project_id=%s AND source_id=%s
        AND business_date=%s AND batch_code=%s''',(project_id,source_id,business_date,batch_code)).fetchone()


def invalidate_dataset(conn,actor,project_id,job_id,revision_id,business_date,batch_code):
    # Only downstream reviews for this dataset context; unscoped historical
    # downstream snapshots are invalidated conservatively. S2/S3 are untouched.
    ids=[r['id'] for r in conn.execute('''SELECT id FROM review_items WHERE project_id=%s AND job_id=%s
        AND stage>=4 AND (jsonb_typeof(snapshot->'dataset') IS DISTINCT FROM 'object' OR
        (snapshot->'dataset'->>'business_date'=%s AND snapshot->'dataset'->>'batch_code'=%s))''',
        (project_id,job_id,business_date,batch_code))]
    if not ids:
        return
    conn.execute('''INSERT INTO approval_invalidations(approval_id,project_id,new_revision_id,reason,semantic_restart_stage)
        SELECT id,project_id,%s,'DATASET_CHANGED',4 FROM approvals WHERE review_id=ANY(%s)
        ON CONFLICT DO NOTHING''',(revision_id,ids))
    conn.execute("UPDATE review_items SET status='SUPERSEDED',version=version+1 WHERE id=ANY(%s) AND status IN ('PENDING','APPROVED')",(ids,))
    conn.execute('''UPDATE work_items SET closed_at=now(),version=version+1
        WHERE review_id=ANY(%s) AND closed_at IS NULL''',(ids,))
    emit(conn,actor.id,project_id,'dataset_reviews_invalidated',revision_id,
         {'semantic_restart_stage':4,'business_date':business_date,'batch_code':batch_code,'reviews':[str(i) for i in ids]})


def select(conn,actor,project_id,source_id,data,etag):
    source=source_contracts.get_source(conn,project_id,source_id)
    job=service.job(conn,project_id,source['job_id'],lock=True)
    source=source_contracts.get_source(conn,project_id,source_id)
    old=current(conn,project_id,source_id,data['business_date'],data['batch_code'])
    version=old['version'] if old else 0
    if etag is None:
        raise DomainError(428,'IF_MATCH_REQUIRED','選用來源必須附帶版本。')
    if etag!=f'"{version}"':
        raise DomainError(409,'SOURCE_SELECTION_CONFLICT','此批來源已被其他人更新。',current_version=version)
    upload=uploads.get(conn,project_id,data['upload_id'])
    if upload['source_id']!=source_id or str(upload['business_date'])!=data['business_date'] or upload['batch_code']!=data['batch_code']:
        raise DomainError(409,'SOURCE_BATCH_MISMATCH','原檔不屬於此來源／日期／批次。')
    validation=conn.execute('SELECT * FROM source_validations WHERE project_id=%s AND upload_id=%s',(project_id,upload['id'])).fetchone()
    if upload['status']!='VALID' or not validation or not validation['valid']:
        raise DomainError(409,'SOURCE_NOT_VALIDATED','僅可選用已通過解析驗證的原檔。')
    if upload['contract_revision_id']!=source['head_revision_id']:
        raise DomainError(409,'SOURCE_CONTRACT_CHANGED','來源契約已更新，需重新驗證原檔。')
    source_confirmations.require_current(conn,project_id,upload,source)
    if old and old['upload_id']==upload['id']:
        return old,200
    row=conn.execute('''INSERT INTO active_sources(id,project_id,job_id,source_id,business_date,batch_code,upload_id,version,selected_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,1,%s)
        ON CONFLICT(project_id,source_id,business_date,batch_code) DO UPDATE
        SET upload_id=EXCLUDED.upload_id,version=active_sources.version+1,selected_by=EXCLUDED.selected_by,selected_at=clock_timestamp()
        RETURNING *''',(uuid4(),project_id,source['job_id'],source_id,data['business_date'],data['batch_code'],upload['id'],actor.id)).fetchone()
    conn.execute('''INSERT INTO source_selection_history(selection_id,version,project_id,upload_id,selected_by)
        VALUES (%s,%s,%s,%s,%s)''',(row['id'],row['version'],project_id,upload['id'],actor.id))
    if job['head_revision_id']:
        invalidate_dataset(conn,actor,project_id,job['id'],job['head_revision_id'],data['business_date'],data['batch_code'])
    emit(conn,actor.id,project_id,'source_version_selected',row['id'],
         {'source_id':str(source_id),'upload_id':str(upload['id']),'version':row['version'],
          'digest':upload['expected_digest'],'business_date':data['business_date'],'batch_code':data['batch_code'],
          'semantic_restart_stage':4,'automatic_start':False})
    return row,200 if old else 201


def readiness(conn,project_id,job_id,business_date,batch_code):
    service.job(conn,project_id,job_id,lock=True)
    rows=conn.execute('''SELECT s.id,s.head_revision_id,r.contract,r.digest contract_digest,
        a.upload_id,a.version,u.contract_revision_id,u.status upload_status,v.valid,v.source_digest,v.size_bytes,v.result,
        c.id owner_confirmation_id,c.fingerprint owner_fingerprint,c.snapshot owner_snapshot
        FROM sources s JOIN source_revisions r ON r.id=s.head_revision_id
        LEFT JOIN active_sources a ON a.source_id=s.id AND a.business_date=%s AND a.batch_code=%s
        LEFT JOIN source_uploads u ON u.id=a.upload_id LEFT JOIN source_validations v ON v.upload_id=u.id
        LEFT JOIN source_confirmations c ON c.project_id=s.project_id AND c.upload_id=a.upload_id
        WHERE s.project_id=%s AND s.job_id=%s ORDER BY s.id''',(business_date,batch_code,project_id,job_id)).fetchall()
    missing=[]; invalid=[]; unconfirmed=[]; bindings=[]
    for row in rows:
        if not row['upload_id']:
            if row['contract'].get('required',True):
                missing.append(str(row['id']))
            continue
        if not row['valid'] or row['upload_status']!='VALID' or row['contract_revision_id']!=row['head_revision_id']:
            invalid.append(str(row['id']))
            continue
        owner=row['owner_snapshot'] or {}
        if (not row['owner_confirmation_id'] or digest(owner)!=row['owner_fingerprint']
            or owner.get('contract_revision_id')!=str(row['head_revision_id'])
            or owner.get('contract_digest')!=row['contract_digest']
            or owner.get('upload_id')!=str(row['upload_id'])
            or owner.get('source_digest')!=row['source_digest']
            or owner.get('size_bytes')!=row['size_bytes']
            or owner.get('validation_digest')!=digest(row['result'])):
            unconfirmed.append(str(row['id']))
            continue
        bindings.append({'source_id':str(row['id']),'upload_id':str(row['upload_id']),'selection_version':row['version'],
                         'contract_revision_id':str(row['head_revision_id']),'contract_digest':row['contract_digest'],
                         'digest':row['source_digest'],'bytes':row['size_bytes'],'rows':row['result']['result']['row_count'],
                         'owner_confirmation_id':str(row['owner_confirmation_id']),'owner_fingerprint':row['owner_fingerprint']})
    snapshot={'project_id':str(project_id),'job_id':str(job_id),'business_date':business_date,'batch_code':batch_code,'sources':bindings}
    status='BLOCKED_NO_SOURCE' if not rows else 'BLOCKED_MISSING_SOURCE' if missing else 'BLOCKED_SOURCE_VALIDATION' if invalid else 'BLOCKED_OWNER_CONFIRMATION' if unconfirmed else 'READY_FOR_MANUAL_START'
    return {'status':status,'missing_sources':missing,'invalid_sources':invalid,'unconfirmed_sources':unconfirmed,'dataset':snapshot,
            'dataset_digest':digest(snapshot) if status=='READY_FOR_MANUAL_START' else None,'automatic_start':False}
