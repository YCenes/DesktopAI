"""Synthetic multi-app migration/security integration; never launches Windows apps."""
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from nova.api.app import create_app
from nova.domain.router import IntentRouter
from nova.domain.tasks import TaskError, RegisteredAppArguments
from nova.application.application_permissions import AppPermissionService
from nova.application.tasks import TaskService
from nova.application.tools import ToolRegistry
from nova.infrastructure.application_permission_store import AppPermissionStore, store_error
from nova.infrastructure.config import Settings
from nova.infrastructure.windows_tools import WindowsTools
from nova.integrations.windows_app_identity import AppIdentity
from test_application_permissions import synthetic_guard
from test_windows_apps import NativeDouble, make_action


N='windows.notepad'
E='windows.explorer'


class Verifier:
    def __init__(self, root): self.root=root; self.calls=[]
    @contextmanager
    def locked(self, app_id):
        self.calls.append(app_id)
        image=self.root/('System32/notepad.exe' if app_id==N else 'explorer.exe')
        yield AppIdentity(str(image),hashlib.sha256(image.read_bytes()).hexdigest(),'b'*64,'Microsoft Corporation')


@pytest.fixture
def managed(tmp_path):
    (tmp_path/'System32').mkdir()
    (tmp_path/'System32/notepad.exe').write_bytes(b'notepad fake image')
    (tmp_path/'explorer.exe').write_bytes(b'explorer fake image')
    return AppPermissionService(AppPermissionStore(tmp_path,synthetic_guard),Verifier(tmp_path),session_id='fixture',legacy_version='fixture')


def grant(m, app):
    r=m.verify(app)
    return m.grant(r['receipt_id'],r['revision'],app)


def legacy(directory, enabled):
    path=directory/'application-permissions.sqlite3'
    identity=AppIdentity('C:/Windows/System32/notepad.exe','a'*64,'b'*64,'Microsoft Corporation')
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE policy (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, generation TEXT NOT NULL, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), pin TEXT, evidence TEXT, decided_at REAL NOT NULL)')
        db.execute('INSERT INTO policy VALUES (1,7,?,?,?,?,?)',(str(uuid4()),int(enabled),identity.sha256 if enabled else None,json.dumps(identity.public()) if enabled else None,123.0))
        db.execute('PRAGMA user_version=1')
    return path


@pytest.mark.parametrize('enabled',[True,False])
def test_migration_preserves_notepad_and_is_idempotent(tmp_path,enabled):
    path=legacy(tmp_path,enabled)
    store=AppPermissionStore(tmp_path,synthetic_guard)
    state=store.read(N); explorer=store.read(E)
    assert state['enabled']==enabled and state['revision']==7 and state['decided_at']==123
    assert state['pin']==('a'*64 if enabled else None)
    assert not explorer['enabled'] and explorer['pin'] is None
    assert explorer['revision']==7
    with sqlite3.connect(path) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0]==2
        assert db.execute('SELECT COUNT(*) FROM applications').fetchone()[0]==2
    assert AppPermissionStore(tmp_path,synthetic_guard).read(N)==state


def test_migration_failure_rolls_back_schema_and_data(tmp_path):
    path=legacy(tmp_path,True)
    class Failing(AppPermissionStore):
        @staticmethod
        def snapshot(db,app_id=N): raise store_error()
    with pytest.raises(TaskError): Failing(tmp_path,synthetic_guard).read()
    with sqlite3.connect(path) as db:
        assert db.execute('PRAGMA user_version').fetchone()[0]==1
        assert db.execute('SELECT enabled,pin,revision FROM policy').fetchone()==(1,'a'*64,7)
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()==[('policy',)]


def test_corrupt_legacy_is_not_migrated(tmp_path):
    path=legacy(tmp_path,True)
    with sqlite3.connect(path) as db: db.execute('UPDATE policy SET pin=NULL')
    with pytest.raises(TaskError): AppPermissionStore(tmp_path,synthetic_guard).read()
    with sqlite3.connect(path) as db: assert db.execute('PRAGMA user_version').fetchone()[0]==1


@pytest.mark.parametrize('source,target',[(N,E),(E,N)])
def test_cross_app_receipt_consumed_and_rejected(managed,source,target):
    m=managed;r=m.verify(source)
    with pytest.raises(TaskError) as e:m.grant(r['receipt_id'],r['revision'],target)
    assert e.value.code=='APP_RECEIPT_INVALID'
    with pytest.raises(TaskError):m.grant(r['receipt_id'],r['revision'],source)
    assert not m.store.path.exists()


def test_independent_pins_revoke_and_policy_invalidation(managed):
    m=managed
    assert all(not v['enabled'] for v in m.listing()['applications'])
    grant(m,N);old=m.version;grant(m,E)
    assert m.state(N)['pin']!=m.state(E)['pin'] and m.version!=old
    notepad_pin=m.state(N)['pin'];m.revoke(E,2)
    assert m.state(N)['enabled'] and m.state(N)['pin']==notepad_pin
    assert not m.state(E)['enabled'] and m.state(E)['pin'] is None
    with pytest.raises(TaskError):
        with m.execution(old,N):pytest.fail('old approval admitted')


def test_task_approval_and_guarded_explorer_handoff(managed,tmp_path):
    m=managed;windows=WindowsTools(native=NativeDouble(tmp_path));windows.app_permissions=m
    service=TaskService(tmp_path/'history.sqlite3',registry=ToolRegistry(windows))
    try:
        from dataclasses import replace
        action=replace(make_action(),arguments=RegisteredAppArguments(E))
        assert service.create(action)['error_code']=='APP_DISABLED'
        grant(m,E);action=replace(make_action(),arguments=RegisteredAppArguments(E))
        view=service.create(action)
        assert view['status']=='awaiting_approval' and windows.native.calls==[]
        done=service.respond(action.task_id,view['approval']['approval_id'],True)
        assert done['status']=='succeeded'
        assert done['result']['details']['completion']=='handoff_requested'
        assert windows.native.calls==[(tmp_path/'explorer.exe',None)]
        assert windows.roots=={} and not windows.config['enable_web_search']
        with pytest.raises(TaskError):
            with windows.verified_app(N,file_handler=True):pytest.fail('Explorer enabled file handler')
    finally:service.close()


def test_temporary_mode_cannot_launch_explorer(managed):
    grant(managed,E);managed.temporary=True
    assert not managed.view(E)['enabled'] and managed.view(E)['read_only']
    with pytest.raises(TaskError):
        with managed.execution(None,E):pytest.fail('temporary expansion')


def test_explorer_revoke_waits_for_actual_native_boundary(managed):
    m=managed;grant(m,N);grant(m,E)
    entered=threading.Event();release=threading.Event();started=threading.Event()
    def launch_section():
        with m.execution(m.version,E):
            entered.set();assert release.wait(3)
    def revoke():
        started.set();return m.revoke(E,2)
    with ThreadPoolExecutor(2) as pool:
        running=pool.submit(launch_section);assert entered.wait(1)
        stop=pool.submit(revoke);assert started.wait(1)
        # Admission closes before the already-entered launch boundary completes.
        assert m.revoking.wait(1)
        with pytest.raises(TaskError):
            with m.execution(None,E):pytest.fail('new launch while revoking')
        assert not stop.done()
        release.set();running.result();assert not stop.result()['enabled']
    assert m.state(N)['enabled']


def test_concurrent_grants_global_revision_cas(managed):
    m=managed
    a=m.verify(N);b=m.verify(E)
    def attempt(app,r):
        try:m.grant(r['receipt_id'],r['revision'],app);return 'granted'
        except TaskError:return 'denied'
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda pair:attempt(*pair),[(N,a),(E,b)]))
    assert results.count('granted')==1
    assert sum(m.state(app)['enabled'] for app in (N,E))==1


def test_production_resolver_checks_same_explorer_handle(monkeypatch,tmp_path):
    from types import SimpleNamespace
    import nova.integrations.windows_app_identity as module
    seen=[]
    class Native:
        def windows_directory(self):return tmp_path
        @contextmanager
        def guarded(self,path):
            assert path==tmp_path/'explorer.exe'
            seen.append('guard');yield SimpleNamespace(handle=777)
        def fingerprint(self,info):assert info.handle==777;return 'b'*64
    class Trust:
        def verify(self,handle,path):
            assert handle==777 and path==tmp_path/'explorer.exe'
            seen.append('signature');return 'Microsoft Corporation'
    def digest(handle):assert handle==777;seen.append('hash');return 'a'*64
    monkeypatch.setattr(module,'hash_handle',digest)
    with module.WindowsAppVerifier(Native(),Trust()).locked(E) as identity:
        assert identity.sha256=='a'*64 and identity.path==str(tmp_path/'explorer.exe')
    assert seen==['guard','hash','signature']


def test_unknown_or_missing_application_row_denied(managed):
    m=managed;grant(m,N)
    with sqlite3.connect(m.store.path) as db:db.execute("DELETE FROM applications WHERE app_id=?",(E,))
    with pytest.raises(TaskError):m.store.read(N)


@pytest.mark.parametrize('text,kind',[
    ("Dosya Gezgini'ni aç.",'tool_request'),
    ("Windows Gezgini'ni aç.",'tool_request'),
    ("Dosya Gezgini'ni açabilir misin?",'tool_request'),
    ('File Explorer aç','tool_request'),
    ('Explorer açma','conversation'),
    ('"Dosya Gezgini aç" ne demek?','conversation'),
    ('onu aç','clarification'),
    ('Internet Explorer aç','unsupported'),
    ('Chrome aç','unsupported'),
])
def test_canonical_explorer_route(text,kind):
    result,decision,_=IntentRouter().resolve(text)
    assert decision.kind==kind
    if kind=='tool_request': assert decision.arguments.app_id==E
    else: assert result.action is None


def test_real_api_explorer_contract_and_no_task_before_user_submission(tmp_path):
    app=create_app(Settings('a'*64,43210,task_database=tmp_path/'history.sqlite3',budget_database=tmp_path/'budget.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'a'*64}) as client:
        for endpoint,extra in [('/text',{}),('/chat',{'request_id':str(uuid4())})]:
            reply=client.post('/api/v1'+endpoint,json={'text':'Dosya Gezgini aç',**extra})
            assert reply.status_code==200
            assert reply.json()['routing']['arguments']=={'app_id':E}
            assert reply.json()['external_calls']==0
        assert app.state.tasks.service is None
