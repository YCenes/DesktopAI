"""Explicit MCP admission/permission management; existing TaskService executes."""
from dataclasses import asdict
from contextlib import contextmanager
import threading,time,json
from uuid import uuid4
from nova.domain.mcp import *
from nova.domain.tasks import ActionRequest,ExecutionResult,TaskError,identifier
from nova.infrastructure.capability_store import CapabilityStore
from nova.infrastructure.mcp_process import launch_configuration,prepare_sdk_runtime

class McpService:
    def __init__(self,tasks,*,store=None,connection_factory=None,configuration=launch_configuration,clock=time.monotonic):
        self.tasks=tasks;self._store=store;self.factory=connection_factory;self.configuration=configuration;self.clock=clock
        self.path=tasks.store.path.with_name('mcp-admissions.sqlite3');self.lock=threading.RLock();self.gate=threading.Lock();self.runtime=None;self.epoch=None
        self.permission=False;self.generation=0;self.discovered=False;self.tools={};self.tickets={};self.submitted={};self.last_error=None;self.closed=False;self.inflight=None
        self.active_profile='can_help'
        from nova.application.mcp_github import GithubProfile
        self.github=GithubProfile(self)
    def storage(self,create=False):
        if self._store is None:
            if not create and not self.path.exists():return None
            try:self._store=CapabilityStore(self.path)
            except Exception:invalid('MCP_STORE_INVALID')
        return self._store
    def read(self,key):
        store=self.storage()
        if store is None:return None
        with store.transaction() as db:r=store.get(db,key)
        if r is None:return None
        if key=='server' or key.startswith('server:'):
            if type(r) is not dict or set(r)!={'admission_id','config_sha256','policy','admitted_at_ms'} or r['policy']!=POLICY or type(r['config_sha256']) is not str or not re.fullmatch('[a-f0-9]{64}',r['config_sha256']) or type(r['admitted_at_ms']) is not int or not 0<=r['admitted_at_ms']<=2**53-2:invalid('MCP_STORE_INVALID')
            identifier(r['admission_id'])
        elif key=='tools':
            if type(r) is not dict or set(r)!={'ids'} or type(r['ids']) is not dict or set(r['ids'])-set(INPUTS):invalid('MCP_STORE_INVALID')
            for value in r['ids'].values():identifier(value)
        else:self.record(r)
        return r
    def config(self):
        try:return self.configuration()
        except TaskError:raise
        except Exception:invalid('MCP_LAUNCH_UNSAFE')
    @contextmanager
    def mutation(self):
        if not self.gate.acquire(blocking=False):invalid('MCP_BUSY')
        try:
            with self.lock:
                if self.closed:invalid('MCP_CLOSED')
                yield
                self.generation+=1;self.tickets.clear()
        finally:self.gate.release()
        self.tasks.invalidate_windows_approvals()
    @contextmanager
    def execution_lease(self,expected):
        if not self.gate.acquire(blocking=False):invalid('MCP_BUSY')
        try:
            if expected is not None and expected!=self.tasks.policy.version:invalid('PERMISSION_CHANGED')
            yield
        finally:self.gate.release()
    def state(self):
        with self.lock:
            try:_,config_hash=self.config();failure=None
            except TaskError as e:config_hash=None;failure=e.code
            server=self.read('server');index=self.read('tools') or dict(ids={})
            if set(index)!={'ids'} or type(index['ids']) is not dict or len(index['ids'])>2:invalid('MCP_STORE_INVALID')
            rows=[]
            for name in INPUTS:
                record=self.read(index['ids'][name]) if name in index['ids'] else None
                if record:self.record(record)
                d=self.tools.get(name)
                rows.append(dict(tool_id='mcp.can_help.'+name,name=name,description=DESCRIPTIONS[name],input_schema=INPUTS[name],output_schema=OUTPUTS[name],contract_sha256=digest(definition(name)),
                    discovered=d is not None,admission_id=record['admission_id'] if record else None,revision=record['revision'] if record else 0,
                    enabled=bool(record and record['enabled']),admitted=bool(record and server and record['server_admission_id']==server['admission_id'] and record['config_sha256']==config_hash and record['definition']==definition(name))))
            connected=bool(self.active_profile=='can_help' and self.runtime and self.runtime.ready())
            return dict(server_id=SERVER,protocol=PROTOCOL,sdk_version='2.3.0',config_sha256=config_hash,server_admission_id=server['admission_id'] if server else None,
                server_admitted=bool(server and server.get('config_sha256')==config_hash),connected=connected,connection_epoch=self.epoch if connected else None,
                discovered=self.discovered and connected,tool_call_count=self.runtime.sent_calls if connected else 0,permission_enabled=self.permission and connected,revision=self.generation,tools=rows,failure_code=failure or self.last_error or (self.runtime.failure if connected else None))
    def admit_server(self,config_sha256):
        with self.mutation():
            if self.runtime:invalid('MCP_DISCONNECT_REQUIRED')
            _,actual=self.config()
            if actual!=config_sha256:invalid('MCP_CONFIG_CHANGED')
            store=self.storage(True)
            with store.transaction() as db:
                previous=store.get(db,'server')
                if previous and previous['config_sha256']==actual:invalid('MCP_ALREADY_ADMITTED')
                record=dict(admission_id=str(uuid4()),config_sha256=actual,policy=POLICY,admitted_at_ms=time.time_ns()//1000000)
                store.put(db,'server',record);store.put(db,'server:'+record['admission_id'],record)
            self.permission=False
        return self.state()
    def connect(self):
        created=None;stage='preflight'
        try:
            with self.mutation():
                if self.runtime:invalid('MCP_ALREADY_CONNECTED')
                config,h=self.config();server=self.read('server')
                if not server or server['config_sha256']!=h:invalid('MCP_SERVER_NOT_ADMITTED')
                if self.factory is None:
                    stage='sdk_runtime';prepare_sdk_runtime()
                    stage='sdk_import'
                    from nova.integrations.mcp_client import McpConnection
                    factory=McpConnection
                else:factory=self.factory
                stage='connection_init';created=factory(config)
                self.runtime=created;self.active_profile='can_help';self.epoch=str(uuid4());self.discovered=False;self.tools={};self.permission=False;self.last_error=None
            stage='state_response'
            return self.state()
        except Exception as error:
            if created is not None:
                self.permission=False;self.epoch=None;self.discovered=False;self.tools={};self.tickets.clear()
                try:created.close()
                except Exception:
                    self.last_error='MCP_CLEANUP_PENDING';invalid(self.last_error)
                if not created.ended.is_set() or not created.process.cleanup_confirmed:
                    self.last_error='MCP_CLEANUP_PENDING';invalid(self.last_error)
                self.runtime=None
            if isinstance(error,TaskError):
                self.last_error=error.code;raise
            code={'sdk_runtime':'MCP_CONNECT_RUNTIME_FAILED','sdk_import':'MCP_CONNECT_IMPORT_FAILED',
                'connection_init':'MCP_CONNECT_INIT_FAILED','state_response':'MCP_CONNECT_STATE_FAILED'}.get(stage,'MCP_CONNECT_PREFLIGHT_FAILED')
            self.last_error=code
            # Only application-owned stage labels; never exception text, paths,
            # argv, environment values, SDK payloads or credentials.
            raise TaskError(code,f'MCP bağlantısı kurulamadı (aşama: {stage}). Bağlantı durumunu yenileyin; otomatik tekrar yapılmadı.',503) from None
    def discover(self):
        with self.mutation():
            self.connected();self.runtime.discover();self.discovered=True
        return self.state()
    def listing(self):
        with self.mutation():
            self.connected()
            if not self.discovered:invalid('MCP_DISCOVERY_REQUIRED')
            self.tools={};self.tickets.clear()
            rows=self.runtime.list_tools();seen={}
            for d in rows:
                validate_definition(d)
                if d['name'] in seen:invalid('MCP_TOOL_COLLISION')
                seen[d['name']]=d
            if set(seen)!=set(INPUTS):invalid('MCP_TOOL_UNSUPPORTED')
            self.tools=seen
        return self.state()
    def connected(self):
        if self.active_profile!='can_help':invalid('MCP_PROFILE_NOT_ACTIVE')
        if not self.runtime or not self.runtime.ready():invalid('MCP_DISCONNECTED')
        server=self.read('server');_,h=self.config()
        if not server or server['config_sha256']!=h:invalid('MCP_CONFIG_CHANGED')
        return server,h
    def record(self,r):
        if type(r) is not dict or set(r)!={'admission_id','server_admission_id','config_sha256','definition','contract_sha256','revision','enabled'}:invalid('MCP_STORE_INVALID')
        bounded(r,16384)
        d=r['definition']
        if type(d) is not dict or set(d)!={'name','description','inputSchema','outputSchema'} or d['name'] not in INPUTS or not text(d['description'],400) or type(r['config_sha256']) is not str or not re.fullmatch('[a-f0-9]{64}',r['config_sha256']):invalid('MCP_STORE_INVALID')
        identifier(r['admission_id']);identifier(r['server_admission_id']);schema_valid(r['definition']['inputSchema']);schema_valid(r['definition']['outputSchema'])
        if r['contract_sha256']!=digest(r['definition']) or type(r['enabled']) is not bool or type(r['revision']) is not int or not 0<=r['revision']<=2**53-2:invalid('MCP_STORE_INVALID')
        return r
    def admit_tool(self,name,contract_sha256):
        with self.mutation():
            server,h=self.connected()
            if name not in self.tools or digest(self.tools[name])!=contract_sha256:invalid('MCP_SCHEMA_CHANGED')
            d=validate_definition(self.tools[name]);store=self.storage(True)
            with store.transaction() as db:
                index=store.get(db,'tools') or dict(ids={})
                if name in index['ids']:
                    previous=self.record(store.get(db,index['ids'][name]))
                    if previous['config_sha256']==h and previous['contract_sha256']==contract_sha256 and previous['server_admission_id']==server['admission_id']:invalid('MCP_ALREADY_ADMITTED')
                    previous.update(enabled=False,revision=previous['revision']+1);store.put(db,previous['admission_id'],previous)
                r=dict(admission_id=str(uuid4()),server_admission_id=server['admission_id'],config_sha256=h,definition=d,contract_sha256=contract_sha256,revision=0,enabled=False)
                store.put(db,r['admission_id'],r);index['ids'][name]=r['admission_id'];store.put(db,'tools',index)
        return self.state()
    def enable(self,name,revision,enabled):
        with self.mutation():
            if enabled:r=self.current(name)
            else:
                index=self.read('tools') or dict(ids={})
                if name not in index['ids']:invalid('MCP_TOOL_NOT_ADMITTED')
                r=self.record(self.read(index['ids'][name]))
            if type(revision) is not int or revision!=r['revision'] or type(enabled) is not bool:invalid('MCP_STALE')
            r.update(enabled=enabled,revision=revision+1)
            with self.storage().transaction() as db:self.storage().put(db,r['admission_id'],r)
        return self.state()
    def grant(self,revision,enabled):
        with self.mutation():
            if enabled:self.connected()
            if type(revision) is not int or revision!=self.generation or type(enabled) is not bool:invalid('MCP_STALE')
            self.permission=enabled
        return self.state()
    def current(self,name):
        if name not in INPUTS:invalid('MCP_TOOL_UNKNOWN')
        index=self.read('tools') or dict(ids={});aid=index['ids'].get(name)
        r=self.record(self.read(aid)) if aid else None
        server,h=self.connected()
        if not r or r['server_admission_id']!=server['admission_id'] or r['config_sha256']!=h or r['definition']!=definition(name) or name not in self.tools:invalid('MCP_TOOL_NOT_ADMITTED')
        return r
    def bound(self,action,current=False):
        if action.tool_id.startswith('mcp.github.'):return self.github.bound(action,current)
        args=action.arguments;validate_arguments(action.tool_id,args)
        r=self.read(args.tool_admission_id)
        if not r:invalid('MCP_TOOL_NOT_ADMITTED')
        self.record(r)
        if r['server_admission_id']!=args.server_admission_id or r['config_sha256']!=args.config_sha256 or r['contract_sha256']!=args.contract_sha256 or r['definition']['name']!=action.tool_id.rsplit('.',1)[1]:invalid('MCP_IDENTITY_MISMATCH')
        if current:
            actual=self.current(r['definition']['name'])
            if self.epoch!=args.connection_epoch or actual['admission_id']!=r['admission_id'] or not actual['enabled'] or actual['revision']!=args.revision:invalid('MCP_STALE')
            if not self.permission:invalid('MCP_PERMISSION_DENIED')
        return r
    def preview(self,name,parameters):
        with self.lock:
            bounded(parameters,1024)
            if name not in INPUTS:invalid('MCP_TOOL_UNKNOWN')
            validate_value(parameters,INPUTS[name]);r=self.current(name)
            if not r['enabled']:invalid('MCP_TOOL_DISABLED')
            if not self.permission:invalid('MCP_PERMISSION_DENIED')
            args=McpArguments(r['server_admission_id'],r['admission_id'],self.epoch,r['revision'],r['config_sha256'],r['contract_sha256'],json.loads(json.dumps(parameters)))
            token=str(uuid4());self.tickets[token]=(name,args,self.generation,self.clock()+120)
            while len(self.tickets)>20:self.tickets.pop(next(iter(self.tickets)))
            return dict(ticket=token,tool_id='mcp.can_help.'+name,arguments=asdict(args),ttl_seconds=120)
    def submit(self,ticket,request_id):
        identifier(ticket);identifier(request_id)
        with self.lock:
            if request_id in self.submitted:
                if self.submitted[request_id]!=ticket:invalid('MCP_REQUEST_REPLAY')
                return self.tasks.view(request_id)
            t=self.tickets.get(ticket)
            if not t or t[2]!=self.generation or self.clock()>=t[3]:invalid('MCP_PREVIEW_STALE')
            action=ActionRequest(request_id,str(uuid4()),'mcp.can_help.'+t[0],t[1],SCOPE);self.bound(action,True)
            del self.tickets[ticket];self.submitted[request_id]=ticket
            while len(self.submitted)>64:self.submitted.pop(next(iter(self.submitted)))
        return self.tasks.create(action)
    def execute(self,action,deadline,expected):
        if action.tool_id.startswith('mcp.github.'):return self.github.execute(action,deadline,expected)
        with self.execution_lease(expected):
            self.bound(action,True);runtime=self.runtime;self.inflight=action.task_id
            def gate(value,send):
                with self.lock:
                    self.bound(action,True)
                    with self.tasks.store.transaction() as db:
                        if self.tasks.store.row(db,action.task_id)['cancel_requested']:invalid('MCP_CANCELLED_BEFORE_DISPATCH')
                    if expected!=self.tasks.policy.version or value.get('params',{}).get('name')!=action.tool_id.rsplit('.',1)[1] or value['params'].get('arguments')!=action.arguments.parameters:invalid('MCP_DISPATCH_DENIED')
                    send()
            try:
                result=runtime.call(action.tool_id.rsplit('.',1)[1],action.arguments.parameters,gate,deadline)
                if result.get('resultType')=='input_required':invalid('MCP_INPUT_REQUIRED_UNSUPPORTED')
                if result.get('isError') is True:invalid('MCP_TOOL_ERROR')
                details=normalize_result(action.tool_id,result)
                return ExecutionResult('succeeded','Örnek destek kataloğu sonucu alındı; gerçek makine ölçümü değildir.',False,details)
            except TaskError as e:
                self.last_error=e.code
                if not runtime.call_dispatched:
                    with self.tasks.store.transaction() as db:
                        if self.tasks.store.row(db,action.task_id)['cancel_requested']:invalid('MCP_CANCELLED_BEFORE_DISPATCH')
                if runtime.call_dispatched and (e.code in ('MCP_TIMEOUT','MCP_CONNECTION_LOST','MCP_CANCELLED_AFTER_DISPATCH') or runtime.failure):
                    return ExecutionResult('unknown','MCP isteğinin tamamlanması doğrulanamadı; otomatik tekrar yok.',False)
                raise
            finally:self.inflight=None
    def cancel_task(self,task_id,commit):
        # Called only for an executing MCP action, never for an unrelated process.
        with self.lock:commit();runtime=self.runtime if self.inflight==task_id else None
        if runtime:runtime.cancel()
    def disconnect(self,profile='can_help'):
        # Connection loss invalidates queued authority before cleanup. An in-flight
        # caller stays unknown; it is not silently retried on a replacement server.
        runtime=self.runtime
        if runtime and self.active_profile!=profile:invalid('MCP_PROFILE_NOT_ACTIVE')
        if not self.gate.acquire(blocking=False):
            if self.inflight and runtime:runtime.cancel()
            else:invalid('MCP_BUSY')
            if not self.gate.acquire(timeout=1):invalid('MCP_CLEANUP_PENDING')
        try:
            with self.lock:
                self.permission=False;self.epoch=None;self.discovered=False;self.tools={};self.tickets.clear();self.generation+=1
        finally:self.gate.release()
        if runtime:
            runtime.close()
            if not runtime.ended.is_set() or not runtime.process.cleanup_confirmed:invalid('MCP_CLEANUP_PENDING')
        with self.lock:self.runtime=None
        self.tasks.invalidate_windows_approvals();return self.state()
    def close(self):
        try:
            self.closed=True;self.permission=False;self.tickets.clear()
            if self.runtime:
                self.runtime.close()
                if not self.runtime.ended.is_set() or not self.runtime.process.cleanup_confirmed:invalid('MCP_CLEANUP_PENDING')
        finally:
            if self._store:self._store.close();self._store=None
