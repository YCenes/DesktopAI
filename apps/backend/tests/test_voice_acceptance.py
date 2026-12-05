import importlib.util
from pathlib import Path
import pytest
from nova.infrastructure.config import Settings
from nova.integrations.local_speech import LocalSpeech


def inspector():
    spec=importlib.util.spec_from_file_location('voice_acceptance_test',Path(__file__).parents[3]/'scripts/voice_acceptance.py')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m


def test_approved_v1_default_and_explicit_override_are_lazy():
    default=Settings(session_token='a'*64,port=1)
    assert default.voice_stt_model=='small' and default.voice_stt_profile=='vad_padded'
    override=Settings(session_token='a'*64,port=1,voice_stt_model='tiny',voice_stt_profile='baseline')
    assert override.voice_stt_model=='tiny' and override.voice_stt_profile=='baseline'
    candidate=Settings(session_token='a'*64,port=1,voice_stt_model='small',voice_stt_profile='vad_padded')
    engine=LocalSpeech(stt_model=candidate.voice_stt_model,profile=candidate.voice_stt_profile)
    assert engine.configuration_metrics()==dict(cfg_model=2,cfg_vad=1,cfg_pad_ms=300)
    assert engine.process is None
    for invalid in ['vad_padding500','../file','cloud','']:
        with pytest.raises(ValueError):Settings(session_token='a'*64,port=1,voice_stt_profile=invalid)


@pytest.mark.parametrize('text',['3, artı 2 kaç','3, artı 2 kaç?','3 artı ali kaç','2**9'])
def test_ambiguous_math_stays_rejected_without_cost_or_action(text):
    result=inspector().inspect_text(text)
    assert result['raw_stt']==text and result['normalized_text']==text
    assert result['intent']=='arithmetic_error' and result['error_code']=='ARITHMETIC_INVALID'
    assert result['canonical_arguments'] is None and not result['execution_performed'] and result['llm_calls']==0


def test_raw_and_normalized_are_separate_and_edit_is_labelled():
    text='  Not defterini  aç '
    result=inspector().inspect_text(text)
    assert result['raw_stt']==text and result['normalized_text']=='Not defterini aç'
    assert result['canonical_arguments']['registered_app_id']=='windows.notepad'
    edited=inspector().inspect_text('2 + 3','edited_text')
    assert edited['raw_stt'] is None and edited['input_source']=='edited_text'
    assert edited['canonical_arguments']['tokens']==['2','+','3']


def test_app_exposes_actual_config_without_microphone_or_model_load():
    from nova.api.app import create_app
    app=create_app(Settings(session_token='a'*64,port=1))
    try:
        voice=app.state.voice
        assert voice.view()['metrics']==dict(cfg_model=2,cfg_vad=1,cfg_pad_ms=300)
        assert voice.speech.process is None
        assert voice.review_required and app.state.chat.service is None
    finally:app.state.voice.close();app.state.chat.close();app.state.tasks.close()
