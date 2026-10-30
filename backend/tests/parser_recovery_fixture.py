"""Nonempty recovery fixture; prints only deterministic manifests and digests."""
import hashlib
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from app import active_sources, ops_contract, source_intakes, uploads
from app.access import Actor
from app.db import connect
from app.identity import bootstrap_token
from app.migrate import migrate
from app.parse_worker import run_once
from psycopg.conninfo import make_conninfo
from test_active_sources import choose, ready_upload
from test_auth import ORIGIN, activate, client, create_user, sign_in
from test_design_versions import payload as design_payload
from test_design_versions import save as save_design
from test_evaluation_receipts import run as run_evaluation
from test_reviews import approve, submit
from test_source_contracts import CONTRACT
from test_testsets import confirm, plan
from test_testsets import save as save_testset
from test_uploads import source

mode=sys.argv[1]
assert mode in {'seed','verify'}
original=os.environ['ETL_AI_DATABASE_URL']
if mode=='seed':
    with psycopg.connect(original) as conn:
        conn.execute('CREATE SCHEMA parser_recovery')
os.environ['ETL_AI_DATABASE_URL']=make_conninfo(original,options='-csearch_path=parser_recovery')
migrate()
if mode=='seed':
    with tempfile.TemporaryDirectory() as directory:
        root=Path(directory)
        key=root/'key'; key.write_bytes(secrets.token_bytes(32))
        os.environ.update(ETL_AI_IDENTITY_KEY_FILE=str(key),ETL_AI_ORIGIN=ORIGIN,ETL_AI_MODE='trial_http')
        a=client(); password=secrets.token_urlsafe(20)
        assert activate(a,bootstrap_token(),'restore-owner',password).status_code==200
        assert sign_in(a,'restore-owner',password).status_code==200
        c,_,uid=create_user(a,roles=['project_admin','editor','reviewer','data_reader','source_owner'])
        project=a.post('/api/projects',json={'name':'Parser recovery','owner_id':uid}).json()['id']
        base=f'/api/projects/{project}'
        assert c.put(base+f'/members/{uid}',json={'roles':['project_admin','editor','reviewer','data_reader','source_owner']}).status_code==200
        job=c.post(base+'/jobs',json={'name':'Restore dataset'}).json()['id']
        revision=c.post(base+f'/jobs/{job}/revisions',json={'spec':{'requirements':'保留 id 與 amount','sources':[{'name':'synthetic','fields':['id','amount']}],'target':'synthetic.copied'}},headers={'If-Match':'"0"'})
        assert revision.status_code==201
        s=source(c,base,job)
        for version,raw in enumerate([b'id,amount\n001,10.25\n',b'id,amount\n002,20.50\n']):
            upload=ready_upload(c,base,s,root,raw)
            selected=choose(c,base,s,upload,version)
            assert selected.status_code==(201 if version==0 else 200),selected.text
        design=save_design(c,base,job,design_payload(c,base,job,revision.json()['id'],source_value=s))
        assert design.status_code==201
        route=base+f'/jobs/{job}/testset'
        testset=save_testset(c,route,{'design_revision_id':design.json()['id'],
            'plan':plan(s['source_id']),'change_reason':'合成初始答案與復原核對'})
        assert testset.status_code==201,testset.text
        env=c.post(base+'/environments',json={'name':'Recovery trial','mode':'TRIAL'}).json()['id']
        assert c.put(base+f'/environments/{env}/grants/{uid}',json={'actions':['review']}).status_code==200
        assert confirm(c,route,testset.json(),env).status_code==201
        context=c.get(route+f'/revisions/{testset.json()["id"]}/confirmation-context',params={'environment_id':env}).json()
        evaluated=run_evaluation(c,base,job,{'testset_revision_id':testset.json()['id'],
            'environment_id':env,'fingerprint':context['fingerprint']})
        assert evaluated.status_code==201 and evaluated.json()['status']=='PASS',evaluated.text
        artifact=c.post(base+'/artifacts',json={'revision_id':revision.json()['id'],
            'filename':'requirements.txt','content':'合成復原 fixture：保留 id 與 amount 精確值。'}).json()['id']
        review={'revision_id':revision.json()['id'],'environment_id':env,'stage':2,'reviewer_id':uid,
                'evidence':[{'artifact_id':artifact,'kind':'requirements'}]}
        assert approve(c,base,submit(c,base,job,review)).status_code==200
        intent=c.post(base+f'/jobs/{job}/design/revisions/{design.json()["id"]}/intent',
            json={'design_digest':design.json()['design_digest'],'confirmed':True,'metrics':[]},
            headers={'If-Match':'"1"'})
        assert intent.status_code==201,intent.text
        assert approve(c,base,submit(c,base,job,{**review,'stage':3,'evidence':[],
            'design_revision_id':design.json()['id']})).status_code==200
        candidate=c.post(base+f'/jobs/{job}/candidates',json={
            'design_revision_id':design.json()['id'],'environment_id':env,
            'business_date':'2026-10-29','batch_code':'B01'})
        assert candidate.status_code==201,candidate.text
        candidate_status=c.get(base+f'/jobs/{job}/candidates/{candidate.json()["id"]}')
        assert candidate_status.status_code==200 and candidate_status.json()['basis_current']
        assert candidate_status.json()['execution_ready'] is False
        intake_raw=b'file_first_id,amount\n003,30.75\n'
        intake_data=source_intakes.IntakeInput(filename='file-first.csv',format='CSV',
            size_bytes=len(intake_raw),digest=hashlib.sha256(intake_raw).hexdigest()).model_dump()
        actor=Actor(UUID(uid)); project_id=UUID(project); job_id=UUID(job)
        with connect() as conn:
            intake,_=source_intakes.begin(conn,actor,project_id,job_id,intake_data)
        with connect() as conn:
            source_intakes.append(conn,actor,project_id,intake['id'],0,intake_raw)
            source_intakes.finalize(conn,actor,project_id,intake['id'])
        assert run_once(uuid4(),root/'scratch')
        intake_route=base+f'/intakes/{intake["id"]}'
        adoption=c.get(intake_route+'/adoption-context').json()
        contract={**CONTRACT,'name':'File first recovery','owner_user_id':uid,'required':False,
                  'fields':[{'name':'file_first_id','type':'STRING','nullable':False},
                            {'name':'amount','type':'DECIMAL','precision':38,'scale':2}]}
        adopted=c.post(intake_route+'/adopt',json={'fingerprint':adoption['fingerprint'],
            'acknowledged':True,'contract':contract,'business_date':'2026-10-29','batch_code':'B01'})
        assert adopted.status_code==201,adopted.text
        adopted_upload=adopted.json()['upload']
        assert run_once(uuid4(),root/'scratch-adopted')
        owner_context=c.get(base+f'/uploads/{adopted_upload["id"]}/source-confirmation').json()
        confirmed=c.post(base+f'/uploads/{adopted_upload["id"]}/source-confirmation',
            json={'fingerprint':owner_context['fingerprint'],'acknowledged':True})
        assert confirmed.status_code==201,confirmed.text
        c.close(); a.close()
with connect() as conn:
    job=conn.execute("SELECT id,project_id FROM jobs WHERE name='Restore dataset'").fetchone()
    ready=active_sources.readiness(conn,job['project_id'],job['id'],'2026-10-29','B01')
    assert ready['status']=='READY_FOR_MANUAL_START' and ready['automatic_start'] is False
    for table,count in [('source_uploads',3),('source_validations',3),('source_confirmations',3),('source_intakes',1),('intake_chunks',1),('intake_validations',1),('parser_attempts',4),('active_sources',1),('source_selection_history',2),('queue_tasks',0),('design_revisions',1),('design_source_bindings',1),('design_intent_confirmations',1),('testset_revisions',1),('oracle_confirmations',1),('evaluation_receipts',1),('review_items',2),('approvals',2),('generated_candidates',1)]:
        from psycopg import sql
        assert conn.execute(sql.SQL('SELECT count(*) n FROM {}').format(sql.Identifier(table))).fetchone()['n']==count
    assert not conn.execute("SELECT 1 FROM parser_attempts WHERE status!='COMPLETED'").fetchone()
    generated=conn.execute('SELECT hpl_bytes,hpl_sha256,manifest FROM generated_candidates').fetchone()
    assert hashlib.sha256(generated['hpl_bytes']).hexdigest()==generated['hpl_sha256']
    assert generated['manifest']['execution_ready'] is False
    assert len(source_intakes.storage_manifest(conn))==2
    adopted=conn.execute('SELECT * FROM source_uploads WHERE intake_id IS NOT NULL').fetchone()
    intake=source_intakes.get(conn,adopted['project_id'],adopted['intake_id'])
    assert uploads.path(adopted,adopted['original_id'])==source_intakes.path(intake,intake['original_id'])
    assert uploads.path(adopted,adopted['original_id']).read_bytes()==b'file_first_id,amount\n003,30.75\n'
    intent_digest=conn.execute('SELECT intent_digest FROM design_intent_confirmations').fetchone()['intent_digest']
    change_reason=conn.execute('SELECT change_reason FROM testset_revisions').fetchone()['change_reason']
    assert change_reason=='合成初始答案與復原核對'
print(json.dumps({'manifest':ops_contract.manifest(),'dataset_digest':ready['dataset_digest'],
                  'intent_digest':intent_digest,'change_reason':change_reason,'status':ready['status']},sort_keys=True))
