import threading
import sys
from types import SimpleNamespace
import pytest
from nova.integrations.local_audio import LocalAudio
from nova.domain.voice import VoiceError


class CallbackStop(Exception): pass
class CallbackAbort(Exception): pass


@pytest.fixture
def portaudio(monkeypatch):
    sd=SimpleNamespace(default=SimpleNamespace(device=[0,1]), streams=[], status=False, silent_driver=False)
    sd.devices=[dict(name='Mic',hostapi=0,max_output_channels=0),dict(name='Sentetik hoparlör',hostapi=0,max_output_channels=2)]
    sd.query_devices=lambda:sd.devices
    sd.query_hostapis=lambda:[{'name':'Test API'}]
    sd.check_output_settings=lambda **kwargs:None
    sd.CallbackStop=CallbackStop;sd.CallbackAbort=CallbackAbort
    class Output:
        def __init__(self,**kwargs):self.kwargs=kwargs;self.stop=threading.Event();sd.streams.append(self)
        def __enter__(self):
            def run():
                try:
                    while not self.stop.is_set():
                        self.kwargs['callback'](bytearray(2048),1024,None,sd.status)
                        self.stop.wait(.005)
                except (CallbackStop,CallbackAbort):pass
                finally:self.kwargs['finished_callback']()
            self.thread=threading.Thread(target=run,daemon=True)
            if not sd.silent_driver:self.thread.start()
            return self
        def abort(self):self.stop.set()
        def __exit__(self,*args):
            self.abort()
            if self.thread.is_alive():self.thread.join(1)
    sd.RawOutputStream=Output
    monkeypatch.setitem(sys.modules,'sounddevice',sd)
    return sd


def test_playback_callbacks_start_finish_and_device(portaudio):
    audio=LocalAudio(isolate_output=False);calls=[]
    result=audio.play(b'\x00\x10'*4000,22050,.7,threading.Event(),lambda:calls.append('started'))
    assert result=={'frames':4000,'device_id':1,'completed':True}
    assert calls==['started']
    assert portaudio.streams[0].kwargs['device']==1
    assert portaudio.streams[0].kwargs['dtype']=='int16'


@pytest.mark.parametrize('pcm,rate',[(b'',22050),(b'1',22050),(b'\0'*100,22050),(b'12',16000),(None,22050)])
def test_invalid_pcm_never_starts_device(portaudio,pcm,rate):
    with pytest.raises(VoiceError) as error:LocalAudio(isolate_output=False).play(pcm,rate,.7,threading.Event())
    assert error.value.code=='TTS_INVALID_AUDIO' and not portaudio.streams


def test_wrong_removed_or_replaced_device_is_not_silent_fallback(portaudio):
    audio=LocalAudio(isolate_output=False)
    with pytest.raises(VoiceError):audio.select_output(99)
    assert audio.select_output(1)['effective_id']==1
    portaudio.devices[1]['name']='Başka cihaz'
    assert audio.outputs()['error_code']=='OUTPUT_DEVICE_CHANGED'
    with pytest.raises(VoiceError) as error:audio.play(b'\x00\x10'*100,22050,.7,threading.Event())
    assert error.value.code=='OUTPUT_DEVICE_CHANGED' and not portaudio.streams
    assert audio.select_output(None)['effective_id']==1


def test_device_error_and_driver_timeout_do_not_report_started(portaudio):
    audio=LocalAudio(isolate_output=False);started=[]
    portaudio.status=True
    with pytest.raises(VoiceError) as error:audio.play(b'\x00\x10'*100,22050,.7,threading.Event(),lambda:started.append(True))
    assert error.value.code=='OUTPUT_UNAVAILABLE' and not started
    portaudio.status=False;portaudio.silent_driver=True;audio.playback_grace=.01
    with pytest.raises(VoiceError) as error:audio.play(b'\x00\x10'*100,22050,.7,threading.Event(),lambda:started.append(True))
    assert error.value.code=='PLAYBACK_TIMEOUT' and not started


def test_cancel_stops_output_without_completion(portaudio):
    cancel=threading.Event()
    result=LocalAudio(isolate_output=False).play(b'\x00\x10'*10000,22050,.7,cancel,lambda:cancel.set())
    assert cancel.is_set() and not result['completed']


def test_unavailable_default_device_still_lists_choices(portaudio):
    portaudio.default.device=[0,-1];audio=LocalAudio(isolate_output=False)
    state=audio.outputs()
    assert state['error_code']=='OUTPUT_UNAVAILABLE' and state['devices']
    assert audio.select_output(1)['effective_id']==1
