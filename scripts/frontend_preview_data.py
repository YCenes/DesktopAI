"""Generate synthetic, real API-contract fixtures for the isolated UI preview."""
import json
import sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'apps/backend/tests'))
sys.path.insert(0,str(root/'apps/backend/src'))
from plan_contract_fixture import fixture
target=root/'apps/desktop/dev/fixtures.json'
target.parent.mkdir(parents=True,exist_ok=True)
target.write_text(json.dumps(fixture(),ensure_ascii=True),encoding='utf-8')
print('Synthetic API fixtures ready; no hardware or cloud calls.')
