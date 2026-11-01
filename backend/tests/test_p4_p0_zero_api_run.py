"""Approved P0 header-only source reaches a sealed, staging-only API Run."""
import os

import pytest
from app.db import connect
from test_auth import admin, auth_env
from test_p4_p0_decimal_api_run import prepare_decimal_run
from test_reviews import review_project

__all__ = ['admin', 'auth_env', 'review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),
                                reason='PostgreSQL required')


def test_approved_zero_source_run_seals_exact_p0_bytes(
        review_project, tmp_path, admin, monkeypatch):
    prepared = prepare_decimal_run(review_project, tmp_path, admin,
                                   monkeypatch, 'CSV', variant='zero')
    manifest = prepared['bundle']['manifest']
    assert manifest['source_bindings'][0]['source_row_count'] == 0
    assert manifest['staging_only'] is True
    assert manifest['final_write_authorized'] is False
    with connect() as conn:
        assert conn.execute('''SELECT count(*) n FROM execution_staging_verifications
            WHERE run_id=%s''', (prepared['run']['id'],)).fetchone()['n'] == 0
        assert conn.execute('''SELECT count(*) n FROM execution_publication_attempts
            WHERE run_id=%s''', (prepared['run']['id'],)).fetchone()['n'] == 0
        assert conn.execute('''SELECT count(*) n FROM execution_final_verifications
            WHERE run_id=%s''', (prepared['run']['id'],)).fetchone()['n'] == 0
    prepared['owner'].close()
    prepared['operator'].close()
