import {ipc} from './tasks';
import {decodePlan} from './plans';
import {TextProcessingError} from './text';
export type Skill={skill_id:string;version:string;manifest_sha256:string;display_name:string;description:string;inputs:{name:'drive'|'threshold';kind:'local_drive'|'ram_threshold'}[];tools:{tool_id:string;argument_fields:string[];scope:string;risk:'low';approval_required:false}[];required_scopes:string[];conditional_scopes:string[];available:boolean;unavailable_reason:'TOOL_UNAVAILABLE'|'TOOL_INCOMPATIBLE'|null;origin:'builtin'|'imported'|'imported_instruction';admission_id?:string;revision?:number;enabled?:boolean;archived?:boolean;source_sha256?:string;source_name?:string;admitted_at_ms?:number;presentation_profile:'local_metrics'|'local_performance';privacy_profile:'local_results_only';max_steps:4;budget_seconds:20};
const obj=(x:unknown):x is Record<string,unknown>=>!!x&&typeof x==='object'&&!Array.isArray(x);
const exact=(x:Record<string,unknown>,keys:string[])=>Object.keys(x).sort().join()===keys.sort().join();
function fail():never{throw new TextProcessingError('IPC_CONTRACT_ERROR','Beceri yanıtı doğrulanamadı; işlem başlatılmadı.');}
const fields=['skill_id','version','manifest_sha256','display_name','description','inputs','tools','required_scopes','conditional_scopes','available','unavailable_reason','origin','presentation_profile','privacy_profile','max_steps','budget_seconds'];
const scope=(tool:string)=>tool==='windows.list_visible_apps'?'windows.desktop.read':tool==='windows.get_output_volume'?'windows.audio.read':['windows.get_cpu_info','windows.get_memory_info','windows.get_power_status','windows.get_disk_usage','windows.get_system_info'].includes(tool)?'windows.system.read':null;
export function decodeSkill(v:unknown,preview=false):Skill{
 if(!obj(v))return fail();
 const instruction=v.origin==='imported_instruction';
 const imported=v.origin==='imported'||instruction;
 if(!exact(v,imported&&!preview?[...fields,'admission_id','revision','enabled','archived','source_sha256','source_name','admitted_at_ms']:fields)||typeof v.skill_id!=='string'||(instruction?!/^instruction\.[a-z][a-z0-9_]{0,31}$/.test(v.skill_id):imported?!/^imported\.[a-z][a-z0-9_]{0,23}(?:\.[a-z][a-z0-9_]{0,23})?$/.test(v.skill_id):!['can.system.overview','can.system.performance','can.memory.conditional_apps','can.power_audio.snapshot'].includes(v.skill_id))||typeof v.version!=='string'||!/^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(v.version)||typeof v.manifest_sha256!=='string'||!/^[a-f0-9]{64}$/.test(v.manifest_sha256)||typeof v.display_name!=='string'||!v.display_name||v.display_name.length>80||typeof v.description!=='string'||!v.description&&!imported||v.description.length>400||!['builtin','imported','imported_instruction'].includes(String(v.origin))||v.privacy_profile!=='local_results_only'||!['local_metrics','local_performance'].includes(String(v.presentation_profile))||v.max_steps!==4||v.budget_seconds!==20||typeof v.available!=='boolean'||!Array.isArray(v.inputs)||!Array.isArray(v.tools)||v.tools.length>(instruction?7:4)||!Array.isArray(v.required_scopes)||!Array.isArray(v.conditional_scopes))return fail();
 const expected=!instruction&&imported&&v.inputs.length===1&&obj(v.inputs[0])?(v.inputs[0].name==='drive'?['drive','local_drive']:v.inputs[0].name==='threshold'?['threshold','ram_threshold']:['invalid','invalid']):v.skill_id==='can.system.overview'?['drive','local_drive']:v.skill_id==='can.memory.conditional_apps'?['threshold','ram_threshold']:null;
 if(v.inputs.length!==(expected?1:0)||expected&&(!obj(v.inputs[0])||!exact(v.inputs[0],['name','kind'])||v.inputs[0].name!==expected[0]||v.inputs[0].kind!==expected[1]))return fail();
 if(v.available?v.unavailable_reason!==null||v.tools.length<2:!['TOOL_UNAVAILABLE','TOOL_INCOMPATIBLE'].includes(String(v.unavailable_reason))||v.tools.length||v.required_scopes.length||v.conditional_scopes.length)return fail();
 const seen=new Set<string>();
 for(const t of v.tools){if(!obj(t)||!exact(t,['tool_id','argument_fields','scope','risk','approval_required'])||typeof t.tool_id!=='string'||!scope(t.tool_id)||seen.has(t.tool_id)||t.scope!==scope(t.tool_id)||t.risk!=='low'||t.approval_required!==false||JSON.stringify(t.argument_fields)!==JSON.stringify(t.tool_id==='windows.get_disk_usage'?['drive']:[]))return fail();seen.add(t.tool_id);}
 const tools=v.tools as Record<string,unknown>[];
 for(const scopes of [v.required_scopes,v.conditional_scopes])if(JSON.stringify(scopes)!==JSON.stringify([...new Set(scopes)].sort())||scopes.some(s=>!tools.some(t=>t.scope===s)))return fail();
 if(imported&&!preview){
  if(typeof v.admission_id!=='string'||!/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v.admission_id)||typeof v.revision!=='number'||!Number.isSafeInteger(v.revision)||v.revision<0||typeof v.admitted_at_ms!=='number'||!Number.isSafeInteger(v.admitted_at_ms)||v.admitted_at_ms<0||typeof v.enabled!=='boolean'||typeof v.archived!=='boolean'||v.archived&&v.enabled||typeof v.source_sha256!=='string'||!/^[a-f0-9]{64}$/.test(v.source_sha256)||typeof v.source_name!=='string'||!/^[^\x00-\x1f/\\:]{1,80}$/.test(v.source_name))return fail();
 }
 return v as Skill;
}
export function decodeSkills(v:unknown):Skill[]{if(!obj(v)||!exact(v,['skills'])||!Array.isArray(v.skills)||v.skills.length>20)return fail();const rows=v.skills.map(s=>decodeSkill(s));if(new Set(rows.map(s=>s.skill_id)).size!==rows.length)return fail();return rows;}
const request=(operation:string,extra:Record<string,unknown>={})=>ipc('plan_request',{operation,goal:null,drive:null,planId:null,revision:null,...extra});
export async function listSkills(){return decodeSkills(await request('skills_list'));}
export async function prepareSkill(skill:Skill,inputs:Record<string,string|number>){
 if(skill.origin==='imported_instruction')return fail();
 const v=decodePlan(await request('skill_prepare',{skillId:skill.skill_id,skillVersion:skill.version,skillHash:skill.manifest_sha256,skillInputs:inputs,revision:skill.origin==='imported'?skill.revision:null}));
 if(skill.origin==='imported'&&(v.spec.skill?.admission_id!==skill.admission_id||v.spec.skill?.revision!==skill.revision))return fail();
 if(v.spec.schema_version!==(skill.origin==='imported'?5:4)||!v.spec.skill||v.spec.skill.skill_id!==skill.skill_id||v.spec.skill.version!==skill.version||v.spec.skill.manifest_sha256!==skill.manifest_sha256||JSON.stringify(v.spec.skill.inputs)!==JSON.stringify(inputs))return fail();return v;
}
