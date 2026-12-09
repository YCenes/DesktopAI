import pytest
from nova.domain.github_mcp import tool_error,parameters,normalize,TOOLS
from nova.domain.tasks import TaskError
from github_file_fixture import fixture
from github_contract_fixture import definitions
from test_github_mcp import response

def test_file_error_and_reference_api_sqlite_roundtrip_no_retry():
 data=fixture();assert data['tasks'][-1]['result']['details']['data']['items']==[]

@pytest.mark.parametrize('ref',['refs/heads/main','refs/tags/v1','refs/heads/feature/test'])
def test_explicit_refs_still_valid(ref):
 assert parameters('get_file_contents',dict(owner='example',repo='demo',path='README.md',ref=ref))['ref']==ref

@pytest.mark.parametrize('text',['failed to resolve git reference: secret value','failed to inspect repository file: secret value','failed to get file contents secret value','fake authorization\r\nsecret value','x'*3000])
def test_tool_errors_are_non_authoritative_bounded_categories(text):
 with pytest.raises(TaskError) as e:tool_error(dict(isError=True,content=[dict(type='text',text=text)]),dict(http_status=200))
 assert e.value.code=='MCP_TOOL_ERROR' and len(e.value.message)<=512
 assert 'secret value' not in e.value.message and '\r' not in e.value.message and 'HTTP 200' in e.value.message

def test_file_limits_and_unsafe_content_still_rejected():
 args=parameters('get_file_contents',dict(owner='example',repo='demo',path='README.md',ref='refs/heads/main'))
 base=dict(uri='repo://example/demo/refs/heads/main/contents/README.md',mimeType='text/plain',text='x'*12288)
 d=dict(content=[dict(type='resource',resource=base)])
 assert len(normalize(TOOLS[0],args,response(d,d['content']),definitions()[0],'').data['text'])==12288
 for change in (dict(text='x'*12289),dict(blob='YWJj'),dict(uri='repo://example/demo/refs/heads/other/contents/README.md'),dict(mimeType='image/png'),dict(text='\0')):
  data=dict(content=[dict(type='resource',resource={**base,**change})])
  with pytest.raises(TaskError):normalize(TOOLS[0],args,response(data,data['content']),definitions()[0],'')
