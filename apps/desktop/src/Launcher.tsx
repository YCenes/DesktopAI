import {PlanPreviewContext} from './PlanPanel';
import { useCallback,useEffect,useRef,useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { backendStatus,connectionLabels,type BackendStatus } from './connection';
import { decodeChat,type ChatReply } from './chat';
import { inputError } from './text';
import { VoicePanel } from './VoicePanel';
import { WakePanel } from './WakePanel';
import { launcherSnapshot,launcherError,type LauncherLifecycle } from './launcherBridge';
import type {RoutingDecision} from './routing';

export function Launcher(){
  const [text,setText]=useState(''),[reply,setReply]=useState<ChatReply|null>(null),[pending,setPending]=useState<string|null>(null);
  const [visible,setVisible]=useState(false),[ready,setReady]=useState(false),[error,setError]=useState('');
  const [status,setStatus]=useState<BackendStatus>({state:'connecting',error_code:null});
  const [restored,setRestored]=useState<{id:string;text:string}>(),[openingMs,setOpeningMs]=useState<number|null>(null);
  const [lifecycle,setLifecycle]=useState<LauncherLifecycle>();
  const input=useRef<HTMLInputElement>(null),mounted=useRef(false),initialized=useRef(false),sending=useRef(false);
  const review=useRef<{id:string|null;text:string}>({id:null,text:''}),draft=useRef(''),saveQueue=useRef(Promise.resolve());
  const submitted=useRef('');
  const save=useCallback(()=>{
    if(!initialized.current)return;
    const payload={draft:draft.current,reviewId:review.current.id,reviewDraft:review.current.text};
    saveQueue.current=saveQueue.current.then(()=>invoke<void>('launcher_save',payload)).catch(()=>{if(mounted.current)setError('Taslak korunamadı. Pencereyi kapatmadan metni kontrol edin.');});
  },[]);
  const updateReview=useCallback((id:string|null,value:string)=>{review.current={id,text:value};save();},[save]);
  useEffect(()=>{draft.current=text;save();},[text,save]);
  useEffect(()=>{
    mounted.current=true;let cancelled=false;let unlisten:(()=>void)|undefined;
    const show=async()=>{
      if(cancelled)return;
      setVisible(true);
      try{await saveQueue.current;await invoke('launcher_ready');const snapshot=await launcherSnapshot();if(!cancelled){setOpeningMs(snapshot.last_open_ms);setLifecycle(snapshot.lifecycle);setPending(snapshot.pending);setReply(snapshot.reply);setText(snapshot.draft);if(snapshot.review_id)setRestored({id:snapshot.review_id,text:snapshot.review_draft});input.current?.focus();}}
      catch(e){if(!cancelled)setError(launcherError(e));}
    };
    void (async()=>{
      unlisten=await listen<boolean>('nova-launcher-visible',event=>{if(cancelled)return;setVisible(event.payload);if(event.payload)void show();});
      if(cancelled){unlisten();return;}
      const snapshot=await launcherSnapshot();if(cancelled)return;
      draft.current=snapshot.draft;review.current={id:snapshot.review_id,text:snapshot.review_draft};
      submitted.current=snapshot.submitted;
      setText(snapshot.draft);setReply(snapshot.reply);setPending(snapshot.pending);
      if(snapshot.review_id)setRestored({id:snapshot.review_id,text:snapshot.review_draft});
      initialized.current=true;setReady(true);await show();
    })().catch(e=>{if(!cancelled)setError(launcherError(e));});
    return()=>{cancelled=true;mounted.current=false;initialized.current=false;unlisten?.();};
  },[]);
  useEffect(()=>{
    if(!visible)return;let cancelled=false,busy=false;
    const poll=async()=>{
      if(busy)return;busy=true;
      try{
        const next=await backendStatus();if(!cancelled)setStatus(next);
        const snapshot=await launcherSnapshot();if(!cancelled){setLifecycle(snapshot.lifecycle);setOpeningMs(snapshot.last_open_ms);if(snapshot.error)setError(snapshot.error);if(pending&&snapshot.pending!==pending)setPending(snapshot.pending);}
        if(pending){const result=decodeChat(await invoke('launcher_poll',{requestId:pending}),pending);if(!cancelled){setReply(result);if(result.status!=='running')setPending(null);}}
      }catch(e){if(!cancelled)setError(launcherError(e));}finally{busy=false;}
    };
    void poll();const timer=setInterval(()=>void poll(),500);return()=>{cancelled=true;clearInterval(timer);};
  },[visible,pending]);
  async function hide(){try{await saveQueue.current;await invoke('launcher_hide');}catch(e){setError(launcherError(e));}}
  useEffect(()=>{
    const escape=(event:KeyboardEvent)=>{if(event.key==='Escape'&&!event.defaultPrevented){event.preventDefault();void hide();}};
    window.addEventListener('keydown',escape);return()=>window.removeEventListener('keydown',escape);
  },[]);
  async function submit(){
    if(!ready||pending||sending.current||status.state!=='ready')return;
    const invalid=inputError(text);if(invalid){setError(invalid.message);return;}
    sending.current=true;setError('');const id=crypto.randomUUID();setPending(id);
    submitted.current=text;
    try{
      const result=decodeChat(await invoke('launcher_chat',{requestId:id,text}),id);
      setReply(result);if(result.status!=='running')setPending(null);
      setText('');
    }catch(e){setError(launcherError(e));try{const snapshot=await launcherSnapshot();setPending(snapshot.pending);}catch{/* Belirsiz kimlik korunur. */}}
    finally{sending.current=false;}
  }
  async function openMain(value='',routing:RoutingDecision|null=null){try{await saveQueue.current;await invoke('launcher_main',{text:value,routing});}catch(e){setError(launcherError(e));}}
  return <PlanPreviewContext.Provider value={(goal,route)=>void openMain(goal,route??null)}><main className="launcher-root">
    <header><strong>NOVA</strong><span role="status">{connectionLabels[status.state]}</span>
      <button onClick={()=>void openMain()}>Ana pencere</button><button aria-label="Launcher'ı gizle" onClick={()=>void hide()}>Gizle ×</button></header>
    <form aria-label="Hızlı NOVA mesajı" onSubmit={e=>{e.preventDefault();void submit();}}>
      <label htmlFor="launcher-text">Mesajınız</label><div className="launcher-input">
      <input id="launcher-text" ref={input} value={text} maxLength={1024} autoComplete="off" placeholder="NOVA'ya sorun…"
        onKeyDown={e=>{if(e.key==='Enter'&&e.nativeEvent.isComposing)e.preventDefault();}} onChange={e=>setText(e.target.value)}/>
      <button disabled={!ready||status.state!=='ready'||!!pending}>Gönder</button></div>
    </form>
    <p className="launcher-note">Genel sohbet yalnız mevcut izin ve bütçeyle buluta gider. Ses yereldir.</p>
    {pending&&<p role="status">Yanıt bekleniyor; gizlemek çalışan isteği iptal etmez.</p>}
    {error&&<p role="alert">{error}</p>}
    {reply&&<div className="launcher-reply"><p>{reply.reply.length>280?`${reply.reply.slice(0,280)}…`:reply.reply}</p>
      {reply.reply.length>280&&<details><summary>Tam yanıt</summary><p>{reply.reply}</p></details>}
      <small>{{cloud:'Bulut',local:'Yerel',offline:'Çevrimdışı',fake:'Simülasyon'}[reply.source]} · Maliyet: {reply.actual_usd??reply.estimated_usd??'0'} USD</small>
      {(reply.action||reply.routing?.kind==='tool_request'||reply.routing?.kind==='plan_proposal')&&<button onClick={()=>void openMain(submitted.current,reply.routing?.kind==='tool_request'||reply.routing?.kind==='plan_proposal'?reply.routing:null)}>Ana pencerede incele</button>}</div>}
    {ready&&visible&&<WakePanel connected={status.state==='ready'} compact/>}
    {ready&&<VoicePanel connected={status.state==='ready'} compact active={visible} onReviewDraft={updateReview} restoredReview={restored} onProposal={p=>void openMain(p.text,p.route)}/>}
    <details className="launcher-metrics"><summary>Pencere tanılama</summary><p>Son açılış → renderer hazır / focus: {openingMs?.toFixed(1)??'—'} ms. Fiziksel input/ekran veya ses gecikmesi değildir.</p>
      <p>Oluşturma: {lifecycle?.last_create_ms?.toFixed(1)??'—'} ms; destroy → window kaydının kalkması: {lifecycle?.last_destroy_ms?.toFixed(1)??'—'} ms. Sayılar: {lifecycle?.created??0} oluşturma / {lifecycle?.destroyed??0} destroy. RAM'in serbest kaldığını kanıtlamaz.</p></details>
  </main></PlanPreviewContext.Provider>;
}
