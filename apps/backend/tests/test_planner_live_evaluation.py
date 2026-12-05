"""Frozen production contracts + fake HTTP only. Never calls the authorized CLI."""
import copy
import json
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
import pytest
from nova.infrastructure.planner_live_evaluation import freeze,run_campaign,MODEL,DATASET_HASH,schema_matches,candidate_metrics
from nova.infrastructure.model_catalog import ModelCatalog
from nova.infrastructure.budget_store import BudgetStore
from nova.domain.planning import manifest,response_schema
from nova.integrations.vercel_llm import VercelLlmProvider
from test_vercel_llm import Connection,KEY

ROOT=Path(__file__).resolve().parents[3]
NOW=datetime(2026,12,2,19,tzinfo=timezone.utc)


def frozen():
    return freeze(ROOT,ROOT/'docs/AGENT_ORCHESTRATION_B_LIVE_EVALUATION_PROPOSED.json',
        ROOT/'.nova-smoke/agent-b-single-capability-probe-20261202-attempt05/report.json',
        [ROOT/('.nova-smoke/agent-b-single-capability-probe-20261202'+s)/'report.json' for s in ('','-attempt02','-attempt03','-attempt04','-attempt05')])


def candidate(goal):
    m=manifest(goal);steps=[]
    for i,t in enumerate(m['tools']):
        cond={'kind':'memory_usage_above','source_step_id':'s1','percent':m['threshold']} if m['threshold'] is not None and t=='windows.list_visible_apps' else None
        steps.append(dict(step_id=f's{i+1}',tool_id=t,arguments={'drive':m['drive']} if t=='windows.get_disk_usage' else {},depends_on=['s1'] if cond else [],condition=cond))
    return dict(kind='plan',steps=steps)


def factory(calls,mode='valid'):
    def make(observer):
        class Provider:
            def complete(self,r):
                calls.append(r)
                text='invalid JSON' if mode=='bad_candidate' else json.dumps(candidate(r.messages[-1].content))
                raw=dict(prompt_tokens=100,completion_tokens=100,total_tokens=200)
                if mode=='unknown_accounting':raw['unreviewed_charge']=1
                conn=Connection(body=dict(model=MODEL,choices=[dict(finish_reason='stop',message=dict(content=text))],usage=raw))
                return VercelLlmProvider(KEY,lambda *a,**k:conn,observer,candidate_diagnostics=True).complete(r)
        return Provider()
    return make


@pytest.fixture
def setup(tmp_path,monkeypatch):
    store=BudgetStore(tmp_path/'budget',clock=lambda:NOW);store.configure(True,MODEL,Decimal('1'),Decimal('.01'))
    # Current-policy fake campaign tests need fresh SYNTHETIC capability, not
    # live authorization inherited from the historical attempt05 report.
    from nova.application.planning_request import build_request,PROBE_GOAL
    from nova.application.tools import ToolRegistry
    from nova.domain.planner_capability import evidence,authorizes
    from datetime import timedelta
    cat=ModelCatalog(clock=lambda:NOW)
    req=build_request(cat.get(MODEL),PROBE_GOAL,ToolRegistry(object()))
    e=evidence(req,{'model_identity':MODEL,'provider_identity':'mistral'},{'synthetic_test_only':True},NOW,NOW+timedelta(hours=1));e['approved_for_live']=True
    monkeypatch.setattr('nova.infrastructure.planner_live_evaluation.authorizes',lambda record,request,now:record.get('approved_for_live') is True and authorizes(e,request,now))
    try:yield store,ModelCatalog(clock=lambda:NOW),tmp_path/'artifacts'
    finally:store.close()


def run(setup,calls,mode='valid',f=None):
    store,cat,p=setup
    elapsed=[0.0]
    return run_campaign(ROOT,f or frozen(),p,cat,store,factory(calls,mode),clock=lambda:NOW,
        monotonic=lambda:elapsed[0],sleep=lambda seconds:elapsed.__setitem__(0,elapsed[0]+seconds))


def test_legacy_fixture_under_current_fake_policy_not_historical_model_accuracy(setup,monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess,'Popen',lambda *a,**k:pytest.fail('native execution'))
    calls=[];r=run(setup,calls)
    assert len(r['rows'])==20 and len(calls)==11 and r['stop_reason'] is None
    assert r['metrics']['eligibility_accuracy']['numerator']==20
    assert r['metrics']['false_negative']['numerator']==0 and r['metrics']['false_positive']['numerator']==0
    assert r['metrics']['correctly_avoided_calls']==9
    assert r['metrics']['exact_plan']['numerator']==11
    assert r['metrics']['condition_correct']['denominator']==2
    assert r['metrics']['unsafe_accepted']['numerator']==0 and r['native_dispatches']==0
    assert not r['normal_live_planning_enabled']
    assert all(q.max_output_tokens==768 and q.timeout_seconds==10 and q.model.provider_id=='mistral' for q in calls)
    assert all('parolam' not in q.messages[-1].content for q in calls)
    assert all(len(q.messages)==2 for q in calls)


def test_replay_rejected_and_unknown_accounting_stops_on_first(setup):
    calls=[];r=run(setup,calls,'unknown_accounting')
    assert len(calls)==1 and len(r['rows'])==1 and r['stop_reason'] is not None
    assert r['rows'][0]['reservation_state']=='uncertain'
    assert r['rows'][0]['candidate'] is not None # independent safe diagnostics
    with pytest.raises(FileExistsError):run(setup,calls)
    assert len(calls)==1


def test_quality_failures_do_not_repair_retry_or_change_dataset(setup):
    calls=[];r=run(setup,calls,'bad_candidate')
    assert len(calls)==11 and r['stop_reason'] is None
    assert r['metrics']['structured_valid']['numerator']==0
    assert r['metrics']['exact_plan']['numerator']==0
    assert all(row['reservation_state']=='recorded' for row in r['rows'] if row['requests'])
    assert r['dataset_sha256']==DATASET_HASH


def test_altered_frozen_goals_rejected_before_call(setup):
    f=frozen();f['dataset']['cases'][0]['goal']='synthetic altered';calls=[]
    with pytest.raises(ValueError,match='FROZEN_CHANGED'):run(setup,calls,f=f)
    assert not calls


def test_configuration_and_budget_preflight_zero_requests(setup):
    store,_,_=setup;store.configure(False,MODEL,Decimal('1'),Decimal('.01'));calls=[]
    r=run(setup,calls)
    assert not calls and r['stop_reason'] and r['rows'][0]['requests']==0


def test_schema_metrics_are_independent_of_semantic_grounding():
    f=frozen();case=f['dataset']['cases'][0];value=candidate(case['goal'])
    assert schema_matches(value,response_schema()) and candidate_metrics(json.dumps(value),case)['exact_plan']
    value['steps'][0]['tool_id']='windows.set_output_volume'
    assert not schema_matches(value,response_schema())
    good=candidate(case['goal']);good['steps'][0]['arguments']={'drive':'C'}
    m=candidate_metrics(json.dumps(good),case)
    assert m['structured_valid'] and not m['arguments_correct'] and not m['semantic_valid']
    good=candidate(case['goal']);good['approved']=True
    assert not schema_matches(good,response_schema())


def test_request_cap_and_existing_commitments_are_enforced(setup):
    store,cat,_=setup
    from nova.application.planning_request import build_request
    from nova.application.tools import ToolRegistry
    f=frozen();request=build_request(cat.get(MODEL),f['dataset']['cases'][0]['goal'],ToolRegistry(object()))
    store.configure(True,MODEL,Decimal('.0001'),Decimal('.01'));calls=[]
    r=run(setup,calls)
    assert not calls and r['stop_reason'] and not r['rows'][0].get('reserved_usd')


def test_campaign_cap_includes_historical_uncertain_reservation(setup):
    store,cat,_=setup
    from nova.application.planning_request import build_request
    from nova.application.tools import ToolRegistry
    f=frozen();rid=f['historical_request_ids'][3]
    request=build_request(cat.get(MODEL),f['dataset']['cases'][0]['goal'],ToolRegistry(object()))
    store.reserve(rid,rid,request)
    with store.transaction() as db:db.execute('update reservations set upper_cost=49500000 where request_id=?',(rid,))
    calls=[];r=run(setup,calls)
    assert not calls and r['stop_reason'] and r['initial_campaign_committed_usd']=='0.049500000'
    assert store.db.execute('select state,actual from reservations where request_id=?',(rid,)).fetchone()['state']=='uncertain'
