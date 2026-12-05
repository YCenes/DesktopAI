"""Bounded RAM-only worker/stage tanılaması; payload veya ortam kabul etmez."""
from collections import deque
from copy import deepcopy
import threading
import time
import re
from nova.infrastructure.windows_memory import snapshot, process_counters
from nova.domain.kws_audio import valid_sample

WORKERS = ('speech', 'wake', 'playback', 'capture', 'voice')
EVENTS = ('create_begin', 'created', 'request_start', 'request_end', 'model_state',
          'ready', 'listening', 'detected', 'exit_begin', 'exit', 'unexpected_exit', 'stage')
OPERATIONS = ('idle', 'stt', 'tts', 'diagnostics', 'playback', 'capture_start', 'capture_finish', 'wake')
MODELS = ('not_loaded', 'loading', 'loaded', 'unknown')
PHASES = ('idle', 'listening', 'transcribing', 'reviewing', 'processing', 'speaking', 'error', 'cancelled', 'unknown')
OWNERS = ('none', 'wake', 'wake_command', 'ptt', 'uncertain')


class ResourceJournal:
    def __init__(self, system=snapshot, process=process_counters):
        self.lock = threading.Lock()
        self.events = deque(maxlen=48)
        self.sequence = self.active = 0
        self.stage = None
        self.system, self.process = system, process
        self.failures = 0

    def record(self, worker, event, *, pid=None, operation='idle', whisper='unknown', piper='unknown',
               phase='unknown', owner='uncertain', exit_code=None, ack=None, forced=None, duration_ms=None, exited=False,error_code=None,audio=None):
        # Kasıtlı olarak **payload, text, env veya serbest error mesajı yok.
        if (worker not in WORKERS or event not in EVENTS or operation not in OPERATIONS
                or whisper not in MODELS or piper not in MODELS or phase not in PHASES or owner not in OWNERS or type(exited) is not bool):
            raise ValueError('Tanılama alanı izinli değil.')
        if error_code is not None and (not isinstance(error_code,str) or not re.fullmatch(r'[A-Z_]{1,64}',error_code)):
            raise ValueError('Yalnız sabit hata kodu kabul edilir.')
        if audio is not None and (worker!='wake' or event!='stage' or not valid_sample(audio)):
            raise ValueError('Geçersiz sayısal KWS örneği.')
        try:
            memory = self.system()
            process = self.process(pid) if pid and not exited else dict(rss_mib=None, private_commit_mib=None, valid=False)
            with self.lock:
                self.sequence += 1
                if event == 'request_start': self.active += 1
                row = dict(sequence=self.sequence, worker=worker, event=event, operation=operation,
                           pid=pid, whisper=whisper, piper=piper, phase=phase, owner=owner,
                           active_operations=self.active, exit_code=exit_code, ack=ack, forced=forced,
                           duration_ms=duration_ms, memory=memory, process=process,error_code=error_code,audio=deepcopy(audio))
                self.events.append(row)
                if event == 'request_end': self.active = max(0, self.active-1)
        except Exception:
            with self.lock: self.failures += 1

    def observe(self, phase, owner,error_code=None):
        with self.lock:
            if self.stage == (phase, owner,error_code): return
            self.stage = (phase, owner,error_code)
        self.record('voice', 'stage', phase=phase, owner=owner,error_code=error_code)

    def view(self):
        with self.lock:
            return dict(version=1, dropped=max(0, self.sequence-len(self.events)),
                        failures=self.failures, events=deepcopy(list(self.events)))


def note(journal, worker, event, **fields):
    """Instrumentation hatası mevcut worker/guard davranışını değiştirmez."""
    if journal is not None:
        try: journal.record(worker, event, **fields)
        except Exception: pass
