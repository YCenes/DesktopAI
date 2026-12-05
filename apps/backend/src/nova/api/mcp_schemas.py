from typing import Annotated,Literal
from pydantic import Field,model_validator
from nova.api.system_schemas import Strict
Id=Annotated[str,Field(pattern=r'^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$')]
from nova.domain.mcp import TOOLS,INPUTS,OUTPUTS,definition,digest,validate_value

Hash=Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
Revision=Annotated[int,Field(ge=0,le=2**53-2)]
Name=Literal['search_topics','get_topic']
ToolId=Literal['mcp.can_help.search_topics','mcp.can_help.get_topic']
class SearchParameters(Strict):
    category:Literal['all','memory','storage','power']
    limit:Annotated[int,Field(ge=1,le=3)]
class TopicParameters(Strict):topic_id:Literal['memory_basics','storage_basics','power_basics']
class McpArgumentsView(Strict):
    server_admission_id:Id
    tool_admission_id:Id
    connection_epoch:Id
    revision:Revision
    config_sha256:Hash
    contract_sha256:Hash
    parameters:SearchParameters|TopicParameters
class McpSearchAction(Strict):
    task_id:Id
    action_id:Id
    tool_id:Literal['mcp.can_help.search_topics']
    arguments:McpArgumentsView
    scope:Literal['mcp.can_help.read']
    @model_validator(mode='after')
    def matched(self):
        name=self.tool_id.rsplit('.',1)[1]
        validate_value(self.arguments.parameters.model_dump(),INPUTS[name])
        if self.arguments.contract_sha256!=digest(definition(name)):raise ValueError('MCP contract hash')
        return self
class McpTopicAction(McpSearchAction):tool_id:Literal['mcp.can_help.get_topic']
class SearchData(Strict):
    ids:Annotated[list[Literal['memory_basics','storage_basics','power_basics']],Field(max_length=3)]
    data_origin:Literal['demo']
class TopicData(Strict):
    topic_id:Literal['memory_basics','storage_basics','power_basics']
    title:Annotated[str,Field(min_length=1,max_length=80)]
    advice:Annotated[str,Field(min_length=1,max_length=1024)]
    data_origin:Literal['demo']
class McpDetailsView(Strict):
    completion:Literal['mcp_result']
    server_id:Literal['can_help']
    tool_id:ToolId
    contract_sha256:Hash
    data:SearchData|TopicData
    @model_validator(mode='after')
    def matched(self):
        name=self.tool_id.rsplit('.',1)[1];validate_value(self.data.model_dump(),OUTPUTS[name])
        if self.contract_sha256!=digest(definition(name)):raise ValueError('MCP contract hash')
        return self
class McpToolView(Strict):
    tool_id:ToolId
    name:Name
    description:Annotated[str,Field(min_length=1,max_length=400)]
    input_schema:dict
    output_schema:dict
    contract_sha256:Hash
    discovered:bool
    admission_id:Id|None
    revision:Revision
    enabled:bool
    admitted:bool
    @model_validator(mode='after')
    def policy(self):
        d=definition(self.name)
        if self.tool_id!='mcp.can_help.'+self.name or self.description!=d['description'] or self.input_schema!=d['inputSchema'] or self.output_schema!=d['outputSchema'] or self.contract_sha256!=digest(d):raise ValueError('MCP tool mismatch')
        if self.admitted and self.admission_id is None:raise ValueError('Missing admission')
        return self
class McpState(Strict):
    server_id:Literal['can_help']
    protocol:Literal['2026-07-28']
    sdk_version:Literal['2.3.0']
    config_sha256:Hash|None
    server_admission_id:Id|None
    server_admitted:bool
    connected:bool
    connection_epoch:Id|None
    discovered:bool
    tool_call_count:Revision
    permission_enabled:bool
    revision:Revision
    tools:Annotated[list[McpToolView],Field(min_length=2,max_length=2)]
    failure_code:Annotated[str,Field(pattern='^[A-Z_]{1,64}$')]|None
    @model_validator(mode='after')
    def correlation(self):
        if self.connected!=(self.connection_epoch is not None) or self.discovered and not self.connected or len({t.name for t in self.tools})!=2:raise ValueError('MCP state mismatch')
        return self
class ServerAdmit(Strict):config_sha256:Hash
class ToolAdmit(Strict):
    name:Name
    contract_sha256:Hash
class ToolEnable(Strict):
    name:Name
    revision:Revision
    enabled:bool
class McpPermission(Strict):
    revision:Revision
    enabled:bool
class McpPreviewRequest(Strict):
    name:Name
    parameters:SearchParameters|TopicParameters
class McpPreview(Strict):
    ticket:Id
    tool_id:ToolId
    arguments:McpArgumentsView
    ttl_seconds:Literal[120]
class McpSubmit(Strict):
    ticket:Id
    request_id:Id
