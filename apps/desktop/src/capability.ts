import {ipc} from './tasks';
import {TextProcessingError} from './text';
export const capabilityLabels={unverified:'Doğrulanmamış',valid:'Geçerli',expired:'Süresi dolmuş',binding_mismatch:'Yapılandırma değişti',provider_disabled:'Sağlayıcı kapalı',credential_unavailable:'Bağlantı bilgisi yok',pricing_unavailable:'Geçerli fiyat yok',budget_unavailable:'Bütçe uygun değil',verification_failed:'Doğrulama kullanılamıyor'} as const;
export type CapabilityView={status:keyof typeof capabilityLabels;model_id:string;requested_provider:'mistral';actual_provider:'mistral'|'mismatch'|null;binding_sha256:string|null;evidence_binding_sha256:string|null;verified_at:string|null;expires_at:string|null;failure_code:string|null;phase:'idle'|'prepared'|'running'|'passed'|'failed'|'unknown'|'accepted';operation_id:string|null;authorization_id:string|null;probe_goal:'CPU ve RAM kullanımımı birlikte göster.';estimated_usd:string|null;recorded_usd:string|null;reservation_state:'not_reserved'|'uncertain'|'recorded';schema_valid:boolean|null;grounding_valid:boolean|null;accounting_valid:boolean|null;http_status:number|null;finish_status:string|null;input_tokens:number|null;output_tokens:number|null;latency_ms:number|null;cooldown_seconds:number;inference_count:0|1;probe_instructions?:string};
const obj=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const keys=['status','model_id','requested_provider','actual_provider','binding_sha256','evidence_binding_sha256','verified_at','expires_at','failure_code','phase','operation_id','authorization_id','probe_goal','estimated_usd','recorded_usd','reservation_state','schema_valid','grounding_valid','accounting_valid','http_status','finish_status','input_tokens','output_tokens','latency_ms','cooldown_seconds','inference_count'];
const id=(v:unknown)=>typeof v==='string'&&/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
const integer=(v:unknown,max:number)=>typeof v==='number'&&Number.isSafeInteger(v)&&v>=0&&v<=max;
function fail():never{throw new TextProcessingError('IPC_CONTRACT_ERROR','Model uyumluluk yanıtı doğrulanamadı. Otomatik ücretli tekrar yapılmadı.');}
export function decodeCapability(v:unknown):CapabilityView{
 if(!obj(v)||Object.keys(v).sort().join()!==[...keys,...(Object.hasOwn(v,'probe_instructions')?['probe_instructions']:[])].sort().join()||!Object.hasOwn(capabilityLabels,String(v.status))||typeof v.model_id!=='string'||v.model_id.length>64||v.requested_provider!=='mistral'||!(v.actual_provider===null||['mistral','mismatch'].includes(String(v.actual_provider)))||!['idle','prepared','running','passed','failed','unknown','accepted'].includes(String(v.phase))||v.probe_goal!=='CPU ve RAM kullanımımı birlikte göster.'||!['not_reserved','uncertain','recorded'].includes(String(v.reservation_state))||!integer(v.cooldown_seconds,86400)||!integer(v.inference_count,1))return fail();
 for(const k of ['binding_sha256','evidence_binding_sha256'])if(v[k]!==null&&(typeof v[k]!=='string'||!/^[a-f0-9]{64}$/.test(v[k] as string)))return fail();
 for(const k of ['estimated_usd','recorded_usd'])if(v[k]!==null&&(typeof v[k]!=='string'||!/^\d{1,3}\.\d{9}$/.test(v[k] as string)))return fail();
 for(const k of ['verified_at','expires_at'])if(v[k]!==null&&(typeof v[k]!=='string'||!/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?\+00:00$/.test(v[k] as string)||!Number.isFinite(Date.parse(v[k] as string))))return fail();
 for(const k of ['operation_id','authorization_id'])if(v[k]!==null&&!id(v[k]))return fail();
 for(const k of ['schema_valid','grounding_valid','accounting_valid'])if(v[k]!==null&&typeof v[k]!=='boolean')return fail();
 for(const k of ['input_tokens','output_tokens'])if(v[k]!==null&&!integer(v[k],Number.MAX_SAFE_INTEGER))return fail();
 if((v.phase==='idle')!==(v.operation_id===null)||v.authorization_id!==null&&v.phase!=='prepared'||(v.verified_at===null)!==(v.expires_at===null)||v.http_status!==null&&(!integer(v.http_status,599)||Number(v.http_status)<100)||v.finish_status!==null&&!['stop','length','tool_calls','function_call','content_filter','other'].includes(String(v.finish_status))||v.latency_ms!==null&&(typeof v.latency_ms!=='number'||!Number.isFinite(v.latency_ms)||v.latency_ms<0||v.latency_ms>86400000)||v.failure_code!==null&&(typeof v.failure_code!=='string'||!/^[A-Z_]{1,64}$/.test(v.failure_code)))return fail();
 if(['passed','accepted'].includes(String(v.phase))&&!(v.schema_valid===true&&v.grounding_valid===true&&v.accounting_valid===true&&v.reservation_state==='recorded'&&v.inference_count===1&&v.verified_at))return fail();
 if(Object.hasOwn(v,'probe_instructions')&&(typeof v.probe_instructions!=='string'||!v.probe_instructions||new TextEncoder().encode(v.probe_instructions).length>1024))return fail();
 return v as CapabilityView;
}
export async function capabilityRequest(operation:'state'|'prepare'|'start'|'accept',args:Record<string,string>={}){
 const v=decodeCapability(await ipc('planner_request',{payload:{operation:'capability_'+operation,...args}}));
 if((args.profile==='instruction')!==Object.hasOwn(v,'probe_instructions'))return fail();
 if(args.operation_id&&v.operation_id!==args.operation_id)return fail();return v;
}
