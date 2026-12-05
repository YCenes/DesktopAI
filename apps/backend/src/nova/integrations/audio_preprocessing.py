"""Explicit int16 LE → mono → 16 kHz. PyAV resampler son tamponu da flush eder."""
from nova.domain.voice import VoiceError, MAX_CAPTURE_BYTES, MAX_SECONDS


def prepare_audio(pcm, sample_rate=16000, channels=1):
    import numpy as np
    if (type(sample_rate) is not int or sample_rate not in (16000,22050,24000,32000,44100,48000)
        or type(channels) is not int or channels not in (1,2)
        or not isinstance(pcm,(bytes,bytearray)) or len(pcm) % (2*channels)
        or len(pcm)>MAX_CAPTURE_BYTES):
        raise VoiceError('AUDIO_FORMAT')
    if not pcm or len(pcm)/(2*sample_rate*channels)>MAX_SECONDS:
        raise VoiceError('AUDIO_EMPTY' if not pcm else 'AUDIO_LIMIT')
    native=np.frombuffer(pcm,dtype='<i2').reshape(-1,channels).astype(np.float32)/32768
    mono=native.mean(axis=1)
    metrics={'source_rate':sample_rate,'source_channels':channels,
             'audio_seconds':len(mono)/sample_rate,
             'clipping_fraction':float(np.mean(np.abs(native)>=.999)),
             'peak':float(np.max(np.abs(native)))}
    if sample_rate!=16000:
        import av
        frame=av.AudioFrame.from_ndarray(mono.reshape(1,-1),format='flt',layout='mono')
        frame.sample_rate=sample_rate
        resampler=av.AudioResampler(format='flt',layout='mono',rate=16000)
        frames=list(resampler.resample(frame))+list(resampler.resample(None))
        mono=np.concatenate([f.to_ndarray().reshape(-1) for f in frames]) if frames else np.empty(0,np.float32)
    mono=np.ascontiguousarray(mono,dtype=np.float32)
    rms=float(np.sqrt(np.mean(mono**2))) if len(mono) else 0
    edge=min(1280,len(mono))
    energies=[float(np.sqrt(np.mean(mono[i:i+320]**2))) for i in range(0,len(mono),320)]
    metrics.update(rms=rms,resample_samples=len(mono),
                   start_edge_rms=float(np.sqrt(np.mean(mono[:edge]**2))) if edge else 0,
                   end_edge_rms=float(np.sqrt(np.mean(mono[-edge:]**2))) if edge else 0,
                   silence_fraction=sum(x<.003 for x in energies)/max(1,len(energies)))
    return mono,metrics
