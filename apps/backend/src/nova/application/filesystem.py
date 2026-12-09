"""Mevcut task executor için yerel root/preview/content yaşam döngüsü."""
from contextlib import contextmanager, ExitStack
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from uuid import uuid4
from nova.domain import filesystem as f
from nova.domain.tasks import ActionRequest,ExecutionResult,TaskError,identifier

class FilesystemService:
    def __init__(self,tasks,*,store=None,clock=time.monotonic):
        self.tasks=tasks;self.store=store;self.clock=clock
        self.gate=threading.RLock();self.generation=0;self.enabled={};self.pending={};self.content={};self.previews={};self.cancelled=set()
        self._native=None
        self.closed=False
        self.approval_deadlines={}
    @property
    def windows(self):
        if self.tasks.registry.windows is None:raise TaskError('FS_UNAVAILABLE','Windows dosya araçları kullanılamıyor.')
        return self.tasks.registry.windows
    @property
    def native(self):
        if self._native is None:
            from nova.infrastructure.windows_filesystem import WindowsFilesystem
            self._native=WindowsFilesystem(self.windows.platform())
        return self._native
    def records(self):
        if self.store is None:
            from nova.infrastructure.capability_store import CapabilityStore
            self.store=CapabilityStore(self.tasks.store.path.with_name('filesystem-permissions.sqlite3'))
        return self.store
    def roots(self):
        store=self.records()
        with store.transaction() as db:
            value=store.get(db,'filesystem-roots') or {'revision':1,'roots':[]}
        if set(value)!={'revision','roots'} or type(value['revision']) is not int or type(value['roots']) is not list or len(value['roots'])>8:raise TaskError('FS_STORE_INVALID','Dosya izin kaydı doğrulanamadı.')
        for r in value['roots']:
            if set(r)!={'root_id','grant_revision','path','identity_sha256'} or not f.sha(r['identity_sha256']):raise TaskError('FS_STORE_INVALID','Dosya kökü kaydı doğrulanamadı.')
            f.root({k:r[k] for k in ('root_id','grant_revision')})
        return value
    @contextmanager
    def changing(self):
        if not self.gate.acquire(blocking=False):raise TaskError('FS_BUSY','Dosya işlemi sürüyor; izin değişimi uygulanmadı.')
        try:yield
        finally:self.gate.release()
    def state(self):
        with self.gate:
            value=self.roots()
            return {'revision':value['revision'],'roots':[{**r,'permissions':[c for c in f.CATEGORIES if self.enabled.get((r['root_id'],c),False)]} for r in value['roots']]}
    def cleanup(self):
        now=self.clock()
        for group in (self.pending,self.content,self.previews):
            for key in list(group):
                if group[key]['expires']<=now:del group[key]
    def validate_root(self,path):
        self.windows.validate_root_location(path)
        native=self.windows.platform()
        profile=native.known_folder('profile')
        protected=[native.windows_directory()]+[native.known_folder(k) for k in ('program_files','program_files_x86','program_data','roaming_app_data')]
        within=self.windows.within
        if within(profile,path) or any(within(path,p) or within(p,path) for p in protected):raise TaskError('FS_ROOT_DENIED','Profilin tamamı, sistem veya uygulama kökleri kabul edilmez.',403)
        local=native.known_folder('local_app_data');temp=local/'Temp'
        if within(path,local) and not (within(path,temp) and path!=temp):raise TaskError('FS_ROOT_DENIED','Uygulama veri köküne erişim verilmez.',403)
        if any(p.casefold().startswith('onedrive') or p.casefold() in ('dropbox','google drive','googledrive') for p in path.parts):raise TaskError('FS_ROOT_DENIED','Bilinen senkronize kök bu kapsamda desteklenmiyor.',403)
    def root_preview(self,path=None,known_folder=None):
        with self.gate:
            self.cleanup()
            if bool(path)==bool(known_folder):raise TaskError('FS_ROOT_INVALID','Tek bir kök seçin.')
            p=self.windows.platform().known_folder(known_folder) if known_folder in ('desktop','documents') else Path(path or '')
            self.validate_root(p)
            with self.native.guard(p,parent=True) as info:identity=self.native.fingerprint(info)
            if len(self.pending)>=8:raise TaskError('FS_PREVIEW_LIMIT','Kök önizleme sınırına ulaşıldı.')
            ticket=str(uuid4());self.pending[ticket]={'expires':self.clock()+120,'path':str(p),'identity_sha256':identity,'revision':self.roots()['revision']}
            return {'ticket':ticket,'path':str(p),'identity_sha256':identity,'ttl_seconds':120}
    def admit(self,ticket):
        with self.changing():
            self.cleanup();p=self.pending.pop(ticket,None)
            if p is None:raise TaskError('FS_PREVIEW_STALE','Kök önizlemesi geçersiz veya süresi dolmuş.')
            self.validate_root(Path(p['path']))
            with self.native.guard(p['path'],parent=True) as info:
                if self.native.fingerprint(info)!=p['identity_sha256']:raise TaskError('FS_IDENTITY_CHANGED','Kök kimliği değişti.')
            store=self.records()
            with store.transaction() as db:
                value=store.get(db,'filesystem-roots') or {'revision':1,'roots':[]}
                if value['revision']!=p['revision'] or len(value['roots'])>=8 or any(os.path.normcase(r['path'])==os.path.normcase(p['path']) for r in value['roots']):raise TaskError('FS_ROOT_CONFLICT','Kök kaydı değişti veya kök zaten kayıtlı.')
                value['revision']+=1
                value['roots'].append({'root_id':'fs_'+uuid4().hex[:16],'grant_revision':value['revision'],'path':p['path'],'identity_sha256':p['identity_sha256']})
                store.put(db,'filesystem-roots',value)
            self.generation+=1
        return self.state()
    def configure(self,root_id,revision,permissions,remove=False):
        with self.changing():
            if len(set(permissions))!=len(permissions) or any(c not in f.CATEGORIES for c in permissions):f.fail()
            store=self.records()
            with store.transaction() as db:
                value=store.get(db,'filesystem-roots') or {'revision':1,'roots':[]}
                if value['revision']!=revision:raise TaskError('FS_REVISION_STALE','Dosya izinleri değişti; durumu yenileyin.')
                r=next((r for r in value['roots'] if r['root_id']==root_id),None)
                if r is None:raise TaskError('FS_ROOT_DENIED','Bu kök kabul edilmedi.')
                value['revision']+=1;r['grant_revision']=value['revision']
                if remove:value['roots'].remove(r)
                store.put(db,'filesystem-roots',value)
            for c in f.CATEGORIES:self.enabled[(root_id,c)]=not remove and c in permissions
            self.generation+=1;self.previews.clear();self.content.clear()
        self.tasks.invalidate_windows_approvals()
        return self.state()
    def record(self,ref):
        r=next((r for r in self.roots()['roots'] if r['root_id']==ref.root_id),None)
        if not r or r['grant_revision']!=ref.grant_revision:raise TaskError('FS_ROOT_STALE','Kök izni değişti veya kaldırıldı; yeniden seçin.',403)
        return r
    def permission(self,ref,category):
        r=self.record(ref)
        label={'metadata':'ad ve metadata okuma','read_text':'metin okuma','create':'yeni dosya/klasör oluşturma','rename':'ad değiştirme','copy':'kopyalama','move':'taşıma'}[category]
        if not self.enabled.get((r['root_id'],category),False):raise TaskError('FS_PERMISSION_DENIED',f'Dosya erişimi oturum izni kapalı: {label}.',403)
        return r
    @contextmanager
    def guarded(self,ref,*,parent=False,rename=False):
        r=self.record(ref.root);p=Path(r['path']);self.validate_root(p)
        parts=ref.relative_path.split('/') if ref.relative_path else []
        for part in parts:
            f.name(part)
            if self.windows.sensitive_component(part):raise TaskError('FS_PATH_DENIED','Hassas konum desteklenmiyor.',403)
        with self.native.guard(p,parent=True) as root_info:
            if self.native.fingerprint(root_info)!=r['identity_sha256']:raise TaskError('FS_ROOT_CHANGED','Kök kimliği değişti.',403)
            if not parts:
                if rename:raise TaskError('FS_ROOT_DENIED','Kök taşınamaz.')
                info=root_info;path=p
                if ref.identity_sha256!=self.native.fingerprint(info):raise TaskError('FS_IDENTITY_CHANGED','Seçim kimliği değişti.')
                yield path,info
            else:
                path=p.joinpath(*parts)
                with self.native.guard(path,parent=parent,rename=rename) as info:
                    if self.native.fingerprint(info)!=ref.identity_sha256:raise TaskError('FS_IDENTITY_CHANGED','Dosya veya parent seçimden sonra değişti; yeniden seçin.')
                    yield path,info
    def select(self,root_id,relative_path):
        with self.gate:
            r=next((r for r in self.roots()['roots'] if r['root_id']==root_id),None)
            if r is None:raise TaskError('FS_ROOT_DENIED','Önce kökü açıkça kabul edin.')
            root=f.RootRef(root_id,r['grant_revision']);self.permission(root,'metadata')
            if type(relative_path) is not str or len(relative_path)>180:f.fail()
            if relative_path:
                for part in relative_path.split('/'):
                    f.name(part)
                    if self.windows.sensitive_component(part):raise TaskError('FS_PATH_DENIED','Hassas yol seçilemez.')
            # No lexical-only selection: hold root identity and final object handles.
            with self.native.guard(r['path'],parent=True) as info:
                if self.native.fingerprint(info)!=r['identity_sha256']:raise TaskError('FS_ROOT_CHANGED','Kök kimliği değişti.')
                path=Path(r['path']).joinpath(*relative_path.split('/')) if relative_path else Path(r['path'])
                self.validate_root(Path(r['path']))
                with self.native.guard(path) as leaf:
                    ref=f.ExistingRef(root,relative_path,self.native.fingerprint(leaf))
                    return {'reference':asdict(ref),'path':str(path),'kind':'directory' if leaf.attributes&16 else 'file','size':(leaf.size_high<<32)|leaf.size_low}
    def stage(self,text):
        with self.gate:
            self.cleanup()
            if type(text) is not str or '\0' in text:raise TaskError('FS_ENCODING','NUL/binary metin desteklenmiyor.')
            try:data=text.encode('utf-8')
            except UnicodeError:raise TaskError('FS_ENCODING','Metin geçerli UTF-8 olarak kodlanamıyor.') from None
            if len(data)>12288:raise TaskError('FS_FILE_LIMIT','Metin en fazla 12 KiB UTF-8 olabilir.')
            key=self.buffer(data,kind='create')
            return {'content_ticket':key,'content_sha256':hashlib.sha256(data).hexdigest(),'utf8_bytes':len(data)}
    def buffer(self,data,**context):
        self.cleanup()
        if len(self.content)>=16 or sum(len(v['data']) for v in self.content.values())+len(data)>262144:raise TaskError('FS_CONTENT_LIMIT','Geçici metin tamponu dolu.')
        key=str(uuid4());self.content[key]={'expires':self.clock()+120,'data':data,**context};return key
    def get_content(self,ticket):
        with self.gate:
            self.cleanup();v=self.content.get(ticket)
            if not v or v['kind']!='read':raise TaskError('FS_CONTENT_EXPIRED','İçerik süresi doldu; otomatik yeniden okunmadı.')
            ref=v['source'];self.permission(ref.root,'read_text')
            # Identity/permission remains applicable; never reread the file.
            with self.guarded(ref):pass
            text=v['data'].decode('utf-8')
            return f.bounded({'text':text,'content_sha256':hashlib.sha256(v['data']).hexdigest(),'utf8_bytes':len(v['data'])})
    def authorize(self,action):
        args=f.arguments(action.tool_id,asdict(action.arguments));category=f.TOOLS[action.tool_id]
        refs=[getattr(args,k) for k in ('directory','source','parent') if hasattr(args,k)]
        if hasattr(args,'destination'):refs.append(args.destination.parent)
        for ref in refs:
            self.permission(ref.root,category)
            with self.guarded(ref,parent=ref is getattr(getattr(args,'destination',None),'parent',None)) as (_,info):
                if isinstance(args,f.ListArguments) and not info.attributes&16:raise TaskError('FS_DIRECTORY_REQUIRED','Listelemek için bir dizin seçin.')
                if ref is getattr(args,'source',None) and action.tool_id!='windows.get_file_info':
                    if info.attributes&16:raise TaskError('FS_FILE_TYPE','Bu işlem tek bir regular dosya gerektirir.')
                    if ((info.size_high<<32)|info.size_low)>(12288 if category=='read_text' else 1048576):raise TaskError('FS_FILE_LIMIT','Dosya işlem boyutu sınırını aşıyor.')
        if isinstance(args,f.RenameArguments):
            parent=args.source.relative_path.rpartition('/')[0]
            if args.source.root!=args.parent.root or args.parent.relative_path!=parent:raise TaskError('FS_PARENT_MISMATCH','Yeniden adlandırma aynı parent içinde olmalıdır.')
            with self.guarded(args.parent,parent=True):pass
        if isinstance(args,f.TextArguments):
            self.cleanup();value=self.content.get(args.content_ticket)
            if not value or value['kind']!='create' or len(value['data'])!=args.utf8_bytes or hashlib.sha256(value['data']).hexdigest()!=args.content_sha256:raise TaskError('FS_CONTENT_EXPIRED','Oluşturma metni geçersiz veya süresi dolmuş.')
    def preview(self,tool,args):
        with self.gate:
            self.cleanup();identifier_dummy=str(uuid4())
            action=ActionRequest(identifier_dummy,str(uuid4()),tool,f.arguments(tool,args),'windows.filesystem.'+f.TOOLS[tool])
            self.authorize(action)
            if len(self.previews)>=16:raise TaskError('FS_PREVIEW_LIMIT','Önizleme sınırına ulaşıldı.')
            ticket=str(uuid4());paths=[]
            for k in ('directory','source'):
                if hasattr(action.arguments,k):
                    with self.guarded(getattr(action.arguments,k)) as (p,_):paths.append(str(p))
            if hasattr(action.arguments,'destination'):
                d=action.arguments.destination
                with self.guarded(d.parent,parent=True) as (p,_):paths.append(str(p/d.name))
            elif hasattr(action.arguments,'new_name'):
                with self.guarded(action.arguments.source) as (p,_):paths.append(str(p.parent/action.arguments.new_name))
            self.previews[ticket]={'expires':self.clock()+120,'action':action,'generation':self.generation}
            return {'ticket':ticket,'action':asdict(action),'paths':paths,'mutation':tool in f.MUTATIONS,'ttl_seconds':120}
    def paths(self,action):
        paths=[];args=action.arguments
        for k in ('source','directory'):
            ref=getattr(args,k,None)
            if ref is not None:
                r=self.record(ref.root);paths.append(str(Path(r['path']).joinpath(*ref.relative_path.split('/'))))
        target=getattr(args,'destination',None)
        if target is None and isinstance(args,f.RenameArguments):target=f.NewPath(args.parent,args.new_name)
        if target:
            r=self.record(target.parent.root);paths.append(str(Path(r['path']).joinpath(*target.parent.relative_path.split('/'))/target.name))
        return paths
    def describe(self,action):return ' → '.join(self.paths(action))
    def task_paths(self,task_id):
        identifier(task_id)
        with self.tasks.store.transaction() as db:
            row=self.tasks.store.row(db,task_id)
            if json.loads(row['spec'])['tool_id'] not in f.TOOLS:raise TaskError('FS_TASK_INVALID','Bu görev bir dosya işlemi değil.')
            record=db.execute('SELECT specification FROM approvals WHERE task_id=?',(task_id,)).fetchone()
            result=json.loads(row['result']) if row['result'] else {}
            paths=json.loads(record['specification'])['paths'] if record else (result.get('details') or {}).get('paths',[])
        if type(paths) is not list or len(paths)>2 or any(type(p) is not str or len(p)>240 for p in paths):raise TaskError('FS_RESULT_INVALID','Kayıtlı yollar doğrulanamadı.')
        return {'paths':paths}
    def submit(self,ticket,request_id):
        identifier(request_id)
        with self.gate:
            self.cleanup();v=self.previews.pop(ticket,None)
            if not v or v['generation']!=self.generation:raise TaskError('FS_PREVIEW_STALE','Önizleme değişti, kullanıldı veya süresi doldu.')
            action=replace(v['action'],task_id=request_id);self.authorize(action)
        return self.tasks.create(action)
    def prepare_goal(self,text,selection=None,directory=None,destination=None,content=None):
        from nova.domain.router import IntentRouter
        from nova.domain.routing import FilesystemRequest
        route=IntentRouter().resolve(text)[1]
        if not isinstance(route,FilesystemRequest):raise TaskError('FS_CLARIFICATION','Tek, açık bir dosya işlemi ve hedef belirtin; işlem hazırlanmadı.')
        def selected(v):
            if v is None:raise TaskError('FS_SELECTION_REQUIRED','Dosya/dizini aşağıdaki izinli kökten açıkça seçin.')
            ref=f.existing(v)
            with self.guarded(ref):pass
            return ref
        def known(alias):
            path=self.windows.platform().known_folder(alias)
            r=next((r for r in self.roots()['roots'] if os.path.normcase(r['path'])==os.path.normcase(str(path))),None)
            if not r:raise TaskError('FS_ROOT_DENIED','İstenen Windows klasörü açıkça kabul edilmiş bir kök değil; hedef değiştirilmedi.')
            return f.existing(self.select(r['root_id'],'')['reference'])
        def target():
            if route.target in ('desktop','documents'):return known(route.target)
            if route.target.startswith('name:'):
                parent=selected(directory);filename=route.target[5:];f.name(filename,text=True)
                rel=(parent.relative_path+'/' if parent.relative_path else '')+filename
                return f.existing(self.select(parent.root.root_id,rel)['reference'])
            return selected(directory if route.operation in ('list_directory','create_directory','create_text_file') else selection)
        with self.gate:
            ref=target();op=route.operation
            if op=='list_directory':args={'directory':asdict(ref),'limit':30}
            elif op in ('get_file_info','read_text_file'):args={'source':asdict(ref)}
            elif op=='rename_path':
                parent=f.existing(self.select(ref.root.root_id,ref.relative_path.rpartition('/')[0])['reference'])
                args={'source':asdict(ref),'parent':asdict(parent),'new_name':route.name}
            elif op in ('create_directory','create_text_file'):
                args={'destination':{'parent':asdict(ref),'name':route.name}}
                if op=='create_text_file':
                    if content is None:raise TaskError('FS_CONTENT_REQUIRED','Oluşturulacak metni açıkça girip inceleyin.')
                    args.update(content)
            else:
                dest=selected(destination) if route.destination=='selection' else known(route.destination)
                args={'source':asdict(ref),'destination':{'parent':asdict(dest),'name':route.name or ref.relative_path.rsplit('/',1)[-1]}}
            return self.preview('windows.'+op,args)
    def execute(self,action,deadline,policy_version):
        with self.gate:
            try:
                if self.closed:raise TaskError('FS_CANCELLED','Dosya oturumu kapalı; işlem yapılmadı.')
                self.authorize(action)
                def check(dispatch=False):
                    if self.closed or action.task_id in self.cancelled:raise TaskError('FS_CANCELLED','Dosya görevi iptal edildi; devam edilmedi.')
                    if self.clock()>=deadline:raise TaskError('FS_TIMEOUT','Dosya işlemi süre sınırına ulaştı.')
                    if policy_version!=self.tasks.policy.version:raise TaskError('FS_POLICY_CHANGED','Dosya izinleri değişti; işlem yapılmadı.')
                    if dispatch and action.tool_id in f.MUTATIONS and self.approval_deadlines.get(action.action_id,0)<=self.clock():raise TaskError('FS_APPROVAL_EXPIRED','Dosya değişikliği başlamadan onay süresi doldu.')
                check();return self.perform(action,check,deadline)
            finally:
                self.cancelled.discard(action.task_id)
                self.approval_deadlines.pop(action.action_id,None)
                if self.closed:self._clear()
    def perform(self,action,check,deadline):
        a=action.arguments;tool=action.tool_id
        detail=f.FilesystemDetails('filesystem_mutation' if tool in f.MUTATIONS else 'filesystem_directory' if isinstance(a,f.ListArguments) else 'filesystem_text' if tool.endswith('read_text_file') else 'filesystem_info',tool,paths=tuple(self.paths(action)),source=getattr(a,'source',getattr(a,'directory',None)),destination=getattr(a,'destination',None))
        if tool not in f.MUTATIONS:
            ref=getattr(a,'directory',getattr(a,'source',None))
            with self.guarded(ref,parent=isinstance(a,f.ListArguments)) as (p,info):
                check()
                if isinstance(a,f.ListArguments):
                    if not info.attributes&16:raise TaskError('FS_DIRECTORY_REQUIRED','Bir dizin seçin.')
                    entries=[];reason=None;filtered=False;end=min(deadline,self.clock()+2)
                    with os.scandir(p) as scan:
                        for i,item in enumerate(scan):
                            if i>=256:reason='scan';break
                            if self.clock()>=end:reason='deadline';break
                            if len(entries)>=a.limit:reason='count';break
                            try:
                                f.name(item.name)
                                if self.windows.sensitive_component(item.name):filtered=True;continue
                                with self.native.guard(Path(item.path)) as child:
                                    rel=(ref.relative_path+'/' if ref.relative_path else '')+item.name
                                    if len(rel)>180:filtered=True;continue
                                    entry=f.Entry(item.name,f.ExistingRef(ref.root,rel,self.native.fingerprint(child)),'directory' if child.attributes&16 else 'file',(child.size_high<<32)|child.size_low)
                                    candidate=replace(detail,entries=tuple(entries+[entry]))
                                    f.bounded(asdict(candidate));entries.append(entry)
                            except TaskError as e:
                                if e.code=='FS_RESULT_LIMIT':reason='result_bytes';break
                                filtered=True
                                continue
                    if reason is None and filtered:reason='policy'
                    detail=replace(detail,entries=tuple(entries),complete=reason is None,reason=reason)
                elif tool.endswith('read_text_file'):
                    data,text=self.native.read(info.handle,12288,check);f.bounded({'text':text,'content_sha256':hashlib.sha256(data).hexdigest(),'utf8_bytes':len(data)})
                    ticket=self.buffer(data,kind='read',source=ref)
                    detail=replace(detail,size=len(data),content_ticket=ticket,content_sha256=hashlib.sha256(data).hexdigest(),kind='file')
                else:detail=replace(detail,size=(info.size_high<<32)|info.size_low,kind='directory' if info.attributes&16 else 'file')
            f.bounded(asdict(detail),2048 if detail.completion=='filesystem_info' else 16384)
            return ExecutionResult('succeeded','Yerel dosya işlemi tamamlandı. İçerik buluta gönderilmedi.',False,detail)
        # Parent and source handles stay pinned through the actual operation.
        created=False;written=0
        try:
            with ExitStack() as stack:
                source=None
                if hasattr(a,'source'):
                    sp,source=stack.enter_context(self.guarded(a.source,rename=tool in ('windows.rename_path','windows.move_file')))
                if tool.endswith('rename_path'):
                    parent_ref=a.parent
                    parent_path,parent=stack.enter_context(self.guarded(parent_ref,parent=True));target=f.NewPath(parent_ref,a.new_name)
                    detail=replace(detail,destination=target)
                else:
                    target=a.destination;parent_path,parent=stack.enter_context(self.guarded(target.parent,parent=True))
                check(dispatch=True)
                if tool in ('windows.rename_path','windows.move_file'):
                    self.native.rename(source,parent,target.name)
                    return ExecutionResult('succeeded','Dosya adı/konumu değiştirildi; var olan hedefe yazılmadı.',False,replace(detail,effect='complete'))
                data=None
                if isinstance(a,f.TextArguments):data=self.content.pop(a.content_ticket)['data']
                with self.native.create(parent,target.name,directory=tool.endswith('create_directory')) as output:
                    created=True
                    if tool.endswith('copy_file'):
                        decoder=self.native.decoder()
                        for chunk in self.native.chunks(source.handle,1048576,check):
                            text=decoder.decode(chunk)
                            if '\0' in text:raise TaskError('FS_ENCODING','Binary/NUL dosya kopyalanmadı.')
                            written+=self.native.write(output,chunk,check)
                        decoder.decode(b'',final=True)
                    elif data is not None:written+=self.native.write(output,data,check)
            return ExecutionResult('succeeded','Yeni hedef oluşturuldu; mevcut dosyalar değiştirilmedi.',False,replace(detail,effect='complete',bytes_written=written))
        except (TaskError,UnicodeError,OSError) as error:
            code=error.code if isinstance(error,TaskError) else 'FS_ENCODING' if isinstance(error,UnicodeError) else 'FS_IO_ERROR'
            unknown=code=='FS_OUTCOME_UNKNOWN'
            reason=error.message if isinstance(error,TaskError) else 'Dosya strict UTF-8 değil.' if isinstance(error,UnicodeError) else 'Dosya I/O işlemi tamamlanamadı.'
            return ExecutionResult('unknown' if unknown else 'failed',('Yeni hedefte kısmi etki var; otomatik silinmedi. ' if created else '')+reason+' Otomatik tekrar yapılmadı.',False,replace(detail,effect='unknown' if unknown else 'partial' if created else 'none',bytes_written=written+getattr(error,'bytes_written',0),error_code=code))
    def close(self):
        self.closed=True
        if self.gate.acquire(blocking=False):
            try:self._clear()
            finally:self.gate.release()
    def _clear(self):
        self.content.clear();self.previews.clear();self.pending.clear();self.enabled.clear();self.cancelled.clear();self.approval_deadlines.clear()
        if self.store:self.store.close();self.store=None
