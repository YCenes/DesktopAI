// Dev-server-only entry. Not imported by index/main or included in the Vite build.
import React from 'react';
import {createRoot} from 'react-dom/client';
import {cloud} from '../tests/chatFixtures';
import '../src/style.css';
const data=await fetch('/dev/fixtures.json').then(r=>r.json());
const apps=['windows.notepad','windows.explorer','windows.edge','windows.vscode'];
const names=['Not Defteri','Dosya Gezgini','Microsoft Edge','Visual Studio Code'];
const calls:string[]=[];
const blocked:string[]=[];
const snapshot={draft:'',review_id:null,review_draft:'',pending:null,reply:null,submitted:'',visible:true,error:null,last_open_ms:null,lifecycle:{created:1,destroyed:0,last_create_ms:2,last_destroy_ms:null}};
const w=window as unknown as {__TAURI_INTERNALS__:unknown;__preview:unknown};
w.__TAURI_INTERNALS__={invoke:async(command:string,args:Record<string,unknown>={})=>{
  calls.push(command);if(calls.length>500)calls.shift();
  switch(command){
    case 'backend_status':return {state:'ready',error_code:null};
    case 'launcher_snapshot':return snapshot;
    case 'launcher_handoff':return null;
    case 'cloud_settings':return {...cloud,provider:'vercel',simulated:false,credential_ready:false};
    case 'list_simulated_tasks':return {tasks:[]};
    case 'list_windows_tasks':return data.history;
    case 'system_permissions':return {revision:0,system_information:false,visible_applications:false,audio_mutations:false,pending:false,session_only:true};
    case 'application_permissions':return apps.map((app_id,i)=>({app_id,name:names[i],source:'managed',source_path:'C:/synthetic/application-permissions.sqlite3',read_only:false,revision:0,enabled:false,stored_sha256:null,identity_status:'not_checked',verification:null,error_code:null,task_approval_required:true}));
    case 'voice_status':return {session_id:null,state:'idle',microphone_active:false,transcript:'',reply:'',error_code:null,message:null,volume:.7,max_seconds:15,metrics:{},routing:null};
    case 'voice_input':case 'voice_output':if(!args.select)return {selected_id:null,effective_id:null,devices:[],error_code:null};break;
    case 'voice_owner':return {known:true,window:null,phase:null,active:false};
    case 'voice_memory':if(!args.mode)return {mode:'normal',busy:false,cleanup_active:false,error_code:null,last_cleanup:null};break;
    case 'wake_status':return {enabled:false,state:'DISABLED',phrase:'Hey Jarvis',error_code:null,event_id:null,cleanup:null,metrics:{},calibration:{version:1,dropped:0,failures:0,events:[]}};
    case 'plan_request':
      if(args.operation==='list')return data.listing;
      if(args.operation==='get')return data.plans.find((p:{spec:{plan_id:string}})=>p.spec.plan_id===args.planId);
      break;
  }
  blocked.push(command);throw {error_code:'PREVIEW_READ_ONLY',message:'İzole önizlemede bu işlem kapalı.',request_id:null};
}};
const {App}=await import('../src/App');
createRoot(document.getElementById('root')!).render(<App/>);
const query=new URLSearchParams(location.search);
const page=query.get('page')||'assistant';
const delay=(ms:number)=>new Promise(r=>setTimeout(r,ms));
await delay(600);
document.querySelector<HTMLButtonElement>(`[data-page="${page}"]`)?.click();
await delay(300);
if(page==='tasks'||query.has('plan')){
  [...document.querySelectorAll<HTMLButtonElement>('[aria-label="Son planlar"] button')].find(b=>b.getAttribute('aria-label')?.startsWith(data.inputs[0]))?.click();await delay(500);
}
if(page==='history'){
  document.querySelector<HTMLButtonElement>('[aria-label="Son gerçek görevler"] button')?.click();await delay(250);
}
if(query.has('focus'))document.querySelector('[aria-label="Seçili plan"]')?.scrollIntoView({block:'start'});
// Numeric layout evidence from the real rendered DOM, never audio/user content.
function measure(){
  const width=document.documentElement.clientWidth;
  const visible=(el:Element)=>!!el.getClientRects().length;
  const overflow=[...document.querySelectorAll('#root *')].filter(visible).filter(el=>{
    const r=el.getBoundingClientRect();return r.width>0&&(r.right>width+1||r.left< -1);
  }).slice(0,12).map(el=>({tag:el.tagName,class:el.className}));
  const plan=document.querySelector('[aria-label="Seçili plan"]');
  const section=document.querySelector('#plan-panel');
  const result={width,scroll:document.documentElement.scrollWidth,overflow,page,
    planWidth:plan?.getBoundingClientRect().width??null,planLayout:section?getComputedStyle(section).display:null,
    stepWidths:[...document.querySelectorAll('.plan-step')].map(el=>el.getBoundingClientRect().width),
    activePage:document.querySelector('[aria-current="page"]')?.textContent??null,
    blockedWrites:[...blocked]};
  let el=document.getElementById('preview-result');if(!el){el=document.createElement('script');el.id='preview-result';el.setAttribute('type','application/json');document.body.append(el);}el.textContent=JSON.stringify(result);return result;
}
w.__preview={measure,calls};measure();
document.body.dataset.previewReady='true';
