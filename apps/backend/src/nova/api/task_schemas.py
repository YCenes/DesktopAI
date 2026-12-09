from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field,model_validator
from nova.api.github_schemas import GithubFileAction,GithubIssuesAction,GithubPullsAction,GithubDetailsView
from nova.api.mcp_schemas import McpSearchAction,McpTopicAction,McpDetailsView
from nova.api.system_schemas import SystemAction,SystemDetailsView
from nova.api.filesystem_schemas import FsAction,FsDetails


Identifier = Annotated[str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")]
Status = Literal["queued", "running", "awaiting_approval", "succeeded", "failed", "cancelled", "unknown"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class OpenArguments(StrictModel):
    app_id: Literal["demo.editor", "demo.admin"]


class SearchArguments(StrictModel):
    query: Literal["ornek", "rapor"]
    root_id: Literal["synthetic.documents"]


class OpenAction(StrictModel):
    task_id: Identifier
    action_id: Identifier
    tool_id: Literal["fake.open_app"]
    arguments: OpenArguments
    scope: Literal["simulation.apps"]


class SearchAction(StrictModel):
    task_id: Identifier
    action_id: Identifier
    tool_id: Literal["fake.search_files"]
    arguments: SearchArguments
    scope: Literal["simulation.files"]


class RegisteredAppPayload(StrictModel):
    app_id: Literal['windows.notepad','windows.explorer','windows.edge','windows.vscode']


class WindowsAppAction(StrictModel):
    task_id: Identifier
    action_id: Identifier
    tool_id: Literal['windows.open_app']
    arguments: RegisteredAppPayload
    scope: Literal['windows.apps']


class ScopedSearchPayload(StrictModel):
    root_id: Annotated[str,Field(pattern='^[a-z][a-z0-9_-]{0,31}$')]
    query: Annotated[str,Field(min_length=1,max_length=64)]


class FileOpenPayload(StrictModel):
    root_id: Annotated[str,Field(pattern='^[a-z][a-z0-9_-]{0,31}$')]
    relative_path: Annotated[str,Field(min_length=1,max_length=180)]
    identity: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]


class ScopedSearchAction(StrictModel):
    task_id: Identifier
    action_id: Identifier
    tool_id: Literal['windows.search_files']
    arguments: ScopedSearchPayload
    scope: Literal['windows.files']


class FileOpenAction(StrictModel):
    task_id: Identifier
    action_id: Identifier
    tool_id: Literal['windows.open_file']
    arguments: FileOpenPayload
    scope: Literal['windows.files']


class WebPayload(StrictModel):
    query: Annotated[str,Field(min_length=1,max_length=256)]


class WebAction(StrictModel):
    task_id: Identifier
    action_id: Identifier
    tool_id: Literal['windows.web_search']
    arguments: WebPayload
    scope: Literal['windows.web']


ActionPayload = Annotated[OpenAction | SearchAction | WindowsAppAction | ScopedSearchAction | FileOpenAction | WebAction | SystemAction | McpSearchAction | McpTopicAction | GithubFileAction | GithubIssuesAction | GithubPullsAction | FsAction, Field(discriminator="tool_id")]
FakeActionPayload = Annotated[OpenAction | SearchAction,Field(discriminator='tool_id')]
WindowsActionPayload = Annotated[WindowsAppAction | ScopedSearchAction | FileOpenAction | WebAction | SystemAction,Field(discriminator='tool_id')]


class WindowsCommandPayload(StrictModel):
    task_id: Identifier
    action_id: Identifier
    text: Annotated[str,Field(min_length=1,max_length=1024)]


class ApprovalDecisionPayload(StrictModel):
    approval_id: Identifier
    approve: bool
    source: Literal["screen"]


class ApprovalView(StrictModel):
    approval_id: Identifier
    action: ActionPayload
    risk: Literal["high"]
    expected_effect: Annotated[str,Field(max_length=640)]
    expires_at: float
    policy_version: str


class FileMatchView(FileOpenPayload):
    size: int


class DetailsView(StrictModel):
    completion: Literal['process_started','handoff_requested','metadata_search','search_submitted']
    process_id: int | None = None
    files: list[FileMatchView] = []
    truncated: bool = False


class ResultView(StrictModel):
    status: Literal["succeeded", "failed"]
    message: str
    simulated: bool
    details: DetailsView | SystemDetailsView | McpDetailsView | GithubDetailsView | FsDetails | None = None


class EventView(StrictModel):
    sequence: int
    kind: str
    status: Status
    created_at: float


class TaskView(StrictModel):
    @model_validator(mode='after')
    def system_result_matches_tool(self):
        from nova.domain.system_tools import SYSTEM_TOOLS
        expected={'windows.get_cpu_info':'cpu','windows.get_memory_info':'memory','windows.get_power_status':'power','windows.get_disk_usage':'disk','windows.get_system_info':'system','windows.get_output_volume':'audio','windows.set_output_volume':'audio_mutation','windows.set_output_mute':'audio_mutation','windows.list_visible_apps':'apps'}
        if self.result:
            detail=self.result.details
            from nova.domain.filesystem import TOOLS as FS
            if isinstance(detail,FsDetails):
                if detail.operation!=self.action.tool_id:raise ValueError('Filesystem operation mismatch')
                args=self.action.arguments.model_dump()
                if (detail.source.model_dump() if detail.source else None)!=args.get('source',args.get('directory')):raise ValueError('Filesystem source mismatch')
                target={'parent':args['parent'],'name':args['new_name']} if self.action.tool_id=='windows.rename_path' else args.get('destination')
                if (detail.destination.model_dump() if detail.destination else None)!=target:raise ValueError('Filesystem destination mismatch')
            elif self.action.tool_id in FS and (detail is not None or self.status=='succeeded'):raise ValueError('Missing filesystem result')
            if isinstance(detail,(McpDetailsView,GithubDetailsView)):
                if detail.tool_id!=self.action.tool_id or detail.contract_sha256!=self.action.arguments.contract_sha256:raise ValueError('MCP result/tool mismatch')
                if isinstance(detail,GithubDetailsView):
                    p=self.action.arguments.parameters
                    if detail.repository!=(p['owner']+'/'+p['repo']).lower():raise ValueError('GitHub repository mismatch')
                    if detail.data['kind']=='file' and (detail.data['path']!=p['path'] or detail.data['reference']!=(p.get('ref') or p.get('sha'))):raise ValueError('GitHub file mismatch')
                    if detail.data['kind']!='file' and detail.data['per_page']!=p['perPage']:raise ValueError('GitHub page mismatch')
            elif self.action.tool_id.startswith('mcp.') and self.status=='succeeded':raise ValueError('Missing MCP result')
            if isinstance(detail,SystemDetailsView):
                if expected.get(self.action.tool_id)!=detail.data.kind:raise ValueError('System result/tool mismatch')
            elif self.action.tool_id in SYSTEM_TOOLS and self.status=='succeeded':raise ValueError('Missing system result')
        return self
    api_version: Literal["1"]
    simulated: bool
    external_calls: Literal[0]
    action: ActionPayload
    status: Status
    result: ResultView | None
    error_code: str | None
    approval: ApprovalView | None
    events: list[EventView]


class TaskList(StrictModel):
    tasks: list[TaskView]
    has_more:bool=False
    next_cursor:Identifier|None=None
