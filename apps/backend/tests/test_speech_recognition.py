from types import SimpleNamespace
import numpy as np
import pytest
from nova.integrations.speech_recognition import transcribe_pcm
from nova.domain.voice import VoiceError


@pytest.mark.parametrize('text', ['2 artı iki kaç?', '3 artı iki kaç?', 'İki artı iki kaç?', 'On beş çarpı 4 kaç?'])
def test_turkish_numbers_are_not_rewritten(text):
    def transcribe(audio, **kwargs):
        assert audio.dtype==np.float32 and len(audio)==4000
        assert kwargs==dict(language='tr',beam_size=3,temperature=0.0,condition_on_previous_text=False,vad_filter=False)
        return iter([SimpleNamespace(text=text,no_speech_prob=.1,avg_logprob=-.1)]),None
    assert transcribe_pcm(SimpleNamespace(transcribe=transcribe), b'\x00\x08'*4000)==text


def test_silence_and_invalid_audio_do_not_invoke_model():
    def forbidden(*args,**kwargs):pytest.fail('Sessiz/geçersiz giriş decode edilmemeli')
    model=SimpleNamespace(transcribe=forbidden)
    for pcm in [b'',b'\0'*8000,b'\0'*8001]:
        with pytest.raises(VoiceError):transcribe_pcm(model,pcm)


def test_noise_no_speech_segment_is_rejected():
    model=SimpleNamespace(transcribe=lambda *args,**kwargs:(iter([SimpleNamespace(text='uydurma',no_speech_prob=.9,avg_logprob=-2)]),None))
    with pytest.raises(VoiceError) as error:transcribe_pcm(model,b'\x00\x08'*4000)
    assert error.value.code=='AUDIO_EMPTY'
