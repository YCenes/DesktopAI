"""Representative nullable/inline-resource schema, NOT a captured hosted body."""
import sys,json
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import contextmanager
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from github_contract_fixture import definitions,Pool,Response,SECRET

def representative_definitions():
 rows=definitions()
 # The reviewed file-result shape has directory/null/content unions and nested
 # resource blocks. Existing anyOf/properties/items support is sufficient.
 text={'type':'string'}
 resource=dict(type='object',properties=dict(type=dict(const='resource'),resource=dict(type='object',properties=dict(uri=text,mimeType=text,text=dict(anyOf=[text,dict(type='null')])))))
 rows[0]['outputSchema']=dict(anyOf=[dict(type='null'),dict(type='array',items=dict(type='object')),dict(type='object',properties=dict(content=dict(type='array',items=dict(anyOf=[dict(type='object',properties=dict(type=dict(const='text'),text=text)),resource]))))])
 return rows

def nesting(v):
 return 1+max((nesting(x) for x in (v.values() if type(v) is dict else v)),default=0) if type(v) in (dict,list) else 0

def fixture(encoding='sse'):
 from fastapi.testclient import TestClient
 from nova.api.app import create_app
 from nova.infrastructure.config import Settings
 from nova.infrastructure.capability_store import CapabilityStore
 from nova.integrations.mcp_http import HttpPipe
 calls=[];original=HttpPipe.__init__
 class Controlled(Pool):
  @contextmanager
  def stream(self,method,url,headers,content,extensions):
   request=json.loads(content);calls.append(request['method']);assert request['method'] in ('server/discover','tools/list')
   if request['method']=='server/discover':
    with super().stream(method,url,headers,content,extensions) as r:yield r
   else:
    reply=Response(dict(jsonrpc='2.0',id=request['id'],result=dict(resultType='complete',cacheScope='private',ttlMs=0,tools=representative_definitions())))
    assert 16<nesting(json.loads(reply.raw))<=64
    if encoding=='sse':reply.raw=b'data: '+reply.raw+b'\n\n';reply.headers=[(b'content-type',b'text/event-stream')]
    yield reply
 def init(self,c):original(self,c);self.pool.close();self.pool=Controlled(self)
 with TemporaryDirectory(prefix='can-github-depth-') as folder,patch.object(HttpPipe,'__init__',init):
  root=Path(folder);app=create_app(Settings('c'*64,43210,task_database=root/'tasks',budget_database=root/'budget',permission_management_token='d'*64))
  with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as c:
   service=app.state.tasks.get();service.mcp._store=CapabilityStore(root/'mcp',key=b'm'*32)
   def post(op,data={}):
    r=c.post('/api/v1/plans/mcp/github/'+op,json=data);assert r.status_code==200,(op,r.status_code,r.text);return r.json()
   s=post('credential',dict(revision=0,secret=SECRET,repositories=['example/demo']))
   post('server-admit',dict(config_sha256=s['config_sha256']));post('connect');post('discover');listed=post('list-tools')
   assert listed['connection_stage']=='tools_ready' and listed['tool_call_count']==0 and not listed['permission_enabled']
   assert not any(t['admitted'] or t['enabled'] for t in listed['tools']) and not service.list_tasks()
   assert calls==['server/discover','tools/list']
   post('disconnect')
   return dict(state=listed,request_methods=calls,wire_nesting=nesting(dict(jsonrpc='2.0',id=2,result=dict(tools=representative_definitions()))))
if __name__=='__main__':print(json.dumps({kind:fixture(kind) for kind in ('json','sse')},ensure_ascii=True))
