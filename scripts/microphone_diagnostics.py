"""Phase06G: beş manuel RAM kaydı; small ile üç kontrollü VAD profili."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sys
import threading
import time
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/backend/src'))
from nova.domain.voice import AudioClip,VoiceError,MAX_SECONDS
from nova.integrations.diagnostic_capture import DiagnosticCapture
from nova.integrations.local_diagnostics import LocalDiagnostics
from nova.integrations.audio_diagnostics import DIAGNOSTIC_PROFILES

PHRASES=[
    ('g01','İki artı iki kaç?'),('g02','Üç artı iki kaç?'),('g03',"Not Defteri'ni aç"),
    ('g04','Bugün kendimi iyi hissediyorum.'),('g05','Python ile SQLite nasıl kullanılır?'),
]
BOUNDARY_LABELS={'possible_boundary_activity':'Sınırda aktivite var; kesilme olasılığı, kanıt değil',
    'not_demonstrated':'Kesilme gösterilemedi; hecenin tam olduğu kanıtlanmadı',
    'insufficient_evidence':'Konuşma sınırı için yetersiz kanıt'}


def wipe(clips):
    for item in clips:
        data=item['clip'].data;data[:]=b'\0'*len(data);data.clear()


def record_one(device,read=input,capture_factory=DiagnosticCapture):
    if read('Mikrofon KAPALI. Başlatmak için Enter; iptal q: ').strip().lower()=='q':raise KeyboardInterrupt()
    capture=capture_factory();expired=threading.Event();timer=None;clip=None
    def timeout():
        expired.set();capture.close();print('\n[MİKROFON KAPALI] 15 saniye sınırı; kayıt atıldı.',flush=True)
    try:
        print('[MİKROFON AÇILIYOR] Dinleniyor göstergesini bekleyin.',flush=True)
        info=capture.start(device)
        timer=threading.Timer(MAX_SECONDS,timeout);timer.daemon=True;timer.start()
        print(f"[MİKROFON AÇIK — DİNLENİYOR] {info['device']['name']} / {info['stream_rate']:g} Hz / {info['stream_channels']} kanal",flush=True)
        print('Cümleyi okuyun; son hece bittikten sonra Enter. q/Ctrl+C iptal.',flush=True)
        if read().strip().lower()=='q':raise KeyboardInterrupt()
        if expired.is_set():raise VoiceError('AUDIO_LIMIT')
        clip,info=capture.finish()
        print('[MİKROFON KAPALI]',flush=True)
        return clip,info
    finally:
        if timer:
            timer.cancel()
            if timer.ident is not None:timer.join(5)
        if sys.exc_info()[0] is not None and clip is not None:
            clip.data[:]=b'\0'*len(clip.data);clip.data.clear()
        try:capture.close()
        except BaseException:
            if clip is not None:clip.data[:]=b'\0'*len(clip.data);clip.data.clear()
            raise


def capture_five(device,read=input,capture_factory=DiagnosticCapture):
    clips=[];clip=None
    try:
        for ident,expected in PHRASES:
            print(f'\n{ident} — {expected}',flush=True)
            clip,info=record_one(device,read,capture_factory)
            clips.append(dict(id=ident,expected=expected,clip=clip,capture=info,
                              sha256=hashlib.sha256(clip.data).hexdigest()))
        return clips
    except BaseException:
        wipe(clips)
        if clip is not None:clip.data[:]=b'\0'*len(clip.data);clip.data.clear()
        raise


def compare(clips,rows,cancel,analyzer,save):
    for item in clips:
        try:
            for profile in DIAGNOSTIC_PROFILES:
                if cancel.is_set():raise KeyboardInterrupt()
                started=time.perf_counter()
                result=analyzer.analyze(item['clip'],cancel,profile)
                row=dict(id=item['id'],expected=item['expected'],fixture_sha256=item['sha256'],
                    capture=item['capture'],roundtrip_seconds=time.perf_counter()-started,**result)
                rows.append(row);save()
                print(f"{item['id']} / {profile}: Algılanan: {result['text'] or '(boş)'}; STT {result['timing']['transcription_seconds']:.2f} sn",flush=True)
        finally:
            item['clip'].data[:]=b'\0'*len(item['clip'].data);item['clip'].data.clear()


def render_report(report):
    rows=report['rows']
    lines=['# NOVA Phase06G — Mikrofon/VAD tanılaması','',
        f"Kaynak: {report['source']}; durum: {report['status']}; ham tampon temizliği: {report['audio_buffers_cleared']}.",
        'Sınır/enerji/VAD tahminleri fonem kesilmesini veya gürültü nedenini kanıtlamaz. Energy20ms, Silero32ms çözünürlüğündedir. VAD-off bütün kaydı kullanır; raw VAD bölgeleri onda yalnız bağımsız ölçümdür.',
        '', '| Cümle | Beklenen | Profil | Ham tanıma | STT sn | Model yükleme sn | Baş sınır | Son sınır |',
        '|---|---|---|---|---:|---:|---|---|']
    def esc(value):return str(value).replace('|','\\|').replace('\n',' ')
    for r in rows:
        lines.append('| '+' | '.join(map(esc,[r['id'],r['expected'],r['profile'],r['text'] or r['error_code'],
            f"{r['timing']['transcription_seconds']:.3f}",f"{r['timing']['model_load_seconds']:.3f}",
            BOUNDARY_LABELS[r['boundary']['start']],BOUNDARY_LABELS[r['boundary']['end']]]))+' |')
    for r in rows:
        q=r['signal'];e=r['energy'];v=r['vad'];c=r['capture']
        lines+=['',f"## {r['id']} / {r['profile']}",
            f"Mikrofon: {c.get('device',{}).get('name','Sentetik; mikrofon yok')} / {c.get('device',{}).get('host_api','—')}; kimlik {c.get('device',{}).get('id','—')}. Cihazın bildirdiği default hız {c.get('device_default_rate','—')}; istenen {c.get('requested_rate',q['source_rate'])}; stream {c.get('stream_rate','—')} Hz. OS/PortAudio bildirimi fiziksel ADC clock ölçümü değildir.",
            f"Kaynak {q['source_rate']} Hz / {q['source_channels']} kanal → STT16000 Hz mono. RMS {q['rms']:.5f}; RMS dBFS {q['rms_dbfs']}; peak {q['peak']:.4f}; clipping %{q['clipping_fraction']*100:.3f}; kayıt {q['audio_seconds']:.3f}sn.",
            f"Enerjiye göre ilk/son aktivite {e['first_active_seconds']} / {e['last_active_seconds']}sn; baş/son düşük enerji {e['leading_quiet_seconds']:.3f} / {e['trailing_quiet_seconds']:.3f}sn. Eşik {e['threshold_rms']}; gürültü veya gerçek sessizlik ayrımı değildir.",
            f"Padsiz Silero bölgeleri {v['raw_regions']}; {'gerçek Whisper VAD' if v['enabled'] else 'VAD-off inference'} bölgeleri {v['applied_regions']}. İstenen pad {v['pad_ms']}ms; gerçek VAD çağrısı gözlendi: {v['observed']}. Düşük RMS nedeniyle decode atlanmışsa applied boş olabilir.",
            f"Tutulan {v['retained_seconds']:.3f}sn; Whisper bildirimi {v['reported_retained_seconds']}; durum {r['error_code'] or 'metin üretildi'}.",
            f"STT {r['timing']['transcription_seconds']:.3f}sn (normal VAD dahil); ek padsiz VAD probe {r['timing']['vad_probe_seconds']:.3f}sn; model load {r['timing']['model_load_seconds']:.3f}sn; parent roundtrip {r['roundtrip_seconds']:.3f}sn.",
            f"Bırakma sonrası pay: istenen {c.get('post_release_tail_seconds','—')}, ölçülen {c.get('release_tail_elapsed_seconds','—')}sn; stop {c.get('stop_seconds','—')}sn. CLI Enter bırakması UI pointer/key event gecikmesini ölçmez."]
        lines.append('Bölge süreleri (sn): '+str([dict(start=a,end=b,duration=round(b-a,5)) for a,b in v['applied_regions']]))
        if v['raw_regions']:
            lines.append(f"Padsiz VAD başlangıç/bitiş tahmini {v['raw_regions'][0][0]:.3f}/{v['raw_regions'][-1][1]:.3f}sn; bu fonetik hece sınırı değildir.")
        if len(v['raw_regions'])==len(v['applied_regions']) and v['enabled']:
            padding=[dict(before_ms=round(1000*(raw[0]-pad[0]),2),after_ms=round(1000*(pad[1]-raw[1]),2)) for raw,pad in zip(v['raw_regions'],v['applied_regions'])]
            lines.append(f'Bölge başına etkin padding (kayıt sınırı/komşu bölgeyle kısılabilir): {padding}.')
        if r['text'] and not v['raw_regions']:
            lines.append('Uyarı: Metin üretildi fakat bağımsız VAD konuşma bölgesi bulmadı. Gürültü, kaçırılan kısık konuşma veya hallucination olabilir; bu metin otomatik komut değildir.')
    lines+=['','Ham ses dosyası oluşturulmadı. Rapor metin/seviye/bölge/timing metadata içerir. Aynı fixture hash aynı PCM girdisini doğrular; akustik neden vermez. Kaynak synthetic ise gerçek mikrofon sonucu değildir. Model/varsayılan/permission/bütçe değişmedi; hiçbir Windows komutu çalıştırılmadı. Phase06 açık, Phase07 başlamadı.']
    return '\n'.join(lines)+'\n'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--run',action='store_true');mode.add_argument('--synthetic-smoke',action='store_true');mode.add_argument('--list-inputs',action='store_true')
    parser.add_argument('--consent-microphone',action='store_true');parser.add_argument('--input-device',type=int)
    args=parser.parse_args()
    if args.list_inputs:
        from nova.integrations.local_audio import LocalAudio
        print(json.dumps(LocalAudio().inputs(),ensure_ascii=False,indent=2));return
    if not args.run and not args.synthetic_smoke:
        print('PLAN: 5 manuel kısa cümle; small CPU/int8; VAD300/off/500ms. Mikrofon açılmadı. --run --consent-microphone ile interaktif terminalde başlatın.');return
    if args.run and (not args.consent_microphone or not sys.stdin.isatty()):parser.error('Manuel mikrofon için --consent-microphone ve interaktif terminal gerekir; cihaz açılmadı.')
    from nova.infrastructure.voice_assets import verify
    try:verify('stt','small')  # Yalnız mevcut pin/hash; indirme yolu yok.
    except VoiceError as error:parser.error(error.message)
    output=ROOT/'.nova-smoke/phase06/microphone-diagnostics'/(datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:6])
    output.mkdir(parents=True,exist_ok=False)
    report=dict(source='microphone' if args.run else 'synthetic',status='incomplete',audio_buffers_cleared=False,
        model='small',compute_type='int8',cpu_threads=2,profiles=DIAGNOSTIC_PROFILES,rows=[])
    import importlib.metadata
    report['versions']={name:importlib.metadata.version(name) for name in ['faster-whisper','ctranslate2','av','numpy','sounddevice']}
    report['source_sha256']={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in [
        'scripts/microphone_diagnostics.py','scripts/capture_worker.py','apps/backend/src/nova/integrations/diagnostic_capture.py',
        'apps/backend/src/nova/integrations/audio_diagnostics.py','apps/backend/src/nova/integrations/local_diagnostics.py',
        'apps/backend/src/nova/integrations/local_audio.py','apps/backend/src/nova/integrations/capture_worker.py',
        'apps/backend/src/nova/integrations/local_speech.py','apps/backend/src/nova/integrations/speech_worker.py']}
    clips=[];analyzer=None;cancel=threading.Event()
    def save():
        (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        (output/'report.md').write_text(render_report(report),encoding='utf-8')
    try:
        if args.run:clips=capture_five(args.input_device)
        else:
            # Sahipli sentetik non-speech; cihaz/model kalitesi için ground truth değildir.
            import numpy as np
            samples=np.zeros(16000,dtype='<i2');samples[4800:11200]=(np.sin(np.arange(6400)*2*np.pi*440/16000)*5000).astype('<i2')
            clip=AudioClip(bytearray(samples.tobytes()));clips=[dict(id='synthetic-tone',expected='(sentetik non-speech; gerçek ses testi değil)',clip=clip,capture={},sha256=hashlib.sha256(clip.data).hexdigest())]
        print('Mikrofon KAPALI. Aynı RAM sesleri üç profilde karşılaştırılıyor. Her zaman Ctrl+C ile iptal.',flush=True)
        analyzer=LocalDiagnostics();compare(clips,report['rows'],cancel,analyzer,save);report['status']='complete'
    except (KeyboardInterrupt,EOFError):
        report['status']='cancelled';print('İptal: mikrofon kapatılıyor, RAM tamponları temizleniyor.',flush=True)
    except VoiceError as error:
        report['error_code']=error.code;print(error.message,flush=True)
    except Exception:
        report['error_code']='VOICE_FAILED';print('Tanılama tamamlanamadı; RAM temizleniyor.',flush=True)
    finally:
        cancel.set()
        wipe(clips);report['audio_buffers_cleared']=all(not c['clip'].data for c in clips)
        try:
            if analyzer:analyzer.close()
        except Exception:
            report['status']='incomplete';report['cleanup_error']='VOICE_FAILED'
        save()
        print('Rapor:',output/'report.md',flush=True)
    if report['status']!='complete':raise SystemExit(130 if report['status']=='cancelled' else 2)


if __name__=='__main__':main()
