import type {ToolRoute} from './routing';
import {applicationNames} from './applicationPermissions';
import {isSystemTool,systemLabels} from './systemTools';
export function proposalTitle(route:ToolRoute):string{
  if(isSystemTool(route.tool_id))return systemLabels[route.tool_id];
  if(route.tool_id==='windows.open_app')return `${applicationNames[route.arguments.app_id]} uygulamasını aç`;
  if(route.tool_id==='windows.search_files')return `Dosya ara: ${route.arguments.query}`;
  if(route.tool_id==='windows.web_search')return `Web araması: ${route.arguments.query}`;
  return route.tool_id;
}
export function ProposalSummary({route,prepared=false}:{route:ToolRoute;prepared?:boolean}){
  return <div className="proposal-summary"><strong>{proposalTitle(route)}</strong><p>Henüz görev oluşturulmadı. İzin kontrolü ve gereken ayrı ekran onayı korunur.</p><details className="technical-details"><summary>Araç ve kanonik argümanlar</summary><p>{prepared?'Öneri:':'Araç:'} {route.tool_id}</p><p>Kanonik argümanlar: {JSON.stringify(route.arguments)}</p></details></div>;
}
