"""Authenticated API + real SDK/carrier; synthetic discovery only, no tool calls."""
import sys,json
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import contextmanager
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from github_contract_fixture import Response,Pool,SECRET
from nova.domain.github_mcp import PROTOCOL

def fixture(mode='http400'):
 from fastapi.testclient import TestClient
 from nova.api.app import create_app
 from nova.infrastructure.config import Settings
 from nova.infrastructure.capability_store import CapabilityStore
 from nova.integrations.mcp_http import HttpPipe
 original=HttpPipe.__init__;pipes=[];requests=[]
 class Controlled(Pool):
  @contextmanager
  def stream(self,method,url,headers,content,extensions):
   v=json.loads(content);requests.append(v['method']);assert v['method']!='tools/call'
   failing=(v['method']=='tools/list') if mode in ('schema','list401','loss','idle_loss','limit') else True
   if failing:
    if mode=='limit':
     reply=Response(dict(jsonrpc='2.0',id=v['id'],result=dict(resultType='complete',ttlMs=0,cacheScope='private',tools=[],_meta=dict(note='x'*65536))),headers=[(b'content-type',b'text/event-stream')]);reply.raw=b'data: '+reply.raw+b'\n\n';yield reply;return
    if mode=='loss':raise __import__('httpcore2').ReadError('synthetic untrusted exception text')
    if mode in ('http400','list401'):
     yield Response(dict(jsonrpc='2.0',id=v['id'],error=dict(code=-32022,message='untrusted error '+SECRET)),400 if mode=='http400' else 401)
    elif mode=='rpc':yield Response(dict(jsonrpc='2.0',id=v['id'],error=dict(code=-32601,message='untrusted missing method')))
    elif mode=='version':yield Response(dict(jsonrpc='2.0',id=v['id'],result=dict(supportedVersions=['2025-11-25'],capabilities=dict(tools={}))))
    elif mode=='malformed':yield Response(dict(jsonrpc='2.0',id=v['id'],result=dict(supportedVersions=[PROTOCOL])))
    elif mode=='schema':yield Response(dict(jsonrpc='2.0',id=v['id'],result=dict(resultType='complete',ttlMs=0,cacheScope='private',tools=[dict(name='create_issue',inputSchema={},outputSchema={})])))
    return
   with super().stream(method,url,headers,content,extensions) as response:yield response
 def init(self,configuration):
  original(self,configuration);self.pool.close();self.pool=Controlled(self);pipes.append(self)
 with TemporaryDirectory(prefix='can-github-discovery-') as folder,patch.object(HttpPipe,'__init__',init):
  root=Path(folder)
  app=create_app(Settings('c'*64,43210,task_database=root/'tasks',budget_database=root/'budget',permission_management_token='d'*64))
  with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as c:
   service=app.state.tasks.get();service.mcp._store=CapabilityStore(root/'mcp',key=b'm'*32)
   def post(operation,body={}):return c.post('/api/v1/plans/mcp/github/'+operation,json=body)
   def state():return c.get('/api/v1/plans/mcp/github/state').json()
   saved=post('credential',dict(revision=0,secret=SECRET,repositories=['Example/Demo'])).json()
   assert saved['repositories']==['example/demo']
   post('server-admit',dict(config_sha256=saved['config_sha256'])).raise_for_status()
   client=post('connect').json();assert client['connection_stage']=='client_ready' and not requests
   result=post('discover')
   protocol=None
   if mode in ('schema','list401','loss','idle_loss','limit'):
    result.raise_for_status();protocol=result.json();assert protocol['connection_stage']=='protocol_verified'
    if mode=='idle_loss':
     service.mcp.github.runtime.failure='MCP_REMOTE_TRANSPORT_FAILED';service.mcp.github.runtime.close()
    result=post('list-tools')
   assert result.status_code==409,result.text
   failure=result.json();failed=state()
   assert failed['connection_stage']=='failed' and not failed['connected'] and not failed['discovered'] and not failed['permission_enabled'] and failed['connection_epoch'] is None
   assert failed['tool_call_count']==0 and not service.list_tasks() and all(not t['admitted'] for t in failed['tools'])
   first=failed['diagnostic'];assert first and SECRET not in json.dumps(failed)
   count=len(requests)
   again=post('list-tools');assert again.status_code==409 and again.json()['error_code']==failure['error_code']
   assert len(requests)==count and state()['diagnostic']['diagnostic_id']==first['diagnostic_id']
   disconnected=post('disconnect').json();assert disconnected['connection_stage']=='disconnected' and pipes[0].cleanup_confirmed
   # Signed local diagnostic survives a fresh controller, never becomes authority.
   from nova.application.mcp import McpService
   fresh=McpService(service,store=service.mcp._store).github.state()
   assert fresh['diagnostic']==first and not fresh['connected'] and not fresh['permission_enabled']
   with service.mcp._store.transaction() as db:
    raw=db.execute("SELECT body FROM records WHERE key='github:connection-diagnostic'").fetchone()[0]
   assert SECRET not in raw and 'untrusted error' not in raw and len(raw.encode())<=2048
   return dict(client=client,protocol=protocol,failed=failed,disconnected=disconnected,failure=failure,requests=requests)
if __name__=='__main__':print(json.dumps({mode:fixture(mode) for mode in ('http400','rpc','version','malformed','schema','list401','loss','idle_loss','limit')},ensure_ascii=True))
