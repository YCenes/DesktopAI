// Actual API/SQLite JSON across invoke -> TS validators -> main history UI.
import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {afterEach,expect,it,vi} from 'vitest';
import {cleanup,render,screen,fireEvent,waitFor,within} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {processText} from '../src/text';
import {listWindowsTasks} from '../src/windows';
import {WindowsPanel} from '../src/WindowsPanel';
import {TextPanel} from '../src/TextPanel';

const root=resolve(process.cwd(),'../..');
const python=resolve(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
function fixture(){return JSON.parse(execFileSync(python,[resolve(root,'apps/backend/tests/system_history_fixture.py')],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:32768}));}
afterEach(()=>{cleanup();vi.resetAllMocks();});

it('iki gerçek text yanıtı, persisted apps ve eski history strict sözleşmeden geçer',async()=>{
 const data=fixture();
 for(let i=0;i<2;i++){
  vi.mocked(invoke).mockResolvedValueOnce(data.text[i]);
  const reply=await processText(data.inputs[i]);
  expect(reply.routing.kind).toBe(i===0?'tool_request':'clarification');expect(reply.external_calls).toBe(0);
 }
 vi.mocked(invoke).mockResolvedValueOnce(data.history);
 const tasks=await listWindowsTasks();expect(tasks).toHaveLength(3);expect(tasks[0].result.details.data.apps).toEqual([{observed_name:'synthetic.exe'},{observed_name:'synthetic-editor.exe'}]);
 expect(tasks.some(t=>t.action.tool_id==='windows.open_app')).toBe(true);
 expect(tasks.some(t=>t.action.tool_id==='windows.get_memory_info')).toBe(true);
 expect(vi.mocked(invoke).mock.calls.every(([name])=>['process_text','list_windows_tasks'].includes(name))).toBe(true);
},25000);

it('geçmiş HTTP/decode hatasından explicit refresh ile kayıt düşürmeden kurtulur',async()=>{
 const data=fixture();vi.mocked(invoke).mockRejectedValueOnce({error_code:'BACKEND_HTTP_ERROR',message:'Sentetik yanıt doğrulama hatası.',request_id:null}).mockResolvedValue(data.history);
 render(<WindowsPanel connected/>);
 await screen.findByText('Görev geçmişi yenilenemedi. Gösterilen bilgiler güncel olmayabilir.');
 expect(screen.getByText(/Gösterilen görevler güncel olmayabilir/)).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'Windows görevlerini yenile'}));
 await waitFor(()=>expect(screen.queryByText('Görev geçmişi yenilenemedi. Gösterilen bilgiler güncel olmayabilir.')).toBeNull());
 const list=screen.getByRole('list',{name:'Son gerçek görevler'});
 expect(within(list).getAllByRole('button')).toHaveLength(3);
 fireEvent.click(within(list).getAllByRole('button')[0]);
 await screen.findByText('synthetic.exe');
 expect(vi.mocked(invoke).mock.calls.every(([name])=>name==='list_windows_tasks')).toBe(true);
},25000);

it('Sesi kapat gerçek metin formunda netleştirme gösterir; task/refresh/audio çağırmaz',async()=>{
 const data=fixture();vi.mocked(invoke).mockResolvedValue(data.text[1]);const proposal=vi.fn();
 render(<TextPanel connected onProposal={proposal}/>);
 fireEvent.change(screen.getByLabelText('Mesajınız'),{target:{value:'Sesi kapat'}});
 fireEvent.submit(screen.getByRole('form',{name:'Yerel metin işleme'}));
 await screen.findByText(data.text[1].reply);
 expect(proposal).not.toHaveBeenCalled();expect(screen.queryByRole('button',{name:'İzinli Windows görevine hazırla'})).toBeNull();
 expect(invoke).toHaveBeenCalledExactlyOnceWith('process_text',{text:'Sesi kapat'});
},25000);
