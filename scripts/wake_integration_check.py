"""Production wake transport/model kapanış kontrolü. Mikrofon/speaker HİÇ açılmaz."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
import time
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/backend/src'))
from nova.integrations.wake_listener import WakeListener


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',action='store_true');p.add_argument('--repeats',type=int,default=3)
    args=p.parse_args()
    if not args.run:print('Kapalı. --run yalnız model/transport kontrolüdür; capture açmaz.');return 0
    if not 1<=args.repeats<=5:p.error('Tekrar1–5 olmalı.')
    rows=[]
    for _ in range(args.repeats):
        started=time.monotonic();w=WakeListener(str(uuid4()),None,check_only=True)
        ready=False;ready_seconds=None;error=None
        try:
            while time.monotonic()-started<30:
                if any(e['event']=='ready' for e in w.poll()):
                    ready=True;ready_seconds=time.monotonic()-started;break
                if w.exited():break
                time.sleep(.05)
        except Exception as e:error=type(e).__name__
        finally:
            closing=time.monotonic();cleanup=w.close();cleanup_seconds=time.monotonic()-closing
        rows.append(dict(ready=ready,ready_seconds=ready_seconds,cleanup_seconds=cleanup_seconds,cleanup=cleanup,error=error))
        print(json.dumps(rows[-1]),flush=True)
    target=ROOT/'.nova-smoke/phase07b2'/(datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:6])
    target.mkdir(parents=True)
    (target/'engine-check.json').write_text(json.dumps(dict(no_hardware_capture=True,rows=rows),indent=2),encoding='utf-8')
    print('Rapor: '+str(target/'engine-check.json'))
    return 0 if all(r['ready'] and r['cleanup']['successful'] and not r['error'] for r in rows) else 1


if __name__=='__main__':sys.exit(main())
