"""Authenticated API + SQLite + real graph, fake provider/native measurements only."""
import json
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from nova.infrastructure.model_catalog import MODELS
from nova.integrations.fake_llm import FakeLlmProvider
from test_planner import GOAL,candidate
from test_plans import fake_service

def fixture():
    with TemporaryDirectory(prefix='can-planner-contract-') as folder:
        root=Path(folder);fake,calls=fake_service(root/'synthetic')
        app=create_app(Settings('c'*64,43210,chat_mode='fake',task_database=root/'tasks',budget_database=root/'budget',permission_management_token='d'*64))
        try:
            with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as c:
                chat=app.state.chat.get();chat.configure(True,MODELS[1].model_id,'1','.1');chat.provider=FakeLlmProvider(json.dumps(candidate()))
                service=app.state.tasks.get();service.registry.windows.system=fake.registry.windows.system
                service.registry.windows.system_permissions.configure(0,True,True,False)
                prefix='/api/v1/plans/planner'
                def post(path,body):
                    r=c.post(prefix+path,json=body);r.raise_for_status();return r.json()
                state=c.get(prefix+'/state').json()
                configured=post('/configure',{'enabled':True});eligible=post('/inspect',{'goal':GOAL})
                rid=str(uuid4());post('/start',{'goal':GOAL,'ticket':eligible['ticket'],'request_id':rid})
                limit=time.monotonic()+3
                while chat.active and time.monotonic()<limit:time.sleep(.005)
                ready=c.get(prefix+'/requests/'+rid);ready.raise_for_status();ready=ready.json()
                assert ready['status']=='ready',ready
                assert not calls and not service.list_tasks()
                pid=ready['plan']['spec']['plan_id']
                # Reproduce the mistaken local preview, then recover the same
                # persisted v2 draft through its read-only ID endpoint.
                legacy=c.post('/api/v1/plans/prepare',json={'goal':GOAL,'drive':None})
                assert legacy.status_code==422
                preview=c.get('/api/v1/plans/'+pid);preview.raise_for_status();preview=preview.json()
                assert preview==ready['plan'] and preview['status']=='draft'
                assert not calls and not service.list_tasks() and len(chat.provider.calls)==1
                listing=c.get('/api/v1/plans').json()
                r=c.post('/api/v1/plans/'+pid+'/submit',json={'revision':0});r.raise_for_status()
                service.plans.thread.join(3);completed=c.get('/api/v1/plans/'+pid).json()
                assert completed['status']=='completed' and calls==['cpu','memory']
                assert len(chat.provider.calls)==1 and not chat.history
                return dict(state=state,configured=configured,eligible=eligible,ready=ready,preview=preview,preview_listing=listing,completed=completed,history=c.get('/api/v1/windows/tasks').json())
        finally:fake.close()

if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
