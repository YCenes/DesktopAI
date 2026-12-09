"""Fixed-origin HTTP carrier for the existing SDK session. No auth discovery."""
import ipaddress,socket,ssl,threading,queue,time,json
import httpcore2
from nova.domain.github_mcp import ENDPOINT,PROTOCOL,NAMES,PUBLIC_VERSIONS,parse,bound,limit_error
from nova.domain.mcp import invalid
from nova.domain.tasks import TaskError

def observe_versions(value,observation):
    if type(value) is not dict:return
    node=value.get('result')
    versions=node.get('supportedVersions') if type(node) is dict else None
    if versions is None and type(value.get('error')) is dict:
        data=value['error'].get('data')
        versions=data.get('supported') if type(data) is dict else None
    if versions is None:return
    if type(versions) is not list or len(versions)>8:observation['unrecognized_version']=True;return
    observation['server_versions']=list(dict.fromkeys(v for v in versions if type(v) is str and v in PUBLIC_VERSIONS))
    observation['unrecognized_version']=any(type(v) is not str or v not in PUBLIC_VERSIONS for v in versions)

def error_code(response,observation):
    """Optional bounded numeric diagnostic; never retain a server error message."""
    if not any(k.lower()==b'content-type' and v.split(b';',1)[0].strip().lower()==b'application/json' for k,v in response.headers):return None
    raw=bytearray()
    try:
        for chunk in response.iter_stream():
            if len(raw)+len(chunk)>4096:return None
            raw.extend(chunk)
        v=parse(bytes(raw),4096)
        observe_versions(v,observation)
        code=v.get('error',{}).get('code') if type(v) is dict and type(v.get('error')) is dict else None
        return code if type(code) is int and -(2**31)<=code<2**31 else None
    except Exception:return None

def retry_delay(raw):
    if type(raw) is not bytes or len(raw)>128:return float('inf')
    try:
        if raw.isdigit():delay=int(raw)
        else:
            from email.utils import parsedate_to_datetime
            date=parsedate_to_datetime(raw.decode('ascii'))
            if date.tzinfo is None:return float('inf')
            delay=max(0,date.timestamp()-time.time())
        return max(20,delay) if delay<=86400 else float('inf')
    except (ValueError,TypeError,OverflowError,UnicodeError):return float('inf')

def tls_context():
    # Windows trust stores, explicitly loaded: never OpenSSL SSL_CERT_FILE/DIR.
    if not hasattr(ssl,'enum_certificates'):invalid('MCP_REMOTE_TLS_UNAVAILABLE')
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    roots=bytearray()
    for store in ('CA','ROOT'):
        for cert,encoding,trust in ssl.enum_certificates(store):
            if encoding=='x509_asn' and (trust is True or ssl.Purpose.SERVER_AUTH.oid in trust):roots.extend(cert)
    if not roots:invalid('MCP_REMOTE_TLS_UNAVAILABLE')
    context.load_verify_locations(cadata=bytes(roots))
    return context

class PinnedBackend(httpcore2.SyncBackend):
    def __init__(self,owner):self.owner=owner
    def connect_tcp(self,host,port,timeout=None,**kwargs):
        if host!='api.githubcopilot.com' or port!=443:invalid('MCP_REMOTE_ENDPOINT_DENIED')
        results=queue.Queue(1)
        def resolve():
            try:results.put(socket.getaddrinfo(host,port,type=socket.SOCK_STREAM))
            except Exception:results.put(None)
        if self.owner.dns_thread and self.owner.dns_thread.is_alive():invalid('MCP_REMOTE_DNS_BUSY')
        thread=threading.Thread(target=resolve,daemon=True,name='can-mcp-dns');self.owner.dns_thread=thread;thread.start()
        try:addresses=results.get(timeout=min(3,timeout or 3))
        except queue.Empty:invalid('MCP_REMOTE_DNS_TIMEOUT')
        def permitted(address):
            ip=ipaddress.ip_address(address)
            return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified or ip.is_loopback or ip.is_link_local or ip.is_private or getattr(ip,'ipv4_mapped',None) is not None or getattr(ip,'sixtofour',None) is not None or getattr(ip,'teredo',None) is not None or ip in ipaddress.ip_network('64:ff9b::/96') or ip in ipaddress.ip_network('64:ff9b:1::/48'))
        if not addresses or len(addresses)>32 or any(not permitted(a[4][0]) for a in addresses):invalid('MCP_REMOTE_ADDRESS_DENIED')
        # Literal IP is the actual connect destination; TLS still uses original SNI.
        stream=super().connect_tcp(addresses[0][4][0],port,timeout=timeout,**kwargs)
        return GuardedStream(stream,self.owner,False)

class GuardedStream:
    def __init__(self,stream,owner,tls):self.stream=stream;self.owner=owner;self.tls=tls;self.first=True;owner.stream=self
    def read(self,max_bytes,timeout=None):return self.stream.read(max_bytes,timeout)
    def write(self,buffer,timeout=None):
        if self.tls and self.first:
            self.first=False
            self.owner.authorize(lambda:self.stream.write(buffer,timeout))
        else:self.stream.write(buffer,timeout)
    def start_tls(self,ssl_context,server_hostname=None,timeout=None):
        if server_hostname not in ('api.githubcopilot.com',b'api.githubcopilot.com') or ssl_context.verify_mode!=ssl.CERT_REQUIRED or not ssl_context.check_hostname:invalid('MCP_REMOTE_TLS_DENIED')
        return GuardedStream(self.stream.start_tls(ssl_context,server_hostname,timeout),self.owner,True)
    def get_extra_info(self,info):return self.stream.get_extra_info(info)
    def close(self):self.stream.close()

def response_message(raw,request_id,*,discovery=False):
    v=parse(raw,discovery=discovery)
    if type(v) is not dict or v.get('jsonrpc')!='2.0' or type(v.get('id')) is not type(request_id) or v.get('id')!=request_id or ('result' in v)==('error' in v) or set(v)-{'jsonrpc','id','result','error'}:invalid('MCP_REMOTE_PROTOCOL_INVALID')
    return v

def read_body(response,request_id,cancelled,*,discovery=False):
    headers={k.decode().lower():v.decode('ascii','ignore') for k,v in response.headers}
    if headers.get('content-encoding','identity')!='identity':invalid('MCP_REMOTE_ENCODING_UNSUPPORTED')
    content_type=headers.get('content-type','').split(';')[0].strip();buf=bytearray();total=0;event=[]
    if content_type not in ('application/json','text/event-stream'):invalid('MCP_REMOTE_CONTENT_TYPE')
    for chunk in response.iter_stream():
        if cancelled():invalid('MCP_CANCELLED_AFTER_DISPATCH')
        total+=len(chunk)
        if total>262144:limit_error('transport','response_bytes',262144,total)
        buf.extend(chunk)
        if content_type=='text/event-stream':
            while b'\n' in buf:
                line,_,rest=buf.partition(b'\n');buf=bytearray(rest);line=line.rstrip(b'\r')
                if len(line)>65536:limit_error('sse','sse_line_bytes',65536,len(line))
                if not line:
                    if event:return response_message(b'\n'.join(event),request_id,discovery=discovery)
                    continue
                if line.startswith(b':'):continue
                if line.startswith(b'data:'):
                    event.append(line[5:].lstrip(b' '))
                    size=sum(map(len,event))
                    if size>65536:limit_error('sse','sse_event_bytes',65536,size)
                elif line.startswith((b'id:',b'retry:')):continue # never resume or retry
                elif line!=b'event: message':invalid('MCP_REMOTE_PROTOCOL_INVALID')
            if len(buf)>65536:limit_error('sse','sse_line_bytes',65536,len(buf))
    if content_type=='text/event-stream':invalid('MCP_REMOTE_STREAM_INCOMPLETE')
    return response_message(bytes(buf),request_id,discovery=discovery)

class HttpPipe:
    """Same send/inbox carrier interface as owned stdio; never starts a process."""
    def __init__(self,configuration):
        if configuration.get('endpoint')!=ENDPOINT or configuration.get('protocol')!=PROTOCOL:invalid('MCP_REMOTE_ENDPOINT_DENIED')
        self.secret=configuration['secret'];self.inbox=queue.Queue(16);self.fault=None;self.cleanup_confirmed=False;self.closed=False;self.stream=None
        self.guard=None;self.on_dispatch=None;self.value=None;self.confirmed_failure=False;self.requests=0;self.retry_after=None;self.cooldown_until=0.;self.param_maps={};self.dns_thread=None
        self.observation=dict(method=None,http_status=None,response_kind=None,jsonrpc_error_code=None,server_versions=None,unrecognized_version=False)
        self.pool=httpcore2.ConnectionPool(ssl_context=tls_context(),network_backend=PinnedBackend(self),retries=0,max_connections=1,max_keepalive_connections=0)
    def alive(self):return not self.closed
    def authorize(self,write):
        if self.closed:invalid('MCP_DISCONNECTED')
        if self.value.get('method')=='tools/call':
            if not self.guard or not self.on_dispatch:invalid('MCP_DISPATCH_DENIED')
            self.guard(self.value,lambda:(self.on_dispatch(),write()))
        else:write()
    def send(self,raw):
        if time.monotonic()<self.cooldown_until:invalid('MCP_REMOTE_RATE_LIMITED')
        v=parse(raw.rstrip(b'\n'),16384);self.value=v;self.confirmed_failure=False
        method=v.get('method')
        if method not in ('server/discover','tools/list','tools/call'):invalid('MCP_METHOD_DENIED')
        self.observation=dict(method=method,http_status=None,response_kind=None,jsonrpc_error_code=None,server_versions=None,unrecognized_version=False)
        headers=[(b'Host',b'api.githubcopilot.com'),(b'Authorization',('Bearer '+self.secret).encode('ascii')),(b'Content-Type',b'application/json'),(b'Accept',b'application/json, text/event-stream'),(b'Accept-Encoding',b'identity'),(b'MCP-Protocol-Version',PROTOCOL.encode()),(b'Mcp-Method',method.encode()),(b'X-MCP-Readonly',b'true'),(b'X-MCP-Tools',','.join(NAMES).encode())]
        if method=='tools/call':
            name=v.get('params',{}).get('name')
            if name not in NAMES:invalid('MCP_TOOL_UNKNOWN')
            headers.append((b'Mcp-Name',name.encode()))
            from mcp.shared.inbound import mcp_param_headers
            for k,value in mcp_param_headers(self.param_maps.get(name,{}),v['params']['arguments']).items():headers.append((k.encode('ascii'),value.encode('ascii')))
        self.requests+=1
        try:
            with self.pool.stream('POST',ENDPOINT,headers=headers,content=raw.rstrip(b'\n'),extensions={'timeout':{'connect':3.,'read':8.,'write':3.,'pool':.1}}) as response:
                self.observation['http_status']=response.status
                media=[v.split(b';',1)[0].strip().lower() for k,v in response.headers if k.lower()==b'content-type']
                self.observation['response_kind']='json' if media==[b'application/json'] else 'sse' if media==[b'text/event-stream'] else 'other'
                if response.status!=200:
                    self.confirmed_failure=True
                    self.observation['jsonrpc_error_code']=error_code(response,self.observation)
                    if response.status==429:
                        hints=[v for k,v in response.headers if k.lower()==b'retry-after']
                        self.retry_after=retry_delay(hints[0]) if len(hints)==1 else 20 if not hints else float('inf')
                        self.cooldown_until=time.monotonic()+self.retry_after
                    invalid({401:'MCP_REMOTE_UNAUTHORIZED',403:'MCP_REMOTE_FORBIDDEN',429:'MCP_REMOTE_RATE_LIMITED',400:'MCP_REMOTE_INCOMPATIBLE'}.get(response.status,'MCP_REMOTE_REDIRECT_DENIED' if 300<=response.status<400 else 'MCP_REMOTE_HTTP_ERROR'))
                message=read_body(response,v['id'],lambda:self.closed,discovery=method in ('server/discover','tools/list'))
                observe_versions(message,self.observation)
                code=message.get('error',{}).get('code') if type(message.get('error')) is dict else None
                if type(code) is int and -(2**31)<=code<2**31:self.observation['jsonrpc_error_code']=code
                if self.secret and self.secret in json.dumps(message,ensure_ascii=False):invalid('MCP_REMOTE_SECRET_ECHO')
                if method=='tools/list' and 'result' in message:
                    from nova.domain.github_mcp import definition
                    result=message['result']
                    rows=result.get('tools') if type(result) is dict else None
                    if type(rows) is not list:invalid('MCP_REMOTE_SCHEMA_CHANGED')
                    if len(rows)>16:limit_error('discovery','tool_count',16,len(rows))
                    for row in rows:definition(row)
                self.inbox.put_nowait(message)
        except TaskError:raise
        except httpcore2.TimeoutException:invalid('MCP_REMOTE_HTTP_TIMEOUT')
        except httpcore2.ConnectError as e:
            cause=e
            for _ in range(4):
                if isinstance(cause,ssl.SSLError):invalid('MCP_REMOTE_TLS_FAILED')
                cause=getattr(cause,'__cause__',None)
            invalid('MCP_REMOTE_CONNECT_FAILED')
        except (httpcore2.NetworkError,httpcore2.ProtocolError):invalid('MCP_REMOTE_TRANSPORT_FAILED')
    def close(self):
        self.closed=True
        if self.stream:
            try:self.stream.close()
            except Exception:pass
        try:self.pool.close()
        finally:
            self.secret='';self.cleanup_confirmed=True
            try:self.inbox.put_nowait(None)
            except queue.Full:pass
