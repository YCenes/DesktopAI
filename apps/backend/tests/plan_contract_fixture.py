"""Actual authenticated HTTP/SQLite/LangGraph JSON; synthetic native adapter only."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from test_plans import fake_service,A,B,C

def fixture():
    with TemporaryDirectory(prefix='can-plan-contract-') as folder:
        root=Path(folder)
        app=create_app(Settings('c'*64,43210,task_database=root/'tasks',budget_database=root/'budget',permission_management_token='d'*64))
        fake,calls=fake_service(root/'synthetic')
        try:
            with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as client:
                service=app.state.tasks.get();service.registry.windows.system=fake.registry.windows.system
                def post(path,data):
                    response=client.post('/api/v1/'+path,json=data);response.raise_for_status();return response.json()
                post('system-permissions',dict(revision=0,system_information=True,visible_applications=True,audio_mutations=False))
                texts=[];chats=[];views=[]
                for goal,drive in ((A,'D'),(B,None),(C,None)):
                    texts.append(post('text',{'text':goal}))
                    chats.append(post('chat',{'request_id':str(uuid4()),'text':goal}))
                    p=post('plans/prepare',{'goal':goal,'drive':drive});pid=p['spec']['plan_id']
                    post('plans/'+pid+'/submit',{'revision':0})
                    service.plans.thread.join(3)
                    response=client.get('/api/v1/plans/'+pid);response.raise_for_status();views.append(response.json())
                history=client.get('/api/v1/windows/tasks');history.raise_for_status()
                assert len(calls)==9 and len(history.json()['tasks'])==9
                assert app.state.chat.get().history==[]
                assert all(p['status']=='completed' for p in views)
                return dict(inputs=[A,B,C],text=texts,chat=chats,plans=views,history=history.json(),listing=client.get('/api/v1/plans').json())
        finally:fake.close()

if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
