import json,time
from uuid import uuid4
import pytest
from nova.domain.github_mcp import validate_diagnostic,repository
from nova.domain.tasks import TaskError
from github_discovery_fixture import fixture

@pytest.mark.parametrize('mode,code,status,category',[
 ('http400','MCP_REMOTE_INCOMPATIBLE',400,'protocol'),
 ('rpc','MCP_METHOD_UNSUPPORTED',200,'protocol'),
 ('version','MCP_PROTOCOL_UNSUPPORTED',200,'protocol'),
 ('malformed','MCP_RESPONSE_SCHEMA_INVALID',200,'schema'),
 ('schema','MCP_TOOL_UNSUPPORTED',200,'schema'),
 ('list401','MCP_REMOTE_UNAUTHORIZED',401,'authentication'),
 ('loss','MCP_REMOTE_TRANSPORT_FAILED',None,'transport'),
 ('idle_loss','MCP_REMOTE_TRANSPORT_FAILED',200,'transport'),
])
def test_failure_cause_and_state_do_not_lie_or_retry(mode,code,status,category):
 d=fixture(mode);diag=d['failed']['diagnostic']
 assert d['failure']['error_code']==code and diag['error_code']==code
 assert diag['http_status']==status and diag['category']==category
 assert d['requests']==(['server/discover','tools/list'] if d['protocol'] and mode!='idle_loss' else ['server/discover'])
 if mode=='http400':assert diag['jsonrpc_error_code']==-32022
 if mode=='rpc':assert diag['jsonrpc_error_code']==-32601
 if mode=='malformed':assert 'capabilities' in diag['validation_locations']

def test_repository_case_is_not_the_original_failure_explanation():
 assert repository('YCenes','DesktopAI')=='ycenes/desktopai'

@pytest.mark.parametrize('field,value',[
 ('http_status',True),('jsonrpc_error_code',2**40),('validation_locations',['\r\nsecret']),
 ('error_code','provider secret'),('category','authority'),('method','initialize'),
])
def test_diagnostics_remain_closed_bounded_data(field,value):
 d=dict(diagnostic_id=str(uuid4()),operation='discover',error_code='MCP_PROTOCOL_UNSUPPORTED',category='protocol',method='server/discover',http_status=200,response_kind='json',jsonrpc_error_code=-32022,server_versions=None,unrecognized_version=False,validation_locations=[],credential_revision=1,recorded_at_ms=time.time_ns()//1000000)
 validate_diagnostic(d)
 d[field]=value
 with pytest.raises(TaskError):validate_diagnostic(d)


def test_only_recognized_public_versions_are_diagnostic_not_authorization():
 from nova.integrations.mcp_http import observe_versions
 d=dict(server_versions=None,unrecognized_version=False)
 observe_versions({'error':{'data':{'supported':['2025-11-25','arbitrary-secret-value'],'secret':'never retained'}}},d)
 assert d==dict(server_versions=['2025-11-25'],unrecognized_version=True) and 'arbitrary-secret-value' not in json.dumps(d)
 observe_versions({'result':{'supportedVersions':['2026-07-28']}},d)
 assert d==dict(server_versions=['2026-07-28'],unrecognized_version=False)

@pytest.mark.parametrize('remaining',[0,-0.1])
def test_expired_operation_budget_dispatches_no_coroutine(remaining):
 from nova.integrations.mcp_client import McpConnection
 client=McpConnection.__new__(McpConnection);client.ready=lambda:True
 def forbidden():raise AssertionError('request must not start')
 with pytest.raises(TaskError) as e:client._rpc(forbidden,remaining,'discover')
 assert e.value.code=='MCP_CONNECT_TIMEOUT'
