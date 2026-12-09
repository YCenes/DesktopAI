"""Official SDK session over a bounded, CAN-owned stdio/process transport."""
import asyncio,concurrent.futures,threading,time,queue,json
import anyio
import mcp_types as types
from pydantic import TypeAdapter
WIRE=TypeAdapter(types.JSONRPCMessage)
from mcp.client.session import ClientSession
from mcp.shared.message import SessionMessage
from mcp.shared.exceptions import MCPError
from nova.domain.mcp import PROTOCOL,parse_frame,invalid
from nova.infrastructure.mcp_process import OwnedProcess
from nova.domain.tasks import TaskError

class McpConnection:
    def __init__(self,configuration,*,process_factory=OwnedProcess,remote=False):
        from nova.domain.mcp_profiles import PROFILES
        profile=PROFILES['github_remote_read_v1' if remote else 'can_help']
        self.remote=remote;self.connect_limit=profile.operation_seconds;self.call_limit=profile.call_seconds;self.tool_limit=16 if remote else 8
        self.process=None;self.session=None;self.loop=None;self.stop=None;self.failure=None;self.failure_type=None;self.started=threading.Event();self.ended=threading.Event();self.send_guard=None;self.call_id=None;self.sent_calls=0;self.active_seconds=0.;self.allowed='connect';self.closing=False
        self.factory=process_factory;self.configuration=configuration;self.pending=set();self.pending_lock=threading.Lock();self.call_dispatched=False;self.confirmed_error=None;self.connection_stage='owned_process'
        self.validation_locations=[]
        self.resource_limit=None
        self.thread=threading.Thread(target=self._thread,daemon=True,name='can-mcp-io');start=time.monotonic();self.thread.start()
        if not self.started.wait(self.connect_limit):self.close();invalid('MCP_CONNECT_TIMEOUT')
        self.active_seconds=time.monotonic()-start
        if self.failure:self.close();invalid(self.failure)
    def _thread(self):
        try:asyncio.run(self._main())
        except BaseException as e:
            stage_code='MCP_CONNECT_PROCESS_FAILED' if self.connection_stage=='owned_process' else 'MCP_CONNECT_SESSION_FAILED'
            self.failure=self.failure or (e.code if isinstance(e,TaskError) else stage_code);self.failure_type=self.failure_type or type(e).__name__
        finally:
            if self.process:self.process.close()
            self.started.set();self.ended.set()
    async def _main(self):
        self.loop=asyncio.get_running_loop();self.stop=asyncio.Event()
        self.process=await asyncio.to_thread(self.factory,self.configuration)
        self.connection_stage='stdio_session'
        rsend,rrecv=anyio.create_memory_object_stream(16);wsend,wrecv=anyio.create_memory_object_stream(16)
        async def reader():
            try:
                while not self.closing:
                    try:raw=await asyncio.to_thread(self.process.inbox.get,True,.1)
                    except queue.Empty:continue
                    if raw is None:invalid(self.process.fault or 'MCP_CONNECTION_LOST')
                    # No server requests. No subscriptions or unsolicited pushes.
                    if 'method' in raw:invalid('MCP_UNSUPPORTED_SERVER_MESSAGE')
                    if raw.get('id') is None or not set(raw)<={'jsonrpc','id','result','error'}:invalid()
                    if ('result' in raw)==('error' in raw):invalid()
                    with self.pending_lock:
                        key=(type(raw['id']),raw['id'])
                        if key not in self.pending:invalid('MCP_RESPONSE_ID_INVALID')
                        self.pending.remove(key)
                    if 'error' in raw:self.confirmed_error=raw['id']
                    await rsend.send(SessionMessage(WIRE.validate_python(raw)))
            except BaseException as e:
                self.resource_limit=self.resource_limit or getattr(e,'resource_limit',None)
                self.failure=self.failure or getattr(e,'code','MCP_CONNECTION_LOST');self.failure_type=self.failure_type or type(e).__name__;self.stop.set()
        async def writer():
            try:
                async for item in wrecv:
                    raw=item.message.model_dump_json(by_alias=True,exclude_unset=True).encode('utf8')
                    value=parse_frame(raw);method=value.get('method')
                    if method not in ('server/discover','tools/list','tools/call','notifications/cancelled'):invalid('MCP_METHOD_DENIED')
                    if method=='tools/call':
                        if self.allowed!='call' or self.send_guard is None:invalid('MCP_DISPATCH_DENIED')
                        if self.call_id is not None:invalid('MCP_DUPLICATE_CALL')
                        self.call_id=value['id']
                        def dispatch():
                            if self.remote:
                                self.process.guard=self.send_guard
                                with self.pending_lock:
                                    if self.pending:invalid('MCP_BUSY')
                                    self.pending.add((type(value['id']),value['id']))
                                def on_dispatch():self.call_dispatched=True;self.sent_calls+=1
                                self.process.on_dispatch=on_dispatch
                                return self.process.send(raw+b'\n')
                            def emit():
                                self.call_dispatched=True
                                with self.pending_lock:
                                    if self.pending:invalid('MCP_BUSY')
                                    self.pending.add((type(value['id']),value['id']))
                                self.process.send(raw+b'\n')
                            self.send_guard(value,emit)
                        await asyncio.to_thread(dispatch)
                        if not self.remote:self.sent_calls+=1
                    else:
                        if method=='notifications/cancelled':
                            if value.get('params',{}).get('requestId')!=self.call_id:invalid('MCP_CANCELLATION_INVALID')
                        elif (method=='server/discover' and self.allowed!='discover') or (method=='tools/list' and self.allowed!='list'):invalid('MCP_METHOD_DENIED')
                        if method!='notifications/cancelled':
                            with self.pending_lock:
                                if self.pending:invalid('MCP_BUSY')
                                self.pending.add((type(value['id']),value['id']))
                        await asyncio.to_thread(self.process.send,raw+b'\n')
            except BaseException as e:
                self.resource_limit=self.resource_limit or getattr(e,'resource_limit',None)
                self.failure=self.failure or getattr(e,'code','MCP_CONNECTION_LOST');self.failure_type=self.failure_type or type(e).__name__;self.stop.set()
        async with anyio.create_task_group() as group:
            group.start_soon(reader);group.start_soon(writer)
            async with ClientSession(rrecv,wsend,client_info=types.Implementation(name='CAN',version='1.0.0')) as session:
                self.session=session;self.started.set();await self.stop.wait()
            group.cancel_scope.cancel()
    def ready(self):return not self.closing and self.failure is None and self.session is not None and self.process is not None and self.process.alive()
    def fail(self,code):
        if self.remote and code=='MCP_REMOTE_DATA_LIMIT' and self.resource_limit:
            from nova.domain.github_mcp import limit_error
            limit_error(**self.resource_limit)
        invalid(code)
    def _rpc(self,call,timeout,phase):
        if not self.ready():self.fail(self.failure or 'MCP_DISCONNECTED')
        if timeout<=0:invalid('MCP_CONNECT_TIMEOUT')
        self.allowed=phase;self.confirmed_error=None
        future=asyncio.run_coroutine_threadsafe(call(),self.loop)
        try:
            until=time.monotonic()+max(.001,timeout)
            while True:
                if self.failure:
                    future.cancel();self.fail(self.failure)
                try:return future.result(timeout=min(.025,max(.001,until-time.monotonic())))
                except concurrent.futures.TimeoutError:
                    if time.monotonic()>=until:raise
        except concurrent.futures.TimeoutError:
            future.cancel();self.failure='MCP_TIMEOUT';self.close();invalid('MCP_TIMEOUT')
        except MCPError as error:
            if self.confirmed_error is not None:
                code=getattr(self.process,'observation',{}).get('jsonrpc_error_code')
                invalid('MCP_METHOD_UNSUPPORTED' if code==-32601 else 'MCP_PROTOCOL_UNSUPPORTED' if code==-32022 else 'MCP_PROTOCOL_REJECTED')
            self.failure=self.failure or 'MCP_CONNECTION_LOST';self.close();self.fail(self.failure)
        except BaseException as error:
            self.resource_limit=self.resource_limit or getattr(error,'resource_limit',None)
            if self.remote:
                from pydantic import ValidationError
                if isinstance(error,ValidationError):
                    # Only recognized public field locations; never inputs/messages.
                    public={'supportedVersions','capabilities','tools','resultType','ttlMs','cacheScope','serverInfo','name','version','inputSchema','outputSchema'}
                    self.validation_locations=['.'.join(str(x) if type(x) is int and 0<=x<16 else x if type(x) is str and x in public else '?' for x in e['loc'][:5])[:96] or '?' for e in error.errors(include_input=False,include_url=False)[:8]]
                    self.failure=self.failure or 'MCP_RESPONSE_SCHEMA_INVALID'
            self.failure_type=self.failure_type or type(error).__name__
            self.failure=self.failure or (error.code if isinstance(error,TaskError) else 'MCP_PROTOCOL_ERROR');self.close();self.fail(self.failure)
        finally:self.allowed='idle'
    def discover(self):
        start=time.monotonic()
        async def run():
            raw=await self.session.send_discover(PROTOCOL)
            result=types.DiscoverResult.model_validate(raw)
            if PROTOCOL not in result.supported_versions or result.capabilities.tools is None:invalid('MCP_PROTOCOL_UNSUPPORTED')
            self.session.adopt(result)
            return dict(protocol=PROTOCOL,server_name='CAN örnek destek kataloğu',server_version='1.0.0')
        try:return self._rpc(run,self.connect_limit-self.active_seconds,'discover')
        finally:self.active_seconds+=time.monotonic()-start
    def list_tools(self):
        start=time.monotonic()
        async def run():
            rows=[];cursor=None;seen=set()
            for _ in range(2):
                result=await self.session.list_tools(params=types.PaginatedRequestParams(cursor=cursor) if cursor else None)
                rows.extend(t.model_dump(by_alias=True,exclude_none=True) for t in result.tools)
                if len(rows)>self.tool_limit:
                    if self.remote:
                        from nova.domain.github_mcp import limit_error
                        limit_error('discovery','tool_count',self.tool_limit,len(rows))
                    invalid('MCP_DATA_LIMIT')
                cursor=result.next_cursor
                if not cursor:return rows
                if cursor in seen:invalid('MCP_CURSOR_INVALID')
                seen.add(cursor)
            invalid('MCP_DATA_LIMIT')
        try:return self._rpc(run,self.connect_limit-self.active_seconds,'list')
        finally:self.active_seconds+=time.monotonic()-start
    def call(self,name,parameters,guard,deadline):
        self.send_guard=guard;self.call_id=None;self.call_dispatched=False
        async def run():
            value=await self.session.call_tool(name,parameters,read_timeout_seconds=min(self.call_limit,max(.001,deadline-time.monotonic())),allow_input_required=True)
            return value.model_dump(by_alias=True,exclude_none=True)
        try:return self._rpc(run,min(self.call_limit,deadline-time.monotonic()),'call')
        finally:self.send_guard=None
    def cancel(self):
        # SDK courtesy cancellation on abandoned request; owned process cleanup is
        # the terminal boundary. Cancellation is never a success assertion.
        self.failure='MCP_CANCELLED_AFTER_DISPATCH';self.close()
    def close(self):
        self.closing=True
        if self.process:self.process.close()
        if self.loop and self.stop and not self.loop.is_closed():
            try:self.loop.call_soon_threadsafe(self.stop.set)
            except RuntimeError:pass
        if self.thread is not threading.current_thread():self.thread.join(.5)
