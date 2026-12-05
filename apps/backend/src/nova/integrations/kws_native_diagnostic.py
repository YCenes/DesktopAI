"""Dev-only tek worker diagnostic; fixed private directory, PCM/transcript yok."""
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import stat
import threading
import time
from uuid import uuid4

from nova.integrations.wake_poc import ROOT

LIMIT=262144


def validate_plan(value):
    return (isinstance(value,dict) and set(value)=={'run_id','cycles','seconds'}
        and isinstance(value['run_id'],str) and re.fullmatch('[a-f0-9]{32}',value['run_id']) is not None
        and type(value['cycles']) is bool and type(value['seconds']) is int and value['seconds']==60)


def safe_directory(run_id,*,root=ROOT,create=False):
    if not isinstance(run_id,str) or not re.fullmatch('[a-f0-9]{32}',run_id):raise ValueError('Diagnostic kimliği geçersiz.')
    root=Path(root).absolute()
    # Workspace developer-owned; symlink/junction/reparse traversal is refused.
    for p in [*reversed(root.parents),root]:
        s=p.lstat()
        if stat.S_ISLNK(s.st_mode) or getattr(s,'st_file_attributes',0)&0x400:raise ValueError('Diagnostic reparse path reddedildi.')
    current=root
    for part in ('.nova-smoke','phase07b-kws-native',run_id):
        current=current/part
        if create:
            try:current.mkdir(mode=0o700)
            except FileExistsError:
                if part==run_id:raise
        s=current.lstat()
        if not stat.S_ISDIR(s.st_mode) or stat.S_ISLNK(s.st_mode) or getattr(s,'st_file_attributes',0)&0x400:
            raise ValueError('Diagnostic dizini güvenli değil.')
        if current.resolve()!=current:raise ValueError('Diagnostic path değişti.')
    return current


class OneShotDiagnostic:
    def __init__(self,cycles=False):
        self.cycles=cycles;self.used=False;self.lock=threading.Lock()
    def take(self):
        with self.lock:
            if self.used:return None
            self.used=True
            return dict(run_id=uuid4().hex,cycles=self.cycles,seconds=60)


def developer_plan(environment):
    flag=environment.get('NOVA_KWS_NATIVE_DIAGNOSTIC','0')
    if flag=='0':return None
    if flag!='1' or environment.get('NOVA_KWS_DIAGNOSTIC_DEV_HOST')!='1':
        raise ValueError('Native diagnostic yalnız açık debug host opt-in ile kullanılabilir.')
    cycles=environment.get('NOVA_KWS_NATIVE_CYCLES','0')
    if cycles not in ('0','1'):raise ValueError('Native cycle ayarı geçersiz.')
    return OneShotDiagnostic(cycles=='1')


def valid_metadata(item,generation):
    if not isinstance(item,dict) or set(item)!={'event','generation','status','bytes','sha256'}:return False
    if item['event']!='native_diagnostic' or item['generation']!=generation:return False
    n=item['bytes'];h=item['sha256']
    if type(n) is not int:return False
    if item['status']=='exported':return 0<n<=LIMIT and isinstance(h,str) and re.fullmatch('[a-f0-9]{64}',h) is not None
    return item['status'] in ('active','failed') and n==0 and h is None


def write_report(plan,value,*,root=ROOT):
    directory=safe_directory(plan['run_id'],root=root)
    payload=json.dumps(value,separators=(',',':'),allow_nan=False).encode('utf-8')
    if len(payload)>LIMIT:
        # Numeric diagnostic eviction only; never an audio-gap recovery.
        value={**value,'export_truncated':True,'timeline':{**value['timeline'],'recent':[]}}
        payload=json.dumps(value,separators=(',',':'),allow_nan=False).encode('utf-8')
    if len(payload)>LIMIT:raise ValueError('Diagnostic raporu boyut sınırını aştı.')
    partial=directory/'report.partial.json'
    flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_BINARY',0)|getattr(os,'O_NOFOLLOW',0)
    fd=os.open(partial,flags,0o600)
    with os.fdopen(fd,'wb') as f:f.write(payload)
    safe_directory(plan['run_id'],root=root)
    # Atomic publish, no replacement; supported Windows filesystem must allow hard links.
    os.link(partial,directory/'report.json');partial.unlink()
    return dict(status='exported',bytes=len(payload),sha256=hashlib.sha256(payload).hexdigest())


class NativeDiagnostic:
    def __init__(self,plan,*,root=ROOT,clock=time.monotonic,resources=None):
        if not validate_plan(plan):raise ValueError('Diagnostic planı geçersiz.')
        safe_directory(plan['run_id'],root=root)
        from nova.integrations.kws_offline_profile import Measurements,DetailedSpotter,StreamProbe
        from nova.integrations.kws_profile_timeline import ResourceSampler
        self.plan,self.root,self.clock=plan,root,clock
        self.deadline=clock()+60;self.reason=None;self.error=False;self.audio=None;self.outlier_until=None
        self.model_loaded=False;self.critical_failure=False
        owner=self
        class SafeMeasurements(Measurements):
            def call(m,name,fn,*args,**kwargs):
                try:enabled=owner.alive()
                except MemoryError:raise
                except Exception:owner.fail();enabled=False
                if not enabled:return fn(*args,**kwargs)
                previous=m.current_stage
                try:
                    started=m.start();cycles=m.cycles.read();opened=m.timeline.begin();m.current_stage=name;context=m.context()
                except MemoryError:raise
                except Exception:
                    m.current_stage=previous;owner.fail();return fn(*args,**kwargs)
                try:return fn(*args,**kwargs)
                finally:
                    try:
                        m.end(name,started,m.normal,opened,context,cycles)
                        owner.after_stage()
                    except MemoryError:raise
                    except Exception:owner.fail()
                    finally:m.current_stage=previous
        self.m=SafeMeasurements(dict(timeline_events=128,outlier_windows=2,cycles=plan['cycles']))
        self.spotter,self.stream_probe=DetailedSpotter,StreamProbe
        self.resources=resources or self._resources
        self.sampler=ResourceSampler(self.sample)
        self.m.timeline.resource=self.sampler.latest
        self.identity=self._identity()

    def _identity(self):
        from nova.integrations.wake_poc import REGISTRY
        paths=['wake_listener_worker.py','wake_listener.py','wake_poc.py','kws_native_diagnostic.py',
            'kws_offline_profile.py','kws_profile_timeline.py','kws_profile_cycles.py']
        directory=ROOT/'apps/backend/src/nova/integrations'
        sources={str((directory/n).relative_to(ROOT)):hashlib.sha256((directory/n).read_bytes()).hexdigest() for n in paths}
        for name in ('scripts/wake_native_diagnostic_worker.py','scripts/wake_listener_worker.py','scripts/dev_backend.py',
                     'apps/backend/src/nova/__main__.py','apps/backend/src/nova/api/app.py','apps/desktop/src-tauri/src/backend.rs'):
            sources[name]=hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
        return dict(source_sha256=sources,
            model_sha256={n:v['sha256'] for n,v in REGISTRY['files'].items()})

    def _resources(self):
        from nova.infrastructure.windows_memory import snapshot,process_counters
        import psutil
        s=snapshot();p=process_counters(os.getpid());info=psutil.Process().memory_info()
        return dict(valid=bool(s['valid'] and p['valid']),available_mib=s.get('available_mib'),
            commit_headroom_mib=s.get('commit_headroom_mib'),rss_mib=p.get('rss_mib'),
            private_commit_mib=p.get('private_commit_mib'),page_faults_total=getattr(info,'num_page_faults',None))

    def sample(self):
        if not self.alive():self.sampler.stop.set();return dict(valid=False)
        try:return self.resources()
        except MemoryError:
            self.critical_failure=True;self.freeze('resource_failure');raise

    def fail(self):self.error=True;self.freeze('diagnostic_failure')
    def freeze(self,reason):
        if self.reason is None:self.reason=reason
        self.sampler.stop.set()
    def alive(self):
        if self.critical_failure:raise MemoryError()
        if self.reason is not None:return False
        if self.clock()>=self.deadline:self.freeze('duration');return False
        return True
    def after_stage(self):
        if self.m.timeline.triggers:
            if self.outlier_until is None:self.outlier_until=self.clock()+.2
            if self.clock()>=self.outlier_until or self.m.timeline.windows[-1]['remaining']==0:
                self.freeze('first_outlier')
    def listening(self):
        if self.reason is None:self.deadline=self.clock()+self.plan['seconds'];self.sampler.start()

    def wrap(self,raw):
        # Preserve already-created stream; never add a model/stream reset for instrumentation.
        probe=self.spotter(raw.kws,self.m);probe.keyword_spotter.wrapped=True
        stream=self.stream_probe(raw.stream,self.m) if raw.stream is not None else None
        raw.kws,raw.stream=probe,stream
        m=self.m
        class Engine:
            def reset(self):
                m.resets+=1
                return m.call('reset',raw.reset)
            def feed(self,samples):
                m.phase='runtime';m.normal+=not m.replaying;m.invocation+=1;m.active_feed_id=m.invocation
                try:return m.call('complete_feed',lambda:m.call('engine_feed',raw.feed,samples))
                finally:m.active_feed_id=0
            def release_stream(self):return raw.release_stream()
            def close(self):return raw.close()
        return Engine()

    def queue(self,**kwargs):
        m=self.m
        class Queue(queue.Queue):
            high_water=0
            def _put(q,item):super()._put(item);q.high_water=max(q.high_water,len(q.queue))
            def probe(q):
                with q.mutex:
                    depth=len(q.queue);old=q.queue[0][0] if depth else None;high=q.high_water
                return dict(depth=depth,high_water=high,oldest_age_ms=max(0,(time.perf_counter()-old)*1000) if old is not None else None)
            def get(q,*args,**kw):
                if kw.get('block',args[0] if args else True) is False:return super().get(*args,**kw)
                value=m.call('queue_get_wait',super().get,*args,**kw);m.frame_sequence+=1;return value
        q=Queue(**kwargs);m.timeline.queue=q.probe;return q

    def counters(self,rate,channels):
        from nova.integrations.kws_audio_diagnostics import AudioCounters
        m=self.m
        class Counters(AudioCounters):
            def feed(c,engine,samples,replay=False):
                previous=m.replaying;m.replaying=replay
                try:return super().feed(engine,samples,replay)
                finally:m.replaying=previous
        return Counters(rate,channels)

    def finish(self,exit_code):
        self.freeze('worker_stop');self.sampler.close()
        from nova.integrations.kws_offline_profile import runtime_identity
        value=dict(version=1,run_id=self.plan['run_id'],worker_pid=os.getpid(),duration_limit_seconds=60,
            freeze_reason=self.reason,diagnostic_failed=self.error,operation_exit_code=exit_code,process_exit_observed=False,
            collection_deadline_monotonic_s=self.deadline,
            microphone_audio_persisted=False,transcription_persisted=False,cloud_requests=False,
            identity=self.identity,runtime_identity=runtime_identity(),cycle_measurement=self.m.cycles.summary(),
            model_load_completed=self.model_loaded,
            metrics={n:{k:v for k,v in s.items() if k!='outliers'} for n,s in self.m.summary().items()},
            timeline=self.m.timeline.summary(),audio=self.audio,resource_samples=list(self.sampler.rows),
            resource_sampling=dict(interval_ms=500,capacity=32,samples_total=self.sampler.sequence,
                evicted=max(0,self.sampler.sequence-len(self.sampler.rows)),paging='hard_and_soft_combined'),
            export_truncated=False,cleanup_contract='Parent ACK/exit/forced outcome is authoritative; file is before process exit')
        return write_report(self.plan,value,root=self.root)
