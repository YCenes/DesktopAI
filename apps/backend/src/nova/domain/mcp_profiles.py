"""Application-owned profiles, never frontend-supplied launch/URL definitions."""
from dataclasses import dataclass
@dataclass(frozen=True)
class ServerProfile:
    identity:str
    transport:str
    protocol:str
    scope:str
    operation_seconds:int
    call_seconds:int
    endpoint:str|None=None
PROFILES={
    'can_help':ServerProfile('can_help','owned_stdio','2026-07-28','mcp.can_help.read',5,2),
    'github_remote_read_v1':ServerProfile('github_remote_read_v1','reviewed_http','2026-07-28','mcp.github.read',10,8,'https://api.githubcopilot.com/mcp/readonly'),
}
