"""M5 kullanıcı/dev tetiklemeli mikrofon-free profiler. --run olmadan worker/model açmaz."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/backend/src'))
from nova.integrations.kws_offline_profile import SCENARIOS,validate_config
from nova.integrations.wake_poc import production_closed,REGISTRY,MODEL
from nova.infrastructure.windows_memory import snapshot


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',action='store_true');parser.add_argument('--scenario',choices=SCENARIOS,default='baseline')
    parser.add_argument('--seconds',type=int,default=30);parser.add_argument('--chunks',type=int,default=10000)
    parser.add_argument('--detail',action='store_true')
    parser.add_argument('--cycles',action='store_true',help='İsteğe bağlı Windows current-thread raw cycle ölçümü')
    parser.add_argument('--timeline-events',type=int,default=0,help='0 kapalı; en fazla256 numeric event')
    parser.add_argument('--outlier-ms',type=int,default=80)
    parser.add_argument('--outlier-windows',type=int,default=4)
    parser.add_argument('--delay-ms',type=int,default=331,help='Yalnız synthetic delay senaryosu;0–500ms')
    args=parser.parse_args();config=dict(scenario=args.scenario,seconds=args.seconds,chunks=args.chunks,detail=args.detail,
        timeline_events=args.timeline_events,outlier_ms=args.outlier_ms,outlier_windows=args.outlier_windows,delay_ms=args.delay_ms,cycles=args.cycles)
    validate_config(config)
    if not args.run:print('Kapalı. --run gerçek yerel model ve sentetik RAM PCM profilini başlatır; mikrofon/speaker açmaz.');return 0
    memory=snapshot()
    if not production_closed() or not memory['valid'] or memory['available_mib']<384:
        print('Profil başlamadı: CAN kapalı, geçerli sayaç ve en az384MiB available gerekir.');return 2
    files=[ROOT/'scripts/kws_offline_profile.py',ROOT/'scripts/kws_offline_worker.py']+list((ROOT/'apps/backend/src/nova/integrations').glob('kws_*profile.py'))
    files += [ROOT/'apps/backend/src/nova/integrations'/n for n in ('wake_poc.py','wake_listener_worker.py','kws_audio_diagnostics.py')]
    files += [ROOT/'apps/backend/src/nova/integrations/kws_profile_timeline.py']
    files += [ROOT/'apps/backend/src/nova/integrations/kws_profile_cycles.py']
    hashes={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    env={k:os.environ[k] for k in ('SystemRoot','WINDIR','TEMP','TMP') if k in os.environ}
    env.update(PATH=str(Path(env.get('SystemRoot',r'C:\Windows'))/'System32') if sys.platform=='win32' else '/usr/bin:/bin',
        OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',HF_HUB_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
    # Yalnız control metadata:7startup/progress+8probe+1result. PCM queue hâlâ8.
    started=time.monotonic();messages=queue.Queue(maxsize=16);ack=threading.Event();protocol_error=threading.Event()
    process=subprocess.Popen([getattr(sys,'_base_executable',sys.executable),'-I','-S','-u',str(ROOT/'scripts/kws_offline_worker.py')],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=ROOT,env=env,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
    def read():
        try:
            while line:=process.stdout.readline(524289):
                if len(line)>524288 or not line.endswith(b'\n'):raise ValueError()
                item=json.loads(line)
                if item.get('event')=='shutdown_ready':ack.set()
                elif item.get('event')!='released':messages.put_nowait(item)
        except Exception:protocol_error.set()
    def drain():
        while process.stderr.read(1024):pass  # Driver/SDK/traceback metni saklanmaz/çıktılanmaz.
    readers=[threading.Thread(target=f,daemon=True) for f in (read,drain)]
    for t in readers:t.start()
    process.stdin.write(json.dumps(config).encode()+b'\n');process.stdin.flush()
    result=None;abort=None;forced=False;last_guard=0.;stage=None;last_probe=started;probes=[]
    try:
        while time.monotonic()-started<args.seconds+30:
            try:item=messages.get(timeout=.1)
            except queue.Empty:
                if process.poll() is not None or protocol_error.is_set():break
            else:
                if item.get('event')=='result':result=item['result'];break
                if item.get('event')=='error':abort='WORKER_ERROR';break
                if item.get('event')=='probe':
                    probes.append(item['frames']);probes=probes[-8:];print('Offline bekleme: '+str(item['frames']),flush=True)
                if item.get('event')=='progress':
                    stage=item['stage']
                    if stage not in ('model_loading','model_ready','profiling','fixture_ready','model_released','first_feed','first_feed_done'):raise ValueError('Geçersiz stage')
                    print('Offline profil: '+stage+'; worker PID='+str(process.pid),flush=True)
            if time.monotonic()-last_probe>5:
                last_probe=time.monotonic();process.stdin.write(b'probe\n');process.stdin.flush()
            if time.monotonic()-last_guard>1:
                last_guard=time.monotonic();now=snapshot()
                if not production_closed() or not now['valid'] or now['available_mib']<192:
                    abort='HOST_OR_RESOURCE_CHANGED';break
        else:abort='PROFILE_TIMEOUT'
    except KeyboardInterrupt:abort='USER_CANCELLED'
    except (ValueError,OSError,RuntimeError):abort='TRANSPORT_FAILED'
    finally:
        # EOF before wait: worker reader daemon buffered-stdin teardown yarışını önler.
        try:process.stdin.close()
        except (OSError,ValueError):protocol_error.set()
        try:process.wait(timeout=6)
        except subprocess.TimeoutExpired:
            forced=True
            try:process.kill();process.wait(timeout=3)
            except (OSError,subprocess.TimeoutExpired):protocol_error.set()
        for t in readers:t.join(1)
        if all(not t.is_alive() for t in readers):
            process.stdout.close();process.stderr.close()
    cleanup=dict(exit_code=process.returncode,shutdown_ack=ack.is_set(),forced=forced,
        readers_stopped=all(not t.is_alive() for t in readers),protocol_error=protocol_error.is_set())
    cleanup['successful']=cleanup['exit_code']==0 and cleanup['shutdown_ack'] and not forced and cleanup['readers_stopped'] and not cleanup['protocol_error']
    while not messages.empty():
        item=messages.get_nowait()
        if item.get('event')=='result' and result is None:result=item['result']
    hashes_after={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    if hashes!=hashes_after:abort=abort or 'SOURCE_CHANGED_DURING_RUN'
    target=ROOT/'.nova-smoke/phase07b-m5'/(datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:8]);target.mkdir(parents=True)
    report=dict(config=config,result=result,cleanup=cleanup,abort=abort,last_stage=stage,wait_probes=probes,duration_seconds=time.monotonic()-started,
        model_hashes={n:v['sha256'] for n,v in REGISTRY['files'].items()},source_hashes=hashes,source_unchanged=hashes==hashes_after,
        hardware_capture=False,cloud_requests=False,production_defaults_changed=False)
    (target/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf-8')
    print(json.dumps(dict(report=str(target/'report.json'),status=result.get('status') if result else None,cleanup=cleanup,abort=abort)),flush=True)
    return 0 if result and result['status']=='complete' and cleanup['successful'] and not abort else 1


if __name__=='__main__':sys.exit(main())
