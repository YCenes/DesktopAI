"""Yerel sentetik benchmark. Ham ses yalnızca RAM'de; bulut/gerçek env yok."""
import argparse
import json
from pathlib import Path
import re
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'apps/backend/src'))
from nova.integrations.local_speech import LocalSpeech
from nova.integrations.local_audio import LocalAudio
from nova.domain.voice import VoiceError


def memory():
    import psutil
    process=psutil.Process()
    family=[process]+process.children(recursive=True)
    return {'rss_mib':round(sum(p.memory_info().rss for p in family if p.is_running())/1048576,2),
            'processes':len(family)}


def words(text):
    return re.findall(r'\w+',text.replace('İ','i').replace('I','ı').lower())


def wer(reference,actual):
    a,b=words(reference),words(actual);row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        nextrow=[i]
        for j,y in enumerate(b,1):nextrow.append(min(nextrow[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=nextrow
    return round(row[-1]/max(1,len(a)),3)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--native',action='store_true')
    args=parser.parse_args()
    import numpy as np
    import psutil
    output=Path(__file__).resolve().parents[1]/'.nova-smoke/phase06'
    output.mkdir(parents=True,exist_ok=True)
    report={'kind':'actual_local_synthetic','fixture':'Piper dfki-medium synthetic; CC BY-NC-SA 4.0 source',
            'hardware':{'ram_gib':round(psutil.virtual_memory().total/1073741824,2),'logical_cpu':psutil.cpu_count()},
            'idle':memory(),'cases':[]}
    process=psutil.Process();process.cpu_percent();time.sleep(1)
    report['idle']['cpu_percent']=process.cpu_percent()
    engine=LocalSpeech();cancel=threading.Event()
    phrases=['Merhaba Nova.','İki artı iki kaç?','On beş çarpı dört kaç?','Python nedir?',
             'Not defterini aç.','Bugün hava çok güzel.']
    try:
        for phrase in phrases:
            row={'reference':phrase}
            started=time.perf_counter();pcm,rate=engine.synthesize(phrase,cancel)
            row.update(tts_seconds=round(time.perf_counter()-started,4),audio_seconds=round(len(pcm)/2/rate,3),tts_loaded=memory())
            data=np.frombuffer(pcm,dtype='<i2')
            samples=np.interp(np.arange(0,len(data),rate/16000),np.arange(len(data)),data).astype('<i2')
            started=time.perf_counter()
            try:
                actual=engine.recognize(bytearray(samples.tobytes()),cancel)
                row.update(transcript=actual,wer=wer(phrase,actual))
            except VoiceError as error:row['error_code']=error.code
            row.update(stt_seconds=round(time.perf_counter()-started,4),stt_tts_loaded=memory())
            report['cases'].append(row)
            print(json.dumps(row,ensure_ascii=True),flush=True)
        for label,signal in [('silence',bytearray(32000)),('noise',bytearray(np.random.default_rng(42).integers(-300,300,16000,dtype=np.int16).tobytes()))]:
            try:report[label]={'transcript':engine.recognize(signal,cancel)}
            except VoiceError as error:report[label]={'error_code':error.code}
        # Aynı yerel router + sıfır bütçeli ChatService ile gerçek motor entegrasyonu.
        from nova.application.voice import VoiceService
        from nova.infrastructure.chat_runtime import ChatRuntime
        from tempfile import TemporaryDirectory
        from uuid import uuid4
        pcm,rate=engine.synthesize('İki artı iki kaç?',cancel)
        data=np.frombuffer(pcm,dtype='<i2')
        fixture=np.interp(np.arange(0,len(data),rate/16000),np.arange(len(data)),data).astype('<i2').tobytes()
        class SyntheticInput(LocalAudio):
            def start(self): pass
            def finish(self): return bytearray(fixture)
            def play(self,pcm,rate,volume,cancel,on_started=None):
                if args.native:return super().play(pcm,rate,volume,cancel,on_started)
                if on_started:on_started()
                return {'completed':True,'frames':len(pcm)//2,'device_id':0}
        with TemporaryDirectory(prefix='nova-voice-bench-') as temporary:
            chat=ChatRuntime(Path(temporary)/'budget.sqlite3',mode='disabled')
            service=VoiceService(SyntheticInput(),engine,chat.get,review_required=False)
            session=str(uuid4());service.start(session);service.stop(session);service.thread.join(60)
            report['e2e_synthetic_input']=service.view()
            report['e2e_synthetic_input']['llm_requests']=chat.get().state()['usage']['requests']
            chat.close()
        family=[process]+process.children(recursive=True)
        for p in family:p.cpu_percent()
        time.sleep(1)
        report['loaded_idle_cpu_percent']=sum(p.cpu_percent() for p in family if p.is_running())
        if args.native:
            audio=LocalAudio()
            try:
                # Açık native test modu; ürünün capture/playback ayrımının istisnası.
                pcm,rate=engine.synthesize('Merhaba. Ben Nova. İki artı iki dört eder.',cancel)
                audio.start();time.sleep(0.3);audio.play(pcm,rate,0.7,cancel);time.sleep(0.5)
                captured=audio.finish()
                level=np.frombuffer(captured.data,dtype='<i2').astype(float)
                report['native']={'kind':'speaker_to_real_microphone','captured_bytes':len(captured),
                                  'rms':round(float(np.sqrt(np.mean(level**2))),2),'speaker_write':'PASS'}
                try:report['native']['transcript']=engine.recognize(captured,cancel)
                except VoiceError as error:report['native']['error_code']=error.code
                captured.data[:]=b'\0'*len(captured.data);captured.data.clear()
            except VoiceError as error:report['native']={'error_code':error.code}
            finally:audio.discard()
        report['final_loaded']=memory()
    finally:engine.close()
    (output/'benchmark.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Rapor: .nova-smoke/phase06/benchmark.json',flush=True)


if __name__=='__main__':main()
