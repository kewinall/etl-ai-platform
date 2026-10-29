"""Local operator only: stopped-container evidence, explicit abandonment, no replay."""
import json
import sys
from uuid import UUID

from app import service, source_intakes, uploads
from app.access import Actor, require_admin
from app.contracts import DomainError, digest
from app.db import connect
from app.events import emit
from app.queue import lock_control


def reconcile(attempt_id,epoch,reason,evidence,operator_id):
    if not isinstance(reason,str) or not 10<=len(reason.strip())<=1000:
        raise DomainError(422,'RECONCILIATION_REASON_REQUIRED','核對原因需為 10 至 1000 字元。')
    if not evidence or any(not isinstance(r,dict) or r.get('project')!='etl-ai-trial' or
        r.get('service')!='parser' or r.get('running') is not False or r.get('pid')!=0 or
        r.get('status') not in {'exited','dead'} or not r.get('container') for r in evidence):
        raise DomainError(409,'PARSER_STOP_NOT_PROVEN','必須先確認解析容器已停止。')
    with connect() as conn:
        require_admin(conn,Actor(operator_id))
        if not lock_control(conn)['paused']:
            raise DomainError(409,'DISPATCH_PAUSE_REQUIRED','核對前必須暫停派工。')
        attempt=conn.execute('SELECT * FROM parser_attempts WHERE id=%s AND epoch=%s FOR UPDATE',(attempt_id,epoch)).fetchone()
        if not attempt or attempt['status']!='UNKNOWN':
            raise DomainError(409,'PARSER_RECONCILIATION_CONFLICT','只可核對指定版本的失聯嘗試。')
        intake_mode=attempt['intake_id'] is not None
        get=source_intakes.get if intake_mode else uploads.get
        resource=get(conn,attempt['project_id'],attempt['intake_id'] if intake_mode else attempt['upload_id'])
        service.job(conn,resource['project_id'],resource['job_id'],lock=True)
        resource=get(conn,resource['project_id'],resource['id'],True)
        if resource['status']!='PARSING':
            raise DomainError(409,'PARSER_RECONCILIATION_CONFLICT','上傳狀態已變更。')
        conn.execute("UPDATE parser_attempts SET status='ABANDONED',finished_at=clock_timestamp() WHERE id=%s",(attempt_id,))
        conn.execute('UPDATE '+('source_intakes' if intake_mode else 'source_uploads')+" SET status='ABANDONED' WHERE id=%s",
                     (resource['id'],))
        details={'attempt_id':str(attempt_id),'epoch':epoch,'reason':reason.strip(),
                 'operator':'local_host','stopped_containers':evidence,'evidence_digest':digest(evidence),
                 'automatic_replay':False}
        if intake_mode:
            details['resource_type']='intake'
        emit(conn,operator_id,resource['project_id'],'parser_reconciled',resource['id'],
             details,recipients=[resource['created_by']])
        return {'status':'ABANDONED','upload_status':'ABANDONED','automatic_replay':False,'dispatch_paused':True}


if __name__=='__main__':
    data=json.loads(sys.stdin.read(65537))
    print(json.dumps(reconcile(UUID(data['attempt_id']),int(data['epoch']),data['reason'],data['evidence'],UUID(data['operator_id']))))
