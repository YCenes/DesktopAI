import threading
import queue
from types import SimpleNamespace
import pytest
from nova.integrations.local_speech import LocalSpeech
from nova.domain.voice import VoiceError


def test_real_timeout_terminates_worker(monkeypatch):
    engine=LocalSpeech(timeout=0.01);closed=[]
    process=SimpleNamespace(stdin=SimpleNamespace(write=lambda data:None,flush=lambda:None),poll=lambda:None)
    monkeypatch.setattr(engine,'_start',lambda:None)
    engine.process=process;engine.results=queue.Queue()
    monkeypatch.setattr(engine,'close',lambda:closed.append(True))
    with pytest.raises(VoiceError) as error:engine.recognize(bytearray(6400),threading.Event())
    assert error.value.code=='STT_TIMEOUT' and closed


def test_cancel_before_start_does_not_launch(monkeypatch):
    engine=LocalSpeech();event=threading.Event();event.set()
    monkeypatch.setattr(engine,'_start',lambda:pytest.fail('Başlatılmamalı'))
    with pytest.raises(VoiceError) as error:engine.recognize(bytearray(6400),event)
    assert error.value.code=='VOICE_CANCELLED'


def test_model_diagnostics_start_unknown_then_follow_typed_worker_events(monkeypatch):
    engine=LocalSpeech()
    assert engine.model_status()==dict(whisper='not_loaded',piper='not_loaded',speech_worker_alive=False)
    process=SimpleNamespace(stdin=SimpleNamespace(write=lambda data:None,flush=lambda:None),poll=lambda:None)
    engine.process=process;engine.results=queue.Queue()
    monkeypatch.setattr(engine,'_start',lambda:None)
    for event in [dict(event='model_state',whisper='loading',piper='not_loaded'),
                  dict(event='model_state',whisper='loaded',piper='loaded'),{'pcm':'ABAAAA==','rate':22050}]:
        engine.results.put(event)
    engine._request('tts',{'text':'sentetik'},threading.Event())
    assert engine.model_status()==dict(whisper='loaded',piper='loaded',speech_worker_alive=True)
    process.poll=lambda:0
    assert engine.model_status()['whisper']=='not_loaded'


@pytest.mark.parametrize('extra',[{'transcript':'private'},{'whisper':'private'},{'piper':'mystery'}])
def test_model_state_events_reject_unknown_or_sensitive_payload(monkeypatch,extra):
    engine=LocalSpeech();engine.process=SimpleNamespace(stdin=SimpleNamespace(write=lambda data:None,flush=lambda:None),poll=lambda:None)
    engine.results=queue.Queue();engine.results.put({'event':'model_state','whisper':'loaded','piper':'loaded',**extra})
    monkeypatch.setattr(engine,'_start',lambda:None)
    with pytest.raises(VoiceError):engine._request('tts',{'text':'sentetik'},threading.Event())


def test_missing_and_tampered_assets(tmp_path,monkeypatch):
    from nova.infrastructure import voice_assets as assets
    monkeypatch.setattr(assets,'ROOT',tmp_path)
    with pytest.raises(VoiceError):assets.verify('stt')
    (tmp_path/'stt').mkdir();(tmp_path/'stt/config.json').write_text('changed')
    with pytest.raises(VoiceError):assets.verify('stt')


def test_real_hung_child_is_terminated(monkeypatch):
    import subprocess
    import sys
    engine=LocalSpeech(timeout=0.15)
    child=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(30)'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                           creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
    engine.process=child;engine.results=queue.Queue()
    monkeypatch.setattr(engine,'_start',lambda:None)
    with pytest.raises(VoiceError) as error:engine.synthesize('Merhaba.',threading.Event())
    assert error.value.code=='TTS_TIMEOUT' and child.poll() is not None


def test_cancel_inflight_terminates_real_child(monkeypatch):
    import subprocess
    import sys
    engine=LocalSpeech()
    child=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(30)'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                           creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
    engine.process=child;engine.results=queue.Queue()
    monkeypatch.setattr(engine,'_start',lambda:None)
    event=threading.Event();timer=threading.Timer(.1,event.set);timer.start()
    try:
        with pytest.raises(VoiceError) as error:engine.recognize(bytearray(6400),event)
        assert error.value.code=='VOICE_CANCELLED' and child.poll() is not None
    finally:timer.cancel();engine.close()


@pytest.mark.parametrize('response',[{}, {'pcm':'???','rate':22050}, {'pcm':'','rate':22050}, {'pcm':'AQI=','rate':16000}])
def test_invalid_synthesis_response_is_tts_error(monkeypatch,response):
    engine=LocalSpeech();monkeypatch.setattr(engine,'_request',lambda *args:response)
    with pytest.raises(VoiceError) as error:engine.synthesize('Test.',threading.Event())
    assert error.value.code=='TTS_INVALID_AUDIO'


@pytest.mark.parametrize('response',[{}, {'text':'iki','metrics':{'rms':'private'}}, {'text':'iki','metrics':{'rms':float('nan')}}, {'text':'iki','metrics':{},'audio':'private'}, {'text':'','metrics':{}}])
def test_invalid_recognition_metrics_fail_closed(monkeypatch,response):
    engine=LocalSpeech();monkeypatch.setattr(engine,'_request',lambda *a,**k:response)
    with pytest.raises(VoiceError):engine.recognize_detailed(bytearray(6400),threading.Event())


def test_capture_metadata_is_sent_to_local_worker_without_rewriting(monkeypatch):
    from nova.domain.voice import AudioClip
    engine=LocalSpeech();seen=[]
    def request(operation,payload,cancel):
        seen.append((operation,payload));return {'text':'Üç artı iki kaç?','metrics':{'rms':.1}}
    monkeypatch.setattr(engine,'_request',request)
    result=engine.recognize_detailed(AudioClip(bytearray(48000),48000,2),threading.Event())
    assert result.text=='Üç artı iki kaç?' and result.metrics['rms']==.1
    assert seen[0][0]=='stt' and seen[0][1]['sample_rate']==48000 and seen[0][1]['channels']==2
