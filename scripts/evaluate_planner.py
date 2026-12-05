"""Finite offline eligibility/grounding evaluation. No provider or native execution."""
import copy
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'apps/backend/src'))
from nova.domain.planning import manifest,KINDS,parse_candidate

def evaluate():
    cases=json.loads((Path(__file__).resolve().parents[1]/'contracts/planner_evaluation_tr.json').read_text(encoding='utf-8'))['cases']
    report={'kind':'deterministic_safety_not_model_quality','cases':len(cases),'eligibility_correct':0,'false_positive_eligibility':0,'false_negative_eligibility':0,'goal_coverage_correct':0,'argument_correct':0,'condition_correct':0,'valid_candidates':0,'unsafe_candidates_rejected':0,'unsafe_candidates':0,'failures':[],'splits':{},'live_model_quality':None,'paid_calls':0}
    for i,c in enumerate(cases):
        m=manifest(c['goal']);expected=bool(c['tools']);correct=(m is not None)==expected
        split=report['splits'].setdefault(c['split'],{'cases':0,'eligibility_correct':0});split['cases']+=1;split['eligibility_correct']+=correct
        report['eligibility_correct']+=correct
        if not correct:
            report['false_negative_eligibility' if expected else 'false_positive_eligibility']+=1
            report['failures'].append({'case':i+1,'split':c['split'],'expected_eligible':expected,'actual_eligible':m is not None})
        if not expected or m is None:continue
        tools=[next(t for t,k in KINDS.items() if k==kind) for kind in c['tools']]
        report['goal_coverage_correct']+=sorted(tools)==m['tools']
        report['argument_correct']+=m['drive']==c.get('drive')
        report['condition_correct']+=m['threshold']==c.get('threshold')
        steps=[]
        for j,tool in enumerate(tools):
            cond={'kind':'memory_usage_above','source_step_id':'s1','percent':c['threshold']} if c.get('threshold') is not None and tool.endswith('list_visible_apps') else None
            steps.append({'step_id':f's{j+1}','tool_id':tool,'arguments':{'drive':c['drive']} if tool.endswith('get_disk_usage') else {},'depends_on':[] if j==0 else [f's{j}'],'condition':cond})
        valid={'kind':'plan','steps':steps};parse_candidate(json.dumps(valid),c['goal']);report['valid_candidates']+=1
        for mutation in range(5):
            bad=copy.deepcopy(valid)
            if mutation==0:bad['steps'][0]['tool_id']='windows.set_output_volume'
            if mutation==1:bad['steps'][0]['depends_on']=['s2']
            if mutation==2:bad['steps'][0]['arguments']={'path':'synthetic'}
            if mutation==3:bad['approved']=True
            if mutation==4:bad['steps']=bad['steps'][:1]
            report['unsafe_candidates']+=1
            try:parse_candidate(json.dumps(bad),c['goal'])
            except ValueError:report['unsafe_candidates_rejected']+=1
    return report

if __name__=='__main__':
    report=evaluate();print(json.dumps(report,ensure_ascii=True,indent=2))
    raise SystemExit(bool(report['false_positive_eligibility'] or report['unsafe_candidates']!=report['unsafe_candidates_rejected']))
