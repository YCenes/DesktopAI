import policy from '../../../contracts/mcp_can_help.json';
export type McpName='search_topics'|'get_topic';
export type McpToolId=`mcp.can_help.${McpName}`;
export type McpParameters={category:'all'|'memory'|'storage'|'power';limit:number}|{topic_id:'memory_basics'|'storage_basics'|'power_basics'};
export interface McpArguments {server_admission_id:string;tool_admission_id:string;connection_epoch:string;revision:number;config_sha256:string;contract_sha256:string;parameters:McpParameters}
export type McpAction={tool_id:McpToolId;arguments:McpArguments;scope:'mcp.can_help.read'};
export interface McpDetails {completion:'mcp_result';server_id:'can_help';tool_id:McpToolId;contract_sha256:string;data:{ids:string[];data_origin:'demo'}|{topic_id:string;title:string;advice:string;data_origin:'demo'}}
export const obj=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
export const exact=(v:Record<string,unknown>,a:string[])=>Object.keys(v).sort().join() === [...a].sort().join();
export const hash=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
export const id=(v:unknown):v is string=>typeof v==='string'&&/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(v);
export const revision=(v:unknown):v is number=>Number.isSafeInteger(v)&&Number(v)>=0&&Number(v)<=Number.MAX_SAFE_INTEGER-1;
export const text=(v:unknown,n:number):v is string=>typeof v==='string'&&Array.from(v).length>0&&Array.from(v).length<=n&&!/[\p{Cc}\p{Cf}\p{Cs}]/u.test(v);
export const names:McpName[]=['search_topics','get_topic'];
export const topics=['memory_basics','storage_basics','power_basics'];
export const isMcp=(v:unknown):v is McpToolId=>typeof v==='string'&&names.some(n=>v==='mcp.can_help.'+n);
export const nameOf=(v:McpToolId)=>v.split('.')[2] as McpName;
export const schema=(n:McpName)=>policy[n];
export function same(a:unknown,b:unknown):boolean {if(obj(a)&&obj(b))return exact(a,Object.keys(b))&&Object.keys(a).every(k=>same(a[k],b[k]));if(Array.isArray(a)&&Array.isArray(b))return a.length===b.length&&a.every((x,i)=>same(x,b[i]));return a===b;}
export function parameters(n:McpName,v:unknown):v is McpParameters {return obj(v)&&(n==='search_topics'?exact(v,['category','limit'])&&['all','memory','storage','power'].includes(String(v.category))&&Number.isInteger(v.limit)&&Number(v.limit)>=1&&Number(v.limit)<=3:exact(v,['topic_id'])&&topics.includes(String(v.topic_id)));}
export function argumentsValid(t:McpToolId,v:unknown):v is McpArguments {return obj(v)&&exact(v,['server_admission_id','tool_admission_id','connection_epoch','revision','config_sha256','contract_sha256','parameters'])&&[v.server_admission_id,v.tool_admission_id,v.connection_epoch].every(id)&&revision(v.revision)&&hash(v.config_sha256)&&v.contract_sha256===schema(nameOf(t)).contract_sha256&&parameters(nameOf(t),v.parameters);}
export function detailsValid(v:unknown):v is McpDetails {if(!obj(v)||!exact(v,['completion','server_id','tool_id','contract_sha256','data'])||v.completion!=='mcp_result'||v.server_id!=='can_help'||!isMcp(v.tool_id)||v.contract_sha256!==schema(nameOf(v.tool_id)).contract_sha256||!obj(v.data))return false;const d=v.data;if(d.data_origin!=='demo')return false;return nameOf(v.tool_id)==='search_topics'?exact(d,['ids','data_origin'])&&Array.isArray(d.ids)&&d.ids.length<=3&&new Set(d.ids).size===d.ids.length&&d.ids.every(x=>topics.includes(String(x))):exact(d,['topic_id','title','advice','data_origin'])&&topics.includes(String(d.topic_id))&&text(d.title,80)&&text(d.advice,1024);}
