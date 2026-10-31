"""Runtime UNKNOWN observation uses only dedicated fencer and verifier."""
import hashlib
import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from app import p4_final_verification, p4_reconciliation

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import p4_reconciliation_host as host


def scope():
    return {'profile': 'P4_RUN_SYNTHETIC_V1',
            'project_id': str(uuid4()), 'run_id': str(uuid4()),
            'task_id': str(uuid4()), 'epoch': 1,
            'worker_id': str(uuid4()), 'request_id': str(uuid4()),
            'intent_id': str(uuid4()), 'contract_digest': 'a' * 64,
            'scope_key': 'b' * 64, 'final_evidence_digest': None,
            'staging_schema': 'etl_ai_p4_stage'}


def setup_host(monkeypatch, value, verdict):
    roles, programs, observations = [], [], []
    monkeypatch.setattr(host, '_runtime_gate', lambda _network: None)
    monkeypatch.setattr(host, '_writer_absent', lambda _name: None)
    monkeypatch.setattr(host.runtime_secrets, 'read', lambda role: (
        roles.append(role) or b'synthetic-dedicated-role'))

    def bridge(_bridge, action, task_id, evidence=None):
        assert task_id == value['task_id']
        if action == 'scope':
            assert evidence is None
            return value
        assert action == 'observe' and evidence is not None
        assert 'staging_schema' not in evidence
        assert evidence['verdict'] == verdict
        observations.append(evidence)
        return {'status': verdict, 'task_status': 'UNKNOWN',
                'proof_id': str(uuid4()),
                'evidence_digest': hashlib.sha256(json.dumps(
                    evidence, sort_keys=True, separators=(',', ':'),
                    ensure_ascii=False).encode()).hexdigest(),
                'automatic_replay': False}

    def java(_network, _name, source, _args, role, password):
        assert password == b'synthetic-dedicated-role'
        programs.append((source.name, role))
        if source.name == 'P4RuntimeRunFence.java':
            return {'status': 'FENCE_COMMITTED'}
        if source.name == 'P4RuntimeAbsentVerifier.java':
            return {'status': 'VERIFIED_ABSENT', 'final_rows': 0,
                    'ledger_rows': 0, 'fenced': True, 'read_only': True}
        assert source.name == 'P4RuntimeFinalVerifier.java'
        return {'status': 'VERIFIED_COMMITTED', 'final_rows': 1,
                'ledger_rows': 1, 'read_only': True}

    monkeypatch.setattr(host, '_call', bridge)
    monkeypatch.setattr(host.p4_final_ledger, '_java', java)
    return roles, programs, observations


def test_runtime_committed_observer_uses_dedicated_verifier(monkeypatch):
    value = scope()
    roles, programs, observations = setup_host(
        monkeypatch, value, 'VERIFIED_COMMITTED')
    result = host.observe_committed(
        object(), value['task_id'], 'etl-ai-p4-test',
        lambda: pytest.fail('P0 verifier secret read'))
    assert result['status'] == 'VERIFIED_COMMITTED'
    assert roles == ['verifier']
    assert programs == [('P4RuntimeFinalVerifier.java', 'verifier')]
    assert observations[0]['verifier_program_sha256'] == host.RUNTIME_FINAL_DIGEST
    assert observations[0]['automatic_replay'] is False
    assert value['staging_schema'] == 'etl_ai_p4_stage'


def test_runtime_absent_observer_fences_with_separate_role(monkeypatch):
    value = scope()
    roles, programs, observations = setup_host(
        monkeypatch, value, 'VERIFIED_ABSENT')
    result = host.observe_absent(
        object(), value['task_id'], 'etl-ai-p4-test',
        lambda: pytest.fail('P0 runner secret read'),
        lambda: pytest.fail('P0 verifier secret read'))
    assert result['status'] == 'VERIFIED_ABSENT'
    assert roles == ['fencer', 'verifier']
    assert programs == [('P4RuntimeRunFence.java', 'fencer'),
                        ('P4RuntimeAbsentVerifier.java', 'verifier')]
    assert observations[0]['fence_program_sha256'] == host.RUNTIME_FENCE_DIGEST
    assert observations[0]['verifier_program_sha256'] == host.RUNTIME_ABSENT_DIGEST
    assert observations[0]['fenced'] is True


def test_runtime_expected_receipt_is_pinned_to_contract():
    task_id, run_id, worker_id, project_id = (uuid4() for _ in range(4))
    request_id, intent_id = uuid4(), uuid4()
    task = {'id': task_id, 'run_id': run_id, 'worker_id': worker_id,
            'project_id': project_id, 'epoch': 1}
    request = {'id': request_id}
    attempt = {'intent_id': intent_id, 'contract_digest': 'a' * 64,
               'scope_digest': 'b' * 64,
               'contract': {'staging_schema': 'etl_ai_p4_stage',
                            'target_schema': 'etl_ai_p4_synthetic',
                            'target_table': 'copied'}}
    committed = p4_reconciliation._expected(
        task, request, attempt, None, 'VERIFIED_COMMITTED')
    absent = p4_reconciliation._expected(
        task, request, attempt, None, 'VERIFIED_ABSENT')
    assert committed['verifier_program_sha256'] == (
        p4_final_verification.RUNTIME_PROGRAM_SHA256)
    assert absent['verifier_program_sha256'] == (
        p4_reconciliation.RUNTIME_ABSENT_PROGRAM_SHA256)
    assert absent['fence_program_sha256'] == (
        p4_reconciliation.RUNTIME_FENCE_PROGRAM_SHA256)
    assert absent['writer_process_state'] == 'ABSENT'
