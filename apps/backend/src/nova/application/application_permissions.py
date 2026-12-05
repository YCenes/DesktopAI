"""App-policy authority. No LLM, task creation, voice, or generic OS entry point."""
from collections import OrderedDict
from contextlib import contextmanager
import hashlib
import hmac
import threading
import time
from uuid import uuid4
from dataclasses import replace
from nova.domain.application_identity import identity_for_app

from nova.domain.tasks import TaskError
from nova.domain.application_aliases import APPLICATIONS


def app_only(app_id):
    if app_id not in APPLICATIONS:
        raise TaskError('APP_NOT_ALLOWED', 'Uygulama kayıtlı değil.', 403)


class AppPermissionService:
    def __init__(self, store, verifier, *, session_id, legacy_version, legacy_enabled=False, legacy_pin=None, temporary=False, source_path=None, clock=time.monotonic):
        self.store, self.verifier = store, verifier
        self.session_id, self.legacy_version = session_id, legacy_version
        self.legacy_enabled, self.temporary = legacy_enabled, temporary
        self.legacy_pin=legacy_pin.lower() if isinstance(legacy_pin,str) else None
        self.source_path = str(source_path or store.path)
        self.clock = clock
        self.gate = threading.Lock()
        self.verifying = threading.Lock()
        self.lock = threading.RLock()
        self.receipts = OrderedDict()
        self.last = {}
        self.errors = {}
        self.last_error = None
        self.closed = False
        self.revoking = threading.Event()
        self.revoke_lock = threading.Lock()
        self.revoke_target = None

    def state(self, app_id='windows.notepad'):
        app_only(app_id)
        managed=self.store.read(app_id)
        if self.temporary:
            blocked=app_id!='windows.notepad' or not managed['enabled'] or self.legacy_pin!=managed['pin']
            return {'revision': managed['revision'], 'generation': 'temporary-'+managed['generation'],
                    'enabled': self.legacy_enabled and not blocked, 'pin': self.legacy_pin,
                    'evidence': None, 'blocked_by_managed':blocked}
        return managed

    @property
    def version(self):
        state = self.state()
        manifest=getattr(self.verifier,'policy_version','legacy-verifier')
        return hashlib.sha256(f'{self.legacy_version}|{self.session_id}|{state["generation"]}|{self.revoking.is_set()}|{manifest}'.encode()).hexdigest()

    def listing(self):
        with self.policy_gate():
            return {'applications': [self.view(app) for app in APPLICATIONS]}

    def view(self, app_id='windows.notepad'):
        app_only(app_id)
        try:
            state = self.state(app_id)
            error = self.errors.get(app_id) or self.last_error or ('APP_TEMPORARY_BLOCKED' if state.get('blocked_by_managed') else None)
        except TaskError as exc:
            state = {'revision': 0, 'enabled': False, 'pin': None}
            error = exc.code
        with self.lock:
            last = dict(self.last[app_id]) if app_id in self.last else None
        if app_id in ('windows.edge','windows.vscode') and state['enabled']:
            evidence=state.get('evidence')
            if not identity_for_app(evidence,app_id) or evidence.get('policy_version')!=getattr(self.verifier,'policy_version',None):
                state=dict(state,enabled=False);error=error or 'APP_REVALIDATION_REQUIRED'
        changed=last and state['pin'] and (last['sha256']!=state['pin'] or any(last.get(k)!=(state.get('evidence') or {}).get(k) for k in ('installation_kind','trust_policy','policy_version','signer_sha256','user_sid')))
        trust_errors={'APP_SIGNATURE_INVALID','APP_VERIFICATION_UNAVAILABLE','APP_IDENTITY_CHANGED','PATH_DENIED','PATH_UNAVAILABLE','REPARSE_DENIED','WINDOWS_REQUIRED','APP_STORE_UNAVAILABLE','APP_NOT_INSTALLED','APP_INSTALLATION_UNSUPPORTED','APP_INSTALLATION_UNSAFE','APP_INSTALLATION_UNAVAILABLE'}
        return {'app_id': app_id, 'name': APPLICATIONS[app_id].canonical_name,
                'source': 'temporary_external' if self.temporary else 'managed', 'read_only': self.temporary,
                'source_path': self.source_path,
                'revision': state['revision'], 'enabled': state['enabled'] and not self.revoking.is_set(), 'stored_sha256': state['pin'],
                'identity_status': ('changed' if changed else 'verified' if last else 'unavailable' if error in trust_errors else 'not_checked'),
                'verification': last, 'error_code': error, 'task_approval_required': True}

    def writable(self):
        if self.closed: raise TaskError('APP_MANAGER_CLOSED', 'İzin yöneticisi kapanıyor.', 409)
        if self.temporary: raise TaskError('APP_TEMPORARY_READ_ONLY', 'Geçici yapılandırma salt okunur. Kalıcı yönetim için CAN’ı override olmadan yeniden başlatın.', 409)

    def verify(self, app_id, installation_kind=None):
        app_only(app_id)
        if self.closed: raise TaskError('APP_MANAGER_CLOSED', 'İzin yöneticisi kapanıyor.', 409)
        if not self.verifying.acquire(blocking=False):
            raise TaskError('APP_VERIFICATION_BUSY', 'Önceki kimlik doğrulaması sürüyor; otomatik tekrar yapılmaz.', 409)
        started = self.clock()
        try:
            state = self.state(app_id)
            policy_version=self.version
            with (self.verifier.locked(app_id) if installation_kind is None else self.verifier.locked(app_id,installation_kind=installation_kind)) as identity:
                if app_id in ('windows.edge','windows.vscode') and not identity_for_app(identity.public(),app_id):
                    raise TaskError('APP_VERIFICATION_UNAVAILABLE','Kurulum ve policy kimliği doğrulanamadı.',403)
                if installation_kind is not None and app_id in ('windows.edge','windows.vscode') and identity.installation_kind!=installation_kind:
                    raise TaskError('APP_VERIFICATION_UNAVAILABLE','İstenen kurulum türü doğrulanmadı.',403)
                if self.closed or self.clock()-started > 10: raise TaskError('APP_VERIFICATION_UNAVAILABLE', 'Doğrulama süre sınırında tamamlanmadı; geç sonuç izin vermez.', 409)
                if self.state(app_id)['generation'] != state['generation'] or self.version!=policy_version: raise TaskError('APP_POLICY_CONFLICT', 'İzin durumu değişti; yeniden açıkça doğrulayın.', 409)
                receipt = str(uuid4())
                with self.lock:
                    self.last[app_id], self.errors[app_id] = identity.public(), None
                    self.receipts[receipt] = (self.session_id, state['revision'], state['generation'], identity, self.clock()+60, app_id, policy_version)
                    while len(self.receipts)>8: self.receipts.popitem(last=False)
                return {'state': self.view(app_id), 'receipt_id': receipt, 'revision': state['revision']}
        except TaskError as exc:
            with self.lock:
                self.last.pop(app_id,None); self.errors[app_id] = exc.code
            raise
        except Exception:
            with self.lock: self.last.pop(app_id,None); self.errors[app_id] = 'APP_VERIFICATION_UNAVAILABLE'
            raise TaskError('APP_VERIFICATION_UNAVAILABLE', 'Native kimlik doğrulaması tamamlanamadı; izin verilmedi.', 409) from None
        finally: self.verifying.release()

    @contextmanager
    def policy_gate(self):
        if not self.gate.acquire(timeout=2):
            raise TaskError('APP_REVOCATION_PENDING', 'Önceden başlamış native işlem sonlanmadı. İzin değişikliği tamamlanmadı; otomatik tekrar yok.', 409)
        try: yield
        finally: self.gate.release()

    def grant(self, receipt_id, revision, app_id='windows.notepad', risk_acknowledged=False):
        app_only(app_id)
        self.writable()
        if self.revoking.is_set(): raise TaskError('APP_REVOCATION_PENDING','Önce bekleyen geri alma işlemini açıkça tamamlayın.',409)
        with self.lock: receipt = self.receipts.pop(receipt_id, None)
        if not receipt or receipt[0] != self.session_id or receipt[1] != revision or receipt[4] <= self.clock() or receipt[5] != app_id or receipt[6]!=self.version:
            raise TaskError('APP_RECEIPT_INVALID', 'Doğrulama sonucu eski, kullanılmış veya geçersiz; kimliği yeniden doğrulayın.', 409)
        user=getattr(receipt[3],'installation_kind',None)=='user'
        if user and risk_acknowledged is not True:
            raise TaskError('APP_RISK_ACK_REQUIRED','Kullanıcı kurulumu bağımlılık/uzantı riskini ayrıca açıkça onaylayın. İzin verilmedi.',403)
        if not self.verifying.acquire(blocking=False): raise TaskError('APP_VERIFICATION_BUSY', 'Kimlik doğrulaması sürüyor.', 409)
        started = self.clock()
        try:
            # Slow trust call outside policy gate, file stays guarded through CAS.
            with (self.verifier.locked(app_id,installation_kind=receipt[3].installation_kind) if getattr(receipt[3],'installation_kind',None) else self.verifier.locked(app_id)) as identity:
                if identity != receipt[3]: raise TaskError('APP_IDENTITY_CHANGED', 'Dosya doğrulamadan sonra değişti. Pin güncellenmedi; yeniden doğrulayın.', 409)
                with self.policy_gate():
                    self.writable()
                    if self.revoking.is_set(): raise TaskError('APP_REVOCATION_PENDING','İzni geri alma sürüyor; grant yapılmadı.',409)
                    if receipt[4] <= self.clock() or self.clock()-started>10: raise TaskError('APP_RECEIPT_INVALID', 'Doğrulama sonucu zaman aşımına uğradı.', 409)
                    if self.state()['generation'] != receipt[2]: raise TaskError('APP_POLICY_CONFLICT', 'İzin durumu değişti; yeniden doğrulayın.', 409)
                    stored=replace(identity,risk_acknowledged=True) if user else identity
                    self.store.change(revision, stored, app_id)
                    with self.lock:
                        self.last[app_id]=stored.public()
                        self.errors[app_id]=None
                        self.receipts.clear()
            return self.view(app_id)
        except TaskError as exc:
            with self.lock:self.last.pop(app_id,None);self.errors[app_id]=exc.code
            raise
        except Exception:
            with self.lock:self.last.pop(app_id,None);self.errors[app_id]='APP_VERIFICATION_UNAVAILABLE'
            raise TaskError('APP_VERIFICATION_UNAVAILABLE','İzin kararı doğrulanamadı; otomatik tekrar yapmayın, durumu yenileyin.',409) from None
        finally: self.verifying.release()

    def revoke(self, app_id, revision):
        app_only(app_id); self.writable()
        if not self.revoke_lock.acquire(blocking=False):
            raise TaskError('APP_REVOCATION_PENDING','Önceki geri alma işlemi sürüyor.',409)
        try:
            if self.revoke_target not in (None,app_id):
                raise TaskError('APP_REVOCATION_PENDING','Önce bekleyen uygulama geri almasını açıkça tamamlayın.',409)
            if self.state(app_id)['revision']!=revision:
                raise TaskError('APP_POLICY_CONFLICT','İzinler değişti. Durumu yenileyip yeniden açıkça karar verin.',409)
            # Close admission before waiting for an actual native launch section.
            self.revoke_target=app_id; self.revoking.set()
            with self.lock: self.last_error='APP_REVOCATION_PENDING';self.receipts.clear()
            with self.policy_gate():
                self.writable()
                self.store.change(revision, None, app_id)
                self.revoke_target=None; self.revoking.clear()
                with self.lock: self.last_error = None
        finally:
            self.revoke_lock.release()
        return self.view(app_id)

    @contextmanager
    def execution(self, expected_version, app_id='windows.notepad'):
        # Acquired by the actual adapter thread, held through CreateProcess.
        if self.revoking.is_set(): raise TaskError('APP_REVOCATION_PENDING','İzni geri alma sürüyor; yeni uygulama isteği engellendi.',409)
        with self.policy_gate():
            if self.revoking.is_set(): raise TaskError('APP_REVOCATION_PENDING','İzni geri alma sürüyor; yeni uygulama isteği engellendi.',409)
            if self.closed: raise TaskError('APP_MANAGER_CLOSED', 'İzin yöneticisi kapanıyor.', 409)
            state = self.state(app_id)
            if not state['enabled']: raise TaskError('APP_DISABLED', 'Uygulama izni kapalı. Kimliği doğrulayıp açıkça izin verin.', 403)
            if app_id in ('windows.edge','windows.vscode'):
                evidence=state['evidence']
                if not identity_for_app(evidence,app_id) or evidence['policy_version']!=getattr(self.verifier,'policy_version',None) or evidence['installation_kind']=='user' and not evidence['risk_acknowledged']:
                    raise TaskError('APP_REVALIDATION_REQUIRED','Kurulum/policy izni güncel değil; açıkça yeniden doğrulayıp izin verin.',403)
            if expected_version is not None and not hmac.compare_digest(expected_version, self.version):
                raise TaskError('APPROVAL_POLICY_CHANGED', 'Uygulama izni değişti; eski görev onayı geçersiz.', 403)
            yield state

    def close(self):
        self.closed = True
        with self.lock: self.receipts.clear()
