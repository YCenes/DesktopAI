"""Synthetic policy/store/IPC tests; no microphone, speaker or real app launch."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace,asdict
from pathlib import Path
import hashlib
import json
import os
import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient

from nova.application.application_permissions import AppPermissionService
from nova.application.tasks import TaskService
from nova.application.tools import ToolRegistry
from nova.domain.tasks import TaskError,ActionRequest,OpenFileArguments
from nova.infrastructure.application_permission_store import AppPermissionStore,windows_store_guard
from nova.infrastructure.windows_tools import WindowsTools
from nova.integrations.windows_app_identity import AppIdentity,Authenticode,NoEmbeddedSignature
from nova.infrastructure.config import Settings
from nova.api.app import create_app
from test_windows_apps import NativeDouble,make_action


@contextmanager
def synthetic_guard(path,create):
    # Explicit fixture-only path adapter. Production uses Windows ACL/handle checks.
    yield


class Verifier:
    def __init__(self,image):
        self.image=image;self.failure=None;self.counter=0;self.held=False;self.stamp='b'*64
    @contextmanager
    def locked(self,app_id="windows.notepad"):
        self.counter+=1
        if self.failure:raise TaskError(self.failure,'Sentetik native doğrulama reddi.',403)
        self.held=True
        try:yield AppIdentity(str(self.image),hashlib.sha256(self.image.read_bytes()).hexdigest(),self.stamp,'Microsoft Corporation')
        finally:self.held=False


@pytest.fixture
def setup(tmp_path):
    image=tmp_path/'System32'/'notepad.exe';image.parent.mkdir();image.write_bytes(b'synthetic image; never executed')
    store=AppPermissionStore(tmp_path,guard=synthetic_guard)
    verifier=Verifier(image)
    clock=[100.0]
    manager=AppPermissionService(store,verifier,session_id='test-session',legacy_version='legacy',clock=lambda:clock[0])
    return manager,verifier,clock,image


def allow(manager):
    receipt=manager.verify('windows.notepad')
    return manager.grant(receipt['receipt_id'],receipt['revision'])


def test_default_missing_store_disabled_and_verify_does_not_persist(setup):
    m,v,_,_=setup
    assert not m.view()['enabled'] and not m.store.path.exists()
    result=m.verify('windows.notepad')
    assert result['state']['verification']['publisher']=='Microsoft Corporation'
    assert not m.store.path.exists() and not m.view()['enabled']


def test_grant_revalidates_same_identity_under_guard_and_persists(setup):
    m,v,_,_=setup
    original=m.store.change
    def guarded_change(*args):assert v.held;return original(*args)
    m.store.change=guarded_change
    view=allow(m)
    assert view['enabled'] and view['revision']==1 and v.counter==2
    again=AppPermissionStore(m.store.path.parent,guard=synthetic_guard)
    assert again.read()['enabled']


@pytest.mark.parametrize('code',['APP_SIGNATURE_INVALID','APP_VERIFICATION_UNAVAILABLE','PATH_DENIED','REPARSE_DENIED'])
def test_native_rejection_never_grants(setup,code):
    m,v,_,_=setup;v.failure=code
    with pytest.raises(TaskError,match='Sentetik'):m.verify('windows.notepad')
    assert not m.store.path.exists() and not m.view()['enabled']


@pytest.mark.parametrize('failure',['forged','expired','used','revision','session','identity','file_id','path'])
def test_receipt_bindings(setup,failure):
    m,v,clock,image=setup
    r=m.verify('windows.notepad');receipt=r['receipt_id'];revision=r['revision']
    if failure=='forged':receipt='00000000-0000-0000-0000-000000000000'
    if failure=='expired':clock[0]+=61
    if failure=='used':m.grant(receipt,revision)
    if failure=='revision':revision+=1
    if failure=='session':m.session_id='other-session'
    if failure=='identity':image.write_bytes(b'changed synthetic image')
    if failure=='file_id':v.stamp='c'*64
    if failure=='path':
        v.image=image.with_name('other.exe');v.image.write_bytes(image.read_bytes())
    with pytest.raises(TaskError):m.grant(receipt,revision)
    if failure!='used':assert not m.view()['enabled']


def test_policy_aba_and_old_receipt_do_not_revive(setup):
    m,_,_,_=setup;allow(m);old=m.version;r=m.verify('windows.notepad')
    m.revoke('windows.notepad',1)
    with pytest.raises(TaskError):m.grant(r['receipt_id'],r['revision'])
    allow(m)
    assert m.version!=old
    with pytest.raises(TaskError):
        with m.execution(old):pytest.fail('stale policy entered')


def test_atomic_cas_and_rollback(setup):
    m,_,_,_=setup
    with ThreadPoolExecutor(2) as pool:
        def revoke():
            try:return m.store.change(0,None)['revision']
            except TaskError:return 'conflict'
        assert sorted(pool.map(lambda _:revoke(),range(2)),key=str)==[1,'conflict']
    with pytest.raises(TaskError):m.store.change(0,None)
    assert m.store.read()['revision']==1
    # Invalid trusted-adapter result must roll back rather than leave an enabled row.
    invalid=AppIdentity('path','x'*64,'b'*64,'Microsoft Corporation')
    with pytest.raises(TaskError):m.store.change(1,invalid)
    assert not m.store.read()['enabled'] and m.store.read()['revision']==1


@pytest.mark.parametrize('mutation',['garbage','row','trigger','version','delete'])
def test_corrupt_or_replaced_state_never_falls_back(setup,mutation):
    m,_,_,_=setup;allow(m)
    if mutation=='garbage':m.store.path.write_bytes(b'not sqlite')
    elif mutation=='delete':m.store.path.unlink()
    else:
        with sqlite3.connect(m.store.path) as db:
            if mutation=='row':db.execute("UPDATE applications SET enabled=1,pin=NULL")
            elif mutation=='trigger':db.execute('CREATE TRIGGER malicious AFTER UPDATE ON policy BEGIN SELECT 1; END')
            elif mutation=='version':db.execute('PRAGMA user_version=99')
    assert not m.view()['enabled'] and m.view()['error_code']=='APP_STORE_UNAVAILABLE'
    with pytest.raises(TaskError):
        with m.execution(None):pytest.fail('corrupt policy entered')


def test_temporary_read_only_never_creates_store_or_imports(setup):
    m,_,_,_=setup;m.temporary=True;m.legacy_enabled=True
    assert m.view()['read_only'] and m.view()['source']=='temporary_external'
    r=m.verify('windows.notepad')
    with pytest.raises(TaskError):m.grant(r['receipt_id'],r['revision'])
    with pytest.raises(TaskError):m.revoke('windows.notepad',0)
    assert not m.store.path.exists()


def test_slow_verify_no_late_receipt_and_single_verifier(setup):
    m,v,clock,_=setup
    original=v.locked
    @contextmanager
    def delayed(app_id="windows.notepad"):
        with original() as identity:
            with pytest.raises(TaskError):m.verify('windows.notepad')
            clock[0]+=11;yield identity
    v.locked=delayed
    with pytest.raises(TaskError):m.verify('windows.notepad')
    assert not m.receipts and not m.store.path.exists()


def test_revoke_blocks_new_admission_until_actual_launch_section_finishes(setup):
    m,_,_,_=setup;allow(m);old=m.version
    entered,release=threading.Event(),threading.Event()
    def actual():
        with m.execution(old):entered.set();assert release.wait(3)
    with ThreadPoolExecutor(2) as pool:
        native=pool.submit(actual);assert entered.wait(1)
        revoked=pool.submit(m.revoke,'windows.notepad',1)
        assert m.revoking.wait(1) and not revoked.done()
        with pytest.raises(TaskError):
            with m.execution(old):pytest.fail('second owner entered')
        release.set();native.result();assert not revoked.result()['enabled']


def test_concurrent_grant_cannot_resurrect_revoked_revision(setup):
    m,v,_,_=setup;r=m.verify('windows.notepad');entered,release=threading.Event(),threading.Event();original=v.locked
    @contextmanager
    def slow(app_id="windows.notepad"):
        with original() as identity:entered.set();assert release.wait(2);yield identity
    v.locked=slow
    with ThreadPoolExecutor(1) as pool:
        granting=pool.submit(m.grant,r['receipt_id'],r['revision']);assert entered.wait(1)
        m.revoke('windows.notepad',0);release.set()
        with pytest.raises(TaskError):granting.result()
    assert not m.view()['enabled']


def test_revoke_wait_timeout_is_not_success_and_blocks_until_explicit_retry(setup):
    m,_,_,_=setup;allow(m)
    m.gate.acquire()
    try:
        with pytest.raises(TaskError) as exc:m.revoke('windows.notepad',1)
        assert exc.value.code=='APP_REVOCATION_PENDING' and m.revoking.is_set()
        assert not m.view()['enabled'] and m.store.read()['enabled']
    finally:m.gate.release()
    assert not m.revoke('windows.notepad',1)['enabled']


def test_actual_adapter_after_async_timeout_cannot_launch_with_old_policy(setup,tmp_path):
    m,_,_,image=setup;allow(m)
    entered,release,finished=threading.Event(),threading.Event(),threading.Event()
    class DelayedWindows(WindowsTools):
        def execute(self,*args,**kwargs):
            entered.set();assert release.wait(3)
            try:return super().execute(*args,**kwargs)
            finally:finished.set()
    native=NativeDouble(tmp_path);windows=DelayedWindows(native=native);windows.app_permissions=m
    service=TaskService(tmp_path/'tasks.sqlite3',registry=ToolRegistry(windows));service.execution.native_timeout=.03
    try:
        a=make_action();v=service.create(a);assert v['status']=='awaiting_approval'
        with ThreadPoolExecutor(1) as pool:
            submitted=pool.submit(service.respond,a.task_id,v['approval']['approval_id'],True)
            assert entered.wait(1);assert submitted.result()['status']=='unknown'
        m.revoke('windows.notepad',1);release.set()
        assert finished.wait(1)
        assert native.calls==[] and service.view(a.task_id)['status']=='unknown'
    finally:release.set();service.close()


def test_revocation_and_regrant_invalidate_old_task_approvals(setup,tmp_path):
    m,_,_,_=setup;allow(m)
    windows=WindowsTools(native=NativeDouble(tmp_path));windows.app_permissions=m
    service=TaskService(tmp_path/'tasks.sqlite3',registry=ToolRegistry(windows))
    try:
        a=make_action();pending=service.create(a);m.revoke('windows.notepad',1);allow(m)
        with pytest.raises(TaskError):service.respond(a.task_id,pending['approval']['approval_id'],True)
        service.invalidate_windows_approvals()
        assert service.view(a.task_id)['status']=='failed'
        assert service.view(a.task_id)['error_code']=='APPROVAL_POLICY_CHANGED'
        assert service.view(a.task_id)['approval'] is None
    finally:service.close()


def test_file_viewer_cannot_bypass_revocation_or_gain_legacy_file_permission(setup,tmp_path):
    m,_,_,image=setup;allow(m)
    config=tmp_path/'legacy.json';config.write_text(json.dumps({'enabled_apps':['windows.notepad'],'notepad_sha256':hashlib.sha256(image.read_bytes()).hexdigest()}))
    windows=WindowsTools(config,native=NativeDouble(tmp_path));windows.app_permissions=m
    with windows.verified_app('windows.notepad',file_handler=True):pass
    m.revoke('windows.notepad',1)
    with pytest.raises(TaskError):
        with windows.verified_app('windows.notepad',file_handler=True):pytest.fail('file bypass')
    allow(m);windows.config['enabled_apps']=[]
    with pytest.raises(TaskError):
        with windows.verified_app('windows.notepad',file_handler=True):pytest.fail('broadened file rights')
    assert windows.config['roots']==[] and windows.config['enable_web_search'] is False


@pytest.fixture
def api(tmp_path):
    app=create_app(Settings('c'*64,43210,task_database=tmp_path/'tasks.sqlite3',permission_management_token='d'*64))
    with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64}) as client:
        yield app,client


@pytest.mark.parametrize('operation',['','/verify','/grant','/revoke'])
def test_task_bearer_or_llm_cannot_mutate_management(api,operation):
    app,client=api
    response=client.get('/api/v1/application-permissions') if not operation else client.post('/api/v1/application-permissions'+operation,json={})
    # Invalid payload may be rejected before the secondary authority check; neither can mutate.
    assert response.status_code in (403,422)
    assert app.state.tasks.app_permissions is None


def test_api_strict_contracts_and_no_task_side_effects(api,tmp_path):
    app,client=api;headers={'x-can-permission-token':'d'*64}
    first=client.get('/api/v1/application-permissions',headers=headers)
    assert first.status_code==200 and first.json()['applications'][0]['enabled'] is False
    manager=app.state.tasks.app_permissions
    image=tmp_path/'synthetic.exe';image.write_bytes(b'fixture')
    manager.store=AppPermissionStore(tmp_path,guard=synthetic_guard);manager.verifier=Verifier(image)
    for payload in [{'app_id':'cmd.exe'},{'app_id':'windows.notepad','path':'cmd.exe'},{'app_id':'windows.notepad','sha256':'a'*64}]:
        assert client.post('/api/v1/application-permissions/verify',headers=headers,json=payload).status_code==422
    receipt=client.post('/api/v1/application-permissions/verify',headers=headers,json={'app_id':'windows.notepad'}).json()
    result=client.post('/api/v1/application-permissions/grant',headers=headers,json={'app_id':'windows.notepad','receipt_id':receipt['receipt_id'],'revision':receipt['revision']})
    assert result.status_code==200 and result.json()['enabled']
    assert app.state.tasks.get().list_tasks()==[]
    assert client.post('/api/v1/application-permissions/revoke',headers=headers,json={'app_id':'windows.notepad','revision':1}).json()['enabled'] is False


def test_wintrust_signature_failure_always_closes_state(monkeypatch):
    from types import SimpleNamespace
    import nova.integrations.windows_app_identity as module
    calls=[]
    def verify(hwnd,action,data):
        calls.append(data._obj.action)
        return 0x800B0109 if data._obj.action==1 else 0
    trust=object.__new__(Authenticode);trust.trust=SimpleNamespace(WinVerifyTrust=verify)
    monkeypatch.setattr(module,'rewind',lambda h:None)
    with pytest.raises(TaskError) as exc:trust.verify(123,Path('C:/Windows/System32/notepad.exe'))
    assert exc.value.code=='APP_SIGNATURE_INVALID' and calls==[1,2]


@pytest.mark.skipif(os.name!='nt',reason='Windows handle/ACL infrastructure')
def test_real_windows_store_handles_acl_and_journal_release(tmp_path):
    # Real native store operations only on a synthetic temporary directory.
    store=AppPermissionStore(tmp_path.resolve())
    assert store.change(0,None)['revision']==1 and not store.read()['enabled']
    store.path.rename(tmp_path/'released.sqlite3')


def test_no_management_tool_registered():
    for name in ['grant_application_permission','revoke_application_permission','application_permissions','shell']:
        with pytest.raises(TaskError):ToolRegistry().resolve(name)


def test_permission_response_nullable_fields_required_and_enums_strict(api):
    from nova.api.application_permission_schemas import AppPermissionView
    from pydantic import ValidationError
    _,client=api
    response=client.get('/api/v1/application-permissions',headers={'x-can-permission-token':'d'*64})
    assert response.status_code==200
    raw=response.json()["applications"][0]
    assert raw['identity_status']=='not_checked'
    assert AppPermissionView.model_validate(raw).model_dump()==raw
    for key in ('stored_sha256','verification','error_code'):
        assert raw[key] is None
        missing={k:v for k,v in raw.items() if k!=key}
        with pytest.raises(ValidationError):AppPermissionView.model_validate(missing)
    for patch in ({'identity_status':'unknown'},{'source':'arbitrary'},{'revision':False}):
        with pytest.raises(ValidationError):AppPermissionView.model_validate(raw|patch)


@pytest.mark.parametrize('status',[1,0x800B0109,0x80092013])
def test_nonzero_wintrust_never_counts_as_success(monkeypatch,status):
    from types import SimpleNamespace
    import nova.integrations.windows_app_identity as module
    actions=[]
    def verify(hwnd,action,data):
        actions.append(data._obj.action);return status if data._obj.action==1 else 0
    trust=object.__new__(Authenticode);trust.trust=SimpleNamespace(WinVerifyTrust=verify)
    monkeypatch.setattr(module,'rewind',lambda h:None)
    with pytest.raises(TaskError):trust.verify(777,Path('C:/Windows/System32/notepad.exe'))
    assert actions==[1,2]


@pytest.mark.parametrize('failure',['root','publisher','missing_signer','cleanup',None])
def test_signature_chain_and_publisher_jointly_required(monkeypatch,failure):
    import ctypes as c
    from types import SimpleNamespace
    import nova.integrations.windows_app_identity as module
    signer=module.Signer();signer.size=c.sizeof(signer);signer.chain=444
    certificate=module.ProviderCert();certificate.size=c.sizeof(certificate);certificate.certificate=555
    actions=[];policies=[];handles=[]
    def verify(hwnd,action,data):
        actions.append(data._obj.action)
        if data._obj.action==1:handles.append(data._obj.file.contents.handle)
        return 1 if failure=='cleanup' and data._obj.action==2 else 0
    def chain(policy,context,parameters,status):
        policies.append(policy.value);status._obj.error=1 if failure=='root' else 0;return True
    def name(cert,kind,flags,organization,buffer,count):
        buffer.value='Unknown Publisher' if failure=='publisher' else 'Microsoft Corporation';return len(buffer.value)+1
    trust=object.__new__(Authenticode)
    trust.trust=SimpleNamespace(WinVerifyTrust=verify,WTHelperProvDataFromStateData=lambda state:333,
        WTHelperGetProvSignerFromChain=lambda *args:None if failure=='missing_signer' else c.pointer(signer),
        WTHelperGetProvCertFromChain=lambda *args:c.pointer(certificate))
    trust.crypto=SimpleNamespace(CertVerifyCertificateChainPolicy=chain,CertGetNameStringW=name)
    monkeypatch.setattr(module,'rewind',lambda h:None)
    if failure:
        with pytest.raises(TaskError):trust.verify(777,Path('C:/Windows/System32/notepad.exe'))
    else:assert trust.verify(777,Path('C:/Windows/System32/notepad.exe'))=='Microsoft Corporation'
    assert handles==[777] and actions==[1,2]
    if failure!='missing_signer':assert policies==[7]


def test_same_guarded_handle_used_for_hash_and_trust(monkeypatch,tmp_path):
    import nova.integrations.windows_app_identity as module
    from types import SimpleNamespace
    calls=[]
    class Native:
        held=False
        def windows_directory(self):return tmp_path
        @contextmanager
        def guarded(self,path):
            self.held=True
            try:yield SimpleNamespace(handle=123)
            finally:self.held=False
        def fingerprint(self,info):return 'b'*64
    native=Native()
    def hash_file(handle):assert native.held;calls.append(('hash',handle));return 'a'*64
    class Trust:
        def verify(self,handle,path):assert native.held;calls.append(('trust',handle));return 'Microsoft Corporation'
    monkeypatch.setattr(module,'hash_handle',hash_file)
    with module.WindowsAppVerifier(native=native,trust=Trust()).locked() as identity:
        assert native.held and identity.sha256=='a'*64
    assert calls==[('hash',123),('trust',123)] and not native.held


def test_store_unauthorized_external_revision_change_fails_closed(setup):
    m,_,_,_=setup;allow(m)
    with sqlite3.connect(m.store.path) as db:db.execute('UPDATE policy SET revision=revision+1')
    assert not m.view()['enabled'] and m.view()['error_code']=='APP_STORE_UNAVAILABLE'


def test_actual_native_section_holds_gate_even_after_dispatch_timeout(setup,tmp_path):
    m,_,_,_=setup;allow(m)
    entered,release,finished=threading.Event(),threading.Event(),threading.Event()
    class Native(NativeDouble):
        def launch_notepad(self,image,document=None):
            assert self.locked and m.gate.locked();entered.set();assert release.wait(3)
            try:return super().launch_notepad(image,document)
            finally:finished.set()
    native=Native(tmp_path);windows=WindowsTools(native=native);windows.app_permissions=m
    service=TaskService(tmp_path/'tasks.sqlite3',registry=ToolRegistry(windows));service.execution.native_timeout=.03
    try:
        a=make_action();pending=service.create(a)
        with ThreadPoolExecutor(2) as pool:
            submission=pool.submit(service.respond,a.task_id,pending['approval']['approval_id'],True)
            assert entered.wait(1);assert submission.result()['status']=='unknown'
            revocation=pool.submit(m.revoke,'windows.notepad',1)
            assert m.revoking.wait(1) and not revocation.done()
            release.set();assert finished.wait(1)
            assert not revocation.result()['enabled'] and len(native.calls)==1
        assert service.create(make_action())['error_code']=='APP_DISABLED'
    finally:release.set();service.close()


@pytest.mark.skipif(os.name!='nt',reason='Windows sharing/path semantics')
def test_real_guard_prevents_write_and_path_substitution_during_verification(tmp_path):
    from nova.infrastructure.windows_native import WindowsNative
    from nova.integrations.windows_app_identity import WindowsAppVerifier
    root=tmp_path.resolve();folder=root/'System32';folder.mkdir()
    image=folder/'notepad.exe';image.write_bytes(b'synthetic fixture; never executed')
    replacement=folder/'replacement.exe';replacement.write_bytes(b'different synthetic fixture')
    class Native(WindowsNative):
        def windows_directory(self):return root
    class Trust:
        def verify(self,handle,path):
            with pytest.raises(PermissionError):
                with path.open('wb'):pass
            with pytest.raises(PermissionError):os.replace(replacement,path)
            return 'Microsoft Corporation'  # Signature itself is mocked, native guard is real.
    with WindowsAppVerifier(native=Native(),trust=Trust()).locked() as identity:
        assert identity.sha256==hashlib.sha256(image.read_bytes()).hexdigest()
    assert image.read_bytes()==b'synthetic fixture; never executed'
    image.rename(folder/'released.exe')


def test_management_authority_must_be_separate_from_task_bearer():
    with pytest.raises(ValueError):Settings('c'*64,43210,permission_management_token='c'*64)


def test_unknown_stale_revoke_does_not_change_admission(setup):
    m,_,_,_=setup;allow(m)
    with pytest.raises(TaskError) as exc:m.revoke('windows.notepad',0)
    assert exc.value.code=='APP_POLICY_CONFLICT' and not m.revoking.is_set() and m.view()['enabled']


def test_temporary_override_cannot_bypass_managed_revocation_or_missing_state(setup,tmp_path):
    m,_,_,image=setup;m.temporary=True;m.legacy_enabled=True;m.legacy_pin=hashlib.sha256(image.read_bytes()).hexdigest()
    assert not m.view()['enabled'] and not m.store.path.exists()
    m.temporary=False;allow(m)
    m.temporary=True;assert m.view()['enabled']
    m.temporary=False;m.revoke('windows.notepad',1)
    m.temporary=True
    config=tmp_path/'temporary.json';config.write_text(json.dumps({'enabled_apps':['windows.notepad'],'notepad_sha256':m.legacy_pin}))
    windows=WindowsTools(config,native=NativeDouble(tmp_path));windows.app_permissions=m
    assert not m.view()['enabled'] and m.view()['error_code']=='APP_TEMPORARY_BLOCKED'
    with pytest.raises(TaskError):windows.authorize(make_action())
    assert windows.native.calls==[] and m.store.read()['revision']==2
