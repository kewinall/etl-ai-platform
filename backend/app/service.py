import hashlib
import os
from pathlib import Path
from uuid import UUID, uuid4

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from app.access import authorize, authorize_data
from app.contracts import DomainError, digest
from app.db import connect
from app.events import emit


def command(actor, project_id, key, payload, action, *, roles=None, data=False):
    if not key or not 1 <= len(key) <= 128:
        raise DomainError(422, "IDEMPOTENCY_KEY_REQUIRED", "請提供1–128字元的冪等鍵。")
    fingerprint = digest(payload)
    with connect() as conn:
        authorize(conn, actor, project_id, write=True, roles=roles)
        if data:
            authorize_data(conn, actor, project_id)
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                     (f"{project_id}:{actor.id}:{key}",))
        old = conn.execute("""SELECT * FROM idempotency_results
            WHERE project_id=%s AND actor_id=%s AND key=%s""",
            (project_id, actor.id, key)).fetchone()
        if old:
            if old["digest"] != fingerprint:
                raise DomainError(409, "IDEMPOTENCY_MISMATCH", "相同冪等鍵的內容不一致。")
            value, status = old['response'], old['status']
        else:
            try:
                value, status = action(conn)
            except DomainError as error:
                if error.code != 'VERSION_CONFLICT':
                    raise
                # The rejection and draft must commit together. Never raise
                # inside this transaction after saving the conflict draft.
                draft = save_draft(conn,actor,project_id,UUID(error.details['job_id']),
                                   error.details['base_version'],error.details['draft'],'conflict')
                value, status = {'error': {'code':error.code,'message':error.message,
                    'details':{**error.details,'draft_id':str(draft['id'])}}}, error.status
            value = jsonable_encoder(value)
            conn.execute("""INSERT INTO idempotency_results
                (project_id,actor_id,key,digest,response,status) VALUES (%s,%s,%s,%s,%s,%s)""",
                (project_id, actor.id, key, fingerprint, Jsonb(value), status))
    if status >= 400:
        error = value['error']
        raise DomainError(status,error['code'],error['message'],**error['details'])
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
    emit(conn,actor.id,project_id,'job_created',row['id'],{'job_id':str(row['id']),'name':name})
    return row, 201


def save_revision(conn, actor, project_id, job_id, etag, spec):
    row = job(conn, project_id, job_id, lock=True)
    if etag is None:
        raise DomainError(428, "IF_MATCH_REQUIRED", "保存必須附帶版本。")
    if etag != f'"{row["version"]}"':
        raise DomainError(409, "VERSION_CONFLICT", "已有較新版本，本次修訂未保存。",
                          current_version=row["version"], draft=spec, job_id=str(job_id), base_version=etag)
    revision_id = uuid4()
    fingerprint = digest(spec)
    revision = conn.execute("""INSERT INTO revisions
        (id,project_id,job_id,number,spec,digest,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (revision_id, project_id, job_id, row["version"]+1, Jsonb(spec), fingerprint,
         actor.id)).fetchone()
    conn.execute("UPDATE jobs SET head_revision_id=%s,version=version+1 WHERE id=%s",
                 (revision_id, job_id))
    from app.reviews import invalidate_revision
    previous = conn.execute('SELECT spec FROM revisions WHERE id=%s',(row['head_revision_id'],)).fetchone()
    invalidate_revision(conn,actor,project_id,job_id,revision_id,previous['spec'] if previous else {},spec)
    emit(conn,actor.id,project_id,'revision_saved',revision_id,
         {'job_id':str(job_id),'revision_id':str(revision_id),'number':revision['number'],'digest':fingerprint})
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
    emit(conn,actor.id,project_id,'artifact_created',artifact_id,
         {'artifact_id':str(artifact_id),'revision_id':str(revision_id),'digest':row['digest']})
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


def save_draft(conn, actor, project_id, job_id, base_version, spec, reason='manual'):
    job(conn,project_id,job_id)
    digest(spec)
    row = conn.execute("""INSERT INTO drafts(id,project_id,job_id,user_id,base_version,spec,reason)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
        (uuid4(),project_id,job_id,actor.id,base_version,Jsonb(spec),reason)).fetchone()
    emit(conn,actor.id,project_id,'draft_saved',row['id'],
         {'job_id':str(job_id),'draft_id':str(row['id']),'reason':reason},recipients=[actor.id])
    return row
