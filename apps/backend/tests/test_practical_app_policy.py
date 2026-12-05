"""Policy B/C security tests; synthetic files only, no launch or user store."""
from contextlib import contextmanager
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
import ctypes as c
import os
import sqlite3
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from nova.domain.tasks import TaskError
from nova.domain.application_identity import identity_for_app
from nova.infrastructure.application_registry import application_image,installation_definition
from nova.infrastructure.protected_installation import protected_installation,user_installation
from nova.infrastructure.application_permission_store import AppPermissionStore,check_acl
from nova.application.application_permissions import AppPermissionService
from nova.integrations.windows_app_identity import AppIdentity
from nova.api.application_permission_schemas import AppPermissionView,GrantApp,VerifyInstallation
from test_application_permissions import synthetic_guard
from test_win32_applications import install,Native


def user_identity(**changes):
    return replace(AppIdentity('C:/synthetic/Local/Programs/Microsoft VS Code/Code.exe','a'*64,'b'*64,
        'Microsoft Corporation','user','user_vscode_c','c'*64,'d'*64,'S-1-5-21-1-2-3-1001',False),**changes)


class Verifier:
    policy_version='c'*64
    def __init__(self):self.identity=user_identity();self.calls=[]
    @contextmanager
    def locked(self,app,*,installation_kind=None):
        self.calls.append((app,installation_kind))
        yield self.identity


@pytest.fixture
def manager(tmp_path):
    return AppPermissionService(AppPermissionStore(tmp_path,synthetic_guard),Verifier(),session_id='synthetic',legacy_version='test')


def grant_user(m):
    r=m.verify('windows.vscode','user')
    return m.grant(r['receipt_id'],r['revision'],'windows.vscode',True)


def test_user_risk_ack_is_separate_explicit_single_use_and_persistent(manager):
    m=manager;r=m.verify('windows.vscode','user')
    assert not m.store.path.exists() and not r['state']['enabled']
    with pytest.raises(TaskError) as e:m.grant(r['receipt_id'],0,'windows.vscode')
    assert e.value.code=='APP_RISK_ACK_REQUIRED' and not m.store.path.exists()
    with pytest.raises(TaskError):m.grant(r['receipt_id'],0,'windows.vscode',True)
    view=grant_user(m)
    assert view['enabled'] and view['verification']['risk_acknowledged'] is True
    with sqlite3.connect(m.store.path) as db:assert db.execute('PRAGMA user_version').fetchone()[0]==2
    restored=AppPermissionService(AppPermissionStore(m.store.path.parent,synthetic_guard),Verifier(),session_id='next',legacy_version='test')
    with restored.execution(None,'windows.vscode') as state:assert state['evidence']['risk_acknowledged']
    assert not restored.state('windows.edge')['enabled'] and not restored.state('windows.notepad')['enabled']


@pytest.mark.parametrize('patch',[
    {'installation_kind':'machine','trust_policy':'machine_vscode_a','user_sid':None},
    {'sha256':'e'*64},{'identity':'e'*64},{'signer_sha256':'e'*64},
    {'policy_version':'e'*64},{'user_sid':'S-1-5-21-9-8-7-1001'},
    {'path':'C:/synthetic/other/Code.exe'},
])
def test_grant_reverifies_all_installation_bindings(manager,patch):
    r=manager.verify('windows.vscode','user')
    manager.verifier.identity=user_identity(**patch)
    with pytest.raises(TaskError) as e:manager.grant(r['receipt_id'],0,'windows.vscode',True)
    assert e.value.code=='APP_IDENTITY_CHANGED' and not manager.store.path.exists()


def test_wrong_kind_and_cross_application_receipts_denied(manager):
    with pytest.raises(TaskError):manager.verify('windows.vscode','machine')
    r=manager.verify('windows.vscode','user')
    with pytest.raises(TaskError):manager.grant(r['receipt_id'],0,'windows.edge',True)
    assert not manager.store.path.exists()


def test_policy_change_does_not_migrate_grant_or_revive_old_approval(manager):
    grant_user(manager);old=manager.version
    manager.verifier.policy_version='e'*64
    assert manager.view('windows.vscode')['error_code']=='APP_REVALIDATION_REQUIRED'
    with pytest.raises(TaskError) as e:
        with manager.execution(old,'windows.vscode'):pytest.fail('stale policy executed')
    assert e.value.code=='APP_REVALIDATION_REQUIRED'
    # Original record is preserved, never silently repinned.
    assert manager.store.read('windows.vscode')['evidence']['policy_version']=='c'*64


def test_revoke_and_regrant_never_revives_old_approval(manager):
    grant_user(manager);old=manager.version
    manager.revoke('windows.vscode',1)
    with pytest.raises(TaskError):
        with manager.execution(None,'windows.vscode'):pytest.fail('revoked')
    grant_user(manager)
    with pytest.raises(TaskError) as e:
        with manager.execution(old,'windows.vscode'):pytest.fail('old approval')
    assert e.value.code=='APPROVAL_POLICY_CHANGED'


@pytest.mark.parametrize('patch',[{'installation_kind':'machine','trust_policy':'machine_vscode_a','user_sid':None},
    {'sha256':'e'*64},{'identity':'e'*64},{'signer_sha256':'e'*64},{'user_sid':'S-1-5-21-9-8-7-1001'}])
def test_actual_adapter_rechecks_installation_without_new_launch(manager,patch):
    from nova.infrastructure.windows_tools import WindowsTools
    grant_user(manager);tools=WindowsTools();tools.app_permissions=manager
    with tools.verified_app('windows.vscode') as path:assert str(path)==str(__import__('pathlib').Path(user_identity().path))
    assert manager.verifier.calls[-1]==('windows.vscode','user')
    manager.verifier.identity=user_identity(**patch)
    with pytest.raises(TaskError) as e:
        with tools.verified_app('windows.vscode'):pytest.fail('changed native identity')
    assert e.value.code=='APP_IDENTITY_CHANGED'


def test_legacy_win32_grant_preserved_but_requires_explicit_revalidation(manager):
    manager.store.change(0,AppIdentity('C:/old/Code.exe','a'*64,'b'*64,'Microsoft Corporation'),'windows.vscode')
    assert manager.store.read('windows.vscode')['enabled']
    assert not manager.view('windows.vscode')['enabled']
    with pytest.raises(TaskError):
        with manager.execution(None,'windows.vscode'):pytest.fail('legacy grant migrated')


@pytest.mark.parametrize('bad',[{'installation_kind':'zip'},{'trust_policy':'machine_edge_b'},
    {'user_sid':None},{'risk_acknowledged':1},{'signer_sha256':'untrusted'},{'path':'x'*241}])
def test_closed_metadata_contract(manager,bad):
    identity={**user_identity().public(),**bad}
    assert not identity_for_app(identity,'windows.vscode')
    raw={**manager.view('windows.vscode'),'verification':identity,'identity_status':'verified'}
    with pytest.raises(ValidationError):AppPermissionView.model_validate(raw)


def test_strict_api_risk_type_and_explicit_null_machine_sid(manager):
    with pytest.raises(ValidationError):GrantApp.model_validate({'app_id':'windows.vscode','receipt_id':'00000000-0000-0000-0000-000000000001','revision':0,'risk_acknowledged':'yes'})
    with pytest.raises(ValidationError):VerifyInstallation.model_validate({'app_id':'windows.vscode','installation_kind':'zip'})
    identity=user_identity(installation_kind='machine',trust_policy='machine_vscode_a',user_sid=None).public()
    raw={**manager.view('windows.vscode'),'verification':identity,'identity_status':'verified'}
    assert AppPermissionView.model_validate(raw).model_dump()['verification']==identity
    del identity['user_sid']
    with pytest.raises(ValidationError):AppPermissionView.model_validate(raw)


def test_canonical_user_only_no_arbitrary_zip_or_silent_fallback(tmp_path):
    n=Native(tmp_path);image=n.known_folder('local_app_data')/'Programs/Microsoft VS Code/Code.exe'
    image.parent.mkdir(parents=True);image.write_bytes(b'synthetic')
    assert application_image(n,'windows.vscode','user')==image
    d=installation_definition('windows.vscode','user')
    with user_installation(n,image,d,acl=lambda *a,**k:None):assert image in n.held
    with pytest.raises(TaskError):application_image(n,'windows.vscode','machine')
    for arbitrary in (tmp_path/'Code.exe',tmp_path/'ZIP/Code.exe'):
        with pytest.raises(TaskError):
            with user_installation(n,arbitrary,d):pytest.fail('arbitrary path admitted')
    with pytest.raises(TaskError):installation_definition('windows.edge','user')
    assert not n.held


@pytest.mark.parametrize('content',[None,b'metrics',b'MZ executable'])
def test_setup_metrics_is_validated_data_role_not_skipped(install,content):
    n,image,d=install;p=image.parent/'SetupMetrics';p.mkdir();seen=[]
    if content is not None:(p/'sample.pma').write_bytes(content)
    def acl(handle,**kwargs):seen.append((handle,kwargs))
    if content and content.startswith(b'MZ'):
        with pytest.raises(TaskError):
            with protected_installation(n,image,d,acl=acl):pytest.fail('code in data')
    else:
        with protected_installation(n,image,d,acl=acl):
            assert (p,{'protected_install':True,'metrics_data':True}) in seen
            assert (image,{'protected_install':True}) in seen
    assert not n.held


@pytest.mark.parametrize('violation',['exe','nested','reparse','acl'])
def test_setup_metrics_boundary_changes_fail_closed(install,violation):
    n,image,d=install;p=image.parent/'SetupMetrics';p.mkdir()
    if violation=='exe':(p/'payload.dll').write_bytes(b'code')
    if violation=='nested':(p/'nested').mkdir()
    original=n.guarded
    @contextmanager
    def guarded(path):
        if violation=='reparse' and path==p:raise TaskError('REPARSE_DENIED','synthetic',403)
        with original(path) as info:yield info
    n.guarded=guarded
    def acl(handle,**kwargs):
        if violation=='acl' and handle==p:raise TaskError('APP_STORE_UNAVAILABLE','synthetic',403)
    with pytest.raises(TaskError):
        with protected_installation(n,image,d,acl=acl):pytest.fail('boundary ignored')
    assert not n.held


class Function:
    def __init__(self,call):self.call=call
    def __call__(self,*args):return self.call(*args)


@pytest.mark.parametrize('principal', ['S-1-5-11','S-1-3-0'])
@pytest.mark.parametrize('flags,mask,accepted',[(3,0x1200c9,True),(0,0x120089,True),(3,0x1200cb,False),
    (3,0x1200cd,False),(3,0x1300c9,False),(3,0x1600c9,False),(3,0x1a00c9,False),(3,0x10000000,False),
    (11,0x1200c9,False),(4,0x1200c9,False),(11,0x10000000,False),(27,0x10000000,False)])
def test_native_acl_parser_accepts_only_reviewed_metrics_rights(monkeypatch,principal,flags,mask,accepted):
    # Exercise the actual ACE parser against synthetic native security records.
    acl=(c.c_ushort*4)(2,8,1,0);ace=c.create_string_buffer(32)
    c.cast(ace,c.POINTER(c.c_ubyte))[1]=flags
    c.cast(ace,c.POINTER(c.c_uint32))[1]=mask
    def security(handle,kind,flags,owner,group,dacl,sacl,descriptor):
        owner._obj.value=1;dacl._obj.value=c.addressof(acl);descriptor._obj.value=3;return 0
    def sid(pointer,out):
        value=pointer.value if hasattr(pointer,'value') else pointer
        out._obj.value={1:'S-1-5-32-544',2:'S-1-5-21-1-2-3-1001',c.addressof(ace)+8:principal}[value];return True
    def tokeninfo(token,kind,data,size,needed):
        needed._obj.value=c.sizeof(c.c_void_p)
        if data is not None:c.cast(data,c.POINTER(c.c_void_p))[0]=2
        return data is not None
    def getace(data,index,out):out._obj.value=c.addressof(ace);return True
    def opentoken(process,access,out):out._obj.value=4;return True
    adv=SimpleNamespace(**{k:Function(v) for k,v in dict(GetSecurityInfo=security,ConvertSidToStringSidW=sid,
        GetAce=getace,OpenProcessToken=opentoken,GetTokenInformation=tokeninfo).items()})
    kernel=SimpleNamespace(**{k:Function(v) for k,v in dict(GetCurrentProcess=lambda:5,LocalFree=lambda _:None,CloseHandle=lambda _:True).items()})
    monkeypatch.setattr(c,'WinDLL',lambda name,**kwargs:adv if name.startswith('advapi') else kernel,raising=False)
    if principal=='S-1-3-0':accepted=flags==27 and mask==0x10000000 or not mask & 0x500d0156
    if accepted:check_acl(777,protected_install=True,metrics_data=True)
    else:
        with pytest.raises(TaskError):check_acl(777,protected_install=True,metrics_data=True)
    if mask & 0x500d0156 and not flags & 8:
        with pytest.raises(TaskError):check_acl(777,protected_install=True)  # strict A unchanged
    else:check_acl(777,protected_install=True)


@pytest.mark.skipif(os.name!='nt',reason='Native Windows file leases')
def test_native_child_fast_path_requires_retained_same_thread_parent(tmp_path):
    from nova.infrastructure.windows_native import WindowsNative
    n=WindowsNative();leaf=tmp_path/'synthetic.txt';leaf.write_text('test')
    def child():
        with n.guarded_child(leaf) as info:return info.attributes
    with pytest.raises(TaskError):child()
    with n.guarded(tmp_path):
        assert not child() & 0x10
        with ThreadPoolExecutor(1) as pool:
            with pytest.raises(TaskError):pool.submit(child).result()
    with pytest.raises(TaskError):child()
