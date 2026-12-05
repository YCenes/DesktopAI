"""Kontrollü thread/barrier + sentetik PCM; native ses/model veya sleep tahmini yok."""
import threading
from types import SimpleNamespace
import pytest
from nova.domain.kws_audio import valid_sample,valid_context
from nova.integrations.kws_audio_diagnostics import AudioCounters
from nova.integrations.wake_listener_worker import listen
from nova.integrations.wake_poc import WakeError
from test_wake_listener import device,Engine


@pytest.mark.parametrize('hit',[False,True])
@pytest.mark.parametrize('cancel',[False,True])
def test_separate_producer_continues_during_331ms_inference_and_preserves_first_gap(monkeypatch,hit,cancel):
    import nova.integrations.wake_listener_worker as worker
    now=[0.];cpu=[0.,0.];created=[];callback=[];events=[];stop=threading.Event()
    entered,produced=threading.Event(),threading.Event()
    def factory(rate,channels):
        c=AudioCounters(rate,channels,clock=lambda:now[0],thread_clock=lambda:cpu[0],process_clock=lambda:cpu[1])
        created.append(c);return c
    monkeypatch.setattr(worker,'AudioCounters',factory)
    sd,state=device();base=sd.RawInputStream
    class Stream(base):
        def __init__(self,**kw):super().__init__(**kw);callback.append(self.callback)
    sd.RawInputStream=Stream
    def produce():
        assert entered.wait(2)
        try:
            for n in range(1,17):
                now[0]=n*.020;callback[0](bytes(640),320,None,False)
            now[0]=.331;cpu[:]=[.005,.010]
            if cancel:stop.set()
        finally:produced.set()
    thread=threading.Thread(target=produce)
    class Stalled(Engine):
        def feed(self,samples):
            entered.set();assert produced.wait(2)
            return [{'keyword':'HEY_JARVIS'}] if hit else []
    thread.start()
    try:
        with pytest.raises(WakeError,match='AUDIO_OVERFLOW'):
            listen(Stalled(),sd,None,stop,[1000000000],lambda e,**kw:events.append((e,kw)))
    finally:thread.join(2)
    assert not thread.is_alive() and state['closed'] and state['aborted']
    assert not any(e=='detected' for e,_ in events)
    d=[v['audio'] for e,v in events if e=='audio_diagnostic'][-1];c=d['timing_context']
    assert valid_sample(d) and d['first_error_kind']=='queue_full' and d['consumer_stage_at_error']=='inference'
    assert d['queue_high_water']==8 and d['queue_full_count']==8 and d['rejected_frames']==2560
    assert d['native_status_count']==0 and d['oversize_count']==0
    assert d['first_error_ms']==pytest.approx(180)
    assert c['overlap_feed_seq']==1 and c['overlap_feed_wall_ms']==pytest.approx(331)
    assert c['overlap_feed_thread_ms']==pytest.approx(5) and c['overlap_feed_process_ms']==pytest.approx(10)
    assert c['overlap_feed_start_ms']<=d['first_error_ms']<=c['overlap_feed_end_ms']
    assert c['error_callback_start_ms']==pytest.approx(180)
    assert d['final'] and d['queue_depth']==0


def test_max_callback_is_not_silently_assumed_to_be_first_error_callback():
    now=[0.];c=AudioCounters(16000,1,clock=lambda:now[0])
    begin=c.callback(320);now[0]=.011517;c.callback_end(begin)
    now[0]=5.;begin=c.callback(320);c.fail('queue_full','queue');now[0]=5.0001;c.callback_end(begin)
    v=c.sample(0,True);ctx=v['timing_context']
    assert valid_sample(v) and ctx['max_callback_start_ms']==0
    assert ctx['error_callback_start_ms']==5000 and ctx['error_callback_end_ms']==pytest.approx(5000.1)
    assert ctx['overlap_feed_seq'] is None
    legacy=dict(v);legacy.pop('timing_context');assert valid_sample(legacy)
    assert not valid_context({**ctx,'transcript':'PRIVATE'})
    assert not valid_context({**ctx,'overlap_feed_thread_ms':float('nan')})


def test_late_ticket_observation_cannot_attach_an_earlier_error_to_a_new_feed():
    now=[0.];c=AudioCounters(16000,1,clock=lambda:now[0])
    now[0]=.001;c.fail('queue_full','queue')
    now[0]=.010
    class Engine:
        def feed(self,samples):
            # Callback latch ile pointer okuması arasındaki olası thread ilerlemesi.
            c.error_feed=c.inflight;now[0]=.020;return []
    c.feed(Engine(),None)
    v=c.sample(0,True)
    assert valid_sample(v) and v['timing_context']['overlap_feed_seq'] is None


@pytest.mark.parametrize('mode',['normal','experimental_low_memory'])
def test_idle_wake_factory_has_identical_arguments_and_no_speech_load(low,mode):
    # Gerçek set_memory_mode, M3A recycler gate ve WakeService; tüm audio/SDK port'ları fake.
    from nova.application.wake import WakeService
    from test_wake_service import Worker
    voice,speech,children,runtime=low;args=[]
    voice.set_memory_mode(mode)
    def factory(generation,device,identity=None):
        args.append((device,identity));return Worker(generation)
    wake=WakeService(voice,factory,lambda:1000.,'Hey Jarvis',clock=lambda:0.)
    wake._loop=lambda:None
    try:
        wake.configure(True,True);wake.tick();wake.tick()
        assert args==[(None,None)] and wake.state=='LISTENING_FOR_WAKE_WORD'
        assert not children and speech.process is None and runtime.service is None
        assert not voice.cleanup_active and not voice.audio.active and voice.last_cleanup is None
    finally:wake.close()


from test_low_memory_voice import low  # pytest fixture: kendi temp SQLite/fake speech child'ları
from test_speech_recycling import engine
