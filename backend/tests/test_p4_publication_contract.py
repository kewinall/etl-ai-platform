"""The synthetic final writer receives only a pinned, verified P4 batch."""
from copy import deepcopy
from uuid import uuid4

import pytest
from app.contracts import DomainError, digest
from app.design_contract import Target
from app.p4_publication_contract import publication_contract, synthetic_contract
from app.p4_staging_verification import (
    CUSTOMER_PROFILE,
    CUSTOMER_PROGRAM_SHA256,
    IMAGE_SHA256,
    PROFILE,
    PROGRAM_SHA256,
    RUNTIME_PROGRAM_SHA256,
)


def sample():
    run_id, intent_id, task_id, project_id = (str(uuid4()) for _ in range(4))
    target = Target.model_validate({
        'connection_ref': 'trial', 'schema_name': 'synthetic',
        'table_name': 'copied', 'fields': [
            {'name': 'id', 'type': 'STRING'},
            {'name': 'amount', 'type': 'DECIMAL', 'precision': 18, 'scale': 2}],
    }).model_dump()
    scope = {'engine': 'VERTICA', 'host': 'vertica-lab', 'port': 5433,
             'database': 'AIServer', 'schema': 'synthetic', 'table': 'copied',
             'business_date': '2026-10-31', 'batch_code': 'SYNTHETIC'}
    snapshot = {'scope': scope, 'target_spec': target,
                'staging_schema': 'etl_ai_p4_trial',
                'candidate_hpl_sha256': 'a' * 64,
                'candidate_manifest_digest': 'b' * 64}
    plan = {'run_id': run_id, 'intent_id': intent_id, 'project_id': project_id,
            'snapshot': snapshot,
            'scope_digest': digest(scope), 'snapshot_digest': digest(snapshot)}
    manifest = {'run_id': run_id, 'staging_schema': 'etl_ai_p4_trial',
                'staging_table': 'stg_' + run_id.replace('-', ''),
                'staging_columns': [
                    {'position': 1, 'stream_name': 'id', 'staging_column': 'c0001'},
                    {'position': 2, 'stream_name': 'amount', 'staging_column': 'c0002'}],
                'bound_hpl_sha256': 'c' * 64,
                'candidate_hpl_sha256': 'a' * 64,
                'candidate_manifest_digest': 'b' * 64,
                'target_digest': digest(target),
                'staging_only': True, 'final_write_authorized': False}
    manifest['manifest_digest'] = digest(manifest)
    attempt = {'run_id': run_id, 'intent_id': intent_id,
               'project_id': project_id,
               'staging_manifest': manifest,
               'staging_manifest_digest': manifest['manifest_digest'],
               'bound_hpl_sha256': manifest['bound_hpl_sha256']}
    evidence = {'profile': PROFILE, 'run_id': run_id, 'task_id': task_id,
                'epoch': 1, 'intent_id': intent_id,
                'staging_manifest_digest': manifest['manifest_digest'],
                'bound_hpl_sha256': manifest['bound_hpl_sha256'],
                'staging_table': manifest['staging_table'],
                'hop_output_rows': 1, 'verifier_rows': 1,
                'value_oracle': 'PASS', 'read_only': True, 'final_write': False,
                'verifier_role': 'etl_ai_p0_verifier',
                'verifier_image_sha256': IMAGE_SHA256,
                'verifier_program_sha256': PROGRAM_SHA256}
    verification = {'run_id': run_id, 'intent_id': intent_id,
                    'project_id': project_id,
                    'task_id': task_id, 'epoch': 1, 'verdict': 'PASS',
                    'verifier_profile': PROFILE,
                    'verifier_image_sha256': IMAGE_SHA256,
                    'verifier_program_sha256': PROGRAM_SHA256,
                    'staging_manifest_digest': manifest['manifest_digest'],
                    'bound_hpl_sha256': manifest['bound_hpl_sha256'],
                    'verifier_rows': 1, 'evidence': evidence,
                    'evidence_digest': digest(evidence)}
    return plan, attempt, verification


def test_verified_synthetic_contract_pins_one_batch():
    plan, attempt, verification = sample()
    result = synthetic_contract(plan, attempt, verification)
    assert result['run_id'] == result['batch_key'] == plan['run_id']
    assert result['scope_key'] == plan['scope_digest']
    assert result['expected_rows'] == 1
    assert result['staging_table'] == attempt['staging_manifest']['staging_table']
    assert 'password' not in result and 'credential' not in result


def runtime_sample():
    plan, attempt, verification = sample()
    target = plan['snapshot']['target_spec']
    target['schema_name'] = 'etl_ai_p4_synthetic'
    plan['snapshot']['scope']['schema'] = 'etl_ai_p4_synthetic'
    plan['snapshot']['staging_schema'] = 'etl_ai_p4_stage'
    plan['scope_digest'] = digest(plan['snapshot']['scope'])
    plan['snapshot_digest'] = digest(plan['snapshot'])
    manifest = attempt['staging_manifest']
    manifest['staging_schema'] = 'etl_ai_p4_stage'
    manifest['target_digest'] = digest(target)
    manifest['manifest_digest'] = digest({key: value for key, value in
                                          manifest.items() if key != 'manifest_digest'})
    attempt['staging_manifest_digest'] = manifest['manifest_digest']
    facts = verification['evidence']
    facts['staging_manifest_digest'] = manifest['manifest_digest']
    facts['verifier_role'] = 'etl_ai_trial_verifier'
    facts['verifier_program_sha256'] = RUNTIME_PROGRAM_SHA256
    verification['staging_manifest_digest'] = manifest['manifest_digest']
    verification['verifier_program_sha256'] = RUNTIME_PROGRAM_SHA256
    verification['evidence_digest'] = digest(facts)
    return plan, attempt, verification


def test_runtime_contract_pins_dedicated_stage_and_target():
    plan, attempt, verification = runtime_sample()
    result = synthetic_contract(plan, attempt, verification)
    assert result['staging_schema'] == 'etl_ai_p4_stage'
    assert result['target_schema'] == 'etl_ai_p4_synthetic'
    assert result['target_table'] == 'copied'
    assert result['scope_key'] == plan['scope_digest']
    assert result['staging_evidence_digest'] == verification['evidence_digest']


def customer_sample():
    plan, attempt, verification = runtime_sample()
    target = Target.model_validate({
        'connection_ref': 'aiserver_trial',
        'schema_name': 'etl_ai_p4_customer', 'table_name': 'region_counts',
        'fields': [{'name': 'region', 'type': 'STRING', 'nullable': False},
                   {'name': 'n_customers', 'type': 'INT64', 'nullable': False}],
    }).model_dump()
    bindings = [{'source_row_count': 5, 'source_sha256':
                 '47e92cd7ef5f51774e1eb11006e654dcf98505495495334c8b1f59252d6659af'}]
    snapshot = plan['snapshot']
    snapshot['target_spec'] = target
    snapshot['source_bindings'] = bindings
    snapshot['scope']['schema'] = 'etl_ai_p4_customer'
    snapshot['scope']['table'] = 'region_counts'
    plan['scope_digest'] = digest(snapshot['scope'])
    plan['snapshot_digest'] = digest(snapshot)
    manifest = attempt['staging_manifest']
    manifest['staging_columns'] = [
        {'position': 1, 'stream_name': 'region', 'staging_column': 'c0001'},
        {'position': 2, 'stream_name': 'n_customers', 'staging_column': 'c0002'}]
    manifest['target_spec'] = target
    manifest['source_bindings'] = bindings
    manifest['target_digest'] = digest(target)
    manifest['manifest_digest'] = digest({
        key: value for key, value in manifest.items() if key != 'manifest_digest'})
    attempt['staging_manifest_digest'] = manifest['manifest_digest']
    facts = verification['evidence']
    facts['profile'] = CUSTOMER_PROFILE
    facts['staging_manifest_digest'] = manifest['manifest_digest']
    facts['hop_output_rows'] = facts['verifier_rows'] = 2
    facts['verifier_program_sha256'] = CUSTOMER_PROGRAM_SHA256
    verification['verifier_profile'] = CUSTOMER_PROFILE
    verification['verifier_rows'] = 2
    verification['staging_manifest_digest'] = manifest['manifest_digest']
    verification['verifier_program_sha256'] = CUSTOMER_PROGRAM_SHA256
    verification['evidence_digest'] = digest(facts)
    return plan, attempt, verification


def test_customer_contract_pins_two_rows_and_source():
    plan, attempt, verification = customer_sample()
    contract = publication_contract(plan, attempt, verification)
    assert contract['profile'] == CUSTOMER_PROFILE
    assert contract['expected_rows'] == 2
    assert (contract['target_schema'], contract['target_table']) == (
        'etl_ai_p4_customer', 'region_counts')
    with pytest.raises(DomainError):
        synthetic_contract(plan, attempt, verification)


@pytest.mark.parametrize('change', ['source', 'manifest', 'oracle', 'target',
                                    'stage', 'row_count'])
def test_customer_contract_rejects_changed_basis(change):
    plan, attempt, verification = deepcopy(customer_sample())
    if change == 'source':
        plan['snapshot']['source_bindings'][0]['source_sha256'] = '0' * 64
        plan['snapshot_digest'] = digest(plan['snapshot'])
    elif change == 'manifest':
        attempt['staging_manifest']['source_bindings'][0]['source_row_count'] = 4
        attempt['staging_manifest']['manifest_digest'] = digest({
            key: value for key, value in attempt['staging_manifest'].items()
            if key != 'manifest_digest'})
        attempt['staging_manifest_digest'] = attempt['staging_manifest']['manifest_digest']
    elif change == 'oracle':
        verification['evidence']['verifier_program_sha256'] = '0' * 64
        verification['evidence_digest'] = digest(verification['evidence'])
    elif change == 'target':
        plan['snapshot']['target_spec']['table_name'] = 'other'
        plan['snapshot_digest'] = digest(plan['snapshot'])
    elif change == 'stage':
        plan['snapshot']['staging_schema'] = 'etl_ai_p4_trial'
        plan['snapshot_digest'] = digest(plan['snapshot'])
    else:
        verification['verifier_rows'] = 1
    with pytest.raises(DomainError) as error:
        publication_contract(plan, attempt, verification)
    assert error.value.code == 'P4_PUBLICATION_CONTRACT_INVALID'


@pytest.mark.parametrize('change', ['p0_role', 'p0_target', 'other_stage',
                                    'stored_program', 'stored_image'])
def test_runtime_contract_rejects_mixed_identity_and_destination(change):
    plan, attempt, verification = deepcopy(runtime_sample())
    if change == 'p0_role':
        verification['evidence']['verifier_role'] = 'etl_ai_p0_verifier'
        verification['evidence']['verifier_program_sha256'] = PROGRAM_SHA256
        verification['evidence_digest'] = digest(verification['evidence'])
        verification['verifier_program_sha256'] = PROGRAM_SHA256
    elif change == 'p0_target':
        plan['snapshot']['target_spec']['schema_name'] = 'synthetic'
        plan['snapshot']['scope']['schema'] = 'synthetic'
        plan['scope_digest'] = digest(plan['snapshot']['scope'])
        plan['snapshot_digest'] = digest(plan['snapshot'])
        attempt['staging_manifest']['target_digest'] = digest(
            plan['snapshot']['target_spec'])
        attempt['staging_manifest']['manifest_digest'] = digest({
            key: value for key, value in attempt['staging_manifest'].items()
            if key != 'manifest_digest'})
        attempt['staging_manifest_digest'] = attempt['staging_manifest']['manifest_digest']
        verification['staging_manifest_digest'] = attempt['staging_manifest_digest']
        verification['evidence']['staging_manifest_digest'] = attempt['staging_manifest_digest']
        verification['evidence_digest'] = digest(verification['evidence'])
    elif change == 'other_stage':
        attempt['staging_manifest']['staging_schema'] = 'etl_ai_p4_trial'
    elif change == 'stored_program':
        verification['verifier_program_sha256'] = PROGRAM_SHA256
    else:
        verification['verifier_image_sha256'] = '0' * 64
    with pytest.raises(DomainError) as error:
        synthetic_contract(plan, attempt, verification)
    assert error.value.code == 'P4_PUBLICATION_CONTRACT_INVALID'


@pytest.mark.parametrize('change', [
    'different_scope', 'different_target', 'different_stage',
    'different_candidate', 'different_receipt', 'missing_oracle',
    'wrong_profile', 'wrong_rows', 'extra_evidence', 'other_intent',
    'other_project',
])
def test_changed_basis_is_rejected(change):
    plan, attempt, verification = deepcopy(sample())
    if change == 'different_scope':
        plan['snapshot']['scope']['table'] = 'alias'
    elif change == 'different_target':
        plan['snapshot']['target_spec']['table_name'] = 'other'
    elif change == 'different_stage':
        attempt['staging_manifest']['staging_table'] = 'stg_' + uuid4().hex
    elif change == 'different_candidate':
        plan['snapshot']['candidate_hpl_sha256'] = 'f' * 64
        plan['snapshot_digest'] = digest(plan['snapshot'])
    elif change == 'different_receipt':
        verification['evidence']['staging_table'] = 'stg_' + uuid4().hex
    elif change == 'missing_oracle':
        verification['evidence']['value_oracle'] = 'FAIL'
    elif change == 'wrong_profile':
        verification['verifier_profile'] = 'UNREVIEWED'
    elif change == 'wrong_rows':
        verification['verifier_rows'] = 2
    elif change == 'extra_evidence':
        verification['evidence']['unexpected'] = 'ignored'
    elif change == 'other_intent':
        attempt['intent_id'] = str(uuid4())
    elif change == 'other_project':
        verification['project_id'] = str(uuid4())
    with pytest.raises(DomainError) as error:
        synthetic_contract(plan, attempt, verification)
    assert error.value.code == 'P4_PUBLICATION_CONTRACT_INVALID'
