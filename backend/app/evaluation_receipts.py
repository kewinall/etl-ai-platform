"""Synchronous, bounded sample verification; never a target-write grant."""
import os
import tempfile
from uuid import uuid4

from psycopg.types.json import Jsonb

from app import design_versions, service, testsets
from app.access import authorize_environment
from app.contracts import DomainError, digest
from app.evaluation_runner import evaluator_digest, run_evaluation
from app.events import emit


def get(conn,project_id,job_id,receipt_id):
    row=conn.execute('SELECT * FROM evaluation_receipts WHERE project_id=%s AND job_id=%s AND id=%s',
                     (project_id,job_id,receipt_id)).fetchone()
    if not row: raise DomainError(404,'EVALUATION_NOT_FOUND','找不到此作業的樣本驗證紀錄。')
    return row


def run(conn,actor,project_id,job_id,revision_id,environment_id,fingerprint,etag):
    control=conn.execute('SELECT paused FROM queue_control WHERE singleton FOR SHARE').fetchone()
    if control['paused']: raise DomainError(409,'EVALUATION_PAUSED','平台維護中，暫停新增樣本驗證。')
    job=service.job(conn,project_id,job_id,lock=True)
    authorize_environment(conn,actor,project_id,environment_id,'review')
    if etag is None: raise DomainError(428,'IF_MATCH_REQUIRED','樣本驗證必須附帶測試集版本。')
    state=testsets.context(conn,project_id,job_id,revision_id,environment_id)
    if etag!=f'"{job["testset_version"]}"' or state['blocking_reasons'] or fingerprint!=state['fingerprint']:
        raise DomainError(409,'EVALUATION_CONTEXT_CHANGED','測試集或設計基準已改變，請重新核對。')
    confirmation=state['confirmation']
    if not confirmation or confirmation['fingerprint']!=state['fingerprint']:
        raise DomainError(409,'ORACLE_NOT_CONFIRMED','請先人工確認此環境的預期答案。')
    # Nonblocking global admission: do not accumulate HTTP requests waiting for CPU.
    if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended('etl-ai-sample-evaluation',0)) acquired").fetchone()['acquired']:
        raise DomainError(409,'EVALUATION_BUSY','已有樣本驗證執行中，請稍後重試。')
    testset=testsets.get(conn,project_id,job_id,revision_id)
    design=design_versions.get(conn,project_id,job_id,testset['design_revision_id'])
    contracts={str(r['source_id']):{'revision_id':str(r['source_revision_id']),'contract':r['contract']}
               for r in conn.execute('''SELECT b.source_id,b.source_revision_id,r.contract FROM design_source_bindings b
                   JOIN source_revisions r ON r.id=b.source_revision_id WHERE b.design_revision_id=%s''',(design['id'],))}
    payload={'design':design['design'],'plan':testset['plan'],'contracts':contracts}
    snapshot={**state['snapshot'],'oracle_confirmation_id':str(confirmation['id']),
              'oracle_fingerprint':confirmation['fingerprint'],
              'release_commit':os.environ.get('ETL_AI_RELEASE_COMMIT','unregistered')}
    code=evaluator_digest()
    with tempfile.TemporaryDirectory(prefix='etl-ai-sample-') as scratch:
        result=run_evaluation(payload,scratch)
    # All mutations of job/design/testset and permissions serialize against locks
    # held by this command. No external IO or target data is written by the child.
    status=result['report']['status'] if result['completed'] else 'ERROR'
    record={'snapshot':snapshot,'input_digest':digest(payload),'evaluator_digest':code,'status':status,'result':result}
    row=conn.execute('''INSERT INTO evaluation_receipts(id,project_id,job_id,testset_revision_id,environment_id,
        oracle_confirmation_id,status,snapshot,input_digest,evaluator_digest,result,digest,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,job_id,revision_id,environment_id,confirmation['id'],status,Jsonb(snapshot),
         record['input_digest'],code,Jsonb(result),digest(record),actor.id)).fetchone()
    emit(conn,actor.id,project_id,'sample_evaluation_completed',row['id'],
         {'job_id':str(job_id),'testset_revision_id':str(revision_id),'status':status,'digest':row['digest'],'sample_only':True})
    return row,201


def document(row):
    record={key:row[key] for key in ('snapshot','input_digest','evaluator_digest','status','result')}
    if digest(record)!=row['digest']: raise DomainError(409,'EVALUATION_INTEGRITY','樣本驗證紀錄完整性待核對。')
    return record


def blocking_reasons(conn,row):
    state=testsets.context(conn,row['project_id'],row['job_id'],row['testset_revision_id'],row['environment_id'])
    reasons=list(state['blocking_reasons'])
    if not state['confirmation'] or state['confirmation']['id']!=row['oracle_confirmation_id']:
        reasons.append('ORACLE_CONFIRMATION_CHANGED')
    if row['evaluator_digest']!=evaluator_digest(): reasons.append('EVALUATOR_CHANGED')
    if row['status']!='PASS': reasons.append('EVALUATION_NOT_PASSED')
    document(row)
    return reasons
