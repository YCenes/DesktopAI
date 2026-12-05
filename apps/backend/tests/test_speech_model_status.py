import base64
import io
import json
import logging
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
from nova.domain.voice import RecognitionResult


def test_worker_reports_real_object_lifecycle_and_reuses_models(monkeypatch):
    """Gerçek worker loop'u; SDK'lar sentetik, fiziksel ses/model yüklenmez."""
    import nova.integrations.speech_worker as worker
    calls={'stt':0,'tts':0}
    def whisper(*args,**kwargs):calls['stt']+=1;return object()
    class Voice:
        @staticmethod
        def load(*args,**kwargs):calls['tts']+=1;return Voice()
        def synthesize(self,*args,**kwargs):
            yield SimpleNamespace(sample_rate=22050,sample_channels=1,audio_int16_bytes=b'\0\x10'*100)
    inputs=[]
    for _ in range(2):
        inputs.extend([dict(operation='stt',pcm=base64.b64encode(bytes(6400)).decode()),dict(operation='tts',text='Sentetik test.')])
    capture=io.StringIO();old_disable=logging.root.manager.disable
    try:
        with monkeypatch.context() as m:
            m.setitem(sys.modules,'faster_whisper',SimpleNamespace(WhisperModel=whisper))
            m.setitem(sys.modules,'ctranslate2',SimpleNamespace(set_random_seed=lambda _:None))
            m.setitem(sys.modules,'piper',SimpleNamespace(PiperVoice=Voice,SynthesisConfig=lambda **kw:None))
            m.setattr(worker,'verify',lambda *args:Path('synthetic-assets'))
            m.setattr(worker,'recognize_pcm',lambda *args:RecognitionResult('Sentetik test.',{}))
            m.setattr(worker,'start_parent_watch',lambda:None)
            m.setattr(socket,'socket',socket.socket)  # main'in network deny değişikliğini de restore eder.
            m.setattr(sys,'stdin',SimpleNamespace(buffer=io.BytesIO(('\n'.join(json.dumps(x) for x in inputs)+'\n').encode())))
            m.setattr(sys,'stdout',capture)
            worker.main(stt_model='small',profile='vad_padded')
    finally:logging.disable(old_disable)
    rows=[json.loads(line) for line in capture.getvalue().splitlines()]
    states=[r for r in rows if r.get('event')=='model_state']
    assert calls=={'stt':1,'tts':1}  # İki turda tek worker iki modeli cache'de tutar.
    assert states==[
        dict(event='model_state',whisper='loading',piper='not_loaded'),
        dict(event='model_state',whisper='loaded',piper='not_loaded'),
        dict(event='model_state',whisper='loaded',piper='loading'),
        dict(event='model_state',whisper='loaded',piper='loaded')]
    assert len(rows)==8 and all(set(s)=={'event','whisper','piper'} for s in states)
