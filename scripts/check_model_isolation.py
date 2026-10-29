"""Reject Compose changes that leak platform authority into the P3 model service."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    raw = subprocess.check_output(
        ['docker','compose','-p','etl-ai-trial','-f','compose.yaml','config','--format','json'],
        cwd=ROOT,text=True)
    config=json.loads(raw)
    services=config['services']
    model=services['ai-model']
    controller=services['ai-controller']
    proxy=services['ai-proxy']
    assert set(services)=={'db','api','outbox','parser','ai-model','ai-controller','ai-proxy','web'}
    assert model.get('secrets') in (None,[])
    assert model.get('ports') in (None,[])
    assert set(model['networks'])=={'model_link'}
    assert config['networks']['model_link']['internal'] is True
    assert model['read_only'] is True and model['cap_drop']==['ALL']
    assert 'no-new-privileges:true' in model['security_opt']
    assert int(model['mem_limit'])<=2*1024**3 and model['pids_limit']<=64
    assert set(model['environment'])=={'CODEX_HOME','ETL_AI_MODEL_WORK',
                                      'ETL_AI_MODEL_SOCKET','ETL_AI_MODEL','ETL_AI_MODEL_PROXY',
                                      'ETL_AI_WAIT_FOR_LOGIN'}
    assert model['environment']['ETL_AI_MODEL']=='gpt-6.1-sol'
    assert model['environment']['ETL_AI_MODEL_PROXY']=='http://ai-proxy:3128'
    assert model['environment']['ETL_AI_WAIT_FOR_LOGIN']=='1'
    model_mounts={mount['target']:mount for mount in model['volumes']}
    assert set(model_mounts)=={'/var/lib/etl-ai-model/codex-home','/run/etl-ai-model'}
    assert model_mounts['/var/lib/etl-ai-model/codex-home']['source']=='model_auth'
    assert model_mounts['/run/etl-ai-model']['source']=='model_socket'
    assert all(mount['type']=='volume' for mount in model_mounts.values())
    assert any(item.startswith('/var/lib/etl-ai-model/work:') for item in model['tmpfs'])
    assert set(controller['networks'])=={'internal'}
    assert controller['read_only'] is True and controller['cap_drop']==['ALL']
    assert controller.get('ports') in (None,[])
    assert {secret['source'] for secret in controller['secrets']}=={'db_password'}
    assert len(controller['volumes'])==1
    socket=controller['volumes'][0]
    assert socket['source']=='model_socket' and socket['target']=='/run/etl-ai-model'
    assert socket['read_only'] is True
    assert set(proxy['networks'])=={'model_link','model_egress'}
    assert proxy['networks']['model_egress']['gw_priority']==1
    assert config['networks']['model_egress'].get('internal') is not True
    assert proxy.get('ports') in (None,[]) and proxy.get('secrets') in (None,[])
    assert proxy.get('volumes') in (None,[]) and proxy.get('environment') in (None,{})
    assert proxy['read_only'] is True and proxy['cap_drop']==['ALL']
    assert proxy['mem_limit']==str(256*1024**2) and proxy['pids_limit']<=32
    assert 'no-new-privileges:true' in proxy['security_opt']
    for service in (model,controller,proxy):
        assert all('/var/run/docker.sock' not in str(mount) for mount in service.get('volumes',[]))
        assert all('artifacts' not in str(mount) for mount in service.get('volumes',[]))
    assert all('model_egress' not in value['networks'] for key,value in services.items() if key!='ai-proxy')
    assert all('model_link' not in value['networks'] for key,value in services.items()
               if key not in {'ai-proxy','ai-model'})
    print('model Compose isolation PASS')


if __name__=='__main__':
    main()
