"""Merkezi task execution girişi; izin, approval ve journal otoritedir."""
from dataclasses import asdict
import json
import time
from uuid import uuid4
import queue
import threading
from contextlib import nullcontext

from nova.application.tools import PermissionService, ToolRegistry
from nova.domain.tasks import ActionRequest, ApprovalGrant, ExecutionResult, TaskError, TERMINAL
from nova.infrastructure.task_store import TaskStore


class ExecutionService:
    def __init__(self, store: TaskStore, registry: ToolRegistry, policy: PermissionService, session_id: str, clock=time.time):
        self.store, self.registry, self.policy = store, registry, policy
        self.session_id, self.clock = session_id, clock
        self.approval_ttl = 120
        self.native_timeout = 3.0
        self.native_receipts={};self.receipt_lock=threading.Lock()
        self.skill_guard=None

    def native_completed(self,action_id):
        with self.receipt_lock:
            receipt=self.native_receipts.get(action_id)
            return receipt is not None and receipt.is_set()

    def dispatch(self,action,deadline,policy_version=None,resource_binding=None):
        if action.tool_id.startswith('fake.'):
            return self.registry.execute(action,deadline)
        # Native çağrı takılırsa bounded caller unknown kaydeder; thread zorla sonlandırılmaz.
        response=queue.Queue(maxsize=1)
        ended=threading.Event()
        with self.receipt_lock:
            for key in list(self.native_receipts):
                if len(self.native_receipts)<64:break
                if self.native_receipts[key].is_set():del self.native_receipts[key]
            if len(self.native_receipts)>=64:return ExecutionResult('unknown','Native işlem kaydı dolu; yeniden yürütülmedi.',False)
            self.native_receipts[action.action_id]=ended
        def worker():
            result=None;error=None
            try:
                with self.skill_guard(action.task_id) if self.skill_guard else nullcontext():
                    result=self.registry.execute(action,deadline,policy_version=policy_version,**({'resource_binding':resource_binding} if resource_binding is not None else {}))
            except BaseException as e:error=e
            finally:ended.set() # registry/native contexts returned; not a caller-timeout claim
            response.put((result,error))
        threading.Thread(target=worker,daemon=True,name='nova-native-dispatch').start()
        limit=10 if action.tool_id.startswith('mcp.github.') else self.native_timeout
        try:result,error=response.get(timeout=max(0,min(limit,deadline-time.monotonic())))
        except queue.Empty:return ExecutionResult('unknown','Windows isteği süre içinde doğrulanamadı; otomatik tekrar yapılmaz.',False)
        if error is not None:raise error
        return result

    def action(self, row) -> ActionRequest:
        return self.registry.from_dict(json.loads(row["spec"]))

    def check_session(self, row):
        if row["session_id"] != self.session_id:
            raise TaskError("TASK_SESSION_INVALID", "Bu görev önceki oturuma ait; yeniden yürütülemez.", 403)

    def check_recovery_policy(self,db,task_id):
        parent=db.execute('SELECT p.spec FROM plan_steps s JOIN plans p ON p.plan_id=s.plan_id WHERE s.task_id=?',(task_id,)).fetchone()
        if parent:
            spec=json.loads(parent['spec'])
            if spec.get('schema_version')==3 and spec['recovery']['policy_version']!=self.policy.version:
                raise TaskError('RECOVERY_POLICY_CHANGED','Devam izni politikası değişti; eski yetkiyle yürütülmedi.',403)

    def prepare(self, task_id: str):
        with self.store.transaction() as db:
            row = self.store.row(db, task_id)
            self.check_session(row)
            self.check_recovery_policy(db,task_id)
            if row["status"] in TERMINAL:
                return
            action = self.action(row)
            decision = self.policy.evaluate(action)
            if decision.decision == "deny":
                self.store.transition(db, task_id, "failed", "permission_denied", decision.reason_code or "PERMISSION_DENIED")
            elif decision.decision == "require_approval":
                if row["status"] == "running":
                    db.execute("INSERT INTO approvals VALUES (?,?,?,?,?,?,?,?)", (
                        str(uuid4()), task_id, action.action_id, self.registry.windows.approval_spec(action) if self.registry.windows else action.canonical(), self.session_id,
                        decision.policy_version, self.clock() + self.approval_ttl, "pending"))
                    self.store.transition(db, task_id, "awaiting_approval", "approval_requested")
            else:
                self.store.event(db, task_id, "permission_allowed")

    def respond(self, task_id: str, approval_id: str, approve: bool):
        with self.store.transaction() as db:
            row = self.store.row(db, task_id)
            self.check_session(row)
            record = db.execute("SELECT * FROM approvals WHERE approval_id=?", (approval_id,)).fetchone()
            if record is None or record["task_id"] != task_id:
                raise TaskError("APPROVAL_MISMATCH", "Onay bu göreve ait değil.", 403)
            if record["state"] != "pending" or row["status"] != "awaiting_approval":
                raise TaskError("APPROVAL_REPLAY", "Bu onay daha önce kullanıldı veya geçersiz.")
            self._grant(record, row)
            if not approve:
                db.execute("UPDATE approvals SET state='rejected' WHERE approval_id=?", (approval_id,))
                self.store.transition(db, task_id, "cancelled", "approval_rejected", "APPROVAL_REJECTED")
                return
            if self.policy.evaluate(self.action(row)).decision != "require_approval":
                raise TaskError("PERMISSION_DENIED", "Güncel politika bu onaya izin vermiyor.", 403)
            db.execute("UPDATE approvals SET state='granted' WHERE approval_id=?", (approval_id,))
            self.store.event(db, task_id, "approval_granted")

    def _grant(self, record, row) -> ApprovalGrant:
        if (record["task_id"] != row["task_id"] or record["action_id"] != row["action_id"]
            or record["session_id"] != self.session_id):
            raise TaskError("APPROVAL_MISMATCH", "Onay eylem veya oturumla eşleşmiyor.", 403)
        if self.registry.windows:self.registry.windows.approval_binding(self.action(row),record['specification'])
        elif record['specification']!=row['spec']:raise TaskError('APPROVAL_MISMATCH','Onay görevle eşleşmiyor.',403)
        if record["policy_version"] != self.policy.version:
            raise TaskError("APPROVAL_POLICY_CHANGED", "İzin politikası değişti; eski onay geçersiz.", 403)
        if record["expires_at"] <= self.clock():
            raise TaskError("APPROVAL_EXPIRED", "Onayın süresi doldu; yeni bir görev oluşturun.")
        return ApprovalGrant(record["approval_id"], record["task_id"], record["action_id"],
            record["session_id"], record["policy_version"], record["expires_at"], record["specification"])

    def execute(self, task_id: str, deadline: float):
        with self.store.transaction() as db:
            row = self.store.row(db, task_id)
            self.check_session(row)
            self.check_recovery_policy(db,task_id)
            if row["status"] in TERMINAL:
                return
            if db.execute("SELECT 1 FROM execution_journal WHERE action_id=?", (row["action_id"],)).fetchone():
                raise TaskError("EXECUTION_ALREADY_RECORDED", "Eylem daha önce başlatıldı; tekrar yürütülmez.")
            if row["status"] not in ("running", "awaiting_approval"):
                raise TaskError("TASK_STATE_CONFLICT", "Eylem yürütmeye hazır değil.")
            if row["cancel_requested"]:
                self.store.transition(db, task_id, "cancelled", "cancelled_before_execution", "TASK_CANCELLED")
                return
            if time.monotonic() >= deadline:
                raise TaskError("WORKFLOW_TIMEOUT", "Görev süre sınırını aştı.")
            action = self.action(row)
            self.registry.validate(action)
            decision = self.policy.evaluate(action)
            if decision.decision == "deny":
                raise TaskError("PERMISSION_DENIED", "Eylem güncel politikada reddedildi.", 403)
            if decision.decision == "require_approval":
                record = db.execute("SELECT * FROM approvals WHERE task_id=?", (task_id,)).fetchone()
                if record is None or record["state"] != "granted":
                    raise TaskError("APPROVAL_REQUIRED", "Eylem için açık ekran onayı gerekli.", 403)
                self._grant(record, row)
            # Journal ve grant tüketimi tek transaction: crash'te tekrar çalıştırılmaz.
            final = self.policy.evaluate(action)
            if final != decision:
                raise TaskError("PERMISSION_CHANGED", "Yürütme öncesinde izin değişti.", 403)
            if decision.decision == "require_approval":
                self._grant(record, row)
                db.execute("UPDATE approvals SET state='consumed' WHERE task_id=?", (task_id,))
            if row["status"] == "awaiting_approval":
                self.store.transition(db, task_id, "running", "execution_authorized")
            db.execute("INSERT INTO execution_journal VALUES (?,?,'started',NULL)", (action.action_id, task_id))
            self.store.event(db, task_id, "execution_intent")

        # DB transaction dışında adapter. İptal başladıktan sonraki etkileri geri almış sayılmaz.
        adapter_code='TOOL_ERROR'
        try:
            from nova.domain.system_tools import MUTATIONS
            binding=json.loads(record['specification'])['endpoint_ref'] if action.tool_id in MUTATIONS else None
            result = self.dispatch(action,deadline,decision.policy_version,**({'resource_binding':binding} if binding else {}))
            from nova.domain.filesystem import TOOLS as FS
            if type(result) is not ExecutionResult or result.simulated != action.tool_id.startswith('fake.') or result.status not in (('succeeded','failed','unknown') if action.tool_id in FS else ('succeeded','unknown')):
                raise ValueError("invalid fake result")
            if action.tool_id in FS and result.details and result.details.error_code:adapter_code=result.details.error_code
            if action.tool_id in FS:
                from nova.domain.filesystem import valid_result as fs_result
                if not fs_result(action,result):raise ValueError('Invalid filesystem receipt')
            from nova.domain.plans import valid_result,KINDS
            if action.tool_id in KINDS and result.status=='succeeded' and not valid_result(result,action.tool_id):
                raise TaskError('PLAN_RESULT_INVALID','Yerel ölçüm sonucu doğrulanamadı; değer kullanılmadı.')
        except TaskError as error:
            from nova.domain.system_tools import SYSTEM_TOOLS
            from nova.domain.filesystem import TOOLS as FS
            if action.tool_id in SYSTEM_TOOLS or action.tool_id in FS or action.tool_id.startswith('mcp.'):adapter_code=error.code
            result = ExecutionResult('failed',error.message,action.tool_id.startswith('fake.'))
        except Exception:
            if action.tool_id.startswith('fake.'):
                result = ExecutionResult("failed", "Simülasyon aracı hata verdi; gerçek Windows işlemi yapılmadı.")
            else:
                result = ExecutionResult('unknown','Windows işleminin sonucu doğrulanamadı; otomatik tekrar yapılmaz.',False)
        with self.store.transaction() as db:
            row = self.store.row(db, task_id)
            uncertain = row["cancel_requested"] or time.monotonic() >= deadline or result.status == 'unknown'
            status = "cancelled" if action.tool_id.startswith('mcp.') and adapter_code=='MCP_CANCELLED_BEFORE_DISPATCH' else "unknown" if uncertain else result.status
            if status=='cancelled':uncertain=True
            code = "TASK_CANCELLED" if status=="cancelled" else "OUTCOME_UNKNOWN" if uncertain else (adapter_code if status == "failed" else None)
            public = None if uncertain else asdict(result)
            db.execute("UPDATE execution_journal SET state=?,result=? WHERE action_id=?",
                (status, json.dumps(public, ensure_ascii=False) if public else None, action.action_id))
            self.store.transition(db, task_id, status, "execution_result", code, public)

    def cancel(self, task_id):
        with self.store.transaction() as db:
            row=self.store.row(db,task_id)
            from nova.domain.filesystem import TOOLS as FS
            if self.registry.filesystem and row['status'] not in TERMINAL and json.loads(row['spec'])['tool_id'] in FS and db.execute('SELECT 1 FROM execution_journal WHERE task_id=?',(task_id,)).fetchone():
                self.registry.filesystem.cancelled.add(task_id)
            mcp=json.loads(row['spec'])['tool_id'].startswith('mcp.') and row['status']=='running'
        if mcp and self.registry.mcp:
            def commit():
                with self.store.transaction() as db:self.cancel_db(db,task_id)
            self.registry.mcp.cancel_task(task_id,commit)
            return
        with self.store.transaction() as db:
            self.cancel_db(db,task_id)

    def cancel_db(self,db,task_id):
        row = self.store.row(db, task_id)
        self.check_session(row)
        if row["status"] in TERMINAL:
            raise TaskError("TASK_STATE_CONFLICT", "Tamamlanmış görev iptal edilemez.")
        if row["cancel_requested"]:
            return
        db.execute("UPDATE tasks SET cancel_requested=1 WHERE task_id=?", (task_id,))
        journal = db.execute("SELECT 1 FROM execution_journal WHERE task_id=?", (task_id,)).fetchone()
        if journal:
            self.store.event(db, task_id, "cancellation_requested")
        else:
            db.execute("UPDATE approvals SET state='invalidated' WHERE task_id=?", (task_id,))
            self.store.transition(db, task_id, "cancelled", "cancelled_before_execution", "TASK_CANCELLED")

    def reconcile(self, task_id: str):
        # Fake etkileri yalnızca sabit sonuç üretir. Windows adapter'ı için kullanılamaz.
        with self.store.transaction() as db:
            row = self.store.row(db, task_id)
            action = self.action(row)
            if row["status"] != "unknown" or not action.tool_id.startswith("fake."):
                raise TaskError("RECONCILIATION_DENIED", "Yalnızca belirsiz simülasyon sonucu uzlaştırılabilir.")
            result = asdict(ExecutionResult("failed", "Simülasyon belirsiz olarak kapatıldı; eylem tekrar yürütülmedi."))
            db.execute("UPDATE execution_journal SET state='failed',result=? WHERE task_id=?", (json.dumps(result, ensure_ascii=False), task_id))
            self.store.transition(db, task_id, "failed", "reconciled_without_retry", "RECONCILED_NO_RETRY", result)
