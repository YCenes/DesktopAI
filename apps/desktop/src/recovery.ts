import {ipc} from './tasks';
import {decodePlan,decodeRecoverySpec,type PlanSpec,type PlanView} from './plans';
export type RecoveryView={root_plan_id:string;root_revision:number;eligible:boolean;reason:string;status:string;assessment:string;observations:{step_id:string;outcome:string;reason:string}[];freshness:{step_id:string;age_ms:number|null;fresh:boolean}[];proposal:PlanSpec|null;expires_at_utc_ms:number|null;remaining_active_ms:number;dispatches:number;continuation:PlanView|null};
const obj=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const exact=(v:Record<string,unknown>,keys:string[])=>Object.keys(v).sort().join()===keys.sort().join();
const id=(v:unknown)=>typeof v==='string'&&/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
const int=(v:unknown,max=Number.MAX_SAFE_INTEGER)=>typeof v==='number'&&Number.isSafeInteger(v)&&v>=0&&v<=max;
export function decodeRecovery(v:unknown):RecoveryView{
 const fail=():never=>{throw Error('Devam yanıtı doğrulanamadı; otomatik tekrar yok.');};
 if(!obj(v)||!exact(v,['root_plan_id','root_revision','eligible','reason','status','assessment','observations','freshness','proposal','expires_at_utc_ms','remaining_active_ms','dispatches','continuation'])||!id(v.root_plan_id)||!int(v.root_revision)||typeof v.eligible!=='boolean'||!['session_expired','unsupported','cancelled','unknown','not_failed','terminal','budget_exhausted','unclassified','busy','permission_required','available'].includes(String(v.reason))||!['available','unavailable','offered','submitted','completed','partially_completed','failed','cancelled','unknown','expired','invalidated'].includes(String(v.status))||!['satisfied','partial','blocked','indeterminate'].includes(String(v.assessment))||v.eligible!==(v.status==='available')||!int(v.remaining_active_ms,20000)||!int(v.dispatches,8))return fail();
 const sid=(s:unknown)=>typeof s==='string'&&/^(cpu|memory|power|disk|apps|s[1-4])$/.test(s);
 if(!Array.isArray(v.observations)||v.observations.length<1||v.observations.length>4||v.observations.some(x=>!obj(x)||!exact(x,['step_id','outcome','reason'])||!sid(x.step_id)||!['completed','missing','permission_denied','transient_read','terminal_failure','unavailable','cancelled','session_expired','timeout','unknown'].includes(String(x.outcome))||typeof x.reason!=='string'||x.reason.length<1||x.reason.length>64))return fail();
 const observations=v.observations;
 if(!Array.isArray(v.freshness)||v.freshness.length!==observations.length||v.freshness.some((x,i)=>!obj(x)||!exact(x,['step_id','age_ms','fresh'])||x.step_id!==observations[i].step_id||!(x.age_ms===null||int(x.age_ms))||typeof x.fresh!=='boolean'||x.fresh&&(x.age_ms===null||Number(x.age_ms)>15000)))return fail();
 const proposal=v.proposal===null?null:decodeRecoverySpec(v.proposal),continuation=v.continuation===null?null:decodePlan(v.continuation);
 if((proposal===null)!==(v.expires_at_utc_ms===null)||v.expires_at_utc_ms!==null&&!int(v.expires_at_utc_ms)||proposal&&(proposal.recovery!.root_plan_id!==v.root_plan_id||proposal.recovery!.root_revision!==v.root_revision)||continuation&&(!proposal||JSON.stringify(continuation.spec)!==JSON.stringify(proposal)))return fail();
 return {...v,proposal,continuation} as RecoveryView;
}
export async function recoveryRequest(operation:'get'|'prepare'|'submit',planId:string,revision?:number){
 if(!id(planId))throw Error('Devam kimliği geçersiz.');
 return decodeRecovery(await ipc('plan_request',{operation:'recovery_'+operation,goal:null,drive:null,planId,revision:revision??null}));
}
