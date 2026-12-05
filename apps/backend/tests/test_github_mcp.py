"""Focused offline MCP B verification; synthetic public-source-shaped fixtures."""
import json,copy,ssl,socket,time,threading
from unittest.mock import patch
import pytest
from nova.domain.github_mcp import *
from nova.domain.tasks import TaskError
from nova.integrations.mcp_http import read_body,HttpPipe,PinnedBackend,GuardedStream
from github_contract_fixture import definitions,fixture,Response,Pool,SECRET
from test_mcp import setup

def test_authenticated_api_sqlite_sdk_http_no_cloud_or_native():
 d=fixture();assert len(d['tasks'])==3 and d['requests']==5
 assert not d['removed']['credential_ready'] and not d['removed']['permission_enabled']

@pytest.mark.parametrize('n,v',[
 ('get_file_contents',dict(owner='example',repo='demo',path='README.md')),
 ('get_file_contents',dict(owner='example',repo='demo',path='../x',ref='refs/heads/main')),
 ('get_file_contents',dict(owner='example',repo='demo',path='.env',ref='refs/heads/main')),
 ('get_file_contents',dict(owner='example',repo='demo',path='x',ref='main')),
 ('get_file_contents',dict(owner='example',repo='demo',path='x',ref='refs/heads/main',sha='a'*40)),
 ('list_issues',dict(owner='example',repo='demo',state='OPEN',perPage=True)),
 ('list_issues',dict(owner='example',repo='demo',state='OPEN',perPage=11)),
 ('list_issues',dict(owner='example',repo='demo',state='OPEN',perPage=1,after='cursor')),
 ('list_pull_requests',dict(owner='example',repo='demo',state='open',perPage=1,page=2)),
 ('create_issue',dict(owner='example',repo='demo')),
])
def test_strict_arguments(n,v):
 with pytest.raises(TaskError):parameters(n,v)

@pytest.mark.parametrize('raw',[b'{"x":1,"x":2}',b'['*17+b']'*17,b'x'*262145,b'{"x":NaN}',b'\xff'])
def test_preparse_bounds(raw):
 with pytest.raises(TaskError):parse(raw)

@pytest.mark.parametrize('change',[lambda d:d.update(name='create_issue'),lambda d:d['inputSchema'].update(pattern='.*'),lambda d:d['inputSchema']['properties'].update(command={'type':'string'}),lambda d:d['inputSchema'].update(required=['owner']),lambda d:d['outputSchema'].update(**{'$ref':'https://untrusted.invalid/schema'}),lambda d:d['outputSchema'].update(**{'$defs':{'loop':{'$ref':'#/$defs/loop'}},'$ref':'#/$defs/loop'})])
def test_contract_changes_fail_closed(change):
 d=copy.deepcopy(definitions()[1]);change(d)
 with pytest.raises(TaskError):definition(d)

def test_schema_and_canonical_projection():
 for d in definitions():definition(d)
 p=parameters('list_issues',dict(owner='example',repo='demo',state='OPEN',perPage=2))
 assert p['fields']==FIELDS['list_issues'];validate_wire('list_issues',p,definitions()[1])
 with pytest.raises(TaskError):validate_wire('list_issues',{**p,'fields':['body']},definitions()[1])

def response(data,content=None):return dict(resultType='complete',isError=False,structuredContent=data,content=content if content is not None else [dict(type='text',text=json.dumps(data))])
def test_file_consistency_binary_directory_and_wrong_reference():
 args=parameters('get_file_contents',dict(owner='example',repo='demo',path='README.md',ref='refs/heads/main'))
 data=dict(content=[dict(type='resource',resource=dict(uri='repo://example/demo/refs/heads/main/contents/README.md',mimeType='text/markdown',text='<img src="remote">'))])
 for content in (None,data['content']):
  result=normalize(TOOLS[0],args,response(data,content),definitions()[0],'');assert result.data['text'].startswith('<img')
 for r in [dict(blob='YWJj'),dict(uri='https://untrusted.invalid/file'),dict(text='x'*12289),dict(mimeType='image/png')]:
  d=copy.deepcopy(data);d['content'][0]['resource'].update(r)
  with pytest.raises(TaskError):normalize(TOOLS[0],args,response(d),definitions()[0],'')
 with pytest.raises(TaskError):normalize(TOOLS[0],args,response(data,[dict(type='text',text='{}')]),definitions()[0],'')
 with pytest.raises(TaskError):normalize(TOOLS[0],args,response(data),definitions()[0],'<img')

def test_lists_are_bounded_and_not_claimed_complete():
 a=parameters('list_pull_requests',dict(owner='example',repo='demo',state='open',perPage=1))
 row=dict(number=1,title='untrusted',state='open',draft=False)
 d=normalize(TOOLS[2],a,response([row]),definitions()[2],'');assert d.data['total'] is None and d.data['has_next'] is None and d.data['completeness']=='page_only'
 for r in ([row,row],[{**row,'body':'unrequested'}],[{**row,'number':True}]):
  with pytest.raises(TaskError):normalize(TOOLS[2],a,response(r),definitions()[2],'')

class Chunks(Response):
 def __init__(self,chunks,headers):self.chunks=chunks;self.headers=headers
 def iter_stream(self):yield from self.chunks

def test_bounded_json_sse_and_no_server_requests():
 v=dict(jsonrpc='2.0',id=1,result={});raw=json.dumps(v).encode()
 assert read_body(Chunks([raw[:5],raw[5:]],[(b'content-type',b'application/json')]),1,lambda:False)==v
 assert read_body(Chunks([b': comment\nid: ignored\nretry: 900\ndata: '+raw+b'\n\n'],[(b'content-type',b'text/event-stream')]),1,lambda:False)==v
 for body,headers in [(b'x'*262145,[(b'content-type',b'application/json')]),(b'data: '+b'x'*65537,[(b'content-type',b'text/event-stream')]),(raw,[(b'content-type',b'application/json'),(b'content-encoding',b'gzip')]),(b'data: {"jsonrpc":"2.0","method":"sampling/createMessage","id":1}\n\n',[(b'content-type',b'text/event-stream')])]:
  with pytest.raises(TaskError):read_body(Chunks([body],headers),1,lambda:False)
 with pytest.raises(TaskError):read_body(Chunks([raw],[(b'content-type',b'application/json')]),1,lambda:True)

@pytest.mark.parametrize('address',['127.0.0.1','10.1.2.3','169.254.1.2','::1','::ffff:127.0.0.1','192.0.2.1','224.0.0.1'])
def test_actual_connect_denies_private_dns(address,monkeypatch):
 pipe=HttpPipe(dict(endpoint=ENDPOINT,protocol=PROTOCOL,secret=SECRET))
 monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,6,'',(address,443))])
 try:
  with pytest.raises(TaskError):PinnedBackend(pipe).connect_tcp('api.githubcopilot.com',443,timeout=1)
 finally:pipe.close()

def test_dns_connect_literal_ip_and_original_tls_sni(monkeypatch):
 import httpcore2
 calls=[]
 class Stream:
  def start_tls(self,ctx,name,timeout):calls.append(('tls',name,ctx.verify_mode));return self
  def write(self,data,timeout):calls.append(('write',data))
  def close(self):pass
 pipe=HttpPipe(dict(endpoint=ENDPOINT,protocol=PROTOCOL,secret=SECRET));stream=Stream()
 monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('140.82.112.1',443))])
 monkeypatch.setattr(httpcore2.SyncBackend,'connect_tcp',lambda self,host,port,**kwargs:(calls.append(('tcp',host,port)) or stream))
 try:
  s=PinnedBackend(pipe).connect_tcp('api.githubcopilot.com',443);tls=s.start_tls(ssl.create_default_context(),'api.githubcopilot.com',1);pipe.value={'method':'server/discover'};tls.write(b'fixed-origin',1)
  assert calls[0]==('tcp','140.82.112.1',443) and calls[1][1]=='api.githubcopilot.com'
  with pytest.raises(TaskError):s.start_tls(ssl._create_unverified_context(),'api.githubcopilot.com',1)
  with pytest.raises(TaskError):PinnedBackend(pipe).connect_tcp('localhost',443)
 finally:pipe.close()

@pytest.mark.parametrize('status,code',[(301,'MCP_REMOTE_REDIRECT_DENIED'),(307,'MCP_REMOTE_REDIRECT_DENIED'),(401,'MCP_REMOTE_UNAUTHORIZED'),(403,'MCP_REMOTE_FORBIDDEN'),(429,'MCP_REMOTE_RATE_LIMITED'),(400,'MCP_REMOTE_INCOMPATIBLE')])
def test_http_errors_no_redirect_retry_or_fallback(status,code):
 from contextlib import contextmanager
 class ErrorPool:
  calls=0
  @contextmanager
  def stream(self,*a,**kw):self.calls+=1;yield Response({},status,[(b'retry-after',b'60')])
  def close(self):pass
 pipe=HttpPipe(dict(endpoint=ENDPOINT,protocol=PROTOCOL,secret=SECRET));pipe.pool.close();pool=ErrorPool();pipe.pool=pool
 try:
  with pytest.raises(TaskError) as e:pipe.send(b'{"jsonrpc":"2.0","id":1,"method":"server/discover"}')
  assert e.value.code==code and pool.calls==1 and pipe.confirmed_failure
  if status==429:
   assert pipe.retry_after==60
   with pytest.raises(TaskError):pipe.send(b'{"jsonrpc":"2.0","id":2,"method":"server/discover"}')
   assert pool.calls==1
 finally:pipe.close();assert pipe.secret=='' and pipe.cleanup_confirmed

def install(g,monkeypatch):
 from nova.integrations.mcp_http import HttpPipe
 original=HttpPipe.__init__
 def init(self,c):original(self,c);self.pool.close();self.pool=Pool(self)
 monkeypatch.setattr(HttpPipe,'__init__',init)
 g.save(0,SECRET,['example/demo']);g.admit_server(g.state()['config_sha256']);g.connect();g.discover();v=g.listing();r=v['tools'][1];g.admit_tool(r['name'],r['contract_sha256']);g.enable(r['name'],0,True);g.grant(g.owner.generation,True)
 return g.preview('list_issues',dict(owner='example',repo='demo',state='OPEN',perPage=1))

def test_permission_actual_write_and_credential_invalidation(tmp_path,monkeypatch):
 t,s,calls=setup(tmp_path);g=s.github
 try:
  p=install(g,monkeypatch);pipe=g.runtime.process;count=len(pipe.pool.requests)
  g.grant(s.generation,False)
  with pytest.raises(TaskError):g.submit(p['ticket'],str(__import__('uuid').uuid4()))
  assert len(pipe.pool.requests)==count and not calls and not t.list_tasks()
  with pytest.raises(TaskError):g.preview('list_issues',dict(owner='other',repo='demo',state='OPEN',perPage=1))
  g.grant(s.generation,True);p=g.preview('list_issues',dict(owner='example',repo='demo',state='OPEN',perPage=1))
  g.remove(1);assert not g.state()['credential_ready'] and pipe.cleanup_confirmed
  with pytest.raises(TaskError):g.submit(p['ticket'],str(__import__('uuid').uuid4()))
 finally:t.close()

def test_actual_dispatch_cancel_before_and_unknown_after(tmp_path,monkeypatch):
 from uuid import uuid4
 t,s,calls=setup(tmp_path);g=s.github
 try:
  p=install(g,monkeypatch);runtime=g.runtime;original=runtime.call
  def cancel_before(name,args,guard,deadline):
   with t.store.transaction() as db:db.execute('UPDATE tasks SET cancel_requested=1 WHERE task_id=?',(s.inflight,))
   return original(name,args,guard,deadline)
  monkeypatch.setattr(runtime,'call',cancel_before)
  v=g.submit(p['ticket'],str(uuid4()));assert v['status']=='cancelled' and runtime.sent_calls==0 and not calls
 finally:t.close()

def test_dpapi_persistence_restart_no_reconnection_or_permission(tmp_path):
 from nova.infrastructure.capability_store import CapabilityStore,_dpapi
 from nova.application.mcp import McpService
 t,s,calls=setup(tmp_path)
 try:
  g=s.github;v=g.save(0,SECRET,['example/demo']);r=g.credential()
  assert _dpapi(__import__('base64').b64decode(r['ciphertext']),True).decode()==SECRET
  assert SECRET not in json.dumps(r)
  s2=McpService(t,store=s._store);v=s2.github.state();assert v['credential_ready'] and not v['connected'] and not v['permission_enabled'] and not calls
  with s._store.transaction() as db:db.execute("UPDATE records SET body='{}' WHERE key='github:credential'")
  with pytest.raises(TaskError):s2.github.state()
 finally:t.close()


def test_unknown_after_actual_write_not_retried(tmp_path,monkeypatch):
 from contextlib import contextmanager
 from uuid import uuid4
 t,s,calls=setup(tmp_path);g=s.github
 try:
  p=install(g,monkeypatch);pipe=g.runtime.process;seen=[]
  class Lost:
   @contextmanager
   def stream(self,*a,**kw):
    pipe.authorize(lambda:seen.append('sent'));raise ConnectionError('synthetic');yield
   def close(self):pass
  pipe.pool=Lost();v=g.submit(p['ticket'],str(uuid4()))
  assert v['status']=='unknown' and seen==['sent'] and not calls
 finally:t.close()

def test_dispatch_gate_revocation_and_stale_schema(tmp_path,monkeypatch):
 from contextlib import contextmanager
 from uuid import uuid4
 t,s,calls=setup(tmp_path);g=s.github
 try:
  p=install(g,monkeypatch);pipe=g.runtime.process;pool=pipe.pool;old=pool.stream
  @contextmanager
  def stream(*a,**kw):
   with pytest.raises(TaskError) as e:g.grant(s.generation,False)
   assert e.value.code=='MCP_BUSY'
   with old(*a,**kw) as response:yield response
  pool.stream=stream
  v=g.submit(p['ticket'],str(uuid4()));assert v['status']=='succeeded' and g.runtime.sent_calls==1 and not calls
  p=g.preview('list_issues',dict(owner='example',repo='demo',state='OPEN',perPage=1))
  g.schemas['list_issues']={**g.schemas['list_issues'],'description':'changed contract'}
  with pytest.raises(TaskError):g.submit(p['ticket'],str(uuid4()))
  assert g.runtime.sent_calls==1 and t.view(v['action']['task_id'])==v
 finally:t.close()

def test_unsupported_input_required_no_followup(tmp_path,monkeypatch):
 from uuid import uuid4
 t,s,calls=setup(tmp_path);g=s.github
 try:
  p=install(g,monkeypatch);runtime=g.runtime;before=runtime.sent_calls
  monkeypatch.setattr(runtime,'call',lambda *a,**kw:dict(resultType='input_required',inputRequests=[]))
  v=g.submit(p['ticket'],str(uuid4()));assert v['status']=='failed' and v['error_code']=='MCP_INPUT_REQUIRED_UNSUPPORTED' and runtime.sent_calls==before and not calls
 finally:t.close()

def test_single_active_profile_and_restart_admissions(tmp_path,monkeypatch):
 from nova.application.mcp import McpService
 t,s,calls=setup(tmp_path);g=s.github
 try:
  install(g,monkeypatch)
  with pytest.raises(TaskError) as e:s.connect()
  assert e.value.code=='MCP_ALREADY_CONNECTED'
  with pytest.raises(TaskError):s.disconnect()
  g.disconnect();s2=McpService(t,store=s._store);v=s2.github.state();assert v['server_admitted'] and not v['connected'] and not v['permission_enabled'] and not v['discovered']
  assert not any(t['discovered'] for t in v['tools']) and not calls
 finally:t.close()

@pytest.mark.parametrize('value',[None,{},dict(profile_sha256='0'*64),{'command':'anything'}])
def test_no_arbitrary_backend_action_contract(value):
 from nova.api.github_schemas import GithubPreviewRequest,CredentialSave
 from pydantic import ValidationError
 with pytest.raises((ValidationError,TaskError)):GithubPreviewRequest.model_validate(dict(name='list_issues',parameters=value))
 with pytest.raises(ValidationError):CredentialSave.model_validate(dict(revision=0,secret=SECRET,repositories=['example/demo'],endpoint='http://localhost'))

def test_connection_failure_cleanup_and_safe_error(tmp_path,monkeypatch):
 t,s,calls=setup(tmp_path);g=s.github
 try:
  g.save(0,SECRET,['example/demo']);g.admit_server(g.state()['config_sha256'])
  def fail(config):raise RuntimeError('do-not-log-'+SECRET)
  g.factory=fail
  with pytest.raises(TaskError) as e:g.connect()
  assert e.value.code=='MCP_REMOTE_OPERATION_FAILED' and SECRET not in str(e.value) and not g.runtime and not calls
 finally:t.close()


def test_tls_no_environment_ca_proxy_or_netrc(monkeypatch,tmp_path):
 from nova.integrations.mcp_http import tls_context
 monkeypatch.setenv('SSL_CERT_FILE',str(tmp_path/'missing'));monkeypatch.setenv('SSL_CERT_DIR',str(tmp_path/'missing'))
 monkeypatch.setenv('HTTPS_PROXY','http://127.0.0.1:1');monkeypatch.setenv('NETRC',str(tmp_path/'missing'))
 c=tls_context();assert c.verify_mode==ssl.CERT_REQUIRED and c.check_hostname and c.cert_store_stats()['x509_ca']>0
 p=HttpPipe(dict(endpoint=ENDPOINT,protocol=PROTOCOL,secret=SECRET))
 try:assert p.pool._proxy is None
 finally:p.close()


def test_retry_after_http_date_and_invalid_are_conservative(monkeypatch):
 from nova.integrations.mcp_http import retry_delay
 from email.utils import formatdate
 monkeypatch.setattr(time,'time',lambda:1000.)
 assert retry_delay(b'90')==90 and retry_delay(formatdate(1120,usegmt=True).encode())==120
 assert retry_delay(b'0')==20 and retry_delay(b'garbage')==float('inf') and retry_delay(b'999999999')==float('inf')
