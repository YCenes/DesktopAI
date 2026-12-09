"""Reviewed HTTP profile controller; shares MCP locks, SDK and TaskService."""
from dataclasses import asdict
from uuid import uuid4
import base64,json,time,re
from nova.domain.github_mcp import *
from nova.domain.tasks import ActionRequest,ExecutionResult,TaskError,identifier
from nova.infrastructure.capability_store import _dpapi

def managed(method):
    from functools import wraps
    @wraps(method)
    def call(self,*args,**kwargs):
        before=self.runtime
        if not self.runtime or self.runtime.ready():self.owner.last_error=None
        try:return method(self,*args,**kwargs)
        except Exception as error:
            precondition=isinstance(error,TaskError) and error.code in ('MCP_BUSY','MCP_ALREADY_CONNECTED','MCP_SERVER_NOT_ADMITTED','MCP_DISCOVERY_REQUIRED','MCP_PROFILE_NOT_ACTIVE','MCP_STALE','MCP_CONFIG_CHANGED')
            if method.__name__ in ('connect','discover','listing') and not precondition:
                try:self.record_failure(method.__name__,error)
                except Exception:pass # diagnostic storage never replaces the original failure
                if self.runtime:
                    self.runtime.failure=self.runtime.failure or (error.code if isinstance(error,TaskError) else 'MCP_REMOTE_OPERATION_FAILED')
                    self.runtime.close()
                with self.owner.lock:
                    self.owner.permission=False;self.owner.discovered=False;self.owner.epoch=None;self.owner.tickets.clear();self.owner.generation+=1;self.schemas={}
            if method.__name__=='connect' and self.runtime is not None and self.runtime is not before:
                self.runtime.close();self.owner.permission=False;self.owner.epoch=None
                if not self.runtime.ended.is_set() or not self.runtime.process.cleanup_confirmed:
                    self.owner.last_error='MCP_CLEANUP_PENDING';invalid(self.owner.last_error)
                self.owner.runtime=None
            self.owner.last_error=error.code if isinstance(error,TaskError) else 'MCP_REMOTE_OPERATION_FAILED'
            if isinstance(error,TaskError):raise
            invalid(self.owner.last_error)
    return call

class GithubProfile:
    def __init__(self,owner):self.owner=owner;self.schemas={};self.factory=None;self.cooldown_until=0.;self.last_diagnostic=None
    def record_failure(self,operation,error):
        # The first terminal failure survives later buttons; no response text/input.
        runtime=self.runtime
        code=runtime.failure if runtime and runtime.failure else error.code if isinstance(error,TaskError) else 'MCP_REMOTE_OPERATION_FAILED'
        if self.last_diagnostic and runtime and not runtime.ready() and self.last_diagnostic['error_code']==code:return
        observation=getattr(getattr(runtime,'process',None),'observation',{})
        category='authentication' if code in ('MCP_REMOTE_UNAUTHORIZED','MCP_REMOTE_FORBIDDEN') else 'schema' if 'SCHEMA' in code or code in ('MCP_TOOL_UNSUPPORTED','MCP_TOOL_COLLISION') else 'timeout' if 'TIMEOUT' in code else 'protocol' if 'PROTOCOL' in code or code in ('MCP_METHOD_UNSUPPORTED','MCP_REMOTE_INCOMPATIBLE') else 'transport' if any(x in code for x in ('CONNECT','CONNECTION','TRANSPORT','DISCONNECTED','TLS','DNS','ADDRESS','HTTP','CONTENT','ENCODING','STREAM')) else 'configuration' if any(x in code for x in ('CONFIG','CREDENTIAL','ADMITTED','ALREADY','SDK')) else 'unknown'
        d=dict(diagnostic_id=str(uuid4()),operation=operation,error_code=code,category=category,
            method=observation.get('method'),http_status=observation.get('http_status'),response_kind=observation.get('response_kind'),jsonrpc_error_code=observation.get('jsonrpc_error_code'),server_versions=observation.get('server_versions'),unrecognized_version=observation.get('unrecognized_version',False),resource_limit=getattr(error,'resource_limit',None) or getattr(runtime,'resource_limit',None),validation_locations=getattr(runtime,'validation_locations',[])[:8],credential_revision=self.credential()['revision'],recorded_at_ms=time.time_ns()//1000000)
        validate_diagnostic(d);self.last_diagnostic=d
        with self.owner.storage(True).transaction() as db:self.put(db,'connection-diagnostic',d)
    def cooldown(self):
        if self.runtime and getattr(self.runtime.process,'cooldown_until',0):self.cooldown_until=max(self.cooldown_until,self.runtime.process.cooldown_until)
        if time.monotonic()<self.cooldown_until:invalid('MCP_REMOTE_RATE_LIMITED')
    @property
    def runtime(self):return self.owner.runtime if self.owner.active_profile==PROFILE else None
    def read(self,key):
        s=self.owner.storage()
        if not s:return None
        with s.transaction() as db:r=s.get(db,'github:'+key)
        if r is None:return None
        if type(r) is not dict:invalid('MCP_STORE_INVALID')
        if key=='server' or key.startswith('server:'):
            if set(r)!={'admission_id','config_sha256'} or not re.fullmatch('[a-f0-9]{64}',str(r['config_sha256'])):invalid('MCP_STORE_INVALID')
            identifier(r['admission_id'])
        elif key.startswith(('tool:','admission:')):
            if set(r)!={'admission_id','server_admission_id','credential_revision','contract_sha256','definition','revision','enabled'} or type(r['enabled']) is not bool:invalid('MCP_STORE_INVALID')
            for k in ('admission_id','server_admission_id'):identifier(r[k])
            for k in ('revision','credential_revision'):
                if type(r[k]) is not int or not 0<=r[k]<=2**53-2:invalid('MCP_STORE_INVALID')
            definition(r['definition'])
            if digest(r['definition'])!=r['contract_sha256']:invalid('MCP_STORE_INVALID')
        elif key=='connection-diagnostic':validate_diagnostic(r)
        elif key!='credential':invalid('MCP_STORE_INVALID')
        return r
    def put(self,db,key,value):self.owner.storage(True).put(db,'github:'+key,value)
    def credential(self):
        r=self.read('credential')
        if r is None:return dict(revision=0,ciphertext=None,repositories=[])
        if set(r)!={'revision','ciphertext','repositories'} or type(r['revision']) is not int or not 0<=r['revision']<=2**53-2 or type(r['repositories']) is not list or len(r['repositories'])>10 or r['ciphertext'] is not None and (type(r['ciphertext']) is not str or len(r['ciphertext'])>8192):invalid('MCP_CREDENTIAL_INVALID')
        for repo in r['repositories']:
            if type(repo) is not str or len(repo.split('/'))!=2 or repository(*repo.split('/'))!=repo:invalid('MCP_CREDENTIAL_INVALID')
        return r
    def config_hash(self,c):return digest(dict(profile=PROFILE_HASH,credential_revision=c['revision'],repositories=c['repositories']))
    @managed
    def save(self,revision,secret,repositories):
        if type(secret) is not str or not secret.startswith('github_pat_') or not 20<=len(secret)<=1024 or any(not 33<=ord(c)<=126 for c in secret):invalid('MCP_CREDENTIAL_INVALID')
        if type(repositories) is not list or not 1<=len(repositories)<=10:invalid('MCP_REPOSITORY_INVALID')
        repos=[]
        for r in repositories:
            if type(r) is not str or len(r.split('/'))!=2:invalid('MCP_REPOSITORY_INVALID')
            repos.append(repository(*r.split('/')))
        if len(set(repos))!=len(repos):invalid('MCP_REPOSITORY_INVALID')
        cipher=base64.b64encode(_dpapi(secret.encode())).decode()
        return self._credential_change(revision,cipher,sorted(repos))
    @managed
    def remove(self,revision):return self._credential_change(revision,None,[])
    def _credential_change(self,revision,cipher,repos):
        # Existing in-flight lease => BUSY, never claim a revocation happened.
        with self.owner.mutation():
            c=self.credential()
            if type(revision) is not int or revision!=c['revision']:invalid('MCP_STALE')
            if self.runtime:
                self.runtime.close()
                if not self.runtime.ended.is_set() or not self.runtime.process.cleanup_confirmed:invalid('MCP_CLEANUP_PENDING')
                self.owner.runtime=None;self.owner.epoch=None;self.owner.permission=False
            with self.owner.storage(True).transaction() as db:self.put(db,'credential',dict(revision=revision+1,ciphertext=cipher,repositories=repos))
            self.schemas={}
        return self.state()
    def state(self):
        c=self.credential();server=self.read('server');connected=bool(self.runtime and self.runtime.ready());tools=[]
        for n in NAMES:
            r=self.read('tool:'+n);schema=self.schemas.get(n) if connected and self.owner.discovered else None
            tools.append(dict(name=n,tool_id='mcp.github.'+n,discovered=schema is not None,schema=schema,
                contract_sha256=digest(schema) if schema else r['contract_sha256'] if r else None,
                admission_id=r['admission_id'] if r else None,revision=r['revision'] if r else 0,
                admitted=bool(r and r['credential_revision']==c['revision'] and server and r['server_admission_id']==server['admission_id']),enabled=bool(r and r['enabled'] and r['credential_revision']==c['revision'])))
        stage='failed' if self.runtime and not connected else 'tools_ready' if connected and self.owner.discovered and len(self.schemas)==3 else 'protocol_verified' if connected and self.owner.discovered else 'client_ready' if connected else 'disconnected'
        # A persisted failure survives restart, but is not a failure of this runtime.
        diagnostic_current=bool(stage=='failed' and self.last_diagnostic and self.runtime and self.runtime.failure==self.last_diagnostic['error_code'])
        return dict(connection_stage=stage,diagnostic=self.last_diagnostic or self.read('connection-diagnostic'),diagnostic_current=diagnostic_current,profile_id=PROFILE,endpoint=ENDPOINT,protocol=PROTOCOL,profile_sha256=PROFILE_HASH,config_sha256=self.config_hash(c),
            credential_ready=bool(c['ciphertext']),credential_revision=c['revision'],repositories=c['repositories'],server_admitted=bool(server and server['config_sha256']==self.config_hash(c)),
            connected=connected,connection_epoch=self.owner.epoch if connected else None,discovered=bool(connected and self.owner.discovered),permission_enabled=bool(connected and self.owner.permission),
            revision=self.owner.generation,tool_call_count=self.runtime.sent_calls if self.runtime else 0,tools=tools,failure_code=(self.runtime.failure if self.runtime else None) or self.owner.last_error)
    @managed
    def admit_server(self,config_sha256):
        with self.owner.mutation():
            c=self.credential()
            if self.read('server') and self.read('server')['config_sha256']==config_sha256:invalid('MCP_ALREADY_ADMITTED')
            if not c['ciphertext'] or config_sha256!=self.config_hash(c):invalid('MCP_CONFIG_CHANGED')
            if self.owner.runtime:invalid('MCP_DISCONNECT_REQUIRED')
            r=dict(admission_id=str(uuid4()),config_sha256=config_sha256)
            with self.owner.storage(True).transaction() as db:self.put(db,'server',r);self.put(db,'server:'+r['admission_id'],r)
        return self.state()
    @managed
    def connect(self):
        with self.owner.mutation():
            self.cooldown()
            if self.owner.runtime:invalid('MCP_ALREADY_CONNECTED')
            c=self.credential();server=self.read('server')
            if not c['ciphertext'] or not server or server['config_sha256']!=self.config_hash(c):invalid('MCP_SERVER_NOT_ADMITTED')
            from nova.infrastructure.mcp_process import prepare_sdk_runtime
            prepare_sdk_runtime()
            from nova.integrations.mcp_client import McpConnection
            from nova.integrations.mcp_http import HttpPipe
            secret=_dpapi(base64.b64decode(c['ciphertext'],validate=True),True).decode('ascii')
            config=dict(endpoint=ENDPOINT,protocol=PROTOCOL,secret=secret)
            try:r=self.factory(config) if self.factory else McpConnection(config,process_factory=HttpPipe,remote=True)
            finally:config.pop('secret',None);secret=''
            self.owner.runtime=r;self.owner.active_profile=PROFILE;self.owner.epoch=str(uuid4());self.owner.discovered=False;self.owner.permission=False;self.owner.last_error=None;self.schemas={};self.last_diagnostic=None
        return self.state()
    def ready(self):
        self.cooldown()
        c=self.credential();s=self.read('server')
        if not self.runtime:invalid('MCP_DISCONNECTED')
        if not self.runtime.ready():self.runtime.fail(self.runtime.failure or 'MCP_DISCONNECTED')
        if not c['ciphertext'] or not s or s['config_sha256']!=self.config_hash(c):invalid('MCP_CONFIG_CHANGED')
        return c,s
    @managed
    def discover(self):
        with self.owner.mutation():self.ready();self.runtime.discover();self.owner.discovered=True
        return self.state()
    @managed
    def listing(self):
        with self.owner.mutation():
            self.ready();self.schemas={}
            if not self.owner.discovered:invalid('MCP_DISCOVERY_REQUIRED')
            rows=self.runtime.list_tools();d={}
            for raw in rows:
                definition(raw)
                if raw['name'] in d:invalid('MCP_TOOL_COLLISION')
                d[raw['name']]=raw
            if set(d)!=set(NAMES):invalid('MCP_REMOTE_SCHEMA_CHANGED')
            self.schemas=d
            from mcp.shared.inbound import find_invalid_x_mcp_header,x_mcp_header_map
            for n,raw in d.items():
                if find_invalid_x_mcp_header(raw['inputSchema']):invalid('MCP_REMOTE_SCHEMA_UNSUPPORTED')
                self.runtime.process.param_maps[n]=x_mcp_header_map(raw['inputSchema'])
        return self.state()
    @managed
    def admit_tool(self,name,contract_sha256):
        with self.owner.mutation():
            c,s=self.ready();d=self.schemas.get(name)
            if not d or digest(d)!=contract_sha256:invalid('MCP_REMOTE_SCHEMA_CHANGED')
            old=self.read('tool:'+name)
            if old and old['contract_sha256']==contract_sha256 and old['credential_revision']==c['revision'] and old['server_admission_id']==s['admission_id']:invalid('MCP_ALREADY_ADMITTED')
            r=dict(admission_id=str(uuid4()),server_admission_id=s['admission_id'],credential_revision=c['revision'],contract_sha256=contract_sha256,definition=d,revision=0,enabled=False)
            with self.owner.storage(True).transaction() as db:self.put(db,'tool:'+name,r);self.put(db,'admission:'+r['admission_id'],r)
        return self.state()
    @managed
    def enable(self,name,revision,enabled):
        with self.owner.mutation():
            r=self.read('tool:'+name)
            if not r or r['revision']!=revision or type(enabled) is not bool:invalid('MCP_STALE')
            if enabled:self.current(name)
            r={**r,'enabled':enabled,'revision':revision+1}
            with self.owner.storage(True).transaction() as db:self.put(db,'tool:'+name,r);self.put(db,'admission:'+r['admission_id'],r)
        return self.state()
    @managed
    def grant(self,revision,enabled):
        with self.owner.mutation():
            if enabled:self.ready()
            if type(enabled) is not bool or revision!=self.owner.generation:invalid('MCP_STALE')
            self.owner.permission=enabled
        return self.state()
    def current(self,name):
        if name not in NAMES:invalid('MCP_TOOL_UNKNOWN')
        c,s=self.ready();r=self.read('tool:'+name)
        if not r or r['credential_revision']!=c['revision'] or r['server_admission_id']!=s['admission_id'] or self.schemas.get(name)!=r['definition']:invalid('MCP_REMOTE_SCHEMA_CHANGED')
        return r
    def bound(self,a,current=False):
        validate_arguments(a.tool_id,a.arguments);v=a.arguments;r=self.read('admission:'+v.tool_admission_id)
        if not r or r['contract_sha256']!=v.contract_sha256 or r['server_admission_id']!=v.server_admission_id or r['credential_revision']!=v.credential_revision or digest(r['definition'])!=r['contract_sha256']:invalid('MCP_IDENTITY_MISMATCH')
        validate_wire(a.tool_id.rsplit('.',1)[1],v.parameters,r['definition'])
        if current:
            now=self.current(a.tool_id.rsplit('.',1)[1])
            if now['admission_id']!=v.tool_admission_id or now['revision']!=v.revision or not now['enabled'] or v.connection_epoch!=self.owner.epoch:invalid('MCP_STALE')
            if not self.owner.permission:invalid('MCP_PERMISSION_DENIED')
            if repository(v.parameters['owner'],v.parameters['repo']) not in self.credential()['repositories']:invalid('MCP_REPOSITORY_DENIED')
        return r
    @managed
    def preview(self,name,values):
        with self.owner.lock:
            p=parameters(name,values);r=self.current(name)
            args=GithubArguments(PROFILE_HASH,r['credential_revision'],r['server_admission_id'],r['admission_id'],self.owner.epoch,r['revision'],r['contract_sha256'],p)
            a=ActionRequest(str(uuid4()),str(uuid4()),'mcp.github.'+name,args,SCOPE);self.bound(a,True)
            ticket=str(uuid4());self.owner.tickets[ticket]=(a.tool_id,args,self.owner.generation,self.owner.clock()+120)
            while len(self.owner.tickets)>20:self.owner.tickets.pop(next(iter(self.owner.tickets)))
            return dict(ticket=ticket,tool_id=a.tool_id,arguments=asdict(args),ttl_seconds=120)
    @managed
    def submit(self,ticket,request_id):
        identifier(ticket);identifier(request_id)
        with self.owner.lock:
            if request_id in self.owner.submitted:
                if self.owner.submitted[request_id]!=ticket:invalid('MCP_REQUEST_REPLAY')
                return self.owner.tasks.view(request_id)
            p=self.owner.tickets.get(ticket)
            if not p or p[0] not in TOOLS or p[2]!=self.owner.generation or self.owner.clock()>=p[3]:invalid('MCP_PREVIEW_STALE')
            a=ActionRequest(request_id,str(uuid4()),p[0],p[1],SCOPE);self.bound(a,True)
            del self.owner.tickets[ticket];self.owner.submitted[request_id]=ticket
            while len(self.owner.submitted)>64:self.owner.submitted.pop(next(iter(self.owner.submitted)))
        return self.owner.tasks.create(a)
    def execute(self,a,deadline,expected):
        with self.owner.execution_lease(expected):
            r=self.bound(a,True);runtime=self.runtime;self.owner.inflight=a.task_id
            def gate(value,write):
                with self.owner.lock:
                    if time.monotonic()>=deadline:invalid('MCP_DISPATCH_DEADLINE')
                    self.bound(a,True)
                    with self.owner.tasks.store.transaction() as db:
                        if self.owner.tasks.store.row(db,a.task_id)['cancel_requested']:invalid('MCP_CANCELLED_BEFORE_DISPATCH')
                    if self.owner.tasks.policy.version!=expected or value.get('params',{}).get('arguments')!=a.arguments.parameters:invalid('MCP_DISPATCH_DENIED')
                    write()
            try:
                result=runtime.call(a.tool_id.rsplit('.',1)[1],a.arguments.parameters,gate,deadline)
                if result.get('resultType')=='input_required':invalid('MCP_INPUT_REQUIRED_UNSUPPORTED')
                if result.get('isError'):tool_error(result,getattr(runtime.process,'observation',{}))
                secret=runtime.process.secret
                details=normalize(a.tool_id,a.arguments.parameters,result,r['definition'],secret)
                return ExecutionResult('succeeded','GitHub salt okunur sonucu alındı; içerik yerel geçmişte saklanır.',False,details)
            except TaskError as e:
                self.owner.last_error=e.code
                if runtime.call_dispatched and not runtime.process.confirmed_failure and (runtime.failure or e.code in ('MCP_TIMEOUT','MCP_CONNECTION_LOST')):return ExecutionResult('unknown','GitHub isteğinin sonucu doğrulanamadı; otomatik tekrar yok.',False)
                raise
            finally:self.owner.inflight=None

    @managed
    def disconnect(self):
        if self.runtime:self.cooldown_until=max(self.cooldown_until,getattr(self.runtime.process,'cooldown_until',0))
        self.owner.disconnect(PROFILE);self.schemas={}
        return self.state()
