import hashlib
import json
import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import p4_final_ledger as final


def bound():
    run, task, intent, project = (str(uuid4()) for _ in range(4))
    contract = {
        'profile': 'P4_RUN_SYNTHETIC_V1', 'project_id': project,
        'run_id': run, 'intent_id': intent, 'task_id': task, 'epoch': 1,
        'staging_schema': 'etl_ai_p4_trial',
        'staging_table': 'stg_' + UUID(run).hex,
        'target_schema': 'synthetic', 'target_table': 'copied',
        'batch_key': run, 'scope_key': 'a' * 64, 'expected_rows': 1,
        'staging_evidence_digest': 'b' * 64,
        'publication_plan_digest': 'c' * 64,
    }
    reservation = {
        'status': 'PUBLICATION_ATTEMPT_RESERVED', 'intent_id': intent,
        'run_id': run, 'task_id': task, 'epoch': 1,
        'scope_digest': contract['scope_key'], 'contract': contract,
        'contract_digest': hashlib.sha256(json.dumps(
            contract, sort_keys=True, separators=(',', ':'),
            ensure_ascii=False).encode()).hexdigest(),
        'final_write': False, 'automatic_replay': False,
        'external_result': 'UNKNOWN',
    }
    return {'run_id': run, 'task_id': task, 'epoch': 1,
            'staging_table': contract['staging_table'],
            'staging_evidence_digest': contract['staging_evidence_digest']}, reservation


def test_fixed_contract_accepts_only_bound_synthetic_scope():
    scope, reservation = bound()
    assert final.validate(scope, reservation) is reservation['contract']
    for key, value in (('target_schema', 'other'), ('expected_rows', 2),
                       ('batch_key', str(uuid4())),
                       ('staging_table', 'stg_' + '0' * 32)):
        altered = {**reservation, 'contract': {**reservation['contract'], key: value}}
        altered['contract_digest'] = hashlib.sha256(json.dumps(
            altered['contract'], sort_keys=True, separators=(',', ':'),
            ensure_ascii=False).encode()).hexdigest()
        with pytest.raises(RuntimeError, match='fixed scope'):
            final.validate(scope, altered)


def test_digest_or_reservation_tamper_fails_before_jdbc():
    scope, reservation = bound()
    for altered in ({**reservation, 'contract_digest': '0' * 64},
                    {**reservation, 'automatic_replay': True},
                    {**reservation, 'scope_digest': '0' * 64}):
        with pytest.raises(RuntimeError, match='fixed scope'):
            final.validate(scope, altered)
