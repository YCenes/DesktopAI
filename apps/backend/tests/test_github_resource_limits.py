"""Synthetic boundaries, not a reconstruction of the unavailable hosted body."""
import json
from pathlib import Path
import pytest
from nova.domain.github_mcp import bound,parse,definition,validate_schema,validate_diagnostic
from nova.domain.tasks import TaskError
from nova.integrations.mcp_http import read_body
from github_contract_fixture import definitions
from github_discovery_fixture import fixture

class Chunks:
 def __init__(self,chunks,kind='text/event-stream'):self.chunks=chunks;self.headers=[(b'content-type',kind.encode())]
 def iter_stream(self):yield from self.chunks

def detail(action,stage,category,configured):
 with pytest.raises(TaskError) as e:action()
 assert e.value.code=='MCP_REMOTE_DATA_LIMIT'
 v=e.value.resource_limit
 assert v['stage']==stage and v['category']==category and v['configured']==configured and v['observed_min']>configured
 assert str(configured) in str(e.value) and str(v['observed_min']) in str(e.value)
 return v

def test_bounded_valid_three_tool_discovery_both_json_and_sse():
 v=dict(jsonrpc='2.0',id=1,result=dict(resultType='complete',ttlMs=0,cacheScope='private',tools=definitions()))
 raw=json.dumps(v).encode()
 for chunks,kind in [([raw],'application/json'),([b'data: '+raw+b'\n\n'],'text/event-stream')]:
  parsed=read_body(Chunks(chunks,kind),1,lambda:False)
  assert parsed==v
  for tool in parsed['result']['tools']:definition(tool)

def test_exact_sse_line_boundary_then_one_byte_over():
 v=dict(jsonrpc='2.0',id=1,result=dict(padding=''))
 base=json.dumps(v).encode();v['result']['padding']='x'*(65536-6-len(base))
 raw=json.dumps(v).encode();assert len(b'data: '+raw)==65536
 assert read_body(Chunks([b'data: '+raw+b'\n\n']),1,lambda:False)==v
 v['result']['padding']+='x';raw=json.dumps(v).encode()
 d=detail(lambda:read_body(Chunks([b'data: '+raw+b'\n\n']),1,lambda:False),'sse','sse_line_bytes',65536)
 assert d['observed_min']==65537

def test_partial_line_and_multi_line_event_are_distinct():
 detail(lambda:read_body(Chunks([b'data: '+b'x'*65531]),1,lambda:False),'sse','sse_line_bytes',65536)
 first=b'{"jsonrpc":"2.0","id":1,"result":{"a":"'+b'x'*32760+b'",'
 second=b'"b":"'+b'x'*32760+b'"}}'
 detail(lambda:read_body(Chunks([b'data: '+first+b'\ndata: '+second+b'\n\n']),1,lambda:False),'sse','sse_event_bytes',65536)

def test_total_response_limit_is_checked_before_json_parse():
 d=detail(lambda:read_body(Chunks([b' '*262144,b' '],'application/json'),1,lambda:False),'transport','response_bytes',262144)
 assert d['observed_min']==262145

def test_depth_nodes_and_key_length_are_not_byte_limits():
 detail(lambda:parse(b'['*17+b']'*17),'json','json_depth',16)
 detail(lambda:bound(dict(values=list(range(8191)))),'json','json_nodes',8192)
 detail(lambda:bound({'x'*129:0}),'json','key_characters',128)

def test_schema_arguments_and_result_limits_do_not_change():
 detail(lambda:validate_schema(dict(type='object',description='x'*32768)),'schema','json_bytes',32768)
 detail(lambda:bound(dict(text='x'*2048),2048,stage='arguments'),'arguments','json_bytes',2048)
 detail(lambda:bound(dict(text='x'*16384),16384,stage='result'),'result','json_bytes',16384)
 with pytest.raises(TaskError):parse(b'{"x":1,"x":2}')

def test_actual_sdk_authenticated_api_persists_limit_and_survives_disconnect():
 d=fixture('limit');v=d['failed']['diagnostic']['resource_limit']
 assert d['failure']['error_code']=='MCP_REMOTE_DATA_LIMIT'
 assert v['stage']=='sse' and v['category']=='sse_line_bytes' and v['configured']==65536
 assert d['failed']['diagnostic']['method']=='tools/list' and d['failed']['diagnostic']['http_status']==200
 assert d['disconnected']['diagnostic']['resource_limit']==v
 assert d['requests']==['server/discover','tools/list'] and d['failed']['tool_call_count']==0

def test_legacy_diagnostic_stays_readable_without_inventing_sizes():
 d=fixture('limit')['failed']['diagnostic'];d.pop('resource_limit')
 before=json.dumps(d,sort_keys=True);validate_diagnostic(d)
 from nova.api.github_schemas import GithubDiagnostic
 assert GithubDiagnostic.model_validate(d).resource_limit is None
 assert json.dumps(d,sort_keys=True)==before

@pytest.mark.parametrize('value',[float('inf'),float('nan'),object()])
def test_invalid_values_are_not_reported_as_a_measured_limit(value):
 with pytest.raises(TaskError) as e:bound(dict(value=value))
 assert e.value.code=='MCP_REMOTE_JSON_INVALID'
 assert not hasattr(e.value,'resource_limit')
