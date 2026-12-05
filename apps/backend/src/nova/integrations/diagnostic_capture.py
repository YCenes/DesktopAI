"""Manuel tanılamaya özel sabit capture child; açılış/close takılırsa terminate."""
import base64
import threading
from nova.domain.voice import AudioClip,VoiceError,MAX_CAPTURE_BYTES,MAX_SECONDS
from nova.integrations.local_speech import LocalSpeech


class DiagnosticCapture:
    def __init__(self):
        self.controller=LocalSpeech(timeout=5,worker_kind='capture')
        self.cancel=threading.Event()

    def start(self,device_id=None):
        if device_id is not None and (type(device_id) is not int or not 0<=device_id<=1024):raise VoiceError('MIC_UNAVAILABLE')
        result=self.controller._request('capture_start',{'device_id':device_id},self.cancel)
        if not isinstance(result,dict) or set(result)!={'info'}:raise VoiceError('MIC_UNAVAILABLE')
        return validate_info(result['info'])

    def finish(self):
        result=self.controller._request('capture_finish',{},self.cancel)
        data=bytearray()
        try:
            if not isinstance(result,dict) or set(result)!={'pcm','info'} or not isinstance(result['pcm'],str):raise VoiceError('AUDIO_FORMAT')
            if len(result['pcm'])>4*((MAX_CAPTURE_BYTES+2)//3):raise VoiceError('AUDIO_LIMIT')
            info=validate_info(result['info'])
            data=bytearray(base64.b64decode(result['pcm'],validate=True))
            clip=AudioClip(data,info['requested_rate'],info['stream_channels'])
            if len(data)>MAX_CAPTURE_BYTES or len(data)%(2*clip.channels) or not .2<=clip.duration()<=MAX_SECONDS:raise VoiceError('AUDIO_EMPTY')
            return clip,info
        except (ValueError,TypeError):
            data[:]=b'\0'*len(data);data.clear();raise VoiceError('AUDIO_FORMAT') from None
        except BaseException:
            data[:]=b'\0'*len(data);data.clear();raise
        finally:
            try:self.close()
            except BaseException:
                data[:]=b'\0'*len(data);data.clear();raise

    def close(self):
        self.cancel.set();self.controller.close()


def validate_info(info):
    import math
    if not isinstance(info,dict):raise VoiceError('AUDIO_FORMAT')
    required={'device','device_default_rate','requested_rate','stream_rate','stream_channels','native_max_channels','sample_format','post_release_tail_seconds','ready_seconds'}
    if not required<=set(info) or set(info)-required-{'release_tail_elapsed_seconds','stop_seconds'}:raise VoiceError('AUDIO_FORMAT')
    device=info['device']
    if not isinstance(device,dict) or set(device)!={'id','name','host_api'}:raise VoiceError('AUDIO_FORMAT')
    if type(device['id']) is not int or not 0<=device['id']<=1024 or not isinstance(device['name'],str) or len(device['name'])>128 or not isinstance(device['host_api'],str) or len(device['host_api'])>64:raise VoiceError('AUDIO_FORMAT')
    for key,value in info.items():
        if key in {'device','sample_format'}:continue
        if type(value) not in (int,float) or not math.isfinite(value) or value<0:raise VoiceError('AUDIO_FORMAT')
    if type(info['requested_rate']) is not int or info['requested_rate'] not in (16000,22050,24000,32000,44100,48000) or type(info['stream_channels']) is not int or info['stream_channels'] not in (1,2) or info['stream_rate']!=info['requested_rate'] or info['sample_format']!='int16':raise VoiceError('AUDIO_FORMAT')
    return info
