import ctypes
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as NS
import queue
import threading
import pytest
from nova.infrastructure.windows_memory import snapshot, fresh, process_counters, PerformanceInformation
from nova.infrastructure.resource_journal import ResourceJournal
from nova.api.calibration_schemas import Calibration
from nova.integrations.local_speech import LocalSpeech
from nova.domain.memory_replay import replay, admission, legacy


def memory(available=500.,commit=2000.,valid=True):
    return dict(utc_ms=1,monotonic_ms=100.,duration_ms=1.,valid=valid,reason='ok' if valid else 'api_failed',
                available_mib=available,commit_total_mib=1000.,commit_limit_mib=1000.+commit,commit_headroom_mib=commit)


def journal():
    return ResourceJournal(system=memory,process=lambda pid:dict(valid=True,rss_mib=20.,private_commit_mib=30.))


def tool(monkeypatch):
    path=Path(__file__).parents[3]/'scripts/memory_calibration.py'
    monkeypatch.syspath_prepend(str(path.parent))
    spec=importlib.util.spec_from_file_location('memory_calibration_test',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def test_windows_units_and_x64_layout():
    raw=NS(PageSize=4096,PhysicalTotal=2048,PhysicalAvailable=512,CommitTotal=1024,CommitLimit=4096)
    result=snapshot(read=lambda:raw)
    assert result['valid'] and result['available_mib']==2 and result['commit_headroom_mib']==12
    if ctypes.sizeof(ctypes.c_void_p)==8:assert ctypes.sizeof(PerformanceInformation)==104
    assert fresh(result,result['monotonic_ms']+10,50)
    assert not fresh(result,result['monotonic_ms']+100,50)
    assert not fresh(result,result['monotonic_ms']-1,50)


@pytest.mark.parametrize('change',[dict(PageSize=0),dict(CommitTotal=99999),dict(PhysicalAvailable=99999),dict(CommitLimit=-1)])
def test_bad_native_values_are_unknown_not_capacity(change):
    values=dict(PageSize=4096,PhysicalTotal=2048,PhysicalAvailable=512,CommitTotal=1024,CommitLimit=4096)
    values.update(change)
    result=snapshot(read=lambda:NS(**values))
    assert not result['valid'] and result['available_mib'] is None and result['reason']=='invalid_counters'


def test_api_failure_and_slow_collection_are_visible():
    def fail():raise OSError('synthetic')
    assert snapshot(read=fail)['reason']=='api_failed'
    times=iter([0.,2.])
    result=snapshot(read=lambda:NS(PageSize=4096,PhysicalTotal=2048,PhysicalAvailable=512,CommitTotal=1024,CommitLimit=4096),clock=lambda:next(times))
    assert not result['valid'] and result['reason']=='stale'


def test_private_missing_is_not_zero_and_no_sensitive_process_reads():
    ps=NS(Process=lambda pid:NS(memory_info=lambda:NS(rss=1048576)))
    result=process_counters(1,ps)
    assert result==dict(rss_mib=1.,private_commit_mib=None,valid=False)


def test_journal_bounded_private_closed_and_does_not_create_workers():
    j=journal()
    for _ in range(60):j.record('speech','model_state',whisper='loaded')
    value=j.view();assert value['dropped']==12 and len(value['events'])==48
    Calibration.model_validate(value)
    value['events'][0]['transcript']='private'
    with pytest.raises(ValueError):Calibration.model_validate(value)
    with pytest.raises(TypeError):j.record('speech','created',transcript='private')
    with pytest.raises(ValueError):j.record('shell','created')
    assert j.view()['events'][0].get('transcript') is None


def test_journal_failure_does_not_change_operation_and_unknown_is_visible():
    j=ResourceJournal(system=lambda:(_ for _ in ()).throw(OSError()))
    j.record('wake','created')
    assert j.view()==dict(version=1,dropped=0,failures=1,events=[])


def test_real_request_protocol_with_fake_sdk_retains_models_and_never_records_payload(monkeypatch):
    j=journal();engine=LocalSpeech(journal=j)
    process=NS(pid=1,stdin=NS(write=lambda data:None,flush=lambda:None),poll=lambda:None)
    engine.process=process;engine.results=queue.Queue()
    monkeypatch.setattr(engine,'_start',lambda:None)
    for event in [dict(event='model_state',whisper='loading',piper='not_loaded'),
                  dict(event='model_state',whisper='loaded',piper='not_loaded'),dict(text='private transcript')]:
        engine.results.put(event)
    assert engine._request('stt',{'pcm':'PRIVATE AUDIO'},threading.Event())==dict(text='private transcript')
    value=j.view();assert [r['event'] for r in value['events']]==['request_start','model_state','model_state','request_end']
    assert all(r['active_operations']==1 for r in value['events'])
    assert 'private transcript' not in json.dumps(value) and 'PRIVATE AUDIO' not in json.dumps(value)
    assert engine.process is process and engine.models['whisper']=='loaded'  # No recycle added.


def test_nonzero_and_forced_close_diagnostics_do_not_invent_ack(monkeypatch):
    import io
    j=journal();engine=LocalSpeech(journal=j)
    class Child:
        pid=1;code=None;stdin=io.BytesIO();stdout=io.BytesIO()
        def poll(self):return self.code
        def terminate(self):self.code=3221225477
        def wait(self,timeout):return self.code
    child=Child();engine.process=child;engine.close()
    rows=j.view()['events']
    assert [r['event'] for r in rows]==['exit_begin','exit']
    assert rows[-1]['exit_code']==3221225477 and rows[-1]['forced'] and rows[-1]['ack'] is None
    assert engine.process is None


PROFILE=dict(reserve_physical_mib=192.,reserve_commit_mib=256.,margin_physical_mib=10.,margin_commit_mib=10.,max_age_ms=1000.,
    envelopes={'stt_load':{'cold':dict(physical_increment_mib=500.,commit_increment_mib=600.),
                           'warm':dict(physical_increment_mib=10.,commit_increment_mib=20.)}},
    released_envelopes={'stt_load':{'cold':dict(physical_increment_mib=500.,commit_increment_mib=600.)}})


def test_replay_cold_warm_release_use_actual_post_release_sample_without_double_rss():
    cases=[dict(stage='stt_load',path=path,trigger='enable',enabled=False,now_ms=110.,snapshot=memory(),after_release=memory(available=800.)) for path in ('cold','warm')]
    result=replay(cases,PROFILE)
    assert result['production_policy_changed'] is False and result['calibrated'] is False
    assert result['rows'][0]==dict(index=0,stage='stt_load',path='cold',legacy='ALLOW',proposed='DEFER_NEW_LOAD',after_release='ALLOW')
    assert result['rows'][1]['proposed']=='ALLOW' and result['rows'][1]['after_release']=='UNKNOWN_BLOCK'


@pytest.mark.parametrize('sample',[None,{},memory(valid=False),{**memory(),'commit_headroom_mib':float('nan')},
                                 {**memory(),'monotonic_ms':-10000.}, {**memory(),'commit_limit_mib':0.}])
def test_replay_missing_invalid_and_stale_do_not_allow(sample):
    assert admission(sample or {},dict(physical_increment_mib=0.,commit_increment_mib=0.),110.,PROFILE)=='UNKNOWN_BLOCK'


def test_replay_commit_and_physical_fail_separately_and_legacy_boundaries():
    requirement=dict(physical_increment_mib=500.,commit_increment_mib=600.)
    assert admission(memory(available=900.,commit=100.),requirement,110.,PROFILE)=='RESERVE_BLOCK'
    assert admission(memory(available=100.,commit=2000.),requirement,110.,PROFILE)=='RESERVE_BLOCK'
    assert legacy(383.999,'enable',False)=='BLOCK' and legacy(384.,'enable',False)=='ALLOW'
    assert legacy(191.999,'tick',True)=='CRITICAL_OFF' and legacy(192.,'tick',True)=='ALLOW'
    with pytest.raises(ValueError):replay([dict(stage='shell')],PROFILE)


def test_tool_default_off_and_empty_summary_do_not_import_audio(monkeypatch,capsys):
    module=tool(monkeypatch);monkeypatch.setattr('sys.argv',['memory_calibration.py'])
    monkeypatch.setattr(module,'identify',lambda *args:pytest.fail('Default PID okumamalı'))
    assert module.main()==0 and 'Kapalı' in capsys.readouterr().out
    assert module.summary([])['sampled_peak_tree_rss_mib'] is None


def test_tool_rejects_private_event_import_and_does_not_overwrite_report(monkeypatch,tmp_path):
    module=tool(monkeypatch);directory=tmp_path/'run';directory.mkdir()
    report=directory/'report.json';report.write_text('{}')
    events=tmp_path/'events.json';events.write_text(json.dumps(journal().view()))
    target=module.merge_events(directory,events)
    assert target.exists() and report.read_text()=='{}'
    invalid=journal().view();invalid['audio']='private';events.write_text(json.dumps(invalid))
    with pytest.raises(ValueError):module.merge_events(directory,events)


def test_tree_coverage_unknown_private_and_reused_pid(monkeypatch):
    module=tool(monkeypatch)
    class Gone(Exception):pass
    root=NS(pid=1,is_running=lambda:True,create_time=lambda:10,children=lambda recursive:[],
            memory_info=lambda:NS(rss=1048576),cpu_times=lambda:NS(user=1.,system=1.))
    row,counters=module.tree_sample(root,10,NS(Error=Gone))
    assert row['rss_mib']==1. and not row['private_coverage']
    assert module.summary([{**row,**memory(), 'cpu_machine_percent':1.}])['valid_complete_samples']==0
    with pytest.raises(ValueError):module.tree_sample(root,11,NS(Error=Gone))


def test_stage_windows_distinguish_observed_cold_warm_retention_and_exit(monkeypatch):
    module=tool(monkeypatch);j=journal()
    for event,extra in [('created',{}),('request_start',dict(operation='stt')),
        ('model_state',dict(operation='stt',whisper='loading')),
        ('model_state',dict(operation='stt',whisper='loaded')),
        ('request_end',dict(operation='stt')),('request_start',dict(operation='stt')),
        ('request_end',dict(operation='stt')),('exit_begin',{}),('exit',dict(exit_code=0))]:
        j.record('speech',event,**extra)
    events=j.view()['events']
    for index,event in enumerate(events):event['memory']['utc_ms']=index*1000
    windows=module.stage_windows(events)
    assert any(w['stage']=='stt_load' and w['observed_seconds']==1. for w in windows)
    assert [w['path'] for w in windows if w['stage']=='stt']==['cold_model_in_process','warm_model_in_process']
    assert any(w['stage']=='loaded_idle' for w in windows)
    assert windows[-1]['stage']=='speech_shutdown'


def test_calibration_cli_synthetic_sampling_writes_json_csv_and_cancels_without_voice(monkeypatch,tmp_path):
    module=tool(monkeypatch)
    monkeypatch.setattr(module,'ROOT',tmp_path)
    monkeypatch.setattr('sys.argv',['memory_calibration.py','--collect','--pid','1','--seconds','1'])
    monkeypatch.setattr(module,'identify',lambda *args:(object(),10))
    monkeypatch.setattr(module,'metadata',lambda *args:dict(logical_cpus=8))
    monkeypatch.setattr(module,'assets',lambda:{})
    monkeypatch.setattr(module,'snapshot',memory)
    monkeypatch.setattr(module,'tree_sample',lambda *args:(dict(rss_mib=5.,private_commit_mib=6.,private_coverage=True,processes=1,partial_processes=0),{(1,10):1.}))
    monkeypatch.setattr(module.time,'sleep',lambda _:(_ for _ in ()).throw(KeyboardInterrupt()))
    assert module.main()==1
    report=next(tmp_path.rglob('report.json'));value=json.loads(report.read_text(encoding='utf-8'))
    assert value['status']=='cancelled' and value['production_policy_changed'] is False
    assert value['sampled_peak_tree_rss_mib']==5. and report.with_name('samples.csv').is_file()


def test_calibration_serializes_owned_voice_stage_without_identity_or_text():
    j=journal();j.observe('reviewing','none');j.observe('reviewing','none')
    data=Calibration.model_validate(j.view()).model_dump()
    assert len(data['events'])==1
    assert not any(word in json.dumps(data) for word in ('session_id','transcript','token','pcm'))


def test_release_windows_use_actual_valid_samples_not_gc_or_estimated_memory(monkeypatch):
    module=tool(monkeypatch);j=journal()
    j.record('speech','exit_begin',pid=3);j.record('speech','exit',pid=3,exit_code=0,forced=False,ack=None,exited=True)
    events=j.view()['events'];events[0]['memory']['utc_ms']=900;events[1]['memory']['utc_ms']=1000
    rows=[dict(utc_ms=at,valid=True,private_coverage=True,partial_processes=0,rss_mib=100.,private_commit_mib=120.,
        available_mib=500.,commit_total_mib='800',commit_limit_mib='2000',commit_headroom_mib=1200.) for at in (1100,2100)]
    result=module.release_windows(events,rows)[0]
    assert result['after'][0]['sample_offset_ms']==100 and result['after'][1]['commit_headroom_mib']==1200.
    assert result['after'][2]['coverage']=='OPEN_missing_or_late' and result['after'][2]['available_mib'] is None
    rows[1]['utc_ms']=2800
    assert module.release_windows(events,rows)[0]['after'][1]['coverage']=='OPEN_missing_or_late'
