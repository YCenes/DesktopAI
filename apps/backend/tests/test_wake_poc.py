"""07B1: sentetik/fake; gerçek mikrofon ve üretim backend'i açılmaz."""
import hashlib
import importlib.util
import json
from pathlib import Path
import queue
import sys
from types import SimpleNamespace
import pytest
from nova.integrations.wake_poc import WakeConfig, WakeError, verified_model, production_closed, StreamingPCM, trial_summary

ROOT=Path(__file__).resolve().parents[3]


def load_script(name):
    spec=importlib.util.spec_from_file_location(name,ROOT/'scripts'/f'{name}.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


@pytest.mark.parametrize('phrase',['HEY JARVIS @EVIL','HEY JARVIS\nOPEN APP','HEY JARVIS #0','HEY CAN/HELLO WORLD','CAN','HEY C4N','HEY İSİM'])
def test_phrase_rejects_keyword_syntax_injection(phrase):
    with pytest.raises(WakeError,match='KEYWORD_INVALID'):WakeConfig(phrase)


@pytest.mark.parametrize('threshold',[0,-1,float('nan'),float('inf'),True,1.01,'0.2'])
def test_threshold_finite_bounded(threshold):
    with pytest.raises(WakeError,match='THRESHOLD_INVALID'):WakeConfig(threshold=threshold)


def fake_manifest(tmp_path):
    files={}
    for name,data in [('README.md',b'license: Apache License 2.0'),('tokens.txt',b'A 1')]:
        (tmp_path/name).write_bytes(data)
        files[name]=dict(size=len(data),sha256=hashlib.sha256(data).hexdigest())
    spec={'files':files};p=tmp_path/'manifest.json';p.write_text(json.dumps(spec))
    return p


def test_asset_integrity_and_license_fail_closed(tmp_path):
    manifest=fake_manifest(tmp_path)
    assert verified_model(tmp_path,manifest)['files']
    (tmp_path/'tokens.txt').write_bytes(b'B 1')
    with pytest.raises(WakeError,match='MODEL_INTEGRITY'):verified_model(tmp_path,manifest)


def test_preparation_rejects_traversal_and_tampering(tmp_path):
    prepare=load_script('prepare_wake_poc');archive=tmp_path/'bad.tar.bz2';archive.write_bytes(b'bad')
    with pytest.raises(ValueError,match='SHA256'):
        prepare.extract_verified(archive,tmp_path/'out',{'archive_size':3,'archive_sha256':'0'*64})
    assert not (tmp_path/'out').exists()


def test_preparation_refuses_archive_symlink(tmp_path):
    import tarfile
    prepare=load_script('prepare_wake_poc');archive=tmp_path/'fake.tar.bz2'
    with tarfile.open(archive,'w:bz2') as tar:
        member=tarfile.TarInfo('model/tokens.txt');member.type=tarfile.SYMTYPE;member.linkname='../escape'
        tar.addfile(member)
    spec=dict(archive_size=archive.stat().st_size,archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
              id='model',files={'tokens.txt':{'size':0,'sha256':hashlib.sha256(b'').hexdigest()}})
    with pytest.raises(ValueError,match='türü'):
        prepare.extract_verified(archive,tmp_path/'out',spec)
    assert not (tmp_path/'escape').exists()


def test_preparation_default_does_not_download(monkeypatch,capsys):
    prepare=load_script('prepare_wake_poc')
    monkeypatch.setattr(prepare.urllib.request,'urlopen',lambda *a,**kw:pytest.fail('network'))
    prepare.main([]);assert 'PLAN' in capsys.readouterr().out


def test_guard_rejects_running_host_or_inventory_failure():
    ps=SimpleNamespace(process_iter=lambda fields:[SimpleNamespace(info={'name':'nova-desktop.exe'})])
    assert not production_closed(ps)
    ps.process_iter=lambda fields:[]
    assert production_closed(ps)
    ps.process_iter=lambda fields:[SimpleNamespace(info={'name':None})]
    with pytest.raises(WakeError,match='HOST_CHECK_FAILED'):production_closed(ps)
    ps.process_iter=lambda fields:(_ for _ in ()).throw(RuntimeError('sensitive detail'))
    with pytest.raises(WakeError,match='HOST_CHECK_FAILED'):production_closed(ps)


def test_stateful_native_stereo_resampling_and_bounds():
    import numpy as np
    converter=StreamingPCM(48000,2);out=[]
    source=np.column_stack([np.ones(960,dtype='<i2')*1000,np.ones(960,dtype='<i2')*3000])
    for _ in range(10):out.append(converter.feed(source.tobytes()))
    data=np.concatenate(out)
    assert 3000<len(data)<=3200
    assert np.mean(data)==pytest.approx(2000/32768,abs=.001)
    with pytest.raises(WakeError):converter.feed(b'123')
    with pytest.raises(WakeError):converter.feed(b'0'*100000)
    converter.close();assert converter.resampler is None


def test_summaries_distinguish_invalid_cancelled_duplicates_and_false_events():
    rows=[dict(kind='positive',detections=[{},{}],audio_seconds=5),
          dict(kind='positive',detections=[],audio_seconds=5),
          dict(kind='positive',detections=[],audio_seconds=5,cancelled=True),
          dict(kind='negative',detections=[{}],audio_seconds=60),
          dict(kind='noise',detections=[],audio_seconds=30)]
    result=trial_summary(rows)
    assert result['valid_attempts']==2 and result['true_detections']==1 and result['missed']==1
    assert result['duplicate_positive_events']==1 and result['false_per_hour'] is None
    assert result['false_activations']==1 and result['negative_seconds']==90
    assert not result['trial_complete'] and result['native_microphone_acceptance'].startswith('OPEN')


def test_twenty_attempts_do_not_replace_separate_negative_noise_exposure():
    rows=[dict(kind='positive',detections=[{}],audio_seconds=3) for _ in range(20)]
    rows.extend([dict(kind='negative',detections=[],audio_seconds=1),dict(kind='noise',detections=[],audio_seconds=15)])
    assert not trial_summary(rows)['trial_complete']
    rows[-2]['audio_seconds']=15
    assert trial_summary(rows)['trial_complete']
    rows.append(dict(kind='positive',detections=[],audio_seconds=0))
    assert trial_summary(rows)['excluded_attempts']==1
    probe=[dict(kind='probe',detections=[],audio_seconds=8)]
    assert trial_summary(probe)['valid_attempts']==0 and trial_summary(probe)['missed']==0


def test_cli_default_and_missing_consent_never_spawn_or_open_mic(monkeypatch,capsys):
    cli=load_script('wake_word_poc')
    monkeypatch.setattr(cli,'Worker',lambda *a:pytest.fail('worker spawned'))
    assert cli.main([])==0;assert 'KAPALI' in capsys.readouterr().out
    with pytest.raises(WakeError,match='USER_ACTION_REQUIRED'):cli.main(['--run'])
    with pytest.raises(WakeError,match='USER_ACTION_REQUIRED'):cli.main(['--probe-mic'])
    monkeypatch.setattr(cli.sys.stdin,'isatty',lambda:False)
    with pytest.raises(WakeError,match='USER_ACTION_REQUIRED'):cli.main(['--run','--consent-microphone'])


def test_worker_environment_contains_no_credential_or_user_path(monkeypatch):
    cli=load_script('wake_word_poc')
    monkeypatch.setenv('AI_GATEWAY_API_KEY','fake-secret')
    monkeypatch.setenv('PYTHONPATH','untrusted');monkeypatch.setenv('PATH','untrusted')
    env=cli.worker_environment()
    assert 'AI_GATEWAY_API_KEY' not in env and 'PYTHONPATH' not in env
    assert 'untrusted' not in env['PATH'] and env['HF_HUB_OFFLINE']=='1'


@pytest.mark.parametrize('code,ack,hang,successful',[(0,True,False,True),(3221225477,True,False,False),(0,False,False,False),(1,False,True,False)])
def test_shutdown_closes_stdin_first_and_checks_exit(code,ack,hang,successful):
    import subprocess
    cli=load_script('wake_word_poc');calls=[];state={'closed':False}
    class Process:
        returncode=None
        stdin=SimpleNamespace(write=lambda x:None,flush=lambda:None,close=lambda:state.update(closed=True))
        stdout=SimpleNamespace(close=lambda:None)
        stderr=SimpleNamespace(close=lambda:None)
        def poll(self):return self.returncode
        def wait(self,timeout):
            assert state['closed']
            if hang and not calls:raise subprocess.TimeoutExpired('fixed-worker',timeout)
            self.returncode=code
        def kill(self):calls.append('own-child-kill')
    worker=cli.Worker.__new__(cli.Worker);worker.process=Process();worker.closed=False;worker.forced=False
    worker.reader=worker.error_reader=SimpleNamespace(join=lambda timeout:None,is_alive=lambda:False)
    worker.events=queue.Queue();worker.shutdown_ack=False;worker.stderr_tail=bytearray(b'bounded native diagnostics')
    if ack:worker.events.put({'event':'shutdown_ready'})
    outcome=worker.close()
    assert calls==(['own-child-kill'] if hang else [])
    assert outcome['successful']==successful and outcome['exit_code']==code
    assert outcome['error_code']==(None if successful else 'WORKER_FORCED_STOP' if hang else 'WORKER_NATIVE_EXIT' if code else 'WORKER_SHUTDOWN_ACK')
    assert outcome['stderr_tail']=='bounded native diagnostics'
    assert worker.close() is outcome


def test_worker_python_network_calls_are_blocked(monkeypatch):
    import nova.integrations.wake_poc_worker as worker
    original=worker.socket.socket
    monkeypatch.setattr(worker.socket,'socket',original)
    worker.disable_network()
    with worker.socket.socket() as s:
        for call in [lambda:s.connect(('127.0.0.1',1)),lambda:s.connect_ex(('127.0.0.1',1)),lambda:s.sendto(b'x',('127.0.0.1',1))]:
            with pytest.raises(OSError,match='ağ bağlantısı'):call()


def test_second_poc_lock_is_denied_and_released(tmp_path,monkeypatch):
    pytest.importorskip('msvcrt')
    cli=load_script('wake_word_poc');monkeypatch.setattr(cli,'POC',tmp_path)
    with cli.ProbeLock():
        with pytest.raises(WakeError,match='POC_BUSY'):
            with cli.ProbeLock():pass
    with cli.ProbeLock():pass
    assert (tmp_path/'microphone.lock').stat().st_size==1


@pytest.mark.parametrize('mode',['normal','cancel','overflow','disconnect','host'])
def test_capture_closes_device_and_never_exports_audio(mode,monkeypatch):
    import nova.integrations.wake_poc_worker as worker
    import numpy as np
    closed=[];messages=[];controls=queue.Queue()
    if mode=='cancel':controls.put('stop')
    class Stream:
        samplerate=16000;channels=1
        def __init__(self,**kw):self.callback=kw['callback']
        def start(self):
            if mode=='disconnect':raise RuntimeError('native-private-detail')
            for _ in range(9 if mode=='overflow' else 1):
                self.callback(np.zeros(320,dtype='<i2').tobytes(),320,None,False)
        def abort(self):closed.append('abort')
        def close(self):closed.append('close')
    sd=SimpleNamespace(query_hostapis=lambda:[{'name':'fake'}],
        query_devices=lambda:[dict(name='synthetic',hostapi=0,max_input_channels=1,default_samplerate=16000)],
        default=SimpleNamespace(device=[0,0]),check_input_settings=lambda **kw:None,RawInputStream=Stream)
    engine=SimpleNamespace(reset=lambda:None,release_stream=lambda:None,feed=lambda samples:[])
    monkeypatch.setattr(worker,'production_closed',lambda:mode!='host')
    monkeypatch.setattr(worker,'send',messages.append)
    if mode in ('overflow','disconnect','host'):
        with pytest.raises((WakeError,RuntimeError)):worker.capture(engine,sd,None,.03,'positive',controls)
    else:
        row=worker.capture(engine,sd,None,.03,'positive',controls)
        assert row['cancelled']==(mode=='cancel')
        assert 'pcm' not in row and 'samples' not in row and row['queue_max_packets']==8
    assert closed==([] if mode=='host' else ['abort','close'])
    assert all('pcm' not in x and 'audio' not in x for x in messages)


def test_adapter_uses_cpu_single_thread_and_rejects_bad_result(monkeypatch,tmp_path):
    import nova.integrations.wake_poc as poc
    import importlib.metadata
    import numpy as np
    for name in ['bpe.model','tokens.txt']:(tmp_path/name).write_text('▁HE 1\nY 2\n▁JARVIS 3',encoding='utf-8')
    monkeypatch.setattr(poc,'verified_model',lambda *a:None)
    versions={'sherpa-onnx':'2.0.2','sherpa-onnx-core':'2.0.2','sentencepiece':'0.2.3'}
    monkeypatch.setattr(importlib.metadata,'version',versions.__getitem__)
    monkeypatch.setitem(sys.modules,'sentencepiece',SimpleNamespace(SentencePieceProcessor=lambda **kw:SimpleNamespace(encode=lambda *a,**kw:['▁HE','Y','▁JARVIS'])))
    captured={};pending=[]
    class Kws:
        def __init__(self,**kw):
            captured.update(kw)
            captured['keyword_text']=Path(kw['keywords_file']).read_text(encoding='utf-8')
            self.keyword_spotter=SimpleNamespace(get_result=lambda s:SimpleNamespace(keyword=pending.pop(),timestamps=[.1]))
        def create_stream(self):return SimpleNamespace(accept_waveform=lambda rate,data:None)
        def is_ready(self,s):return bool(pending)
        def decode_stream(self,s):pass
        def reset_stream(self,s):pass
    monkeypatch.setitem(sys.modules,'sherpa_onnx',SimpleNamespace(KeywordSpotter=Kws))
    engine=poc.WakeEngine(config=WakeConfig(score=1.5),directory=tmp_path)
    assert captured['provider']=='cpu' and captured['num_threads']==1
    assert captured['keywords_score']==1.5
    assert '@HEY_JARVIS' in captured['keyword_text'] and not Path(captured['keywords_file']).exists()
    pending.append('HEY_JARVIS');assert engine.feed(np.zeros(320,np.float32))[0]['token_timestamps']==[.1]
    pending.append('UNKNOWN');
    with pytest.raises(WakeError,match='KEYWORD_RESULT'):engine.feed(np.zeros(320,np.float32))
    with pytest.raises(WakeError):engine.feed(np.zeros(16001,np.float32))
    with pytest.raises(WakeError):engine.feed(np.array([float('nan')],np.float32))
    engine.close();assert engine.stream is None and engine.kws is None


@pytest.mark.parametrize('score',[0,3.01,True,float('nan'),float('inf')])
def test_boosting_limits_do_not_change_default(score):
    assert WakeConfig().score==1 and WakeConfig().threshold==.25
    with pytest.raises(WakeError,match='SCORE_INVALID'):WakeConfig(score=score)


def test_short_negative_sample_has_no_hourly_claim():
    short=[dict(kind='negative',audio_seconds=34.2,detections=[])]
    assert trial_summary(short)['false_per_hour'] is None
    long=[dict(kind='negative',audio_seconds=660,detections=[])]
    assert trial_summary(long)['false_per_hour']==0
    assert 'garanti' in trial_summary(long)['false_rate_note']


def test_long_negative_requires_new_explicit_consent(monkeypatch):
    cli=load_script('wake_word_poc')
    monkeypatch.setattr(cli,'Worker',lambda *a:pytest.fail('unexpected worker'))
    with pytest.raises(WakeError,match='USER_ACTION_REQUIRED'):cli.main(['--negative-only'])


def test_console_has_no_blocking_stdin_thread(monkeypatch):
    from collections import deque
    cli=load_script('wake_word_poc');keys=deque(['q','\r'])
    monkeypatch.setattr(cli.sys,'platform','win32')
    monkeypatch.setitem(sys.modules,'msvcrt',SimpleNamespace(kbhit=lambda:bool(keys),getwch=keys.popleft))
    monkeypatch.setattr(cli.threading,'Thread',lambda *a,**kw:pytest.fail('stdin daemon created'))
    console=cli.Console()
    with pytest.raises(KeyboardInterrupt):console.prompt('fake prompt')


def test_stale_enter_cannot_start_next_recording():
    cli=load_script('wake_word_poc');console=cli.Console();calls=[]
    def poll():
        console.lines.put_nowait('' if not calls else 'q');calls.append('poll')
    console.poll=poll
    with pytest.raises(KeyboardInterrupt):console.prompt('new explicit capture prompt')
    assert len(calls)==2


def test_native_stream_is_destroyed_before_keyword_spotter():
    from nova.integrations.wake_poc import WakeEngine
    released=[]
    class Native:
        def __init__(self,name):self.name=name
        def __del__(self):released.append(self.name)
    engine=WakeEngine.__new__(WakeEngine);engine.stream=Native('stream');engine.kws=Native('model')
    engine.close();assert released==['stream','model']


def test_callback_decode_and_parent_delivery_are_separate(monkeypatch):
    cli=load_script('wake_word_poc')
    monkeypatch.setattr(cli,'production_closed',lambda:True)
    monkeypatch.setattr(cli.time,'monotonic',lambda:100.2)
    events=iter([dict(event='mic_open',device={'name':'fake'},rate=16000,channels=1),
                 dict(event='detected',keyword='HEY_JARVIS',detection_index=0,worker_event_monotonic=100,callback_received_monotonic=99.9),
                 dict(event='trial',detections=[dict(keyword_completion_to_detection_ms=None,callback_to_event_ms=100)])])
    worker=SimpleNamespace(send=lambda x:None,receive=lambda timeout:next(events))
    console=SimpleNamespace(poll=lambda:None,lines=queue.Queue())
    result=cli.collect(worker,console,0,'positive',8)['detections'][0]
    assert result['worker_event_to_parent_ms']==pytest.approx(200)
    assert result['worker_callback_to_parent_ms']==pytest.approx(300)
    assert result['callback_to_event_ms']==100 and result['keyword_completion_to_detection_ms'] is None


def test_nonzero_exit_is_failed_report_not_completed(tmp_path,monkeypatch):
    cli=load_script('wake_word_poc');monkeypatch.setattr(cli,'ROOT',tmp_path)
    monkeypatch.setattr(cli,'POC',tmp_path/'.nova-smoke/phase07b1')
    manifest=tmp_path/'manifest.json';manifest.write_text('{}');monkeypatch.setattr(cli,'MANIFEST',manifest)
    for name in ['scripts/wake_word_poc.py','scripts/wake_poc_worker.py','scripts/requirements-wake-poc.lock.txt',
                 'apps/backend/src/nova/integrations/wake_poc.py','apps/backend/src/nova/integrations/wake_poc_worker.py']:
        p=tmp_path/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('fake')
    monkeypatch.setattr(cli.time,'sleep',lambda seconds:None)
    class Worker:
        process=SimpleNamespace(poll=lambda:3221225477,returncode=3221225477)
        def __init__(self,*args):pass
        def receive(self,*args):return dict(event='ready',silence_detections=0,pieces=[],load_seconds=0)
        def close(self):return dict(successful=False,exit_code=3221225477,stderr_tail='fatal test')
    class Resources:
        phase=''
        thread=SimpleNamespace(start=lambda:None,join=lambda timeout:None)
        stop=SimpleNamespace(set=lambda:None)
        ps=SimpleNamespace(cpu_count=lambda:8,virtual_memory=lambda:SimpleNamespace(total=8*1024**3))
        def summary(self):return {}
    monkeypatch.setattr(cli,'Worker',Worker);monkeypatch.setattr(cli,'Resources',Resources)
    with pytest.raises(WakeError,match='WORKER_NATIVE_EXIT'):cli.main(['--check'])
    report=json.loads(next(cli.POC.glob('runs/*/report.json')).read_text(encoding='utf-8'))
    assert report['status']=='failed' and report['interaction_status']=='completed'
    assert report['worker_exit_confirmed'] and not report['worker_cleanup']['successful']
