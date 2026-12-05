"""CAN07B1: kullanıcı tarafından başlatılan izole KWS tanılaması; üretim entegrasyonu yok."""
import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/backend/src'))
from nova.integrations.wake_poc import POC, MANIFEST, DEFAULT_PHRASE, DEFAULT_THRESHOLD, WakeConfig, WakeError, production_closed, trial_summary

MESSAGES={
    'CAN_MUST_BE_CLOSED':'CAN/NOVA uygulamasını tamamen kapatın; POC üretim ses servisiyle birlikte çalışmaz.',
    'HOST_CHECK_FAILED':'Çalışan uygulama denetimi yapılamadı; mikrofon açılmadı.',
    'MODEL_INTEGRITY':'Model eksik veya SHA256/boyut doğrulaması başarısız. Model hazırlama komutunu kontrol edin.',
    'MODEL_LICENSE':'Modele ait lisans kaydı doğrulanamadı.',
    'KEYWORD_INVALID':'Bu English BPE modeli için ASCII harflerden oluşan 2–4 sözcük kullanın (en çok48 karakter).',
    'THRESHOLD_INVALID':'Eşik0 ile1 arasında, sıfırdan büyük sonlu bir sayı olmalı.',
    'SCORE_INVALID':'Keyword score0,1 ile3 arasında sonlu bir sayı olmalı.',
    'WORKER_NATIVE_EXIT':'Worker sıfır olmayan çıkış koduyla kapandı; cleanup başarılı sayılmadı.',
    'WORKER_FORCED_STOP':'Worker zaman aşımında zorla sonlandırıldı; temiz kapanış doğrulanmadı.',
    'WORKER_SHUTDOWN_ACK':'Süreç kapandı ancak shutdown ACK alınmadı; cleanup başarılı sayılmadı.',
    'WORKER_CONTROL_THREAD':'Worker kontrol thread kapanışı doğrulanamadı.',
    'KEYWORD_UNREPRESENTABLE':'İfade modelin BPE sözlüğünde temsil edilemiyor.',
    'KEYWORD_RESULT':'Beklenmeyen keyword sonucu reddedildi.',
    'MIC_UNAVAILABLE':'Mikrofon açılamadı veya cihaz bağlantısı kesildi. Aygıtı kontrol edip tanılamayı yeniden başlatın.',
    'MIC_DEVICE_CHANGED':'Mikrofon kimliği değişti; yeniden listeleyip açıkça seçin.',
    'AUDIO_FORMAT':'Mikrofon formatı veya sample rate doğrulanamadı.',
    'AUDIO_OVERFLOW':'Ses kuyruğu/driver taşması; bu deneme geçersiz.',
    'ENGINE_OR_DEVICE_FAILED':'Yerel model/cihaz açılamadı. İzole bağımlılıkları ve model manifestini kontrol edin.',
    'ENGINE_VERSION':'POC paket sürümü lock dosyasıyla uyuşmuyor.',
    'WORKER_TIMEOUT':'Worker zaman sınırını aştı; yalnız POC child sonlandırıldı.',
    'WORKER_EXIT':'Worker beklenmedik biçimde kapandı.',
    'PROTOCOL':'POC kontrol mesajı doğrulanamadı.',
    'POC_BUSY':'Başka bir POC mikrofon tanılaması açık.',
    'USER_ACTION_REQUIRED':'Mikrofon için --run --consent-microphone ve etkileşimli terminal gerekir.',
}


def worker_environment():
    result={k:os.environ[k] for k in ('SystemRoot','WINDIR','TEMP','TMP') if k in os.environ}
    result.update(PATH=str(Path(result.get('SystemRoot',r'C:\Windows'))/'System32') if sys.platform=='win32' else '/usr/bin:/bin',
                  OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',
                  HF_HUB_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
    return result


class Worker:
    def __init__(self, action, config):
        self.events=queue.Queue(maxsize=256);self.stderr_tail=bytearray();self.shutdown_ack=False
        self.forced=False;self.closed=False
        self.process=subprocess.Popen([getattr(sys,'_base_executable',sys.executable),'-I','-S','-u',
                                       str(ROOT/'scripts/wake_poc_worker.py')],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=ROOT,
            env=worker_environment(),creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
        def read():
            try:
                while line:=self.process.stdout.readline(8193):
                    if len(line)>8192 or not line.endswith(b'\n'):break
                    self.events.put(json.loads(line),timeout=1)
            except Exception:pass
        def read_errors():
            try:
                while chunk:=self.process.stderr.read(1024):
                    self.stderr_tail.extend(chunk)
                    if len(self.stderr_tail)>16384:del self.stderr_tail[:-16384]
            except (OSError,ValueError):pass
        self.reader=threading.Thread(target=read,daemon=True)
        self.error_reader=threading.Thread(target=read_errors,daemon=True)
        self.reader.start();self.error_reader.start()
        self.send(dict(action=action,phrase=config.phrase,threshold=config.threshold,score=config.score))

    def send(self, value):
        try:
            self.process.stdin.write(json.dumps(value).encode()+b'\n');self.process.stdin.flush()
        except (OSError,ValueError):raise WakeError('WORKER_EXIT') from None

    def receive(self, timeout=30):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            try:
                value=self.events.get(timeout=min(.1,max(.001,deadline-time.monotonic())))
                if not isinstance(value,dict) or 'event' not in value:raise WakeError('PROTOCOL')
                if value['event']=='error':raise WakeError(value.get('code','PROTOCOL'))
                return value
            except queue.Empty:
                if self.process.poll() is not None:raise WakeError('WORKER_EXIT') from None
        raise WakeError('WORKER_TIMEOUT')

    def close(self):
        if self.closed:return self.outcome
        if self.process.poll() is None:
            try:self.send({'op':'stop'})
            except WakeError:pass
        # EOF kontrol okuyucusunu interpreter teardown başlamadan serbest bırakır.
        try:self.process.stdin.close()
        except (OSError,ValueError):pass
        if self.process.poll() is None:
            try:self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.forced=True;self.process.kill();self.process.wait(timeout=3)
        self.reader.join(2);self.error_reader.join(2)
        while True:
            try:
                event=self.events.get_nowait()
                if event.get('event')=='shutdown_ready':self.shutdown_ack=True
            except queue.Empty:break
        for stream in (self.process.stdout,self.process.stderr):
            try:stream.close()
            except OSError:pass
        code=self.process.returncode
        self.outcome=dict(exit_confirmed=code is not None,exit_code=code,
            exit_hex=f'0x{code & 0xffffffff:08X}' if code is not None else None,
            forced=self.forced,shutdown_ack=self.shutdown_ack,
            reader_threads_stopped=not self.reader.is_alive() and not self.error_reader.is_alive(),
            stderr_tail=self.stderr_tail.decode('utf-8',errors='replace'))
        self.outcome['successful']=(code==0 and not self.forced and self.shutdown_ack and self.outcome['reader_threads_stopped'])
        self.outcome['error_code']=(None if self.outcome['successful'] else
            'WORKER_FORCED_STOP' if self.forced else 'WORKER_NATIVE_EXIT' if code!=0 else
            'WORKER_CONTROL_THREAD' if not self.outcome['reader_threads_stopped'] else 'WORKER_SHUTDOWN_ACK')
        self.closed=True;return self.outcome


class Console:
    def __init__(self):
        self.lines=queue.Queue(maxsize=4);self.buffer=''

    def poll(self):
        # TTY stdin'de bloklanan daemon thread oluşturmayın: aynı teardown hatası parent'ta da oluşabilir.
        if sys.platform=='win32':
            import msvcrt
            while msvcrt.kbhit():
                ch=msvcrt.getwch()
                if ch in ('\x00','\xe0'):
                    msvcrt.getwch();continue
                if ch in ('\x03','\x1a'):raise KeyboardInterrupt()
                if ch in ('\r','\n'):
                    print(flush=True)
                    try:self.lines.put_nowait(self.buffer)
                    except queue.Full:raise WakeError('PROTOCOL') from None
                    self.buffer=''
                elif ch=='\b':
                    if self.buffer:self.buffer=self.buffer[:-1];print('\b \b',end='',flush=True)
                elif len(self.buffer)<64:
                    self.buffer+=ch;print(ch,end='',flush=True)
        else:
            import select
            if select.select([sys.stdin],[],[],0)[0]:self.lines.put_nowait(sys.stdin.readline() or 'q')

    def prompt(self, text):
        # Önceki capture'ın artan Enter/CRLF girdisi yeni mikrofonu otomatik açamaz.
        self.poll()
        while True:
            try:
                if self.lines.get_nowait().strip().lower()=='q':raise KeyboardInterrupt()
            except queue.Empty:break
        self.buffer=''
        print(text,flush=True)
        while True:
            self.poll()
            try:
                if self.lines.get_nowait().strip().lower()=='q':raise KeyboardInterrupt()
                return
            except queue.Empty:time.sleep(.02)


class ProbeLock:
    def __enter__(self):
        import msvcrt
        POC.mkdir(parents=True,exist_ok=True)
        self.file=(POC/'microphone.lock').open('a+b')
        if self.file.seek(0,2)==0:self.file.write(b'0');self.file.flush()
        self.file.seek(0)
        try:msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            self.file.close();raise WakeError('POC_BUSY') from None
        return self

    def __exit__(self,*args):
        import msvcrt
        self.file.seek(0);msvcrt.locking(self.file.fileno(),msvcrt.LK_UNLCK,1);self.file.close()


class Resources:
    """CLI+own worker100ms sampled RSS/CPU; başka süreçlerin argv/env'i okunmaz."""
    def __init__(self):
        import psutil
        self.ps=psutil;self.root=psutil.Process();self.phase='baseline';self.rows=[]
        self.stop=threading.Event();self.thread=threading.Thread(target=self.sample,daemon=True)

    def sample(self):
        previous={};last=time.monotonic();last_phase=self.phase
        while not self.stop.is_set():
            now=time.monotonic();current={};rss=0;partial=0
            try:processes=[self.root,*self.root.children(recursive=True)]
            except self.ps.Error:processes=[self.root];partial+=1
            for p in processes:
                try:
                    cpu=p.cpu_times();current[(p.pid,p.create_time())]=cpu.user+cpu.system;rss+=p.memory_info().rss
                except self.ps.Error:partial+=1
            elapsed=now-last
            cpu=sum(max(0,v-previous[k]) for k,v in current.items() if k in previous)
            if len(self.rows)<36000:
                self.rows.append(dict(phase=self.phase,rss_mib=rss/1048576,seconds=elapsed,
                    cpu_seconds=cpu if self.phase==last_phase else 0,
                    system_available_mib=self.ps.virtual_memory().available/1048576,
                    partial=partial,first_seen=sum(k not in previous for k in current)))
            previous=current;last=now;last_phase=self.phase;self.stop.wait(.1)

    def summary(self):
        result={}
        for phase in sorted({x['phase'] for x in self.rows}):
            rows=[x for x in self.rows if x['phase']==phase];duration=sum(x['seconds'] for x in rows)
            result[phase]=dict(samples=len(rows),seconds=duration,
                mean_rss_mib=sum(x['rss_mib']*x['seconds'] for x in rows)/max(.001,duration),
                peak_rss_mib=max(x['rss_mib'] for x in rows),
                mean_machine_cpu_percent=sum(x['cpu_seconds'] for x in rows)/max(.001,duration)/max(1,self.ps.cpu_count())*100,
                partial=sum(x['partial'] for x in rows),first_seen_intervals=sum(x['first_seen'] for x in rows))
        result['min_system_available_mib']=min((x['system_available_mib'] for x in self.rows),default=None)
        return result


def collect(worker, console, device, kind, seconds):
    if not production_closed():raise WakeError('CAN_MUST_BE_CLOSED')
    worker.send(dict(op='start',device=device,seconds=seconds,kind=kind))
    deadline=time.monotonic()+seconds+10
    opened=False;finished=False;deliveries={}
    while time.monotonic()<deadline:
        try:
            event=worker.receive(.1)
        except WakeError as e:
            if str(e)!='WORKER_TIMEOUT':raise
            event=None
        if event:
            if event['event']=='mic_open':
                opened=True
                print(f"[MİKROFON AÇIK] {event['device']['name']} · {event['rate']}Hz/{event['channels']} kanal",flush=True)
                print('Pozitifte1sn bekleyip ifadeyi söyleyin; son hece sonrası Enter. Diğer modlarda önceki yönergeyi izleyin. q/Ctrl+C iptal.',flush=True)
            elif event['event']=='detected':
                received=time.monotonic()
                if 'detection_index' in event:
                    deliveries[event['detection_index']]=dict(
                        worker_event_to_parent_ms=(received-event['worker_event_monotonic'])*1000,
                        worker_callback_to_parent_ms=(received-event['callback_received_monotonic'])*1000)
                print('ALGILANDI: '+event['keyword'],flush=True)
            elif event['event']=='trial':
                for i,hit in enumerate(event['detections']):hit.update(deliveries.get(i,{}))
                print('[MİKROFON KAPALI — cihaz bırakıldı]',flush=True);return event
            else:raise WakeError('PROTOCOL')
        console.poll()
        try:
            line=console.lines.get_nowait().strip().lower()
            if line=='q':raise KeyboardInterrupt()
            if opened and not finished:
                worker.send({'op':'finish'});finished=True
        except queue.Empty:pass
    raise WakeError('WORKER_TIMEOUT')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--check',action='store_true',help='Model+silence kontrolü; mikrofon açmaz')
    mode.add_argument('--run',action='store_true',help='20+pozitif, ayrı konuşma/noise manuel testi')
    mode.add_argument('--probe-mic',action='store_true',help='Tek manuel cihaz denemesi;20 denemelik kalite kabulü değildir')
    mode.add_argument('--list-devices',action='store_true',help='Cihaz listesi; capture açmaz')
    mode.add_argument('--negative-only',action='store_true',help='Ayrı, en az10dk aktif negatif konuşma/noise protokolü')
    parser.add_argument('--consent-microphone',action='store_true')
    parser.add_argument('--phrase',default=DEFAULT_PHRASE)
    parser.add_argument('--threshold',type=float,default=DEFAULT_THRESHOLD)
    parser.add_argument('--score',type=float,default=1.0)
    parser.add_argument('--negative-minutes',type=int,default=10)
    parser.add_argument('--device',type=int)
    parser.add_argument('--attempts',type=int,default=20)
    parser.add_argument('--negative-seconds',type=int,default=60)
    parser.add_argument('--noise-seconds',type=int,default=30)
    args=parser.parse_args(argv)
    config=WakeConfig(args.phrase.upper(),args.threshold,args.score)
    if (not 20<=args.attempts<=100 or not 15<=args.negative_seconds<=90 or not 15<=args.noise_seconds<=90
            or not 10<=args.negative_minutes<=30
            or args.device is not None and not 0<=args.device<=1024):parser.error('Deneme/süre/cihaz sınırı geçersiz.')
    capture_requested=args.run or args.probe_mic or args.negative_only
    if not (capture_requested or args.check or args.list_devices):
        print('KAPALI. --check model deneyi; --run --consent-microphone manuel mikrofon testi. CAN kapalı olmalı.')
        return 0
    if capture_requested and (not args.consent_microphone or not sys.stdin.isatty()):
        raise WakeError('USER_ACTION_REQUIRED')
    if capture_requested and not production_closed():raise WakeError('CAN_MUST_BE_CLOSED')
    if POC.is_symlink() or not POC.resolve().is_relative_to((ROOT/'.nova-smoke').resolve()):
        raise WakeError('PROTOCOL')
    POC.mkdir(parents=True,exist_ok=True)
    run=POC/'runs'/(datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:6])
    run.mkdir(parents=True)
    report=dict(kind='native_user_operated' if capture_requested else 'engine_only_no_microphone',
                mode='negative_only' if args.negative_only else 'probe_microphone' if args.probe_mic else 'full_trial' if args.run else 'check',
                phrase=config.phrase,threshold=config.threshold,score=config.score,rows=[],status='running',
                no_audio_persistence=True,cloud_calls=0,tool_calls=0,
                call_accounting='Provider/tool port bağlı değil; sıfır by construction, network capture ölçümü değil.',
                model_manifest_sha256=__import__('hashlib').sha256(MANIFEST.read_bytes()).hexdigest(),
                cpu_scale='CLI+own child user+system /duvar zamanı/logical CPU; tüm makine=%100',
                source_sha256={p:__import__('hashlib').sha256((ROOT/p).read_bytes()).hexdigest() for p in
                    ['scripts/wake_word_poc.py','scripts/wake_poc_worker.py','scripts/requirements-wake-poc.lock.txt',
                     'apps/backend/src/nova/integrations/wake_poc.py','apps/backend/src/nova/integrations/wake_poc_worker.py']},
                limitations=['RSS shared sayfaları çift sayabilir;100ms örnekler kısa tepeleri kaçırabilir.',
                             'callback→event kuyruk+decode gecikmesidir; fiziksel son hece→algılama ölçümü değildir.',
                             'Elle son-hece işareti insan/pipe gecikmesi içerir; negatif farklar korunur.',
                             'CAN kapalı olmalı; production-wide atomik mikrofon entegrasyonu yoktur.'])
    sampler=Resources();worker=None;console=None;lock=None
    sampler.thread.start()
    try:
        if capture_requested:
            lock=ProbeLock();lock.__enter__();console=Console()
            console.prompt('CAN/NOVA kapalı olmalı. Mikrofon KAPALI. Hazırlığı başlatmak için Enter; q iptal.')
        if not args.list_devices:time.sleep(5)
        sampler.phase='model_load'
        worker=Worker('devices' if args.list_devices else 'run' if capture_requested else 'check',config)
        ready=worker.receive(45);report['engine']=ready
        if args.list_devices:
            print(json.dumps(ready,ensure_ascii=False,indent=2));report['status']='devices_only';return 0
        if ready['event']!='ready' or ready['silence_detections']!=0:raise WakeError('PROTOCOL')
        print(f"Model hazır. BPE: {' '.join(ready['pieces'])}; yükleme {ready['load_seconds']:.4f}sn. Mikrofon KAPALI.",flush=True)
        sampler.phase='loaded_idle';time.sleep(5)
        if capture_requested:
            trials=([('negative',60)]*(args.negative_minutes+1) if args.negative_only else [('probe',8)] if args.probe_mic else
                    [('positive',8)]*args.attempts+[('negative',args.negative_seconds),('noise',args.noise_seconds)])
            for index,(kind,seconds) in enumerate(trials,1):
                text=('Cihaz/idle denemesi: sessiz bekleyin veya planlanan USB çıkarma/takma adımını yapın.' if kind=='probe' else
                      f'{config.phrase} ifadesini1 kez söyleyin.' if kind=='positive' else
                      'Hedef ifadeyi söylemeden olağan Türkçe konuşun.' if kind=='negative' else
                      'Hedef ifadeyi söylemeden fan/klavye/olağan ortam gürültüsünü deneyin.')
                console.prompt(f'\n{index}/{len(trials)} {kind}: {text}\nMikrofon KAPALI. Başlat: Enter; q iptal.')
                report['active_trial']=dict(index=index,kind=kind,completed=False,exposure_seconds=None)
                sampler.phase=kind
                row=collect(worker,console,args.device,kind,seconds);row['index']=index
                report['rows'].append(row);report['active_trial']=None;sampler.phase='loaded_idle'
                (run/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
                if args.negative_only and sum(r['audio_seconds'] for r in report['rows'])>=args.negative_minutes*60:break
        report['status']='completed'
        return 0
    except KeyboardInterrupt:
        report['status']='cancelled';print('\nİptal: POC mikrofonu ve worker kapatılıyor.',flush=True);return 130
    except WakeError as e:
        report['status']='failed';report['error_code']=str(e);raise
    finally:
        sampler.phase='stopping'
        if worker:
            report['worker_cleanup']=worker.close()
            report['worker_exit_confirmed']=worker.process.poll() is not None
            report['worker_exit_code']=worker.process.returncode
            if not report['worker_cleanup']['successful']:
                report['interaction_status']=report['status'];report['status']='failed'
                report['cleanup_error']=report['worker_cleanup'].get('error_code') or 'WORKER_NATIVE_EXIT'
        if lock and getattr(lock,'file',None) and not lock.file.closed:lock.__exit__(None,None,None)
        sampler.stop.set();sampler.thread.join(2)
        report['resources']=sampler.summary();report['summary']=trial_summary(report['rows'])
        if args.negative_only:
            report['negative_requested_seconds']=args.negative_minutes*60
            report['negative_exposure_complete']=report['summary']['negative_seconds']>=args.negative_minutes*60
            if not report['negative_exposure_complete'] and report['status']=='completed':report['status']='incomplete'
        import platform
        report['machine']=dict(os=platform.platform(),python=platform.python_version(),logical_cpus=sampler.ps.cpu_count(),
                               physical_ram_mib=sampler.ps.virtual_memory().total/1048576)
        (run/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
        if worker and not report['worker_cleanup']['successful']:
            print('[KAPANIŞ BAŞARISIZ] Native exit: '+str(report['worker_cleanup'].get('exit_hex'))+'; rapor: '+str(run/'report.json'),flush=True)
            raise WakeError(report['cleanup_error'])
        print('[MİKROFON KAPALI] Rapor: '+str(run/'report.json'),flush=True)


if __name__=='__main__':
    try:sys.exit(main())
    except WakeError as e:
        print(MESSAGES.get(str(e),'Yerel POC tamamlanamadı.')+' ('+str(e)+')',file=sys.stderr);sys.exit(1)
