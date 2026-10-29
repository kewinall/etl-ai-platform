"""Durable parser ownership. UNKNOWN retains the global slot until reconciliation."""
import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from app import service, source_contracts, source_intakes, uploads
from app.access import Actor, authorize
from app.contracts import DomainError
from app.db import connect
from app.events import emit
from app.queue import lock_control

INFRA_ERRORS={'PARSER_ISOLATION_UNAVAILABLE','PARSER_CONTEXT_INVALID','PARSER_PROCESS_FAILED',
              'PARSER_LEASE_LOST','PARSER_RESULT_INVALID','PARSER_WORKER_FAILED',
              'PARSER_SCRATCH_RETAINED','PARSER_SCRATCH_SPACE'}


def expire(conn):
    rows=conn.execute("""UPDATE parser_attempts SET status='UNKNOWN',error_code='HEARTBEAT_EXPIRED'
        WHERE status='RUNNING' AND heartbeat_at<=clock_timestamp()-interval '60 seconds' RETURNING *""").fetchall()
    for row in rows:
        target=row['upload_id'] or row['intake_id']
        details={'attempt_id':str(row['id']),'epoch':row['epoch'],'reason':'HEARTBEAT_EXPIRED'}
        if row['intake_id']:
            details['resource_type']='intake'
        emit(conn,row['created_by'],row['project_id'],'parser_unknown',target,details)


def eligibility(conn,row):
    try:
        authorize(conn,Actor(row['created_by']),row['project_id'],roles=uploads.ROLES)
    except DomainError:
        return 'UPLOAD_AUTHORITY_CHANGED'
    source=source_contracts.get_source(conn,row['project_id'],row['source_id'])
    if source['head_revision_id']!=row['contract_revision_id']:
        return 'SOURCE_CONTRACT_CHANGED'
    return None


def intake_eligibility(conn,row):
    try:
        authorize(conn,Actor(row['created_by']),row['project_id'],roles=uploads.ROLES)
    except DomainError:
        return 'UPLOAD_AUTHORITY_CHANGED'
    return None


def claim(worker_id):
    with connect() as conn:
        control=lock_control(conn)
        expire(conn)
        if control['paused'] or conn.execute("SELECT 1 FROM parser_attempts WHERE status IN ('RUNNING','UNKNOWN')").fetchone():
            return None
        conn.execute("""INSERT INTO parser_projects(project_id)
            SELECT project_id FROM source_uploads WHERE status='QUEUED'
            UNION SELECT project_id FROM source_intakes WHERE status='QUEUED'
            ON CONFLICT DO NOTHING""")
        candidate=conn.execute("""SELECT q.kind,q.id,q.project_id,q.job_id FROM (
            SELECT 'source'::text kind,id,project_id,job_id,created_at FROM source_uploads WHERE status='QUEUED'
            UNION ALL SELECT 'intake'::text kind,id,project_id,job_id,created_at FROM source_intakes WHERE status='QUEUED'
            ) q JOIN parser_projects p ON p.project_id=q.project_id
            ORDER BY p.last_dispatch,q.created_at,q.id LIMIT 1""").fetchone()
        if not candidate:
            return None
        service.job(conn,candidate['project_id'],candidate['job_id'],lock=True)
        intake_mode=candidate['kind']=='intake'
        resource=(source_intakes.get if intake_mode else uploads.get)(conn,candidate['project_id'],candidate['id'],True)
        attempt=conn.execute('''INSERT INTO parser_attempts(id,project_id,upload_id,intake_id,
            worker_id,lease_token,created_by,status)
            VALUES (%s,%s,%s,%s,%s,%s,%s,'RUNNING') RETURNING *''',
            (uuid4(),resource['project_id'],None if intake_mode else resource['id'],
             resource['id'] if intake_mode else None,worker_id,uuid4(),resource['created_by'])).fetchone()
        sequence=conn.execute('UPDATE queue_control SET dispatch_sequence=dispatch_sequence+1 RETURNING dispatch_sequence').fetchone()['dispatch_sequence']
        conn.execute('UPDATE parser_projects SET last_dispatch=%s WHERE project_id=%s',(sequence,resource['project_id']))
        conn.execute('UPDATE '+('source_intakes' if intake_mode else 'source_uploads')+" SET status='PARSING' WHERE id=%s",
                     (resource['id'],))
        contract=({'format':resource['format'],'sheet_name':resource['sheet_name'],
                   'header_row':resource['header_row']} if intake_mode else
                  conn.execute('SELECT contract FROM source_revisions WHERE id=%s',
                               (resource['contract_revision_id'],)).fetchone()['contract'])
        details={'attempt_id':str(attempt['id']),'epoch':attempt['epoch']}
        if intake_mode:
            details['resource_type']='intake'
        emit(conn,resource['created_by'],resource['project_id'],'parser_started',resource['id'],details)
        return {'attempt':attempt,'upload':resource,'contract':contract,
                'mode':'discover' if intake_mode else 'validate',
                'precheck_error':intake_eligibility(conn,resource) if intake_mode else eligibility(conn,resource)}


def heartbeat(attempt):
    with connect() as conn:
        return conn.execute("""UPDATE parser_attempts SET heartbeat_at=clock_timestamp()
            WHERE id=%s AND worker_id=%s AND lease_token=%s AND epoch=%s AND status='RUNNING'
            AND heartbeat_at>clock_timestamp()-interval '60 seconds' RETURNING id""",
            (attempt['id'],attempt['worker_id'],attempt['lease_token'],attempt['epoch'])).fetchone() is not None


def finish(attempt,result):
    if not isinstance(result,dict) or type(result.get('valid')) is not bool or len(json.dumps(result).encode())>2*1024**2:
        raise DomainError(422,'PARSER_RESULT_INVALID','解析回報格式或大小不符。')
    if not result['valid'] and (not isinstance(result.get('code'),str) or not result['code']):
        raise DomainError(422,'PARSER_RESULT_INVALID','失敗回報必須包含原因。')
    if attempt['intake_id']:
        return finish_intake(attempt,result)
    with connect() as conn:
        lock_control(conn)
        upload=uploads.get(conn,attempt['project_id'],attempt['upload_id'])
        service.job(conn,upload['project_id'],upload['job_id'],lock=True)
        upload=uploads.get(conn,upload['project_id'],upload['id'],True)
        row=conn.execute("""SELECT * FROM parser_attempts WHERE id=%s AND worker_id=%s AND lease_token=%s
            AND epoch=%s AND status='RUNNING' AND heartbeat_at>clock_timestamp()-interval '60 seconds' FOR UPDATE""",
            (attempt['id'],attempt['worker_id'],attempt['lease_token'],attempt['epoch'])).fetchone()
        if not row or upload['status']!='PARSING':
            raise DomainError(409,'PARSER_STALE_LEASE','過期或失聯的解析程序不能回報。')
        error=eligibility(conn,upload)
        if error:
            result={'valid':False,'code':error}
        if result['valid']:
            proof=result.get('result',{})
            if not isinstance(proof,dict) or proof.get('digest')!=upload['expected_digest'] or proof.get('bytes')!=upload['expected_bytes'] or type(proof.get('row_count')) is not int or proof['row_count']<0:
                raise DomainError(409,'PARSER_RESULT_UNBOUND','解析結果未綁定此原檔。')
        if result.get('code') in INFRA_ERRORS:
            conn.execute("UPDATE parser_attempts SET status='UNKNOWN',error_code=%s WHERE id=%s",(result['code'],row['id']))
            emit(conn,upload['created_by'],upload['project_id'],'parser_unknown',upload['id'],{'reason':result['code'],'attempt_id':str(row['id'])})
            return {'status':'UNKNOWN'}
        conn.execute('''INSERT INTO source_validations(upload_id,project_id,attempt_id,contract_revision_id,source_digest,size_bytes,valid,result)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
            (upload['id'],upload['project_id'],row['id'],upload['contract_revision_id'],upload['expected_digest'],upload['expected_bytes'],result['valid'],Jsonb(result)))
        state='VALID' if result['valid'] else 'INVALID'
        conn.execute('UPDATE source_uploads SET status=%s WHERE id=%s',(state,upload['id']))
        conn.execute("UPDATE parser_attempts SET status='COMPLETED',finished_at=clock_timestamp(),error_code=%s WHERE id=%s",(result.get('code'),row['id']))
        emit(conn,upload['created_by'],upload['project_id'],'source_validated',upload['id'],{'valid':result['valid'],'attempt_id':str(row['id'])})
        return {'status':state}


def finish_intake(attempt,result):
    with connect() as conn:
        lock_control(conn)
        intake=source_intakes.get(conn,attempt['project_id'],attempt['intake_id'])
        service.job(conn,intake['project_id'],intake['job_id'],lock=True)
        intake=source_intakes.get(conn,intake['project_id'],intake['id'],True)
        row=conn.execute("""SELECT * FROM parser_attempts WHERE id=%s AND worker_id=%s AND lease_token=%s
            AND epoch=%s AND status='RUNNING' AND heartbeat_at>clock_timestamp()-interval '60 seconds' FOR UPDATE""",
            (attempt['id'],attempt['worker_id'],attempt['lease_token'],attempt['epoch'])).fetchone()
        if not row or row['intake_id']!=intake['id'] or intake['status']!='PARSING':
            raise DomainError(409,'PARSER_STALE_LEASE','過期或失聯的解析程序不能回報。')
        error=intake_eligibility(conn,intake)
        if error:
            result={'valid':False,'code':error}
        if result['valid']:
            proof=result.get('result',{})
            if (not isinstance(proof,dict) or proof.get('digest')!=intake['expected_digest']
                or proof.get('bytes')!=intake['expected_bytes']
                or type(proof.get('row_count')) is not int or proof['row_count']<0
                or proof.get('format')!=intake['format']
                or proof.get('contract_effect')!='NONE_UNTIL_HUMAN_SAVE'
                or proof.get('sample_policy')!='NO_VALUES_IN_DISCOVERY'
                or 'preview' in proof or not isinstance(proof.get('columns'),list)):
                raise DomainError(409,'PARSER_RESULT_UNBOUND','結構分析結果未綁定此原檔。')
        if result.get('code') in INFRA_ERRORS:
            conn.execute("UPDATE parser_attempts SET status='UNKNOWN',error_code=%s WHERE id=%s",
                         (result['code'],row['id']))
            emit(conn,intake['created_by'],intake['project_id'],'parser_unknown',intake['id'],
                 {'reason':result['code'],'attempt_id':str(row['id']),'resource_type':'intake'})
            return {'status':'UNKNOWN'}
        conn.execute('''INSERT INTO intake_validations(intake_id,project_id,attempt_id,source_digest,size_bytes,valid,result)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''',
            (intake['id'],intake['project_id'],row['id'],intake['expected_digest'],intake['expected_bytes'],
             result['valid'],Jsonb(result)))
        state='VALID' if result['valid'] else 'INVALID'
        conn.execute('UPDATE source_intakes SET status=%s WHERE id=%s',(state,intake['id']))
        conn.execute("UPDATE parser_attempts SET status='COMPLETED',finished_at=clock_timestamp(),error_code=%s WHERE id=%s",
                     (result.get('code'),row['id']))
        emit(conn,intake['created_by'],intake['project_id'],'source_intake_validated',intake['id'],
             {'valid':result['valid'],'attempt_id':str(row['id']),'automatic_contract':False})
        return {'status':state}
