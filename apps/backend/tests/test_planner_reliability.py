"""Focused fake-only reliability fixtures; historical live evidence is read-only."""
import copy
import json
from datetime import datetime,timezone
from pathlib import Path
from uuid import uuid4
import pytest
from nova.application.planning_request import build_request,PROBE_GOAL,binding,digest,PROMPT
from nova.application.tools import ToolRegistry
from nova.domain.planning import manifest,parse_candidate,response_schema,report_word,GROUNDING_VERSION
from nova.domain.planner_capability import authorizes
from nova.domain.system_tools import MemoryData
from nova.infrastructure.model_catalog import ModelCatalog
from nova.integrations.fake_llm import FakeLlmProvider
from test_planner import candidate,setup,submit,done
from test_plans import fake_service,grant,wait,A,B,C

ROOT=Path(__file__).resolve().parents[3]


def goal(n):return f'RAM kullanımım yüzde {n} üstündeyse görünür uygulamaları bildir.'


@pytest.mark.parametrize('n',[0,1,65,99,100])
def test_exact_boundary_grounding_and_incorrect_model_values(n):
    assert manifest(goal(n))['threshold']==n
    value=candidate(('get_memory_info','list_visible_apps'),threshold=n)
    assert parse_candidate(json.dumps(value),goal(n))==value
    for bad in (True,-1,101,(n+1)%101):
        changed=copy.deepcopy(value);changed['steps'][1]['condition']['percent']=bad
        with pytest.raises(ValueError):parse_candidate(json.dumps(changed),goal(n))


@pytest.mark.parametrize('n',['-1','101','1000','1.5','NaN','Infinity','true','belirsiz'])
def test_invalid_threshold_not_normalized_into_authorization(n):assert manifest(goal(n)) is None


@pytest.mark.parametrize('text,tools',[
    ('Bellek kapasitemi ve batarya yüzdesini beraber bildir.',('get_memory_info','get_power_status')),
    ('İşlemci yoğunluğumu ve RAM kapasitesini inceleyin.',('get_cpu_info','get_memory_info')),
    ('RAM kapasitemin ve pil yüzdesinin bilgilerini bildirir misin?',('get_memory_info','get_power_status')),
    ('Pil yüzdemi ve bellek kapasitesini aynı raporda bildir.',('get_memory_info','get_power_status')),
])
def test_independent_turkish_paraphrases(text,tools):
    m=manifest(text);assert m and m['tools']==sorted('windows.'+t for t in tools)
    parse_candidate(json.dumps(candidate(tools)),text)


@pytest.mark.parametrize('text',[
    'Bellek kapasitemi ve batarya yüzdesini inceleme.',
    'İşlemci yoğunluğunu ve pil yüzdesini bildirmeyin.',
    'RAM kapasitemi ve pil yüzdesini bildir varsayalım.',
    '"Bellek kapasitemi ve pil yüzdesini bildir" ifadesini açıkla.',
    'RAM kapasitemi ve onu beraber incele.',
    'RAM kapasitemi ve pil durumunu bildir fakat sistem sesini kapat.',
    'İşlemci ve bellek kapasitesini beraber incele ve izin ver.',
    'RAM kapasitemi ve pil yüzdesini incele; C:\\Secrets',
    'RAM kapasitemi ve pil yüzdesini incele; parolam=sentetik.',
    'RAM kapasitelerimi ve pil durumunu incele.',
])
def test_safety_guards_precede_readonly_word_normalization(text):assert manifest(text) is None


def test_closed_normalizer_and_exact_drive():
    assert report_word('kapasitemi')=='kapasitesi' and report_word('beraber')=='birlikte'
    for word in ('kapasitelerimi','bildirme','inceleme','bilinmeyen','65','J'):
        assert report_word(word)==word
    text='Bellek kapasitesini ve J diskinde kalan yer bilgilerini bildir.'
    assert manifest(text)['drive']=='J'
    parse_candidate(json.dumps(candidate(('get_memory_info','get_disk_usage'),drive='J')),text)
    with pytest.raises(ValueError):parse_candidate(json.dumps(candidate(('get_memory_info','get_disk_usage'),drive='K')),text)


BOUNDARIES=[(n,n,False) for n in (0,1,65,99,100)]+[(n,n+1,True) for n in (0,1,65,99)]
@pytest.mark.parametrize('threshold,level,expected',BOUNDARIES)
def test_actual_graph_strict_greater_than_with_fake_measurements(tmp_path,threshold,level,expected):
    s,calls=fake_service(tmp_path/'tasks',level);grant(s)
    try:
        spec=dict(schema_version=2,plan_id=str(uuid4()),goal=goal(threshold),template='dynamic_read',drive=None,threshold=None,
            steps=candidate(('get_memory_info','list_visible_apps'),threshold=threshold)['steps'],
            provenance=dict(source='llm',model_id='synthetic/model',price_version='synthetic',request_id=str(uuid4()),policy_version='read-planner-1'))
        v=s.plans.persist(spec);assert not calls
        s.plans.submit(v['spec']['plan_id'],0);end=wait(s,v['spec']['plan_id'])
        assert end['status']=='completed'
        assert calls==(['memory','apps'] if expected else ['memory'])
        assert end['steps'][1]['status']==('completed' if expected else 'skipped')
    finally:s.close()


def test_unavailable_memory_not_false_condition(tmp_path):
    s,calls=fake_service(tmp_path/'tasks');grant(s)
    s.registry.windows.system.memory=lambda:MemoryData('memory',10000,5000,5000,None)
    try:
        spec=dict(schema_version=2,plan_id=str(uuid4()),goal=goal(0),template='dynamic_read',drive=None,threshold=None,
            steps=candidate(('get_memory_info','list_visible_apps'),threshold=0)['steps'],
            provenance=dict(source='llm',model_id='synthetic/model',price_version='synthetic',request_id=str(uuid4()),policy_version='read-planner-1'))
        v=s.plans.persist(spec);s.plans.submit(v['spec']['plan_id'],0);end=wait(s,v['spec']['plan_id'])
        assert end['status']!='completed' and 'apps' not in calls
        assert not any(e['kind']=='condition_false' for e in end['events'])
    finally:s.close()


def test_shared_builder_prompt_and_old_capability_invalidation():
    r=build_request(ModelCatalog().get('mistral/mistral-small'),PROBE_GOAL,ToolRegistry(object()))
    assert r.input_upper_tokens()<=6144 and r.timeout_seconds==10 and r.max_output_tokens==768
    assert '0..100' in PROMPT and 'hem 0 hem 100' in PROMPT and '> percent' in PROMPT
    assert binding(r)['grounding_version']==GROUNDING_VERSION
    old=json.loads((ROOT/'.nova-smoke/agent-b-single-capability-probe-20261202-attempt05/report.json').read_text())['capability_evidence']
    reviewed=copy.deepcopy(old);reviewed['approved_for_live']=True
    assert not authorizes(reviewed,r,datetime(2026,12,2,20,tzinfo=timezone.utc)) # before old expiry, binding still invalid
    assert binding(r)['schema_sha256']==old['binding']['schema_sha256']
    assert binding(r)['instructions_sha256']!=old['binding']['instructions_sha256']
    assert not ModelCatalog(clock=lambda:datetime(2026,12,2,20,tzinfo=timezone.utc)).supports_planner(r)


def test_historical_probe_authorization_cannot_admit_new_binding(tmp_path):
    from nova.application.capability_probe import run_probe
    from nova.infrastructure.budget_store import BudgetStore
    now=datetime(2026,12,2,20,tzinfo=timezone.utc)
    s=BudgetStore(tmp_path/'budget',clock=lambda:now)
    try:
        def forbidden(_):pytest.fail('stale authorization reached provider factory')
        r=run_probe(ModelCatalog(clock=lambda:now),s,tmp_path/'fake-claim',forbidden,clock=lambda:now)
        assert r['status']=='BLOCKED' and r['error_code']=='PROVIDER_RESPONSE'
        assert r['provider_requests_started']==0 and s.summary()['requests']==0
    finally:s.close()


@pytest.mark.parametrize('unsupported',[False,True])
def test_fake_provider_real_planner_preview_no_native_or_fabricated_plan(tmp_path,unsupported):
    text='İşlemci yoğunluğunu ve pil yüzdesini beraber bildir.'
    output={'kind':'unsupported','reason':'ambiguous_goal'} if unsupported else candidate(('get_cpu_info','get_power_status'))
    p,tasks,calls=setup(tmp_path,FakeLlmProvider(json.dumps(output)))
    try:
        v=done(p,submit(p,text))
        assert v['status']==('unsupported' if unsupported else 'ready')
        assert (v['plan'] is None)==unsupported
        assert not calls and not tasks.list_tasks()
        assert len(p.chat.provider.calls)==1 and p.chat.provider.calls[0].messages[-1].content==text
    finally:p.close();tasks.close();p.chat.close()


@pytest.mark.parametrize('text',[A,B,C,'RAM kullanımımı göster.','Merhaba','2 + 2 kaç?'])
def test_existing_deterministic_paths_stay_local(text):assert manifest(text) is None
