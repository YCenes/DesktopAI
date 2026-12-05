"""Actual authenticated API/SQLite/graph; synthetic file text/key/native adapters."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from nova.infrastructure.capability_store import CapabilityStore
from test_skill_imports import EXAMPLE
from test_plans import fake_service

def fixture():
    with TemporaryDirectory(prefix='can-import-contract-') as folder:
        path=Path(folder);fake,calls=fake_service(path/'synthetic')
        app=create_app(Settings('c'*64,43210,task_database=path/'tasks',budget_database=path/'budget',permission_management_token='d'*64))
        try:
            with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as c:
                tasks=app.state.tasks.get();tasks.registry.windows.system=fake.registry.windows.system
                tasks.plans.skills.imports._store=CapabilityStore(path/'imported-skills.sqlite3',key=b'i'*32)
                def post(route,body):r=c.post('/api/v1/plans/'+route,json=body);r.raise_for_status();return r.json()
                def get(route):r=c.get('/api/v1/plans/'+route);r.raise_for_status();return r.json()
                file={'text':EXAMPLE.read_text(encoding='utf8'),'source_name':'quick-system.json'}
                assert c.post('/api/v1/plans/skill-imports/preview',json=file,headers={'x-can-permission-token':'wrong'}).status_code==403
                assert c.post('/api/v1/plans/skill-imports/preview',json={**file,'path':'C:\\untrusted'}).status_code==422
                preview=post('skill-imports/preview',file)
                admitted=post('skill-imports/admit',{'ticket':preview['ticket'],'replace':False})
                assert not admitted['enabled'] and calls==[] and tasks.list_tasks()==[]
                assert c.post('/api/v1/plans/skill-imports/admit',json={'ticket':preview['ticket'],'replace':False}).status_code==422
                enabled=post('skill-imports/enabled',{k:admitted[k] for k in ('skill_id','version','manifest_sha256','revision')}|{'enabled':True})
                payload={k:enabled[k] for k in ('version','manifest_sha256','revision')}|{'inputs':{}}
                draft=post('skills/'+enabled['skill_id']+'/prepare',payload);pid=draft['spec']['plan_id']
                assert not calls and not tasks.list_tasks()
                c.post('/api/v1/system-permissions',json=dict(revision=0,system_information=True,visible_applications=False,audio_mutations=False)).raise_for_status()
                post(pid+'/submit',{'revision':0});tasks.plans.thread.join(3)
                final=get(pid);assert final['status']=='completed' and calls==['cpu','memory','power']
                disabled=post('skill-imports/enabled',{k:enabled[k] for k in ('skill_id','version','manifest_sha256','revision')}|{'enabled':False})
                assert get(pid)==final
                listing=get('skills');assert len(listing['skills'])==5
                assert app.state.chat.get().store.summary()['requests']==0 and not app.state.chat.get().history
                return dict(preview=preview,admitted=admitted,enabled=enabled,draft=draft,final=final,disabled=disabled,listing=listing)
        finally:fake.close()

if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
