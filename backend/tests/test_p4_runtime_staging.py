"""Dedicated runtime staging callback never reads a P0 role or publishes."""
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from app.contracts import digest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import p4_runtime_staging as staging


def fixture(monkeypatch):
    run, task, intent = (str(uuid4()) for _ in range(3))
    table = 'stg_' + run.replace('-', '')
    scope = {'run_id': run, 'task_id': task, 'epoch': 1,
             'staging_schema': 'etl_ai_p4_stage', 'staging_table': table,
             'staging_manifest_digest': 'a' * 64, 'bound_hpl_sha256': 'b' * 64}
    envelope = {'intent_id': intent, 'manifest': {
        'source_bindings': [{'source_row_count': 1}],
        'target_spec': {'connection_ref': 'aiserver_trial',
                        'schema_name': 'etl_ai_p4_synthetic',
                        'table_name': 'copied', 'mode': 'APPEND',
                        'error_policy': 'REJECT_BATCH',
                        'fields': [{'name': 'id', 'type': 'STRING'},
                                   {'name': 'amount', 'type': 'DECIMAL',
                                    'precision': 18, 'scale': 2}]}}}
    envelope['manifest']['target_digest'] = digest(
        envelope['manifest']['target_spec'])
    monkeypatch.setattr(staging.table_gate, '_destination', lambda *_: table)
    monkeypatch.setattr(staging.table_gate, '_lab_gate', lambda: None)
    monkeypatch.setattr(staging, '_network', lambda _name: None)
    monkeypatch.setattr(staging, '_source', lambda _profile: None)
    return scope, envelope


def test_runtime_stage_uses_dedicated_roles_and_pins_receipt(monkeypatch):
    scope, envelope = fixture(monkeypatch)
    roles = []
    calls = []
    pulses = []
    monkeypatch.setattr(staging.private, 'read', lambda role: (
        roles.append(role) or b'synthetic-secret'))

    def container(args, password, *, timeout):
        assert password == b'synthetic-secret'
        assert 'etl_ai_p0_runner' not in args and 'etl_ai_p0_verifier' not in args
        calls.append((args, timeout))
        if len(calls) == 1:
            assert args[args.index('--staging-schema') + 1] == 'etl_ai_p4_stage'
            return {'status': 'HOP_STAGING_COMPLETED',
                    'run_id': scope['run_id'], 'task_id': scope['task_id'],
                    'epoch': 1, 'staging_table': scope['staging_table'],
                    'input_rows': [1], 'hop_output_rows': 1,
                    'independent_verification': 'PENDING', 'final_write': False}
        assert args[-1] == scope['staging_table']
        return {'staging_rows': 1, 'value_oracle': 'PASS', 'final_write': False}

    monkeypatch.setattr(staging, '_container', container)
    result = staging.stage('etl-ai-p4-test', scope, envelope,
                           {'bound.hpl': b'synthetic'}, lambda: pulses.append(True))
    assert roles == ['runner', 'verifier']
    assert len(calls) == 2 and len(pulses) == 3
    assert result['independent_verification'] == 'PASS'
    assert result['evidence']['verifier_role'] == 'etl_ai_trial_verifier'
    assert result['evidence']['verifier_program_sha256'] == staging.VERIFIER_DIGEST
    assert result['evidence']['final_write'] is False


def test_runtime_stage_rejects_hop_mismatch_before_verifier(monkeypatch):
    scope, envelope = fixture(monkeypatch)
    roles = []
    monkeypatch.setattr(staging.private, 'read', lambda role: (
        roles.append(role) or b'synthetic-secret'))
    monkeypatch.setattr(staging, '_container', lambda *_args, **_kwargs: {
        'status': 'HOP_STAGING_COMPLETED', 'run_id': scope['run_id'],
        'task_id': scope['task_id'], 'epoch': 1,
        'staging_table': scope['staging_table'], 'input_rows': [2],
        'hop_output_rows': 1, 'independent_verification': 'PENDING',
        'final_write': False})
    with pytest.raises(RuntimeError, match='Hop evidence rejected'):
        staging.stage('etl-ai-p4-test', scope, envelope,
                      {'bound.hpl': b'synthetic'}, lambda: None)
    assert roles == ['runner']


def test_customer_stage_requires_five_input_and_two_independently_checked_rows(
        monkeypatch):
    scope, envelope = fixture(monkeypatch)
    envelope['manifest']['source_bindings'] = [{
        'source_row_count': 5,
        'source_sha256': '47e92cd7ef5f51774e1eb11006e654dcf98505495495334c8b1f59252d6659af'}]
    envelope['manifest']['target_spec'] = {
        'connection_ref': 'aiserver_trial',
        'schema_name': 'etl_ai_p4_customer', 'table_name': 'region_counts',
        'mode': 'APPEND', 'error_policy': 'REJECT_BATCH',
        'fields': [{'name': 'region', 'type': 'STRING', 'nullable': False},
                   {'name': 'n_customers', 'type': 'INT64', 'nullable': False}]}
    envelope['manifest']['target_digest'] = digest(
        envelope['manifest']['target_spec'])
    roles = []
    calls = []
    monkeypatch.setattr(staging.private, 'read', lambda role: (
        roles.append(role) or b'synthetic-secret'))

    def container(args, _password, *, timeout):
        calls.append((args, timeout))
        if len(calls) == 1:
            return {'status': 'HOP_STAGING_COMPLETED',
                    'run_id': scope['run_id'], 'task_id': scope['task_id'],
                    'epoch': 1, 'staging_table': scope['staging_table'],
                    'input_rows': [5], 'hop_output_rows': 2,
                    'independent_verification': 'PENDING', 'final_write': False}
        assert staging.CUSTOMER_VERIFIER_SOURCE.name in ' '.join(args)
        return {'staging_rows': 2, 'value_oracle': 'PASS', 'final_write': False}

    monkeypatch.setattr(staging, '_container', container)
    result = staging.stage('etl-ai-p4-test', scope, envelope,
                           {'bound.hpl': b'synthetic'}, lambda: None)
    assert result['evidence']['profile'] == staging.CUSTOMER
    assert result['evidence']['hop_output_rows'] == 2
    assert result['evidence']['verifier_rows'] == 2
    assert roles == ['runner', 'verifier']
