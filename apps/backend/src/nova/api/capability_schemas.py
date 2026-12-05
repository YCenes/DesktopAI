"""Strict main-window lifecycle transport; no evidence or prompt input accepted."""
from typing import Annotated,Literal
from pydantic import Field,model_validator
from nova.api.system_schemas import Strict
from nova.api.plan_schemas import Id

Money=Annotated[str,Field(pattern=r'^\d{1,3}\.\d{9}$')]
Hash=Annotated[str,Field(pattern=r'^[a-f0-9]{64}$')]
Stamp=Annotated[str,Field(pattern=r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?\+00:00$')]
class CapabilityStart(Strict):
    operation_id:Id
    authorization_id:Id
class CapabilityAccept(Strict):operation_id:Id
class CapabilityView(Strict):
    status:Literal['unverified','valid','expired','binding_mismatch','provider_disabled','credential_unavailable','pricing_unavailable','budget_unavailable','verification_failed']
    model_id:Annotated[str,Field(max_length=64)]
    requested_provider:Literal['mistral']
    actual_provider:Literal['mistral','mismatch']|None
    binding_sha256:Hash|None
    evidence_binding_sha256:Hash|None
    verified_at:Stamp|None
    expires_at:Stamp|None
    failure_code:Annotated[str,Field(pattern='^[A-Z_]{1,64}$')]|None
    phase:Literal['idle','prepared','running','passed','failed','unknown','accepted']
    operation_id:Id|None
    authorization_id:Id|None
    probe_goal:Literal['CPU ve RAM kullanımımı birlikte göster.']
    estimated_usd:Money|None
    recorded_usd:Money|None
    reservation_state:Literal['not_reserved','uncertain','recorded']
    schema_valid:bool|None
    grounding_valid:bool|None
    accounting_valid:bool|None
    http_status:Annotated[int,Field(ge=100,le=599)]|None
    finish_status:Literal['stop','length','tool_calls','function_call','content_filter','other']|None
    input_tokens:Annotated[int,Field(ge=0,le=2**53-1)]|None
    output_tokens:Annotated[int,Field(ge=0,le=2**53-1)]|None
    latency_ms:Annotated[float,Field(ge=0,le=86400000,allow_inf_nan=False)]|None
    cooldown_seconds:Annotated[int,Field(ge=0,le=86400)]
    inference_count:Annotated[int,Field(ge=0,le=1)]
    @model_validator(mode='after')
    def coherent(self):
        if (self.phase=='idle')!=(self.operation_id is None):raise ValueError('Operation state mismatch')
        if self.authorization_id is not None and self.phase!='prepared':raise ValueError('Authorization state mismatch')
        if (self.verified_at is None)!=(self.expires_at is None):raise ValueError('Time state mismatch')
        if self.phase in ('passed','accepted') and not (self.schema_valid is True and self.grounding_valid is True and self.accounting_valid is True and self.reservation_state=='recorded' and self.inference_count==1 and self.verified_at):raise ValueError('Partial verification cannot pass')
        return self

class InstructionCapabilityView(CapabilityView):
    probe_instructions:Annotated[str,Field(min_length=1,max_length=1024)]
