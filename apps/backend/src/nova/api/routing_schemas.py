"""Closed discriminated routing DTOs, independent of permission APIs."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator
from nova.api.system_schemas import SystemTool,EmptyPayload,DiskPayload,VolumePayload,MutePayload,match_arguments
from nova.domain.system_tools import SYSTEM_TOOLS


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)


class BaseDecision(Strict):
    schema_version: Literal[1]
    source: Literal['rule','model']

    @field_validator('schema_version',mode='before')
    @classmethod
    def integer_version(cls,value):
        if type(value) is not int:raise ValueError('Version must be an integer')
        return value


class AppArguments(Strict):
    app_id: Literal['windows.notepad','windows.explorer','windows.edge','windows.vscode']


class SearchArguments(Strict):
    root_id: Annotated[str,Field(pattern=r'^[a-z][a-z0-9_-]{0,31}$')]
    query: Annotated[str,Field(min_length=1,max_length=64,pattern=r'^[\w .-]+$')]


class WebArguments(Strict):
    query: Annotated[str,Field(min_length=1,max_length=256)]


class LocalDecision(BaseDecision):
    kind: Literal['local_answer']
    intent: Literal['greeting','arithmetic']
    source: Literal['rule']


class ConversationDecision(BaseDecision):
    kind: Literal['conversation']

class McpDecision(BaseDecision):
    kind: Literal['mcp_request']
    source: Literal['rule']
    tool_id: Literal['mcp.github.list_issues','mcp.github.list_pull_requests','mcp.can_help.get_topic','mcp.can_help.search_topics']
    parameters: dict
    @model_validator(mode='after')
    def valid(self):
        from nova.domain.mcp_intents import valid_request
        valid_request(self.tool_id,self.parameters)
        return self

class FilesystemDecision(BaseDecision):
    kind:Literal['filesystem_request']
    source:Literal['rule']
    operation:Literal['list_directory','get_file_info','read_text_file','create_directory','create_text_file','rename_path','copy_file','move_file']
    target:Annotated[str,Field(min_length=1,max_length=180)]
    name:Annotated[str,Field(min_length=1,max_length=100)]|None
    destination:Literal['desktop','documents','selection']|None


class ToolDecision(BaseDecision):
    kind: Literal['tool_request']
    tool_id: Literal['windows.open_app','windows.search_files','windows.web_search'] | SystemTool
    arguments: AppArguments | SearchArguments | WebArguments | EmptyPayload | DiskPayload | VolumePayload | MutePayload

    @model_validator(mode='after')
    def matched_arguments(self):
        if self.tool_id in SYSTEM_TOOLS:
            if self.source!='rule':raise ValueError('System routes must be local')
            match_arguments(self.tool_id,self.arguments);return self
        expected={'windows.open_app':AppArguments,'windows.search_files':SearchArguments,'windows.web_search':WebArguments}
        if type(self.arguments) is not expected[self.tool_id]:raise ValueError('Tool/argument mismatch')
        if isinstance(self.arguments,SearchArguments) and not self.arguments.query.strip():raise ValueError('Empty search query')
        if isinstance(self.arguments,WebArguments):
            if ':' in self.arguments.query:raise ValueError('Colon is outside the existing native IPC scope')
            from nova.domain.web_search import search_url
            try:search_url(self.arguments.query)
            except Exception:raise ValueError('Invalid web query') from None
        return self


class ClarificationDecision(BaseDecision):
    kind: Literal['clarification']
    reason: Literal['missing_argument','ambiguous_target','root_selection','multiple_intents','unresolved_reference','mcp_repository_missing','mcp_repository_ambiguous','mcp_repository_denied','mcp_arguments','mcp_configuration']
    missing_fields: Annotated[list[Literal['app','query','root','request']],Field(min_length=1,max_length=4)]

    @model_validator(mode='after')
    def unique_fields(self):
        if len(set(self.missing_fields))!=len(self.missing_fields):raise ValueError('Duplicate missing field')
        return self


class UnsupportedDecision(BaseDecision):
    kind: Literal['unsupported']
    reason: Literal['unsupported_target','unsupported_capability']


class PlanDecision(BaseDecision):
    kind: Literal['plan_proposal']
    source: Literal['rule']
    template: Literal['system_overview','performance_assessment','memory_condition','power_audio_snapshot']
    drive: str | None
    threshold: Annotated[int,Field(ge=0,le=100)] | None

    @model_validator(mode='after')
    def valid_plan(self):
        if self.drive is not None:raise ValueError('Drive is selected in preview')
        if (self.template=='memory_condition')!=(self.threshold is not None):raise ValueError('Threshold mismatch')
        return self

RoutingView=Annotated[LocalDecision|ConversationDecision|ToolDecision|ClarificationDecision|UnsupportedDecision|PlanDecision|McpDecision|FilesystemDecision,Field(discriminator='kind')]
