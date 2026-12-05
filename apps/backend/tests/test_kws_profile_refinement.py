"""KWS-3B: bounded offline diagnostics; no capture or native-model fake PASS."""
import json
import threading
import pytest

from nova.integrations.kws_profile_cycles import ThreadCycles
from nova.integrations.kws_profile_timeline import Timeline
from nova.integrations.kws_offline_profile import Measurements,ProfileEngine,validate_config


def test_cycles_disabled_or_unsupported_never_load_windows_api():
    def forbidden():pytest.fail('No native API import')
    for enabled,platform,status in [(False,'win32','disabled'),(True,'linux','unsupported')]:
        c=ThreadCycles(enabled,platform,factory=forbidden)
        assert c.read() is None and c.status==status and c.reads==0


def test_raw_cycle_deltas_zero_and_large_values_are_not_converted_to_time():
    values=iter([0,0,2**63,2**63+123])
    c=ThreadCycles(True,'win32',factory=lambda:lambda:next(values))
    assert c.delta(c.read(),c.read())==0
    assert c.delta(c.read(),c.read())==123
    assert c.summary()['units']=='raw_cycles' and c.summary()['reads']==4


@pytest.mark.parametrize('value',[None,-1,True,2**64])
def test_invalid_native_values_latch_unavailable_without_repeated_queries(value):
    calls=[]
    c=ThreadCycles(True,'win32',factory=lambda:lambda:(calls.append(1) or value))
    assert c.read() is None and c.status=='api_failed'
    for _ in range(100):assert c.read() is None
    assert calls==[1] and c.failures==1


def test_api_creation_and_query_failure_do_not_log_error_text():
    def fail():raise OSError('private path or driver text')
    missing=ThreadCycles(True,'win32',factory=fail)
    failing=ThreadCycles(True,'win32',factory=lambda:fail)
    assert missing.read() is None and missing.status=='api_unavailable'
    assert failing.read() is None and failing.status=='api_failed'
    assert 'private' not in json.dumps([missing.summary(),failing.summary()])


def test_regression_or_wrong_thread_never_reports_a_fake_cycle_delta(monkeypatch):
    c=ThreadCycles(True,'win32',factory=lambda:lambda:100)
    assert c.delta(10,5) is None and c.status=='counter_regressed'
    d=ThreadCycles(True,'win32',factory=lambda:lambda:pytest.fail('wrong thread read'))
    monkeypatch.setattr(threading,'get_native_id',lambda:d.thread_id+1)
    assert d.read() is None and d.status=='wrong_thread'


def ctx(feed=0,phase='runtime'):
    return dict(feed_id=feed,frame_sequence=42,replay=False,reset_generation=1,
        consumer_stage='test',phase=phase)


def test_startup_observable_after_recent_eviction_but_no_runtime_slot_used():
    t=Timeline(16,80,1,clock=lambda:0.)
    t.record('model_load',0,[1200,500,500],ctx(phase='startup'))
    t.record('native_create',0,[100,0,0],ctx(phase='startup'))
    for _ in range(100):t.record('native_ready',0,[1,0,0],ctx(1))
    s=t.summary()
    assert s['startup_outlier_count']==2 and s['triggers']==0 and s['windows']==[]
    assert {r['stage'] for r in s['startup_outliers']}=={'model_load','native_create'}
    t.record('native_decode',0,[200,10,10],ctx(1))
    assert t.summary()['windows'][0]['representative']['stage']=='native_decode'


def test_nested_outliers_share_one_window_keep_native_and_complete_evidence():
    t=Timeline(16,80,2,clock=lambda:0.)
    for _ in range(8):t.record('native_ready',0,[1,0,0],ctx(1))
    for stage,ms in [('native_decode',100),('engine_feed',110),('complete_feed',120)]:
        t.record(stage,0,[ms,1,2],ctx(1),thread_cycles=123,cycle_status='ready')
    for _ in range(20):t.record('native_ready',0,[1,0,0],ctx(2))
    s=t.summary();assert s['triggers']==1 and s['runtime_outlier_events']==3 and s['coalesced_outlier_events']==2
    w=s['windows'][0]
    assert w['trigger_count']==3 and len(w['events'])<=17
    assert w['representative']['stage']=='complete_feed'
    assert w['native_representative']['stage']=='native_decode'
    assert w['native_representative']['thread_cycles']==123


def test_many_nested_outliers_and_startup_records_remain_bounded():
    t=Timeline(16,80,4,clock=lambda:0.)
    for _ in range(500):t.record('model_load',0,[200,1,1],ctx(phase='startup'))
    for i in range(500):t.record('native_decode',0,[100+i,1,1],ctx(1))
    s=t.summary();assert len(s['startup_outliers'])==4 and len(s['recent'])==16
    assert len(s['windows'])==1 and len(s['windows'][0]['events'])<=17
    assert s['windows'][0]['native_representative']['wall_ms']==599
    assert s['coalesced_outlier_events']==499


@pytest.mark.parametrize('windows',[0,1,4])
def test_distinct_active_feeds_and_no_feed_spans_never_merge(windows):
    t=Timeline(32,80,windows,clock=lambda:0.)
    for feed in (1,1,2,2,0,0):t.record('native_decode',0,[100,0,0],ctx(feed))
    s=t.summary();assert s['triggers']==4 and s['coalesced_outlier_events']==2
    assert len(s['windows'])<=windows


def test_measurements_cycles_phase_and_feed_forwarding_keep_old_timers():
    m=Measurements(dict(timeline_events=64));now=[0.];ticks=iter(range(100,10000,10))
    m.cycles=ThreadCycles(True,'win32',factory=lambda:lambda:next(ticks))
    m.start=lambda:(now[0],now[0]/10,now[0]/5)
    m.timeline.clock=lambda:now[0];m.timeline.started=0.
    def bump():now[0]+=.1
    class Raw:
        def reset(self):m.call('native_create',bump)
        def feed(self,samples):m.call('native_decode',bump);return []
        def release_stream(self):pass
    e=ProfileEngine(Raw(),m,'baseline',threading.Event())
    e.reset();assert m.timeline.summary()['windows']==[]
    m.frame_sequence=42;e.feed(None);e.reset();e.feed(None)
    rows=m.timeline.summary()['recent']
    active=[r for r in rows if r['stage'] in ('native_decode','engine_feed','complete_feed')]
    assert {r['feed_id'] for r in active}=={1,2}
    assert all(r['phase']=='runtime' and r['frame_sequence']==42 and type(r['thread_cycles']) is int for r in active)
    assert all(r['feed_id']==0 for r in rows if r['stage'] in ('native_create','reset'))
    s=m.summary()['engine_feed']
    assert s['thread_ms']['p50']>0 and s['process_ms']['p50']>0 and s['thread_cycles']['valid_calls']==2
    assert m.active_feed_id==0 and m.cycles.status=='ready'


def test_cycles_config_is_explicit_boolean_and_legacy_default_is_off():
    c=dict(scenario='baseline',seconds=1,chunks=1,detail=False)
    validate_config(c)
    for v in (True,False):validate_config({**c,'cycles':v})
    with pytest.raises(ValueError):validate_config({**c,'cycles':1})
    assert Measurements().cycles.status=='disabled'


def test_cycle_api_failure_preserves_other_metrics_and_does_not_swallow_engine_error():
    from nova.integrations.wake_poc import WakeError
    m=Measurements(dict(timeline_events=32))
    def fail():raise OSError('no private text in diagnostic')
    m.cycles=ThreadCycles(True,'win32',factory=lambda:fail)
    assert m.call('native_ready',lambda:False) is False
    e=ProfileEngine(type('Raw',(),{'feed':lambda *a:(_ for _ in ()).throw(WakeError('AUDIO_OVERFLOW'))})(),m,'baseline',threading.Event())
    with pytest.raises(WakeError,match='AUDIO_OVERFLOW'):e.feed(None)
    assert m.active_feed_id==0 and m.cycles.status=='api_failed'
    assert m.summary()['engine_feed']['thread_cycles']['valid_calls']==0
    assert m.summary()['engine_feed']['count']==1
    assert all(r['thread_cycles'] is None for r in m.timeline.recent)
    assert 'private' not in json.dumps(m.timeline.summary())


def test_fast_native_evidence_survives_when_only_outer_feed_is_slow():
    for native_first in (True,False):
        t=Timeline(16,80,1,clock=lambda:0.)
        if native_first:t.record('native_decode',0,[12,1,1],ctx(1))
        t.record('injected_consumer_wait',0,[331,0,0],ctx(1))
        if not native_first:t.record('native_decode',0,[12,1,1],ctx(1))
        t.record('complete_feed',0,[344,1,1],ctx(1))
        for _ in range(100):t.record('native_ready',0,[1,0,0],ctx(2))
        w=t.summary()['windows'][0]
        assert w['native_representative']['stage']=='native_decode'
        assert w['native_representative']['wall_ms']==12
        assert w['representative']['wall_ms']==344 and w['trigger_count']==2
