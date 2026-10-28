import os
from pathlib import Path
from uuid import UUID

import pytest
from app import ops_contract
from app.db import connect
from app.service import artifact_path
from test_auth import admin, auth_env
from test_reviews import review_project

__all__ = ['admin','auth_env','review_project']
pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')


def test_readiness_manifest_detects_data_and_blob_change(review_project):
    _,_,_,base,_,payload = review_project
    assert ops_contract.readiness()['status']=='ready'
    before = ops_contract.manifest()
    assert before['artifacts'] and before['tables']['revisions']['rows']==1
    with connect() as conn:
        conn.execute("UPDATE projects SET name='Changed'")
    after = ops_contract.manifest()
    assert before['tables']['projects']['sha256']!=after['tables']['projects']['sha256']
    path = artifact_path(UUID(base.split('/')[-1]),UUID(payload['evidence'][0]['artifact_id']))
    path.write_text('corrupt synthetic blob')
    with pytest.raises(RuntimeError,match='integrity'):
        ops_contract.manifest()


def test_readiness_missing_secret_and_pause_persistence(review_project,monkeypatch,tmp_path):
    monkeypatch.setenv('ETL_AI_IDENTITY_KEY_FILE',str(tmp_path/'missing'))
    with pytest.raises(FileNotFoundError):
        ops_contract.readiness()
    assert ops_contract.pause()=={'paused':True,'active_or_unknown':0}
    with connect() as conn:
        assert conn.execute('SELECT paused FROM queue_control').fetchone()['paused']
    assert not Path(tmp_path/'missing').exists()
