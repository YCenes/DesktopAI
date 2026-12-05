import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,cleanup,within} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {decodePlan} from '../src/plans';
import {decodeSkills} from '../src/skills';
import {decodeRouting} from '../src/routing';
import {decodeChat} from '../src/chat';
import {PlanPanel} from '../src/PlanPanel';
let data;
beforeAll(()=>{
 const root=resolve(process.cwd(),'../..');
 data=JSON.parse(execFileSync(resolve(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python'),[resolve(root,'apps/backend/tests/skills_contract_fixture.py')],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:131072}));
},25000);
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('actual authenticated backend/SQLite V4 payloads pass strict TS validation',()=>{
 expect(decodeSkills(data.listing)).toHaveLength(4);
 for(const p of [...data.plans,data.final])expect(decodePlan(p).spec.schema_version).toBe(4);
 expect(decodeRouting(data.text.routing).template).toBe('power_audio_snapshot');
 expect(decodeChat(data.chat,data.chat.request_id).external_calls).toBe(0);
});
it.each(['hash','extra','input','cycle','mutation','condition','binding','scope'])('rejects malformed V4 transport: %s',mode=>{
 const p=structuredClone(data.plans[2]);
 if(mode==='hash')p.spec.skill.manifest_sha256='bad';
 if(mode==='extra')p.spec.skill.permission=true;
 if(mode==='input')p.spec.skill.inputs.threshold=true;
 if(mode==='cycle')p.spec.steps[0].depends_on=['apps'];
 if(mode==='mutation')p.spec.steps[1].tool_id='windows.set_output_mute';
 if(mode==='condition')p.spec.steps[1].condition.percent=101;
 if(mode==='binding')p.spec.steps[1].condition.percent=1;
 if(mode==='scope')p.required_scopes=['windows.audio.control'];
 expect(()=>decodePlan(p)).toThrow();
});
it('discovery rejects mutations and conflicting identities',()=>{
 const v=structuredClone(data.listing);v.skills[0].tools[0].tool_id='windows.set_output_volume';expect(()=>decodeSkills(v)).toThrow();
 const duplicate=structuredClone(data.listing);duplicate.skills[1]=duplicate.skills[0];expect(()=>decodeSkills(duplicate)).toThrow();
});
function mock(){
 vi.mocked(invoke).mockImplementation((name,a)=>{
  if(name==='planner_request')return Promise.reject({error_code:'PLANNER_CAPABILITY_UNVERIFIED',message:'Bulut kapalı.',request_id:null});
  if(a.operation==='skills_list')return Promise.resolve(data.listing);
  if(a.operation==='list')return Promise.resolve({plans:[]});
  if(a.operation==='skill_prepare')return Promise.resolve(data.plans.find(x=>x.spec.skill.skill_id===a.skillId));
  if(a.operation==='get')return Promise.resolve(data.plans[3]);
  if(a.operation==='submit')return Promise.resolve(data.final);
  throw Error('Unexpected IPC');
 });
}
it('skill discovery -> prepare -> same-ID preview -> explicit start, no cloud call',async()=>{
 mock();render(<PlanPanel connected offeredGoal=""/>);
 const card=await screen.findByRole('article',{name:'Güç ve ses bilgisi'});
 expect(invoke.mock.calls.some(c=>['submit','skill_prepare'].includes(c[1].operation))).toBe(false);
 fireEvent.click(within(card).getByRole('button',{name:'Planı hazırla'}));
 await screen.findByRole('button',{name:'Planı başlat'});
 expect(screen.getByText(/Plan kaynağı: Yerleşik beceri/)).toBeTruthy();
 expect(invoke.mock.calls.some(c=>c[1].operation==='submit')).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:'Beceri plan önizlemesini aç'}));
 await waitFor(()=>expect(invoke.mock.calls.some(c=>c[1].operation==='get')).toBe(true));
 await waitFor(()=>expect(screen.getByRole('button',{name:'Planı başlat'}).disabled).toBe(false));
 fireEvent.click(screen.getByRole('button',{name:'Planı başlat'}));
 await screen.findByText(/Tamamlandı · 2\/2/);
 const starts=invoke.mock.calls.filter(c=>c[1].operation==='submit');expect(starts).toHaveLength(1);expect(starts[0][1].planId).toBe(data.final.spec.plan_id);
 expect(invoke.mock.calls.some(c=>c[1].operation==='prepare'||c[0]==='planner_request'&&c[1].payload.operation!=='state')).toBe(false);
});
it('missing explicit drive/threshold blocks prepare; no C default',async()=>{
 mock();render(<PlanPanel connected offeredGoal=""/>);
 const card=await screen.findByRole('article',{name:'Sistem durumu'});
 expect(screen.getByLabelText('Beceri disk harfi').value).toBe('');
 expect(within(card).getByRole('button',{name:'Planı hazırla'}).disabled).toBe(true);
 const conditional=screen.getByRole('article',{name:'Koşullu uygulama bilgisi'});
 expect(within(conditional).getByRole('button',{name:'Planı hazırla'}).disabled).toBe(true);
 fireEvent.change(screen.getByLabelText('Beceri RAM eşiği'),{target:{value:'0'}});
 expect(within(conditional).getByRole('button',{name:'Planı hazırla'}).disabled).toBe(false);
 fireEvent.change(screen.getByLabelText('Beceri disk harfi'),{target:{value:'D'}});
 fireEvent.click(within(card).getByRole('button',{name:'Planı hazırla'}));
 await screen.findByRole('button',{name:'Planı başlat'});
 expect(invoke.mock.calls.find(c=>c[1].operation==='skill_prepare')[1].skillInputs).toEqual({drive:'D'});
});
it('a delayed skill draft cannot overwrite a newly offered goal',async()=>{
 mock();const base=vi.mocked(invoke).getMockImplementation();let release;
 vi.mocked(invoke).mockImplementation((n,a)=>a.operation==='skill_prepare'?new Promise(r=>{release=r;}):base(n,a));
 const r=render(<PlanPanel connected offeredGoal=""/>);
 fireEvent.click(within(await screen.findByRole('article',{name:'Güç ve ses bilgisi'})).getByRole('button',{name:'Planı hazırla'}));
 r.rerender(<PlanPanel connected offeredGoal="Bilgisayarımın durumunu kontrol et."/>);
 release(data.plans[3]);
 await waitFor(()=>expect(screen.getByLabelText('Plan hedefi').value).toBe('Bilgisayarımın durumunu kontrol et.'));
 expect(screen.queryByRole('button',{name:'Planı başlat'})).toBeNull();
});
it('natural power/audio preview does not demand an unrelated disk or a cloud call',async()=>{
 mock();const base=vi.mocked(invoke).getMockImplementation();
 vi.mocked(invoke).mockImplementation((n,a)=>a.operation==='prepare'?Promise.resolve(data.plans[3]):base(n,a));
 render(<PlanPanel connected offeredGoal={data.input}/>);
 expect(screen.getByRole('button',{name:'Yerel planı önizle'}).disabled).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:'Yerel planı önizle'}));
 await screen.findByRole('button',{name:'Planı başlat'});
 expect(invoke.mock.calls.find(c=>c[1].operation==='prepare')[1].drive).toBeNull();
 expect(invoke.mock.calls.some(c=>c[1].operation==='submit')).toBe(false);
});
