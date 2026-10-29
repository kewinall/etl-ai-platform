"""Durable parser ownership. UNKNOWN retains the global slot until reconciliation."""
import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from app import service, source_contracts, uploads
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
        emit(conn,row['created_by'],row['project_id'],'parser_unknown',row['upload_id'],
             {'attempt_id':str(row['id']),'epoch':row['epoch'],'reason':'HEARTBEAT_EXPIRED'})


def eligibility(conn,row):
    try:
        authorize(conn,Actor(row['created_by']),row['project_id'],roles=uploads.ROLES)
    except DomainError:
        return 'UPLOAD_AUTHORITY_CHANGED'
    source=source_contracts.get_source(conn,row['project_id'],row['source_id'])
    if source['head_revision_id']!=row['contract_revision_id']:
        return 'SOURCE_CONTRACT_CHANGED'
    return None


def claim(worker_id):
    with connect() as conn:
        control=lock_control(conn)
        expire(conn)
        if control['paused'] or conn.execute("SELECT 1 FROM parser_attempts WHERE status IN ('RUNNING','UNKNOWN')").fetchone():
            return None
        conn.execute("INSERT INTO parser_projects(project_id) SELECT DISTINCT project_id FROM source_uploads WHERE status='QUEUED' ON CONFLICT DO NOTHING")
        candidate=conn.execute("""SELECT u.* FROM source_uploads u JOIN parser_projects p ON p.project_id=u.project_id
            WHERE u.status='QUEUED' ORDER BY p.last_dispatch,u.created_at,u.id LIMIT 1""").fetchone()
        if not candidate:
            return None
        service.job(conn,candidate['project_id'],candidate['job_id'],lock=True)
        upload=uploads.get(conn,candidate['project_id'],candidate['id'],True)
        attempt=conn.execute('''INSERT INTO parser_attempts(id,project_id,upload_id,worker_id,lease_token,created_by,status)
            VALUES (%s,%s,%s,%s,%s,%s,'RUNNING') RETURNING *''',
            (uuid4(),upload['project_id'],upload['id'],worker_id,uuid4(),upload['created_by'])).fetchone()
        sequence=conn.execute('UPDATE queue_control SET dispatch_sequence=dispatch_sequence+1 RETURNING dispatch_sequence').fetchone()['dispatch_sequence']
        conn.execute('UPDATE parser_projects SET last_dispatch=%s WHERE project_id=%s',(sequence,upload['project_id']))
        conn.execute("UPDATE source_uploads SET status='PARSING' WHERE id=%s",(upload['id'],))
        contract=conn.execute('SELECT contract FROM source_revisions WHERE id=%s',(upload['contract_revision_id'],)).fetchone()['contract']
        emit(conn,upload['created_by'],upload['project_id'],'parser_started',upload['id'],
             {'attempt_id':str(attempt['id']),'epoch':attempt['epoch']})
        return {'attempt':attempt,'upload':upload,'contract':contract,'precheck_error':eligibility(conn,upload)}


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
