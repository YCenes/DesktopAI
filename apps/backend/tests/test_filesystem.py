import json,os,tempfile,time,ctypes
from pathlib import Path
from dataclasses import asdict,replace
from uuid import uuid4
import pytest
from nova.domain import filesystem as f
from nova.domain.tasks import TaskError,ActionRequest
from nova.application.tasks import TaskService
from nova.application.tools import ToolRegistry
from nova.infrastructure.windows_tools import WindowsTools
from nova.infrastructure.capability_store import CapabilityStore

@pytest.fixture
def setup():
 with tempfile.TemporaryDirectory(prefix='can-fs-test-',dir=Path(__file__).resolve().parents[3]) as d:
  base=Path(d);data=base/'data';data.mkdir();(data/'notlar.txt').write_text('Türkçe sentetik örnek',encoding='utf-8')
  service=TaskService(base/'tasks.sqlite3',registry=ToolRegistry(WindowsTools()))
  fs=service.filesystem;fs.store=CapabilityStore(base/'roots.sqlite3',key=b'x'*32)
  state=fs.admit(fs.root_preview(str(data))['ticket']);root=state['roots'][0]
  fs.configure(root['root_id'],state['revision'],list(f.CATEGORIES))
  try:yield service,fs,data,root['root_id']
  finally:service.close()

def ref(fs,r,p=''):return fs.select(r,p)['reference']
def run(service,tool,args,approve=True):
 fs=service.filesystem;p=fs.preview('windows.'+tool,args);task=fs.submit(p['ticket'],str(uuid4()))
 if task['approval'] and approve:task=service.respond(task['action']['task_id'],task['approval']['approval_id'],True)
 return task

def test_actual_authenticated_api_sqlite_roundtrip():
 from filesystem_fixture import fixture
 v=fixture();assert len(v['tasks'])==8 and all(t['status']=='succeeded' for t in v['tasks'])

@pytest.mark.parametrize('name',['../x','a/b','C:abc','x:ads','CON.txt','LPT¹.txt','nul','x.','x ','secret.txt','.ssh','a\\b','', 'x\0.txt'])
def test_names_rejected(name):
 with pytest.raises(TaskError):f.name(name)

def test_known_folders_and_existing_tools_unchanged(setup):
 s,fs,p,r=setup
 for folder in ('desktop','documents'):
  actual=fs.windows.platform().known_folder(folder);assert actual.is_absolute()
 assert s.registry.resolve('windows.search_files').allowed_scopes==('windows.files',)
 from nova.domain.planning import READ_TOOLS
 assert not set(f.TOOLS)&set(READ_TOOLS)

def test_utf8_metadata_limits_and_content_privacy(setup):
 s,fs,p,r=setup;source=ref(fs,r,'notlar.txt')
 task=run(s,'read_text_file',dict(source=source));d=task['result']['details'];ticket=d['content_ticket']
 assert fs.get_content(ticket)['text']=='Türkçe sentetik örnek'
 assert 'Türkçe sentetik örnek' not in json.dumps(s.list_tasks(),ensure_ascii=False)
 fs.content[ticket]['expires']=0
 with pytest.raises(TaskError,match='süresi'):fs.get_content(ticket)
 for data,code in [(b'\xff','FS_ENCODING'),(b'a\0','FS_ENCODING')]:
  (p/'notlar.txt').write_bytes(data);t=run(s,'read_text_file',dict(source=ref(fs,r,'notlar.txt')))
  assert t['status']=='failed' and t['error_code']==code
 (p/'notlar.txt').write_bytes(b'a'*12289)
 with pytest.raises(TaskError) as e:fs.preview('windows.read_text_file',dict(source=ref(fs,r,'notlar.txt')))
 assert e.value.code=='FS_FILE_LIMIT'

def test_bounded_listing_and_history(setup):
 s,fs,p,r=setup
 for i in range(60):(p/f'entry{i}.txt').write_text('x')
 t=run(s,'list_directory',dict(directory=ref(fs,r),limit=50));d=t['result']['details']
 assert len(d['entries'])<=50 and not d['complete'] and d['reason'] in ('count','result_bytes')
 h=s.history(False);assert len(json.dumps(h,ensure_ascii=False).encode())<=49152
 assert not h['tasks'][0]['result']['details']['entries']
 assert s.view(t['action']['task_id'])['result']['details']['entries']

def test_strict_contracts_and_source_identity_change(setup):
 s,fs,p,r=setup;source=ref(fs,r,'notlar.txt')
 with pytest.raises(TaskError):f.arguments('windows.read_text_file',{'source':source,'overwrite':True})
 preview=fs.preview('windows.read_text_file',{'source':source});(p/'notlar.txt').write_text('changed')
 with pytest.raises(TaskError) as e:fs.submit(preview['ticket'],str(uuid4()))
 assert e.value.code=='FS_IDENTITY_CHANGED'
 parent=ref(fs,r);bad={**parent,'identity_sha256':'0'*64}
 with pytest.raises(TaskError):fs.preview('windows.create_directory',dict(destination=dict(parent=bad,name='X')))

def test_mutations_explicit_approval_no_overwrite_and_replay(setup):
 s,fs,p,r=setup;parent=ref(fs,r)
 t=run(s,'create_text_file',dict(destination=dict(parent=parent,name='yeni.txt'),**fs.stage('yeni veri')),False)
 assert t['status']=='awaiting_approval' and not (p/'yeni.txt').exists()
 assert str(p/'yeni.txt') in t['approval']['expected_effect']
 s.respond(t['action']['task_id'],t['approval']['approval_id'],True)
 assert (p/'yeni.txt').read_text()=='yeni veri'
 with pytest.raises(TaskError):s.respond(t['action']['task_id'],t['approval']['approval_id'],True)
 t=run(s,'create_text_file',dict(destination=dict(parent=parent,name='yeni.txt'),**fs.stage('replacement')))
 assert t['status']=='failed' and t['error_code']=='FS_DESTINATION_EXISTS' and (p/'yeni.txt').read_text()=='yeni veri'

def test_parent_change_stale_permission_and_proposal(setup):
 s,fs,p,r=setup;(p/'parent').mkdir();parent=ref(fs,r,'parent')
 t=run(s,'create_directory',dict(destination=dict(parent=parent,name='X')),False)
 (p/'parent').rename(p/'old');(p/'parent').mkdir()
 with pytest.raises(TaskError):s.respond(t['action']['task_id'],t['approval']['approval_id'],True)
 assert not (p/'parent'/'X').exists()
 preview=fs.preview('windows.get_file_info',dict(source=ref(fs,r)))
 fs.configure(r,fs.state()['revision'],[])
 with pytest.raises(TaskError):fs.submit(preview['ticket'],str(uuid4()))

def test_hardlinks_and_reparse_rejected(setup):
 s,fs,p,r=setup;os.link(p/'notlar.txt',p/'linked.txt')
 with pytest.raises(TaskError) as e:fs.select(r,'linked.txt')
 assert e.value.code=='FS_HARDLINK_DENIED'
 from nova.infrastructure.windows_native import WindowsNative
 from nova.infrastructure.windows_filesystem import WindowsFilesystem
 # Repository-owned temporary target only; Windows junction via reviewed API.
 import _winapi
 target=p/'target';target.mkdir();junction=p/'junction';_winapi.CreateJunction(str(target),str(junction))
 with pytest.raises(TaskError) as e:fs.select(r,'junction')
 assert e.value.code=='REPARSE_DENIED'

def test_partial_write_preserved_and_cancellation(setup,monkeypatch):
 s,fs,p,r=setup;parent=ref(fs,r);original=fs.native.write
 def short(handle,data,check):
  original(handle,data[:1],check);e=TaskError('FS_PARTIAL_WRITE','partial');e.bytes_written=1;raise e
 monkeypatch.setattr(fs.native,'write',short)
 t=run(s,'create_text_file',dict(destination=dict(parent=parent,name='partial.txt'),**fs.stage('abcdef')))
 assert t['status']=='failed' and t['result']['details']['effect']=='partial' and (p/'partial.txt').read_bytes()==b'a'
 t=run(s,'create_directory',dict(destination=dict(parent=parent,name='cancelled')),False)
 s.cancel(t['action']['task_id']);assert not (p/'cancelled').exists()

def test_cross_volume_rename_and_collisions(setup):
 s,fs,p,r=setup;(p/'exists.txt').write_text('preserve')
 t=run(s,'rename_path',dict(source=ref(fs,r,'notlar.txt'),parent=ref(fs,r),new_name='exists.txt'))
 assert t['status']=='failed' and t['error_code']=='FS_DESTINATION_EXISTS' and (p/'exists.txt').read_text()=='preserve'
 with fs.native.guard(p,parent=True) as parent,fs.native.guard(p/'notlar.txt',rename=True) as source:
  parent.volume=source.volume+1
  with pytest.raises(TaskError) as e:fs.native.rename(source,parent,'new.txt')
  assert e.value.code=='FS_CROSS_VOLUME'

def test_expiry_and_restart_do_not_restore_permissions(setup):
 s,fs,p,r=setup;preview=fs.preview('windows.get_file_info',dict(source=ref(fs,r)));fs.previews[preview['ticket']]['expires']=0
 with pytest.raises(TaskError):fs.submit(preview['ticket'],str(uuid4()))
 from nova.application.filesystem import FilesystemService
 other=FilesystemService(s,store=CapabilityStore(fs.store.path,key=b'x'*32))
 try:assert other.state()['roots'][0]['permissions']==[] and not other.content and not other.previews
 finally:other.close()

@pytest.mark.parametrize('path',['../outside','a/../x','C:/Windows','//server/share','file.txt:stream','a\\b','NUL.txt'])
def test_paths_fail_before_access(setup,path):
 s,fs,p,r=setup
 with pytest.raises(TaskError):fs.select(r,path)

def test_root_location_denials_without_network_or_file_access(setup):
 s,fs,p,r=setup
 for path in ('C:/',str(Path.home()),str(fs.windows.platform().windows_directory()),'//server/share'):
  with pytest.raises(TaskError):fs.root_preview(path)

def test_independent_destination_permission_and_stale_approval(setup):
 s,fs,p,r=setup
 second=p.parent/'second';second.mkdir()
 state=fs.admit(fs.root_preview(str(second))['ticket']);r2=state['roots'][-1]['root_id']
 fs.configure(r2,state['revision'],['metadata'])
 with pytest.raises(TaskError) as e:fs.preview('windows.copy_file',dict(source=ref(fs,r,'notlar.txt'),destination=dict(parent=ref(fs,r2),name='copy.txt')))
 assert e.value.code=='FS_PERMISSION_DENIED'
 args=dict(destination=dict(parent=ref(fs,r),name='stale'))
 t=run(s,'create_directory',args,False)
 fs.configure(r,fs.state()['revision'],['metadata'])
 with pytest.raises(TaskError):s.respond(t['action']['task_id'],t['approval']['approval_id'],True)
 assert not (p/'stale').exists()

def test_native_timeout_retains_unknown_without_retry(setup,monkeypatch):
 import threading
 s,fs,p,r=setup;s.execution.native_timeout=.03
 ended=threading.Event();release=threading.Event();original=fs.native.write;calls=[]
 def delayed(h,data,check):
  calls.append(1);release.wait(2)
  try:return original(h,data,check)
  finally:ended.set()
 monkeypatch.setattr(fs.native,'write',delayed)
 try:
  task=run(s,'create_text_file',dict(destination=dict(parent=ref(fs,r),name='uncertain.txt'),**fs.stage('synthetic')))
  assert task['status']=='unknown' and task['result'] is None and len(calls)==1
 finally:release.set();assert ended.wait(3)
 assert s.view(task['action']['task_id'])['status']=='unknown'
 assert len(calls)==1

def test_copy_invalid_utf8_is_not_deleted_or_retried(setup):
 s,fs,p,r=setup;(p/'bad.txt').write_bytes(b'\xff')
 t=run(s,'copy_file',dict(source=ref(fs,r,'bad.txt'),destination=dict(parent=ref(fs,r),name='copy.txt')))
 assert t['status']=='failed' and t['error_code']=='FS_ENCODING' and t['result']['details']['effect']=='partial'
 assert (p/'copy.txt').exists()

def test_buffer_bounds_content_integrity_and_expiration(setup):
 s,fs,p,r=setup
 staged=fs.stage('sentetik')
 bad={**staged,'content_sha256':'0'*64}
 with pytest.raises(TaskError):fs.preview('windows.create_text_file',dict(destination=dict(parent=ref(fs,r),name='bad.txt'),**bad))
 fs.content[staged['content_ticket']]['expires']=0
 with pytest.raises(TaskError):fs.preview('windows.create_text_file',dict(destination=dict(parent=ref(fs,r),name='bad.txt'),**staged))
 fs.cleanup()
 for i in range(16):fs.stage(str(i))
 with pytest.raises(TaskError) as e:fs.stage('over-limit')
 assert e.value.code=='FS_CONTENT_LIMIT'

def test_clock_deadline_cancellation_and_no_cloud(setup):
 s,fs,p,r=setup
 a=ActionRequest(str(uuid4()),str(uuid4()),'windows.create_directory',f.arguments('windows.create_directory',dict(destination=dict(parent=ref(fs,r),name='deadline'))),'windows.filesystem.create')
 with pytest.raises(TaskError) as e:fs.execute(a,time.monotonic()-1,s.policy.version)
 assert e.value.code=='FS_TIMEOUT' and not (p/'deadline').exists()
 fs.cancelled.add(a.task_id)
 with pytest.raises(TaskError) as e:fs.execute(a,time.monotonic()+1,s.policy.version)
 assert e.value.code=='FS_CANCELLED'

def test_local_chat_does_not_submit_filesystem_context_to_provider(tmp_path):
 from nova.infrastructure.chat_runtime import ChatRuntime
 runtime=ChatRuntime(tmp_path/'budget',mode='fake')
 try:
  chat=runtime.get();chat.configure(True,chat.catalog.public()[0]['model_id'],'1','0.01',True)
  def forbidden(*a,**k):raise AssertionError('No cloud for filesystem')
  chat.provider.complete=forbidden
  for goal in ('Seçtiğim metin dosyasını oku.','Bu dosyanın adını değiştir.','Dosyayı sil.','Notlar.txt dosyasının üzerine yaz.','Metin dosyasını çalıştır.','Dosyaya metni kaydet.'):
   v=chat.start(str(uuid4()),goal);assert v['status']=='succeeded' and v['external_calls']==0 and v['source']=='local'
  assert chat.store.summary()['requests']==0
 finally:runtime.close()

def test_existing_native_measurement_after_filesystem_permission_generation(setup):
 s,fs,p,r=setup
 from nova.domain.system_tools import EmptyArguments,MemoryData
 fs.windows.system.memory=lambda:MemoryData('memory',8*2**30,2*2**30,6*2**30,75.)
 policy=fs.windows.system_permissions;state=policy.view()
 policy.configure(state['revision'],True,False,False)
 action=ActionRequest(str(uuid4()),str(uuid4()),'windows.get_memory_info',EmptyArguments(),'windows.system.read')
 from nova.domain.system_tools import SYSTEM_TOOLS
 action=replace(action,scope=SYSTEM_TOOLS[action.tool_id])
 result=s.create(action)
 assert result['status']=='succeeded' and result['result']['details']['data']['utilization_percent']==75.

def test_filtered_listing_is_explicitly_incomplete(setup):
 s,fs,p,r=setup;(p/'secret.txt').write_text('synthetic')
 t=run(s,'list_directory',dict(directory=ref(fs,r),limit=50))
 assert not t['result']['details']['complete'] and t['result']['details']['reason']=='policy'
 assert all(e['name']!='secret.txt' for e in t['result']['details']['entries'])

def test_signed_root_tampering_fails_closed(setup):
 s,fs,p,r=setup
 with fs.store.transaction() as db:
  value=fs.store.get(db,'filesystem-roots');value['roots'][0]['path']=str(p.parent)
  db.execute('UPDATE records SET body=? WHERE key=?',(json.dumps(value),'filesystem-roots'))
 with pytest.raises(TaskError) as e:fs.state()
 assert e.value.code=='CAPABILITY_STORE_INVALID'

def test_content_stage_route_is_narrow_and_decoded_size_is_still_bounded():
 from fastapi.testclient import TestClient
 from nova.api.app import create_app
 from nova.infrastructure.config import Settings
 with tempfile.TemporaryDirectory(prefix='can-fs-body-',dir=Path(__file__).resolve().parents[3]) as d:
  app=create_app(Settings('a'*64,43210,task_database=Path(d)/'tasks',permission_management_token='b'*64))
  with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'a'*64,'x-can-permission-token':'b'*64}) as c:
   large={'text':'\t'*12288}
   assert len(json.dumps(large).encode())>16384
   assert c.post('/api/v1/plans/filesystem/content-stage',json=large).status_code==200
   assert c.post('/api/v1/plans/filesystem/content-stage',json={'text':'x'*12289}).status_code==422
   assert c.post('/api/v1/text',json=large).status_code==413

def test_approval_monotonic_expiry_and_historical_paths_after_root_removal(setup):
 s,fs,p,r=setup
 task=run(s,'create_directory',dict(destination=dict(parent=ref(fs,r),name='expired')),False)
 original=fs.clock;now=original();fs.clock=lambda:now+121
 with pytest.raises(TaskError) as e:s.respond(task['action']['task_id'],task['approval']['approval_id'],True)
 assert e.value.code=='FS_APPROVAL_EXPIRED' and not (p/'expired').exists()
 fs.clock=original
 task=run(s,'create_directory',dict(destination=dict(parent=ref(fs,r),name='history')))
 fs.configure(r,fs.state()['revision'],[],True)
 assert fs.task_paths(task['action']['task_id'])['paths']==[str(p/'history')]
 assert s.view(task['action']['task_id'])['result']['details']['paths']==[str(p/'history')]

def test_reviewed_voice_uses_local_filesystem_route_without_execution(tmp_path):
 from nova.infrastructure.chat_runtime import ChatRuntime
 from nova.application.voice import VoiceService
 from test_voice import Audio,Speech,record,wait
 runtime=ChatRuntime(tmp_path/'budget')
 service=VoiceService(Audio(),Speech(),runtime.get,review_required=True)
 try:
  session=record(service);assert wait(service)['state']=='reviewing' and runtime.service is None
  service.confirm(session,'Seçtiğim metin dosyasını oku.');value=wait(service)
  assert value['routing']['kind']=='filesystem_request' and value['routing']['operation']=='read_text_file'
  assert runtime.get().store.summary()['requests']==0
 finally:service.close();runtime.close()

def test_bounded_history_cursor_preserves_older_records(setup):
 s,fs,p,r=setup;source=ref(fs,r,'notlar.txt');ids=set()
 for i in range(22):ids.add(run(s,'get_file_info',dict(source=source))['action']['task_id'])
 page=s.history(False);assert page['has_more'] and page['next_cursor']
 seen={t['action']['task_id'] for t in page['tasks']}
 assert len(json.dumps(page,ensure_ascii=False).encode())<49152
 older=s.history(False,before=page['next_cursor'])
 more={t['action']['task_id'] for t in older['tasks']}
 assert not seen&more and seen|more==ids and not older['has_more']
 assert s.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0]==22

@pytest.mark.parametrize('goal,op',[
 ('Belgeler klasörümün içeriğini göster.','list_directory'),('Masaüstümde Ders Notları adında bir klasör oluştur.','create_directory'),
 ('Seçtiğim metin dosyasını oku.','read_text_file'),('Bu dosyanın bilgilerini göster.','get_file_info'),
 ('Bu dosyanın adını Türkçe.txt olarak değiştir.','rename_path'),('Notlar.txt dosyasını Belgeler klasörüne kopyala.','copy_file')])
def test_natural_language(goal,op):
 from nova.domain.router import IntentRouter
 from nova.api.routing_schemas import RoutingView
 from nova.domain.routing import public
 from pydantic import TypeAdapter
 _,route,eligible=IntentRouter().resolve(goal)
 assert route.kind=='filesystem_request' and route.operation==op and not eligible
 TypeAdapter(RoutingView).validate_python(public(route))

@pytest.mark.parametrize('goal',['Seçtiğim dosyayı okuma.','"Seçtiğim dosyayı oku"','Varsay ki metin dosyasını oku.','Bu dosyanın adını değiştir.','Dosyayı sil.','Dosyayı oku ve klasör oluştur.'])
def test_negative_ambiguous_unsupported_never_execute_or_call_model(goal):
 from nova.domain.router import IntentRouter
 _,r,eligible=IntentRouter().resolve(goal)
 assert r.kind!='filesystem_request' and not eligible
