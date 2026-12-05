"""Synthetic HTTP responses through production SDK/HTTP carrier/auth API/SQLite.
No hosted GitHub endpoint, native adapter or model call is used.
"""
import sys,json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from unittest.mock import patch
from contextlib import contextmanager
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from nova.domain.github_mcp import *
SECRET='github_pat_synthetic_fixture_never_valid_123'

def definitions():
 rows=[]
 for n in NAMES:
  props={k:{'type':'string'} for k in ('owner','repo')}
  if n=='get_file_contents':props.update({k:{'type':'string'} for k in ('path','ref','sha')});props['fields']={'type':'array','items':{'type':'string'}};out={'type':'object','properties':{'content':{'type':'array','items':{'type':'object'}}},'required':['content']}
  else:
   props.update(state={'type':'string','enum':['OPEN','CLOSED'] if n=='list_issues' else ['open','closed','all']},perPage={'type':'integer'},fields={'type':'array','items':{'type':'string'}})
   if n=='list_pull_requests':props['page']={'type':'integer'}
   out={'type':'object','properties':{'issues':{'type':'array'},'totalCount':{'type':'integer'},'pageInfo':{'type':'object'}}} if n=='list_issues' else {'type':'array','items':{'type':'object'}}
  props['owner']['x-mcp-header']='Owner'
  rows.append(dict(name=n,description='Synthetic reviewed-shape fixture',inputSchema=dict(type='object',properties=props,required=['owner','repo'],additionalProperties=False),outputSchema=out))
 return rows
class Response:
 def __init__(self,v,status=200,headers=None):self.status=status;self.headers=headers or [(b'content-type',b'application/json')];self.raw=json.dumps(v).encode()
 def iter_stream(self):yield self.raw
class Pool:
 def __init__(self,pipe):self.pipe=pipe;self.requests=[]
 @contextmanager
 def stream(self,method,url,headers,content,extensions):
  assert method=='POST' and url==ENDPOINT
  h=dict(headers);assert h[b'Authorization']==('Bearer '+SECRET).encode() and h[b'X-MCP-Readonly']==b'true'
  v=parse(content);self.requests.append(v);self.pipe.authorize(lambda:None)
  m=v['method']
  assert '_meta' in v.get('params',{}) or m=='server/discover' or '_meta' in v,v
  if m=='server/discover':data=dict(supportedVersions=[PROTOCOL],capabilities=dict(tools={}),serverInfo=dict(name='synthetic-github',version='fixture'))
  elif m=='tools/list':data=dict(resultType='complete',cacheScope='private',ttlMs=0,tools=definitions())
  elif m=='tools/call':
   assert b'Mcp-Param-Owner' in h
   p=v['params']['arguments'];n=v['params']['name']
   if n=='get_file_contents':
    reference='/'+p['ref'] if 'ref' in p else '/sha/'+p['sha']
    d={'content':[{'type':'text','text':'successfully downloaded'},dict(type='resource',resource=dict(uri='repo://'+p['owner']+'/'+p['repo']+reference+'/contents/'+p['path'],mimeType='text/plain',text='Synthetic bounded text\n'))]}
   elif n=='list_issues':d={'issues':[dict(number=1,title='<script>untrusted</script>',state='OPEN',updated_at='2026-12-05T00:00:00Z')],'totalCount':1,'pageInfo':dict(hasNextPage=False)}
   else:d=[dict(number=2,title='Synthetic pull request',state='open',draft=False,html_url='https://github.com/example/demo/pull/2')]
   data=dict(resultType='complete',isError=False,structuredContent=d,content=[dict(type='text',text=json.dumps(d))])
  else:raise AssertionError(m)
  yield Response(dict(jsonrpc='2.0',id=v['id'],result=data))
 def close(self):pass

def fixture():
 from fastapi.testclient import TestClient
 from nova.api.app import create_app
 from nova.infrastructure.config import Settings
 from nova.infrastructure.capability_store import CapabilityStore
 from nova.integrations.mcp_http import HttpPipe
 pools=[]
 original=HttpPipe.__init__
 def init(self,config):
  original(self,config);self.pool.close();self.pool=Pool(self);pools.append(self.pool)
 with TemporaryDirectory(prefix='can-github-contract-') as folder,patch.object(HttpPipe,'__init__',init):
  root=Path(folder);app=create_app(Settings('c'*64,43210,task_database=root/'tasks',budget_database=root/'budget',permission_management_token='d'*64))
  with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as c:
   service=app.state.tasks.get();service.mcp._store=CapabilityStore(root/'mcp',key=b'm'*32)
   def post(op,data={}):
    r=c.post('/api/v1/plans/mcp/github/'+op,json=data);assert r.status_code==200,(op,r.status_code,r.text,getattr(service.mcp.runtime,'failure_type',None),pools[0].requests if pools else []);return r.json()
   initial=c.get('/api/v1/plans/mcp/github/state').json()
   assert c.post('/api/v1/plans/mcp/github/connect',json={},headers={'x-can-permission-token':'wrong'}).status_code==403
   assert c.post('/api/v1/plans/mcp/github/connect',json={'endpoint':'http://localhost'}).status_code==422
   saved=post('credential',dict(revision=0,secret=SECRET,repositories=['example/demo']))
   assert not saved['connected'] and not service.list_tasks() and not pools
   assert SECRET not in json.dumps(saved)
   post('server-admit',dict(config_sha256=saved['config_sha256']));post('connect');post('discover');listed=post('list-tools');assert len(pools[0].requests)==2
   for t in listed['tools']:
    v=post('tool-admit',dict(name=t['name'],contract_sha256=t['contract_sha256']));assert not next(x for x in v['tools'] if x['name']==t['name'])['enabled']
    post('tool-enable',dict(name=t['name'],revision=0,enabled=True))
   state=service.mcp.github.state();post('permission',dict(revision=state['revision'],enabled=True))
   tasks=[];previews=[]
   for n,p in [('get_file_contents',dict(owner='example',repo='demo',path='README.md',ref='refs/heads/main')),('list_issues',dict(owner='example',repo='demo',state='OPEN',perPage=5)),('list_pull_requests',dict(owner='example',repo='demo',state='open',perPage=5))]:
    before=len(pools[0].requests);v=post('preview',dict(name=n,parameters=p));assert len(pools[0].requests)==before
    previews.append(v);body=dict(ticket=v['ticket'],request_id=str(uuid4()));t=post('submit',body);assert t['status']=='succeeded',t
    assert post('submit',body)==t and len(pools[0].requests)==before+1;tasks.append(t)
   state=service.mcp.github.state();stale=post('preview',dict(name='list_issues',parameters=dict(owner='example',repo='demo',state='OPEN',perPage=1)))
   disconnected=post('disconnect');assert not disconnected['permission_enabled']
   assert c.post('/api/v1/plans/mcp/github/submit',json=dict(ticket=stale['ticket'],request_id=str(uuid4()))).status_code==409
   removed=post('credential-remove',dict(revision=1));assert removed['credential_revision']==2 and not removed['credential_ready']
   for t in tasks:assert service.view(t['action']['task_id'])==t
   assert len(pools[0].requests)==5 and app.state.chat.get().store.summary()['requests']==0
   assert SECRET.encode() not in (root/'mcp').read_bytes() and SECRET.encode() not in (root/'tasks').read_bytes()
   return dict(initial=initial,saved=saved,listed=listed,state=state,disconnected=disconnected,removed=removed,previews=previews,tasks=tasks,requests=5)
if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
