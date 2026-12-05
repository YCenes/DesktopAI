"""Sentetik PCM, fake stream/engine; mikrofon/speaker ve model kullanılmaz."""
import threading
import time
import pytest
from nova.integrations.wake_listener_worker import listen
from nova.integrations.wake_poc import WakeError
from test_wake_listener import device, Engine
from types import SimpleNamespace
from nova.domain.kws_audio import valid_sample
from nova.integrations.kws_audio_diagnostics import AudioCounters


def test_gap_during_inference_must_not_emit_detection():
    sd,state=device();callback=[];base=sd.RawInputStream;events=[]
    class Stream(base):
        def __init__(self,**kw):super().__init__(**kw);callback.append(self.callback)
    sd.RawInputStream=Stream
    class Slow(Engine):
        def feed(self,samples):
            # Consumer inference içinde iken producer8-packet sınırını aşar.
            for _ in range(9):callback[0](bytes(640),320,None,False)
            return [{'keyword':'HEY_JARVIS'}]
    with pytest.raises(WakeError,match='AUDIO_OVERFLOW'):
        listen(Slow(),sd,None,threading.Event(),[time.monotonic()+3],lambda e,**kw:events.append((e,kw)))
    assert not any(e=='detected' for e,_ in events) and state['closed']
    assert [v['audio'] for e,v in events if e=='audio_diagnostic'][-1]['consumer_stage_at_error']=='inference'


def test_stop_during_overflow_must_not_report_clean_capture():
    sd,state=device('overflow');stop=threading.Event();base=sd.RawInputStream
    class Stream(base):
        def start(self):super().start();stop.set()
    sd.RawInputStream=Stream
    with pytest.raises(WakeError,match='AUDIO_OVERFLOW'):
        listen(Engine(),sd,None,stop,[time.monotonic()+3],lambda *a,**kw:None)
    assert state['closed']


@pytest.mark.parametrize('kind',['native_input_overflow','native_status','packet_size','queue_full'])
def test_first_error_cause_is_distinct_and_immutable_and_pcm_is_not_exported(kind):
    sd,state=device();base=sd.RawInputStream;events=[]
    class Stream(base):
        def start(self):
            state['opened']=True
            status=SimpleNamespace(input_overflow=kind=='native_input_overflow') if kind.startswith('native') else False
            self.callback(bytes(4000 if kind=='packet_size' else 640),2000 if kind=='packet_size' else 320,None,status)
            if kind=='queue_full':
                for _ in range(10):self.callback(bytes(640),320,None,False)
    sd.RawInputStream=Stream
    with pytest.raises(WakeError,match='AUDIO_OVERFLOW'):
        listen(Engine(),sd,None,threading.Event(),[time.monotonic()+3],lambda e,**kw:events.append((e,kw)))
    d=[v['audio'] for e,v in events if e=='audio_diagnostic'][-1]
    assert valid_sample(d) and d['final'] and d['first_error_kind']==kind
    assert d['first_error_stage']==('queue' if kind=='queue_full' else 'callback')
    assert d['rejected_frames']>0 and d['first_error_utc_ms']>0
    assert d['queue_capacity']==8 and d['queue_high_water']<=8 and d['queue_depth']==0
    assert d['native_input_overflows']==(1 if kind=='native_input_overflow' else 0)
    assert d['queue_full_count']>0 if kind=='queue_full' else d['queue_full_count']==0
    assert state['closed'] and state['aborted'] and not any(e=='detected' for e,_ in events)


def test_histogram_timing_and_closed_contract():
    import json
    now=[0.];c=AudioCounters(16000,1,clock=lambda:now[0]);start=c.callback(320)
    now[0]=.002;c.callback_end(start)
    class E:
        def feed(self,samples):now[0]+=.025;return []
    c.feed(E(),None);c.fail('queue_full','queue');c.fail('capture_error','capture')
    d=c.sample(0,final=True)
    assert valid_sample(d) and d['callback_max_ms']==2 and d['feed_hist']==[0,0,0,0,1,0,0]
    assert d['first_error_kind']=='queue_full' and d['feed_count']==1
    assert len(json.dumps(dict(event='audio_diagnostic',generation='0'*36,audio=d)).encode())<4096
    for key,value in [('transcript','PRIVATE'),('callback_count',True),('queue_capacity',9),
                      ('elapsed_ms',float('nan')),('feed_hist',[0]*8),('first_error_kind','PRIVATE')]:
        assert not valid_sample({**d,key:value})


def test_six_hundred_seconds_synthetic_stream_and_history_replay_are_bounded(monkeypatch):
    import nova.integrations.wake_listener_worker as worker
    now=[0.];monotonic=lambda:now[0]
    monkeypatch.setattr(worker,'time',SimpleNamespace(monotonic=monotonic))
    sd,state=device();base=sd.RawInputStream;callback=[];stop=threading.Event();events=[]
    class Stream(base):
        def __init__(self,**kw):super().__init__(**kw);callback.append(self.callback)
    sd.RawInputStream=Stream
    class Continuous(Engine):
        normal=0;resets=0;replay=0
        def reset(self):
            self.resets+=1;self.replay=100 if self.resets>1 else 0
        def feed(self,samples):
            if self.replay:self.replay-=1;return []
            self.normal+=1;now[0]+=.02
            if self.normal>=30000:stop.set()
            else:callback[0](bytes(640),320,None,False)
            return []
    engine=Continuous()
    listen(engine,sd,None,stop,[10000],lambda e,**kw:events.append((e,kw)))
    ds=[v['audio'] for e,v in events if e=='audio_diagnostic']
    assert 19<=len(ds)<=21 and all(valid_sample(d) for d in ds)
    final=ds[-1];assert final['final'] and final['callback_count']==30000
    assert final['consumed_frames']==30000*320 and final['queue_full_count']==0
    assert final['reset_count']>=9 and final['replay_feed_count']>=900
    assert state['closed'] and engine.released and not any(e=='detected' for e,_ in events)
    # Simüle600sn; gerçek wall-clock/native performans veya600sn mic PASS değildir.


def test_reset_replay_backpressure_is_distinguishable_from_device_overflow(monkeypatch):
    import nova.integrations.wake_listener_worker as worker
    now=[0.];monkeypatch.setattr(worker,'time',SimpleNamespace(monotonic=lambda:now[0]))
    sd,state=device();base=sd.RawInputStream;callbacks=[];events=[]
    class Stream(base):
        def __init__(self,**kw):super().__init__(**kw);callbacks.append(self.callback)
    sd.RawInputStream=Stream
    class Replay(Engine):
        resets=0
        def reset(self):
            self.resets+=1
            if self.resets==2:
                for _ in range(9):callbacks[0](bytes(640),320,None,False)
        def feed(self,samples):
            if self.resets==1:now[0]=61.;callbacks[0](bytes(640),320,None,False)
            return []
    with pytest.raises(WakeError,match='AUDIO_OVERFLOW'):
        listen(Replay(),sd,None,threading.Event(),[10000],lambda e,**kw:events.append((e,kw)))
    final=[v['audio'] for e,v in events if e=='audio_diagnostic'][-1]
    assert valid_sample(final) and final['first_error_kind']=='queue_full'
    assert final['consumer_stage_at_error']=='reset_replay' and final['reset_count']==1
    assert final['native_input_overflows']==0 and final['replay_feed_count']==1


@pytest.mark.parametrize('corrupt',[False,True])
def test_numeric_diagnostic_reaches_journal_without_handoff_or_sensitive_fields(monkeypatch,corrupt):
    import io,json,subprocess
    from uuid import uuid4
    from nova.integrations.wake_listener import WakeListener
    from nova.infrastructure.resource_journal import ResourceJournal
    from nova.api.calibration_schemas import Calibration
    from test_memory_calibration import memory
    sample=AudioCounters(16000,1).sample(0,final=True)
    if corrupt:sample['transcript']='PRIVATE'
    gen=str(uuid4())
    lines=[dict(event='ready',generation=gen),dict(event='audio_diagnostic',generation=gen,audio=sample),dict(event='shutdown_ready',generation=gen)]
    class Process:
        pid=123;returncode=None
        stdin=io.BytesIO();stdout=io.BytesIO(b''.join(json.dumps(v).encode()+b'\n' for v in lines));stderr=io.BytesIO()
        def poll(self):return self.returncode
        def wait(self,timeout):self.returncode=0
    monkeypatch.setattr(subprocess,'Popen',lambda *a,**kw:Process())
    j=ResourceJournal(system=memory,process=lambda pid:dict(valid=False,rss_mib=None,private_commit_mib=None))
    w=WakeListener(gen,None,journal=j)
    for reader in w.readers:reader.join(1)
    result=w.close();assert result['successful'] is not corrupt
    value=j.view();Calibration.model_validate(value)
    encoded=json.dumps(value);assert 'PRIVATE' not in encoded
    samples=[v['audio'] for v in value['events'] if v['audio'] is not None]
    assert len(samples)==(0 if corrupt else 1)
    if not corrupt:assert [e['event'] for e in w.poll()]==['ready']
    else:
        from pydantic import ValidationError
        row=value['events'][0];row.update(worker='wake',event='stage',audio=sample)
        with pytest.raises(ValidationError):Calibration.model_validate(value)
