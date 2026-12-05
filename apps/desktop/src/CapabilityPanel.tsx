import {useEffect,useRef,useState} from 'react';
import {capabilityRequest,capabilityLabels,type CapabilityView} from './capability';
export function CapabilityPanel({connected,configurationKey}:{connected:boolean;configurationKey:string}){
 const [profile,setProfile]=useState<'ordinary'|'instruction'>('ordinary');
 const [view,setView]=useState<CapabilityView|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[consent,setConsent]=useState(false);
 const epoch=useRef(0),alive=useRef(true),flight=useRef(false);
 useEffect(()=>{alive.current=true;return()=>{alive.current=false;++epoch.current;}},[]);
 useEffect(()=>{const e=++epoch.current;setView(null);setConsent(false);setError('');if(connected)void capabilityRequest('state',{profile}).then(v=>{if(alive.current&&e===epoch.current)setView(v);}).catch(()=>{if(alive.current&&e===epoch.current)setError('Uyumluluk durumu okunamadı.');});},[connected,configurationKey,profile]);
 async function act(op:'state'|'prepare'|'start'|'accept'){
  if(!connected||flight.current)return;flight.current=true;setBusy(true);setError('');const e=++epoch.current;
  try{
   const args:Record<string,string>=op==='start'?{operation_id:view!.operation_id!,authorization_id:view!.authorization_id!}:op==='accept'?{operation_id:view!.operation_id!}:{};
   let next=await capabilityRequest(op,{...args,profile});if(alive.current&&e===epoch.current){setView(next);setConsent(false);}
   const until=Date.now()+15000,oid=next.operation_id;
   while(next.phase==='running'&&alive.current&&e===epoch.current&&Date.now()<until){
    await new Promise(r=>setTimeout(r,500));if(!alive.current||e!==epoch.current)return;
    next=await capabilityRequest('state',{profile});if(next.operation_id!==oid)throw Error('Doğrulama kaydı değişti; durumu yeniden inceleyin.');
    if(alive.current&&e===epoch.current)setView(next);
   }
  }catch(err){if(alive.current&&e===epoch.current)setError(err instanceof Error?err.message:'Doğrulama tamamlanamadı. Otomatik tekrar yok.');}
  finally{flight.current=false;if(alive.current)setBusy(false);}
 }
 const branch=(v:boolean|null)=>v===null?'Henüz değerlendirilmedi':v?'PASS':'FAIL';
 return <section className="panel" aria-label="Model uyumluluğu"><h2>Model uyumluluğu</h2>
 <label>Planlama profili<select value={profile} disabled={busy} onChange={e=>setProfile(e.target.value as typeof profile)}><option value="ordinary">Normal planlama (beceri gerektirmez)</option><option value="instruction">Seçilmiş talimat becerisi</option></select></label>
 <p>Uyumluluk kontrolü tek ücretli bulut isteği gönderebilir. Yerel sistem ölçümleri gönderilmez; araç veya plan çalıştırılmaz. Sonucun kabulü ayrı bir işlemdir ve oturum planlamasını açmaz.</p>
 {!connected&&<p>Backend bağlantısı yok.</p>}
 {connected&&!view&&!error&&<p role="status">Uyumluluk durumu yükleniyor…</p>}
 <button disabled={!connected||busy} onClick={()=>void act('state')}>Model uyumluluğunu incele</button>
 {view&&<><p role="status">{capabilityLabels[view.status]} · Model: {view.model_id||'Seçilmedi'} · İstenen sağlayıcı: {view.requested_provider}</p>
 <p>Yanıtta sağlayıcı kimliği: {view.actual_provider??'Bildirilmedi; bağımsız upstream kimliği doğrulanmış sayılmaz.'}</p>
 {view.probe_instructions&&<div><p>Sabit uyumluluk talimat? (buluta g?nderilir)</p><pre className="instruction-preview">{view.probe_instructions}</pre></div>}
 {view.verified_at&&<p>Doğrulama: {new Date(view.verified_at).toLocaleString('tr-TR')} · Bitiş: {new Date(view.expires_at!).toLocaleString('tr-TR')}</p>}
 {view.failure_code&&<p role="alert">{view.failure_code} · Yapılandırma, fiyat ve bütçe koşullarını kontrol edip durumu yeniden inceleyin. Otomatik tekrar yok.</p>}
 <button disabled={!connected||busy||view.phase==='running'||view.cooldown_seconds>0||['provider_disabled','credential_unavailable','pricing_unavailable','budget_unavailable'].includes(view.status)} onClick={()=>void act('prepare')}>Doğrulama isteğini hazırla</button>
 {view.cooldown_seconds>0&&<p>Yeni istek için en az {view.cooldown_seconds} saniye bekleyin; sonra durumu inceleyin.</p>}
 {view.phase==='prepared'&&view.authorization_id&&<div aria-label="Ücretli doğrulama önizlemesi"><p>Buluta gönderilecek sabit hedef:</p><blockquote>{view.probe_goal}</blockquote><p>En yüksek tahmini maliyet: {view.estimated_usd} USD · En fazla bir istek, retry/fallback yok.</p>
 <label><input type="checkbox" checked={consent} disabled={busy} onChange={e=>setConsent(e.target.checked)}/> Bu tek ücretli doğrulama isteğini onaylıyorum</label>
 <button disabled={!connected||busy||!consent||!view.estimated_usd} onClick={()=>void act('start')}>Modeli doğrula</button></div>}
 {view.phase==='running'&&<p role="status">Doğrulama sürüyor; araç çalışmıyor. Yerel bekleme bitmesi, sağlayıcı işleminin bittiğini garanti etmez.</p>}
 {view.inference_count===1&&<><p>Accounting: {branch(view.accounting_valid)} · Şema: {branch(view.schema_valid)} · Grounding: {branch(view.grounding_valid)}</p><p>Rezervasyon: {view.reservation_state} · Kaydedilen maliyet: {view.recorded_usd??'belirsiz; rezervasyon korunur'} USD.</p><p>Bu tek kontrol modelin genel plan doğruluğu veya release kabulü değildir.</p></>}
 {view.phase==='passed'&&view.binding_sha256===view.evidence_binding_sha256&&<button disabled={!connected||busy} onClick={()=>void act('accept')}>Doğrulama sonucunu kabul et</button>}
 {view.phase==='accepted'&&view.status==='valid'&&<p>Kanıt kabul edildi. LLM planlama varsayılan kapalı kalır; Planlar alanında ayrı oturum seçimi, bulut gönderimi ve plan başlatma gerekir.</p>}
 <details className="technical-details"><summary>Doğrulama bağı</summary><p>Güncel binding</p><code>{view.binding_sha256??'Yok'}</code><p>Kanıt binding</p><code>{view.evidence_binding_sha256??'Yok'}</code></details></>}
 {busy&&<p role="status">Uyumluluk işlemi bekleniyor…</p>}{error&&<p role="alert">{error}</p>}
 </section>;
}
