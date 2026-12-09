import {obj,exact,id,hash,revision} from './mcpContracts';
import profile from '../../../contracts/mcp_github.json';
export const githubNames=['get_file_contents','list_issues','list_pull_requests'] as const;
export type GithubName=typeof githubNames[number];
export type GithubToolId=`mcp.github.${GithubName}`;
export interface GithubArguments {profile_sha256:string;credential_revision:number;server_admission_id:string;tool_admission_id:string;connection_epoch:string;revision:number;contract_sha256:string;parameters:Record<string,unknown>}
export type GithubAction={tool_id:GithubToolId;arguments:GithubArguments;scope:'mcp.github.read'};
export interface GithubDetails {completion:'mcp_remote_result';profile_id:'github_remote_read_v1';tool_id:GithubToolId;contract_sha256:string;repository:string;data:{kind:'file';path:string;reference:string;text:string;completeness:'complete'}|{kind:'issues'|'pull_requests';items:Record<string,unknown>[];total:number|null;has_next:boolean|null;page:1;per_page:number;completeness:'page_only'}}
export const isGithub=(v:unknown):v is GithubToolId=>typeof v==='string'&&githubNames.some(n=>v==='mcp.github.'+n);
const text=(v:unknown,n:number):v is string=>typeof v==='string'&&v.length>0&&Array.from(v).length<=n&&!/[\p{Cc}\p{Cf}]/u.test(v);
export function githubParameters(n:GithubName,v:unknown,canonical=false):v is Record<string,unknown>{
 if(!obj(v)||typeof v.owner!=='string'||!/^[A-Za-z0-9][A-Za-z0-9-]{0,38}$/.test(v.owner)||typeof v.repo!=='string'||!/^[A-Za-z0-9_.-]{1,100}$/.test(v.repo)||['.','..'].includes(v.repo))return false;
 if(n==='get_file_contents'){
  const ref=Object.hasOwn(v,'ref')?'ref':'sha';
  return exact(v,['owner','repo','path',ref])&&text(v.path,240)&&!/[\\:%]/.test(v.path)&&v.path.split('/').every(p=>!['','.','..'].includes(p)&&! /^(\.env(?:\..*)?|id_rsa|id_ed25519|credentials|.*\.pem)$/i.test(p))&&typeof v[ref]==='string'&&(ref==='sha'?/^(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})$/.test(v[ref] as string):/^(refs\/(heads|tags)\/[A-Za-z0-9_./-]+)$/.test(v[ref] as string)&&(v[ref] as string).length<=160&&!(v[ref] as string).includes('..')&&!/\/$|\.lock$|\.$/.test(v[ref] as string));
 }
 const fields=n==='list_issues'?['number','title','state','updated_at']:['number','title','state','draft','html_url'];
 return exact(v,['owner','repo','state','perPage',...(canonical?['fields',...(n==='list_pull_requests'?['page']:[])]:[])])&&Number.isSafeInteger(v.perPage)&&Number(v.perPage)>=1&&Number(v.perPage)<=10&&(n==='list_issues'?['OPEN','CLOSED']:['open','closed','all']).includes(String(v.state))&&(!canonical||JSON.stringify(v.fields)===JSON.stringify(fields)&&(n!=='list_pull_requests'||v.page===1));
}
export function githubArguments(t:unknown,v:unknown):v is GithubArguments{return isGithub(t)&&obj(v)&&exact(v,['profile_sha256','credential_revision','server_admission_id','tool_admission_id','connection_epoch','revision','contract_sha256','parameters'])&&v.profile_sha256===profile.profile_sha256&&hash(v.contract_sha256)&&revision(v.credential_revision)&&revision(v.revision)&&id(v.server_admission_id)&&id(v.tool_admission_id)&&id(v.connection_epoch)&&githubParameters(t.split('.')[2] as GithubName,v.parameters,true);}
export function githubDetails(v:unknown):v is GithubDetails{
 if(!obj(v)||!exact(v,['completion','profile_id','tool_id','contract_sha256','repository','data'])||v.completion!=='mcp_remote_result'||v.profile_id!=='github_remote_read_v1'||!isGithub(v.tool_id)||!hash(v.contract_sha256)||!text(v.repository,140)||v.repository.split('/').length!==2||!obj(v.data)||new TextEncoder().encode(JSON.stringify(v)).length>16384)return false;
 const d=v.data;
 if(v.tool_id==='mcp.github.get_file_contents')return exact(d,['kind','path','reference','text','completeness'])&&d.kind==='file'&&d.completeness==='complete'&&text(d.path,240)&&text(d.reference,160)&&typeof d.text==='string'&&new TextEncoder().encode(d.text).length<=12288&&!d.text.includes('\0');
 if(!exact(d,['kind','items','total','has_next','page','per_page','completeness'])||d.kind!==(v.tool_id==='mcp.github.list_issues'?'issues':'pull_requests')||d.completeness!=='page_only'||d.page!==1||!Number.isSafeInteger(d.per_page)||Number(d.per_page)<1||Number(d.per_page)>10||!Array.isArray(d.items)||d.items.length>Number(d.per_page)||!(d.total===null||revision(d.total)&&d.total>=d.items.length)||!(d.has_next===null||typeof d.has_next==='boolean'))return false;
 const allowed=v.tool_id==='mcp.github.list_issues'?['number','title','state','updated_at']:['number','title','state','draft','html_url'];
 return d.items.every(r=>obj(r)&&Object.keys(r).every(k=>allowed.includes(k))&&revision(r.number)&&r.number>0&&text(r.title,512)&&['OPEN','CLOSED','open','closed'].includes(String(r.state))&&(!Object.hasOwn(r,'draft')||typeof r.draft==='boolean')&&['updated_at','html_url'].every(k=>!Object.hasOwn(r,k)||text(r[k],512)));
}
export function boundedGithub(v:unknown):boolean{
 let nodes=0;
 function visit(x:unknown,d:number,path:(string|number)[],schema=false):boolean{
  // Only discovered tool definitions get the 64-container policy. The management
  // envelope, diagnostics and other metadata keep the existing depth20 bound.
  const root=path.length===3&&path[0]==='tools'&&typeof path[1]==='number'&&path[2]==='schema';
  if(root){d=0;schema=true;}
  const container=Array.isArray(x)||obj(x);
  if(++nodes>32768||(schema?d+Number(container)>64:d>20))return false;
  if(Array.isArray(x))return x.every((v,i)=>visit(v,d+1,[...path,i],schema));
  if(obj(x))return Object.keys(x).every(k=>k.length<=128&&visit(x[k],d+1,[...path,k],schema));
  return x===null||typeof x==='boolean'||typeof x==='string'||typeof x==='number'&&Number.isFinite(x);
 }
 return visit(v,0,[])&&new TextEncoder().encode(JSON.stringify(v)).length<=262144;
}
