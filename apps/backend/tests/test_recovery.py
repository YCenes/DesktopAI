"""C1: real graph/SQLite, synthetic measurements, no provider/hardware."""
import copy
import json
import sqlite3
import time
from pathlib import Path
import pytest
from contextlib import closing
from nova.domain.tasks import TaskError,ExecutionResult
from nova.domain.recovery import Outcome,ResultObserver,validate_recovery_spec
from nova.api.plan_schemas import RecoveryView
from test_plans import fake_service,grant,wait,B,A,C

def permissions(s,info=True,apps=True):
    x=s.registry.windows.system_permissions.view()
    return s.registry.windows.system_permissions.configure(x['revision'],info,apps,False)

def failed(s,goal=B):
    p=s.plans.prepare(goal,'D' if goal==A else None);s.plans.submit(p['spec']['plan_id'],0)
    return wait(s,p['spec']['plan_id'])

def ready(s):
    permissions(s,apps=False);root=failed(s);permissions(s)
    v=s.plans.recovery.prepare(root['spec']['plan_id'],root['revision']);RecoveryView.model_validate(v)
    return root,v

def test_permission_restore_one_step_reuse_and_original_failure(tmp_path):
    s,calls=fake_service(tmp_path/'db')
    try:
        permissions(s,apps=False);root=failed(s);rid=root['spec']['plan_id']
        assert s.plans.recovery.view(rid)['reason']=='permission_required'
        with pytest.raises(TaskError):s.plans.recovery.prepare(rid,root['revision'])
        permissions(s);v=s.plans.recovery.prepare(rid,root['revision'])
        assert v['proposal']['schema_version']==3 and len(v['proposal']['steps'])==1
        assert len(v['proposal']['recovery']['retained'])==2 and calls==['cpu','memory']
        assert len(s.list_tasks())==3 # denied apps has no execution
        result=s.plans.recovery.submit(rid,root['revision']);cid=result['continuation']['spec']['plan_id'];wait(s,cid)
        result=s.plans.recovery.view(rid);RecoveryView.model_validate(result)
        assert result['assessment']=='satisfied' and result['continuation']['status']=='completed'
        assert calls==['cpu','memory','apps'] and s.plans.view(rid)['status']=='partially_completed'
        assert result['dispatches']==4 and result['remaining_active_ms']<20000
        assert s.plans.recovery.submit(rid,root['revision'])['continuation']['spec']['plan_id']==cid
        assert calls==['cpu','memory','apps']
        with pytest.raises(TaskError):s.plans.recovery.prepare(rid,root['revision'])
        with pytest.raises(TaskError):s.plans.recovery.prepare(cid,result['continuation']['revision'])
    finally:s.close()

def test_confirmed_transient_native_read_failure(tmp_path):
    s,calls=fake_service(tmp_path/'db');grant(s);original=s.registry.windows.system.measure
    def bad(*args,**kw):raise TaskError('CPU_SAMPLE_INVALID','Synthetic completed read failure.')
    s.registry.windows.system.measure=bad
    try:
        root=failed(s);rid=root['spec']['plan_id']
        assert s.plans.recovery.view(rid)['observations'][0]['outcome']=='transient_read'
        s.registry.windows.system.measure=original
        v=s.plans.recovery.prepare(rid,root['revision']);assert not v['proposal']['recovery']['retained']
        r=s.plans.recovery.submit(rid,root['revision']);wait(s,r['continuation']['spec']['plan_id'])
        assert s.plans.recovery.view(rid)['assessment']=='satisfied'
    finally:s.close()

@pytest.mark.parametrize('code',['SYSTEM_UNAVAILABLE','CPU_GROUP_UNSUPPORTED','POWER_UNAVAILABLE','OUTCOME_UNKNOWN','SYSTEM_TIMEOUT'])
def test_unclassified_permanent_timeout_unknown_never_retried(tmp_path,code):
    s,calls=fake_service(tmp_path/'db');grant(s)
    def bad(*a,**k):raise TaskError(code,'Synthetic rejection.')
    s.registry.windows.system.measure=bad
    try:
        root=failed(s)
        with pytest.raises(TaskError):s.plans.recovery.prepare(root['spec']['plan_id'],root['revision'])
        assert not calls
    finally:s.close()

def test_absent_native_completion_receipt_denies_transient_classification():
    o=ResultObserver().observe({'step_id':'cpu','tool_id':'windows.get_cpu_info'},{'status':'failed','error_code':'CPU_SAMPLE_INVALID'})
    assert o.outcome==Outcome.TERMINAL

@pytest.mark.parametrize('mode',['ttl','freshness','policy','revision','budget','dispatches'])
def test_stale_proposal_and_shared_limits(tmp_path,mode):
    s,calls=fake_service(tmp_path/'db')
    try:
        root,v=ready(s);rid=root['spec']['plan_id'];before=list(calls)
        if mode=='ttl':s.plans.recovery.tickets[rid]=s.plans.recovery.clock()-1
        if mode=='freshness':
            for key in s.plans.recovery.receipts:s.plans.recovery.receipts[key]-=16
        if mode=='policy':permissions(s)
        if mode=='budget':
            with s.store.transaction() as db:db.execute('UPDATE plan_recoveries SET active_ms=20000 WHERE root_id=?',(rid,))
        if mode=='dispatches':
            with s.store.transaction() as db:db.execute('UPDATE plan_recoveries SET dispatches=8 WHERE root_id=?',(rid,))
        with pytest.raises(TaskError):s.plans.recovery.submit(rid,root['revision']+1 if mode=='revision' else root['revision'])
        assert calls==before and s.plans.active is None
    finally:s.close()

def test_missing_or_old_freshness_receipt_causes_explicit_remeasurement(tmp_path):
    s,calls=fake_service(tmp_path/'db')
    try:
        permissions(s,apps=False);root=failed(s);permissions(s);s.plans.recovery.receipts.clear()
        v=s.plans.recovery.prepare(root['spec']['plan_id'],root['revision'])
        assert len(v['proposal']['steps'])==3 and not v['proposal']['recovery']['retained']
        assert calls==['cpu','memory']
    finally:s.close()

@pytest.mark.parametrize('field',['arguments','tool','goal','reference'])
def test_independent_link_validation_rejects_altered_proposal(tmp_path,field):
    s,calls=fake_service(tmp_path/'db')
    try:
        root,v=ready(s);rid=root['spec']['plan_id']
        with s.store.transaction() as db:
            p=json.loads(db.execute('SELECT proposal FROM plan_recoveries WHERE root_id=?',(rid,)).fetchone()[0]);spec=p['spec']
            if field=='arguments':spec['steps'][0]['arguments']={'path':'unsafe'}
            if field=='tool':spec['steps'][0]['tool_id']='windows.get_memory_info'
            if field=='goal':spec['goal']='Another goal'
            if field=='reference':spec['recovery']['retained'][0]['result_sha256']='0'*64
            db.execute('UPDATE plan_recoveries SET proposal=? WHERE root_id=?',(json.dumps(p),rid))
        with pytest.raises(TaskError):s.plans.recovery.submit(rid,root['revision'])
        assert calls==['cpu','memory']
    finally:s.close()

def test_cancel_conditional_and_restart_reject_no_replay(tmp_path):
    path=tmp_path/'db';s,calls=fake_service(path)
    p=s.plans.prepare(B);s.plans.cancel(p['spec']['plan_id'],0)
    with pytest.raises(TaskError):s.plans.recovery.prepare(p['spec']['plan_id'],1)
    permissions(s,apps=False);r=failed(s,C)
    with pytest.raises(TaskError):s.plans.recovery.prepare(r['spec']['plan_id'],r['revision'])
    permissions(s);root,v=ready(s);s.close()
    s,calls=fake_service(path)
    try:
        v=s.plans.recovery.view(root['spec']['plan_id']);assert v['status']=='expired'
        with pytest.raises(TaskError):s.plans.recovery.submit(root['spec']['plan_id'],root['revision'])
        assert not calls
    finally:s.close()

def test_additive_migration_rollback(tmp_path):
    from nova.infrastructure.task_store import TaskStore
    path=tmp_path/'bad'
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA user_version=2');db.execute('CREATE TABLE plan_recoveries(x)')
    with pytest.raises(sqlite3.OperationalError):TaskStore(path)
    with closing(sqlite3.connect(path)) as db:assert db.execute('PRAGMA user_version').fetchone()[0]==2

def test_real_authenticated_api_sqlite_roundtrip_no_provider():
    from recovery_contract_fixture import fixture
    d=fixture()
    assert d['preview']['proposal']['schema_version']==3
    assert d['final']['continuation']['status']=='completed'

def test_v2_database_migration_preserves_existing_plan_and_tasks(tmp_path):
    path=tmp_path/'db';s,calls=fake_service(path);grant(s)
    p=s.plans.prepare(B);s.plans.submit(p['spec']['plan_id'],0);before=wait(s,p['spec']['plan_id']);tasks=s.list_tasks();s.close()
    with closing(sqlite3.connect(path)) as connection,connection as db:
        db.execute('DROP TABLE plan_recoveries');db.execute('PRAGMA user_version=2')
    s,calls=fake_service(path)
    try:
        assert s.store.conn.execute('PRAGMA user_version').fetchone()[0]==3
        assert s.plans.view(p['spec']['plan_id'])==before and s.list_tasks()==tasks and not calls
    finally:s.close()

def test_shared_budget_is_not_reset_and_duplicate_concurrent_submit(tmp_path):
    import threading
    s,calls=fake_service(tmp_path/'db')
    try:
        root,v=ready(s);rid=root['spec']['plan_id']
        with s.store.transaction() as db:db.execute('UPDATE plan_recoveries SET active_ms=5000 WHERE root_id=?',(rid,))
        limits=[];original=s.workflow.run_plan
        def bounded(pid,controller,deadline):
            limits.append(deadline-time.monotonic());return original(pid,controller,deadline)
        s.workflow.run_plan=bounded
        errors=[]
        def send():
            try:s.plans.recovery.submit(rid,root['revision'])
            except Exception as e:errors.append(e)
        threads=[threading.Thread(target=send) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(3)
        assert not errors
        s.plans.thread.join(3)
        r=s.plans.recovery.view(rid)
        assert r['remaining_active_ms']<=15000 and r['dispatches']==4 and calls==['cpu','memory','apps']
        assert len(limits)==1 and 0<limits[0]<=15
    finally:s.close()

def test_late_native_completion_does_not_make_unknown_recoverable(tmp_path):
    import threading
    s,calls=fake_service(tmp_path/'db');grant(s);started=threading.Event();release=threading.Event()
    original=s.registry.windows.system.measure;s.execution.native_timeout=.02
    def blocked(*a,**k):started.set();release.wait(2);return original(*a,**k)
    s.registry.windows.system.measure=blocked
    try:
        root=failed(s);assert started.is_set() and root['status']=='unknown'
        release.set();time.sleep(.03)
        with pytest.raises(TaskError):s.plans.recovery.prepare(root['spec']['plan_id'],root['revision'])
    finally:release.set();s.close()

def test_freshness_exact_15_second_boundary(tmp_path):
    s,calls=fake_service(tmp_path/'db')
    try:
        root,v=ready(s);rid=root['spec']['plan_id'];ref=v['proposal']['recovery']['retained'][0]
        with s.store.transaction() as db:children=s.plans.recovery.context(db,rid)[-1]
        stamp=s.plans.recovery.receipts[(rid,ref['step_id'])]
        s.plans.recovery.clock=lambda:stamp+15
        assert s.plans.recovery.fresh(rid,ref,children)
        s.plans.recovery.clock=lambda:stamp+15.001
        assert not s.plans.recovery.fresh(rid,ref,children)
    finally:s.close()

def test_retained_measurement_expiring_during_execution_cannot_report_goal_satisfied(tmp_path):
    s,calls=fake_service(tmp_path/'db')
    try:
        root,v=ready(s);rid=root['spec']['plan_id'];stamp=min(s.plans.recovery.receipts.values())
        s.plans.recovery.clock=lambda:stamp+14
        original=s.registry.windows.system.apps
        def expires(deadline):
            s.plans.recovery.clock=lambda:stamp+16
            return original(deadline)
        s.registry.windows.system.apps=expires
        r=s.plans.recovery.submit(rid,root['revision']);s.plans.thread.join(3)
        final=s.plans.recovery.view(rid)
        RecoveryView.model_validate(final)
        assert final['assessment']!='satisfied' and final['continuation']['error_code']=='RECOVERY_STALE'
        assert calls==['cpu','memory','apps'] # no hidden remeasurement/retry
    finally:s.close()

def test_cancel_running_continuation_prevents_next_dispatch_without_claiming_native_interrupt(tmp_path):
    import threading
    s,calls=fake_service(tmp_path/'db');entered=threading.Event();release=threading.Event()
    try:
        root=failed(s);permissions(s)
        v=s.plans.recovery.prepare(root['spec']['plan_id'],root['revision'])
        original=s.registry.windows.system.measure
        def blocked(*a,**kw):entered.set();release.wait(2);return original(*a,**kw)
        s.registry.windows.system.measure=blocked
        r=s.plans.recovery.submit(root['spec']['plan_id'],root['revision']);cid=r['continuation']['spec']['plan_id']
        assert entered.wait(1)
        s.plans.cancel(cid,s.plans.view(cid)['revision']);release.set();s.plans.thread.join(3)
        result=s.plans.view(cid)
        assert result['status'] in ('cancelled','unknown') and len(s.list_tasks())==2
        assert all(x['child'] is None for x in result['steps'][1:])
    finally:release.set();s.close()

def test_revocation_before_actual_execution_invalidates_recovery(tmp_path):
    s,calls=fake_service(tmp_path/'db')
    try:
        root,v=ready(s);original=s.execution.prepare
        def changed(tid):permissions(s);original(tid)
        s.execution.prepare=changed
        r=s.plans.recovery.submit(root['spec']['plan_id'],root['revision']);s.plans.thread.join(3)
        assert calls==['cpu','memory']
        assert s.plans.view(r['continuation']['spec']['plan_id'])['status']!='completed'
    finally:s.close()
