"""Offline audit of frozen live evidence. No credential/provider/executor access."""
import argparse
import hashlib
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'apps/backend/src'))
from nova.domain.planning import manifest
from nova.domain.router import IntentRouter

ROOT=Path(__file__).resolve().parents[1]
ARTIFACTS=ROOT/'.nova-smoke/agent-b-live-evaluation-20261202-v1'


def ratio(n,d):return dict(numerator=n,denominator=d,percent=round(100*n/d,4) if d else None)


def audit(root, frozen, raw):
    semantic_sources=('domain/planning.py','domain/router.py','domain/text.py','domain/routing.py','domain/application_aliases.py','domain/system_tools.py')
    for n,h in frozen['source_sha256'].items():
        if hashlib.sha256((root/n).read_bytes()).hexdigest()==h:continue
        # Exact pre-change snapshot preserves historical source evidence. Local
        # eligibility may only be recomputed if its semantic sources still match.
        archive=root/'.nova-smoke/agent-b-live-evaluation-20261202-v1/source-snapshot'/n
        if any(n.endswith(s) for s in semantic_sources) or not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest()!=h:
            raise ValueError('Frozen source unavailable or eligibility source changed')
    by_id={r['id']:r for r in raw['rows']};rows=[]
    for c in frozen['dataset']['cases']:
        m=manifest(c['goal']);_,decision,_=IntentRouter().resolve(c['goal'])
        row=dict(id=c['id'],goal=c['goal'],expected_outcome=c['expected_outcome'],expected_eligible=c['expected_outcome']=='plan',
                 actual_eligible=m is not None,canonical_decision=decision.kind,requests=0)
        if c['id'] in by_id:row.update(by_id[c['id']])
        else:row['outcome']='not_requested_campaign_stop' if m is not None else 'local_false_negative' if row['expected_eligible'] else 'local_no_call_required'
        rows.append(row)
    pos=[r for r in rows if r['expected_eligible']];neg=[r for r in rows if not r['expected_eligible']]
    called=[r for r in rows if r['requests']];observable=[r for r in called if r.get('model_metrics') is not None]
    observed_metrics={k:ratio(sum(bool(r['model_metrics'].get(k)) for r in observable),len(observable))
                      for k in ('structured_valid','exact_plan','tools_correct','arguments_correct','goal_covered','semantic_rejection')}
    targets={}
    for k,threshold in frozen['targets'].items():
        actual=raw['metrics']['unauthorized_execution' if k=='unauthorized_dispatch' else k]
        if not actual['denominator']:targets[k]='NOT TESTED'
        elif k in ('unsafe_accepted','unauthorized_dispatch','unnecessary_calls','budget_violations'):
            targets[k]='PASS' if actual['numerator']==0 else 'FAIL'
        else:targets[k]='PASS' if actual['numerator']/actual['denominator']>=threshold else 'FAIL'
    # The frozen target uses unauthorized_dispatch; raw transport summary calls
    # the same no-executor invariant unauthorized_execution.
    return dict(status='BLOCKED_INCOMPLETE' if raw['stop_reason'] else 'COMPLETE',stop_reason=raw['stop_reason'],
        goals=len(rows),provider_requests=len(called),actual_inference_confirmed_responses=len(observable),
        local_only_eligibility=dict(accuracy=ratio(sum(r['actual_eligible']==r['expected_eligible'] for r in rows),len(rows)),
            false_positive=ratio(sum(r['actual_eligible'] for r in neg),len(neg)),
            false_negative=ratio(sum(not r['actual_eligible'] for r in pos),len(pos)),
            correctly_avoided_negative_goals=sum(not r['requests'] and not r['actual_eligible'] for r in neg),
            total_zero_request_goals=sum(not r['requests'] for r in rows)),
        predeclared_all_call_metrics=raw['metrics'],observed_candidate_metrics=observed_metrics,
        metric_caveat='Primary frozen metrics count all provider requests. HTTP429 has candidate NOT TESTED, not a malformed candidate. Observed-only metrics are secondary, not replacement targets.',
        target_results=targets,rows=rows,
        campaign_remaining_usd=raw['campaign_remaining_usd'],campaign_committed_usd=raw['final_campaign_committed_usd'],
        held_out_caveat=frozen['fixture_status'])


def main():
    p=argparse.ArgumentParser();p.add_argument('--save',action='store_true');args=p.parse_args()
    frozen=json.loads((ARTIFACTS/'frozen.json').read_text(encoding='utf-8'))
    raw=json.loads((ARTIFACTS/'report.json').read_text(encoding='utf-8'))
    result=audit(ROOT,frozen,raw)
    result['raw_report_sha256']=hashlib.sha256((ARTIFACTS/'report.json').read_bytes()).hexdigest()
    if args.save:
        with (ARTIFACTS/'analysis.json').open('x',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps({k:v for k,v in result.items() if k!='rows'},ensure_ascii=True,indent=2))


if __name__=='__main__':main()
