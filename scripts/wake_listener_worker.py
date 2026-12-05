"""Sabit yerel wake child bootstrap; sır veya kullanıcı site-packages'ı yüklemez."""
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root/'.nova-smoke/phase07b1/deps'), str(root/'apps/backend/src'),
               str(root/'.venv/Lib/site-packages')]
if __name__ == '__main__':
    from nova.integrations.wake_listener_worker import main
    main()
