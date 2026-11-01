"""Dedicated runtime final boundary cannot use the P0 writer or verifier."""
import hashlib
import json
import sys
from pathlib import Path
from uuid import UUID

import pytest
from app import p4_final_verification as receipt
from app.contracts import DomainError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import p4_runtime_final_ledger as runtime
from test_p4_final_ledger import bound


def runtime_bound():
    scope, reservation = bound()
    contract = reservation['contract']
    scope['staging_schema'] = contract['staging_schema'] = 'etl_ai_p4_stage'
    contract['target_schema'] = 'etl_ai_p4_synthetic'
    reservation['contract_digest'] = hashlib.sha256(json.dumps(
        contract, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    return scope, reservation


def customer_bound():
    scope, reservation = runtime_bound()
    contract = reservation['contract']
    contract.update(profile='P4_RUN_CUSTOMER_COUNT_V1',
                    target_schema='etl_ai_p4_customer',
                    target_table='region_counts', expected_rows=2)
    reservation['contract_digest'] = hashlib.sha256(json.dumps(
        contract, sort_keys=True, separators=(',', ':'),
        ensure_ascii=False).encode()).hexdigest()
    return scope, reservation


def test_customer_final_uses_distinct_writer_verifier_and_two_row_oracle(monkeypatch):
    scope, reservation = customer_bound()
    calls = []
    monkeypatch.setattr(runtime.stage_table, '_lab_gate', lambda: None)
    monkeypatch.setattr(runtime.staging, '_network', lambda _name: None)
    monkeypatch.setattr(runtime.schema, 'expected_stage_tables', lambda: {
        scope['staging_table']})
    monkeypatch.setattr(runtime.schema, 'verify_grants', lambda _tables: None)
    monkeypatch.setattr(runtime.private, 'read', lambda _role: b'customer-private-role')

    def java(_network, _name, source, _args, role, _password):
        calls.append((source.name, role))
        if role == 'runner':
            return {'status': 'COMMIT_ACKNOWLEDGED'}
        return {'status': 'VERIFIED_COMMITTED', 'final_rows': 2,
                'ledger_rows': 1, 'read_only': True}

    monkeypatch.setattr(runtime.final, '_java', java)
    result = runtime.publish_once('etl-ai-p4-test', scope, reservation, lambda: None)
    assert calls == [('P4CustomerFinalWriter.java', 'runner'),
                     ('P4CustomerFinalVerifier.java', 'verifier')]
    assert result['evidence']['final_rows'] == 2
    assert result['evidence']['verifier_program_sha256'] == (
        runtime.CUSTOMER_VERIFIER_DIGEST)
    assert receipt.validate(result['evidence'], UUID(scope['task_id']),
                            scope['epoch']) == result['evidence']
    with pytest.raises(DomainError):
        receipt.validate({**result['evidence'], 'final_rows': 1},
                         UUID(scope['task_id']), scope['epoch'])


def test_runtime_final_writer_uses_only_dedicated_roles(monkeypatch):
    scope, reservation = runtime_bound()
    with pytest.raises(RuntimeError, match='fixed scope'):
        runtime.final.validate(scope, reservation)
    roles, calls, pulses = [], [], []
    monkeypatch.setattr(runtime.stage_table, '_lab_gate', lambda: None)
    monkeypatch.setattr(runtime.staging, '_network', lambda _name: None)
    monkeypatch.setattr(runtime.schema, 'expected_stage_tables', lambda: {
        scope['staging_table']})
    monkeypatch.setattr(runtime.schema, 'verify_grants', lambda _tables: None)
    monkeypatch.setattr(runtime.private, 'read', lambda role: (
        roles.append(role) or b'synthetic-private-role'))

    def java(_network, _name, source, args, role, password):
        assert password == b'synthetic-private-role'
        assert 'Runtime' in source.name and role in {'runner', 'verifier'}
        calls.append((source.name, args, role))
        if role == 'runner':
            return {'status': 'COMMIT_ACKNOWLEDGED'}
        return {'status': 'VERIFIED_COMMITTED', 'final_rows': 1,
                'ledger_rows': 1, 'read_only': True}

    monkeypatch.setattr(runtime.final, '_java', java)
    result = runtime.publish_once('etl-ai-p4-test', scope, reservation,
                                  lambda: pulses.append(True))
    assert roles == ['runner', 'verifier'] and len(calls) == 2
    assert calls[0][0] == 'P4RuntimeFinalWriter.java'
    assert calls[1][0] == 'P4RuntimeFinalVerifier.java'
    assert len(pulses) == 3
    assert result['external_result'] == 'UNKNOWN'
    assert result['automatic_replay'] is False
    assert result['evidence']['verifier_role'] == 'etl_ai_trial_verifier'
    assert result['evidence']['target_schema'] == 'etl_ai_p4_synthetic'
    assert receipt.validate(result['evidence'], UUID(scope['task_id']),
                            scope['epoch']) == result['evidence']
    with pytest.raises(DomainError):
        receipt.validate({**result['evidence'], 'verifier_role': 'etl_ai_p0_verifier'},
                         UUID(scope['task_id']), scope['epoch'])


def test_runtime_final_writer_never_treats_absence_as_success(monkeypatch):
    scope, reservation = runtime_bound()
    monkeypatch.setattr(runtime.stage_table, '_lab_gate', lambda: None)
    monkeypatch.setattr(runtime.staging, '_network', lambda _name: None)
    monkeypatch.setattr(runtime.schema, 'expected_stage_tables', lambda: {
        scope['staging_table']})
    monkeypatch.setattr(runtime.schema, 'verify_grants', lambda _tables: None)
    monkeypatch.setattr(runtime.private, 'read', lambda _role: b'synthetic-private-role')
    calls = []

    def java(_network, _name, _source, _args, role, _password):
        calls.append(role)
        return ({'status': 'PROGRAM_FAILED', 'category': 'unknown'} if role == 'runner'
                else {'status': 'VERIFIED_ABSENT', 'final_rows': 0,
                      'ledger_rows': 0, 'read_only': True})

    monkeypatch.setattr(runtime.final, '_java', java)
    with pytest.raises(RuntimeError, match='requires reconciliation'):
        runtime.publish_once('etl-ai-p4-test', scope, reservation, lambda: None)
    assert calls == ['runner', 'verifier']


def test_runtime_final_writer_refuses_unregistered_stage(monkeypatch):
    scope, reservation = runtime_bound()
    monkeypatch.setattr(runtime.stage_table, '_lab_gate', lambda: None)
    monkeypatch.setattr(runtime.staging, '_network', lambda _name: None)
    monkeypatch.setattr(runtime.schema, 'expected_stage_tables', set)
    monkeypatch.setattr(runtime.final, '_java', lambda *_args, **_kwargs:
                        pytest.fail('external writer invoked'))
    with pytest.raises(RuntimeError, match='not in immutable catalog'):
        runtime.publish_once('etl-ai-p4-test', scope, reservation, lambda: None)
