import {useEffect,useRef,useState} from 'react';
import {plannerRequest,type PlannerView} from './planner';
import type {PlanView} from './plans';
import type {Skill} from './skills';
export function PlannerPanel({connected,goal,onPlan,instructionSkill}:{connected:boolean;goal:string;onPlan:(plan:PlanView)=>void;instructionSkill?:Skill}){
  const [view,setView]=useState<PlannerView|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const epoch=useRef(0),alive=useRef(true),flight=useRef(false);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;++epoch.current;};},[]);
  useEffect(()=>{++epoch.current;flight.current=false;setBusy(false);setView(v=>v?{...v,status:'idle',goal:null,ticket:null,request_id:null,plan:null,reply:null}:null);setError('');},[goal,connected]);
  useEffect(()=>{if(!connected)return;const e=epoch.current;void plannerRequest('state').then(v=>{if(alive.current&&e===epoch.current)setView(v);}).catch(()=>{if(alive.current&&e===epoch.current)setError('Planlama ayarları okunamadı.');});},[connected]);
  async function act(op:'configure'|'inspect'|'start'|'cancel',enabled?:boolean){
    if(!connected||flight.current&&op!=='cancel')return;
    flight.current=true;setBusy(true);setError('');const e=++epoch.current;
    try{
      const args=op==='configure'?{enabled}:op==='inspect'?{goal,...(instructionSkill?{skill_id:instructionSkill.skill_id,revision:instructionSkill.revision}:{})}:op==='start'?{goal,ticket:view!.ticket,request_id:crypto.randomUUID()}:{request_id:view!.request_id};
      let next=await plannerRequest(op==='inspect'&&instructionSkill?'instruction_inspect':op,args);
      if(alive.current&&e===epoch.current)setView(next);
      const until=Date.now()+15000;
      while(next.status==='running'&&alive.current&&e===epoch.current&&Date.now()<until){
        await new Promise(resolve=>setTimeout(resolve,500));
        if(e!==epoch.current||!alive.current)return;
        next=await plannerRequest('get',{request_id:next.request_id});
        if(alive.current&&e===epoch.current)setView(next);
      }
      if(alive.current&&e===epoch.current&&next.status==='ready'&&next.plan)onPlan(next.plan);
    }catch(err){if(alive.current&&e===epoch.current)setError(err instanceof Error?err.message:'Planlama başarısız. Otomatik tekrar yok.');}
    finally{if(e===epoch.current){flight.current=false;if(alive.current)setBusy(false);}}
  }
  return <section className="panel" aria-label="LLM planlama">
    <h3>Bulut ile plan önerisi</h3>
    <p>Oturumluk ve başlangıçta kapalıdır. En fazla bir ücretli model çağrısı; sistem ölçümleri veya geçmiş sonuçları gönderilmez. Hedefin kendisi özel bilgi içerebilir; göndermeden kontrol edin.</p>
    <label><input type="checkbox" aria-label="LLM planlamayı bu oturumda etkinleştir" checked={view?.enabled??false} disabled={!connected||busy} onChange={e=>void act('configure',e.target.checked)}/> LLM planlamayı bu oturumda etkinleştir</label>
    <button disabled={!connected||busy||!goal.trim()} onClick={()=>void act('inspect')}>Bulut hedefini yerel olarak incele</button>
    {view?.goal&&<div aria-label="Buluta gönderilecek kesin hedef"><strong>Buluta gönderilecek kesin hedef</strong><p>{view.goal}</p></div>}
    {view?.instruction&&<div aria-label="Buluta gönderilecek kesin beceri talimatı"><p>{view.instruction.skill_id} · {view.instruction.version} · {view.instruction.model_id} · İstenen sağlayıcı: {view.instruction.requested_provider}</p><code>{view.instruction.manifest_sha256}</code><pre className="instruction-preview">{view.instruction.instructions}</pre><p>Instruction capability: {view.block_code??'Geçerli'}. Uyumluluk için Ayarlar’daki talimat planlayıcısı profilini kullanın.</p></div>}
    {view?.status==='eligible'&&<button disabled={!connected||busy||!view.enabled||!!view.block_code||view.goal!==goal} onClick={()=>void act('start')}>Bulutta plan öner</button>}
    {view?.status==='running'&&<><p role="status">Plan önerisi bekleniyor; araç çalışmıyor.</p><button disabled={!connected} onClick={()=>void act('cancel')}>Planlama beklemesini iptal et</button></>}
    {view?.reply&&<p role="status">{view.reply}</p>}
    {view?.block_code&&<p role="status">Planlama bloklu: {view.block_code}. Geçerli fiyat, sağlayıcı ve bütçe kurulumu ile doğrulanmış endpoint gerekir. Çağrı yapılmaz.</p>}
    {view?.estimated_usd&&<p>Üst maliyet: {view.estimated_usd} USD · {view.usage_known?`Kaydedilen: ${view.actual_usd??'—'} USD`:'Maliyet kesinleşmedi; rezervasyon korunur.'}</p>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
