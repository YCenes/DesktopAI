"""KWS cleanup: sentetik protokol/child; hiçbir audio SDK/model/device açılmaz."""
import json
import subprocess
import sys
import threading
import time
from uuid import uuid4

import pytest

from nova.infrastructure.resource_journal import ResourceJournal
from nova.integrations.wake_listener import WakeListener
from nova.integrations.wake_listener_worker import error_code
from nova.integrations.wake_poc import WakeError
from test_wake_service import system, enable


@pytest.fixture
def journal():
    # Deterministik numeric sayaçlar; gerçek process PID'si dışında kişisel veri yok.
    return ResourceJournal(system=lambda:dict(utc_ms=1),process=lambda pid:dict(valid=False))


def codes(journal):
    return [e['error_code'] for e in journal.view()['events'] if e['error_code']]


def until(predicate):
    deadline=time.monotonic()+4
    while time.monotonic()<deadline:
        if predicate():return
        time.sleep(.01)
    pytest.fail('Sabit child beklenen aşamaya gelmedi')


@pytest.fixture
def child(monkeypatch,journal):
    real=subprocess.Popen
    workers=[]
    def make(mode='ready'):
        # -I/-S sabit Python child; model, sounddevice, network veya tool import yok.
        script='''import json,sys,time
c=json.loads(sys.stdin.buffer.readline())
def emit(event,**fields):print(json.dumps(dict(event=event,generation=c['generation'],**fields)),flush=True)
mode=sys.argv[1]
if mode=='error':emit('error',code='KWS_MIC_UNAVAILABLE')
elif mode=='unexpected':
    emit('ready');raise SystemExit(1)
elif mode=='private':emit('error',code='PRIVATE_DRIVER_TEXT')
elif mode=='stale':print(json.dumps(dict(event='ready',generation='stale')),flush=True)
elif mode=='invalid':print('not-json',flush=True)
elif mode=='oversized':print('x'*4100,flush=True)
elif mode!='startup_cancel':emit('ready')
if mode=='hang':
    while True:time.sleep(.1)
while True:
    line=sys.stdin.buffer.readline()
    if line!=b'ping\\n':break
if mode=='startup_cancel':emit('ready')
if mode!='missing_ack':emit('shutdown_ready')
raise SystemExit(1 if mode=='nonzero' else 0)
'''
        def spawn(args,**kwargs):
            return real([sys.executable,'-I','-S','-u','-c',script,mode],**kwargs)
        monkeypatch.setattr(subprocess,'Popen',spawn)
        w=WakeListener(str(uuid4()),None,journal=journal);workers.append(w)
        return w
    yield make
    for w in workers:
        if not w.closed:w.close()


@pytest.mark.parametrize('mode,successful,forced,code,ack',[
    ('ready',True,False,0,True),('startup_cancel',True,False,0,True),
    ('missing_ack',False,False,0,False),('nonzero',False,False,1,True),
    ('hang',False,True,None,False)])
def test_fixed_child_startup_stop_ack_exit_and_timeout(child,journal,mode,successful,forced,code,ack):
    w=child(mode)
    if mode!='startup_cancel':until(lambda:w.stage=='ready')
    result=w.close()
    assert result['successful'] is successful and result['forced'] is forced and result['shutdown_ack'] is ack
    if code is not None:assert result['exit_code']==code
    else:assert result['exit_code']!=0  # Zorla çıkış graceful diye gizlenmez.
    assert all(not t.is_alive() for t in w.readers)
    assert w.close() is result
    assert 'KWS_READERS_STOPPED' in codes(journal)
    if mode=='startup_cancel':assert 'KWS_CLOSE_BEFORE_READY' in codes(journal)
    if forced:assert 'KWS_CLOSE_TIMEOUT' in codes(journal)
    exit_event=[e for e in journal.view()['events'] if e['event']=='exit'][-1]
    assert exit_event['duration_ms']>=0 and exit_event['pid']==w.process.pid
    assert exit_event['ack'] is ack and exit_event['forced'] is forced


@pytest.mark.parametrize('mode,expected',[('error','KWS_MIC_UNAVAILABLE'),('private','KWS_CHILD_ERROR_UNKNOWN')])
def test_child_error_is_allowlisted_and_failed_even_with_ack_exit_zero(child,journal,mode,expected):
    w=child(mode);until(lambda:w.error)
    assert not w.close()['successful']
    assert expected in codes(journal)
    assert 'PRIVATE_DRIVER_TEXT' not in json.dumps(journal.view())


def test_error_codes_do_not_export_sdk_text():
    assert error_code(WakeError('MIC_UNAVAILABLE'),'capture')=='KWS_MIC_UNAVAILABLE'
    assert error_code(WakeError('PRIVATE_FILE'),'capture')=='KWS_CAPTURE_FAILED'
    assert error_code(RuntimeError('PRIVATE_FILE'),'startup')=='KWS_STARTUP_FAILED'


def test_unexpected_real_fixed_child_exit_is_not_clean(child):
    w=child('unexpected');until(w.exited)
    result=w.close()
    assert result['exit_code']==1 and not result['shutdown_ack'] and not result['forced']
    assert not result['successful'] and w.process.poll()==1
    assert all(not t.is_alive() for t in w.readers)


@pytest.mark.parametrize('mode',['normal','experimental_low_memory'])
def test_explicit_stop_clears_pending_detection_and_owner_then_new_generation(system,mode):
    wake,voice,workers,*_=system;voice.memory_mode=mode
    worker=enable(system);generation=wake.generation
    worker.events=[dict(event='detected',generation=generation,event_id=str(uuid4()))]
    voice.transcript='PRIVATE_REVIEW';voice.reply='PRIVATE_RESPONSE'
    wake.configure(False);wake.configure(False);wake.tick()
    assert wake.worker is None and wake.event_id is None and wake.state=='DISABLED'
    assert wake._owner(voice.view())=='none' and not voice.audio.active
    assert wake.cleanup==dict(exit_code=0,forced=False,shutdown_ack=True,successful=True)
    assert len(workers)==1 and voice.transcript=='PRIVATE_REVIEW' and voice.reply=='PRIVATE_RESPONSE'
    enable(system)
    assert len(workers)==2 and wake.generation!=generation
    wake.configure(False)
    assert not any(w.active for w in workers) and wake._owner(voice.view())=='none'


def test_m6_harness_default_never_spawns(monkeypatch,capsys):
    import importlib.util
    from nova.integrations.wake_poc import ROOT
    spec=importlib.util.spec_from_file_location('m6_cleanup_check',ROOT/'scripts/wake_cleanup_check.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    monkeypatch.setattr(subprocess,'Popen',lambda *a,**kw:pytest.fail('Default child açamaz'))
    assert module.main([])==0
    assert 'Kapalı' in capsys.readouterr().out


@pytest.mark.parametrize('mode',['stale','invalid','oversized'])
def test_invalid_or_stale_child_event_is_not_clean_even_when_process_exits_zero(child,journal,mode):
    w=child(mode);until(lambda:w.error)
    result=w.close()
    assert not result['successful'] and result['exit_code']==0
    assert 'KWS_EVENT_READER_FAILED' in codes(journal)


@pytest.mark.parametrize('mode',['normal','experimental_low_memory'])
def test_fresh_enable_immediate_stop_before_first_tick_and_repeated_enable(system,mode):
    wake,voice,workers,*_=system;voice.memory_mode=mode
    wake.configure(True,True);wake.configure(False);wake.tick()
    assert not workers and not voice.audio.active
    wake.configure(True,True);wake.tick()
    for _ in range(3):wake.configure(True,True);wake.tick()
    assert len(workers)==1 and wake.enabled
    wake.configure(False);wake.configure(False)
    assert not wake.enabled and not workers[0].active


@pytest.mark.parametrize('mode',['normal','experimental_low_memory'])
@pytest.mark.parametrize('trigger',['disable','cleanup','active','ptt','indicator','device'])
def test_failure_trigger_phase_owner_and_mode_are_not_confused(system,journal,mode,trigger):
    wake,voice,workers,now,memory=system
    wake.journal=journal;voice.memory_mode=mode
    worker=enable(system);worker.clean=False
    voice.transcript='PRIVATE_TRANSCRIPT';voice.reply='PRIVATE_REPLY'
    if trigger=='disable':wake.configure(False);expected='WAKE_STOP_USER'
    elif trigger=='cleanup':
        voice.cleanup_active=True;wake.tick();expected='WAKE_STOP_SPEECH_CLEANUP'
    elif trigger=='active':
        voice.metrics['worker_active']=1;wake.tick();expected='WAKE_STOP_VOICE_ACTIVE'
    elif trigger=='ptt':
        from nova.domain.voice import VoiceError
        with pytest.raises(VoiceError):voice.start(str(uuid4()))
        expected='WAKE_STOP_VOICE'
    elif trigger=='indicator':now[0]=4;wake.tick();expected='WAKE_INDICATOR_LOST'
    else:
        worker.events=[dict(event='error',generation=worker.generation)]
        wake.tick();expected='WAKE_DEVICE_OR_ENGINE'
    assert expected in codes(journal)
    assert wake.error=='WAKE_WORKER_CLEANUP' and not wake.enabled and not voice.audio.active
    assert 'PRIVATE_' not in json.dumps(journal.view())
    wake.tick();assert len(workers)==1  # Hata kendiliğinden yeniden denenmez.


def test_stop_calls_are_serialized_during_startup_and_uncertain_owner_is_not_replaced(system,journal):
    wake,voice,workers,*_=system;wake.journal=journal
    worker=enable(system)
    entered,release=threading.Event(),threading.Event();calls=[]
    def close():
        calls.append(1);entered.set();assert release.wait(2)
        return dict(exit_code=None,forced=True,shutdown_ack=False,successful=False)
    worker.close=close
    a=threading.Thread(target=lambda:wake.configure(False))
    b=threading.Thread(target=wake.tick)
    try:
        a.start();assert entered.wait(1);b.start();assert b.is_alive()
    finally:release.set();a.join(2);b.join(2)
    assert calls==[1] and wake.worker is worker and not wake.enabled
    # Explicit enable ne stale worker'ı değiştirir ne ikinci factory çağırır.
    wake.configure(True,True);wake.tick()
    assert len(workers)==1 and not voice.audio.active
    worker.close=lambda:dict(exit_code=1,forced=True,shutdown_ack=False,successful=False)
