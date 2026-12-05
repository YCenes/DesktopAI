"""Default-off developer entry. One fixed approval; never a general live-eval switch."""
import argparse
import json
import hashlib
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'apps/backend/src'))
from nova.application.capability_probe import run_probe,AUTHORIZATION_ID,NEW_AUTHORIZATION_ID,ATTEMPT04_AUTHORIZATION_ID,ATTEMPT05_AUTHORIZATION_ID
from nova.infrastructure.model_catalog import ModelCatalog
from nova.infrastructure.budget_store import BudgetStore

ROOT=Path(__file__).resolve().parents[1]
ARTIFACTS=ROOT/'.nova-smoke'/'agent-b-single-capability-probe-20261202'

def main(argv=None):
    p=argparse.ArgumentParser(description='Yalnız onaylı tek Mistral planner probe; varsayılan ağ çağrısı yok.')
    group=p.add_mutually_exclusive_group()
    group.add_argument('--authorized-single-probe',action='store_true')
    group.add_argument('--new-authorized-attempt03',action='store_true')
    group.add_argument('--new-authorized-attempt04',action='store_true')
    group.add_argument('--new-authorized-attempt05',action='store_true')
    args=p.parse_args(argv)
    if not (args.authorized_single_probe or args.new_authorized_attempt03 or args.new_authorized_attempt04 or args.new_authorized_attempt05):
        print('Probe kapalı. Ayrı açık kullanıcı yetkisi gerekir; evaluation ve native execution yok.');return 0
    artifacts=ARTIFACTS.with_name(ARTIFACTS.name+'-attempt03') if args.new_authorized_attempt03 else ARTIFACTS
    authorization_id=NEW_AUTHORIZATION_ID if args.new_authorized_attempt03 else AUTHORIZATION_ID
    if args.new_authorized_attempt04:
        artifacts=ARTIFACTS.with_name(ARTIFACTS.name+'-attempt04')
        authorization_id=ATTEMPT04_AUTHORIZATION_ID
    if args.new_authorized_attempt05:
        artifacts=ARTIFACTS.with_name(ARTIFACTS.name+'-attempt05')
        authorization_id=ATTEMPT05_AUTHORIZATION_ID
    report_path=artifacts/'report.json'
    if report_path.exists():
        print('Bu tek probe denemesi zaten kaydedildi; tekrar veya retry yapılmadı.');return 1
    directory=Path(os.environ.get('NOVA_TASK_DATA_DIR') or str(Path(os.environ['LOCALAPPDATA'])/'NOVA'))
    budget_path=directory/'budget.sqlite3'
    if not budget_path.is_file():
        print('Production bütçe kaydı yok; oluşturulmadı, çağrı yapılmadı.');return 1
    def factory(observer):
        from nova.infrastructure.dev_env import load_gateway_key
        from nova.integrations.vercel_llm import VercelLlmProvider
        return VercelLlmProvider(load_gateway_key(),observer=observer,candidate_diagnostics=True)
    store=BudgetStore(budget_path)
    try:report=run_probe(ModelCatalog(),store,artifacts/'authorization-claimed.json',factory,authorization_id=authorization_id)
    finally:store.close()
    if report['error_code']=='REQUEST_REPLAY':
        print('Tek probe yetkisi kullanılmış, başka çağıran tarafından alınmış veya süresi dolmuş; mevcut rapor değiştirilmedi.');return 1
    report['source_sha256']={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in (
        'apps/backend/src/nova/application/planning_request.py',
        'apps/backend/src/nova/application/capability_probe.py',
        'apps/backend/src/nova/integrations/vercel_llm.py',
        'apps/backend/src/nova/integrations/gateway_usage.py',
        'apps/backend/src/nova/domain/planner_diagnostics.py')}
    artifacts.mkdir(parents=True,exist_ok=True)
    with report_path.open('x',encoding='utf-8') as f:json.dump(report,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(report,ensure_ascii=True,indent=2)) # only sanitized fixed/numeric metadata
    return 0 if report['status']=='PASS' else 1

if __name__=='__main__':raise SystemExit(main())
