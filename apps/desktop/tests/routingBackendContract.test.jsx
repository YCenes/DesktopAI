// Actual authenticated FastAPI response, isolated synthetic data; no OS/audio/provider calls.
import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {it,expect,vi} from 'vitest';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {decodeChat} from '../src/chat';
it('gerçek backend typed proposal React decoder ile uyumlu ve hiçbir task yaratmaz',()=>{
  const root=resolve(process.cwd(),'../..');
  const python=resolve(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
  const code=`
import sys,json
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path.cwd()/'apps/backend/src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
with TemporaryDirectory(prefix='can-routing-contract-') as folder:
    p=Path(folder)
    app=create_app(Settings('c'*64,43210,task_database=p/'tasks.sqlite3',budget_database=p/'budget.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64}) as client:
        r=client.post('/api/v1/chat',json={'request_id':'00000000-0000-0000-0000-000000000001','text':'Notepad a\\u00e7'})
        assert r.status_code==200,r.status_code
        assert app.state.tasks.service is None
        assert not (p/'tasks.sqlite3').exists()
        print(json.dumps(r.json()))
`;
  const raw=JSON.parse(execFileSync(python,['-c',code],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:8192}));
  const value=decodeChat(raw,raw.request_id);
  expect(value.routing).toMatchObject({kind:'tool_request',tool_id:'windows.open_app',arguments:{app_id:'windows.notepad'}});
  expect(value.external_calls).toBe(0);
},25000);
