"""Immutable designs bind authorized job requirements and source contracts."""
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from app import service
from app.contracts import DomainError, canonical
from app.design_contract import Design, preview
from app.events import emit


def get(conn,project_id,job_id,revision_id):
    row=conn.execute('SELECT * FROM design_revisions WHERE project_id=%s AND job_id=%s AND id=%s',
                     (project_id,job_id,revision_id)).fetchone()
    if not row:
        raise DomainError(404,'DESIGN_NOT_FOUND','找不到此作業的設計版本。')
    return row


def required_sources(conn,project_id,job_id):
    return {str(row['id']) for row in conn.execute("""SELECT s.id FROM sources s
        JOIN source_revisions r ON r.id=s.head_revision_id
        WHERE s.project_id=%s AND s.job_id=%s AND (r.contract->>'required')::boolean""",(project_id,job_id))}


def binding_status(conn,row):
    job=service.job(conn,row['project_id'],row['job_id'])
    reasons=[]
    if job['head_revision_id']!=row['requirement_revision_id']:
        reasons.append('REQUIREMENTS_CHANGED')
    if conn.execute('''SELECT 1 FROM design_source_bindings b JOIN sources s ON s.id=b.source_id
        WHERE b.design_revision_id=%s AND b.source_revision_id<>s.head_revision_id''',(row['id'],)).fetchone():
        reasons.append('SOURCE_CONTRACT_CHANGED')
    if not required_sources(conn,row['project_id'],row['job_id'])<={s['source_id'] for s in row['design']['sources']}:
        reasons.append('DESIGN_REQUIRED_SOURCE_MISSING')
    return reasons


def conflict(conn,actor,project_id,job_id,version,payload,code,message):
    draft=service.save_draft(conn,actor,project_id,job_id,version,{'kind':'design',**payload},'conflict')
    return {'error':{'code':code,'message':message,'details':{'draft_id':str(draft['id'])}}},409


def invalidate(conn,actor,project_id,job_id,requirement_revision_id,design_id):
    rows=conn.execute('''INSERT INTO approval_invalidations(approval_id,project_id,new_revision_id,reason,semantic_restart_stage)
        SELECT a.id,a.project_id,%s,'DESIGN_CHANGED',3 FROM approvals a JOIN review_items r ON r.id=a.review_id
        WHERE r.project_id=%s AND r.job_id=%s AND r.stage>=3
        ON CONFLICT DO NOTHING RETURNING approval_id''',(requirement_revision_id,project_id,job_id)).fetchall()
    conn.execute("""UPDATE review_items SET status='SUPERSEDED',version=version+1
        WHERE project_id=%s AND job_id=%s AND stage>=3 AND status IN ('PENDING','APPROVED')""",(project_id,job_id))
    conn.execute('''UPDATE work_items w SET closed_at=now(),version=w.version+1 FROM review_items r
        WHERE w.review_id=r.id AND r.project_id=%s AND r.job_id=%s AND r.stage>=3
        AND r.status='SUPERSEDED' AND w.closed_at IS NULL''',(project_id,job_id))
    if rows:
        emit(conn,actor.id,project_id,'design_approvals_invalidated',design_id,
             {'approval_ids':[str(r['approval_id']) for r in rows],'semantic_restart_stage':3})


def save(conn,actor,project_id,job_id,etag,payload):
    if len(canonical(payload))>1024*1024:
        raise DomainError(413,'DESIGN_SIZE_LIMIT','設計規格上限為 1 MiB。')
    job=service.job(conn,project_id,job_id,lock=True)
    if etag is None:
        raise DomainError(428,'IF_MATCH_REQUIRED','保存設計必須附帶版本。')
    if etag!=f'"{job["design_version"]}"':
        return conflict(conn,actor,project_id,job_id,etag,payload,'DESIGN_VERSION_CONFLICT','設計已有新版本，衝突草稿已保存。')
    if job['head_revision_id']!=UUID(payload['requirement_revision_id']):
        return conflict(conn,actor,project_id,job_id,etag,payload,'DESIGN_REQUIREMENTS_CHANGED','需求版本已改變，設計草稿已保存。')
    design=Design.model_validate(payload['design'])
    contracts={}
    for source in design.sources:
        row=conn.execute('''SELECT s.head_revision_id,r.contract FROM sources s
            JOIN source_revisions r ON r.id=s.head_revision_id
            WHERE s.project_id=%s AND s.job_id=%s AND s.id=%s''',(project_id,job_id,UUID(source.source_id))).fetchone()
        if not row:
            raise DomainError(404,'DESIGN_SOURCE_NOT_FOUND','來源不屬於此專案與作業。')
        if str(row['head_revision_id'])!=source.contract_revision_id:
            return conflict(conn,actor,project_id,job_id,etag,payload,'DESIGN_SOURCE_CHANGED','來源規格已改變，設計草稿已保存。')
        contracts[source.source_id]={'revision_id':str(row['head_revision_id']),'contract':row['contract']}
    if not required_sources(conn,project_id,job_id)<={s.source_id for s in design.sources}:
        raise DomainError(409,'DESIGN_REQUIRED_SOURCE_MISSING','設計尚未涵蓋此作業的所有必填來源。')
    result=preview(design,contracts)
    row=conn.execute('''INSERT INTO design_revisions(id,project_id,job_id,requirement_revision_id,number,
        design,design_digest,static_preview,preview_digest,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,job_id,job['head_revision_id'],job['design_version']+1,Jsonb(design.model_dump()),
         result['design_digest'],Jsonb(result),result['preview_digest'],actor.id)).fetchone()
    for source in design.sources:
        conn.execute('''INSERT INTO design_source_bindings(project_id,job_id,design_revision_id,source_id,source_revision_id)
            VALUES (%s,%s,%s,%s,%s)''',(project_id,job_id,row['id'],UUID(source.source_id),UUID(source.contract_revision_id)))
    conn.execute('UPDATE jobs SET design_version=design_version+1,head_design_id=%s WHERE id=%s',(row['id'],job_id))
    invalidate(conn,actor,project_id,job_id,job['head_revision_id'],row['id'])
    emit(conn,actor.id,project_id,'design_saved',row['id'],
         {'job_id':str(job_id),'number':row['number'],'design_digest':row['design_digest'],'preview_digest':row['preview_digest']})
    return row,201
