from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator


class VoiceCommand(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    operation: Literal['start', 'stop', 'cancel', 'interrupt', 'test', 'confirm']
    session_id: str = Field(pattern=r'^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$')
    text: str | None = Field(default=None,max_length=1024)
    @model_validator(mode='after')
    def check_text(self):
        if (self.operation=='confirm')!=(self.text is not None):raise ValueError('Metin yalnızca açık onay işleminde gerekir.')
        return self


class VoiceVolume(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    volume: float = Field(ge=0, le=1, allow_inf_nan=False)


class VoiceMemoryRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['normal','experimental_low_memory']


class VoiceMemoryCleanup(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    status: Literal['recycled','no_worker','failed','busy','stale','in_use','disabled']
    exit_code: int | None
    forced: bool | None
    ack: bool | None
    duration_ms: float | None = Field(ge=0,allow_inf_nan=False)


class VoiceMemoryView(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['normal','experimental_low_memory']
    busy: bool
    cleanup_active: bool
    error_code: str | None = Field(max_length=64)
    last_cleanup: VoiceMemoryCleanup | None


from nova.api.routing_schemas import RoutingView


class VoiceView(BaseModel):
    model_config = ConfigDict(extra='forbid')
    session_id: str | None
    state: Literal['idle', 'listening', 'transcribing', 'reviewing', 'processing', 'speaking', 'error', 'cancelled']
    microphone_active: bool
    transcript: str = Field(max_length=1024)
    reply: str = Field(max_length=4096)
    error_code: str | None
    message: str | None
    volume: float
    max_seconds: int
    metrics: dict[str, float]
    routing: RoutingView | None


class VoiceOutputRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    device_id: int | None = Field(ge=0, le=1024)


class OutputDevice(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: int = Field(ge=0, le=1024)
    name: str = Field(max_length=128)
    host_api: str = Field(max_length=64)


class VoiceOutputView(BaseModel):
    model_config = ConfigDict(extra='forbid')
    selected_id: int | None
    effective_id: int | None
    devices: list[OutputDevice] = Field(max_length=32)
    error_code: str | None
