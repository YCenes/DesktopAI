// Actual FastAPI JSON crosses the TS decoder; all files are isolated temp fixtures.
// No native verification, task execution, microphone, secrets or user DB access.
import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {expect,it,vi} from 'vitest';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {decodeAppPermission} from '../src/applicationPermissions';

it('gerçek backend JSON: explicit null, unavailable ve verified React sözleşmesini karşılar',()=>{
  const root=resolve(process.cwd(),'../..');
  const python=resolve(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
  const code=`
import sys,json
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import contextmanager
sys.path.insert(0,str(Path.cwd()/'apps/backend/src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
from nova.integrations.windows_app_identity import AppIdentity
from nova.domain.tasks import TaskError
class FixtureVerifier:
    failure=True
    policy_version='c'*64
    @contextmanager
    def locked(self,app_id,*,installation_kind=None):
        if self.failure: raise TaskError('APP_VERIFICATION_UNAVAILABLE','Synthetic trust unavailable',409)
        if app_id=='windows.vscode':
            yield AppIdentity('C:/synthetic/Local/Programs/Microsoft VS Code/Code.exe','a'*64,'b'*64,'Microsoft Corporation','user','user_vscode_c',self.policy_version,'d'*64,'S-1-5-21-1-2-3-1001',False)
            return
        if app_id=='windows.edge':
            yield AppIdentity('C:/synthetic/machine/msedge.exe','a'*64,'b'*64,'Microsoft Corporation','machine','machine_edge_b',self.policy_version,'e'*64,None,False)
            return
        yield AppIdentity('C:/synthetic/notepad.exe','a'*64,'b'*64,'Microsoft Corporation')
with TemporaryDirectory(prefix='can-permission-contract-') as data:
    app=create_app(Settings('c'*64,43210,task_database=Path(data)/'tasks.sqlite3',permission_management_token='d'*64))
    headers={'Authorization':'Bearer '+'c'*64,'x-can-permission-token':'d'*64}
    with TestClient(app,base_url='http://127.0.0.1:43210',headers=headers) as client:
        url='/api/v1/application-permissions'
        assert client.get(url).status_code==200
        manager=app.state.tasks.app_permissions
        manager.source_path='C:/synthetic/application-permissions.sqlite3'
        manager.verifier=FixtureVerifier()
        initial=client.get(url).json()['applications'][0]
        assert client.post(url+'/verify',json={'app_id':'windows.notepad'}).status_code==409
        unavailable=client.get(url).json()['applications'][0]
        manager.verifier.failure=False
        verified=client.post(url+'/verify',json={'app_id':'windows.notepad'})
        assert verified.status_code==200
        assert not manager.store.path.exists()
        assert app.state.tasks.get().list_tasks()==[]
        user=client.post(url+'/verify',json={'app_id':'windows.vscode','installation_kind':'user'})
        edge=client.post(url+'/verify',json={'app_id':'windows.edge'})
        assert user.status_code==edge.status_code==200
        print(json.dumps([initial,unavailable,verified.json()['state'],user.json()['state'],edge.json()['state']]))
`;
  const cases=JSON.parse(execFileSync(python,['-c',code],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:8192}));
  const decoded=cases.map(decodeAppPermission);
  expect(decoded.map(x=>x.identity_status)).toEqual(['not_checked','unavailable','verified','verified','verified']);
  expect(decoded.every(x=>x.enabled===false&&x.revision===0&&x.stored_sha256===null)).toBe(true);
  expect(decoded[0].verification).toBeNull();expect(decoded[0].error_code).toBeNull();
  expect(decoded[2].verification?.publisher).toBe('Microsoft Corporation');
  expect(decoded[3].verification?.installation_kind).toBe('user');
  expect(decoded[3].verification?.risk_acknowledged).toBe(false);
  expect(decoded[4].verification?.user_sid).toBeNull();
  for(const key of ['stored_sha256','verification','error_code']){
    const missing={...decoded[0]};delete missing[key];
    expect(()=>decodeAppPermission(missing)).toThrow();
  }
},25000);
