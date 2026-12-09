from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
import threading
from uuid import uuid4

from nova.application.execution import ExecutionService
from nova.application.tools import ToolRegistry, PermissionService
from nova.domain.tasks import ActionRequest, ApprovalRequest, TaskError, TERMINAL, identifier
from nova.infrastructure.task_store import TaskStore
from nova.integrations.task_workflow import TaskWorkflow


class TaskService:
    def __init__(self, path: Path, session_id: str | None = None, registry=None, policy=None):
        self.session_id = session_id or str(uuid4())
        self.store = TaskStore(path)
        self.registry = registry or ToolRegistry()
        self.policy = policy or PermissionService(self.registry)
        self.execution = ExecutionService(self.store, self.registry, self.policy, self.session_id)
        self.workflow = TaskWorkflow(self.execution, path.with_name(path.stem + '-checkpoints.sqlite3'))
        self._workflow_lock = threading.Lock()
        self.store.recover(self.session_id)
        from nova.application.plans import PlanService
        self.plans=PlanService(self)
        from nova.application.mcp import McpService
        self.mcp=McpService(self)
        self.registry.mcp=self.mcp
        from nova.application.filesystem import FilesystemService
        self.filesystem=FilesystemService(self)
        self.registry.filesystem=self.filesystem
        if self.registry.windows:self.registry.windows.filesystem=self.filesystem

    def create(self, action: ActionRequest, run=True):
        with self.plans.gate:
            if self.plans.active:raise TaskError('WORKFLOW_BUSY','Plan çalışırken bağımsız görev başlatılamaz.')
            return self._create(action,run)

    def _create(self, action: ActionRequest, run=True):
        self.registry.validate(action)
        with self.store.transaction() as db:
            previous = db.execute("SELECT * FROM tasks WHERE task_id=? OR action_id=?", (action.task_id, action.action_id)).fetchone()
            if previous:
                if previous["spec"] != action.canonical() or previous["session_id"] != self.session_id:
                    raise TaskError("ACTION_ID_CONFLICT", "Görev veya eylem kimliği farklı bir istekte kullanılmış.")
                duplicate = True
            else:
                duplicate = False
                db.execute("INSERT INTO tasks(task_id,action_id,spec,session_id,status) VALUES (?,?,?,?,'queued')",
                    (action.task_id, action.action_id, action.canonical(), self.session_id))
                self.store.event(db, action.task_id, "task_created")
        if run and not duplicate:
            self.run(action.task_id)
        return self.view(action.task_id)

    def run(self, task_id, resume=False, **limits):
        if self.plans.active:raise TaskError('WORKFLOW_BUSY','Plan çalışırken bağımsız görev başlatılamaz.')
        if not self._workflow_lock.acquire(timeout=1):
            self.fail(task_id, "WORKFLOW_BUSY")
            return
        try:
            if self.view(task_id)["status"] in TERMINAL:
                return
            try:
                if self.view(task_id)['action']['tool_id'].startswith('mcp.github.'):
                    limits={**limits,'timeout':min(limits.get('timeout',12),12)}
                self.workflow.run(task_id, resume=resume, **limits)
            except TaskError as error:
                self.fail(task_id, error.code)
            except Exception:
                self.fail(task_id, "WORKFLOW_ERROR")
        finally:
            self._workflow_lock.release()

    def fail(self, task_id, code):
        with self.store.transaction() as db:
            row = self.store.row(db, task_id)
            if row["status"] in TERMINAL:
                return
            journal = db.execute("SELECT 1 FROM execution_journal WHERE task_id=?", (task_id,)).fetchone()
            status = "unknown" if journal else "failed"
            if journal:
                db.execute("UPDATE execution_journal SET state='unknown' WHERE task_id=?", (task_id,))
            self.store.transition(db, task_id, status, "workflow_stopped", "OUTCOME_UNKNOWN" if journal else code)

    def respond(self, task_id, approval_id, approve):
        with self.plans.gate:
            if self.plans.active:raise TaskError('WORKFLOW_BUSY','Plan çalışırken bağımsız görev onayı yürütülemez.')
            return self._respond(task_id,approval_id,approve)

    def _respond(self, task_id, approval_id, approve):
        identifier(task_id); identifier(approval_id)
        self.execution.respond(task_id, approval_id, approve)
        if approve:
            self.run(task_id, resume=True)
        return self.view(task_id)

    def view(self, task_id):
        identifier(task_id)
        with self.store.transaction() as db:
            return self.view_db(db,task_id)

    def view_db(self,db,task_id):
        row = self.store.row(db, task_id)
        action = self.execution.action(row)
        approval = db.execute("SELECT * FROM approvals WHERE task_id=? AND state='pending'", (task_id,)).fetchone()
        public_approval = None
        if approval:
            tool = self.registry.validate(action)
            from nova.domain.filesystem import TOOLS as FS
            effect=tool.expected_effect
            if action.tool_id in FS:effect=self.filesystem.describe(action)+'; üzerine yazma yok; ayrı ekran onayı gerekir.'
            public_approval = asdict(ApprovalRequest(approval["approval_id"], action, tool.risk,
                effect, approval["expires_at"], approval["policy_version"]))
        events = [dict(e) for e in db.execute("SELECT sequence,kind,status,created_at FROM task_events WHERE task_id=? ORDER BY sequence", (task_id,))]
        return {"api_version": "1", "simulated": action.tool_id.startswith('fake.'), "external_calls": 0,
            "action": asdict(action), "status": row["status"],
            "result": json.loads(row["result"]) if row["result"] else None,
            "error_code": row["error_code"], "approval": public_approval, "events": events}

    def list_tasks(self, simulated: bool | None = None):
        with self.store.transaction() as db:
            condition='' if simulated is None else (" WHERE json_extract(spec,'$.tool_id') LIKE 'fake.%'" if simulated else " WHERE json_extract(spec,'$.tool_id') NOT LIKE 'fake.%'")
            ids = [r[0] for r in db.execute("SELECT task_id FROM tasks"+condition+" ORDER BY rowid DESC LIMIT 20")]
        return [self.view(task_id) for task_id in ids]

    def history(self,simulated=None,before=None):
        from nova.domain.filesystem import TOOLS as FS
        conditions=[];params=[]
        if simulated is not None:conditions.append("json_extract(spec,'$.tool_id') "+("LIKE 'fake.%'" if simulated else "NOT LIKE 'fake.%'"))
        with self.store.transaction() as db:
            if before is not None:
                identifier(before)
                cursor=db.execute('SELECT rowid FROM tasks WHERE task_id=?',(before,)).fetchone()
                if cursor is None:raise TaskError('FS_HISTORY_CURSOR','Geçmiş sayfası artık mevcut değil; listeyi yenileyin.')
                conditions.append('rowid<?');params.append(cursor[0])
            where=' WHERE '+' AND '.join(conditions) if conditions else ''
            ids=[r[0] for r in db.execute('SELECT task_id FROM tasks'+where+' ORDER BY rowid DESC LIMIT 21',params)]
        rows=[self.view(i) for i in ids[:20]];items=[];has_more=False
        for row in rows:
            if row['action']['tool_id'] in FS and row['result'] and row['result'].get('details'):
                detail=row['result']['details']
                if detail['completion']=='filesystem_directory':
                    detail['entries']=[];detail['complete']=False;detail['reason']='result_bytes'
            if len(json.dumps({'tasks':items+[row],'has_more':False},ensure_ascii=False).encode())>49152:
                has_more=True;break
            items.append(row)
        has_more=has_more or len(ids)>len(items)
        return {'tasks':items,'has_more':has_more,'next_cursor':items[-1]['action']['task_id'] if has_more and items else None}

    def cancel(self, task_id):
        identifier(task_id)
        self.execution.cancel(task_id)
        return self.view(task_id)

    def invalidate_windows_approvals(self):
        # Policy generation already changed. No policy/launch gate held here.
        with self.store.transaction() as db:
            rows=db.execute("SELECT t.* FROM tasks t JOIN approvals a ON a.task_id=t.task_id WHERE a.state IN ('pending','granted') AND json_extract(t.spec,'$.tool_id') LIKE 'windows.%'").fetchall()
            for row in rows:
                db.execute("UPDATE approvals SET state='invalidated' WHERE task_id=?",(row['task_id'],))
                if row['status']=='awaiting_approval':
                    self.store.transition(db,row['task_id'],'failed','permission_policy_changed','APPROVAL_POLICY_CHANGED')

    def reconcile(self, task_id):
        identifier(task_id)
        self.execution.reconcile(task_id)
        return self.view(task_id)

    def close(self):
        self.filesystem.close()
        self.mcp.close()
        self.plans.close()
        self.workflow.close()
        self.store.close()
