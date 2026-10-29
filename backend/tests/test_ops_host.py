"""Pure host-operator safety tests; no Docker daemon or private state access."""
import io
import sys
import tarfile
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
import trial_ops as ops
import trial_recovery as recovery


def test_reject_foreign_volume_before_any_docker_call(monkeypatch):
    def forbidden(*args,**kwargs):
        raise AssertionError('external call must not happen')
    monkeypatch.setattr(ops,'run',forbidden)
    for name in ['postgres-rag','etl-ai-trial-pgdata-../other','etl-ai-trial-artifacts-ABC','other']:
        with pytest.raises(RuntimeError,match='outside'):
            ops.check_volume(name)


def test_parser_service_selection_preserves_old_release_and_stops_all_writers():
    old={'release':{'config':{'services':dict.fromkeys(['db','api','outbox','web'])}}}
    new={'release':{'config':{'services':dict.fromkeys(['db','api','outbox','parser','web'])}}}
    assert ops.writer_services(old)==['api','outbox']
    assert ops.writer_services(new)==['api','outbox','parser']
    assert ops.platform_services(old)==['db','api','outbox','web']
    assert ops.platform_services(new)==['db','api','outbox','parser','web']


def test_model_services_join_maintenance_barrier_without_changing_old_releases():
    record={'release':{'config':{'services':dict.fromkeys(
        ['db','api','outbox','parser','ai-model','ai-controller','web'])}}}
    assert ops.platform_services(record)==['db','api','outbox','parser','ai-model','ai-controller','web']
    assert ops.writer_services(record)==['api','outbox','parser','ai-model','ai-controller']
    proxied={'release':{'config':{'services':dict.fromkeys(
        ['db','api','outbox','parser','ai-proxy','ai-model','ai-controller','web'])}}}
    assert ops.platform_services(proxied)==['db','api','outbox','parser','ai-proxy',
                                            'ai-model','ai-controller','web']
    assert ops.writer_services(proxied)==['api','outbox','parser','ai-proxy',
                                          'ai-model','ai-controller']


def test_upgrade_memory_counts_only_new_services_and_keeps_margin():
    previous={'release':{'config':{'services':dict.fromkeys(
        ['db','api','outbox','parser','ai-model','ai-controller','web'])}}}
    target={'config':{'services':dict.fromkeys(
        ['db','api','outbox','parser','ai-proxy','ai-model','ai-controller','web'])}}
    assert ops.upgrade_memory_gib(previous,target)==1.5
    assert ops.upgrade_memory_gib(None,target)==9.5
    p2={'release':{'config':{'services':dict.fromkeys(['db','api','outbox','parser','web'])}}}
    assert ops.upgrade_memory_gib(p2,target)==4.5


def test_new_parser_volume_is_separate_and_old_recovery_keeps_data(tmp_path,monkeypatch):
    monkeypatch.setattr(ops,'STATE',tmp_path)
    created=[]
    monkeypatch.setattr(ops,'create_volume',created.append)
    monkeypatch.setattr(ops,'check_volume',lambda _:None)
    config={'services':{},'volumes':{'pgdata':{},'artifacts':{},'parser_scratch':{}},'secrets':{}}
    release={'config':config}
    original={'pgdata':'original-db','artifacts':'original-files'}
    record=ops.make_record(release,original,tmp_path/'secrets')
    assert len(created)==1 and 'parser_scratch' in created[0]
    assert original=={'pgdata':'original-db','artifacts':'original-files'}
    assert record['volumes']['pgdata']=='original-db'
    old={'config':{**config,'volumes':{'pgdata':{},'artifacts':{}}}}
    restored=ops.make_record(old,record['volumes'],tmp_path/'secrets')
    assert restored['volumes']==original
    assert len(created)==1  # No deletion or replacement of retained scratch/data.


def test_model_volumes_are_private_and_removed_only_from_older_release_record(tmp_path,monkeypatch):
    monkeypatch.setattr(ops,'STATE',tmp_path)
    created=[]
    monkeypatch.setattr(ops,'create_volume',created.append)
    monkeypatch.setattr(ops,'check_volume',lambda _:None)
    config={'services':{'ai-model':{},'ai-controller':{}},
            'volumes':{key:{} for key in ['pgdata','artifacts','parser_scratch','model_auth','model_socket']},
            'secrets':{}}
    original={'pgdata':'original-db','artifacts':'original-files','parser_scratch':'original-scratch'}
    record=ops.make_record({'config':config},original,tmp_path/'secrets')
    assert set(record['volumes'])==set(config['volumes'])
    assert len(created)==2 and all('model_' in name for name in created)
    old={'config':{**config,'volumes':{key:{} for key in ['pgdata','artifacts','parser_scratch']}}}
    restored=ops.make_record(old,record['volumes'],tmp_path/'secrets')
    assert restored['volumes']==original
    assert len(created)==2


def test_release_requires_success_full_sha_and_fixed_images(monkeypatch):
    release = {'commit':'a'*40,'project_id':2,'ci_status':'success','images':{k:'sha256:'+'b'*64 for k in ['api','web','db']}}
    monkeypatch.setattr(ops,'image_id',lambda value:value)
    ops.validate_release(release)
    for bad in [{**release,'commit':'main'},{**release,'ci_status':'running'},{**release,'project_id':1},
                {**release,'images':{'api':'latest','web':'latest','db':'latest'}}]:
        with pytest.raises(RuntimeError):
            ops.validate_release(bad)
    with_model={**release,'config':{'services':{'ai-model':{},'ai-controller':{}}}}
    with pytest.raises(RuntimeError,match='incomplete'):
        ops.validate_release(with_model)
    ops.validate_release({**with_model,'images':{**release['images'],'model':'sha256:'+'c'*64}})
    with_proxy={**with_model,'config':{'services':{'ai-model':{},'ai-controller':{},'ai-proxy':{}}}}
    with pytest.raises(RuntimeError,match='incomplete'):
        ops.validate_release({**with_proxy,'images':{**release['images'],'model':'sha256:'+'c'*64}})
    ops.validate_release({**with_proxy,'images':{**release['images'],
                                               'model':'sha256:'+'c'*64,'proxy':'sha256:'+'d'*64}})


def test_private_state_atomic_and_no_secret_in_json(tmp_path):
    path = tmp_path/'state.json'
    ops.private_json(path,{'commit':'a'*40})
    assert path.stat().st_mode & 0o777==0o600
    assert ops.load(path)=={'commit':'a'*40}
    assert list(tmp_path.iterdir())==[path]


def test_archive_validation_blocks_traversal_and_symlinks(tmp_path):
    for name,kind in [('../escape',tarfile.REGTYPE),('/absolute',tarfile.REGTYPE),
                      (str(uuid4())+'/'+str(uuid4()),tarfile.SYMTYPE),('config.toml',tarfile.REGTYPE)]:
        path = tmp_path/'bad.tar'
        with tarfile.open(path,'w') as archive:
            item = tarfile.TarInfo(name); item.type=kind; item.size=0
            archive.addfile(item,io.BytesIO())
        with pytest.raises(RuntimeError):
            recovery.validate_artifact_tar(path)
    path = tmp_path/'good.tar'
    with tarfile.open(path,'w') as archive:
        item = tarfile.TarInfo(str(uuid4())+'/'+str(uuid4())); item.size=3
        archive.addfile(item,io.BytesIO(b'abc'))
    recovery.validate_artifact_tar(path)


def test_source_archive_paths_require_exact_uuid_hierarchy(tmp_path):
    good='sources/'+'/'.join(str(uuid4()) for _ in range(5))
    for name,valid in [(good,True),(good+'/extra',False),(good.rsplit('/',1)[0],False),
                       ('sources/../../escape',False),(good.rsplit('/',1)[0]+'/name.csv',False)]:
        path=tmp_path/'source.tar'
        with tarfile.open(path,'w') as archive:
            item=tarfile.TarInfo(name); item.size=3
            archive.addfile(item,io.BytesIO(b'abc'))
        if valid:
            recovery.validate_artifact_tar(path)
        else:
            with pytest.raises(RuntimeError):
                recovery.validate_artifact_tar(path)


def test_intake_archive_paths_require_exact_uuid_hierarchy(tmp_path):
    good='intakes/'+'/'.join(str(uuid4()) for _ in range(4))
    for name,valid in [(good,True),(good+'/extra',False),(good.rsplit('/',1)[0],False),
                       ('intakes/../../escape',False),(good.rsplit('/',1)[0]+'/name.csv',False)]:
        path=tmp_path/'intake.tar'
        with tarfile.open(path,'w') as archive:
            item=tarfile.TarInfo(name); item.size=3
            archive.addfile(item,io.BytesIO(b'abc'))
        if valid:
            recovery.validate_artifact_tar(path)
        else:
            with pytest.raises(RuntimeError):
                recovery.validate_artifact_tar(path)


def test_bundle_requires_exact_regular_members(tmp_path):
    path = tmp_path/'bundle.tar'
    names = ['database.dump','artifacts.tar','db_password','identity_key','manifest.json']
    with tarfile.open(path,'w') as archive:
        for name in names:
            item = tarfile.TarInfo(name); item.size=0; archive.addfile(item,io.BytesIO())
    recovery.validate_bundle(path)
    with tarfile.open(path,'a') as archive:
        item = tarfile.TarInfo('extra'); archive.addfile(item,io.BytesIO())
    with pytest.raises(RuntimeError):
        recovery.validate_bundle(path)


def test_bootstrap_stream_is_private_before_token_copy(tmp_path,monkeypatch,capsys):
    (tmp_path/'.secrets').mkdir(mode=0o700)
    monkeypatch.setattr(ops,'ROOT',tmp_path)
    monkeypatch.setattr(ops,'compose',lambda *args:'synthetic-api')
    destination=tmp_path/'.secrets'/'first-admin-activation.txt'
    def stream(args,**kwargs):
        assert args[:3]==['docker','exec','synthetic-api']
        assert destination.stat().st_mode & 0o777==0o600
        kwargs['stdout'].write(b'http://synthetic/#activate=test-only')
    monkeypatch.setattr(ops,'run',stream)
    ops.bootstrap({})
    assert destination.read_bytes()==b'http://synthetic/#activate=test-only'
    assert 'test-only' not in capsys.readouterr().out
    with pytest.raises(RuntimeError,match='already exists'):
        ops.bootstrap({})


@pytest.mark.parametrize('compatible',[True,False])
def test_rollback_policy_preserves_scene_and_uses_verified_isolated_restore(tmp_path,monkeypatch,compatible):
    """Exercise rollback selection with injected Docker boundary; real restore
    bytes/DB equality is independently checked by the maintenance drill."""
    source={'id':'new','release':{'schema':{'001':'a','002':'b'}},'volumes':{'pgdata':'failed-db','artifacts':'failed-blobs'},'secret_dir':'private'}
    previous={'id':'old','release':{'schema':source['release']['schema'] if compatible else {'001':'a'}},
              'backup_record':str(tmp_path/'verified.json')}
    ops.private_json(tmp_path/'previous.json',previous)
    ops.private_json(tmp_path/'verified.json',{'status':'COMPLETE','snapshot':'verified'})
    calls=[]
    monkeypatch.setattr(recovery,'STATE',tmp_path)
    monkeypatch.setattr(recovery,'current',lambda:source)
    monkeypatch.setattr(recovery,'resource_gate',lambda _:None)
    monkeypatch.setattr(recovery,'stop_dispatch',lambda r:calls.append(('pause',r['id'])))
    monkeypatch.setattr(recovery,'app_command',lambda *args:{'schema':source['release']['schema']})
    def backup(record,*,resume):
        assert record==source and resume is False
        calls.append(('checkpoint',record['id']))
        return tmp_path/'checkpoint.json'
    monkeypatch.setattr(recovery,'backup_verify',backup)
    def restore(verified):
        assert verified['status']=='COMPLETE'
        calls.append(('restore','verified'))
        return {'id':'restored','release':previous['release'],'volumes':{'pgdata':'new-db','artifacts':'new-blobs'}}
    monkeypatch.setattr(recovery,'restore_verified',restore)
    monkeypatch.setattr(recovery,'make_record',lambda release,volumes,secret_dir:{'id':'compatible','release':release,'volumes':volumes})
    monkeypatch.setattr(recovery,'compose',lambda record,*args:calls.append(('compose',args)))
    monkeypatch.setattr(recovery,'start',lambda r:calls.append(('start',r['id'])))
    monkeypatch.setattr(recovery,'smoke',lambda r:calls.append(('smoke',r['id'])))
    recovery.rollback()
    result=ops.load(tmp_path/'current.json')
    assert ops.load(tmp_path/'previous.json')==source
    assert (result['volumes']==source['volumes']) is compatible
    assert calls[:2]==[('pause','new'),('checkpoint','new')]
    assert ('restore','verified') in calls if not compatible else ('restore','verified') not in calls
    assert ('compose',('stop','web','api','outbox','db')) in calls
    evidence=ops.load(next((tmp_path/'evidence').glob('rollback-*.json')))
    assert evidence['automatic_replay'] is False and evidence['dispatch']=='paused'
    assert not (tmp_path/'pending.json').exists()
