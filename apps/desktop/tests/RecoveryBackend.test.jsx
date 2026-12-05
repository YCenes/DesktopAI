import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,cleanup} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {decodeRecovery} from '../src/recovery';
import {decodePlan} from '../src/plans';
import {RecoveryPanel} from '../src/RecoveryPanel';
let data;
beforeAll(()=>{
 const root=resolve(process.cwd(),'../..');
 data=JSON.parse(execFileSync(resolve(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python'),[resolve(root,'apps/backend/tests/recovery_contract_fixture.py')],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:262144}));
},25000);
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('actual authenticated API/SQLite V3 and recovery JSON decode',()=>{
 for(const k of ['denied','available','preview','final'])expect(decodeRecovery(data[k]).root_plan_id).toBe(data.root.spec.plan_id);
 expect(decodePlan(data.final.continuation).spec.schema_version).toBe(3);
 expect(data.preserved.status).toBe('partially_completed');
 expect(data.final.assessment).toBe('satisfied');
});
it.each(['tool','args','root','limit','unknown','version','condition'])('rejects malformed recovery %s',mode=>{
 const v=structuredClone(data.preview);
 if(mode==='tool')v.proposal.steps[0].tool_id='windows.set_output_volume';
 if(mode==='args')v.proposal.steps[0].arguments={path:'unsafe'};
 if(mode==='root')v.proposal.recovery.root_plan_id='bad';
 if(mode==='limit')v.remaining_active_ms=20001;
 if(mode==='unknown')v.extra=true;
 if(mode==='version')v.proposal.schema_version=4;
 if(mode==='condition')v.proposal.steps[0].condition={kind:'memory_usage_above',source_step_id:'cpu',percent:50};
 expect(()=>decodeRecovery(v)).toThrow();
});
it('permission guidance, local preview, and continuation each require explicit actions; no cloud',async()=>{
 let restored=false;const onPlan=vi.fn();
 vi.mocked(invoke).mockImplementation((name,args)=>{
  expect(name).toBe('plan_request');
  if(args.operation==='recovery_get')return Promise.resolve(restored?data.available:data.denied);
  if(args.operation==='recovery_prepare')return Promise.resolve(data.preview);
  if(args.operation==='recovery_submit')return Promise.resolve(data.final);
  throw Error('Unexpected operation');
 });
 render(<RecoveryPanel connected plan={data.root} onPlan={onPlan}/>);
 await screen.findByText(/Gerekli oturum izni kapalı/);
 expect(screen.queryByRole('button',{name:'Devam planını hazırla'})).toBeNull();
 expect(onPlan).not.toHaveBeenCalled();restored=true;
 fireEvent.click(screen.getByRole('button',{name:'Gerekli izni ve devam durumunu kontrol et'}));
 fireEvent.click(await screen.findByRole('button',{name:'Devam planını hazırla'}));
 await screen.findByLabelText('Devam önizlemesi');
 expect(onPlan).not.toHaveBeenCalled();
 expect(invoke.mock.calls.some(c=>c[1].operation==='recovery_submit')).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:'Devam planını başlat'}));
 await waitFor(()=>expect(onPlan).toHaveBeenCalledWith(data.final.continuation));
 expect(invoke.mock.calls.filter(c=>c[1].operation==='recovery_submit')).toHaveLength(1);
 expect(invoke.mock.calls.every(c=>c[0]==='plan_request')).toBe(true);
});
it('expired proposal cannot start and disconnected cannot submit',async()=>{
 vi.mocked(invoke).mockResolvedValue({...data.preview,status:'expired'});
 const r=render(<RecoveryPanel connected plan={data.root} onPlan={vi.fn()}/>);
 await screen.findByText(/Öneri eski veya geçersiz/);
 expect(screen.queryByRole('button',{name:'Devam planını başlat'})).toBeNull();
 r.rerender(<RecoveryPanel connected={false} plan={data.root} onPlan={vi.fn()}/>);
 expect(screen.getByRole('button',{name:'Gerekli izni ve devam durumunu kontrol et'}).disabled).toBe(true);
});
