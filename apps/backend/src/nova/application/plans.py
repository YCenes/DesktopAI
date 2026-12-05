"""Mevcut TaskWorkflow için bounded plan state/persistence; native çağrı yapmaz."""
import json
from dataclasses import asdict
import threading
import time
from uuid import uuid4
from nova.domain.plans import validate_spec,goal_request,steps_for,TERMINAL,measurement
from nova.domain.system_tools import SYSTEM_TOOLS
from nova.domain.planning import KINDS
from nova.domain.tasks import TaskError,identifier

class PlanService:
    def __init__(self,tasks):
        self.tasks=tasks;self.store=tasks.store;self.active=None;self.thread=None;self.closed=False;self.reservation=None
        self.gate=threading.RLock()
        with self.store.transaction() as db:
            for p in db.execute("SELECT * FROM plans WHERE status IN ('draft','running')").fetchall():
                # TaskStore recovery has already classified child journals. Never replay.
                unknown=db.execute("SELECT 1 FROM plan_steps s JOIN tasks t ON t.task_id=s.task_id WHERE s.plan_id=? AND t.status='unknown'",(p['plan_id'],)).fetchone()
                db.execute("UPDATE plans SET status=?,error_code='SESSION_EXPIRED',revision=revision+1 WHERE plan_id=?",('unknown' if unknown else 'cancelled',p['plan_id']))
                self.event(db,p['plan_id'],'restart_no_replay')
                self.stop_steps(db,p['plan_id'])
        from nova.application.recovery import RecoveryService
        self.recovery=RecoveryService(self)
        from nova.application.skills import SkillsService
        self.skills=SkillsService(self)
        tasks.execution.skill_guard=self.skills.native_lease

    def event(self,db,pid,kind):
        seq=db.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM plan_events WHERE plan_id=?',(pid,)).fetchone()[0]
        db.execute('INSERT INTO plan_events VALUES (?,?,?,?)',(pid,seq,kind,time.time()))

    def row(self,db,pid):
        identifier(pid)
        row=db.execute('SELECT * FROM plans WHERE plan_id=?',(pid,)).fetchone()
        if row is None:raise TaskError('PLAN_NOT_FOUND','Plan bulunamadı.',404)
        spec=validate_spec(json.loads(row['spec']))
        if spec['schema_version'] in (5,6):self.skills.check(spec,current=False)
        if spec['schema_version']==3:self.recovery.validate_link(db,row,spec)
        if spec['plan_id']!=pid or row['status'] not in TERMINAL|{'draft','running'} or type(row['revision']) is not int or not 0<=row['revision']<=2**53-2 or row['cancel_requested'] not in (0,1):
            raise TaskError('PLAN_STORE_INVALID','Plan kaydı doğrulanamadı; yürütülmedi.',503)
        rows=db.execute('SELECT * FROM plan_steps WHERE plan_id=? ORDER BY position',(pid,)).fetchall()
        if len(rows)!=len(spec['steps']):raise TaskError('PLAN_STORE_INVALID','Plan adım kaydı eksik.',503)
        for i,(s,expected) in enumerate(zip(rows,spec['steps'])):
            if s['position']!=i or s['step_id']!=expected['step_id'] or s['status'] not in ('pending','running','queued','awaiting_approval','completed','failed','cancelled','skipped','unknown'):
                raise TaskError('PLAN_STORE_INVALID','Plan adım durumu geçersiz.',503)
            if s['task_id']:
                child=self.store.row(db,s['task_id']);action=self.tasks.execution.action(child)
                if child['session_id']!=row['session_id'] or action.tool_id!=expected['tool_id'] or asdict(action.arguments)!=expected['arguments'] or s['status'] in ('pending','skipped'):
                    raise TaskError('PLAN_STORE_INVALID','Plan ve alt görev eşleşmiyor.',503)
            elif s['status'] not in ('pending','skipped') or s['status']=='skipped' and s['reason'] not in ('condition_false','plan_stopped'):
                raise TaskError('PLAN_STORE_INVALID','Plan alt görev referansı eksik.',503)
        return row

    def prepare(self,goal,drive=None):
        request=goal_request(goal)
        if not request:raise TaskError('PLAN_UNSUPPORTED','Yalnız desteklenen A/B/C hedefleri planlanabilir.',422)
        if request['template']=='power_audio_snapshot':
            if drive is not None:raise TaskError('PLAN_INVALID','Bu beceride disk girdisi yok.',422)
            skill=self.skills.registry.by_selector('power_audio_snapshot')
            return self.skills.prepare(skill.skill_id,skill.version,skill.manifest_sha256,{},goal)
        if request['template']!='system_overview' and drive is not None:raise TaskError('PLAN_INVALID','Bu planda disk argümanı yok.',422)
        spec=dict(schema_version=1,plan_id=str(uuid4()),goal=goal,**{**request,'drive':drive},steps=steps_for(request['template'],drive,request['threshold']))
        validate_spec(spec)
        return self.persist(spec)

    def persist(self,spec):
        validate_spec(spec)
        if spec['schema_version'] in (4,5,6):self.skills.check(spec)
        if spec['schema_version']==3:raise TaskError('RECOVERY_INVALID','Devam yalnız doğrulanmış kaynak plandan oluşturulur.',403)
        with self.gate,self.store.transaction() as db:
            if self.closed:raise TaskError('PLAN_CLOSED','Oturum kapanıyor.')
            db.execute("INSERT INTO plans(plan_id,session_id,spec,status) VALUES (?,?,?,'draft')",(spec['plan_id'],self.tasks.session_id,json.dumps(spec,ensure_ascii=False)))
            for i,s in enumerate(spec['steps']):db.execute('INSERT INTO plan_steps(plan_id,position,step_id) VALUES (?,?,?)',(spec['plan_id'],i,s['step_id']))
            self.event(db,spec['plan_id'],'plan_prepared')
        return self.view(spec['plan_id'])

    def submit(self,pid,revision):
        if not self.gate.acquire(blocking=False):raise TaskError('WORKFLOW_BUSY','Görev admission kapısı meşgul; otomatik bekleme yok.')
        try:return self._submit(pid,revision)
        except BaseException:
            if self.reservation==pid:self.reservation=None;self.tasks._workflow_lock.release()
            raise
        finally:self.gate.release()

    def _submit(self,pid,revision):
        with self.gate:
            with self.store.transaction() as db:
                p=self.row(db,pid)
                if p['session_id']!=self.tasks.session_id:raise TaskError('TASK_SESSION_INVALID','Plan önceki oturuma ait.',403)
                if p['status']!='draft':return self.view_after_transaction(db,pid)
                spec=json.loads(p['spec'])
                if spec['schema_version'] in (4,5,6):self.skills.check(spec)
                if spec['schema_version']==3:self.recovery.guard(db,p,spec)
                if spec['schema_version']==6:
                    guard=getattr(self,'instruction_authority',None)
                    if guard is None:raise TaskError('INSTRUCTION_CAPABILITY_INVALID','Talimat planlama uyumluluğu kullanılamıyor; plan başlatılmadı.',409)
                    guard(spec)
                if self.closed or self.active or not self.tasks._workflow_lock.acquire(blocking=False):raise TaskError('WORKFLOW_BUSY','Başka görev veya plan çalışıyor; otomatik bekleme yok.')
                self.reservation=pid
                if type(revision) is not int or p['revision']!=revision:raise TaskError('PLAN_STALE','Plan değişti; yenileyin.')
                db.execute("UPDATE plans SET status='running',revision=revision+1 WHERE plan_id=?",(pid,));self.event(db,pid,'plan_submitted')
            self.active=pid
            self.reservation=None
            self.thread=threading.Thread(target=self.run,args=(pid,),daemon=True,name='nova-plan')
            try:self.thread.start()
            except BaseException:
                self.active=None;self.tasks._workflow_lock.release();self.finish(pid,'PLAN_START_FAILED');raise
        return self.view(pid)

    def view_after_transaction(self,db,pid):
        # Return after the caller's transaction exits; re-entrant transaction is forbidden.
        return self._view(db,pid)

    def run(self,pid):
        root=None;started=self.recovery.clock()
        try:
            root,remaining=self.recovery.start_run(pid,started)
            if remaining<=0:raise TaskError('WORKFLOW_TIMEOUT','Paylaşılan süre bütçesi bitti.')
            self.tasks.workflow.run_plan(pid,self,time.monotonic()+max(0,remaining-(self.recovery.clock()-started)))
        except BaseException as error:
            with self.store.transaction() as db:
                ids=[r[0] for r in db.execute("SELECT s.task_id FROM plan_steps s JOIN tasks t ON t.task_id=s.task_id WHERE s.plan_id=? AND t.status IN ('queued','running','awaiting_approval')",(pid,))]
            code=error.code if isinstance(error,TaskError) and error.code.startswith('RECOVERY_') else 'PLAN_TIMEOUT' if isinstance(error,TaskError) and error.code=='WORKFLOW_TIMEOUT' else 'PLAN_EXECUTION_ERROR'
            for tid in ids:self.tasks.fail(tid,code)
            self.finish(pid,code)
        finally:
            with self.gate:
                try:
                    if root:self.recovery.end_run(root,pid,self.recovery.clock()-started)
                finally:self.recovery.running=None;self.active=None;self.tasks._workflow_lock.release()

    def stop_steps(self,db,pid):
        for s in db.execute('SELECT s.*,t.status AS child_status FROM plan_steps s LEFT JOIN tasks t ON t.task_id=s.task_id WHERE s.plan_id=?',(pid,)).fetchall():
            if s['child_status']:
                status='completed' if s['child_status']=='succeeded' else s['child_status']
                if s['status']=='failed' and s['reason']:continue
                if status not in ('queued','running','awaiting_approval'):db.execute('UPDATE plan_steps SET status=? WHERE plan_id=? AND step_id=?',(status,pid,s['step_id']))
            elif s['status']=='pending':db.execute("UPDATE plan_steps SET status='skipped',reason='plan_stopped' WHERE plan_id=? AND step_id=?",(pid,s['step_id']))

    def finish(self,pid,code=None):
        with self.gate,self.store.transaction() as db:
            p=self.row(db,pid)
            if p['status'] in TERMINAL:return
            self.stop_steps(db,pid)
            rows=db.execute('SELECT status,reason FROM plan_steps WHERE plan_id=?',(pid,)).fetchall()
            statuses=[r['status'] for r in rows]
            unknown=any(s in ('unknown','running','queued','awaiting_approval') for s in statuses)
            if unknown:outcome='unknown'
            elif p['cancel_requested']:outcome='cancelled'
            elif code or 'failed' in statuses or 'cancelled' in statuses or any(r['reason']=='plan_stopped' for r in rows):outcome='partially_completed' if 'completed' in statuses else 'failed'
            else:outcome='completed'
            db.execute('UPDATE plans SET status=?,error_code=?,revision=revision+1 WHERE plan_id=?',(outcome,code,pid))
            self.event(db,pid,'plan_'+outcome)

    def select(self,pid,deadline):
        with self.gate:
            with self.store.transaction() as db:
                p=self.row(db,pid);spec=json.loads(p['spec'])
                if p['status']!='running':return None
                if spec['schema_version'] in (4,5,6):self.skills.check(spec)
                if spec['schema_version']==3:self.recovery.guard(db,p,spec)
                if p['cancel_requested'] or time.monotonic()>=deadline:stop='PLAN_CANCELLED' if p['cancel_requested'] else 'PLAN_TIMEOUT'
                else:stop=None
                for i,step in enumerate(spec['steps']):
                    s=db.execute('SELECT * FROM plan_steps WHERE plan_id=? AND step_id=?',(pid,step['step_id'])).fetchone()
                    if s['task_id']:
                        child=self.store.row(db,s['task_id']);status='completed' if child['status']=='succeeded' else child['status']
                        db.execute('UPDATE plan_steps SET status=? WHERE plan_id=? AND step_id=?',(status,pid,step['step_id']))
                        if status!='completed':stop=child['error_code'] or 'PLAN_STEP_FAILED'
                        elif not stop:
                            try:
                                measurement(json.loads(child['result']),KINDS[step['tool_id']])
                            except (ValueError,TypeError,KeyError):
                                stop='PLAN_MEASUREMENT_UNAVAILABLE'
                                db.execute("UPDATE plan_steps SET status='failed',reason=? WHERE plan_id=? AND step_id=?",(stop,pid,step['step_id']))
                        continue
                    if s['status']=='skipped':continue
                    if stop:break
                    if step['condition']:
                        source=db.execute('SELECT t.result FROM plan_steps s JOIN tasks t ON t.task_id=s.task_id WHERE s.plan_id=? AND s.step_id=? AND t.status=\'succeeded\'',(pid,step['condition']['source_step_id'])).fetchone()
                        try:
                            data=measurement(json.loads(source['result']),'memory')
                            satisfied=data['utilization_percent']>step['condition']['percent']
                        except Exception:stop='PLAN_CONDITION_UNAVAILABLE';break
                        if not satisfied:
                            db.execute("UPDATE plan_steps SET status='skipped',reason='condition_false' WHERE plan_id=? AND step_id=?",(pid,step['step_id']));self.event(db,pid,'condition_false');continue
                    action=self.tasks.registry.from_dict(dict(task_id=str(uuid4()),action_id=str(uuid4()),tool_id=step['tool_id'],arguments=step['arguments'],scope=SYSTEM_TOOLS[step['tool_id']]))
                    self.recovery.dispatched(db,pid,step)
                    # Cancellation and immutable child reservation share gate+transaction.
                    db.execute("INSERT INTO tasks(task_id,action_id,spec,session_id,status) VALUES (?,?,?,?,'queued')",(action.task_id,action.action_id,action.canonical(),self.tasks.session_id))
                    self.store.event(db,action.task_id,'task_created')
                    db.execute("UPDATE plan_steps SET task_id=?,status='running' WHERE plan_id=? AND step_id=?",(action.task_id,pid,step['step_id']))
                    db.execute('UPDATE plans SET revision=revision+1 WHERE plan_id=?',(pid,));self.event(db,pid,'step_reserved')
                    return action.task_id
            self.finish(pid,stop)
            return None

    def cancel(self,pid,revision):
        with self.gate:
            with self.store.transaction() as db:
                p=self.row(db,pid)
                if p['session_id']!=self.tasks.session_id:raise TaskError('TASK_SESSION_INVALID','Plan önceki oturuma ait.',403)
                if p['status'] in TERMINAL:return self._view(db,pid)
                if p['cancel_requested']:return self._view(db,pid)
                # Revision can advance while a step runs; never reject an authorized stop
                # merely because progress advanced. Future/forged revisions are rejected.
                if type(revision) is not int or not 0<=revision<=p['revision']:raise TaskError('PLAN_STALE','Plan sürümü geçersiz.')
                db.execute('UPDATE plans SET cancel_requested=1,revision=revision+1 WHERE plan_id=?',(pid,));self.event(db,pid,'cancel_requested')
                ids=[r[0] for r in db.execute("SELECT s.task_id FROM plan_steps s JOIN tasks t ON t.task_id=s.task_id WHERE s.plan_id=? AND t.status IN ('queued','running','awaiting_approval')",(pid,))]
                for tid in ids:self.tasks.execution.cancel_db(db,tid)
            if self.active!=pid:self.finish(pid,'PLAN_CANCELLED')
        return self.view(pid)

    def _view(self,db,pid):
        p=self.row(db,pid);spec=json.loads(p['spec'])
        steps=[]
        for s in db.execute('SELECT * FROM plan_steps WHERE plan_id=? ORDER BY position',(pid,)).fetchall():
            child=None
            if s['task_id']:
                # Same-store snapshot; TaskService.view cannot nest BEGIN here.
                row=self.store.row(db,s['task_id'])
                child=self.tasks.view_db(db,s['task_id'])
            steps.append(dict(step_id=s['step_id'],status=s['status'],reason=s['reason'],child=child))
        summary=['Ölçümler ayrı zamanlarda alındı; atomik sistem snapshot değildir.']
        facts=list(steps)
        if spec['schema_version']==3:
            summary.append('Devam planı: kaynak planın başarısızlık kaydı korunur. Korunan ölçümler yeniden alınmış sayılmaz.')
            for ref in spec['recovery']['retained']:
                facts.append(dict(child=self.tasks.view_db(db,ref['task_id'])))
        for s in facts:
            result=(s['child'] or {}).get('result') or {};details=result.get('details') or {};data=details.get('data') or {}
            if not data:continue
            stamp=details.get('observed_at_utc_ms');kind=data.get('kind')
            if details.get('availability')!='available' or kind in ('cpu','memory') and data.get('utilization_percent') is None or kind=='power' and data.get('percent') is None:fact='Ölçüm eksik veya kullanılamıyor; değer uydurulmadı.'
            elif kind=='cpu':fact=f"CPU kullanımı %{data['utilization_percent']:.1f} (kısa makine örneği)."
            elif kind=='memory':fact=f"RAM kullanımı %{data['utilization_percent']:.1f}; kullanılabilir {data['available_bytes']/2**30:.2f} GiB."
            elif kind=='power':fact=f"Pil %{data['percent']} · priz durumu: {data['ac_online']}."
            elif kind=='disk':fact=f"{data['drive']} diski kullanılabilir alan: {data['available_to_user_bytes']/2**30:.2f} GiB."
            elif kind=='apps':fact='Görünür uygulamalar (tam process envanteri değil): '+', '.join(a['observed_name'] for a in data['apps'][:8])+(f"; toplam {len(data['apps'])} ad" if len(data['apps'])>8 else '')
            elif kind=='audio':fact=f"Sistem çıkış sesi %{data['percent']:.0f}; sessiz: {'evet' if data['muted'] else 'hayır'}."
            else:fact=result.get('message','')
            summary.append(f'{fact} Ölçüm UTC ms: {stamp}.')
        performance=spec['schema_version'] in (4,5) and self.skills.registry.lookup(spec['skill']['skill_id'],spec['skill']['version'],spec['skill']['manifest_sha256'],current=False).presentation_profile=='local_performance'
        if (performance or spec['template'] in ('performance_assessment','dynamic_read','recovery_read','instruction_skill')) and p['status'] in TERMINAL:
            summary.append('Bu kısa ölçüm kalıcı darboğaz tanısı değildir; uygulama adlarından uygulama başına CPU/RAM çıkarılamaz.')
            for s in facts:
                d=(s['child'] or {}).get('result') or {};data=(d.get('details') or {}).get('data',{})
                if data.get('kind')=='memory' and data.get('utilization_percent',0)>80:summary.append('RAM kullanımı bu ölçümde yüksek: ihtiyaç duymadığınız uygulamaları kendiniz gözden geçirebilirsiniz. Otomatik değişiklik yapılmadı.')
                if data.get('kind')=='cpu' and (data.get('utilization_percent') or 0)>80:summary.append('Kısa CPU örneği yüksek; devam eden yoğun işi gözden geçirin. Tek örnek neden göstermez.')
        return dict(spec=spec,status=p['status'],revision=p['revision'],cancel_requested=bool(p['cancel_requested']),error_code=p['error_code'],steps=steps,
                    events=[dict(r) for r in db.execute('SELECT sequence,kind,created_at FROM plan_events WHERE plan_id=? ORDER BY sequence',(pid,))],summary=summary,
                    required_scopes=sorted({SYSTEM_TOOLS[s['tool_id']] for s in spec['steps'] if not s['condition']}),conditional_scopes=sorted({SYSTEM_TOOLS[s['tool_id']] for s in spec['steps'] if s['condition']}),max_steps=4,budget_seconds=20)

    def view(self,pid):
        with self.store.transaction() as db:return self._view(db,pid)

    def listing(self):
        with self.store.transaction() as db:
            return {'plans':[dict(plan_id=r['plan_id'],goal=json.loads(r['spec'])['goal'],status=r['status'],revision=r['revision']) for r in db.execute('SELECT * FROM plans ORDER BY rowid DESC LIMIT 20')]}

    def close(self):
        with self.gate:
            self.closed=True;pid=self.active
        if pid:self.cancel(pid,self.view(pid)['revision'])
        if self.thread and self.thread.is_alive():self.thread.join(6)
        if self.thread and self.thread.is_alive():raise TaskError('PLAN_CLEANUP_PENDING','Plan kapanışı sürüyor; store açık bırakıldı.')
        self.skills.imports.close()
