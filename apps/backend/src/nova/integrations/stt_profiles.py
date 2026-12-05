"""Sabit kontrollü deney profilleri; beklenen cümleler prompt/hotword yapılmaz."""
PROFILES = {
    'baseline':dict(language='tr',beam_size=3,temperature=0.0,condition_on_previous_text=False,vad_filter=False),
    'beam5':dict(language='tr',beam_size=5,temperature=0.0,condition_on_previous_text=False,vad_filter=False),
    'temperature02':dict(language='tr',beam_size=3,temperature=.2,condition_on_previous_text=False,vad_filter=False),
    'context_on':dict(language='tr',beam_size=3,temperature=0.0,condition_on_previous_text=True,vad_filter=False),
    'vad_padded':dict(language='tr',beam_size=3,temperature=0.0,condition_on_previous_text=False,vad_filter=True,
                      vad_parameters=dict(threshold=.35,min_speech_duration_ms=100,min_silence_duration_ms=300,speech_pad_ms=300)),
    'vad_tight':dict(language='tr',beam_size=3,temperature=0.0,condition_on_previous_text=False,vad_filter=True,
                     vad_parameters=dict(threshold=.5,min_speech_duration_ms=250,min_silence_duration_ms=300,speech_pad_ms=80)),
    'neutral_prompt':dict(language='tr',beam_size=3,temperature=0.0,condition_on_previous_text=False,vad_filter=False,
                          initial_prompt='Türkçe bir konuşma kaydı.'),
    'technical_hotwords':dict(language='tr',beam_size=3,temperature=0.0,condition_on_previous_text=False,vad_filter=False,
                              hotwords='Python, FastAPI, SQLite, TypeScript'),
    'language_auto':dict(language=None,beam_size=3,temperature=0.0,condition_on_previous_text=False,vad_filter=False),
}
