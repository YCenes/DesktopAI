"""Ses orkestrasyonu; execution/approval erişimi yok, mevcut ChatService kullanılır."""
import threading
import time
from contextlib import nullcontext
from uuid import UUID, uuid4
from nova.domain.voice import VoiceError, VoiceState, MAX_SECONDS, MAX_INPUT_BYTES, TEST_SENTENCE, AudioClip, validate_pcm
from nova.domain.text import TextError, normalize_text


class VoiceService:
    def __init__(self, audio, speech, chat, clock=time.monotonic, review_required=True):
        self.audio, self.speech, self.chat, self.clock = audio, speech, chat, clock
        self.lock = threading.RLock()
        self.control = threading.RLock()
        self.before_audio = lambda: None
        self.cancelled = threading.Event()
        self.thread = None
        self.timer = None
        self.closed = False
        self.session_id = None
        self.state = VoiceState.IDLE
        self.transcript = self.reply = ''
        self.routing = None
        self.error_code = None
        self.volume = 0.7
        self.metrics = {}
        self.used_ids = set()
        self.review_required = review_required
        self.configuration=getattr(speech,'configuration_metrics',lambda:{})()
        self.memory_mode='normal'
        self.cleanup_active=False
        self.resource_failure=False
        self.last_cleanup=None

    def memory_view(self):
        with self.lock:
            return dict(mode=self.memory_mode,busy=self.state in (VoiceState.LISTENING,VoiceState.TRANSCRIBING,VoiceState.PROCESSING,VoiceState.SPEAKING)
                        or bool(self.thread and self.thread.is_alive()),cleanup_active=self.cleanup_active,
                        error_code=self.error_code if self.resource_failure else None,last_cleanup=self.last_cleanup)

    def set_memory_mode(self,mode):
        if mode not in ('normal','experimental_low_memory'):raise VoiceError('VOICE_FAILED')
        with self.control,self.lock:
            if self.closed:raise VoiceError('VOICE_CLOSED')
            if self.resource_failure:raise VoiceError('VOICE_RECYCLE_FAILED')
            if self.memory_view()['busy'] or self.cleanup_active:raise VoiceError('VOICE_BUSY')
            recycler=getattr(self.speech,'recycling',None)
            if recycler is None:raise VoiceError('VOICE_FAILED')
            recycler.set_enabled(mode=='experimental_low_memory')
            self.memory_mode=mode
            return self.memory_view()

    def _finish_operation(self,cancel):
        try:
            with self.lock:
                clean=(self.memory_mode=='experimental_low_memory' and not self.closed and not self.resource_failure
                       and self.cancelled is cancel)
                if clean:self.cleanup_active=True;self.metrics['cleanup_active']=1
            if not clean:return
            recycler=self.speech.recycling
            # Son send/flush thread'i modeli kullanmıyor olsa da EOF ile yarışamaz.
            if not recycler.writer_done.wait(1):outcome=dict(status='busy')
            else:outcome=self.speech.recycle_idle(self.speech.recycle_ticket())
            with self.lock:
                self.last_cleanup=dict(status=outcome['status'],exit_code=outcome.get('exit_code'),
                    forced=outcome.get('forced'),ack=outcome.get('ack'),duration_ms=outcome.get('duration_ms'))
                if outcome['status'] not in ('recycled','no_worker'):
                    self.resource_failure=True;self.error_code='VOICE_RECYCLE_FAILED'
                    # Review/response korunur; yalnız çalışmayan yanıtın state'i ERROR olur.
                    if self.state!=VoiceState.REVIEWING:self.state=VoiceState.ERROR
        except Exception:
            with self.lock:
                self.last_cleanup=dict(status='failed',exit_code=None,forced=None,ack=None,duration_ms=None)
                self.resource_failure=True;self.error_code='VOICE_RECYCLE_FAILED'
                if self.state!=VoiceState.REVIEWING:self.state=VoiceState.ERROR
        finally:
            with self.lock:
                self.cleanup_active=False;self.metrics.pop('cleanup_active',None);self.metrics['worker_active']=0

    def view(self):
        with self.lock:
            return dict(session_id=self.session_id, state=self.state.value,
                        microphone_active=self.state == VoiceState.LISTENING,
                        transcript=self.transcript, reply=self.reply, error_code=self.error_code,
                        message=VoiceError(self.error_code).message if self.error_code else None,
                        volume=self.volume, max_seconds=MAX_SECONDS, metrics={**self.metrics,**self.configuration},routing=self.routing)

    def _prepare(self, session_id):
        try:
            if str(UUID(session_id)) != session_id:
                raise ValueError()
        except (ValueError, TypeError):
            raise VoiceError('VOICE_FAILED') from None
        if self.closed:
            raise VoiceError('VOICE_CLOSED')
        if self.resource_failure:raise VoiceError('VOICE_RECYCLE_FAILED')
        if self.state == VoiceState.LISTENING:
            raise VoiceError('VOICE_BUSY')
        if self.thread and self.thread.is_alive():
            raise VoiceError('VOICE_WORKER_BUSY')
        if session_id in self.used_ids or len(self.used_ids) >= 10000:
            raise VoiceError('VOICE_SESSION_USED')
        self.before_audio()
        self.used_ids.add(session_id)
        self.session_id = session_id
        self.transcript = self.reply = ''
        self.error_code = None
        self.routing = None
        self.metrics = {}
        self.cancelled = threading.Event()
        self.started = self.clock()

    def start(self, session_id):
        with self.control, self.lock:
            self._prepare(session_id)
            try:
                self.audio.start()
                self.state = VoiceState.LISTENING
                self.started = self.clock()
                self.timer = threading.Timer(MAX_SECONDS, lambda: self.expire(session_id))
                self.timer.daemon = True
                self.timer.start()
            except VoiceError as error:
                self.state, self.error_code = VoiceState.ERROR, error.code
            return self.view()

    def output_state(self):
        with self.control:
            return self.audio.outputs()

    def input_state(self):
        with self.control:return self.audio.inputs()

    def select_input(self,device_id):
        with self.control,self.lock:
            if self.state==VoiceState.LISTENING or (self.thread and self.thread.is_alive()):raise VoiceError('VOICE_BUSY')
            self.before_audio()
            return self.audio.select_input(device_id)

    def confirm(self,session_id,text):
        normalized=normalize_text(text)
        with self.control,self.lock:
            self._same(session_id)
            if self.resource_failure:raise VoiceError('VOICE_RECYCLE_FAILED')
            if self.state!=VoiceState.REVIEWING:raise VoiceError('VOICE_SESSION_STALE')
            if self.thread and self.thread.is_alive():raise VoiceError('VOICE_WORKER_BUSY')
            self.state=VoiceState.PROCESSING;self.metrics['worker_active']=1
            self.thread=threading.Thread(target=self._run_confirmed,args=(normalized,self.cancelled),daemon=True,name='nova-confirmed-voice')
            self.thread.start()
            return self.view()

    def _run_confirmed(self,text,cancel):
        try:self._process_text(text,cancel,self.clock())
        except Exception as error:self._error(error,cancel)
        finally:
            self._finish_operation(cancel)

    def select_output(self, device_id):
        with self.control, self.lock:
            if self.state == VoiceState.LISTENING or (self.thread and self.thread.is_alive()):
                raise VoiceError('VOICE_BUSY')
            return self.audio.select_output(device_id)

    def test_speech(self, session_id):
        with self.control, self.lock:
            self._prepare(session_id)
            self.reply = TEST_SENTENCE
            self.state = VoiceState.PROCESSING
            self.metrics['worker_active'] = 1
            self.thread = threading.Thread(target=self._run_test, args=(self.cancelled,), daemon=True,
                                           name='nova-voice-test')
            self.thread.start()
            return self.view()

    def _run_test(self, cancel):
        try:
            self._speak(TEST_SENTENCE, cancel)
        except Exception as error:
            self._error(error, cancel)
        finally:
            self._finish_operation(cancel)

    def expire(self, session_id):
        with self.control, self.lock:
            if self.session_id == session_id and self.state == VoiceState.LISTENING:
                self.cancelled.set()
                self.audio.discard()
                self.state, self.error_code = VoiceState.ERROR, 'AUDIO_LIMIT'
            return self.view()

    def _same(self, session_id):
        if session_id != self.session_id:
            raise VoiceError('VOICE_SESSION_STALE')

    def stop(self, session_id):
        with self.control, self.lock:
            self._same(session_id)
            if self.state != VoiceState.LISTENING:
                return self.view()  # Release/retry aynı kaydı yeniden işlemez.
            if self.timer:
                self.timer.cancel()
            pcm=None
            try:
                pcm = self.audio.finish()
                clip=pcm if isinstance(pcm,AudioClip) else AudioClip(pcm)
                if not .2<=clip.duration()<=MAX_SECONDS:
                    raise VoiceError('AUDIO_EMPTY')
                self.metrics.update(getattr(self.audio,'capture_metrics',{}))
                self.state = VoiceState.TRANSCRIBING
                self.metrics['worker_active'] = 1
                self.thread = threading.Thread(target=self._run, args=(pcm, self.cancelled), daemon=True,
                                               name='nova-voice')
                self.thread.start()
            except VoiceError as error:
                self.state, self.error_code = VoiceState.ERROR, error.code
                raw=pcm.data if isinstance(pcm,AudioClip) else pcm
                if isinstance(raw,bytearray):raw[:]=b'\0'*len(raw);raw.clear()
                self.audio.discard()
            return self.view()

    def _check(self, cancel):
        if cancel.is_set() or self.closed:
            raise VoiceError('VOICE_CANCELLED')

    def _run(self, pcm, cancel):
        raw=pcm.data if isinstance(pcm,AudioClip) else pcm
        try:
            beginning = self.clock()
            detailed=getattr(self.speech,'recognize_detailed',None)
            result=detailed(pcm,cancel) if detailed else None
            text=result.text if result else self.speech.recognize(pcm,cancel)
            raw[:] = b'\x00' * len(raw); raw.clear()
            with self.lock:
                self._check(cancel)
                self.transcript = text
                self.metrics['stt_seconds'] = self.clock() - beginning
                if result:self.metrics.update(result.metrics)
                self.state=VoiceState.REVIEWING if self.review_required else VoiceState.PROCESSING
            if not self.review_required:self._process_text(text,cancel,beginning)
        except Exception as error:
            self._error(error, cancel)
        finally:
            raw[:] = b'\x00' * len(raw); raw.clear()
            self._finish_operation(cancel)

    def _process_text(self,text,cancel,beginning):
        started=self.clock()
        with self.lock:
            self._check(cancel)
            chat=self.chat()
            result=chat.start(str(uuid4()),text)
        deadline=self.clock()+20
        while result['status']=='running':
            self._check(cancel)
            if self.clock()>deadline:raise VoiceError('VOICE_FAILED')
            cancel.wait(.05);result=chat.view(result['request_id'])
        with self.lock:
            self._check(cancel)
            self.reply=result['reply'];self.routing=result.get('routing');self.metrics['processing_seconds']=self.clock()-started
        self._speak(self.reply,cancel,beginning)

    def _error(self, error, cancel):
        with self.lock:
            if not cancel.is_set() and not self.closed:
                self.error_code = error.code if (isinstance(error, VoiceError) or
                    (isinstance(error, TextError) and error.code in {'ARITHMETIC_INVALID','ARITHMETIC_DIVISION_BY_ZERO','ARITHMETIC_LIMIT'})) else 'VOICE_FAILED'
                self.state = VoiceState.ERROR
                if self.memory_mode=='experimental_low_memory' and self.error_code in (
                        'STT_FAILED','TTS_FAILED','STT_TIMEOUT','TTS_TIMEOUT','TTS_INVALID_AUDIO','VOICE_DEPENDENCY','VOICE_FAILED','VOICE_RECYCLE_FAILED'):
                    self.resource_failure=True

    def _speak(self, text, cancel, beginning=None):
        with getattr(self.speech,'dependency',nullcontext)():
            self._speak_with_dependency(text,cancel,beginning)

    def _speak_with_dependency(self, text, cancel, beginning=None):
        beginning_tts = self.clock()
        with self.lock:
            self._check(cancel)
            self.state = VoiceState.PROCESSING
            self.metrics['tts_requested'] = 1
        output, rate = self.speech.synthesize(text, cancel)
        validate_pcm(output, rate)
        with self.lock:
            self._check(cancel)
            self.metrics.update(tts_seconds=self.clock() - beginning_tts, pcm_bytes=len(output),
                                pcm_rate=rate, pcm_channels=1, pcm_sample_bits=16)
            self.metrics['response_seconds'] = self.clock() - (beginning if beginning is not None else beginning_tts)
            volume = self.volume
        def playback_started():
            with self.lock:
                self._check(cancel)
                self.state = VoiceState.SPEAKING
                self.metrics['playback_started'] = 1
        started = self.clock()
        result = self.audio.play(output, rate, volume, cancel, on_started=playback_started)
        with self.lock:
            self._check(cancel)
            if not self.metrics.get('playback_started') or not result or not result.get('completed'):
                raise VoiceError('OUTPUT_UNAVAILABLE')
            self.metrics.update(playback_finished=1, playback_seconds=self.clock() - started,
                                playback_frames=result['frames'], output_device_id=result['device_id'])
            self.state = VoiceState.IDLE
            self.metrics['total_seconds'] = self.clock() - self.started

    def cancel(self, session_id, interrupt_only=False):
        with self.control, self.lock:
            self._same(session_id)
            if interrupt_only and not (self.state == VoiceState.SPEAKING or
                                      (self.state == VoiceState.PROCESSING and self.metrics.get('tts_requested'))):
                return self.view()
            self.cancelled.set()
            if self.timer:
                self.timer.cancel()
            if self.state == VoiceState.LISTENING:
                self.audio.discard()
            self.state = VoiceState.IDLE if interrupt_only else VoiceState.CANCELLED
            if not interrupt_only:self.routing=None
            if not self.resource_failure:self.error_code = None
            # ChatService.cancel / TaskService.cancel çağrılmaz; maliyet uzlaştırması sürer.
            return self.view()

    def set_volume(self, value):
        if type(value) not in (int, float) or not 0 <= value <= 1:
            raise VoiceError('VOICE_FAILED')
        with self.lock:
            self.volume = value
            return self.view()

    def close(self):
        with self.control, self.lock:
            self.closed = True
            self.cancelled.set()
            if self.timer:
                self.timer.cancel()
            self.audio.discard()
        if self.thread:
            self.thread.join(timeout=2)
        self.speech.close()
        with self.lock:
            self.transcript = self.reply = ''
            self.routing = None
