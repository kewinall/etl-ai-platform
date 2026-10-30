"""Human review governance. Downstream proof cannot be supplied by client assertions."""
import hashlib
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.access import Actor, authorize, authorize_environment, valid_actor
from app.contracts import DomainError, digest
from app.events import emit
from app.service import artifact_path, job

STAGES = {
    1: ('需求與資料規格',None),
    2: ('需求審核','requirements'),
    3: ('設計預覽與審核','design'),
    4: ('測試與執行確認',None),
    5: ('執行與結果確認','verified_run'),
    6: ('品質審核','quality'),
    7: ('成果交付','fixed_release'),
}


def requirements_completeness(spec):
    def text(value,limit=None):
        return isinstance(value,str) and bool(value.strip()) and (limit is None or len(value)<=limit)
    missing=[key for key in ('requirements','target') if not text(spec.get(key))]
    sources=spec.get('sources')
    if not isinstance(sources,list) or not sources or any(
        not isinstance(source,dict) or not text(source.get('name')) or
        not isinstance(source.get('fields'),list) or not source['fields'] or
        any(not text(field) for field in source['fields'])
        for source in (sources if isinstance(sources,list) else [])
    ):
        missing.append('sources.name/fields')
    questions=spec.get('questions',[])
    unresolved=[]; seen=set()
    if not isinstance(questions,list) or len(questions)>50:
        missing.append('questions')
    else:
        for index,item in enumerate(questions,1):
            if (not isinstance(item,dict) or not text(item.get('id'),32)
                or not text(item.get('question'),2000) or item['id'] in seen):
                missing.append(f'questions.{index}')
                continue
            seen.add(item['id'])
            if not text(item.get('answer'),4000):
                unresolved.append(item['id'])
    return {'ready':not missing and not unresolved,'missing':missing,'unresolved':unresolved}


def evidence_snapshot(conn, project_id, revision_id, evidence):
    if not evidence or len(evidence)>20:
        raise DomainError(409,'EVIDENCE_REQUIRED','需要固定版本的審核證據。')
    result = []
    seen = set()
    for item in evidence:
        aid = item['artifact_id']
        if str(aid) in seen:
            raise DomainError(422,'DUPLICATE_EVIDENCE','證據不可重複。')
        seen.add(str(aid))
        artifact = conn.execute('SELECT * FROM artifacts WHERE project_id=%s AND revision_id=%s AND id=%s',
                                (project_id,revision_id,aid)).fetchone()
        if not artifact:
            raise DomainError(404,'EVIDENCE_NOT_FOUND','證據不屬於此專案與修訂。')
        try:
            raw = artifact_path(project_id,aid).read_bytes()
        except OSError:
            raise DomainError(409,'EVIDENCE_UNAVAILABLE','證據檔案無法讀取。') from None
        if len(raw)!=artifact['size_bytes'] or hashlib.sha256(raw).hexdigest()!=artifact['digest']:
            raise DomainError(409,'EVIDENCE_DIGEST_MISMATCH','證據內容與固定指紋不符。')
        if not raw.strip():
            raise DomainError(409,'EVIDENCE_EMPTY','證據內容不可空白。')
        result.append({'artifact_id':str(aid),'kind':item['kind'],'digest':artifact['digest']})
    return sorted(result,key=lambda item:item['artifact_id'])


def snapshot(conn, project_id, job_id, revision_id, environment_id, stage, evidence,
             design_revision_id=None, execution_context=None):
    current = job(conn,project_id,job_id,lock=True)
    if current['head_revision_id'] != revision_id:
        raise DomainError(409,'STALE_REVISION','此頁修訂已過期，請重新載入。')
    revision = conn.execute('SELECT * FROM revisions WHERE id=%s',(revision_id,)).fetchone()
    env = conn.execute('SELECT * FROM environments WHERE project_id=%s AND id=%s FOR SHARE',
                       (project_id,environment_id)).fetchone()
    if not env:
        raise DomainError(404,'ENVIRONMENT_NOT_FOUND','找不到專案環境。')
    if stage not in STAGES or stage==1:
        raise DomainError(422,'STAGE_INVALID','階段不可核准。')
    # These capabilities need actual platform-produced proof in P2–P5.
    # Uploaded text must never masquerade as a verifier or release manifest.
    if stage>=5:
        raise DomainError(409,'CAPABILITY_NOT_READY','此階段尚未就緒，等待設計／執行／交付能力及可信證據。',stage=f'S{stage}')
    if stage==4:
        from app.execution_reviews import snapshot as execution_snapshot
        return execution_snapshot(conn,project_id,job_id,revision,env,evidence,execution_context)
    if stage==3:
        from app.design_reviews import snapshot as design_snapshot
        return design_snapshot(conn,project_id,job_id,revision,env,current,design_revision_id,evidence,snapshot)
    spec = revision['spec']
    completeness=requirements_completeness(spec)
    if not completeness['ready']:
        raise DomainError(409,'SPEC_INCOMPLETE','需求、來源、目標與待釐清問題尚未齊全。',
                          missing=completeness['missing'],unresolved=completeness['unresolved'])
    proof = evidence_snapshot(conn,project_id,revision_id,evidence)
    if STAGES[stage][1] not in {item['kind'] for item in proof}:
        raise DomainError(409,'EVIDENCE_REQUIRED','缺少此階段必要證據。')
    source_contracts = conn.execute('''SELECT s.id source_id,r.id revision_id,r.digest FROM sources s
        JOIN source_revisions r ON r.id=s.head_revision_id
        WHERE s.project_id=%s AND s.job_id=%s ORDER BY s.id''',(project_id,job_id)).fetchall()
    source_snapshot = {'source_contracts':[{k:str(v) for k,v in row.items()} for row in source_contracts]} if source_contracts else {}
    return {**source_snapshot,
            'project_id':str(project_id),'job_id':str(job_id),'revision_id':str(revision_id),
            'revision_digest':revision['digest'],'environment_id':str(environment_id),
            'environment_digest':digest({'id':str(env['id']),'name':env['name'],'mode':env['mode']}),
            'mode':env['mode'],'stage':stage,'evidence':proof}


def submit(conn, actor, project_id, job_id, revision_id, environment_id, stage, evidence,
           reviewer_id, due_at, design_revision_id=None, execution_context=None):
    authorize(conn,actor,project_id,write=True)
    authorize_environment(conn,Actor(reviewer_id),project_id,environment_id,'review')
    snap = snapshot(conn,project_id,job_id,revision_id,environment_id,stage,evidence,
                    design_revision_id,execution_context)
    existing = conn.execute("SELECT id,status,fingerprint FROM review_items WHERE job_id=%s AND environment_id=%s AND revision_id=%s AND stage=%s AND status IN ('PENDING','APPROVED')",
                            (job_id,environment_id,revision_id,stage)).fetchone()
    if existing and stage in (3,4) and existing['fingerprint']!=digest(snap):
        restart=stage
        reason='DESIGN_REVIEW_CONTEXT_CHANGED' if stage==3 else 'EXECUTION_REVIEW_CONTEXT_CHANGED'
        conn.execute('''INSERT INTO approval_invalidations(approval_id,project_id,new_revision_id,reason,semantic_restart_stage)
            SELECT a.id,a.project_id,%s,%s,%s FROM approvals a JOIN review_items r ON r.id=a.review_id
            WHERE r.project_id=%s AND r.job_id=%s AND r.environment_id=%s AND r.stage>=%s ON CONFLICT DO NOTHING''',
            (revision_id,reason,restart,project_id,job_id,environment_id,restart))
        conn.execute("UPDATE review_items SET status='SUPERSEDED',version=version+1 WHERE project_id=%s AND job_id=%s AND environment_id=%s AND stage>=%s AND status IN ('PENDING','APPROVED')",(project_id,job_id,environment_id,restart))
        conn.execute('''UPDATE work_items w SET closed_at=now(),version=w.version+1 FROM review_items r
            WHERE w.review_id=r.id AND r.project_id=%s AND r.job_id=%s AND r.environment_id=%s
            AND r.stage>=%s AND r.status='SUPERSEDED' AND w.closed_at IS NULL''',(project_id,job_id,environment_id,restart))
        emit(conn,actor.id,project_id,'design_review_context_changed' if stage==3 else 'execution_review_context_changed',
             existing['id'],{'semantic_restart_stage':restart})
        existing=None
    if existing:
        raise DomainError(409,'REVIEW_ALREADY_EXISTS','此修訂已有待審或已核准項目。')
    row = conn.execute('''INSERT INTO review_items(id,project_id,job_id,revision_id,environment_id,mode,stage,
        snapshot,fingerprint,submitted_by,assigned_to,due_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,job_id,revision_id,environment_id,snap['mode'],stage,Jsonb(snap),digest(snap),actor.id,reviewer_id,due_at)).fetchone()
    conn.execute('''UPDATE work_items w SET closed_at=now(),version=w.version+1 FROM review_items r
        WHERE w.review_id=r.id AND r.job_id=%s AND r.environment_id=%s AND r.stage=%s
        AND r.status='RETURNED' AND w.closed_at IS NULL''',(job_id,environment_id,stage))
    conn.execute('INSERT INTO work_items(id,project_id,review_id,assigned_to,created_by,due_at) VALUES (%s,%s,%s,%s,%s,%s)',
                 (uuid4(),project_id,row['id'],reviewer_id,actor.id,due_at))
    emit(conn,actor.id,project_id,'review_submitted',row['id'],{'stage':stage,'fingerprint':row['fingerprint']},recipients=[actor.id,reviewer_id])
    return row


def get_review(conn,project_id,review_id,lock=False):
    row = conn.execute('SELECT * FROM review_items WHERE project_id=%s AND id=%s'+(' FOR UPDATE' if lock else ''),
                       (project_id,review_id)).fetchone()
    if not row:
        raise DomainError(404,'REVIEW_NOT_FOUND','找不到審核項目。')
    return row


def review_access(conn,actor,project_id,review_id):
    authorize(conn,actor,project_id)
    row = get_review(conn,project_id,review_id)
    authorize_environment(conn,actor,project_id,row['environment_id'],'review')


def pending(conn,actor,project_id,review_id,etag,fingerprint):
    # Same lock order as revision saves: job first, review second.
    row = get_review(conn,project_id,review_id)
    current = job(conn,project_id,row['job_id'],lock=True)
    row = get_review(conn,project_id,review_id,lock=True)
    review_access(conn,actor,project_id,review_id)
    if etag is None:
        raise DomainError(428,'IF_MATCH_REQUIRED','審核命令必須附帶版本。')
    if etag!=f'"{row["version"]}"' or row['status']!='PENDING' or row['revision_id']!=current['head_revision_id'] or fingerprint!=row['fingerprint']:
        raise DomainError(409,'STALE_REVIEW','審核內容或版本已改變。')
    if row['assigned_to']!=actor.id:
        raise DomainError(403,'REVIEW_ASSIGNEE_REQUIRED','請由目前指定的審核人處理。')
    return row


def approve(conn,actor,project_id,review_id,etag,fingerprint):
    row = pending(conn,actor,project_id,review_id,etag,fingerprint)
    execution_context = ({key:row['snapshot'][key] for key in
                         ('candidate_id','evaluation_receipt_id','connection_id')}
                         if row['stage']==4 else None)
    snap = snapshot(conn,project_id,row['job_id'],row['revision_id'],row['environment_id'],
                    row['stage'],row['snapshot']['evidence'],
                    row['snapshot'].get('design_revision_id'),execution_context)
    if digest(snap)!=row['fingerprint']:
        raise DomainError(409,'SNAPSHOT_CHANGED','環境或證據已改變，請重新送審。')
    reviewer = valid_actor(conn,actor)
    authors = conn.execute('''SELECT u.person_id FROM users u WHERE u.id=%s OR u.id=(SELECT created_by FROM revisions WHERE id=%s)''',
                           (row['submitted_by'],row['revision_id'])).fetchall()
    if row['stage'] in (3,4):
        authors+=conn.execute('SELECT u.person_id FROM users u JOIN design_revisions d ON d.created_by=u.id WHERE d.id=%s',
                              (row['snapshot']['design_revision_id'],)).fetchall()
    if row['stage']==4:
        authors+=conn.execute('''SELECT u.person_id FROM users u
            JOIN testset_revisions t ON t.created_by=u.id WHERE t.id=%s''',
            (row['snapshot']['testset_revision_id'],)).fetchall()
    if row['mode']=='PRODUCTION' and reviewer['person_id'] in {a['person_id'] for a in authors}:
        raise DomainError(403,'DISTINCT_PERSON_REQUIRED','正式模式須由不同自然人覆核。')
    approval = conn.execute('''INSERT INTO approvals(id,project_id,review_id,reviewer_id,reviewer_person_id,fingerprint,mode)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,review_id,actor.id,reviewer['person_id'],row['fingerprint'],row['mode'])).fetchone()
    conn.execute("UPDATE review_items SET status='APPROVED',version=version+1 WHERE id=%s",(review_id,))
    conn.execute('UPDATE work_items SET closed_at=now(),version=version+1 WHERE review_id=%s',(review_id,))
    emit(conn,actor.id,project_id,'review_approved',review_id,{'approval_id':str(approval['id']),'fingerprint':row['fingerprint'],'mode':row['mode']},recipients=[actor.id,row['submitted_by']])
    return approval


def return_review(conn,actor,project_id,review_id,etag,fingerprint,reason,items,assignee_id,due_at):
    row = pending(conn,actor,project_id,review_id,etag,fingerprint)
    authorize(conn,Actor(assignee_id),project_id,write=True)
    result = conn.execute('''INSERT INTO review_returns(review_id,returned_by,reason,items,assignee_id,due_at)
        VALUES (%s,%s,%s,%s,%s,%s) RETURNING *''',(review_id,actor.id,reason,items,assignee_id,due_at)).fetchone()
    conn.execute("UPDATE review_items SET status='RETURNED',version=version+1 WHERE id=%s",(review_id,))
    conn.execute('UPDATE work_items SET assigned_to=%s,returned_by=%s,due_at=%s,version=version+1 WHERE review_id=%s',
                 (assignee_id,actor.id,due_at,review_id))
    emit(conn,actor.id,project_id,'review_returned',review_id,{'reason':reason,'items':items,'assignee_id':str(assignee_id)},recipients=[actor.id,row['submitted_by'],assignee_id])
    return result


def reassign(conn,actor,project_id,review_id,etag,reviewer_id,reason):
    authorize(conn,actor,project_id,roles={'project_admin'})
    row = get_review(conn,project_id,review_id)
    job(conn,project_id,row['job_id'],lock=True)
    row = get_review(conn,project_id,review_id,lock=True)
    if etag is None:
        raise DomainError(428,'IF_MATCH_REQUIRED','改派必須附帶版本。')
    if etag!=f'"{row["version"]}"' or row['status']!='PENDING':
        raise DomainError(409,'STALE_REVIEW','只能改派目前待審項目。')
    authorize_environment(conn,Actor(reviewer_id),project_id,row['environment_id'],'review')
    updated = conn.execute('UPDATE review_items SET assigned_to=%s,version=version+1 WHERE id=%s RETURNING *',
                           (reviewer_id,review_id)).fetchone()
    conn.execute('UPDATE work_items SET assigned_to=%s,version=version+1 WHERE review_id=%s',(reviewer_id,review_id))
    emit(conn,actor.id,project_id,'review_reassigned',review_id,
         {'before':str(row['assigned_to']),'after':str(reviewer_id),'reason':reason},
         recipients=[row['assigned_to'],reviewer_id,row['submitted_by']])
    return updated


def invalidate_revision(conn,actor,project_id,job_id,new_revision_id,old_spec,new_spec,reason='REVISION_CHANGED'):
    changed = {k for k in set(old_spec)|set(new_spec) if digest(old_spec.get(k))!=digest(new_spec.get(k))}
    restart = 4 if changed and changed <= {'datasets','oracle'} else 3 if changed and changed <= {'mapping','transforms'} else 2
    # Every approval binds exact bytes/revision. Even a semantic carry-forward
    # requires a new snapshot; never silently copy approval to a new revision.
    rows = conn.execute('''INSERT INTO approval_invalidations(approval_id,project_id,new_revision_id,reason,semantic_restart_stage)
        SELECT a.id,a.project_id,%s,%s,%s FROM approvals a JOIN review_items r ON r.id=a.review_id
        WHERE r.project_id=%s AND r.job_id=%s ON CONFLICT DO NOTHING RETURNING approval_id''',
        (new_revision_id,reason,restart,project_id,job_id)).fetchall()
    conn.execute("UPDATE review_items SET status='SUPERSEDED',version=version+1 WHERE project_id=%s AND job_id=%s AND status='PENDING'",(project_id,job_id))
    conn.execute('''UPDATE work_items w SET closed_at=now(),version=w.version+1 FROM review_items r
        WHERE w.review_id=r.id AND r.project_id=%s AND r.job_id=%s AND r.status='SUPERSEDED' AND w.closed_at IS NULL''',
        (project_id,job_id))
    if rows:
        emit(conn,actor.id,project_id,'approvals_invalidated',new_revision_id,
             {'approval_ids':[str(r['approval_id']) for r in rows],'semantic_restart_stage':restart})
