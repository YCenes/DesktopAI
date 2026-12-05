"""M5 dev-only profiler: gerçek WakeEngine + sentetik PCM; hardware port'u yok."""
from array import array
from collections import deque
import hashlib
import heapq
import math
import os
import queue
import random
import threading
import time
from types import SimpleNamespace

from nova.integrations.wake_poc import WakeEngine,WakeError,StreamingPCM
from nova.integrations.kws_audio_diagnostics import AudioCounters
from nova.integrations.kws_profile_timeline import Timeline,ResourceSampler
from nova.integrations.kws_profile_cycles import ThreadCycles

SCENARIOS=('baseline','repeated','replay','contention','delay')


class HardwareImportBlocker:
    def find_spec(self,fullname,*args):
        if fullname.split('.')[0] in ('sounddevice','pyaudio','soundcard'):
            raise RuntimeError('HARDWARE_IMPORT_FORBIDDEN')


def validate_config(c):
    required={'scenario','seconds','chunks','detail'}
    optional={'timeline_events','outlier_ms','outlier_windows','delay_ms','cycles'}
    if (not required<=set(c) or set(c)-required-optional or c['scenario'] not in SCENARIOS
        or type(c['seconds']) is not int or not 1<=c['seconds']<=180
        or type(c['chunks']) is not int or not 1<=c['chunks']<=30000 or type(c['detail']) is not bool):
        raise ValueError('Geçersiz offline profil ayarı.')
    if type(c.get('cycles',False)) is not bool:raise ValueError('Geçersiz cycle opt-in.')
    for key,default,low,high in [('timeline_events',0,0,256),('outlier_ms',80,1,1000),
                                ('outlier_windows',4,0,4),('delay_ms',331,0,500)]:
        value=c.get(key,default)
        if type(value) is not int or not low<=value<=high:
            raise ValueError('Geçersiz bounded offline diagnostic ayarı.')


class Distribution:
    """32768 aligned numeric reservoir ve64wall outlier; quantile exact/estimate görünür."""
    def __init__(self,limit=32768):
        self.limit=limit;self.wall=array('d');self.thread=array('d');self.process=array('d')
        self.count=0;self.total=0.;self.maximum=self.first=None;self.over=[0,0,0];self.outliers=[];self.rng=random.Random(705)
        self.cycle_count=self.cycle_sum=0;self.cycle_min=self.cycle_max=None

    def add(self,wall,thread,process,seq=0,cycles=None):
        if any(not math.isfinite(x) or x<0 for x in (wall,thread,process)):raise ValueError('Geçersiz süre.')
        if cycles is not None and (type(cycles) is not int or not 0<=cycles<2**64):raise ValueError('Geçersiz raw cycle.')
        self.count+=1;self.total+=wall
        record=dict(sequence=seq,wall_ms=wall,thread_ms=thread,process_ms=process,thread_cycles=cycles)
        if cycles is not None:
            self.cycle_count+=1;self.cycle_sum+=cycles
            self.cycle_min=cycles if self.cycle_min is None else min(self.cycle_min,cycles)
            self.cycle_max=cycles if self.cycle_max is None else max(self.cycle_max,cycles)
        if self.first is None:self.first=record
        if self.maximum is None or wall>self.maximum['wall_ms']:self.maximum=record
        for i,bound in enumerate((80,120,160)):self.over[i]+=wall>bound
        if len(self.wall)<self.limit:
            for values,value in zip((self.wall,self.thread,self.process),(wall,thread,process)):values.append(value)
        else:
            index=self.rng.randrange(self.count)
            if index<self.limit:
                for values,value in zip((self.wall,self.thread,self.process),(wall,thread,process)):values[index]=value
        if wall>80:
            # count aynı distribution içinde unique: float eşitliğinde dict compare yapılmaz.
            item=(wall,self.count,record)
            if len(self.outliers)<64:heapq.heappush(self.outliers,item)
            elif wall>self.outliers[0][0]:heapq.heapreplace(self.outliers,item)

    def summary(self):
        def quantiles(values):
            values=sorted(values)
            def q(p):
                if not values:return None
                at=(len(values)-1)*p;i=int(at)
                return values[i]+(values[min(i+1,len(values)-1)]-values[i])*(at-i)
            return dict(p50=q(.5),p95=q(.95),p99=q(.99))
        return dict(count=self.count,retained=len(self.wall),quantile_mode='exact' if self.count<=self.limit else 'reservoir_estimate',
            wall_ms=quantiles(self.wall),thread_ms=quantiles(self.thread),process_ms=quantiles(self.process),
            mean_wall_ms=self.total/self.count if self.count else None,first_call=self.first,max_call=self.maximum,
            above_80_ms=self.over[0],above_120_ms=self.over[1],above_160_ms=self.over[2],
            thread_cycles=dict(valid_calls=self.cycle_count,missing_calls=self.count-self.cycle_count,
                minimum=self.cycle_min,maximum=self.cycle_max,total=self.cycle_sum,units='raw_cycles'),
            outliers=[x[2] for x in sorted(self.outliers,reverse=True)])


class Measurements:
    def __init__(self,config=None):
        c=config or {}
        self.data={};self.replaying=False;self.replay_start=None;self.resets=0;self.normal=0
        self.replay_open=None;self.replay_context=None
        self.replay_cycles=None;self.phase='startup'
        self.invocation=0;self.active_feed_id=0;self.frame_sequence=0;self.current_stage='idle'
        self.cycles=ThreadCycles(c.get('cycles',False))
        self.consumer_thread_id=threading.get_native_id()
        self.delay_seconds=c.get('delay_ms',331)/1000
        self.timeline=Timeline(c.get('timeline_events',0),c.get('outlier_ms',80),c.get('outlier_windows',4))
    def context(self):
        return dict(feed_id=self.active_feed_id,frame_sequence=self.frame_sequence,replay=self.replaying,phase=self.phase,
                    reset_generation=self.resets,consumer_stage=self.current_stage,
                    calling_thread_native_id=self.consumer_thread_id)
    @staticmethod
    def start():return time.perf_counter(),time.thread_time(),time.process_time()
    def end(self,name,start,seq=0,opened=None,context=None,cycle_start=None):
        now=self.start();values=[max(0.,(b-a)*1000) for a,b in zip(start,now)]
        cycles=self.cycles.delta(cycle_start,self.cycles.read())
        if name not in self.data:self.data[name]=Distribution()
        self.data[name].add(*values,seq=seq,cycles=cycles)
        if self.timeline.capacity:self.timeline.record(name,start[0],values,context or self.context(),opened,
            thread_cycles=cycles,cycle_status=self.cycles.status)
    def call(self,name,fn,*args,**kwargs):
        start=self.start()
        cycle_start=self.cycles.read()
        opened=self.timeline.begin();previous=self.current_stage;self.current_stage=name
        context=self.context() if self.timeline.capacity else None
        try:return fn(*args,**kwargs)
        finally:
            self.end(name,start,self.normal,opened,context,cycle_start)
            self.current_stage=previous
    def summary(self):
        result={k:v.summary() for k,v in self.data.items()}
        if 'queue_age' in result:
            s=result['queue_age'];s['thread_ms']=s['process_ms']=None
            for record in [s['first_call'],s['max_call'],*s['outliers']]:
                if record is not None:record['thread_ms']=record['process_ms']=None
        return result


class ResultProbe:
    def __init__(self,raw,m,wrapped=False):self.raw=raw;self.m=m;self.wrapped=wrapped
    def get_result(self,s):return self.m.call('native_result',self.raw.get_result,s.raw if self.wrapped else s)


class SpotterProbe:
    """Ayrı --detail koşusunda aynı native yöntemlere timing wrapper; baseline'a kurulmaz."""
    def __init__(self,raw,m):
        self.raw=raw;self.m=m
        self.keyword_spotter=ResultProbe(raw.keyword_spotter,m)
    def create_stream(self):return self.m.call('native_create',self.raw.create_stream)
    def is_ready(self,s):return self.m.call('native_ready',self.raw.is_ready,s)
    def decode_stream(self,s):return self.m.call('native_decode',self.raw.decode_stream,s)
    def reset_stream(self,s):return self.m.call('native_result_reset',self.raw.reset_stream,s)


class StreamProbe:
    def __init__(self,raw,m):self.raw=raw;self.m=m
    def accept_waveform(self,*args):return self.m.call('native_accept',self.raw.accept_waveform,*args)


class DetailedSpotter(SpotterProbe):
    # Stream native yöntemlere geçmeden açılır; pybind'a wrapper değil gerçek stream gider.
    def create_stream(self):return StreamProbe(super().create_stream(),self.m)
    def is_ready(self,s):return super().is_ready(s.raw)
    def decode_stream(self,s):return super().decode_stream(s.raw)
    def reset_stream(self,s):return super().reset_stream(s.raw)


class ProfileEngine:
    def __init__(self,raw,m,scenario,stop,detail=False):
        self.raw=raw;self.m=m;self.scenario=scenario;self.stop=stop;self.detections=0
        self.progress=lambda stage:None
        if detail:
            probe=DetailedSpotter(raw.kws,m)
            probe.keyword_spotter=ResultProbe(probe.raw.keyword_spotter,m,wrapped=True)
            raw.kws=probe;raw.release_stream();raw.reset()
    def reset(self):
        self.m.resets+=1
        if self.m.resets>1:
            self.m.phase='runtime'
            self.m.replay_start=self.m.start();self.m.replay_open=self.m.timeline.begin()
            self.m.replay_cycles=self.m.cycles.read()
            self.m.replay_context={**self.m.context(), 'consumer_stage':'replay_total','replay':True}
        return self.m.call('reset',self.raw.reset)
    def feed(self,samples):
        m=self.m
        if not m.replaying:
            if m.replay_start is not None:
                m.end('replay_total',m.replay_start,opened=m.replay_open,context=m.replay_context,cycle_start=m.replay_cycles)
                m.replay_start=m.replay_open=m.replay_context=m.replay_cycles=None
            m.normal+=1
        m.invocation+=1
        m.phase='runtime';m.active_feed_id=m.invocation
        try:return m.call('complete_feed',self._feed,samples)
        finally:m.active_feed_id=0
    def _feed(self,samples):
        m=self.m
        if not m.replaying and self.scenario=='delay' and m.normal==50:
            m.call('injected_consumer_wait',self.stop.wait,m.delay_seconds)
        if m.normal==1:self.progress('first_feed')
        result=m.call('engine_feed',self.raw.feed,samples)
        if m.normal==1:self.progress('first_feed_done')
        self.detections+=len(result)
        return result
    def release_stream(self):return self.raw.release_stream()


def synthetic_cycle():
    import numpy as np
    rng=random.Random(705)
    t=np.arange(32000,dtype=np.float64)/16000
    # NumPy random modülünün lazy import/initializasyonunu timed loop'a taşımayın.
    noise=np.fromiter((rng.uniform(-1,1) for _ in range(len(t))),dtype=np.float64,count=len(t))
    data=(.035*np.sin(2*np.pi*180*t)+.015*np.sin(2*np.pi*(400*t+600*t*t))+.008*noise)
    data[:3200]=0
    pcm=np.clip(data*32767,-32768,32767).astype('<i2')
    return [bytearray(pcm[i:i+320].tobytes()) for i in range(0,len(pcm),320)]


class ProfileQueue(queue.Queue):
    def __init__(self,m,*args,**kw):
        super().__init__(*args,**kw);self.high_water=0;self.m=m
        m.timeline.queue=self.probe
    def _put(self,item):
        super()._put(item);self.high_water=max(self.high_water,len(self.queue))
    def probe(self):
        # Consumer thread only; callback does only inherited enqueue + numeric high-water.
        m=self.m
        with self.mutex:
            depth=len(self.queue);oldest=self.queue[0][0] if depth else None
            high=self.high_water
        return dict(depth=depth,high_water=high,
            oldest_age_ms=max(0.,(m.timeline.clock()-oldest)*1000) if oldest is not None else None)
    def get(self,*args,**kw):
        m=self.m
        if kw.get('block',args[0] if args else True) is False:return super().get(*args,**kw)
        value=m.call('queue_get_wait',super().get,*args,**kw)
        m.frame_sequence+=1
        age=max(0.,(m.timeline.clock()-value[0])*1000)
        if 'queue_age' not in m.data:m.data['queue_age']=Distribution()
        m.data['queue_age'].add(age,0.,0.)
        return value

def paced(engine,m,cycle,seconds,stop,emit):
    from nova.integrations import wake_listener_worker as worker
    source=dict(produced=0,max_lateness_ms=0.,thread_stopped=False)
    class SyntheticStream:
        samplerate=16000;channels=1
        def __init__(self,**kw):self.callback=kw['callback'];self.done=threading.Event();self.thread=None
        def start(self):
            def produce():
                started=time.perf_counter()
                try:
                    for i in range(seconds*50):
                        if stop.is_set() or self.done.wait(max(0.,started+i*.02-time.perf_counter())):break
                        source['max_lateness_ms']=max(source['max_lateness_ms'],max(0.,(time.perf_counter()-started-i*.02)*1000))
                        self.callback(cycle[i%100],320,None,False);source['produced']+=1
                    if not stop.is_set():self.done.wait(.2)  # finite source drain payı, queue genişletmez
                finally:stop.set()
            self.thread=threading.Thread(target=produce,name='can-synthetic-pcm');self.thread.start()
        def abort(self):self.done.set()
        def close(self):
            if self.thread:self.thread.join(2)
            source['thread_stopped']=not self.thread or not self.thread.is_alive()
            if not source['thread_stopped']:raise RuntimeError('SOURCE_THREAD_ACTIVE')
    class ProfileCounters(AudioCounters):
        def feed(self,e,samples,replay=False):
            m.replaying=replay
            try:return super().feed(e,samples,replay)
            finally:m.replaying=False
    old_queue,old_counters=worker.queue,worker.AudioCounters
    worker.queue=SimpleNamespace(Queue=lambda *a,**kw:ProfileQueue(m,*a,**kw),Empty=queue.Empty,Full=queue.Full);worker.AudioCounters=ProfileCounters
    sd=SimpleNamespace(default=SimpleNamespace(device=[0,0]),query_hostapis=lambda:[dict(name='synthetic')],
        query_devices=lambda:[dict(name='RAM PCM',hostapi=0,max_input_channels=1,default_samplerate=16000)],
        check_input_settings=lambda **kw:None,RawInputStream=SyntheticStream)
    try:worker.listen(engine,sd,None,stop,[time.monotonic()+seconds+30],emit)
    finally:
        worker.queue,worker.AudioCounters=old_queue,old_counters
        emit('source_diagnostic',source=source)
    return source


def unpaced(engine,m,cycle,chunks,scenario,stop):
    converter=StreamingPCM(16000,1);history=deque(maxlen=100);processed=0
    try:
        engine.reset()
        for i in range(chunks):
            if stop.is_set():break
            samples=converter.feed(cycle[i%100])
            m.frame_sequence=i+1
            if scenario=='replay' and i and i%3000==0:
                engine.reset();m.replaying=True
                try:
                    for old in history:
                        if stop.is_set():break
                        engine.feed(old)
                finally:m.replaying=False
                if stop.is_set():break
            history.append(samples);engine.feed(samples);processed+=1
    finally:
        converter.close();engine.release_stream()
        for old in history:old.fill(0)
        history.clear()
    return dict(processed=processed,media_seconds=processed*.02,queue='NOT_APPLICABLE_unpaced')


def run_profile(config,stop,progress=lambda stage:None):
    validate_config(config)
    from nova.infrastructure.windows_memory import snapshot,process_counters
    def resource():
        import psutil
        info=psutil.Process().memory_info()
        return dict(system=snapshot(),process=process_counters(os.getpid()),
            process_page_faults=getattr(info,'num_page_faults',None),priority=int(psutil.Process().nice()))
    progress('model_loading')
    before=resource();m=Measurements(config);raw=m.call('model_load',WakeEngine)
    progress('model_ready')
    try:
        progress('profiling')
        loaded=resource();engine=ProfileEngine(raw,m,config['scenario'],stop,config['detail']);engine.progress=progress
        cycle=m.call('fixture_prepare',synthetic_cycle);fixture_hash=hashlib.sha256(b''.join(cycle)).hexdigest()
        progress('fixture_ready')
    except Exception:raw.close();raise
    audio=None;source=None;contention=None
    def compact_resource():
        r=resource();s=r['system'];p=r['process']
        return dict(valid=bool(s.get('valid') and p.get('valid')),
            available_mib=s.get('available_mib'),commit_headroom_mib=s.get('commit_headroom_mib'),
            rss_mib=p.get('rss_mib'),private_commit_mib=p.get('private_commit_mib'),
            page_faults_total=r['process_page_faults'])
    sampler=ResourceSampler(compact_resource)
    if m.timeline.capacity:
        m.timeline.resource=sampler.latest;sampler.start()
    contention_stop=threading.Event();status='complete';error=None
    def emit(kind,**fields):
        nonlocal audio,source
        if kind=='audio_diagnostic':audio=fields['audio']
        if kind=='source_diagnostic':source=fields['source']
    try:
        if config['scenario']=='contention':
            def contend():
                while not stop.is_set() and not contention_stop.is_set():
                    for _ in range(20000):pass
                    contention_stop.wait(.001)
            contention=threading.Thread(target=contend,name='can-synthetic-contention');contention.start()
        if config['scenario'] in ('baseline','contention','delay'):
            source=paced(engine,m,cycle,config['seconds'],stop,emit)
            if source['produced']!=config['seconds']*50:status='cancelled'
        else:source=unpaced(engine,m,cycle,config['chunks'],config['scenario'],stop)
        if config['scenario'] in ('repeated','replay') and source['processed']!=config['chunks']:status='cancelled'
    except WakeError as e:
        status='audio_overflow' if str(e)=='AUDIO_OVERFLOW' else 'error';error='AUDIO_OVERFLOW' if status=='audio_overflow' else 'ENGINE_OR_FORMAT'
    except Exception:
        status='error';error='ENGINE_OR_SOURCE_EXCEPTION'
    finally:
        contention_stop.set()
        try:
            try:
                if contention:
                    contention.join(2)
                    if contention.is_alive():raise RuntimeError('CONTENTION_THREAD_ACTIVE')
            finally:sampler.close()
        finally:
            try:
                engine.release_stream();raw.close()
                progress('model_released')
            finally:
                for packet in cycle:packet[:]=b'\0'*len(packet);packet.clear()
    import platform,sys,psutil
    from importlib.metadata import version
    return dict(status=status,error_code=error,scenario=config['scenario'],detail=config['detail'],
        environment=dict(platform=('Windows-'+'.'.join(str(n) for n in sys.getwindowsversion()[:3])) if sys.platform=='win32' else platform.system(),python=sys.version.split()[0],logical_cpus=psutil.cpu_count(),
            physical_ram_mib=psutil.virtual_memory().total/1048576,
            versions={n:version(n) for n in ('sherpa-onnx','sherpa-onnx-core','sentencepiece','numpy','psutil')}),
        classification='production_engine_offline_synthetic_source' if config['scenario']=='baseline' else 'synthetic_stress_actual_engine',
        fixture=dict(seed=705,rate=16000,channels=1,chunk_frames=320,cycle_sha256=fixture_hash,raw_audio_persisted=False),
        source=source,audio=audio,metrics=m.summary(),detections=engine.detections,
        timeline=m.timeline.summary(),resource_samples=list(sampler.rows),
        cycle_measurement=m.cycles.summary(),
        resource_sampling=dict(interval_ms=500,capacity=32,samples_total=sampler.sequence,
            evicted=max(0,sampler.sequence-len(sampler.rows)),
            coverage='Independent snapshots, not atomic with stages; page faults combine hard and soft'),
        runtime_identity=runtime_identity(),
        resources_before=before,resources_loaded=loaded,resources_after=resource(),
        cpu_definition='thread CPU: consumer OS thread; process CPU: all profiler child threads; wall includes waits/descheduling',
        instrumentation_overhead='NOT_MEASURED: no controlled same-build OFF/ON comparison',
        opaque_native_waits='OPEN: native mutex/allocator/hard-paging not measured',native_microphone_acceptance='NOT_TESTED')


def runtime_identity():
    """Model loop dışında sabit native kimlik; package version ≠ loaded-module trace."""
    from pathlib import Path
    import sys
    import sherpa_onnx
    from nova.integrations.wake_poc import ROOT
    values={'worker_pid':os.getpid()}
    for key in ('version','onnxruntime_version','git_sha1','git_date'):
        value=getattr(sherpa_onnx,key,None)
        values[key]=value() if callable(value) else value
    directory=Path(sherpa_onnx.__file__).parent
    values['binary_sha256']={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(directory.rglob('*')) if p.suffix.lower() in ('.dll','.pyd')}
    values['configuration']=dict(provider='cpu',num_threads=1,max_active_paths=4,
        keywords_threshold=.25,keywords_score=1.,chunk_frames=320,queue_capacity=8)
    executable=ROOT/'apps/desktop/src-tauri/target/debug/nova-desktop.exe'
    values['desktop_debug_exe_sha256']=hashlib.sha256(executable.read_bytes()).hexdigest() if executable.exists() else None
    values['python_exe_sha256']=hashlib.sha256(Path(getattr(sys,'_base_executable',sys.executable)).read_bytes()).hexdigest()
    values['binary_coverage']='package files on disk; not an OS loaded-module trace'
    return values
