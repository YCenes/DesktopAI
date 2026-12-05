"""Session-only scope authority; actual native thread owns the lease."""
from contextlib import contextmanager
import hashlib
import threading
from nova.domain.tasks import TaskError
from nova.domain.system_tools import SYSTEM_TOOLS

class SystemPermissions:
    def __init__(self):
        self.gate=threading.Lock();self.change_gate=threading.Lock();self.pending=threading.Event()
        self.state_lock=threading.RLock()
        self.revision=0;self.system_information=False;self.visible_applications=False;self.audio_mutations=False

    def view(self):
        with self.state_lock:
            return dict(revision=self.revision,system_information=self.system_information,visible_applications=self.visible_applications,audio_mutations=self.audio_mutations,pending=self.pending.is_set(),session_only=True)

    def version(self,app_version):
        with self.state_lock:
            if self.revision==0 and not self.pending.is_set():return app_version
            return hashlib.sha256(f'{app_version}|system:{self.revision}:{self.pending.is_set()}'.encode()).hexdigest()

    def authorize(self,tool):
        category={'windows.system.read':'system_information','windows.audio.read':'system_information','windows.desktop.read':'visible_applications','windows.audio.control':'audio_mutations'}[SYSTEM_TOOLS[tool]]
        with self.state_lock:
            if self.pending.is_set() or not getattr(self,category):
                raise TaskError('SYSTEM_PERMISSION_DENIED','Bu oturumda ilgili sistem izni kapalı veya izin değişikliği bekliyor.',403)

    def configure(self,revision,system_information,visible_applications,audio_mutations):
        if type(revision) is not int or any(type(v) is not bool for v in (system_information,visible_applications,audio_mutations)):
            raise TaskError('ARGUMENTS_INVALID','Sistem izin biçimi geçersiz.',422)
        if not self.change_gate.acquire(blocking=False):raise TaskError('SYSTEM_PERMISSION_BUSY','Önceki izin kararı sürüyor.',409)
        try:
            if revision!=self.revision:raise TaskError('SYSTEM_POLICY_CHANGED','İzinler değişti; durumu yenileyin.',409)
            with self.state_lock:self.pending.set()
            if not self.gate.acquire(timeout=2):raise TaskError('SYSTEM_PERMISSION_BUSY','Native işlem henüz bitmedi; izin değişikliği tamamlanmadı. Otomatik tekrar yok.',409)
            try:
                with self.state_lock:
                    self.system_information=system_information;self.visible_applications=visible_applications;self.audio_mutations=audio_mutations
                    self.revision+=1;self.pending.clear()
                    return self.view()
            finally:self.gate.release()
        finally:self.change_gate.release()

    @contextmanager
    def execution(self,expected,current):
        if not self.gate.acquire(timeout=.2):raise TaskError('SYSTEM_BUSY','Önceki native işlem sürüyor; yeniden yürütülmedi.',409)
        try:
            if self.pending.is_set() or expected is not None and expected!=current():raise TaskError('APPROVAL_POLICY_CHANGED','İzin politikası değişti; eski görev yetkisi geçersiz.',403)
            yield
        finally:self.gate.release()
