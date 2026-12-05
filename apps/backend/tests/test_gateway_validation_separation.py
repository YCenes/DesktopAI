"""Public-name/shape based synthetic fixtures; no historical value reconstruction."""
import hashlib
import json
import pytest
from nova.application.capability_probe import run_probe
from nova.integrations.gateway_usage import normalize_usage
from nova.integrations.provider_observations import observe
from nova.integrations.vercel_llm import VercelLlmProvider
from nova.domain.llm import ProviderError
from test_capability_probe import setup, NOW
from test_gateway_usage import usage, factory, body
from test_llm import request
from test_planner import candidate
from test_vercel_llm import Connection, KEY


MATCHES = {
    'cost_details':'455af95b5d6cd3dc',
    'upstream_inference_cost':'5fe34ba042503d1e',
    'upstream_inference_prompt_cost':'83fc5716820ca60a',
    'upstream_inference_completions_cost':'848b2eedeb5d3974',
    'video_tokens':'f40cd7af8bdad281',
    'image_tokens':'ac7f5f518f803aff',
}


def fixture():
    return usage() | dict(cost_details=dict(upstream_inference_cost=None,
        upstream_inference_prompt_cost=0,upstream_inference_completions_cost=0),
        prompt_tokens_details=dict(video_tokens=0),completion_tokens_details=dict(image_tokens=0))


def test_exact_public_name_hash_matches():
    for key,value in MATCHES.items():assert hashlib.sha256(key.encode()).hexdigest()[:16]==value


def test_observed_shape_synthetic_zero_values_normalize_without_double_charging():
    d=normalize_usage(fixture(),request())
    assert d['accounting_safe'] and d['unknown_usage_fields']==0
    assert d['accounting_metadata']['cost_details.upstream_inference_cost'] is None
    assert d['usage']==dict(input_tokens=120,output_tokens=25)


def test_numeric_capture_distinguishes_absent_null_zero_and_positive():
    raw=fixture();raw['prompt_tokens_details']['cached_tokens']=12
    d=normalize_usage(raw,request())
    assert d['observed_total_tokens']==145
    assert d['usage_field_presence']['cost']=='absent'
    assert d['usage_field_presence']['cost_details.upstream_inference_cost']=='null'
    assert d['usage_field_presence']['prompt_tokens_details.video_tokens']=='present'
    assert d['token_categories']['prompt_tokens_details.video_tokens']==0
    assert d['token_categories']['prompt_tokens_details.cached_tokens']==12
    assert len(d['usage_field_presence'])<64


@pytest.mark.parametrize('patch',[
    {'upstream_inference_cost':True}, {'upstream_inference_cost':'NaN'},
    {'upstream_inference_prompt_cost':-1}, {'upstream_inference_completions_cost':None},
    {'upstream_inference_prompt_cost':0.000001},
    {'upstream_inference_cost':0.000002,'upstream_inference_prompt_cost':0.000001,'upstream_inference_completions_cost':0.000001},
    {'server_tool_cost':1},
])
def test_breakdown_unknown_positive_and_malformed_not_assumed_safe(patch):
    raw=fixture();raw['cost_details'].update(patch)
    d=normalize_usage(raw,request())
    assert not d['accounting_safe'] and d['usage'] is None
    assert d['usage_diagnostics']


@pytest.mark.parametrize('field,key',[('prompt_tokens_details','video_tokens'),('completion_tokens_details','image_tokens')])
def test_nonzero_multimodal_counters_rejected_with_identifiable_public_paths(field,key):
    raw=fixture();raw[field][key]=1
    d=normalize_usage(raw,request())
    assert not d['accounting_safe']
    assert any(x['location']=='usage.'+field+'.'+key for x in d['usage_diagnostics'])


def test_independent_valid_candidate_invalid_billing_preserves_reservation(setup):
    calls=[];raw=fixture() | {'unknown_charge':1}
    r=run_probe(setup[0],setup[1],setup[2],factory(raw,json.dumps(candidate()),calls),clock=lambda:NOW)
    assert r['strict_candidate_valid'] and r['semantic_grounding_valid'] and r['candidate']==candidate()
    assert r['status']=='FAIL' and r['capability_evidence'] is None and not r['normal_live_planning_authorized']
    assert r['usage_accounting_state']=='uncertain' and r['remaining_reservation_usd']==r['reserved_usd']
    assert len(calls)==1


def test_valid_billing_invalid_candidate_accounted_no_capability(setup):
    calls=[]
    r=run_probe(setup[0],setup[1],setup[2],factory(fixture(),'not-json',calls),clock=lambda:NOW)
    assert r['accounting_safe'] and r['strict_candidate_valid'] is False and r['candidate'] is None
    assert r['usage_accounting_state']=='recorded' and r['status']=='FAIL' and r['capability_evidence'] is None


def test_both_valid_keeps_live_authorization_disabled_and_no_children(setup,monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess,'Popen',lambda *a,**k:pytest.fail('native dispatch'))
    calls=[]
    r=run_probe(setup[0],setup[1],setup[2],factory(fixture(),json.dumps(candidate()),calls),clock=lambda:NOW)
    assert r['status']=='PASS' and r['accounting_safe'] and r['strict_candidate_valid'] and r['semantic_grounding_valid']
    assert not r['capability_evidence']['approved_for_live'] and not r['normal_live_planning_authorized']
    assert r['computed_usd']=='0.000033000' and len(calls)==1
    names={x[0] for x in setup[1].db.execute("select name from sqlite_master where type='table'")}
    assert not names & {'plans','tasks','plan_steps'}


def test_diagnostics_never_copy_invalid_candidate_or_untrusted_keys(setup):
    secret='SYNTHETIC_SECRET_DO_NOT_COPY'
    calls=[]
    r=run_probe(setup[0],setup[1],setup[2],factory(fixture() | {secret:secret},secret,calls),clock=lambda:NOW)
    assert secret not in json.dumps(r) and r['strict_candidate_valid'] is False
    assert r['candidate'] is None and len(json.dumps(r))<12000


def test_candidate_diagnostics_opt_in_and_safe_generation_identity():
    observations=[]
    conn=Connection(body=body(usage() | {'unknown_charge':1},json.dumps(candidate())))
    with pytest.raises(ProviderError):VercelLlmProvider(KEY,lambda *a,**k:conn,observations.append).complete(request())
    assert 'candidate_diagnostics' not in observations[-1]
    r=request();b=body(usage());b['id']='gen_01ARZ3NDEKTSV4RRFFQ69G5FAV'
    assert observe(200,b,r)['generation_id']==b['id']
    for value in ('synthetic-secret','gen_\nsecret',None,True):
        b['id']=value;assert observe(200,b,r)['generation_id'] is None
