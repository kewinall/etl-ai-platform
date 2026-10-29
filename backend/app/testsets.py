import csv
import io
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from app import design_versions, service
from app.access import authorize_environment, valid_actor
from app.contracts import DomainError, canonical, digest
from app.design_contract import Design
from app.design_evaluation import normalize
from app.evaluation_runner import evaluator_digest
from app.events import emit
from app.testset_contract import ExpectedRows, TestPlan


def import_expected_csv(design,content):
    if len(content.encode('utf-8'))>1024*1024 or '\x00' in content:
        raise DomainError(413,'ORACLE_IMPORT_SIZE','預期答案 CSV 上限為 1 MiB。')
    fields=Design.model_validate(design['design']).target.fields
    try:
        reader=csv.reader(io.StringIO(content, newline=''),strict=True)
        header=next(reader,None)
        names=[f.name for f in fields]
        if header is None or len(header)!=len(names) or len(set(header))!=len(header) or set(header)!=set(names):
            raise DomainError(422,'ORACLE_IMPORT_COLUMNS','CSV 標題必須與目標欄位名稱完全一致。')
        rows=[]
        by_name={f.name:f for f in fields}
        for index,cells in enumerate(reader,1):
            if index>1000:
                raise DomainError(413,'ORACLE_IMPORT_ROWS','單一預期答案檔最多 1000 列。')
            if len(cells)!=len(header):
                raise DomainError(422,'ORACLE_IMPORT_COLUMNS','CSV 資料列欄位數不一致。',row=index)
            row={}
            for name,value in zip(header,cells,strict=True):
                if value=='\\N': row[name]=None
                elif value=='\\E': row[name]=''
                elif value.startswith('\\\\'): row[name]=value[1:]
                elif by_name[name].type=='BOOLEAN':
                    if value.lower() not in {'true','false'}:
                        raise DomainError(422,'ORACLE_IMPORT_BOOLEAN','布林欄位須使用 true 或 false。',row=index,field=name)
                    row[name]=value.lower()=='true'
                else: row[name]=value
            rows.append(row)
    except (csv.Error,UnicodeError) as error:
        raise DomainError(422,'ORACLE_IMPORT_CSV','CSV 格式無法解析。') from error
    normalized=list(normalize(rows,fields,'import'))
    return {'rows':normalized,'row_count':len(normalized),'digest':digest(normalized),
            'design_revision_id':str(design['id']),'design_digest':design['design_digest']}


def get(conn,project_id,job_id,revision_id):
    row=conn.execute('SELECT * FROM testset_revisions WHERE project_id=%s AND job_id=%s AND id=%s',
                     (project_id,job_id,revision_id)).fetchone()
    if not row: raise DomainError(404,'TESTSET_NOT_FOUND','找不到此作業的測試集版本。')
    return row


def coverage(plan,design):
    covered={r for c in plan.cases for r in c.requirement_ids}
    reasons=[]
    if {r.id for r in design.requirements}-covered: reasons.append('TEST_COVERAGE_INCOMPLETE')
    if not any(c.expected.kind=='ROWS' for c in plan.cases): reasons.append('POSITIVE_CASE_REQUIRED')
    if not any(c.expected.kind=='ERROR' for c in plan.cases): reasons.append('NEGATIVE_CASE_REQUIRED')
    return reasons


def binding_reasons(conn,row):
    job=service.job(conn,row['project_id'],row['job_id'])
    design=design_versions.get(conn,row['project_id'],row['job_id'],row['design_revision_id'])
    reasons=design_versions.binding_status(conn,design)
    if job['head_testset_id']!=row['id']: reasons.append('TESTSET_SUPERSEDED')
    if job['head_design_id']!=row['design_revision_id']: reasons.append('DESIGN_CHANGED')
    return reasons+coverage(TestPlan.model_validate(row['plan']),Design.model_validate(design['design']))


def conflict(conn,actor,project_id,job_id,version,payload,code):
    draft=service.save_draft(conn,actor,project_id,job_id,version,{'kind':'testset',**payload},'conflict')
    return {'error':{'code':code,'message':'測試集或設計基準已改變，草稿已保存。',
                     'details':{'draft_id':str(draft['id'])}}},409


def invalidate(conn,project_id,job_id,requirement_revision_id):
    conn.execute('''INSERT INTO approval_invalidations(approval_id,project_id,new_revision_id,reason,semantic_restart_stage)
        SELECT a.id,a.project_id,%s,'TESTSET_ORACLE_CHANGED',4 FROM approvals a JOIN review_items r ON r.id=a.review_id
        WHERE r.project_id=%s AND r.job_id=%s AND r.stage>=4 ON CONFLICT DO NOTHING''',
        (requirement_revision_id,project_id,job_id))
    conn.execute("""UPDATE review_items SET status='SUPERSEDED',version=version+1
        WHERE project_id=%s AND job_id=%s AND stage>=4 AND status IN ('PENDING','APPROVED')""",(project_id,job_id))
    conn.execute('''UPDATE work_items w SET closed_at=now(),version=w.version+1 FROM review_items r
        WHERE w.review_id=r.id AND r.project_id=%s AND r.job_id=%s AND r.stage>=4
        AND r.status='SUPERSEDED' AND w.closed_at IS NULL''',(project_id,job_id))


def save(conn,actor,project_id,job_id,etag,payload):
    if len(canonical(payload))>1024*1024: raise DomainError(413,'TESTSET_SIZE_LIMIT','測試集上限為 1 MiB。')
    job=service.job(conn,project_id,job_id,lock=True)
    if etag is None: raise DomainError(428,'IF_MATCH_REQUIRED','保存測試集必須附帶版本。')
    if etag!=f'"{job["testset_version"]}"':
        return conflict(conn,actor,project_id,job_id,etag,payload,'TESTSET_VERSION_CONFLICT')
    design=design_versions.get(conn,project_id,job_id,UUID(payload['design_revision_id']))
    if job['head_design_id']!=design['id'] or design_versions.binding_status(conn,design):
        return conflict(conn,actor,project_id,job_id,etag,payload,'TESTSET_DESIGN_CHANGED')
    spec=Design.model_validate(design['design']); plan=TestPlan.model_validate(payload['plan'])
    sources={s.source_id for s in spec.sources}; requirements={r.id for r in spec.requirements}
    for case in plan.cases:
        if set(case.samples)!=sources: raise DomainError(422,'TEST_SOURCE_BINDINGS','案例來源必須與設計一致。',case=case.id)
        if not set(case.requirement_ids)<=requirements: raise DomainError(422,'TEST_REQUIREMENT_UNKNOWN','案例引用未知需求。',case=case.id)
        if isinstance(case.expected,ExpectedRows):
            # Validate the human-entered expected values, never derive them from execution.
            case.expected.rows=list(normalize(case.expected.rows,spec.target.fields,case.id))
    value=plan.model_dump()
    if len(canonical(value))>1024*1024: raise DomainError(413,'TESTSET_SIZE_LIMIT','正規化測試集超過 1 MiB。')
    previous=get(conn,project_id,job_id,job['head_testset_id']) if job['head_testset_id'] else None
    reason=(payload.get('change_reason') or '').strip()
    if previous:
        before={case['id']:case['expected'] for case in previous['plan']['cases']}
        after={case['id']:case['expected'] for case in value['cases']}
        if (before!=after or previous['design_revision_id']!=design['id']) and not reason:
            raise DomainError(422,'ORACLE_CHANGE_REASON_REQUIRED','修改預期答案或設計基準時，請記錄原因。')
    row=conn.execute('''INSERT INTO testset_revisions(id,project_id,job_id,design_revision_id,number,plan,digest,created_by,change_reason)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,job_id,design['id'],job['testset_version']+1,Jsonb(value),digest(value),actor.id,reason or None)).fetchone()
    conn.execute('UPDATE jobs SET testset_version=testset_version+1,head_testset_id=%s WHERE id=%s',(row['id'],job_id))
    invalidate(conn,project_id,job_id,design['requirement_revision_id'])
    emit(conn,actor.id,project_id,'testset_saved',row['id'],{'job_id':str(job_id),'number':row['number'],
         'digest':row['digest'],'design_revision_id':str(design['id']),
         'change_reason':row['change_reason'],'semantic_restart_stage':4})
    return row,201


def context(conn,project_id,job_id,revision_id,environment_id):
    row=get(conn,project_id,job_id,revision_id)
    design=design_versions.get(conn,project_id,job_id,row['design_revision_id'])
    env=conn.execute('SELECT * FROM environments WHERE project_id=%s AND id=%s FOR SHARE',(project_id,environment_id)).fetchone()
    if not env: raise DomainError(404,'ENVIRONMENT_NOT_FOUND','找不到專案環境。')
    snapshot={'project_id':str(project_id),'job_id':str(job_id),'testset_revision_id':str(row['id']),
              'testset_digest':row['digest'],'design_revision_id':str(design['id']),'design_digest':design['design_digest'],
              'requirement_revision_id':str(design['requirement_revision_id']),'environment_id':str(environment_id),'mode':env['mode']}
    confirmation=conn.execute('SELECT * FROM oracle_confirmations WHERE testset_revision_id=%s AND environment_id=%s',
                              (row['id'],environment_id)).fetchone()
    reasons=binding_reasons(conn,row)
    latest=conn.execute('''SELECT id,status,evaluator_digest FROM evaluation_receipts
        WHERE testset_revision_id=%s AND environment_id=%s ORDER BY created_at DESC,id DESC LIMIT 1''',
        (row['id'],environment_id)).fetchone()
    status='NOT_RUN' if not latest else ('STALE' if reasons or latest['evaluator_digest']!=evaluator_digest() else latest['status'])
    return {'snapshot':snapshot,'fingerprint':digest(snapshot),'blocking_reasons':reasons,
            'confirmation':confirmation,'evaluation_status':status,
            'latest_evaluation_id':latest['id'] if latest else None}


def confirm(conn,actor,project_id,job_id,revision_id,environment_id,fingerprint,etag):
    job=service.job(conn,project_id,job_id,lock=True)
    authorize_environment(conn,actor,project_id,environment_id,'review')
    if etag is None: raise DomainError(428,'IF_MATCH_REQUIRED','確認答案必須附帶測試集版本。')
    state=context(conn,project_id,job_id,revision_id,environment_id)
    if etag!=f'"{job["testset_version"]}"' or state['blocking_reasons'] or fingerprint!=state['fingerprint']:
        raise DomainError(409,'ORACLE_CONTEXT_CHANGED','測試集或設計基準尚未就緒，請重新核對。',reasons=state['blocking_reasons'])
    person=valid_actor(conn,actor)['person_id']
    row=get(conn,project_id,job_id,revision_id); design=design_versions.get(conn,project_id,job_id,row['design_revision_id'])
    authors=conn.execute('''SELECT person_id FROM users WHERE id=ANY(%s)
        OR id=(SELECT created_by FROM revisions WHERE id=%s)''',
        ([row['created_by'],design['created_by']],design['requirement_revision_id'])).fetchall()
    if state['snapshot']['mode']=='PRODUCTION' and person in {u['person_id'] for u in authors}:
        raise DomainError(403,'DISTINCT_PERSON_REQUIRED','正式模式的答案須由不同自然人確認。')
    if state['confirmation']: return state['confirmation'],200
    result=conn.execute('''INSERT INTO oracle_confirmations(id,project_id,job_id,testset_revision_id,
        environment_id,mode,fingerprint,snapshot,confirmed_by,confirmer_person_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,job_id,revision_id,environment_id,state['snapshot']['mode'],fingerprint,
         Jsonb(state['snapshot']),actor.id,person)).fetchone()
    emit(conn,actor.id,project_id,'oracle_confirmed',result['id'],
         {'testset_revision_id':str(revision_id),'environment_id':str(environment_id),'fingerprint':fingerprint,'mode':result['mode']})
    return result,201
