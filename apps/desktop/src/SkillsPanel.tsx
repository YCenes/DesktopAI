import {InstructionSkillPanel} from './InstructionSkillPanel';
import {useEffect,useRef,useState} from 'react';
import {listSkills,prepareSkill,type Skill} from './skills';
import type {PlanView} from './plans';
import {SkillImportPanel,ImportedSkillControls} from './SkillImportPanel';
const labels:Record<string,string>={'windows.system.read':'Sistem bilgileri','windows.audio.read':'Çıkış sesi bilgisi','windows.desktop.read':'Görünen uygulama adları'};
export function SkillsPanel({connected,disabled,onPrepare}:{connected:boolean;disabled:boolean;onPrepare:()=>{accept:(plan:PlanView)=>void;finish:()=>void}}){
 const [skills,setSkills]=useState<Skill[]>([]),[error,setError]=useState(''),[loading,setLoading]=useState(false),[preparing,setPreparing]=useState(false),[values,setValues]=useState<Record<string,Record<string,string>>>({});
 const inputKey=(s:Skill)=>`${s.skill_id}:${s.version}:${s.manifest_sha256}`;
 function input(s:Skill,name:string){return values[inputKey(s)]?.[name]??'';}
 function setInput(s:Skill,name:string,value:string){const key=inputKey(s);setValues(v=>({...v,[key]:{...v[key],[name]:value}}));}
 const epoch=useRef(0),flight=useRef(false),mounted=useRef(true);
 useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;++epoch.current;}},[]);
 async function load(){const e=++epoch.current;setLoading(true);setError('');try{const rows=await listSkills();if(mounted.current&&e===epoch.current)setSkills(rows);}catch(err){if(mounted.current&&e===epoch.current){setSkills([]);setError(err instanceof Error?err.message:'Beceriler yüklenemedi.');}}finally{if(mounted.current&&e===epoch.current)setLoading(false);}}
 useEffect(()=>{++epoch.current;if(connected)void load();else{setSkills([]);setLoading(false);}},[connected]);
 async function prepare(s:Skill){if(flight.current||!connected||disabled)return;flight.current=true;setPreparing(true);const e=epoch.current,token=onPrepare();setError('');try{const inputs:Record<string,string|number>=s.inputs[0]?.name==='drive'?{drive:input(s,'drive')}:s.inputs[0]?.name==='threshold'?{threshold:Number(input(s,'threshold'))}:{};const plan=await prepareSkill(s,inputs);if(mounted.current&&e===epoch.current)token.accept(plan);}catch(err){if(mounted.current&&e===epoch.current)setError(err instanceof Error?err.message:'Beceri planı hazırlanamadı.');}finally{flight.current=false;token.finish();if(mounted.current)setPreparing(false);}}
 return <section className="panel" aria-label="Yerleşik ve içe aktarılan beceriler"><header className="panel-header"><div><p className="eyebrow">İsteğe bağlı beceriler</p><h2>Beceriler</h2></div><button disabled={!connected||loading||preparing||disabled} onClick={()=>void load()}>Becerileri yenile</button></header>
 <p>Beceriler isteğe bağlıdır; normal sohbet ve görevler beceri seçmeden kullanılabilir. Plan hazırlamak izin vermez ve araç çalıştırmaz. Önizlemeden sonra ayrıca başlatın.</p>
 <SkillImportPanel connected={connected} disabled={disabled||preparing} onChanged={()=>void load()}/>
 {!connected&&<p>Backend bağlantısı yok.</p>}{loading&&<p role="status">Beceriler yükleniyor…</p>}{error&&<p role="alert">{error}</p>}
 <div className="skill-list">{skills.map(s=>{const field=s.inputs[0],drive=input(s,'drive'),threshold=input(s,'threshold');const invalid=field?.name==='drive'?!/^[A-Z]$/.test(drive):field?.name==='threshold'?!/^\d{1,3}$/.test(threshold)||Number(threshold)>100:false;return <article className="panel" key={inputKey(s)} aria-label={s.display_name}>
 <h3>{s.display_name}</h3><p>{s.description}</p><p>Gerekli izinler: {s.required_scopes.map(x=>labels[x]).join(', ')||'Yok'}{s.conditional_scopes.length?` · Koşullu: ${s.conditional_scopes.map(x=>labels[x]).join(', ')}`:''}</p>
 {s.origin!=='builtin'&&<ImportedSkillControls skill={s} connected={connected} disabled={disabled||preparing} onChanged={()=>void load()}/>}
 {field?.name==='drive'&&<label>Yerel disk harfi<select aria-label={s.origin==='builtin'?'Beceri disk harfi':`${s.display_name} disk harfi`} value={drive} disabled={disabled||preparing} onChange={e=>setInput(s,'drive',e.target.value)}><option value="">Açıkça seçin</option>{'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('').map(d=><option key={d}>{d}</option>)}</select></label>}
 {field?.name==='threshold'&&<label>RAM eşiği (%)<input aria-label={s.origin==='builtin'?'Beceri RAM eşiği':`${s.display_name} RAM eşiği`} type="number" min="0" max="100" step="1" value={threshold} disabled={disabled||preparing} onChange={e=>setInput(s,'threshold',e.target.value)}/></label>}
 {!s.available&&<p role="status">Gerekli araç şu anda kullanılamıyor: {s.unavailable_reason}</p>}
 {s.origin==='imported_instruction'?<InstructionSkillPanel skill={s} connected={connected} disabled={disabled||preparing} onPlan={plan=>{const token=onPrepare();token.accept(plan);token.finish();}}/>:<button disabled={!connected||disabled||preparing||!s.available||invalid||s.origin!=='builtin'&&(!s.enabled||s.archived)} onClick={()=>void prepare(s)}>Planı hazırla</button>}
 <details className="technical-details"><summary>Beceri kimliği</summary><p>{s.skill_id} · {s.version}</p><code>{s.manifest_sha256}</code>{s.origin!=='builtin'&&<><p>Kabul: {s.admission_id} · Revision: {s.revision}</p><p>Dosya hash</p><code>{s.source_sha256}</code></>}</details>
 </article>;})}</div></section>;
}
