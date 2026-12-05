"""RAM sesinde seviye ve bölge tanısı; akustik kök neden iddia etmez."""
import importlib
import math
import time
from nova.domain.voice import VoiceError
from nova.integrations.audio_preprocessing import prepare_audio
from nova.integrations.stt_profiles import PROFILES

DIAGNOSTIC_PROFILES={
    'vad_padded':dict(PROFILES['vad_padded'],vad_parameters=dict(PROFILES['vad_padded']['vad_parameters'])),
    'vad_off':dict(PROFILES['baseline']),
    'vad_padding500':dict(PROFILES['vad_padded'],vad_parameters=dict(PROFILES['vad_padded']['vad_parameters'],speech_pad_ms=500)),
}


def energy_boundaries(audio):
    import numpy as np
    frame=320;threshold=.003
    active=[(i,min(i+frame,len(audio))) for i in range(0,len(audio),frame)
            if float(np.sqrt(np.mean(audio[i:i+frame]**2)))>=threshold]
    duration=len(audio)/16000
    return dict(frame_ms=20,threshold_rms=threshold,
        first_active_seconds=active[0][0]/16000 if active else None,
        last_active_seconds=active[-1][1]/16000 if active else None,
        leading_quiet_seconds=active[0][0]/16000 if active else duration,
        trailing_quiet_seconds=duration-active[-1][1]/16000 if active else duration,
        active_seconds=sum(end-start for start,end in active)/16000)


def diagnose_pcm(model,pcm,rate,channels,profile,*,vad_module=None,transcribe_module=None):
    if profile not in DIAGNOSTIC_PROFILES:raise VoiceError('STT_FAILED')
    started=time.perf_counter();audio,signal=prepare_audio(pcm,rate,channels)
    signal['rms_dbfs']=20*math.log10(signal['rms']) if signal['rms'] else None
    energy=energy_boundaries(audio);signal_seconds=time.perf_counter()-started
    if vad_module is None:vad_module=importlib.import_module('faster_whisper.vad')
    if transcribe_module is None:transcribe_module=importlib.import_module('faster_whisper.transcribe')
    options=dict(DIAGNOSTIC_PROFILES[profile]);enabled=options['vad_filter']
    params=dict(PROFILES['vad_padded']['vad_parameters'])
    if enabled:params=dict(options['vad_parameters'])
    probe_params=dict(params,speech_pad_ms=0)
    original=transcribe_module.get_speech_timestamps
    probe_started=time.perf_counter()
    raw=original(audio,vad_module.VadOptions(**probe_params))
    probe_seconds=time.perf_counter()-probe_started
    observed=[]
    def observe(samples,*args,**kwargs):
        chunks=original(samples,*args,**kwargs)
        observed.append([dict(c) for c in chunks]);return chunks
    text='';error=None;reported=None;inference=[];transcription_seconds=0.
    try:
        if len(audio)<3200 or signal['rms']<.003:
            error='AUDIO_EMPTY'
        else:
            # Yalnız bu seri diagnostic child'ında, gerçek Whisper VAD çıktısını gözle.
            transcribe_module.get_speech_timestamps=observe
            transcribing=time.perf_counter()
            segments,info=model.transcribe(audio,**options)
            accepted=[s for s in segments if s.no_speech_prob<.6 and s.avg_logprob>-1.2]
            text=' '.join(s.text for s in accepted).strip()
            transcription_seconds=time.perf_counter()-transcribing
            reported=float(info.duration_after_vad)
            if enabled:
                if len(observed)!=1:raise VoiceError('STT_FAILED')
                inference=observed[0]
            else:inference=[dict(start=0,end=len(audio))]
            kept=sum(c['end']-c['start'] for c in inference)/16000
            if abs(reported-kept)>1/16000+1e-6:raise VoiceError('STT_FAILED')
            if not text:error='VAD_NO_SPEECH' if enabled else 'AUDIO_EMPTY'
            if len(text)>1024:raise VoiceError('AUDIO_LIMIT')
    finally:
        transcribe_module.get_speech_timestamps=original
    def regions(chunks):return [[c['start']/16000,c['end']/16000] for c in chunks]
    duration=len(audio)/16000
    boundary={}
    for edge in ['start','end']:
        if not raw:code='insufficient_evidence'
        else:
            vad_margin=raw[0]['start']/16000 if edge=='start' else duration-raw[-1]['end']/16000
            energy_margin=energy['leading_quiet_seconds' if edge=='start' else 'trailing_quiet_seconds']
            code='possible_boundary_activity' if vad_margin<=.032 or energy_margin<=.02 else 'not_demonstrated'
        boundary[edge]=code
    return dict(profile=profile,text=text,error_code=error,signal=signal,energy=energy,
        vad=dict(enabled=enabled,pad_ms=params['speech_pad_ms'] if enabled else 0,threshold=params['threshold'],
            raw_regions=regions(raw),applied_regions=regions(inference),
            retained_seconds=sum(c['end']-c['start'] for c in inference)/16000,
            reported_retained_seconds=reported,observed=bool(observed),probe_only=not enabled),
        boundary=boundary,timing=dict(signal_seconds=signal_seconds,vad_probe_seconds=probe_seconds,
            transcription_seconds=transcription_seconds,model_load_seconds=0.))


def validate_diagnostic(result,duration,profile):
    import json
    if not isinstance(result,dict) or set(result)!={'profile','text','error_code','signal','energy','vad','boundary','timing'}:raise VoiceError('STT_FAILED')
    if len(json.dumps(result))>64000 or result['profile']!=profile or not isinstance(result['text'],str) or len(result['text'])>1024 or result['error_code'] not in (None,'AUDIO_EMPTY','VAD_NO_SPEECH'):raise VoiceError('STT_FAILED')
    def walk(value,depth=0):
        if depth>6:raise VoiceError('STT_FAILED')
        if value is None or type(value) is bool:return
        if type(value) in (int,float):
            if not math.isfinite(value):raise VoiceError('STT_FAILED')
        elif isinstance(value,str):
            if len(value)>1024:raise VoiceError('STT_FAILED')
        elif isinstance(value,list):
            if len(value)>128:raise VoiceError('STT_FAILED')
            for v in value:walk(v,depth+1)
        elif isinstance(value,dict):
            if len(value)>32:raise VoiceError('STT_FAILED')
            for k,v in value.items():
                if not isinstance(k,str) or len(k)>64 or k in {'pcm','audio','samples','waveform','data','base64'}:raise VoiceError('STT_FAILED')
                walk(v,depth+1)
        else:raise VoiceError('STT_FAILED')
    walk(result)
    if any(not isinstance(result[k],dict) for k in ['signal','energy','vad','boundary','timing']):raise VoiceError('STT_FAILED')
    if set(result['signal'])!={'source_rate','source_channels','audio_seconds','clipping_fraction','peak','rms',
        'resample_samples','start_edge_rms','end_edge_rms','silence_fraction','rms_dbfs'}:raise VoiceError('STT_FAILED')
    if set(result['boundary'])!={'start','end'} or any(v not in {'possible_boundary_activity','not_demonstrated','insufficient_evidence'} for v in result['boundary'].values()):raise VoiceError('STT_FAILED')
    vad=result['vad']
    if not isinstance(vad,dict) or set(vad)!={'enabled','pad_ms','threshold','raw_regions','applied_regions','retained_seconds','reported_retained_seconds','observed','probe_only'}:raise VoiceError('STT_FAILED')
    for name in ['raw_regions','applied_regions']:
        if not isinstance(vad[name],list):raise VoiceError('STT_FAILED')
        previous=0.
        for region in vad[name]:
            if not isinstance(region,list) or len(region)!=2 or any(type(n) not in (int,float) for n in region) or not previous<=region[0]<region[1]<=duration+1/16000:raise VoiceError('STT_FAILED')
            previous=region[1]
    if abs(result['signal'].get('audio_seconds',-1)-duration)>1/16000:raise VoiceError('STT_FAILED')
    for key,value in result['signal'].items():
        if key=='rms_dbfs' and value is None:continue
        if type(value) not in (int,float) or key!='rms_dbfs' and value<0:raise VoiceError('STT_FAILED')
    if not 0<=result['signal'].get('clipping_fraction',-1)<=1:raise VoiceError('STT_FAILED')
    if set(result['energy'])!={'frame_ms','threshold_rms','first_active_seconds','last_active_seconds','leading_quiet_seconds','trailing_quiet_seconds','active_seconds'}:raise VoiceError('STT_FAILED')
    for key,value in result['energy'].items():
        if key in {'first_active_seconds','last_active_seconds'} and value is None:continue
        if type(value) not in (int,float) or value<0:raise VoiceError('STT_FAILED')
        if key.endswith('_seconds') and value>duration+1/16000:raise VoiceError('STT_FAILED')
    if set(result['timing'])!={'signal_seconds','vad_probe_seconds','transcription_seconds','model_load_seconds'} or any(type(v) not in (int,float) or v<0 for v in result['timing'].values()):raise VoiceError('STT_FAILED')
    if vad['enabled'] is not DIAGNOSTIC_PROFILES[profile]['vad_filter']:raise VoiceError('STT_FAILED')
    if type(vad['observed']) is not bool or type(vad['probe_only']) is not bool or vad['probe_only']==vad['enabled']:raise VoiceError('STT_FAILED')
    if vad['enabled'] and result['error_code'] is None and not vad['observed']:raise VoiceError('STT_FAILED')
    expected_pad=DIAGNOSTIC_PROFILES[profile].get('vad_parameters',{}).get('speech_pad_ms',0)
    if vad['pad_ms']!=expected_pad:raise VoiceError('STT_FAILED')
    kept=sum(end-start for start,end in vad['applied_regions'])
    if type(vad['retained_seconds']) not in (int,float) or abs(kept-vad['retained_seconds'])>1/16000:raise VoiceError('STT_FAILED')
    if vad['reported_retained_seconds'] is not None and (type(vad['reported_retained_seconds']) not in (int,float) or abs(kept-vad['reported_retained_seconds'])>1/16000):raise VoiceError('STT_FAILED')
    return result
