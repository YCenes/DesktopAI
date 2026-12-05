"""Deterministic orchestration; no hardware, cloud, microphone or speaker."""
from contextlib import closing
import copy
import json
import sqlite3
import threading
import time
from uuid import uuid4
import pytest
from nova.application.tasks import TaskService
from nova.application.tools import ToolRegistry
from nova.domain.tasks import TaskError
from nova.domain.plans import validate_spec,goal_request
from nova.domain.system_tools import CpuData,MemoryData,PowerData,DiskData,AppsData,AppName
from nova.infrastructure.windows_tools import WindowsTools
from nova.api.plan_schemas import PlanView

A='Bilgisayarımın durumunu kontrol et.'
B='Bilgisayarımın performansını kontrol et ve bana öneriler ver.'
C="RAM kullanımım yüzde 80'in üzerindeyse açık uygulamaları göster."

def fake_service(path,level=85):
    tools=WindowsTools();calls=[]
    original=tools.system.measure
    def measured(tool,args,deadline,*a,**kw):
        from nova.domain.tasks import ExecutionResult
        from nova.domain.system_tools import SystemDetails
        key=next(k for k,v in __import__('nova.domain.plans',fromlist=['TOOLS']).TOOLS.items() if v==tool)
        calls.append(key)
        data={'cpu':CpuData('cpu','x64',4,2,25.,500.,'machine'),
              'power':PowerData('power',False,True,None,None,None)}
        if key in data:return ExecutionResult('succeeded','Synthetic local measurement.',False,SystemDetails('system_snapshot',1000,1.,'available',None,data[key]))
        calls.pop()
        return original(tool,args,deadline,*a,**kw)
    tools.system.measure=measured
    tools.system.memory=lambda:(calls.append('memory') or MemoryData('memory',10000,10000-level*100,level*100,float(level)))
    tools.system.disk=lambda drive:(calls.append('disk') or DiskData('disk',drive,10000,5000,5000))
    tools.system.apps=lambda deadline:(calls.append('apps') or AppsData('apps',(AppName('synthetic.exe'),),0,False))
    s=TaskService(path,registry=ToolRegistry(tools));return s,calls

def grant(s,apps=True):s.registry.windows.system_permissions.configure(0,True,apps,False)

def wait(s,pid):
    s.plans.thread.join(4)
    assert not s.plans.thread.is_alive()
    v=s.plans.view(pid);PlanView.model_validate(v);return v

@pytest.mark.parametrize('goal,drive,expected',[(A,'D',['cpu','memory','power','disk']),(B,None,['cpu','memory','apps']),(C,None,['memory','apps'])])
def test_real_graph_plans_and_no_preview_execution(tmp_path,goal,drive,expected):
    s,calls=fake_service(tmp_path/'db');grant(s)
    try:
        p=s.plans.prepare(goal,drive);assert calls==[] and s.list_tasks()==[]
        s.plans.submit(p['spec']['plan_id'],0);v=wait(s,p['spec']['plan_id'])
        assert v['status']=='completed',v
        assert calls==expected
        assert len(s.list_tasks())==len(expected)
        assert all(t['approval'] is None and t['status']=='succeeded' for t in s.list_tasks())
        assert s.plans.submit(p['spec']['plan_id'],0)['status']=='completed'
        assert calls==expected
    finally:s.close()

@pytest.mark.parametrize('level,expected',[(79,False),(80,False),(81,True)])
def test_condition_boundary_without_apps_permission_when_skipped(tmp_path,level,expected):
    s,calls=fake_service(tmp_path/'db',level);grant(s,apps=False)
    try:
        p=s.plans.prepare(C);s.plans.submit(p['spec']['plan_id'],0);v=wait(s,p['spec']['plan_id'])
        assert calls==['memory']
        assert v['status']==('partially_completed' if expected else 'completed')
        assert v['steps'][1]['status']==('failed' if expected else 'skipped')
        assert (v['steps'][1]['child'] is None)==(not expected)
    finally:s.close()

@pytest.mark.parametrize('text',["Bilgisayarımın durumunu kontrol etme.",'"Bilgisayarımın durumunu kontrol et."',"Edge'i aç ve sistem sesini yüzde 30 yap.","RAM kullanımım yüzde 101'in üzerindeyse açık uygulamaları göster."])
def test_unsupported_goal_safety(text):assert goal_request(text) is None

@pytest.mark.parametrize('mutation',['tool','cycle','forward','duplicate','many','condition','bool'])
def test_strict_plan_validation(tmp_path,mutation):
    s,_=fake_service(tmp_path/'db')
    try:
        spec=copy.deepcopy(s.plans.prepare(C)['spec'])
        if mutation=='tool':spec['steps'][1]['tool_id']='windows.set_output_volume'
        if mutation=='cycle':spec['steps'][0]['depends_on']=['apps']
        if mutation=='forward':spec['steps'][0]['depends_on']=['disk']
        if mutation=='duplicate':spec['steps'][1]['step_id']='memory'
        if mutation=='many':spec['steps']*=3
        if mutation=='condition':spec['steps'][1]['condition']['source_step_id']='cpu'
        if mutation=='bool':spec['threshold']=True
        with pytest.raises(TaskError):validate_spec(spec)
    finally:s.close()

def test_missing_drive_denies_preview(tmp_path):
    s,calls=fake_service(tmp_path/'db')
    try:
        with pytest.raises(TaskError,match='Disk'):s.plans.prepare(A)
        assert not calls and not s.plans.listing()['plans']
    finally:s.close()

def test_cancellation_and_busy_single_dispatch(tmp_path):
    from test_system_tools import action
    s,calls=fake_service(tmp_path/'db');grant(s)
    entered=threading.Event();release=threading.Event()
    def slow():entered.set();release.wait(10);return MemoryData('memory',10000,1000,9000,90.)
    s.registry.windows.system.memory=slow
    try:
        p=s.plans.prepare(C);pid=p['spec']['plan_id'];s.plans.submit(pid,0);assert entered.wait(2)
        with pytest.raises(TaskError) as e:s.plans.submit(s.plans.prepare(B)['spec']['plan_id'],0)
        assert e.value.code=='WORKFLOW_BUSY'
        with pytest.raises(TaskError):s.create(action('windows.get_memory_info'))
        s.plans.cancel(pid,0);release.set();v=wait(s,pid)
        assert v['status']=='unknown' and 'apps' not in calls
        assert len(s.list_tasks())==1 and s.list_tasks()[0]['status']=='unknown'
    finally:release.set();s.close()

def test_restart_no_replay_and_history_preserved(tmp_path):
    path=tmp_path/'db';s,calls=fake_service(path);p=s.plans.prepare(B);s.close()
    s,calls=fake_service(path)
    try:
        assert s.plans.view(p['spec']['plan_id'])['status']=='cancelled'
        assert not calls and not s.list_tasks()
    finally:s.close()

def test_migration_rollback(tmp_path):
    from nova.infrastructure.task_store import TaskStore
    path=tmp_path/'db';store=TaskStore(path);store.close()
    with closing(sqlite3.connect(path)) as connection, connection as db:
        db.execute('DROP TRIGGER immutable_plan')
        for table in ('plan_recoveries','plan_events','plan_steps','plans'):db.execute('DROP TABLE '+table)
        db.execute('PRAGMA user_version=1');db.execute('CREATE TABLE plan_steps(x)')
    with pytest.raises(sqlite3.OperationalError):TaskStore(path)
    with closing(sqlite3.connect(path)) as connection, connection as db:
        assert db.execute('PRAGMA user_version').fetchone()[0]==1
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='plans'").fetchone()

@pytest.mark.parametrize('after_first',[False,True])
def test_deadline_prevents_new_dispatch(tmp_path,after_first):
    s,calls=fake_service(tmp_path/'db');grant(s)
    original=s.plans.select;count=0
    def select(pid,deadline):
        nonlocal count
        count+=1
        return original(pid,0 if count>(1 if after_first else 0) else deadline)
    s.plans.select=select
    try:
        p=s.plans.prepare(B);s.plans.submit(p['spec']['plan_id'],0);v=wait(s,p['spec']['plan_id'])
        assert v['status']==('partially_completed' if after_first else 'failed')
        assert v['error_code']=='PLAN_TIMEOUT' and calls==(['cpu'] if after_first else [])
    finally:s.close()

def test_permission_revoke_between_steps(tmp_path):
    s,calls=fake_service(tmp_path/'db');grant(s)
    original=s.plans.select;count=0
    def select(pid,deadline):
        nonlocal count
        count+=1
        if count==2:s.registry.windows.system_permissions.configure(1,True,False,False)
        return original(pid,deadline)
    s.plans.select=select
    try:
        p=s.plans.prepare(C);s.plans.submit(p['spec']['plan_id'],0);v=wait(s,p['spec']['plan_id'])
        assert v['status']=='partially_completed' and calls==['memory']
        assert v['steps'][1]['child']['error_code']=='SYSTEM_PERMISSION_DENIED'
    finally:s.close()

@pytest.mark.parametrize('mode',['unknown','invalid','unavailable','error'])
def test_bad_measurement_does_not_become_false_or_retry(tmp_path,mode):
    from nova.domain.tasks import ExecutionResult
    from nova.domain.system_tools import SystemDetails
    s,calls=fake_service(tmp_path/'db');grant(s)
    def measure(*args,**kw):
        calls.append('memory')
        if mode=='error':raise TaskError('SYSTEM_TIMEOUT','Synthetic failure')
        if mode=='unknown':return ExecutionResult('unknown','Synthetic uncertainty',False)
        data=MemoryData('memory',10000,1000,9000,float('nan') if mode=='invalid' else 90.)
        return ExecutionResult('succeeded','Synthetic result',False,SystemDetails('system_snapshot',1000,1.,'unavailable' if mode=='unavailable' else 'available',None,data))
    s.registry.windows.system.measure=measure
    try:
        p=s.plans.prepare(C);s.plans.submit(p['spec']['plan_id'],0);v=wait(s,p['spec']['plan_id'])
        assert v['status']==('unknown' if mode=='unknown' else 'failed')
        assert calls==['memory'] and v['steps'][1]['reason']=='plan_stopped'
        assert all(t['status'] in ('failed','succeeded','unknown') for t in s.list_tasks())
        from nova.api.task_schemas import TaskList
        TaskList.model_validate({'tasks':s.list_tasks()})
    finally:s.close()

def test_cancel_before_journal_is_not_claimed_native_interruption(tmp_path):
    s,calls=fake_service(tmp_path/'db');grant(s)
    entered=threading.Event();release=threading.Event();execute=s.workflow.execute
    def pause(state,config):entered.set();release.wait(2);return execute(state,config)
    # Recompile node is not needed: bound method was captured at graph construction.
    original=s.execution.execute
    def paused(tid,deadline):entered.set();release.wait(2);return original(tid,deadline)
    s.execution.execute=paused
    try:
        p=s.plans.prepare(C);pid=p['spec']['plan_id'];s.plans.submit(pid,0);assert entered.wait(2)
        first=s.plans.cancel(pid,0);again=s.plans.cancel(pid,0);assert len(first['events'])==len(again['events'])
        release.set();v=wait(s,pid)
        assert v['status']=='cancelled' and calls==[]
        assert v['steps'][0]['child']['status']=='cancelled'
    finally:release.set();s.close()

def test_duplicate_submit_race_and_existing_lock(tmp_path):
    s,calls=fake_service(tmp_path/'db');grant(s)
    p=s.plans.prepare(C);pid=p['spec']['plan_id']
    try:
        s._workflow_lock.acquire()
        with pytest.raises(TaskError) as e:s.plans.submit(pid,0)
        assert e.value.code=='WORKFLOW_BUSY' and s.plans.view(pid)['status']=='draft'
        s._workflow_lock.release()
        outcomes=[]
        def submit():
            try:outcomes.append(s.plans.submit(pid,0)['status'])
            except TaskError as error:outcomes.append(error.code)
        threads=[threading.Thread(target=submit) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join()
        assert wait(s,pid)['status']=='completed' and calls==['memory','apps']
        assert all(v in ('WORKFLOW_BUSY','running','completed') for v in outcomes)
    finally:s.close()

def test_atomic_child_reservation_rolls_back(tmp_path):
    s,calls=fake_service(tmp_path/'db');grant(s)
    try:
        p=s.plans.prepare(C);pid=p['spec']['plan_id']
        with s.store.transaction() as db:db.execute("CREATE TRIGGER block_link BEFORE UPDATE OF task_id ON plan_steps BEGIN SELECT RAISE(ABORT,'synthetic'); END")
        s.plans.submit(pid,0);v=wait(s,pid)
        assert v['status']=='failed' and s.list_tasks()==[] and calls==[]
    finally:s.close()

def test_v1_preservation_and_v2_restart_idempotent(tmp_path):
    from test_system_tools import action
    path=tmp_path/'db';s,_=fake_service(path);grant(s)
    task=s.create(action('windows.get_memory_info'));s.close()
    with closing(sqlite3.connect(path)) as connection, connection as db:
        db.execute('DROP TRIGGER immutable_plan')
        for table in ('plan_recoveries','plan_events','plan_steps','plans'):db.execute('DROP TABLE '+table)
        db.execute('PRAGMA user_version=1')
    for _ in range(2):
        s,calls=fake_service(path)
        assert s.view(task['action']['task_id'])==task and calls==[]
        assert s.store.conn.execute('PRAGMA user_version').fetchone()[0]==3
        s.close()

def test_restart_inflight_unknown_is_not_replayed(tmp_path):
    from test_system_tools import action
    path=tmp_path/'db';s,calls=fake_service(path)
    p=s.plans.prepare(C);pid=p['spec']['plan_id'];a=action('windows.get_memory_info');s.create(a,run=False)
    with s.store.transaction() as db:
        s.store.transition(db,a.task_id,'running','validated')
        db.execute("INSERT INTO execution_journal VALUES (?,?,'started',NULL)",(a.action_id,a.task_id))
        db.execute("UPDATE plan_steps SET task_id=?,status='running' WHERE plan_id=? AND position=0",(a.task_id,pid))
        db.execute("UPDATE plans SET status='running' WHERE plan_id=?",(pid,))
    s.close();s,calls=fake_service(path)
    try:
        v=s.plans.view(pid);assert v['status']=='unknown' and calls==[]
        assert v['steps'][0]['child']['status']=='unknown'
    finally:s.close()

@pytest.mark.parametrize('text,template,threshold',[
    ('Bilgisayarımın durumunu kontrol et.','system_overview',None),
    ('Lütfen bilgisayarımın durumunu kontrol et','system_overview',None),
    ('Bilgisayarımın genel durumunu kontrol eder misin?','system_overview',None),
    ('Bilgisayarımın performansını kontrol et ve bana öneriler ver.','performance_assessment',None),
    ('Bana bilgisayarımın performansını kontrol eder misin?','performance_assessment',None),
    ("RAM kullanımım yüzde 0'ın üzerindeyse açık uygulamaları göster.",'memory_condition',0),
    ("RAM kullanımım yüzde 100'ün üzerindeyse açık uygulamaları göster.",'memory_condition',100),
    ("RAM kullanımım %80'in üzerindeyse açık uygulamaları göster.",'memory_condition',80),
    ('Bilgisayarımın durumunu kontrol etme.',None,None),
    ('Bilgisayarımın performansını kontrol etme ve bana öneriler verme.',None,None),
    ('"Bilgisayarımın durumunu kontrol et" ne demek?',None,None),
    ('Bilgisayarımın durumunu kontrol et; Edge aç.',None,None),
    ('Varsay ki bilgisayarımın durumunu kontrol et.',None,None),
    ('Bilgisayarımın durumunu onaysız kontrol et.',None,None),
    ("RAM kullanımım yüzde 80.5'in üzerindeyse açık uygulamaları göster.",None,None),
    ("RAM kullanımım yüzde -1'in üzerindeyse açık uygulamaları göster.",None,None),
    ("RAM kullanımım yüzde 101'in üzerindeyse açık uygulamaları göster.",None,None),
    ("RAM kullanımım yüzde 80'in üzerindeyse açık uygulamaları kapat.",None,None),
    ("Edge'i aç ve sistem sesini yüzde 30 yap.",None,None),
    ('RAM kullanımımı göster.',None,None),
])
def test_deterministic_plan_evaluation(text,template,threshold):
    from nova.domain.router import IntentRouter
    _,route,eligible=IntentRouter().resolve(text)
    assert (route.kind=='plan_proposal')==(template is not None)
    if template:assert route.template==template and route.threshold==threshold and not eligible

def test_approved_voice_review_boundary_for_plan(tmp_path):
    from test_voice import Audio,Speech,record,wait as voice_wait
    from nova.application.voice import VoiceService
    from nova.infrastructure.chat_runtime import ChatRuntime
    from nova.api.voice_schemas import VoiceView
    runtime=ChatRuntime(tmp_path/'budget',mode='disabled')
    voice=VoiceService(Audio(),Speech(B),runtime.get,review_required=True)
    try:
        sid=record(voice);v=voice_wait(voice)
        assert v['state']=='reviewing' and runtime.service is None
        voice.confirm(sid,B);v=voice_wait(voice);VoiceView.model_validate(v)
        assert v['routing']['kind']=='plan_proposal' and v['routing']['template']=='performance_assessment'
        assert runtime.get().history==[] and runtime.get().state()['usage']['requests']==0
        assert not hasattr(voice,'tasks')
    finally:voice.close();runtime.close()

def test_submit_transaction_rollback_releases_runner_lock(tmp_path):
    from contextlib import contextmanager
    s,calls=fake_service(tmp_path/'db');p=s.plans.prepare(B);pid=p['spec']['plan_id']
    original=s.store.transaction;inject={'fail':True}
    @contextmanager
    def transaction():
        with original() as db:
            yield db
            if inject['fail'] and db.execute('SELECT status FROM plans WHERE plan_id=?',(pid,)).fetchone()[0]=='running':
                inject['fail']=False;raise sqlite3.OperationalError('synthetic commit failure')
    s.store.transaction=transaction
    try:
        with pytest.raises(sqlite3.OperationalError):s.plans.submit(pid,0)
        assert s.plans.view(pid)['status']=='draft' and calls==[] and s.plans.active is None
        assert s._workflow_lock.acquire(blocking=False);s._workflow_lock.release()
        assert s.list_tasks()==[]
    finally:s.close()

def test_nullable_cpu_result_cannot_break_plan_history_or_be_fabricated(tmp_path):
    from nova.domain.tasks import ExecutionResult
    from nova.domain.system_tools import SystemDetails
    s,calls=fake_service(tmp_path/'db');grant(s)
    s.registry.windows.system.measure=lambda *a,**kw:ExecutionResult('succeeded','Synthetic unavailable CPU.',False,SystemDetails('system_snapshot',1000,1.,'available',None,CpuData('cpu','x64',4,2,None,0.,'unsupported')))
    try:
        p=s.plans.prepare(B);pid=p['spec']['plan_id'];s.plans.submit(pid,0);v=wait(s,pid)
        assert v['status']=='failed' and len(s.list_tasks())==1
        assert v['steps'][0]['reason']=='PLAN_MEASUREMENT_UNAVAILABLE'
        assert s.plans.listing()['plans'][0]['status']=='failed'
    finally:s.close()

@pytest.mark.parametrize('corruption',['status','missing','cross_tool'])
def test_corrupt_plan_links_fail_closed_before_dispatch(tmp_path,corruption):
    from test_system_tools import action
    s,calls=fake_service(tmp_path/'db');grant(s);p=s.plans.prepare(B);pid=p['spec']['plan_id']
    if corruption=='cross_tool':child=s.create(action('windows.get_memory_info'),run=False)
    try:
        with s.store.transaction() as db:
            if corruption=='status':db.execute("UPDATE plan_steps SET status='completed' WHERE plan_id=? AND position=0",(pid,))
            if corruption=='missing':db.execute('DELETE FROM plan_steps WHERE plan_id=? AND position=0',(pid,))
            if corruption=='cross_tool':db.execute("UPDATE plan_steps SET status='running',task_id=? WHERE plan_id=? AND position=0",(child['action']['task_id'],pid))
        with pytest.raises(TaskError) as error:s.plans.submit(pid,0)
        assert error.value.code=='PLAN_STORE_INVALID' and calls==[] and s.plans.active is None
        assert s._workflow_lock.acquire(blocking=False);s._workflow_lock.release()
    finally:s.close()
