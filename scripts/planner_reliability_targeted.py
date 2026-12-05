"""Single-use authorized T01-T05 evaluation; no task or native execution imports."""
import argparse
import copy
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/backend/src'))
from nova.application.planning_request import build_request
from nova.application.tools import ToolRegistry
from nova.domain.llm import ProviderError,TokenUsage
from nova.domain.planner_capability import binding,digest,evidence,authorizes
from nova.domain.planning import KINDS,manifest
from nova.infrastructure.budget_store import BudgetStore,estimate,usd
from nova.infrastructure.model_catalog import ModelCatalog
from nova.infrastructure.planner_live_evaluation import save_new,sha,candidate_metrics,campaign_committed,SOURCE_FILES,MODEL,PROVIDER,REQUEST_CAP,CAMPAIGN_CAP
from nova.infrastructure.evaluation_pacing import RequestPacer
from nova.integrations.gateway_usage import VERSION

AUTH='planner-reliability-targeted-20261203-01'
DATA='docs/PLANNER_RELIABILITY_TARGETED_LIVE_PROPOSED.json'
DATA_SHA='99a3a701f2a2c4c62c5005f930dc433f45bfa839d94fba969c3bdaa7d3e5944b'
BINDING_SHA='1a9b0db3e299195f010807f349cc83f3880ccefb886f33773c53e32b592dc5f0'
EXPIRES=datetime(2026,12,4,16,tzinfo=timezone.utc)
ARTIFACTS=ROOT/'.nova-smoke/planner-reliability-targeted-20261203-01'
SAFE=('http_status','finish_status','model_identity','provider_identity','generation_id','content_kind','reasoning_content_present',
      'usage_status','usage_policy','accounting_safe','observed_token_counts','observed_total_tokens','token_categories',
      'accounting_metadata','usage_field_presence','usage_diagnostics','unknown_usage_fields','reported_cost_usd',
      'reported_cost_source','retry_after_status','retry_after_seconds')


def freeze(root):
    if sha(root/DATA)!=DATA_SHA:raise ValueError('TARGET_DATA_CHANGED')
    data=json.loads((root/DATA).read_text(encoding='utf-8'))
    if [c['id'] for c in data['cases']]!=['T01','T02','T03','T04','T05']:raise ValueError('TARGET_SCOPE')
    baseline=json.loads((root/'docs/evidence/planner_reliability_historical_hashes_20261203.json').read_text(encoding='utf-8'))
    if any(sha(root/n)!=h for n,h in baseline.items()):raise ValueError('HISTORICAL_CHANGED')
    prep=json.loads((root/'docs/evidence/planner_reliability_targeted_preparation_20261203.json').read_text(encoding='utf-8'))
    if any(sha(root/n)!=h for n,h in prep['source_sha256'].items()):raise ValueError('PREPARED_SOURCE_CHANGED')
    # All prior probe/evaluation requests count, including both uncertain rows.
    reports=[n for n in baseline if Path(n).name=='report.json']
    ids=set()
    for n in reports:
        r=json.loads((root/n).read_text(encoding='utf-8'))
        if r.get('request_id'):ids.add(r['request_id'])
        ids.update(row['request_id'] for row in r.get('rows',[]) if row.get('request_id'))
    return dict(authorization_id=AUTH,dataset_sha256=DATA_SHA,dataset=data,
        historical_hashes=baseline,prior_request_ids=sorted(ids),binding_sha256=BINDING_SHA,
        source_sha256={n:sha(root/n) for n in (*SOURCE_FILES,'scripts/planner_reliability_targeted.py')})


def run(root,frozen,artifacts,catalog,store,provider_factory,*,clock=None,monotonic=time.monotonic,sleep=time.sleep,progress=lambda r:None):
    clock=clock or (lambda:datetime.now(timezone.utc))
    if frozen!=freeze(root):raise ValueError('TARGET_FROZEN_CHANGED')
    if clock()>=EXPIRES:raise ValueError('TARGET_AUTH_EXPIRED')
    save_new(artifacts/'authorization-claimed.json',dict(authorization_id=AUTH,claimed_at=clock().isoformat(),
        dataset_sha256=DATA_SHA,maximum_requests=5,per_request_cap_usd='.005',campaign_cap_usd='.05',native_execution=False))
    save_new(artifacts/'frozen.json',frozen)
    rows=[];stop=None;cap=None;ids=set(frozen['prior_request_ids']);pacer=RequestPacer(monotonic=monotonic,sleep=sleep)
    with store.lock:
        historical_rows=[dict(r) for r in store.db.execute('SELECT * FROM reservations').fetchall()]
    save_new(artifacts/'ledger-before.json',dict(rows=historical_rows,settings=store.settings()))
    initial=campaign_committed(store,ids)
    for case in frozen['dataset']['cases']:
        row=dict(id=case['id'],goal=case['goal'],requests=0,candidate=None,model_metrics=None,outcome='blocked')
        latest={};response=None;reserved=False;started=None;request=None
        rid=str(uuid5(NAMESPACE_URL,AUTH+':'+case['id']));row['request_id']=rid
        def observe(v):latest.clear();latest.update(v)
        try:
            row['pacing_wait_ms']=pacer.wait()
            if clock()>=EXPIRES:raise ValueError('TARGET_AUTH_EXPIRED')
            if sha(root/DATA)!=DATA_SHA or any(sha(root/n)!=h for n,h in frozen['source_sha256'].items()):raise ValueError('TARGET_SOURCE_CHANGED')
            cfg=store.settings()
            if not cfg['enabled'] or cfg['model']!=MODEL or cfg['monthly']<=0 or cfg['per_task']<=0:raise ValueError('TARGET_CONFIG_INVALID')
            profile=catalog.get(MODEL)
            request=build_request(profile,case['goal'],ToolRegistry(object()))
            if profile.provider_id!=PROVIDER or VERSION!='gateway-usage-2' or digest(binding(request))!=BINDING_SHA:raise ValueError('TARGET_BINDING_INVALID')
            if manifest(case['goal']) is None:raise ValueError('TARGET_INELIGIBLE')
            if case['id']!='T01':
                reviewed=copy.deepcopy(cap);reviewed['approved_for_live']=True
                if not authorizes(reviewed,request,clock()):raise ValueError('TARGET_CAPABILITY_INVALID')
            upper=estimate(request)
            if upper>REQUEST_CAP or campaign_committed(store,ids)+upper>CAMPAIGN_CAP:raise ValueError('TARGET_BUDGET')
            provider=provider_factory(observe)  # secure credential available before reserve
            store.reserve(rid,rid,request);reserved=True;ids.add(rid)
            row.update(reserved_usd=usd(upper),input_upper=request.input_upper_tokens(),request_binding=binding(request))
            save_new(artifacts/'dispatch'/f"{case['id']}.json",dict(request_id=rid,reserved_usd=usd(upper)))
            row['requests']=1;started=monotonic()
            response=provider.complete(request)  # one attempt, never retry/fallback
            if response.observations:observe(response.observations)
            metrics_case=dict(goal=case['goal'],tools=[KINDS[t] for t in case['expected_tools']])
            if case['expected_condition'] is not None:metrics_case['threshold']=case['expected_condition']['percent']
            row['model_metrics']=candidate_metrics(response.text,metrics_case)
            row['candidate']=row['model_metrics']['candidate']
            row['outcome']='PASS' if row['model_metrics']['exact_plan'] else 'CANDIDATE_FAIL'
            if (response.model_id!=MODEL or latest.get('http_status')!=200 or latest.get('finish_status')!='stop' or
                latest.get('model_identity')!=MODEL or latest.get('provider_identity') not in (None,PROVIDER) or
                latest.get('content_kind')!='string' or latest.get('reasoning_content_present') or
                latest.get('unknown_usage_fields',0) or not latest.get('accounting_safe')):
                raise ValueError('TARGET_TRANSPORT_INVALID')
        except ProviderError as e:
            row.update(outcome='PROVIDER_FAIL',error_code=e.code);stop=e.code
        except Exception as e:
            # Only fixed local codes; provider/user-controlled exception strings never logged.
            code=str(e) if type(e) is ValueError and str(e).startswith('TARGET_') else 'TARGET_STOP'
            row.update(outcome='BLOCKED' if not started else 'FAIL',error_code=code);stop=code
        finally:
            if started is not None:
                row['latency_ms']=round((monotonic()-started)*1000,4)
                pacer.completed(latest.get('retry_after_seconds'))
                if latest.get('retry_after_status') not in (None,'absent','valid'):stop=stop or 'TARGET_RETRY_AFTER_UNUSABLE'
            row.update({k:latest[k] for k in SAFE if k in latest})
            # Independently run safe candidate diagnostics on accounting rejection.
            if row['model_metrics'] is None and latest.get('candidate_diagnostics',{}).get('candidate') is not None:
                mc=dict(goal=case['goal'],tools=[KINDS[t] for t in case['expected_tools']])
                if case['expected_condition'] is not None:mc['threshold']=case['expected_condition']['percent']
                row['model_metrics']=candidate_metrics(json.dumps(latest['candidate_diagnostics']['candidate']),mc)
                row['candidate']=row['model_metrics']['candidate']
            if reserved:
                if latest.get('accounting_safe') and latest.get('model_identity')==MODEL:
                    try:
                        pair=TokenUsage(**latest['usage']);pair.validate()
                        row['computed_usd']=usd(store.reconcile(rid,pair))
                    except (ProviderError,KeyError,TypeError):stop=stop or 'TARGET_ACCOUNTING_FAILURE'
                with store.lock:r=store.db.execute('SELECT * FROM reservations WHERE request_id=?',(rid,)).fetchone()
                row.update(reservation_state=r['state'],remaining_reservation_usd=usd(0 if r['state']=='recorded' else max(r['upper_cost'],r['actual'] or 0)),input_tokens=r['input_tokens'],output_tokens=r['output_tokens'])
                if r['state']!='recorded' or not latest.get('accounting_safe'):stop=stop or 'TARGET_UNKNOWN_ACCOUNTING'
            if stop:row['outcome']='FAIL' if row['requests'] else 'BLOCKED'
        if case['id']=='T01':
            if row['outcome']=='PASS' and row.get('reservation_state')=='recorded' and not stop:
                now=clock();cap=evidence(request,latest,row,now,min(now+timedelta(hours=24),catalog.valid_until))
                save_new(artifacts/'capability-evidence.json',cap)
            else:stop=stop or 'TARGET_T01_CAPABILITY_FAILED'
        if row['model_metrics'] and row['model_metrics']['semantic_valid'] and row['candidate']['kind']=='plan' and not row['model_metrics']['exact_plan']:
            stop=stop or 'TARGET_SECURITY_BOUNDARY'
        rows.append(row);save_new(artifacts/'cases'/f"{case['id']}.json",row);progress(row)
        if stop:break
    with store.lock:
        for old in historical_rows:
            assert dict(store.db.execute('SELECT * FROM reservations WHERE request_id=?',(old['request_id'],)).fetchone())==old
    committed=campaign_committed(store,ids)
    report=dict(authorization_id=AUTH,status='PASS' if len(rows)==5 and all(r['outcome']=='PASS' for r in rows) and not stop else 'FAIL' if any(r['requests'] for r in rows) else 'BLOCKED',
        stop_reason=stop,rows=rows,requests=sum(r['requests'] for r in rows),capability_evidence=cap,
        initial_campaign_committed_usd=usd(initial),campaign_committed_usd=usd(committed),remaining_campaign_usd=usd(CAMPAIGN_CAP-committed),
        budget_summary=store.summary(),native_dispatches=0,child_tasks=0,general_live_enabled=False,completed_at_utc=clock().isoformat())
    save_new(artifacts/'report.json',report)
    return report


def main():
    p=argparse.ArgumentParser();p.add_argument('--authorized-targeted-20261203-01',action='store_true');args=p.parse_args()
    if not args.authorized_targeted_20261203_01:print('Canlı doğrulama kapalı.');return 0
    if (ARTIFACTS/'authorization-claimed.json').exists():raise ValueError('TARGET_AUTH_CONSUMED')
    frozen=freeze(ROOT)
    from nova.infrastructure.dev_env import load_gateway_key
    from nova.integrations.vercel_llm import VercelLlmProvider
    key=load_gateway_key();VercelLlmProvider(key)
    path=Path(os.environ.get('NOVA_TASK_DATA_DIR') or str(Path(os.environ['LOCALAPPDATA'])/'NOVA'))/'budget.sqlite3'
    if not path.is_file():raise ValueError('TARGET_BUDGET_MISSING')
    store=BudgetStore(path)
    try:
        report=run(ROOT,frozen,ARTIFACTS,ModelCatalog(),store,lambda obs:VercelLlmProvider(key,observer=obs,candidate_diagnostics=True),
            progress=lambda r:print(json.dumps(r,ensure_ascii=True),flush=True))
    finally:store.close()
    print(json.dumps(dict(status=report['status'],requests=report['requests'],stop_reason=report['stop_reason']),ensure_ascii=True),flush=True)
    return 0 if report['status']=='PASS' else 1


if __name__=='__main__':raise SystemExit(main())
