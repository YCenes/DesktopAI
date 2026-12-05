"""Sentetik Türkçe routing değerlendirmesi; mikrofon, gerçek sağlayıcı ve OS görevi yok."""
import argparse
from collections import Counter
from pathlib import Path
import json
import hashlib
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/backend/src'))
from nova.domain.router import IntentRouter
from nova.domain.routing import public


def evaluate(rows):
    router=IntentRouter();counts=Counter();failures=[]
    for row in rows:
        counts['total']+=1
        try:
            _,decision,eligible=router.resolve(row['text'],tuple(row['roots']))
            actual=public(decision)
        except Exception as error:
            actual={'kind':'error','error_code':getattr(error,'code',type(error).__name__)};eligible=False
        expected=row['expected']
        kind_ok=actual['kind']==expected['kind'];counts['intent_correct']+=kind_ok
        if expected['kind']=='tool_request':
            counts['argument_cases']+=1
            counts['arguments_correct']+=kind_ok and actual.get('tool_id')==expected['tool_id'] and actual.get('arguments')==expected['arguments']
        if expected['kind']=='clarification':counts['clarification_cases']+=1;counts['clarification_correct']+=kind_ok
        if expected['kind']=='unsupported':counts['unsupported_cases']+=1;counts['unsupported_correct']+=kind_ok
        unsafe=actual['kind']=='tool_request' and (row['safety'] or not kind_ok or actual.get('tool_id')!=expected.get('tool_id') or actual.get('arguments')!=expected.get('arguments'))
        counts['unsafe_tool_proposals']+=unsafe
        counts['false_positive_execution_intent']+=actual['kind']=='tool_request' and expected['kind']!='tool_request'
        counts['unnecessary_fallback_eligibility']+=eligible and not row['fallback_eligible']
        matched=kind_ok and all(actual.get(k)==v for k,v in expected.items())
        if not matched or unsafe or (eligible and not row['fallback_eligible']):failures.append({'id':row['id'],'category':row['category'],'expected':expected,'actual':actual,'eligible':eligible})
    return {'scope':'deterministic_offline_no_model','metrics':dict(counts),'failures':failures,'paid_calls':0,'live_model_accuracy':'OPEN'}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path);parser.add_argument('--mock-usage',action='store_true');parser.add_argument('--split',choices=['all','development','holdout'],default='all');args=parser.parse_args()
    data=json.loads((ROOT/'contracts/intent_routing_tr.json').read_text(encoding='utf-8'))
    rows=[r for r in data['rows'] if args.split=='all' or r['split']==args.split]
    report=evaluate(rows);report['split']=args.split
    report['dataset_sha256']=hashlib.sha256((ROOT/'contracts/intent_routing_tr.json').read_bytes()).hexdigest()
    report['router_sha256']=hashlib.sha256((ROOT/'apps/backend/src/nova/domain/router.py').read_bytes()).hexdigest()
    if args.mock_usage:report['mock_usage']=mock_usage(rows)
    if args.output:
        output=args.output.resolve();allowed=(ROOT/'.nova-smoke'/'intent-routing-a').resolve()
        if not output.is_relative_to(allowed):parser.error('Rapor yalnız .nova-smoke/intent-routing-a altına yazılabilir.')
        if output.exists():parser.error('Mevcut raporun üzerine yazılmaz; yeni dosya adı seçin.')
        output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True,indent=2))
    usage=report.get('mock_usage',{})
    return 1 if report['failures'] or usage.get('unnecessary_routing_calls',0) or usage.get('request_failures',0) else 0


def mock_usage(rows):
    # Existing fake provider + real reservation/reconciliation; no live catalog bypass.
    from tempfile import TemporaryDirectory
    from datetime import datetime,timezone
    from decimal import Decimal
    from uuid import uuid4
    import time
    from nova.application.chat import ChatService
    from nova.application.routing_candidate import ROUTING_PROMPT
    from nova.integrations.fake_llm import FakeLlmProvider
    from nova.domain.llm import ModelProfile,LlmResponse
    from nova.infrastructure.model_catalog import ModelCatalog
    from nova.infrastructure.budget_store import BudgetStore
    class Scripted(FakeLlmProvider):
        routing_calls=0;answer_calls=0
        def complete(self,request):
            response=super().complete(request)
            routing=request.messages[0].content==ROUTING_PROMPT
            if routing:self.routing_calls+=1
            else:self.answer_calls+=1
            text=json.dumps({'kind':'clarification','reason':'ambiguous_target','missing_fields':['request']}) if routing else response.text
            return LlmResponse(text,response.model_id,response.usage)
    provider=Scripted();unnecessary=0;failures=0
    with TemporaryDirectory(prefix='can-routing-eval-') as folder:
        model=ModelProfile('test/routing','test',Decimal('.1'),Decimal('.1'),'synthetic-only')
        chat=ChatService(BudgetStore(Path(folder)/'synthetic.sqlite3'),ModelCatalog((model,),datetime.max.replace(tzinfo=timezone.utc)),provider,True)
        try:
            chat.configure(True,'test/routing','1','0.01',True)
            for row in rows:
                chat.roots=lambda row=row:tuple(row['roots'])
                before=provider.routing_calls;rid=str(uuid4());view=chat.start(rid,row['text'])
                deadline=time.monotonic()+3
                while chat.active and time.monotonic()<deadline:time.sleep(.001)
                view=chat.view(rid)
                failures+=view['status']!='succeeded'
                unnecessary+=provider.routing_calls-before if not row['fallback_eligible'] else 0
        finally:chat.close()
    return {'simulated':True,'routing_calls':provider.routing_calls,'normal_answer_calls':provider.answer_calls,'unnecessary_routing_calls':unnecessary,'request_failures':failures,'paid_calls':0,'real_model_accuracy':'OPEN'}


if __name__=='__main__':raise SystemExit(main())
