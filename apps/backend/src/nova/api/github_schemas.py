"""Closed GitHub management/action/result contracts. Secrets are write-only."""
from typing import Annotated,Literal
from pydantic import Field,model_validator
from nova.api.system_schemas import Strict
from nova.api.mcp_schemas import Id,Hash,Revision
from nova.domain import github_mcp as g

Name=Literal['get_file_contents','list_issues','list_pull_requests']
ToolId=Literal['mcp.github.get_file_contents','mcp.github.list_issues','mcp.github.list_pull_requests']
class GithubArgumentsView(Strict):
    profile_sha256:Hash
    credential_revision:Revision
    server_admission_id:Id
    tool_admission_id:Id
    connection_epoch:Id
    revision:Revision
    contract_sha256:Hash
    parameters:dict
class GithubFileAction(Strict):
    task_id:Id
    action_id:Id
    tool_id:Literal['mcp.github.get_file_contents']
    arguments:GithubArgumentsView
    scope:Literal['mcp.github.read']
    @model_validator(mode='after')
    def valid(self):
        g.validate_arguments(self.tool_id,g.GithubArguments(**self.arguments.model_dump()))
        return self
class GithubIssuesAction(GithubFileAction):tool_id:Literal['mcp.github.list_issues']
class GithubPullsAction(GithubFileAction):tool_id:Literal['mcp.github.list_pull_requests']
class GithubDetailsView(Strict):
    completion:Literal['mcp_remote_result']
    profile_id:Literal['github_remote_read_v1']
    tool_id:ToolId
    contract_sha256:Hash
    repository:Annotated[str,Field(min_length=3,max_length=140)]
    data:dict
    @model_validator(mode='after')
    def valid(self):
        g.validate_details(self.model_dump())
        return self
class GithubTool(Strict):
    name:Name
    tool_id:ToolId
    discovered:bool
    schema_value:dict|None=Field(alias='schema')
    contract_sha256:Hash|None
    admission_id:Id|None
    revision:Revision
    admitted:bool
    enabled:bool
    @model_validator(mode='after')
    def valid(self):
        if self.tool_id!='mcp.github.'+self.name or self.discovered!=(self.schema_value is not None):raise ValueError('tool identity')
        if self.schema_value is not None:
            g.definition(self.schema_value)
            if self.schema_value['name']!=self.name or g.digest(self.schema_value)!=self.contract_sha256:raise ValueError('schema identity')
        return self
class ResourceLimit(Strict):
    stage:Literal['transport','sse','json','schema','discovery','arguments','result']
    category:Literal['response_bytes','sse_line_bytes','sse_event_bytes','json_bytes','json_depth','json_nodes','key_characters','array_items','schema_visits','schema_depth','tool_count']
    configured:Annotated[int,Field(ge=1,le=2**53-2)]
    observed_min:Annotated[int,Field(ge=1,le=2**53-2)]
    @model_validator(mode='after')
    def valid(self):g.validate_resource_limit(self.model_dump());return self
class GithubDiagnostic(Strict):
    resource_limit:ResourceLimit|None=None
    diagnostic_id:Id
    operation:Literal['connect','discover','listing']
    error_code:Annotated[str,Field(pattern='^[A-Z_]{1,64}$')]
    category:Literal['authentication','protocol','schema','timeout','transport','configuration','unknown']
    method:Literal['server/discover','tools/list','tools/call']|None
    http_status:Annotated[int,Field(ge=100,le=599)]|None
    response_kind:Literal['json','sse','other']|None
    jsonrpc_error_code:Annotated[int,Field(ge=-(2**31),lt=2**31)]|None
    server_versions:Annotated[list[Literal['2026-07-28','2025-11-25','2025-06-18','2025-03-26','2024-11-05']],Field(max_length=5)]|None
    unrecognized_version:bool
    validation_locations:Annotated[list[Annotated[str,Field(pattern='^[A-Za-z0-9_.?]{1,96}$')]],Field(max_length=8)]
    credential_revision:Revision
    recorded_at_ms:Revision
class GithubState(Strict):
    connection_stage:Literal['disconnected','client_ready','protocol_verified','tools_ready','failed']
    diagnostic:GithubDiagnostic|None
    diagnostic_current:bool
    profile_id:Literal['github_remote_read_v1']
    endpoint:Literal['https://api.githubcopilot.com/mcp/readonly']
    protocol:Literal['2026-07-28']
    profile_sha256:Hash
    config_sha256:Hash
    credential_ready:bool
    credential_revision:Revision
    repositories:Annotated[list[str],Field(max_length=10)]
    server_admitted:bool
    connected:bool
    connection_epoch:Id|None
    discovered:bool
    permission_enabled:bool
    revision:Revision
    tool_call_count:Revision
    tools:Annotated[list[GithubTool],Field(min_length=3,max_length=3)]
    failure_code:Annotated[str,Field(pattern='^[A-Z_]{1,64}$')]|None
    @model_validator(mode='after')
    def valid(self):
        if self.diagnostic_current and (self.connection_stage!='failed' or self.diagnostic is None or self.failure_code!=self.diagnostic.error_code):raise ValueError('diagnostic freshness')
        if self.profile_sha256!=g.PROFILE_HASH or len({t.name for t in self.tools})!=3 or self.connected!=(self.connection_epoch is not None) or (self.discovered or self.permission_enabled) and not self.connected:raise ValueError('state identity')
        expected='tools_ready' if self.connected and self.discovered and all(t.discovered for t in self.tools) else 'protocol_verified' if self.connected and self.discovered else 'client_ready' if self.connected else self.connection_stage
        if self.connection_stage!=expected or not self.connected and self.connection_stage not in ('disconnected','failed'):raise ValueError('connection stage')
        for r in self.repositories:
            if len(r.split('/'))!=2 or g.repository(*r.split('/'))!=r:raise ValueError('repository')
        return self
class CredentialSave(Strict):
    revision:Revision
    secret:Annotated[str,Field(min_length=20,max_length=1024,repr=False)]
    repositories:Annotated[list[Annotated[str,Field(min_length=3,max_length=140)]],Field(min_length=1,max_length=10)]
class CredentialRemove(Strict):revision:Revision
class GithubToolAdmit(Strict):
    name:Name
    contract_sha256:Hash
class GithubToolEnable(Strict):
    name:Name
    revision:Revision
    enabled:bool
class GithubPreviewRequest(Strict):
    name:Name
    parameters:dict
    @model_validator(mode='after')
    def valid(self):g.parameters(self.name,self.parameters);return self
class GithubPreview(Strict):
    ticket:Id
    tool_id:ToolId
    arguments:GithubArgumentsView
    ttl_seconds:Literal[120]
    @model_validator(mode='after')
    def valid(self):g.validate_arguments(self.tool_id,g.GithubArguments(**self.arguments.model_dump()));return self
