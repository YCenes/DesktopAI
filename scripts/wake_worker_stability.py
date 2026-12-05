"""07B1 kontrollü shutdown tekrarları: mikrofon/speaker açılmaz."""
import argparse
from datetime import datetime,timezone
import gc
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.nova-smoke/phase07b1/deps'),str(ROOT/'apps/backend/src'),str(ROOT/'.venv/Lib/site-packages'),str(ROOT/'scripts')]


def child(case):
    import faulthandler
    faulthandler.enable()
    from nova.integrations.wake_poc import WakeEngine
    from nova.integrations.wake_poc_worker import disable_network
    disable_network()
    engine=WakeEngine()
    try:
        if case=='audio-import':
            import sounddevice  # Pa initialize/atexit; no query or stream.
        elif case=='stream-reset':
            import numpy as np
            for _ in range(30):
                engine.reset()
                for _ in range(50):engine.feed(np.zeros(320,np.float32))
        elif case=='fake-capture':
            import numpy as np
            import nova.integrations.wake_poc_worker as w
            w.production_closed=lambda:True  # yalnız fake device; fiziksel capture yolu yok.
            w.send=lambda value:None
            class Stream:
                samplerate=16000;channels=1
                def __init__(self,**kw):self.callback=kw['callback'];self.stop=threading.Event()
                def start(self):
                    def run():
                        while not self.stop.is_set():
                            self.callback(np.zeros(320,dtype='<i2').tobytes(),320,None,False)
                            self.stop.wait(.02)
                    self.thread=threading.Thread(target=run);self.thread.start()
                def abort(self):self.stop.set();self.thread.join(1)
                def close(self):
                    if self.thread.is_alive():raise RuntimeError('Fake callback thread kapanmadı')
            sd=SimpleNamespace(query_hostapis=lambda:[{'name':'fake'}],query_devices=lambda:[dict(name='synthetic',hostapi=0,max_input_channels=1,default_samplerate=16000)],
                default=SimpleNamespace(device=[0,0]),check_input_settings=lambda **kw:None,RawInputStream=Stream)
            for _ in range(20):w.capture(engine,sd,None,.05,'probe',queue.Queue())
        print(json.dumps(dict(case=case,phase='before_native_close')),flush=True)
    finally:
        engine.close();del engine;gc.collect()
        print(json.dumps(dict(case=case,phase='native_objects_released')),flush=True)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',action='store_true');p.add_argument('--repeats',type=int,default=3)
    p.add_argument('--child',choices=['engine','audio-import','stream-reset','fake-capture'])
    args=p.parse_args(argv)
    if args.child:return child(args.child)
    if not args.run:print('PLAN: --run mikrofon açmadan6 shutdown senaryosunu tekrarlar.');return 0
    if not 1<=args.repeats<=20:p.error('Tekrar1–20 olmalı.')
    from wake_word_poc import Worker,WakeConfig,worker_environment
    rows=[]
    for case in ['worker-stop','worker-stop-open-stdin','engine','audio-import','stream-reset','fake-capture']:
        for repeat in range(args.repeats):
            started=time.monotonic()
            if case in ('worker-stop','worker-stop-open-stdin'):
                worker=Worker('run',WakeConfig())
                error=None
                try:
                    worker.receive(30)
                    if case=='worker-stop-open-stdin':
                        worker.send({'op':'stop'});worker.process.wait(timeout=5)
                except Exception as e:error=type(e).__name__
                finally:outcome=worker.close()
                row=dict(case=case,repeat=repeat,**outcome)
                if error:row['successful']=False;row['error']=error
            else:
                try:
                    result=subprocess.run([sys._base_executable,'-I','-S','-u',str(Path(__file__).resolve()),'--child',case],
                        capture_output=True,timeout=30,env=worker_environment(),cwd=ROOT,
                        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
                    row=dict(case=case,repeat=repeat,exit_code=result.returncode,
                        exit_hex=f'0x{result.returncode & 0xffffffff:08X}',successful=result.returncode==0,
                        stderr_tail=result.stderr[-16384:].decode('utf-8',errors='replace'))
                except subprocess.TimeoutExpired as e:
                    row=dict(case=case,repeat=repeat,exit_code=None,successful=False,error='timeout',
                             stderr_tail=(e.stderr or b'')[-16384:].decode('utf-8',errors='replace'))
            row['seconds']=time.monotonic()-started;rows.append(row)
            print(json.dumps({k:row[k] for k in ['case','repeat','exit_code','successful'] }),flush=True)
    target=ROOT/'.nova-smoke/phase07b1/stability'/(datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:6])
    target.mkdir(parents=True)
    (target/'report.json').write_text(json.dumps(dict(no_hardware_capture=True,rows=rows),ensure_ascii=False,indent=2),encoding='utf-8')
    print('Rapor: '+str(target/'report.json'))
    return 0 if all(x['successful'] for x in rows) else 1


if __name__=='__main__':sys.exit(main())
