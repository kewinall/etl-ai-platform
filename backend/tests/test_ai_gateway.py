"""P3-01 adapter safety tests with a fake CLI; no model call or credential use."""
from pathlib import Path

import pytest
from app.ai_gateway import GatewayError, ProposalInput, build_prompt, run_codex
from pydantic import ValidationError


def request():
    return ProposalInput(version='p3-proposal-input-v1', data_policy='SYNTHETIC',
                         revision_digest='a' * 64,
                         requirements_text='依 region 統計 customer_id 非 NULL 筆數。',
                         sources=[{'name':'customers','fields':[
                             {'name':'region','type':'STRING'}, {'name':'customer_id','type':'STRING'}]}])


def directories(tmp_path):
    home=tmp_path/'dedicated-codex-home'
    work=tmp_path/'attempts'
    home.mkdir(mode=0o700)
    work.mkdir(mode=0o700)
    return home,work


def fake_cli(tmp_path,body):
    path=tmp_path/'fake-codex'
    path.write_text('#!/usr/bin/env python3\n'+body,encoding='utf-8')
    path.chmod(0o700)
    return str(path)


def test_only_synthetic_structured_input_can_cross_gateway():
    value=build_prompt(request())
    assert b'customer_id' in value and b'NULL' in value
    for change in [{'data_policy':'APPROVED_DEIDENTIFIED'}, {'unknown':'raw-file'}]:
        with pytest.raises(ValidationError):
            ProposalInput.model_validate({**request().model_dump(),**change})
    with pytest.raises(GatewayError,match='MODEL_INPUT_INVALID'):
        build_prompt(request().model_copy(update={'data_policy':'REAL'}))
    large=request().model_dump()
    large['sources']=[{'name':'s1','fields':[{'name':f'field_{i}','type':'STRING',
                      'description':'x'*500} for i in range(200)]},
                      {'name':'s2','fields':[{'name':f'other_{i}','type':'STRING',
                      'description':'x'*500} for i in range(200)]}]
    with pytest.raises(GatewayError,match='MODEL_INPUT_TOO_LARGE'):
        build_prompt(ProposalInput.model_validate(large))


def test_codex_argv_private_environment_schema_and_usage(tmp_path,monkeypatch):
    home,work=directories(tmp_path)
    monkeypatch.setenv('OPENAI_API_KEY','must-not-inherit')
    monkeypatch.setenv('ETL_AI_DATABASE_PASSWORD','must-not-inherit')
    monkeypatch.setenv('HTTP_PROXY','http://untrusted.invalid:3128')
    monkeypatch.setenv('HTTPS_PROXY','http://untrusted.invalid:3128')
    monkeypatch.setenv('ETL_AI_MODEL_PROXY','http://ai-proxy:3128')
    script=fake_cli(tmp_path,'''import json,os,sys
args=sys.argv[1:]
assert args[:2]==['exec','--json']
assert '--ephemeral' in args and '--ignore-user-config' in args and '--ignore-rules' in args
assert args[args.index('--sandbox')+1]=='read-only'
assert args[args.index('--model')+1]=='fixed-test-model'
assert args[-1]=='-'
assert set(os.environ)=={'PATH','HOME','CODEX_HOME','LANG','HTTP_PROXY','HTTPS_PROXY','ALL_PROXY'}
assert os.environ['HTTP_PROXY']==os.environ['HTTPS_PROXY']==os.environ['ALL_PROXY']=='http://ai-proxy:3128'
assert 'OPENAI_API_KEY' not in os.environ and 'ETL_AI_DATABASE_PASSWORD' not in os.environ
assert os.getcwd()==os.environ['HOME'] and os.environ['CODEX_HOME'].endswith('dedicated-codex-home')
assert json.load(open(args[args.index('--output-schema')+1]))['additionalProperties'] is False
assert 'customer_id' in sys.stdin.read()
value={'version':'p3-proposal-v1','summary':'候選統計','ambiguities':[],
       'questions':['是否排除空字串？'],'proposed_rules':[],
       'unsupported':[],'evidence_refs':['requirements_text']}
with open(args[args.index('--output-last-message')+1],'w') as f: json.dump(value,f)
print(json.dumps({'type':'turn.completed','usage':{'input_tokens':12,'output_tokens':6}}))
''')
    proposal,usage=run_codex(request(),model='fixed-test-model',codex_home=home,
                             work_root=work,executable=script)
    assert proposal.questions==['是否排除空字串？']
    assert usage=={'input_tokens':12,'output_tokens':6}
    assert list(work.iterdir())==[]


def test_unapproved_model_proxy_is_rejected_before_invocation(tmp_path,monkeypatch):
    home,work=directories(tmp_path)
    monkeypatch.setenv('ETL_AI_MODEL_PROXY','http://untrusted.invalid:3128')
    with pytest.raises(GatewayError,match='MODEL_PROXY_POLICY'):
        run_codex(request(),model='fixed-test-model',codex_home=home,work_root=work)
    assert list(work.iterdir())==[]


def test_model_cannot_expand_capability(tmp_path):
    home,work=directories(tmp_path)
    script=fake_cli(tmp_path,'''import json,sys
args=sys.argv[1:]
value={'version':'p3-proposal-v1','summary':'候選','ambiguities':[],
       'questions':[],'proposed_rules':[{'operation':'EXEC_SQL','description':'write',
       'evidence_refs':[]}],'unsupported':[],'evidence_refs':[]}
with open(args[args.index('--output-last-message')+1],'w') as f: json.dump(value,f)
print(json.dumps({'type':'turn.completed'}))
''')
    with pytest.raises(GatewayError,match='MODEL_OUTPUT_INVALID'):
        run_codex(request(),model='fixed-test-model',codex_home=home,work_root=work,executable=script)
    assert list(work.iterdir())==[]


def test_structured_quota_or_auth_failure_pauses_without_parsing_stderr(tmp_path):
    home,work=directories(tmp_path)
    for code,expected in [('usage_limit_exceeded','MODEL_QUOTA_REACHED'),
                          ('authentication_error','MODEL_AUTH_REQUIRED'),
                          ('unrecognized_failure','MODEL_INVOCATION_FAILED')]:
        script=fake_cli(tmp_path,f'''import json,sys
print(json.dumps({{'type':'turn.failed','error':{{'code':{code!r}}}}}))
print('quota reached',file=sys.stderr)
sys.exit(1)
''')
        with pytest.raises(GatewayError,match=expected):
            run_codex(request(),model='fixed-test-model',codex_home=home,
                      work_root=work,executable=script)
        assert list(work.iterdir())==[]


def test_timeout_kills_child_before_removing_attempt(tmp_path):
    home,work=directories(tmp_path)
    script=fake_cli(tmp_path,'''import time
time.sleep(30)
''')
    with pytest.raises(GatewayError,match='MODEL_TIMEOUT'):
        run_codex(request(),model='fixed-test-model',codex_home=home,work_root=work,
                  executable=script,timeout=1)
    assert list(work.iterdir())==[]


def test_controller_disconnect_kills_and_reaps_model_child(tmp_path):
    home,work=directories(tmp_path)
    marker=tmp_path/'started'
    script=fake_cli(tmp_path,f'''import time
open({str(marker)!r},'w').write('started')
time.sleep(30)
''')
    with pytest.raises(GatewayError,match='MODEL_CANCELLED'):
        run_codex(request(),model='fixed-test-model',codex_home=home,work_root=work,
                  executable=script,cancelled=marker.exists)
    assert list(work.iterdir())==[]


def test_reject_default_home_and_unconfigured_model(tmp_path):
    home,work=directories(tmp_path)
    with pytest.raises(GatewayError,match='MODEL_NOT_CONFIGURED'):
        run_codex(request(),model='',codex_home=home,work_root=work)
    with pytest.raises(GatewayError,match='DEDICATED_CODEX_HOME_REQUIRED'):
        run_codex(request(),model='fixed-test-model',codex_home=Path.home()/'.codex',work_root=work)


def test_output_cap_is_enforced_before_json_parse(tmp_path):
    home,work=directories(tmp_path)
    script=fake_cli(tmp_path,'''import sys
args=sys.argv[1:]
with open(args[args.index('--output-last-message')+1],'w') as f: f.write('x'*1_000_001)
''')
    with pytest.raises(GatewayError,match='MODEL_OUTPUT_LIMIT'):
        run_codex(request(),model='fixed-test-model',codex_home=home,work_root=work,executable=script)
    assert list(work.iterdir())==[]


def test_runaway_event_output_is_stopped_before_timeout(tmp_path):
    home,work=directories(tmp_path)
    script=fake_cli(tmp_path,'''import sys,time
sys.stdout.write('x'*8_100_000)
sys.stdout.flush()
time.sleep(30)
''')
    with pytest.raises(GatewayError,match='MODEL_OUTPUT_LIMIT'):
        run_codex(request(),model='fixed-test-model',codex_home=home,work_root=work,
                  executable=script,timeout=10)
    assert list(work.iterdir())==[]
