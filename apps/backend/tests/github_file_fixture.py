"""Synthetic file tool error, supported files and empty issues; not live bodies."""
import sys,json
from pathlib import Path
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from github_contract_fixture import Pool,Response,SECRET

def fixture(file_formats=False):
 from fastapi.testclient import TestClient
 from nova.api.app import create_app
 from nova.infrastructure.config import Settings
 from nova.infrastructure.capability_store import CapabilityStore
 from nova.integrations.mcp_http import HttpPipe
 pools=[];mode='valid';original=HttpPipe.__init__
 class Controlled(Pool):
  @contextmanager
  def stream(self,method,url,headers,content,extensions):
   v=json.loads(content)
   if file_formats and v['method']=='tools/list':
    from github_depth_fixture import representative_definitions
    self.requests.append(v)
    yield Response(dict(jsonrpc='2.0',id=v['id'],result=dict(resultType='complete',cacheScope='private',ttlMs=0,tools=representative_definitions())))
    return
   if file_formats and v['method']=='tools/call' and v['params']['name']=='get_file_contents':
    from urllib.parse import quote
    self.requests.append(v);self.pipe.authorize(lambda:None)
    p=v['params']['arguments'];reference='/sha/'+p['sha'] if 'sha' in p else '/'+p['ref'].rsplit('/',1)[0]+'/'+quote(p['ref'].rsplit('/',1)[1],safe='')
    uri='repo://Example/DeMo'+reference+'/contents/'+quote(p['path'],safe='/')
    if mode=='error':uri=uri.replace('/contents/','/contents/wrong-')
    blocks=[dict(type='text',text='successfully downloaded text file (SHA: '+'a'*40+')'),dict(type='resource',resource=dict(uri=uri,mimeType='Text/Plain; Charset="UTF-8"',text='' if 'tags' in reference else 'Sentetik UTF-8 Türkçe\n'))]
    data=dict(resultType='complete',isError=False,content=blocks)
    data['structuredContent']=None if 'sha' in p else dict(content=blocks)
    reply=Response(dict(jsonrpc='2.0',id=v['id'],result=data));reply.raw=b'data: '+reply.raw+b'\n\n';reply.headers=[(b'content-type',b'text/event-stream')]
    yield reply
    return
   if v['method']=='tools/call' and (mode=='error' or v['params']['name']=='list_issues'):
    self.requests.append(v);self.pipe.authorize(lambda:None)
    data=dict(resultType='complete',isError=True,content=[dict(type='text',text='failed to resolve git reference: synthetic private detail never persisted')]) if mode=='error' else dict(resultType='complete',isError=False,structuredContent=dict(issues=[],totalCount=0,pageInfo=dict(hasNextPage=False)),content=[dict(type='text',text=json.dumps(dict(issues=[],totalCount=0,pageInfo=dict(hasNextPage=False))))])
    yield Response(dict(jsonrpc='2.0',id=v['id'],result=data))
   else:
    with super().stream(method,url,headers,content,extensions) as response:yield response
 def init(self,c):original(self,c);self.pool.close();self.pool=Controlled(self);pools.append(self.pool)
 with TemporaryDirectory(prefix='can-github-file-') as folder,patch.object(HttpPipe,'__init__',init):
  root=Path(folder);app=create_app(Settings('c'*64,43210,task_database=root/'tasks',budget_database=root/'budget',permission_management_token='d'*64))
  with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as c:
   service=app.state.tasks.get();service.mcp._store=CapabilityStore(root/'mcp',key=b'm'*32)
   def post(op,data={}):
    r=c.post('/api/v1/plans/mcp/github/'+op,json=data);assert r.status_code==200,(op,r.status_code,r.text);return r.json()
   saved=post('credential',dict(revision=0,secret=SECRET,repositories=['example/demo']))
   post('server-admit',dict(config_sha256=saved['config_sha256']));post('connect');post('discover');listed=post('list-tools')
   for tool in listed['tools']:
    post('tool-admit',dict(name=tool['name'],contract_sha256=tool['contract_sha256']));post('tool-enable',dict(name=tool['name'],revision=0,enabled=True))
   post('permission',dict(revision=service.mcp.github.state()['revision'],enabled=True))
   base=dict(owner='example',repo='demo',path='.gitignore' if file_formats else 'README.md')
   before=len(pools[0].requests)
   missing=c.post('/api/v1/plans/mcp/github/preview',json=dict(name='get_file_contents',parameters={**base,'ref':''}))
   assert missing.status_code==409 and missing.json()['error_code']=='MCP_REFERENCE_REQUIRED'
   assert len(pools[0].requests)==before and not service.list_tasks()
   tasks=[];previews=[]
   for name,args,expected in [('get_file_contents',{**base,'ref':'refs/heads/main'},'succeeded'),('get_file_contents',{**base,'ref':'refs/tags/v1'},'succeeded'),('get_file_contents',{**base,'sha':'a'*40},'succeeded'),('get_file_contents',{**base,'ref':'refs/heads/main'},'failed'),('list_issues',dict(owner='example',repo='demo',state='OPEN',perPage=5),'succeeded')]:
    mode='error' if expected=='failed' else 'valid';before=len(pools[0].requests)
    p=post('preview',dict(name=name,parameters=args));assert len(pools[0].requests)==before
    payload=dict(ticket=p['ticket'],request_id=str(uuid4()));task=post('submit',payload)
    assert task['status']==expected,task
    assert len(pools[0].requests)==before+1 and post('submit',payload)==task
    if expected=='failed':
     if file_formats:assert task['error_code']=='MCP_REMOTE_FILE_UNSUPPORTED' and '[uri_mismatch]' in task['result']['message']
     else:
      assert task['error_code']=='MCP_TOOL_ERROR' and 'HTTP 200' in task['result']['message']
      assert 'referans' in task['result']['message'] and 'synthetic private detail' not in json.dumps(task)
    tasks.append(task);previews.append(p)
   assert len(pools[0].requests)==7 and app.state.chat.get().store.summary()['requests']==0
   for task in tasks:assert service.view(task['action']['task_id'])==task
   post('disconnect')
   return dict(tasks=tasks,previews=previews,missing=missing.json(),requests=7)

if __name__=='__main__':print(json.dumps(fixture('--formats' in sys.argv),ensure_ascii=True))
