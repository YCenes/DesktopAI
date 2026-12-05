"""Reviewed capability tests only: fake providers, synthetic state, no cloud/native."""
import copy
import json
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from pathlib import Path
from uuid import uuid4
import pytest
from nova.application.planning_request import build_request,PROBE_GOAL
from nova.application.tools import ToolRegistry
from nova.domain.llm import ProviderError,ChatMessage
from nova.domain.tasks import TaskError
from nova.domain.planner_capability import digest
from nova.infrastructure import planner_admission as admission
from nova.infrastructure.model_catalog import ModelCatalog
from test_planner import setup,done,GOAL

START=datetime(2026,12,3,16,7,1,783903,tzinfo=timezone.utc)
END=START+timedelta(hours=24)
NOW=START+timedelta(minutes=10)
ROOT=Path(__file__).resolve().parents[3]

@pytest.fixture(autouse=True)
def historical_binding(monkeypatch):
    # These original acceptance tests describe the reviewed v2 grounding binding.
    # Current Skills A binding deliberately does not inherit that admission.
    import nova.domain.planner_capability as capability
    monkeypatch.setattr(capability,'GROUNDING_VERSION','turkish-grounding-2')


def request():
    c=ModelCatalog(clock=lambda:NOW)
    return build_request(c.get('mistral/mistral-small'),PROBE_GOAL,ToolRegistry(object()))


def test_reviewed_copy_exact_historical_evidence_and_report_pins():
    from hashlib import sha256
    p=ROOT/'.nova-smoke/planner-reliability-targeted-20261203-01'
    source=json.loads((p/'capability-evidence.json').read_text(encoding='utf-8'))
    assert source==json.loads(admission._EVIDENCE_JSON)
    assert digest(source)==admission.EVIDENCE_SHA256 and not source['approved_for_live']
    assert sha256((p/'report.json').read_bytes()).hexdigest()==admission.SOURCE_REPORT_SHA256
    assert ModelCatalog(clock=lambda:NOW).supports_planner(request())
    assert source==json.loads((p/'capability-evidence.json').read_text(encoding='utf-8'))


@pytest.mark.parametrize('at,expected',[(START-timedelta(microseconds=1),False),(START,True),(END-timedelta(microseconds=1),True),(END,False),(END+timedelta(seconds=1),False)])
def test_original_expiry_inclusive_start_exclusive_end(at,expected):
    assert ModelCatalog(clock=lambda:at).supports_planner(request()) is expected


@pytest.mark.parametrize('field',['prompt','schema','provider','model','context','timeout','output'])
def test_changed_binding_never_inherits_admission(field):
    q=request()
    if field=='prompt':q=replace(q,messages=(ChatMessage('system',q.messages[0].content+' '),q.messages[1]))
    if field=='schema':q=replace(q,response_schema={'type':'object'})
    if field=='provider':q=replace(q,model=replace(q.model,provider_id='other'))
    if field=='model':q=replace(q,model=replace(q.model,model_id='mistral/ministral-8b'))
    if field=='context':q=replace(q,model=replace(q.model,context_tokens=10000))
    if field=='timeout':q=replace(q,timeout_seconds=9)
    if field=='output':q=replace(q,max_output_tokens=767)
    assert not ModelCatalog(clock=lambda:NOW).supports_planner(q)


@pytest.mark.parametrize('change',['malformed','extra','expiry','review_flag','fingerprint'])
def test_invalid_or_modified_embedded_record_fails_closed(monkeypatch,change):
    v=json.loads(admission._EVIDENCE_JSON)
    if change=='extra':v['user_authorized']=True
    if change=='expiry':v['expires_at_utc']=(END+timedelta(days=1)).isoformat()
    if change=='review_flag':v['approved_for_live']=True
    if change=='fingerprint':v['system_fingerprint_sha256']='0'*64
    monkeypatch.setattr(admission,'_EVIDENCE_JSON','{' if change=='malformed' else json.dumps(v))
    assert not ModelCatalog(clock=lambda:NOW).supports_planner(request())


def test_no_runtime_file_or_environment_admission(monkeypatch):
    q=request();c=ModelCatalog(clock=lambda:NOW)
    monkeypatch.setenv('NOVA_PLANNER_CAPABILITY_JSON','{"approved_for_live":true}')
    monkeypatch.setattr(Path,'open',lambda *a,**k:pytest.fail('runtime evidence file access'))
    c.capability_evidence=({'approved_for_live':True},);c.structured_models={'mistral/mistral-small'}
    assert c.supports_planner(q)
    monkeypatch.setattr(admission,'_EVIDENCE_JSON','{}')
    assert not c.supports_planner(q) # arbitrary runtime/model-name state cannot authorize


def test_pricing_expiry_still_blocks_valid_capability():
    c=ModelCatalog(valid_until=NOW,clock=lambda:NOW)
    assert not c.supports_planner(request())


def production_gate_with_fake_provider(tmp_path):
    p,tasks,calls=setup(tmp_path)
    p.chat.simulated=False # exercise the actual production capability gate
    p.chat.catalog=ModelCatalog(clock=lambda:NOW)
    return p,tasks,calls


def test_admission_does_not_send_infer_grant_or_execute_until_explicit_consent(tmp_path):
    p,tasks,calls=production_gate_with_fake_provider(tmp_path)
    try:
        permissions=copy.deepcopy(tasks.registry.windows.system_permissions.view())
        assert p.base()['enabled'] is False and p.base()['block_code'] is None
        v=p.inspect(GOAL)
        with pytest.raises(TaskError):p.start(GOAL,v['ticket'],str(uuid4()))
        p.configure(True)
        assert not p.chat.provider.calls and not calls and not tasks.list_tasks()
        v=p.inspect(GOAL)
        with pytest.raises(TaskError):p.start(GOAL+' ',v['ticket'],str(uuid4()))
        end=done(p,p.start(GOAL,v['ticket'],str(uuid4())))
        assert end['status']=='ready' and end['plan']['status']=='draft'
        assert len(p.chat.provider.calls)==1 and not calls and not tasks.list_tasks()
        assert tasks.registry.windows.system_permissions.view()==permissions
        assert p.chat.routing_fallback is False
        p.configure(False);assert p.base()['enabled'] is False
    finally:p.close();tasks.close();p.chat.close()


@pytest.mark.parametrize('block',['expired','budget','provider_disabled'])
def test_existing_budget_provider_expiry_boundaries_no_fake_call(tmp_path,block):
    p,tasks,calls=production_gate_with_fake_provider(tmp_path)
    try:
        if block=='expired':p.chat.catalog.clock=lambda:END
        if block=='budget':
            from decimal import Decimal
            p.chat.store.configure(True,'mistral/mistral-small',Decimal('.000000001'),Decimal('.000000001'))
        if block=='provider_disabled':p.chat.provider=None
        p.configure(True);v=p.inspect(GOAL)
        with pytest.raises((ProviderError,TaskError)):p.start(GOAL,v['ticket'],str(uuid4()))
        assert not calls and not tasks.list_tasks() and p.chat.store.summary()['requests']==0
        if p.chat.provider:assert not p.chat.provider.calls
    finally:p.close();tasks.close();p.chat.close()
