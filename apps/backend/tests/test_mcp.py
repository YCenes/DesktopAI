"""Bounded real SDK stdio server tests. No LLM or real user data."""
from pathlib import Path
import time,json,pytest
from uuid import uuid4
from nova.domain.mcp import *
from nova.domain.tasks import TaskError
from nova.infrastructure.mcp_process import launch_configuration,OwnedProcess
from nova.integrations.mcp_client import McpConnection
from nova.infrastructure.capability_store import CapabilityStore
from test_plans import fake_service

def setup(tmp_path):
    tasks,calls=fake_service(tmp_path/'tasks')
    tasks.mcp._store=CapabilityStore(tmp_path/'mcp',key=b'm'*32)
    return tasks,tasks.mcp,calls
def connected(service):
    v=service.state();service.admit_server(v['config_sha256']);service.connect()
    try:service.discover()
    except TaskError as e:pytest.fail(f'{e.code}: {service.runtime.failure_type}; stderr_bytes={service.runtime.process.stderr_bytes}')
    try:return service.listing()
    except TaskError as e:pytest.fail(f'{e.code}: {service.runtime.failure_type}; stderr_bytes={service.runtime.process.stderr_bytes}')
def enabled(service,name='search_topics'):
    v=connected(service);tool=next(x for x in v['tools'] if x['name']==name)
    v=service.admit_tool(name,tool['contract_sha256']);assert not next(x for x in v['tools'] if x['name']==name)['enabled']
    service.enable(name,0,True);return service.grant(service.generation,True)

def test_owned_process_start_stop():
    config,_=launch_configuration();p=OwnedProcess(config)
    try:assert p.alive()
    finally:p.close()
    assert not p.alive()
    assert p.cleanup_confirmed

def test_fixed_launch_does_not_inherit_credentials(monkeypatch):
    monkeypatch.setenv('AI_GATEWAY_API_KEY','synthetic-never-pass')
    config,_=launch_configuration()
    assert set(config['environment'])<={'SystemRoot','WINDIR','TEMP','TMP'}
    assert config['arguments'][:2]==['-I','-S']
    assert Path(config['arguments'][2]).name=='mcp_stdio_entry.py'
    changed={**config,'arguments':['-c','forbidden']}
    with pytest.raises(TaskError):OwnedProcess(changed)

def test_sdk_version_mismatch_fails_before_launch(monkeypatch):
    import nova.infrastructure.mcp_process as module
    monkeypatch.setattr(module.importlib.metadata,'version',lambda _: '0.0.0')
    with pytest.raises(TaskError) as e:launch_configuration()
    assert e.value.code=='MCP_SDK_VERSION'

def test_real_modern_stdio_discovery_and_call(tmp_path):
    t,s,native=setup(tmp_path)
    try:
        assert not s.state()['connected'] and not s.permission
        v=enabled(s);assert v['protocol']=='2026-07-28' and v['tool_call_count']==0 and not native and not t.list_tasks()
        import win32job
        assert win32job.QueryInformationJobObject(s.runtime.process.job,win32job.JobObjectBasicAccountingInformation)['ActiveProcesses']==1
        shape={}
        original=s.runtime.call
        def observed(*a,**kw):
            raw=original(*a,**kw);shape.update({k:type(v).__name__ for k,v in raw.items()});shape['meta_keys']=list((raw.get('_meta') or {}).keys());return raw
        s.runtime.call=observed
        preview=s.preview('search_topics',dict(category='all',limit=3))
        result=s.submit(preview['ticket'],str(uuid4()))
        assert result['status']=='succeeded',(result['error_code'],shape)
        assert result['result']['details']['data']['ids']==list(TOPICS)
        assert not native and s.runtime.sent_calls==1
        process=s.runtime.process;s.disconnect();assert not process.alive()
        assert process.cleanup_confirmed
        assert t.view(result['action']['task_id'])==result
    finally:t.close()

@pytest.mark.parametrize('raw',[b'{}',b'{"jsonrpc":"2.0","id":1,"id":2}',b'x'*65537,b'{"jsonrpc":"2.0","result":NaN}',b'['*100+b']'*100,b'\xff'])
def test_frame_bounds_before_sdk(raw):
    with pytest.raises(TaskError):parse_frame(raw)

@pytest.mark.parametrize('parameters',[{},dict(category='all',limit=True),dict(category='all',limit=0),dict(category='all',limit=4),dict(category='other',limit=1),dict(category='all',limit=1,command='x')])
def test_strict_parameters(parameters):
    with pytest.raises(TaskError):validate_value(parameters,INPUTS['search_topics'])

def test_authenticated_api_sqlite_real_stdio():
    from mcp_contract_fixture import fixture
    v=fixture();assert len(v['history']['tasks'])==2

def test_permission_revocation_stale_epoch_and_duplicate(tmp_path):
    t,s,calls=setup(tmp_path)
    try:
        enabled(s);p=s.preview('search_topics',dict(category='all',limit=1))
        s.grant(s.generation,False)
        with pytest.raises(TaskError):s.submit(p['ticket'],str(uuid4()))
        assert s.runtime.sent_calls==0 and not t.list_tasks()
        s.grant(s.generation,True);p=s.preview('search_topics',dict(category='all',limit=1));rid=str(uuid4())
        v=s.submit(p['ticket'],rid);assert s.submit(p['ticket'],rid)==v and s.runtime.sent_calls==1
        p=s.preview('search_topics',dict(category='all',limit=1));s.disconnect();s.connect();s.discover();s.listing()
        assert not s.permission
        with pytest.raises(TaskError):s.submit(p['ticket'],str(uuid4()))
        assert t.view(rid)==v and not calls
    finally:t.close()

def test_preview_ttl_and_config_change(tmp_path):
    t,s,calls=setup(tmp_path)
    try:
        enabled(s);now=[100.];s.clock=lambda:now[0]
        p=s.preview('search_topics',dict(category='memory',limit=1));now[0]+=120
        with pytest.raises(TaskError):s.submit(p['ticket'],str(uuid4()))
        original=s.configuration;s.configuration=lambda:(original()[0],'0'*64)
        with pytest.raises(TaskError):s.preview('search_topics',dict(category='memory',limit=1))
        assert s.runtime.sent_calls==0 and not calls
    finally:t.close()

@pytest.mark.parametrize('change',['extra','mutation','annotation','schema','cycle_schema'])
def test_untrusted_schema_does_not_authorize(change):
    from copy import deepcopy
    from nova.domain.mcp import definition,validate_definition
    v=deepcopy(definition('search_topics'))
    if change=='extra':v['permissions']=['all']
    if change=='mutation':v['name']='set_output_volume'
    if change=='annotation':v['annotations']={'readOnlyHint':True}
    if change=='schema':v['inputSchema']['additionalProperties']=True
    if change=='cycle_schema':v['inputSchema']={'$ref':'http://untrusted.invalid/schema'}
    with pytest.raises(TaskError):validate_definition(v)

@pytest.mark.parametrize('change',['text','extra','size','wrong_ids','private','meta'])
def test_result_normalization_is_independent(change):
    from nova.domain.mcp import normalize_result
    v=dict(resultType='complete',isError=False,content=[],structuredContent=dict(ids=['memory_basics'],data_origin='demo'))
    if change=='text':v['content']=[dict(type='resource',uri='file:///private')]
    if change=='extra':v['permissions']=True
    if change=='size':v['content']=[dict(type='text',text='x'*4097)]
    if change=='wrong_ids':v['structuredContent']['ids']=['secret']
    if change=='private':v['structuredContent']['path']='private'
    if change=='meta':v['_meta']={'arbitrary':'secret'}
    with pytest.raises(TaskError):normalize_result('mcp.can_help.search_topics',v)

def test_restart_without_connection_preserves_history(tmp_path):
    from nova.infrastructure.capability_store import CapabilityStore
    from nova.application.mcp import McpService
    t,s,calls=setup(tmp_path);enabled(s)
    p=s.preview('search_topics',dict(category='memory',limit=1));result=s.submit(p['ticket'],str(uuid4()));path=s._store.path;s.close()
    fresh=McpService(t,store=CapabilityStore(path,key=b'm'*32));t.mcp=fresh;t.registry.mcp=fresh
    try:
        state=fresh.state();assert not state['connected'] and not state['permission_enabled'] and state['tool_call_count']==0
        assert t.view(result['action']['task_id'])==result
    finally:t.close()

def test_unknown_input_required_and_bad_result_never_retry(tmp_path):
    from nova.domain.mcp import invalid
    t,s,calls=setup(tmp_path)
    try:
        enabled(s);runtime=s.runtime;attempts=[]
        def uncertain(*args):
            attempts.append(1);runtime.call_dispatched=True;invalid('MCP_TIMEOUT')
        runtime.call=uncertain
        p=s.preview('search_topics',dict(category='all',limit=1));r=s.submit(p['ticket'],str(uuid4()))
        assert r['status']=='unknown' and len(attempts)==1 and not calls
        def input_required(*args):attempts.append(1);return {'resultType':'input_required'}
        runtime.call=input_required
        p=s.preview('search_topics',dict(category='all',limit=1));r=s.submit(p['ticket'],str(uuid4()))
        assert r['status']=='failed' and r['error_code']=='MCP_INPUT_REQUIRED_UNSUPPORTED' and len(attempts)==2
    finally:t.close()

def test_actual_wire_guard_is_rechecked(tmp_path):
    t,s,calls=setup(tmp_path)
    try:
        enabled(s);original=s.runtime.call
        def changed(name,args,guard,deadline):
            def denied(value,emit):
                with s.lock:s.permission=False
                guard(value,emit)
            return original(name,args,denied,deadline)
        s.runtime.call=changed
        p=s.preview('search_topics',dict(category='all',limit=1));r=s.submit(p['ticket'],str(uuid4()))
        assert r['status']=='failed' and s.runtime.sent_calls==0 and not calls,r
    finally:t.close()

def test_cancel_before_wire_and_revocation_worker_lease(tmp_path):
    import threading
    t,s,calls=setup(tmp_path)
    try:
        enabled(s);entered=threading.Event();release=threading.Event();original=s.runtime.call
        def waiting(*a):entered.set();release.wait(1);return original(*a)
        s.runtime.call=waiting
        p=s.preview('search_topics',dict(category='all',limit=1));rid=str(uuid4());out=[]
        th=threading.Thread(target=lambda:out.append(s.submit(p['ticket'],rid)));th.start();assert entered.wait(2)
        with pytest.raises(TaskError) as e:s.grant(s.generation,False)
        assert e.value.code=='MCP_BUSY'
        t.execution.cancel(rid);release.set();th.join(3)
        assert out and out[0]['status']=='cancelled' and s.runtime.sent_calls==0 and not calls,out
    finally:t.close()

def test_signed_admission_tampering_rejected(tmp_path):
    t,s,calls=setup(tmp_path)
    try:
        enabled(s)
        with s.storage().transaction() as db:db.execute("UPDATE records SET body='{}' WHERE key='server'")
        with pytest.raises(TaskError):s.state()
        assert s.runtime.sent_calls==0
    finally:t.close()

@pytest.mark.parametrize('scenario',['server_request','wrong_id','error','input_required','timeout'])
def test_sdk_transport_policy_without_another_server(scenario):
    """Synthetic pipe endpoint; real SDK session, no executable or native call."""
    import queue,time
    from nova.integrations.mcp_client import McpConnection
    from nova.domain.mcp import definition
    class Pipe:
        def __init__(self,_):self.inbox=queue.Queue();self.fault=None;self.cleanup_confirmed=False;self.methods=[]
        def alive(self):return not self.cleanup_confirmed
        def send(self,raw):
            v=parse_frame(raw[:-1]);method=v['method'];self.methods.append(method)
            assert method!='initialize' and '_meta' in v.get('params',{})
            if method=='server/discover':
                r=dict(supportedVersions=['2026-07-28'],capabilities={'tools':{}},serverInfo={'name':'fixture','version':'1.0.0'})
            elif method=='tools/list':
                import mcp_types as types
                r=types.ListToolsResult(tools=[types.Tool.model_validate(definition(n)) for n in INPUTS]).model_dump(by_alias=True,exclude_none=True)
            elif method=='tools/call':
                if scenario=='timeout':return
                if scenario=='server_request':self.inbox.put(dict(jsonrpc='2.0',id=99,method='sampling/createMessage',params={}));return
                if scenario=='error':self.inbox.put(dict(jsonrpc='2.0',id=v['id'],error={'code':-32602,'message':'synthetic'}));return
                if scenario=='wrong_id':self.inbox.put(dict(jsonrpc='2.0',id=999,result={}));return
                r={'resultType':'input_required','requestState':'synthetic'}
            else:return
            self.inbox.put(dict(jsonrpc='2.0',id=v['id'],result=r))
        def close(self):self.cleanup_confirmed=True;self.inbox.put(None)
    runtime=McpConnection({},process_factory=Pipe)
    try:
        runtime.discover();runtime.list_tools()
        if scenario=='input_required':
            r=runtime.call('search_topics',dict(category='all',limit=1),lambda v,send:send(),time.monotonic()+1)
            assert r['resultType']=='input_required'
        else:
            with pytest.raises(TaskError) as e:runtime.call('search_topics',dict(category='all',limit=1),lambda v,send:send(),time.monotonic()+.15)
            if scenario=='error':assert e.value.code=='MCP_PROTOCOL_REJECTED'
        assert runtime.process.methods.count('tools/call')==1
        assert [m for m in runtime.process.methods if m!='notifications/cancelled']==['server/discover','tools/list','tools/call']
        assert runtime.process.methods.count('notifications/cancelled')<=1
    finally:runtime.close()
    assert runtime.process.cleanup_confirmed
