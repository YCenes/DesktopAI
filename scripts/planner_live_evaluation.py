"""Default-off, fixed frozen dataset evaluation. Never submits a native plan."""
import argparse
import json
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'apps/backend/src'))
from nova.infrastructure.planner_live_evaluation import freeze,run_campaign,save_new,prepare_continuation,SOURCE_FILES,sha
from nova.infrastructure.budget_store import BudgetStore,estimate,usd
from nova.infrastructure.model_catalog import ModelCatalog
from nova.infrastructure.evaluation_pacing import RequestPacer

ROOT=Path(__file__).resolve().parents[1]
ARTIFACTS=ROOT/'.nova-smoke/agent-b-live-evaluation-20261202-v1'


def main(argv=None):
    p=argparse.ArgumentParser()
    group=p.add_mutually_exclusive_group()
    group.add_argument('--authorized-live-evaluation-20261202',action='store_true')
    group.add_argument('--prepare-continuation',action='store_true')
    group.add_argument('--authorized-continuation-01',action='store_true')
    p.add_argument('--minimum-interval-seconds',type=float,default=20)
    p.add_argument('--documented-retry-after-seconds',type=float,default=0)
    args=p.parse_args(argv)
    RequestPacer(args.minimum_interval_seconds,args.documented_retry_after_seconds)
    if args.prepare_continuation:
        from nova.application.planning_request import build_request
        from nova.application.tools import ToolRegistry
        scope=prepare_continuation(ROOT);catalog=ModelCatalog();estimates={}
        for case in scope['cases']:
            estimates[case['id']]=estimate(build_request(catalog.get('mistral/mistral-small'),case['goal'],ToolRegistry(object())))
        preparation=dict(scope=scope,pacing=dict(minimum_interval_seconds=args.minimum_interval_seconds,documented_retry_after_seconds=args.documented_retry_after_seconds),
            estimated_reservations_usd={k:usd(v) for k,v in estimates.items()},estimated_total_usd=usd(sum(estimates.values())),
            source_sha256={name:sha(ROOT/name) for name in SOURCE_FILES},inference_authorized=False,requests_sent=0)
        save_new(ROOT/'docs/AGENT_ORCHESTRATION_B_LIVE_CONTINUATION_01.json',preparation)
        print(json.dumps(preparation,ensure_ascii=True,indent=2));return 0
    if not (args.authorized_live_evaluation_20261202 or args.authorized_continuation_01):
        print('Canlı değerlendirme kapalı; ayrı açık harcama yetkisi gerekir.');return 0
    artifacts=ROOT/'.nova-smoke/agent-b-live-evaluation-20261202-continuation01' if args.authorized_continuation_01 else ARTIFACTS
    if (artifacts/'authorization-claimed.json').exists():
        print('Bu değerlendirme yetkisi tüketilmiş; tekrar/resume yapılmadı.');return 1
    dataset=ROOT/'docs/AGENT_ORCHESTRATION_B_LIVE_EVALUATION_PROPOSED.json'
    cap=ROOT/'.nova-smoke/agent-b-single-capability-probe-20261202-attempt05/report.json'
    historical=[ROOT/('.nova-smoke/agent-b-single-capability-probe-20261202'+suffix)/'report.json' for suffix in ('','-attempt02','-attempt03','-attempt04','-attempt05')]
    continuation=None
    minimum=args.minimum_interval_seconds;documented=args.documented_retry_after_seconds
    if args.authorized_continuation_01:
        prepared=json.loads((ROOT/'docs/AGENT_ORCHESTRATION_B_LIVE_CONTINUATION_01.json').read_text(encoding='utf-8'))
        if any(sha(ROOT/name)!=value for name,value in prepared['source_sha256'].items()):raise RuntimeError('Hazırlanan kaynaklar değişmiş; devam kapsamını yeniden inceleyin.')
        continuation=prepared['scope']
        minimum=max(minimum,prepared['pacing']['minimum_interval_seconds'])
        documented=max(documented,prepared['pacing']['documented_retry_after_seconds'])
    frozen=freeze(ROOT,dataset,cap,historical,continuation=continuation,minimum_interval_seconds=minimum,documented_retry_after_seconds=documented)
    # Credentials stay only in memory; no new provider or automatic configuration.
    from nova.infrastructure.dev_env import load_gateway_key
    from nova.integrations.vercel_llm import VercelLlmProvider
    key=load_gateway_key();VercelLlmProvider(key)
    path=Path(os.environ.get('NOVA_TASK_DATA_DIR') or str(Path(os.environ['LOCALAPPDATA'])/'NOVA'))/'budget.sqlite3'
    if not path.is_file():raise RuntimeError('Production bütçe kaydı bulunamadı.')
    store=BudgetStore(path)
    try:
        result=run_campaign(ROOT,frozen,artifacts,ModelCatalog(),store,
            lambda observer:VercelLlmProvider(key,observer=observer,candidate_diagnostics=True),
            progress=lambda row:print(json.dumps(row,ensure_ascii=True),flush=True),continuation_authorized=args.authorized_continuation_01)
    finally:store.close()
    save_new(artifacts/'report.json',result)
    print(json.dumps(result['metrics'],ensure_ascii=True,indent=2),flush=True)
    print('stop_reason='+str(result['stop_reason']),flush=True)
    return 1 if result['stop_reason'] else 0


if __name__=='__main__':raise SystemExit(main())
