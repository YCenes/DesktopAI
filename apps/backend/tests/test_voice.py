import threading
import time
from uuid import uuid4
import pytest
from nova.application.voice import VoiceService
from nova.domain.voice import VoiceError, VoiceState
from nova.infrastructure.chat_runtime import ChatRuntime


class Audio:
    def __init__(self): self.active=False; self.played=False; self.fail=None
    def start(self):
        if self.fail: raise VoiceError(self.fail)
        self.active=True
    def finish(self): self.active=False; return bytearray(b'\x01\x01'*8000)
    def discard(self): self.active=False
    def play(self, pcm, rate, volume, cancel, on_started=None):
        self.played=True
        if on_started:on_started()
        return {'completed':True,'frames':len(pcm)//2,'device_id':3}


class Speech:
    def __init__(self, text='iki artı iki kaç'): self.text=text; self.error=None; self.enter=threading.Event(); self.hold=False; self.calls=[]
    def recognize(self, pcm, cancel):
        self.calls.append('stt'); self.enter.set()
        if self.hold:
            cancel.wait(2)
            if cancel.is_set(): raise VoiceError('VOICE_CANCELLED')
        if self.error: raise VoiceError(self.error)
        return self.text
    def synthesize(self, text, cancel): self.calls.append('tts'); return b'\x00\x10'*100,22050
    def close(self): pass


@pytest.fixture
def voice(tmp_path):
    runtime=ChatRuntime(tmp_path/'budget.sqlite3', mode='disabled')
    service=VoiceService(Audio(),Speech(),runtime.get,review_required=False)
    yield service,runtime
    service.close();runtime.close()


def record(service):
    session=str(uuid4());service.start(session);service.stop(session)
    return session


def wait(service):
    service.thread.join(3)
    assert not service.thread.is_alive()
    return service.view()


def test_local_deterministic_no_cost_and_no_audio_storage(voice):
    service,runtime=voice
    record(service);view=wait(service)
    assert view['state']=='idle' and view['reply']=='Dört.' and service.audio.played
    assert runtime.get().state()['usage']['requests']==0
    assert service.speech.calls==['stt','tts']


@pytest.mark.parametrize('code',['AUDIO_EMPTY','STT_TIMEOUT','STT_FAILED'])
def test_transcription_failures_never_reach_chat(voice,code):
    service,runtime=voice;service.speech.error=code
    record(service);view=wait(service)
    assert view['state']=='error' and view['error_code']==code
    assert runtime.service is None and not service.audio.played


def test_microphone_permission_unavailable(voice):
    service,_=voice
    for code in ['MIC_UNAVAILABLE','MIC_PERMISSION']:
        service.audio.fail=code
        assert service.start(str(uuid4()))['error_code']==code
        assert not service.audio.active


def test_cancel_recording_stale_release_and_repeated_ptt(voice):
    service,_=voice
    session=str(uuid4());service.start(session)
    assert service.cancel(session)['state']=='cancelled'
    service.stop(session)
    assert not service.audio.active and not service.speech.calls
    with pytest.raises(VoiceError):service.start(session)
    for _ in range(3):record(service);assert wait(service)['state']=='idle'
    with pytest.raises(VoiceError):service.stop(session)


def test_cancel_transcription_does_not_send_chat(voice):
    service,runtime=voice;service.speech.hold=True
    session=record(service);assert service.speech.enter.wait(1)
    service.cancel(session);assert wait(service)['state']=='cancelled'
    assert runtime.service is None


def test_voice_action_never_executes_or_approves(voice):
    service,runtime=voice
    service.speech.text="Not Defteri'ni aç"
    record(service);view=wait(service)
    assert view['state']=='idle' and not service.audio.active
    assert runtime.get().state()['usage']['requests']==0
    assert not hasattr(service,'tasks')


def test_general_chat_preserves_disabled_budget_gate(voice):
    service,runtime=voice;service.speech.text='Python nedir?'
    record(service);view=wait(service)
    assert 'kapalı' in view['reply'].lower()
    assert runtime.get().state()['usage']['requests']==0


def test_tts_failure_keeps_text(voice):
    service,_=voice
    def fail(text,cancel):raise VoiceError('TTS_FAILED')
    service.speech.synthesize=fail
    record(service);view=wait(service)
    assert view['state']=='error' and view['reply']=='Dört.' and view['error_code']=='TTS_FAILED'


def test_interrupt_stops_only_playback(voice):
    service,runtime=voice;entered=threading.Event()
    def play(pcm,rate,volume,cancel,on_started=None):
        on_started();entered.set();assert cancel.wait(2)
        return {'completed':False,'frames':0,'device_id':3}
    service.audio.play=play
    chat=runtime.get()
    def forbidden(*args):pytest.fail('Ses kesme chat/task iptaline dönüşemez')
    chat.cancel=forbidden
    session=record(service);assert entered.wait(2)
    assert service.cancel(session,interrupt_only=True)['state']=='idle'
    wait(service)
    assert service.view()['reply']=='Dört.'


def test_interrupt_during_transcription_is_noop(voice):
    service,_=voice;service.speech.hold=True
    session=record(service);assert service.speech.enter.wait(1)
    assert service.cancel(session,True)['state']=='transcribing'
    assert not service.cancelled.is_set()
    service.cancel(session);wait(service)


def test_volume_and_simultaneous_capture(voice):
    service,_=voice
    for value in [-1,2,float('nan'),True]:
        with pytest.raises(VoiceError):service.set_volume(value)
    assert service.set_volume(0.5)['volume']==0.5
    session=str(uuid4());service.start(session)
    with pytest.raises(VoiceError):service.start(str(uuid4()))
    service.cancel(session)


def test_recording_deadline_discards_without_transcription(voice):
    service,runtime=voice
    session=str(uuid4());service.start(session)
    service.expire(session)
    assert service.view()['error_code']=='AUDIO_LIMIT'
    assert not service.audio.active and not service.speech.calls and runtime.service is None
    service.stop(session)
    assert service.thread is None


def test_busy_reasons_do_not_hide_stale_session(voice):
    service,_=voice;session=str(uuid4());service.start(session)
    with pytest.raises(VoiceError) as error:service.start(str(uuid4()))
    assert error.value.code=='VOICE_BUSY'
    with pytest.raises(VoiceError) as error:service.stop(str(uuid4()))
    assert error.value.code=='VOICE_SESSION_STALE'
    service.cancel(session)
    with pytest.raises(VoiceError) as error:service.start(session)
    assert error.value.code=='VOICE_SESSION_USED'


def test_cancelled_worker_is_distinguished_from_recording(voice):
    service,_=voice
    service.state=VoiceState.CANCELLED
    service.thread=type('BusyThread',(),{'is_alive':lambda self:True,'join':lambda self,timeout:None})()
    with pytest.raises(VoiceError) as error:service.start(str(uuid4()))
    assert error.value.code=='VOICE_WORKER_BUSY'


def test_authenticated_api_rejects_audio_and_approval_fields():
    from fastapi.testclient import TestClient
    from nova.api.app import create_app
    from nova.infrastructure.config import Settings
    app=create_app(Settings(session_token='a'*64,port=43210))
    with TestClient(app,base_url='http://127.0.0.1:43210') as client:
        assert client.get('/api/v1/voice').status_code==401
        client.headers['Authorization']='Bearer '+'a'*64
        assert client.get('/api/v1/voice').json()['microphone_active'] is False
        for extra in [{'pcm':'private'},{'approve':True},{'path':'private'},{'tool_id':'windows.open_app'}]:
            assert client.post('/api/v1/voice',json=dict(operation='start',session_id=str(uuid4()),**extra)).status_code==422
        assert client.post('/api/v1/voice/volume',json={'volume':2}).status_code==422
        assert client.get('/api/v1/voice',headers={'Origin':'null'}).status_code==403
        for path in ['/api/v1/voice/input','/api/v1/voice/output']:
            assert client.get(path,headers={'Authorization':'Bearer '+'b'*64}).status_code==401
            assert client.get(path,headers={'Origin':'null'}).status_code==403
        for invalid in [dict(operation='confirm',session_id=str(uuid4())),dict(operation='start',session_id=str(uuid4()),text='merhaba'),dict(operation='confirm',session_id=str(uuid4()),text='a',approve=True)]:
            assert client.post('/api/v1/voice',json=invalid).status_code==422
        assert client.post('/api/v1/voice',json=dict(operation='confirm',session_id=str(uuid4()),text='merhaba')).status_code==409


def test_successful_tts_failed_output_recovers_for_next_ptt(voice):
    service,runtime=voice
    original=service.audio.play
    def fail(*args,**kwargs):
        assert service.view()['state']=='processing'
        raise VoiceError('OUTPUT_UNAVAILABLE')
    service.audio.play=fail
    record(service);view=wait(service)
    assert view['reply']=='Dört.' and view['error_code']=='OUTPUT_UNAVAILABLE' and view['state']=='error'
    assert view['metrics']['pcm_bytes']==200 and not view['metrics'].get('playback_started')
    service.audio.play=original
    record(service);assert wait(service)['state']=='idle'
    assert runtime.get().state()['usage']['requests']==0


def test_playback_start_and_finish_are_real_service_transitions(voice):
    service,_=voice;ready=threading.Event();allow_start=threading.Event();started=threading.Event();allow_end=threading.Event()
    def play(pcm,rate,volume,cancel,on_started=None):
        ready.set();assert allow_start.wait(2);on_started();started.set();assert allow_end.wait(2)
        return {'completed':True,'frames':100,'device_id':3}
    service.audio.play=play
    record(service);assert ready.wait(1)
    assert service.view()['state']=='processing'
    allow_start.set();assert started.wait(1)
    assert service.view()['state']=='speaking'
    allow_end.set();view=wait(service)
    assert view['state']=='idle' and view['metrics']['playback_finished']==1


@pytest.mark.parametrize('result',[(b'',22050),(b'1',22050),(b'12',44100)])
def test_invalid_tts_result_never_plays(voice,result):
    service,_=voice;service.speech.synthesize=lambda text,cancel:result
    record(service);view=wait(service)
    assert view['state']=='error' and view['error_code']=='TTS_INVALID_AUDIO' and not service.audio.played


def test_fixed_test_sentence_never_records_or_calls_chat(voice):
    service,runtime=voice
    service.test_speech(str(uuid4()));view=wait(service)
    assert view['state']=='idle' and view['metrics']['playback_finished']==1
    assert not service.audio.active and service.speech.calls==['tts'] and runtime.service is None


@pytest.mark.parametrize('recognized',['2 artı iki kaç','3 artı iki kaç'])
def test_recognized_numbers_are_shown_without_answer_based_correction(voice,recognized):
    service,_=voice;service.speech.text=recognized
    record(service);view=wait(service)
    assert view['transcript']==recognized
    assert view['reply']==('Dört.' if recognized.startswith('2') else 'Beş.')


def test_output_selection_and_fixed_test_use_existing_authenticated_boundary(tmp_path):
    from fastapi.testclient import TestClient
    from nova.api.app import create_app
    from nova.infrastructure.config import Settings
    app=create_app(Settings(session_token='a'*64,port=43210,budget_database=tmp_path/'budget.sqlite3'))
    audio=Audio()
    state={'selected_id':None,'effective_id':3,'devices':[{'id':3,'name':'Fake speaker','host_api':'Test'}],'error_code':None}
    audio.outputs=lambda:dict(state)
    def select(device_id):state['selected_id']=device_id;return dict(state)
    audio.select_output=select
    app.state.voice.audio=audio;app.state.voice.speech=Speech()
    with TestClient(app,base_url='http://127.0.0.1:43210') as client:
        assert client.get('/api/v1/voice/output').status_code==401
        client.headers['Authorization']='Bearer '+'a'*64
        assert client.get('/api/v1/voice/output').json()['effective_id']==3
        for invalid in [{'device_id':-1},{'device_id':True},{'device_id':'3'},{'device_id':3,'path':'private'}]:
            assert client.post('/api/v1/voice/output',json=invalid).status_code==422
        assert client.post('/api/v1/voice/output',json={'device_id':3}).status_code==200
        assert client.post('/api/v1/voice/output',json={'device_id':3},headers={'Origin':'null'}).status_code==403
        payload={'operation':'test','session_id':str(uuid4())}
        assert client.post('/api/v1/voice',json={**payload,'text':'arbitrary'}).status_code==422
        assert client.post('/api/v1/voice',json=payload).status_code==200
        wait(app.state.voice)
        assert not audio.active and app.state.chat.service is None


def test_stt_config_is_fixed_allowlist():
    from nova.infrastructure.config import Settings
    assert Settings(session_token='a'*64,port=1).voice_stt_model=='small'
    assert Settings(session_token='a'*64,port=1,voice_stt_model='base').voice_stt_model=='base'
    with pytest.raises(ValueError):Settings(session_token='a'*64,port=1,voice_stt_model='../private')


def test_tts_failure_can_retry_fixed_test_and_new_ptt(voice):
    service,_=voice;original=service.speech.synthesize
    def fail(text,cancel):raise VoiceError('TTS_FAILED')
    service.speech.synthesize=fail
    service.test_speech(str(uuid4()));assert wait(service)['error_code']=='TTS_FAILED'
    service.speech.synthesize=original
    service.test_speech(str(uuid4()));assert wait(service)['metrics']['playback_finished']==1
    record(service);assert wait(service)['reply']=='Dört.'


def test_hung_output_process_returns_error_and_allows_next_ptt(voice,monkeypatch):
    import subprocess
    import sys
    import queue
    from nova.integrations.local_speech import LocalSpeech
    from nova.integrations.local_playback import LocalPlayback
    service,_=voice;original=service.audio.play;children=[]
    def factory(**kwargs):
        engine=LocalSpeech(timeout=.1,worker_kind='playback')
        def start():
            child=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(30)'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
            children.append(child);engine.process=child;engine.results=queue.Queue()
        engine._start=start
        return engine
    monkeypatch.setattr('nova.integrations.local_playback.LocalSpeech',factory)
    service.audio.play=lambda pcm,rate,volume,cancel,on_started=None:LocalPlayback().play(pcm,rate,volume,cancel,on_started,None,None)
    record(service);view=wait(service)
    assert view['state']=='error' and view['error_code']=='PLAYBACK_TIMEOUT'
    assert view['metrics']['worker_active']==0 and not view['metrics'].get('playback_started')
    assert children[0].poll() is not None
    service.audio.play=original
    record(service);assert wait(service)['state']=='idle'


@pytest.mark.parametrize('recognized,reply',[('3 artı iki kaçtır.','Beş.'),('2 artı iki kaçtır.','Dört.'),('2 artı, 2 kaçtır.','Dört.'),('3 artı, 2 kaçtır.','Beş.')])
def test_spoken_question_suffix_reaches_tts_without_rewriting_number(voice,recognized,reply):
    service,runtime=voice;service.speech.text=recognized
    record(service);view=wait(service)
    assert view['state']=='idle' and view['transcript']==recognized and view['reply']==reply
    assert view['metrics']['playback_finished']==1 and runtime.get().state()['usage']['requests']==0


def test_arithmetic_error_is_specific_and_new_ptt_recovers(voice):
    service,_=voice;service.speech.text='3 artı ali kaçtır.'
    record(service);view=wait(service)
    assert view['state']=='error' and view['error_code']=='ARITHMETIC_INVALID'
    assert 'Algılanan aritmetik' in view['message'] and view['transcript']=='3 artı ali kaçtır.'
    service.speech.text='2 artı iki kaçtır.'
    record(service);assert wait(service)['reply']=='Dört.'


def test_default_review_requires_explicit_text_confirmation_and_keeps_raw(voice):
    service,runtime=voice;service.review_required=True
    service.speech.text='Üç artı iki kaçtır?'
    session=record(service);view=wait(service)
    assert view['state']=='reviewing' and runtime.service is None
    assert service.speech.calls==['stt'] and not service.audio.played
    service.confirm(session,'İki artı iki kaçtır?');view=wait(service)
    assert view['transcript']=='Üç artı iki kaçtır?' and view['reply']=='Dört.'
    assert runtime.get().state()['usage']['requests']==0
    with pytest.raises(VoiceError):service.confirm(session,'merhaba')


def test_review_cancel_and_retry_never_execute_action(voice):
    service,runtime=voice;service.review_required=True
    service.speech.text="Chrome'u aç"
    session=record(service);assert wait(service)['state']=='reviewing'
    service.cancel(session)
    with pytest.raises(VoiceError):service.confirm(session,"Chrome'u aç")
    session=record(service);assert wait(service)['state']=='reviewing'
    assert runtime.service is None and not service.audio.played
    service.confirm(session,"Chrome'u aç");assert wait(service)['state']=='idle'
    assert runtime.get().state()['usage']['requests']==0 and not hasattr(service,'tasks')


def test_review_does_not_open_budget_gate(voice):
    service,runtime=voice;service.review_required=True;service.speech.text='Python nedir?'
    session=record(service);assert wait(service)['state']=='reviewing'
    assert runtime.service is None
    service.confirm(session,'Python nedir?');view=wait(service)
    assert 'kapalı' in view['reply'].lower() and runtime.get().state()['usage']['requests']==0


def test_rejected_short_recording_is_zeroed(voice):
    service,runtime=voice;data=bytearray(b'\0\x10'*10)
    service.audio.finish=lambda:data
    record(service)
    assert service.view()['error_code']=='AUDIO_EMPTY' and not data and runtime.service is None


@pytest.mark.parametrize('text',["Not defterini aç",'3, artı 2 kaçtır','Kromaç'])
def test_high_stt_confidence_does_not_submit_or_approve(voice,text):
    from nova.domain.voice import RecognitionResult
    service,runtime=voice;service.review_required=True
    service.speech.recognize_detailed=lambda pcm,cancel:RecognitionResult(text,{'uncertain':0.})
    record(service);view=wait(service)
    assert view['state']=='reviewing' and view['transcript']==text and runtime.service is None
    assert not service.audio.played and not hasattr(service,'tasks')


def test_new_math_grammar_uses_no_llm_budget_after_explicit_review(voice):
    service,runtime=voice;service.review_required=True;service.speech.text='17 x 6 kaçtır?'
    session=record(service);assert wait(service)['state']=='reviewing'
    assert runtime.service is None
    service.confirm(session,'17 x 6 kaçtır?');view=wait(service)
    assert view['reply']=='Yüz iki.' and view['transcript']=='17 x 6 kaçtır?'
    assert runtime.get().state()['usage']['requests']==0


def test_edited_ambiguous_number_rejected_and_raw_preserved(voice):
    service,runtime=voice;service.review_required=True;service.speech.text='Üç artı iki kaç?'
    session=record(service);assert wait(service)['state']=='reviewing'
    service.confirm(session,'3, artı 2 kaç');view=wait(service)
    assert view['state']=='error' and view['error_code']=='ARITHMETIC_INVALID'
    assert view['transcript']=='Üç artı iki kaç?' and not service.audio.played
    assert runtime.get().state()['usage']['requests']==0
