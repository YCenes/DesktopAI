"""Read-only built-in discovery and explicit plan preparation, never execution."""
from uuid import uuid4
import json
import threading
from contextlib import contextmanager
from nova.domain.skills import validate_imported_spec,fingerprint
from nova.domain.skills import BUILTINS,compile_steps,validate_inputs,skill_goal,validate_skill_spec,fail

class SkillsService:
    def __init__(self,plans):
        self.plans=plans;self.registry=BUILTINS.fork();self.dispatch_gate=threading.Lock()
        from nova.application.skill_imports import ImportedSkills
        self.imports=ImportedSkills(self)
    def refresh(self):
        index,rows=self.imports.records()
        self.registry.imported(rows,{ids[-1] for ids in index['ids'].values()})
        return index,rows
    def public(self,s,record=None):
        if hasattr(s,'instructions'):
            reason=self.registry.compatibility(s,self.plans.tasks.registry.resolve)
            tools=[] if reason else [dict(tool_id=n,argument_fields=list(self.plans.tasks.registry.resolve(n).argument_schema),scope=self.plans.tasks.registry.resolve(n).allowed_scopes[0],risk='low',approval_required=False) for n in s.allowed_tools]
            value=dict(skill_id=s.skill_id,version=s.version,manifest_sha256=s.manifest_sha256,display_name=s.display_name,description=s.description,inputs=[],tools=tools,
                required_scopes=sorted({t['scope'] for t in tools}),conditional_scopes=[],available=reason is None,unavailable_reason=reason,origin='imported_instruction',presentation_profile='local_metrics',privacy_profile='local_results_only',max_steps=4,budget_seconds=20)
            if record is not None:value.update({k:record[k] for k in ('admission_id','revision','enabled','archived','source_sha256','source_name','admitted_at_ms')})
            return value
        reason=self.registry.compatibility(s,self.plans.tasks.registry.resolve)
        tools=[];required=set();conditional=set()
        if reason is None:
            for step in s.workflow:
                t=self.plans.tasks.registry.resolve(step['tool_id'])
                tools.append(dict(tool_id=t.tool_id,argument_fields=list(t.argument_schema),scope=t.allowed_scopes[0],risk=t.risk,approval_required=False))
                (conditional if step['condition'] else required).update(t.allowed_scopes)
        value=dict(skill_id=s.skill_id,version=s.version,manifest_sha256=s.manifest_sha256,display_name=s.display_name,description=s.description,
            inputs=[dict(name=x.name,kind=x.kind) for x in s.inputs],tools=tools,required_scopes=sorted(required),conditional_scopes=sorted(conditional),
            available=reason is None,unavailable_reason=reason,origin='builtin',presentation_profile=s.presentation_profile,privacy_profile=s.privacy_profile,max_steps=4,budget_seconds=20)
        if s.skill_id.startswith('imported.'):
            value['origin']='imported'
            # Import preview is not an admitted or enabled record.
            if record is not None:value.update({k:record[k] for k in ('admission_id','revision','enabled','archived','source_sha256','source_name','admitted_at_ms')})
        return value
    def listing(self):
        index,rows=self.refresh();current={v[-1] for v in index['ids'].values()}
        return {'skills':[self.public(s) for s in self.registry.definitions() if not s.skill_id.startswith(('imported.','instruction.'))]+[self.public(self.registry.lookup(r['manifest']['skill_id'],r['manifest']['version'],r['manifest_sha256'],current=False),r) for r in rows if r['admission_id'] in current]}
    def instruction(self,skill_id,revision):
        self.refresh()
        row=next((r for r in self.imports.records()[1] if r['manifest']['skill_id']==skill_id and r['revision']==revision and r['enabled'] and not r['archived']),None)
        if not row:fail('SKILL_DISABLED_OR_STALE')
        s=self.registry.lookup(skill_id,row['manifest']['version'],row['manifest_sha256'])
        if not hasattr(s,'instructions') or self.registry.compatibility(s,self.plans.tasks.registry.resolve):fail('SKILL_UNAVAILABLE')
        return s,row
    def instruction_detail(self,skill_id):
        v=self.detail(skill_id);self.refresh()
        s=self.registry.lookup(skill_id,v['version'],v['manifest_sha256'])
        if not hasattr(s,'instructions'):fail()
        return dict(skill=v,instructions=s.instructions)
    def suggestions(self,goal):
        from nova.domain.planning import manifest
        from nova.domain.text import matching_text,normalize_text
        import re
        m=manifest(goal)
        if m is None:return {'skills':[]}
        words=set(re.findall(r'\w+',matching_text(normalize_text(goal))))
        rows=[s for s in self.listing()['skills'] if s['origin']=='imported_instruction' and s['enabled'] and not s['archived'] and s['available'] and set(m['tools'])<={t['tool_id'] for t in s['tools']}]
        def score(s):return len(words & set(re.findall(r'\w+',matching_text(normalize_text(s['description']+' '+s['display_name'])))))
        return {'skills':sorted((s for s in rows if score(s)>0),key=lambda s:(-score(s),s['skill_id']))[:4]}
    def detail(self,skill_id):
        for s in self.listing()['skills']:
            if s['skill_id']==skill_id:return s
        fail('SKILL_UNKNOWN')
    def check(self,spec,current=True):
        if spec['schema_version']==6:
            from nova.domain.instruction_skills import validate_spec
            validate_spec(spec);self.refresh();p=spec['skill']
            s=self.registry.lookup(p['skill_id'],p['version'],p['manifest_sha256'],current=False)
            row=next((r for r in self.imports.records()[1] if r['admission_id']==p['admission_id']),None)
            if not row or row['manifest_sha256']!=s.manifest_sha256:fail('SKILL_NOT_ADMITTED')
            if current:
                actual,record=self.instruction(p['skill_id'],p['revision'])
                if actual.manifest_sha256!=s.manifest_sha256 or record['admission_id']!=p['admission_id']:fail('SKILL_DISABLED_OR_STALE')
            if any(x['tool_id'] not in s.allowed_tools for x in spec['steps']):fail('SKILL_SCOPE_INVALID')
            return
        if spec['schema_version']==5:
            validate_imported_spec(spec);index,rows=self.refresh();p=spec['skill']
            record=next((r for r in rows if r['admission_id']==p['admission_id']),None)
            if record is None:fail('SKILL_NOT_ADMITTED')
            s=self.registry.lookup(p['skill_id'],p['version'],p['manifest_sha256'],current=False)
            if record['manifest_sha256']!=p['manifest_sha256'] or record['manifest']['skill_id']!=p['skill_id'] or record['manifest']['version']!=p['version'] or spec['goal']!=skill_goal(s,p['inputs']) or fingerprint(spec['steps'])!=fingerprint(compile_steps(s,p['inputs'])):fail('SKILL_INVALID')
            if current and (not record['enabled'] or record['archived'] or record['revision']!=p['revision'] or index['ids'][p['skill_id']][-1]!=record['admission_id']):fail('SKILL_DISABLED_OR_STALE')
            if current and self.registry.compatibility(s,self.plans.tasks.registry.resolve):fail('SKILL_UNAVAILABLE')
            return
        validate_skill_spec(spec,current=current)
        p=spec['skill'];s=self.registry.lookup(p['skill_id'],p['version'],p['manifest_sha256'],current=current)
        if self.registry.compatibility(s,self.plans.tasks.registry.resolve):fail('SKILL_UNAVAILABLE')
    def prepare(self,skill_id,version,manifest_sha256,inputs,goal=None,revision=None):
        if skill_id.startswith('instruction.'):fail('SKILL_REQUIRES_CLOUD_PREVIEW')
        if skill_id.startswith('imported.'):
            index,rows=self.refresh();record=next((r for r in rows if r['manifest']['skill_id']==skill_id and r['admission_id']==index['ids'][skill_id][-1]),None)
            if not record or not record['enabled'] or record['archived'] or type(revision) is not int or revision!=record['revision']:fail('SKILL_DISABLED_OR_STALE')
        elif revision is not None:fail('SKILL_INVALID')
        s=self.registry.lookup(skill_id,version,manifest_sha256)
        if self.registry.compatibility(s,self.plans.tasks.registry.resolve):fail('SKILL_UNAVAILABLE')
        values=validate_inputs(s,inputs)
        spec=dict(schema_version=4,plan_id=str(uuid4()),goal=goal if goal is not None else skill_goal(s,values),template='builtin_skill',drive=None,threshold=None,
            steps=compile_steps(s,values),skill=dict(skill_id=s.skill_id,version=s.version,manifest_sha256=s.manifest_sha256,inputs=values,origin='builtin'))
        if skill_id.startswith('imported.'):
            spec.update(schema_version=5,template='imported_skill');spec['skill'].update(origin='imported',admission_id=record['admission_id'],revision=record['revision'])
        self.check(spec)
        return self.plans.persist(spec)

    @contextmanager
    def native_lease(self,task_id):
        with self.plans.store.transaction() as db:
            row=db.execute('SELECT p.spec FROM plan_steps s JOIN plans p ON p.plan_id=s.plan_id WHERE s.task_id=?',(task_id,)).fetchone()
            spec=json.loads(row['spec']) if row else None
            if spec and spec['schema_version']==3:
                parent=db.execute('SELECT spec FROM plans WHERE plan_id=?',(spec['recovery']['root_plan_id'],)).fetchone();spec=json.loads(parent['spec']) if parent else None
        if spec and spec['schema_version'] in (5,6):
            if not self.dispatch_gate.acquire(blocking=False):fail('SKILL_BUSY')
            try:self.check(spec);yield
            finally:self.dispatch_gate.release()
        else:yield
