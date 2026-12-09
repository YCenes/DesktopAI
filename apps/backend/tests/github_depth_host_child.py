"""Test-only HTTP substitution; delegates to the real -I -S desktop bootstrap.

No production test switch, user store, real PAT or external network is used.
"""
import sys,os,json,runpy,socket,hashlib
from pathlib import Path
from contextlib import contextmanager

root=Path(__file__).resolve().parents[3]
assert sys.flags.isolated and sys.flags.no_site
sys.path[:0]=[str(root/'apps/backend/src'),str(root/'.venv/Lib/site-packages'),str(Path(__file__).parent)]
from nova.integrations.mcp_http import HttpPipe
from nova.domain import github_mcp as domain
from nova.integrations import mcp_http
from nova.infrastructure.capability_store import CapabilityStore
from github_contract_fixture import Pool,Response
from github_depth_fixture import representative_definitions

folder=Path(os.environ['NOVA_TASK_DATA_DIR']);folder.mkdir(parents=True,exist_ok=True)
historical=dict(diagnostic_id='00000000-0000-4000-8000-000000000001',operation='listing',error_code='MCP_REMOTE_DATA_LIMIT',category='unknown',method='tools/list',http_status=200,response_kind='sse',jsonrpc_error_code=None,server_versions=None,unrecognized_version=False,resource_limit=dict(stage='json',category='json_depth',configured=16,observed_min=17),validation_locations=[],credential_revision=1,recorded_at_ms=1000)
store=CapabilityStore(folder/'mcp-admissions.sqlite3')
with store.transaction() as db:store.put(db,'github:connection-diagnostic',historical)
store.close()
requests=[];list_count=0
file_formats='--files' in sys.argv
report=dict(isolated=sys.flags.isolated,no_site=sys.flags.no_site,executable=sys.executable,base_executable=sys._base_executable,
 modules={m.__name__:dict(file=str(Path(m.__file__).resolve()),sha256=hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()) for m in (domain,mcp_http)},discovery_depth=domain.DISCOVERY_JSON_DEPTH,requests=requests)
def save(): (folder/'runtime-evidence.json').write_text(json.dumps(report),encoding='utf8')
class Controlled(Pool):
 @contextmanager
 def stream(self,method,url,headers,content,extensions):
  global list_count
  request=json.loads(content);requests.append(request['method']);save()
  assert request['method'] in (('server/discover','tools/list','tools/call') if file_formats else ('server/discover','tools/list')), 'No tool dispatch allowed'
  if request['method']=='server/discover':
   with super().stream(method,url,headers,content,extensions) as response:yield response
  elif request['method']=='tools/call':
   assert request['params']['name']=='get_file_contents'
   self.pipe.authorize(lambda:None)
   args=request['params']['arguments'];assert args==dict(owner='example',repo='demo',path='.gitignore',ref='refs/heads/main')
   uri='repo://Example/DeMo/refs/heads/main/contents/.gitignore'
   if requests.count('tools/call')==2:uri+='-wrong'
   content=[dict(type='text',text='successfully downloaded text file (SHA: '+'a'*40+')'),dict(type='resource',resource=dict(uri=uri,mimeType='Text/Plain; Charset="UTF-8"',text='Sentetik UTF-8 Türkçe\n'))]
   response=Response(dict(jsonrpc='2.0',id=request['id'],result=dict(resultType='complete',isError=False,content=content,structuredContent=dict(content=content))))
   response.raw=b'data: '+response.raw+b'\n\n';response.headers=[(b'content-type',b'text/event-stream')]
   yield response
  else:
   list_count+=1
   data=dict(resultType='complete',cacheScope='private',ttlMs=0,tools=representative_definitions())
   if list_count>1:
    nested='value'
    for _ in range(63):nested=[nested]
    data['_meta']=nested # JSON-RPC root + result + 63 = depth65.
   response=Response(dict(jsonrpc='2.0',id=request['id'],result=data))
   response.raw=b'data: '+response.raw+b'\n\n';response.headers=[(b'content-type',b'text/event-stream')]
   yield response
original=HttpPipe.__init__
def init(self,configuration):original(self,configuration);self.pool.close();self.pool=Controlled(self)
HttpPipe.__init__=init
# A missed fixture would fail before sending any real authenticated request.
original_connect=socket.socket.connect
def deny_external(self,address):
 if type(address) is tuple and address[0] in ('127.0.0.1','::1'):return original_connect(self,address)
 raise AssertionError('External connection forbidden in desktop fixture')
socket.socket.connect=deny_external
save()
runpy.run_path(str(root/'scripts/dev_backend.py'),run_name='__main__')
