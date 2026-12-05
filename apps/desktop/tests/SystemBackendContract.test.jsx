// Real FastAPI text/chat/task JSON -> actual TS validators. Synthetic RAM only.
import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {expect,it,vi} from 'vitest';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {decodeTask} from '../src/tasks';
import {processText} from '../src/text';
import {invoke} from '@tauri-apps/api/core';
import {decodeChat} from '../src/chat';

it('gerçek yerel API system proposal ve sonucu üç TS sözleşmesinden geçer',async()=>{
 const root=resolve(process.cwd(),'../..');const python=resolve(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
 const script=`
import sys,json
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path.cwd()/'apps/backend/src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from nova.domain.system_tools import MemoryData
with TemporaryDirectory(prefix='can-system-contract-') as folder:
 app=create_app(Settings('c'*64,43210,task_database=Path(folder)/'tasks.sqlite3',budget_database=Path(folder)/'budget.sqlite3',permission_management_token='d'*64))
 with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}) as client:
  client.get('/api/v1/system-permissions').raise_for_status()
  tools=app.state.tasks.get().registry.windows
  tools.system.memory=lambda:MemoryData('memory',8*2**30,2*2**30,6*2**30,75.)
  client.post('/api/v1/system-permissions',json={'revision':0,'system_information':True,'visible_applications':False,'audio_mutations':False}).raise_for_status()
  text=client.post('/api/v1/text',json={'text':'RAM kullanımımı göster'})
  chat=client.post('/api/v1/chat',json={'request_id':'00000000-0000-0000-0000-000000000001','text':'RAM kullanımımı göster'})
  assert not app.state.tasks.get().list_tasks()
  task=client.post('/api/v1/windows/tasks',json={'task_id':'00000000-0000-0000-0000-000000000002','action_id':'00000000-0000-0000-0000-000000000003','tool_id':'windows.get_memory_info','arguments':{},'scope':'windows.system.read'})
  for r in (text,chat,task):r.raise_for_status()
  assert app.state.chat.get().history==[]
  print(json.dumps({'text':text.json(),'chat':chat.json(),'task':task.json()}))
`;
 const data=JSON.parse(execFileSync(python,['-c',script],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:16384}));
 vi.mocked(invoke).mockResolvedValueOnce(data.text);
 expect((await processText('RAM kullanımımı göster')).routing.tool_id).toBe('windows.get_memory_info');
 expect(decodeChat(data.chat,'00000000-0000-0000-0000-000000000001').external_calls).toBe(0);
 const task=decodeTask(data.task);expect(task.status).toBe('succeeded');expect(task.approval).toBeNull();expect(task.result.details.data.available_bytes).toBe(2*2**30);
},25000);
