"""İsteğe bağlı, process/generation bağlı speech cleanup. Üretim policy'si değildir."""
from contextlib import contextmanager
from dataclasses import dataclass
import subprocess
import threading
import time
from nova.domain.voice import VoiceError
from nova.infrastructure.resource_journal import note
from nova.infrastructure.windows_memory import snapshot, process_counters


@dataclass(frozen=True)
class RecycleTicket:
    owner: object
    generation: int
    revision: int


class SpeechRecycling:
    def __init__(self, worker, enabled=False):
        if type(enabled) is not bool: raise VoiceError('VOICE_FAILED')
        self.worker, self.enabled = worker, enabled
        self.lock = threading.RLock()
        self.generation = self.revision = self.dependencies = 0
        self.failed = False
        self.writer_done = threading.Event();self.writer_done.set()

    def admitted(self):
        with self.lock:
            if self.enabled and self.failed: raise VoiceError('VOICE_FAILED')
            if self.enabled and not self.writer_done.is_set(): raise VoiceError('VOICE_WORKER_BUSY')
            self.revision += 1  # Sıcak, aynı process'teki yeni istek de eski ticket'ı geçersiz kılar.

    def spawned(self):
        with self.lock:self.generation += 1

    def set_enabled(self, enabled):
        if type(enabled) is not bool or self.worker.worker_kind!='speech':raise VoiceError('VOICE_FAILED')
        if not self.worker.lock.acquire(blocking=False):raise VoiceError('VOICE_BUSY')
        try:
            with self.lock:
                if self.dependencies or not self.writer_done.is_set():raise VoiceError('VOICE_BUSY')
                if self.failed:raise VoiceError('VOICE_RECYCLE_FAILED')
                self.enabled=enabled;self.revision+=1
        finally:self.worker.lock.release()

    @contextmanager
    def dependency(self):
        if not self.enabled:
            yield;return
        with self.lock:
            if self.failed: raise VoiceError('VOICE_FAILED')
            self.revision += 1;self.dependencies += 1
        try:yield
        finally:
            with self.lock:self.dependencies -= 1

    def ticket(self):
        with self.lock:
            if not self.enabled or self.failed or self.worker.lock.locked() or self.dependencies:
                return None
            return RecycleTicket(self,self.generation,self.revision)

    @staticmethod
    def resources(process):
        # Ölü PID yeniden kullanılabilir: exit doğrulandıysa yeni process'e RSS sorgusu yok.
        alive = process is not None and process.poll() is None
        return dict(system=snapshot(),worker_alive=alive,
                    worker=process_counters(process.pid) if alive else None)

    def recycle(self, ticket):
        worker=self.worker
        if not self.enabled or worker.worker_kind!='speech':return dict(status='disabled')
        if not worker.lock.acquire(blocking=False):return dict(status='busy')
        try:
            with self.lock:
                if self.failed:return dict(status='failed',automatic_retry=False)
                if self.dependencies:return dict(status='in_use')
                if (not isinstance(ticket,RecycleTicket) or ticket.owner is not self
                        or ticket.generation!=self.generation or ticket.revision!=self.revision):
                    return dict(status='stale')
                if not self.writer_done.is_set():return dict(status='busy')
                process=worker.process
                if process is None:return dict(status='no_worker')
                self.revision += 1
                self.failed = True  # Kesinti/exception da yeniden yüklemeyi kapalı bırakır.
                started=time.monotonic()
                result=dict(status='failed',generation=self.generation,pid=process.pid,exit_code=None,forced=False,ack=None,
                    duration_ms=0.,automatic_retry=False,eof_sent=False,reader_finished=False,
                    before=self.resources(process),after=None,failure_stage=None)
                note(worker.journal,'speech','exit_begin',pid=process.pid)
                eof_done=threading.Event()
                def eof():
                    try:process.stdin.close();eof_done.set()
                    except (OSError,ValueError):pass
                # Buffered stdin close da bloklayabilir: kontrol thread'i onu beklemez.
                threading.Thread(target=eof,daemon=True,name='nova-recycle-eof').start()
                try:
                    try:process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        result['forced']=True;result['failure_stage']='wait'
                        try:process.terminate();process.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            result['failure_stage']='kill';process.kill();process.wait(timeout=1)
                except (OSError,subprocess.TimeoutExpired):result['failure_stage']='termination'
                code=process.poll()
                reader=getattr(worker,'reader',None)
                if reader is not None:reader.join(.5)
                result.update(exit_code=code,eof_sent=eof_done.is_set(),
                    reader_finished=reader is None or not reader.is_alive(),
                    duration_ms=(time.monotonic()-started)*1000,after=self.resources(process))
                if (code==0 and not result['forced'] and result['eof_sent'] and result['reader_finished']):
                    result['status']='recycled'
                    self.failed=False
                else:
                    self.failed=True  # Bilinmeyen/forced/nonzero cleanup'ta otomatik yeniden model yükleme yok.
                    if result['failure_stage'] is None:
                        result['failure_stage']='nonzero' if code!=0 else 'io_cleanup'
                if code is not None:
                    worker.process=None;worker.results=None
                    with worker.status_lock:
                        worker.status_process=None
                        worker.models=dict(whisper='not_loaded',piper='not_loaded')
                note(worker.journal,'speech','exit',pid=process.pid,exit_code=code,forced=result['forced'],
                     duration_ms=result['duration_ms'],exited=code is not None)
                # Pipe kapatmayı ayrı thread'de tut; yeni generation'a ait pipe'a dokunulmaz.
                def pipes():
                    for stream in (process.stdout,getattr(process,'stderr',None)):
                        if stream is not None:
                            try:stream.close()
                            except (OSError,ValueError):pass
                threading.Thread(target=pipes,daemon=True,name='nova-recycle-pipes').start()
                return result
        finally:worker.lock.release()
