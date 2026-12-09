import json,copy
import pytest
from nova.domain.tasks import TaskError
from nova.domain.github_mcp import parse,bound,validate_schema,definition,parameters
from nova.domain.mcp import parse_frame
from nova.integrations.mcp_http import read_body,HttpPipe
from github_contract_fixture import Response,SECRET
from github_depth_fixture import fixture,representative_definitions,nesting

def deep(containers,leaf='value'):
 for _ in range(containers):leaf=[leaf]
 return leaf

@pytest.mark.parametrize('encoding',['json','sse'])
def test_real_sdk_authenticated_api_deep_discovery_without_dispatch(encoding):
 v=fixture(encoding);assert v['wire_nesting']>16 and v['state']['connection_stage']=='tools_ready'

@pytest.mark.parametrize('depth',[17,63,64])
def test_discovery_container_root_counts_one(depth):
 v=deep(depth);raw=json.dumps(v).encode()
 assert nesting(v)==depth and parse(raw,discovery=True)==v
 bound(v,discovery=True)
 # Braces inside a string never increment container depth.
 assert parse(json.dumps(dict(text='['*100)).encode(),discovery=True)['text']=='['*100

def test_65_rejected_before_parse_and_in_independent_object_walk():
 for action in (lambda:parse(json.dumps(deep(65)).encode(),discovery=True),lambda:bound(deep(65),discovery=True)):
  with pytest.raises(TaskError) as e:action()
  assert e.value.resource_limit==dict(stage='json',category='json_depth',configured=64,observed_min=65)

@pytest.mark.parametrize('encoding',['json','sse'])
def test_discovery_http_boundary_counts_whole_wire_envelope(encoding):
 for depth in (64,65):
  # The JSON-RPC root and result object consume two container levels.
  reply=Response(dict(jsonrpc='2.0',id=1,result=dict(metadata=deep(depth-2))))
  if encoding=='sse':reply.raw=b'data: '+reply.raw+b'\n\n';reply.headers=[(b'content-type',b'text/event-stream')]
  if depth==64:assert read_body(reply,1,lambda:False,discovery=True)['id']==1
  else:
   with pytest.raises(TaskError) as e:read_body(reply,1,lambda:False,discovery=True)
   assert e.value.resource_limit==dict(stage='json',category='json_depth',configured=64,observed_min=65)

def test_schema_structural_depth_64_but_construct_policy_and_ref_cycles_unchanged():
 s={'type':'string'}
 for _ in range(63):s={'not':s}
 assert nesting(s)==64;validate_schema(s)
 with pytest.raises(TaskError):validate_schema({'not':s})
 for field,value in [('pattern','.*'),('$ref','https://untrusted.invalid/schema')]:
  with pytest.raises(TaskError):validate_schema({field:value})
 with pytest.raises(TaskError):validate_schema({'$defs':{'loop':{'$ref':'#/$defs/loop'}},'$ref':'#/$defs/loop'})

def test_byte_node_collection_and_schema_sizes_unchanged():
 for action in (lambda:parse(b' '*262145,discovery=True),lambda:bound({'values':list(range(8191))},discovery=True),lambda:bound(list(range(8193)),discovery=True),lambda:validate_schema(dict(type='object',description='x'*32768))):
  with pytest.raises(TaskError) as e:action()
  assert e.value.code=='MCP_REMOTE_DATA_LIMIT'
 for tool in representative_definitions():definition(tool)
 tool=copy.deepcopy(representative_definitions()[0]);tool['name']='create_issue'
 with pytest.raises(TaskError):definition(tool)

def test_non_discovery_and_stdio_depths_do_not_inherit_64():
 with pytest.raises(TaskError) as e:parse(json.dumps(deep(17)).encode())
 assert e.value.resource_limit['configured']==16
 with pytest.raises(TaskError) as e:bound(deep(17),stage='result')
 assert e.value.resource_limit['configured']==16
 with pytest.raises(TaskError):parse_frame(json.dumps(dict(jsonrpc='2.0',result=deep(8))).encode())
 with pytest.raises(TaskError):parameters('list_issues',dict(owner='example',repo='demo',state='OPEN',perPage=1,extra=deep(17)))

def test_sse_and_total_byte_limits_not_raised_for_discovery():
 class R:
  headers=[(b'content-type',b'text/event-stream')]
  def iter_stream(self):yield b'data: '+b'x'*65531
 with pytest.raises(TaskError) as e:read_body(R(),1,lambda:False,discovery=True)
 assert e.value.resource_limit['configured']==65536 and e.value.resource_limit['category']=='sse_line_bytes'

def test_http_carrier_selects_discovery_only_from_trusted_method():
 from contextlib import contextmanager
 from unittest.mock import patch
 v=dict(jsonrpc='2.0',id=1,result=dict(_meta=deep(20)))
 class P:
  @contextmanager
  def stream(self,*a,**k):yield Response(v)
  def close(self):pass
 for method,allowed in [('server/discover',True),('tools/call',False)]:
  pipe=HttpPipe(dict(endpoint='https://api.githubcopilot.com/mcp/readonly',protocol='2026-07-28',secret=SECRET));pipe.pool.close();pipe.pool=P()
  try:
   raw=dict(jsonrpc='2.0',id=1,method=method,params=dict(name='list_issues',arguments={}))
   if allowed:pipe.send(json.dumps(raw).encode());assert pipe.inbox.get_nowait()==v
   else:
    with pytest.raises(TaskError) as e:pipe.send(json.dumps(raw).encode())
    assert e.value.resource_limit['configured']==16
  finally:pipe.close()
