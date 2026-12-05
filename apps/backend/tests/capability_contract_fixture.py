"""Authenticated production lifecycle API with fake HTTPS, temporary SQLite/key."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from nova.infrastructure.capability_store import CapabilityStore
from nova.infrastructure.model_catalog import ModelCatalog
from nova.application.capability_lifecycle import CapabilityLifecycle
from nova.integrations.vercel_llm import VercelLlmProvider
from test_capability_lifecycle import Clock
from test_planner import candidate
from test_vercel_llm import Connection,KEY

def fixture():
    with TemporaryDirectory(prefix='can-capability-contract-') as directory:
        path=Path(directory);clock=Clock();calls=[]
        def transport(*args,**kw):
            calls.append(True)
            return Connection(body=dict(model='mistral/mistral-small',choices=[dict(finish_reason='stop',message=dict(content=json.dumps(candidate())))],usage=dict(prompt_tokens=120,completion_tokens=25,total_tokens=145,cost='0.000033')))
        def app():return create_app(Settings('c'*64,43210,task_database=path/'tasks',budget_database=path/'budget',permission_management_token='d'*64))
        def bind(c,configure):
            chat=c.app.state.chat.get()
            chat.provider=VercelLlmProvider(KEY,transport);chat.store.clock=lambda:clock.now;chat.catalog=ModelCatalog(clock=lambda:clock.now)
            if configure:chat.configure(True,'mistral/mistral-small','1','.005')
            chat.capabilities=CapabilityLifecycle(chat,store=CapabilityStore(path/'capabilities',key=b'x'*32),clock=lambda:clock.now,monotonic=lambda:clock.tick)
            chat.catalog.lifecycle=chat.capabilities.authorized
            return chat
        options=dict(base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64})
        prefix='/api/v1/plans/capability'
        with TestClient(app(),**options) as c:
            chat=bind(c,True)
            def post(op,body):r=c.post(prefix+'/'+op,json=body);r.raise_for_status();return r.json()
            state=c.get(prefix+'/state').json();assert state['status']=='unverified' and not calls
            uid='00000000-0000-0000-0000-000000000001'
            for op,body in [('prepare',{}),('start',{'operation_id':uid,'authorization_id':uid}),('accept',{'operation_id':uid})]:
                assert c.post(prefix+'/'+op,json=body,headers={'x-can-permission-token':'wrong'}).status_code==403
            assert c.post(prefix+'/prepare',json={'goal':'arbitrary'}).status_code==422
            p=post('prepare',{});assert not calls and chat.store.summary()['requests']==0
            payload={k:p[k] for k in ('operation_id','authorization_id')}
            running=post('start',payload);chat.capabilities.thread.join(3)
            passed=c.get(prefix+'/state').json();assert passed['phase']=='passed' and passed['status']=='unverified'
            assert c.post(prefix+'/start',json=payload).status_code==409
            accepted=post('accept',{'operation_id':p['operation_id']});assert accepted['status']=='valid'
            assert c.post(prefix+'/accept',json={'operation_id':p['operation_id'],'evidence':{}}).status_code==422
            assert c.post(prefix+'/accept',json={'operation_id':p['operation_id']}).status_code==409
            planner=c.get('/api/v1/plans/planner/state').json();assert not planner['enabled'] and planner['block_code'] is None
            assert c.get('/api/v1/windows/tasks').json()['tasks']==[] and c.get('/api/v1/plans').json()['plans']==[]
            assert not chat.history and not chat.routing_fallback and len(calls)==1
        with TestClient(app(),**options) as c:
            chat=bind(c,False)
            restarted=c.get(prefix+'/state');restarted.raise_for_status();restarted=restarted.json()
            assert restarted['status']=='valid' and len(calls)==1
        return dict(state=state,prepared=p,running=running,passed=passed,accepted=accepted,restarted=restarted)

if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
