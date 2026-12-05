"""Benchmark kabul ölçümleri; gerçek ağ/anahtar olmadan test doubles kullanır."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import importlib.util
import json
from pathlib import Path
import pytest

from nova.domain.llm import ModelProfile, ProviderError
from nova.infrastructure.budget_store import BudgetStore
from nova.infrastructure.model_catalog import ModelCatalog, VALID_UNTIL
from nova.integrations.fake_llm import FakeLlmProvider


@pytest.fixture
def benchmark(monkeypatch,tmp_path):
    path=Path(__file__).parents[3]/'scripts/llm_benchmark.py'
    spec=importlib.util.spec_from_file_location('phase05_benchmark',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    monkeypatch.setattr(module,'REPORT_DIR',tmp_path/'report')
    monkeypatch.setattr(module,'ModelCatalog',lambda:ModelCatalog(clock=lambda:datetime(2026,11,12,tzinfo=timezone.utc)))
    monkeypatch.setenv('AI_GATEWAY_API_KEY','synthetic-benchmark-key')
    return module


@pytest.mark.parametrize('argv',[[],['--live'],['--authorize']])
def test_no_remote_without_both_flags(benchmark,monkeypatch,argv):
    monkeypatch.setattr(benchmark,'VercelLlmProvider',lambda *_:pytest.fail('paid provider constructed'))
    assert benchmark.main(argv)==0
    assert not benchmark.REPORT_DIR.exists()


def test_plan_is_offline_even_when_live_flags_present(benchmark,monkeypatch,capsys):
    monkeypatch.setattr(benchmark,'VercelLlmProvider',lambda *_:pytest.fail('paid provider constructed'))
    assert benchmark.main(['--plan','--live','--authorize'])==0
    result=json.loads(capsys.readouterr().out)
    assert result['live'] is False and len(result['cases'])==8
    assert Decimal(result['max_estimate_usd'])==Decimal('0.001825200')
    assert not benchmark.REPORT_DIR.exists()


def test_plan_is_bounded_and_only_user_named_models(benchmark):
    cases=benchmark.prepare_cases()
    assert {r.model.model_id for _,r,_ in cases}==set(benchmark.MODEL_IDS)
    assert all(r.model.provider_id=='mistral' and r.max_output_tokens==256 for _,r,_ in cases)
    assert all(Decimal(benchmark.usd(n))<=benchmark.TASK_CAP for _,_,n in cases)


def test_too_expensive_plan_stops_before_any_remote_request(benchmark):
    model=ModelProfile(benchmark.MODEL_IDS[0],'mistral',Decimal('100'),Decimal('100'),'synthetic-high-price')
    catalog=ModelCatalog((model,),clock=lambda:datetime(2026,11,12,tzinfo=timezone.utc))
    with pytest.raises(ProviderError) as error:benchmark.prepare_cases(catalog)
    assert error.value.code=='BUDGET_EXHAUSTED'


def test_real_price_snapshot_boundary_is_exclusive():
    before=ModelCatalog(clock=lambda:VALID_UNTIL-timedelta(microseconds=1))
    assert before.get('mistral/ministral-8b')
    for when in (VALID_UNTIL,VALID_UNTIL+timedelta(seconds=1)):
        with pytest.raises(ProviderError) as error:
            ModelCatalog(clock=lambda:when).get('mistral/ministral-8b')
        assert error.value.code=='PRICING_INVALID'


def test_per_case_usage_latency_and_review_fields_are_recorded(benchmark,monkeypatch):
    provider=FakeLlmProvider()
    monkeypatch.setattr(benchmark,'VercelLlmProvider',lambda *_:provider)
    assert benchmark.main(['--live','--authorize'])==0
    result=json.loads((benchmark.REPORT_DIR/'report.json').read_text(encoding='utf-8'))
    assert len(provider.calls)==8 and len(result['cases'])==8
    for row in result['cases']:
        assert row['input_tokens']==120 and row['output_tokens']==25
        assert row['seconds']>=0 and row['recorded_usd'] is not None
        assert row['correctness_score'] is None and row['turkish_fluency_score'] is None
    assert 'synthetic-benchmark-key' not in json.dumps(result)


def test_provider_failure_records_latency_and_stops_without_retry(benchmark,monkeypatch):
    class FailSecond(FakeLlmProvider):
        def complete(self,request):
            if self.calls:raise ProviderError('PROVIDER_RATE_LIMIT')
            return super().complete(request)
    provider=FailSecond();monkeypatch.setattr(benchmark,'VercelLlmProvider',lambda *_:provider)
    with pytest.raises(ProviderError):benchmark.main(['--live','--authorize'])
    result=json.loads((benchmark.REPORT_DIR/'report.json').read_text(encoding='utf-8'))
    assert len(result['cases'])==2 and result['cases'][1]['error_code']=='PROVIDER_RATE_LIMIT'
    assert result['cases'][1]['seconds']>=0 and result['cases'][1]['input_tokens'] is None
    assert result['usage']['requests']==2 and Decimal(result['usage']['reserved_usd'])>0


def test_preexisting_cap_is_not_reset_to_run_plan(benchmark,monkeypatch):
    provider=FakeLlmProvider();monkeypatch.setattr(benchmark,'VercelLlmProvider',lambda *_:provider)
    db=BudgetStore(benchmark.REPORT_DIR/'budget.sqlite3');db.cap_lifetime(Decimal('0.000000001'));db.close()
    with pytest.raises(ProviderError):benchmark.main(['--live','--authorize'])
    assert not provider.calls


def test_missing_usage_stops_without_releasing_reservation(benchmark,monkeypatch):
    provider=FakeLlmProvider(usage=None);monkeypatch.setattr(benchmark,'VercelLlmProvider',lambda *_:provider)
    with pytest.raises(ProviderError):benchmark.main(['--live','--authorize'])
    result=json.loads((benchmark.REPORT_DIR/'report.json').read_text(encoding='utf-8'))
    assert len(provider.calls)==1 and len(result['cases'])==1
    assert result['cases'][0]['input_tokens'] is None and result['cases'][0]['recorded_usd'] is None
    assert Decimal(result['usage']['reserved_usd'])>0
