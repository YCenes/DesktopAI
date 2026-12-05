import {useEffect,useRef,useState} from 'react';
import {recoveryRequest,type RecoveryView} from './recovery';
import {planOperation,planLabels,type PlanView} from './plans';
import {systemLabels,type SystemTool} from './systemTools';
const reasons:Record<string,string>={permission_required:'Gerekli oturum izni kapalı. İzinleri ayrıca verip yeniden kontrol edin.',available:'Aynı hedef için sınırlı yerel devam hazırlanabilir.',unknown:'Native sonuç belirsiz; tekrar yapılmaz.',terminal:'Bu sonuç güvenli kurtarma kapsamında değil.',session_expired:'Önceki oturum yeniden çalıştırılmaz.',cancelled:'İptal edilen işlem devam ettirilmez.',budget_exhausted:'Paylaşılan süre veya adım bütçesi bitti.',unsupported:'Koşullu planlar ve recursive kurtarma C1 kapsamında değil.',unclassified:'Hata güvenli geçici read hatası olarak sınıflandırılmadı.',not_failed:'Bu plan için kurtarma gerekmiyor.',busy:'Aktif işlem tamamlanmadan devam hazırlanamaz.'};
const outcomes:Record<string,string>={completed:'Tamamlandı',missing:'Çalışmadı',permission_denied:'İzin gerekli',transient_read:'Tamamlanmış geçici okuma hatası',terminal_failure:'Terminal hata',unavailable:'Ölçüm kullanılamıyor',cancelled:'İptal',session_expired:'Oturum sona erdi',timeout:'Süre aşıldı',unknown:'Sonuç belirsiz'};
const assessments:Record<string,string>={satisfied:'Hedef karşılandı',partial:'Hedef kısmen karşılandı',blocked:'Hedef tamamlanamadı',indeterminate:'Hedefin sonucu belirsiz'};
const statuses:Record<string,string>={available:'Devam hazırlanabilir',unavailable:'Devam uygun değil',offered:'Önizleme',submitted:'Devam gönderildi',completed:'Tamamlandı',partially_completed:'Kısmen tamamlandı',failed:'Başarısız',cancelled:'İptal edildi',unknown:'Sonuç belirsiz',expired:'Süre doldu',invalidated:'Öneri geçersiz'};
export function RecoveryPanel({connected,plan,onPlan}:{connected:boolean;plan:PlanView;onPlan:(v:PlanView)=>void}){
 const [view,setView]=useState<RecoveryView|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const epoch=useRef(0),flight=useRef(false);
 async function act(op:'get'|'prepare'|'submit'){
  if(!connected||flight.current)return;flight.current=true;setBusy(true);setError('');const e=++epoch.current;
  try{
   const next=await recoveryRequest(op,view?.root_plan_id??plan.spec.plan_id,op==='get'?undefined:view?.root_revision??plan.revision);
   if(e!==epoch.current)return;setView(next);
   if(op==='submit'&&next.continuation)onPlan(next.continuation);
  }catch{if(e===epoch.current)setError('Devam bilgisi güncel değil veya doğrulanamadı. Yeniden kontrol edin; otomatik tekrar yapılmaz.');}
  finally{if(e===epoch.current){flight.current=false;setBusy(false);}}
 }
 useEffect(()=>{
  ++epoch.current;flight.current=false;setBusy(false);setView(null);setError('');
  if(connected)void act('get');
  return()=>{++epoch.current;};
 },[connected,plan.spec.plan_id,plan.revision,plan.status]);
 return <section className="panel" aria-label="Yerel görev kurtarma">
  <h3>Yerel görev kurtarma</h3><p>Özgün başarısızlık korunur. Devam buluta gönderilmez; izin vermek veya öneriyi açmak yürütme başlatmaz.</p>
  {view&&<>
   <p role="status">{assessments[view.assessment]} · {statuses[view.status]}</p><p>{view.proposal?'Bu kaynak plan için tek devam önerisi kaydedildi; özgün başarısızlık korunur.':reasons[view.reason]}</p>
   <p>Kaynak plan: {view.root_plan_id} · Paylaşılan kalan aktif süre: {(view.remaining_active_ms/1000).toFixed(2)} sn · {view.dispatches}/8 dispatch</p>
   {view.reason==='permission_required'&&<a href="#system-permissions">Sistem izinlerine git</a>}
   <ul>{view.observations.map((o,i)=><li key={o.step_id}>{o.step_id}: {outcomes[o.outcome]} · {view.freshness[i].fresh?'Ölçüm 15 saniyelik freshness sınırında':view.freshness[i].age_ms===null?'Freshness doğrulanamıyor':'Ölçüm güncel sayılmıyor'}</li>)}</ul>
   {view.eligible&&<button disabled={busy||!connected} onClick={()=>void act('prepare')}>Devam planını hazırla</button>}
   {view.proposal&&<div aria-label="Devam önizlemesi"><h4>Devam önizlemesi</h4><p>{view.proposal.goal}</p>
    <p>{view.proposal.recovery!.retained.length} tamamlanmış ölçüm referansı korunuyor. Güncellik başlatırken yeniden doğrulanır; eski ölçümler yeni alınmış sayılmaz.</p>
    <ol>{view.proposal.steps.map(s=><li key={s.step_id}>{systemLabels[s.tool_id as SystemTool]}<details><summary>Teknik ayrıntılar</summary><pre>{JSON.stringify(s.arguments,null,2)}</pre></details></li>)}</ol>
    {view.status==='offered'&&<button disabled={busy||!connected} onClick={()=>void act('submit')}>Devam planını başlat</button>}
    {['expired','invalidated'].includes(view.status)&&<p>Öneri eski veya geçersiz. Sessiz yenileme yapılmaz.</p>}
   </div>}
   {view.continuation&&<><p>Bağlı devam planı: {view.continuation.spec.plan_id} · {planLabels[view.continuation.status]}</p><button disabled={busy||!connected} onClick={()=>onPlan(view.continuation!)}>Bağlı devamı incele</button></>}
   {plan.spec.schema_version===3&&<button disabled={busy||!connected} onClick={()=>void planOperation('get',view.root_plan_id).then(onPlan).catch(()=>setError('Kaynak plan okunamadı.'))}>Özgün planı incele</button>}
  </>}
  <button disabled={busy||!connected} onClick={()=>void act('get')}>Gerekli izni ve devam durumunu kontrol et</button>
  {busy&&<p role="status">Devam durumu okunuyor…</p>}{error&&<p role="alert">{error}</p>}
 </section>;
}
