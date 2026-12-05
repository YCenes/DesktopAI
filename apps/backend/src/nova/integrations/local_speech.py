"""Tek sahipli worker: sınırlandırılmış pipe, gerçek timeout/iptalde terminate."""
import base64
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import math
from nova.domain.voice import VoiceError, MAX_INPUT_BYTES, MAX_CAPTURE_BYTES, AudioClip, RecognitionResult, validate_pcm
from nova.infrastructure.voice_assets import ROOT
from nova.integrations.stt_profiles import PROFILES
from nova.infrastructure.resource_journal import note
from nova.integrations.speech_recycling import SpeechRecycling


class LocalSpeech:
    def __init__(self, timeout=45, stt_model='tiny', beam_size=3, worker_kind='speech', profile='baseline', journal=None, allow_recycling=False):
        self.journal = journal
        if stt_model not in ('tiny', 'base', 'small') or beam_size not in (3, 5):
            raise VoiceError('VOICE_MODELS')
        self.stt_model, self.beam_size = stt_model, beam_size
        if worker_kind not in ('speech','playback','capture'):
            raise VoiceError('VOICE_FAILED')
        self.worker_kind = worker_kind
        if profile not in PROFILES:raise VoiceError('STT_FAILED')
        self.profile=profile
        self.timeout = timeout
        self.process = None
        self.lock = threading.Lock()
        self.results = None
        self.status_lock = threading.Lock()
        self.status_process = None
        self.models = dict(whisper='not_loaded',piper='not_loaded')
        self.reader = None
        self.last_close = None
        self.recycling = SpeechRecycling(self,allow_recycling)

    def recycle_ticket(self):
        return self.recycling.ticket()

    def recycle_idle(self, ticket):
        return self.recycling.recycle(ticket)

    def dependency(self):
        return self.recycling.dependency()

    def model_status(self):
        # Inference lock'u beklemez; loading sırasında da tanılama okunabilir.
        with self.status_lock:
            process=self.status_process or self.process
            if process is None:return dict(whisper='not_loaded',piper='not_loaded',speech_worker_alive=False)
            try:alive=process.poll() is None
            except Exception:return dict(whisper='unknown',piper='unknown',speech_worker_alive=None)
            return dict(**(self.models if alive else dict(whisper='not_loaded',piper='not_loaded')),speech_worker_alive=alive)

    def configuration_metrics(self):
        options=PROFILES[self.profile]
        return dict(cfg_model={'tiny':0,'base':1,'small':2}[self.stt_model],
                    cfg_vad=int(options['vad_filter']),cfg_pad_ms=options.get('vad_parameters',{}).get('speech_pad_ms',0))

    def _start(self):
        if self.process is not None and self.process.poll() is None:
            return
        note(self.journal, self.worker_kind, 'create_begin')
        root = ROOT.parent
        # API anahtarları ve kullanıcı env'i worker'a aktarılmaz.
        environment = {key: os.environ[key] for key in ('SystemRoot', 'WINDIR', 'TEMP', 'TMP') if key in os.environ}
        # ctypes.util.find_library Windows'ta PATH anahtarını bekler. Kullanıcının
        # tüm PATH'i veya credential env'i yerine yalnızca güvenilir sistem dizini.
        environment['PATH'] = str(Path(environment.get('SystemRoot', r'C:\Windows')) / 'System32') if sys.platform == 'win32' else '/usr/bin:/bin'
        environment.update(HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
                           OMP_NUM_THREADS='2', TOKENIZERS_PARALLELISM='false')
        executable = getattr(sys, '_base_executable', sys.executable)
        script = {'speech':'voice_worker.py','playback':'playback_worker.py','capture':'capture_worker.py'}[self.worker_kind]
        arguments = ['--stt-model', self.stt_model, '--beam-size', str(self.beam_size),'--profile',self.profile] if self.worker_kind == 'speech' else []
        self.process = subprocess.Popen([executable, '-I', '-S', '-u', str(root / 'scripts' / script), *arguments],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=environment, cwd=root,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        self.recycling.spawned()
        note(self.journal, self.worker_kind, 'created', pid=getattr(self.process,'pid',None))
        with self.status_lock:
            self.status_process=self.process
            self.models=dict(whisper='not_loaded',piper='not_loaded')
        self.results = queue.Queue(maxsize=1)
        stream, results = self.process.stdout, self.results

        def read():
            try:
                while line := stream.readline(4_100_001):
                    if len(line) > 4_100_000 or not line.endswith(b'\n'):
                        break
                    results.put(json.loads(line), timeout=1)
                    del line
            except Exception:
                pass
        self.reader=threading.Thread(target=read, daemon=True, name='nova-voice-pipe')
        self.reader.start()

    def _request(self, operation, payload, cancel, on_event=None):
        deadline = time.monotonic() + self.timeout
        timeout_code = {'stt':'STT_TIMEOUT','diagnostics':'STT_TIMEOUT','tts':'TTS_TIMEOUT','playback':'PLAYBACK_TIMEOUT',
                        'capture_start':'MIC_UNAVAILABLE','capture_finish':'MIC_UNAVAILABLE'}.get(operation,'OUTPUT_UNAVAILABLE')
        failure_code = {'stt':'STT_FAILED','diagnostics':'STT_FAILED','tts':'TTS_FAILED',
                        'capture_start':'MIC_UNAVAILABLE','capture_finish':'MIC_UNAVAILABLE'}.get(operation,'OUTPUT_UNAVAILABLE')
        while not self.lock.acquire(timeout=.05):
            if cancel.is_set():
                raise VoiceError('VOICE_CANCELLED')
            if time.monotonic() >= deadline:
                raise VoiceError(timeout_code)
        try:
            request_started = time.monotonic()
            operation_label = operation if operation in ('stt','tts','diagnostics','playback','capture_start','capture_finish') else 'idle'
            note(self.journal, self.worker_kind, 'request_start', operation=operation_label)
            try:
                self.recycling.admitted()
                if cancel.is_set():
                    raise VoiceError('VOICE_CANCELLED')
                self._start()
                stream = self.process.stdin
                failed = threading.Event()
                writer_done=threading.Event()
                with self.recycling.lock:self.recycling.writer_done=writer_done
                def send():
                    try:
                        stream.write((json.dumps(dict(operation=operation, **payload)) + '\n').encode())
                        stream.flush()
                    except Exception:
                        failed.set()
                    finally:writer_done.set()
                # Pipe dolu/worker takılı olsa da kontrol thread'i iptal/deadline'ı izler.
                threading.Thread(target=send, daemon=True, name='nova-voice-send').start()
                while True:
                    if cancel.is_set():
                        self.close()
                        raise VoiceError('VOICE_CANCELLED')
                    if time.monotonic() >= deadline:
                        self.close()
                        raise VoiceError(timeout_code)
                    if self.process.poll() is not None:
                        note(self.journal, self.worker_kind, 'unexpected_exit', pid=getattr(self.process,'pid',None),
                             operation=operation_label, exit_code=self.process.returncode)
                        raise VoiceError(failure_code)
                    if failed.is_set():
                        self.close()
                        raise VoiceError(failure_code)
                    try:
                        result = self.results.get(timeout=0.05)
                        if 'event' in result:
                            if result['event']=='model_state':
                                if (self.worker_kind!='speech' or set(result)!={'event','whisper','piper'}
                                        or any(result[k] not in ('not_loaded','loading','loaded') for k in ('whisper','piper'))):
                                    raise VoiceError(failure_code)
                                with self.status_lock:self.models={k:result[k] for k in ('whisper','piper')}
                                note(self.journal, self.worker_kind, 'model_state', pid=getattr(self.process,'pid',None),
                                     operation=operation_label, **self.models)
                                continue
                            if on_event is None:
                                raise VoiceError(failure_code)
                            on_event(result)
                            continue
                        if 'error' in result:
                            raise VoiceError(result['error'])
                        return result
                    except queue.Empty:
                        continue
            except VoiceError:
                raise
            except Exception:
                self.close()
                raise VoiceError(failure_code) from None
        finally:
            note(self.journal, self.worker_kind, 'request_end', operation=operation_label,
                 pid=getattr(self.process,'pid',None), duration_ms=(time.monotonic()-request_started)*1000)
            self.lock.release()

    def recognize(self, pcm, cancel):
        return self.recognize_detailed(pcm,cancel).text

    def recognize_detailed(self, pcm, cancel):
        clip=pcm if isinstance(pcm,AudioClip) else AudioClip(pcm)
        if (not isinstance(clip.data,(bytes,bytearray)) or type(clip.sample_rate) is not int or type(clip.channels) is not int or clip.sample_rate not in (16000,22050,24000,32000,44100,48000) or clip.channels not in (1,2)
            or not .2<=clip.duration()<=15 or len(clip.data)>MAX_CAPTURE_BYTES or len(clip.data)%(2*clip.channels)):
            raise VoiceError('AUDIO_EMPTY')
        result=self._request('stt', {'pcm':base64.b64encode(clip.data).decode('ascii'),
                                    'sample_rate':clip.sample_rate,'channels':clip.channels},cancel)
        if (not isinstance(result,dict) or set(result)!={'text','metrics'} or not isinstance(result['text'],str)
            or not 1<=len(result['text'])<=1024 or not result['text'].strip() or not isinstance(result['metrics'],dict) or len(result['metrics'])>24
            or any(not isinstance(k,str) or len(k)>32 or type(v) not in (int,float) or not math.isfinite(v) or v<0 for k,v in result['metrics'].items())):
            raise VoiceError('STT_FAILED')
        return RecognitionResult(result['text'],result['metrics'])

    def synthesize(self, text, cancel, deterministic=False):
        payload={'text':text}
        if deterministic:payload['benchmark_deterministic']=True
        result = self._request('tts', payload, cancel)
        try:
            if not isinstance(result, dict) or set(result) != {'pcm', 'rate'} or not isinstance(result['pcm'], str):
                raise VoiceError('TTS_INVALID_AUDIO')
            pcm = base64.b64decode(result['pcm'], validate=True)
            validate_pcm(pcm, result['rate'])
            return pcm, result['rate']
        except VoiceError:
            raise
        except (ValueError, TypeError, KeyError):
            raise VoiceError('TTS_INVALID_AUDIO') from None

    def close(self, graceful=False):
        if graceful and self.worker_kind != 'playback':
            raise ValueError('EOF kapanışı yalnız playback worker için kullanılabilir.')
        with self.recycling.lock:
            self.recycling.revision += 1
            process, self.process = self.process, None
        if process is not None:
            started = time.monotonic()
            note(self.journal, self.worker_kind, 'exit_begin', pid=getattr(process,'pid',None))
            forced = False
            eof_done, eof_ok = threading.Event(), threading.Event()
            if graceful:
                note(self.journal, 'playback', 'stage', pid=getattr(process,'pid',None), error_code='PLAYBACK_EOF_BEGIN')
                def eof():
                    try:
                        process.stdin.close()
                        eof_ok.set()
                    except (OSError, ValueError):pass
                    finally:eof_done.set()
                # Bir send thread'i BufferedIO kilidindeyse ana thread orada takılmasın.
                threading.Thread(target=eof,daemon=True,name='nova-playback-eof').start()
            elif process.poll() is None:
                forced = True  # Mevcut terminate davranışı; graceful/ACK başarı iddiası değil.
                process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                forced = True
                if graceful:
                    note(self.journal, 'playback', 'stage', pid=getattr(process,'pid',None), error_code='PLAYBACK_GRACE_TIMEOUT')
                process.kill()
                try:process.wait(timeout=2)
                except subprocess.TimeoutExpired:pass
            readers_stopped = None
            if graceful:
                eof_done.wait(1)
                if self.reader:self.reader.join(1)
                readers_stopped = self.reader is not None and not self.reader.is_alive()
                note(self.journal, 'playback', 'stage', pid=getattr(process,'pid',None),
                     error_code='PLAYBACK_READERS_STOPPED' if readers_stopped else 'PLAYBACK_READERS_ACTIVE',
                     exited=process.poll() is not None)
                note(self.journal, 'playback', 'stage', pid=getattr(process,'pid',None),
                     error_code='PLAYBACK_EOF_SENT' if eof_ok.is_set() else 'PLAYBACK_EOF_FAILED',
                     exited=process.poll() is not None)
            self.last_close = dict(exit_code=process.poll(),forced=forced,ack=None,
                successful=bool(graceful and process.poll()==0 and not forced and eof_ok.is_set() and readers_stopped),
                readers_stopped=readers_stopped)
            note(self.journal, self.worker_kind, 'exit', pid=getattr(process,'pid',None),
                 exit_code=process.poll(), forced=forced, duration_ms=(time.monotonic()-started)*1000,
                 exited=process.poll() is not None,
                 error_code='PLAYBACK_CLOSE_FAILED' if graceful and not self.last_close['successful'] else None)
            # Başka thread pipe.read/write içindeyken BufferedIO.close kilitte bekleyebilir.
            # UI/işlem thread'i bu kilidi beklemez; süreç sonlandırıldıktan sonra janitor temizler.
            def close_pipes():
                for stream in (process.stdin, process.stdout):
                    try:stream.close()
                    except Exception:pass
            threading.Thread(target=close_pipes,daemon=True,name='nova-pipe-cleanup').start()
        return self.last_close
