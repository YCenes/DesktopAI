import type {RoutingDecision} from './routing';
import {createContext,useContext,useEffect,useRef,useState} from 'react';
import {preparePlan,planOperation,listPlans,planLabels,type PlanView,type PlanSummary} from './plans';
import {PlanStep} from './PlanStep';
import {PlannerPanel} from './PlannerPanel';
import {RecoveryPanel} from './RecoveryPanel';
import {SkillsPanel} from './SkillsPanel';
import {PortalSlot,StatusBadge} from './ui';
export const PlanPreviewContext=createContext<(goal:string,route?:RoutingDecision)=>void>(()=>{});
const scopeLabels:Record<string,string>={'windows.system.read':'Yerel sistem bilgileri','windows.desktop.read':'Görünen uygulama adları','windows.audio.read':'Sistem çıkış sesini okuma'};
export function PlanOffer({text,connected,route}:{text:string;connected:boolean;route?:RoutingDecision}){
  const preview=useContext(PlanPreviewContext);
  return <button disabled={!connected} onClick={()=>preview(text,route)}>Plan önizlemesine hazırla</button>;
}
export function PlanPanel({connected,offeredGoal,historyTarget,onHistorySelect}:{connected:boolean;offeredGoal:string;historyTarget?:string;onHistorySelect?:()=>void}){
  const [goal,setGoal]=useState(''),[drive,setDrive]=useState(''),[view,setView]=useState<PlanView|null>(null),[history,setHistory]=useState<PlanSummary[]>([]),[error,setError]=useState(''),[busy,setBusy]=useState(false),[stale,setStale]=useState(false);
  const epoch=useRef(0),alive=useRef(true),pending=useRef(false),historyFlight=useRef(false);
  const monitor=useRef<{pid:string;until:number}|null>(null);
  const [loading,setLoading]=useState(false);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;++epoch.current;}},[]);
  useEffect(()=>{if(offeredGoal){++epoch.current;setGoal(offeredGoal);setDrive('');setView(null);setError('');}},[offeredGoal]);
  useEffect(()=>{++epoch.current;if(!connected)setStale(true);},[connected]);
  async function refresh(){if(historyFlight.current)return;historyFlight.current=true;setLoading(true);const e=epoch.current;try{const rows=await listPlans();if(alive.current&&e===epoch.current){setHistory(rows);setStale(false);setError('');}}catch{if(alive.current&&e===epoch.current){setStale(true);setError('Plan geçmişi yenilenemedi. Gösterilen veri eski olabilir.');}}finally{historyFlight.current=false;if(alive.current)setLoading(false);}}
  useEffect(()=>{if(connected)void refresh();},[connected]);
  async function act(operation:'prepare'|'get'|'submit'|'cancel',id?:string){
    if(!connected||pending.current)return;
    pending.current=true;setBusy(true);const e=++epoch.current;setError('');
    try{
      const next=operation==='prepare'?await preparePlan(goal,drive||null):await planOperation(operation,id??view!.spec.plan_id,operation==='get'?undefined:view!.revision);
      if(alive.current&&e===epoch.current){
        setView(next);setStale(false);
        if(operation==='get'){setGoal(next.spec.goal);setDrive(next.spec.drive??'');}
        void refresh();
      }
    }catch(err){if(alive.current&&e===epoch.current){if(operation!=='prepare')setStale(true);setError(err instanceof Error?err.message:'Plan isteği tamamlanamadı. Otomatik tekrar yapılmadı.');}}
    finally{pending.current=false;if(alive.current)setBusy(false);}
  }
  useEffect(()=>{
    if(view?.status!=='running')monitor.current=null;
    if(!connected||view?.status!=='running'||stale)return;
    const pid=view.spec.plan_id;
    if(monitor.current?.pid!==pid)monitor.current={pid,until:Date.now()+25000};
    let stopped=false;let timer:ReturnType<typeof setTimeout>;const e=epoch.current;const until=monitor.current.until;
    async function poll(){if(stopped||Date.now()>until){if(!stopped)setStale(true);return;}try{const next=await planOperation('get',pid);if(!stopped&&e===epoch.current){setView(next);if(next.status==='running')timer=setTimeout(poll,500);else void refresh();}}catch{if(!stopped&&e===epoch.current){setStale(true);setError('Plan durumu yenilenemedi; otomatik gönderim yok.');}}}
    timer=setTimeout(poll,500);return()=>{stopped=true;clearTimeout(timer);};
  },[connected,view?.spec.plan_id,view?.status,view?.revision,stale]);
  const overview=/bilgisayarımın (?:genel )?durumunu kontrol/.test(goal.toLocaleLowerCase('tr-TR'));
  const dynamicPreview=!!view&&view.spec.schema_version>=2&&view.spec.goal===goal;
  function preview(){
    // A validated v2 draft already exists. Read that exact backend-owned plan;
    // never reinterpret its goal with the deterministic A/B/C prepare endpoint.
    if(dynamicPreview)void act('get',view.spec.plan_id);
    else void act('prepare');
  }
  return <section id="plan-panel" aria-label="Planlar">
    <SkillsPanel connected={connected} disabled={busy||view?.status==='running'} onPrepare={()=>{const e=++epoch.current;pending.current=true;setBusy(true);return {accept:next=>{if(!alive.current||e!==epoch.current)return;setGoal(next.spec.goal);setDrive('');setView(next);setStale(false);setError('');void refresh();},finish:()=>{pending.current=false;if(alive.current)setBusy(false);}};}}/>
    <h2>Plan oluştur</h2><p>Sistem durumunu inceleyin veya koşullu bilgi isteyin. En fazla 4 adım · 20 saniye. Önizleme işlem başlatmaz.</p>
    <form aria-label="Plan önizlemesi" onSubmit={e=>{e.preventDefault();preview();}}>
      <label>Plan hedefi<input aria-label="Plan hedefi" value={goal} maxLength={500} disabled={!connected||busy||view?.status==='running'} onChange={e=>{++epoch.current;setGoal(e.target.value);setDrive('');setView(null);}}/></label>
      <label>Disk harfi (yalnız sistem durumu)<select aria-label="Plan disk harfi" value={drive} disabled={!connected||busy||dynamicPreview||view?.status==='running'} onChange={e=>{++epoch.current;setDrive(e.target.value);setView(null);setError('');}}><option value="">Açıkça seçin</option>{'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('').map(d=><option key={d}>{d}</option>)}</select></label>
      {!dynamicPreview&&overview&&!drive&&<p>Eksik argüman: disk harfini seçin. C otomatik seçilmez.</p>}
      <button disabled={!connected||busy||!goal.trim()||!dynamicPreview&&overview&&!drive||view?.status==='running'}>{dynamicPreview?(view?.spec.schema_version===3?'Devam plan önizlemesini aç':view?.spec.schema_version===5?'İçe aktarılan planı önizle':view?.spec.schema_version===4?'Beceri plan önizlemesini aç':'LLM plan önizlemesini aç'):'Yerel planı önizle'}</button>
      <p>{dynamicPreview?'Doğrulanmış mevcut plan açılır; yeni model çağrısı veya araç yürütmesi yapılmaz.':'Yerel önizleme desteklenen yerleşik hedefleri oluşturur. Bulut önerisi aşağıda ayrı hazırlanır.'}</p>
    </form>
    <PlannerPanel connected={connected} goal={goal} onPlan={next=>{if(next.spec.goal!==goal)return;++epoch.current;setView(next);setDrive('');setStale(false);setError('');void refresh();}}/>
    {!connected&&<p>Backend bağlantısı yok.</p>}{stale&&<p role="status">Plan verisi güncel olmayabilir; yenileyin.</p>}{error&&<p role="alert">{error}</p>}
    <PortalSlot target={historyTarget}><section className="plan-history panel" aria-label="Plan geçmişi"><header className="panel-header"><div><p className="eyebrow">Son 20 plan</p><h2>Plan geçmişi</h2></div><button disabled={!connected||busy} onClick={()=>void refresh()}>Plan geçmişini yenile</button></header>
    {loading&&<p role="status">Plan geçmişi yükleniyor...</p>}{!loading&&!history.length&&<p>Henüz plan yok.</p>}
    <ul className="plan-history-list" aria-label="Son planlar">{history.map(p=><li key={p.plan_id}><article className="plan-summary"><div><p>{p.goal}</p><StatusBadge tone={p.status}>{planLabels[p.status]}</StatusBadge></div><button disabled={!connected||busy} onClick={()=>{onHistorySelect?.();void act('get',p.plan_id);}} aria-label={`${p.goal} · ${planLabels[p.status]}`}>Planı incele</button></article></li>)}</ul>
    </section></PortalSlot>
    {view&&<article aria-label="Seçili plan"><h3>{view.spec.goal}</h3><p role="status">{planLabels[view.status]} · {view.steps.filter(s=>['completed','skipped','failed','cancelled','unknown'].includes(s.status)).length}/{view.steps.length} adım sonuçlandı</p>
      <p>Plan kaynağı: {view.spec.schema_version===6?'Talimat becerisi · LLM doğrulandı':view.spec.schema_version===5?'İçe aktarılan bildirimsel beceri':view.spec.schema_version===4?'Yerleşik beceri':view.spec.schema_version===3?'Yerel deterministik devam':view.spec.schema_version===2?'LLM önerisi · backend doğrulandı':'Yerel deterministik plan'}. Kaynak, yürütme izni veya doğruluk garantisi değildir.</p>
      {view.spec.skill&&<details className="technical-details"><summary>Beceri kaynağı ve girdiler</summary><p>{view.spec.skill.skill_id} · {view.spec.skill.version} · {view.spec.skill.origin==='builtin'?'Yerleşik':'İçe aktarılan dış veri'}</p><code>{view.spec.skill.manifest_sha256}</code><pre>{JSON.stringify(view.spec.skill.inputs,null,2)}</pre>{view.spec.skill.origin!=='builtin'&&<p>Kabul kimliği: {view.spec.skill.admission_id} · Revision: {view.spec.skill.revision}</p>}</details>}
      {view.spec.provenance&&<details className="technical-details"><summary>Plan kaynağının teknik ayrıntıları</summary><p>{view.spec.provenance.model_id} · {view.spec.provenance.price_version} · {view.spec.provenance.policy_version}</p></details>}
      {view.events[0]&&<p className="note">İlk kayıt: {new Date(view.events[0].created_at*1000).toLocaleString('tr-TR')}</p>}
      <p>Gerekli izinler: {view.required_scopes.map(s=>scopeLabels[s]).join(', ')}. Koşullu izinler: {view.conditional_scopes.map(s=>scopeLabels[s]).join(', ')||'Yok'}. İzinler her yürütmede yeniden denetlenir.</p>
      <details className="technical-details"><summary>Teknik izin kapsamları</summary><p>{[...view.required_scopes,...view.conditional_scopes].join(', ')}</p></details>
      <ol className="plan-steps">{view.spec.steps.map((spec,i)=><PlanStep key={spec.step_id} spec={spec} step={view.steps[i]} index={i}/>)}</ol>
      {view.status==='draft'&&<button className="button-primary" disabled={!connected||busy||stale} onClick={()=>void act('submit')}>Planı başlat</button>}
      {['draft','running'].includes(view.status)&&<button disabled={!connected||busy} onClick={()=>void act('cancel')}>Planı iptal et</button>}
      <button disabled={!connected||busy} onClick={()=>void act('get')}>Plan durumunu yenile</button>
      {view.cancel_requested&&<p>İptal istendi; başlamış native işlemin kesildiği garanti edilmez.</p>}{view.error_code&&<p role="alert">{view.error_code}</p>}
      <div aria-label="Yerel plan sonucu">{view.summary.map((s,i)=><p key={i}>{s}</p>)}</div>
      <details><summary>Plan olayları</summary><ol>{view.events.map(e=><li key={e.sequence}>{e.sequence}. {e.kind}</li>)}</ol></details>
      {(view.spec.schema_version===3||['failed','partially_completed','cancelled','unknown'].includes(view.status))&&<RecoveryPanel connected={connected} plan={view} onPlan={next=>{++epoch.current;setGoal(next.spec.goal);setDrive(next.spec.drive??'');setView(next);setStale(false);setError('');void refresh();}}/>}
    </article>}
  </section>;
}
