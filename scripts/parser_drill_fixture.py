"""Synthetic data/control only for the isolated parser runtime drill database."""
import hashlib
import json
import sys
from uuid import uuid4

from app import ops_contract, parser_dispatch, service, source_contracts, uploads
from app.access import Actor
from app.contracts import DomainError
from app.db import connect
from app.migrate import migrate
from app.parser_reconcile import reconcile


def seed(large):
    migrate()
    ops_contract.pause()
    raw=b'value\n'+((b'x'*999+b'\n')*130000 if large else b'synthetic\n')
    with connect() as conn:
        user=uuid4(); project=uuid4()
        conn.execute("INSERT INTO users(id,person_id,username,is_admin,eligible_roles) VALUES (%s,%s,%s,true,ARRAY['editor'])",(user,uuid4(),str(user)))
        conn.execute("INSERT INTO projects(id,name) VALUES (%s,'synthetic runtime drill')",(project,))
        conn.execute("INSERT INTO memberships VALUES (%s,%s,ARRAY['editor'])",(project,user))
        actor=Actor(user)
        job,_=service.create_job(conn,actor,project,'large' if large else 'small')
        contract=source_contracts.ContractInput.model_validate({'name':'synthetic','data_nature':'synthetic',
            'format':'CSV','fields':[{'name':'value','type':'STRING','length':1000}]}).model_dump()
        source,_=source_contracts.create(conn,actor,project,job['id'],contract)
        upload,_=uploads.begin(conn,actor,project,source['source_id'],{'contract_revision_id':str(source['id']),
            'business_date':'2026-10-29','batch_code':'DRILL','filename':'synthetic.csv','filename_confirmed':True,
            'size_bytes':len(raw),'digest':hashlib.sha256(raw).hexdigest()})
        for offset in range(0,len(raw),uploads.CHUNK_BYTES):
            uploads.append(conn,actor,project,upload['id'],offset,raw[offset:offset+uploads.CHUNK_BYTES])
        uploads.finalize(conn,actor,project,upload['id'])
    print('SEEDED')


def latest(conn):
    return conn.execute('SELECT * FROM source_uploads ORDER BY created_at DESC LIMIT 1').fetchone()


def main():
    action=sys.argv[1]
    if action=='seed':
        seed(len(sys.argv)>2 and sys.argv[2]=='large')
    elif action=='resume':
        ops_contract.resume(); print('RESUMED')
    elif action=='status':
        with connect() as conn:
            upload=latest(conn)
            attempt=conn.execute('SELECT * FROM parser_attempts WHERE upload_id=%s ORDER BY epoch DESC LIMIT 1',(upload['id'],)).fetchone()
            print('UNKNOWN' if attempt and attempt['status']=='UNKNOWN' else upload['status'])
    elif action=='verify-valid':
        with connect() as conn:
            upload=latest(conn)
            receipt=conn.execute('SELECT * FROM source_validations WHERE upload_id=%s',(upload['id'],)).fetchone()
            assert upload['status']=='VALID' and receipt['valid']
            assert receipt['source_digest']==upload['expected_digest']
            assert receipt['result']['result']['row_count']==1
            assert conn.execute('SELECT count(*) n FROM parser_attempts').fetchone()['n']==1
        print('VALID_ONCE')
    elif action=='verify-runtime':
        row=json.load(sys.stdin)[0]
        host=row['HostConfig']
        assert row['Config']['User']=='10001:10001'
        assert host['Memory']==2*1024**3 and host['NanoCpus']==1000000000 and host['PidsLimit']==32
        assert host['ReadonlyRootfs'] and 'ALL' in host['CapDrop']
        assert any('no-new-privileges' in item for item in host['SecurityOpt'])
        original=next(m for m in row['Mounts'] if m['Destination']=='/var/lib/etl-ai/artifacts')
        scratch=next(m for m in row['Mounts'] if m['Destination']=='/var/lib/etl-ai/parser-scratch')
        assert not original['RW'] and scratch['RW'] and original['Name']!=scratch['Name']
        assert all(value is None for value in row['NetworkSettings']['Ports'].values())
        print('RUNTIME_LIMITS_AND_MOUNTS_PASS')
    elif action=='reconcile':
        from parser_reconcile import stopped_evidence
        proof=stopped_evidence(json.load(sys.stdin))
        ops_contract.pause()
        with connect() as conn:
            upload=latest(conn)
            attempt=conn.execute('SELECT * FROM parser_attempts WHERE upload_id=%s',(upload['id'],)).fetchone()
        assert attempt['status']=='UNKNOWN'
        with connect() as conn:
            assert conn.execute('SELECT count(*) n FROM parser_attempts WHERE upload_id=%s',(upload['id'],)).fetchone()['n']==1
        assert not parser_dispatch.heartbeat(attempt)
        try:
            parser_dispatch.finish(attempt,{'valid':False,'code':'CSV_INVALID'})
        except DomainError as error:
            assert error.code=='PARSER_STALE_LEASE'
        else:
            raise AssertionError('expired worker accepted')
        reconcile(attempt['id'],attempt['epoch'],'Synthetic drill: killed container inspected stopped',proof,upload['created_by'])
        assert hashlib.sha256(uploads.path(upload,upload['original_id']).read_bytes()).hexdigest()==upload['expected_digest']
        with connect() as conn:
            assert latest(conn)['status']=='ABANDONED'
            assert not conn.execute('SELECT 1 FROM source_validations WHERE upload_id=%s',(upload['id'],)).fetchone()
        ops_contract.resume()
        assert parser_dispatch.claim(uuid4()) is None
        print('ABANDONED_NO_REPLAY_ORIGINAL_INTACT')
    else:
        raise ValueError('unknown drill action')


if __name__=='__main__':
    main()
