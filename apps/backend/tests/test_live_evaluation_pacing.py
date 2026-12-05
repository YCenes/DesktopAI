"""Virtual clocks/fake HTTP only: no real delays, credentials or inference."""
import json
from datetime import datetime,timezone,timedelta
import pytest
from nova.infrastructure.evaluation_pacing import RequestPacer
from nova.integrations.retry_after import retry_after_observation
from nova.infrastructure.planner_live_evaluation import freeze,prepare_continuation,run_campaign,CONTINUATION_IDS
from nova.domain.llm import ProviderError
from nova.integrations.vercel_llm import VercelLlmProvider
from test_planner_live_evaluation import ROOT,NOW,setup,factory
from test_llm import request
from test_vercel_llm import Connection,KEY


class Clock:
    def __init__(self):self.value=0.;self.sleeps=[]
    def now(self):return self.value
    def sleep(self,n):self.sleeps.append(n);self.value+=n


def test_completion_to_submission_minimum_and_longer_hints():
    c=Clock();p=RequestPacer(monotonic=c.now,sleep=c.sleep)
    assert p.wait()==0
    c.value+=7;p.completed();c.value+=3
    assert p.wait()==17000 and c.now()==27 # 20s since completion, not since start
    p.completed(45);assert p.wait()==45000
    assert max(c.sleeps)<=1
    p=RequestPacer(30,60,monotonic=c.now,sleep=c.sleep)
    p.completed(10);assert p.wait()==60000


@pytest.mark.parametrize('value',[19.99,-1,True,float('nan'),float('inf'),86401])
def test_invalid_or_under_minimum_pacing(value):
    with pytest.raises(ValueError):RequestPacer(value)


def test_retry_after_seconds_date_missing_invalid_and_unbounded():
    now=datetime(2026,12,2,19,tzinfo=timezone.utc)
    assert retry_after_observation('45',now)['retry_after_seconds']==45
    assert retry_after_observation('Wed, 02 Dec 2026 19:01:00 GMT',now)['retry_after_seconds']==60
    assert retry_after_observation(None)['retry_after_status']=='absent'
    for value in ('bad\r\nsecret','-1','1.5',True,'x'*129):assert retry_after_observation(value,now)['retry_after_status']=='invalid'
    assert retry_after_observation('86401',now)['retry_after_status']=='exceeds_wait_bound'


def continuation_freeze():
    return freeze(ROOT,ROOT/'docs/AGENT_ORCHESTRATION_B_LIVE_EVALUATION_PROPOSED.json',
        ROOT/'.nova-smoke/agent-b-single-capability-probe-20261202-attempt05/report.json',
        [ROOT/('.nova-smoke/agent-b-single-capability-probe-20261202'+s)/'report.json' for s in ('','-attempt02','-attempt03','-attempt04','-attempt05')],
        continuation=prepare_continuation(ROOT))


def test_preparation_exact_four_goals_new_l06_identity_and_default_no_authorization(setup):
    scope=prepare_continuation(ROOT)
    assert tuple(c['id'] for c in scope['cases'])==CONTINUATION_IDS
    parent=json.loads((ROOT/'.nova-smoke/agent-b-live-evaluation-20261202-v1/report.json').read_text())
    assert scope['new_request_ids']['L06']!=parent['rows'][-1]['request_id']
    store,cat,path=setup;calls=[]
    with pytest.raises(ValueError,match='NOT_AUTHORIZED'):
        run_campaign(ROOT,continuation_freeze(),path,cat,store,factory(calls),clock=lambda:NOW)
    assert not calls and not (path/'authorization-claimed.json').exists()


def test_future_authorized_fake_continuation_only_four_calls_with_pacing(setup):
    store,cat,path=setup;calls=[];starts=[];c=Clock()
    base=factory(calls)
    def make(observer):
        inner=base(observer)
        class Provider:
            def complete(self,r):
                starts.append(c.now());c.value+=2
                return inner.complete(r)
        return Provider()
    result=run_campaign(ROOT,continuation_freeze(),path,cat,store,make,clock=lambda:NOW,monotonic=c.now,sleep=c.sleep,continuation_authorized=True)
    assert len(calls)==4 and tuple(r['id'] for r in result['rows'])==CONTINUATION_IDS
    assert starts==[0,22,44,66] and result['stop_reason'] is None
    assert all(r['request_binding']['timeout_seconds']==10 for r in result['rows'])
    assert not result['native_dispatches'] and not result['normal_live_planning_enabled']


def test_another_429_stops_without_retry_and_retains_reservation(setup):
    store,cat,path=setup;calls=[];observations=[]
    def make(observer):
        conn=Connection(status=429)
        conn.getheader=lambda name:'60' if name=='Retry-After' else None
        def connection(*a,**k):calls.append(1);return conn
        return VercelLlmProvider(KEY,connection,observer,candidate_diagnostics=True)
    c=Clock()
    r=run_campaign(ROOT,continuation_freeze(),path,cat,store,make,clock=lambda:NOW,monotonic=c.now,sleep=c.sleep,continuation_authorized=True)
    assert len(calls)==1 and r['stop_reason']=='PROVIDER_RATE_LIMIT'
    assert r['rows'][0]['reservation_state']=='uncertain' and r['rows'][0]['retry_after_seconds']==60
    assert not c.sleeps # no automatic retry/backoff request


def test_adapter_successful_response_keeps_numeric_retry_after_only():
    conn=Connection();conn.getheader=lambda name:'40'
    r=VercelLlmProvider(KEY,lambda *a,**k:conn).complete(request())
    assert r.observations['retry_after_seconds']==40 and r.observations['retry_after_status']=='valid'
