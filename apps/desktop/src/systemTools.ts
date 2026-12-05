export const systemScopes={
 'windows.get_cpu_info':'windows.system.read','windows.get_memory_info':'windows.system.read','windows.get_power_status':'windows.system.read','windows.get_disk_usage':'windows.system.read','windows.get_system_info':'windows.system.read',
 'windows.get_output_volume':'windows.audio.read','windows.set_output_volume':'windows.audio.control','windows.set_output_mute':'windows.audio.control','windows.list_visible_apps':'windows.desktop.read',
} as const;
export type SystemTool=keyof typeof systemScopes;
type Args<K>=K extends 'windows.get_disk_usage'?{drive:string}:K extends 'windows.set_output_volume'?{percent:number}:K extends 'windows.set_output_mute'?{muted:boolean}:Record<string,never>;
export type SystemProposal={[K in SystemTool]:{tool_id:K;arguments:Args<K>}}[SystemTool];
export type SystemAction=SystemProposal&{scope:typeof systemScopes[SystemTool]};
export const isSystemTool=(v:unknown):v is SystemTool=>typeof v==='string'&&Object.hasOwn(systemScopes,v);
export const isSystemRead=(v:unknown)=>isSystemTool(v)&&systemScopes[v]!=='windows.audio.control';
const object=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const exact=(v:Record<string,unknown>,fields:string[])=>Object.keys(v).sort().join()===fields.sort().join();
const number=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)&&v>=0&&v<=Number.MAX_SAFE_INTEGER;
const integer=(v:unknown)=>number(v)&&Number.isInteger(v);
const percent=(v:unknown)=>number(v)&&Number(v)<=100;
const hash=(v:unknown)=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const nullable=(v:unknown,check:(v:unknown)=>boolean)=>v===null||check(v);
export function validSystemAction(tool:unknown,args:unknown,scope:unknown){
 if(!isSystemTool(tool)||scope!==systemScopes[tool]||!object(args))return false;
 if(tool==='windows.get_disk_usage')return exact(args,['drive'])&&typeof args.drive==='string'&&/^[A-Z]$/.test(args.drive);
 if(tool==='windows.set_output_volume')return exact(args,['percent'])&&integer(args.percent)&&Number(args.percent)<=100;
 if(tool==='windows.set_output_mute')return exact(args,['muted'])&&typeof args.muted==='boolean';
 return exact(args,[]);
}
export type SystemData=
 {kind:'cpu';architecture:string;logical_processors:number;physical_cores:number|null;utilization_percent:number|null;sample_ms:number;coverage:'machine'|'unsupported'}|
 {kind:'memory';total_bytes:number;available_bytes:number;used_bytes:number;utilization_percent:number}|
 {kind:'power';battery_present:boolean|null;ac_online:boolean|null;charging:boolean|null;percent:number|null;remaining_seconds:number|null}|
 {kind:'disk';drive:string;caller_capacity_bytes:number;volume_free_bytes:number;available_to_user_bytes:number}|
 {kind:'system';os_major:number;os_minor:number;os_build:number;architecture:string;logical_processors:number;physical_cores:number|null;physical_ram_bytes:number}|
 {kind:'audio';endpoint_ref:string;role:'multimedia';percent:number;muted:boolean}|
 {kind:'audio_mutation';endpoint_ref:string;role:'multimedia';before_percent:number;before_muted:boolean;percent:number;muted:boolean;write_verified:boolean}|
 {kind:'apps';apps:{observed_name:string}[];skipped_count:number;truncated:boolean};
export interface SystemDetails{completion:'system_snapshot';observed_at_utc_ms:number;duration_ms:number;availability:'available'|'partial'|'unavailable';reason_code:string|null;data:SystemData}
export function validSystemDetails(value:unknown):value is SystemDetails {
 if(!object(value)||!exact(value,['completion','observed_at_utc_ms','duration_ms','availability','reason_code','data'])||value.completion!=='system_snapshot'||!integer(value.observed_at_utc_ms)||!number(value.duration_ms)||!['available','partial','unavailable'].includes(String(value.availability))||!nullable(value.reason_code,v=>typeof v==='string'&&v.length>0&&v.length<=64)||!object(value.data))return false;
 const d=value.data;const bool=(v:unknown)=>typeof v==='boolean';const arch=(v:unknown)=>typeof v==='string'&&v.length>0&&v.length<=32;
 const shape=(fields:string[])=>exact(d,['kind',...fields]);
 switch(d.kind){
 case 'cpu':return shape(['architecture','logical_processors','physical_cores','utilization_percent','sample_ms','coverage'])&&arch(d.architecture)&&integer(d.logical_processors)&&Number(d.logical_processors)>0&&nullable(d.physical_cores,integer)&&nullable(d.utilization_percent,percent)&&number(d.sample_ms)&&['machine','unsupported'].includes(String(d.coverage));
 case 'memory':return shape(['total_bytes','available_bytes','used_bytes','utilization_percent'])&&[d.total_bytes,d.available_bytes,d.used_bytes].every(integer)&&Number(d.total_bytes)>0&&Number(d.available_bytes)<=Number(d.total_bytes)&&d.used_bytes===Number(d.total_bytes)-Number(d.available_bytes)&&percent(d.utilization_percent);
 case 'power':return shape(['battery_present','ac_online','charging','percent','remaining_seconds'])&&[d.battery_present,d.ac_online,d.charging].every(v=>nullable(v,bool))&&nullable(d.percent,v=>integer(v)&&percent(v))&&nullable(d.remaining_seconds,integer);
 case 'disk':return shape(['drive','caller_capacity_bytes','volume_free_bytes','available_to_user_bytes'])&&typeof d.drive==='string'&&/^[A-Z]$/.test(d.drive)&&[d.caller_capacity_bytes,d.volume_free_bytes,d.available_to_user_bytes].every(integer)&&Number(d.available_to_user_bytes)<=Number(d.caller_capacity_bytes);
 case 'system':return shape(['os_major','os_minor','os_build','architecture','logical_processors','physical_cores','physical_ram_bytes'])&&[d.os_major,d.os_minor,d.os_build,d.logical_processors,d.physical_ram_bytes].every(integer)&&arch(d.architecture)&&Number(d.logical_processors)>0&&nullable(d.physical_cores,integer);
 case 'audio':return shape(['endpoint_ref','role','percent','muted'])&&hash(d.endpoint_ref)&&d.role==='multimedia'&&percent(d.percent)&&bool(d.muted);
 case 'audio_mutation':return shape(['endpoint_ref','role','before_percent','before_muted','percent','muted','write_verified'])&&hash(d.endpoint_ref)&&d.role==='multimedia'&&percent(d.percent)&&percent(d.before_percent)&&bool(d.before_muted)&&bool(d.muted)&&d.write_verified===true;
 case 'apps':return shape(['apps','skipped_count','truncated'])&&integer(d.skipped_count)&&bool(d.truncated)&&Array.isArray(d.apps)&&d.apps.length<=64&&d.apps.every(a=>object(a)&&exact(a,['observed_name'])&&typeof a.observed_name==='string'&&a.observed_name.length>0&&Array.from(a.observed_name).length<=64&&!/[\\/:\p{Cc}]/u.test(a.observed_name));
 default:return false;
 }
}
export const systemLabels:Record<SystemTool,string>={
 'windows.get_cpu_info':'İşlemci kullanımı','windows.get_memory_info':'RAM durumu','windows.get_power_status':'Pil ve güç','windows.get_disk_usage':'Sürücü alanı','windows.get_system_info':'Sistem özellikleri','windows.get_output_volume':'Sistem çıkış sesi','windows.set_output_volume':'Sistem sesini ayarla','windows.set_output_mute':'Sistem sessizlik durumu','windows.list_visible_apps':'Görünen uygulama adları',
};
export const systemResultKinds:Record<SystemTool,SystemData['kind']>={
 'windows.get_cpu_info':'cpu','windows.get_memory_info':'memory','windows.get_power_status':'power','windows.get_disk_usage':'disk','windows.get_system_info':'system','windows.get_output_volume':'audio','windows.set_output_volume':'audio_mutation','windows.set_output_mute':'audio_mutation','windows.list_visible_apps':'apps',
};
