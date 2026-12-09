"""Closed desktop filesystem DTOs. Client data never grants root authority."""
from typing import Annotated,Literal,Union
from pydantic import BaseModel,ConfigDict,Field,create_model,model_validator
from nova.domain import filesystem as f

class Strict(BaseModel):model_config=ConfigDict(extra='forbid',strict=True)
Hash=Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
Id=Annotated[str,Field(pattern='^[0-9a-f-]{36}$')]
class RootRef(Strict):
    root_id:Annotated[str,Field(pattern='^[a-z][a-z0-9_-]{0,31}$')]
    grant_revision:Annotated[int,Field(ge=1)]
class ExistingRef(Strict):
    root:RootRef
    relative_path:Annotated[str,Field(max_length=180)]
    identity_sha256:Hash
    @model_validator(mode='after')
    def valid(self):f.existing(self.model_dump());return self
class NewPath(Strict):
    parent:ExistingRef
    name:Annotated[str,Field(min_length=1,max_length=100)]
    @model_validator(mode='after')
    def valid(self):f.name(self.name);return self
class ListArguments(Strict):
    directory:ExistingRef
    limit:Annotated[int,Field(ge=1,le=50)]
class SourceArguments(Strict):source:ExistingRef
class DirectoryArguments(Strict):destination:NewPath
class TextArguments(DirectoryArguments):
    content_ticket:Id
    content_sha256:Hash
    utf8_bytes:Annotated[int,Field(ge=0,le=12288)]
class RenameArguments(SourceArguments):
    parent:ExistingRef
    new_name:Annotated[str,Field(min_length=1,max_length=100)]
class TransferArguments(SourceArguments):destination:NewPath
MODELS=dict(zip(f.TOOLS,(ListArguments,SourceArguments,SourceArguments,DirectoryArguments,TextArguments,RenameArguments,TransferArguments,TransferArguments)))
class BaseAction(Strict):
    task_id:Id
    action_id:Id
    @model_validator(mode='after')
    def valid(self):f.arguments(self.tool_id,self.arguments.model_dump());return self
ACTIONS=[create_model('Fs'+str(i)+'Action',__base__=BaseAction,tool_id=(Literal[tool],...),arguments=(MODELS[tool],...),scope=(Literal['windows.filesystem.'+f.TOOLS[tool]],...)) for i,tool in enumerate(f.TOOLS)]
FsAction=Annotated[Union[tuple(ACTIONS)],Field(discriminator='tool_id')]
class Entry(Strict):
    name:str
    reference:ExistingRef
    kind:Literal['directory','file']
    size:Annotated[int,Field(ge=0)]
class FsDetails(Strict):
    completion:Literal['filesystem_directory','filesystem_info','filesystem_text','filesystem_mutation']
    operation:Literal[tuple(f.TOOLS)]
    paths:Annotated[list[Annotated[str,Field(max_length=240)]],Field(max_length=2)]
    source:ExistingRef|None
    destination:NewPath|None
    entries:Annotated[list[Entry],Field(max_length=50)]
    complete:bool
    reason:Literal['count','scan','deadline','result_bytes','policy']|None
    kind:Literal['directory','file']|None
    size:Annotated[int,Field(ge=0)]|None
    content_ticket:Id|None
    content_sha256:Hash|None
    effect:Literal['none','complete','partial','unknown']
    bytes_written:Annotated[int,Field(ge=0,le=1048576)]
    error_code:Annotated[str,Field(max_length=64)]|None
    @model_validator(mode='after')
    def valid(self):
        f.bounded(self.model_dump())
        expected='filesystem_mutation' if self.operation in f.MUTATIONS else 'filesystem_directory' if self.operation.endswith('list_directory') else 'filesystem_text' if self.operation.endswith('read_text_file') else 'filesystem_info'
        if self.completion!=expected:raise ValueError('Mismatched filesystem result')
        return self
class RootPreviewRequest(Strict):
    path:Annotated[str,Field(min_length=1,max_length=240)]|None=None
    known_folder:Literal['desktop','documents']|None=None
class RootPreview(Strict):
    ticket:Id
    path:str
    identity_sha256:Hash
    ttl_seconds:Literal[120]
class Ticket(Strict):ticket:Id
class RootConfigure(Strict):
    root_id:str
    revision:Annotated[int,Field(ge=1)]
    permissions:Annotated[list[Literal['metadata','read_text','create','rename','copy','move']],Field(max_length=6)]
    remove:bool=False
class RootRecord(RootRef):
    path:str
    identity_sha256:Hash
    permissions:Annotated[list[Literal['metadata','read_text','create','rename','copy','move']],Field(max_length=6)]
class State(Strict):
    revision:Annotated[int,Field(ge=1)]
    roots:Annotated[list[RootRecord],Field(max_length=8)]
class Select(Strict):
    root_id:str
    relative_path:Annotated[str,Field(max_length=180)]
class Selection(Strict):
    reference:ExistingRef
    path:str
    kind:Literal['directory','file']
    size:int
class Stage(Strict):text:Annotated[str,Field(max_length=12288)]
class Staged(Strict):
    content_ticket:Id
    content_sha256:Hash
    utf8_bytes:Annotated[int,Field(ge=0,le=12288)]
class Content(Strict):
    text:str
    content_sha256:Hash
    utf8_bytes:Annotated[int,Field(ge=0,le=12288)]
class PreviewRequest(Strict):
    tool_id:Literal[tuple(f.TOOLS)]
    arguments:ListArguments|SourceArguments|DirectoryArguments|TextArguments|RenameArguments|TransferArguments
    @model_validator(mode='after')
    def valid(self):f.arguments(self.tool_id,self.arguments.model_dump());return self
class Preview(Strict):
    ticket:Id
    action:FsAction
    paths:Annotated[list[str],Field(max_length=2)]
    mutation:bool
    ttl_seconds:Literal[120]
class Submit(Ticket):request_id:Id
class Goal(Strict):
    text:Annotated[str,Field(min_length=1,max_length=1024)]
    selection:ExistingRef|None=None
    directory:ExistingRef|None=None
    destination:ExistingRef|None=None
    content:Staged|None=None
class TaskId(Strict):task_id:Id
class Paths(Strict):paths:Annotated[list[Annotated[str,Field(max_length=240)]],Field(max_length=2)]
class History(Strict):cursor:Id
