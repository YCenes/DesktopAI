import {ipc} from './tasks';
import {decodeSkill,type Skill} from './skills';
import {TextProcessingError} from './text';
export type ImportPreview={ticket:string;skill:Skill;source_sha256:string;source_name:string;replaces_version:string|null;ttl_seconds:120;instructions?:string};
const obj=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
function fail():never{throw new TextProcessingError('IPC_CONTRACT_ERROR','Beceri içe aktarma yanıtı doğrulanamadı; işlem başlatılmadı.');}
export function decodeImportPreview(v:unknown):ImportPreview{
 if(!obj(v)||Object.keys(v).sort().join()!==[...['ticket','skill','source_sha256','source_name','replaces_version','ttl_seconds'],...(obj(v.skill)&&v.skill.origin==='imported_instruction'?['instructions']:[])].sort().join()||typeof v.ticket!=='string'||!/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v.ticket)||typeof v.source_sha256!=='string'||!/^[a-f0-9]{64}$/.test(v.source_sha256)||typeof v.source_name!=='string'||!/^[^\x00-\x1f/\\:]{1,80}$/.test(v.source_name)||v.ttl_seconds!==120||v.replaces_version!==null&&(typeof v.replaces_version!=='string'||!/^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(v.replaces_version)))return fail();
 const skill=decodeSkill(v.skill,true);if(skill.origin==='builtin'||skill.origin==='imported_instruction'&&(typeof v.instructions!=='string'||new TextEncoder().encode(v.instructions).length>1024||!v.instructions))return fail();return {...v,skill} as ImportPreview;
}
const request=(payload:Record<string,unknown>)=>ipc('skill_import_request',{payload});
export async function chooseSkillFile(){const v=await request({operation:'choose_file'});return v===null?null:decodeImportPreview(v);}
export async function admitSkill(preview:ImportPreview,replace:boolean){const v=decodeSkill(await request({operation:'admit',ticket:preview.ticket,replace}));if(v.origin!==preview.skill.origin||v.enabled!==false||v.skill_id!==preview.skill.skill_id||v.version!==preview.skill.version||v.manifest_sha256!==preview.skill.manifest_sha256||v.source_sha256!==preview.source_sha256)return fail();return v;}
export async function changeImportedSkill(skill:Skill,archive:boolean,enabled?:boolean){
 if(skill.origin==='builtin')return fail();
 const v=decodeSkill(await request({operation:archive?'archive':'enabled',skill_id:skill.skill_id,version:skill.version,manifest_sha256:skill.manifest_sha256,revision:skill.revision,...(!archive?{enabled}:{})}));
 if(v.skill_id!==skill.skill_id||v.admission_id!==skill.admission_id||v.manifest_sha256!==skill.manifest_sha256)return fail();return v;
}
