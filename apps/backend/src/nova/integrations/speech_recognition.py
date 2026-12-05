"""Türkçe decode ayarları; sayı/metin sonucuna sonradan düzeltme uygulanmaz."""
from nova.domain.voice import VoiceError, RecognitionResult
from nova.integrations.audio_preprocessing import prepare_audio
from nova.integrations.stt_profiles import PROFILES


def recognize_pcm(model, pcm, beam_size=3, sample_rate=16000, channels=1, profile='baseline'):
    audio,metrics=prepare_audio(pcm,sample_rate,channels)
    if len(audio)<3200 or metrics['rms'] < 0.003:
        raise VoiceError('AUDIO_EMPTY')
    if profile not in PROFILES:raise VoiceError('STT_FAILED')
    options=dict(PROFILES[profile])
    if profile=='baseline':options['beam_size']=beam_size
    segments, info = model.transcribe(audio, **options)
    accepted=[s for s in segments if s.no_speech_prob < .6 and s.avg_logprob > -1.2]
    text=' '.join(s.text for s in accepted).strip()
    if not text:
        raise VoiceError('VAD_NO_SPEECH' if options['vad_filter'] else 'AUDIO_EMPTY')
    if len(text) > 1024:
        raise VoiceError('AUDIO_LIMIT')
    metrics['uncertain']=float(any(s.no_speech_prob>.35 or s.avg_logprob<-.6 for s in accepted) or metrics['clipping_fraction']>.001)
    metrics['vad_retained_seconds']=float(getattr(info,'duration_after_vad',len(audio)/16000))
    return RecognitionResult(text,metrics)


def transcribe_pcm(model, pcm, beam_size=3):
    return recognize_pcm(model,pcm,beam_size).text
