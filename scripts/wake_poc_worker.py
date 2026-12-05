"""Sabit POC child bootstrap; -I -S ve allowlisted env ile başlatılır."""
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / '.nova-smoke/phase07b1/deps'),
               str(root / 'apps/backend/src'), str(root / '.venv/Lib/site-packages')]

if __name__ == '__main__':
    from nova.integrations.wake_poc_worker import main
    main()
