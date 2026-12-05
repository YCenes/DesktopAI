"""Exact system DTOs shared by task and routing endpoints."""
from typing import Annotated,Literal,Union,get_type_hints
from dataclasses import fields
from pydantic import BaseModel,ConfigDict,Field,model_validator,create_model
from nova.domain.system_tools import SYSTEM_TOOLS,CpuData,MemoryData,PowerData,DiskData,SystemData,AudioData,AudioMutationData,AppsData

class Strict(BaseModel):model_config=ConfigDict(extra='forbid',strict=True,allow_inf_nan=False)
class EmptyPayload(Strict):pass
class DiskPayload(Strict):drive:Annotated[str,Field(pattern='^[A-Z]$')]
class VolumePayload(Strict):percent:Annotated[int,Field(ge=0,le=100)]
class MutePayload(Strict):muted:bool
SystemArguments=EmptyPayload|DiskPayload|VolumePayload|MutePayload
SystemTool=Literal[tuple(SYSTEM_TOOLS)]

def match_arguments(tool,args):
    expected={'windows.get_disk_usage':DiskPayload,'windows.set_output_volume':VolumePayload,'windows.set_output_mute':MutePayload}.get(tool,EmptyPayload)
    if type(args) is not expected:raise ValueError('System tool/argument mismatch')

class SystemAction(Strict):
    task_id:Annotated[str,Field(pattern=r'^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$')]
    action_id:Annotated[str,Field(pattern=r'^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$')]
    tool_id:SystemTool
    arguments:SystemArguments
    scope:Literal['windows.system.read','windows.audio.read','windows.audio.control','windows.desktop.read']
    @model_validator(mode='after')
    def matched(self):
        match_arguments(self.tool_id,self.arguments)
        if self.scope!=SYSTEM_TOOLS[self.tool_id]:raise ValueError('System scope mismatch')
        return self

class ObservedApp(Strict):observed_name:Annotated[str,Field(min_length=1,max_length=64,pattern=r'^[^\x00-\x1f/\\:]+$')]

# Domain field types define closed data shapes, API adds numeric/string bounds.
def data_view(model):
    hints=get_type_hints(model);spec={}
    for field in fields(model):
        name=field.name;kind=hints[name]
        # The domain tuple is persisted as a JSON array. TaskService.view reads
        # JSON back even for POST, so the strict transport type must be list.
        if name=='apps':kind=list[ObservedApp];bound=Field(max_length=64)
        elif name in ('endpoint_ref',):bound=Field(pattern='^[a-f0-9]{64}$')
        elif name=='drive':bound=Field(pattern='^[A-Z]$')
        elif name=='architecture':bound=Field(min_length=1,max_length=32)
        elif name in ('percent','before_percent','utilization_percent'):bound=Field(ge=0,le=100)
        elif kind is int or kind==int|None:bound=Field(ge=0,le=2**53-1)
        elif kind is float or kind==float|None:bound=Field(ge=0,le=2**53-1)
        else:bound=Field()
        spec[name]=(kind,bound)
    return create_model(model.__name__+'View',__base__=Strict,**spec)

DATA_MODELS=tuple(data_view(m) for m in (CpuData,MemoryData,PowerData,DiskData,SystemData,AudioData,AudioMutationData,AppsData))
SystemDataView=Annotated[Union[DATA_MODELS],Field(discriminator='kind')]

class SystemDetailsView(Strict):
    completion:Literal['system_snapshot']
    observed_at_utc_ms:Annotated[int,Field(ge=0,le=2**53-1)]
    duration_ms:Annotated[float,Field(ge=0,le=2**53-1)]
    availability:Literal['available','partial','unavailable']
    reason_code:Annotated[str,Field(min_length=1,max_length=64)]|None
    data:SystemDataView
    @model_validator(mode='after')
    def coherent_measurement(self):
        d=self.data
        if d.kind=='memory' and (d.total_bytes<=0 or d.available_bytes>d.total_bytes or d.used_bytes!=d.total_bytes-d.available_bytes):raise ValueError('Invalid RAM units')
        if d.kind in ('cpu','system') and (not 1<=d.logical_processors<=4096 or d.physical_cores is not None and not 1<=d.physical_cores<=4096):raise ValueError('Invalid topology')
        if d.kind=='audio_mutation' and not d.write_verified:raise ValueError('Unverified audio result')
        if d.kind=='disk' and d.available_to_user_bytes>d.caller_capacity_bytes:raise ValueError('Invalid disk units')
        return self

class SystemPermissionView(Strict):
    revision:Annotated[int,Field(ge=0,le=2**53-2)]
    system_information:bool
    visible_applications:bool
    audio_mutations:bool
    pending:bool
    session_only:Literal[True]

class SystemPermissionChange(Strict):
    revision:Annotated[int,Field(ge=0,le=2**53-2)]
    system_information:bool
    visible_applications:bool
    audio_mutations:bool
