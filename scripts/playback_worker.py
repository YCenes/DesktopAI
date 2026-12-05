"""Tek output işi; sabit izole giriş, PCM yalnızca RAM/pipe, shell/ağ yok."""
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / 'apps/backend/src'), str(root / '.venv/Lib/site-packages')]

if __name__ == '__main__':
    import base64
    import json
    import threading
    from nova.domain.voice import VoiceError
    from nova.integrations.local_audio import LocalAudio
    from nova.infrastructure.worker_lifecycle import start_parent_watch
    start_parent_watch()
    def send(value):
        sys.stdout.write(json.dumps(value) + '\n')
        sys.stdout.flush()
    try:
        line = sys.stdin.buffer.readline(2_000_001)
        if not line.endswith(b'\n') or len(line) > 2_000_000:
            raise VoiceError('OUTPUT_UNAVAILABLE')
        request = json.loads(line)
        operation = request['operation']
        audio = LocalAudio(isolate_output=False)
        device_id, identity = request['device_id'], request['identity']
        if device_id is not None and (type(device_id) is not int or not 0 <= device_id <= 1024):
            raise VoiceError('OUTPUT_UNAVAILABLE')
        audio.output_id, audio.output_identity = device_id, identity
        if operation == 'input_devices':
            audio.input_id,audio.input_identity=device_id,identity
            result=audio.inputs()
        elif operation == 'output_devices':
            result = audio.outputs()
        elif operation == 'playback':
            pcm = base64.b64decode(request['pcm'], validate=True)
            result = audio.play(pcm, request['rate'], request['volume'], threading.Event(),
                                lambda:send({'event':'playback_started'}))
        else:
            raise VoiceError('OUTPUT_UNAVAILABLE')
        send(result)
    except VoiceError as error:
        send({'error':error.code})
    except Exception:
        send({'error':'OUTPUT_UNAVAILABLE'})
    # Son yanıt pipe okuyucusuna ulaşmadan çıkıp poll/EOF yarışına girme.
    sys.stdin.buffer.readline(1)
