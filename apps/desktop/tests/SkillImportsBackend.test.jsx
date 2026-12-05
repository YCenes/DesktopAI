import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,cleanup,within} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {decodePlan} from '../src/plans';
import {decodeSkills,decodeSkill} from '../src/skills';
import {decodeImportPreview} from '../src/skillImports';
import {PlanPanel} from '../src/PlanPanel';
let data;
beforeAll(()=>{const root=resolve(process.cwd(),'../..');data=JSON.parse(execFileSync(resolve(root,'.venv/Scripts/python.exe'),[resolve(root,'apps/backend/tests/skill_import_contract_fixture.py')],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:131072}));},25000);
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('actual backend import/SQLite/V5 payloads pass TS contracts',()=>{
 expect(decodeImportPreview(data.preview).skill.origin).toBe('imported');expect(decodeSkills(data.listing)).toHaveLength(5);
 for(const key of ['admitted','enabled','disabled'])expect(decodeSkill(data[key]).origin).toBe('imported');
 expect(decodePlan(data.draft).spec.schema_version).toBe(5);expect(decodePlan(data.final).status).toBe('completed');
});
it.each(['builtin','revision','extra','mutation','origin','missing'])('V5 rejects %s',mode=>{
 const p=structuredClone(data.draft);
 if(mode==='builtin')p.spec.skill.skill_id='can.system.performance';if(mode==='revision')p.spec.skill.revision=true;if(mode==='extra')p.spec.skill.grant=true;if(mode==='mutation')p.spec.steps[0].tool_id='windows.set_output_volume';if(mode==='origin')p.spec.skill.origin='builtin';if(mode==='missing')delete p.spec.skill.admission_id;
 expect(()=>decodePlan(p)).toThrow();
});
it('V4 builtin meaning cannot be reinterpreted as imported',()=>{const p=structuredClone(data.draft);p.spec.schema_version=4;p.spec.template='builtin_skill';expect(()=>decodePlan(p)).toThrow();});
it('preview and imported metadata reject fabricated authority',()=>{
 const p=structuredClone(data.preview);p.skill.permissions=['*'];expect(()=>decodeImportPreview(p)).toThrow();
 const r=structuredClone(data.enabled);r.archived=true;expect(()=>decodeSkill(r)).toThrow();
});
it('explicit select -> preview -> admit -> enable -> prepare -> start -> disable, no cloud',async()=>{
 let record=null,submitted=false;
 vi.mocked(invoke).mockImplementation((name,args)=>{
  if(name==='skill_import_request'){
   if(args.payload.operation==='choose_file')return Promise.resolve(data.preview);
   if(args.payload.operation==='admit'){record=data.admitted;return Promise.resolve(record);}
   if(args.payload.operation==='enabled'){record=args.payload.enabled?data.enabled:data.disabled;return Promise.resolve(record);}
  }
  if(name==='plan_request'){
   if(args.operation==='skills_list')return Promise.resolve({skills:[...data.listing.skills.filter(s=>s.origin==='builtin'),...(record?[record]:[])]});
   if(args.operation==='list')return Promise.resolve({plans:[]});
   if(args.operation==='skill_prepare')return Promise.resolve(data.draft);
   if(args.operation==='get')return Promise.resolve(submitted?data.final:data.draft);
   if(args.operation==='submit'){submitted=true;return Promise.resolve(data.final);}
  }
  return Promise.reject({error_code:'BACKEND_UNAVAILABLE',message:'Bulut kullanılmıyor.',request_id:null});
 });
 render(<PlanPanel connected offeredGoal=""/>);
 fireEvent.click(screen.getByRole('button',{name:'Beceri içe aktar'}));await screen.findByRole('article',{name:'İçe aktarma önizlemesi'});
 expect(invoke.mock.calls.find(c=>c[0]==='skill_import_request')[1].payload).toEqual({operation:'choose_file'});
 expect(invoke.mock.calls.some(c=>c[1].operation==='submit'||c[1].operation==='skill_prepare')).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:'İçe aktarmayı kabul et'}));
 const card=await screen.findByRole('article',{name:'Hızlı sistem özeti'});
 expect(within(card).getByRole('button',{name:'Planı hazırla'}).disabled).toBe(true);
 fireEvent.click(within(card).getByRole('button',{name:'Etkinleştir'}));
 await waitFor(()=>expect(within(card).getByRole('button',{name:'Planı hazırla'}).disabled).toBe(false));
 fireEvent.click(within(card).getByRole('button',{name:'Planı hazırla'}));await screen.findByRole('button',{name:'Planı başlat'});
 expect(screen.getByText(/Plan kaynağı: İçe aktarılan/)).toBeTruthy();expect(submitted).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:'İçe aktarılan planı önizle'}));
 await waitFor(()=>expect(invoke.mock.calls.some(c=>c[1].operation==='get')).toBe(true));
 await waitFor(()=>expect(screen.getByRole('button',{name:'Planı başlat'}).disabled).toBe(false));fireEvent.click(screen.getByRole('button',{name:'Planı başlat'}));
 await screen.findByText(/Tamamlandı · 3\/3/);
 fireEvent.click(within(card).getByRole('button',{name:'Devre dışı bırak'}));
 await waitFor(()=>expect(within(card).getByRole('button',{name:'Planı hazırla'}).disabled).toBe(true));
 expect(invoke.mock.calls.filter(c=>c[1].operation==='submit')).toHaveLength(1);
 expect(invoke.mock.calls.every(c=>c[0]!=='planner_request'||c[1].payload.operation==='state')).toBe(true);
});
