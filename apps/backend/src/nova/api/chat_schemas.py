from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictStr, model_validator
from nova.api.text_schemas import ActionResponse
from nova.api.routing_schemas import RoutingView


class CloudSettingsRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    enabled: bool
    routing_fallback: bool = False
    model_id: StrictStr=Field(max_length=96)
    monthly_usd: StrictStr=Field(pattern=r'^(?:0|[1-9][0-9]{0,2})(?:\.[0-9]{1,9})?$')
    per_task_usd: StrictStr=Field(pattern=r'^(?:0|[1-9][0-9]{0,2})(?:\.[0-9]{1,9})?$')


class ChatRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id: StrictStr=Field(pattern=r'^[a-f0-9-]{36}$')
    text: StrictStr=Field(max_length=1024)


class ChatView(BaseModel):
    model_config=ConfigDict(extra='forbid')
    request_id: str
    status: Literal['running','succeeded','failed','cancelled']
    source: Literal['local','offline','cloud','fake']
    reply: str=Field(min_length=1,max_length=4096)
    intent: Literal['greeting','arithmetic','action_request','general_chat','unknown']
    action: ActionResponse | None
    external_calls: Literal[0,1]
    error_code: str | None
    estimated_usd: str | None
    actual_usd: str | None
    usage_known: bool
    routing: RoutingView | None

    @model_validator(mode='after')
    def route_provenance(self):
        if self.routing is not None and (self.status!='succeeded' or (self.routing.source=='model' and self.source not in ('cloud','fake'))):
            raise ValueError('Invalid routing provenance/state')
        return self


class ModelView(BaseModel):
    model_config=ConfigDict(extra='forbid')
    model_id: str
    input_usd_per_million: str
    output_usd_per_million: str
    price_version: str


class UsageView(BaseModel):
    model_config=ConfigDict(extra='forbid')
    month: str
    monthly_usd: str
    per_task_usd: str
    recorded_usd: str
    reserved_usd: str
    remaining_usd: str
    last_estimate_usd: str | None
    last_actual_usd: str | None
    last_input_tokens: int | None
    last_output_tokens: int | None
    requests: int
    blocked: bool


class CloudStateView(BaseModel):
    model_config=ConfigDict(extra='forbid')
    provider: Literal['fake','vercel']
    credential_ready: bool
    enabled: bool
    available: bool
    reason: str | None
    model_id: str
    models: list[ModelView]
    usage: UsageView
    simulated: bool
    routing_fallback: bool
