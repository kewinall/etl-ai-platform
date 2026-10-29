import os

import pytest
from app.reviews import requirements_completeness
from test_reviews import SPEC, admin, auth_env, review_project

__all__=['admin','auth_env','review_project']


def test_manual_questions_are_required_before_review():
    spec={**SPEC,'questions':[{'id':'Q1','question':'筆數是否計入 NULL？','answer':''}]}
    assert requirements_completeness(spec)=={'ready':False,'missing':[],'unresolved':['Q1']}
    assert requirements_completeness({**spec,'questions':[
        {'id':'Q1','question':'筆數是否計入 NULL？','answer':'使用 COUNT_ROWS；NULL 也計入。'}
    ]})['ready']
    duplicate={**spec,'questions':[spec['questions'][0],spec['questions'][0]]}
    assert requirements_completeness(duplicate)['missing']==['questions.2']


@pytest.mark.skipif(not os.environ.get('ETL_AI_DATABASE_URL'),reason='PostgreSQL required')
def test_unanswered_revision_blocks_s2_until_new_answered_revision(review_project):
    a,c,uid,base,job,payload=review_project
    route=base+f'/jobs/{job}'
    assert c.get(route+'/requirements-completeness').json()['ready']
    question={'id':'Q1','question':'筆數是否計入 NULL？','answer':''}
    pending=c.post(route+'/revisions',json={'spec':{**SPEC,'questions':[question]}},
                   headers={'If-Match':'"1"'})
    assert pending.status_code==201,pending.text
    incomplete=c.get(route+'/requirements-completeness')
    assert incomplete.status_code==200 and incomplete.json()['unresolved']==['Q1']
    assert incomplete.json()['revision_id']==pending.json()['id']
    stages=c.get(route+'/stages').json()['stages']
    assert stages[1]['stage']=='S2' and not stages[1]['ready']
    assert stages[1]['blocking_reason']=='SPEC_INCOMPLETE'
    blocked=c.post(route+'/reviews',json={**payload,'revision_id':pending.json()['id']})
    assert blocked.status_code==409 and blocked.json()['error']['code']=='SPEC_INCOMPLETE'
    assert blocked.json()['error']['details']['unresolved']==['Q1']
    answer={**question,'answer':'使用 COUNT_ROWS；NULL 也計入。'}
    resolved=c.post(route+'/revisions',json={'spec':{**SPEC,'questions':[answer]}},
                    headers={'If-Match':'"2"'})
    assert resolved.status_code==201,resolved.text
    assert c.get(route+'/requirements-completeness').json()['ready']
    proof=c.post(base+'/artifacts',json={'revision_id':resolved.json()['id'],
        'filename':'requirements-answered.txt','content':'人工核對 Q1：COUNT_ROWS，NULL 也計入。'})
    assert proof.status_code==201,proof.text
    review=c.post(route+'/reviews',json={**payload,'revision_id':resolved.json()['id'],
        'evidence':[{'artifact_id':proof.json()['id'],'kind':'requirements'}]})
    assert review.status_code==201,review.text
    other=a.post('/api/projects',json={'name':'Questions other','owner_id':uid}).json()['id']
    assert c.get(f'/api/projects/{other}/jobs/{job}/requirements-completeness').status_code==404
