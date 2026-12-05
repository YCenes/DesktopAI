from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4
import pytest
from nova.domain.llm import ProviderError, TokenUsage
from nova.infrastructure.budget_store import BudgetStore, estimate, usd
from test_llm import request


def store(tmp_path, limit='0.01', **kw):
    db=BudgetStore(tmp_path/'budget.sqlite3',**kw)
    db.configure(True,'test/small',Decimal(limit),Decimal(limit))
    return db


def reserve(db, task='task'):
    rid=str(uuid4()); db.reserve(rid,task,request()); return rid


def test_reservation_reconciliation_and_no_prompt_storage(tmp_path):
    db=store(tmp_path)
    rid=reserve(db)
    assert db.summary()['reserved_usd']==usd(estimate(request()))
    db.reconcile(rid,TokenUsage(120,25))
    assert db.summary()['recorded_usd']=='0.000022000'
    assert db.summary()['reserved_usd']=='0.000000000'
    assert 'Python' not in str(db.db.execute('SELECT * FROM reservations').fetchall())
    with pytest.raises(ProviderError,match='daha önce'): db.reserve(rid,'task',request())
    db.close()


def test_atomic_concurrent_connections_near_limit(tmp_path):
    upper=estimate(request()); db=store(tmp_path,usd(upper*3))
    def work(_):
        other=BudgetStore(tmp_path/'budget.sqlite3')
        try: reserve(other,str(uuid4())); return True
        except ProviderError: return False
        finally: other.close()
    with ThreadPoolExecutor(max_workers=8) as pool: assert sum(pool.map(work,range(16)))==3
    assert db.summary()['requests']==3
    db.close()


def test_same_task_retry_fallback_requires_new_reservation(tmp_path):
    upper=estimate(request()); db=store(tmp_path,usd(upper*2))
    reserve(db); reserve(db)
    with pytest.raises(ProviderError): reserve(db)
    assert db.summary()['requests']==2
    db.close()


@pytest.mark.parametrize('value',['0','-1','NaN','Infinity','101'])
def test_invalid_limits_do_not_authorize(tmp_path,value):
    db=BudgetStore(tmp_path/'budget.sqlite3')
    with pytest.raises(ProviderError): db.configure(True,'test/small',Decimal(value),Decimal('1'))
    with pytest.raises(ProviderError): reserve(db)
    db.close()


def test_disabled_and_missing_each_limit(tmp_path):
    db=BudgetStore(tmp_path/'budget.sqlite3')
    for monthly,task in [('0','0'),('1','0'),('0','1')]:
        db.configure(False,'test/small',Decimal(monthly),Decimal(task))
        with pytest.raises(ProviderError):reserve(db)
    db.close()


def test_missing_usage_crash_and_month_rollover(tmp_path):
    now=[datetime(2026,11,30,23,59,59,tzinfo=timezone.utc)]
    upper=estimate(request()); db=store(tmp_path,usd(upper*2),clock=lambda:now[0])
    pending=reserve(db,'pending'); finished=reserve(db,'finished')
    db.reconcile(pending,None);db.reconcile(finished,TokenUsage(1,1))
    db.close()
    now[0]=datetime(2026,12,1,tzinfo=timezone.utc)
    db=BudgetStore(tmp_path/'budget.sqlite3',clock=lambda:now[0])
    assert db.summary()['recorded_usd']=='0.000000000'
    assert db.summary()['reserved_usd']==usd(upper)
    reserve(db,'new-month')
    with pytest.raises(ProviderError):reserve(db,'over-limit')
    db.close()


def test_usage_exceeds_bound_latches_closed(tmp_path):
    db=store(tmp_path); rid=reserve(db)
    with pytest.raises(ProviderError):db.reconcile(rid,TokenUsage(120,1024))
    assert db.summary()['blocked']
    with pytest.raises(ProviderError):reserve(db,'new')
    db.close()


def test_transaction_rollback_and_reconciliation_idempotency(tmp_path):
    db=store(tmp_path);rid=reserve(db)
    db.reconcile(rid,TokenUsage(1,1));db.reconcile(rid,TokenUsage(1,1))
    with pytest.raises(ProviderError):db.reconcile(rid,TokenUsage(2,1))
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute('DELETE FROM reservations');raise RuntimeError()
    assert db.summary()['requests']==1
    db.close()


def test_real_process_crash_does_not_release_reservation(tmp_path):
    import os
    import subprocess
    import sys
    path=tmp_path/'crash.sqlite3'
    # Alt süreç yalnızca sentetik fiyat/istek ve geçici veritabanına erişir.
    code="""
import os,sys
from pathlib import Path
from decimal import Decimal
from nova.infrastructure.budget_store import BudgetStore
from nova.domain.llm import ModelProfile,LlmRequest,ChatMessage
db=BudgetStore(Path(sys.argv[1]))
db.configure(True,'test/small',Decimal('1'),Decimal('1'))
p=ModelProfile('test/small','fake',Decimal('.1'),Decimal('.4'),'crash-test')
db.reserve('crash','task',LlmRequest(p,(ChatMessage('user','sentetik soru'),)))
os._exit(7)
"""
    result=subprocess.run([sys.executable,'-c',code,str(path)],capture_output=True,timeout=15)
    assert result.returncode==7
    db=BudgetStore(path)
    assert db.summary()['requests']==1 and Decimal(db.summary()['reserved_usd'])>0
    with pytest.raises(ProviderError):db.reserve('crash','task',request())
    db.close()


def test_task_budget_does_not_reset_at_month_boundary(tmp_path):
    now=[datetime(2026,11,30,tzinfo=timezone.utc)]
    upper=estimate(request());db=store(tmp_path,usd(upper),clock=lambda:now[0])
    rid=reserve(db);db.reconcile(rid,TokenUsage(request().input_upper_tokens(),256))
    now[0]=datetime(2026,12,1,tzinfo=timezone.utc)
    with pytest.raises(ProviderError):reserve(db)
    reserve(db,'new-task');db.close()


def test_reconcile_uses_reserved_price_version(tmp_path):
    db=store(tmp_path);rid=reserve(db)
    row=dict(db.db.execute('SELECT * FROM reservations').fetchone())
    assert row['price_version']=='test-v1' and row['input_rate']=='0.1'
    db.reconcile(rid,TokenUsage(120,25))
    assert db.summary()['recorded_usd']=='0.000022000'
    db.close()


def test_money_ignores_ambient_decimal_precision(tmp_path):
    from decimal import localcontext
    expected=estimate(request())
    with localcontext() as ctx:
        ctx.prec=2
        assert estimate(request())==expected
        db=store(tmp_path);rid=reserve(db)
        db.reconcile(rid,TokenUsage(120,25))
        assert db.summary()['recorded_usd']=='0.000022000'
        db.close()


def test_separate_live_test_lifetime_cap_cannot_be_raised_or_reset_by_month(tmp_path):
    now=[datetime(2026,11,30,tzinfo=timezone.utc)]
    db=store(tmp_path,clock=lambda:now[0]);upper=estimate(request())
    db.cap_lifetime(Decimal(usd(upper)));db.cap_lifetime(Decimal('1'))
    rid=reserve(db);db.reconcile(rid,TokenUsage(request().input_upper_tokens(),256))
    now[0]=datetime(2026,12,1,tzinfo=timezone.utc)
    with pytest.raises(ProviderError):reserve(db,'other')
    db.close()
