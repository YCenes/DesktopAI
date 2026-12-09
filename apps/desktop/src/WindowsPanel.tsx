import { useEffect,useRef,useState,type FormEvent } from "react";
import { taskLabels,type TaskView,type ActionRequest,type FileMatch } from "./tasks";
import { submitWindowsCommand,createWindowsTask,decideWindowsApproval,cancelWindowsTask,type WindowsCommand } from "./windows";
import { TextProcessingError } from "./text";
import { useWindowsTaskHistory } from './useWindowsTaskHistory';
import { WindowsTaskHistory } from './WindowsTaskHistory';
import {proposalAction,type TaskProposal} from './routing';
import {isSystemRead} from './systemTools';
import {PortalSlot} from './ui';
import {ProposalSummary} from './ProposalSummary';

export function WindowsPanel({connected,draft="",policyRevision=0,onPermissions,proposal,historyTarget,onApprovalNavigate}:{connected:boolean;draft?:string;policyRevision?:number;onPermissions?:()=>void;proposal?:TaskProposal;historyTarget?:string;onApprovalNavigate?:()=>void}) {
  const [text,setText]=useState(draft);
  const history=useWindowsTaskHistory(connected);
  const {tasks}=history;
  const seenPolicy=useRef(policyRevision);
  useEffect(()=>{if(seenPolicy.current!==policyRevision){seenPolicy.current=policyRevision;history.invalidate();if(connected)void history.refresh();}},[policyRevision,connected,history.refresh,history.invalidate]);
  const [busy,setBusy]=useState(false);const [error,setError]=useState("");
  const active=useRef(false);const mounted=useRef(true);
  const pending=useRef<WindowsCommand|ActionRequest|null>(null);
  const [selected,setSelected]=useState<TaskProposal|null>(null);
  useEffect(()=>{
    if(!proposal){setSelected(null);return;}
    if(pending.current){setError('Önce belirsiz görev isteğinin geçmişini yenileyin; yeni öneri gönderilmedi.');return;}
    setSelected(proposal);setText(proposal.text);
  },[proposal]);
  const publish=useRef<(task:TaskView)=>void>(()=>{});
  const approvalAreas=useRef(new Map<string,HTMLDivElement>());
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  useEffect(()=>{if(!pending.current)setText(draft);},[draft]);
  function update(t:TaskView){publish.current(t);}
  async function run(work:()=>Promise<void>){
    if(!connected || active.current)return;active.current=true;setBusy(true);setError("");
    publish.current=history.beginUpdate();
    try{await work();}catch(e){
      if(e instanceof TextProcessingError && ['APP_NOT_ALLOWED','COMMAND_UNSUPPORTED','ROOT_SELECTION_REQUIRED','WEB_QUERY_INVALID','INVALID_ACTION','INVALID_REQUEST','TEXT_EMPTY','TEXT_TOO_LONG','TEXT_INVALID'].includes(e.error_code))pending.current=null;
      else if(mounted.current)history.markStale();
      if(mounted.current)setError(e instanceof TextProcessingError?e.message:"Windows görev isteği tamamlanamadı. Geçmişi yenileyin.");
    }
    finally{active.current=false;if(mounted.current)setBusy(false);}
  }
  useEffect(()=>{if(tasks.some(t=>t.action.task_id===pending.current?.task_id))pending.current=null;},[tasks]);
  function navigateApproval(id:string){
    if(!connected||busy||history.stale||history.loading)return;
    const area=approvalAreas.current.get(id);
    if(!area){setError('Onay alanı bulunamadı. Görev geçmişini yenileyin.');return;}
    const disclosure=area.closest('details');
    if(disclosure)disclosure.open=true;
    const focus=()=>{area.focus();area.scrollIntoView?.({block:'nearest',behavior:'auto'});};
    if(onApprovalNavigate){onApprovalNavigate();requestAnimationFrame(focus);}else focus();
  }
  async function submit(e:FormEvent){e.preventDefault();await run(async()=>{
    pending.current??=selected?proposalAction(selected.route,crypto.randomUUID(),crypto.randomUUID()):{task_id:crypto.randomUUID(),action_id:crypto.randomUUID(),text};
    const task='text' in pending.current?await submitWindowsCommand(pending.current):await createWindowsTask(pending.current);
    pending.current=null;update(task);
  });}
  async function open(file:FileMatch){await run(async()=>{
    if(pending.current!==null)throw new TextProcessingError('PENDING_REQUEST','Önce belirsiz isteğin geçmişini yenileyin.');
    pending.current={task_id:crypto.randomUUID(),action_id:crypto.randomUUID(),tool_id:'windows.open_file',arguments:{root_id:file.root_id,relative_path:file.relative_path,identity:file.identity},scope:'windows.files'};
    const task=await createWindowsTask(pending.current);pending.current=null;update(task);
  });}
  return <div className="task-panel" aria-label="İzinli Windows araçları">
    <h2>İzinli Windows araçları</h2>
    <p className="note">Bu bölüm gerçek Windows işlemleri içindir. Açma ve web araması ekran onayı ister. Web aramasında sorgu Google hizmetine gönderilir.</p>
    <form aria-label="Windows komutu" onSubmit={e=>void submit(e)} autoComplete="off">
      <label htmlFor="windows-command">Windows komutunuz</label>
      <p className="note">Örnekler: Not Defteri'ni aç · Dosya Gezgini'ni aç · dosya ara rapor · web'de ara Türkçe hava durumu</p>
      {selected&&<div role="status" className="routing-proposal"><ProposalSummary route={selected.route} prepared/><p>Metni düzenlerseniz öneri kaldırılır.</p></div>}
      <div className="text-controls"><input id="windows-command" autoComplete="off" value={text} maxLength={4096} disabled={!connected||busy} onChange={e=>{setText(e.target.value);setSelected(null);}}/>
      <button disabled={!connected||busy} type="submit">{selected&&isSystemRead(selected.route.tool_id)?'Bilgiyi getir':'Görev oluştur'}</button></div>
    </form>
    <PortalSlot target={historyTarget}><WindowsTaskHistory {...history} connected={connected} busy={busy} onRefresh={()=>void history.refresh()} onApproval={navigateApproval} onPermissions={onPermissions}/></PortalSlot>
    {busy&&<p aria-live="polite">Windows görev isteği işleniyor...</p>}
    {error&&<p role="alert">{error}</p>}
    <details className="windows-task-actions" open={tasks.some(t=>t.approval!==null||!!(t.result?.details&&t.result.details.completion!=='system_snapshot'&&t.result.details.completion!=='mcp_result'&&t.result.details.completion!=='mcp_remote_result'&&'files' in t.result.details&&t.result.details.files.length))}><summary>Windows işlem kontrolleri ve onaylar</summary>
    <ol className="task-list">{tasks.map(t=><li key={t.action.task_id}>
      <p><strong>{t.action.tool_id}</strong> — {taskLabels[t.status]}</p>
      <p>Hedef ve argümanlar: {t.action.tool_id==='windows.open_file'?`${t.action.arguments.relative_path} (kök: ${t.action.arguments.root_id})`:JSON.stringify(t.action.arguments)} · Kapsam: {t.action.scope}</p>
      {t.error_code&&<p>Durum kodu: {t.error_code}</p>}
      {t.error_code==='PERMISSION_DENIED'&&<p>İzin reddedildi; hedefin kimliği veya izinli kapsam doğrulanamadı.</p>}
      {t.result&&<p>{t.result.message}</p>}
      {t.result?.details&&t.result.details.completion!=='system_snapshot'&&t.result.details.completion!=='mcp_result'&&t.result.details.completion!=='mcp_remote_result'&&'files' in t.result.details&&t.result.details.files.map(f=><div key={f.relative_path}><p>{f.relative_path} ({f.size} byte)</p><button disabled={!connected||busy} onClick={()=>void open(f)}>Dosya açma onayı iste: {f.relative_path}</button></div>)}
      {t.approval&&<div className="approval" aria-label="Windows işlemi onayı" tabIndex={-1} ref={node=>{if(node)approvalAreas.current.set(t.action.task_id,node);else approvalAreas.current.delete(t.action.task_id);}}>
        <p>Risk: Yüksek</p><p>Beklenen etki: {t.approval.expected_effect}</p>
        <p>Onay sonu: {new Date(t.approval.expires_at*1000).toLocaleString('tr-TR')}</p>
        <button disabled={!connected||busy||history.stale||history.loading||Date.now()>=t.approval.expires_at*1000} onClick={()=>void run(async()=>update(await decideWindowsApproval(t.action.task_id,t.approval!.approval_id,true)))}>Windows işlemini onayla</button>{' '}
        <button disabled={!connected||busy||history.stale||history.loading} onClick={()=>void run(async()=>update(await decideWindowsApproval(t.action.task_id,t.approval!.approval_id,false)))}>Windows işlemini reddet</button>
      </div>}
      {['queued','running','awaiting_approval'].includes(t.status)&&<button disabled={!connected||busy} onClick={()=>void run(async()=>update(await cancelWindowsTask(t.action.task_id)))}>Windows görevini iptal et</button>}
      {t.status==='unknown'&&<p>Sonuç belirsiz. Otomatik tekrar veya fake uzlaştırma yapılmaz.</p>}
      <details><summary>Windows görev olayları ({t.events.length})</summary><ol>{t.events.map(e=><li key={e.sequence}>{e.sequence}. {e.kind} — {taskLabels[e.status]}</li>)}</ol></details>
    </li>)}</ol></details>
  </div>;
}
