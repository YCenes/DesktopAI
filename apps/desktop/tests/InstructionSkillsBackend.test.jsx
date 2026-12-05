import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,cleanup} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {decodePlan} from '../src/plans';
import {decodePlanner} from '../src/planner';
import {decodeSkill,decodeSkills} from '../src/skills';
import {decodeImportPreview} from '../src/skillImports';
import {decodeCapability} from '../src/capability';
import {InstructionSkillPanel} from '../src/InstructionSkillPanel';
let data;
beforeAll(()=>{const root=resolve(process.cwd(),'../..');data=JSON.parse(execFileSync(resolve(root,'.venv/Scripts/python.exe'),[resolve(root,'apps/backend/tests/instruction_contract_fixture.py')],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:524288}));},25000);
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('actual private API/SQLite V6 and profile payloads are strictly compatible',()=>{
 expect(decodeImportPreview(data.preview).instructions).toBe(data.detail.instructions);
 for(const k of ['admitted','enabled','disabled'])expect(decodeSkill(data[k]).origin).toBe('imported_instruction');
 expect(decodeSkills(data.listing)).toHaveLength(5);
 for(const k of ['capability_state','capability_passed','capability_accepted'])decodeCapability(data[k]);
 expect(decodePlanner(data.eligible).instruction.instructions).toBe(data.detail.instructions);
 expect(decodePlanner(data.ready).plan.spec.schema_version).toBe(6);
 expect(decodePlan(data.draft).spec).toEqual(decodePlan(data.final).spec);
});
it.each(['authority','origin','version','missing','mutation','profile','revision'])('V6 rejects %s',mode=>{
 const p=structuredClone(data.draft);
 if(mode==='authority')p.spec.provenance.approved=true;
 if(mode==='origin')p.spec.skill.origin='builtin';
 if(mode==='version')p.spec.schema_version=5;
 if(mode==='missing')delete p.spec.provenance.binding_sha256;
 if(mode==='mutation')p.spec.steps[0].tool_id='windows.set_output_volume';
 if(mode==='profile')p.spec.provenance.profile='ordinary';
 if(mode==='revision')p.spec.skill.revision=true;
 expect(()=>decodePlan(p)).toThrow();
});
it('untrusted context and raw manifest authority are rejected',()=>{
 const p=structuredClone(data.eligible);p.instruction.permission=true;expect(()=>decodePlanner(p)).toThrow();
 const v=structuredClone(data.preview);v.instructions+='x'.repeat(1024);expect(()=>decodeImportPreview(v)).toThrow();
});
it('selection loads only one body; inspect and explicit submit never start a plan',async()=>{
 const onPlan=vi.fn();
 vi.mocked(invoke).mockImplementation((name,{payload})=>{
  expect(name).toBe('planner_request');
  if(payload.operation==='instruction_detail')return Promise.resolve(data.detail);
  if(payload.operation==='state')return Promise.resolve({...data.eligible,status:'idle',goal:null,ticket:null,request_id:null,reply:null,instruction:undefined,block_code:null});
  if(payload.operation==='instruction_inspect')return Promise.resolve(data.eligible);
  if(payload.operation==='start')return Promise.resolve({...data.ready,request_id:payload.request_id,plan:{...data.ready.plan,spec:{...data.ready.plan.spec,provenance:{...data.ready.plan.spec.provenance,request_id:payload.request_id}}}});
  throw Error(payload.operation);
 });
 // State is an ordinary response without any selected instruction field.
 const state=Object.fromEntries(Object.entries(data.eligible).filter(([k])=>k!=='instruction'));
 Object.assign(state,{status:'idle',goal:null,ticket:null,request_id:null,reply:null,block_code:null});
 const impl=vi.mocked(invoke).getMockImplementation();vi.mocked(invoke).mockImplementation((name,args)=>args.payload.operation==='state'?Promise.resolve(state):impl(name,args));
 render(<InstructionSkillPanel skill={data.enabled} connected disabled={false} onPlan={onPlan}/>);
 expect(invoke).not.toHaveBeenCalled();fireEvent.click(screen.getByText('Talimatı incele ve seç'));
 await screen.findByText((_,element)=>element.tagName==='PRE'&&element.textContent===data.detail.instructions);
 fireEvent.change(screen.getByLabelText('Bu beceriyle isteğe bağlı hedef'),{target:{value:data.eligible.goal}});
 fireEvent.click(screen.getByText('Bulut hedefini yerel olarak incele'));
 await screen.findByLabelText('Buluta gönderilecek kesin beceri talimatı');
 expect(invoke.mock.calls.filter(([,a])=>a.payload.operation==='start')).toHaveLength(0);
 fireEvent.click(screen.getByText('Bulutta plan öner'));
 await waitFor(()=>expect(onPlan).toHaveBeenCalledTimes(1));
 expect(onPlan.mock.calls[0][0].spec.schema_version).toBe(6);
 expect(invoke.mock.calls.every(([name])=>name==='planner_request')).toBe(true);
});
