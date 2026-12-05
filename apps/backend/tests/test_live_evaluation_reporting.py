"""Offline synthetic stopped-campaign denominator audit; no provider calls."""
import importlib.util
from nova.infrastructure.planner_live_evaluation import summarize
from test_planner_live_evaluation import ROOT,frozen


def test_rate_limit_not_mislabeled_as_bad_candidate_or_removed_from_primary_metric():
    spec=importlib.util.spec_from_file_location('offline_eval_report',ROOT/'scripts/summarize_planner_live_evaluation.py')
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    f=frozen();rows=[]
    for i in range(6):
        mm=dict(structured_valid=True,exact_plan=True,tools_correct=True,arguments_correct=True,goal_covered=True,semantic_rejection=False,
                missing_operations=[],unexpected_tools=[],semantic_valid=True,candidate={'kind':'plan'}) if i<5 else None
        rows.append(dict(id=f'L{i+1:02}',requests=1,expected_eligible=True,actual_eligible=True,model_metrics=mm,
            outcome='model_plan_pass' if i<5 else 'provider_failure',error_code=None if i<5 else 'PROVIDER_RATE_LIMIT'))
    raw=dict(rows=rows,metrics=summarize(rows),stop_reason='PROVIDER_RATE_LIMIT',campaign_remaining_usd='.04',final_campaign_committed_usd='.01')
    out=mod.audit(ROOT,f,raw)
    assert out['goals']==20 and out['provider_requests']==6 and out['actual_inference_confirmed_responses']==5
    assert out['observed_candidate_metrics']['structured_valid']['percent']==100
    assert out['predeclared_all_call_metrics']['structured_valid']['denominator']==6
    assert out['target_results']['structured_valid']=='FAIL' and out['target_results']['condition_correct']=='NOT TESTED'
    # Fresh synthetic fixture uses today's local policy; immutable original
    # analysis.json remains 18/20 and is never regenerated here.
    assert out['local_only_eligibility']['accuracy']['numerator']==20
    assert out['local_only_eligibility']['correctly_avoided_negative_goals']==9
