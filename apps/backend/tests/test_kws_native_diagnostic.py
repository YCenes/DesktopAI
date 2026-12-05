"""KWS-3C fake audio + real filesystem/IPC; no microphone, speaker or cloud."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from nova.integrations.kws_native_diagnostic import (OneShotDiagnostic,developer_plan,
    NativeDiagnostic,safe_directory,validate_plan,valid_metadata,write_report,LIMIT)


def plan():return dict(run_id=uuid4().hex,cycles=False,seconds=60)


def raw_engine():
    from nova.integrations.wake_poc import WakeEngine
    class Stream:
        def accept_waveform(self,*args):pass
    class Spotter:
        def __init__(self):self.keyword_spotter=SimpleNamespace(get_result=lambda s:SimpleNamespace(keyword='',timestamps=[]))
        def create_stream(self):return Stream()
        def is_ready(self,s):return False
        def decode_stream(self,s):pass
        def reset_stream(self,s):pass
    raw=WakeEngine.__new__(WakeEngine);raw.kws=Spotter();raw.stream=raw.kws.create_stream();raw.expected='HEY_JARVIS'
    return raw


@pytest.fixture
def recorder(tmp_path,monkeypatch):
    import nova.integrations.kws_offline_profile as profile
    monkeypatch.setattr(profile,'runtime_identity',lambda:dict(version='fake',worker_pid=os.getpid()))
    p=plan();safe_directory(p['run_id'],root=tmp_path,create=True)
    r=NativeDiagnostic(p,root=tmp_path,resources=lambda:dict(valid=True,rss_mib=10.))
    yield r
    r.freeze('test_cleanup');r.sampler.close()


def test_explicit_dev_gate_defaults_and_rejects_non_development():
    assert developer_plan({}) is None
    with pytest.raises(ValueError):developer_plan({'NOVA_KWS_NATIVE_DIAGNOSTIC':'1'})
    with pytest.raises(ValueError):developer_plan({'NOVA_KWS_NATIVE_DIAGNOSTIC':'yes','NOVA_KWS_DIAGNOSTIC_DEV_HOST':'1'})
    p=developer_plan({'NOVA_KWS_NATIVE_DIAGNOSTIC':'1','NOVA_KWS_DIAGNOSTIC_DEV_HOST':'1'})
    assert validate_plan(p.take()) and p.take() is None


def test_only_one_factory_ticket_under_concurrency():
    p=OneShotDiagnostic();values=[]
    ts=[threading.Thread(target=lambda:values.append(p.take())) for _ in range(12)]
    for t in ts:t.start()
    for t in ts:t.join(2)
    assert sum(v is not None for v in values)==1


@pytest.mark.parametrize('bad',['../other','C:\\Windows','',uuid4().hex+'/other','A'*32])
def test_report_paths_never_accept_user_paths(tmp_path,bad):
    with pytest.raises(ValueError):safe_directory(bad,root=tmp_path,create=True)


def test_existing_run_and_reparse_directory_are_refused(tmp_path):
    p=plan();safe_directory(p['run_id'],root=tmp_path,create=True)
    with pytest.raises(FileExistsError):safe_directory(p['run_id'],root=tmp_path,create=True)
    with pytest.raises(ValueError):validate_or_raise({**p,'seconds':600})


def validate_or_raise(p):
    if not validate_plan(p):raise ValueError()


def test_symlink_rejected_before_any_report_write(tmp_path):
    target=tmp_path/'outside';target.mkdir();smoke=tmp_path/'.nova-smoke'
    try:smoke.symlink_to(target,target_is_directory=True)
    except OSError:pytest.skip('OS symlink creation privilege unavailable; reparse attribute test separate')
    with pytest.raises(ValueError):safe_directory(uuid4().hex,root=tmp_path,create=True)
    assert list(target.iterdir())==[]


def test_reparse_attribute_is_refused_without_symlink_privilege(tmp_path,monkeypatch):
    base=Path.lstat
    def fake(p):
        s=base(p)
        if p==tmp_path:return SimpleNamespace(st_mode=s.st_mode,st_file_attributes=0x400)
        return s
    monkeypatch.setattr(Path,'lstat',fake)
    with pytest.raises(ValueError):safe_directory(uuid4().hex,root=tmp_path,create=True)


def test_atomic_bounded_export_cannot_replace_existing_file(tmp_path):
    p=plan();d=safe_directory(p['run_id'],root=tmp_path,create=True)
    value=dict(timeline=dict(recent=[]),safe=123)
    meta=write_report(p,value,root=tmp_path)
    payload=(d/'report.json').read_bytes()
    assert meta['sha256']==hashlib.sha256(payload).hexdigest() and meta['bytes']==len(payload)
    with pytest.raises(FileExistsError):write_report(p,dict(timeline={},safe=456),root=tmp_path)
    assert (d/'report.json').read_bytes()==payload


def test_export_bound_fails_before_creating_a_partial_file(tmp_path):
    p=plan();d=safe_directory(p['run_id'],root=tmp_path,create=True)
    with pytest.raises(ValueError):write_report(p,dict(timeline=dict(recent=[]),large='x'*(LIMIT+1)),root=tmp_path)
    assert list(d.iterdir())==[]


def test_strict_metadata_never_carries_report_or_path():
    g=str(uuid4());v=dict(event='native_diagnostic',generation=g,status='active',bytes=0,sha256=None)
    assert valid_metadata(v,g) and len(json.dumps(v).encode())<4096
    assert not valid_metadata({**v,'path':'C:\\private'},g)
    assert not valid_metadata({**v,'bytes':True},g)
    assert not valid_metadata(v,str(uuid4()))
    assert not valid_metadata({**v,'status':'exported','bytes':LIMIT+1,'sha256':'a'*64},g)


def test_stage_forwarding_no_extra_stream_reset_and_finite_collection(recorder):
    import numpy as np
    r=recorder;raw=raw_engine();stream=raw.stream
    engine=r.wrap(raw)
    assert raw.stream.raw is stream  # No diagnostic-only create_stream/reset.
    engine.reset();engine.feed(np.zeros(320,dtype=np.float32))
    events=list(r.m.timeline.recent)
    active=[e for e in events if e['phase']=='runtime']
    assert {'native_accept','native_ready','engine_feed','complete_feed'}<={e['stage'] for e in active}
    assert {e['feed_id'] for e in active}=={1}
    count=r.m.timeline.total;r.clock=lambda:r.deadline+1
    engine.feed(np.zeros(320,dtype=np.float32))
    assert r.reason=='duration' and r.m.timeline.total==count
    engine.close()


@pytest.mark.parametrize('overflow',[False,True])
def test_fake_audio_uses_one_stream_and_preserves_gap_cleanup(recorder,overflow):
    from test_wake_listener import device
    from nova.integrations.wake_listener_worker import listen
    from nova.integrations.wake_poc import WakeError
    sd,state=device('overflow' if overflow else 'ok');r=recorder;raw=raw_engine();engine=r.wrap(raw)
    stop=threading.Event();events=[]
    original=raw.feed
    def feed(samples):stop.set();return original(samples)
    raw.feed=feed
    if overflow:
        with pytest.raises(WakeError,match='AUDIO_OVERFLOW'):
            listen(engine,sd,None,stop,[time.monotonic()+10],lambda e,**v:events.append(e),diagnostic=r)
    else:listen(engine,sd,None,stop,[time.monotonic()+10],lambda e,**v:events.append(e),diagnostic=r)
    assert state['closed'] and state['aborted'] and 'detected' not in events
    assert r.audio['queue_full_count']>0 if overflow else r.audio['queue_full_count']==0
    engine.close();meta=r.finish(1 if overflow else 0)
    assert meta['status']=='exported'
    data=json.loads((safe_directory(r.plan['run_id'],root=r.root)/'report.json').read_text())
    assert data['operation_exit_code']==(1 if overflow else 0) and not data['microphone_audio_persisted']
    assert data['process_exit_observed'] is False
    assert 'transcript' not in json.dumps(data['timeline'])


def test_diagnostic_failure_does_not_duplicate_or_replace_engine_result(recorder):
    r=recorder;calls=[]
    r.m.timeline.queue=lambda:(_ for _ in ()).throw(OSError('private path'))
    assert r.m.call('native_ready',lambda:(calls.append(1) or False)) is False
    assert calls==[1] and r.error and r.reason=='diagnostic_failure'
    with pytest.raises(RuntimeError,match='engine failure'):
        r.m.call('native_decode',lambda:(_ for _ in ()).throw(RuntimeError('engine failure')))


def test_real_allocation_failure_remains_failure(recorder):
    def oom():raise MemoryError()
    recorder.m.timeline.queue=oom
    with pytest.raises(MemoryError):recorder.m.call('native_ready',lambda:pytest.fail('Must not infer after OOM'))


@pytest.mark.parametrize('mode',['normal','error','overflow','export_failure','forced'])
def test_real_child_fake_audio_exports_without_changing_ack_exit(tmp_path,mode):
    # Real pipes/reader/EOF/process reaping, fake SDK and RAM PCM only.
    from nova.integrations.wake_poc import ROOT
    p=plan();safe_directory(p['run_id'],root=tmp_path,create=True)
    code="""
import sys,json,numpy
from pathlib import Path
sys.path[:0]=[str(Path.cwd()/'apps/backend/src'),str(Path.cwd()/'apps/backend/tests')]
import nova.integrations.wake_listener_worker as w
import nova.integrations.kws_native_diagnostic as d
import nova.integrations.kws_offline_profile as profile
from test_kws_native_diagnostic import raw_engine
from test_wake_listener import device
root=Path(sys.argv[1]);base=d.NativeDiagnostic
class Diagnostic(base):
 def __init__(self,p):super().__init__(p,root=root,resources=lambda:dict(valid=True))
d.NativeDiagnostic=Diagnostic
profile.runtime_identity=lambda:dict(version='fake')
def engine(*a):
 raw=raw_engine();raw.feed=lambda samples:[{'keyword':'HEY_JARVIS'}];return raw
w.WakeEngine=engine
if sys.argv[2]=='export_failure':
 def fail(*a,**kw):raise OSError('controlled export failure')
 d.write_report=fail
if sys.argv[2]=='forced':
 def block(*a,**kw):
  import time
  print(json.dumps(dict(event='test_export_wait')),flush=True)
  time.sleep(30)
 d.write_report=block
sd,state=device('overflow' if sys.argv[2]=='overflow' else 'ok')
base_stream=sd.RawInputStream
class Stream(base_stream):
 def start(self):
  super().start()
  if sys.argv[2]=='error':raise ValueError('controlled capture failure')
sd.RawInputStream=Stream
sys.modules['sounddevice']=sd
w.main(allow_diagnostic=True)
"""
    proc=subprocess.Popen([sys.executable,'-u','-c',code,str(tmp_path),mode],
        cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    g=str(uuid4());config=dict(generation=g,device=None,identity=None,check_only=False,diagnostic=p)
    lines=[];released=threading.Event();export_wait=threading.Event()
    def read():
        for line in proc.stdout:
            lines.append(line)
            if json.loads(line)['event']=='released':released.set()
            if json.loads(line)['event']=='test_export_wait':export_wait.set()
    reader=threading.Thread(target=read,daemon=True);reader.start()
    try:
        proc.stdin.write(json.dumps(config)+'\n');proc.stdin.flush()
        if mode=='forced':
            assert export_wait.wait(12)
            proc.kill();proc.wait(5);reader.join(2)
            assert proc.returncode!=0 and not any(json.loads(l)['event']=='shutdown_ready' for l in lines)
            assert not (safe_directory(p['run_id'],root=tmp_path)/'report.json').exists()
            return
        assert released.wait(12)
        proc.stdin.close();proc.wait(5);reader.join(2)
        es=[json.loads(l) for l in lines]
        assert any(e['event']=='shutdown_ready' for e in es)
        meta=next(e for e in es if e.get('status')==('failed' if mode=='export_failure' else 'exported'))
        assert valid_metadata(meta,g)
        if mode!='export_failure':
            report=json.loads((safe_directory(p['run_id'],root=tmp_path)/'report.json').read_text())
            assert report['operation_exit_code']==proc.returncode and report['process_exit_observed'] is False
            assert report['audio']['queue_full_count']>0 if mode=='overflow' else report['audio']['queue_full_count']==0
        assert proc.returncode==(1 if mode in ('error','overflow') else 0)
        assert proc.poll() is not None
        assert not reader.is_alive() and all(len(l.encode())<=4096 for l in lines)
    finally:
        if proc.poll() is None:proc.kill();proc.wait(3)
        reader.join(2)
        for stream in (proc.stdin,proc.stdout,proc.stderr):
            try:stream.close()
            except OSError:pass


@pytest.mark.parametrize('enabled,extra,accepted',[(False,False,False),(True,False,True),(True,True,False)])
def test_parent_metadata_gate_is_exact_and_never_enters_control_queue(tmp_path,monkeypatch,enabled,extra,accepted):
    import io
    import nova.integrations.kws_native_diagnostic as d
    import nova.integrations.wake_listener as w
    original=d.safe_directory
    monkeypatch.setattr(d,'safe_directory',lambda run_id,**kw:original(run_id,root=tmp_path,**kw))
    g=str(uuid4());meta=dict(event='native_diagnostic',generation=g,status='active',bytes=0,sha256=None)
    if extra:meta['path']='not allowed'
    captured=[]
    class Process:
        pid=123
        def __init__(self,*args,**kwargs):
            captured.append((args,kwargs));self.stdin=io.BytesIO();self.stdout=io.BytesIO((json.dumps(meta)+'\n').encode());self.stderr=io.BytesIO()
    monkeypatch.setattr(w.subprocess,'Popen',Process)
    worker=w.WakeListener(g,None,native_diagnostic=plan() if enabled else None)
    for t in worker.readers:t.join(2)
    assert worker.error is (not accepted) and worker.events.empty()
    cfg=json.loads(worker.process.stdin.getvalue());assert ('diagnostic' in cfg)==enabled
    assert ('NOVA_KWS_NATIVE_DIAGNOSTIC_CHILD' in captured[0][1]['env'])==enabled


def test_default_worker_refuses_diagnostic_startup_field_without_opening_audio(monkeypatch,capsys):
    import io
    import nova.integrations.wake_listener_worker as w
    config=dict(generation=str(uuid4()),device=None,identity=None,check_only=False,diagnostic=plan())
    monkeypatch.setattr(w.sys,'stdin',SimpleNamespace(buffer=io.BytesIO((json.dumps(config)+'\n').encode())))
    monkeypatch.setattr(w,'start_parent_watch',lambda:None)
    monkeypatch.setattr(w,'disable_network',lambda:None)
    monkeypatch.setattr(w.faulthandler,'enable',lambda **kw:None)
    monkeypatch.setattr(w,'WakeEngine',lambda *a:pytest.fail('Protocol must fail before model/mic'))
    with pytest.raises(SystemExit) as e:w.main()
    assert e.value.code==1 and 'KWS_PROTOCOL' in capsys.readouterr().out


def test_diagnostic_optin_never_bypasses_mic_consent_or_api_auth():
    from fastapi.testclient import TestClient
    from nova.api.app import create_app
    from nova.infrastructure.config import Settings
    ticket=OneShotDiagnostic()
    app=create_app(Settings(session_token='a'*64,port=43210),native_diagnostic=ticket)
    with TestClient(app,base_url='http://127.0.0.1:43210') as client:
        assert not app.state.wake.enabled and not ticket.used
        assert client.post('/api/v1/wake',json={'operation':'enable','indicator':True}).status_code==401
        client.headers['Authorization']='Bearer '+'a'*64
        assert client.post('/api/v1/wake',json={'operation':'enable','indicator':False}).status_code==422
        from nova.domain.voice import VoiceError
        with pytest.raises(VoiceError):app.state.wake.configure(True,False)
        assert client.post('/api/v1/wake',json={'operation':'enable','indicator':True,'diagnostic':plan()}).status_code==422
        assert not ticket.used and app.state.wake.worker is None and app.state.chat.service is None


def test_parent_export_directory_failure_falls_back_to_normal_worker_without_retry(monkeypatch):
    import io
    import nova.integrations.kws_native_diagnostic as d
    import nova.integrations.wake_listener as w
    def fail(*a,**kw):raise PermissionError('private path')
    monkeypatch.setattr(d,'safe_directory',fail)
    captured=[]
    class Process:
        pid=123
        def __init__(self,*args,**kw):
            captured.append((args,kw));self.stdin=io.BytesIO();self.stdout=io.BytesIO();self.stderr=io.BytesIO()
    monkeypatch.setattr(w.subprocess,'Popen',Process)
    worker=w.WakeListener(str(uuid4()),None,native_diagnostic=plan())
    for t in worker.readers:t.join(2)
    assert 'diagnostic' not in json.loads(worker.process.stdin.getvalue())
    assert captured[0][0][0][-1].endswith('scripts\\wake_listener_worker.py') or captured[0][0][0][-1].endswith('scripts/wake_listener_worker.py')
    assert not worker.error and 'NOVA_KWS_NATIVE_DIAGNOSTIC_CHILD' not in captured[0][1]['env']
