"""Real PostgreSQL contract tests; no SQLite substitute."""
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import psycopg
import pytest
from app import service
from app.access import Actor, current_actor
from app.contracts import DomainError, digest
from app.db import connect
from app.main import app
from app.migrate import migrate
from fastapi.testclient import TestClient

pytestmark = pytest.mark.skipif(not os.environ.get("ETL_AI_DATABASE_URL"), reason="PostgreSQL required")


@pytest.fixture
def fixture():
    migrate()
    p, other, user = uuid4(), uuid4(), uuid4()
    with connect() as c:
        c.execute("INSERT INTO users(id,person_id,username,is_admin,eligible_roles) VALUES (%s,%s,%s,true,ARRAY['editor'])",
                  (user, uuid4(), str(user)))
        c.execute("INSERT INTO projects(id,name) VALUES (%s,'A'),(%s,'B')", (p, other))
        c.execute("INSERT INTO memberships VALUES (%s,%s,ARRAY['editor'])", (p, user))
    actor = Actor(user)
    app.dependency_overrides[current_actor] = lambda: actor
    with TestClient(app) as client:
        yield client, actor, p, other
    app.dependency_overrides.clear()


def job(client, p):
    r = client.post(f"/api/projects/{p}/jobs", json={"name": "Synthetic"},
                    headers={"Idempotency-Key": str(uuid4())})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def revision(client, p, j, spec=None, etag='"0"', key=None):
    return client.post(f"/api/projects/{p}/jobs/{j}/revisions", json={"spec": spec or {"a": 1}},
                       headers={"If-Match": etag, "Idempotency-Key": key or str(uuid4())})


def test_auth_default_closed(monkeypatch):
    monkeypatch.setenv("ETL_AI_MODE", "trial_http")
    app.dependency_overrides.clear()
    r = TestClient(app).get("/api/projects")
    assert r.status_code == 401
    assert r.json()["error"]["request_id"] == r.headers["X-Request-ID"]


def test_isolation_and_immutable(fixture):
    client, actor, p, other = fixture
    j = job(client, p)
    r = revision(client, p, j)
    assert r.status_code == 201
    rid = r.json()["id"]
    # Admin flag does not grant business membership.
    assert client.get(f"/api/projects/{other}/jobs/{j}").status_code == 403
    with connect() as c:
        c.execute("INSERT INTO memberships VALUES (%s,%s,ARRAY['editor'])", (other, actor.id))
    assert client.get(f"/api/projects/{other}/jobs/{j}").status_code == 404
    with pytest.raises(psycopg.errors.ForeignKeyViolation), connect() as c:
        c.execute("""INSERT INTO artifacts(id,project_id,revision_id,filename,media_type,digest,
            size_bytes,created_by) VALUES (%s,%s,%s,'x','text/plain',%s,1,%s)""",
            (uuid4(), other, rid, '0'*64, actor.id))
    with pytest.raises(psycopg.errors.CheckViolation), connect() as c:
        c.execute("UPDATE revisions SET spec='{}' WHERE id=%s", (rid,))
    # A job cannot point to another job's revision, even in the same project.
    second = job(client, p)
    with pytest.raises(psycopg.errors.ForeignKeyViolation), connect() as c:
        c.execute("UPDATE jobs SET head_revision_id=%s WHERE id=%s", (rid, second))


def test_conflict_retains_draft_and_history(fixture):
    client, _, p, _ = fixture
    j = job(client, p)
    assert client.get(f"/api/projects/{p}/jobs/{j}").headers['etag'] == '"0"'
    assert revision(client, p, j, {"a": 1}).status_code == 201
    conflict = revision(client, p, j, {"a": 2})
    assert conflict.status_code == 409
    assert conflict.json()['error']['details']['draft'] == {"a": 2}
    assert revision(client, p, j, {"a": 2}, '"1"').status_code == 201
    rows = client.get(f"/api/projects/{p}/jobs/{j}/revisions").json()
    assert [r['spec'] for r in rows] == [{"a": 2}, {"a": 1}]


def test_idempotency_concurrent_and_mismatch(fixture):
    _client, actor, p, _ = fixture
    def create(_):
        return service.command(actor, p, "parallel", {"name": "one"},
            lambda c: service.create_job(c, actor, p, "one"))
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(create, range(6)))
    assert len({r[0]['id'] for r in results}) == 1
    with pytest.raises(DomainError) as error:
        service.command(actor, p, "parallel", {"name": "two"}, lambda c: None)
    assert error.value.code == "IDEMPOTENCY_MISMATCH"
    with connect() as c:
        assert c.execute("SELECT count(*) n FROM jobs WHERE project_id=%s", (p,)).fetchone()['n'] == 1
        c.execute("DELETE FROM memberships WHERE project_id=%s", (p,))
    with pytest.raises(DomainError) as error:
        create(0)
    assert error.value.status == 403


def test_parallel_save_only_one_wins(fixture):
    client, actor, p, _ = fixture
    j = UUID(job(client, p))
    def save(i):
        try:
            return service.command(actor, p, str(uuid4()), {"spec": i},
                lambda c: service.save_revision(c, actor, p, j, '"0"', {"value": i}))[1]
        except DomainError as error:
            return error.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save, range(2))) == [201, 409]


def test_artifact_download_revoke_and_hash(fixture):
    client, actor, p, other = fixture
    rid = revision(client, p, job(client, p)).json()['id']
    body = {"revision_id": rid, "filename": "test.txt", "content": "合成資料"}
    r = client.post(f"/api/projects/{p}/artifacts", json=body,
                    headers={"Idempotency-Key": "artifact"})
    assert r.status_code == 201, r.text
    aid = r.json()['id']
    url = f"/api/projects/{p}/artifacts/{aid}/download"
    assert client.get(url).text == body['content']
    assert client.get(f"/api/projects/{other}/artifacts/{aid}/download").status_code == 403
    with connect() as c:
        c.execute("DELETE FROM memberships WHERE project_id=%s", (p,))
    assert client.get(url).status_code == 403
    with connect() as c:
        c.execute("INSERT INTO memberships VALUES (%s,%s,ARRAY['editor'])", (p, actor.id))
    service.artifact_path(p, UUID(aid)).write_text("corrupt")
    assert client.get(url).json()['error']['code'] == 'ARTIFACT_INTEGRITY'


def test_canonical_decimal_and_migration_checksum(fixture):
    assert digest({"a": 1, "b": "1.20"}) == digest({"b": "1.20", "a": 1})
    with pytest.raises(DomainError):
        digest({"a": 1.2})
    migrate()  # idempotent reapply
    with connect() as c:
        old = c.execute("SELECT name,digest FROM schema_migrations").fetchall()
        c.execute("UPDATE schema_migrations SET digest='tampered'")
    try:
        with pytest.raises(RuntimeError, match='checksum mismatch'):
            migrate()
    finally:
        with connect() as c:
            for row in old:
                c.execute("UPDATE schema_migrations SET digest=%s WHERE name=%s", (row['digest'], row['name']))
