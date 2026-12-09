"""Public-source-shaped fixtures, never reconstructed hosted response bodies."""
import copy,json
import pytest
from nova.domain.github_mcp import normalize,TOOLS,parameters
from nova.domain.tasks import TaskError
from github_contract_fixture import definitions

def test_official_formats_through_real_sdk_sse_authenticated_api_and_sqlite():
 from github_file_fixture import fixture
 data=fixture(file_formats=True)
 assert data['tasks'][0]['result']['details']['data']['path']=='.gitignore'
 assert data['tasks'][1]['result']['details']['data']['text']==''
 assert data['tasks'][3]['error_code']=='MCP_REMOTE_FILE_UNSUPPORTED'
 assert data['tasks'][4]['result']['details']['data']['items']==[]

ARGS=dict(owner='example',repo='demo',path='.gitignore',ref='refs/heads/main')
def result(text='synthetic UTF-8: Türkçe\n',uri='repo://Example/DeMo/refs/heads/main/contents/.gitignore',mime='text/plain; charset=utf-8',structured=True):
 r=dict(uri=uri,text=text)
 if mime is not None:r['mimeType']=mime
 content=[dict(type='text',text='successfully downloaded text file (SHA: '+'a'*40+')'),dict(type='resource',resource=r)]
 out=dict(resultType='complete',isError=False,content=content)
 if structured:out['structuredContent']=dict(content=copy.deepcopy(content))
 return out
def run(value,args=ARGS):return normalize(TOOLS[0],parameters('get_file_contents',args),value,definitions()[0],'')

@pytest.mark.parametrize('structured',[True,False])
@pytest.mark.parametrize('text',['small UTF-8 Türkçe\n',''])
def test_status_embedded_text_modern_and_standard_empty_and_repository_case(structured,text):
 value=result(text=text,structured=structured)
 assert run(value).data==dict(kind='file',path='.gitignore',reference='refs/heads/main',text=text,completeness='complete')

def test_metadata_projection_and_strict_json_mirror():
 value=result();value['content'][1]['annotations']={'audience':['user']}
 value['content'][1]['resource']['_meta']={'public':'ignored metadata, never authority'}
 assert run(value).data['text']
 value=result();value['content']=[dict(type='text',text=json.dumps(value['structuredContent']))];assert run(value).data['text']
 value['content'][0]['text']='{}'
 with pytest.raises(TaskError) as e:run(value)
 assert '[content_mismatch]' in e.value.message

def test_uri_component_encoding_without_reference_or_path_case_folding():
 args={**ARGS,'path':'docs/örnek file.txt','ref':'refs/heads/feature/test'}
 value=result(uri='repo://example/demo/refs/heads/feature%2ftest/contents/docs/%C3%B6rnek%20file.txt')
 assert run(value,args).data['path']==args['path']
 value=result(uri='repo://example/demo/sha/'+'A'*40+'/contents/.gitignore')
 assert run(value,{k:v for k,v in {**ARGS,'sha':'a'*40}.items() if k!='ref'}).data['reference']=='a'*40

@pytest.mark.parametrize('uri',[
 'repo://other/demo/refs/heads/main/contents/.gitignore',
 'repo://example/other/refs/heads/main/contents/.gitignore',
 'repo://example/demo/refs/heads/Main/contents/.gitignore',
 'repo://example/demo/refs/heads/main/contents/.Gitignore',
 'repo://example/demo/sha/'+'a'*40+'/contents/.gitignore',
 'repo://example/demo/refs/heads/main/contents/%252Egitignore',
 'repo://example/demo/refs/heads/main/contents/.gitignore?x=1',
 'repo://example/demo/refs/heads/main/contents/.gitignore#x',
 'repo://example/demo/refs/heads/main/contents/%GG',
 'https://example.invalid/file',
])
def test_uri_mismatch_is_closed_and_non_sensitive(uri):
 with pytest.raises(TaskError) as e:run(result(uri=uri))
 assert e.value.code=='MCP_REMOTE_FILE_UNSUPPORTED' and '[uri_mismatch]' in e.value.message
 assert uri not in e.value.message

@pytest.mark.parametrize('mime,category',[('application/octet-stream','mime'),('image/png','mime'),('text/plain; charset=utf-16','encoding'),('text/plain; charset=iso-8859-1','encoding')])
def test_mime_and_encoding_still_rejected(mime,category):
 with pytest.raises(TaskError) as e:run(result(mime=mime))
 assert f'[{category}]' in e.value.message

def test_omitted_mime_and_capitalized_utf8_are_valid_text_resource_contents():
 for mime in (None,'Text/Plain; Charset="UTF-8"'):assert run(result(mime=mime)).data['text']

@pytest.mark.parametrize('mode,category',[('binary','representation'),('link','representation'),('directory','representation'),('multiple','ambiguous'),('oversize','size'),('surrogate','encoding'),('nul','encoding'),('ref_fallback','unsafe_reference')])
def test_unavailable_or_unsafe_files_are_not_repaired(mode,category):
 value=result()
 if mode=='binary':value['structuredContent']['content'][1]['resource'].update(blob='YWJj')
 if mode=='link':value['structuredContent']['content'][1]=dict(type='resource_link',uri='https://example.invalid/file',name='file')
 if mode=='directory':value['structuredContent']=[]
 if mode=='multiple':value['structuredContent']['content'].append(copy.deepcopy(value['structuredContent']['content'][1]))
 if mode=='oversize':value=result(text='x'*12289)
 if mode=='surrogate':value=result(text='\ud800')
 if mode=='nul':value=result(text='\0')
 if mode=='ref_fallback':
  value['content'][0]['text']='provided ref absent; default branch was used';value['structuredContent']['content'][0]=value['content'][0]
 with pytest.raises(TaskError) as e:run(value)
 assert e.value.code=='MCP_REMOTE_FILE_UNSUPPORTED' and f'[{category}]' in e.value.message
