"""Bounded synthetic Win32 trust/install/policy tests. No application launch."""
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import ctypes as c
import hashlib
import os
import sqlite3

import pytest

from nova.domain.tasks import TaskError
from nova.domain.router import IntentRouter
from nova.infrastructure.application_registry import NATIVE_APPLICATIONS,application_image,policy_manifest_version
from nova.infrastructure.application_permission_store import AppPermissionStore,check_acl
from nova.infrastructure.protected_installation import protected_installation
from nova.integrations.windows_app_identity import AppIdentity,Authenticode,Signer,ProviderCert,CertificateContext
from test_application_permissions import synthetic_guard
from test_windows_expansion import managed


@pytest.mark.parametrize('failure',[None,'leaf','chain','trust','cleanup','publisher'])
def test_leaf_policy_uses_native_evidence_and_closes_state(monkeypatch,failure):
    import nova.integrations.windows_app_identity as module
    raw=b'synthetic certificate bytes';encoded=(c.c_ubyte*len(raw)).from_buffer_copy(raw)
    ctx=CertificateContext(1,encoded,len(raw))
    certificate=ProviderCert();certificate.size=c.sizeof(certificate);certificate.certificate=c.addressof(ctx)
    signer=Signer();signer.size=c.sizeof(signer);signer.chain=444
    calls=[];policies=[]
    def verify(hwnd,action,data):
        calls.append(data._obj.action)
        assert data._obj.file.contents.handle==777
        assert data._obj.flags==0x1080
        return 1 if (failure=='trust' and data._obj.action==1 or failure=='cleanup' and data._obj.action==2) else 0
    def chain(policy,context,parameters,status):
        policies.append(policy.value);status._obj.error=1 if failure=='chain' else 0;return True
    def name(cert,kind,flags,organization,buffer,count):
        buffer.value='Fake Publisher' if failure=='publisher' else 'Microsoft Corporation';return len(buffer.value)+1
    trust=object.__new__(Authenticode)
    trust.trust=SimpleNamespace(WinVerifyTrust=verify,WTHelperProvDataFromStateData=lambda _:333,
        WTHelperGetProvSignerFromChain=lambda *args:c.pointer(signer),WTHelperGetProvCertFromChain=lambda *args:c.pointer(certificate))
    trust.crypto=SimpleNamespace(CertVerifyCertificateChainPolicy=chain,CertGetNameStringW=name)
    monkeypatch.setattr(module,'rewind',lambda _:None)
    pins=('0'*64,) if failure=='leaf' else (hashlib.sha256(raw).hexdigest(),)
    if failure:
        with pytest.raises(TaskError):trust.verify(777,Path('C:/fixture/app.exe'),policy='reviewed_authenticode_leaf',leaf_pins=pins)
    else:assert trust.verify(777,Path('C:/fixture/app.exe'),policy='reviewed_authenticode_leaf',leaf_pins=pins)=='Microsoft Corporation'
    assert calls==[1,2]
    if failure!='trust':assert policies==[2]


def test_absent_signer_policy_fails_before_native_call():
    trust=object.__new__(Authenticode)
    with pytest.raises(TaskError):trust.verify(777,Path('fixture'),policy='reviewed_authenticode_leaf',leaf_pins=())


class Native:
    def __init__(self,root):self.root=root;self.held=set()
    def known_folder(self,name):return self.root/name
    @contextmanager
    def guarded(self,path):
        if path.is_symlink():raise TaskError('REPARSE_DENIED','Sentetik reparse reddi.',403)
        if not path.exists():raise TaskError('PATH_UNAVAILABLE','Sentetik eksik yol.',403)
        self.held.add(path)
        try:yield SimpleNamespace(handle=path,attributes=0x10 if path.is_dir() else 0)
        finally:self.held.discard(path)


@pytest.fixture
def install(tmp_path):
    n=Native(tmp_path);definition=NATIVE_APPLICATIONS['windows.edge']
    image=n.known_folder(definition.root).joinpath(*definition.relative_image)
    image.parent.mkdir(parents=True);image.write_bytes(b'fake-executable')
    (image.parent/'version').mkdir();(image.parent/'version/engine.dll').write_bytes(b'fake-dependency')
    return n,image,definition


def test_machine_known_folder_resolution_and_no_user_fallback(install):
    n,image,_=install
    assert application_image(n,'windows.edge')==image
    with pytest.raises(TaskError) as e:application_image(n,'windows.vscode')
    assert e.value.code=='APP_NOT_INSTALLED'
    user=n.known_folder('local_app_data')/'Programs/Microsoft VS Code/Code.exe'
    user.parent.mkdir(parents=True);user.write_bytes(b'per-user')
    with pytest.raises(TaskError) as e:application_image(n,'windows.vscode')
    assert e.value.code=='APP_INSTALLATION_UNSUPPORTED'
    with pytest.raises(TaskError):application_image(n,'windows.chrome')


def test_tree_checks_dependencies_and_keeps_directory_leases(install):
    n,image,d=install;seen=[]
    def acl(handle,**kwargs):assert kwargs=={'protected_install':True};seen.append(handle)
    with protected_installation(n,image,d,acl=acl):
        assert image.parent/'version/engine.dll' in seen
        assert image.parent/'version' in n.held
    assert not n.held


@pytest.mark.parametrize('failure',['writable_dll','writable_ancestor','entries','directories','time','reparse'])
def test_unsafe_or_unbounded_tree_denied_and_leases_released(install,failure):
    n,image,d=install
    if failure=='reparse':
        # Fake native guard models reparse without requiring Windows symlink privilege.
        original=n.guarded
        @contextmanager
        def guarded(path):
            if path.name=='engine.dll':raise TaskError('REPARSE_DENIED','Sentetik reparse.',403)
            with original(path) as info:yield info
        n.guarded=guarded
    def acl(handle,**kwargs):
        if failure=='writable_dll' and handle.name=='engine.dll' or failure=='writable_ancestor' and handle==n.known_folder(d.root):
            raise TaskError('APP_STORE_UNAVAILABLE','Sentetik ACL write reddi.',403)
    options={}
    if failure=='entries':options['entries_limit']=0
    if failure=='directories':options['directory_limit']=0
    if failure=='time':options['seconds']=-1
    with pytest.raises(TaskError):
        with protected_installation(n,image,d,acl=acl,**options):pytest.fail('unsafe tree admitted')
    assert not n.held


def test_tree_does_not_mask_downstream_signer_failure(install):
    n,image,d=install
    with pytest.raises(TaskError) as e:
        with protected_installation(n,image,d,acl=lambda *args,**kwargs:None):
            raise TaskError('APP_SIGNATURE_INVALID','Synthetic signer failure.',403)
    assert e.value.code=='APP_SIGNATURE_INVALID'


def test_v2_missing_new_record_is_deny_and_first_mutation_upserts(tmp_path):
    store=AppPermissionStore(tmp_path,synthetic_guard)
    assert not store.read('windows.edge')['enabled'] and not store.path.exists()
    store.change(0,None)
    with sqlite3.connect(store.path) as db:assert db.execute('SELECT COUNT(*) FROM applications').fetchone()[0]==2
    identity=AppIdentity('C:/machine/edge.exe','a'*64,'b'*64,'Microsoft Corporation')
    store.change(1,identity,'windows.edge')
    assert store.read('windows.edge')['enabled'] and not store.read('windows.vscode')['enabled']
    with pytest.raises(TaskError):store.change(1,identity,'windows.vscode')
    store.change(2,None,'windows.edge')
    assert not store.read('windows.edge')['enabled']
    with sqlite3.connect(store.path) as db:assert db.execute('PRAGMA user_version').fetchone()[0]==2


def test_manifest_rotation_invalidates_existing_approval_and_receipt(managed,monkeypatch):
    m=managed
    m.verifier.policy_version=policy_manifest_version()
    r=m.verify('windows.notepad');old=m.version
    monkeypatch.setitem(NATIVE_APPLICATIONS,'windows.edge',replace(NATIVE_APPLICATIONS['windows.edge'],leaf_pins=()))
    m.verifier.policy_version=policy_manifest_version()
    assert m.version!=old
    with pytest.raises(TaskError):m.grant(r['receipt_id'],r['revision'])


@pytest.mark.parametrize('mask',[2,4,16,64,256,0x10000,0x40000,0x80000,0x10000000,0x40000000])
def test_conditional_or_object_write_permissions_never_ignored(mask):
    from nova.infrastructure.application_permission_store import readonly_extended_allow_ace
    assert not readonly_extended_allow_ace(9,32,mask)
    assert readonly_extended_allow_ace(9,32,0x1200a9)
    assert not readonly_extended_allow_ace(9,4,0x1200a9)
    assert not readonly_extended_allow_ace(99,32,0x1200a9)


def test_current_signer_policy_rechecked_at_actual_adapter_boundary(tmp_path,monkeypatch):
    from nova.application.application_permissions import AppPermissionService
    from nova.infrastructure.windows_tools import WindowsTools
    n=Native(tmp_path);image=n.known_folder('program_files_x86')/'Microsoft/Edge/Application/msedge.exe'
    image.parent.mkdir(parents=True);image.write_bytes(b'synthetic-edge')
    class Verifier:
        held=False;checks=0
        @property
        def policy_version(self):return policy_manifest_version()
        @contextmanager
        def locked(self,app,*,installation_kind=None):
            self.checks+=1
            if not NATIVE_APPLICATIONS[app].leaf_pins:raise TaskError('APP_SIGNATURE_INVALID','Removed signer.',403)
            self.held=True
            try:yield AppIdentity(str(image),hashlib.sha256(image.read_bytes()).hexdigest(),'b'*64,'Microsoft Corporation','machine','machine_edge_b',self.policy_version,'c'*64,None,False)
            finally:self.held=False
    verifier=Verifier()
    manager=AppPermissionService(AppPermissionStore(tmp_path,synthetic_guard),verifier,session_id='test',legacy_version='test')
    r=manager.verify('windows.edge');manager.grant(r['receipt_id'],r['revision'],'windows.edge')
    tools=WindowsTools(native=n);tools.app_permissions=manager
    with tools.verified_app('windows.edge') as verified:
        assert verified==image and verifier.held and manager.gate.locked()
    assert verifier.checks==3
    monkeypatch.setitem(NATIVE_APPLICATIONS,'windows.edge',replace(NATIVE_APPLICATIONS['windows.edge'],leaf_pins=()))
    with pytest.raises(TaskError) as failure:
        with tools.verified_app('windows.edge'):pytest.fail('removed signer executed')
    assert failure.value.code=='APP_REVALIDATION_REQUIRED'  # manifest removed: admission stops before native launch
    assert manager.state('windows.edge')['enabled']  # grant alone is not current authorization


@pytest.mark.parametrize('text,app',[("Edge'i aç.",'windows.edge'),("Microsoft Edge'i başlat.",'windows.edge'),
    ("VS Code'u aç.",'windows.vscode'),("Visual Studio Code'u açabilir misin?",'windows.vscode')])
def test_new_canonical_aliases(text,app):
    _,route,_=IntentRouter().resolve(text)
    assert route.kind=='tool_request' and route.arguments.app_id==app


@pytest.mark.parametrize('text',["Chrome'u aç",'Edge açma','onu aç','"VS Code aç" ne demek?'])
def test_no_substitution_or_negated_execution(text):
    _,route,_=IntentRouter().resolve(text)
    assert route.kind!='tool_request'


@pytest.mark.parametrize('text,app',[("Microsoft Edge'i başlat.",'windows.edge'),("VS Code'u aç.",'windows.vscode')])
def test_real_authenticated_text_and_chat_contract(tmp_path,text,app):
    from uuid import uuid4
    from fastapi.testclient import TestClient
    from nova.api.app import create_app
    from nova.infrastructure.config import Settings
    api=create_app(Settings('c'*64,43210,task_database=tmp_path/'tasks.sqlite3',budget_database=tmp_path/'budget.sqlite3'))
    with TestClient(api,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64}) as client:
        for endpoint,extra in [('text',{}),('chat',{'request_id':str(uuid4())})]:
            reply=client.post('/api/v1/'+endpoint,json={'text':text,**extra})
            assert reply.status_code==200
            assert reply.json()['routing']['arguments']=={'app_id':app}
            assert reply.json()['external_calls']==0
        assert api.state.tasks.service is None and not (tmp_path/'tasks.sqlite3').exists()


@pytest.mark.skipif(os.name!='nt',reason='Native Windows ACL')
def test_native_protected_acl_rejects_user_owned_temp_directory(tmp_path):
    from nova.infrastructure.windows_native import WindowsNative
    with WindowsNative().guarded(tmp_path) as info:
        check_acl(info.handle)
        with pytest.raises(TaskError):check_acl(info.handle,protected_install=True)
