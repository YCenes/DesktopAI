"""Actual authenticated API JSON for Rust/TS regression tests; synthetic data only."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from nova.domain.system_tools import AppName,AppsData,MemoryData
from nova.domain.tasks import ActionRequest,RegisteredAppArguments

def fixture():
    with TemporaryDirectory(prefix='can-app-history-contract-') as folder:
        app=create_app(Settings('c'*64,43210,task_database=Path(folder)/'tasks.sqlite3',budget_database=Path(folder)/'budget.sqlite3',permission_management_token='d'*64))
        with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as client:
            client.post('/api/v1/system-permissions',json={'revision':0,'system_information':True,'visible_applications':True,'audio_mutations':False}).raise_for_status()
            service=app.state.tasks.get();tools=service.registry.windows
            old=ActionRequest(str(uuid4()),str(uuid4()),'windows.open_app',RegisteredAppArguments('windows.notepad'),'windows.apps')
            service.create(old,run=False)
            with service.store.transaction() as db:
                service.store.transition(db,old.task_id,'running','validated')
                service.store.transition(db,old.task_id,'succeeded','execution_result',result={'status':'succeeded','message':'Sentetik eski görev.','simulated':False,'details':{'completion':'handoff_requested','process_id':1234,'files':[],'truncated':False}})
            tools.system.memory=lambda:MemoryData('memory',8*2**30,2*2**30,6*2**30,75.)
            calls=[]
            def apps(deadline):calls.append(1);return AppsData('apps',(AppName('synthetic.exe'),AppName('synthetic-editor.exe')),0,False)
            tools.system.apps=apps
            tools.system.audio.endpoint=lambda:(_ for _ in ()).throw(AssertionError('unexpected audio access'))
            def submit(tool,scope):
                response=client.post('/api/v1/windows/tasks',json={'task_id':str(uuid4()),'action_id':str(uuid4()),'tool_id':tool,'arguments':{},'scope':scope})
                response.raise_for_status();return response.json()
            submit('windows.get_memory_info','windows.system.read')
            inputs=['Hangi uygulamalar açık?','Sesi kapat'];text=[]
            for value in inputs:
                response=client.post('/api/v1/text',json={'text':value});response.raise_for_status();text.append(response.json())
            assert calls==[] and len(client.get('/api/v1/windows/tasks').json()['tasks'])==2
            task=submit('windows.list_visible_apps','windows.desktop.read')
            history=client.get('/api/v1/windows/tasks');history.raise_for_status()
            assert len(calls)==1 and len(history.json()['tasks'])==3
            assert app.state.chat.get().history==[]
            return {'inputs':inputs,'text':text,'task':task,'history':history.json()}

if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
