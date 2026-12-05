import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
import {beforeAll,afterEach,it,expect,vi} from 'vitest';
import {render,screen,fireEvent,waitFor,cleanup} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {decodeCapability} from '../src/capability';
import {CapabilityPanel} from '../src/CapabilityPanel';
let data;
beforeAll(()=>{const root=resolve(process.cwd(),'../..');data=JSON.parse(execFileSync(resolve(root,'.venv/Scripts/python.exe'),[resolve(root,'apps/backend/tests/capability_contract_fixture.py')],{cwd:root,encoding:'utf8',timeout:20000,maxBuffer:131072}));},25000);
afterEach(()=>{cleanup();vi.resetAllMocks();});
it('actual authenticated API and restart payloads pass strict TS decoding',()=>{for(const v of Object.values(data))expect(decodeCapability(v)).toBe(v);});
it.each(['accounting','binding','extra','counter','missing','type'])('strictly rejects %s',mode=>{
 const v=structuredClone(data.accepted);
 if(mode==='accounting')v.accounting_valid=false;if(mode==='binding')v.binding_sha256='bad';if(mode==='extra')v.evidence={};if(mode==='counter')v.inference_count=2;if(mode==='missing')delete v.expires_at;if(mode==='type')v.schema_valid='true';
 expect(()=>decodeCapability(v)).toThrow();
});
function mock(){vi.mocked(invoke).mockImplementation((_n,{payload:p})=>Promise.resolve(p.operation==='capability_state'?data.state:p.operation==='capability_prepare'?data.prepared:p.operation==='capability_start'?data.passed:data.accepted));}
it('prepare is local, paid consent unchecked, start and evidence acceptance are separate',async()=>{
 mock();render(<CapabilityPanel connected configurationKey="initial"/>);
 await screen.findByText(/Doğrulanmamış/);
 expect(invoke.mock.calls.every(c=>c[1].payload.operation==='capability_state')).toBe(true);
 fireEvent.click(screen.getByRole('button',{name:'Doğrulama isteğini hazırla'}));
 const paid=await screen.findByRole('button',{name:'Modeli doğrula'});
 expect(screen.getByText('CPU ve RAM kullanımımı birlikte göster.')).toBeTruthy();expect(paid.disabled).toBe(true);
 const consent=screen.getByLabelText('Bu tek ücretli doğrulama isteğini onaylıyorum');expect(consent.checked).toBe(false);fireEvent.click(consent);fireEvent.click(paid);
 await screen.findByRole('button',{name:'Doğrulama sonucunu kabul et'});
 expect(invoke.mock.calls.filter(c=>c[1].payload.operation==='capability_start')).toHaveLength(1);
 expect(invoke.mock.calls.some(c=>c[1].payload.operation==='capability_accept')).toBe(false);
 fireEvent.click(screen.getByRole('button',{name:'Doğrulama sonucunu kabul et'}));
 await screen.findByText(/Kanıt kabul edildi/);
 expect(invoke.mock.calls.every(c=>c[0]==='planner_request'&&c[1].payload.operation.startsWith('capability_'))).toBe(true);
});
it('configuration change discards a prepared authorization without sending anything',async()=>{
 mock();const r=render(<CapabilityPanel connected configurationKey="one"/>);
 fireEvent.click(await screen.findByRole('button',{name:'Doğrulama isteğini hazırla'}));await screen.findByRole('button',{name:'Modeli doğrula'});
 r.rerender(<CapabilityPanel connected configurationKey="two"/>);
 await waitFor(()=>expect(screen.queryByRole('button',{name:'Modeli doğrula'})).toBeNull());
 expect(invoke.mock.calls.some(c=>c[1].payload.operation==='capability_start')).toBe(false);
});
it('partial verification never offers acceptance or an automatic retry',async()=>{
 mock();const base=vi.mocked(invoke).getMockImplementation();
 vi.mocked(invoke).mockImplementation((n,a)=>a.payload.operation==='capability_start'?Promise.resolve({...data.passed,status:'verification_failed',phase:'unknown',accounting_valid:false,reservation_state:'uncertain',recorded_usd:null,verified_at:null,expires_at:null}):base(n,a));
 render(<CapabilityPanel connected configurationKey="initial"/>);fireEvent.click(await screen.findByRole('button',{name:'Doğrulama isteğini hazırla'}));await screen.findByRole('button',{name:'Modeli doğrula'});
 fireEvent.click(screen.getByLabelText('Bu tek ücretli doğrulama isteğini onaylıyorum'));fireEvent.click(screen.getByRole('button',{name:'Modeli doğrula'}));
 await screen.findByText(/Accounting: FAIL/);expect(screen.queryByRole('button',{name:'Doğrulama sonucunu kabul et'})).toBeNull();
 expect(invoke.mock.calls.filter(c=>c[1].payload.operation==='capability_start')).toHaveLength(1);
});
