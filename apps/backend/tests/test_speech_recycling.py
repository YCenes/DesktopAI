"""Deterministik fake ses ve kendi gerçek Windows child'ları; fiziksel cihaz yok."""
import base64
import io
import json
import queue
import subprocess
import sys
import threading
import time
from types import SimpleNamespace as NS
from uuid import uuid4
import pytest
from nova.domain.voice import VoiceError, VoiceState
from nova.integrations.local_speech import LocalSpeech
from nova.application.voice import VoiceService
from nova.infrastructure.chat_runtime import ChatRuntime
from test_voice import Audio
from test_wake_service import system, detect


class Child:
    next_pid=100
    def __init__(self,engine,block=None):
        Child.next_pid+=1;self.pid=Child.next_pid;self.code=None;self.eof=threading.Event()
        self.whisper=self.piper=False;self.calls=[];self.block=block
        self.stdout=io.BytesIO();self.stderr=None;child=self
        class Input:
            def write(_,data):
                op=json.loads(data)['operation'];child.calls.append(op)
                if child.block:child.block[0].set();child.block[1].wait(2)
                if op=='stt':child.whisper=True
                if op=='tts':child.piper=True
                engine.results.put(dict(event='model_state',whisper='loaded' if child.whisper else 'not_loaded',piper='loaded' if child.piper else 'not_loaded'))
                engine.results.put(dict(text='2+2',metrics={}) if op=='stt' else dict(pcm=base64.b64encode(b'\0\x10'*100).decode(),rate=22050))
            def flush(_):pass
            def close(_):child.code=0;child.eof.set()
        self.stdin=Input()
    def poll(self):return self.code
    def wait(self,timeout):
        if not self.eof.wait(timeout):raise subprocess.TimeoutExpired('synthetic',timeout)
        return self.code
    def terminate(self):self.code=1;self.eof.set()
    def kill(self):self.code=9;self.eof.set()


@pytest.fixture
def engine(monkeypatch):
    e=LocalSpeech(stt_model='small',profile='vad_padded',allow_recycling=True)
    children=[]
    def start():
        if e.process and e.process.poll() is None:return
        e.results=queue.Queue();e.process=Child(e);children.append(e.process)
        e.recycling.spawned()
        with e.status_lock:e.status_process=e.process;e.models=dict(whisper='not_loaded',piper='not_loaded')
    monkeypatch.setattr(e,'_start',start)
    yield e,children
    e.close()


def settled(e):assert e.recycling.writer_done.wait(1)


def test_default_disabled_keeps_hot_model_cache_and_has_no_cleanup_path():
    e=LocalSpeech()
    assert e.recycle_ticket() is None and e.recycle_idle(None)==dict(status='disabled')
    assert e.process is None


def test_idle_and_repeated_stt_tts_recycling_piper_only_and_stale_generation(engine):
    e,children=engine
    assert e.recognize(bytearray(6400),threading.Event())=='2+2';settled(e)
    first=e.recycle_ticket();old=e.process
    result=e.recycle_idle(first)
    assert result['status']=='recycled' and result['exit_code']==0 and not result['forced'] and result['ack'] is None
    assert not result['after']['worker_alive'] and result['after']['worker'] is None
    assert result['after']['system']['utc_ms']>=result['before']['system']['utc_ms']
    assert e.model_status()['whisper']=='not_loaded'
    for _ in range(2):e.synthesize('Sentetik.',threading.Event());settled(e)
    assert len(children)==2 and children[-1].piper and not children[-1].whisper
    assert children[-1].calls==['tts','tts']
    assert e.recycle_idle(first)['status']=='stale' and children[-1].poll() is None
    current=e.recycle_ticket()
    e.recognize(bytearray(6400),threading.Event());settled(e)
    assert e.recycle_idle(current)['status']=='stale'  # Aynı process'teki sıcak istek de revision değiştirir.
    assert old.poll()==0


def test_ticket_from_other_controller_is_rejected(engine):
    e,_=engine;e._start()
    other=LocalSpeech(allow_recycling=True)
    assert e.recycle_idle(other.recycle_ticket())['status']=='stale' and e.process.poll() is None


def test_dependency_exception_releases_lease_but_invalidates_old_cleanup(engine):
    e,_=engine;e._start();ticket=e.recycle_ticket()
    with pytest.raises(RuntimeError):
        with e.dependency():
            assert e.recycle_ticket() is None and e.recycle_idle(ticket)['status']=='in_use'
            raise RuntimeError('synthetic')
    assert e.recycle_idle(ticket)['status']=='stale' and e.process.poll() is None
    assert e.recycle_idle(e.recycle_ticket())['status']=='recycled'


def test_unfinished_writer_is_not_idle_and_wrong_worker_kind_cannot_recycle(engine):
    e,_=engine;e._start();ticket=e.recycle_ticket();e.recycling.writer_done.clear()
    try:assert e.recycle_idle(ticket)['status']=='busy' and e.process.poll() is None
    finally:e.recycling.writer_done.set()
    other=LocalSpeech(worker_kind='playback',allow_recycling=True)
    assert other.recycle_idle(other.recycle_ticket())==dict(status='disabled')


def test_confirmed_exit_never_queries_potentially_reused_pid():
    from nova.infrastructure.resource_journal import ResourceJournal
    j=ResourceJournal(process=lambda pid:pytest.fail('Ölü PID yeniden sorgulanmamalı'))
    j.record('speech','exit',pid=123,exit_code=0,forced=False,exited=True)
    row=j.view()['events'][0]
    assert row['pid']==123 and row['process']==dict(rss_mib=None,private_commit_mib=None,valid=False)


def test_developer_cli_defaults_off_and_denies_live_app(monkeypatch):
    import importlib.util
    from pathlib import Path
    script=Path(__file__).parents[3]/'scripts/speech_recycling_check.py'
    monkeypatch.syspath_prepend(str(script.parent))
    spec=importlib.util.spec_from_file_location('recycling_cli_test',script)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    monkeypatch.setattr(module,'LocalSpeech',lambda **kw:pytest.fail('Worker açılmamalı'))
    monkeypatch.setattr('sys.argv',['speech_recycling_check.py'])
    assert module.main()==0
    monkeypatch.setattr(module,'production_closed',lambda:False)
    monkeypatch.setattr('sys.argv',['speech_recycling_check.py','--run'])
    with pytest.raises(SystemExit):module.main()


def test_request_wins_race_and_recycle_never_terminates_active_request(engine):
    e,children=engine;e._start();ticket=e.recycle_ticket()
    entered,release=threading.Event(),threading.Event();children[-1].block=(entered,release)
    output=[]
    t=threading.Thread(target=lambda:output.append(e.synthesize('Sentetik.',threading.Event())));t.start()
    try:
        assert entered.wait(1)
        assert e.recycle_idle(ticket)['status']=='busy' and children[-1].poll() is None
    finally:release.set();t.join(2)
    assert output and len(children)==1


def test_recycle_wins_race_then_new_request_uses_new_generation(engine):
    e,children=engine;e._start();old=e.process;ticket=e.recycle_ticket()
    entered,release=threading.Event(),threading.Event()
    def close():entered.set();release.wait(1);old.code=0;old.eof.set()
    old.stdin.close=close
    retired=[];output=[]
    t=threading.Thread(target=lambda:retired.append(e.recycle_idle(ticket)));t.start()
    assert entered.wait(1)
    request=threading.Thread(target=lambda:output.append(e.synthesize('Sentetik.',threading.Event())));request.start()
    try:assert len(children)==1 and old.poll() is None
    finally:release.set();t.join(2);request.join(2)
    assert retired[0]['status']=='recycled' and output and len(children)==2
    assert e.recycle_idle(ticket)['status']=='stale' and children[-1].poll() is None


def test_review_response_idempotency_and_active_playback_are_preserved(engine,tmp_path):
    e,children=engine;runtime=ChatRuntime(tmp_path/'budget.sqlite3',mode='disabled')
    entered,finish=threading.Event(),threading.Event()
    class Playback(Audio):
        def play(self,*args,**kwargs):
            entered.set();assert finish.wait(2)
            return super().play(*args,**kwargs)
    voice=VoiceService(Playback(),e,runtime.get)
    sid=str(uuid4())
    try:
        voice.start(sid);voice.stop(sid);voice.thread.join(2);settled(e)
        assert voice.state==VoiceState.REVIEWING
        before=voice.view().copy();assert e.recycle_idle(e.recycle_ticket())['status']=='recycled'
        assert voice.view()==before and runtime.service is None
        pending=e.recycle_ticket()
        voice.confirm(sid,'2+2');assert entered.wait(2)
        assert e.recycle_idle(pending)['status']=='in_use' and e.process.poll() is None
        finish.set();voice.thread.join(2);settled(e)
        before=voice.view().copy();assert before['reply']=='Dört.' and before['state']=='idle'
        assert e.recycle_idle(e.recycle_ticket())['status']=='recycled' and voice.view()==before
        assert runtime.get().state()['usage']['requests']==0
        with pytest.raises(VoiceError):voice.confirm(sid,'2+2')
        assert [child.calls for child in children]==[['stt'],['tts']]
    finally:finish.set();voice.close();runtime.close()


def test_wake_full_cycle_with_explicit_review_recycle_and_resume(system,engine,tmp_path):
    wake,voice,workers,now,memory=system;e,_=engine
    voice.speech=e;runtime=ChatRuntime(tmp_path/'budget.sqlite3',mode='disabled');voice.chat=runtime.get
    try:
        event=detect(system);sid=str(uuid4());wake.capture(event,sid);voice.stop(sid);voice.thread.join(2);settled(e)
        wake.tick();assert voice.state==VoiceState.REVIEWING and wake.worker is None
        assert e.recycle_idle(e.recycle_ticket())['status']=='recycled'
        voice.confirm(sid,'2+2');voice.thread.join(2);settled(e)
        assert voice.reply=='Dört.' and voice.audio.played
        assert e.recycle_idle(e.recycle_ticket())['status']=='recycled'
        wake.tick();now[0]=1;wake.heartbeat(True);wake.tick()
        assert wake.enabled and len(workers)==2 and not voice.audio.active
        assert runtime.get().state()['usage']['requests']==0
    finally:runtime.close()


@pytest.mark.parametrize('kind',['cancel','timeout'])
def test_cancellation_and_timeout_remain_bounded_and_do_not_repeat(kind):
    e=LocalSpeech(timeout=.15,allow_recycling=True)
    child=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(30)'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
    e.process=child;e.results=queue.Queue();e._start=lambda:None
    cancel=threading.Event();timer=threading.Timer(.05,cancel.set)
    if kind=='cancel':timer.start()
    try:
        with pytest.raises(VoiceError) as error:e.synthesize('Sentetik.',cancel)
        assert error.value.code==('VOICE_CANCELLED' if kind=='cancel' else 'TTS_TIMEOUT')
        assert child.poll() is not None
    finally:timer.cancel();e.close()


def test_real_fixed_idle_worker_exits_zero_on_eof_without_model_or_audio():
    e=LocalSpeech(stt_model='small',profile='vad_padded',allow_recycling=True)
    try:
        e._start();result=e.recycle_idle(e.recycle_ticket())
        assert result['status']=='recycled' and result['exit_code']==0 and not result['forced']
        assert result['eof_sent'] and result['reader_finished'] and result['after']['worker_alive'] is False
        assert e.process is None and e.model_status()['whisper']=='not_loaded'
    finally:e.close()


@pytest.mark.parametrize('mode',['nonzero','hung'])
def test_real_nonzero_or_forced_exit_is_failed_and_latched(mode):
    e=LocalSpeech(allow_recycling=True)
    code='import sys;sys.stdin.buffer.read();sys.exit(7)' if mode=='nonzero' else 'import time;time.sleep(30)'
    child=subprocess.Popen([sys.executable,'-I','-c',code],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
    e.process=child
    try:
        result=e.recycle_idle(e.recycle_ticket())
        assert result['status']=='failed' and result['automatic_retry'] is False
        assert result['exit_code']!=0 and result['forced']==(mode=='hung') and result['ack'] is None
        with pytest.raises(VoiceError):e.synthesize('Sentetik.',threading.Event())
        assert e.process is None
    finally:e.close()
