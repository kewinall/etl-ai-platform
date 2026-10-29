"""Human confirmation of the exact saved design and aggregate meanings."""
from uuid import uuid4

from psycopg.types.json import Jsonb

from app import design_versions, service
from app.contracts import DomainError, digest
from app.events import emit


def checklist(design):
    return [{'rule_id':rule['id'],'output':metric['output']['name'],
             'operation':metric['op'],'source':metric.get('source')}
            for rule in design['rules'] if rule['op']=='AGGREGATE'
            for metric in rule['metrics']]


def get(conn,project_id,job_id,design_revision_id):
    return conn.execute('''SELECT * FROM design_intent_confirmations
        WHERE project_id=%s AND job_id=%s AND design_revision_id=%s''',
        (project_id,job_id,design_revision_id)).fetchone()


def confirm(conn,actor,project_id,job_id,design_revision_id,etag,payload):
    job=service.job(conn,project_id,job_id,lock=True)
    if etag is None:
        raise DomainError(428,'IF_MATCH_REQUIRED','確認設計語意必須附帶目前版本。')
    if etag!=f'"{job["design_version"]}"' or job['head_design_id']!=design_revision_id:
        raise DomainError(409,'DESIGN_CONTEXT_CHANGED','設計已改變，請重新核對目前版本。')
    design=design_versions.get(conn,project_id,job_id,design_revision_id)
    if design_versions.binding_status(conn,design):
        raise DomainError(409,'DESIGN_CONTEXT_CHANGED','需求或來源契約已改變，請先更新設計。')
    if payload['design_digest']!=design['design_digest']:
        raise DomainError(409,'DESIGN_CONTEXT_CHANGED','設計指紋不符，請重新核對。')
    expected=checklist(design['design'])
    choices=payload['metrics']
    if len(choices)!=len(expected) or any(
        choice['rule_id']!=item['rule_id'] or choice['output']!=item['output']
        or choice['meaning']!=item['operation'] for choice,item in zip(choices,expected,strict=True)
    ):
        raise DomainError(409,'DESIGN_INTENT_MISMATCH',
                          '計數或彙總語意與已保存的設計不一致，請核對每個項目。')
    if get(conn,project_id,job_id,design_revision_id):
        raise DomainError(409,'DESIGN_INTENT_ALREADY_CONFIRMED','此設計版本已完成語意確認。')
    intent={'design_revision_id':str(design_revision_id),'design_digest':design['design_digest'],
            'metrics':expected,'confirmed':True}
    row=conn.execute('''INSERT INTO design_intent_confirmations
        (id,project_id,job_id,design_revision_id,design_digest,intent,intent_digest,confirmed_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,job_id,design_revision_id,design['design_digest'],
         Jsonb(intent),digest(intent),actor.id)).fetchone()
    emit(conn,actor.id,project_id,'design_intent_confirmed',row['id'],
         {'design_revision_id':str(design_revision_id),'intent_digest':row['intent_digest']})
    return row,201


def current(conn,project_id,job_id,design):
    row=get(conn,project_id,job_id,design['id'])
    if not row:
        raise DomainError(409,'DESIGN_INTENT_REQUIRED',
                          '請先人工確認目前設計的轉換與計數語意。')
    expected={'design_revision_id':str(design['id']),'design_digest':design['design_digest'],
              'metrics':checklist(design['design']),'confirmed':True}
    if row['design_digest']!=design['design_digest'] or row['intent']!=expected or row['intent_digest']!=digest(expected):
        raise DomainError(409,'DESIGN_INTENT_CHANGED','設計語意確認與目前版本不一致。')
    return row
