"""M6: gerçek WakeListener/model/IPC kapanışı; check_only=True, cihaz açılmaz."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'apps/backend/src'))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run', action='store_true')
    p.add_argument('--repeats', type=int, default=2)
    args = p.parse_args(argv)
    if not 1 <= args.repeats <= 3:
        p.error('Tekrar 1–3 olmalı.')
    if not args.run:
        print('Kapalı. --run gerçek model/IPC kullanır; mikrofon veya speaker açmaz.')
        return 0
    import psutil
    from nova.integrations.wake_listener import WakeListener
    from nova.integrations.wake_poc import production_closed
    from nova.infrastructure.resource_journal import ResourceJournal
    if not production_closed() or psutil.virtual_memory().available / 1048576 < 384:
        print('CAN kapalı ve en az 384 MiB kullanılabilir RAM olmalı.')
        return 1
    sources = ['scripts/wake_cleanup_check.py', 'scripts/wake_listener_worker.py',
               'apps/backend/src/nova/integrations/wake_listener.py',
               'apps/backend/src/nova/integrations/wake_listener_worker.py',
               'apps/backend/src/nova/integrations/wake_poc.py', 'contracts/wake_poc_model.json']
    hashes = {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in sources}
    rows = []
    for repeat in range(args.repeats):
        for case in ('ready_stop', 'startup_stop'):
            if not production_closed() or psutil.virtual_memory().available / 1048576 < 384:
                print('Ön kontrol artık geçerli değil; yeniden deneme yapılmadı.')
                return 1
            journal = ResourceJournal()
            w = WakeListener(str(uuid4()), None, check_only=True, journal=journal)
            pid = w.process.pid
            created = None
            ready = False
            error = None
            begin = time.monotonic()
            try:
                created = psutil.Process(pid).create_time()
                if case == 'ready_stop':
                    while time.monotonic() - begin < 20:
                        events = w.poll()
                        if any(e['event'] == 'ready' for e in events):
                            ready = True
                            break
                        if w.exited(): break
                        w.ping()
                        time.sleep(.05)
                    if not ready: error = 'READY_NOT_CONFIRMED'
            except Exception:
                error = 'HARNESS_OBSERVATION_FAILED'
            finally:
                cleanup = w.close()
            # PID reuse is distinguished from the original worker still running.
            try:
                process = psutil.Process(pid)
                gone = created is not None and process.create_time() != created
            except psutil.NoSuchProcess:
                gone = True
            except psutil.Error:
                gone = None
            duplicate_same = w.close() is cleanup
            row = dict(case=case, repeat=repeat, pid=pid, created_at=created,
                       ready=ready, cleanup=cleanup, original_process_gone=gone,
                       readers_stopped=all(not t.is_alive() for t in w.readers),
                       duplicate_stop_same_result=duplicate_same,
                       duration_ms=(time.monotonic()-begin)*1000, error=error,
                       journal=journal.view())
            row['successful'] = bool(cleanup['successful'] and gone is True
                                     and row['readers_stopped'] and duplicate_same and not error)
            rows.append(row)
            print(json.dumps({k: row[k] for k in ('case','pid','ready','cleanup','original_process_gone','successful')}), flush=True)
            if not row['successful']: break  # No retries after a failure.
        if not rows[-1]['successful']: break
    unchanged = hashes == {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in sources}
    target = ROOT / '.nova-smoke/phase07b-m6' / (datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:8])
    target.mkdir(parents=True)
    report = dict(no_hardware_capture=True, actual_production_worker=True,
                  microphone_release_acceptance='NOT_TESTED', ownership_acceptance='UNIT_TEST_ONLY',
                  source_hashes=hashes, source_unchanged=unchanged, rows=rows)
    (target/'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('Rapor: '+str(target/'report.json'))
    return 0 if unchanged and len(rows) == args.repeats*2 and all(r['successful'] for r in rows) else 1


if __name__ == '__main__':
    sys.exit(main())
