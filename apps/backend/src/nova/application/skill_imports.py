"""Explicit data-only import admission; no provider, watcher or executor."""
from contextlib import contextmanager
import hashlib
import re
import time
import unicodedata
from uuid import uuid4
from nova.domain.skills import parse_import,parse_manifest,parse_admitted,fail
from nova.infrastructure.capability_store import CapabilityStore
from nova.domain.tasks import TaskError,identifier

class ImportedSkills:
    def __init__(self,skills,*,store=None,monotonic=time.monotonic):
        self.skills=skills;self._store=store;self.clock=monotonic;self.ticket=None
        self.path=skills.plans.store.path.with_name('imported-skills.sqlite3')
    def storage(self,create=False):
        if self._store is None:
            if not create and not self.path.exists():return None
            try:self._store=CapabilityStore(self.path)
            except Exception:fail('SKILL_STORE_INVALID')
        return self._store
    def snapshot(self,db):
        store=self.storage();index=store.get(db,'index') or dict(revision=0,ids={})
        if set(index)!={'revision','ids'} or type(index['revision']) is not int or not 0<=index['revision']<=2**53-2 or type(index['ids']) is not dict or len(index['ids'])>16:fail('SKILL_STORE_INVALID')
        rows=[];seen=set()
        for skill_id,versions in index['ids'].items():
            if type(versions) is not list or not 1<=len(versions)<=8:fail('SKILL_STORE_INVALID')
            previous=None
            for aid in versions:
                identifier(aid)
                if aid in seen:fail('SKILL_STORE_INVALID')
                seen.add(aid);r=store.get(db,aid)
                if type(r) is not dict or set(r)!={'admission_id','manifest','manifest_sha256','source_sha256','source_name','admitted_at_ms','revision','enabled','archived'}:fail('SKILL_STORE_INVALID')
                s=parse_admitted(r['manifest']);version=tuple(map(int,s.version.split('.')))
                if r['admission_id']!=aid or s.skill_id!=skill_id or s.manifest_sha256!=r['manifest_sha256'] or previous is not None and version<=previous or type(r['source_sha256']) is not str or not re.fullmatch('[a-f0-9]{64}',r['source_sha256']) or not self.source_name(r['source_name']) or type(r['admitted_at_ms']) is not int or not 0<=r['admitted_at_ms']<=2**53-2 or type(r['revision']) is not int or not 0<=r['revision']<=2**53-2 or type(r['enabled']) is not bool or type(r['archived']) is not bool or r['archived'] and r['enabled'] or aid!=versions[-1] and not r['archived']:fail('SKILL_STORE_INVALID')
                previous=version;rows.append(r)
        return index,rows
    @staticmethod
    def source_name(value):return type(value) is str and bool(re.fullmatch(r'[^\x00-\x1f/\\:]{1,80}',value)) and not any(unicodedata.category(c) in ('Cc','Cs','Cf') for c in value)
    def records(self):
        store=self.storage()
        if store is None:return dict(revision=0,ids={}),[]
        with store.transaction() as db:return self.snapshot(db)
    def preview(self,text,source_name):
        if not self.source_name(source_name):fail('SKILL_FILE_INVALID')
        if source_name=='SKILL.md':
            from nova.domain.instruction_skills import parse_file
            s=parse_file(text)
        else:s=parse_import(text)
        if self.skills.registry.compatibility(s,self.skills.plans.tasks.registry.resolve):fail('SKILL_UNAVAILABLE')
        index,rows=self.records();previous=next((r for r in rows if r['admission_id']==(index['ids'].get(s.skill_id) or [None])[-1]),None)
        if previous and tuple(map(int,s.version.split('.')))<=tuple(map(int,previous['manifest']['version'].split('.'))):fail('SKILL_VERSION_CONFLICT')
        if len(index['ids'])>=16 and s.skill_id not in index['ids'] or len(index['ids'].get(s.skill_id,[]))>=8:fail('SKILL_LIMIT')
        token=str(uuid4());source=hashlib.sha256(text.encode('utf8')).hexdigest()
        self.ticket=(token,s,source,source_name,index['revision'],self.clock()+120,previous is not None)
        result=dict(ticket=token,skill=self.skills.public(s),source_sha256=source,source_name=source_name,replaces_version=previous['manifest']['version'] if previous else None,ttl_seconds=120)
        if hasattr(s,'instructions'):result['instructions']=s.instructions
        return result
    @contextmanager
    def mutation(self):
        with self.skills.plans.gate:
            if not self.skills.dispatch_gate.acquire(blocking=False):
                raise TaskError('SKILL_BUSY','İçe aktarılan bir becerinin native okuması hâlâ sürüyor. Değişiklik yapılmadı; tamamlandıktan sonra yeniden seçin.',409)
            try:yield
            finally:self.skills.dispatch_gate.release()
    def admit(self,ticket,replace):
        identifier(ticket)
        with self.mutation():
            t=self.ticket
            if not t or t[0]!=ticket or self.clock()>=t[5] or type(replace) is not bool or replace!=t[6]:fail('SKILL_IMPORT_STALE')
            _,s,source,name,revision,_,_=t
            if self.skills.registry.compatibility(s,self.skills.plans.tasks.registry.resolve):fail('SKILL_UNAVAILABLE')
            store=self.storage(True)
            with store.transaction() as db:
                index,rows=self.snapshot(db)
                if index['revision']!=revision:fail('SKILL_IMPORT_STALE')
                versions=index['ids'].setdefault(s.skill_id,[])
                if versions:
                    old=next(r for r in rows if r['admission_id']==versions[-1]);old.update(enabled=False,archived=True,revision=old['revision']+1);store.put(db,old['admission_id'],old)
                aid=str(uuid4());record=dict(admission_id=aid,manifest=s.manifest(),manifest_sha256=s.manifest_sha256,source_sha256=source,source_name=name,admitted_at_ms=int(time.time()*1000),revision=0,enabled=False,archived=False)
                versions.append(aid);index['revision']+=1;store.put(db,aid,record);store.put(db,'index',index)
            self.ticket=None;self.skills.refresh()
            return self.skills.public(s,record)
    def change(self,skill_id,version,manifest_sha256,revision,*,enabled=None,archive=False):
        with self.mutation():
            store=self.storage()
            if store is None:fail('SKILL_UNKNOWN')
            with store.transaction() as db:
                index,rows=self.snapshot(db);versions=index['ids'].get(skill_id)
                if not versions:fail('SKILL_UNKNOWN')
                r=next(r for r in rows if r['admission_id']==versions[-1]);s=parse_admitted(r['manifest'])
                if s.version!=version or r['manifest_sha256']!=manifest_sha256 or type(revision) is not int or r['revision']!=revision or r['archived']:fail('SKILL_STALE')
                if not archive and type(enabled) is not bool:fail()
                if enabled and self.skills.registry.compatibility(s,self.skills.plans.tasks.registry.resolve):fail('SKILL_UNAVAILABLE')
                r.update(enabled=False if archive else enabled,archived=archive,revision=r['revision']+1);index['revision']+=1
                store.put(db,r['admission_id'],r);store.put(db,'index',index)
            self.ticket=None;self.skills.refresh();return self.skills.public(s,r)
    def close(self):
        if self._store:self._store.close();self._store=None
