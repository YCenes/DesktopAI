import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,cleanup,within} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {PlanPanel} from '../src/PlanPanel';
let data,rid,submitted;
beforeAll(()=>{
 const root=resolve(process.cwd(),'../..');
 data=JSON.parse(execFileSync(resolve(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python'),[resolve(root,'apps/backend/tests/planner_contract_fixture.py')],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:131072}));
},25000);
afterEach(()=>{cleanup();vi.resetAllMocks();});
function plan(value){const p=structuredClone(value);if(rid)p.spec.provenance.request_id=rid;return p;}
function mock(){
 rid=null;submitted=false;
 vi.mocked(invoke).mockImplementation((name,args)=>{
  if(name==='planner_request'){
   const p=args.payload;
   if(p.operation==='state')return Promise.resolve(data.state);
   if(p.operation==='configure')return Promise.resolve(data.configured);
   if(p.operation==='inspect')return Promise.resolve(data.eligible);
   if(p.operation==='start'){rid=p.request_id;return Promise.resolve({...data.ready,request_id:rid,plan:plan(data.preview)});}
   throw Error('Unexpected planner operation');
  }
  if(args.operation==='list')return Promise.resolve(data.preview_listing);
  if(args.operation==='get')return Promise.resolve(plan(submitted?data.completed:data.preview));
  if(args.operation==='submit'){submitted=true;return Promise.resolve(plan(data.completed));}
  throw Error('A v2 preview must never use A/B/C prepare');
 });
}
async function propose(){
 fireEvent.click(screen.getByLabelText('LLM planlamayı bu oturumda etkinleştir'));
 await waitFor(()=>expect(screen.getByLabelText('LLM planlamayı bu oturumda etkinleştir').checked).toBe(true));
 fireEvent.click(screen.getByRole('button',{name:'Bulut hedefini yerel olarak incele'}));
 fireEvent.click(await screen.findByRole('button',{name:'Bulutta plan öner'}));
 return screen.findByRole('article',{name:'Seçili plan'});
}
it('full real-backend payload handoff: LLM proposal -> same-ID preview -> explicit start',async()=>{
 mock();render(<PlanPanel connected offeredGoal={data.eligible.goal}/>);
 const article=await propose();
 expect(within(article).getByText(/LLM önerisi · backend doğrulandı/)).toBeTruthy();
 expect(invoke.mock.calls.some(c=>c[0]==='plan_request'&&c[1].operation==='submit')).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:'LLM plan önizlemesini aç'}));
 await waitFor(()=>expect(invoke.mock.calls.filter(c=>c[0]==='plan_request'&&c[1].operation==='get')).toHaveLength(1));
 await waitFor(()=>expect(screen.getByRole('button',{name:'Planı başlat'}).disabled).toBe(false));
 expect(screen.queryByText(/Plan verisi güncel olmayabilir/)).toBeNull();
 expect(invoke.mock.calls.filter(c=>c[0]==='planner_request'&&c[1].payload.operation==='start')).toHaveLength(1);
 expect(invoke.mock.calls.some(c=>c[0]==='plan_request'&&c[1].operation==='prepare')).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:'Planı başlat'}));
 await waitFor(()=>expect(screen.queryByRole('button',{name:'Planı başlat'})).toBeNull());
 const starts=invoke.mock.calls.filter(c=>c[0]==='plan_request'&&c[1].operation==='submit');
 expect(starts).toHaveLength(1);expect(starts[0][1].planId).toBe(data.preview.spec.plan_id);expect(starts[0][1].revision).toBe(0);
 expect(screen.getByText(/2\/2 adım sonuçlandı/)).toBeTruthy();
});
it('persisted dynamic draft is recoverable from history without cloud or prepare',async()=>{
 mock();render(<PlanPanel connected offeredGoal=""/>);
 fireEvent.click(await screen.findByRole('button',{name:/ · Önizleme$/}));
 await screen.findByRole('article',{name:'Seçili plan'});
 expect(screen.getByLabelText('Plan hedefi').value).toBe(data.eligible.goal);
 expect(screen.getByRole('button',{name:'LLM plan önizlemesini aç'})).toBeTruthy();
 expect(invoke.mock.calls.every(c=>c[0]!=='planner_request'||c[1].payload.operation==='state')).toBe(true);
 expect(invoke.mock.calls.some(c=>['prepare','submit'].includes(c[1].operation))).toBe(false);
});
it('late old preview cannot replace a new offered goal or enable old start',async()=>{
 mock();const r=render(<PlanPanel connected offeredGoal={data.eligible.goal}/>);await propose();
 const base=vi.mocked(invoke).getMockImplementation();let release;
 vi.mocked(invoke).mockImplementation((n,a)=>n==='plan_request'&&a.operation==='get'?new Promise(resolve=>{release=resolve;}):base(n,a));
 fireEvent.click(screen.getByRole('button',{name:'LLM plan önizlemesini aç'}));
 r.rerender(<PlanPanel connected offeredGoal="Bilgisayarımın performansını kontrol et ve bana öneriler ver."/>);
 release(plan(data.preview));
 await waitFor(()=>expect(screen.queryByRole('article',{name:'Seçili plan'})).toBeNull());
 expect(screen.queryByRole('button',{name:'Planı başlat'})).toBeNull();
 expect(screen.getByLabelText('Plan hedefi').value).not.toBe(data.eligible.goal);
});
it('editing the goal discards its draft binding without sending another request',async()=>{
 mock();render(<PlanPanel connected offeredGoal={data.eligible.goal}/>);await propose();
 fireEvent.change(screen.getByLabelText('Plan hedefi'),{target:{value:'Pil durumumu ve RAM kullanımımı göster.'}});
 expect(screen.queryByRole('article',{name:'Seçili plan'})).toBeNull();
 expect(screen.queryByRole('button',{name:'Planı başlat'})).toBeNull();
 expect(screen.getByRole('button',{name:'Yerel planı önizle'})).toBeTruthy();
 expect(invoke.mock.calls.filter(c=>c[0]==='planner_request'&&c[1].payload.operation==='start')).toHaveLength(1);
});
it('failed existing-plan read preserves the draft and allows read-only stale recovery',async()=>{
 mock();render(<PlanPanel connected offeredGoal={data.eligible.goal}/>);await propose();
 const base=vi.mocked(invoke).getMockImplementation();let fail=true;
 vi.mocked(invoke).mockImplementation((n,a)=>n==='plan_request'&&a.operation==='get'&&fail?Promise.reject({code:'BACKEND_UNAVAILABLE',message:'Sentetik okuma hatası',request_id:null}):base(n,a));
 fireEvent.click(screen.getByRole('button',{name:'LLM plan önizlemesini aç'}));
 await screen.findByText(/Plan verisi güncel olmayabilir/);
 expect(screen.getByRole('article',{name:'Seçili plan'})).toBeTruthy();
 expect(screen.getByRole('button',{name:'Planı başlat'}).disabled).toBe(true);
 fail=false;fireEvent.click(screen.getByRole('button',{name:'LLM plan önizlemesini aç'}));
 await waitFor(()=>expect(screen.queryByText(/Plan verisi güncel olmayabilir/)).toBeNull());
 expect(screen.getByRole('button',{name:'Planı başlat'}).disabled).toBe(false);
 expect(invoke.mock.calls.filter(c=>c[0]==='planner_request'&&c[1].payload.operation==='start')).toHaveLength(1);
});
