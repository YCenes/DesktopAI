from types import SimpleNamespace
import threading
import time
import pytest
from nova.integrations.wake_listener_worker import listen
from nova.integrations.wake_poc import WakeError


class Engine:
    def reset(self):pass
    def feed(self,samples):return [{'keyword':'HEY_JARVIS'}]
    def release_stream(self):self.released=True


def device(mode='ok'):
    state={'opened':False,'closed':False,'aborted':False}
    class Stream:
        samplerate=16000;channels=1
        def __init__(self,**kwargs):self.callback=kwargs['callback']
        def start(self):
            state['opened']=True
            if mode=='format':self.channels=2
            for _ in range(12 if mode=='overflow' else 1):
                self.callback(bytes(640),320,None,False)
        def abort(self):state['aborted']=True
        def close(self):state['closed']=True
    sd=SimpleNamespace(default=SimpleNamespace(device=[0,0]),query_hostapis=lambda:[{'name':'fake'}],
        query_devices=lambda:[dict(name='synthetic',hostapi=0,max_input_channels=1,default_samplerate=16000)],
        check_input_settings=lambda **kwargs:None,RawInputStream=Stream)
    return sd,state


def test_detect_event_only_after_stream_closed():
    sd,state=device();engine=Engine();events=[]
    def emit(kind,**extra):
        if kind=='detected':assert state['closed'] and state['aborted'] and engine.released
        events.append(kind)
    listen(engine,sd,None,threading.Event(),[time.monotonic()+3],emit)
    assert [e for e in events if e!='audio_diagnostic']==['listening','detected']


@pytest.mark.parametrize('mode',['overflow','format'])
def test_invalid_capture_never_emits_detection_and_releases(mode):
    sd,state=device(mode);engine=Engine();events=[]
    with pytest.raises(WakeError):listen(engine,sd,None,threading.Event(),[time.monotonic()+3],lambda e,**kw:events.append(e))
    assert state['closed'] and state['aborted'] and engine.released and 'detected' not in events


def test_missing_device_never_opens_stream():
    sd,state=device()
    with pytest.raises(WakeError):listen(Engine(),sd,99,threading.Event(),[time.monotonic()+3],lambda *a,**kw:None)
    assert not state['opened']


def test_reused_device_index_with_different_identity_is_denied():
    sd,state=device()
    with pytest.raises(WakeError,match='MIC_DEVICE_CHANGED'):
        listen(Engine(),sd,0,threading.Event(),[time.monotonic()+3],lambda *a,**kw:None,
               identity=dict(id=0,name='previous synthetic',host_api='fake'))
    assert not state['opened']


def test_expired_lease_cleans_native_resources():
    sd,state=device();engine=Engine()
    with pytest.raises(WakeError):listen(engine,sd,None,threading.Event(),[0],lambda *a,**kw:None)
    assert state['closed'] and engine.released


def test_disconnect_no_callback_fails_closed():
    sd,state=device();base=sd.RawInputStream
    class Disconnected(base):
        def start(self):state['opened']=True
    sd.RawInputStream=Disconnected
    with pytest.raises(WakeError,match='MIC_DISCONNECTED'):
        listen(Engine(),sd,None,threading.Event(),[time.monotonic()+3],lambda *a,**kw:None)
    assert state['closed']


@pytest.mark.parametrize('code,ack,forced,success',[(0,True,False,True),(3221225477,True,False,False),(0,False,False,False),(0,True,True,False)])
def test_transport_requires_zero_ack_and_no_forced_kill(code,ack,forced,success):
    import subprocess
    from nova.integrations.wake_listener import WakeListener
    order=[]
    class Pipe:
        def close(self):order.append('eof')
    class Process:
        stdin=Pipe();stdout=Pipe();stderr=Pipe();returncode=code
        waits=0
        def wait(self,timeout):
            assert 'eof' in order
            self.waits+=1
            if forced and self.waits==1:raise subprocess.TimeoutExpired('fixed worker',timeout)
        def kill(self):order.append('kill')
    w=WakeListener.__new__(WakeListener)
    w.closed=False;w.error=False;w.ack=ack;w.process=Process()
    w._write=lambda data:order.append('stop')
    w.readers=[SimpleNamespace(join=lambda timeout:None,is_alive=lambda:False)]
    result=w.close()
    assert result['successful'] is success and result['exit_code']==code and result['forced']==forced
    assert order[:2]==['stop','eof'] and w.close() is result


def test_stop_before_listen_does_not_acquire_device():
    sd,state=device();stop=threading.Event();stop.set();events=[]
    listen(Engine(),sd,None,stop,[time.monotonic()+3],lambda e,**kw:events.append(e))
    assert not state['opened'] and not events


def test_stop_during_inference_suppresses_late_detection_and_releases():
    sd,state=device();stop=threading.Event();events=[]
    class StopDuringFeed(Engine):
        def feed(self,samples):
            stop.set()
            return super().feed(samples)
    engine=StopDuringFeed()
    listen(engine,sd,None,stop,[time.monotonic()+3],lambda e,**kw:events.append(e))
    assert state['closed'] and state['aborted'] and engine.released
    assert 'detected' not in events


def test_stop_during_stream_creation_closes_without_start():
    sd,state=device();stop=threading.Event();base=sd.RawInputStream
    class CancelCreate(base):
        def __init__(self,**kw):
            super().__init__(**kw);stop.set()
    sd.RawInputStream=CancelCreate
    listen(Engine(),sd,None,stop,[time.monotonic()+3],lambda *a,**kw:None)
    assert not state['opened'] and state['closed']


def test_stop_during_device_release_suppresses_detection():
    sd,state=device();stop=threading.Event();base=sd.RawInputStream;events=[]
    class StopOnClose(base):
        def close(self):
            super().close();stop.set()
    sd.RawInputStream=StopOnClose
    listen(Engine(),sd,None,stop,[time.monotonic()+3],lambda e,**kw:events.append(e))
    assert state['closed'] and 'detected' not in events
