"""Salt okunur kalibrasyon verisi; serbest içerik ve ek alan kabul edilmez."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from nova.domain.kws_audio import valid_sample


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class SystemMemory(StrictModel):
    utc_ms: int = Field(ge=0)
    monotonic_ms: float = Field(ge=0, allow_inf_nan=False)
    duration_ms: float = Field(ge=0, allow_inf_nan=False)
    valid: bool
    reason: Literal['ok', 'api_failed', 'invalid_counters', 'stale']
    available_mib: float | None = Field(ge=0, allow_inf_nan=False)
    commit_total_mib: float | None = Field(ge=0, allow_inf_nan=False)
    commit_limit_mib: float | None = Field(ge=0, allow_inf_nan=False)
    commit_headroom_mib: float | None = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode='after')
    def consistent(self):
        if self.valid:
            a, total, limit, headroom = self.available_mib, self.commit_total_mib, self.commit_limit_mib, self.commit_headroom_mib
            if (None in (a, total, limit, headroom) or self.reason != 'ok' or self.duration_ms > 1000
                    or total > limit or abs(limit-total-headroom) > .000001):
                raise ValueError('Tutarsız bellek örneği.')
        return self


class ProcessMemory(StrictModel):
    rss_mib: float | None = Field(ge=0, allow_inf_nan=False)
    private_commit_mib: float | None = Field(ge=0, allow_inf_nan=False)
    valid: bool


class ResourceEvent(StrictModel):
    audio: dict | None = None
    error_code: str | None = Field(default=None,pattern=r'^[A-Z_]{1,64}$')
    sequence: int = Field(ge=1)
    worker: Literal['speech', 'wake', 'playback', 'capture', 'voice']
    event: Literal['create_begin', 'created', 'request_start', 'request_end', 'model_state', 'ready',
                   'listening', 'detected', 'exit_begin', 'exit', 'unexpected_exit', 'stage']
    operation: Literal['idle', 'stt', 'tts', 'diagnostics', 'playback', 'capture_start', 'capture_finish', 'wake']
    pid: int | None = Field(ge=1)
    whisper: Literal['not_loaded', 'loading', 'loaded', 'unknown']
    piper: Literal['not_loaded', 'loading', 'loaded', 'unknown']
    phase: Literal['idle', 'listening', 'transcribing', 'reviewing', 'processing', 'speaking', 'error', 'cancelled', 'unknown']
    owner: Literal['none', 'wake', 'wake_command', 'ptt', 'uncertain']
    active_operations: int = Field(ge=0)
    exit_code: int | None
    ack: bool | None
    forced: bool | None
    duration_ms: float | None = Field(ge=0, allow_inf_nan=False)
    memory: SystemMemory
    process: ProcessMemory

    @model_validator(mode='after')
    def audio_contract(self):
        if self.audio is not None and (self.worker!='wake' or self.event!='stage' or not valid_sample(self.audio)):
            raise ValueError('Geçersiz KWS tanılaması.')
        return self


class Calibration(StrictModel):
    version: Literal[1]
    dropped: int = Field(ge=0)
    failures: int = Field(ge=0)
    events: list[ResourceEvent] = Field(max_length=48)

    @model_validator(mode='after')
    def ordered(self):
        if any(a.sequence>=b.sequence for a,b in zip(self.events,self.events[1:])):
            raise ValueError('Olay sıra numaraları artmalı.')
        return self
