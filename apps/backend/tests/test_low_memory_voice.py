"""M3B ürün koordinasyonu; sentetik ses/cihaz ve gerçek permission/budget katmanları."""
import threading
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from nova.application.voice import VoiceService
from nova.domain.voice import VoiceError, VoiceState
from nova.infrastructure.chat_runtime import ChatRuntime
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from test_speech_recycling import engine, settled
from test_voice import Audio
from test_wake_service import system, detect


@pytest.fixture
def low(engine,tmp_path):
    speech,children=engine;speech.recycling.set_enabled(False)
    runtime=ChatRuntime(tmp_path/'budget.sqlite3',mode='disabled')
    voice=VoiceService(Audio(),speech,runtime.get)
    yield voice,speech,children,runtime
    voice.close();runtime.close()


def review(voice):
    sid=str(uuid4());voice.start(sid);voice.stop(sid);voice.thread.join(3)
    assert voice.state==VoiceState.REVIEWING
    return sid


def test_normal_default_hot_cache_and_mode_restart_is_session_only(low):
    voice,e,children,runtime=low
    assert voice.memory_view()['mode']=='normal' and not e.recycling.enabled
    sid=review(voice);voice.confirm(sid,'2+2');voice.thread.join(3)
    assert len(children)==1 and children[0].calls==['stt','tts'] and e.process.poll() is None
    assert voice.last_cleanup is None and not voice.resource_failure
    voice.set_memory_mode('experimental_low_memory')
    assert not voice.audio.active and runtime.get().state()['usage']['requests']==0
    new=VoiceService(Audio(),type('Fake',(),{})(),lambda:None)
    assert new.memory_view()['mode']=='normal'


def test_experimental_auto_stt_review_cleanup_explicit_submit_piper_and_final_cleanup(low):
    voice,e,children,runtime=low
    voice.set_memory_mode('experimental_low_memory')
    assert voice.session_id is None and e.process is None and runtime.service is None
    sid=review(voice)
    view=voice.view();assert view['transcript']=='2+2' and view['session_id']==sid and view['error_code'] is None
    assert voice.last_cleanup['status']=='recycled' and e.process is None and runtime.service is None
    voice.confirm(sid,'15 x 4');voice.thread.join(3)
    assert voice.reply=='Altmış.' and voice.audio.played and e.process is None
    assert len(children)==2 and children[1].piper and not children[1].whisper
    assert [c.calls for c in children]==[['stt'],['tts']]
    assert runtime.get().state()['usage']['requests']==0
    with pytest.raises(VoiceError):voice.confirm(sid,'15 x 4')


def test_cleanup_barrier_retains_review_and_blocks_confirm_ptt_and_mode_race(low):
    voice,e,children,runtime=low;voice.set_memory_mode('experimental_low_memory')
    entered,release=threading.Event(),threading.Event();original=e.recycle_idle
    def recycle(ticket):entered.set();assert release.wait(2);return original(ticket)
    e.recycle_idle=recycle
    sid=str(uuid4());voice.start(sid);voice.stop(sid)
    try:
        assert entered.wait(2)
        assert voice.view()['state']=='reviewing' and voice.view()['metrics']['cleanup_active']==1
        for f in [lambda:voice.confirm(sid,'2+2'),lambda:voice.start(str(uuid4())),lambda:voice.set_memory_mode('normal')]:
            with pytest.raises(VoiceError):f()
        assert runtime.service is None and children[0].poll() is None
    finally:release.set();voice.thread.join(3)
    assert voice.state==VoiceState.REVIEWING and e.process is None and not voice.cleanup_active


def test_playback_dependency_blocks_mid_audio_cleanup_then_thread_finally_recycles(low):
    voice,e,children,runtime=low;voice.set_memory_mode('experimental_low_memory');sid=review(voice)
    entered,finish=threading.Event(),threading.Event();play=voice.audio.play
    def output(*args,**kwargs):entered.set();assert finish.wait(2);return play(*args,**kwargs)
    voice.audio.play=output;voice.confirm(sid,'2+2')
    try:
        assert entered.wait(2)
        assert e.recycle_ticket() is None
        assert e.recycle_idle(None)['status']=='in_use' and e.process.poll() is None
        with pytest.raises(VoiceError):voice.set_memory_mode('normal')
    finally:finish.set();voice.thread.join(3)
    assert voice.last_cleanup['status']=='recycled' and voice.reply=='Dört.' and e.process is None


@pytest.mark.parametrize('status',['failed','stale','busy'])
def test_failed_cleanup_no_retry_preserves_review_and_forbids_switch_or_submit(low,status):
    voice,e,children,runtime=low;voice.set_memory_mode('experimental_low_memory');calls=[]
    def fail(ticket):calls.append(ticket);return dict(status=status,exit_code=1,forced=True,ack=None,duration_ms=1.)
    e.recycle_idle=fail;sid=review(voice)
    assert voice.error_code=='VOICE_RECYCLE_FAILED' and voice.transcript=='2+2' and voice.resource_failure
    for f in [lambda:voice.confirm(sid,'2+2'),lambda:voice.set_memory_mode('normal'),lambda:voice.start(str(uuid4()))]:
        with pytest.raises(VoiceError):f()
    assert len(calls)==1 and runtime.service is None and len(children)==1
    voice.cancel(sid)
    assert voice.memory_view()['error_code']=='VOICE_RECYCLE_FAILED'


def test_stale_ticket_cannot_kill_model_or_start_cloud_retry(low):
    voice,e,children,runtime=low;voice.set_memory_mode('experimental_low_memory');original=e.recycle_idle
    def stale(ticket):
        with e.recycling.lock:e.recycling.revision+=1
        return original(ticket)
    e.recycle_idle=stale;review(voice)
    assert voice.last_cleanup['status']=='stale' and children[0].poll() is None
    assert voice.resource_failure and runtime.service is None


def test_tts_failure_keeps_submitted_response_without_second_llm_or_synthesis(low):
    voice,e,children,runtime=low;voice.set_memory_mode('experimental_low_memory');sid=review(voice);calls=[]
    def fail(*args,**kw):calls.append(True);raise VoiceError('TTS_FAILED')
    e.synthesize=fail;voice.confirm(sid,'2+2');voice.thread.join(3)
    assert voice.reply=='Dört.' and voice.error_code=='TTS_FAILED' and voice.resource_failure
    assert calls==[True] and runtime.get().state()['usage']['requests']==0


def test_review_to_error_explicit_bad_arithmetic_is_not_reported_as_memory_failure(low):
    voice,e,children,runtime=low;voice.set_memory_mode('experimental_low_memory');sid=review(voice)
    voice.confirm(sid,'3, artı 2 kaç');voice.thread.join(3)
    assert voice.state==VoiceState.ERROR and voice.error_code=='ARITHMETIC_INVALID'
    assert not voice.resource_failure and voice.transcript=='2+2'
    assert len(children)==1 and runtime.get().state()['usage']['requests']==0


def test_wake_resume_waits_for_post_playback_cleanup_and_ptt_priority(system,engine,tmp_path):
    wake,voice,workers,now,memory=system;e,children=engine;voice.speech=e
    runtime=ChatRuntime(tmp_path/'budget.sqlite3',mode='disabled');voice.chat=runtime.get
    voice.set_memory_mode('experimental_low_memory')
    try:
        event=detect(system);sid=str(uuid4());wake.capture(event,sid);voice.stop(sid);voice.thread.join(3)
        assert voice.state==VoiceState.REVIEWING and e.process is None
        entered,release=threading.Event(),threading.Event();original=e.recycle_idle
        def block(ticket):entered.set();assert release.wait(2);return original(ticket)
        e.recycle_idle=block;voice.confirm(sid,'2+2');assert entered.wait(2)
        wake.tick();assert wake.state=='PAUSED' and wake.worker is None and wake.view()['metrics']['cleanup_paused']==1
        with pytest.raises(VoiceError):voice.start(str(uuid4()))
        release.set();voice.thread.join(3);wake.tick();now[0]=1;wake.heartbeat(True);wake.tick()
        assert wake.enabled and len(workers)==2 and e.process is None
        ptt=str(uuid4());voice.start(ptt)
        assert voice.audio.active and wake.worker is None
        voice.cancel(ptt)
        assert runtime.get().state()['usage']['requests']==0
    finally:release.set();runtime.close()


def test_memory_pressure_disables_and_never_restarts_after_cleanup(system,engine,tmp_path):
    wake,voice,workers,now,memory=system;e,_=engine;voice.speech=e
    runtime=ChatRuntime(tmp_path/'budget.sqlite3',mode='disabled');voice.chat=runtime.get
    voice.set_memory_mode('experimental_low_memory')
    try:
        event=detect(system);sid=str(uuid4());wake.capture(event,sid);voice.stop(sid);voice.thread.join(3)
        memory[0]=180;wake.tick();assert not wake.enabled and wake.error=='WAKE_MEMORY_PRESSURE'
        voice.confirm(sid,'2+2');voice.thread.join(3)
        memory[0]=1000;now[0]=2;wake.heartbeat(True);wake.tick()
        assert not wake.enabled and len(workers)==1 and voice.reply=='Dört.'
    finally:runtime.close()


def test_cleanup_failure_disables_wake_and_explicit_enable_cannot_clear_failure(system,engine):
    wake,voice,workers,now,memory=system;e,_=engine;voice.speech=e
    voice.set_memory_mode('experimental_low_memory')
    event=detect(system);sid=str(uuid4());wake.capture(event,sid)
    e.recycle_idle=lambda ticket:dict(status='failed',forced=True,exit_code=1)
    voice.stop(sid);voice.thread.join(3);wake.tick()
    assert wake.error=='WAKE_VOICE_RESOURCE_FAILURE' and not wake.enabled and wake.worker is None
    wake.configure(True,True)
    assert not wake.enabled and len(workers)==1


def test_memory_endpoint_auth_schema_and_no_auto_enable(tmp_path):
    app=create_app(Settings(session_token='a'*64,port=43210,task_database=tmp_path/'tasks.sqlite3',budget_database=tmp_path/'budget.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:43210') as client:
        assert client.get('/api/v1/voice/memory').status_code==401
        client.headers['Authorization']='Bearer '+'a'*64
        assert client.get('/api/v1/voice/memory').json()['mode']=='normal'
        for body in [dict(mode='off'),dict(mode='experimental_low_memory',threshold=0),dict(mode='normal',approve=True)]:
            assert client.post('/api/v1/voice/memory',json=body).status_code==422
        response=client.post('/api/v1/voice/memory',json=dict(mode='experimental_low_memory'))
        assert response.status_code==200 and response.json()['mode']=='experimental_low_memory'
        assert not app.state.wake.enabled and app.state.voice.speech.process is None and app.state.chat.service is None
        assert client.post('/api/v1/voice/memory',json=dict(mode='normal'),headers={'Origin':'null'}).status_code==403


def test_safe_error_diagnostic_preserves_code_and_rejects_sensitive_text():
    from nova.infrastructure.resource_journal import ResourceJournal
    from nova.api.calibration_schemas import Calibration
    j=ResourceJournal();j.observe('reviewing','none');j.observe('error','none','ARITHMETIC_INVALID')
    assert Calibration.model_validate(j.view()).events[-1].error_code=='ARITHMETIC_INVALID'
    with pytest.raises(ValueError):j.observe('error','none','private transcript with spaces')


def test_response_reconciliation_is_not_cancelled_or_repeated_after_cleanup_failure(low):
    voice,e,children,runtime=low;voice.set_memory_mode('experimental_low_memory');sid=review(voice)
    class PendingChat:
        starts=0;polls=0
        def start(self,request_id,text):self.starts+=1;return dict(request_id=request_id,status='running')
        def view(self,request_id):self.polls+=1;return dict(request_id=request_id,status='completed',reply='Sentetik yanıt.')
        def cancel(self,*args):pytest.fail('Maliyet/görev uzlaştırması iptal edilmemeli')
    chat=PendingChat();voice.chat=lambda:chat
    e.recycle_idle=lambda ticket:dict(status='failed',exit_code=1,forced=True)
    voice.confirm(sid,'Genel bir soru');voice.thread.join(3)
    assert voice.reply=='Sentetik yanıt.' and voice.resource_failure and chat.starts==1 and chat.polls==1
    with pytest.raises(VoiceError):voice.confirm(sid,'Genel bir soru')
    assert chat.starts==1


def test_cleanup_exception_does_not_report_previous_success_or_retry(low):
    voice,e,children,runtime=low;voice.set_memory_mode('experimental_low_memory');sid=review(voice)
    assert voice.last_cleanup['status']=='recycled'
    def fail(ticket):raise RuntimeError('synthetic private message')
    e.recycle_idle=fail;voice.confirm(sid,'2+2');voice.thread.join(3)
    assert voice.last_cleanup['status']=='failed' and voice.last_cleanup['exit_code'] is None
    assert voice.error_code=='VOICE_RECYCLE_FAILED' and voice.reply=='Dört.'
