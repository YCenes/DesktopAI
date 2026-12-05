"""Deterministic recovery admission; all dispatch stays in PlanService/TaskWorkflow."""
import json
import math
import time
from collections import OrderedDict
from uuid import uuid4
from nova.domain.recovery import ResultObserver,Outcome,validate_recovery_spec
from nova.domain.plans import validate_spec
from nova.domain.planner_capability import digest
from nova.domain.system_tools import SYSTEM_TOOLS
from nova.domain.tasks import TaskError

def deny(code='RECOVERY_UNAVAILABLE'):
    raise TaskError(code,'Devam güvenle başlatılamıyor. İzinleri, süreyi ve kaynak planı kontrol edin; otomatik tekrar yok.',409)

class RecoveryService:
    def __init__(self,plans,clock=time.monotonic):
        self.plans=plans;self.tasks=plans.tasks;self.store=plans.store;self.clock=clock
        self.receipts=OrderedDict();self.tickets=OrderedDict();self.observer=ResultObserver();self.running=None
        with self.store.transaction() as db:
            db.execute("UPDATE plan_recoveries SET state='expired' WHERE state='offered'")
            db.execute("UPDATE plan_recoveries SET state=(SELECT status FROM plans WHERE plan_id=continuation_id) WHERE continuation_id IS NOT NULL")

    def start_run(self,pid,started):
        with self.store.transaction() as db:
            p=self.plans.row(db,pid);s=json.loads(p['spec']);root=s['recovery']['root_plan_id'] if s['schema_version']==3 else pid
            db.execute('INSERT OR IGNORE INTO plan_recoveries(root_id,session_id) VALUES (?,?)',(root,self.tasks.session_id))
            row=self.lineage(db,root)
            self.running=(root,started)
            return root,max(0,20-row['active_ms']/1000)

    def end_run(self,root,pid,elapsed):
        with self.store.transaction() as db:
            db.execute('UPDATE plan_recoveries SET active_ms=active_ms+? WHERE root_id=?',(max(0,elapsed)*1000,root))
            p=self.plans.row(db,pid)
            if pid!=root:db.execute('UPDATE plan_recoveries SET state=? WHERE root_id=?',(p['status'],root))

    def lineage(self,db,root):
        row=db.execute('SELECT * FROM plan_recoveries WHERE root_id=?',(root,)).fetchone()
        if row is None or type(row['active_ms']) not in (int,float) or not math.isfinite(row['active_ms']) or row['active_ms']<0 or type(row['dispatches']) is not int or not 0<=row['dispatches']<=8:deny('RECOVERY_STORE_INVALID')
        if row['state'] not in ('tracking','offered','submitted','expired','invalidated','completed','partially_completed','failed','cancelled','unknown') or (row['proposal'] is None)!=(row['state']=='tracking') or row['proposal'] is not None and len(row['proposal'])>16384:deny('RECOVERY_STORE_INVALID')
        return row

    def dispatched(self,db,pid,step):
        p=self.plans.row(db,pid);spec=json.loads(p['spec']);root=spec['recovery']['root_plan_id'] if spec['schema_version']==3 else pid
        row=self.lineage(db,root)
        if row['dispatches']>=8:deny('RECOVERY_DISPATCH_LIMIT')
        db.execute('UPDATE plan_recoveries SET dispatches=dispatches+1 WHERE root_id=?',(root,))
        self.receipts[(pid,step['step_id'])]=self.clock()
        while len(self.receipts)>128:self.receipts.popitem(last=False)

    def context(self,db,pid):
        p=self.plans.row(db,pid);s=json.loads(p['spec'])
        root=s['recovery']['root_plan_id'] if s['schema_version']==3 else pid
        p=self.plans.row(db,root);s=json.loads(p['spec'])
        row=db.execute('SELECT * FROM plan_recoveries WHERE root_id=?',(root,)).fetchone()
        observations=[];children={}
        for step in s['steps']:
            rec=db.execute('SELECT task_id FROM plan_steps WHERE plan_id=? AND step_id=?',(root,step['step_id'])).fetchone()
            child=None;completed=False
            if rec['task_id']:
                c=self.store.row(db,rec['task_id']);child=dict(c);child['result']=json.loads(c['result']) if c['result'] else None
                children[step['step_id']]=child
                completed=self.tasks.execution.native_completed(c['action_id'])
            observations.append(self.observer.observe(step,child,completed))
        return root,p,s,row,observations,children

    def permission(self,spec):
        for step in spec['steps']:
            a=self.tasks.registry.from_dict(dict(task_id=str(uuid4()),action_id=str(uuid4()),tool_id=step['tool_id'],arguments=step['arguments'],scope=SYSTEM_TOOLS[step['tool_id']]))
            if self.tasks.policy.evaluate(a).decision!='allow':return False
        return True

    def record(self,pid,task_id):
        with self.store.transaction() as db:
            p=self.plans.row(db,pid);spec=json.loads(p['spec']);child=dict(self.store.row(db,task_id))
            child['result']=json.loads(child['result']) if child['result'] else None
            linked=db.execute('SELECT step_id FROM plan_steps WHERE plan_id=? AND task_id=?',(pid,task_id)).fetchone()
            if linked is None:deny('RECOVERY_STORE_INVALID')
            step=next(x for x in spec['steps'] if x['step_id']==linked['step_id'])
            observed=self.observer.observe(step,child,self.tasks.execution.native_completed(child['action_id']))
            self.plans.event(db,pid,'observed_'+step['step_id']+'_'+observed.outcome.value)

    def eligibility(self,p,s,row,obs):
        if p['session_id']!=self.tasks.session_id:return 'session_expired'
        if s['schema_version']==3 or any(x['condition'] for x in s['steps']):return 'unsupported'
        if s['schema_version'] in (4,5,6):
            try:self.plans.skills.check(s)
            except TaskError:return 'unsupported'
        if p['cancel_requested'] or p['status']=='cancelled':return 'cancelled'
        if p['status']=='unknown' or any(x.outcome==Outcome.UNKNOWN for x in obs):return 'unknown'
        if p['status'] not in ('failed','partially_completed'):return 'not_failed'
        if p['error_code'] in ('PLAN_TIMEOUT','PLAN_EXECUTION_ERROR','SESSION_EXPIRED'):return 'terminal'
        if row is None or row['session_id']!=self.tasks.session_id:return 'session_expired'
        self.lineage(self.store.conn,p['plan_id'])
        if row['active_ms']>=20000 or row['dispatches']>=8:return 'budget_exhausted'
        allowed={Outcome.COMPLETED,Outcome.MISSING,Outcome.PERMISSION,Outcome.TRANSIENT}
        if any(x.outcome not in allowed for x in obs):return 'terminal'
        if not any(x.outcome in (Outcome.PERMISSION,Outcome.TRANSIENT) for x in obs):return 'unclassified'
        if self.plans.active is not None:return 'busy'
        if not self.permission(s):return 'permission_required'
        return 'available'

    def fresh(self,root,ref,children):
        child=children.get(ref['step_id']);start=self.receipts.get((root,ref['step_id']))
        age=None if start is None else (self.clock()-start)*1000
        return child is not None and child['task_id']==ref['task_id'] and digest(child['result'])==ref['result_sha256'] and age is not None and 0<=age<=15000

    def validate_link(self,db,p,s):
        validate_recovery_spec(s);r=s['recovery'];root=self.plans.row(db,r['root_plan_id']);original=json.loads(root['spec'])
        row=self.lineage(db,root['plan_id']);proposal=json.loads(row['proposal']) if row['proposal'] else None
        if original['schema_version']==3 or any(x['condition'] for x in original['steps']) or row['continuation_id']!=p['plan_id'] or proposal is None or proposal['spec']!=s:deny('RECOVERY_STORE_INVALID')
        if s['goal']!=original['goal'] or r['root_spec_sha256']!=digest(original) or r['root_revision']!=root['revision']:deny('RECOVERY_STORE_INVALID')
        if root['error_code']!=('SYSTEM_PERMISSION_DENIED' if r['reason']=='permission_restored' else 'CPU_SAMPLE_INVALID'):deny('RECOVERY_STORE_INVALID')
        retained={x['step_id']:x for x in r['retained']};remaining=[]
        for step in original['steps']:
            if step['step_id'] in retained:
                ref=retained[step['step_id']]
                x=db.execute('SELECT t.* FROM plan_steps s JOIN tasks t ON t.task_id=s.task_id WHERE s.plan_id=? AND s.step_id=?',(root['plan_id'],step['step_id'])).fetchone()
                if x is None or x['task_id']!=ref['task_id'] or x['status']!='succeeded' or digest(json.loads(x['result']))!=ref['result_sha256']:deny('RECOVERY_STORE_INVALID')
            else:remaining.append(dict(step,depends_on=[d for d in step['depends_on'] if d not in retained]))
        if set(retained)-{x['step_id'] for x in original['steps']} or s['steps']!=remaining:deny('RECOVERY_STORE_INVALID')

    def guard(self,db,p,s):
        self.validate_link(db,p,s);root,rp,rs,row,obs,children=self.context(db,s['recovery']['root_plan_id'])
        ticket=self.tickets.get(root)
        if rs['schema_version'] in (4,5,6):self.plans.skills.check(rs)
        if rp['session_id']!=self.tasks.session_id or row['session_id']!=self.tasks.session_id:deny('RECOVERY_SESSION_EXPIRED')
        if s['recovery']['policy_version']!=self.tasks.policy.version:deny('RECOVERY_POLICY_CHANGED')
        if ticket is None or (p['status']=='draft' and self.clock()>=ticket):deny('RECOVERY_EXPIRED')
        if any(not self.fresh(root,x,children) for x in s['recovery']['retained']):deny('RECOVERY_STALE')
        if row['active_ms']>=20000 or row['dispatches']>8:deny('RECOVERY_BUDGET')
        if not self.permission(rs):deny('RECOVERY_PERMISSION_REQUIRED')

    def prepare(self,pid,revision):
        with self.plans.gate,self.store.transaction() as db:
            root,p,s,row,obs,children=self.context(db,pid)
            if pid!=root or type(revision) is not int or revision!=p['revision']:deny('PLAN_STALE')
            if row and row['proposal'] is not None:deny('RECOVERY_EXISTS')
            if self.eligibility(p,s,row,obs)!='available':deny()
            refs=[];steps=[]
            for step,o in zip(s['steps'],obs):
                child=children.get(step['step_id'])
                ref=dict(step_id=step['step_id'],task_id=child['task_id'],result_sha256=digest(child['result'])) if o.outcome==Outcome.COMPLETED else None
                if ref and self.fresh(root,ref,children):refs.append(ref)
                else:steps.append(step)
            ids={x['step_id'] for x in refs}
            steps=[dict(x,depends_on=[d for d in x['depends_on'] if d not in ids]) for x in steps]
            if not steps or len(steps)+row['dispatches']>8:deny('RECOVERY_DISPATCH_LIMIT')
            spec=dict(schema_version=3,plan_id=str(uuid4()),goal=s['goal'],template='recovery_read',drive=None,threshold=None,steps=steps,
                recovery=dict(root_plan_id=root,root_revision=p['revision'],root_spec_sha256=digest(s),policy_version=self.tasks.policy.version,
                    reason='permission_restored' if any(x.outcome==Outcome.PERMISSION for x in obs) else 'transient_read',retained=refs))
            validate_recovery_spec(spec)
            proposal=dict(spec=spec,expires_at_utc_ms=time.time_ns()//1000000+120000)
            db.execute("UPDATE plan_recoveries SET proposal=?,state='offered' WHERE root_id=? AND proposal IS NULL",(json.dumps(proposal),root))
            self.tickets[root]=self.clock()+120
            while len(self.tickets)>128:self.tickets.popitem(last=False)
            self.plans.event(db,root,'recovery_offered')
        return self.view(root)

    def submit(self,root,revision):
        with self.plans.gate:
            with self.store.transaction() as db:
                rid,p,s,row,obs,children=self.context(db,root)
                if s['schema_version']==6:
                    guard=getattr(self.plans,'instruction_authority',None)
                    if guard is None:deny('INSTRUCTION_CAPABILITY_INVALID')
                    guard(s)
                if rid!=root or p['session_id']!=self.tasks.session_id or type(revision) is not int or revision!=p['revision']:deny('PLAN_STALE')
                if row is None or row['proposal'] is None:deny()
                proposal=json.loads(row['proposal']);spec=proposal['spec'];pid=spec['plan_id']
                if row['continuation_id'] is None:
                    if row['state']!='offered' or self.clock()>=self.tickets.get(root,-1):deny('RECOVERY_EXPIRED')
                    if self.eligibility(p,s,row,obs)!='available':deny()
                    db.execute("INSERT INTO plans(plan_id,session_id,spec,status) VALUES (?,?,?,'draft')",(pid,self.tasks.session_id,json.dumps(spec,ensure_ascii=False)))
                    for i,x in enumerate(spec['steps']):db.execute('INSERT INTO plan_steps(plan_id,position,step_id) VALUES (?,?,?)',(pid,i,x['step_id']))
                    db.execute("UPDATE plan_recoveries SET continuation_id=?,state='submitted' WHERE root_id=?",(pid,root))
                    self.plans.event(db,pid,'recovery_prepared');self.plans.event(db,root,'recovery_linked')
                    # The original revision advances only for audit events? Events do
                    # not alter revision/spec/failure; source binding stays immutable.
                cp=self.plans.row(db,pid)
                if cp['status']=='draft':self.guard(db,cp,spec)
            self.plans.submit(pid,0)
        return self.view(root)

    def view(self,pid):
        with self.plans.gate,self.store.transaction() as db:
            root,p,s,row,obs,children=self.context(db,pid)
            reason=self.eligibility(p,s,row,obs);proposal=json.loads(row['proposal']) if row and row['proposal'] else None
            state='available' if reason=='available' else 'unavailable';continuation=None
            if proposal:
                state=row['state']
                if state=='offered':
                    if self.clock()>=self.tickets.get(root,-1):state='expired'
                    elif proposal['spec']['recovery']['policy_version']!=self.tasks.policy.version:state='invalidated'
                    elif any(not self.fresh(root,x,children) for x in proposal['spec']['recovery']['retained']):state='invalidated'
                if row['continuation_id']:continuation=self.plans._view(db,row['continuation_id'])
            all_completed=all(x.outcome==Outcome.COMPLETED for x in obs)
            freshness=[]
            for x in obs:
                stamp=self.receipts.get((root,x.step_id));age=None if stamp is None else (self.clock()-stamp)*1000
                age=int(age) if age is not None and 0<=age<=2**53-2 else None
                freshness.append(dict(step_id=x.step_id,age_ms=age,fresh=x.outcome==Outcome.COMPLETED and age is not None and age<=15000))
            assessment='satisfied' if all_completed else 'partial' if any(x.outcome==Outcome.COMPLETED for x in obs) else 'blocked'
            if any(x.outcome==Outcome.UNKNOWN for x in obs):assessment='indeterminate'
            if continuation and continuation['status']=='completed':assessment='satisfied'
            in_flight=max(0,(self.clock()-self.running[1])*1000) if self.running and self.running[0]==root else 0
            return dict(root_plan_id=root,root_revision=p['revision'],eligible=state=='available',reason=reason,status=state,
                assessment=assessment,observations=[dict(step_id=x.step_id,outcome=x.outcome.value,reason=x.reason) for x in obs],
                freshness=freshness,
                proposal=proposal['spec'] if proposal else None,expires_at_utc_ms=proposal['expires_at_utc_ms'] if proposal else None,
                remaining_active_ms=max(0,int(20000-row['active_ms']-in_flight)) if row else 0,dispatches=row['dispatches'] if row else 0,continuation=continuation)
