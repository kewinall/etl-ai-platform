"""S4 human review of immutable candidate, oracle and connection evidence.

This approval is a prerequisite for a future one-time execution grant; it
never authorizes dispatch by itself.
"""
from uuid import UUID

from app import evaluation_receipts, p3_candidates, testsets
from app.contracts import DomainError, digest


def snapshot(conn, project_id, job_id, revision, env, evidence, context):
    if evidence:
        raise DomainError(422, 'EXECUTION_EVIDENCE_SERVER_ONLY',
                          'S4 證據由平台核對，不能以文字附件代替。')
    if not context or any(not context.get(key) for key in
                          ('candidate_id', 'evaluation_receipt_id', 'connection_id')):
        raise DomainError(409, 'EXECUTION_CONTEXT_REQUIRED',
                          '請選擇候選產物、樣本驗證與已啟用連線。')
    ids = {key: UUID(str(context[key])) for key in
           ('candidate_id', 'evaluation_receipt_id', 'connection_id')}
    candidate = conn.execute('''SELECT * FROM generated_candidates
        WHERE project_id=%s AND job_id=%s AND environment_id=%s AND id=%s''',
        (project_id, job_id, env['id'], ids['candidate_id'])).fetchone()
    if not candidate:
        raise DomainError(404, 'CANDIDATE_NOT_FOUND', '找不到此環境的候選產物。')
    candidate_state = p3_candidates.status(conn, candidate)
    if not candidate_state['basis_current']:
        raise DomainError(409, 'CANDIDATE_BASIS_CHANGED',
                          '候選產物的設計、來源或 S3 核准已改變。',
                          reason=candidate_state['blocking_reason'])
    if candidate['requirement_revision_id'] != revision['id']:
        raise DomainError(409, 'CANDIDATE_REVISION_CHANGED',
                          '候選產物與目前需求修訂不一致。')

    receipt = evaluation_receipts.get(conn, project_id, job_id,
                                      ids['evaluation_receipt_id'])
    if receipt['environment_id'] != env['id']:
        raise DomainError(404, 'EVALUATION_NOT_FOUND', '找不到此環境的樣本驗證。')
    reasons = evaluation_receipts.blocking_reasons(conn, receipt)
    testset = testsets.get(conn, project_id, job_id,
                           receipt['testset_revision_id'])
    state = testsets.context(conn, project_id, job_id, testset['id'], env['id'])
    if (reasons or state['latest_evaluation_id'] != receipt['id']
            or state['evaluation_status'] != 'PASS'
            or testset['design_revision_id'] != candidate['design_revision_id']):
        raise DomainError(409, 'EVALUATION_CONTEXT_CHANGED',
                          '樣本驗證、預期答案或候選設計已改變。', reasons=reasons)
    confirmation = state['confirmation']
    if not confirmation or confirmation['id'] != receipt['oracle_confirmation_id']:
        raise DomainError(409, 'ORACLE_CONFIRMATION_CHANGED',
                          '預期答案的人工確認已改變。')

    connection = conn.execute('''SELECT id,connection_ref,engine,endpoint_host,
        endpoint_port,database_name,credential_state,verified_at,version
        FROM environment_connections
        WHERE project_id=%s AND environment_id=%s AND id=%s FOR SHARE''',
        (project_id, env['id'], ids['connection_id'])).fetchone()
    if not connection:
        raise DomainError(404, 'CONNECTION_NOT_FOUND', '找不到此環境的連線。')
    if connection['credential_state'] != 'ACTIVE' or not connection['verified_at']:
        raise DomainError(409, 'CONNECTION_NOT_ACTIVE', '連線尚未完成驗證啟用。')
    if env['mode'] != 'TRIAL' or connection['engine'] != 'VERTICA':
        raise DomainError(409, 'EXECUTION_MODE_NOT_READY',
                          '此執行環境尚未具備受控連線能力。')

    return {
        'project_id': str(project_id), 'job_id': str(job_id),
        'revision_id': str(revision['id']), 'revision_digest': revision['digest'],
        'environment_id': str(env['id']),
        'environment_digest': digest({'id': str(env['id']), 'name': env['name'],
                                      'mode': env['mode']}),
        'mode': env['mode'], 'stage': 4, 'evidence': [],
        'design_revision_id': str(candidate['design_revision_id']),
        'design_digest': candidate['design_digest'],
        'upstream_approval_id': str(candidate['approval_id']),
        'upstream_fingerprint': candidate['approval_fingerprint'],
        'candidate_id': str(candidate['id']),
        'candidate_hpl_sha256': candidate['hpl_sha256'],
        'candidate_manifest_digest': candidate['manifest_digest'],
        'candidate_plan_digest': candidate['plan_digest'],
        'dataset_digest': candidate['dataset_digest'],
        'testset_revision_id': str(testset['id']),
        'testset_digest': testset['digest'],
        'oracle_confirmation_id': str(confirmation['id']),
        'oracle_fingerprint': confirmation['fingerprint'],
        'evaluation_receipt_id': str(receipt['id']),
        'evaluation_digest': receipt['digest'],
        'connection_id': str(connection['id']),
        'connection_ref': connection['connection_ref'],
        'connection_version': connection['version'],
        'connection_verified_at': connection['verified_at'].isoformat(),
        'connection_target_digest': digest({key: connection[key] for key in
            ('engine', 'endpoint_host', 'endpoint_port', 'database_name')}),
        'execution_ready': False,
    }


def context(conn, project_id, job_id, revision_id, environment_id,
            candidate_id, evaluation_receipt_id, connection_id):
    from app import reviews
    try:
        snap = reviews.snapshot(conn, project_id, job_id, revision_id,
                                environment_id, 4, [], execution_context={
                                    'candidate_id': candidate_id,
                                    'evaluation_receipt_id': evaluation_receipt_id,
                                    'connection_id': connection_id})
        return {'ready': True, 'blocking_reason': None,
                'snapshot': snap, 'fingerprint': digest(snap)}
    except DomainError as error:
        return {'ready': False, 'blocking_reason': error.code,
                'details': error.details}
