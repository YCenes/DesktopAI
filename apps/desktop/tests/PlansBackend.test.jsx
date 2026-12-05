import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,cleanup,within} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {decodePlan,preparePlan,planOperation} from '../src/plans';
import {decodeRouting} from '../src/routing';
import {decodeChat} from '../src/chat';
import {processText} from '../src/text';
import {PlanPanel,PlanPreviewContext} from '../src/PlanPanel';
import {TextPanel} from '../src/TextPanel';
let data;
beforeAll(()=>{
 const root=resolve(process.cwd(),'../..');
 data=JSON.parse(execFileSync(resolve(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python'),[resolve(root,'apps/backend/tests/plan_contract_fixture.py')],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:131072}));
},25000);
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('actual authenticated API JSON passes TS routing/chat/plan/history boundaries',async()=>{
 for(let i=0;i<3;i++){
  expect(decodePlan(data.plans[i]).status).toBe('completed');
  expect(decodeRouting(data.text[i].routing).kind).toBe('plan_proposal');
  expect(decodeChat(data.chat[i],data.chat[i].request_id).external_calls).toBe(0);
  vi.mocked(invoke).mockResolvedValueOnce(data.text[i]);
  expect((await processText(data.inputs[i])).routing.kind).toBe('plan_proposal');
 }
});
it.each(['tool','extra','cycle','threshold','private','limit'])('strict plan rejects %s',mode=>{
 const p=structuredClone(data.plans[2]);
 if(mode==='tool')p.spec.steps[1].tool_id='windows.set_output_mute';
 if(mode==='extra')p.approved=true;
 if(mode==='cycle')p.spec.steps[0].depends_on=['apps'];
 if(mode==='threshold')p.spec.threshold=true;
 if(mode==='private')p.steps[1].child.result.details.data.apps[0].pid=123;
 if(mode==='limit')p.budget_seconds=200;
 expect(()=>decodePlan(p)).toThrow();
});
it('text proposal cannot execute; only explicit plan navigation',async()=>{
 const offer=vi.fn();vi.mocked(invoke).mockResolvedValue(data.text[1]);
 render(<PlanPreviewContext.Provider value={offer}><TextPanel connected/></PlanPreviewContext.Provider>);
 fireEvent.change(screen.getByLabelText('Mesajınız'),{target:{value:data.inputs[1]}});
 fireEvent.click(screen.getByRole('button',{name:'Gönder'}));
 fireEvent.click(await screen.findByRole('button',{name:'Plan önizlemesine hazırla'}));
 expect(offer).toHaveBeenCalledWith(data.inputs[1],data.text[1].routing);
 expect(vi.mocked(invoke).mock.calls.map(c=>c[0])).toEqual(['process_text']);
});
it('drive missing blocks preview, start is separate and real child results render',async()=>{
 const completed=data.plans[0],draft=structuredClone(completed);draft.status='draft';draft.revision=0;draft.summary=[];draft.steps=draft.steps.map(s=>({...s,status:'pending',child:null}));
 vi.mocked(invoke).mockImplementation((_name,args)=>Promise.resolve(args.operation==='list'?{plans:[]}:args.operation==='prepare'?draft:completed));
 render(<PlanPanel connected offeredGoal={data.inputs[0]}/>);
 expect(screen.getByRole('button',{name:'Yerel planı önizle'}).disabled).toBe(true);
 expect(screen.getByLabelText('Plan disk harfi').value).toBe('');
 fireEvent.change(screen.getByLabelText('Plan disk harfi'),{target:{value:'D'}});
 fireEvent.click(screen.getByRole('button',{name:'Yerel planı önizle'}));
 await screen.findByRole('button',{name:'Planı başlat'});
 expect(vi.mocked(invoke).mock.calls.some(c=>c[1].operation==='submit')).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:'Planı başlat'}));
 await screen.findByText(/Tamamlandı · 4\/4/);
 expect(vi.mocked(invoke).mock.calls.filter(c=>c[1].operation==='submit')).toHaveLength(1);
 expect(within(screen.getByRole('article',{name:'Seçili plan'})).getAllByText('Alt görev ayrıntısı')).toHaveLength(4);
});
it('stale rejection stays visible and explicit get recovers without resubmit',async()=>{
 vi.mocked(invoke).mockRejectedValueOnce({error_code:'BACKEND_UNAVAILABLE',message:'Sentetik bağlantı hatası',request_id:null});
 render(<PlanPanel connected offeredGoal=""/>);
 await screen.findByText('Plan geçmişi yenilenemedi. Gösterilen veri eski olabilir.');
 vi.mocked(invoke).mockResolvedValueOnce(data.listing).mockResolvedValueOnce(data.plans[2]).mockResolvedValue(data.listing);
 fireEvent.click(screen.getByRole('button',{name:'Plan geçmişini yenile'}));
 await screen.findByRole('list',{name:'Son planlar'});
 await waitFor(()=>expect(within(screen.getByRole('list',{name:'Son planlar'})).getAllByRole('button')).toHaveLength(3));
 fireEvent.click(within(screen.getByRole('list',{name:'Son planlar'})).getAllByRole('button')[0]);
 await screen.findByRole('article',{name:'Seçili plan'});
 expect(vi.mocked(invoke).mock.calls.some(c=>c[1].operation==='submit')).toBe(false);
});
it('unknown plan has no retry and no start action; disconnected cannot mutate',async()=>{
 const p=structuredClone(data.plans[2]);p.status='unknown';
 vi.mocked(invoke).mockImplementation((_name,args)=>Promise.resolve(args.operation==='list'?data.listing:p));
 const r=render(<PlanPanel connected offeredGoal=""/>);
 const list=await screen.findByRole('list',{name:'Son planlar'});
 await waitFor(()=>expect(within(list).getAllByRole('button')).toHaveLength(3));
 fireEvent.click(within(list).getAllByRole('button')[0]);await screen.findByRole('article',{name:'Seçili plan'});
 expect(screen.queryByRole('button',{name:'Planı başlat'})).toBeNull();
 r.rerender(<PlanPanel connected={false} offeredGoal=""/>);
 expect(screen.getByRole('button',{name:'Plan durumunu yenile'}).disabled).toBe(true);
});
it('late poll cannot replace a newly selected plan',async()=>{
 const running=structuredClone(data.plans[1]);running.status='running';let reads=0,release;
 vi.mocked(invoke).mockImplementation((_name,args)=>{
  if(args.operation==='list')return Promise.resolve(data.listing);
  if(args.planId===running.spec.plan_id){reads++;return reads===1?Promise.resolve(running):new Promise(r=>{release=r;});}
  return Promise.resolve(data.plans[2]);
 });
 render(<PlanPanel connected offeredGoal=""/>);
 const list=screen.getByRole('list',{name:'Son planlar'});
 await waitFor(()=>expect(within(list).getAllByRole('button')).toHaveLength(3));
 fireEvent.click(within(list).getAllByRole('button')[1]);
 await waitFor(()=>expect(release).toBeTypeOf('function'),{timeout:2000});
 fireEvent.click(within(list).getAllByRole('button')[0]);
 await waitFor(()=>expect(within(screen.getByRole('article',{name:'Seçili plan'})).getByRole('heading',{level:3,name:data.inputs[2]}).textContent).toBe(data.inputs[2]));
 release(running);
 await new Promise(r=>setTimeout(r,10));
 expect(within(screen.getByRole('article',{name:'Seçili plan'})).getByRole('heading',{level:3,name:data.inputs[2]}).textContent).toBe(data.inputs[2]);
 expect(vi.mocked(invoke).mock.calls.some(c=>c[1].operation==='submit')).toBe(false);
});
it('draft cancellation is explicit and never submits',async()=>{
 const draft=structuredClone(data.plans[1]);draft.status='draft';
 const cancelled=structuredClone(draft);cancelled.status='cancelled';cancelled.cancel_requested=true;
 vi.mocked(invoke).mockImplementation((_name,args)=>Promise.resolve(args.operation==='list'?data.listing:args.operation==='cancel'?cancelled:draft));
 render(<PlanPanel connected offeredGoal=""/>);
 const list=screen.getByRole('list',{name:'Son planlar'});
 await waitFor(()=>expect(within(list).getAllByRole('button')).toHaveLength(3));
 fireEvent.click(within(list).getAllByRole('button')[1]);
 fireEvent.click(await screen.findByRole('button',{name:'Planı iptal et'}));
 await screen.findByText(/İptal istendi; başlamış native/);
 expect(screen.queryByRole('button',{name:'Planı başlat'})).toBeNull();
 expect(vi.mocked(invoke).mock.calls.some(c=>c[1].operation==='submit')).toBe(false);
});
it('editing the goal clears a previous disk selection',async()=>{
 vi.mocked(invoke).mockResolvedValue({plans:[]});
 render(<PlanPanel connected offeredGoal={data.inputs[0]}/>);
 fireEvent.change(screen.getByLabelText('Plan disk harfi'),{target:{value:'D'}});
 fireEvent.change(screen.getByLabelText('Plan hedefi'),{target:{value:data.inputs[1]}});
 expect(screen.getByLabelText('Plan disk harfi').value).toBe('');
 expect(vi.mocked(invoke).mock.calls.every(c=>c[0]==='planner_request'?c[1].payload.operation==='state':['list','skills_list'].includes(c[1].operation))).toBe(true);
});
