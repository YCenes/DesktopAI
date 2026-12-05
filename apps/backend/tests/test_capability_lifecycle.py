"""Real adapter + fake HTTPS, authenticated API/SQLite elsewhere; no paid/native IO."""
import copy
import json
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import pytest
from nova.application.capability_lifecycle import CapabilityLifecycle
from nova.application.chat import ChatService
from nova.application.planning_request import build_request,PROBE_GOAL
from nova.application.tools import ToolRegistry
from nova.api.capability_schemas import CapabilityView
from nova.domain.tasks import TaskError
from nova.infrastructure.budget_store import BudgetStore
from nova.infrastructure.model_catalog import ModelCatalog
from nova.infrastructure.capability_store import CapabilityStore
from nova.integrations.vercel_llm import VercelLlmProvider
from test_planner import candidate
from test_vercel_llm import Connection,KEY

class Clock:
    def __init__(self):self.now=datetime(2026,12,4,10,tzinfo=timezone.utc);self.tick=100.
    def advance(self,seconds):self.now+=timedelta(seconds=seconds);self.tick+=seconds

def setup(path,*,raw=None,text=None,status=200,error=None,clock=None,retry=None):
    clock=clock or Clock();calls=[]
    data=dict(model='mistral/mistral-small',choices=[dict(finish_reason='stop',message=dict(content=text or json.dumps(candidate())))],usage=raw if raw is not None else dict(prompt_tokens=120,completion_tokens=25,total_tokens=145))
    def factory(*args,**kwargs):
        calls.append((args,kwargs));c=Connection(status=status,body=data,error=error)
        c.getheader=lambda name:retry
        return c
    chat=ChatService(BudgetStore(path/'budget',clock=lambda:clock.now),ModelCatalog(clock=lambda:clock.now),VercelLlmProvider(KEY,factory),False)
    chat.configure(True,'mistral/mistral-small','1','.005')
    life=CapabilityLifecycle(chat,store=CapabilityStore(path/'capabilities',key=b'x'*32),clock=lambda:clock.now,monotonic=lambda:clock.tick)
    chat.capabilities=life;chat.catalog.lifecycle=life.authorized
    return life,chat,calls,clock

def verify(life):
    p=life.prepare();assert p['phase']=='prepared' and p['authorization_id']
    life.start(p['operation_id'],p['authorization_id']);life.thread.join(3)
    assert not life.thread.is_alive()
    result=life.state();CapabilityView.model_validate(result)
    return result

def test_success_requires_separate_acceptance_and_survives_restart(tmp_path):
    life,chat,calls,clock=setup(tmp_path)
    q=build_request(chat.catalog.get('mistral/mistral-small'),PROBE_GOAL,ToolRegistry(object()))
    try:
        assert life.state()['status']=='unverified' and not calls and not chat.catalog.supports_planner(q)
        v=verify(life);assert v['phase']=='passed' and v['schema_valid'] and v['accounting_valid'] and v['grounding_valid']
        assert v['status']=='unverified' and not chat.catalog.supports_planner(q) and len(calls)==1
        accepted=life.accept(v['operation_id']);assert accepted['status']=='valid' and chat.catalog.supports_planner(q)
        assert datetime.fromisoformat(accepted['expires_at'])==clock.now+timedelta(hours=24)
        with pytest.raises(TaskError):life.accept(v['operation_id'])
        life.close();chat.capabilities=CapabilityLifecycle(chat,store=CapabilityStore(tmp_path/'capabilities',key=b'x'*32),clock=lambda:clock.now,monotonic=lambda:clock.tick)
        chat.catalog.lifecycle=chat.capabilities.authorized
        assert chat.capabilities.state()['status']=='valid' and chat.catalog.supports_planner(q) and len(calls)==1
        assert chat.routing_fallback is False and not chat.history
    finally:chat.close()

@pytest.mark.parametrize('mode',['accounting','candidate','timeout','rate_limit','reported_cost'])
def test_independent_branches_and_reservation_safety(tmp_path,mode):
    kwargs={}
    if mode=='accounting':kwargs['raw']=dict(prompt_tokens=120,completion_tokens=25,total_tokens=145,unknown_charge=1)
    if mode=='reported_cost':kwargs['raw']=dict(prompt_tokens=120,completion_tokens=25,total_tokens=145,cost='1')
    if mode=='candidate':kwargs['text']=json.dumps(candidate(('get_cpu_info','get_power_status')))
    if mode=='timeout':kwargs['error']=TimeoutError('synthetic secret must never escape')
    if mode=='rate_limit':kwargs.update(status=429,retry='60')
    life,chat,calls,clock=setup(tmp_path,**kwargs)
    try:
        v=verify(life)
        assert v['phase'] in ('failed','unknown') and len(calls)==1
        assert v['reservation_state']==('recorded' if mode=='candidate' else 'uncertain')
        if mode in ('accounting','reported_cost'):assert v['schema_valid'] and v['grounding_valid'] and not v['accounting_valid']
        if mode=='candidate':assert v['accounting_valid'] and not v['grounding_valid']
        if mode=='rate_limit':assert v['cooldown_seconds']==60
        with pytest.raises(TaskError):life.accept(v['operation_id'])
        with pytest.raises(TaskError):life.prepare()
        assert chat.store.summary()['requests']==1 and not chat.history
    finally:chat.close()

@pytest.mark.parametrize('mode',['disabled','credential','budget','price','model'])
def test_preflight_no_call_no_reservation(tmp_path,mode):
    life,chat,calls,clock=setup(tmp_path)
    try:
        if mode=='disabled':chat.store.configure(False,'mistral/mistral-small',Decimal('1'),Decimal('.005'))
        if mode=='credential':chat.provider=None
        if mode=='budget':chat.store.configure(True,'mistral/mistral-small',Decimal('.00001'),Decimal('.00001'))
        if mode=='price':chat.catalog.valid_until=clock.now
        if mode=='model':chat.store.configure(True,'mistral/ministral-8b',Decimal('1'),Decimal('.005'))
        expected={'disabled':'provider_disabled','credential':'credential_unavailable','budget':'budget_unavailable','price':'pricing_unavailable','model':'verification_failed'}[mode]
        assert life.state()['status']==expected
        with pytest.raises((TaskError,Exception)):life.prepare()
        assert not calls and chat.store.summary()['requests']==0
    finally:chat.close()

@pytest.mark.parametrize('mode',['expiry','config','config_restore','tamper','binding','clock'])
def test_admission_invalidates_fail_closed(tmp_path,mode,monkeypatch):
    life,chat,calls,clock=setup(tmp_path)
    try:
        v=verify(life);life.accept(v['operation_id'])
        if mode=='expiry':clock.advance(86400)
        if mode=='config':chat.configure(True,'mistral/mistral-small','1','.004')
        if mode=='config_restore':
            chat.configure(True,'mistral/mistral-small','1','.004');chat.configure(True,'mistral/mistral-small','1','.005')
        if mode=='tamper':life.storage().db.execute("UPDATE records SET body='{}' WHERE key='admission'")
        if mode=='binding':monkeypatch.setattr('nova.domain.planner_capability.GROUNDING_VERSION','changed')
        if mode=='clock':clock.now-=timedelta(seconds=60)
        assert life.state()['status'] in ('expired','binding_mismatch','verification_failed')
        q=build_request(chat.catalog.get('mistral/mistral-small'),PROBE_GOAL,ToolRegistry(object()))
        assert not chat.catalog.supports_planner(q) and len(calls)==1
    finally:chat.close()

@pytest.mark.parametrize('mode',['stale_config','ttl','superseded','duplicate'])
def test_single_use_exact_submission(tmp_path,mode):
    life,chat,calls,clock=setup(tmp_path)
    try:
        p=life.prepare()
        if mode=='stale_config':chat.configure(True,'mistral/mistral-small','1','.004')
        if mode=='ttl':clock.advance(120)
        if mode=='superseded':life.prepare()
        if mode=='duplicate':life.start(p['operation_id'],p['authorization_id']);life.thread.join(3)
        with pytest.raises(TaskError):life.start(p['operation_id'],p['authorization_id'])
        assert len(calls)==int(mode=='duplicate')
    finally:chat.close()

def test_price_boundary_and_longer_pacing(tmp_path):
    life,chat,calls,clock=setup(tmp_path)
    try:
        chat.catalog.valid_until=clock.now+timedelta(hours=2)
        v=verify(life);assert datetime.fromisoformat(v['expires_at'])==chat.catalog.valid_until
        with pytest.raises(TaskError):life.prepare()
        clock.advance(20);assert life.prepare()['phase']=='prepared' and len(calls)==1
    finally:chat.close()

def test_normal_planner_stays_default_off_and_uses_new_admission(tmp_path):
    from nova.application.planner import PlannerService
    from test_plans import fake_service
    life,chat,calls,clock=setup(tmp_path);tasks,native=fake_service(tmp_path/'tasks')
    planner=PlannerService(chat,tasks.plans)
    try:
        assert planner.base()['block_code']=='PLANNER_CAPABILITY_UNVERIFIED' and not planner.enabled
        v=verify(life);life.accept(v['operation_id'])
        assert planner.base()['block_code'] is None and not planner.enabled and not calls[1:]
        assert not native and tasks.list_tasks()==[] and tasks.plans.listing()['plans']==[]
        assert len(calls)==1 and len(chat.history)==0
    finally:planner.close();tasks.close();chat.close()

def test_authenticated_api_persistence_roundtrip():
    from capability_contract_fixture import fixture
    data=fixture()
    for v in data.values():CapabilityView.model_validate(v)
    assert data['restarted']['status']=='valid'

def test_key_is_protected_and_missing_or_wrong_key_fails_closed(tmp_path,monkeypatch):
    from nova.infrastructure import capability_store as module
    monkeypatch.setattr(module,'_dpapi',lambda data,decrypt=False:data[4:] if decrypt else b'fake'+data)
    path=tmp_path/'cap.sqlite3';store=CapabilityStore(path)
    with store.transaction() as db:store.put(db,'test',{'value':1})
    store.close()
    wrong=CapabilityStore(path,key=b'z'*32)
    with pytest.raises(TaskError):
        with wrong.transaction() as db:wrong.get(db,'test')
    wrong.close();path.with_suffix('.key.dpapi').unlink()
    with pytest.raises(TaskError):CapabilityStore(path)

def test_restart_does_not_replay_running_probe(tmp_path):
    life,chat,calls,clock=setup(tmp_path)
    try:
        p=life.prepare()
        with life.storage().transaction() as db:
            op=life.storage().get(db,p['operation_id']);op.update(phase='running',reservation_state='uncertain',inference_count=1);life.storage().put(db,p['operation_id'],op)
        life.close();life=CapabilityLifecycle(chat,store=CapabilityStore(tmp_path/'capabilities',key=b'x'*32),clock=lambda:clock.now,monotonic=lambda:clock.tick)
        chat.capabilities=life;chat.catalog.lifecycle=life.authorized
        v=life.state();assert v['phase']=='unknown' and v['failure_code']=='CAPABILITY_SESSION_EXPIRED' and not calls
    finally:chat.close()

@pytest.mark.parametrize('field',['schema','prompt','tools','usage'])
def test_exact_contract_binding_changes_invalidate(tmp_path,field,monkeypatch):
    from dataclasses import replace
    from nova.domain.llm import ChatMessage
    life,chat,calls,clock=setup(tmp_path)
    try:
        v=verify(life);life.accept(v['operation_id'])
        q=build_request(chat.catalog.get('mistral/mistral-small'),PROBE_GOAL,life.registry)
        if field=='schema':q=replace(q,response_schema={**q.response_schema,'title':'changed'})
        if field=='prompt':q=replace(q,messages=(ChatMessage('system',q.messages[0].content+' '),q.messages[1]))
        if field=='tools':
            original=life.registry.resolve
            monkeypatch.setattr(life.registry,'resolve',lambda name:replace(original(name),risk='high'))
        if field=='usage':monkeypatch.setattr('nova.application.capability_lifecycle.USAGE_POLICY','changed')
        assert not chat.catalog.supports_planner(q) and len(calls)==1
    finally:chat.close()

def test_invalid_retry_after_blocks_new_submission_without_retry(tmp_path):
    life,chat,calls,clock=setup(tmp_path,retry='99999999')
    try:
        v=verify(life);assert v['phase']=='failed' and v['accounting_valid'] and v['failure_code']=='PROVIDER_RATE_LIMIT'
        clock.advance(60)
        with pytest.raises(TaskError):life.prepare()
        assert len(calls)==1
    finally:chat.close()

def test_corrupt_store_schema_is_actionable_and_never_falls_back(tmp_path):
    life,chat,calls,clock=setup(tmp_path)
    try:
        life.storage().db.execute('DROP TABLE records')
        v=life.state();assert v['status']=='verification_failed' and v['failure_code']=='CAPABILITY_STORE_INVALID'
        with pytest.raises(TaskError):life.prepare()
        assert not calls and chat.store.summary()['requests']==0
    finally:chat.close()
