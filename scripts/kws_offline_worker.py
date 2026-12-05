"""Fixed M5 child. Yalnız sentetik RAM PCM; hiçbir audio capture SDK'sı yüklenemez."""
from pathlib import Path
import sys

root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/'.nova-smoke/phase07b1/deps'),str(root/'apps/backend/src'),str(root/'.venv/Lib/site-packages')]


def main():
    import json
    import threading
    import time
    from nova.integrations.wake_poc_worker import disable_network
    from nova.infrastructure.worker_lifecycle import start_parent_watch
    from nova.integrations.kws_offline_profile import run_profile,validate_config,HardwareImportBlocker
    sys.meta_path.insert(0,HardwareImportBlocker());disable_network();start_parent_watch()
    stop=threading.Event();reader=None;code=1
    def emit(v):print(json.dumps(v,allow_nan=False),flush=True)
    try:
        line=sys.stdin.buffer.readline(1025)
        if len(line)>1024 or not line.endswith(b'\n'):raise ValueError()
        config=json.loads(line);validate_config(config)
        # Native NumPy extension init timed before the blocking buffered-stdin reader.
        # Bu yalnız offline bootstrap'tır; üretim worker import/lifecycle'ı değiştirilmez.
        imported=time.perf_counter()
        import numpy
        bootstrap_ms=(time.perf_counter()-imported)*1000
        def control():
            while True:
                line=sys.stdin.buffer.readline(65)
                if line==b'ping\n':continue
                if line==b'probe\n':
                    frame=sys._current_frames().get(threading.main_thread().ident);names=[]
                    for _ in range(5):
                        if frame is None:break
                        name=frame.f_code.co_name
                        names.append(name if name.isidentifier() and len(name)<=48 else 'other');frame=frame.f_back
                    emit(dict(event='probe',frames=names));continue
                stop.set();return
        reader=threading.Thread(target=control,daemon=True,name='can-offline-control');reader.start()
        result=run_profile(config,stop,lambda stage:emit(dict(event='progress',stage=stage)))
        result['bootstrap_numpy_import_ms']=bootstrap_ms
        result['hardware_modules_loaded']=any(n in sys.modules for n in ('sounddevice','pyaudio','soundcard'))
        if result['hardware_modules_loaded']:raise RuntimeError('HARDWARE_MODULE_LOADED')
        code=0 if result['status']=='complete' else 1
        emit(dict(event='result',result=result))
    except Exception:
        emit(dict(event='error',error_code='OFFLINE_PROFILE_FAILED'))
    finally:
        emit(dict(event='released'))
        if reader:
            reader.join(4)
            if reader.is_alive():raise RuntimeError('OFFLINE_READER_ACTIVE')
        emit(dict(event='shutdown_ready'))
    raise SystemExit(code)


if __name__=='__main__':main()
