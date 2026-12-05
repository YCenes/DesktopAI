"""CPU modelleri yalnızca ilk istekte yüklenir. Ağ/Hub indirme yolu kullanılmaz."""
import base64
import json
import logging
import os
import socket
import sys
import threading
import time
from nova.domain.voice import VoiceError, MAX_INPUT_BYTES, MAX_OUTPUT_BYTES
from nova.infrastructure.voice_assets import verify
from nova.integrations.speech_recognition import recognize_pcm
from nova.infrastructure.worker_lifecycle import start_parent_watch


def main(stt_model='tiny', beam_size=3, profile='baseline'):
    logging.disable(logging.CRITICAL)
    # Yerel inference için Python ağ bağlantısı gerekmez; fail-closed ek savunma.
    class OfflineSocket(socket.socket):
        def connect(self, *args, **kwargs):
            raise OSError('Yerel ses worker ağ bağlantısı açamaz.')
        def connect_ex(self, *args, **kwargs):
            raise OSError('Yerel ses worker ağ bağlantısı açamaz.')
        def sendto(self, *args, **kwargs):
            raise OSError('Yerel ses worker ağ bağlantısı açamaz.')
    socket.socket = OfflineSocket
    start_parent_watch()
    stt = tts = None
    def model_state(whisper=None,piper=None):
        print(json.dumps(dict(event='model_state',whisper=whisper or ('loaded' if stt is not None else 'not_loaded'),
                              piper=piper or ('loaded' if tts is not None else 'not_loaded'))),flush=True)
    for line in iter(lambda: sys.stdin.buffer.readline(4_100_001), b''):
        request = {}
        pcm = audio = output = None
        try:
            if len(line) > 4_100_000 or not line.endswith(b'\n'):
                return
            request = json.loads(line)
            operation = request['operation']
            if operation in ('stt','diagnostics'):
                if operation=='diagnostics' and stt_model!='small':raise VoiceError('VOICE_MODELS')
                from faster_whisper import WhisperModel
                pcm = base64.b64decode(request['pcm'], validate=True)
                load_started=time.perf_counter();loaded=stt is None
                if stt is None:
                    model_state(whisper='loading')
                    import ctranslate2
                    ctranslate2.set_random_seed(42)
                    stt = WhisperModel(str(verify('stt', stt_model)), device='cpu', compute_type='int8',
                                       cpu_threads=2, num_workers=1, local_files_only=True)
                    model_state()
                if operation=='diagnostics':
                    from nova.integrations.audio_diagnostics import diagnose_pcm
                    load_seconds=time.perf_counter()-load_started if loaded else 0.
                    result=diagnose_pcm(stt,pcm,request['sample_rate'],request['channels'],request['profile'])
                    result['timing']['model_load_seconds']=load_seconds
                else:
                    recognized=recognize_pcm(stt,pcm,beam_size,request.get('sample_rate',16000),request.get('channels',1),profile)
                    result = {'text':recognized.text,'metrics':recognized.metrics}
                pcm = None
            elif operation == 'tts':
                from piper import PiperVoice, SynthesisConfig
                text = request['text']
                if not isinstance(text, str) or not 1 <= len(text) <= 4096:
                    raise VoiceError('TTS_FAILED')
                if tts is None:
                    model_state(piper='loading')
                    tts = PiperVoice.load(str(verify('tts') / 'tr_TR-dfki-medium.onnx'), use_cuda=False)
                    model_state()
                output = bytearray()
                # Sınırlı metin + sınırlı PCM. Tam yanıt UI'da korunur.
                config=SynthesisConfig(noise_scale=0.0,noise_w_scale=0.0) if request.get('benchmark_deterministic') is True else None
                for chunk in tts.synthesize(text[:300],syn_config=config):
                    if chunk.sample_rate != 22050 or chunk.sample_channels != 1:
                        raise VoiceError('TTS_FAILED')
                    if len(output) + len(chunk.audio_int16_bytes) > MAX_OUTPUT_BYTES:
                        raise VoiceError('AUDIO_LIMIT')
                    output.extend(chunk.audio_int16_bytes)
                result = {'pcm': base64.b64encode(output).decode('ascii'), 'rate': 22050}
                output.clear()
            else:
                return
        except VoiceError as error:
            result = {'error': error.code}
        except ImportError:
            result = {'error': 'VOICE_DEPENDENCY'}
        except Exception:
            result = {'error': 'STT_FAILED' if request.get('operation') in ('stt','diagnostics') else 'TTS_FAILED'}
        if 'error' in result:model_state()
        sys.stdout.write(json.dumps(result) + '\n')
        sys.stdout.flush()
        if isinstance(output, bytearray):
            output[:] = b'\0' * len(output)
            output.clear()
        pcm = audio = output = None
        del request, line, result
