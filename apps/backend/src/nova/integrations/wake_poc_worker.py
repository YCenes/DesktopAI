"""Yalnız manuel POC: bounded streaming KWS, audio sadece child RAM'inde."""
import json
import faulthandler
import queue
import socket
import sys
import threading
import time
from nova.integrations.wake_poc import WakeEngine, WakeConfig, WakeError, StreamingPCM, production_closed
from nova.infrastructure.worker_lifecycle import start_parent_watch


def disable_network():
    class OfflineSocket(socket.socket):
        def connect(self,*args,**kwargs):raise OSError('Yerel POC ağ bağlantısı açamaz.')
        def connect_ex(self,*args,**kwargs):raise OSError('Yerel POC ağ bağlantısı açamaz.')
        def sendto(self,*args,**kwargs):raise OSError('Yerel POC ağ bağlantısı açamaz.')
    socket.socket=OfflineSocket


def send(value):
    sys.stdout.write(json.dumps(value, allow_nan=False)+'\n')
    sys.stdout.flush()


def devices(sd):
    apis = sd.query_hostapis()
    return [dict(id=i, name=str(x['name'])[:128], host_api=str(apis[x['hostapi']]['name'])[:64],
                 default_rate=float(x['default_samplerate']))
            for i, x in enumerate(sd.query_devices()) if x['max_input_channels']>0]


def capture(engine, sd, device_id, seconds, kind, controls, expected_device=None):
    import numpy as np
    if not production_closed():
        raise WakeError('CAN_MUST_BE_CLOSED')
    all_devices = devices(sd)
    selected = sd.default.device[0] if device_id is None else device_id
    device = next((x for x in all_devices if x['id']==selected), None)
    if device is None:
        raise WakeError('MIC_UNAVAILABLE')
    if expected_device and device != expected_device:
        raise WakeError('MIC_DEVICE_CHANGED')
    rate, channels = 16000, 1
    try:
        sd.check_input_settings(device=selected, samplerate=rate, channels=channels, dtype='int16')
    except Exception:
        rate = int(device['default_rate'])
        if rate not in (16000,22050,24000,32000,44100,48000):
            raise WakeError('AUDIO_FORMAT') from None
        try:sd.check_input_settings(device=selected,samplerate=rate,channels=1,dtype='int16')
        except Exception:
            channels=2
            sd.check_input_settings(device=selected,samplerate=rate,channels=2,dtype='int16')
    frames = queue.Queue(maxsize=8)
    overflow = threading.Event()
    active = threading.Event()
    active.set()
    max_packet = rate*channels*2//10
    def callback(data, count, timing, status):
        if not active.is_set():return
        if status or len(data)>max_packet:
            overflow.set();return
        packet = bytearray(data)
        try:frames.put_nowait((time.monotonic(), packet))
        except queue.Full:
            packet[:]=b'\0'*len(packet);packet.clear();overflow.set()
    stream = None
    converter = StreamingPCM(rate, channels)
    events = []
    rms_sum = 0.0
    peak = 0.0
    sample_count = clipped = native_frames = 0
    marker = None
    cancelled = False
    engine.reset()
    started = time.monotonic()
    try:
        stream = sd.RawInputStream(device=selected,samplerate=rate,channels=channels,dtype='int16',
                                   blocksize=rate//50,callback=callback)
        stream.start()
        if abs(float(stream.samplerate)-rate)>.01 or stream.channels!=channels:
            raise WakeError('AUDIO_FORMAT')
        started = time.monotonic()
        next_host_check = started
        send(dict(event='mic_open',device=device,rate=rate,channels=channels,kind=kind))
        finish_at = started+seconds
        maximum_at=finish_at
        while time.monotonic()<finish_at:
            if time.monotonic()>=next_host_check:
                if not production_closed():raise WakeError('CAN_MUST_BE_CLOSED')
                next_host_check=time.monotonic()+.25
            if overflow.is_set():raise WakeError('AUDIO_OVERFLOW')
            try:
                command = controls.get_nowait()
                if command=='finish':
                    if marker is None:
                        marker=time.monotonic()
                        finish_at=min(finish_at,marker+.8)
                elif command=='stop':
                    cancelled=True;break
                else:raise WakeError('PROTOCOL')
            except queue.Empty:pass
            try:timestamp, packet=frames.get(timeout=.05)
            except queue.Empty:continue
            try:
                native_frames += len(packet)//(2*channels)
                samples = converter.feed(packet)
                if len(samples):
                    rms_sum += float(np.sum(samples.astype(np.float64)**2))
                    peak=max(peak,float(np.max(np.abs(samples))))
                    clipped+=int(np.sum(np.abs(samples)>=.999));sample_count+=len(samples)
                    for hit in engine.feed(samples):
                        event=dict(keyword=hit['keyword'],token_timestamps=hit['token_timestamps'],
                                   at=time.monotonic(),callback_received_monotonic=timestamp,
                                   callback_to_event_ms=(time.monotonic()-timestamp)*1000,
                                   capture_to_event_seconds=time.monotonic()-started)
                        events.append(event)
                        if len(events)>256:raise WakeError('EVENT_LIMIT')
                        send(dict(event='detected',keyword=event['keyword'],
                                  detection_index=len(events)-1,worker_event_monotonic=event['at'],
                                  callback_received_monotonic=timestamp))
            finally:
                packet[:]=b'\0'*len(packet);packet.clear()
        for event in events:
            at=event.pop('at')
            event['manual_end_to_event_ms']=(at-marker)*1000 if marker is not None else None
            event['keyword_completion_to_detection_ms']=None
            event['keyword_completion_reference']='unavailable: elle Enter gerçek hece sonu değildir'
        return dict(event='trial',kind=kind,device=device,rate=rate,channels=channels,
                    audio_seconds=native_frames/rate,wall_seconds=time.monotonic()-started,
                    detections=events,manual_end_marked=marker is not None,cancelled=cancelled,
                    rms=(rms_sum/max(1,sample_count))**.5,peak=peak,
                    clipping_ratio=clipped/max(1,sample_count),queue_max_packets=8,
                    end_reason='cancelled' if cancelled else 'manual_tail' if marker is not None and marker+.8<=maximum_at else 'max_duration',
                    manual_marker_from_start_seconds=marker-started if marker is not None else None,
                    manual_tail_wall_seconds=time.monotonic()-marker if marker is not None else None)
    finally:
        active.clear()
        try:
            if stream is not None:
                try:stream.abort()
                finally:stream.close()
        finally:
            converter.close()
            while True:
                try:
                    _,packet=frames.get_nowait();packet[:]=b'\0'*len(packet);packet.clear()
                except queue.Empty:break
            engine.release_stream()


def main():
    faulthandler.enable(all_threads=True)
    disable_network()
    start_parent_watch()
    engine=None;reader=None
    try:
        line=sys.stdin.buffer.readline(2049)
        if len(line)>2048 or not line.endswith(b'\n'):raise WakeError('PROTOCOL')
        config=json.loads(line)
        if set(config)!={'action','phrase','threshold','score'} or config['action'] not in ('check','run','devices'):
            raise WakeError('PROTOCOL')
        options=WakeConfig(config['phrase'],config['threshold'],config['score'])
        if config['action']=='devices':
            import sounddevice as sd
            send(dict(event='devices',devices=devices(sd)));return
        engine=WakeEngine(options)
        import numpy as np
        silent=[]
        for _ in range(50):silent.extend(engine.feed(np.zeros(320,np.float32)))
        send(dict(event='ready',load_seconds=engine.load_seconds,pieces=engine.pieces,
                  silence_detections=len(silent),provider='cpu',threads=1))
        if config['action']=='check':
            sys.stdin.buffer.readline(1);return
        controls=queue.Queue(maxsize=8)
        def read():
            try:
                while True:
                    line=sys.stdin.buffer.readline(1025)
                    if not line or len(line)>1024 or not line.endswith(b'\n'):break
                    obj=json.loads(line)
                    if obj in ({'op':'finish'},{'op':'stop'}):command=obj['op']
                    elif (set(obj)=={'op','device','seconds','kind'} and obj['op']=='start'
                          and (obj['device'] is None or type(obj['device']) is int and 0<=obj['device']<=1024)
                          and type(obj['seconds']) is int and 1<=obj['seconds']<=90
                          and obj['kind'] in ('positive','negative','noise','probe')):command=obj
                    else:break
                    controls.put(command,timeout=1)
                    if command=='stop':return
            except Exception:pass
            finally:
                try:controls.put('stop',timeout=1)
                except queue.Full:pass
        reader=threading.Thread(target=read,daemon=True,name='can-wake-control');reader.start()
        expected_device=None
        while True:
            command=controls.get()
            if command=='stop':break
            if not isinstance(command,dict):continue
            try:
                import sounddevice as sd
                result=capture(engine,sd,command['device'],command['seconds'],command['kind'],controls,expected_device)
                expected_device=result['device']
                send(result)
                if result['cancelled']:break
            except WakeError:raise
            except Exception:raise WakeError('MIC_UNAVAILABLE') from None
    except WakeError as e:send(dict(event='error',code=str(e)))
    except Exception:send(dict(event='error',code='ENGINE_OR_DEVICE_FAILED'))
    finally:
        if engine:engine.close()
        if reader:
            reader.join(2)
            if reader.is_alive():
                send(dict(event='error',code='WORKER_CONTROL_THREAD'));raise RuntimeError('Kontrol thread kapanmadı')
        send(dict(event='shutdown_ready'))
