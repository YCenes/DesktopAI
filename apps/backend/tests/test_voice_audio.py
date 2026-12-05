import sys
import threading
from types import SimpleNamespace
import pytest
from nova.domain.voice import MAX_INPUT_BYTES, VoiceError
from nova.integrations.local_audio import LocalAudio


class Stream:
    def __init__(self, **kwargs):
        self.callback = kwargs['callback']; self.closed = False
        self.samplerate=kwargs['samplerate'];self.channels=kwargs['channels']
    def start(self): self.callback(b'\x01\x00' * 800, 800, None, False)
    def abort(self): pass
    def stop(self):pass
    def close(self): self.closed = True


@pytest.fixture
def audio(monkeypatch):
    monkeypatch.setattr('nova.integrations.local_audio.microphone_permission', lambda: None)
    devices=[dict(name='Fake mic',hostapi=0,max_input_channels=1,default_samplerate=16000)]
    sd=SimpleNamespace(RawInputStream=Stream,default=SimpleNamespace(device=[0,0]),
        query_devices=lambda i=None:devices if i is None else devices[i],query_hostapis=lambda:[{'name':'Test'}],check_input_settings=lambda **kwargs:None)
    monkeypatch.setitem(sys.modules, 'sounddevice',sd)
    result=LocalAudio(isolate_output=False);result.tail_seconds=0
    return result


def test_record_stop_repeat_cleanup(audio):
    for _ in range(3):
        audio.start(); stream = audio.stream
        assert len(audio.finish()) == 1600
        assert stream.closed and not audio.buffer and audio.stream is None


def test_cancel_erases_buffer(audio):
    audio.start(); buf = audio.buffer; audio.discard()
    assert not buf and audio.stream is None


def test_callback_bounded_and_overflow(audio):
    audio.start()
    audio.stream.callback(b'\x00' * (MAX_INPUT_BYTES * 2), 0, None, False)
    assert len(audio.buffer) == MAX_INPUT_BYTES
    audio.stream.callback(b'\x00', 0, None, True)
    with pytest.raises(VoiceError, match='veri kaybı'): audio.finish()
    assert not audio.buffer


def test_unavailable(monkeypatch, audio):
    def fail(**kwargs): raise OSError('private device details')
    monkeypatch.setitem(sys.modules, 'sounddevice', SimpleNamespace(RawInputStream=fail))
    with pytest.raises(VoiceError) as error: audio.start()
    assert error.value.code == 'MIC_UNAVAILABLE' and not audio.buffer


def test_permission_failure(monkeypatch, audio):
    def deny(): raise VoiceError('MIC_PERMISSION')
    monkeypatch.setattr('nova.integrations.local_audio.microphone_permission', deny)
    with pytest.raises(VoiceError) as error: audio.start()
    assert error.value.code == 'MIC_PERMISSION'


def test_finish_drains_tail_but_cancel_aborts(audio):
    audio.start();stream=audio.stream;events=[]
    def drain():
        events.append('stop');stream.callback(b'\x02\0'*160,160,None,False)
    stream.stop=drain;stream.abort=lambda:events.append('abort')
    clip=audio.finish()
    assert events==['stop'] and len(clip.data)==1920 and clip.data[-2:]==b'\x02\0'
    assert clip.sample_rate==16000 and clip.channels==1
    audio.start();audio.stream.abort=lambda:events.append('abort');audio.discard()
    assert events[-1]=='abort' and not audio.buffer


def test_selected_input_identity_change_fails_closed(audio,monkeypatch):
    audio.select_input(0)
    sys.modules['sounddevice'].query_devices=lambda i=None:([dict(name='Other',hostapi=0,max_input_channels=1)] if i is None else {})
    with pytest.raises(VoiceError) as error:audio.start()
    assert error.value.code=='MIC_DEVICE_CHANGED' and audio.stream is None


def test_capture_stereo_fallback_uses_verified_native_format(audio):
    sd=sys.modules['sounddevice'];observed=[]
    device=dict(name='Fake mic',hostapi=0,max_input_channels=2,default_samplerate=48000)
    sd.query_devices=lambda i=None:[device] if i is None else device
    def check(**options):
        observed.append(options)
        if options['channels']==1:raise ValueError('mono unavailable')
    sd.check_input_settings=check
    audio.start();clip=audio.finish()
    assert clip.sample_rate==48000 and clip.channels==2
    assert observed[-1]['device']==0 and observed[-1]['dtype']=='int16'


def test_first_callback_required_before_listening(audio):
    class NoFrames(Stream):
        def start(self):pass
    sys.modules['sounddevice'].RawInputStream=NoFrames
    with pytest.raises(VoiceError) as error:audio.start()
    assert error.value.code=='MIC_UNAVAILABLE' and audio.stream is None and not audio.buffer


def test_driver_stop_failure_cleanup_and_new_recording(audio):
    audio.start();data=audio.buffer
    audio.stream.stop=lambda:(_ for _ in ()).throw(OSError('private driver error'))
    with pytest.raises(VoiceError) as error:audio.finish()
    assert error.value.code=='MIC_UNAVAILABLE' and not data and audio.stream is None
    audio.start();audio.stream.abort=lambda:(_ for _ in ()).throw(OSError('private'))
    audio.discard();assert not audio.buffer and audio.stream is None
    audio.start();assert len(audio.finish())>0
