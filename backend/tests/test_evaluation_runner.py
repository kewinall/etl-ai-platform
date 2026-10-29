from copy import deepcopy

import pytest
from app import evaluation_suite
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.evaluation_runner import evaluator_digest, run_evaluation
from app.testset_contract import TestPlan as Plan
from test_design_contract import field
from test_design_evaluation import simple


def payload():
    spec,contracts=simple([field('n','INT64')],{'op':'SELECT','columns':[{'source':'n','target':'n'}]})
    sid=next(iter(contracts))
    plan={'cases':[
        {'id':'positive','purpose':'exact integer','requirement_ids':['R1'],
         'samples':{sid:[{'n':'9223372036854775807'}]},
         'expected':{'kind':'ROWS','rows':[{'n':'9223372036854775807'}]}},
        {'id':'negative','purpose':'invalid integer','requirement_ids':['R1'],
         'samples':{sid:[{'n':'invalid'}]},'expected':{'kind':'ERROR','code':'INTEGER_INVALID'}}]}
    return {'design':Design.model_validate(spec).model_dump(),'contracts':contracts,'plan':Plan.model_validate(plan).model_dump()}


def test_isolated_suite_exact_results_and_clean_credentials(tmp_path,monkeypatch):
    monkeypatch.setenv('ETL_AI_DATABASE_URL','never-pass-to-child')
    data=payload(); original=deepcopy(data)
    result=run_evaluation(data,tmp_path)
    assert result['completed'],result
    assert result['input_digest']==digest(data)
    assert result['report']['status']=='PASS' and len(result['report']['cases'])==2
    assert result['report']['sample_only'] and not result['report']['execution_ready']
    assert result['isolation']['network']=='denied' and result['isolation']['address_space_mib']==512
    assert result['report']['testset_digest']==digest(data['plan'])
    assert data==original and list(tmp_path.iterdir())==[]
    assert len(evaluator_digest())==64


def test_expected_answer_is_not_replaced_with_actual(tmp_path):
    data=payload(); data['plan']['cases'][0]['expected']['rows'][0]['n']='1'
    result=run_evaluation(data,tmp_path)
    assert result['completed'] and result['report']['status']=='FAIL'
    assert result['report']['cases'][0]['comparison']['missing_rows']==1
    assert data['plan']['cases'][0]['expected']['rows'][0]['n']=='1'


def test_wrong_expected_error_and_unraised_error_fail(tmp_path):
    data=payload(); data['plan']['cases'][1]['expected']['code']='INTEGER_OVERFLOW'
    result=run_evaluation(data,tmp_path)
    assert result['completed'] and result['report']['cases'][1]['status']=='FAIL'
    data['plan']['cases'][0]['expected']={'kind':'ERROR','code':'INTEGER_INVALID'}
    result=run_evaluation(data,tmp_path)
    assert result['report']['cases'][0]['reason']=='EXPECTED_ERROR_NOT_RAISED'


def test_resource_failure_never_counts_as_expected_error(monkeypatch):
    def fail(*args): raise DomainError(422,'PREVIEW_TIME_LIMIT','injected time limit')
    monkeypatch.setattr(evaluation_suite,'evaluate',fail)
    with pytest.raises(DomainError,match='injected time limit'):
        evaluation_suite.run_suite(payload())


def test_supervisor_timeout_reaps_and_removes_scratch(tmp_path):
    result=run_evaluation(payload(),tmp_path,timeout=0)
    assert result=={'completed':False,'code':'EVALUATION_TIMEOUT'}
    assert list(tmp_path.iterdir())==[]


def test_invalid_configuration_is_not_a_data_case_failure(tmp_path):
    data=payload(); data['design']['output']='missing'
    result=run_evaluation(data,tmp_path)
    assert not result['completed'] and result['code']=='DESIGN_OUTPUT_MISSING'
