"""Local capability policy; never a tool permission or user execution consent."""
from nova.domain.planner_capability import binding,digest
from nova.domain.planning import catalog,GROUNDING_VERSION,READ_TOOLS

POLICY='capability-lifecycle-1'
MODEL='mistral/mistral-small'
PROVIDER='mistral'
STATUSES=('unverified','valid','expired','binding_mismatch','provider_disabled','credential_unavailable','pricing_unavailable','budget_unavailable','verification_failed')

def configuration(request,settings,registry,usage_policy):
    tools=[]
    for name in sorted(READ_TOOLS):
        t=registry.resolve(name)
        tools.append(dict(tool_id=t.tool_id,arguments=t.argument_schema,scopes=t.allowed_scopes,risk=t.risk,side_effect=t.side_effect,simulated=t.simulated))
    return dict(policy=POLICY,planner=binding(request),eligibility_policy=GROUNDING_VERSION,usage_policy=usage_policy,
        tool_contract_sha256=digest(dict(catalog=catalog(registry),tools=tools)),
        pricing=dict(version=request.model.price_version,input=str(request.model.input_usd_per_million),output=str(request.model.output_usd_per_million)),
        settings={k:settings[k] for k in ('enabled','model','monthly','per_task')})
