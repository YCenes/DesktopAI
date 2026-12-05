"""Sentetik bellek/voice durumları; gerçek RAM tüketme veya mic/speaker açma yok."""
from copy import deepcopy
import json
from types import SimpleNamespace
from uuid import uuid4
import pytest

from nova.api.wake_schemas import MemoryPressure
from nova.domain.voice import VoiceState
from nova.infrastructure.chat_runtime import ChatRuntime
from test_wake_service import system, enable, detect


def resources(speech,worker):
    return dict(sampled_utc_ms=1,scope='backend_tree',tree_rss_mib=1000.,backend_rss_mib=100.,
        speech_rss_mib=800.,wake_rss_mib=100. if worker else 0.,processes=3,partial_processes=0,
        whisper='loaded',piper='loaded',speech_worker_alive=True)


@pytest.mark.parametrize('available,blocked',[(383.999,True),(384.,False),(385.,False)])
def test_explicit_enable_boundary_is_unchanged(system,available,blocked):
    wake,voice,workers,now,memory=system;memory[0]=available
    wake.configure(True,True)
    assert wake.enabled is not blocked
    if blocked:
        d=wake.view()['memory_pressure'];MemoryPressure.model_validate(d)
        assert d['threshold_mib']==384 and d['available_mib']==available and d['trigger']=='explicit_enable'
        assert not workers


@pytest.mark.parametrize('available,blocked',[(191.999,True),(192.,False),(193.,False)])
def test_active_boundary_and_single_sample_are_unchanged(system,available,blocked):
    enable(system);wake,voice,workers,now,memory=system;memory[0]=available
    wake.tick()
    assert wake.enabled is not blocked
    if blocked:
        d=wake.view()['memory_pressure']
        assert d['threshold_mib']==192 and d['samples_required']==1 and d['trigger']=='enabled_tick'
        assert d['microphone_owner_before']=='wake' and d['microphone_owner_after']=='none'
        assert d['cleanup']['exit_code']==0 and d['cleanup']['successful']


def test_transient_low_memory_does_not_automatically_restart(system):
    enable(system);wake,voice,workers,now,memory=system;memory[0]=180.;wake.tick()
    memory[0]=1000.
    for i in range(1,20):now[0]=i;wake.tick()
    d=wake.view()['memory_pressure'];MemoryPressure.model_validate(d)
    assert not wake.enabled and len(workers)==1 and not d['automatic_retry']
    assert len(d['recent_samples'])<=8 and len(d['recovery_samples'])==10
    assert all(s['available_mib']==1000. for s in d['recovery_samples'])


@pytest.mark.parametrize('phase',[VoiceState.TRANSCRIBING,VoiceState.REVIEWING,VoiceState.PROCESSING,VoiceState.SPEAKING])
def test_guard_still_runs_during_suspended_voice_phases(system,phase):
    enable(system);wake,voice,workers,now,memory=system
    voice.state=phase;wake.tick()
    assert wake.worker is None
    memory[0]=180.;wake.tick()
    assert not wake.enabled and wake.memory_pressure['voice_state']==phase.value
    assert not wake.memory_pressure['wake_worker_was_present']


def test_diagnostics_show_retained_models_without_transcript_or_credentials(system):
    enable(system);wake,voice,workers,now,memory=system
    wake.memory_resources=resources
    voice.transcript='PRIVATE_TRANSCRIPT';voice.reply='PRIVATE_REPLY'
    for i in range(20):now[0]=i;wake.heartbeat(True);wake.tick()
    memory[0]=180.;wake.tick()
    d=wake.view()['memory_pressure'];MemoryPressure.model_validate(d)
    encoded=json.dumps(d)
    assert 'PRIVATE_' not in encoded and 'transcript' not in encoded and 'token' not in encoded
    assert d['resources_before']['whisper']=='loaded' and d['resources_before']['piper']=='loaded'
    assert d['resources_before']['wake_rss_mib']==100 and d['resources_after']['wake_rss_mib']==0
    assert len(d['recent_samples'])<=8
    d['available_mib']=999
    assert wake.view()['memory_pressure']['available_mib']==180


def test_accounting_uses_global_available_not_process_rss(system):
    enable(system);wake=system[0];wake.memory_resources=resources
    wake.tick()  # synthetic tree RSS1000MiB does not trip guard with global available1000MiB.
    assert wake.enabled
    system[4][0]=180.;wake.tick()
    assert not wake.enabled


def test_guard_can_fire_before_resume_while_worker_absent(system):
    enable(system);wake,voice,workers,now,memory=system
    sid=str(uuid4());voice.start(sid);wake.tick();voice.cancel(sid)
    memory[0]=180.;wake.tick()
    d=wake.memory_pressure
    assert d['voice_state']=='cancelled' and d['previous_wake_state']=='CAPTURING_COMMAND'
    assert d['cooldown_remaining_ms']==800. and not d['wake_worker_was_present']
    assert not wake.enabled and len(workers)==1


def test_memory_shutdown_preserves_independent_ptt_owner(system):
    enable(system);wake,voice,workers,now,memory=system
    sid=str(uuid4());voice.start(sid)
    memory[0]=180.;wake.tick()
    d=wake.memory_pressure
    assert not wake.enabled and voice.audio.active
    assert d['microphone_owner_before']==d['microphone_owner_after']=='ptt'
    voice.cancel(sid)


def test_failed_cleanup_remains_failed_in_memory_diagnostic(system):
    worker=enable(system);worker.clean=False
    system[4][0]=180.;system[0].tick()
    d=system[0].view()['memory_pressure'];MemoryPressure.model_validate(d)
    assert not d['cleanup']['successful'] and d['cleanup']['exit_code']==3221225477
    assert system[0].error=='WAKE_WORKER_CLEANUP'
    assert d['trigger']=='enabled_tick'  # Primary memory trigger survives the cleanup error.


def test_diagnostic_failure_never_bypasses_guard(system):
    enable(system);wake=system[0]
    wake.memory_resources=lambda *args:(_ for _ in ()).throw(RuntimeError('private failure'))
    system[4][0]=180.;wake.tick()
    assert not wake.enabled and wake.memory_pressure['resources_before'] is None
    assert 'private failure' not in json.dumps(wake.view())


def test_complete_local_voice_cycle_can_finish_after_memory_shutdown(system,tmp_path):
    wake,voice,workers,now,memory=system
    runtime=ChatRuntime(tmp_path/'budget.sqlite3',mode='disabled')
    voice.chat=runtime.get;wake.memory_resources=resources
    event=detect(system);wake.capture(event,str(uuid4()))
    sid=voice.view()['session_id'];voice.stop(sid);voice.thread.join(2)
    assert voice.state==VoiceState.REVIEWING and runtime.service is None
    original=voice.speech.synthesize
    def synthesize(text,cancel):
        memory[0]=180.;wake.tick()  # Reproduce a single low sample during TTS, with no KWS child.
        return original(text,cancel)
    voice.speech.synthesize=synthesize
    try:
        voice.confirm(sid,'İki artı iki kaç?');voice.thread.join(3)
        assert voice.reply=='Dört.' and voice.audio.played and not wake.enabled
        d=wake.view()['memory_pressure'];MemoryPressure.model_validate(d)
        assert d['voice_state']=='processing' and d['tts_requested'] and not d['wake_worker_was_present']
        assert runtime.get().state()['usage']['requests']==0
    finally:runtime.close()


def test_normal_cycle_resumes_only_after_cooldown_and_indicator(system,tmp_path):
    wake,voice,workers,now,memory=system
    runtime=ChatRuntime(tmp_path/'budget.sqlite3',mode='disabled');voice.chat=runtime.get
    try:
        event=detect(system);wake.capture(event,str(uuid4()));sid=voice.view()['session_id']
        voice.stop(sid);voice.thread.join(2);wake.tick()
        voice.confirm(sid,'2+2');voice.thread.join(2)
        wake.tick();assert wake.worker is None
        now[0]=1;wake.heartbeat(False);wake.tick();assert wake.worker is None
        wake.heartbeat(True);wake.tick();assert wake.enabled and len(workers)==2
        assert runtime.get().state()['usage']['requests']==0
    finally:runtime.close()


def test_memory_api_rejects_extra_sensitive_fields(system):
    enable(system);system[4][0]=180.;system[0].tick()
    data=deepcopy(system[0].memory_pressure);data['transcript']='private'
    with pytest.raises(ValueError):MemoryPressure.model_validate(data)


def test_memory_units_are_mib_not_rss(monkeypatch):
    import psutil
    from nova.integrations.wake_listener import available_memory_mib
    monkeypatch.setattr(psutil,'virtual_memory',lambda:SimpleNamespace(available=192*1048576))
    assert available_memory_mib()==192.


@pytest.mark.parametrize('owned',[True,False])
def test_rss_snapshot_scope_and_no_sensitive_process_reads(monkeypatch,owned):
    import psutil
    from nova.integrations.wake_memory import memory_resources,ROOT
    from nova.api.wake_schemas import MemoryResources
    class Process:
        def __init__(self,pid,rss):self.pid=pid;self.rss=rss
        def memory_info(self):return SimpleNamespace(rss=self.rss*1048576)
        def children(self,recursive=True):return [backend,speech_process,wake_process] if self is host else [speech_process,wake_process]
        def parent(self):return host
        def exe(self):return str(ROOT/'apps/desktop/src-tauri/target/debug/nova-desktop.exe') if owned else 'unrelated.exe'
        def cmdline(self):pytest.fail('Command line okunmamalı')
        def environ(self):pytest.fail('Environment okunmamalı')
    host,backend,speech_process,wake_process=[Process(i,rss) for i,rss in [(1,96),(2,128),(3,720),(4,110)]]
    lookup={p.pid:p for p in (host,backend,speech_process,wake_process)}
    monkeypatch.setattr(psutil,'Process',lambda pid=None:backend if pid is None else lookup[pid])
    speech=SimpleNamespace(process=SimpleNamespace(pid=3,poll=lambda:None),model_status=lambda:dict(whisper='loaded',piper='loaded',speech_worker_alive=True))
    wake=SimpleNamespace(process=SimpleNamespace(pid=4,poll=lambda:None))
    result=memory_resources(speech,wake);MemoryResources.model_validate(result)
    assert result['scope']==('desktop_tree' if owned else 'backend_tree')
    assert result['tree_rss_mib']==(1054 if owned else 958)
    assert result['speech_rss_mib']==720 and result['wake_rss_mib']==110
    assert 'unrelated' not in json.dumps(result) and 'cmdline' not in result


def test_rss_snapshot_process_count_is_bounded(monkeypatch):
    import psutil
    from nova.integrations.wake_memory import memory_resources
    process=SimpleNamespace(parent=lambda:None,memory_info=lambda:SimpleNamespace(rss=1048576))
    process.children=lambda recursive=True:[process]*1000
    monkeypatch.setattr(psutil,'Process',lambda *args:process)
    result=memory_resources(SimpleNamespace(),None)
    assert result['processes']==64 and result['partial_processes']==937
