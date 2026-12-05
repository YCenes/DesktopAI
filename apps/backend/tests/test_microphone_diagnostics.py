import copy
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import threading
import pytest
import numpy as np
from nova.domain.voice import AudioClip,VoiceError
from nova.integrations.audio_diagnostics import diagnose_pcm,energy_boundaries,validate_diagnostic,DIAGNOSTIC_PROFILES

ROOT=Path(__file__).parents[3]


def runner():
    spec=importlib.util.spec_from_file_location('microphone_diag_test',ROOT/'scripts/microphone_diagnostics.py')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m


def fixture_audio():
    samples=np.zeros(32000,dtype='<i2');samples[8000:24000]=5000
    return bytearray(samples.tobytes())


def fake_diagnosis(profile='vad_padded',fail=False):
    def get_regions(audio,options):
        pad=int(options.speech_pad_ms*16)
        return [dict(start=max(0,8000-pad),end=min(len(audio),24000+pad))]
    module=SimpleNamespace(get_speech_timestamps=get_regions)
    class Model:
        def transcribe(self,audio,**options):
            assert options['language']=='tr' and options['beam_size']==3
            assert 'initial_prompt' not in options and 'hotwords' not in options
            chunks=module.get_speech_timestamps(audio,SimpleNamespace(**options['vad_parameters'])) if options['vad_filter'] else [dict(start=0,end=len(audio))]
            if fail:raise RuntimeError('synthetic')
            return iter([SimpleNamespace(text='İki artı iki kaç?',no_speech_prob=.1,avg_logprob=-.1)]),SimpleNamespace(duration_after_vad=sum(c['end']-c['start'] for c in chunks)/16000)
    result=diagnose_pcm(Model(),fixture_audio(),16000,1,profile,vad_module=SimpleNamespace(VadOptions=SimpleNamespace),transcribe_module=module)
    assert module.get_speech_timestamps is get_regions
    return result


def test_energy_boundary_timing_and_silence():
    samples=np.zeros(16000,np.float32);samples[3200:12800]=.1
    energy=energy_boundaries(samples)
    assert energy['first_active_seconds']==.2 and energy['last_active_seconds']==.8
    assert energy['leading_quiet_seconds']==.2 and energy['trailing_quiet_seconds']==pytest.approx(.2)
    assert energy_boundaries(np.zeros(16000,np.float32))['first_active_seconds'] is None


@pytest.mark.parametrize('profile,start,end,pad,observed',[
    ('vad_padded',.2,1.8,300,True),('vad_off',0.,2.,0,False),('vad_padding500',0.,2.,500,True)])
def test_actual_vad_regions_and_off_probe_are_distinct(profile,start,end,pad,observed):
    result=fake_diagnosis(profile)
    assert result['vad']['raw_regions']==[[.5,1.5]]
    assert result['vad']['applied_regions']==[[start,end]] and result['vad']['pad_ms']==pad
    assert result['vad']['observed']==observed and result['boundary']=={'start':'not_demonstrated','end':'not_demonstrated'}
    assert result['text']=='İki artı iki kaç?'
    assert validate_diagnostic(result,2.,profile) is result


def test_vad_instrumentation_is_restored_on_failure():
    module=SimpleNamespace(get_speech_timestamps=lambda a,o:[dict(start=0,end=len(a))])
    original=module.get_speech_timestamps
    class Model:
        def transcribe(self,*args,**kwargs):raise RuntimeError('synthetic')
    with pytest.raises(RuntimeError):diagnose_pcm(Model(),fixture_audio(),16000,1,'vad_padded',vad_module=SimpleNamespace(VadOptions=SimpleNamespace),transcribe_module=module)
    assert module.get_speech_timestamps is original


def test_silence_has_insufficient_evidence_and_no_decode():
    class Model:
        def transcribe(self,*a,**k):pytest.fail('Sessiz audio decode edilmemeli')
    module=SimpleNamespace(get_speech_timestamps=lambda a,o:[])
    result=diagnose_pcm(Model(),bytearray(32000),16000,1,'vad_off',vad_module=SimpleNamespace(VadOptions=SimpleNamespace),transcribe_module=module)
    assert result['error_code']=='AUDIO_EMPTY' and result['text']=='' and result['signal']['rms_dbfs'] is None
    assert set(result['boundary'].values())=={'insufficient_evidence'}


@pytest.mark.parametrize('change',[
    lambda r:r['vad'].update(raw_regions=[[float('nan'),1]]),
    lambda r:r['vad'].update(applied_regions=[[-1,1]]),
    lambda r:r['vad'].update(reported_retained_seconds=999),
    lambda r:r['signal'].update(pcm='private'),
    lambda r:r.update(text='x'*1025),
    lambda r:r.update(energy='bad'),
    lambda r:r['signal'].pop('rms'),
])
def test_invalid_diagnostic_contract_rejected(change):
    result=fake_diagnosis();change(result)
    with pytest.raises(VoiceError):validate_diagnostic(result,2.,'vad_padded')


def test_manual_start_required_and_cancel_closes_capture():
    m=runner();events=[];reads=iter(['','q'])
    class Capture:
        def start(self,device):events.append('start');return dict(device={'name':'fake'},stream_rate=16000,stream_channels=1)
        def finish(self):pytest.fail('İptal edilmiş kayıt alınmamalı')
        def close(self):events.append('close')
    def manual(prompt=''):events.append('manual');return next(reads)
    with pytest.raises(KeyboardInterrupt):m.record_one(None,manual,Capture)
    assert events.index('manual')<events.index('start') and events[-1]=='close'
    with pytest.raises(KeyboardInterrupt):m.record_one(None,lambda _: 'q',lambda:pytest.fail('Açılmamalı'))


def test_cancel_five_recording_flow_erases_previous_audio():
    m=runner();data=fixture_audio();replies=iter(['','','q'])
    class Capture:
        def start(self,d):return dict(device={'name':'fake'},stream_rate=16000,stream_channels=1)
        def finish(self):return AudioClip(data),{}
        def close(self):pass
    with pytest.raises(KeyboardInterrupt):m.capture_five(None,lambda prompt='':next(replies),Capture)
    assert not data


def test_same_five_recordings_three_profiles_and_cleanup():
    m=runner();clips=[dict(id=ident,expected=text,clip=AudioClip(fixture_audio()),capture={},sha256=ident) for ident,text in m.PHRASES]
    seen=[];rows=[]
    class Analyzer:
        def analyze(self,clip,cancel,profile):seen.append((id(clip),bytes(clip.data)));return fake_diagnosis(profile)
    m.compare(clips,rows,threading.Event(),Analyzer(),lambda:None)
    assert len(rows)==15 and all(not i['clip'].data for i in clips)
    assert all(len({pcm for key,pcm in seen if key==id(item['clip'])})==1 for item in clips)


def test_cancel_comparison_cleans_current_clip():
    m=runner();item=dict(id='fake',expected='fake',clip=AudioClip(fixture_audio()),capture={},sha256='fake')
    class Analyzer:
        def analyze(self,*a):raise KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):m.compare([item],[],threading.Event(),Analyzer(),lambda:None)
    assert not item['clip'].data


def test_noninteractive_run_never_opens_microphone(monkeypatch):
    m=runner();monkeypatch.setattr('sys.argv',['diagnostics','--run','--consent-microphone'])
    monkeypatch.setattr('sys.stdin',SimpleNamespace(isatty=lambda:False))
    monkeypatch.setattr(m,'DiagnosticCapture',lambda:pytest.fail('Mikrofon açılmamalı'))
    with pytest.raises(SystemExit) as error:m.main()
    assert error.value.code==2


def test_capture_hung_child_is_terminated(monkeypatch):
    import subprocess,sys,queue
    from nova.integrations.diagnostic_capture import DiagnosticCapture
    cap=DiagnosticCapture();cap.controller.timeout=.05
    child=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(30)'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
    cap.controller.process=child;cap.controller.results=queue.Queue();monkeypatch.setattr(cap.controller,'_start',lambda:None)
    try:
        with pytest.raises(VoiceError):cap.start()
        assert child.poll() is not None
    finally:cap.close()


def test_diagnostics_are_small_only_no_expected_text_payload(monkeypatch):
    from nova.integrations.local_diagnostics import LocalDiagnostics
    d=LocalDiagnostics();seen=[]
    def request(op,payload,cancel):seen.append((op,payload));return fake_diagnosis()
    monkeypatch.setattr(d.controller,'_request',request)
    result=d.analyze(AudioClip(fixture_audio()),threading.Event(),'vad_padded')
    assert d.controller.stt_model=='small' and seen[0][0]=='diagnostics'
    assert set(seen[0][1])=={'pcm','sample_rate','channels','profile'}
    assert result['profile']=='vad_padded'


def test_profiles_never_mutate_runtime_defaults():
    from nova.integrations.stt_profiles import PROFILES
    from nova.infrastructure.config import Settings
    old=copy.deepcopy(PROFILES)
    for profile in DIAGNOSTIC_PROFILES:fake_diagnosis(profile)
    assert PROFILES==old and PROFILES['vad_padded']['vad_parameters']['speech_pad_ms']==300
    assert Settings(session_token='a'*64,port=1).voice_stt_model=='small'


def test_capture_metadata_and_pcm_contract(monkeypatch):
    import base64
    from nova.integrations.diagnostic_capture import DiagnosticCapture
    info=dict(device=dict(id=1,name='Fake',host_api='Test'),device_default_rate=16000.,requested_rate=16000,
        stream_rate=16000.,stream_channels=1,native_max_channels=1,sample_format='int16',post_release_tail_seconds=.18,ready_seconds=.01)
    cap=DiagnosticCapture();closed=[]
    monkeypatch.setattr(cap.controller,'_request',lambda *a:{'pcm':base64.b64encode(fixture_audio()).decode('ascii'),'info':info})
    monkeypatch.setattr(cap,'close',lambda:closed.append(True))
    clip,result=cap.finish()
    assert clip.duration()==2 and result['device']['id']==1 and closed
    clip.data[:]=b'\0'*len(clip.data);clip.data.clear()
    monkeypatch.setattr(cap.controller,'_request',lambda *a:{'pcm':'???','info':info})
    with pytest.raises(VoiceError):cap.finish()
    assert len(closed)==2


def test_capture_worker_path_and_credential_filter(monkeypatch):
    import io,subprocess
    from nova.integrations.local_speech import LocalSpeech
    seen={}
    def popen(args,**kwargs):
        seen.update(args=args,**kwargs)
        return SimpleNamespace(poll=lambda:0,wait=lambda timeout:0,stdin=io.BytesIO(),stdout=io.BytesIO())
    monkeypatch.setattr(subprocess,'Popen',popen);monkeypatch.setenv('AI_GATEWAY_API_KEY','synthetic-never-forward')
    c=LocalSpeech(worker_kind='capture');c._start()
    try:
        assert seen['args'][-1].endswith('capture_worker.py') and 'AI_GATEWAY_API_KEY' not in seen['env']
        assert seen['env']['HF_HUB_OFFLINE']=='1'
    finally:c.close()


def test_capture_child_two_message_protocol_erases_audio(monkeypatch):
    import io,json,base64
    from nova.integrations import capture_worker
    data=fixture_audio();events=[]
    class Audio:
        def __init__(self,**kwargs):self.capture_info={'synthetic':True}
        def select_input(self,device):events.append(('select',device))
        def start(self):events.append('start')
        def finish(self):events.append('finish');return AudioClip(data)
        def discard(self):events.append('discard')
    source=io.BytesIO(b'{"operation":"capture_start","device_id":null}\n{"operation":"capture_finish"}\n')
    output=io.StringIO()
    monkeypatch.setattr(capture_worker,'LocalAudio',Audio);monkeypatch.setattr(capture_worker,'start_parent_watch',lambda:None)
    monkeypatch.setattr('sys.stdin',SimpleNamespace(buffer=source));monkeypatch.setattr('sys.stdout',output)
    capture_worker.main()
    responses=[json.loads(line) for line in output.getvalue().splitlines()]
    assert len(responses)==2 and len(base64.b64decode(responses[1]['pcm']))==64000
    assert not data and events==[('select',None),'start','finish','discard']


def test_clipping_and_boundary_activity_are_suspicions_not_repairs(monkeypatch):
    monkeypatch.setattr(__import__(__name__,fromlist=['fixture_audio']),'fixture_audio',lambda:bytearray(b'\xff\x7f'*32000))
    result=fake_diagnosis()
    assert result['signal']['clipping_fraction']==1
    assert set(result['boundary'].values())=={'possible_boundary_activity'}
    assert result['text']=='İki artı iki kaç?'


def test_capture_close_failure_still_erases_completed_clip():
    m=runner();data=fixture_audio();inputs=iter(['',''])
    class Capture:
        def start(self,d):return dict(device={'name':'fake'},stream_rate=16000,stream_channels=1)
        def finish(self):return AudioClip(data),{}
        def close(self):raise RuntimeError('synthetic close failure')
    with pytest.raises(RuntimeError):m.record_one(None,lambda p='':next(inputs),Capture)
    assert not data
