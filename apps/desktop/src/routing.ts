import {validAction,type ActionRequest} from './tasks';
import {TextProcessingError} from './text';
import {type SystemProposal,isSystemTool,systemScopes} from './systemTools';
type Base={schema_version:1;source:'rule'|'model'};
export type ToolRoute=Base&{kind:'tool_request'}&(
  {tool_id:'windows.open_app';arguments:{app_id:'windows.notepad'|'windows.explorer'|'windows.edge'|'windows.vscode'}}|
  {tool_id:'windows.search_files';arguments:{root_id:string;query:string}}|
  {tool_id:'windows.web_search';arguments:{query:string}} | SystemProposal
);
export type RoutingDecision=ToolRoute|Base&(
  {kind:'plan_proposal';template:'system_overview'|'performance_assessment'|'memory_condition'|'power_audio_snapshot';drive:null;threshold:number|null}|{kind:'local_answer';intent:'greeting'|'arithmetic'}|{kind:'conversation'}|
  {kind:'clarification';reason:'missing_argument'|'ambiguous_target'|'root_selection'|'multiple_intents'|'unresolved_reference';missing_fields:('app'|'query'|'root'|'request')[]}|
  {kind:'unsupported';reason:'unsupported_target'|'unsupported_capability'}
);
export interface TaskProposal {id:string;text:string;route:ToolRoute}
const object=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const exact=(v:Record<string,unknown>,fields:string[])=>Object.keys(v).sort().join()===fields.sort().join();
function fail():never{throw new TextProcessingError('IPC_CONTRACT_ERROR','Yönlendirme yanıtı doğrulanamadı. Görev oluşturulmadı.');}
export function proposalAction(route:ToolRoute,task_id:string,action_id:string):ActionRequest {
  const scope=isSystemTool(route.tool_id)?systemScopes[route.tool_id]:route.tool_id==='windows.open_app'?'windows.apps':route.tool_id==='windows.search_files'?'windows.files':'windows.web';
  const action={task_id,action_id,tool_id:route.tool_id,arguments:route.arguments,scope};
  if(!validAction(action))return fail();
  return action;
}
export function decodeRouting(v:unknown):RoutingDecision {
  if(!object(v)||v.schema_version!==1||!['rule','model'].includes(String(v.source)))return fail();
  const common=['schema_version','source','kind'];
  switch(v.kind){
    case 'plan_proposal':
      if(!exact(v,[...common,'template','drive','threshold'])||v.source!=='rule'||v.drive!==null||!['system_overview','performance_assessment','memory_condition','power_audio_snapshot'].includes(String(v.template))||(v.template==='memory_condition'?!(typeof v.threshold==='number'&&Number.isInteger(v.threshold)&&v.threshold>=0&&v.threshold<=100):v.threshold!==null))return fail();break;
    case 'local_answer':if(!exact(v,[...common,'intent'])||v.source!=='rule'||!['greeting','arithmetic'].includes(String(v.intent)))return fail();break;
    case 'conversation':if(!exact(v,common))return fail();break;
    case 'unsupported':if(!exact(v,[...common,'reason'])||!['unsupported_target','unsupported_capability'].includes(String(v.reason)))return fail();break;
    case 'clarification':
      if(!exact(v,[...common,'reason','missing_fields'])||!['missing_argument','ambiguous_target','root_selection','multiple_intents','unresolved_reference'].includes(String(v.reason))||!Array.isArray(v.missing_fields)||v.missing_fields.length<1||v.missing_fields.length>4||v.missing_fields.some(f=>typeof f!=='string'||!['app','query','root','request'].includes(f))||new Set(v.missing_fields).size!==v.missing_fields.length)return fail();break;
    case 'tool_request':
      if(!exact(v,[...common,'tool_id','arguments'])||!['windows.open_app','windows.search_files','windows.web_search'].includes(String(v.tool_id))&&!isSystemTool(v.tool_id)||isSystemTool(v.tool_id)&&v.source!=='rule')return fail();
      if(v.tool_id==='windows.search_files'&&(!object(v.arguments)||typeof v.arguments.query!=='string'||!v.arguments.query.trim()||/[^\p{L}\p{N} ._-]/u.test(v.arguments.query)))return fail();
      proposalAction(v as unknown as ToolRoute,'00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000002');break;
    default:return fail();
  }
  return v as unknown as RoutingDecision;
}
