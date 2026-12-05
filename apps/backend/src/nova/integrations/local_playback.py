"""Native aygıt sorgu/aç/start/stop dahil bütün output işi sonlandırılabilir süreçte."""
import base64
import threading
from nova.domain.voice import VoiceError, validate_pcm
from nova.integrations.local_speech import LocalSpeech


class LocalPlayback:
    journal = None
    def inputs(self,device_id,identity):
        worker=LocalSpeech(timeout=5,worker_kind='playback')
        try:return worker._request('input_devices',{'device_id':device_id,'identity':identity},threading.Event())
        finally:worker.close()

    def outputs(self, device_id, identity):
        worker = LocalSpeech(timeout=5, worker_kind='playback')
        try:
            return worker._request('output_devices', {'device_id': device_id, 'identity': identity}, threading.Event())
        finally:
            worker.close()

    def play(self, pcm, rate, volume, cancel, on_started, device_id, identity):
        validate_pcm(pcm, rate)
        worker = LocalSpeech(timeout=len(pcm)/(2*rate)+10, worker_kind='playback', journal=self.journal)
        started = False
        completed = False
        def event(message):
            nonlocal started
            if message != {'event':'playback_started'} or started:
                raise VoiceError('OUTPUT_UNAVAILABLE')
            started = True
            if on_started:
                on_started()
        try:
            result = worker._request('playback', {
                'pcm':base64.b64encode(pcm).decode('ascii'), 'rate':rate, 'volume':volume,
                'device_id':device_id, 'identity':identity,
            }, cancel, on_event=event)
            if (not isinstance(result,dict) or set(result) != {'completed','frames','device_id'}
                or result['completed'] is not True or not started
                or type(result['frames']) is not int or result['frames'] != len(pcm)//2
                or type(result['device_id']) is not int or not 0 <= result['device_id'] <= 1024):
                raise VoiceError('OUTPUT_UNAVAILABLE')
            completed = True
            return result
        finally:
            if completed:
                cleanup = worker.close(graceful=True)
                if not cleanup['successful']:
                    raise VoiceError('OUTPUT_UNAVAILABLE')
            else:
                worker.close()
