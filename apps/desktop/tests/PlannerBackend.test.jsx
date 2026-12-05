import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,cleanup} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {decodePlanner} from '../src/planner';
import {decodePlan} from '../src/plans';
import {PlannerPanel} from '../src/PlannerPanel';
let data;
beforeAll(()=>{
 const root=resolve(process.cwd(),'../..');
 data=JSON.parse(execFileSync(resolve(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python'),[resolve(root,'apps/backend/tests/planner_contract_fixture.py')],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:131072}));
},25000);
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('actual authenticated API/SQLite/graph payloads decode without tuple regressions',()=>{
 for(const k of ['state','configured','eligible','ready'])expect(decodePlanner(data[k]).status).toBe(data[k].status);
 expect(decodePlan(data.completed).status).toBe('completed');
 expect(data.history.tasks).toHaveLength(2);
});
it.each(['version','mutation','dependency','args','provenance','extra','condition','private'])('dynamic contracts reject %s',mode=>{
 const p=structuredClone(data.completed);
 if(mode==='version')p.spec.schema_version=3;
 if(mode==='mutation')p.spec.steps[0].tool_id='windows.set_output_mute';
 if(mode==='dependency')p.spec.steps[0].depends_on=['s2'];
 if(mode==='args')p.spec.steps[0].arguments={drive:'C'};
 if(mode==='provenance')p.spec.provenance.source='trusted';
 if(mode==='extra')p.spec.approved=true;
 if(mode==='condition')p.spec.steps[1].condition={kind:'memory_usage_above',source_step_id:'s1',percent:true};
 if(mode==='private')p.steps[0].child.result.details.data.command_line='secret';
 expect(()=>decodePlan(p)).toThrow();
});
it('opt-in and inspect make no model/start call; exact goal must be explicitly sent',async()=>{
 const onPlan=vi.fn();
 vi.mocked(invoke).mockImplementation((_name,{payload})=>Promise.resolve(payload.operation==='state'?data.state:payload.operation==='configure'?data.configured:payload.operation==='inspect'?data.eligible:data.ready));
 render(<PlannerPanel connected goal={data.eligible.goal} onPlan={onPlan}/>);
 await waitFor(()=>expect(screen.getByLabelText('LLM planlamayı bu oturumda etkinleştir').checked).toBe(false));
 fireEvent.click(screen.getByLabelText('LLM planlamayı bu oturumda etkinleştir'));
 await waitFor(()=>expect(screen.getByLabelText('LLM planlamayı bu oturumda etkinleştir').checked).toBe(true));
 expect(invoke.mock.calls.some(c=>c[1].payload.operation==='start')).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:'Bulut hedefini yerel olarak incele'}));
 expect((await screen.findByLabelText('Buluta gönderilecek kesin hedef')).textContent).toContain(data.eligible.goal);
 expect(onPlan).not.toHaveBeenCalled();
 fireEvent.click(await screen.findByRole('button',{name:'Bulutta plan öner'}));
 // Correlation rejects a response for a different request ID; never accepts or executes it.
 await screen.findByRole('alert');expect(onPlan).not.toHaveBeenCalled();
 expect(invoke.mock.calls.filter(c=>c[1].payload.operation==='start')).toHaveLength(1);
 expect(invoke.mock.calls.some(c=>c[0]==='plan_request')).toBe(false);
});
it('edited goals remove previous cloud ticket; stale inspection cannot replace current target',async()=>{
 let release;
 vi.mocked(invoke).mockImplementation((_name,{payload})=>payload.operation==='inspect'?new Promise(r=>{release=r;}):Promise.resolve(data.configured));
 const r=render(<PlannerPanel connected goal={data.eligible.goal} onPlan={vi.fn()}/>);
 await waitFor(()=>expect(screen.getByLabelText('LLM planlamayı bu oturumda etkinleştir').checked).toBe(true));
 fireEvent.click(screen.getByRole('button',{name:'Bulut hedefini yerel olarak incele'}));
 r.rerender(<PlannerPanel connected goal="Başka hedef" onPlan={vi.fn()}/>);release(data.eligible);
 await new Promise(r=>setTimeout(r,10));expect(screen.queryByRole('button',{name:'Bulutta plan öner'})).toBeNull();
});
it('correlated ready plan only opens preview; it never submits or executes',async()=>{
 const onPlan=vi.fn();
 vi.mocked(invoke).mockImplementation((_name,{payload})=>{
  if(payload.operation==='state')return Promise.resolve(data.configured);
  if(payload.operation==='inspect')return Promise.resolve(data.eligible);
  const ready=structuredClone(data.ready);ready.request_id=payload.request_id;ready.plan.spec.provenance.request_id=payload.request_id;
  return Promise.resolve(ready);
 });
 render(<PlannerPanel connected goal={data.eligible.goal} onPlan={onPlan}/>);
 await waitFor(()=>expect(screen.getByLabelText('LLM planlamayı bu oturumda etkinleştir').checked).toBe(true));
 fireEvent.click(screen.getByRole('button',{name:'Bulut hedefini yerel olarak incele'}));
 fireEvent.click(await screen.findByRole('button',{name:'Bulutta plan öner'}));
 await waitFor(()=>expect(onPlan).toHaveBeenCalledTimes(1));
 expect(onPlan.mock.calls[0][0].status).toBe('draft');
 expect(invoke.mock.calls.some(c=>c[0]==='plan_request')).toBe(false);
});
it('pricing and capability blocks are visible and cannot submit',async()=>{
 vi.mocked(invoke).mockImplementation((_name,{payload})=>Promise.resolve({...data.eligible,block_code:'PRICING_INVALID',status:payload.operation==='state'?'idle':'eligible',ticket:payload.operation==='state'?null:data.eligible.ticket}));
 render(<PlannerPanel connected goal={data.eligible.goal} onPlan={vi.fn()}/>);
 fireEvent.click(screen.getByRole('button',{name:'Bulut hedefini yerel olarak incele'}));
 await waitFor(()=>expect(screen.getByRole('button',{name:'Bulutta plan öner'}).disabled).toBe(true));
 expect(screen.getByText(/PRICING_INVALID/)).toBeTruthy();
});
