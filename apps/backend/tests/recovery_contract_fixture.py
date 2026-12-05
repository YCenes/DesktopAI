"""Real authenticated API/SQLite/graph JSON; synthetic local tools, no provider."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from test_plans import fake_service,B

def fixture():
    with TemporaryDirectory(prefix='can-recovery-contract-') as folder:
        path=Path(folder);fake,calls=fake_service(path/'synthetic')
        app=create_app(Settings('c'*64,43210,task_database=path/'tasks',budget_database=path/'budget',permission_management_token='d'*64))
        try:
            with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as c:
                service=app.state.tasks.get();service.registry.windows.system=fake.registry.windows.system
                service.registry.windows.system_permissions.configure(0,True,False,False)
                p=c.post('/api/v1/plans/prepare',json={'goal':B}).json();pid=p['spec']['plan_id']
                c.post(f'/api/v1/plans/{pid}/submit',json={'revision':0}).raise_for_status();service.plans.thread.join(3)
                root=c.get(f'/api/v1/plans/{pid}').json();prefix=f'/api/v1/plans/{pid}/recovery'
                denied=c.get(prefix);denied.raise_for_status();denied=denied.json()
                assert denied['reason']=='permission_required' and calls==['cpu','memory']
                service.registry.windows.system_permissions.configure(1,True,True,False)
                available=c.get(prefix).json()
                payload={'revision':root['revision']}
                assert c.post(prefix+'/prepare',json=payload,headers={'x-can-permission-token':'wrong'}).status_code==403
                assert c.post(prefix+'/prepare',json={**payload,'arguments':{}}).status_code==422
                preview=c.post(prefix+'/prepare',json=payload);preview.raise_for_status();preview=preview.json()
                assert len(service.list_tasks())==3 and calls==['cpu','memory']
                submitted=c.post(prefix+'/submit',json=payload);submitted.raise_for_status()
                service.plans.thread.join(3)
                final=c.get(prefix);final.raise_for_status();final=final.json()
                assert final['assessment']=='satisfied' and calls==['cpu','memory','apps']
                assert c.post(prefix+'/submit',json=payload).json()['continuation']['spec']['plan_id']==final['continuation']['spec']['plan_id']
                preserved=c.get(f'/api/v1/plans/{pid}').json()
                assert preserved['status']==root['status']=='partially_completed'
                assert preserved['steps']==root['steps']
                assert app.state.chat.get().store.summary()['requests']==0
                return dict(root=root,denied=denied,available=available,preview=preview,final=final,preserved=preserved,listing=c.get('/api/v1/plans').json())
        finally:fake.close()

if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
