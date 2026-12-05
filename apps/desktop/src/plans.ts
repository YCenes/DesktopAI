import {ipc,decodeTask,type TaskView} from './tasks';
import {TextProcessingError} from './text';
export type PlanStatus='draft'|'running'|'completed'|'partially_completed'|'failed'|'cancelled'|'unknown';
export const planLabels:Record<PlanStatus,string>={draft:'Önizleme',running:'Çalışıyor',completed:'Tamamlandı',partially_completed:'Kısmen tamamlandı',failed:'Başarısız',cancelled:'İptal edildi',unknown:'Sonuç belirsiz'};
type Step={step_id:string;tool_id:string;arguments:Record<string,unknown>;depends_on:string[];condition:{kind:'memory_usage_above';source_step_id:string;percent:number}|null};
export type RecoveryBinding={root_plan_id:string;root_revision:number;root_spec_sha256:string;policy_version:string;reason:'permission_restored'|'transient_read';retained:{step_id:string;task_id:string;result_sha256:string}[]};
export type SkillBinding={skill_id:string;version:string;manifest_sha256:string;inputs:Record<string,string|number>;origin:'builtin'|'imported'|'imported_instruction';admission_id?:string;revision?:number};
export type PlanSpec={schema_version:1|2|3|4|5|6;plan_id:string;goal:string;template:string;drive:string|null;threshold:number|null;steps:Step[];provenance?:{source:'llm'|'llm_instruction';profile?:'instruction_read_planner_v1';binding_sha256?:string;goal_sha256?:string;model_id:string;price_version:string;request_id:string;policy_version:'read-planner-1'};skill?:SkillBinding;recovery?:RecoveryBinding};
export type PlanView={spec:PlanSpec;status:PlanStatus;revision:number;cancel_requested:boolean;error_code:string|null;steps:{step_id:string;status:string;reason:string|null;child:TaskView|null}[];events:{sequence:number;kind:string;created_at:number}[];summary:string[];required_scopes:string[];conditional_scopes:string[];max_steps:4;budget_seconds:20};
export type PlanSummary={plan_id:string;goal:string;status:PlanStatus;revision:number};
const obj=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const exact=(v:Record<string,unknown>,keys:string[])=>Object.keys(v).sort().join()===keys.sort().join();
const integer=(v:unknown)=>typeof v==='number'&&Number.isSafeInteger(v)&&v>=0;
const id=(v:unknown)=>typeof v==='string'&&/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
const str=(v:unknown,n:number)=>typeof v==='string'&&Array.from(v).length<=n;
const same=(a:unknown,b:unknown):boolean=>JSON.stringify(a)===JSON.stringify(b);
function fail():never{throw new TextProcessingError('IPC_CONTRACT_ERROR','Plan yanıtı doğrulanamadı; otomatik tekrar yapılmadı.');}
const readTools=['windows.get_cpu_info','windows.get_memory_info','windows.get_power_status','windows.get_disk_usage','windows.get_system_info','windows.get_output_volume','windows.list_visible_apps'];
export function decodeRecoverySpec(v:unknown):PlanSpec{
 if(!obj(v)||!exact(v,['schema_version','plan_id','goal','template','drive','threshold','steps','recovery'])||v.schema_version!==3||!id(v.plan_id)||!str(v.goal,500)||!v.goal||v.template!=='recovery_read'||v.drive!==null||v.threshold!==null||!Array.isArray(v.steps)||v.steps.length<1||v.steps.length>4)return fail();
 const r=v.recovery,hash=(x:unknown)=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x),sid=(x:unknown)=>typeof x==='string'&&/^(cpu|memory|power|disk|apps|s[1-4])$/.test(x);
 if(!obj(r)||!exact(r,['root_plan_id','root_revision','root_spec_sha256','policy_version','reason','retained'])||!['permission_restored','transient_read'].includes(String(r.reason))||!id(r.root_plan_id)||r.root_plan_id===v.plan_id||!integer(r.root_revision)||!hash(r.root_spec_sha256)||typeof r.policy_version!=='string'||!/^[a-zA-Z0-9_.:-]{1,128}$/.test(r.policy_version)||!Array.isArray(r.retained)||r.retained.length>3)return fail();
 const kept=new Set<string>(),seen=new Set<string>(),tools=new Set<string>();
 for(const ref of r.retained){if(!obj(ref)||!exact(ref,['step_id','task_id','result_sha256'])||!sid(ref.step_id)||kept.has(String(ref.step_id))||!id(ref.task_id)||!hash(ref.result_sha256))return fail();kept.add(String(ref.step_id));}
 for(const s of v.steps){
  if(!obj(s)||!exact(s,['step_id','tool_id','arguments','depends_on','condition'])||!sid(s.step_id)||kept.has(String(s.step_id))||seen.has(String(s.step_id))||typeof s.tool_id!=='string'||!readTools.includes(s.tool_id)||tools.has(s.tool_id)||s.condition!==null||!Array.isArray(s.depends_on)||new Set(s.depends_on).size!==s.depends_on.length||s.depends_on.some(d=>!seen.has(d))||!obj(s.arguments))return fail();
  if(s.tool_id==='windows.get_disk_usage'){if(!exact(s.arguments,['drive'])||typeof s.arguments.drive!=='string'||!/^[A-Z]$/.test(s.arguments.drive))return fail();}else if(!exact(s.arguments,[]))return fail();
  seen.add(String(s.step_id));tools.add(s.tool_id);
 }
 return v as PlanSpec;
}
function dynamic(s:Record<string,unknown>):string[]{
  const p=s.provenance;
  if(!exact(s,['schema_version','plan_id','goal','template','drive','threshold','steps','provenance'])||s.template!=='dynamic_read'||s.drive!==null||s.threshold!==null||!obj(p)||!exact(p,['source','model_id','price_version','request_id','policy_version'])||p.source!=='llm'||p.policy_version!=='read-planner-1'||!id(p.request_id)||![p.model_id,p.price_version].every(x=>typeof x==='string'&&/^[a-zA-Z0-9/_.-]{1,64}$/.test(x))||!Array.isArray(s.steps)||s.steps.length<2||s.steps.length>4)return fail();
  return readSteps(s.steps,false);
}
function readSteps(steps:unknown[],named:boolean):string[]{
  if(steps.length<2||steps.length>4)return fail();
  const previous=new Map<string,string>(),tools=new Set<string>();
  for(const step of steps){
    if(!obj(step)||!exact(step,['step_id','tool_id','arguments','depends_on','condition'])||typeof step.step_id!=='string'||!(named?/^(cpu|memory|power|disk|apps|s[1-4])$/:/^s[1-4]$/).test(step.step_id)||previous.has(step.step_id)||typeof step.tool_id!=='string'||!readTools.includes(step.tool_id)||tools.has(step.tool_id)||!obj(step.arguments)||!Array.isArray(step.depends_on)||new Set(step.depends_on).size!==step.depends_on.length||step.depends_on.some(d=>typeof d!=='string'||!previous.has(d)))return fail();
    if(step.tool_id==='windows.get_disk_usage'){if(!exact(step.arguments,['drive'])||typeof step.arguments.drive!=='string'||!/[A-Z]/.test(step.arguments.drive)||step.arguments.drive.length!==1)return fail();}else if(!exact(step.arguments,[]))return fail();
    const c=step.condition;
    if(c!==null&&(!obj(c)||!exact(c,['kind','source_step_id','percent'])||c.kind!=='memory_usage_above'||typeof c.source_step_id!=='string'||previous.get(c.source_step_id)!=='windows.get_memory_info'||!step.depends_on.includes(c.source_step_id)||!integer(c.percent)||Number(c.percent)>100||step.tool_id!=='windows.list_visible_apps'))return fail();
    previous.set(step.step_id,step.tool_id);tools.add(step.tool_id);
  }
  return [...previous.keys()];
}
export function decodeSkillSpec(v:unknown):PlanSpec{
 if(!obj(v)||!exact(v,['schema_version','plan_id','goal','template','drive','threshold','steps','skill'])||typeof v.schema_version!=='number'||![4,5].includes(v.schema_version)||!id(v.plan_id)||!str(v.goal,500)||!v.goal||v.template!==(v.schema_version===5?'imported_skill':'builtin_skill')||v.drive!==null||v.threshold!==null||!Array.isArray(v.steps))return fail();
 const p=v.skill;
 if(!obj(p)||!exact(p,v.schema_version===5?['skill_id','version','manifest_sha256','inputs','origin','admission_id','revision']:['skill_id','version','manifest_sha256','inputs','origin'])||p.origin!==(v.schema_version===5?'imported':'builtin')||typeof p.version!=='string'||!/^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(p.version)||typeof p.manifest_sha256!=='string'||!/[a-f0-9]{64}/.test(p.manifest_sha256)||p.manifest_sha256.length!==64||!obj(p.inputs))return fail();
 if(v.schema_version===5){
  if(typeof p.skill_id!=='string'||!/^imported\.[a-z][a-z0-9_]{0,23}(?:\.[a-z][a-z0-9_]{0,23})?$/.test(p.skill_id)||String(p.version).split('.').some(x=>String(Number(x))!==x)||!id(p.admission_id)||!integer(p.revision)||Number(p.revision)>Number.MAX_SAFE_INTEGER-1||Object.keys(p.inputs).length>1||Object.entries(p.inputs).some(([k,x])=>k==='drive'?typeof x!=='string'||!/^[A-Z]$/.test(x):k==='threshold'?!integer(x)||Number(x)>100:true))return fail();
 }
 else if(p.skill_id==='can.system.overview'){if(!exact(p.inputs,['drive'])||typeof p.inputs.drive!=='string'||!/^[A-Z]$/.test(p.inputs.drive))return fail();}
 else if(p.skill_id==='can.memory.conditional_apps'){if(!exact(p.inputs,['threshold'])||!integer(p.inputs.threshold)||Number(p.inputs.threshold)>100)return fail();}
 else if(!['can.system.performance','can.power_audio.snapshot'].includes(String(p.skill_id))||!exact(p.inputs,[]))return fail();
 readSteps(v.steps,true);
 for(const step of v.steps){if(!obj(step))return fail();if(step.tool_id==='windows.get_disk_usage'&&(!obj(step.arguments)||step.arguments.drive!==p.inputs.drive))return fail();if(step.condition!==null&&(!obj(step.condition)||step.condition.percent!==p.inputs.threshold))return fail();}
 if(p.skill_id==='can.system.overview'&&!v.steps.some(s=>s.tool_id==='windows.get_disk_usage')||p.skill_id==='can.memory.conditional_apps'&&!v.steps.some(s=>s.condition!==null))return fail();
 return v as PlanSpec;
}
export function decodePlan(v:unknown):PlanView{
  if(!obj(v)||!exact(v,['spec','status','revision','cancel_requested','error_code','steps','events','summary','required_scopes','conditional_scopes','max_steps','budget_seconds'])||!Object.hasOwn(planLabels,String(v.status))||!integer(v.revision)||typeof v.cancel_requested!=='boolean'||v.max_steps!==4||v.budget_seconds!==20||!(v.error_code===null||str(v.error_code,64)))return fail();
  const s=v.spec;
  if(!obj(s)||![1,2,3,4,5,6].includes(Number(s.schema_version))||typeof s.schema_version!=='number'||!id(s.plan_id)||!str(s.goal,500)||!s.goal||!Array.isArray(s.steps))return fail();
  if(s.schema_version===1&&!exact(s,['schema_version','plan_id','goal','template','drive','threshold','steps']))return fail();
  const isDynamic=s.schema_version===2||s.schema_version===3||s.schema_version===4||s.schema_version===5||s.schema_version===6;
  const keys=s.schema_version===6?instructionSpec(s):s.schema_version===4||s.schema_version===5?decodeSkillSpec(s).steps.map(x=>x.step_id):s.schema_version===3?decodeRecoverySpec(s).steps.map(x=>x.step_id):s.schema_version===2?dynamic(s):s.template==='system_overview'&&typeof s.drive==='string'&&/^[A-Z]$/.test(s.drive)&&s.threshold===null?['cpu','memory','power','disk']:
    s.template==='performance_assessment'&&s.drive===null&&s.threshold===null?['cpu','memory','apps']:
    s.template==='memory_condition'&&s.drive===null&&integer(s.threshold)&&Number(s.threshold)<=100?['memory','apps']:[];
  if(!keys.length||s.steps.length!==keys.length||!Array.isArray(v.steps)||v.steps.length!==keys.length)return fail();
  const required=new Set<string>(),conditional=new Set<string>();
  for(let i=0;i<keys.length;i++){
    const step=s.steps[i],view=v.steps[i],key=keys[i];const tool=({cpu:'get_cpu_info',memory:'get_memory_info',power:'get_power_status',disk:'get_disk_usage',apps:'list_visible_apps'})[key];
    const condition=s.template==='memory_condition'&&key==='apps'?{kind:'memory_usage_above',source_step_id:'memory',percent:s.threshold}:null;
    if(!obj(step)||!exact(step,['step_id','tool_id','arguments','depends_on','condition'])||step.step_id!==key)return fail();
    if(!isDynamic){
      if(step.tool_id!==`windows.${tool}`||!same(step.arguments,key==='disk'?{drive:s.drive}:{})||!same(step.depends_on,i?[keys[i-1]]:[]))return fail();
      if(condition){if(!obj(step.condition)||!exact(step.condition,['kind','source_step_id','percent'])||step.condition.kind!==condition.kind||step.condition.source_step_id!=='memory'||step.condition.percent!==condition.percent)return fail();}else if(step.condition!==null)return fail();
    }
    (step.condition?conditional:required).add(step.tool_id==='windows.list_visible_apps'?'windows.desktop.read':step.tool_id==='windows.get_output_volume'?'windows.audio.read':'windows.system.read');
    if(!obj(view)||!exact(view,['step_id','status','reason','child'])||view.step_id!==key||!['pending','running','queued','awaiting_approval','completed','failed','cancelled','skipped','unknown'].includes(String(view.status))||!(view.reason===null||str(view.reason,64)))return fail();
    if(view.child!==null){const child=decodeTask(view.child);if(child.simulated||child.approval!==null||child.action.tool_id!==step.tool_id||!same(child.action.arguments,step.arguments))return fail();}
  }
  if(!same(v.required_scopes,[...required].sort())||!same(v.conditional_scopes,[...conditional].sort())||!Array.isArray(v.events)||v.events.length>40||v.events.some((e,i)=>!obj(e)||!exact(e,['sequence','kind','created_at'])||e.sequence!==i+1||!str(e.kind,64)||!e.kind||typeof e.created_at!=='number'||!Number.isFinite(e.created_at)||e.created_at<0)||!Array.isArray(v.summary)||v.summary.length>12||v.summary.some(x=>!str(x,2048)))return fail();
  return v as unknown as PlanView;
}
async function request(operation:string,extra:Record<string,unknown>={}){return ipc('plan_request',{operation,goal:null,drive:null,planId:null,revision:null,...extra});}
export async function listPlans():Promise<PlanSummary[]>{
  const v=await request('list');
  if(!obj(v)||!exact(v,['plans'])||!Array.isArray(v.plans)||v.plans.length>20||v.plans.some(p=>!obj(p)||!exact(p,['plan_id','goal','status','revision'])||!id(p.plan_id)||!str(p.goal,500)||!p.goal||!integer(p.revision)||!Object.hasOwn(planLabels,String(p.status))))return fail();
  return v.plans as PlanSummary[];
}
export async function preparePlan(goal:string,drive:string|null){return decodePlan(await request('prepare',{goal,drive}));}
export async function planOperation(operation:'get'|'submit'|'cancel',planId:string,revision?:number){
  if(!id(planId))return fail();
  const v=decodePlan(await request(operation,{planId,revision:revision??null}));if(v.spec.plan_id!==planId)return fail();return v;
}

export function instructionSpec(s:Record<string,unknown>):string[]{
 const p=s.skill,v=s.provenance;
 if(!exact(s,['schema_version','plan_id','goal','template','drive','threshold','steps','skill','provenance'])||s.template!=='instruction_skill'||!obj(p)||!exact(p,['skill_id','version','manifest_sha256','inputs','origin','admission_id','revision'])||p.origin!=='imported_instruction'||typeof p.skill_id!=='string'||!/^instruction\.[a-z][a-z0-9_]{0,31}$/.test(p.skill_id)||typeof p.version!=='string'||! /^(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})$/.test(p.version)||typeof p.manifest_sha256!=='string'||!/^[a-f0-9]{64}$/.test(p.manifest_sha256)||!id(p.admission_id)||!integer(p.revision)||Number(p.revision)>Number.MAX_SAFE_INTEGER-1||!obj(p.inputs)||!exact(p.inputs,[])||!obj(v)||!exact(v,['source','model_id','price_version','request_id','policy_version','profile','binding_sha256','goal_sha256'])||v.source!=='llm_instruction'||v.profile!=='instruction_read_planner_v1'||![v.binding_sha256,v.goal_sha256].every(x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x)))return fail();
 const {skill:ignored,...base}=s;void ignored;
 return dynamic({...base,schema_version:2,template:'dynamic_read',provenance:{source:'llm',model_id:v.model_id,price_version:v.price_version,request_id:v.request_id,policy_version:v.policy_version}});
}
