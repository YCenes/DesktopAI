"""Yalnız tanılama capture child'ı için sabit bootstrap."""
from pathlib import Path
import sys
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/'apps/backend/src'),str(root/'.venv/Lib/site-packages')]
if __name__=='__main__':
    from nova.integrations.capture_worker import main
    main()
