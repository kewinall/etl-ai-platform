import hashlib
import os
from pathlib import Path
from uuid import UUID, uuid4

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from app.access import authorize
from app.contracts import DomainError, digest
from app.db import connect


def command(actor, project_id, key, payload, action):
    if not key or not 1 <= len(key) <= 128:
        raise DomainError(422, "IDEMPOTENCY_KEY_REQUIRED", "請提供 1–128 字元的冪等鍵。")
    fingerprint = digest(payload)
    with connect() as conn:
        authorize(conn, actor, project_id, write=True)
        # Serialize same-key requests; authorization always precedes cached results.
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                     (f"{project_id}:{actor.id}:{key}",))
        old = conn.execute("""SELECT * FROM idempotency_results
            WHERE project_id=%s AND actor_id=%s AND key=%s""",
            (project_id, actor.id, key)).fetchone()
        if old:
            if old["digest"] != fingerprint:
                raise DomainError(409, "IDEMPOTENCY_MISMATCH", "相同冪等鍵的內容不一致。")
            return old["response"], old["status"]
        value, status = action(conn)
        value = jsonable_encoder(value)
        conn.execute("""INSERT INTO idempotency_results
            (project_id,actor_id,key,digest,response,status) VALUES (%s,%s,%s,%s,%s,%s)""",
            (project_id, actor.id, key, fingerprint, Jsonb(value), status))
        return value, status


def job(conn, project_id, job_id, lock=False):
    row = conn.execute("SELECT * FROM jobs WHERE project_id=%s AND id=%s" +
                       (" FOR UPDATE" if lock else ""), (project_id, job_id)).fetchone()
    if not row:
        raise DomainError(404, "JOB_NOT_FOUND", "找不到作業。")
    return row


def create_job(conn, actor, project_id, name):
    row = conn.execute("""INSERT INTO jobs(id,project_id,name,created_by)
        VALUES (%s,%s,%s,%s) RETURNING *""", (uuid4(), project_id, name, actor.id)).fetchone()
    return row, 201


def save_revision(conn, actor, project_id, job_id, etag, spec):
    row = job(conn, project_id, job_id, lock=True)
    if etag is None:
        raise DomainError(428, "IF_MATCH_REQUIRED", "保存必須附帶版本。")
    if etag != f'"{row["version"]}"':
        raise DomainError(409, "VERSION_CONFLICT", "已有較新版本，草稿尚未送出。",
                          current_version=row["version"], draft=spec)
    revision_id = uuid4()
    fingerprint = digest(spec)
    revision = conn.execute("""INSERT INTO revisions
        (id,project_id,job_id,number,spec,digest,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (revision_id, project_id, job_id, row["version"]+1, Jsonb(spec), fingerprint,
         actor.id)).fetchone()
    conn.execute("UPDATE jobs SET head_revision_id=%s,version=version+1 WHERE id=%s",
                 (revision_id, job_id))
    return revision, 201


def artifact_path(project_id: UUID, artifact_id: UUID):
    return Path(os.environ.get("ETL_AI_ARTIFACT_ROOT", "/var/lib/etl-ai/artifacts")) / str(
        project_id) / str(artifact_id)


def create_artifact(conn, actor, project_id, revision_id, filename, body):
    if not conn.execute("SELECT 1 FROM revisions WHERE project_id=%s AND id=%s",
                        (project_id, revision_id)).fetchone():
        raise DomainError(404, "REVISION_NOT_FOUND", "找不到修訂。")
    raw = body.encode()
    artifact_id = uuid4()
    path = artifact_path(project_id, artifact_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    # UUID-only storage keys and O_EXCL prevent filename traversal or replacement.
    with path.open("xb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    descriptor = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    row = conn.execute("""INSERT INTO artifacts
        (id,project_id,revision_id,filename,media_type,digest,size_bytes,created_by)
        VALUES (%s,%s,%s,%s,'text/plain; charset=utf-8',%s,%s,%s) RETURNING *""",
        (artifact_id, project_id, revision_id, filename, hashlib.sha256(raw).hexdigest(),
         len(raw), actor.id)).fetchone()
    return row, 201


def control_command(actor, key, payload, check, action):
    """Idempotent management mutations; validate current authority before replay."""
    if not key or not 1 <= len(key) <= 128:
        raise DomainError(422, 'IDEMPOTENCY_KEY_REQUIRED', '請提供1–128字元的冪等鍵。')
    fingerprint = digest(payload)
    with connect() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(59004002)')
        check(conn)
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,3))', (f'{actor.id}:{key}',))
        old = conn.execute('SELECT * FROM control_commands WHERE actor_id=%s AND key=%s',
                           (actor.id,key)).fetchone()
        if old:
            if old['digest'] != fingerprint:
                raise DomainError(409, 'IDEMPOTENCY_MISMATCH', '相同冪等鍵的內容不一致。')
            return old['response']
        value = jsonable_encoder(action(conn))
        conn.execute('INSERT INTO control_commands(actor_id,key,digest,response) VALUES (%s,%s,%s,%s)',
                     (actor.id,key,fingerprint,Jsonb(value)))
        return value


def credential_command(actor, key, payload, action, token_field):
    # Persist nonce and token digest only. Reconstruct an authorized replay with
    # a separate file-backed HMAC key, never store a raw credential in the ledger.
    from app.access import require_admin
    from app.identity import derived_token

    def create(conn):
        nonce = str(uuid4())
        value = action(conn, derived_token(nonce))
        return {**value, "_token_nonce": nonce}
    value = control_command(actor,key,payload,lambda c: require_admin(c,actor),create)
    value = dict(value)
    raw = derived_token(value.pop('_token_nonce'))
    return {**value, token_field: raw}
