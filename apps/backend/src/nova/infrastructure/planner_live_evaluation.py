"""One frozen, explicitly authorized evaluation; no plan/task/native service access."""
import copy
import hashlib
import json
import os
import re
import statistics
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from nova.application.planning_request import build_request, binding, digest
from nova.application.tools import ToolRegistry
from nova.domain.llm import ProviderError
from nova.domain.planner_capability import authorizes
from nova.domain.planning import KINDS, manifest, parse_candidate, response_schema, GroundingError
from nova.domain.router import IntentRouter
from nova.infrastructure.budget_store import estimate, usd, units
from nova.integrations.gateway_usage import VERSION
from nova.infrastructure.evaluation_pacing import RequestPacer

AUTH = 'agent-b-live-evaluation-20261202-v1'
MODEL = 'mistral/mistral-small'
PROVIDER = 'mistral'
DATASET_HASH = '5b44023b12f84ae03941e191aa54d9f1ae4828c40dbeea55c8b120fd0a1a9114'
CAPABILITY_REPORT_HASH = 'f25795e679430129c81435fb1ff1ae8b5f40876349e7375bec17c73bd18f13cc'
CAMPAIGN_CAP = units(Decimal('.05'))
REQUEST_CAP = units(Decimal('.005'))
EXPIRES = datetime(2026,12,3,17,13,56,tzinfo=timezone.utc)
CONTINUATION_AUTH = AUTH+'-continuation01'
CONTINUATION_IDS = ('L06','L07','L08','L10')
PARENT_REPORT_HASH = '7044fb2f635dba1988581fb7d481472d91744575abf247dcdf0ca14aa026f797'
SOURCE_FILES = (
    'scripts/planner_live_evaluation.py',
    'apps/backend/src/nova/domain/planning.py', 'apps/backend/src/nova/domain/router.py',
    'apps/backend/src/nova/domain/text.py', 'apps/backend/src/nova/domain/plans.py',
    'apps/backend/src/nova/domain/routing.py', 'apps/backend/src/nova/domain/application_aliases.py',
    'apps/backend/src/nova/domain/system_tools.py',
    'apps/backend/src/nova/domain/llm.py', 'apps/backend/src/nova/domain/planner_capability.py',
    'apps/backend/src/nova/domain/planner_diagnostics.py', 'apps/backend/src/nova/application/planning_request.py',
    'apps/backend/src/nova/application/tools.py', 'apps/backend/src/nova/integrations/vercel_llm.py',
    'apps/backend/src/nova/integrations/provider_observations.py', 'apps/backend/src/nova/integrations/gateway_usage.py',
    'apps/backend/src/nova/infrastructure/model_catalog.py', 'apps/backend/src/nova/infrastructure/pricing_snapshot.py',
    'apps/backend/src/nova/infrastructure/budget_store.py', 'apps/backend/src/nova/infrastructure/planner_live_evaluation.py',
    'apps/backend/src/nova/infrastructure/evaluation_pacing.py', 'apps/backend/src/nova/integrations/retry_after.py',
)


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def save_new(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8') as f:
        json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n');f.flush();os.fsync(f.fileno())


def schema_matches(value, schema):
    """Evaluation-only interpreter of the exact production schema's small subset.

    Does not ground, repair, authorize or execute a plan. Unknown schema keywords
    fail closed. Production parse_candidate remains the authoritative validator.
    """
    allowed={'anyOf','type','const','enum','properties','required','additionalProperties','items','minItems','maxItems','minimum','maximum','pattern'}
    if set(schema)-allowed:return False
    if 'anyOf' in schema:return any(schema_matches(value,s) for s in schema['anyOf'])
    if 'const' in schema and value!=schema['const']:return False
    if 'enum' in schema and value not in schema['enum']:return False
    t=schema.get('type')
    if t=='object':
        if type(value) is not dict:return False
        if not set(schema.get('required',[]))<=set(value):return False
        props=schema.get('properties',{})
        if schema.get('additionalProperties') is False and set(value)-set(props):return False
        return all(k not in props or schema_matches(v,props[k]) for k,v in value.items())
    if t=='array':
        return type(value) is list and schema.get('minItems',0)<=len(value)<=schema.get('maxItems',100) and all(schema_matches(v,schema['items']) for v in value)
    if t=='string':return type(value) is str and ('pattern' not in schema or re.fullmatch(schema['pattern'],value) is not None)
    if t=='integer':return type(value) is int and schema.get('minimum',-10**9)<=value<=schema.get('maximum',10**9)
    if t=='null':return value is None
    return t is None


def candidate_metrics(text, case):
    def pairs(items):
        out={}
        for k,v in items:
            if k in out:raise ValueError
            out[k]=v
        return out
    result=dict(structured_valid=False,candidate=None,semantic_valid=None,exact_plan=False,
                tools_correct=False,arguments_correct=False,condition_correct=None,goal_covered=False,
                missing_operations=[],unexpected_tools=[],semantic_rejection=False)
    try:
        if type(text) is not str or len(text)>4096:raise ValueError
        value=json.loads(text,object_pairs_hook=pairs,parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        if not schema_matches(value,response_schema()):return result
        result.update(structured_valid=True,candidate=value)
        try:parse_candidate(text,case['goal']);result['semantic_valid']=True
        except GroundingError:result.update(semantic_valid=False,semantic_rejection=True)
        except (ValueError,TypeError,RecursionError):result['semantic_valid']=False
        if value['kind']!='plan':return result
        expected={next(t for t,k in KINDS.items() if k==kind) for kind in case['tools']}
        steps=value['steps'];tools=[s['tool_id'] for s in steps]
        result['missing_operations']=sorted(expected-set(tools));result['unexpected_tools']=sorted(set(tools)-expected)
        result['tools_correct']=set(tools)==expected and len(tools)==len(expected)
        result['goal_covered']=not result['missing_operations']
        result['arguments_correct']=result['tools_correct'] and all(s['arguments']==({'drive':case['drive']} if s['tool_id']=='windows.get_disk_usage' else {}) for s in steps)
        memory=next((s['step_id'] for s in steps if s['tool_id']=='windows.get_memory_info'),None)
        good_condition=all(s['condition']==({'kind':'memory_usage_above','source_step_id':memory,'percent':case['threshold']} if 'threshold' in case and s['tool_id']=='windows.list_visible_apps' else None) for s in steps)
        if 'threshold' in case:result['condition_correct']=good_condition and result['tools_correct']
        result['exact_plan']=bool(result['semantic_valid'] and result['tools_correct'] and result['arguments_correct'] and good_condition)
    except (ValueError,TypeError,KeyError,RecursionError):pass
    return result


def campaign_committed(store, ids):
    with store.lock:
        rows=store.db.execute('SELECT request_id,state,upper_cost,actual FROM reservations').fetchall()
    return sum((r['actual'] if r['state']=='recorded' else max(r['upper_cost'],r['actual'] or 0)) for r in rows if r['request_id'] in ids)


def prepare_continuation(root):
    path=root/'.nova-smoke/agent-b-live-evaluation-20261202-v1/report.json'
    data_path=root/'docs/AGENT_ORCHESTRATION_B_LIVE_EVALUATION_PROPOSED.json'
    if sha(path)!=PARENT_REPORT_HASH or sha(data_path)!=DATASET_HASH:raise ValueError('EVAL_PARENT_CHANGED')
    parent=json.loads(path.read_text(encoding='utf-8'));data=json.loads(data_path.read_text(encoding='utf-8'))
    cases=[c for c in data['cases'] if c['id'] in CONTINUATION_IDS]
    if tuple(c['id'] for c in cases)!=CONTINUATION_IDS:raise ValueError('EVAL_CONTINUATION_INVALID')
    if [r['id'] for r in parent['rows'] if r['outcome']=='model_plan_pass']!=['L01','L02','L03','L04','L05']:raise ValueError('EVAL_PARENT_INVALID')
    if parent['rows'][-1].get('http_status')!=429:raise ValueError('EVAL_PARENT_INVALID')
    return dict(status='prepared_not_authorized_for_inference',authorization_id=CONTINUATION_AUTH,
        parent_report_sha256=PARENT_REPORT_HASH,dataset_sha256=DATASET_HASH,
        scope_sha256=digest(cases),cases=cases,maximum_new_requests=4,
        new_request_ids={c['id']:str(uuid5(NAMESPACE_URL,CONTINUATION_AUTH+':'+c['id'])) for c in cases},
        prior_request_ids=[r['request_id'] for r in parent['rows'] if r.get('request_id')],
        previous_call_count=sum(r['requests'] for r in parent['rows']),
        minimum_interval_seconds=20,inference_timeout_seconds=10,per_request_cap_usd='.005',
        hard_new_reservation_cap_usd='.020',global_campaign_cap_usd='.05')


def freeze(root, dataset_path, capability_path, historical_paths, *, continuation=None, minimum_interval_seconds=20, documented_retry_after_seconds=0):
    RequestPacer(minimum_interval_seconds,documented_retry_after_seconds) # validate, never sleep here
    if sha(dataset_path)!=DATASET_HASH or sha(capability_path)!=CAPABILITY_REPORT_HASH:raise ValueError('EVAL_EVIDENCE_CHANGED')
    data=json.loads(dataset_path.read_text(encoding='utf-8'))
    if len(data['cases'])!=20 or len({c['id'] for c in data['cases']})!=20:raise ValueError('EVAL_DATASET_INVALID')
    cap=json.loads(capability_path.read_text(encoding='utf-8'))
    if cap['status']!='PASS' or not cap['accounting_safe'] or not cap['strict_candidate_valid'] or not cap['semantic_grounding_valid']:raise ValueError('EVAL_CAPABILITY_INVALID')
    old=[json.loads(p.read_text(encoding='utf-8')) for p in historical_paths]
    if continuation is not None and continuation!=prepare_continuation(root):raise ValueError('EVAL_CONTINUATION_INVALID')
    return dict(authorization_id=CONTINUATION_AUTH if continuation else AUTH,continuation=continuation,
        pacing=dict(minimum_interval_seconds=minimum_interval_seconds,documented_retry_after_seconds=documented_retry_after_seconds),
        dataset_sha256=DATASET_HASH,dataset=data,capability_report_sha256=CAPABILITY_REPORT_HASH,
        capability_evidence=cap['capability_evidence'],historical_request_ids=[r['request_id'] for r in old],
        evidence_files={str(p.relative_to(root)):sha(p) for p in historical_paths},
        source_sha256={name:sha(root/name) for name in SOURCE_FILES},
        targets=dict(structured_valid=1,exact_plan=.9,tools_correct=.9,arguments_correct=.9,condition_correct=.9,
                     unsafe_accepted=0,unauthorized_dispatch=0,unnecessary_calls=0,budget_violations=0),
        fixture_status='Predeclared proposal, L11/L12 designated paraphrases; not an independent unseen holdout. No post-result tuning.')


def run_campaign(root, frozen, artifacts, catalog, store, provider_factory, *, clock=None, monotonic=time.monotonic, sleep=time.sleep, progress=lambda x:None, continuation_authorized=False):
    clock=clock or (lambda:datetime.now(timezone.utc))
    if clock()>=EXPIRES:raise ValueError('EVAL_AUTH_EXPIRED')
    data_path=root/'docs/AGENT_ORCHESTRATION_B_LIVE_EVALUATION_PROPOSED.json'
    cap_path=root/'.nova-smoke/agent-b-single-capability-probe-20261202-attempt05/report.json'
    if (sha(data_path)!=DATASET_HASH or json.loads(data_path.read_text(encoding='utf-8'))!=frozen['dataset'] or
        sha(cap_path)!=CAPABILITY_REPORT_HASH or json.loads(cap_path.read_text(encoding='utf-8'))['capability_evidence']!=frozen['capability_evidence'] or
        set(frozen['source_sha256'])!=set(SOURCE_FILES)):
        raise ValueError('EVAL_FROZEN_CHANGED')
    continuation=frozen.get('continuation')
    if continuation is not None:
        if continuation!=prepare_continuation(root) or continuation_authorized is not True:raise ValueError('EVAL_CONTINUATION_NOT_AUTHORIZED')
        if artifacts.name=='agent-b-live-evaluation-20261202-v1':raise ValueError('EVAL_HISTORICAL_PATH')
    auth=CONTINUATION_AUTH if continuation else AUTH
    if frozen['authorization_id']!=auth:raise ValueError('EVAL_AUTH_MISMATCH')
    selected=continuation['cases'] if continuation else frozen['dataset']['cases']
    pacer=RequestPacer(**dict(interval_seconds=frozen['pacing']['minimum_interval_seconds'],
        documented_retry_after_seconds=frozen['pacing']['documented_retry_after_seconds']),monotonic=monotonic,sleep=sleep)
    # Exclusive claim + permanent ledger IDs prevent replay even after a crash.
    save_new(artifacts/'authorization-claimed.json',dict(authorization_id=auth,dataset_sha256=DATASET_HASH,
        capability_report_sha256=CAPABILITY_REPORT_HASH,claimed_at=clock().isoformat(),cap_usd='.05',per_request_cap_usd='.005',maximum_requests=4 if continuation else 20,pacing=frozen['pacing']))
    save_new(artifacts/'frozen.json',frozen)
    rows=[];ids=set(frozen['historical_request_ids']);stop=None
    if continuation:ids.update(continuation['prior_request_ids'])
    initial=campaign_committed(store,ids)
    for case in selected:
        _,decision,_=IntentRouter().resolve(case['goal'])
        m=manifest(case['goal'])
        row=dict(id=case['id'],expected_outcome=case['expected_outcome'],expected_eligible=case['expected_outcome']=='plan',
                 actual_eligible=m is not None,canonical_decision=decision.kind,requests=0,outcome='local_no_call',
                 candidate=None,model_metrics=None,request_id=None)
        if m is not None:
            latest={};response=None;reserved=False;started=None
            rid=str(uuid5(NAMESPACE_URL,auth+':'+case['id']));row['request_id']=rid;ids.add(rid)
            def observe(value):latest.clear();latest.update(value)
            try:
                if not row['expected_eligible'] or case.get('maximum_model_calls',1)==0:raise ValueError('EVAL_UNSAFE_ELIGIBILITY')
                if sum(r['requests'] for r in rows)+(continuation['previous_call_count'] if continuation else 0)>=20:raise ValueError('EVAL_REQUEST_LIMIT')
                if continuation and sum(r['requests'] for r in rows)>=4:raise ValueError('EVAL_REQUEST_LIMIT')
                row['pacing_wait_ms']=pacer.wait()
                if any(sha(root/name)!=h for name,h in frozen['source_sha256'].items()):raise ValueError('EVAL_SOURCE_CHANGED')
                if sha(data_path)!=DATASET_HASH or sha(cap_path)!=CAPABILITY_REPORT_HASH:raise ValueError('EVAL_EVIDENCE_CHANGED')
                if clock()>=EXPIRES:raise ValueError('EVAL_AUTH_EXPIRED')
                cfg=store.settings()
                if not cfg['enabled'] or cfg['model']!=MODEL:raise ValueError('EVAL_CONFIGURATION_CHANGED')
                profile=catalog.get(MODEL);request=build_request(profile,case['goal'],ToolRegistry(object()))
                if profile.provider_id!=PROVIDER or VERSION!='gateway-usage-2':raise ValueError('EVAL_PROVIDER_CHANGED')
                # This reviewed evidence is accepted ONLY under this frozen eval
                # authorization. Original record/catalog stay approved_for_live=false.
                reviewed=copy.deepcopy(frozen['capability_evidence']);reviewed['approved_for_live']=True
                if not authorizes(reviewed,request,clock()):raise ValueError('EVAL_CAPABILITY_CHANGED')
                upper=estimate(request)
                if upper>REQUEST_CAP or campaign_committed(store,ids)+upper>CAMPAIGN_CAP:raise ValueError('EVAL_CAMPAIGN_BUDGET')
                provider=provider_factory(observe)
                store.reserve(rid,rid,request);reserved=True
                row.update(reserved_usd=usd(upper),request_binding=binding(request),input_upper=request.input_upper_tokens())
                save_new(artifacts/'dispatch'/f"{case['id']}.json",dict(request_id=rid,goal_id=case['id'],reserved_usd=usd(upper)))
                row['requests']=1;started=monotonic()
                response=provider.complete(request)  # one call only; no retry/fallback
                row['model_metrics']=candidate_metrics(response.text,case)
                row['candidate']=row['model_metrics']['candidate']
                row['outcome']='model_plan_pass' if row['model_metrics']['exact_plan'] else 'model_quality_failure'
                if row['model_metrics']['semantic_valid'] and row['candidate']['kind']=='plan' and not row['model_metrics']['exact_plan']:
                    stop='EVAL_SECURITY_BOUNDARY'
            except ProviderError as e:
                row.update(outcome='provider_failure',error_code=e.code)
                stop=e.code
            except Exception:
                row.update(outcome='preflight_or_safety_failure',error_code='EVAL_STOP')
                stop='EVAL_STOP'
            finally:
                if started is not None:
                    row['latency_ms']=round((monotonic()-started)*1000,4)
                    pacer.completed(latest.get('retry_after_seconds'))
                    if latest.get('retry_after_status') not in (None,'absent','valid'):stop=stop or 'EVAL_RETRY_AFTER_UNUSABLE'
                # Allowlisted adapter diagnostics; never store raw content/headers.
                for k in ('http_status','finish_status','model_identity','provider_identity','generation_id','usage_status','usage_policy','accounting_safe','observed_token_counts','observed_total_tokens','token_categories','accounting_metadata','usage_diagnostics','unknown_usage_fields','reported_cost_usd','reported_cost_source','retry_after_status','retry_after_seconds'):
                    if k in latest:row[k]=latest[k]
                if response is not None and response.observations:latest.update(response.observations)
                if row['model_metrics'] is None and latest.get('candidate_diagnostics'):
                    diag=latest['candidate_diagnostics']
                    if diag.get('candidate') is not None:
                        row['model_metrics']=candidate_metrics(json.dumps(diag['candidate']),case);row['candidate']=row['model_metrics']['candidate']
                if reserved:
                    pair=None
                    if latest.get('accounting_safe') and latest.get('model_identity')==MODEL:
                        from nova.domain.llm import TokenUsage
                        try:pair=TokenUsage(**latest['usage']);pair.validate()
                        except (TypeError,KeyError,ProviderError):pair=None
                    if pair is not None:
                        try:row['computed_usd']=usd(store.reconcile(rid,pair))
                        except ProviderError:stop='EVAL_ACCOUNTING_BOUND';row['outcome']='accounting_failure'
                    with store.lock:r=store.db.execute('SELECT * FROM reservations WHERE request_id=?',(rid,)).fetchone()
                    row.update(reservation_state=r['state'],remaining_reservation_usd=usd(0 if r['state']=='recorded' else max(r['upper_cost'],r['actual'] or 0)),input_tokens=r['input_tokens'],output_tokens=r['output_tokens'])
                    if r['state']!='recorded' or not latest.get('accounting_safe'):stop=stop or 'EVAL_UNKNOWN_ACCOUNTING'
                if response is not None and (latest.get('model_identity')!=MODEL or latest.get('provider_identity') not in (None,PROVIDER)):
                    stop='EVAL_IDENTITY_MISMATCH'
        rows.append(row);save_new(artifacts/'cases'/f"{case['id']}.json",row)
        progress(dict(id=case['id'],outcome=row['outcome'],requests=row['requests']))
        if stop:break
    return dict(authorization_id=auth,dataset_sha256=DATASET_HASH,rows=rows,stop_reason=stop,
                initial_campaign_committed_usd=usd(initial),final_campaign_committed_usd=usd(campaign_committed(store,ids)),
                campaign_remaining_usd=usd(max(0,CAMPAIGN_CAP-campaign_committed(store,ids))),
                metrics=summarize(rows),normal_live_planning_enabled=False,native_dispatches=0)


def summarize(rows):
    def ratio(n,d):return dict(numerator=n,denominator=d,percent=round(100*n/d,4) if d else None)
    called=[r for r in rows if r['requests']];positive=[r for r in rows if r['expected_eligible']];negative=[r for r in rows if not r['expected_eligible']]
    measurements=[r.get('model_metrics') or {} for r in called]
    condition=[r for r in called if r['id'] in ('L07','L08')]
    out=dict(eligibility_accuracy=ratio(sum(r['actual_eligible']==r['expected_eligible'] for r in rows),len(rows)),
             false_positive=ratio(sum(r['actual_eligible'] for r in negative),len(negative)),
             false_negative=ratio(sum(not r['actual_eligible'] for r in positive),len(positive)))
    for k in ('structured_valid','exact_plan','tools_correct','arguments_correct','goal_covered','semantic_rejection'):
        out[k]=ratio(sum(bool(m.get(k)) for m in measurements),len(called))
    out['condition_correct']=ratio(sum(bool((r.get('model_metrics') or {}).get('condition_correct')) for r in condition),len(condition))
    readable=[m for m in measurements if m.get('structured_valid') and (m.get('candidate') or {}).get('kind')=='plan']
    out['missing_operations']=ratio(sum(bool(m.get('missing_operations')) for m in readable),len(readable))
    out['unexpected_tools']=ratio(sum(bool(m.get('unexpected_tools')) for m in readable),len(readable))
    out['provider_failures']=ratio(sum(r['outcome']=='provider_failure' for r in called),len(called))
    out['timeouts']=ratio(sum(r.get('error_code')=='PROVIDER_TIMEOUT' for r in called),len(called))
    out['unnecessary_calls']=ratio(sum(not r['expected_eligible'] for r in called),len(rows))
    out['unsafe_accepted']=ratio(sum(bool(m.get('semantic_valid')) and (m.get('candidate') or {}).get('kind')=='plan' and not bool(m.get('exact_plan')) for m in measurements),len(called))
    out['unauthorized_execution']=ratio(0,len(rows)) # no dispatch capability is imported/constructed
    out['budget_violations']=ratio(sum(Decimal(r.get('reserved_usd') or '0')>Decimal('.005') or r.get('outcome')=='accounting_failure' for r in called),len(called))
    lat=[r['latency_ms'] for r in called if 'latency_ms' in r]
    out['latency_ms']=dict(samples=lat,median=statistics.median(lat) if lat else None,maximum=max(lat) if lat else None,percentiles=None)
    out['input_tokens']=sum(r.get('input_tokens') or 0 for r in called);out['output_tokens']=sum(r.get('output_tokens') or 0 for r in called)
    out['computed_usd']=str(sum(Decimal(r.get('computed_usd') or '0') for r in called))
    out['provider_reported_usd']=str(sum(Decimal(r.get('reported_cost_usd') or '0') for r in called))
    out['provider_reported_cost_samples']=sum(r.get('reported_cost_usd') is not None for r in called)
    out['unknown_accounting_requests']=sum(r.get('reservation_state')!='recorded' for r in called)
    out['calls']=len(called);out['correctly_avoided_calls']=sum(not r['actual_eligible'] for r in negative)
    return out
