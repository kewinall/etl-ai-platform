"""Human request to investigate a fenced P4 UNKNOWN task.

A request keeps the queue slot. A separate trusted observation and human
confirmation must establish the external outcome before terminal state.
"""
from uuid import UUID, uuid4

from app import queue
from app.access import authorize_data, authorize_environment
from app.contracts import DomainError
from app.events import emit


def _task(conn, actor, project_id: UUID, task_id: UUID, *, lock=False):
    row = conn.execute('''SELECT * FROM queue_tasks WHERE project_id=%s AND id=%s'''
                       + (' FOR UPDATE' if lock else ''),
                       (project_id, task_id)).fetchone()
    if not row:
        raise DomainError(404, 'TASK_NOT_FOUND', '找不到工作。')
    authorize_environment(conn, actor, project_id, row['environment_id'], 'execute')
    authorize_data(conn, actor, project_id)
    if row['purpose'] != 'P4_EXECUTION' or row['kind'] != 'HOP':
        raise DomainError(409, 'P4_RECONCILIATION_DENIED',
                          '此工作不屬於試用執行。')
    return row


def access_request(conn, actor, project_id: UUID, task_id: UUID):
    queue.lock_control(conn)
    queue.expire(conn)
    row = _task(conn, actor, project_id, task_id, lock=True)
    if (row['status'] != 'UNKNOWN' or not row['run_id'] or
            not row['worker_id'] or row['epoch'] < 1):
        raise DomainError(409, 'P4_RECONCILIATION_NOT_UNKNOWN',
                          '只有失聯待核對的試用工作可申請人工核對。')
    return row


def request(conn, actor, task, reason: str):
    if conn.execute('SELECT 1 FROM execution_reconciliation_requests WHERE task_id=%s',
                    (task['id'],)).fetchone():
        raise DomainError(409, 'P4_RECONCILIATION_ALREADY_REQUESTED',
                          '此工作已有人工核對請求。')
    run = conn.execute('''SELECT project_id,job_id,revision_id,environment_id
        FROM execution_runs WHERE project_id=%s AND id=%s''',
        (task['project_id'], task['run_id'])).fetchone()
    if (not run or run['job_id'] != task['job_id'] or
            run['revision_id'] != task['revision_id'] or
            run['environment_id'] != task['environment_id']):
        raise DomainError(409, 'P4_RECONCILIATION_SCOPE_CHANGED',
                          '失聯工作與執行範圍不一致。')
    row = conn.execute('''INSERT INTO execution_reconciliation_requests
        (id,project_id,run_id,task_id,epoch,worker_id,requested_by,reason)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(), task['project_id'], task['run_id'], task['id'], task['epoch'],
         task['worker_id'], actor.id, reason)).fetchone()
    emit(conn, actor.id, task['project_id'], 'p4_reconciliation_requested',
         row['id'], {'run_id': str(task['run_id']), 'task_id': str(task['id']),
                     'epoch': task['epoch'], 'external_result': 'UNKNOWN',
                     'automatic_replay': False},
         recipients=[actor.id, task['created_by']])
    return {'request_id': str(row['id']), 'task_id': str(task['id']),
            'run_id': str(task['run_id']), 'status': 'AWAITING_EXTERNAL_PROOF',
            'task_status': 'UNKNOWN', 'automatic_replay': False}


def detail(conn, actor, project_id: UUID, task_id: UUID):
    task = _task(conn, actor, project_id, task_id)
    row = conn.execute('''SELECT id,run_id,task_id,epoch,requested_by,reason,created_at
        FROM execution_reconciliation_requests WHERE project_id=%s AND task_id=%s''',
        (project_id, task_id)).fetchone()
    if not row:
        return {'requested': False, 'task_status': task['status'],
                'automatic_replay': False}
    return {'requested': True, 'request_id': str(row['id']),
            'run_id': str(row['run_id']), 'task_id': str(row['task_id']),
            'epoch': row['epoch'], 'requested_by': str(row['requested_by']),
            'reason': row['reason'], 'created_at': row['created_at'],
            'status': 'AWAITING_EXTERNAL_PROOF',
            'task_status': task['status'], 'automatic_replay': False}
