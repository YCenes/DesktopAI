from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from nova.api.calibration_schemas import Calibration


class WakeRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    operation: Literal['enable','disable','heartbeat','capture']
    indicator: bool = False
    event_id: str | None = Field(default=None,pattern=r'^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$')
    session_id: str | None = Field(default=None,pattern=r'^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$')

    @model_validator(mode='after')
    def fields_for_operation(self):
        if (self.operation=='capture') != (self.event_id is not None and self.session_id is not None):
            raise ValueError('Capture için iki kimlik zorunlu.')
        if self.operation!='capture' and (self.event_id is not None or self.session_id is not None):
            raise ValueError('Kimlik bu işlemde kabul edilmez.')
        if (self.operation=='enable' and not self.indicator) or (self.operation in ('disable','capture') and self.indicator):
            raise ValueError('Enable görünür tray doğrulaması gerektirir.')
        return self


class WakeCleanup(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    exit_code: int | None
    forced: bool
    shutdown_ack: bool
    successful: bool


class MemoryObservation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    utc_ms: int = Field(ge=0)
    available_mib: float = Field(ge=0,allow_inf_nan=False)
    wake_state: str = Field(max_length=32,pattern=r'^[A-Z_]+$')
    voice_state: str = Field(max_length=16,pattern=r'^[a-z]+$')


class MemoryResources(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    sampled_utc_ms: int = Field(ge=0)
    scope: Literal['desktop_tree','backend_tree','unavailable']
    tree_rss_mib: float | None = Field(ge=0,allow_inf_nan=False)
    backend_rss_mib: float | None = Field(ge=0,allow_inf_nan=False)
    speech_rss_mib: float | None = Field(ge=0,allow_inf_nan=False)
    wake_rss_mib: float | None = Field(ge=0,allow_inf_nan=False)
    processes: int = Field(ge=0)
    partial_processes: int = Field(ge=0)
    whisper: Literal['not_loaded','loading','loaded','unknown']
    piper: Literal['not_loaded','loading','loaded','unknown']
    speech_worker_alive: bool | None


class MemoryPressure(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    utc_ms: int = Field(ge=0)
    trigger: Literal['explicit_enable','enabled_tick']
    measurement: Literal['system_available_mib']
    available_mib: float = Field(ge=0,allow_inf_nan=False)
    threshold_mib: Literal[192,384]
    samples_required: Literal[1]
    previous_wake_state: str = Field(max_length=32,pattern=r'^[A-Z_]+$')
    current_wake_state: Literal['ERROR']
    voice_state: str = Field(max_length=16,pattern=r'^[a-z]+$')
    tts_requested: bool
    playback_started: bool
    playback_finished: bool
    microphone_owner_before: Literal['wake','wake_command','ptt','none','uncertain']
    microphone_owner_after: Literal['wake','wake_command','ptt','none','uncertain']
    cooldown_remaining_ms: float = Field(ge=0,allow_inf_nan=False)
    automatic_retry: Literal[False]
    armed_before: bool
    wake_worker_was_present: bool
    resources_before: MemoryResources | None
    resources_after: MemoryResources | None
    cleanup: WakeCleanup | None
    recent_samples: list[MemoryObservation] = Field(max_length=8)
    recovery_samples: list[MemoryObservation] = Field(max_length=10)


class WakeView(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool
    state: Literal['DISABLED','IDLE','LISTENING_FOR_WAKE_WORD','PAUSED','WAKE_DETECTED',
                   'CAPTURING_COMMAND','TRANSCRIBING','REVIEWING_TRANSCRIPT','PROCESSING','SPEAKING','ERROR']
    error_code: str | None = Field(max_length=64)
    event_id: str | None
    phrase: str = Field(max_length=48)
    cleanup: WakeCleanup | None
    metrics: dict[str, float]
    memory_pressure: MemoryPressure | None = None
    calibration: Calibration | None = None
