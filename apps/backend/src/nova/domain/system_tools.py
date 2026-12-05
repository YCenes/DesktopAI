"""Dar yerel sistem sözleşmeleri; native/framework bağımlılığı yok."""
from dataclasses import dataclass
from typing import Literal

SYSTEM_TOOLS = {
 'windows.get_cpu_info':'windows.system.read',
 'windows.get_memory_info':'windows.system.read',
 'windows.get_power_status':'windows.system.read',
 'windows.get_disk_usage':'windows.system.read',
 'windows.get_system_info':'windows.system.read',
 'windows.get_output_volume':'windows.audio.read',
 'windows.set_output_volume':'windows.audio.control',
 'windows.set_output_mute':'windows.audio.control',
 'windows.list_visible_apps':'windows.desktop.read',
}
MUTATIONS=frozenset(k for k,v in SYSTEM_TOOLS.items() if v=='windows.audio.control')
SystemTool=Literal[tuple(SYSTEM_TOOLS)]

@dataclass(frozen=True)
class EmptyArguments:pass

@dataclass(frozen=True)
class DiskArguments:drive:str

@dataclass(frozen=True)
class VolumeArguments:percent:int

@dataclass(frozen=True)
class MuteArguments:muted:bool

def argument_type(tool):
    return {'windows.get_disk_usage':DiskArguments,'windows.set_output_volume':VolumeArguments,'windows.set_output_mute':MuteArguments}.get(tool,EmptyArguments)

def valid_arguments(tool,args):
    if tool not in SYSTEM_TOOLS or type(args) is not argument_type(tool):return False
    if isinstance(args,DiskArguments):return type(args.drive) is str and len(args.drive)==1 and 'A'<=args.drive<='Z'
    if isinstance(args,VolumeArguments):return type(args.percent) is int and 0<=args.percent<=100
    if isinstance(args,MuteArguments):return type(args.muted) is bool
    return True

@dataclass(frozen=True)
class CpuData:
    kind:Literal['cpu'];architecture:str;logical_processors:int;physical_cores:int|None
    utilization_percent:float|None;sample_ms:float;coverage:Literal['machine','unsupported']

@dataclass(frozen=True)
class MemoryData:
    kind:Literal['memory'];total_bytes:int;available_bytes:int;used_bytes:int;utilization_percent:float

@dataclass(frozen=True)
class PowerData:
    kind:Literal['power'];battery_present:bool|None;ac_online:bool|None;charging:bool|None
    percent:int|None;remaining_seconds:int|None

@dataclass(frozen=True)
class DiskData:
    kind:Literal['disk'];drive:str;caller_capacity_bytes:int;volume_free_bytes:int;available_to_user_bytes:int

@dataclass(frozen=True)
class SystemData:
    kind:Literal['system'];os_major:int;os_minor:int;os_build:int;architecture:str
    logical_processors:int;physical_cores:int|None;physical_ram_bytes:int

@dataclass(frozen=True)
class AudioData:
    kind:Literal['audio'];endpoint_ref:str;role:Literal['multimedia'];percent:float;muted:bool

@dataclass(frozen=True)
class AudioMutationData:
    kind:Literal['audio_mutation'];endpoint_ref:str;role:Literal['multimedia']
    before_percent:float;before_muted:bool;percent:float;muted:bool;write_verified:bool

@dataclass(frozen=True)
class AppName:
    observed_name:str

@dataclass(frozen=True)
class AppsData:
    kind:Literal['apps'];apps:tuple[AppName,...];skipped_count:int;truncated:bool

@dataclass(frozen=True)
class SystemDetails:
    completion:Literal['system_snapshot']
    observed_at_utc_ms:int
    duration_ms:float
    availability:Literal['available','partial','unavailable']
    reason_code:str|None
    data:CpuData|MemoryData|PowerData|DiskData|SystemData|AudioData|AudioMutationData|AppsData
