"""Actual authenticated API/SQLite roundtrip; synthetic app enumeration only."""
import json
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4
import time
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from nova.api.app import create_app
from nova.api.system_schemas import SystemDetailsView
from nova.infrastructure.config import Settings
from nova.domain.system_tools import AppName,AppsData,MemoryData
from nova.domain.tasks import ActionRequest,RegisteredAppArguments

TOKEN='c'*64
HEADERS={'Authorization':'Bearer '+TOKEN,'x-can-permission-token':'d'*64}

def setup_api(tmp_path):
    return create_app(Settings(TOKEN,43210,task_database=tmp_path/'tasks.sqlite3',budget_database=tmp_path/'budget.sqlite3',permission_management_token='d'*64))

def submit(client,tool,scope):
    return client.post('/api/v1/windows/tasks',json={'task_id':str(uuid4()),'action_id':str(uuid4()),'tool_id':tool,'arguments':{},'scope':scope})

@pytest.mark.parametrize('count,partial',[(0,False),(1,False),(64,True)])
def test_apps_create_history_and_reopen_keep_legacy_and_system_rows(tmp_path,count,partial):
    app=setup_api(tmp_path)
    with TestClient(app,base_url='http://127.0.0.1:43210',headers=HEADERS) as client:
        client.get('/api/v1/system-permissions').raise_for_status()
        client.post('/api/v1/system-permissions',json={'revision':0,'system_information':True,'visible_applications':True,'audio_mutations':False}).raise_for_status()
        service=app.state.tasks.get();tools=service.registry.windows
        # Historical native app result fixture, no app authorization or launch.
        old=ActionRequest(str(uuid4()),str(uuid4()),'windows.open_app',RegisteredAppArguments('windows.notepad'),'windows.apps')
        service.create(old,run=False)
        with service.store.transaction() as db:
            service.store.transition(db,old.task_id,'running','validated')
            service.store.transition(db,old.task_id,'succeeded','execution_result',result={'status':'succeeded','message':'Sentetik eski app kaydı.','simulated':False,'details':{'completion':'handoff_requested','process_id':1234,'files':[],'truncated':False}})
        tools.system.memory=lambda:MemoryData('memory',8*2**30,2*2**30,6*2**30,75.)
        memory=submit(client,'windows.get_memory_info','windows.system.read');assert memory.status_code==200
        observed=tuple(AppName(f'synthetic-{i}.exe') for i in range(count));calls=[]
        def apps(deadline):calls.append(deadline);return AppsData('apps',observed,1 if partial else 0,partial)
        tools.system.apps=apps
        routed=client.post('/api/v1/text',json={'text':'Hangi uygulamalar açık?'})
        assert routed.status_code==200 and routed.json()['routing']['tool_id']=='windows.list_visible_apps'
        assert calls==[] and len(client.get('/api/v1/windows/tasks').json()['tasks'])==2
        created=submit(client,'windows.list_visible_apps','windows.desktop.read')
        assert created.status_code==200,created.text
        task=created.json();assert task['status']=='succeeded' and task['approval'] is None and len(calls)==1
        public=task['result']['details']['data']
        assert public=={'kind':'apps','apps':[{'observed_name':n.observed_name} for n in observed],'skipped_count':1 if partial else 0,'truncated':partial}
        history=client.get('/api/v1/windows/tasks');assert history.status_code==200
        assert len(history.json()['tasks'])==3 and history.json()['tasks'][0]==task
        with service.store.transaction() as db:
            stored=json.loads(db.execute('SELECT result FROM tasks WHERE task_id=?',(task['action']['task_id'],)).fetchone()['result'])
        assert type(stored['details']['data']['apps']) is list
        before=history.json()
        clarification=client.post('/api/v1/text',json={'text':'Sesi kapat'})
        assert clarification.status_code==200 and clarification.json()['routing']['kind']=='clarification'
        assert 'Sesi kes' in clarification.json()['reply'] and clarification.json()['external_calls']==0
        assert client.get('/api/v1/windows/tasks').json()==before and len(calls)==1
    # Same persisted records, fresh backend/session; do not repair/rewrite/drop.
    again=setup_api(tmp_path)
    with TestClient(again,base_url='http://127.0.0.1:43210',headers=HEADERS) as client:
        history=client.get('/api/v1/windows/tasks');assert history.status_code==200
        assert history.json()==before
        assert client.get('/api/v1/system-permissions').json()['visible_applications'] is False


def test_json_apps_contract_remains_strict_and_bounded():
    base=dict(completion='system_snapshot',observed_at_utc_ms=1000,duration_ms=1.,availability='available',reason_code=None,
        data={'kind':'apps','apps':[{'observed_name':'synthetic.exe'}],'skipped_count':0,'truncated':False})
    assert SystemDetailsView.model_validate(base).model_dump(mode='json')==base
    for entries in [[{'observed_name':'x.exe','pid':42}],[{'observed_name':'C:/private/x.exe'}],[{'observed_name':'x.exe'}]*65,'x.exe',{'observed_name':'x.exe'},[{'title':'private'}]]:
        with pytest.raises(ValidationError):SystemDetailsView.model_validate(base|{'data':base['data']|{'apps':entries}})


@pytest.mark.parametrize('code',['DESKTOP_UNAVAILABLE','SYSTEM_TIMEOUT'])
def test_enumeration_failure_records_readable_failed_task_without_audio(tmp_path,code):
    from nova.domain.tasks import TaskError
    app=setup_api(tmp_path)
    with TestClient(app,base_url='http://127.0.0.1:43210',headers=HEADERS) as client:
        client.post('/api/v1/system-permissions',json={'revision':0,'system_information':False,'visible_applications':True,'audio_mutations':False}).raise_for_status()
        tools=app.state.tasks.get().registry.windows
        def fail(deadline):raise TaskError(code,'Sentetik enumeration hatası.',409)
        tools.system.apps=fail
        tools.system.audio.endpoint=lambda:pytest.fail('unexpected audio endpoint access')
        reply=submit(client,'windows.list_visible_apps','windows.desktop.read')
        assert reply.status_code==200 and reply.json()['status']=='failed' and reply.json()['error_code']==code
        assert client.get('/api/v1/windows/tasks').status_code==200
        route=client.post('/api/v1/text',json={'text':'Sesi kapat'})
        assert route.status_code==200 and route.json()['routing']['kind']=='clarification'
