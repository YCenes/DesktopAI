"""Aynı sabit small worker; tanı profili yalnız bu özel pipe işleminde seçilir."""
import base64
from nova.domain.voice import AudioClip,VoiceError,MAX_CAPTURE_BYTES
from nova.integrations.local_speech import LocalSpeech
from nova.integrations.audio_diagnostics import DIAGNOSTIC_PROFILES,validate_diagnostic


class LocalDiagnostics:
    def __init__(self):self.controller=LocalSpeech(stt_model='small')
    def analyze(self,clip,cancel,profile):
        if profile not in DIAGNOSTIC_PROFILES or not isinstance(clip,AudioClip):raise VoiceError('STT_FAILED')
        if type(clip.sample_rate) is not int or clip.sample_rate not in (16000,22050,24000,32000,44100,48000) or type(clip.channels) is not int or clip.channels not in (1,2) or not isinstance(clip.data,bytearray) or len(clip.data)>MAX_CAPTURE_BYTES or len(clip.data)%(2*clip.channels) or not .2<=clip.duration()<=15:raise VoiceError('AUDIO_FORMAT')
        result=self.controller._request('diagnostics',dict(pcm=base64.b64encode(clip.data).decode('ascii'),
            sample_rate=clip.sample_rate,channels=clip.channels,profile=profile),cancel)
        result=validate_diagnostic(result,clip.duration(),profile)
        if result['signal']['source_rate']!=clip.sample_rate or result['signal']['source_channels']!=clip.channels:raise VoiceError('AUDIO_FORMAT')
        return result
    def close(self):self.controller.close()
