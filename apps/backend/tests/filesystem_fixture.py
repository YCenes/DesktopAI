"""Actual Windows primitives + authenticated desktop API; synthetic isolated data."""
import sys,json,tempfile
from pathlib import Path
from uuid import uuid4
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))

def fixture():
 from fastapi.testclient import TestClient
 from nova.api.app import create_app
 from nova.infrastructure.config import Settings
 from nova.infrastructure.capability_store import CapabilityStore
 from nova.api.task_schemas import TaskView
 repo=Path(__file__).resolve().parents[3]
 with tempfile.TemporaryDirectory(prefix='can-fs-fixture-',dir=repo) as d:
  base=Path(d);data=base/'data';data.mkdir();(data/'sample.txt').write_text('sentetik Türkçe metin',encoding='utf-8')
  app=create_app(Settings('a'*64,43210,task_database=base/'tasks.sqlite3',budget_database=base/'budget',permission_management_token='b'*64,chat_mode='fake'))
  out={'previews':[],'tasks':[],'states':[],'selections':[],'routes':[]}
  with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'a'*64,'x-can-permission-token':'b'*64}) as c:
   service=app.state.tasks.get();fs=service.filesystem;fs.store=CapabilityStore(base/'roots.sqlite3',key=b'x'*32)
   def post(op,payload):
    r=c.post('/api/v1/plans/filesystem/'+op,json=payload)
    assert r.status_code==200,(op,r.status_code,r.text)
    return r.json()
   assert c.get('/api/v1/plans/filesystem/state',headers={'x-can-permission-token':'bad'}).status_code==403
   root_preview=post('root-preview',dict(path=str(data),known_folder=None));out['root_preview']=root_preview
   admitted=post('root-admit',dict(ticket=root_preview['ticket']));out['states'].append(admitted)
   root=admitted['roots'][0];assert not root['permissions'] and not service.list_tasks()
   state=post('permissions',dict(root_id=root['root_id'],revision=admitted['revision'],permissions=['metadata','read_text','create','rename','copy','move'],remove=False));out['states'].append(state)
   directory=post('select',dict(root_id=root['root_id'],relative_path=''));source=post('select',dict(root_id=root['root_id'],relative_path='sample.txt'));out['selections']=[directory,source]
   def run(goal,sel=source,folder=directory,dest=None,content=None):
    route=c.post('/api/v1/text',json={'text':goal}).json()['routing'];assert route['kind']=='filesystem_request',route;out['routes'].append(route)
    before=len(service.list_tasks());preview=post('goal',dict(text=goal,selection=sel['reference'] if sel else None,directory=folder['reference'] if folder else None,destination=dest['reference'] if dest else None,content=content));out['previews'].append(preview)
    assert len(service.list_tasks())==before
    task=post('submit',dict(ticket=preview['ticket'],request_id=str(uuid4())))
    assert c.post('/api/v1/plans/filesystem/submit',json={'ticket':preview['ticket'],'request_id':str(uuid4())}).status_code==409
    if preview['mutation']:
     assert task['status']=='awaiting_approval'
     if goal.startswith('Seçili klasörde yeni'):assert not (data/'yeni.txt').exists()
     r=c.post('/api/v1/windows/tasks/'+task['action']['task_id']+'/approval',json=dict(approval_id=task['approval']['approval_id'],approve=True,source='screen'));assert r.status_code==200,r.text;task=r.json()
    assert task['status']=='succeeded',task;TaskView.model_validate(task);out['tasks'].append(task);return task
   run('Seçtiğim klasörün içeriğini göster.')
   run('Bu dosyanın bilgilerini göster.')
   read=run('Seçtiğim metin dosyasını oku.')
   content=post('content',{'ticket':read['result']['details']['content_ticket']});assert content['text']=='sentetik Türkçe metin';out['content']=content
   staged=post('content-stage',{'text':'yeni sentetik içerik'});out['staged']=staged
   run('Seçili klasörde yeni.txt adında metin dosyası oluştur.',content=staged)
   run('Seçili klasörde Hedef adında bir klasör oluştur.')
   dest=post('select',dict(root_id=root['root_id'],relative_path='Hedef'));out['selections'].append(dest)
   run('Seçtiğim dosyayı seçili klasöre kopyala.',dest=dest)
   run('Bu dosyanın adını degisti.txt olarak değiştir.')
   renamed=post('select',dict(root_id=root['root_id'],relative_path='degisti.txt'))
   run('Seçtiğim dosyayı seçili klasöre taşı.',sel=renamed,dest=dest)
   history=c.get('/api/v1/windows/tasks');assert history.status_code==200,history.text;out['history']=history.json()
   page=post('history',{'cursor':out['tasks'][-1]['action']['task_id']});assert len(page['tasks'])==7
   out['older_history']=page
   for task in out['tasks']:
    r=c.get('/api/v1/windows/tasks/'+task['action']['task_id']);assert r.status_code==200,r.text
   for row in service.store.conn.execute('SELECT spec,result FROM tasks'):
    assert 'sentetik Türkçe metin' not in str(tuple(row)) and 'yeni sentetik içerik' not in str(tuple(row))
   assert service.store.conn.execute('SELECT count(*) FROM execution_journal').fetchone()[0]==8
   assert post('task-paths',{'task_id':out['tasks'][-1]['action']['task_id']})['paths']==out['tasks'][-1]['result']['details']['paths']
   assert post('task',{'task_id':out['tasks'][0]['action']['task_id']})==out['tasks'][0]
   out['states'].append(post('permissions',dict(root_id=root['root_id'],revision=state['revision'],permissions=[],remove=False)))
   denied=c.post('/api/v1/plans/filesystem/goal',json=dict(text='Seçtiğim metin dosyasını oku.',selection=source['reference']))
   assert denied.status_code==403 and denied.json()['error_code']=='FS_ROOT_STALE'
  assert not (base/'budget').exists(),'No provider runtime should be needed'
  return out

if __name__=='__main__':print(json.dumps(fixture(),ensure_ascii=True))
