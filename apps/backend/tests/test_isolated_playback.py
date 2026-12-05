import queue
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import pytest
from nova.domain.voice import VoiceError
from nova.integrations.local_playback import LocalPlayback
from nova.integrations.local_speech import LocalSpeech


def test_hung_native_open_is_killed_before_callback(monkeypatch):
    children=[]
    def factory(**kwargs):
        engine=LocalSpeech(timeout=.1,worker_kind='playback')
        def start():
            child=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(30)'],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
            children.append(child);engine.process=child;engine.results=queue.Queue()
        engine._start=start
        return engine
    monkeypatch.setattr('nova.integrations.local_playback.LocalSpeech',factory)
    started=[];begin=time.monotonic()
    with pytest.raises(VoiceError) as error:
        LocalPlayback().play(b'\x00\x10'*100,22050,.7,threading.Event(),lambda:started.append(True),None,None)
    assert error.value.code=='PLAYBACK_TIMEOUT' and not started
    assert time.monotonic()-begin<3 and children[0].poll() is not None


def test_playback_requires_event_and_exact_final_frames(monkeypatch):
    closed=[]
    def request(operation,payload,cancel,on_event=None):
        assert operation=='playback' and payload['rate']==22050
        on_event({'event':'playback_started'})
        return {'frames':100,'device_id':3,'completed':True}
    def close(**kwargs):
        closed.append(kwargs)
        return dict(successful=True)
    monkeypatch.setattr('nova.integrations.local_playback.LocalSpeech',lambda **kw:SimpleNamespace(_request=request,close=close))
    started=[]
    result=LocalPlayback().play(b'\x00\x10'*100,22050,.7,threading.Event(),lambda:started.append(True),3,None)
    assert started==[True] and result['completed'] and closed==[dict(graceful=True)]
    monkeypatch.setattr('nova.integrations.local_playback.LocalSpeech',lambda **kw:SimpleNamespace(_request=lambda *a,**k:{'frames':100,'device_id':3,'completed':True},close=lambda:None))
    with pytest.raises(VoiceError):LocalPlayback().play(b'\x00\x10'*100,22050,.7,threading.Event(),None,3,None)


def test_timeout_includes_waiting_for_previous_operation_lock():
    engine=LocalSpeech(timeout=.05);engine.lock.acquire()
    try:
        begin=time.monotonic()
        with pytest.raises(VoiceError) as error:engine.synthesize('Test.',threading.Event())
        assert error.value.code=='TTS_TIMEOUT' and time.monotonic()-begin<.5
    finally:engine.lock.release()


def test_cleanup_does_not_wait_for_blocked_pipe_close(monkeypatch):
    blocked=threading.Event();entered=threading.Event()
    def close():entered.set();blocked.wait(2)
    engine=LocalSpeech()
    engine.process=SimpleNamespace(poll=lambda:0,wait=lambda timeout:0,stdin=SimpleNamespace(close=close),stdout=SimpleNamespace(close=lambda:None))
    try:
        begin=time.monotonic();engine.close()
        assert entered.wait(.5) and time.monotonic()-begin<1
    finally:blocked.set()


def test_output_worker_uses_fixed_script_and_filtered_windows_path(monkeypatch):
    import io
    captured={}
    def popen(args,**kwargs):
        captured.update(args=args,**kwargs)
        return SimpleNamespace(poll=lambda:0,wait=lambda timeout:0,stdin=io.BytesIO(),stdout=io.BytesIO())
    monkeypatch.setattr(subprocess,'Popen',popen)
    monkeypatch.setenv('AI_GATEWAY_API_KEY','synthetic-test-key')
    monkeypatch.setenv('PATH','synthetic-user-path')
    engine=LocalSpeech(worker_kind='playback')
    engine._start()
    try:
        assert captured['args'][-1].endswith('playback_worker.py')
        assert 'AI_GATEWAY_API_KEY' not in captured['env']
        assert captured['env']['PATH']!='synthetic-user-path'
        if sys.platform=='win32':assert captured['env']['PATH'].endswith('System32')
    finally:engine.close()
