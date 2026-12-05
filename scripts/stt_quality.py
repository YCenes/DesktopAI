"""30 cümle + negatifler. Varsayılan plan; mikrofon yalnız manuel Enter ile/RAM'de."""
import argparse
import hashlib
import importlib.metadata
import json
import platform
from pathlib import Path
import statistics
import sys
import threading
import time
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/backend/src'))
from nova.domain.voice import AudioClip,VoiceError,MAX_SECONDS
from nova.infrastructure.voice_assets import verify,STT_CANDIDATES
from nova.infrastructure.stt_evaluation import score
from nova.integrations.stt_profiles import PROFILES
from nova.integrations.local_speech import LocalSpeech
from nova.integrations.local_audio import LocalAudio
from nova.integrations.audio_preprocessing import prepare_audio


class ResourceSampler:
    def __init__(self,cancel):
        import psutil
        self.psutil=psutil;self.root=psutil.Process();self.cancel=cancel
        self.stop=threading.Event();self.peak=0;self.worker_peak=0;self.cpu={};self.initial={};self.guard=False
    def _sample(self):
        family=[self.root]+self.root.children(recursive=True);rss=0
        for p in family:
            try:
                mem=p.memory_info();rss+=mem.rss
                if p.pid!=self.root.pid:self.worker_peak=max(self.worker_peak,getattr(mem,'peak_wset',mem.rss))
                cpu=sum(p.cpu_times()[:2]);self.initial.setdefault(p.pid,cpu if p.pid==self.root.pid else 0)
                self.cpu[p.pid]=cpu
            except (self.psutil.NoSuchProcess,self.psutil.AccessDenied):pass
        self.peak=max(self.peak,rss)
        if self.psutil.virtual_memory().available<128*1048576:self.guard=True;self.cancel.set()
    def __enter__(self):
        # Mevcut worker'ın ömür boyu CPU süresini her cümlede yeniden sayma.
        for p in [self.root]+self.root.children(recursive=True):
            try:self.initial[p.pid]=sum(p.cpu_times()[:2])
            except (self.psutil.NoSuchProcess,self.psutil.AccessDenied):pass
        self.started=time.perf_counter();self._sample()
        def run():
            while not self.stop.wait(.02):self._sample()
        self.thread=threading.Thread(target=run,daemon=True);self.thread.start();return self
    def __exit__(self,*args):
        self.stop.set();self.thread.join(1);self._sample()
        elapsed=time.perf_counter()-self.started;cpu=sum(max(0,t-self.initial[pid]) for pid,t in self.cpu.items())
        self.result=dict(seconds=round(elapsed,4),sampled_peak_rss_mib=round(self.peak/1048576,2),
                         worker_peak_wset_mib=round(self.worker_peak/1048576,2),cpu_seconds=round(cpu,4),
                         cpu_one_core_percent=round(100*cpu/max(.001,elapsed),2),memory_guard=self.guard)


def make_fixtures(corpus,source,consent,device):
    if source=='microphone' and not consent:raise ValueError('Mikrofon için --consent-microphone ve manuel başlatma gerekir.')
    fixtures=[];engine=None;audio=None;clip=None
    try:
        if source=='synthetic':engine=LocalSpeech()
        else:
            audio=LocalAudio();audio.select_input(device)
            print('ONAYLI YEREL TEST: Ham ses yalnız RAM, bulut yok. Her kaydı Enter ile başlatın; q veya Ctrl+C tüm testi iptal eder.',flush=True)
        for case in corpus['utterances']:
            if source=='synthetic':
                pcm,rate=engine.synthesize(case['text'],threading.Event(),deterministic=True)
                clip=AudioClip(bytearray(pcm),rate,1)
            else:
                while True:
                    print(f"\n{case['id']} / {len(corpus['utterances'])}: {case['text']}",flush=True)
                    if input('Mikrofon KAPALI. Başlatmak için Enter, iptal için q: ').strip().lower()=='q':raise KeyboardInterrupt()
                    timed_out=threading.Event()
                    def expired():
                        timed_out.set();audio.discard();print('\n[MİKROFON KAPALI] 15 saniye sınırı; bu kayıt atıldı.',flush=True)
                    timer=threading.Timer(MAX_SECONDS,expired);timer.daemon=True
                    try:
                        audio.start();timer.start()
                        print('[MİKROFON AÇIK — DİNLENİYOR] Şimdi okuyun. Bitince Enter; q/Ctrl+C iptal.',flush=True)
                        if input().strip().lower()=='q':raise KeyboardInterrupt()
                        if timed_out.is_set():continue
                        clip=audio.finish()
                        print('[MİKROFON KAPALI]',flush=True)
                        if clip.duration()<.2:
                            clip.data[:]=b'\0'*len(clip.data);clip.data.clear()
                            print('Kayıt çok kısa; yeniden deneyin.');continue
                        break
                    finally:
                        timer.cancel()
                        if timer.ident is not None:timer.join(2)
                        audio.discard()
                        if timer.is_alive():raise RuntimeError('Önceki mikrofon kapatma işlemi bitmedi; yeni kayıt açılmadı.')
            # Hakem metni modele iletilmez. Kaynak hash'i bütün model/settings satırlarına aynen yazılır.
            _,quality=prepare_audio(clip.data,clip.sample_rate,clip.channels)
            fixtures.append(dict(case=case,clip=clip,sha256=hashlib.sha256(clip.data).hexdigest(),quality=quality))
        import numpy as np
        for case in corpus['negative_cases']:
            count=int(case['seconds']*16000)
            data=(np.zeros(count,dtype='<i2') if case['kind']=='silence' else np.random.default_rng(case['seed']).integers(-2000,2000,count,dtype=np.int16))
            clip=AudioClip(bytearray(data.tobytes()))
            fixtures.append(dict(case=dict(case,text='',intent='empty',category='negative',split='negative'),clip=clip,
                                 sha256=hashlib.sha256(clip.data).hexdigest(),quality=prepare_audio(clip.data)[1]))
        return fixtures
    except BaseException:
        wipe(fixtures);raise
    finally:
        if audio:audio.discard()
        if engine:engine.close()
        if sys.exc_info()[0] is not None and clip is not None:
            clip.data[:]=b'\0'*len(clip.data);clip.data.clear()


def wipe(fixtures):
    for fixture in fixtures:
        data=fixture['clip'].data;data[:]=b'\0'*len(data);data.clear()
    fixtures.clear()


def evaluate(model,profile,fixtures,rows,phase,output):
    import psutil
    if psutil.virtual_memory().available<512*1048576:
        raise RuntimeError('RAM önkoşulu: en az 512 MiB boş alan gerekli. Diğer uygulamaları kapatıp manuel yeniden deneyin.')
    engine=LocalSpeech(stt_model=model,profile=profile);cancel=threading.Event()
    try:
        for fixture in fixtures:
            case=fixture['case'];cold=engine.process is None;actual='';error=None;recognition_metrics={}
            with ResourceSampler(cancel) as measured:
                try:
                    result=engine.recognize_detailed(fixture['clip'],cancel)
                    actual=result.text;recognition_metrics=result.metrics
                except VoiceError as exc:error=exc.code
            row=dict(phase=phase,model=model,profile=profile,id=case['id'],category=case['category'],split=case['split'],
                     reference=case['text'],transcript=actual,fixture_sha256=fixture['sha256'],cold=cold,
                     error_code=error,audio_metrics=recognition_metrics,**measured.result)
            if case['category']=='negative':row.update(false_speech=bool(actual))
            else:row.update(score(case['text'],actual,case['intent']))
            rows.append(row)
            print(json.dumps(row,ensure_ascii=True),flush=True)
            output.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
            if measured.guard:raise RuntimeError('RAM güvenlik sınırı nedeniyle test durdu; ham kayıtlar temizlenecek.')
    finally:
        child=engine.process;engine.close()
        if child is not None and child.poll() is None:raise RuntimeError('Model worker çıkışı doğrulanamadı.')


def summarize(rows,phase=None):
    result=[]
    for model,profile in sorted({(r['model'],r['profile']) for r in rows if phase is None or r['phase']==phase}):
        group=[r for r in rows if r['model']==model and r['profile']==profile and (phase is None or r['phase']==phase)]
        speech=[r for r in group if r['category']!='negative'];neg=[r for r in group if r['category']=='negative']
        commands=[r for r in speech if r['category'] in {'arithmetic','windows','unsupported'}]
        warm=[r['seconds'] for r in speech if not r['cold']]
        result.append(dict(model=model,profile=profile,cases=len(speech),
                           wer=sum(r['word_edits'] for r in speech)/max(1,sum(r['reference_words'] for r in speech)),
                           cer=sum(r['char_edits'] for r in speech)/max(1,sum(r['reference_chars'] for r in speech)),
                           exact_accuracy=sum(r['exact'] for r in speech)/max(1,len(speech)),
                           intent_accuracy=sum(r['intent_correct'] for r in speech)/max(1,len(speech)),
                           command_accuracy=sum(r['command_correct'] for r in commands)/max(1,len(commands)),
                           cold_seconds=[r['seconds'] for r in speech if r['cold']],warm_median_seconds=statistics.median(warm) if warm else None,
                           sampled_peak_rss_mib=max(r['sampled_peak_rss_mib'] for r in group),
                           worker_peak_wset_mib=max(r['worker_peak_wset_mib'] for r in group),
                           cpu_one_core_percent=100*sum(r['cpu_seconds'] for r in group)/max(.001,sum(r['seconds'] for r in group)),
                           cpu_seconds=sum(r['cpu_seconds'] for r in group),false_speech=sum(r['false_speech'] for r in neg),
                           holdout_wer=sum(r['word_edits'] for r in speech if r['split']=='holdout')/max(1,sum(r['reference_words'] for r in speech if r['split']=='holdout'))))
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--run',action='store_true')
    parser.add_argument('--source',choices=['synthetic','microphone'],default='synthetic')
    parser.add_argument('--consent-microphone',action='store_true')
    parser.add_argument('--input-device',type=int)
    parser.add_argument('--models',nargs='+',choices=list(STT_CANDIDATES),default=['tiny','base','small'])
    parser.add_argument('--screen-settings',action='store_true')
    args=parser.parse_args()
    corpus_path=ROOT/'contracts/stt_benchmark_tr.json';corpus=json.loads(corpus_path.read_text(encoding='utf-8'))
    plan=dict(corpus=corpus['version'],spoken_cases=len(corpus['utterances']),negative_cases=len(corpus['negative_cases']),
              models=args.models,source=args.source,profiles=list(PROFILES) if args.screen_settings else ['baseline'],
              downloads=False,audio_persistence=False,default_model_changed=False)
    print(json.dumps(plan,ensure_ascii=True,indent=2),flush=True)
    if not args.run:return
    if args.source=='microphone' and not args.consent_microphone:parser.error('Mikrofon için --consent-microphone gerekli; cihaz açılmadı.')
    if len(set(args.models))!=len(args.models):parser.error('Tekrarlanan model yok.')
    for model in args.models:verify('stt',model)
    output=ROOT/'.nova-smoke/phase06/stt-quality'/datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    output.mkdir(parents=True,exist_ok=False)
    with ResourceSampler(threading.Event()) as idle:threading.Event().wait(.5)
    import psutil
    metadata=dict(plan=plan,corpus_sha256=hashlib.sha256(corpus_path.read_bytes()).hexdigest(),sample_interval_ms=20,
                  idle=idle.result,
                  platform=platform.platform(),python=platform.python_version(),processor=platform.processor(),
                  logical_cpus=psutil.cpu_count(),total_ram_mib=round(psutil.virtual_memory().total/1048576,2),
                  decoding=PROFILES,compute_type='int8',cpu_threads=2,seed=42,
                  model_revisions={m:STT_CANDIDATES[m][0] for m in args.models},
                  source_sha256={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in ['scripts/stt_quality.py','apps/backend/src/nova/integrations/audio_preprocessing.py','apps/backend/src/nova/integrations/speech_recognition.py','apps/backend/src/nova/infrastructure/stt_evaluation.py']},
                  metric_normalization='NFC/Türkçe lower/word punctuation; sayı sözcükleri rakama çevrilmez',
                  fixture_source='Piper dfki CC BY-NC-SA 4.0 synthetic' if args.source=='synthetic' else 'user-consented RAM-only microphone',
                  package_versions={name:importlib.metadata.version(name) for name in ['faster-whisper','ctranslate2','piper-tts','av','numpy','psutil']})
    (output/'metadata.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
    fixtures=[];rows=[];status='complete'
    try:
        fixtures=make_fixtures(corpus,args.source,args.consent_microphone,args.input_device)
        (output/'fixtures.json').write_text(json.dumps([dict(id=f['case']['id'],sha256=f['sha256'],quality=f['quality']) for f in fixtures],indent=2),encoding='utf-8')
        for model in args.models:evaluate(model,'baseline',fixtures,rows,'models',output/'rows.json')
        models=summarize(rows,'models')
        if args.screen_settings:
            # Seçim yalnız development dilimiyle; holdout ayar seçimine katılmaz.
            candidate=min(args.models,key=lambda m:sum(r['word_edits'] for r in rows if r['model']==m and r['split']=='dev')/max(1,sum(r['reference_words'] for r in rows if r['model']==m and r['split']=='dev')))
            subset=[f for f in fixtures if f['case'].get('screen') or f['case']['category']=='negative']
            for profile in PROFILES:
                if profile!='baseline':evaluate(candidate,profile,subset,rows,'settings',output/'rows.json')
            screen_rows=[r for r in rows if r['phase']=='settings' or (r['phase']=='models' and r['model']==candidate and any(f['case']['id']==r['id'] for f in subset))]
            options=summarize(screen_rows)
            best=min(options,key=lambda r:(r['false_speech'],r['wer'],r['profile']!='baseline',r['warm_median_seconds'] or float('inf')))
            if best['profile']!='baseline':evaluate(candidate,best['profile'],fixtures,rows,'validation',output/'rows.json')
            (output/'settings-summary.json').write_text(json.dumps(options,indent=2),encoding='utf-8')
    except KeyboardInterrupt:
        status='cancelled';print('TEST İPTAL. Mikrofon kapatılıyor; RAM ses tamponları temizleniyor.',flush=True)
    except Exception as error:
        status='incomplete';print('TEST DURDU:',str(error),flush=True)
    finally:
        wipe(fixtures)
        summary=dict(status=status,source=args.source,audio_buffers_cleared=True,models=summarize(rows,'models'),validation=summarize(rows,'validation'))
        (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
        print('Rapor:',str(output.relative_to(ROOT)),flush=True)
    if status!='complete':raise SystemExit(130 if status=='cancelled' else 2)


if __name__=='__main__':main()
