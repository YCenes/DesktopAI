import threading
from uuid import uuid4
import pytest
from nova.application.voice import VoiceService
from nova.application.wake import WakeService
from nova.domain.voice import VoiceError, VoiceState
from test_voice import Audio, Speech


class Worker:
    def __init__(self, generation):
        self.generation=generation
        self.events=[dict(event='listening',generation=generation)]
        self.active=True
        self.clean=True
        self.dead=False
    def ping(self): pass
    def poll(self): result,self.events=self.events,[];return result
    def exited(self): return self.dead
    def close(self):
        self.active=False
        return dict(exit_code=0 if self.clean else 3221225477,forced=False,shutdown_ack=self.clean,successful=self.clean)


@pytest.fixture
def system():
    voice=VoiceService(Audio(),Speech(),lambda:pytest.fail('Wake LLM/tool çağıramaz'))
    workers=[]
    now=[0.]
    memory=[1000.]
    def factory(generation,device,identity=None):
        assert not voice.audio.active
        w=Worker(generation);workers.append(w);return w
    wake=WakeService(voice,factory,lambda:memory[0],'Hey Jarvis',clock=lambda:now[0])
    wake._loop=lambda:None
    yield wake,voice,workers,now,memory
    wake.close();voice.close()


def enable(system):
    w,v,workers,now,mem=system
    w.configure(True,True);w.tick()
    return workers[-1]


def detect(system):
    worker=enable(system);w=system[0]
    event=str(uuid4());worker.events=[dict(event='detected',generation=worker.generation,event_id=event)]
    w.tick();return event


def test_default_off_no_worker_no_automatic_restart(system):
    wake,voice,workers,now,mem=system
    wake.tick()
    assert wake.view()['state']=='DISABLED' and not workers and not voice.audio.active
    with pytest.raises(VoiceError):wake.configure(True,False)
    assert not workers


def test_new_detection_does_not_reuse_previous_capture_latency(system):
    worker=enable(system);wake=system[0]
    wake.metrics['detection_to_capture_request_ms']=697.9471
    worker.events=[dict(event='detected',generation=worker.generation,event_id=str(uuid4()))]
    wake.tick()
    assert wake.state=='WAKE_DETECTED' and wake.view()['metrics']=={}


def test_explicit_enable_disable_and_release(system):
    worker=enable(system);wake=system[0]
    assert wake.view()['state']=='LISTENING_FOR_WAKE_WORD'
    result=wake.configure(False)
    assert not worker.active and not result['enabled'] and result['cleanup']['successful']
    wake.tick();assert len(system[2])==1


def test_ptt_priority_closes_wake_before_mic(system):
    worker=enable(system);wake,voice,*_=system
    old_start=voice.audio.start
    def start():assert not worker.active;old_start()
    voice.audio.start=start
    sid=str(uuid4());voice.start(sid);wake.tick()
    assert wake.state=='CAPTURING_COMMAND' and not worker.active
    voice.cancel(sid);system[3][0]=1;wake.heartbeat(True);wake.tick()
    assert len(system[2])==2


@pytest.mark.parametrize('phase',[VoiceState.TRANSCRIBING,VoiceState.REVIEWING,VoiceState.PROCESSING,VoiceState.SPEAKING])
def test_incompatible_voice_states_never_capture_and_echo_pauses(system,phase):
    worker=enable(system);wake,voice,*_=system
    voice.state=phase
    wake.tick()
    assert not worker.active and wake.worker is None and wake.state!='LISTENING_FOR_WAKE_WORD'
    wake.tick();assert len(system[2])==1


def test_handoff_is_single_use_review_not_execution(system):
    event=detect(system);wake,voice,workers,*_=system
    assert not workers[0].active and wake.state=='WAKE_DETECTED'
    sid=str(uuid4());result=wake.capture(event,sid)
    assert result['microphone_active'] and result['metrics']['wake_capture']==1
    with pytest.raises(VoiceError):wake.capture(event,str(uuid4()))
    voice.stop(sid);voice.thread.join(2)
    assert voice.view()['state']=='reviewing' and voice.view()['transcript']=='iki artı iki kaç'
    assert voice.speech.calls==['stt'] and not voice.audio.played


@pytest.mark.parametrize('failure',['stale','lease','busy','timeout'])
def test_invalid_or_racing_handoff_fail_closed(system,failure):
    event=detect(system);wake,voice,workers,now,mem=system
    if failure=='stale':event=str(uuid4())
    if failure=='lease':now[0]=4
    if failure=='timeout':now[0]=9;wake.heartbeat()
    if failure=='busy':voice.start(str(uuid4()))
    with pytest.raises(VoiceError):wake.capture(event,str(uuid4()))


def test_worker_nonzero_exit_is_visible_not_success(system):
    worker=enable(system);worker.clean=False
    wake,voice,*_=system
    with pytest.raises(VoiceError):voice.start(str(uuid4()))
    assert wake.state=='ERROR' and not wake.enabled and wake.cleanup['exit_code']==3221225477
    wake.tick();assert len(system[2])==1


@pytest.mark.parametrize('reason',['crash','disconnect','generation','bad_id'])
def test_worker_failure_and_invalid_events_disable_without_restart(system,reason):
    worker=enable(system);wake=system[0]
    if reason=='crash':worker.dead=True
    elif reason=='disconnect':worker.events=[dict(event='error',generation=worker.generation)]
    elif reason=='generation':worker.events=[dict(event='listening',generation=str(uuid4()))]
    else:worker.events=[dict(event='detected',generation=worker.generation,event_id='no')]
    wake.tick();wake.tick()
    assert wake.state=='ERROR' and not wake.enabled and not worker.active
    assert len(system[2])==1


@pytest.mark.parametrize('reason',['memory','indicator'])
def test_resource_or_indicator_loss_stops_capture(system,reason):
    event=detect(system);wake,voice,workers,now,mem=system
    wake.capture(event,str(uuid4()))
    if reason=='memory':mem[0]=100
    else:now[0]=4
    wake.tick()
    assert not wake.enabled and wake.state=='ERROR' and not voice.audio.active


def test_disable_cancels_wake_capture_but_not_ptt(system):
    event=detect(system);wake,voice,*_=system
    wake.capture(event,str(uuid4()));wake.configure(False)
    assert not voice.audio.active
    sid=str(uuid4());voice.start(sid);wake.configure(False)
    assert voice.audio.active


def test_simultaneous_tick_and_ptt_never_overlap(system):
    enable(system);wake,voice,workers,*_=system
    errors=[]
    def start():
        try:voice.start(str(uuid4()))
        except VoiceError as e:errors.append(e)
    a=threading.Thread(target=wake.tick);b=threading.Thread(target=start)
    a.start();b.start();a.join(2);b.join(2)
    assert not a.is_alive() and not b.is_alive()
    assert voice.audio.active and not any(w.active for w in workers) and not errors


def test_app_exit_releases_worker_and_never_resumes(system):
    worker=enable(system);wake=system[0];wake.close();wake.tick()
    assert not worker.active and not wake.enabled and wake.closed


def test_memory_guard_before_model_load(system):
    wake,voice,workers,now,mem=system;mem[0]=300
    assert wake.configure(True,True)['error_code']=='WAKE_MEMORY_PRESSURE'
    assert not workers


def test_late_heartbeat_cannot_resurrect_sleep_session(system):
    worker=enable(system);wake=system[0];system[3][0]=4
    assert wake.heartbeat()['error_code']=='WAKE_INDICATOR_LOST'
    assert not worker.active and not wake.enabled


def test_resume_requires_host_microphone_indicator_before_worker(system):
    worker=enable(system);wake,voice,*_=system
    sid=str(uuid4());voice.start(sid);wake.tick();voice.cancel(sid)
    system[3][0]=1;wake.heartbeat(False);wake.tick()
    assert wake.state=='IDLE' and len(system[2])==1 and not worker.active
    wake.heartbeat(True);wake.tick()
    assert len(system[2])==2


def test_cleanup_exception_keeps_uncertain_owner_blocked(system):
    worker=enable(system);wake,voice,*_=system
    worker.close=lambda:(_ for _ in ()).throw(RuntimeError('native handle uncertain'))
    with pytest.raises(VoiceError):voice.start(str(uuid4()))
    assert wake.worker is worker and not wake.enabled and wake.state=='ERROR'
    with pytest.raises(VoiceError):voice.start(str(uuid4()))


def test_wake_api_auth_and_schema_without_mic():
    from fastapi.testclient import TestClient
    from nova.api.app import create_app
    from nova.infrastructure.config import Settings
    app=create_app(Settings(session_token='a'*64,port=43210))
    with TestClient(app,base_url='http://127.0.0.1:43210') as client:
        assert client.post('/api/v1/wake',json={'operation':'enable','indicator':True}).status_code==401
        client.headers['Authorization']='Bearer '+'a'*64
        assert client.get('/api/v1/wake').json()['enabled'] is False
        for body in [{'operation':'enable'},{'operation':'shell','indicator':True},
                     {'operation':'capture','event_id':str(uuid4())},
                     {'operation':'disable','path':'private'}]:
            assert client.post('/api/v1/wake',json=body).status_code==422
        assert client.post('/api/v1/wake',json={'operation':'capture','event_id':str(uuid4()),'session_id':str(uuid4())}).status_code==409
        assert app.state.wake.worker is None and app.state.chat.service is None
