// Real FastAPI JSON -> invoke boundary -> strict decoder -> rendered primary text UI.
import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {afterEach,it,expect,vi} from 'vitest';
import {cleanup,render,screen,fireEvent} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {TextPanel} from '../src/TextPanel';
afterEach(()=>{cleanup();vi.clearAllMocks();});
it('gerçek yerel API kararı canonical hedef gösterir; belirsizlik ve olumsuzluk görev önermez',async()=>{
  const root=resolve(process.cwd(),'../..');
  const python=resolve(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
  const texts=['Not Defteri üzerinden boş bir pencere açabilir misin?','onu aç','Notepad açma'];
  const code=`
import sys,json
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path.cwd()/'apps/backend/src'))
from fastapi.testclient import TestClient
from nova.api.app import create_app
from nova.infrastructure.config import Settings
with TemporaryDirectory(prefix='can-text-routing-') as folder:
    p=Path(folder)
    app=create_app(Settings('c'*64,43210,task_database=p/'tasks.sqlite3',budget_database=p/'budget.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'c'*64}) as client:
        results=[]
        for text in json.loads(sys.argv[1]):
            r=client.post('/api/v1/text',json={'text':text})
            assert r.status_code==200
            results.append(r.json())
        assert app.state.tasks.service is None
        assert not (p/'tasks.sqlite3').exists()
        assert not (p/'budget.sqlite3').exists()
        print(json.dumps(results))
`;
  const replies=JSON.parse(execFileSync(python,['-c',code,JSON.stringify(texts)],{cwd:root,encoding:'utf8',timeout:20000}));
  const proposal=vi.fn();
  render(<TextPanel connected onProposal={proposal}/>);
  for(let i=0;i<texts.length;i++){
    vi.mocked(invoke).mockResolvedValueOnce(replies[i]);
    fireEvent.change(screen.getByLabelText('Mesajınız'),{target:{value:texts[i]}});
    fireEvent.submit(screen.getByRole('form'));
    await screen.findByText(replies[i].reply);
    expect(invoke).toHaveBeenLastCalledWith('process_text',{text:texts[i]});
    if(i===0){
      expect(screen.getByText('Araç: windows.open_app')).toBeTruthy();
      expect(screen.getByText(/Kanonik argümanlar:.*windows.notepad/)).toBeTruthy();
      expect(proposal).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole('button',{name:'İzinli Windows görevine hazırla'}));
      expect(proposal).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({text:texts[i],route:replies[i].routing}));
    }else{
      expect(screen.queryByRole('button',{name:'İzinli Windows görevine hazırla'})).toBeNull();
      expect(screen.getByText(i===1?'Algılanan niyet: Açıklama gerekli':'Algılanan niyet: Genel sohbet')).toBeTruthy();
    }
  }
  expect(invoke).toHaveBeenCalledTimes(3); // no task creation/approval/provider IPC
  expect(proposal).toHaveBeenCalledTimes(1);
},25000);
