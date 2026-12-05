import {TaskDetails} from './WindowsTaskHistory';
import {systemLabels,type SystemTool} from './systemTools';
import type {PlanSpec,PlanView} from './plans';
import {StatusBadge} from './ui';
const labels:Record<string,string>={pending:'Bekliyor',queued:'Sırada',running:'Çalışıyor',awaiting_approval:'Onay bekliyor',completed:'Tamamlandı',failed:'Başarısız',cancelled:'İptal edildi',skipped:'Atlandı',unknown:'Sonuç belirsiz'};
const reasons:Record<string,string>={condition_false:'RAM koşulu sağlanmadı',plan_stopped:'Plan durduğu için yürütülmedi',PLAN_MEASUREMENT_UNAVAILABLE:'Gerekli ölçüm kullanılamıyor'};
export function PlanStep({spec,step,index}:{spec:PlanSpec['steps'][number];step:PlanView['steps'][number];index:number}){
  return <li className={`plan-step status-${step.status}`}>
    <header><span className="step-number">{index+1}</span><strong>{systemLabels[spec.tool_id as SystemTool]}</strong><StatusBadge tone={step.status}>{labels[step.status]}</StatusBadge></header>
    {spec.condition&&<p className="condition-note">Yalnız RAM kullanımı %{spec.condition.percent} değerinden büyükse.</p>}
    {step.reason&&<p>{reasons[step.reason]??step.reason}</p>}
    <details className="technical-details"><summary>Teknik adım bilgisi</summary><p>{spec.tool_id}</p><pre>{JSON.stringify(spec.arguments,null,2)}</pre><p>Bağımlılıklar: {spec.depends_on.join(', ')||'Yok'}</p></details>
    {step.child&&<details><summary>Alt görev ayrıntısı</summary><TaskDetails task={step.child} canNavigate={false} onApproval={()=>{}}/></details>}
  </li>;
}
