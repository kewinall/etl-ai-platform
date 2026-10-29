"""Local operator verification. Emits digests, never credentials or data rows."""
import argparse
import hashlib
import json
import os
from pathlib import Path

from psycopg import sql

from app.db import connect
from app.service import artifact_path

OPERATIONS_VERSION = 1


def schema_contract():
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(__file__).with_name('migrations').glob('*.sql'))}


def readiness():
    with connect() as conn:
        installed = {r['name']:r['digest'] for r in conn.execute('SELECT name,digest FROM schema_migrations')}
        if installed!=schema_contract():
            raise RuntimeError('schema contract mismatch')
        if not conn.execute('SELECT 1 FROM queue_control WHERE singleton').fetchone():
            raise RuntimeError('queue control missing')
    root = Path(os.environ.get('ETL_AI_ARTIFACT_ROOT','/var/lib/etl-ai/artifacts'))
    if not root.is_dir() or not os.access(root,os.R_OK|os.W_OK|os.X_OK):
        raise RuntimeError('artifact volume not accessible')
    key = Path(os.environ['ETL_AI_IDENTITY_KEY_FILE']).read_bytes()
    if len(key)<32:
        raise RuntimeError('identity key unavailable')
    return {'status':'ready','schema_files':len(installed),'release_commit':os.environ.get('ETL_AI_RELEASE_COMMIT','unregistered')}


def manifest():
    with connect() as conn:
        tables = {}
        for entry in conn.execute('SELECT tablename FROM pg_tables WHERE schemaname=current_schema() ORDER BY tablename').fetchall():
            table = entry['tablename']
            hasher = hashlib.sha256()
            count = 0
            query = sql.SQL('SELECT row_to_json(t)::text data FROM {} t ORDER BY row_to_json(t)::text COLLATE "C"').format(sql.Identifier(table))
            for row in conn.execute(query):
                hasher.update(row['data'].encode()+b'\n')
                count += 1
            tables[table] = {'rows':count,'sha256':hasher.hexdigest()}
        sequences = {}
        for row in conn.execute('SELECT sequencename FROM pg_sequences WHERE schemaname=current_schema() ORDER BY sequencename').fetchall():
            sequences[row['sequencename']] = conn.execute(sql.SQL('SELECT last_value,is_called FROM {}').format(sql.Identifier(row['sequencename']))).fetchone()
        blobs = []
        for row in conn.execute('SELECT project_id,id,digest,size_bytes FROM artifacts ORDER BY project_id,id').fetchall():
            path = artifact_path(row['project_id'],row['id'])
            hasher = hashlib.sha256()
            with path.open('rb') as file:
                while chunk:=file.read(1024*1024):
                    hasher.update(chunk)
            if path.stat().st_size!=row['size_bytes'] or hasher.hexdigest()!=row['digest']:
                raise RuntimeError('artifact integrity mismatch')
            blobs.append({'project_id':str(row['project_id']),'id':str(row['id']),'sha256':row['digest'],'bytes':row['size_bytes']})
        from app.uploads import storage_manifest
        source_blobs=storage_manifest(conn)
        from app.source_intakes import storage_manifest as intake_storage_manifest
        intake_blobs=intake_storage_manifest(conn)
        return {'schema':{r['name']:r['digest'] for r in conn.execute('SELECT name,digest FROM schema_migrations')},
                'tables':tables,'sequences':sequences,'artifacts':blobs,'source_blobs':source_blobs,
                'intake_blobs':intake_blobs}


def pause():
    with connect() as conn:
        conn.execute('SELECT 1 FROM queue_control FOR UPDATE')
        conn.execute('UPDATE queue_control SET paused=true')
        active = conn.execute("SELECT count(*) n FROM queue_tasks WHERE status IN ('RUNNING','UNKNOWN')").fetchone()['n']
        active += conn.execute("SELECT count(*) n FROM parser_attempts WHERE status IN ('RUNNING','UNKNOWN')").fetchone()['n']
    return {'paused':True,'active_or_unknown':active}


def resume():
    with connect() as conn:
        conn.execute('SELECT 1 FROM queue_control FOR UPDATE')
        if conn.execute("SELECT 1 FROM queue_tasks WHERE status IN ('RUNNING','UNKNOWN')").fetchone():
            raise RuntimeError('active or unknown work requires reconciliation')
        if conn.execute("SELECT 1 FROM parser_attempts WHERE status IN ('RUNNING','UNKNOWN')").fetchone():
            raise RuntimeError('active or unknown parser requires reconciliation')
        conn.execute('UPDATE queue_control SET paused=false')
    return {'paused':False,'automatic_replay':False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action',choices=['ready','manifest','pause','resume'])
    args = parser.parse_args()
    print(json.dumps({'ready':readiness,'manifest':manifest,'pause':pause,'resume':resume}[args.action](),sort_keys=True))


if __name__=='__main__':
    main()
