"""Strict JSON transport; immutable domain plan is revalidated on every view."""
from typing import Annotated,Literal
from pydantic import Field,model_validator,field_validator
from nova.api.system_schemas import Strict,EmptyPayload,DiskPayload,match_arguments
from nova.api.task_schemas import TaskView
from nova.domain.plans import validate_spec

Id=Annotated[str,Field(pattern=r'^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$')]
StepId=Literal['cpu','memory','power','disk','apps','s1','s2','s3','s4']
Tool=Literal['windows.get_cpu_info','windows.get_memory_info','windows.get_power_status','windows.get_disk_usage','windows.list_visible_apps','windows.get_system_info','windows.get_output_volume']
Status=Literal['draft','running','completed','partially_completed','failed','cancelled','unknown']
class PreparePlan(Strict):
    goal:Annotated[str,Field(min_length=1,max_length=500)]
    drive:Annotated[str,Field(pattern='^[A-Z]$')]|None=None
class PlanRevision(Strict):revision:Annotated[int,Field(ge=0,le=2**53-2)]
class Condition(Strict):
    kind:Literal['memory_usage_above']
    source_step_id:StepId
    percent:Annotated[int,Field(ge=0,le=100)]
class StepSpec(Strict):
    step_id:StepId
    tool_id:Tool
    arguments:EmptyPayload|DiskPayload
    depends_on:Annotated[list[StepId],Field(max_length=4)]
    condition:Condition|None
    @model_validator(mode='after')
    def args_match(self):match_arguments(self.tool_id,self.arguments);return self
class PlanSpec(Strict):
    schema_version:Literal[1]
    plan_id:Id
    goal:Annotated[str,Field(min_length=1,max_length=500)]
    template:Literal['system_overview','performance_assessment','memory_condition']
    drive:Annotated[str,Field(pattern='^[A-Z]$')]|None
    threshold:Annotated[int,Field(ge=0,le=100)]|None
    steps:Annotated[list[StepSpec],Field(min_length=1,max_length=4)]
    @field_validator('schema_version',mode='before')
    @classmethod
    def strict_version(cls,v):
        if type(v) is not int:raise ValueError('Integer version required')
        return v
    @model_validator(mode='after')
    def valid(self):validate_spec(self.model_dump());return self
class StepView(Strict):
    step_id:StepId
    status:Literal['pending','running','queued','awaiting_approval','completed','failed','cancelled','skipped','unknown']
    reason:Annotated[str,Field(max_length=64)]|None
    child:TaskView|None
class Provenance(Strict):
    source:Literal['llm']
    model_id:Annotated[str,Field(pattern=r'^[a-zA-Z0-9/_.-]{1,64}$')]
    price_version:Annotated[str,Field(pattern=r'^[a-zA-Z0-9/_.-]{1,64}$')]
    request_id:Id
    policy_version:Literal['read-planner-1']
class DynamicPlanSpec(PlanSpec):
    schema_version:Literal[2]
    template:Literal['dynamic_read']
    provenance:Provenance
class RetainedResult(Strict):
    step_id:StepId
    task_id:Id
    result_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
class RecoveryBinding(Strict):
    root_plan_id:Id
    root_revision:Annotated[int,Field(ge=0,le=2**53-2)]
    root_spec_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    policy_version:Annotated[str,Field(pattern='^[a-zA-Z0-9_.:-]{1,128}$')]
    reason:Literal['permission_restored','transient_read']
    retained:Annotated[list[RetainedResult],Field(max_length=3)]
class RecoveryPlanSpec(PlanSpec):
    schema_version:Literal[3]
    template:Literal['recovery_read']
    recovery:RecoveryBinding
class SkillThreshold(Strict):threshold:Annotated[int,Field(ge=0,le=100)]
SkillInputs=EmptyPayload|DiskPayload|SkillThreshold
class SkillProvenance(Strict):
    skill_id:Annotated[str,Field(pattern=r'^can\.[a-z][a-z0-9_.]{1,60}$')]
    version:Annotated[str,Field(pattern=r'^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$')]
    manifest_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    inputs:SkillInputs
    origin:Literal['builtin']
class SkillPlanSpec(PlanSpec):
    schema_version:Literal[4]
    template:Literal['builtin_skill']
    skill:SkillProvenance
class ImportedProvenance(SkillProvenance):
    skill_id:Annotated[str,Field(pattern=r'^imported\.[a-z][a-z0-9_]{0,23}(?:\.[a-z][a-z0-9_]{0,23})?$')]
    origin:Literal['imported']
    admission_id:Id
    revision:Annotated[int,Field(ge=0,le=2**53-2)]
class ImportedPlanSpec(PlanSpec):
    schema_version:Literal[5]
    template:Literal['imported_skill']
    skill:ImportedProvenance
class InstructionBinding(Strict):
    inputs:EmptyPayload
    skill_id:Annotated[str,Field(pattern=r'^instruction\.[a-z][a-z0-9_]{0,31}$')]
    version:Annotated[str,Field(pattern=r'^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$')]
    manifest_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    origin:Literal['imported_instruction']
    admission_id:Id
    revision:Annotated[int,Field(ge=0,le=2**53-2)]
class InstructionProvenance(Provenance):
    source:Literal['llm_instruction']
    profile:Literal['instruction_read_planner_v1']
    binding_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    goal_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
class InstructionPlanSpec(PlanSpec):
    schema_version:Literal[6]
    template:Literal['instruction_skill']
    skill:InstructionBinding
    provenance:InstructionProvenance
class SkillPrepare(Strict):
    version:Annotated[str,Field(pattern=r'^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$')]
    manifest_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    inputs:SkillInputs
    revision:Annotated[int,Field(ge=0,le=2**53-2)]|None=None
class SkillInputView(Strict):
    name:Literal['drive','threshold']
    kind:Literal['local_drive','ram_threshold']
class SkillToolView(Strict):
    tool_id:Tool
    argument_fields:list[Literal['drive']]
    scope:Literal['windows.system.read','windows.desktop.read','windows.audio.read']
    risk:Literal['low']
    approval_required:Literal[False]
class SkillView(Strict):
    skill_id:Annotated[str,Field(pattern=r'^can\.[a-z][a-z0-9_.]{1,60}$')]
    version:Annotated[str,Field(pattern=r'^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$')]
    manifest_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    display_name:Annotated[str,Field(min_length=1,max_length=80)]
    description:Annotated[str,Field(min_length=1,max_length=400)]
    inputs:Annotated[list[SkillInputView],Field(max_length=1)]
    tools:Annotated[list[SkillToolView],Field(max_length=4)]
    required_scopes:list[Literal['windows.system.read','windows.desktop.read','windows.audio.read']]
    conditional_scopes:list[Literal['windows.system.read','windows.desktop.read','windows.audio.read']]
    available:bool
    unavailable_reason:Literal['TOOL_UNAVAILABLE','TOOL_INCOMPATIBLE']|None
    origin:Literal['builtin']
    presentation_profile:Literal['local_metrics','local_performance']
    privacy_profile:Literal['local_results_only']
    max_steps:Literal[4]
    budget_seconds:Literal[20]
class ImportedDefinitionView(SkillView):
    skill_id:Annotated[str,Field(pattern=r'^imported\.[a-z][a-z0-9_]{0,23}(?:\.[a-z][a-z0-9_]{0,23})?$')]
    origin:Literal['imported']
    description:Annotated[str,Field(max_length=400)]
class ImportedRecordView(ImportedDefinitionView):
    admission_id:Id
    revision:Annotated[int,Field(ge=0,le=2**53-2)]
    enabled:bool
    archived:bool
    source_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    source_name:Annotated[str,Field(pattern=r'^[^\x00-\x1f/\\:]{1,80}$')]
    admitted_at_ms:Annotated[int,Field(ge=0,le=2**53-2)]
class InstructionDefinitionView(ImportedDefinitionView):
    skill_id:Annotated[str,Field(pattern=r'^instruction\.[a-z][a-z0-9_]{0,31}$')]
    origin:Literal['imported_instruction']
    tools:Annotated[list[SkillToolView],Field(max_length=7)]
class InstructionRecordView(ImportedRecordView):
    skill_id:Annotated[str,Field(pattern=r'^instruction\.[a-z][a-z0-9_]{0,31}$')]
    origin:Literal['imported_instruction']
    tools:Annotated[list[SkillToolView],Field(max_length=7)]
class InstructionDetail(Strict):
    skill:InstructionRecordView
    instructions:Annotated[str,Field(min_length=1,max_length=1024)]
class SkillList(Strict):skills:Annotated[list[SkillView|ImportedRecordView|InstructionRecordView],Field(max_length=20)]
class PlanEvent(Strict):
    sequence:Annotated[int,Field(ge=1)]
    kind:Annotated[str,Field(min_length=1,max_length=64)]
    created_at:Annotated[float,Field(ge=0)]
class PlanView(Strict):
    spec:PlanSpec|DynamicPlanSpec|RecoveryPlanSpec|SkillPlanSpec|ImportedPlanSpec|InstructionPlanSpec
    status:Status
    revision:Annotated[int,Field(ge=0,le=2**53-2)]
    cancel_requested:bool
    error_code:Annotated[str,Field(max_length=64)]|None
    steps:Annotated[list[StepView],Field(min_length=1,max_length=4)]
    events:Annotated[list[PlanEvent],Field(max_length=40)]
    summary:Annotated[list[Annotated[str,Field(max_length=2048)]],Field(max_length=12)]
    required_scopes:list[Literal['windows.system.read','windows.desktop.read','windows.audio.read']]
    conditional_scopes:list[Literal['windows.system.read','windows.desktop.read','windows.audio.read']]
    max_steps:Literal[4]
    budget_seconds:Literal[20]
class PlanSummary(Strict):
    plan_id:Id
    goal:Annotated[str,Field(min_length=1,max_length=500)]
    status:Status
    revision:Annotated[int,Field(ge=0,le=2**53-2)]
class PlanList(Strict):plans:Annotated[list[PlanSummary],Field(max_length=20)]

class RecoveryObservation(Strict):
    step_id:StepId
    outcome:Literal['completed','missing','permission_denied','transient_read','terminal_failure','unavailable','cancelled','session_expired','timeout','unknown']
    reason:Annotated[str,Field(min_length=1,max_length=64)]
class RecoveryView(Strict):
    root_plan_id:Id
    root_revision:Annotated[int,Field(ge=0,le=2**53-2)]
    eligible:bool
    reason:Literal['session_expired','unsupported','cancelled','unknown','not_failed','terminal','budget_exhausted','unclassified','busy','permission_required','available']
    status:Literal['available','unavailable','offered','submitted','completed','partially_completed','failed','cancelled','unknown','expired','invalidated']
    assessment:Literal['satisfied','partial','blocked','indeterminate']
    observations:Annotated[list[RecoveryObservation],Field(min_length=1,max_length=4)]
    freshness:Annotated[list['RecoveryFreshness'],Field(min_length=1,max_length=4)]
    proposal:RecoveryPlanSpec|None
    expires_at_utc_ms:Annotated[int,Field(ge=0)]|None
    remaining_active_ms:Annotated[int,Field(ge=0,le=20000)]
    dispatches:Annotated[int,Field(ge=0,le=8)]
    continuation:PlanView|None
    @model_validator(mode='after')
    def links(self):
        if self.eligible!=(self.status=='available'):raise ValueError('Recovery eligibility mismatch')
        if (self.proposal is None)!=(self.expires_at_utc_ms is None):raise ValueError('Recovery expiry mismatch')
        if self.proposal and (self.proposal.recovery.root_plan_id!=self.root_plan_id or self.proposal.recovery.root_revision!=self.root_revision):raise ValueError('Recovery source mismatch')
        if self.continuation and (self.proposal is None or self.continuation.spec.model_dump()!=self.proposal.model_dump()):raise ValueError('Recovery continuation mismatch')
        return self

class RecoveryFreshness(Strict):
    step_id:StepId
    age_ms:Annotated[int,Field(ge=0,le=2**53-2)]|None
    fresh:bool
RecoveryView.model_rebuild()

class PlannerSettings(Strict):enabled:bool
class PlannerGoal(Strict):goal:Annotated[str,Field(min_length=1,max_length=500)]
class PlannerStart(PlannerGoal):
    ticket:Id
    request_id:Id
class PlannerView(Strict):
    enabled:bool
    status:Literal['idle','eligible','running','ready','clarification','unsupported','failed','cancelled']
    goal:Annotated[str,Field(min_length=1,max_length=500)]|None
    ticket:Id|None
    request_id:Id|None
    reply:Annotated[str,Field(max_length=1024)]|None
    plan:PlanView|None
    estimated_usd:Annotated[str,Field(pattern=r'^\d+(\.\d{1,9})?$')]|None
    actual_usd:Annotated[str,Field(pattern=r'^\d+(\.\d{1,9})?$')]|None
    usage_known:bool
    block_code:Annotated[str,Field(pattern=r'^[A-Z_]{1,64}$')]|None
    @model_validator(mode='after')
    def correlated(self):
        if (self.status=='ready')!=(self.plan is not None) or (self.status=='eligible')!=(self.ticket is not None):raise ValueError('Planner state mismatch')
        if self.status in ('eligible','running','ready') and self.goal is None:raise ValueError('Missing planner goal')
        if self.status in ('running','ready') and self.request_id is None:raise ValueError('Missing planner request')
        if self.plan is not None and (self.plan.spec.schema_version not in (2,6) or self.plan.spec.goal!=self.goal or self.plan.spec.provenance.request_id!=self.request_id):raise ValueError('Planner correlation mismatch')
        return self

class InstructionContext(Strict):
    skill_id:Annotated[str,Field(pattern=r'^instruction\.[a-z][a-z0-9_]{0,31}$')]
    version:Annotated[str,Field(pattern=r'^(?:0|[1-9][0-9]{0,2})\.(?:0|[1-9][0-9]{0,2})\.(?:0|[1-9][0-9]{0,2})$')]
    manifest_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    admission_id:Id
    revision:Annotated[int,Field(ge=0,le=2**53-2)]
    instructions:Annotated[str,Field(min_length=1,max_length=1024)]
    model_id:Annotated[str,Field(pattern=r'^[a-zA-Z0-9/_.-]{1,64}$')]
    requested_provider:Literal['mistral']
    binding_sha256:Annotated[str,Field(pattern='^[a-f0-9]{64}$')]|None
class InstructionPlannerView(PlannerView):
    instruction:InstructionContext
    @model_validator(mode='after')
    def snapshot_match(self):
        if self.plan and (self.plan.spec.schema_version!=6 or any(getattr(self.plan.spec.skill,k)!=getattr(self.instruction,k) for k in ('skill_id','version','manifest_sha256','admission_id','revision'))):raise ValueError('Instruction correlation mismatch')
        return self
class InstructionInspect(PlannerGoal):
    skill_id:Annotated[str,Field(pattern=r'^instruction\.[a-z][a-z0-9_]{0,31}$')]
    revision:Annotated[int,Field(ge=0,le=2**53-2)]
