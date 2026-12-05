"""Fixed dev-only bootstrap; normal worker schema/defaults remain separate."""
import os
from pathlib import Path
import sys

root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/'.nova-smoke/phase07b1/deps'),str(root/'apps/backend/src'),str(root/'.venv/Lib/site-packages')]
if __name__=='__main__':
    if os.environ.get('NOVA_KWS_NATIVE_DIAGNOSTIC_CHILD')!='1':raise SystemExit(2)
    from nova.integrations.wake_listener_worker import main
    main(allow_diagnostic=True)
