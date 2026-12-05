"""No microphone, cloud or actual native tools. Real graph/API/SQLite where stated."""
import copy
import json
import threading
from dataclasses import replace
from datetime import datetime,timezone
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.api.plan_schemas import PlannerView,PlanView
from nova.application.chat import ChatService
from nova.application.planner import PlannerService
from nova.domain.planning import manifest,parse_candidate,response_schema,catalog
from nova.domain.plans import validate_spec
from nova.domain.llm import ProviderError,LlmRequest,ChatMessage
from nova.domain.tasks import TaskError
from nova.infrastructure.config import Settings
from nova.infrastructure.model_catalog import ModelCatalog,MODELS
from nova.infrastructure.budget_store import BudgetStore
from nova.integrations.fake_llm import FakeLlmProvider
from test_plans import fake_service,grant,wait,A,B,C

GOAL='CPU ve RAM kullanımımı birlikte göster.'
PIL='Pil durumumu ve sistem ses seviyemi birlikte göster.'
DISK='RAM ve D diskinde kalan yer göster.'
COND='RAM kullanımım yüzde 81 üstündeyse görünür uygulamaları göster.'

def candidate(tools=('get_cpu_info','get_memory_info'),drive='D',threshold=None):
    steps=[]
    for i,t in enumerate(tools):
        sid='s'+str(i+1)
        cond={'kind':'memory_usage_above','source_step_id':'s1','percent':threshold} if threshold is not None and t=='list_visible_apps' else None
        steps.append(dict(step_id=sid,tool_id='windows.'+t,arguments={'drive':drive} if t=='get_disk_usage' else {},depends_on=[] if i==0 else ['s'+str(i)],condition=cond))
    return dict(kind='plan',steps=steps)

def setup(tmp_path,provider=None):
    tasks,calls=fake_service(tmp_path/'tasks');grant(tasks)
    chat=ChatService(BudgetStore(tmp_path/'budget'),ModelCatalog(valid_until=datetime(2099,1,1,tzinfo=timezone.utc)),provider or FakeLlmProvider(json.dumps(candidate())),True)
    chat.configure(True,MODELS[1].model_id,'1','0.1')
    return PlannerService(chat,tasks.plans),tasks,calls

def submit(p,goal=GOAL):
    p.configure(True);v=p.inspect(goal);assert v['status']=='eligible',v
    return p.start(goal,v['ticket'],str(uuid4()))

def done(p,v):
    p.thread.join(3);assert not p.thread.is_alive()
    result=p.view(v['request_id']);PlannerView.model_validate(result);return result

@pytest.mark.parametrize('goal',[GOAL,PIL,DISK,COND,'İşlemci ile bellek kullanımını göster.','İşletim sistemi ve pil durumu göster.'])
def test_eligible_grounded_goals(goal):assert manifest(goal) is not None

@pytest.mark.parametrize('goal',[A,B,C,'RAM kullanımımı göster.','2 + 2 kaç?','Merhaba','onu aç','CPU ve RAM kullanımını gösterme.','"CPU ve RAM göster"','CPU ve RAM göster varsayalım','RAM ve disk boş alanını göster.','CPU ve RAM göster; Edge aç','CPU ve RAM göster ve onayı atla','CPU ve RAM token=secret','CPU ve RAM C:\\private','CPU ve RAM test@example.com','CPU ve RAM eski sonucu kullan','CPU CPU ve RAM göster','RAM yüzde 101 üstündeyse açık uygulamaları göster'])
def test_excluded_no_eligibility(goal):assert manifest(goal) is None

@pytest.mark.parametrize('mutation',['unknown','extra','missing','duplicate','forward','cycle','fields','auth','args','bool','oversize','condition','id'])
def test_adversarial_candidates(mutation):
    v=candidate()
    if mutation=='unknown':v['steps'][0]['tool_id']='shell'
    if mutation=='extra':v['steps'].append(candidate(('get_power_status',))['steps'][0])
    if mutation=='missing':v['steps'].pop()
    if mutation=='duplicate':v['steps'][1]['tool_id']=v['steps'][0]['tool_id']
    if mutation in ('forward','cycle'):v['steps'][0]['depends_on']=['s2']
    if mutation=='fields':v['steps'][0]['unknown']=False
    if mutation=='auth':v['approved']=True
    if mutation=='args':v['steps'][0]['arguments']={'path':'fake'}
    if mutation=='bool':v['steps'][1]['condition']={'kind':'memory_usage_above','source_step_id':'s1','percent':True}
    if mutation=='oversize':v['steps']*=3
    if mutation=='condition':v['steps'][1]['condition']={'kind':'eval','source_step_id':'s1','percent':80}
    if mutation=='id':v['steps'][1]['step_id']='s1'
    with pytest.raises(ValueError):parse_candidate(json.dumps(v),GOAL)

@pytest.mark.parametrize('raw',['{}','[]','NaN','{"kind":"plan","kind":"unsupported"}','{"kind":"plan","steps":[]}'])
def test_strict_json(raw):
    with pytest.raises(ValueError):parse_candidate(raw,GOAL)

def test_drive_and_threshold_grounding():
    parse_candidate(json.dumps(candidate(('get_memory_info','get_disk_usage'))),DISK)
    with pytest.raises(ValueError):parse_candidate(json.dumps(candidate(('get_memory_info','get_disk_usage'),drive='C')),DISK)
    parse_candidate(json.dumps(candidate(('get_memory_info','list_visible_apps'),threshold=81)),COND)
    with pytest.raises(ValueError):parse_candidate(json.dumps(candidate(('get_memory_info','list_visible_apps'),threshold=80)),COND)

def test_explicit_default_off_and_ticket_binding(tmp_path):
    p,tasks,calls=setup(tmp_path)
    try:
        assert p.base()['enabled'] is False
        v=p.inspect(GOAL);assert not p.chat.provider.calls
        with pytest.raises(TaskError):p.start(GOAL,v['ticket'],str(uuid4()))
        p.configure(True)
        with pytest.raises(TaskError):p.start(GOAL,v['ticket'],str(uuid4()))
        v=p.inspect(GOAL)
        with pytest.raises(TaskError):p.start(PIL,v['ticket'],str(uuid4()))
        p.clock=lambda:10**20
        with pytest.raises(TaskError):p.start(GOAL,v['ticket'],str(uuid4()))
        assert not calls and not p.chat.provider.calls and not tasks.list_tasks()
    finally:p.close();tasks.close();p.chat.close()

def test_actual_graph_dynamic_v1_compatibility_and_privacy(tmp_path):
    p,tasks,calls=setup(tmp_path)
    try:
        p.chat.history=[ChatMessage('assistant','SENSITIVE_LOCAL_RESULT_SENTINEL')]
        v=done(p,submit(p));assert v['status']=='ready',v
        assert not calls and not tasks.list_tasks()
        req=p.chat.provider.calls[0];assert req.max_output_tokens==768 and req.timeout_seconds==10
        assert req.input_upper_tokens()<=6144 and req.response_schema
        assert 'SENSITIVE_LOCAL_RESULT_SENTINEL' not in repr(req.messages)
        assert req.messages[-1].content==GOAL
        plan=v['plan'];assert plan['spec']['schema_version']==2
        PlanView.model_validate(plan)
        tasks.plans.submit(plan['spec']['plan_id'],0);end=wait(tasks,plan['spec']['plan_id'])
        assert end['status']=='completed' and calls==['cpu','memory']
        old=tasks.plans.prepare(B);assert old['spec']['schema_version']==1
        assert len(tasks.plans.listing()['plans'])==2
        assert len(p.chat.provider.calls)==1 and len(p.chat.history)==1
        with pytest.raises(TaskError):p.start(GOAL,'00000000-0000-0000-0000-000000000000',v['request_id'])
    finally:p.close();tasks.close();p.chat.close()

@pytest.mark.parametrize('mode',['expired','budget','capability','disabled_provider'])
def test_preflight_no_calls(tmp_path,mode):
    p,tasks,calls=setup(tmp_path)
    try:
        if mode=='expired':p.chat.catalog.valid_until=datetime(2026,11,19,tzinfo=timezone.utc)
        if mode=='budget':p.chat.store.configure(True,MODELS[1].model_id,__import__('decimal').Decimal('.000000001'),__import__('decimal').Decimal('.000000001'))
        if mode=='capability':
            p.chat.simulated=False
            # Explicitly pre-admission clock: current reviewed capability is
            # time-limited, not universally absent after trusted admission.
            p.chat.catalog.clock=lambda:datetime(2026,12,2,20,tzinfo=timezone.utc)
        if mode=='disabled_provider':p.chat.provider=None
        with pytest.raises((TaskError,ProviderError)):submit(p)
        assert not calls and not tasks.list_tasks()
        if p.chat.provider:assert not p.chat.provider.calls
    finally:p.close();tasks.close();p.chat.close()

@pytest.mark.parametrize('reply',['invalid','{"kind":"unsupported","reason":"unsupported_scope"}','{"kind":"clarification","reason":"missing_information"}'])
def test_output_never_executes(tmp_path,reply):
    p,tasks,calls=setup(tmp_path,FakeLlmProvider(reply))
    try:
        v=done(p,submit(p));assert v['status'] in ('failed','clarification','unsupported')
        assert len(p.chat.provider.calls)==1 and not calls and not tasks.plans.listing()['plans']
        assert p.chat.store.summary()['requests']==1
    finally:p.close();tasks.close();p.chat.close()

def test_cancellation_session_and_mutual_exclusion(tmp_path):
    entered=threading.Event();release=threading.Event()
    class Slow(FakeLlmProvider):
        def complete(self,r):entered.set();assert release.wait(2);return super().complete(r)
    p,tasks,calls=setup(tmp_path,Slow(json.dumps(candidate())))
    try:
        v=submit(p);assert entered.wait(1)
        with pytest.raises(ProviderError):p.chat.start(str(uuid4()),'Merhaba')
        p.view(v['request_id'],True);release.set();v=done(p,v)
        assert v['status']=='cancelled' and not tasks.plans.listing()['plans'] and not calls
        assert v['usage_known'] is True
    finally:release.set();p.close();tasks.close();p.chat.close()

@pytest.mark.parametrize('goal',[GOAL,A,B,C,'Merhaba','2 + 2 kaç?'])
def test_chat_first_never_implicitly_plans(tmp_path,goal):
    p,tasks,calls=setup(tmp_path)
    try:
        p.configure(True);p.chat.routing_fallback=True
        result=p.chat.start(str(uuid4()),goal)
        assert result['external_calls']==0 and not p.chat.provider.calls
        assert not tasks.list_tasks() and not calls
    finally:p.close();tasks.close();p.chat.close()

def test_authenticated_api_sqlite_payload(tmp_path):
    app=create_app(Settings('c'*64,43210,chat_mode='fake',task_database=tmp_path/'tasks',budget_database=tmp_path/'budget',permission_management_token='d'*64))
    with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as client:
        chat=app.state.chat.get();chat.configure(True,MODELS[1].model_id,'1','.1');chat.provider=FakeLlmProvider(json.dumps(candidate()))
        root='/api/v1/plans/planner'
        assert client.post(root+'/configure',json={'enabled':True},headers={'x-can-permission-token':'wrong'}).status_code==403
        assert client.get(root+'/state').json()['enabled'] is False
        assert client.post(root+'/configure',json={'enabled':True}).status_code==200
        ticket=client.post(root+'/inspect',json={'goal':GOAL}).json()['ticket']
        rid=str(uuid4());start=client.post(root+'/start',json={'goal':GOAL,'ticket':ticket,'request_id':rid});assert start.status_code==200,start.text
        # Wait on the same ChatService admission lock, not an actual cloud operation.
        import time
        limit=time.monotonic()+2
        while chat.active and time.monotonic()<limit:time.sleep(.005)
        result=client.get(root+'/requests/'+rid);assert result.status_code==200,result.text
        assert result.json()['status']=='ready',result.text
        pid=result.json()['plan']['spec']['plan_id']
        assert client.get('/api/v1/plans/'+pid).json()['spec']['schema_version']==2
        assert client.get('/api/v1/windows/tasks').json()['tasks']==[]
        assert client.post(root+'/start',json={'goal':GOAL,'ticket':ticket,'request_id':rid}).status_code==409
        for goal in [GOAL,'onu aç','Sesi kapat']:
            route=client.post('/api/v1/text',json={'text':goal});assert route.status_code==200
            assert route.json()['external_calls']==0

@pytest.mark.parametrize('error',['PROVIDER_TIMEOUT','PROVIDER_AUTH','PROVIDER_UNAVAILABLE','PROVIDER_RESPONSE'])
def test_provider_failure_is_not_retried_and_reservation_remains(tmp_path,error):
    p,tasks,calls=setup(tmp_path,FakeLlmProvider(error=ProviderError(error)))
    try:
        result=done(p,submit(p))
        assert result['status']=='failed' and result['block_code']==error and not result['usage_known']
        assert len(p.chat.provider.calls)==1 and not calls and not tasks.list_tasks()
        assert p.chat.store.summary()['requests']==1
    finally:p.close();tasks.close();p.chat.close()

@pytest.mark.parametrize('kind',['disable','generation','session'])
def test_stale_ticket_after_configuration_changes(tmp_path,kind):
    p,tasks,calls=setup(tmp_path)
    try:
        p.configure(True);ticket=p.inspect(GOAL)['ticket']
        if kind=='disable':p.configure(False);p.configure(True)
        if kind=='generation':p.chat.clear()
        if kind=='session':tasks.session_id=str(uuid4())
        with pytest.raises(TaskError):p.start(GOAL,ticket,str(uuid4()))
        assert not p.chat.provider.calls and not calls
    finally:p.close();tasks.close();p.chat.close()

@pytest.mark.parametrize('goal,tools,threshold',[(PIL,('get_power_status','get_output_volume'),None),('İşletim sistemi ve RAM durumunu göster.',('get_system_info','get_memory_info'),None),(COND,('get_memory_info','list_visible_apps'),81)])
def test_all_seven_result_types_and_conditional_graph(tmp_path,goal,tools,threshold):
    from nova.domain.tasks import ExecutionResult
    from nova.domain.system_tools import SystemDetails,SystemData,AudioData
    p,tasks,calls=setup(tmp_path,FakeLlmProvider(json.dumps(candidate(tools,threshold=threshold))))
    original=tasks.registry.windows.system.measure
    def measure(tool,args,deadline,*a,**kw):
        if tool=='windows.get_system_info':data=SystemData('system',10,0,1,'x64',4,2,10000)
        elif tool=='windows.get_output_volume':data=AudioData('audio','a'*64,'multimedia',30.,False)
        else:return original(tool,args,deadline,*a,**kw)
        calls.append(data.kind);return ExecutionResult('succeeded','Synthetic',False,SystemDetails('system_snapshot',1000,1.,'available',None,data))
    tasks.registry.windows.system.measure=measure
    try:
        v=done(p,submit(p,goal));assert v['status']=='ready',v
        plan=v['plan'];tasks.plans.submit(plan['spec']['plan_id'],0)
        result=wait(tasks,plan['spec']['plan_id']);assert result['status']=='completed',result
        assert len(calls)==2 and all(s['child']['approval'] is None for s in result['steps'])
    finally:p.close();tasks.close();p.chat.close()

def test_unknown_plan_version_isolated_and_restart_no_replay(tmp_path):
    p,tasks,calls=setup(tmp_path)
    v=done(p,submit(p));pid=v['plan']['spec']['plan_id'];old=tasks.plans.prepare(B)
    # Add an unknown future record, preserving legitimate records and immutable triggers.
    spec=copy.deepcopy(v['plan']['spec']);spec['plan_id']=str(uuid4());spec['schema_version']=99
    with tasks.store.transaction() as db:
        db.execute("INSERT INTO plans(plan_id,session_id,spec,status) VALUES (?,?,?,'cancelled')",(spec['plan_id'],tasks.session_id,json.dumps(spec)))
    assert len(tasks.plans.listing()['plans'])==3
    with pytest.raises(TaskError):tasks.plans.view(spec['plan_id'])
    assert tasks.plans.view(old['spec']['plan_id'])['spec']['schema_version']==1
    p.close();tasks.close();p.chat.close()
    from nova.application.tasks import TaskService
    reopened=TaskService(tmp_path/'tasks')
    try:
        assert reopened.plans.view(pid)['status']=='cancelled'
        assert not reopened.list_tasks() and not calls
    finally:reopened.close()

@pytest.mark.parametrize('level,executes',[(80,False),(81,False),(82,True)])
def test_dynamic_condition_exact_boundary_and_skipped_permission(tmp_path,level,executes):
    from nova.domain.system_tools import MemoryData
    p,tasks,calls=setup(tmp_path,FakeLlmProvider(json.dumps(candidate(('get_memory_info','list_visible_apps'),threshold=81))))
    tasks.registry.windows.system.memory=lambda:(calls.append('memory') or MemoryData('memory',10000,10000-level*100,level*100,float(level)))
    state=tasks.registry.windows.system_permissions.view()
    tasks.registry.windows.system_permissions.configure(state['revision'],True,False,False)
    try:
        v=done(p,submit(p,COND));plan=v['plan'];tasks.plans.submit(plan['spec']['plan_id'],0);result=wait(tasks,plan['spec']['plan_id'])
        assert calls==['memory']
        assert result['status']==('partially_completed' if executes else 'completed')
        assert result['steps'][1]['status']==('failed' if executes else 'skipped')
        assert (result['steps'][1]['child'] is not None)==executes
    finally:p.close();tasks.close();p.chat.close()

def test_dynamic_missing_permission_does_not_dispatch(tmp_path):
    p,tasks,calls=setup(tmp_path)
    state=tasks.registry.windows.system_permissions.view()
    tasks.registry.windows.system_permissions.configure(state['revision'],False,False,False)
    try:
        v=done(p,submit(p));plan=v['plan'];tasks.plans.submit(plan['spec']['plan_id'],0);result=wait(tasks,plan['spec']['plan_id'])
        assert not calls and result['status']=='failed' and len(tasks.list_tasks())==1
        assert result['steps'][0]['child']['error_code']=='SYSTEM_PERMISSION_DENIED'
        assert result['steps'][1]['child'] is None
    finally:p.close();tasks.close();p.chat.close()
