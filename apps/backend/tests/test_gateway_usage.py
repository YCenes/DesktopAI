"""Synthetic transport fixtures only. Never the lost attempt03 response fields."""
import json
from decimal import Decimal
import pytest
from nova.domain.llm import ProviderError
from nova.integrations.gateway_usage import normalize_usage, MAX_DIAGNOSTICS
from nova.integrations.vercel_llm import VercelLlmProvider
from nova.application.capability_probe import run_probe, MODEL
from test_llm import request
from test_vercel_llm import Connection, KEY
from test_capability_probe import setup, NOW
from test_planner import candidate
from test_chat import enabled, ask


def usage():
    return dict(prompt_tokens=120, completion_tokens=25, total_tokens=145)


def seven_additions():
    # Old observer counted these seven additions. NOT historical field names.
    return dict(market_cost=0.000022, gateway_cost=0.000022, total_cost=0.000022,
                surcharge_cost=0, upstream_inference_cost=0, is_byok=False,
                billable_web_search_calls=0)


def body(raw, text='Yanıt.', model='test/small'):
    return dict(model=model, choices=[dict(finish_reason='stop', message=dict(content=text))], usage=raw)


def test_standard_optional_metadata_and_inclusive_accounting():
    raw=usage() | seven_additions() | dict(cost='0.000022', cache_creation_input_tokens=0,
        prompt_tokens_details=dict(cached_tokens=100, text_tokens=120, image_tokens=0, cache_write_tokens=0, audio_tokens=0),
        completion_tokens_details=dict(reasoning_tokens=10, text_tokens=15, audio_tokens=0,
                                       accepted_prediction_tokens=0, rejected_prediction_tokens=0))
    d=normalize_usage(raw,request())
    assert d['accounting_safe'] and d['usage']==dict(input_tokens=120,output_tokens=25)
    assert not d['usage_diagnostics'] and d['unknown_usage_fields']==0
    assert d['token_categories']['completion_tokens_details.reasoning_tokens']==10
    assert Decimal(d['accounting_metadata']['gateway_cost'])==Decimal('.000022')
    conn=Connection(body=body(raw))
    r=VercelLlmProvider(KEY,lambda *a,**k:conn).complete(request())
    assert r.usage.input_tokens==120 and r.usage.output_tokens==25 and conn.closed


@pytest.mark.parametrize('field',['prompt_tokens','completion_tokens'])
@pytest.mark.parametrize('value',[-1,True,1.5,'1',None,float('nan'),float('inf'),1_000_001])
def test_bad_required_counts(field,value):
    d=normalize_usage(usage() | {field:value},request())
    assert d['usage_status']=='invalid' and d['usage'] is None


@pytest.mark.parametrize('value',[-1,True,'bad',None,'NaN',float('inf'),'1e100','9'*65,{},[],' 0.00001','+0.00001','0_0'])
@pytest.mark.parametrize('field',['cost','gateway_cost','market_cost'])
def test_bad_costs_never_reconcile(field,value):
    d=normalize_usage(usage() | {field:value},request())
    assert not d['accounting_safe'] and d['usage'] is None
    assert any(x['reason']=='invalid_cost' for x in d['usage_diagnostics'])


@pytest.mark.parametrize('patch',[
    {'total_tokens':146}, {'total_tokens':True},
    {'prompt_tokens_details':[]}, {'completion_tokens_details':'invalid'},
    {'prompt_tokens_details':{'cached_tokens':121}},
    {'completion_tokens_details':{'reasoning_tokens':26}},
    {'completion_tokens_details':{'text_tokens':25,'reasoning_tokens':1}},
    {'prompt_tokens_details':{'image_tokens':1}},
    {'prompt_tokens_details':{'audio_tokens':1}},
    {'prompt_tokens_details':{'cache_write_tokens':1}},
    {'completion_tokens_details':{'accepted_prediction_tokens':1}},
    {'cache_creation_input_tokens':1}, {'billable_web_search_calls':1},
    {'is_byok':True}, {'is_byok':1}, {'cost':0.1}, {'surcharge_cost':0.000001},
    {'upstream_inference_cost':0.000001},
])
def test_unpriced_or_inconsistent_metadata_is_not_ignored(patch):
    d=normalize_usage(usage() | patch,request())
    assert not d['accounting_safe'] and d['usage'] is None


def test_unknown_fields_are_hashed_bounded_and_billing_blocking():
    secret='SYNTHETIC_SECRET\r\nAuthorization: not-real'
    raw=usage() | {secret:{'unexpected_charge':{'another_secret':'never log this'}}}
    d=normalize_usage(raw,request())
    assert d['unknown_usage_fields']==3 and not d['accounting_safe']
    dumped=json.dumps(d)
    assert secret not in dumped and 'another_secret' not in dumped and 'never log this' not in dumped
    assert all('field_' in x['location'] for x in d['usage_diagnostics'])
    raw=usage() | {f'synthetic_{i}':{f'k{j}':{} for j in range(8)} for i in range(40)}
    d=normalize_usage(raw,request())
    assert len(d['usage_diagnostics'])==MAX_DIAGNOSTICS and d['usage_diagnostics_truncated']
    assert len(json.dumps(d))<7000
    assert normalize_usage({str(i):0 for i in range(100)},request())['usage_status']=='invalid'


@pytest.mark.parametrize('raw',[{},[],True,'invalid',{'prompt_tokens':1}])
def test_malformed_or_incomplete_usage_rejected(raw):
    conn=Connection(body=body(raw)); observations=[]
    with pytest.raises(ProviderError):VercelLlmProvider(KEY,lambda *a,**k:conn,observations.append).complete(request())
    assert conn.closed and observations[-1]['usage_status']=='invalid'


def test_absent_usage_retains_ordinary_chat_unknown_but_blocks_planner():
    conn=Connection(body=body(None))
    assert VercelLlmProvider(KEY,lambda *a,**k:conn).complete(request()).usage is None
    from nova.domain.planning import response_schema
    conn=Connection(body=body(None))
    with pytest.raises(ProviderError):
        VercelLlmProvider(KEY,lambda *a,**k:conn).complete(request(response_schema=response_schema()))


def factory(raw, text, calls):
    def make(observer):
        conn=Connection(body=body(raw,text,MODEL))
        def connection(*a,**k):
            calls.append(1)
            assert len(calls)==1
            return conn
        return VercelLlmProvider(KEY,connection,observer,candidate_diagnostics=True)
    return make


def test_synthetic_seven_fields_regression_reaches_candidate_and_sqlite(setup,monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess,'Popen',lambda *a,**k:pytest.fail('native execution'))
    raw=usage() | seven_additions()
    # Actual production request profile is more expensive than the synthetic fixture.
    calls=[]
    r=run_probe(setup[0],setup[1],setup[2],factory(raw,json.dumps(candidate()),calls),clock=lambda:NOW)
    assert r['status']=='PASS' and r['strict_candidate_valid'] and r['semantic_grounding_valid']
    assert r['candidate']==candidate() and r['usage_accounting_state']=='recorded'
    assert r['computed_usd']=='0.000033000' and r['remaining_reservation_usd']=='0.000000000'
    assert r['normal_live_planning_authorized'] is False and len(calls)==1
    assert r['capability_evidence']['approved_for_live'] is False


@pytest.mark.parametrize('text',[
    'not json', json.dumps(candidate(('get_cpu_info','get_power_status'))),
    json.dumps({'kind':'plan','steps':[],'approved':True}),
    json.dumps(candidate(('set_output_volume','get_memory_info'))),
])
def test_safe_usage_does_not_weaken_candidate_or_grounding(setup,text):
    calls=[]
    r=run_probe(setup[0],setup[1],setup[2],factory(usage() | seven_additions(),text,calls),clock=lambda:NOW)
    assert r['status']=='FAIL' and r['capability_evidence'] is None and len(calls)==1
    assert r['usage_accounting_state']=='recorded'


@pytest.mark.parametrize('patch',[
    {'unreviewed_billing_extension':{'amount':1}}, {'cost':0.5},
    {'completion_tokens_details':{'reasoning_tokens':True}},
])
def test_invalid_billing_keeps_full_reservation_even_with_valid_token_pair(setup,patch):
    calls=[]
    r=run_probe(setup[0],setup[1],setup[2],factory(usage() | patch,json.dumps(candidate()),calls),clock=lambda:NOW)
    assert r['status']=='FAIL' and r['strict_candidate_valid'] is True and r['semantic_grounding_valid'] is True
    assert r['candidate']==candidate() and r['capability_evidence'] is None and not r['normal_live_planning_authorized']
    assert r['computed_usd'] is None and r['usage_accounting_state']=='uncertain'
    assert r['remaining_reservation_usd']==r['reserved_usd'] and len(calls)==1
    assert r['observed_token_counts']==dict(input_tokens=120,output_tokens=25)
    assert r['usage_diagnostics']


@pytest.mark.parametrize('routing',[False,True])
def test_real_adapter_chat_and_routing_paths_without_network(tmp_path,routing):
    text=json.dumps({'kind':'clarification','reason':'ambiguous_target','missing_fields':['request']}) if routing else 'Yerel test yanıtı.'
    connections=[]
    def connection(*a,**k):
        conn=Connection(body=body(usage() | seven_additions(),text));connections.append(conn);return conn
    chat=enabled(tmp_path,VercelLlmProvider(KEY,connection));chat.routing_fallback=routing
    try:
        r=ask(chat,'aç lütfen Notepad' if routing else 'Python nedir?')
        assert r['status']=='succeeded',r
        assert r['actual_usd']=='0.000022000' and len(connections)==1
        assert r['action'] is None
        if routing:assert r['routing']['kind']=='clarification'
    finally:chat.close()


def test_duplicate_json_accounting_keys_rejected():
    conn=Connection();conn.body=b'{"model":"test/small","usage":{"prompt_tokens":1,"prompt_tokens":2}}'
    with pytest.raises(ProviderError):VercelLlmProvider(KEY,lambda *a,**k:conn).complete(request())
    assert conn.closed
