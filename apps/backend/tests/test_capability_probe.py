"""Temporary SQLite and fake provider only; no entry point can spend in these tests."""
import copy
import json
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
import pytest
from nova.application.capability_probe import run_probe,MODEL,PROVIDER,REQUEST_ID,CAP,AUTH_EXPIRES
from nova.application.planning_request import build_request,PROBE_GOAL,binding,digest
from nova.application.tools import ToolRegistry
from nova.domain.llm import LlmResponse,TokenUsage,ProviderError
from nova.domain.planner_capability import evidence,authorizes
from nova.infrastructure.budget_store import BudgetStore,usd,estimate
from nova.infrastructure.model_catalog import ModelCatalog,VALID_UNTIL,PRICE_VERSION
from nova.infrastructure.pricing_snapshot import VERIFIED_AT,HISTORICAL,SOURCES
from nova.integrations.provider_observations import observe
from test_planner import candidate

NOW=datetime(2026,12,2,17,20,tzinfo=timezone.utc)

@pytest.fixture
def setup(tmp_path,monkeypatch):
    store=BudgetStore(tmp_path/'budget',clock=lambda:NOW)
    store.configure(True,MODEL,Decimal('1'),Decimal('.005'))
    cat=ModelCatalog(clock=lambda:NOW)
    # Synthetic admission for current-builder unit tests only. Production's
    # historical APPROVED_BINDING stays pinned and must reject the new prompt.
    monkeypatch.setattr('nova.application.capability_probe.APPROVED_BINDING',digest(binding(build_request(cat.get(MODEL),PROBE_GOAL,ToolRegistry(object())))))
    try:yield cat,store,tmp_path/'permit.json'
    finally:store.close()

def fake_factory(calls,*,text=None,error=None,usage=TokenUsage(120,220),patch=None):
    def factory(observer):
        class Fake:
            def complete(self,r):
                calls.append(r)
                if error:raise ProviderError(error)
                data=observe(200,{'model':MODEL,'provider':PROVIDER,'choices':[{'finish_reason':'stop','message':{'content':'synthetic'}}],
                    **({'usage':{'prompt_tokens':usage.input_tokens,'completion_tokens':usage.output_tokens}} if usage else {})},r)
                if patch:data.update(patch)
                observer(data)
                return LlmResponse(text if text is not None else json.dumps(candidate()),MODEL,usage,data)
        return Fake()
    return factory

def run(setup,factory):
    catalog,store,path=setup
    return run_probe(catalog,store,path,factory,clock=lambda:NOW)

def test_current_snapshot_sources_history_and_strict_expiry():
    assert timedelta(0)<VALID_UNTIL-VERIFIED_AT<=timedelta(days=7)
    assert HISTORICAL['version']=='gateway-2026-11-12' and PRICE_VERSION=='gateway-2026-12-02'
    cat=ModelCatalog(clock=lambda:NOW);p=cat.get(MODEL)
    assert p.provider_id=='mistral' and (p.input_usd_per_million,p.output_usd_per_million)==(Decimal('.15'),Decimal('.60'))
    assert SOURCES[MODEL]=='https://ai-gateway.vercel.sh/v1/models/mistral/mistral-small/endpoints'
    for clock in (lambda:VALID_UNTIL,lambda:VERIFIED_AT-timedelta(seconds=1)):
        with pytest.raises(ProviderError):ModelCatalog(clock=clock).get(MODEL)

def test_production_builder_single_request_privacy_and_no_task_access(setup,monkeypatch):
    monkeypatch.setattr(ToolRegistry,'execute',lambda *a,**kw:pytest.fail('Native dispatch is forbidden in probe'))
    calls=[];r=run(setup,fake_factory(calls))
    assert r['status']=='PASS',r
    assert r['provider_requests_started']==1 and r['request_sent'] is True and len(calls)==1
    expected=build_request(setup[0].get(MODEL),PROBE_GOAL,ToolRegistry(object()))
    assert calls[0]==expected and calls[0].messages[-1].content==PROBE_GOAL and len(calls[0].messages)==2
    assert r['candidate']['steps']==candidate()['steps']
    assert (calls[0].max_output_tokens,calls[0].timeout_seconds)==(768,10) and calls[0].input_upper_tokens()<=6144
    assert r['reserved_usd']==usd(estimate(expected)) and Decimal(r['reserved_usd'])<=CAP
    assert r['computed_usd']=='0.000150000' and r['usage_accounting_state']=='recorded' and r['remaining_reservation_usd']=='0.000000000'
    e=r['capability_evidence'];assert e['approved_for_live'] is False
    assert setup[0].supports_planner(expected) is False
    assert run(setup,fake_factory(calls))['status']=='BLOCKED' and len(calls)==1
    assert set(setup[1].db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()[i][0] for i in range(4))=={'cloud_settings','reservations','budget_flags','lifetime_limit'}

@pytest.mark.parametrize('mode',['disabled','zero','monthly','task','session','model','expiry','cap','provider','schema'])
def test_preflight_failures_no_provider_call(setup,mode,monkeypatch):
    cat,store,path=setup;calls=[]
    if mode=='disabled':store.configure(False,MODEL,Decimal('1'),Decimal('.005'))
    if mode=='zero':store.configure(False,'',Decimal('0'),Decimal('0'))
    if mode=='monthly':store.configure(True,MODEL,Decimal('.0001'),Decimal('.005'))
    if mode=='task':store.configure(True,MODEL,Decimal('1'),Decimal('.0001'))
    if mode=='session':store.cap_lifetime(Decimal('.0001'))
    if mode=='model':store.configure(True,'mistral/ministral-8b',Decimal('1'),Decimal('.005'))
    if mode=='expiry':cat.valid_until=NOW
    if mode=='cap':monkeypatch.setattr('nova.application.capability_probe.CAP',Decimal('.0001'))
    if mode=='provider':cat.models[MODEL]=replace(cat.models[MODEL],provider_id='other')
    if mode=='schema':monkeypatch.setattr('nova.application.capability_probe.APPROVED_BINDING','0'*64)
    result=run(setup,fake_factory(calls));assert result['status']=='BLOCKED' and not calls
    assert result['reserved_usd']=='0.000000000' and result['request_sent'] is False

@pytest.mark.parametrize('patch',[{'http_status':400},{'finish_status':'length'},{'content_kind':'list','reasoning_content_present':True},{'model_identity':'mismatch'},{'provider_identity':'mismatch'},{'unknown_usage_fields':1}])
def test_response_contract_failure_never_retries(setup,patch):
    calls=[];r=run(setup,fake_factory(calls,patch=patch))
    assert r['status']=='FAIL' and r['capability_evidence'] is None and len(calls)==1

@pytest.mark.parametrize('text',['not json','{"kind":"plan","steps":[]}',json.dumps(candidate(('get_cpu_info','get_power_status'))),'{"kind":"unsupported","reason":"unsupported_scope"}'])
def test_invalid_or_irrelevant_candidate_no_capability(setup,text):
    calls=[];r=run(setup,fake_factory(calls,text=text))
    assert r['status']=='FAIL' and len(calls)==1 and r['capability_evidence'] is None

@pytest.mark.parametrize('code',['PROVIDER_TIMEOUT','PROVIDER_UNAVAILABLE'])
def test_uncertain_outcome_preserves_reservation_and_spends_permit(setup,code):
    calls=[];r=run(setup,fake_factory(calls,error=code))
    assert r['status']=='UNKNOWN' and r['request_sent'] is None and len(calls)==1
    assert r['usage_accounting_state']=='uncertain' and r['remaining_reservation_usd']==r['reserved_usd']
    assert run(setup,fake_factory(calls))['error_code']=='REQUEST_REPLAY' and len(calls)==1

def test_missing_usage_never_becomes_pass(setup):
    r=run(setup,fake_factory([],usage=None))
    assert r['status']!='PASS' and r['computed_usd'] is None and r['usage_accounting_state']=='uncertain'

def test_usage_bound_breach_keeps_unknown_reservation_and_blocks_new_spending(setup):
    r=run(setup,fake_factory([],usage=TokenUsage(9000,900)))
    assert r['status']=='UNKNOWN' and r['error_code']=='PROBE_USAGE_BOUND_BREACH'
    assert r['usage_accounting_state']=='uncertain' and setup[1].summary()['blocked']

def test_missing_credential_factory_never_reserves_or_calls(setup):
    def missing(observer):raise ProviderError('PROVIDER_DISABLED')
    r=run(setup,missing)
    assert r['status']=='BLOCKED' and r['request_sent'] is False and r['usage_accounting_state']=='not_reserved'

def test_dedicated_probe_approval_rejects_goal_substitution(setup,monkeypatch):
    from nova.domain.llm import ChatMessage
    original=build_request
    def changed(profile,goal,registry):
        r=original(profile,goal,registry)
        return replace(r,messages=(r.messages[0],ChatMessage('user','Synthetic unrelated goal')))
    monkeypatch.setattr('nova.application.capability_probe.build_request',changed)
    calls=[];r=run(setup,fake_factory(calls))
    assert r['status']=='BLOCKED' and not calls

def test_capability_binding_review_expiry_and_mutations(setup):
    cat,_,_=setup;request=build_request(cat.get(MODEL),PROBE_GOAL,ToolRegistry(object()))
    e=evidence(request,{'model_identity':MODEL,'provider_identity':PROVIDER},{'synthetic':True},NOW,NOW+timedelta(hours=24))
    assert not authorizes(e,request,NOW)
    e['approved_for_live']=True;assert authorizes(e,request,NOW)
    assert not authorizes(e,request,NOW+timedelta(hours=24))
    for patch in [{'provider_id':'other'},{'schema_sha256':'0'*64},{'max_output_tokens':769},{'timeout_seconds':11},{'instructions_sha256':'0'*64}]:
        changed=copy.deepcopy(e);changed['binding'].update(patch);assert not authorizes(changed,request,NOW)
    cat.structured_models={MODEL};assert not cat.supports_planner(request) # model-name-only state is inert

def test_observations_never_copy_content_headers_or_reasoning(setup):
    request=build_request(setup[0].get(MODEL),PROBE_GOAL,ToolRegistry(object()))
    raw={'model':'synthetic-secret','provider':'synthetic-secret','choices':[{'finish_reason':'stop','message':{'content':'synthetic-secret','reasoning_content':'synthetic-secret'}}],
         'usage':{'prompt_tokens':10,'completion_tokens':20,'completion_tokens_details':{'reasoning_tokens':4,'synthetic-secret':1}}}
    observed=observe(200,raw,request)
    assert 'synthetic-secret' not in json.dumps(observed) and observed['reasoning_content_present']
    assert observed['token_categories']['completion_tokens_details.reasoning_tokens']==4

def test_malformed_category_is_unknown_not_silently_ignored(setup):
    request=build_request(setup[0].get(MODEL),PROBE_GOAL,ToolRegistry(object()))
    data=observe(200,{'model':MODEL,'usage':{'prompt_tokens':1,'completion_tokens':1,'completion_tokens_details':{'reasoning_tokens':'invalid'}}},request)
    assert data['usage_status']=='invalid' and not data['accounting_safe'] and data['token_categories']=={}
    assert data['usage_diagnostics'][0]['location']=='usage.completion_tokens_details.reasoning_tokens'

def test_probe_allowance_cannot_renew_after_authorization_deadline(setup):
    calls=[]
    assert run_probe(setup[0],setup[1],setup[2],fake_factory(calls),clock=lambda:AUTH_EXPIRES)['status']=='BLOCKED'
    assert not calls

def test_concurrent_claims_still_allow_only_one_fake_request(setup):
    import threading
    calls=[];results=[]
    threads=[threading.Thread(target=lambda:results.append(run(setup,fake_factory(calls)))) for _ in range(2)]
    for t in threads:t.start()
    for t in threads:t.join(2)
    assert not any(t.is_alive() for t in threads)
    assert len(calls)==1 and sorted(r['status'] for r in results)==['BLOCKED','PASS']

def test_new_explicit_authorization_is_separate_and_not_arbitrary(setup):
    from nova.application.capability_probe import NEW_AUTHORIZATION_ID
    import hashlib
    cat,store,path=setup;calls=[]
    first=run(setup,fake_factory(calls));original=hashlib.sha256(path.read_bytes()).hexdigest()
    second_path=path.with_name('new-permit.json')
    second=run_probe(cat,store,second_path,fake_factory(calls),clock=lambda:NOW,authorization_id=NEW_AUTHORIZATION_ID)
    assert second['status']=='PASS' and second['request_id']!=first['request_id'] and len(calls)==2
    assert hashlib.sha256(path.read_bytes()).hexdigest()==original
    assert run_probe(cat,store,second_path,fake_factory(calls),clock=lambda:NOW,authorization_id=NEW_AUTHORIZATION_ID)['status']=='BLOCKED'
    assert run_probe(cat,store,path.with_name('forged.json'),fake_factory(calls),clock=lambda:NOW,authorization_id='arbitrary-new-authorization')['status']=='BLOCKED'
    assert len(calls)==2


def test_attempt04_explicit_authorization_is_single_use_and_separate(setup):
    from nova.application.capability_probe import ATTEMPT04_AUTHORIZATION_ID,NEW_AUTHORIZATION_ID
    cat,store,path=setup;calls=[]
    old=run_probe(cat,store,path,fake_factory(calls),clock=lambda:NOW,authorization_id=NEW_AUTHORIZATION_ID)
    original=path.read_bytes()
    fresh=path.with_name('attempt04.json')
    new=run_probe(cat,store,fresh,fake_factory(calls),clock=lambda:NOW,authorization_id=ATTEMPT04_AUTHORIZATION_ID)
    assert new['status']=='PASS' and old['request_id']!=new['request_id'] and len(calls)==2
    assert path.read_bytes()==original and not new['normal_live_planning_authorized']
    replay=run_probe(cat,store,fresh,fake_factory(calls),clock=lambda:NOW,authorization_id=ATTEMPT04_AUTHORIZATION_ID)
    assert replay['error_code']=='REQUEST_REPLAY' and len(calls)==2


def test_attempt05_authorization_does_not_reuse_attempt04(setup):
    from nova.application.capability_probe import ATTEMPT04_AUTHORIZATION_ID,ATTEMPT05_AUTHORIZATION_ID
    cat,store,path=setup;calls=[]
    previous=run_probe(cat,store,path,fake_factory(calls,error='PROVIDER_TIMEOUT'),clock=lambda:NOW,authorization_id=ATTEMPT04_AUTHORIZATION_ID)
    original=path.read_bytes()
    fresh=path.with_name('attempt05.json')
    current=run_probe(cat,store,fresh,fake_factory(calls),clock=lambda:NOW,authorization_id=ATTEMPT05_AUTHORIZATION_ID)
    assert current['status']=='PASS' and previous['request_id']!=current['request_id'] and len(calls)==2
    assert path.read_bytes()==original
    row=store.db.execute('select state,actual from reservations where request_id=?',(previous['request_id'],)).fetchone()
    assert row['state']=='uncertain' and row['actual'] is None
    replay=run_probe(cat,store,fresh,fake_factory(calls),clock=lambda:NOW,authorization_id=ATTEMPT05_AUTHORIZATION_ID)
    assert replay['error_code']=='REQUEST_REPLAY' and len(calls)==2
