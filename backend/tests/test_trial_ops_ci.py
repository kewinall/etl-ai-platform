import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from trial_ops import validate_ci_result

SHA = 'a' * 40
NAMES = ('verify-ci-commit', 'secret-check', 'frontend-check',
         'backend-test', 'image-build')


def pipeline():
    return {'project_id': 2, 'sha': SHA, 'status': 'success',
            'jobs': [{'name': name, 'status': 'success', 'retried': False}
                     for name in NAMES]}


def test_release_gate_accepts_only_active_successful_jobs():
    result = pipeline()
    validate_ci_result(result, SHA)
    result['jobs'].append({'name': 'image-build', 'status': 'failed',
                           'retried': True})
    validate_ci_result(result, SHA)


def test_release_gate_rejects_missing_duplicate_or_failed_active_job():
    for mutate in (
            lambda result: result['jobs'].pop(),
            lambda result: result['jobs'].append(result['jobs'][-1].copy()),
            lambda result: result['jobs'][-1].update(status='failed'),
            lambda result: result['jobs'][-1].pop('retried')):
        result = pipeline()
        mutate(result)
        with pytest.raises(RuntimeError, match='same-commit'):
            validate_ci_result(result, SHA)
    with pytest.raises(RuntimeError, match='same-commit'):
        validate_ci_result(pipeline(), 'b' * 40)
