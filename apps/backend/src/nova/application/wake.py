"""Wake orkestrasyonu. Tool, task, provider veya approval port'u içermez."""
import threading
import time
from collections import deque
from copy import deepcopy
from uuid import UUID, uuid4

from nova.domain.voice import VoiceError
from nova.infrastructure.resource_journal import note


class WakeService:
    def __init__(self, voice, worker_factory, available_memory, phrase, clock=time.monotonic, memory_resources=None, journal=None):
        self.journal = journal
        self.voice, self.factory, self.available, self.clock = voice, worker_factory, available_memory, clock
        self.phrase = phrase
        self.lock = voice.control  # PTT başlangıcı ile native wake kapanışı aynı kritik bölgede.
        self.enabled = False
        self.state, self.error = 'DISABLED', None
        self.worker = None
        self.generation = self.event_id = None
        self.detected_at = self.indicator_until = self.started_at = 0
        self.cleanup = None
        self.closed = False
        self.armed = False
        self.stop = threading.Event()
        self.thread = None
        self.metrics = {}
        self.memory_resources = memory_resources
        self.memory_pressure = None
        self.memory_history = deque(maxlen=8)
        self.next_memory_sample = 0
        self.recovery_until = 0
        voice.before_audio = self.before_voice

    def view(self):
        with self.lock:
            if self.journal:
                v = self.voice.view()
                self.journal.observe(v['state'], self._owner(v),v.get('error_code'))
            return dict(enabled=self.enabled, state=self.state, error_code=self.error,
                        event_id=self.event_id, phrase=self.phrase, cleanup=self.cleanup,
                        metrics={**self.metrics,**({'cleanup_paused':1} if getattr(self.voice,'cleanup_active',False) else {})}, memory_pressure=deepcopy(self.memory_pressure),
                        calibration=self.journal.view() if self.journal else None)

    def _owner(self, view):
        if view['microphone_active']:
            return 'wake_command' if view['metrics'].get('wake_capture')==1 else 'ptt'
        if self.worker is not None:
            return 'wake' if self.state=='LISTENING_FOR_WAKE_WORD' else 'uncertain'
        return 'none'

    def _observe_memory(self, available, recovery=False):
        if self.clock()<self.next_memory_sample:return
        self.next_memory_sample=self.clock()+1
        observation=dict(utc_ms=time.time_ns()//1000000,available_mib=available,
                         wake_state=self.state,voice_state=self.voice.view()['state'])
        if recovery:
            if len(self.memory_pressure['recovery_samples'])<10:
                self.memory_pressure['recovery_samples'].append(observation)
        else:self.memory_history.append(observation)

    def _resources(self):
        if self.memory_resources is None:return None
        try:return self.memory_resources(self.voice.speech,self.worker)
        except Exception:return None  # Guard/kapanış tanılama hatası nedeniyle atlanmaz.

    def _memory_failure(self, available, threshold, trigger):
        view=self.voice.view()
        self.memory_pressure=dict(utc_ms=time.time_ns()//1000000,trigger=trigger,
            measurement='system_available_mib',available_mib=available,threshold_mib=threshold,
            samples_required=1,previous_wake_state=self.state,current_wake_state='ERROR',
            voice_state=view['state'],tts_requested=view['metrics'].get('tts_requested')==1,
            playback_started=view['metrics'].get('playback_started')==1,
            playback_finished=view['metrics'].get('playback_finished')==1,
            microphone_owner_before=self._owner(view),microphone_owner_after='uncertain',
            cooldown_remaining_ms=max(0,(getattr(self,'resume_after',0)-self.clock())*1000),
            automatic_retry=False,armed_before=self.armed,wake_worker_was_present=self.worker is not None,
            resources_before=self._resources(),resources_after=None,cleanup=None,
            recent_samples=list(self.memory_history),recovery_samples=[])
        self._fail('WAKE_MEMORY_PRESSURE')
        self.memory_pressure.update(current_wake_state=self.state,microphone_owner_after=self._owner(self.voice.view()),
                                    cleanup=deepcopy(self.cleanup),resources_after=self._resources())
        self.recovery_until=self.clock()+10
        self.next_memory_sample=self.clock()+1
        if self.thread is None:
            self.thread=threading.Thread(target=self._loop,daemon=True,name='nova-wake-coordinator')
            self.thread.start()
        return self.view()

    def configure(self, enabled, indicator=False):
        with self.lock:
            if not enabled:
                self.enabled = False
                self.event_id = None
                self._stop_worker('WAKE_STOP_USER')
                self._cancel_wake_capture()
                if not self.error: self.state = 'DISABLED'
                return self.view()
            if self.closed or not indicator: raise VoiceError('VOICE_BUSY')
            if getattr(self.voice,'resource_failure',False):return self._fail('WAKE_VOICE_RESOURCE_FAILURE')
            if self.enabled: return self.view()
            available=self.available()
            self._observe_memory(available)
            if available < 384: return self._memory_failure(available,384,'explicit_enable')
            self.error = None
            self.enabled = True
            self.armed = True  # Rust enable'dan önce muhafazakâr mic göstergesini açar.
            self.event_id = None
            self.indicator_until = self.clock() + 3
            self.state = 'IDLE'
            if self.thread is None:
                self.thread = threading.Thread(target=self._loop, daemon=True, name='nova-wake-coordinator')
                self.thread.start()
            return self.view()

    def heartbeat(self, indicator=False):
        with self.lock:
            if self.enabled and self.clock()>self.indicator_until:
                return self._fail('WAKE_INDICATOR_LOST')
            if self.enabled: self.indicator_until = self.clock() + 3
            self.armed = bool(indicator)
            return self.view()

    def _stop_worker(self, trigger='WAKE_STOP_UNSPECIFIED'):
        if self.worker is None: return True
        worker = self.worker
        v=self.voice.view()
        note(self.journal,'wake','stage',pid=getattr(getattr(worker,'process',None),'pid',None),
             operation='wake',phase=v['state'],owner=self._owner(v),error_code=trigger)
        try: self.cleanup = worker.close()
        except Exception:
            note(self.journal,'wake','stage',operation='wake',error_code='KWS_CLOSE_EXCEPTION')
            self.cleanup = dict(exit_code=None,forced=False,shutdown_ack=False,successful=False)
        if self.cleanup.get('exit_code') is not None: self.worker = None
        if not self.cleanup.get('successful'):
            self.enabled = False
            self.state, self.error = 'ERROR', 'WAKE_WORKER_CLEANUP'
            return False
        return True

    def _fail(self, code):
        self.enabled = False
        self.event_id = None
        self.state, self.error = 'ERROR', code
        self._stop_worker(code)
        self._cancel_wake_capture()
        return self.view()

    def _cancel_wake_capture(self):
        v=self.voice.view()
        if v['state']=='listening' and v['metrics'].get('wake_capture')==1:
            self.voice.cancel(v['session_id'])

    def before_voice(self):
        # VoiceService.control tutulurken çağrılır; mic/TTS açılmadan worker çıkışı doğrulanır.
        if not self._stop_worker('WAKE_STOP_VOICE'): raise VoiceError('VOICE_BUSY')
        self.armed = False
        self.event_id = None
        if self.enabled: self.state = 'PAUSED'

    def tick(self):
        with self.lock:
            if self.closed:return
            if not self.enabled:
                if self.memory_pressure and self.clock()<=self.recovery_until and self.clock()>=self.next_memory_sample:
                    self._observe_memory(self.available(),recovery=True)
                return
            if self.clock() > self.indicator_until: return self._fail('WAKE_INDICATOR_LOST')
            available=self.available()
            self._observe_memory(available)
            if available < 192: return self._memory_failure(available,192,'enabled_tick')
            if getattr(self.voice,'resource_failure',False):return self._fail('WAKE_VOICE_RESOURCE_FAILURE')
            if getattr(self.voice,'cleanup_active',False):
                self.armed=False
                if not self._stop_worker('WAKE_STOP_SPEECH_CLEANUP'):return
                self.state='PAUSED';return
            v = self.voice.view()
            phase = {'listening':'CAPTURING_COMMAND', 'transcribing':'TRANSCRIBING',
                     'reviewing':'REVIEWING_TRANSCRIPT', 'processing':'PROCESSING', 'speaking':'SPEAKING'}.get(v['state'])
            if phase or v['metrics'].get('worker_active') == 1:
                self.armed = False
                if not self._stop_worker('WAKE_STOP_VOICE_ACTIVE'): return
                self.state = phase or 'PAUSED'
                self.resume_after = self.clock() + .8  # Piper tail; yalnız uygulama sesi.
                return
            if self.event_id:
                if self.clock() - self.detected_at > 8: return self._fail('WAKE_HANDOFF_TIMEOUT')
                return
            if self.clock() < getattr(self, 'resume_after', 0):
                self.state = 'PAUSED';return
            if self.worker is None:
                if not self.armed:
                    self.state='IDLE';return  # Host yeşil göstergeyi yazıp izin vermeden stream açılmaz.
                self.generation = str(uuid4())
                try: self.worker = self.factory(self.generation, getattr(self.voice.audio, 'input_id', None),
                                                identity=getattr(self.voice.audio, 'input_identity', None))
                except Exception: return self._fail('WAKE_ASSETS_UNAVAILABLE')
                self.started_at = self.clock()
                self.state = 'IDLE'
            try:
                self.worker.ping()
                events = self.worker.poll()
                for event in events:
                    if event.get('generation') != self.generation: return self._fail('WAKE_EVENT_INVALID')
                    kind = event.get('event')
                    if kind == 'listening': self.state = 'LISTENING_FOR_WAKE_WORD'
                    elif kind == 'detected':
                        value = event.get('event_id', '')
                        if str(UUID(value)) != value: return self._fail('WAKE_EVENT_INVALID')
                        if not self._stop_worker('WAKE_STOP_DETECTED'): return
                        self.event_id = value
                        self.metrics.clear()  # Önceki yakalamanın süresi yeni detection'a ait değildir.
                        self.detected_at = self.clock()
                        self.state = 'WAKE_DETECTED'
                        return
                    elif kind == 'error': return self._fail('WAKE_DEVICE_OR_ENGINE')
                    elif kind != 'ready': return self._fail('WAKE_EVENT_INVALID')
                if self.worker and self.worker.exited(): return self._fail('WAKE_WORKER_EXIT')
                if self.state == 'IDLE' and self.clock() - self.started_at > 30:
                    return self._fail('WAKE_START_TIMEOUT')
            except Exception: return self._fail('WAKE_DEVICE_OR_ENGINE')

    def capture(self, event_id, session_id):
        with self.lock:
            if (not self.enabled or self.state != 'WAKE_DETECTED' or event_id != self.event_id
                    or self.clock() > self.indicator_until or self.clock()-self.detected_at > 8):
                raise VoiceError('VOICE_SESSION_STALE')
            v = self.voice.view()
            if v['state'] not in ('idle','cancelled','error') or v['metrics'].get('worker_active') == 1:
                raise VoiceError('VOICE_BUSY')
            self.metrics['detection_to_capture_request_ms'] = (self.clock()-self.detected_at)*1000
            # start() da aynı RLock'u alır; PTT ile atomik. before_voice event'i tüketir.
            result = self.voice.start(session_id)
            if result['microphone_active']:
                self.voice.timer.cancel()
                self.voice.metrics['wake_capture'] = 1
                self.voice.timer = threading.Timer(6, lambda: self.voice.stop(session_id))
                self.voice.timer.daemon = True
                self.voice.timer.start()
                self.state = 'CAPTURING_COMMAND'
            return self.voice.view()

    def _loop(self):
        while not self.stop.wait(.1):
            try:self.tick()
            except Exception:
                with self.lock:self._fail('WAKE_COORDINATOR_ERROR')

    def close(self):
        with self.lock:
            self.closed = True
            self.enabled = False
            self.event_id = None
            self._stop_worker('WAKE_STOP_APP')
            self._cancel_wake_capture()
            if not self.error:self.state='DISABLED'
            self.stop.set()
        if self.thread: self.thread.join(2)
