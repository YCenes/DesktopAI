"""İki dar capture mesajı; ses RAM/pipe dışında tutulmaz."""
import base64
import json
import sys
import threading
from nova.domain.voice import VoiceError,MAX_SECONDS
from nova.integrations.local_audio import LocalAudio
from nova.infrastructure.worker_lifecycle import start_parent_watch


def main():
    start_parent_watch();audio=LocalAudio(isolate_output=False);timer=None;clip=None
    def receive():
        line=sys.stdin.buffer.readline(4097)
        if len(line)>4096 or not line.endswith(b'\n'):raise VoiceError('MIC_UNAVAILABLE')
        return json.loads(line)
    def send(result):
        sys.stdout.write(json.dumps(result)+'\n');sys.stdout.flush()
    try:
        request=receive()
        if set(request)!={'operation','device_id'} or request['operation']!='capture_start':raise VoiceError('MIC_UNAVAILABLE')
        audio.select_input(request['device_id']);audio.start()
        expired=threading.Event()
        def expire():expired.set();audio.discard()
        timer=threading.Timer(MAX_SECONDS,expire);timer.daemon=True;timer.start()
        send({'info':dict(audio.capture_info)})
        request=receive()
        if request!={'operation':'capture_finish'}:raise VoiceError('MIC_UNAVAILABLE')
        timer.cancel()
        if expired.is_set():raise VoiceError('AUDIO_LIMIT')
        clip=audio.finish()
        send({'pcm':base64.b64encode(clip.data).decode('ascii'),'info':dict(audio.capture_info)})
    except VoiceError as error:send({'error':error.code})
    except Exception:send({'error':'MIC_UNAVAILABLE'})
    finally:
        if timer:timer.cancel()
        if clip:clip.data[:]=b'\0'*len(clip.data);clip.data.clear()
        audio.discard()
    # Parent yanıtı alıp kendi child handle'ını kapatır; EOF yarışı yok.
    sys.stdin.buffer.readline(1)
