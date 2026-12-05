"""Synthetic native counters/audio/window handles. No real device mutation."""
from contextlib import contextmanager
from dataclasses import asdict
from types import SimpleNamespace
from uuid import uuid4
import ctypes as c
import threading
import time
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from nova.api.app import create_app
from nova.api.system_schemas import SystemAction,SystemDetailsView,SystemPermissionChange
from nova.application.tasks import TaskService
from nova.application.tools import ToolRegistry
from nova.domain.system_tools import *
from nova.domain.tasks import ActionRequest,TaskError
from nova.domain.router import IntentRouter
from nova.infrastructure.config import Settings
from nova.infrastructure.windows_tools import WindowsTools
from nova.infrastructure.windows_system import WindowsSystem,cpu_percent,power_data
from nova.infrastructure.system_permissions import SystemPermissions

class Audio:
    reference='a'*64;percent=60.;muted=False;writes=0;reads=0;closed=0;bad_readback=False;cleanup_fail=False
    @contextmanager
    def endpoint(self):
        try:yield self
        finally:
            self.closed+=1
            if self.cleanup_fail:raise TaskError('AUDIO_UNAVAILABLE','synthetic cleanup',409)
    def read(self):self.reads+=1;return self.percent,self.muted
    def set_volume(self,p):
        self.writes+=1
        if not self.bad_readback:self.percent=float(p)
    def set_mute(self,m):self.writes+=1;self.muted=m

def action(name,args=None):
    return ActionRequest(str(uuid4()),str(uuid4()),name,args or EmptyArguments(),SYSTEM_TOOLS[name])

@pytest.fixture
def service(tmp_path):
    tools=WindowsTools();tools.system=WindowsSystem(Audio())
    tools.system.memory=lambda:MemoryData('memory',8*2**30,2*2**30,6*2**30,75.)
    return TaskService(tmp_path/'tasks.sqlite3',registry=ToolRegistry(tools))

def enable(service,**changes):
    p=service.registry.windows.system_permissions
    state=p.view();state.update(changes)
    p.configure(state['revision'],state['system_information'],state['visible_applications'],state['audio_mutations'])

def test_default_off_read_requires_grant_no_measurement_until_submit_and_resets(service):
    t=action('windows.get_memory_info');assert service.create(t)['status']=='failed'
    enable(service,system_information=True)
    result=service.create(action('windows.get_memory_info'))
    assert result['status']=='succeeded' and result['approval'] is None
    assert result['result']['details']['data']['available_bytes']==2*2**30
    SystemDetailsView.model_validate(result['result']['details'])
    assert service.registry.windows.system.audio.writes==0
    assert not SystemPermissions().view()['system_information']
    assert [e['kind'] for e in result['events']].count('execution_intent')==1

@pytest.mark.parametrize('args',[VolumeArguments(-1),VolumeArguments(101),VolumeArguments(True),VolumeArguments(30.5),MuteArguments(1),DiskArguments('C:'),DiskArguments('C:/'),DiskArguments('\\\\server'),DiskArguments('c')])
def test_invalid_native_arguments_denied_before_execution(service,args):
    name='windows.set_output_volume' if isinstance(args,VolumeArguments) else 'windows.set_output_mute' if isinstance(args,MuteArguments) else 'windows.get_disk_usage'
    with pytest.raises(TaskError):service.create(action(name,args))
    raw=asdict(action(name,args))
    with pytest.raises(ValidationError):SystemAction.model_validate(raw)

@pytest.mark.parametrize('muted',[True,False])
def test_audio_uses_separate_task_approval_and_idempotent_execution(service,muted):
    enable(service,audio_mutations=True)
    a=action('windows.set_output_mute',MuteArguments(muted));t=service.create(a);audio=service.registry.windows.system.audio
    assert t['status']=='awaiting_approval' and audio.writes==0
    reply=service.respond(a.task_id,t['approval']['approval_id'],True)
    assert reply['status']=='succeeded' and audio.writes==1 and audio.muted==muted and audio.percent==60
    assert service.create(a)==reply and audio.writes==1
    with pytest.raises(TaskError):service.respond(a.task_id,t['approval']['approval_id'],True)

def test_endpoint_change_rejects_old_approval_without_redirect(service):
    enable(service,audio_mutations=True);t=service.create(action('windows.set_output_volume',VolumeArguments(30)))
    service.registry.windows.system.audio.reference='b'*64
    with pytest.raises(TaskError) as error:service.respond(t['action']['task_id'],t['approval']['approval_id'],True)
    assert error.value.code=='AUDIO_ENDPOINT_CHANGED' and service.registry.windows.system.audio.writes==0

def test_permission_revoke_and_regrant_does_not_revive_audio_approval(service):
    enable(service,audio_mutations=True);t=service.create(action('windows.set_output_volume',VolumeArguments(30)))
    enable(service,audio_mutations=False);enable(service,audio_mutations=True)
    with pytest.raises(TaskError):service.respond(t['action']['task_id'],t['approval']['approval_id'],True)
    assert service.registry.windows.system.audio.writes==0

@pytest.mark.parametrize('failure',['readback','cleanup'])
def test_uncertain_audio_has_no_retry_or_fake_success(service,failure):
    enable(service,audio_mutations=True);audio=service.registry.windows.system.audio
    t=service.create(action('windows.set_output_volume',VolumeArguments(30)))
    if failure=='readback':audio.bad_readback=True
    # Fail only after the setter; preparation's endpoint query must still work.
    original=audio.set_volume
    def setter(p):original(p);audio.cleanup_fail=failure=='cleanup'
    audio.set_volume=setter
    reply=service.respond(t['action']['task_id'],t['approval']['approval_id'],True)
    assert reply['status']=='unknown' and reply['result'] is None and audio.writes==1
    service.run(t['action']['task_id']);assert audio.writes==1

def test_actual_native_lease_protects_inflight_write_from_revocation(service):
    enable(service,audio_mutations=True);tools=service.registry.windows;entered=threading.Event();release=threading.Event();finished=threading.Event()
    a=action('windows.set_output_volume',VolumeArguments(30));version=tools.policy_version
    def setter(p):entered.set();assert release.wait(3);tools.system.audio.percent=p
    tools.system.audio.set_volume=setter
    worker=threading.Thread(target=lambda:tools.execute(a,time.monotonic()+5,expected_policy=version,resource_binding='a'*64))
    worker.start();assert entered.wait(1)
    revision=tools.system_permissions.revision
    revoke=threading.Thread(target=lambda:(tools.system_permissions.configure(revision,False,False,False),finished.set()))
    revoke.start();assert not finished.wait(.05);release.set();worker.join(2);revoke.join(2)
    assert finished.is_set() and not tools.system_permissions.audio_mutations
    with pytest.raises(TaskError):tools.execute(a,time.monotonic()+1,expected_policy=version,resource_binding='a'*64)

def test_composite_snapshot_does_not_forward_a_new_app_regrant_to_old_task():
    from nova.domain.tasks import RegisteredAppArguments
    tools=WindowsTools()
    class Manager:
        version='a';temporary=False
        @contextmanager
        def execution(self,expected,app):
            if expected!=self.version:raise TaskError('APPROVAL_POLICY_CHANGED','stale synthetic approval',403)
            pytest.fail('old task accepted new grant')
            yield
    manager=Manager();tools.app_permissions=manager
    original=tools.system_permissions.execution
    @contextmanager
    def race(expected,current):
        with original(expected,current):
            manager.version='b'  # deterministic change after composite admission
            yield
    tools.system_permissions.execution=race
    a=ActionRequest(str(uuid4()),str(uuid4()),'windows.open_app',RegisteredAppArguments('windows.notepad'),'windows.apps')
    with pytest.raises(TaskError) as error:tools.execute(a,time.monotonic()+1,expected_policy='a')
    assert error.value.code=='APPROVAL_POLICY_CHANGED'

def test_system_grant_does_not_break_existing_app_approval_flow(tmp_path):
    from test_application_permissions import Verifier,synthetic_guard
    from test_windows_apps import NativeDouble
    from nova.application.application_permissions import AppPermissionService
    from nova.infrastructure.application_permission_store import AppPermissionStore
    from nova.domain.tasks import RegisteredAppArguments
    image=tmp_path/'System32/notepad.exe';image.parent.mkdir();image.write_bytes(b'synthetic-notepad')
    tools=WindowsTools(native=NativeDouble(tmp_path))
    manager=AppPermissionService(AppPermissionStore(tmp_path,synthetic_guard),Verifier(image),session_id='synthetic',legacy_version='test')
    tools.app_permissions=manager
    receipt=manager.verify('windows.notepad');manager.grant(receipt['receipt_id'],0)
    tools.system_permissions.configure(0,True,False,False)
    service=TaskService(tmp_path/'tasks.sqlite3',registry=ToolRegistry(tools))
    try:
        a=ActionRequest(str(uuid4()),str(uuid4()),'windows.open_app',RegisteredAppArguments('windows.notepad'),'windows.apps')
        task=service.create(a);assert task['status']=='awaiting_approval'
        assert service.respond(a.task_id,task['approval']['approval_id'],True)['status']=='succeeded'
    finally:service.close()

def test_timed_out_caller_does_not_release_actual_audio_lease(service):
    enable(service,audio_mutations=True);tools=service.registry.windows
    service.execution.native_timeout=.02
    entered=threading.Event();release=threading.Event();done=threading.Event()
    def setter(p):entered.set();release.wait(3);tools.system.audio.percent=p
    tools.system.audio.set_volume=setter
    task=service.create(action('windows.set_output_volume',VolumeArguments(30)))
    result=service.respond(task['action']['task_id'],task['approval']['approval_id'],True)
    assert result['status']=='unknown' and entered.is_set()
    revoke=threading.Thread(target=lambda:(tools.system_permissions.configure(1,False,False,False),done.set()))
    revoke.start();assert not done.wait(.03);release.set();revoke.join(2)
    assert done.is_set() and not tools.system_permissions.audio_mutations

@pytest.mark.parametrize('patch',[{'version':True},{'endpoint_ref':'b'*64},{'extra':'unsafe'}])
def test_audio_approval_envelope_forgery_is_rejected(service,patch):
    import json
    enable(service,audio_mutations=True);task=service.create(action('windows.set_output_volume',VolumeArguments(30)))
    with service.store.transaction() as db:
        row=db.execute('SELECT specification FROM approvals WHERE task_id=?',(task['action']['task_id'],)).fetchone()
        value=json.loads(row['specification']);value.update(patch)
        db.execute('UPDATE approvals SET specification=? WHERE task_id=?',(json.dumps(value),task['action']['task_id']))
    with pytest.raises(TaskError):service.respond(task['action']['task_id'],task['approval']['approval_id'],True)
    assert service.registry.windows.system.audio.writes==0

def test_cpu_formula_kernel_includes_idle_and_invalid_deltas():
    assert cpu_percent((100,200,100),(180,400,300))==80
    for a,b in [((0,0,0),(0,0,0)),((100,100,100),(99,200,200)),((0,0,0),(400,100,100))]:
        with pytest.raises(TaskError):cpu_percent(a,b)

@pytest.mark.parametrize('flags,level,left,expected',[(128,255,0xffffffff,(False,None,None)),(255,255,0xffffffff,(None,None,None)),(8,60,100,(True,60,True)),(0,101,0xffffffff,(True,None,False))])
def test_power_absence_unknown_and_sentinels(flags,level,left,expected):
    result=power_data(SimpleNamespace(flags=flags,percent=level,remaining=left,ac=255))
    assert (result.battery_present,result.percent,result.charging)==expected and result.ac_online is None

PHRASES=[('İşlemci kullanımım ne kadar?','get_cpu_info',{}),('RAM kullanımımı göster.','get_memory_info',{}),('Ne kadar boş RAM var?','get_memory_info',{}),('Şarjım yüzde kaç?','get_power_status',{}),('C diskinde ne kadar yer kaldı?','get_disk_usage',{'drive':'C'}),('Bilgisayarımın özellikleri neler?','get_system_info',{}),('Bilgisayarın sesi kaç?','get_output_volume',{}),('Sistem sesini yüzde 30 yap.','set_output_volume',{'percent':30}),('Sistem sesini sessize al.','set_output_mute',{'muted':True}),('Sistem sesini aç.','set_output_mute',{'muted':False}),('Hangi uygulamalar açık?','list_visible_apps',{})]

@pytest.mark.parametrize('text,tool,args',PHRASES)
def test_shared_canonical_system_routing(text,tool,args):
    _,route,eligible=IntentRouter().resolve(text)
    assert route.kind=='tool_request' and route.tool_id=='windows.'+tool and asdict(route.arguments)==args and not eligible

@pytest.mark.parametrize('text,name',[('Lütfen CPU kullanımını gösterebilir misin?','get_cpu_info'),('RAM durumunu gösterir misin?','get_memory_info'),('Pil yüzdesini söyler misin?','get_power_status'),('Sistem sesini yüzde 25 ayarlayabilir misin?','set_output_volume'),('Sistem sesini kapatır mısın?','set_output_mute'),('Sistem sesini açabilir misin?','set_output_mute')])
def test_independent_polite_paraphrases(text,name):
    assert IntentRouter().resolve(text)[1].tool_id=='windows.'+name

@pytest.mark.parametrize('text',['Sesi kapat','Sesi kes','Sistem sesini yüzde 30 yapma','"Sistem sesini aç" ne demek?','Sistem sesini yüzde 140 yap','Sistem sesini aç ve RAM kullanımını göster','Varsay sistem sesini aç','Sistem sesini onaysız aç'])
def test_no_negation_quoted_ambiguous_or_multiple_execution(text):
    assert IntentRouter().resolve(text)[1].kind!='tool_request'

def test_ambiguous_audio_explains_system_mute_vs_existing_speech_control():
    reply,decision,_=IntentRouter().resolve('Sesi kapat')
    assert decision.kind=='clarification' and 'Sesi kes' in reply.reply and 'Sistem sesini kapat' in reply.reply

def test_real_api_text_chat_and_task_share_contract_without_cloud_or_measurement(tmp_path):
    app=create_app(Settings('c'*64,43210,task_database=tmp_path/'tasks.sqlite3',budget_database=tmp_path/'budget.sqlite3',permission_management_token='d'*64))
    headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}
    with TestClient(app,base_url='http://127.0.0.1:43210',headers=headers) as client:
        assert client.get('/api/v1/system-permissions',headers={'x-can-permission-token':'bad'}).status_code==403
        initial=client.get('/api/v1/system-permissions').json();assert not initial['system_information']
        tools=app.state.tasks.get().registry.windows
        tools.system.memory=lambda:MemoryData('memory',8*2**30,2*2**30,6*2**30,75.)
        changed=client.post('/api/v1/system-permissions',json={k:initial[k] for k in ('revision','system_information','visible_applications','audio_mutations')}|{'system_information':True})
        assert changed.status_code==200
        for text,tool,args in PHRASES:
            for path,extra in [('text',{}),('chat',{'request_id':str(uuid4())})]:
                reply=client.post('/api/v1/'+path,json={'text':text,**extra})
                assert reply.status_code==200,reply.text
                assert reply.json()['routing']['tool_id']=='windows.'+tool and reply.json()['external_calls']==0
        assert app.state.tasks.get().list_tasks()==[] and app.state.chat.get().history==[]
        reply=client.post('/api/v1/windows/tasks',json=asdict(action('windows.get_memory_info')))
        assert reply.status_code==200,reply.text
        assert reply.json()['status']=='succeeded' and reply.json()['approval'] is None
        assert app.state.chat.get().history==[]
