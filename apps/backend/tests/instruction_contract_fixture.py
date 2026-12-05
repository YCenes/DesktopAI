"""Actual private API, SQLite and graph; fake HTTPS and native measurements only."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from nova.infrastructure.capability_store import CapabilityStore
from nova.application.capability_lifecycle import CapabilityLifecycle
from test_capability_lifecycle import setup
from test_plans import fake_service
from test_planner import GOAL

EXAMPLE=Path(__file__).resolve().parents[3]/'docs/examples/skills/system-diagnostics/SKILL.md'
def fixture():
    with TemporaryDirectory(prefix='can-instruction-contract-') as folder:
        path=Path(folder);fake,native=fake_service(path/'fake')
        ordinary,chat,calls,clock=setup(path)
        chat.instruction_capabilities=CapabilityLifecycle(chat,profile='instruction',store=CapabilityStore(path/'instruction-capabilities',key=b'j'*32),clock=lambda:clock.now,monotonic=lambda:clock.tick)
        app=create_app(Settings('c'*64,43210,task_database=path/'tasks',budget_database=path/'unused-budget',permission_management_token='d'*64))
        app.state.chat.service=chat
        try:
            with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as c:
                tasks=app.state.tasks.get();tasks.registry.windows.system=fake.registry.windows.system
                tasks.plans.skills.imports._store=CapabilityStore(path/'imported-skills',key=b'i'*32)
                def post(route,body):
                    r=c.post('/api/v1/plans/'+route,json=body);r.raise_for_status();return r.json()
                def get(route):
                    r=c.get('/api/v1/plans/'+route);r.raise_for_status();return r.json()
                file=dict(text=EXAMPLE.read_text(encoding='utf8'),source_name='SKILL.md')
                assert c.post('/api/v1/plans/skill-imports/preview',json=file,headers={'x-can-permission-token':'wrong'}).status_code==403
                preview=post('skill-imports/preview',file)
                admitted=post('skill-imports/admit',dict(ticket=preview['ticket'],replace=False));assert not admitted['enabled']
                enabled=post('skill-imports/enabled',{k:admitted[k] for k in ('skill_id','version','manifest_sha256','revision')}|dict(enabled=True))
                listing=get('skills');assert 'instructions' not in json.dumps(listing) and not calls and not native
                detail=get('instruction-skills/'+enabled['skill_id']);assert detail['instructions']==preview['instructions']
                suggestions=post('skill-suggestions',dict(goal=GOAL))
                capability_state=get('instruction-capability/state');p=post('instruction-capability/prepare',{})
                assert not calls and not native
                post('instruction-capability/start',{k:p[k] for k in ('operation_id','authorization_id')})
                chat.instruction_capabilities.thread.join(3)
                verified=get('instruction-capability/state');assert verified['phase']=='passed',verified
                accepted=post('instruction-capability/accept',dict(operation_id=p['operation_id']))
                assert accepted['status']=='valid' and ordinary.state()['status']=='unverified' and not native
                clock.advance(21)
                assert not get('planner/state')['enabled']
                post('planner/configure',dict(enabled=True))
                inspect=post('planner/instruction-inspect',dict(goal=GOAL,skill_id=enabled['skill_id'],revision=enabled['revision']))
                assert inspect['instruction']['instructions']==detail['instructions'] and not inspect['block_code'] and len(calls)==1
                start=post('planner/start',dict(goal=GOAL,ticket=inspect['ticket'],request_id=str(uuid4())))
                import time
                for _ in range(100):
                    ready=get('planner/requests/'+start['request_id'])
                    if ready['status']!='running':break
                    time.sleep(.01)
                assert ready['status']=='ready',ready
                pid=ready['plan']['spec']['plan_id'];draft=get(pid)
                assert not native and not tasks.list_tasks() and len(calls)==2
                tasks.registry.windows.system_permissions.configure(0,True,True,False)
                post(pid+'/submit',dict(revision=0));tasks.plans.thread.join(3)
                final=get(pid);assert final['status']=='completed' and native==['cpu','memory'],final
                disabled=post('skill-imports/enabled',{k:enabled[k] for k in ('skill_id','version','manifest_sha256','revision')}|dict(enabled=False))
                assert get(pid)==final and len(calls)==2 and not chat.history
                return dict(preview=preview,admitted=admitted,enabled=enabled,listing=listing,detail=detail,suggestions=suggestions,capability_state=capability_state,capability_passed=verified,capability_accepted=accepted,eligible=inspect,ready=ready,draft=draft,final=final,disabled=disabled)
        finally:fake.close()

if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
