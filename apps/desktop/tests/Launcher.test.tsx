import { afterEach,beforeEach,expect,it,vi } from 'vitest';
import { act,cleanup,fireEvent,render,screen,waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
vi.mock('@tauri-apps/api/event',()=>({listen:vi.fn()}));
vi.mock('../src/connection',()=>({backendStatus:vi.fn(),connectionLabels:{connecting:'Bağlanıyor...',ready:'Hazır'}}));
vi.mock('../src/VoicePanel',()=>({VoicePanel:({active}:{active:boolean})=><div data-testid="voice-active">{String(active)}</div>}));
import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { backendStatus } from '../src/connection';
import { Launcher } from '../src/Launcher';
const snapshot={draft:'',review_id:null,review_draft:'',pending:null,reply:null,submitted:'',visible:true,error:null,last_open_ms:25,lifecycle:{created:1,destroyed:0,last_create_ms:10,last_destroy_ms:null}};
const local=(id:string)=>({routing:null,request_id:id,status:'succeeded',source:'local',reply:'Dört.',intent:'arithmetic',action:null,external_calls:0,error_code:null,estimated_usd:null,actual_usd:null,usage_known:true});
let visibility:((event:{payload:boolean})=>void)|undefined;
let remove=vi.fn<()=>void>();
beforeEach(()=>{
  remove=vi.fn<()=>void>();visibility=undefined;
  vi.mocked(listen).mockImplementation(async(_name,callback)=>{visibility=callback as typeof visibility;return remove;});
  vi.mocked(backendStatus).mockResolvedValue({state:'ready',error_code:null});
  const saved={...snapshot,review_id:null as string|null};
  vi.mocked(invoke).mockImplementation(async(name,args)=>{
    if(name==='launcher_snapshot')return {...saved};
    if(name==='launcher_save'){const value=args as {draft:string;reviewId:string|null;reviewDraft:string};saved.draft=value.draft;saved.review_id=value.reviewId;saved.review_draft=value.reviewDraft;}
    if(name==='launcher_chat')return local((args as {requestId:string}).requestId);
    return undefined;
  });
});
afterEach(()=>{cleanup();vi.clearAllMocks();});
it('initialization never submits chat, opens microphone or configures budgets',async()=>{
  render(<Launcher/>);await screen.findByText('Hazır');
  const calls=vi.mocked(invoke).mock.calls.map(c=>c[0]);
  expect(calls).not.toContain('launcher_chat');expect(calls).not.toContain('voice_command');expect(calls).not.toContain('configure_cloud');
  expect(screen.getByLabelText('Mesajınız')).toBeTruthy();
});
it('explicit text submit uses one request and shows plain local response',async()=>{
  render(<Launcher/>);await screen.findByText('Hazır');
  fireEvent.change(screen.getByLabelText('Mesajınız'),{target:{value:'2+2'}});
  const form=screen.getByRole('form',{name:'Hızlı NOVA mesajı'});
  fireEvent.submit(form);fireEvent.submit(form);
  await screen.findByText('Dört.');
  expect(vi.mocked(invoke).mock.calls.filter(c=>c[0]==='launcher_chat')).toHaveLength(1);
  expect(vi.mocked(invoke).mock.calls.some(c=>c[0]==='create_windows_task')).toBe(false);
});
it('hide/reopen preserves draft and never resends it',async()=>{
  render(<Launcher/>);await screen.findByText('Hazır');
  fireEvent.change(screen.getByLabelText('Mesajınız'),{target:{value:'taslak'}});
  fireEvent.keyDown(window,{key:'Escape'});
  await waitFor(()=>expect(invoke).toHaveBeenCalledWith('launcher_hide'));
  await act(async()=>visibility?.({payload:false}));expect(screen.getByTestId('voice-active').textContent).toBe('false');
  await act(async()=>visibility?.({payload:true}));
  expect((screen.getByLabelText('Mesajınız') as HTMLInputElement).value).toBe('taslak');
  expect(vi.mocked(invoke).mock.calls.some(c=>c[0]==='launcher_chat')).toBe(false);
});
it('strict remount disposes listener and keeps mutations explicit',async()=>{
  render(<StrictMode><Launcher/></StrictMode>);await screen.findByText('Hazır');
  expect(remove).toHaveBeenCalled();expect(vi.mocked(invoke).mock.calls.some(c=>c[0]==='launcher_chat')).toBe(false);
});
it('open-main only hands off original text; no tool or approval is sent',async()=>{
  render(<Launcher/>);await screen.findByText('Hazır');
  fireEvent.click(screen.getByRole('button',{name:'Ana pencere'}));
  await waitFor(()=>expect(invoke).toHaveBeenCalledWith('launcher_main',{text:'',routing:null}));
  expect(vi.mocked(invoke).mock.calls.some(c=>String(c[0]).includes('approval'))).toBe(false);
});
