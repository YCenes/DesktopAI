import {afterEach,beforeEach,it,expect,vi} from 'vitest';
import {cleanup,render,screen,fireEvent,waitFor,within} from '@testing-library/react';
vi.mock('@tauri-apps/api/core',()=>({invoke:vi.fn()}));
import {invoke} from '@tauri-apps/api/core';
import {App} from '../src/App';
import {cloud} from './chatFixtures';
import {applicationNames} from '../src/applicationPermissions';
let reviewing=false;
beforeEach(()=>{
 reviewing=false;
 vi.mocked(invoke).mockImplementation(async(command)=>{
  switch(command){
   case 'backend_status':return {state:'ready',error_code:null};
   case 'launcher_snapshot':return {error:null};case 'launcher_handoff':return null;
   case 'cloud_settings':return cloud;
   case 'voice_status':return {session_id:reviewing?'00000000-0000-0000-0000-000000000001':null,state:reviewing?'reviewing':'idle',microphone_active:false,transcript:reviewing?'2 artı 3 kaç':'',reply:'',error_code:null,message:null,volume:.7,max_seconds:15,metrics:{},routing:null};
   case 'voice_input':case 'voice_output':return {selected_id:null,effective_id:null,devices:[],error_code:null};
   case 'voice_memory':return {mode:'normal',busy:false,cleanup_active:false,error_code:null,last_cleanup:null};
   case 'wake_status':return {enabled:false,state:'DISABLED',phrase:'Hey Jarvis',metrics:{},error_code:null,calibration:{events:[],dropped:0,failures:0}};
   case 'system_permissions':return {revision:0,system_information:false,visible_applications:false,audio_mutations:false,pending:false,session_only:true};
   case 'application_permissions':return Object.entries(applicationNames).map(([app_id,name])=>({app_id,name,source:'managed',source_path:'C:/synthetic/policy.sqlite3',read_only:false,revision:0,enabled:false,stored_sha256:null,identity_status:'not_checked',verification:null,error_code:null,task_approval_required:true}));
   case 'list_windows_tasks':case 'list_simulated_tasks':return {tasks:[]};
   case 'plan_request':return {plans:[]};
   case 'planner_request':return {enabled:false,status:'idle',goal:null,ticket:null,request_id:null,reply:null,plan:null,estimated_usd:null,actual_usd:null,usage_known:true,block_code:'PRICING_INVALID'};
   default:throw Error('Unexpected write: '+command);
  }
 });
});
afterEach(()=>{cleanup();vi.resetAllMocks();});
function nav(name:string){fireEvent.click(within(screen.getByRole('navigation',{name:'Ana gezinme'})).getByRole('button',{name}));}
it('all seven real pages navigate without mutation or duplicate configuration reads',async()=>{
 render(<App/>);await screen.findByText('Uyandırma kapalı');
 for(const name of ['Görevler ve planlar','Geçmiş','İzinler','Ses ve uyandırma','Ayarlar','Geliştirici','Asistan']){
  nav(name);expect(screen.getByRole('heading',{level:1,name})).toBeTruthy();
  expect(within(screen.getByRole('navigation')).getByRole('button',{name}).getAttribute('aria-current')).toBe('page');
 }
 const calls=vi.mocked(invoke).mock.calls;
 for(const name of ['cloud_settings','application_permissions','system_permissions','voice_input','voice_output'])expect(calls.filter(c=>c[0]===name)).toHaveLength(1);
 expect(calls.some(c=>['voice_command','voice_confirm','wake_configure','configure_cloud','create_windows_task','configure_system_permissions'].includes(c[0]))).toBe(false);
 expect(calls.filter(c=>c[0]==='plan_request').every(c=>['list','skills_list','mcp_state'].includes(String((c[1] as Record<string,unknown>)?.operation)))).toBe(true);
});
it('voice Review draft survives navigation; nothing submits, cancels or activates capture',async()=>{
 reviewing=true;render(<App/>);
 const draft=await screen.findByRole('textbox',{name:'Metni düzelt'});
 fireEvent.change(draft,{target:{value:'2 artı 4 kaç'}});
 nav('Geçmiş');nav('Ses ve uyandırma');nav('Asistan');
 expect(screen.getByRole('textbox',{name:'Metni düzelt'}).getAttribute('aria-describedby')).toBeTruthy();
 expect((screen.getByRole('textbox',{name:'Metni düzelt'}) as HTMLTextAreaElement).value).toBe('2 artı 4 kaç');
 expect(vi.mocked(invoke).mock.calls.some(c=>['voice_confirm','voice_command','wake_configure'].includes(c[0]))).toBe(false);
});
it('unsaved model and budget controls remain in Settings without saving on navigation',async()=>{
 render(<App/>);await screen.findByText('Uyandırma kapalı');nav('Ayarlar');
 const budget=screen.getByRole('textbox',{name:'Aylık limit (USD)'});fireEvent.change(budget,{target:{value:'7.50'}});
 nav('İzinler');nav('Asistan');nav('Ayarlar');
 expect((screen.getByRole('textbox',{name:'Aylık limit (USD)'}) as HTMLInputElement).value).toBe('7.50');
 expect(vi.mocked(invoke).mock.calls.some(c=>c[0]==='configure_cloud')).toBe(false);
});
it('example chips only fill the composer; diagnostics are outside Assistant',async()=>{
 render(<App/>);await screen.findByText('Uyandırma kapalı');
 fireEvent.click(screen.getByRole('button',{name:'RAM kullanımımı göster.'}));
 expect((screen.getByRole('textbox',{name:'Sohbet mesajınız'}) as HTMLInputElement).value).toBe('RAM kullanımımı göster.');
 expect(screen.queryByRole('button',{name:'Kalibrasyonu yenile'})).toBeNull();
 nav('Geliştirici');expect(screen.getByText('Bellek kalibrasyonu — salt okunur')).toBeTruthy();
 expect(vi.mocked(invoke).mock.calls.some(c=>['start_chat','create_windows_task'].includes(c[0]))).toBe(false);
});
