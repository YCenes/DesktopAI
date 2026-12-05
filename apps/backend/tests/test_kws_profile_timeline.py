"""Offline-only diagnostic: fake clock/barrier, sentetik PCM; gerçek capture yok."""
import json
import queue
import threading
from types import SimpleNamespace

import pytest

from nova.integrations.kws_offline_profile import Measurements,ProfileQueue,ProfileEngine,validate_config
from nova.integrations.kws_profile_timeline import Timeline,ResourceSampler


def measured():
    now=[0.]
    m=Measurements(dict(timeline_events=64,outlier_ms=80,outlier_windows=2))
    m.timeline=Timeline(64,80,2,clock=lambda:now[0])
    m.start=lambda:(now[0],now[0]/10,now[0]/5)
    return m,now


def test_correlated_native_stages_keep_unique_replay_feed_and_frame_identifiers():
    import numpy as np
    from nova.integrations.wake_poc import WakeEngine
    class Stream:
        def accept_waveform(self,*args):pass
    class Spotter:
        def __init__(self):
            self.ready=False
            self.keyword_spotter=SimpleNamespace(get_result=lambda s:SimpleNamespace(keyword='',timestamps=[]))
        def create_stream(self):return Stream()
        def is_ready(self,s):result=self.ready;self.ready=False;return result
        def decode_stream(self,s):pass
        def reset_stream(self,s):pass
    raw=WakeEngine.__new__(WakeEngine);raw.kws=Spotter();raw.expected='HEY_JARVIS';raw.stream=None
    m=Measurements(dict(timeline_events=64));e=ProfileEngine(raw,m,'baseline',threading.Event(),detail=True)
    m.frame_sequence=42
    for replay in (False,True):
        m.replaying=replay;raw.kws.raw.ready=True
        e.feed(np.zeros(320,dtype=np.float32))
    rows=m.timeline.summary()['recent']
    for feed in (1,2):
        relevant=[r for r in rows if r['feed_id']==feed]
        assert {'native_accept','native_ready','native_decode','native_result','engine_feed','complete_feed'}<={r['stage'] for r in relevant}
        assert all(r['frame_sequence']==42 and r['replay']==(feed==2) for r in relevant)
        assert all(r['consumer_stage']==r['stage'] for r in relevant)
    assert len({r['span_id'] for r in rows})==len(rows)
    assert 'keyword' not in json.dumps(rows) and 'timestamps' not in json.dumps(rows)
    raw.close()


def test_queue_oldest_age_survives_unconsumed_backlog_and_snapshot_is_numeric():
    m,now=measured();q=ProfileQueue(m,maxsize=8)
    q.put_nowait((0.,bytearray(640),320));now[0]=.1
    q.put_nowait((.1,bytearray(640),320))
    before=q.probe();assert before==dict(depth=2,high_water=2,oldest_age_ms=100)
    m.call('native_decode',lambda:now.__setitem__(0,.331))
    r=m.timeline.recent[-1]
    assert r['end_ms']-r['start_ms']==pytest.approx(r['wall_ms'])
    assert r['queue_before']==before and r['queue_after']['oldest_age_ms']==331
    q.get();assert q.probe()['oldest_age_ms']==pytest.approx(231)
    assert r['queue_after']['depth']==2  # Snapshot sonraki dequeue ile değişmez.


@pytest.mark.parametrize('arrivals,overflow',[(0,False),(4,False),(16,True)])
def test_deterministic_consumer_delay_production_gap_and_stop_contract(monkeypatch,arrivals,overflow):
    from test_wake_listener import device
    from nova.integrations import wake_listener_worker as worker
    from nova.integrations.kws_audio_diagnostics import AudioCounters
    from nova.integrations.wake_poc import WakeError
    m,now=measured();stop=threading.Event();events=[];callback=[];entered=threading.Event();produced=threading.Event()
    sd,state=device();base=sd.RawInputStream
    class Stream(base):
        def __init__(self,**kw):super().__init__(**kw);callback.append(self.callback)
    sd.RawInputStream=Stream
    monkeypatch.setattr(worker,'queue',SimpleNamespace(Queue=lambda *a,**kw:ProfileQueue(m,*a,**kw),Empty=queue.Empty,Full=queue.Full))
    monkeypatch.setattr(worker,'AudioCounters',lambda rate,channels:AudioCounters(rate,channels,clock=lambda:now[0],thread_clock=lambda:0.,process_clock=lambda:0.))
    def produce():
        assert entered.wait(2)
        try:
            for i in range(arrivals):
                now[0]=(i+1)*.02;callback[0](bytes(640),320,None,False)
            stop.set()  # Stop, overflow'u başarıya çevirmemeli.
        finally:produced.set()
    class Raw:
        def reset(self):pass
        def release_stream(self):pass
        def feed(self,samples):
            entered.set();assert produced.wait(2);return []
    e=ProfileEngine(Raw(),m,'baseline',stop);thread=threading.Thread(target=produce);thread.start()
    try:
        if overflow:
            with pytest.raises(WakeError,match='AUDIO_OVERFLOW'):
                worker.listen(e,sd,None,stop,[1e9],lambda k,**v:events.append((k,v)))
        else:worker.listen(e,sd,None,stop,[1e9],lambda k,**v:events.append((k,v)))
    finally:thread.join(2)
    assert not thread.is_alive() and state['closed'] and state['aborted']
    final=[v['audio'] for k,v in events if k=='audio_diagnostic'][-1]
    assert final['final'] and final['queue_depth']==0
    assert final['queue_full_count']==(8 if overflow else 0)
    assert final['rejected_frames']==(2560 if overflow else 0)
    assert final['first_error_kind']==('queue_full' if overflow else None)
    assert not any(k=='detected' for k,_ in events)
    r=next(r for r in m.timeline.recent if r['stage']=='engine_feed')
    assert r['feed_id']==1 and r['queue_after']['depth']==min(arrivals,8)
    assert r['wall_ms']==pytest.approx(arrivals*20)


def test_outlier_pre_and_post_events_remain_bounded_and_eviction_visible():
    t=Timeline(16,80,2,clock=lambda:1.)
    ctx=dict(feed_id=1,frame_sequence=2,replay=False,reset_generation=1,consumer_stage='engine_feed')
    for i in range(100):t.record('engine_feed',0.,[100. if i in (10,30,50) else 1.,0.,0.],{**ctx,'feed_id':i+1})
    s=t.summary()
    assert s['origin_monotonic_s']==1.
    assert s['events_total']==100 and len(s['recent'])==16 and s['recent_evicted']==84
    assert s['triggers']==3 and s['windows_evicted']==1 and len(s['windows'])==2
    assert [w['trigger_event_id'] for w in s['windows']]==[31,51]
    assert all(len(w['events'])==17 and w['remaining']==0 for w in s['windows'])
    assert [r['event_id'] for r in s['windows'][0]['events']]==list(range(23,40))


@pytest.mark.parametrize('key,value',[('timeline_events',257),('timeline_events',True),('outlier_windows',5),('outlier_ms',0),('delay_ms',501)])
def test_new_config_is_bounded_and_cannot_enable_arbitrary_options(key,value):
    c=dict(scenario='baseline',seconds=1,chunks=1,detail=False);c[key]=value
    with pytest.raises(ValueError):validate_config(c)


def test_disabled_timeline_never_probes_queue_or_resources():
    m=Measurements()
    m.timeline.queue=m.timeline.resource=lambda:pytest.fail('disabled diagnostic probe')
    assert m.call('engine_feed',lambda:3)==3
    assert m.timeline.summary()['events_total']==0


def test_resource_sampler_is_bounded_released_and_error_is_visible():
    calls=[];ready=threading.Event()
    def sample():
        calls.append(1)
        if len(calls)==3:ready.set();s.stop.set()
        if len(calls)==2:raise OSError('private text must not be logged')
        return dict(valid=True,rss_mib=50.)
    s=ResourceSampler(sample,interval=0,limit=2);s.start()
    assert ready.wait(2);s.close()
    assert not s.thread.is_alive() and len(s.rows)==2
    assert s.rows[0]['valid'] is False and 'private' not in json.dumps(list(s.rows))


def test_maximum_timeline_payload_fits_existing_bounded_ipc_line():
    t=Timeline(256,1,4,clock=lambda:1000.)
    t.queue=lambda:dict(depth=8,high_water=8,oldest_age_ms=330.)
    t.resource=lambda:dict(sample_id=123,monotonic_s=1.,duration_ms=.1,valid=True,
        available_mib=1000.,commit_headroom_mib=3000.,rss_mib=50.,private_commit_mib=60.,page_faults_total=2000)
    for i in range(600):t.record('native_decode',999.,[330.,5.,10.],dict(feed_id=i,frame_sequence=i,replay=False,reset_generation=1,consumer_stage='native_decode'))
    assert len(json.dumps(t.summary()).encode())<400000  # 524288 transport limit içinde result için pay.


def test_replay_group_records_real_entry_queue_not_end_as_before():
    m,now=measured();q=ProfileQueue(m,maxsize=8)
    class Raw:
        def reset(self):pass
        def release_stream(self):pass
        def feed(self,samples):return []
    e=ProfileEngine(Raw(),m,'replay',threading.Event())
    e.reset();e.reset()  # İkinci explicit reset bir replay group açar.
    q.put_nowait((0.,bytearray(640),320));now[0]=.1
    m.replaying=True;e.feed(None)
    m.replaying=False;e.feed(None)
    group=next(r for r in m.timeline.recent if r['stage']=='replay_total')
    assert group['queue_before']['depth']==0 and group['queue_after']['depth']==1
    assert group['replay'] and group['reset_generation']==2
    assert group['consumer_stage']=='replay_total'
