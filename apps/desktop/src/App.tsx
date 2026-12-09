import {FilesystemPermissions,FilesystemTask} from './FilesystemPanel';
import {GithubPanel} from './GithubPanel';
import {McpPanel} from './McpPanel';
import {useCallback,useEffect,useRef,useState} from 'react';
import {invoke} from '@tauri-apps/api/core';
import {Icon,PageHeader,StatusBadge,pages,type Page} from './ui';
import {PlanPanel,PlanPreviewContext} from './PlanPanel';
import {backendStatus,restartBackend,connectionLabels,type BackendStatus} from './connection';
import {TextPanel} from './TextPanel';
import {TaskPanel} from './TaskPanel';
import {WindowsPanel} from './WindowsPanel';
import {ChatPanel} from './ChatPanel';
import {VoicePanel} from './VoicePanel';
import {WakePanel} from './WakePanel';
import {VoiceMemoryPanel} from './VoiceMemoryPanel';
import {ApplicationPermissionPanel} from './ApplicationPermissionPanel';
import {SystemPermissionPanel} from './SystemPermissionPanel';
import {decodeRouting,type TaskProposal} from './routing';
const failed:BackendStatus={state:'failed',error_code:'HOST_UNAVAILABLE'};
export function App(){
  const [page,setPage]=useState<Page>('assistant');
  const [planGoal,setPlanGoal]=useState('');
  const [permissionRevision,setPermissionRevision]=useState(0);
  const [windowsDraft,setWindowsDraft]=useState('');
  const [taskProposal,setTaskProposal]=useState<TaskProposal>();
  const [launcherError,setLauncherError]=useState('');
  const [voiceRestore,setVoiceRestore]=useState<{id:string;text:string}>();
  const [wakeState,setWakeState]=useState<{state:string;enabled:boolean}|null>(null);
  const updateWake=useCallback((state:string,enabled:boolean)=>setWakeState(old=>old?.state===state&&old.enabled===enabled?old:{state,enabled}),[]);
  const [status,setStatus]=useState<BackendStatus>({state:'connecting',error_code:null});
  const restarting=useRef(false),mounted=useRef(false),revision=useRef(0);
  function navigate(next:Page){setPage(next);requestAnimationFrame(()=>document.getElementById('page-title')?.focus());}
  function offerPlan(goal:string){setPlanGoal(goal);navigate('tasks');}
  function openPermissions(){navigate('permissions');requestAnimationFrame(()=>document.getElementById('application-permissions')?.focus());}
  function acceptProposal(p:TaskProposal){setTaskProposal(p);setWindowsDraft(p.text);navigate('tasks');}
  function acceptText(text:string){setTaskProposal(undefined);setWindowsDraft(text);navigate('tasks');}
  useEffect(()=>{
    mounted.current=true;let cancelled=false;let timer:ReturnType<typeof setTimeout>;
    async function poll(){
      if(!restarting.current){
        const requestRevision=revision.current;
        try{
          const next=await backendStatus();
          if(!cancelled&&!restarting.current&&requestRevision===revision.current)setStatus(next);
          void invoke<{error:string|null}>('launcher_snapshot').then(s=>{if(!cancelled)setLauncherError(s.error??'');}).catch(()=>{});
          void invoke<{text:string;review_id:string|null;review_draft:string;routing?:unknown}|null>('launcher_handoff').then(h=>{
            if(cancelled||!h||next.state!=='ready'||requestRevision!==revision.current)return;
            if(h.text)acceptText(h.text);
            if(h.routing){const route=decodeRouting(h.routing);if(route.kind==='tool_request')acceptProposal({id:crypto.randomUUID(),text:h.text,route});else if(route.kind==='plan_proposal')offerPlan(h.text);}
            if(h.review_id){setVoiceRestore({id:h.review_id,text:h.review_draft});navigate('assistant');}
          }).catch(()=>{});
        }catch{if(!cancelled&&!restarting.current&&requestRevision===revision.current)setStatus(failed);}
      }
      if(!cancelled)timer=setTimeout(poll,1000);
    }
    void poll();return()=>{cancelled=true;mounted.current=false;clearTimeout(timer);};
  },[]);
  async function reconnect(){
    if(restarting.current)return;restarting.current=true;++revision.current;setTaskProposal(undefined);setStatus({state:'reconnecting',error_code:null});
    try{const next=await restartBackend();if(mounted.current)setStatus(next);}catch{if(mounted.current)setStatus(failed);}finally{restarting.current=false;}
  }
  const ready=status.state==='ready';
  return <PlanPreviewContext.Provider value={offerPlan}>
    <a className="skip-link" href="#workspace-content">İçeriğe geç</a>
    <div className="app-shell" onClickCapture={event=>{
      const anchor=(event.target as HTMLElement).closest('a');
      if(anchor?.hash==='#filesystem-permissions'){event.preventDefault();navigate('permissions');requestAnimationFrame(()=>document.getElementById('filesystem-permissions')?.focus());}
      if(anchor?.hash==='#connections'){event.preventDefault();navigate('settings');requestAnimationFrame(()=>document.getElementById('connections')?.focus());}
      if(anchor?.hash==='#system-permissions'||anchor?.hash==='#application-permissions'){event.preventDefault();openPermissions();}
    }}>
      <aside className="app-sidebar" aria-label="CAN çalışma alanı">
        <div className="app-brand"><span className="brand-mark" aria-hidden="true">C</span><div><strong>CAN</strong><small>Kişisel masaüstü asistanı</small></div></div>
        <nav aria-label="Ana gezinme">{pages.map(item=><button key={item.id} data-page={item.id} aria-current={page===item.id?'page':undefined} onClick={()=>navigate(item.id)}><Icon name={item.id}/><span>{item.title}</span></button>)}</nav>
        <div className="sidebar-footer"><span className={`indicator ${status.state}`} aria-hidden="true"/>Yerel araçlar · açık kontrol</div>
      </aside>
      <main id="workspace-content" className="app-content" tabIndex={-1}>
        <header className="workspace-bar"><div className="connection-status" aria-label="Backend bağlantısı"><span className={`indicator ${status.state}`} aria-hidden="true"/><span role="status" aria-live="polite">{connectionLabels[status.state]}</span></div><button className="button-quiet" onClick={()=>void invoke('launcher_show').catch(()=>setLauncherError('Hızlı erişim açılamadı.'))}>Hızlı erişim <kbd>Ctrl+Alt+Space</kbd></button></header>
        {launcherError&&<p role="alert">{launcherError}</p>}
        {status.state==='failed'&&<div className="connection-recovery"><p>Yerel bağlantı kullanılamıyor. Veriler güncel olmayabilir.</p><button onClick={()=>void reconnect()}>Yeniden bağlan</button></div>}
        <PageHeader page={page}/>
        <div id="page-assistant" className="workspace-page assistant-page" tabIndex={-1} hidden={page!=='assistant'}>
          <div className="assistant-status"><StatusBadge tone={!ready?'unknown':wakeState?.state==='ERROR'?'failed':wakeState?.state==='LISTENING_FOR_WAKE_WORD'?'running':'neutral'}>{!ready?'Uyandırma durumu doğrulanamıyor':!wakeState?'Uyandırma durumu bekleniyor':wakeState.state==='ERROR'?'Uyandırma hatası · dinleme kapalı':!wakeState.enabled?'Uyandırma kapalı':wakeState.state==='LISTENING_FOR_WAKE_WORD'?'Mikrofon açık · Wake dinliyor':'Uyandırma duraklatıldı / hazırlanıyor'}</StatusBadge><button className="button-quiet" onClick={()=>navigate('voice')}>Uyandırma ayarları</button></div>
          <ChatPanel connected={ready} onAction={acceptText} onProposal={acceptProposal} settingsTarget="cloud-settings-slot"/>
          <VoicePanel connected={ready} restoredReview={voiceRestore} onProposal={acceptProposal} settingsTarget="voice-settings-slot" diagnosticsTarget="voice-diagnostics-slot"/>
        </div>
        <div id="page-tasks" className="workspace-page" tabIndex={-1} hidden={page!=='tasks'}>
          <PlanPanel connected={ready} offeredGoal={planGoal} historyTarget="plan-history-slot" onHistorySelect={()=>navigate('tasks')}/>
          <FilesystemTask connected={ready}/><WindowsPanel connected={ready} draft={windowsDraft} policyRevision={permissionRevision} onPermissions={openPermissions} proposal={taskProposal} historyTarget="task-history-slot" onApprovalNavigate={()=>navigate('tasks')}/>
        </div>
        <div id="page-history" className="workspace-page" tabIndex={-1} hidden={page!=='history'}><div id="plan-history-slot"/><div id="task-history-slot"/></div>
        <div id="page-permissions" className="workspace-page" tabIndex={-1} hidden={page!=='permissions'}><ApplicationPermissionPanel connected={ready} onPolicyChanged={()=>setPermissionRevision(v=>v+1)}/><FilesystemPermissions connected={ready}/><SystemPermissionPanel connected={ready} onPolicyChanged={()=>setPermissionRevision(v=>v+1)}/></div>
        <div id="page-voice" className="workspace-page" tabIndex={-1} hidden={page!=='voice'}><div id="voice-settings-slot"/><WakePanel connected={ready} diagnosticsTarget="wake-diagnostics-slot" onStatusChange={updateWake}/><VoiceMemoryPanel connected={ready}/></div>
        <div id="page-settings" className="workspace-page" tabIndex={-1} hidden={page!=='settings'}><div id="cloud-settings-slot"/><div id="connections" tabIndex={-1}><McpPanel connected={ready}/><GithubPanel connected={ready}/></div></div>
        <div id="page-developer" className="workspace-page" tabIndex={-1} hidden={page!=='developer'}>
          <div className="notice">Bu alan ürün tanılaması içindir. Simülasyon sonuçları gerçek Windows işlemi değildir.</div>
          <section className="panel"><h2>Yerel metin yolu</h2><TextPanel connected={ready} onProposal={acceptProposal}/></section>
          <section className="panel"><h2>Ses ve Wake tanılamaları</h2><div id="voice-diagnostics-slot"/><div id="wake-diagnostics-slot"/></section>
          <section className="panel"><h2>Pencere kurtarma</h2><button onClick={()=>void invoke('launcher_recover').catch(()=>setLauncherError('Ses işlemi kapanırken kurtarma bekletildi. Kısa süre sonra yeniden deneyin.'))}>Launcher'ı kurtar</button></section>
          <details className="simulation-tools"><summary>Geliştirici araçları · yalnız simülasyon</summary><TaskPanel connected={ready}/></details>
        </div>
        <footer className="workspace-footer"><StatusBadge>Yerel öncelikli</StatusBadge><span>Görevler yalnız açık gönderimle; gereken işlemler ayrıca ekran onayıyla.</span></footer>
      </main>
    </div>
  </PlanPreviewContext.Provider>;
}
