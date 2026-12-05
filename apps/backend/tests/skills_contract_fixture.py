"""Authenticated API/SQLite/graph payloads; synthetic local tools, no provider."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from nova.domain.tasks import ExecutionResult
from nova.domain.system_tools import AudioData,SystemDetails
from test_plans import fake_service

def fixture():
    with TemporaryDirectory(prefix='can-skills-contract-') as folder:
        root=Path(folder);fake,calls=fake_service(root/'synthetic')
        app=create_app(Settings('c'*64,43210,task_database=root/'tasks',budget_database=root/'budget',permission_management_token='d'*64))
        try:
            original=fake.registry.windows.system.measure
            def measure(tool,*args,**kw):
                if tool=='windows.get_output_volume':
                    calls.append('audio')
                    return ExecutionResult('succeeded','Sentetik ses bilgisi.',False,SystemDetails('system_snapshot',1000,1.,'available',None,AudioData('audio','a'*64,'multimedia',30.,False)))
                return original(tool,*args,**kw)
            fake.registry.windows.system.measure=measure
            with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as c:
                service=app.state.tasks.get();service.registry.windows.system=fake.registry.windows.system
                def get(path):r=c.get('/api/v1/'+path);r.raise_for_status();return r.json()
                def post(path,data):r=c.post('/api/v1/'+path,json=data);r.raise_for_status();return r.json()
                listing=get('plans/skills');views=[]
                for skill in listing['skills']:
                    detail=get('plans/skills/'+skill['skill_id']);assert detail==skill
                    inputs={'drive':'D'} if skill['skill_id']=='can.system.overview' else {'threshold':0} if skill['skill_id']=='can.memory.conditional_apps' else {}
                    body={'version':skill['version'],'manifest_sha256':skill['manifest_sha256'],'inputs':inputs}
                    path='plans/skills/'+skill['skill_id']+'/prepare'
                    assert c.post('/api/v1/'+path,json=body,headers={'x-can-permission-token':'wrong'}).status_code==403
                    assert c.post('/api/v1/'+path,json={**body,'manifest':{}}).status_code==422
                    assert c.post('/api/v1/'+path,json={**body,'manifest_sha256':'0'*64}).status_code==422
                    assert c.post('/api/v1/'+path,json={**body,'inputs':{'path':'arbitrary'}}).status_code==422
                    views.append(post(path,body))
                assert calls==[] and get('windows/tasks')['tasks']==[]
                goal='Pil ve sistem sesi durumunu göster.'
                text=post('text',{'text':goal});chat=post('chat',{'text':goal,'request_id':str(uuid4())})
                assert text['routing']['kind']==chat['routing']['kind']=='plan_proposal'
                for blocked in ['"'+goal+'"','Pil ve sistem sesi durumunu gösterme.','Bunu kontrol et.']:
                    assert post('text',{'text':blocked})['routing']['kind'] not in ('plan_proposal','tool_request')
                assert calls==[] and get('windows/tasks')['tasks']==[]
                post('system-permissions',dict(revision=0,system_information=True,visible_applications=False,audio_mutations=False))
                p=views[-1];pid=p['spec']['plan_id']
                post('plans/'+pid+'/submit',{'revision':0});service.plans.thread.join(3)
                final=get('plans/'+pid)
                assert final['status']=='completed' and calls==['power','audio'],final
                assert get('plans/'+pid)==final
                assert post('plans/'+pid+'/submit',{'revision':0})==final
                assert app.state.chat.get().store.summary()['requests']==0
                with service.store.transaction() as db:
                    assert db.execute('PRAGMA user_version').fetchone()[0]==3
                return dict(listing=listing,plans=views,final=final,text=text,chat=chat,input=goal,history=get('windows/tasks'),plan_history=get('plans'))
        finally:fake.close()

if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
