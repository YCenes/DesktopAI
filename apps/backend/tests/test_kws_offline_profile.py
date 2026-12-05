"""M5 profiler doğrulaması fake engine/sentetik kaynak; gerçek SDK ölçümü ayrı CLI'dadır."""
import json
import threading
import pytest
from nova.integrations.kws_offline_profile import Distribution,Measurements,ProfileEngine,synthetic_cycle,paced,validate_config


def test_bounded_distribution_exact_quantiles_and_thresholds():
    d=Distribution(limit=128)
    for i in range(100):d.add(i*2.,i*1.,i*1.5,seq=i)
    s=d.summary()
    assert s['wall_ms']['p50']==99 and s['wall_ms']['p95']==pytest.approx(188.1)
    assert s['above_80_ms']==59 and s['above_120_ms']==39 and s['above_160_ms']==19
    assert s['quantile_mode']=='exact' and s['max_call']['sequence']==99


def test_reservoir_and_outliers_do_not_grow_unbounded_or_accept_nan():
    d=Distribution(limit=10)
    for i in range(1000):d.add(float(i),0.,0.,i)
    s=d.summary();assert s['retained']==10 and len(s['outliers'])==64 and s['quantile_mode']=='reservoir_estimate'
    assert s['max_call']['wall_ms']==999
    with pytest.raises(ValueError):d.add(float('nan'),0.,0.)


@pytest.mark.parametrize('key,value',[('scenario','shell'),('seconds',181),('seconds',True),('chunks',30001),('detail','yes'),('path','private')])
def test_closed_config_does_not_offer_paths_tools_or_unbounded_run(key,value):
    c=dict(scenario='baseline',seconds=1,chunks=10,detail=False);c[key]=value
    with pytest.raises(ValueError):validate_config(c)


def test_fixture_is_deterministic_bounded_and_synthetic():
    a=synthetic_cycle();b=synthetic_cycle()
    assert a==b and len(a)==100 and all(len(x)==640 for x in a)


def test_paced_synthetic_source_closes_without_opening_audio_sdk():
    class Raw:
        def reset(self):pass
        def feed(self,samples):return []
        def release_stream(self):pass
    m=Measurements();stop=threading.Event();e=ProfileEngine(Raw(),m,'baseline',stop);events=[]
    source=paced(e,m,synthetic_cycle(),1,stop,lambda kind,**v:events.append((kind,v)))
    assert source['produced']==50 and source['thread_stopped']
    audio=[v['audio'] for k,v in events if k=='audio_diagnostic'][-1]
    assert audio['final'] and audio['queue_full_count']==0 and m.data['engine_feed'].count==50
    assert 'transcript' not in json.dumps(m.summary())


@pytest.mark.parametrize('name',['sounddevice','pyaudio','soundcard'])
def test_hardware_import_is_rejected_before_loading_sdk(monkeypatch,name):
    import sys,importlib
    from nova.integrations.kws_offline_profile import HardwareImportBlocker
    monkeypatch.delitem(sys.modules,name,raising=False)
    monkeypatch.setattr(sys,'meta_path',[HardwareImportBlocker(),*sys.meta_path])
    with pytest.raises(RuntimeError,match='HARDWARE_IMPORT_FORBIDDEN'):importlib.import_module(name)


def test_default_cli_does_not_spawn_worker_or_load_model(monkeypatch,capsys):
    import importlib.util,sys,subprocess
    from pathlib import Path
    root=Path(__file__).resolve().parents[3]
    spec=importlib.util.spec_from_file_location('offline_runner',root/'scripts/kws_offline_profile.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    monkeypatch.setattr(sys,'argv',['kws_offline_profile.py'])
    monkeypatch.setattr(subprocess,'Popen',lambda *a,**kw:pytest.fail('No --run, no worker'))
    assert module.main()==0 and 'Kapalı' in capsys.readouterr().out


def test_detail_wrappers_call_the_same_production_feed_once_and_unwrap_native_stream():
    from types import SimpleNamespace
    import numpy as np
    from nova.integrations.wake_poc import WakeEngine
    calls=[]
    class Stream:
        def accept_waveform(self,rate,data):calls.append('accept')
    class Spotter:
        ready=True
        def __init__(self):self.keyword_spotter=SimpleNamespace(get_result=self.result)
        def create_stream(self):return Stream()
        def is_ready(self,s):assert isinstance(s,Stream);return self.ready
        def decode_stream(self,s):assert isinstance(s,Stream);calls.append('decode');self.ready=False
        def result(self,s):assert isinstance(s,Stream);calls.append('result');return SimpleNamespace(keyword='',timestamps=[])
        def reset_stream(self,s):calls.append('reset_result')
    raw=WakeEngine.__new__(WakeEngine);raw.kws=Spotter();raw.stream=None;raw.expected='HEY_JARVIS'
    m=Measurements();e=ProfileEngine(raw,m,'repeated',threading.Event(),detail=True)
    assert e.feed(np.zeros(320,dtype=np.float32))==[]
    assert calls==['accept','decode','result']
    assert m.data['engine_feed'].count==1 and m.data['native_decode'].count==1 and m.data['native_ready'].count==2
    raw.close();assert raw.kws is None and raw.stream is None


def test_unpaced_replay_is_bounded_and_cancel_does_not_repeat_requests():
    from nova.integrations.kws_offline_profile import unpaced
    class Raw:
        calls=0
        def reset(self):pass
        def feed(self,samples):self.calls+=1;return []
        def release_stream(self):pass
    raw=Raw();m=Measurements();stop=threading.Event();e=ProfileEngine(raw,m,'replay',stop)
    r=unpaced(e,m,synthetic_cycle(),3001,'replay',stop)
    assert r['processed']==3001 and raw.calls==3101 and m.data['replay_total'].count==1
    stop.set();r=unpaced(e,m,synthetic_cycle(),100,'replay',stop)
    assert r['processed']==0 and raw.calls==3101


def test_overflow_cleanup_drain_is_not_counted_as_consumed_queue_age():
    from nova.integrations.wake_poc import WakeError
    class Raw:
        def reset(self):pass
        def feed(self,samples):return []
        def release_stream(self):pass
    m=Measurements();stop=threading.Event();e=ProfileEngine(Raw(),m,'delay',stop);events=[]
    with pytest.raises(WakeError,match='AUDIO_OVERFLOW'):
        paced(e,m,synthetic_cycle(),2,stop,lambda kind,**v:events.append((kind,v)))
    audio=[v['audio'] for k,v in events if k=='audio_diagnostic'][-1]
    assert audio['first_error_kind']=='queue_full' and audio['queue_high_water']==8
    assert m.data['queue_age'].count==audio['consumed_frames']//320
