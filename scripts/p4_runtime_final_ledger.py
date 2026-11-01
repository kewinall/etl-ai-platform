"""One dedicated-role runtime final/ledger attempt; result stays UNKNOWN."""
import p4_final_ledger as final
import p4_runtime_schema as schema
import p4_runtime_secrets as private
import p4_runtime_stage_table as stage_table
import p4_runtime_staging as staging
from p4_runtime_customer_profile import CUSTOMER, DECIMAL
from p4_verifier_probe import IMAGE

WRITER_DIGEST = 'b55e0302133b94e1804b95ffe9889cd641937c4b64071a87199f2747d46f0c94'
VERIFIER_DIGEST = '9a20dfb3672e02c23b2cfe46d9b8452751f6128ed91b13d6716063aa41f0b0a2'
CUSTOMER_WRITER_DIGEST = 'd6424939c5d39154438439f1bf8d1387fa6ebdc58734351db22ef398f467a3c0'
CUSTOMER_VERIFIER_DIGEST = '6b3ec41d47606e3e40d4d338e4968a2fe3c237cede949c1e9bd739041916fd20'
DECIMAL_WRITER_DIGEST = '092c54e3bd6ee5917b97ce8bfd2ef8148eb3ae5864d17d435c47fd5a251c3b64'
DECIMAL_VERIFIER_DIGEST = '52c1e0a1ba572250601d078037269a5dd4a07ebeb07219d2532bc271ac92ebe3'


def publish_once(network, scope, reservation, pulse):
    """Write once, then independently read final rows and ledger as UNKNOWN.

    A caller must have persisted the publication attempt and repeated the
    started Host gate. Any failure requires reconciliation; this never retries.
    """
    if not callable(pulse):
        raise TypeError('P4 heartbeat callback missing')
    contract = final.validate(scope, reservation,
                              expected_stage='etl_ai_p4_stage')
    stage_table._lab_gate()
    staging._network(network)
    allowed_stage = schema.expected_stage_tables()
    if contract['staging_table'] not in allowed_stage:
        raise RuntimeError('P4 runtime staging attempt not in immutable catalog')
    schema.verify_grants(allowed_stage)
    customer = contract['profile'] == CUSTOMER
    decimal = contract['profile'] == DECIMAL
    writer_digest = DECIMAL_WRITER_DIGEST if decimal else CUSTOMER_WRITER_DIGEST if customer else WRITER_DIGEST
    verifier_digest = DECIMAL_VERIFIER_DIGEST if decimal else CUSTOMER_VERIFIER_DIGEST if customer else VERIFIER_DIGEST
    writer = final._fixed_source(
        'P4DecimalFinalWriter.java' if decimal else 'P4CustomerFinalWriter.java' if customer else 'P4RuntimeFinalWriter.java',
        writer_digest)
    verifier = final._fixed_source(
        'P4DecimalFinalVerifier.java' if decimal else 'P4CustomerFinalVerifier.java' if customer else 'P4RuntimeFinalVerifier.java',
        verifier_digest)
    pulse()
    password = private.read('runner')
    try:
        written = final._java(
            network, final.writer_container_name(contract['task_id']), writer,
            [contract['run_id'], contract['scope_key'], contract['staging_table']],
            'runner', password)
    finally:
        password = b''
    pulse()
    stage_table._lab_gate()
    staging._network(network)
    password = private.read('verifier')
    try:
        observed = final._java(
            network, final.writer_container_name(contract['task_id']) + '-verify',
            verifier, [contract['run_id'], contract['scope_key']],
            'verifier', password)
    finally:
        password = b''
    pulse()
    if observed != {'status': 'VERIFIED_COMMITTED',
                    'final_rows': contract['expected_rows'],
                    'ledger_rows': 1, 'read_only': True}:
        raise RuntimeError('P4 runtime final observation requires reconciliation')
    if written != {'status': 'COMMIT_ACKNOWLEDGED'} and not (
            isinstance(written, dict) and written.get('status') == 'PROGRAM_FAILED'):
        raise RuntimeError('P4 runtime writer reply inconsistent; reconcile')
    writer_ack = ('COMMIT_ACKNOWLEDGED' if written ==
                  {'status': 'COMMIT_ACKNOWLEDGED'} else 'UNKNOWN')
    evidence = {
        'profile': contract['profile'], 'project_id': contract['project_id'],
        'run_id': contract['run_id'], 'task_id': contract['task_id'],
        'epoch': contract['epoch'], 'intent_id': contract['intent_id'],
        'contract_digest': reservation['contract_digest'],
        'staging_evidence_digest': contract['staging_evidence_digest'],
        'batch_key': contract['batch_key'], 'scope_key': contract['scope_key'],
        'target_schema': contract['target_schema'],
        'target_table': contract['target_table'],
        'expected_rows': contract['expected_rows'],
        'final_rows': observed['final_rows'],
        'ledger_rows': observed['ledger_rows'], 'verdict': 'PASS',
        'read_only': observed['read_only'],
        'verifier_role': private.ROLES['verifier'],
        'verifier_image_sha256': IMAGE.removeprefix('sha256:'),
        'verifier_program_sha256': verifier_digest,
        'writer_ack': writer_ack, 'external_result': 'UNKNOWN',
        'automatic_replay': False,
    }
    return {'run_id': scope['run_id'], 'task_id': scope['task_id'],
            'epoch': scope['epoch'],
            'contract_digest': reservation['contract_digest'],
            'writer_ack': writer_ack, 'evidence': evidence,
            'independent_final_verification': 'PASS',
            'external_result': 'UNKNOWN', 'automatic_replay': False}
