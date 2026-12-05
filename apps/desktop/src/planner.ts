import {ipc} from './tasks';
import {decodePlan,type PlanView} from './plans';
export type PlannerView={enabled:boolean;status:'idle'|'eligible'|'running'|'ready'|'clarification'|'unsupported'|'failed'|'cancelled';goal:string|null;ticket:string|null;request_id:string|null;reply:string|null;plan:PlanView|null;estimated_usd:string|null;actual_usd:string|null;usage_known:boolean;block_code:string|null;instruction?:InstructionContext};
const id=(v:unknown)=>typeof v==='string'&&/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
export function decodePlanner(raw:unknown):PlannerView{
  function fail():never{throw new Error('Planlama yanıtı doğrulanamadı; otomatik tekrar yapılmadı.');}
  if(!raw||typeof raw!=='object'||Array.isArray(raw))return fail();
  const v=raw as Record<string,unknown>;
  if(Object.keys(v).sort().join()!==[...['enabled','status','goal','ticket','request_id','reply','plan','estimated_usd','actual_usd','usage_known','block_code'],...(Object.hasOwn(v,'instruction')?['instruction']:[])].sort().join()||typeof v.enabled!=='boolean'||typeof v.usage_known!=='boolean'||!['idle','eligible','running','ready','clarification','unsupported','failed','cancelled'].includes(String(v.status)))return fail();
  if(!(v.goal===null||typeof v.goal==='string'&&v.goal.length>0&&Array.from(v.goal).length<=500)||!(v.reply===null||typeof v.reply==='string'&&Array.from(v.reply).length<=1024)||!(v.block_code===null||typeof v.block_code==='string'&&/^[A-Z_]{1,64}$/.test(v.block_code)))return fail();
  if(![v.ticket,v.request_id].every(x=>x===null||id(x))||![v.estimated_usd,v.actual_usd].every(x=>x===null||typeof x==='string'&&/^\d{1,16}(\.\d{1,9})?$/.test(x))||(v.status==='eligible')!==(v.ticket!==null)||(v.status==='ready')!==(v.plan!==null))return fail();
  if(['eligible','running','ready'].includes(String(v.status))&&v.goal===null||['running','ready'].includes(String(v.status))&&v.request_id===null)return fail();
  if(Object.hasOwn(v,'instruction'))decodeInstructionContext(v.instruction);
  if(v.plan!==null){const plan=decodePlan(v.plan);if(v.instruction){const c=decodeInstructionContext(v.instruction);if(['skill_id','version','manifest_sha256','admission_id','revision'].some(k=>(plan.spec.skill as unknown as Record<string,unknown>)?.[k]!==c[k as keyof InstructionContext]))return fail();}if(plan.spec.schema_version!==(v.instruction?6:2)||plan.spec.goal!==v.goal||plan.spec.provenance?.request_id!==v.request_id)return fail();}
  return v as unknown as PlannerView;
}
export async function plannerRequest(operation:'state'|'configure'|'inspect'|'instruction_inspect'|'start'|'get'|'cancel',args:Record<string,unknown>={}):Promise<PlannerView>{
  const result=decodePlanner(await ipc('planner_request',{payload:{operation,...args}}));
  if(args.goal!==undefined&&result.goal!==args.goal||args.request_id!==undefined&&result.request_id!==args.request_id)throw new Error('Planlama yanıtı istekle eşleşmiyor.');
  return result;
}

export type InstructionContext={skill_id:string;version:string;manifest_sha256:string;admission_id:string;revision:number;instructions:string;model_id:string;requested_provider:'mistral';binding_sha256:string|null};
export function decodeInstructionContext(raw:unknown):InstructionContext{
 const v=raw as Record<string,unknown>;
 if(!v||typeof v!=='object'||Array.isArray(v)||Object.keys(v).sort().join()!==['skill_id','version','manifest_sha256','admission_id','revision','instructions','model_id','requested_provider','binding_sha256'].sort().join()||typeof v.skill_id!=='string'||!/^instruction\.[a-z][a-z0-9_]{0,31}$/.test(v.skill_id)||typeof v.version!=='string'||!/^(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})$/.test(v.version)||typeof v.manifest_sha256!=='string'||!/^[a-f0-9]{64}$/.test(v.manifest_sha256)||!id(v.admission_id)||!Number.isSafeInteger(v.revision)||Number(v.revision)<0||Number(v.revision)>Number.MAX_SAFE_INTEGER-1||typeof v.instructions!=='string'||!v.instructions||new TextEncoder().encode(v.instructions).length>1024||typeof v.model_id!=='string'||!/^[a-zA-Z0-9/_.-]{1,64}$/.test(v.model_id)||v.requested_provider!=='mistral'||v.binding_sha256!==null&&(typeof v.binding_sha256!=='string'||!/^[a-f0-9]{64}$/.test(v.binding_sha256)))throw Error('Talimat bağlamı doğrulanamadı.');
 return v as InstructionContext;
}
