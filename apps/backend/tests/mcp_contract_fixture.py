"""Authenticated HTTP + SQLite + real owned stdio; no cloud/native tools."""
import json,sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from nova.infrastructure.capability_store import CapabilityStore
from nova.domain.mcp import definition,digest

def fixture():
 with TemporaryDirectory(prefix='can-mcp-contract-') as folder:
  root=Path(folder)
  app=create_app(Settings('c'*64,43210,task_database=root/'tasks',budget_database=root/'budget',permission_management_token='d'*64))
  with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as c:
   service=app.state.tasks.get();service.mcp._store=CapabilityStore(root/'mcp',key=b'm'*32)
   def get(path):
    r=c.get('/api/v1/'+path);r.raise_for_status();return r.json()
   def post(op,data={}):
    r=c.post('/api/v1/plans/mcp/'+op,json=data);r.raise_for_status();return r.json()
   initial=get('plans/mcp/state');assert not initial['connected']
   assert c.post('/api/v1/plans/mcp/connect',json={},headers={'x-can-permission-token':'wrong'}).status_code==403
   assert c.post('/api/v1/plans/mcp/connect',json={'command':'forbidden'}).status_code==422
   post('server-admit',dict(config_sha256=initial['config_sha256']));post('connect');post('discover');listed=post('list-tools')
   assert listed['tool_call_count']==0 and not get('windows/tasks')['tasks']
   views=[];previews=[]
   for name,p in [('search_topics',dict(category='all',limit=3)),('get_topic',dict(topic_id='memory_basics'))]:
    v=post('tool-admit',dict(name=name,contract_sha256=digest(definition(name))));assert not next(t for t in v['tools'] if t['name']==name)['enabled']
    v=post('tool-enable',dict(name=name,revision=0,enabled=True))
    if not v['permission_enabled']:post('permission',dict(revision=v['revision'],enabled=True))
    preview=post('preview',dict(name=name,parameters=p));previews.append(preview)
    request_id=str(uuid4());body=dict(ticket=preview['ticket'],request_id=request_id)
    result=post('submit',body);assert result['status']=='succeeded',result
    assert post('submit',body)==result
    views.append(result)
   final=get('plans/mcp/state');assert final['tool_call_count']==2
   assert app.state.chat.get().store.summary()['requests']==0
   with service.store.transaction() as db:assert db.execute('PRAGMA user_version').fetchone()[0]==3
   disconnected=post('disconnect');assert not disconnected['connected'] and not disconnected['permission_enabled']
   history=get('windows/tasks');assert len(history['tasks'])==2
   return dict(initial=initial,listed=listed,state=final,disconnected=disconnected,previews=previews,tasks=views,history=history)
if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
