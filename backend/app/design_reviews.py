"""S3 approves design semantics. Dataset/oracle execution approval belongs to S4."""
from uuid import UUID

from app import design_intent, design_versions
from app.contracts import DomainError, digest
from app.design_contract import Design, preview
from app.evaluation_runner import evaluator_digest


def snapshot(conn,project_id,job_id,revision,env,current,design_revision_id,evidence,requirements_snapshot):
    if evidence:
        raise DomainError(422,'DESIGN_EVIDENCE_SERVER_ONLY','S3 設計證據由平台產生，不能以文字附件代替。')
    if not design_revision_id:
        raise DomainError(409,'DESIGN_REQUIRED','請先保存並選擇設計版本。')
    design=design_versions.get(conn,project_id,job_id,UUID(str(design_revision_id)))
    if current['head_design_id']!=design['id'] or design_versions.binding_status(conn,design):
        raise DomainError(409,'DESIGN_CONTEXT_CHANGED','設計、需求或來源契約已改變，請保存目前設計後重新送審。')
    upstream=conn.execute('''SELECT r.*,a.id approval_id FROM review_items r
        JOIN approvals a ON a.review_id=r.id LEFT JOIN approval_invalidations i ON i.approval_id=a.id
        WHERE r.project_id=%s AND r.job_id=%s AND r.revision_id=%s AND r.environment_id=%s
        AND r.stage=2 AND r.status='APPROVED' AND i.approval_id IS NULL
        ORDER BY r.created_at DESC,r.id DESC LIMIT 1''',(project_id,job_id,revision['id'],env['id'])).fetchone()
    if not upstream:
        raise DomainError(409,'REQUIREMENTS_APPROVAL_REQUIRED','此環境尚無目前需求版本的有效 S2 核准。')
    base=requirements_snapshot(conn,project_id,job_id,revision['id'],env['id'],2,upstream['snapshot']['evidence'])
    if digest(base)!=upstream['fingerprint']:
        raise DomainError(409,'REQUIREMENTS_APPROVAL_STALE','S2 核准的環境或證據已改變，請先重新核對需求。')
    confirmed_intent=design_intent.current(conn,project_id,job_id,design)
    contracts={str(r['source_id']):{'revision_id':str(r['source_revision_id']),'contract':r['contract']}
               for r in conn.execute('''SELECT b.source_id,b.source_revision_id,r.contract FROM design_source_bindings b
                   JOIN source_revisions r ON r.id=b.source_revision_id WHERE b.design_revision_id=%s''',(design['id'],))}
    regenerated=preview(Design.model_validate(design['design']),contracts)
    if (digest(design['design'])!=design['design_digest'] or regenerated!=design['static_preview']
            or regenerated['preview_digest']!=design['preview_digest']):
        raise DomainError(409,'DESIGN_PREVIEW_CHANGED','設計預覽與目前引擎不一致，請保存新設計並重新核對。')
    return {**base,'stage':3,'evidence':[],
            'design_revision_id':str(design['id']),'design_digest':design['design_digest'],
            'preview_digest':design['preview_digest'],'preview_engine_digest':evaluator_digest(),
            'intent_digest':confirmed_intent['intent_digest'],
            'intent_confirmed_by':str(confirmed_intent['confirmed_by']),
            'upstream_approval_id':str(upstream['approval_id']),'upstream_fingerprint':upstream['fingerprint'],
            'execution_ready':False}


def context(conn,project_id,job_id,environment_id):
    from app import reviews, service
    current=service.job(conn,project_id,job_id)
    if environment_id is None:
        return {'ready':False,'blocking_reason':'ENVIRONMENT_REQUIRED'}
    if current['head_revision_id'] is None:
        return {'ready':False,'blocking_reason':'REQUIREMENTS_REQUIRED'}
    try:
        snap=reviews.snapshot(conn,project_id,job_id,current['head_revision_id'],environment_id,3,[],current['head_design_id'])
        return {'ready':True,'blocking_reason':None,'snapshot':snap,'fingerprint':digest(snap)}
    except DomainError as error:
        return {'ready':False,'blocking_reason':error.code,'details':error.details}
