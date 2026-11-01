"""The P0 four-column decimal profile is fixed to original source bytes."""
import sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from app.contracts import DomainError, digest
from app.p3_fixed_drafts import fixed_append_draft
from app.p4_staging_bind import RUNTIME_STAGING_SCHEMA, bind_staging
from app.p4_staging_verification import (
    DECIMAL_PROFILE,
    DECIMAL_PROGRAM_SHA256,
    IMAGE_SHA256,
    _profile_matches_manifest,
    validate,
)
from test_p4_p0_decimal_bind import decimal_case

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import p4_runtime_customer_profile as profiles
import p4_runtime_schema as schema
import p4_runtime_stage_table as stage
import p4_runtime_staging as staging
from test_p4_api_run_vertica import FixtureGate


def test_decimal_isolated_gate_accepts_only_pinned_fixture_schema():
    assert FixtureGate('isolated-db', 'p4_decimal_stage').schema_name == (
        'p4_decimal_stage')
    with pytest.raises(ValueError, match='fixture schema invalid'):
        FixtureGate('isolated-db', 'public')


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_decimal_profile_binds_original_source_stage_and_verifier(fmt):
    compiled, source = decimal_case(fmt)
    node = compiled['nodes'][0]
    candidate, manifest = fixed_append_draft(compiled, {node['id']: source})
    run_id, task_id, intent_id = (uuid4() for _ in range(3))
    hpl, bound = bind_staging(compiled, {node['id']: source}, candidate,
                              manifest, run_id,
                              staging_schema=RUNTIME_STAGING_SCHEMA)
    scope = {'run_id': str(run_id), 'task_id': str(task_id), 'epoch': 1,
             'staging_schema': schema.STAGE,
             'staging_table': bound['staging_table'],
             'staging_manifest_digest': bound['manifest_digest'],
             'bound_hpl_sha256': bound['bound_hpl_sha256']}
    envelope = {'run_id': str(run_id), 'task_id': str(task_id),
                'intent_id': str(intent_id), 'epoch': 1,
                'manifest': bound}
    assert profiles.profile(bound) == profiles.DECIMAL
    assert stage._destination(scope, envelope,
                              {'bound.hpl': hpl}) == bound['staging_table']
    audit = {'run_id': str(run_id), 'manifest': bound,
             'manifest_digest': bound['manifest_digest'],
             'plan_schema': schema.STAGE}
    assert schema.stage_tables_from_rows([audit], profiles=True) == {
        bound['staging_table']: profiles.DECIMAL}
    assert staging.DECIMAL_VERIFIER_DIGEST == DECIMAL_PROGRAM_SHA256
    assert DECIMAL_PROGRAM_SHA256 == sha256(
        staging.DECIMAL_VERIFIER_SOURCE.read_bytes()).hexdigest()

    evidence = {'profile': DECIMAL_PROFILE, 'run_id': str(run_id),
                'task_id': str(task_id), 'epoch': 1,
                'intent_id': str(intent_id),
                'staging_manifest_digest': bound['manifest_digest'],
                'bound_hpl_sha256': bound['bound_hpl_sha256'],
                'staging_table': bound['staging_table'],
                'hop_output_rows': 5, 'verifier_rows': 5,
                'value_oracle': 'PASS', 'read_only': True,
                'final_write': False, 'verifier_role': 'etl_ai_trial_verifier',
                'verifier_image_sha256': IMAGE_SHA256,
                'verifier_program_sha256': DECIMAL_PROGRAM_SHA256}
    assert validate(evidence, task_id, 1, schema.STAGE) == evidence
    assert _profile_matches_manifest(evidence, bound, schema.STAGE)
    for changed in ({'verifier_rows': 4}, {'read_only': False},
                    {'verifier_program_sha256': staging.CUSTOMER_VERIFIER_DIGEST}):
        with pytest.raises(DomainError):
            validate({**evidence, **changed}, task_id, 1, schema.STAGE)
    for changed in ({'source_bindings': [{**bound['source_bindings'][0],
                    'source_row_count': 4}]},
                   {'source_bindings': [{**bound['source_bindings'][0],
                    'source_sha256': '0' * 64}]},
                   {'target_spec': {**bound['target_spec'],
                                    'table_name': 'other'}}):
        altered = deepcopy(bound)
        altered.update(changed)
        altered['manifest_digest'] = digest({
            key: value for key, value in altered.items()
            if key != 'manifest_digest'})
        assert not _profile_matches_manifest(evidence, altered, schema.STAGE)
        with pytest.raises((RuntimeError, ValueError)):
            stage._destination({**scope,
                'staging_manifest_digest': altered['manifest_digest']},
                {**envelope, 'manifest': altered}, {'bound.hpl': hpl})
