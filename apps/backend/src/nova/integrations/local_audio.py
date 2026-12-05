"""PortAudio: yalnızca açık PTT sırasında kayıt; RAM tamponu, dosya yok."""
import sys
import threading
import time
from array import array
from nova.domain.voice import VoiceError, SAMPLE_RATE, MAX_INPUT_BYTES, MAX_SECONDS, AudioClip, validate_pcm


def microphone_permission():
    if sys.platform != 'win32':
        return
    import winreg
    base = r'Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone'
    for suffix in ('', r'\NonPackaged'):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base + suffix) as key:
                if winreg.QueryValueEx(key, 'Value')[0] == 'Deny':
                    raise VoiceError('MIC_PERMISSION')
        except OSError:
            pass  # PortAudio açılışı nihai cihaz/izin kontrolüdür.


class LocalAudio:
    def __init__(self, isolate_output=True):
        self.stream = None
        self.buffer = bytearray()
        self.lock = threading.RLock()
        self.failure = None
        self.output_id = None
        self.output_identity = None
        self.playback_grace = 5
        self.isolate_output = isolate_output
        self.input_id = None
        self.input_identity = None
        self.capture_rate = SAMPLE_RATE
        self.capture_channels = 1
        self.capture_metrics = {}
        self.capture_info = {}
        self.tail_seconds = .18
        self.capture_cancel = threading.Event()

    def start(self):
        microphone_permission()
        try:
            import sounddevice as sd
        except ImportError:
            raise VoiceError('VOICE_DEPENDENCY') from None
        with self.lock:
            if self.stream is not None:
                raise VoiceError('VOICE_BUSY')
            self.buffer.clear()
            self.failure = None
            self.capture_cancel.clear()

        state=self.inputs()
        if state['error_code']:raise VoiceError(state['error_code'])
        device=next(d for d in state['devices'] if d['id']==state['effective_id'])
        try:
            native=sd.query_devices(device['id'])
            local_api=sd.query_hostapis()[native['hostapi']]['name']
            if str(native['name'])[:128]!=device['name'] or str(local_api)[:64]!=device['host_api']:
                raise VoiceError('MIC_DEVICE_CHANGED')
            rate=int(native['default_samplerate'])
            if rate not in (16000,22050,24000,32000,44100,48000):rate=48000
            channels=1
            try:sd.check_input_settings(device=device['id'],samplerate=rate,channels=1,dtype='int16')
            except Exception:
                channels=2
                sd.check_input_settings(device=device['id'],samplerate=rate,channels=2,dtype='int16')
            self.capture_rate,self.capture_channels=rate,channels
        except VoiceError:raise
        except Exception:raise VoiceError('AUDIO_FORMAT') from None
        ready=threading.Event()
        started=time.monotonic()
        limit=rate*channels*2*MAX_SECONDS

        def capture(data, frames, timing, status):
            with self.lock:
                if status:
                    self.failure = 'AUDIO_OVERFLOW'
                if len(data)%(2*channels) and not status:self.failure='AUDIO_FORMAT'
                remaining = limit - len(self.buffer)
                if len(data)>remaining and not self.failure:self.failure='AUDIO_LIMIT'
                self.buffer.extend(bytes(data)[:remaining])
                ready.set()

        try:
            self.stream = sd.RawInputStream(device=device['id'],samplerate=rate, channels=channels,
                                           dtype='int16', blocksize=rate//50, callback=capture)
            self.stream.start()
            if not ready.wait(1):raise VoiceError('MIC_UNAVAILABLE')
            if abs(float(self.stream.samplerate)-rate)>.01 or self.stream.channels!=channels:
                raise VoiceError('AUDIO_FORMAT')
            self.capture_metrics=dict(input_device_id=device['id'],capture_rate=rate,capture_channels=channels,
                                      ready_seconds=time.monotonic()-started)
            self.capture_info=dict(device=dict(device),device_default_rate=float(native['default_samplerate']),
                requested_rate=rate,stream_rate=float(self.stream.samplerate),stream_channels=self.stream.channels,
                native_max_channels=int(native['max_input_channels']),sample_format='int16',
                post_release_tail_seconds=self.tail_seconds,ready_seconds=self.capture_metrics['ready_seconds'])
        except VoiceError:
            self.discard()
            raise
        except Exception:
            self.discard()
            raise VoiceError('MIC_UNAVAILABLE') from None

    def _stop(self, graceful=False):
        stream, self.stream = self.stream, None
        if stream is not None:
            try:
                if graceful:stream.stop()
                else:stream.abort()
            finally:
                stream.close()

    def finish(self):
        try:
            # Yalnızca kullanıcı bırakmasından sonra kısa tail; sürekli dinleme yok.
            released=time.monotonic()
            self.capture_cancel.wait(self.tail_seconds)
            self.capture_info['release_tail_elapsed_seconds']=time.monotonic()-released
            stop_started=time.monotonic()
            self._stop(graceful=True)
            self.capture_info['stop_seconds']=time.monotonic()-stop_started
            self.capture_metrics.update(capture_tail_seconds=self.capture_info['release_tail_elapsed_seconds'],
                                        capture_stop_seconds=self.capture_info['stop_seconds'])
            with self.lock:
                if self.failure:
                    raise VoiceError(self.failure)
                result, self.buffer = self.buffer, bytearray()
                self.capture_metrics['capture_bytes']=len(result)
                return AudioClip(result,self.capture_rate,self.capture_channels)
        except VoiceError:raise
        except Exception:raise VoiceError('MIC_UNAVAILABLE') from None
        finally:
            self.buffer[:]=b'\0'*len(self.buffer)
            self.buffer.clear()

    def discard(self):
        self.capture_cancel.set()
        try:
            self._stop()
        except Exception:
            pass  # İptalde state/tampon temizliği native close hatasında da sürer.
        finally:
            with self.lock:
                self.buffer[:] = b'\x00' * len(self.buffer)
                self.buffer.clear()

    def inputs(self):
        if self.isolate_output:
            from nova.integrations.local_playback import LocalPlayback
            return LocalPlayback().inputs(self.input_id,self.input_identity)
        try:
            import sounddevice as sd
            apis=sd.query_hostapis()
            devices=[dict(id=i,name=str(d['name'])[:128],host_api=str(apis[d['hostapi']]['name'])[:64])
                     for i,d in enumerate(sd.query_devices()) if d['max_input_channels']>0][:32]
            effective=int(sd.default.device[0]) if self.input_id is None else self.input_id
            selected=next((d for d in devices if d['id']==effective),None)
            error=None
            if selected is None or (self.input_identity is not None and selected!=self.input_identity):
                effective=None;error='MIC_UNAVAILABLE' if self.input_id is None else 'MIC_DEVICE_CHANGED'
            return dict(selected_id=self.input_id,effective_id=effective,devices=devices,error_code=error)
        except Exception:raise VoiceError('MIC_UNAVAILABLE') from None

    def select_input(self, device_id):
        if device_id is not None and (type(device_id) is not int or not 0<=device_id<=1024):raise VoiceError('MIC_UNAVAILABLE')
        identity=next((d for d in self.inputs()['devices'] if d['id']==device_id),None)
        if device_id is not None and identity is None:raise VoiceError('MIC_DEVICE_CHANGED')
        self.input_id,self.input_identity=device_id,identity
        return self.inputs()

    def outputs(self):
        if self.isolate_output:
            from nova.integrations.local_playback import LocalPlayback
            return LocalPlayback().outputs(self.output_id, self.output_identity)
        try:
            import sounddevice as sd
            apis = sd.query_hostapis()
            devices = [dict(id=i, name=str(d['name'])[:128], host_api=str(apis[d['hostapi']]['name'])[:64])
                       for i, d in enumerate(sd.query_devices()) if d['max_output_channels'] > 0][:32]
            effective = int(sd.default.device[1]) if self.output_id is None else self.output_id
            selected = next((d for d in devices if d['id'] == effective), None)
            error = None
            if selected is None or (self.output_identity is not None and selected != self.output_identity):
                effective = None
                error = 'OUTPUT_UNAVAILABLE' if self.output_id is None else 'OUTPUT_DEVICE_CHANGED'
            return dict(selected_id=self.output_id, effective_id=effective, devices=devices, error_code=error)
        except VoiceError:
            raise
        except ImportError:
            raise VoiceError('VOICE_DEPENDENCY') from None
        except Exception:
            raise VoiceError('OUTPUT_UNAVAILABLE') from None

    def select_output(self, device_id):
        if device_id is not None and (type(device_id) is not int or not 0 <= device_id <= 1024):
            raise VoiceError('OUTPUT_UNAVAILABLE')
        devices = self.outputs()['devices']
        identity = next((d for d in devices if d['id'] == device_id), None)
        if device_id is not None and identity is None:
            raise VoiceError('OUTPUT_DEVICE_CHANGED')
        self.output_id, self.output_identity = device_id, identity
        return self.outputs()

    def play(self, pcm, rate, volume, cancel, on_started=None):
        validate_pcm(pcm, rate)
        if type(volume) not in (int, float) or not 0 <= volume <= 1:
            raise VoiceError('TTS_INVALID_AUDIO')
        if self.isolate_output:
            from nova.integrations.local_playback import LocalPlayback
            playback = LocalPlayback()
            playback.journal = getattr(self, 'journal', None)
            return playback.play(pcm, rate, volume, cancel, on_started,
                                        self.output_id, self.output_identity)
        try:
            import sounddevice as sd
            samples = array('h', pcm)
            if sys.byteorder != 'little':
                samples.byteswap()
            if not any(samples):
                raise VoiceError('TTS_INVALID_AUDIO')
            scaled = array('h', (max(-32768, min(32767, int(value * volume))) for value in samples))
            if sys.byteorder != 'little':
                scaled.byteswap()
            audio = scaled.tobytes()
            output = self.outputs()
            if output['error_code']:
                raise VoiceError(output['error_code'])
            device = next(d for d in output['devices'] if d['id'] == output['effective_id'])
            if self.output_identity is not None and device != self.output_identity:
                raise VoiceError('OUTPUT_DEVICE_CHANGED')
            sd.check_output_settings(device=device['id'], channels=1, dtype='int16', samplerate=rate)
            started, finished = threading.Event(), threading.Event()
            position = 0
            callback_error = []

            def callback(outdata, frames, timing, status):
                nonlocal position
                outdata[:] = b'\0' * len(outdata)
                if cancel.is_set():
                    raise sd.CallbackAbort()
                if status:
                    callback_error.append(True)
                    raise sd.CallbackAbort()
                size = min(frames * 2, len(audio) - position)
                outdata[:size] = audio[position:position + size]
                position += size
                if size:
                    started.set()
                if position >= len(audio):
                    raise sd.CallbackStop()

            deadline = time.monotonic() + len(pcm) / (2 * rate) + self.playback_grace
            announced = False
            with sd.RawOutputStream(device=device['id'], samplerate=rate, channels=1, dtype='int16',
                                    blocksize=1024, callback=callback, finished_callback=finished.set) as stream:
                while True:
                    if cancel.is_set():
                        stream.abort()
                        return {'frames': position // 2, 'device_id': device['id'], 'completed': False}
                    if callback_error:
                        stream.abort()
                        raise VoiceError('OUTPUT_UNAVAILABLE')
                    if started.is_set() and not announced:
                        announced = True
                        if on_started:
                            on_started()
                    if finished.is_set():
                        if not announced or position != len(audio):
                            raise VoiceError('OUTPUT_UNAVAILABLE')
                        return {'frames': position // 2, 'device_id': device['id'], 'completed': True}
                    if time.monotonic() > deadline:
                        stream.abort()
                        raise VoiceError('PLAYBACK_TIMEOUT')
                    finished.wait(.02)
        except VoiceError:
            raise
        except Exception:
            raise VoiceError('OUTPUT_UNAVAILABLE') from None
