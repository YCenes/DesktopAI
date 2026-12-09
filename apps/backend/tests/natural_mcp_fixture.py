"""Actual auth API/SDK/SQLite; controlled GitHub HTTP and owned local catalog."""
import sys,json
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from github_contract_fixture import Pool,Response,SECRET

def fixture():
 from fastapi.testclient import TestClient
 from nova.api.app import create_app
 from nova.infrastructure.config import Settings
 from nova.infrastructure.capability_store import CapabilityStore
 from nova.integrations.mcp_http import HttpPipe
 pools=[];original=HttpPipe.__init__
 class Controlled(Pool):
  @contextmanager
  def stream(self,method,url,headers,content,extensions):
   v=json.loads(content)
   if v['method']=='tools/call':
    assert v['params']['name'] in ('list_issues','list_pull_requests')
    self.requests.append(v);self.pipe.authorize(lambda:None)
    data=dict(issues=[],totalCount=0,pageInfo=dict(hasNextPage=False)) if v['params']['name']=='list_issues' else []
    yield Response(dict(jsonrpc='2.0',id=v['id'],result=dict(resultType='complete',isError=False,structuredContent=data,content=[dict(type='text',text=json.dumps(data))])))
   else:
    with super().stream(method,url,headers,content,extensions) as r:yield r
 def init(self,c):original(self,c);self.pool.close();self.pool=Controlled(self);pools.append(self.pool)
 with TemporaryDirectory(prefix='can-natural-mcp-') as folder,patch.object(HttpPipe,'__init__',init):
  root=Path(folder);app=create_app(Settings('c'*64,43210,task_database=root/'tasks',budget_database=root/'budget',permission_management_token='d'*64,chat_mode='fake'))
  with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as c:
   service=app.state.tasks.get();service.mcp._store=CapabilityStore(root/'mcp',key=b'm'*32)
   chat=app.state.chat.get();chat.configure(True,chat.catalog.public()[0]['model_id'],'1','0.01',True)
   def post(path,data={}):
    r=c.post('/api/v1/'+path,json=data);assert r.status_code==200,(path,r.status_code,r.text);return r.json()
   def gh(op,data={}):return post('plans/mcp/github/'+op,data)
   def local(op,data={}):return post('plans/mcp/'+op,data)
   def text(goal):return post('text',dict(text=goal))
   assert c.post('/api/v1/text',json=dict(text='merhaba'),headers={'Authorization':'Bearer wrong'}).status_code==401
   saved=gh('credential',dict(revision=0,secret=SECRET,repositories=['example/desktopai']))
   goals=["DesktopAI projemdeki açık issue'ları göster.","DesktopAI reposundaki kapalı issue'ları listele.","example/desktopai reposundaki ilk beş açık issue'yu getir.","DesktopAI reposundaki açık pull requestleri listele."]
   replies=[text(goal) for goal in goals];assert all(r['routing']['kind']=='mcp_request' for r in replies)
   chat_reply=post('chat',dict(request_id=str(uuid4()),text=goals[0]))
   assert chat_reply['routing']==replies[0]['routing'] and chat_reply['external_calls']==0
   assert not pools and not service.list_tasks()
   gh('server-admit',dict(config_sha256=saved['config_sha256']));connected=gh('connect');gh('discover');listed=gh('list-tools')
   for t in listed['tools'][1:]:gh('tool-admit',dict(name=t['name'],contract_sha256=t['contract_sha256']));gh('tool-enable',dict(name=t['name'],revision=0,enabled=True))
   denied=service.mcp.github.state();before=len(pools[0].requests)
   proposal=replies[0]['routing'];body=dict(name='list_issues',parameters=proposal['parameters'])
   assert c.post('/api/v1/plans/mcp/github/preview',json=body).status_code==409
   assert len(pools[0].requests)==before and not service.list_tasks()
   gh('permission',dict(revision=denied['revision'],enabled=True));ready=service.mcp.github.state()
   stale=gh('preview',body);gh('permission',dict(revision=ready['revision'],enabled=False))
   assert c.post('/api/v1/plans/mcp/github/submit',json=dict(ticket=stale['ticket'],request_id=str(uuid4()))).status_code==409
   assert len(pools[0].requests)==before
   gh('permission',dict(revision=service.mcp.github.state()['revision'],enabled=True));ready=service.mcp.github.state()
   tasks=[];previews=[]
   for reply in replies:
    r=reply['routing'];before=len(pools[0].requests);p=gh('preview',dict(name=r['tool_id'].rsplit('.',1)[1],parameters=r['parameters']))
    assert len(pools[0].requests)==before
    payload=dict(ticket=p['ticket'],request_id=str(uuid4()));t=gh('submit',payload)
    assert t['status']=='succeeded' and gh('submit',payload)==t and len(pools[0].requests)==before+1
    tasks.append(t);previews.append(p)
   gh('disconnect')
   # Real SDK with a bounded synthetic local carrier; transport/process behavior
   # is covered separately by existing MCP A tests, not this language milestone.
   import queue
   from nova.integrations.mcp_client import McpConnection
   from nova.domain.mcp import definition,PROTOCOL,parse_frame
   class SupportPipe:
    def __init__(self,configuration):self.inbox=queue.Queue(8);self.closed=False;self.cleanup_confirmed=False;self.fault=None
    def alive(self):return not self.closed
    def close(self):
     if self.closed:return
     self.closed=True;self.cleanup_confirmed=True;self.inbox.put_nowait(None)
    def send(self,raw):
     v=parse_frame(raw);m=v['method']
     if m=='server/discover':d=dict(supportedVersions=[PROTOCOL],capabilities=dict(tools={}),serverInfo=dict(name='CAN fixture',version='1.0.0'))
     elif m=='tools/list':d=dict(resultType='complete',cacheScope='private',ttlMs=0,tools=[definition(n) for n in ('get_topic','search_topics')])
     elif m=='tools/call':
      a=v['params']['arguments'];n=v['params']['name'];assert n in ('get_topic','search_topics')
      data=dict(topic_id=a['topic_id'],title='Bellek desteği',advice='Sentetik yerel destek bilgisi.',data_origin='demo') if n=='get_topic' else dict(ids=['storage_basics'],data_origin='demo')
      d=dict(resultType='complete',isError=False,structuredContent=data,content=[dict(type='text',text=json.dumps(data))])
     else:raise AssertionError('No follow-up or retry')
     self.inbox.put_nowait(dict(jsonrpc='2.0',id=v['id'],result=d))
   service.mcp.factory=lambda config:McpConnection(config,process_factory=SupportPipe)
   fixed_configuration=service.mcp.config()
   service.mcp.configuration=lambda:fixed_configuration
   initial=service.mcp.state();local('server-admit',dict(config_sha256=initial['config_sha256']));local('connect');local('discover');local_listed=local('list-tools')
   for t in local_listed['tools']:
    local('tool-admit',dict(name=t['name'],contract_sha256=t['contract_sha256']));local('tool-enable',dict(name=t['name'],revision=0,enabled=True))
   local('permission',dict(revision=service.mcp.generation,enabled=True));local_ready=service.mcp.state()
   local_replies=[text(g) for g in ('Bellek hakkında destek bilgisini göster.','Depolama destek konularını listele.')]
   for reply in local_replies:
    r=reply['routing'];p=local('preview',dict(name=r['tool_id'].rsplit('.',1)[1],parameters=r['parameters']))
    t=local('submit',dict(ticket=p['ticket'],request_id=str(uuid4())));assert t['status']=='succeeded',t
    tasks.append(t);previews.append(p)
   local('disconnect');assert len(service.list_tasks())==6
   assert chat.store.summary()['requests']==0 and not chat.history
   for t in tasks:assert service.view(t['action']['task_id'])==t
   return dict(replies=replies+local_replies,chat=chat_reply,cloud=chat.state(),connected=connected,denied=denied,ready=ready,local_ready=local_ready,previews=previews,tasks=tasks,remote_requests=len(pools[0].requests),cloud_calls=0)

if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
