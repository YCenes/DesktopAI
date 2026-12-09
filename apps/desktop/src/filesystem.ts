import {invoke} from '@tauri-apps/api/core';
import {TextProcessingError} from './text';
export const fsTools=['windows.list_directory','windows.get_file_info','windows.read_text_file','windows.create_directory','windows.create_text_file','windows.rename_path','windows.copy_file','windows.move_file'] as const;
export type FsTool=typeof fsTools[number];
export const fsCategories=['metadata','read_text','create','rename','copy','move'] as const;
export type FsCategory=typeof fsCategories[number];
export const fsLabels:Record<FsTool,string>={'windows.list_directory':'Klasör içeriğini göster','windows.get_file_info':'Dosya/dizin bilgisi','windows.read_text_file':'Metin dosyasını oku','windows.create_directory':'Yeni klasör oluştur','windows.create_text_file':'Yeni metin dosyası oluştur','windows.rename_path':'Dosyanın adını değiştir','windows.copy_file':'Dosyayı kopyala','windows.move_file':'Dosyayı taşı'};
export const fsPermissionLabels:Record<FsCategory,string>={metadata:'Adları ve bilgileri gör',read_text:'Metin oku',create:'Yeni dosya/klasör oluştur',rename:'Ad değiştir',copy:'Kopyala',move:'Taşı'};
export function fsFailure(code:string|null):string|null{return code?({FS_PERMISSION_DENIED:'Dosya oturum izni kapalı. Dosya erişimi bölümündeki ilgili izni kontrol edin.',FS_ROOT_STALE:'Kök izni değişti veya kaldırıldı; yeniden seçip önizleyin.',FS_IDENTITY_CHANGED:'Dosya veya dizin seçimden sonra değişti; yeniden seçin.',FS_ROOT_CHANGED:'İzinli kök kimliği değişti; eski seçimle işlem yapılmadı.',FS_DESTINATION_EXISTS:'Hedef zaten var; üzerine yazılmadı. Yeni bir adla ayrı önizleme gerekir.',FS_CROSS_VOLUME:'Birimler arası taşıma desteklenmiyor; copy-delete yapılmadı.',FS_ENCODING:'Yalnız strict UTF-8, NUL içermeyen metin desteklenir.',FS_FILE_LIMIT:'Dosya bu işlem için boyut sınırını aşıyor.',FS_FILE_TYPE:'Bu işlem tek bir desteklenen .txt dosyası gerektirir.',FS_APPROVAL_EXPIRED:'Dosya onayının 120 saniyelik süresi doldu; yeni önizleme gerekir.',FS_PATH_DENIED:'Yol güvenli dosya kapsamı dışında; erişim genişletilmedi.',FS_BUSY:'Önceki dosya işlemi sürüyor; otomatik tekrar yapılmadı.'} as Record<string,string>)[code]??null:null;}
export interface RootRef {root_id:string;grant_revision:number}
export interface ExistingRef {root:RootRef;relative_path:string;identity_sha256:string}
export interface NewPath {parent:ExistingRef;name:string}
export type FsAction={tool_id:FsTool;scope:string;arguments:Record<string,unknown>};
export interface FsDetails {completion:'filesystem_directory'|'filesystem_info'|'filesystem_text'|'filesystem_mutation';operation:FsTool;paths:string[];source:ExistingRef|null;destination:NewPath|null;entries:{name:string;reference:ExistingRef;kind:'directory'|'file';size:number}[];complete:boolean;reason:'count'|'scan'|'deadline'|'result_bytes'|'policy'|null;kind:'directory'|'file'|null;size:number|null;content_ticket:string|null;content_sha256:string|null;effect:'none'|'complete'|'partial'|'unknown';bytes_written:number;error_code:string|null}
export interface FsState{revision:number;roots:(RootRef&{path:string;identity_sha256:string;permissions:FsCategory[]})[]}
export interface FsSelection{reference:ExistingRef;path:string;kind:'directory'|'file';size:number}
export interface FsPreview{ticket:string;action:FsAction&{task_id:string;action_id:string};paths:string[];mutation:boolean;ttl_seconds:120}
export interface Staged{content_ticket:string;content_sha256:string;utf8_bytes:number}
export const obj=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
export const keys=(v:Record<string,unknown>,fields:string[])=>Object.keys(v).sort().join()===fields.slice().sort().join();
const id=(v:unknown):v is string=>typeof v==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(v);
const sha=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const integer=(v:unknown,max=Number.MAX_SAFE_INTEGER)=>Number.isSafeInteger(v)&&Number(v)>=0&&Number(v)<=max;
const str=(v:unknown,max:number):v is string=>typeof v==='string'&&Array.from(v).length<=max;
const fileName=(v:unknown):v is string=>str(v,100)&&v.length>0&&!v.startsWith('.')&&!/[. ]$/.test(v)&&/^[\p{L}\p{N} ._-]+$/u.test(v);
export const isFs=(v:unknown):v is FsTool=>fsTools.includes(v as FsTool);
export const fsCategory=(v:FsTool)=>['metadata','metadata','read_text','create','create','rename','copy','move'][fsTools.indexOf(v)];
export function rootRef(v:unknown):v is RootRef{return obj(v)&&keys(v,['root_id','grant_revision'])&&typeof v.root_id==='string'&&/^[a-z][a-z0-9_-]{0,31}$/.test(v.root_id)&&integer(v.grant_revision)&&Number(v.grant_revision)>0;}
export function existingRef(v:unknown):v is ExistingRef{return obj(v)&&keys(v,['root','relative_path','identity_sha256'])&&rootRef(v.root)&&sha(v.identity_sha256)&&str(v.relative_path,180)&&(v.relative_path===''||v.relative_path.split('/').every(fileName));}
function newPath(v:unknown):v is NewPath{return obj(v)&&keys(v,['parent','name'])&&existingRef(v.parent)&&fileName(v.name);}
export function fsArguments(t:FsTool,a:unknown):a is Record<string,unknown>{
 if(!obj(a))return false;
 switch(t){
 case 'windows.list_directory':return keys(a,['directory','limit'])&&existingRef(a.directory)&&integer(a.limit,50)&&Number(a.limit)>0;
 case 'windows.get_file_info':case 'windows.read_text_file':return keys(a,['source'])&&existingRef(a.source);
 case 'windows.create_directory':return keys(a,['destination'])&&newPath(a.destination);
 case 'windows.create_text_file':return keys(a,['destination','content_ticket','content_sha256','utf8_bytes'])&&newPath(a.destination)&&id(a.content_ticket)&&sha(a.content_sha256)&&integer(a.utf8_bytes,12288);
 case 'windows.rename_path':return keys(a,['source','parent','new_name'])&&existingRef(a.source)&&existingRef(a.parent)&&fileName(a.new_name);
 default:return keys(a,['source','destination'])&&existingRef(a.source)&&newPath(a.destination);
 }
}
export function fsDetails(v:unknown):v is FsDetails{
 if(!obj(v)||!keys(v,['completion','operation','paths','source','destination','entries','complete','reason','kind','size','content_ticket','content_sha256','effect','bytes_written','error_code'])||!isFs(v.operation))return false;
 const expected=fsCategory(v.operation)==='metadata'?(v.operation.endsWith('list_directory')?'filesystem_directory':'filesystem_info'):fsCategory(v.operation)==='read_text'?'filesystem_text':'filesystem_mutation';
 return v.completion===expected&&Array.isArray(v.paths)&&v.paths.length<=2&&v.paths.every(p=>str(p,240))&&(v.source===null||existingRef(v.source))&&(v.destination===null||newPath(v.destination))&&Array.isArray(v.entries)&&v.entries.length<=50&&v.entries.every(e=>obj(e)&&keys(e,['name','reference','kind','size'])&&fileName(e.name)&&existingRef(e.reference)&&['directory','file'].includes(String(e.kind))&&integer(e.size))&&typeof v.complete==='boolean'&&(v.reason===null||['count','scan','deadline','result_bytes','policy'].includes(String(v.reason)))&&(v.kind===null||['file','directory'].includes(String(v.kind)))&&(v.size===null||integer(v.size))&&(v.content_ticket===null||id(v.content_ticket))&&(v.content_sha256===null||sha(v.content_sha256))&&['none','complete','partial','unknown'].includes(String(v.effect))&&integer(v.bytes_written,1048576)&&(v.error_code===null||str(v.error_code,64))&&new TextEncoder().encode(JSON.stringify(v)).length<=16384;
}
export function decodeFs(v:unknown,op:string):unknown{
 let valid=false;
 if(obj(v))switch(op){
 case 'state':case 'permissions':case 'root_admit':valid=keys(v,['revision','roots'])&&integer(v.revision)&&Number(v.revision)>0&&Array.isArray(v.roots)&&v.roots.length<=8&&v.roots.every(r=>obj(r)&&keys(r,['root_id','grant_revision','path','identity_sha256','permissions'])&&rootRef({root_id:r.root_id,grant_revision:r.grant_revision})&&str(r.path,240)&&sha(r.identity_sha256)&&Array.isArray(r.permissions)&&r.permissions.length<=6&&r.permissions.every(c=>fsCategories.includes(c as FsCategory)));break;
 case 'root_preview':valid=keys(v,['ticket','path','identity_sha256','ttl_seconds'])&&id(v.ticket)&&str(v.path,240)&&sha(v.identity_sha256)&&v.ttl_seconds===120;break;
 case 'select':valid=keys(v,['reference','path','kind','size'])&&existingRef(v.reference)&&str(v.path,240)&&['directory','file'].includes(String(v.kind))&&integer(v.size);break;
 case 'task_paths':valid=keys(v,['paths'])&&Array.isArray(v.paths)&&v.paths.length<=2&&v.paths.every(p=>str(p,240));break;
 case 'content_stage':valid=keys(v,['content_ticket','content_sha256','utf8_bytes'])&&id(v.content_ticket)&&sha(v.content_sha256)&&integer(v.utf8_bytes,12288);break;
 case 'content':valid=keys(v,['text','content_sha256','utf8_bytes'])&&str(v.text,12288)&&sha(v.content_sha256)&&integer(v.utf8_bytes,12288)&&new TextEncoder().encode(v.text as string).length===v.utf8_bytes;break;
 case 'goal':{const a=v.action;valid=keys(v,['ticket','action','paths','mutation','ttl_seconds'])&&id(v.ticket)&&obj(a)&&keys(a,['task_id','action_id','tool_id','scope','arguments'])&&id(a.task_id)&&id(a.action_id)&&isFs(a.tool_id)&&a.scope==='windows.filesystem.'+fsCategory(a.tool_id)&&fsArguments(a.tool_id,a.arguments)&&Array.isArray(v.paths)&&v.paths.length>=1&&v.paths.length<=2&&v.paths.every(p=>str(p,240))&&typeof v.mutation==='boolean'&&v.ttl_seconds===120;break;}
 }
 if(!valid)throw new TextProcessingError('IPC_CONTRACT_ERROR','Dosya yanıtı doğrulanamadı; otomatik tekrar yapılmadı.');
 return v;
}
export async function fsCall<T>(operation:string,data:Record<string,unknown>={}):Promise<T>{
 try{const v=await invoke('filesystem_request',{request:{operation,...data}});return (operation==='submit'||operation==='task'||operation==='history'?v:decodeFs(v,operation)) as T;}
 catch(e){if(e instanceof TextProcessingError)throw e;if(obj(e)&&typeof e.error_code==='string'&&typeof e.message==='string')throw new TextProcessingError(e.error_code,e.message);throw new TextProcessingError('FS_REQUEST_FAILED','Dosya isteği tamamlanamadı. Otomatik tekrar yapılmadı.');}
}
