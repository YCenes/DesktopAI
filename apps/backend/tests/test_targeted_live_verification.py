"""New narrow authorization tests: fake HTTP/clocks/temp ledgers, no live CLI."""
import importlib.util
import json
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
import pytest
from nova.domain.llm import ProviderError
from nova.infrastructure.budget_store import BudgetStore
from nova.infrastructure.model_catalog import ModelCatalog
from nova.integrations.vercel_llm import VercelLlmProvider
from test_planner_live_evaluation import factory,MODEL
from test_vercel_llm import Connection,KEY

ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('targeted',ROOT/'scripts/planner_reliability_targeted.py')
t=importlib.util.module_from_spec(spec);spec.loader.exec_module(t)
NOW=datetime(2026,12,3,16,tzinfo=timezone.utc)


@pytest.fixture
def env(tmp_path):
    s=BudgetStore(tmp_path/'budget',clock=lambda:NOW);s.configure(True,MODEL,Decimal('1'),Decimal('.01'))
    elapsed=[0.];calls=[]
    def execute(make=None):
        return t.run(ROOT,t.freeze(ROOT),tmp_path/'out',ModelCatalog(clock=lambda:NOW),s,make or factory(calls),clock=lambda:NOW,
            monotonic=lambda:elapsed[0],sleep=lambda n:elapsed.__setitem__(0,elapsed[0]+n))
    yield s,calls,elapsed,execute,tmp_path
    s.close()


def test_five_fake_calls_first_bootstrap_exact_thresholds_pacing_no_replay(env,monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess,'Popen',lambda *a,**k:pytest.fail('native execution'))
    s,calls,elapsed,run,path=env
    r=run()
    assert r['status']=='PASS' and r['requests']==5 and len(calls)==5
    assert [x['pacing_wait_ms'] for x in r['rows']]==[0,20000,20000,20000,20000]
    assert elapsed[0]==80
    assert r['rows'][0]['model_metrics']['condition_correct'] and r['rows'][1]['model_metrics']['condition_correct']
    assert r['rows'][0]['candidate']['steps'][1]['condition']['percent']==0
    assert r['rows'][1]['candidate']['steps'][1]['condition']['percent']==100
    assert r['capability_evidence']['approved_for_live'] is False
    assert not r['general_live_enabled'] and r['native_dispatches']==r['child_tasks']==0
    assert all(q.timeout_seconds==10 and q.max_output_tokens==768 and q.model.provider_id=='mistral' for q in calls)
    with pytest.raises(FileExistsError):run()
    assert len(calls)==5


def test_accounting_failure_preserves_candidate_and_stops_bootstrap(env):
    s,calls,elapsed,run,path=env
    r=run(factory(calls,'unknown_accounting'))
    assert r['requests']==1 and r['status']=='FAIL' and r['capability_evidence'] is None
    assert r['rows'][0]['model_metrics']['exact_plan'] and r['rows'][0]['reservation_state']=='uncertain'


@pytest.mark.parametrize('mode',['unsupported','wrong_threshold','rate_limit'])
def test_t01_failure_never_continues_or_repairs(env,mode):
    s,calls,elapsed,run,path=env
    from test_planner_live_evaluation import candidate
    def make(obs):
        class P:
            def complete(self,q):
                calls.append(q)
                value=candidate(q.messages[-1].content)
                if mode=='unsupported':value=dict(kind='unsupported',reason='ambiguous_goal')
                if mode=='wrong_threshold':value['steps'][1]['condition']['percent']=1
                conn=Connection(status=429 if mode=='rate_limit' else 200,body=dict(model=MODEL,choices=[dict(finish_reason='stop',message=dict(content=json.dumps(value)))],usage=dict(prompt_tokens=100,completion_tokens=100,total_tokens=200)))
                return VercelLlmProvider(KEY,lambda *a,**k:conn,obs,candidate_diagnostics=True).complete(q)
        return P()
    r=run(make)
    assert len(calls)==r['requests']==1 and r['status']=='FAIL' and r['capability_evidence'] is None
    assert not (path/'out/capability-evidence.json').exists()
    assert r['rows'][0]['reservation_state']==('uncertain' if mode=='rate_limit' else 'recorded')


def test_disabled_preflight_no_call_or_reservation(env):
    s,calls,elapsed,run,path=env;s.configure(False,MODEL,Decimal('1'),Decimal('.01'))
    r=run();assert r['status']=='BLOCKED' and not calls and s.summary()['requests']==0


def test_binding_change_stops_before_provider(env,monkeypatch):
    s,calls,elapsed,run,path=env
    monkeypatch.setattr(t,'BINDING_SHA','0'*64)
    r=run();assert r['requests']==0 and not calls and s.summary()['requests']==0


def test_campaign_cap_counts_existing_uncertain_before_dispatch(env,monkeypatch):
    s,calls,elapsed,run,path=env
    monkeypatch.setattr(t,'CAMPAIGN_CAP',1)
    r=run();assert not calls and r['stop_reason']=='TARGET_BUDGET' and s.summary()['requests']==0
