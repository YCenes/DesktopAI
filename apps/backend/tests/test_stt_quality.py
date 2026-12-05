import importlib.util
import json
from pathlib import Path
import threading
from types import SimpleNamespace
import numpy as np
import pytest
from nova.domain.voice import VoiceError, AudioClip
from nova.integrations.audio_preprocessing import prepare_audio
from nova.integrations.speech_recognition import recognize_pcm
from nova.integrations.stt_profiles import PROFILES
from nova.infrastructure.stt_evaluation import normalized, score

ROOT=Path(__file__).resolve().parents[3]


@pytest.mark.parametrize('rate',[16000,22050,44100,48000])
@pytest.mark.parametrize('channels',[1,2])
def test_resample_duration_channels_and_flush(rate,channels):
    signal=.2*np.sin(2*np.pi*440*np.arange(rate)/rate)
    source=np.repeat((signal*32767).astype('<i2')[:,None],channels,axis=1)
    result,m=prepare_audio(source.tobytes(),rate,channels)
    assert result.dtype==np.float32 and abs(len(result)-16000)<=1
    assert .13<m['rms']<.15 and m['source_channels']==channels
    assert m['start_edge_rms']>.1 and m['end_edge_rms']>.1
    assert m['silence_fraction']==0 and m['clipping_fraction']==0


def test_stereo_average_and_clipping_not_normalized_away():
    stereo=np.tile([32767,-32768],(4000,1)).astype('<i2')
    result,m=prepare_audio(stereo.tobytes(),16000,2)
    assert np.max(np.abs(result))<.0001 and m['clipping_fraction']==1
    _,silent=prepare_audio(bytes(16000))
    assert silent['silence_fraction']==1 and silent['rms']==0


@pytest.mark.parametrize('pcm,rate,ch',[(b'x',16000,1),(bytes(8),8000,1),(bytes(8),16000,3),(bytes(6),48000,2)])
def test_invalid_capture_format(pcm,rate,ch):
    with pytest.raises(VoiceError):prepare_audio(pcm,rate,ch)


def test_short_speech_vad_failure_does_not_become_command():
    seen={}
    def transcribe(audio,**options):
        seen.update(options);return iter([]),SimpleNamespace(duration_after_vad=0)
    with pytest.raises(VoiceError) as error:
        recognize_pcm(SimpleNamespace(transcribe=transcribe),b'\0\x10'*4000,profile='vad_padded')
    assert error.value.code=='VAD_NO_SPEECH'
    assert seen['vad_parameters']['speech_pad_ms']==300


def test_uncertainty_does_not_rewrite_similar_command():
    model=SimpleNamespace(transcribe=lambda *a,**kw:(iter([SimpleNamespace(text='Üç artı iki kaç?',no_speech_prob=.4,avg_logprob=-.8)]),None))
    result=recognize_pcm(model,b'\0\x10'*4000)
    assert result.metrics['uncertain']==1 and result.text=='Üç artı iki kaç?'


def test_turkish_metrics_numbers_and_wrong_operands():
    assert normalized('İYİ AKŞAMLAR!')=='iyi akşamlar'
    assert normalized("Not Defteri'ni aç.")==normalized('Not defterini aç')
    assert score('İki artı iki kaçtır?','2 artı 2 kaçtır.','arithmetic')['command_correct']
    wrong=score('İki artı iki kaçtır?','Üç artı iki kaçtır?','arithmetic')
    assert wrong['intent_correct'] and not wrong['command_correct'] and wrong['wer']==.25
    assert not score('İki artı iki kaçtır?','Bir artı üç kaçtır?','arithmetic')['command_correct']
    assert not score("Chrome'u aç.","Not Defteri'ni aç.",'action_request')['command_correct']
    assert score('İki','2','unknown')['wer']==1
    assert not score('2+2','2-2','arithmetic')['exact']


def runner():
    spec=importlib.util.spec_from_file_location('stt_quality_test',ROOT/'scripts/stt_quality.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


def test_corpus_and_explicit_microphone_consent(monkeypatch):
    module=runner();corpus=json.loads((ROOT/'contracts/stt_benchmark_tr.json').read_text(encoding='utf-8'))
    assert len(corpus['utterances'])==30 and len({c['id'] for c in corpus['utterances']})==30
    assert len([c for c in corpus['utterances'] if c['split']=='holdout'])==6
    monkeypatch.setattr(module,'LocalAudio',lambda:pytest.fail('İzinsiz mikrofon açılmamalı'))
    with pytest.raises(ValueError):module.make_fixtures(corpus,'microphone',False,None)


def test_ram_cleanup_after_partial_fixture_failure(monkeypatch):
    module=runner();clips=[]
    class Speech:
        def synthesize(self,*a,**k):return b'\0\x10'*4000,22050
        def close(self):pass
    def clip(*a):
        result=AudioClip(*a);clips.append(result);return result
    monkeypatch.setattr(module,'LocalSpeech',Speech);monkeypatch.setattr(module,'AudioClip',clip)
    monkeypatch.setattr(module,'prepare_audio',lambda *a:(_ for _ in ()).throw(RuntimeError('test')))
    with pytest.raises(RuntimeError):module.make_fixtures({'utterances':[{'text':'merhaba'}]},'synthetic',False,None)
    assert clips and all(not c.data for c in clips)


def test_same_audio_for_each_model_and_worker_cleanup(monkeypatch,tmp_path):
    module=runner();seen=[];closed=[]
    monkeypatch.setattr('psutil.virtual_memory',lambda:SimpleNamespace(available=1024**3))
    class Speech:
        def __init__(self,stt_model,profile):self.model=stt_model;self.process=None
        def recognize_detailed(self,clip,cancel):
            seen.append((self.model,bytes(clip.data)))
            return SimpleNamespace(text='Merhaba.',metrics={})
        def close(self):closed.append(self.model)
    monkeypatch.setattr(module,'LocalSpeech',Speech)
    clip=AudioClip(bytearray(b'\0\x10'*4000))
    fixtures=[dict(case=dict(id='x',category='greeting',split='dev',text='Merhaba.',intent='greeting'),clip=clip,sha256='same')]
    rows=[]
    for model in ['tiny','base','small']:module.evaluate(model,'baseline',fixtures,rows,'models',tmp_path/'rows.json')
    assert len({audio for _,audio in seen})==1 and closed==['tiny','base','small']
    module.wipe(fixtures);assert not clip.data and not fixtures


def test_profiles_are_controlled_and_never_contain_reference_commands():
    assert PROFILES['baseline']==dict(language='tr',beam_size=3,temperature=0.,condition_on_previous_text=False,vad_filter=False)
    for options in PROFILES.values():
        assert 'İki artı' not in str(options) and 'Not Defteri' not in str(options)


def test_manual_microphone_start_and_cancel_clears_earlier_recordings(monkeypatch,capsys):
    module=runner();events=[];data=bytearray(b'\0\x10'*4000)
    class Audio:
        def select_input(self,device):events.append('select')
        def start(self):events.append('start')
        def finish(self):events.append('finish');return AudioClip(data)
        def discard(self):events.append('discard')
    replies=iter(['','','q'])
    def manual(prompt=''):
        value=next(replies)
        events.append('manual:'+value);return value
    monkeypatch.setattr(module,'LocalAudio',Audio);monkeypatch.setattr('builtins.input',manual)
    corpus=dict(utterances=[dict(id='1',text='merhaba'),dict(id='2',text='selam')])
    with pytest.raises(KeyboardInterrupt):module.make_fixtures(corpus,'microphone',True,None)
    assert events.index('manual:')<events.index('start')
    assert events.count('start')==1 and not data
    assert 'MİKROFON AÇIK' in capsys.readouterr().out


def test_cpu_measurement_excludes_previous_worker_inference(monkeypatch):
    module=runner()
    child=SimpleNamespace(pid=2,memory_info=lambda:SimpleNamespace(rss=1024),cpu_times=lambda:(10.,0.))
    root=SimpleNamespace(pid=1,memory_info=lambda:SimpleNamespace(rss=1024),cpu_times=lambda:(5.,0.),children=lambda recursive:[child])
    monkeypatch.setattr('psutil.Process',lambda:root)
    monkeypatch.setattr('psutil.virtual_memory',lambda:SimpleNamespace(available=1024**3))
    with module.ResourceSampler(threading.Event()) as measurement:pass
    assert measurement.result['cpu_seconds']==0
