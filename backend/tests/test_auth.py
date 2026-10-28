import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest
from app import service
from app.access import Actor
from app.contracts import DomainError
from app.db import connect
from app.identity import bootstrap_token, token_digest
from app.main import app
from app.migrate import migrate
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

pytestmark = pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'), reason='PostgreSQL required')
ORIGIN = 'http://192.168.88.150:18443'


@pytest.fixture
def auth_env(monkeypatch, tmp_path):
    key_file = tmp_path / "identity-key"
    key_file.write_bytes(secrets.token_bytes(32))
    monkeypatch.setenv("ETL_AI_IDENTITY_KEY_FILE", str(key_file))
    original = os.environ['ETL_AI_DATABASE_URL']
    schema = 'auth_' + uuid4().hex
    with psycopg.connect(original) as c:
        c.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    monkeypatch.setenv('ETL_AI_DATABASE_URL', make_conninfo(original, options=f'-csearch_path={schema}'))
    monkeypatch.setenv('ETL_AI_MODE', 'trial_http')
    monkeypatch.setenv('ETL_AI_ORIGIN', ORIGIN)
    app.dependency_overrides.clear()
    migrate()
    yield
    with psycopg.connect(original) as c:
        c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


class ApiClient(TestClient):
    def request(self, method, url, **kwargs):
        headers = dict(kwargs.pop('headers', None) or {})
        headers.setdefault('Idempotency-Key', str(uuid4()))
        return super().request(method, url, headers=headers, **kwargs)


def client():
    return ApiClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN})


def activate(c, token, username, password):
    return c.post('/api/auth/activate', json={'token': token, 'username': username, 'password': password})


def sign_in(c, username, password):
    response = c.post('/api/auth/login', json={'username': username, 'password': password})
    if response.status_code == 200:
        c.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return response


@pytest.fixture
def admin(auth_env):
    c = client()
    password = secrets.token_urlsafe(20)
    assert activate(c, bootstrap_token(), 'owner', password).status_code == 200
    response = sign_in(c, 'owner', password)
    assert response.status_code == 200
    yield c, password, response.json()['user']['id']
    c.close()


def create_user(admin_client, username='editor', roles=None, person_id=None):
    payload = {'username': username, 'eligible_roles': roles or ['viewer']}
    if person_id:
        payload['person_id'] = person_id
    r = admin_client.post('/api/admin/users', json=payload)
    assert r.status_code == 201, r.text
    password = secrets.token_urlsafe(20)
    c = client()
    assert activate(c, r.json()['activation_token'], username, password).status_code == 200
    assert sign_in(c, username, password).status_code == 200
    return c, password, r.json()['user']['id']


def test_bootstrap_single_use_and_password_policy(auth_env):
    raw = bootstrap_token()
    c = client()
    assert activate(c, raw, 'owner', 'short').status_code == 422
    assert activate(c, raw, 'owner', 'password1234').status_code == 422
    assert activate(c, raw, 'owner', 'Strong\x00Password123').status_code == 422
    password = secrets.token_urlsafe(20)
    def consume(_):
        return activate(client(), raw, 'owner', password).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(consume, range(2))) == [200, 400]
    with connect() as db:
        assert db.execute('SELECT count(*) n FROM users').fetchone()['n'] == 1
        assert '$argon2id$v=19$m=19456,t=2,p=1$' in db.execute('SELECT password_hash FROM users').fetchone()['password_hash']
        assert not db.execute('SELECT 1 FROM identity_tokens WHERE digest=%s', (raw,)).fetchone()
    with pytest.raises(DomainError):
        bootstrap_token()


def test_session_cookies_csrf_origin_https(admin, monkeypatch):
    c, password, owner = admin
    r = sign_in(c, 'owner', password)
    cookies = r.headers.get_list('set-cookie')
    assert any('etl_session=' in v and 'HttpOnly' in v and 'SameSite=lax' in v and 'Secure' not in v for v in cookies)
    assert c.get('/api/auth/session').status_code == 200
    payload = {'name': 'Synthetic', 'owner_id': owner}
    saved = c.headers.pop('X-CSRF-Token')
    assert c.post('/api/projects', json=payload).status_code == 403
    c.headers['X-CSRF-Token'] = saved
    assert c.post('/api/projects', json=payload, headers={'Origin': 'https://evil.invalid'}).status_code == 403
    assert c.post('/api/auth/login', json={'username':'owner','password':password}, headers={'Origin':'https://evil.invalid'}).status_code == 403
    monkeypatch.setenv('ETL_AI_MODE', 'production')
    assert c.get('/api/auth/session').status_code == 403
    assert sign_in(c, 'owner', password).status_code == 403
    monkeypatch.setenv('ETL_AI_ORIGIN', 'https://trial.invalid')
    secure = TestClient(app, base_url='https://trial.invalid', headers={'Origin':'https://trial.invalid'})
    assert secure.get('/api/auth/session',headers={'Cookie':'etl_session='+c.cookies['etl_session']}).status_code == 401
    r = sign_in(secure, 'owner', password)
    assert r.status_code == 200
    assert all('Secure' in v for v in r.headers.get_list('set-cookie'))


def test_failure_window_persists(admin):
    c, password, _ = admin
    for _ in range(5):
        assert sign_in(c, 'owner', 'wrong-password').status_code == 401
    assert sign_in(c, 'owner', password).status_code == 429
    with connect() as db:
        assert db.execute("SELECT failures FROM login_limits WHERE username='owner'").fetchone()['failures'] == 5
        db.execute("UPDATE login_limits SET locked_until=now()-interval '1 second',window_start=now()-interval '16 minutes'")
    assert sign_in(c, 'owner', password).status_code == 200
    for _ in range(5):
        assert sign_in(c, 'missing', 'wrong-password').status_code == 401
    assert sign_in(c, 'missing', 'wrong-password').status_code == 429


def test_idle_absolute_and_logout_revocation(admin):
    c, password, _owner = admin
    for column, age in [('last_seen_at','31 minutes'), ('created_at','9 hours')]:
        assert sign_in(c,'owner',password).status_code == 200
        fingerprint = token_digest(c.cookies['etl_session'])
        with connect() as db:
            db.execute(sql.SQL('UPDATE sessions SET {}=now()-%s::interval WHERE token_digest=%s').format(sql.Identifier(column)), (age,fingerprint))
        assert c.get('/api/auth/session').status_code == 401
        assert c.get('/api/projects').status_code == 401
    assert sign_in(c,'owner',password).status_code == 200
    raw = c.cookies['etl_session']
    assert c.post('/api/auth/logout', json={}).status_code == 200
    c.cookies.set('etl_session',raw)
    assert c.get('/api/projects').status_code == 401


def test_reset_disable_token_expiry_and_replay(admin):
    a, _, _ = admin
    c, password, uid = create_user(a)
    r = a.post(f'/api/admin/users/{uid}/reset', json={})
    assert r.status_code == 200
    assert c.get('/api/auth/session').status_code == 401
    assert sign_in(c,'editor',password).status_code == 401
    new_password = secrets.token_urlsafe(20)
    assert activate(c,r.json()['reset_token'],'editor',new_password).status_code == 200
    assert activate(c,r.json()['reset_token'],'editor',new_password).status_code == 400
    assert sign_in(c,'editor',new_password).status_code == 200
    reset = a.post(f'/api/admin/users/{uid}/reset', json={}).json()['reset_token']
    with connect() as db:
        db.execute('UPDATE identity_tokens SET expires_at=now()-interval \'1 second\' WHERE digest=%s', (token_digest(reset),))
    assert activate(c,reset,'editor',new_password).status_code == 400
    fresh = a.post(f'/api/admin/users/{uid}/reset',json={}).json()['reset_token']
    assert activate(c,fresh,'editor',new_password).status_code == 200
    assert sign_in(c,'editor',new_password).status_code == 200
    assert c.get('/api/auth/session').status_code == 200
    assert a.put(f'/api/admin/users/{uid}',json={'active':False,'is_admin':False,'eligible_roles':['viewer']}).status_code == 200
    assert c.get('/api/auth/session').status_code == 401
    assert sign_in(c,'editor',new_password).status_code == 401
    assert a.post(f'/api/admin/users/{uid}/reset',json={}).status_code == 404


def test_real_auth_project_environment_and_download(admin):
    a, _, _ = admin
    roles = ['viewer','editor','reviewer','operator','project_admin']
    c, _, uid = create_user(a,roles=roles)
    project = a.post('/api/projects',json={'name':'Synthetic','owner_id':uid}).json()['id']
    base = f'/api/projects/{project}'
    assert a.get(base+'/jobs').status_code == 403  # admin has no membership
    assert c.get('/api/admin/users').status_code == 403
    assert c.put(base+f'/members/{uid}',json={'roles':roles}).status_code == 200
    job = c.post(base+'/jobs',json={'name':'J'},headers={'Idempotency-Key':'job'}).json()['id']
    rev = c.post(base+f'/jobs/{job}/revisions',json={'spec':{'amount':'1.20'}},headers={'Idempotency-Key':'rev','If-Match':'"0"'}).json()['id']
    artifact = c.post(base+'/artifacts',json={'revision_id':rev,'filename':'x.txt','content':'synthetic'},headers={'Idempotency-Key':'artifact'}).json()['id']
    download = base+f'/artifacts/{artifact}/download'
    assert c.get(download).text == 'synthetic'
    assert a.get(download).status_code == 403
    env = c.post(base+'/environments',json={'name':'Trial','mode':'TRIAL'}).json()['id']
    other = a.post('/api/projects',json={'name':'Other','owner_id':uid}).json()['id']
    other_env = c.post(f'/api/projects/{other}/environments',json={'name':'Other','mode':'TRIAL'}).json()['id']
    assert c.put(base+f'/environments/{other_env}/grants/{uid}',json={'actions':['review']}).status_code == 404
    permission = base+f'/environments/{env}/permissions/review'
    assert c.get(permission).status_code == 403
    assert c.put(base+f'/environments/{env}/grants/{uid}',json={'actions':['review','execute']}).status_code == 200
    assert c.get(permission).status_code == 200
    assert c.put(base+f'/members/{uid}',json={'roles':['project_admin']}).status_code == 200
    assert c.get(permission).status_code == 403  # stale grant cannot bypass removed reviewer role
    viewer, _, vid = create_user(a,'viewer')
    assert c.put(base+f'/members/{vid}',json={'roles':['editor']}).status_code == 422
    assert c.put(base+f'/members/{vid}',json={'roles':['viewer']}).status_code == 200
    assert viewer.get(download).status_code == 200
    assert viewer.post(base+'/jobs',json={'name':'Denied'},headers={'Idempotency-Key':'denied'}).status_code == 403
    assert c.put(base+f'/members/{vid}',json={'roles':[]}).status_code == 200
    assert viewer.get(download).status_code == 403
    assert viewer.get('/api/projects').json() == []


def test_admin_last_admin_and_person_identity(admin):
    a, _, uid = admin
    assert a.put(f'/api/admin/users/{uid}',json={'active':False,'is_admin':True,'eligible_roles':[]}).status_code == 409
    person = str(uuid4())
    _, _, first = create_user(a,'sameperson1',person_id=person)
    _, _, second = create_user(a,'sameperson2',person_id=person)
    with connect() as db:
        ids = db.execute('SELECT person_id FROM users WHERE id=ANY(%s::uuid[])',([first,second],)).fetchall()
        assert {str(r['person_id']) for r in ids} == {person}


def test_transaction_rechecks_stale_session(admin):
    a, _, uid = admin
    p = a.post('/api/projects',json={'name':'Synthetic','owner_id':uid}).json()['id']
    with connect() as db:
        row = db.execute('SELECT id,auth_version FROM users WHERE id=%s',(uid,)).fetchone()
    actor = Actor(row['id'],row['auth_version'],token_digest(a.cookies['etl_session']))
    assert a.post('/api/auth/logout',json={}).status_code == 200
    with pytest.raises(DomainError) as error:
        service.command(actor,p,'stale',{'op':'create'},lambda c: service.create_job(c,actor,p,'stale'))
    assert error.value.status == 401


def test_management_idempotency(admin):
    a, _, uid = admin
    payload = {'name':'Exactly once','owner_id':uid}
    headers = {'Idempotency-Key':'project-once'}
    first = a.post('/api/projects',json=payload,headers=headers)
    second = a.post('/api/projects',json=payload,headers=headers)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert a.post('/api/projects',json={**payload,'name':'changed'},headers=headers).status_code == 409
    with connect() as db:
        assert db.execute('SELECT count(*) n FROM projects').fetchone()['n'] == 1


def test_credential_replay_does_not_revoke_new_session(admin):
    a, _, _ = admin
    c, _, uid = create_user(a)
    headers = {'Idempotency-Key':'reset-once'}
    first = a.post(f'/api/admin/users/{uid}/reset',json={},headers=headers)
    token = first.json()['reset_token']
    password = secrets.token_urlsafe(20)
    assert activate(c,token,'editor',password).status_code == 200
    assert sign_in(c,'editor',password).status_code == 200
    second = a.post(f'/api/admin/users/{uid}/reset',json={},headers=headers)
    assert second.json() == first.json()
    assert c.get('/api/auth/session').status_code == 200
    with connect() as db:
        records = db.execute('SELECT response FROM control_commands').fetchall()
        assert all(token not in str(row['response']) for row in records)


def test_role_eligibility_change_revokes_session(admin):
    a, _, _ = admin
    c, _, uid = create_user(a)
    assert c.get('/api/auth/session').status_code == 200
    r = a.put(f'/api/admin/users/{uid}',json={'active':True,'is_admin':False,'eligible_roles':[]})
    assert r.status_code == 200
    assert c.get('/api/auth/session').status_code == 401
