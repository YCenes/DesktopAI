"""Üretim dinleme child'ı: tek bounded native stream, yalnız KWS, ağ/dosya sesi yok."""
import faulthandler
import json
import queue
import sys
import threading
import time
from collections import deque
from uuid import UUID, uuid4

from nova.infrastructure.worker_lifecycle import start_parent_watch
from nova.integrations.wake_poc import WakeEngine, WakeConfig, WakeError, StreamingPCM
from nova.integrations.wake_poc_worker import disable_network, devices
from nova.integrations.kws_audio_diagnostics import AudioCounters

# Sabit registry: exception/driver metni veya başka worker payload'ı tanılamaya taşınmaz.
ERROR_CODES=frozenset('KWS_PROTOCOL KWS_MODEL_INTEGRITY KWS_MODEL_LICENSE KWS_ENGINE_VERSION '
    'KWS_KEYWORD_UNREPRESENTABLE KWS_MIC_UNAVAILABLE KWS_MIC_DEVICE_CHANGED KWS_AUDIO_FORMAT '
    'KWS_INDICATOR_LEASE_EXPIRED KWS_AUDIO_OVERFLOW KWS_MIC_DISCONNECTED KWS_DECODE_LIMIT '
    'KWS_KEYWORD_RESULT KWS_STARTUP_FAILED KWS_CAPTURE_FAILED KWS_RELEASE_FAILED KWS_INPUT_READER_ACTIVE'.split())


def error_code(error,stage):
    code='KWS_'+str(error) if isinstance(error,WakeError) else None
    return code if code in ERROR_CODES else ('KWS_CAPTURE_FAILED' if stage=='capture' else 'KWS_STARTUP_FAILED')


def listen(engine, sd, device_id, stop, lease, emit, identity=None,diagnostic=None):
    if stop.is_set(): return  # Startup cancellation must not acquire an audio stream.
    import numpy as np
    selected = sd.default.device[0] if device_id is None else device_id
    device = next((d for d in devices(sd) if d['id']==selected), None)
    if device is None: raise WakeError('MIC_UNAVAILABLE')
    if identity is not None and {k:device[k] for k in ('id','name','host_api')}!=identity:
        raise WakeError('MIC_DEVICE_CHANGED')
    rate, channels = 16000, 1
    try: sd.check_input_settings(device=selected, samplerate=rate, channels=channels, dtype='int16')
    except Exception:
        rate = int(device['default_rate'])
        sd.check_input_settings(device=selected, samplerate=rate, channels=channels, dtype='int16')
    converter = StreamingPCM(rate, channels)
    frames = queue.Queue(maxsize=8) if diagnostic is None else diagnostic.queue(maxsize=8)
    counters=AudioCounters(rate,channels) if diagnostic is None else diagnostic.counters(rate,channels)
    active, failed = threading.Event(), threading.Event()
    active.set()
    def callback(data, count, timing, status):
        if not active.is_set(): return
        begin=counters.callback(count);v=counters.v
        try:
            if status or len(data)>rate*channels*2//10:
                if len(data)>rate*channels*2//10:v['oversize_count']+=1
                if status:
                    v['native_status_count']+=1
                    for bit,name in enumerate(('input_overflow','input_underflow','output_overflow','output_underflow','priming_output')):
                        if getattr(status,name,False):v['native_status_mask']|=1<<bit
                    overflow=bool(getattr(status,'input_overflow',False))
                    if overflow:v['native_input_overflows']+=1
                    counters.fail('native_input_overflow' if overflow else 'native_status','callback')
                else:counters.fail('packet_size','callback')
                v['rejected_frames']+=count;failed.set();return
            packet = bytearray(data)
            try:
                frames.put_nowait((begin,packet,count));v['enqueued_frames']+=count
                v['queue_high_water']=max(v['queue_high_water'],frames.qsize())
            except queue.Full:
                packet[:]=b'\0'*len(packet);packet.clear();v['queue_full_count']+=1
                v['rejected_frames']+=count;counters.fail('queue_full','queue');failed.set()
        finally:counters.callback_end(begin)
    stream = None
    detected = None
    history = deque(maxlen=100)  # En fazla ~2sn PCM float; native feature geçmişi de sınırlanır.
    reset_at = time.monotonic()+60
    last_frame = time.monotonic()
    next_diagnostic=time.monotonic()+30
    try:
        if stop.is_set(): return
        stream = sd.RawInputStream(device=selected, samplerate=rate, channels=channels, dtype='int16',
                                   blocksize=rate//50, callback=callback)
        if stop.is_set(): return  # Constructor may have yielded to the control reader.
        stream.start()
        if stream.samplerate != rate or stream.channels != channels: raise WakeError('AUDIO_FORMAT')
        engine.reset()
        emit('listening')
        while not stop.is_set():
            counters.stage='waiting'
            if time.monotonic()>lease[0]: raise WakeError('INDICATOR_LEASE_EXPIRED')
            if failed.is_set(): raise WakeError('AUDIO_OVERFLOW')
            if time.monotonic()>=next_diagnostic:
                emit('audio_diagnostic',audio=counters.sample(frames.qsize()))
                next_diagnostic=time.monotonic()+30
            try: queued_at,packet,count = frames.get(timeout=.05)
            except queue.Empty:
                if time.monotonic()-last_frame>1: raise WakeError('MIC_DISCONNECTED')
                continue
            last_frame = time.monotonic()
            consumer_started=counters.clock()
            counters.v['queue_delay_ms_max']=max(counters.v['queue_delay_ms_max'],(consumer_started-queued_at)*1000)
            counters.v['consumed_frames']+=count
            try:
                counters.stage='conversion'
                samples = converter.feed(packet)
                hits=[]
                if len(samples):
                    if time.monotonic()>=reset_at:
                        counters.stage='reset_replay'
                        replay_started=counters.clock();counters.v['reset_count']+=1
                        engine.reset()
                        for old in history: hits.extend(counters.feed(engine,old,replay=True))
                        counters.v['replay_ms_max']=max(counters.v['replay_ms_max'],(counters.clock()-replay_started)*1000)
                        reset_at=time.monotonic()+60
                    history.append(samples)
                    counters.stage='inference'
                    hits.extend(counters.feed(engine,samples))
                counters.stage='idle'
                if failed.is_set():raise WakeError('AUDIO_OVERFLOW')
                if hits:
                    detected = str(uuid4());break
            finally:
                counters.v['consumer_ms_max']=max(counters.v['consumer_ms_max'],(counters.clock()-consumer_started)*1000)
                packet[:]=b'\0'*len(packet);packet.clear()
        if failed.is_set():raise WakeError('AUDIO_OVERFLOW')
    except Exception:
        counters.fail('capture_error','capture')
        raise
    finally:
        active.clear()
        try:
            if stream is not None:
                try: stream.abort()
                finally: stream.close()
        finally:
            converter.close()
            while not frames.empty():
                _,packet,_=frames.get_nowait();packet[:]=b'\0'*len(packet);packet.clear()
            engine.release_stream()
            for samples in history: samples.fill(0)
            history.clear()
            final_audio=counters.sample(0,final=True)
            if diagnostic is not None:diagnostic.audio=final_audio
            emit('audio_diagnostic',audio=final_audio)
    # Olay yalnız cihaz kapandıktan sonra; parent ayrıca exit0+ACK doğrular.
    if failed.is_set():raise WakeError('AUDIO_OVERFLOW')
    if detected and not stop.is_set(): emit('detected', event_id=detected)


def main(allow_diagnostic=False):
    faulthandler.enable(all_threads=True)
    disable_network()
    start_parent_watch()
    engine = reader = None
    stop = threading.Event()
    generation = None
    exit_code = 0
    stage='startup'
    diagnostic=None
    def emit(event, **extra):
        if diagnostic is not None and event=='listening':
            try:diagnostic.listening()
            except MemoryError:raise
            except Exception:diagnostic.fail()
        print(json.dumps(dict(event=event,generation=generation,**extra)),flush=True)
    try:
        raw=sys.stdin.buffer.readline(2049)
        if len(raw)>2048 or not raw.endswith(b'\n'): raise WakeError('PROTOCOL')
        config=json.loads(raw)
        keys={'generation','device','identity','check_only'}
        if allow_diagnostic:keys.add('diagnostic')
        if set(config)!=keys or type(config['check_only']) is not bool: raise WakeError('PROTOCOL')
        generation=config['generation']
        if str(UUID(generation))!=generation: raise WakeError('PROTOCOL')
        device=config['device']
        if device is not None and (type(device) is not int or not 0<=device<=1024): raise WakeError('PROTOCOL')
        identity=config['identity']
        if identity is not None and (not isinstance(identity,dict) or set(identity)!={'id','name','host_api'}
                or identity['id']!=device or not isinstance(identity['name'],str) or len(identity['name'])>128
                or not isinstance(identity['host_api'],str) or len(identity['host_api'])>64):raise WakeError('PROTOCOL')
        lease=[time.monotonic()+3]
        def read():
            while True:
                line=sys.stdin.buffer.readline(65)
                if line==b'ping\n': lease[0]=time.monotonic()+3
                else: stop.set();return  # stop/EOF/protocol fail-closed; no second blocking read.
        reader=threading.Thread(target=read,daemon=True,name='nova-wake-input');reader.start()
        if allow_diagnostic:
            from nova.integrations.kws_native_diagnostic import NativeDiagnostic,validate_plan
            if not validate_plan(config['diagnostic']):raise WakeError('PROTOCOL')
            try:
                diagnostic=NativeDiagnostic(config['diagnostic'])
                emit('native_diagnostic',status='active',bytes=0,sha256=None)
            except MemoryError:raise
            except Exception:emit('native_diagnostic',status='failed',bytes=0,sha256=None)
        engine=WakeEngine(WakeConfig()) if diagnostic is None else diagnostic.m.call('model_load',WakeEngine,WakeConfig())
        if diagnostic is not None:
            diagnostic.model_loaded=True
            try:engine=diagnostic.wrap(engine)
            except MemoryError:raise
            except Exception:diagnostic.fail()
        emit('ready')
        if config['check_only']:
            stop.wait(30)  # Model/cleanup kontrolü mikrofon veya sounddevice stream açmaz.
        elif not stop.is_set():
            stage='capture'
            import sounddevice as sd
            if diagnostic is None:listen(engine,sd,device,stop,lease,emit,identity)
            else:listen(engine,sd,device,stop,lease,emit,identity,diagnostic=diagnostic)
    except Exception as error:
        exit_code=1
        emit('error',code=error_code(error,stage))
    finally:
        try:
            if engine: engine.close()
        except Exception:
            emit('error',code='KWS_RELEASE_FAILED')
            raise  # Gerçek native release hatası başarısız kalır; ACK/exit0 üretilmez.
        if diagnostic is not None:
            try:result=diagnostic.finish(exit_code)
            except MemoryError:
                exit_code=1;result=dict(status='failed',bytes=0,sha256=None)
                emit('error',code='KWS_RELEASE_FAILED')
            except Exception:result=dict(status='failed',bytes=0,sha256=None)
            emit('native_diagnostic',**result)
        # Native stream/model are released before parent closes stdin and joins this reader.
        emit('released')
        if reader:
            reader.join(4)
            if reader.is_alive():
                emit('error',code='KWS_INPUT_READER_ACTIVE');raise RuntimeError('Wake kontrol okuyucusu kapanmadı')
        emit('shutdown_ready')
    raise SystemExit(exit_code)
