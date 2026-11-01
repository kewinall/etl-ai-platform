"""Fixed two-row P0 customer profile cannot be confused with the old writer."""
import sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from app.contracts import digest
from app.p3_fixed_drafts import fixed_append_draft
from app.p4_staging_bind import RUNTIME_STAGING_SCHEMA, bind_staging
from test_p4_p0_customer_bind import customer_case

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import p4_runtime_customer_profile as customer_profile
import p4_runtime_schema as schema
import p4_runtime_stage_table as stage
import p4_runtime_staging as staging


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_customer_runtime_stage_profile_is_bound_to_p0_source_and_target(fmt):
    compiled, source = customer_case(fmt)
    node = compiled['nodes'][0]
    candidate, manifest = fixed_append_draft(compiled, {node['id']: source})
    run_id, task_id, intent_id = (uuid4() for _ in range(3))
    hpl, bound = bind_staging(compiled, {node['id']: source}, candidate,
                              manifest, run_id,
                              staging_schema=RUNTIME_STAGING_SCHEMA)
    scope = {'run_id': str(run_id), 'task_id': str(task_id), 'epoch': 1,
             'staging_schema': schema.STAGE, 'staging_table': bound['staging_table'],
             'staging_manifest_digest': bound['manifest_digest'],
             'bound_hpl_sha256': bound['bound_hpl_sha256']}
    envelope = {'run_id': str(run_id), 'task_id': str(task_id),
                'intent_id': str(intent_id), 'epoch': 1, 'manifest': bound}
    members = {'bound.hpl': hpl}
    assert customer_profile.profile(bound) == customer_profile.CUSTOMER
    assert stage._destination(scope, envelope, members) == bound['staging_table']
    assert schema.stage_tables_from_rows([{
        'run_id': str(run_id), 'manifest': bound,
        'manifest_digest': bound['manifest_digest'],
        'plan_schema': schema.STAGE}]) == {bound['staging_table']}
    assert staging.CUSTOMER_VERIFIER_DIGEST == sha256(
        staging.CUSTOMER_VERIFIER_SOURCE.read_bytes()).hexdigest()
    for change in ({'source_bindings': [{**bound['source_bindings'][0],
                    'source_row_count': 4}]},
                   {'target_spec': {**bound['target_spec'], 'table_name': 'other'}},
                   {'staging_columns': stage.EXPECTED_COLUMNS}):
        altered = deepcopy(bound)
        altered.update(change)
        altered['manifest_digest'] = digest({
            key: value for key, value in altered.items()
            if key != 'manifest_digest'})
        with pytest.raises((RuntimeError, ValueError)):
            stage._destination({**scope,
                'staging_manifest_digest': altered['manifest_digest']},
                {**envelope, 'manifest': altered}, members)
