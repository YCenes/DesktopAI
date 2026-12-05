import {useEffect,useRef,useState} from 'react';
import {ipc} from './tasks';
import {decodeSkill,decodeSkills,type Skill} from './skills';
import {PlannerPanel} from './PlannerPanel';
import type {PlanView} from './plans';
export function InstructionSkillPanel({skill,connected,disabled,onPlan}:{skill:Skill;connected:boolean;disabled:boolean;onPlan:(p:PlanView)=>void}){
 const [body,setBody]=useState<string|null>(null),[goal,setGoal]=useState(''),[error,setError]=useState(''),[suggestions,setSuggestions]=useState<string[]>([]);
 const epoch=useRef(0),alive=useRef(true);
 useEffect(()=>{alive.current=true;return()=>{alive.current=false;++epoch.current;};},[]);
 useEffect(()=>{++epoch.current;setBody(null);setError('');},[skill.revision,skill.manifest_sha256,skill.enabled,connected]);
 async function select(){const e=++epoch.current;try{const raw=await ipc('planner_request',{payload:{operation:'instruction_detail',skill_id:skill.skill_id}}) as {skill:unknown;instructions:unknown};const s=decodeSkill(raw.skill);if(Object.keys(raw).sort().join()!=='instructions,skill'||s.manifest_sha256!==skill.manifest_sha256||typeof raw.instructions!=='string'||!raw.instructions||new TextEncoder().encode(raw.instructions).length>1024)throw Error('Talimat snapshot’ı değişti; becerileri yenileyin.');if(alive.current&&e===epoch.current)setBody(raw.instructions);}catch(err){if(alive.current&&e===epoch.current)setError(err instanceof Error?err.message:'Talimat okunamadı.');}}
 async function suggest(){const e=epoch.current;try{const rows=decodeSkills(await ipc('planner_request',{payload:{operation:'skill_suggestions',goal}}));if(alive.current&&e===epoch.current)setSuggestions(rows.map(s=>s.display_name));}catch{if(alive.current&&e===epoch.current)setError('Yerel öneriler okunamadı.');}}
 return <div><p>Talimat tabanlı · Kısıtlı SKILL.md · Seçim izin veya bulut onayı değildir.</p>
 <button disabled={!connected||disabled||!skill.enabled||skill.archived} onClick={()=>void select()}>Talimatı incele ve seç</button>
 {body!==null&&<><pre className="instruction-preview">{body}</pre><label>Bu beceriyle isteğe bağlı hedef<input value={goal} maxLength={500} disabled={disabled} onChange={e=>{++epoch.current;setGoal(e.target.value);setSuggestions([]);}}/></label>
 <button disabled={!connected||disabled||!goal.trim()} onClick={()=>void suggest()}>Yerel beceri önerilerini göster</button>{suggestions.length>0&&<p>Yalnız öneri: {suggestions.join(', ')}</p>}
 <PlannerPanel connected={connected&&!disabled&&!!skill.enabled&&!skill.archived} goal={goal} instructionSkill={skill} onPlan={onPlan}/></>}
 {error&&<p role="alert">{error}</p>}</div>;
}
