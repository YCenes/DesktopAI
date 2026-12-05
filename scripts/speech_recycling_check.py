"""M3A: açık geliştirici eylemiyle izole lifecycle kontrolü; mic/speaker/LLM/tool yok."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import threading
import time
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/backend/src'))
from nova.domain.voice import AudioClip, TEST_SENTENCE
from nova.integrations.local_speech import LocalSpeech
from nova.integrations.wake_poc import production_closed
from nova.infrastructure.resource_journal import ResourceJournal
from nova.infrastructure.windows_memory import snapshot, process_counters
from voice_performance import fingerprint
from memory_calibration import assets, tree_sample


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',action='store_true')
    p.add_argument('--mode',choices=('idle','piper','synthetic-cycle'),default='idle')
    args=p.parse_args()
    if not args.run:print('Kapalı. --run yalnız izole dev kontrolüdür; üretim modu açılmaz.');return 0
    try:
        if not production_closed():p.error('Önce CAN/NOVA uygulamasını tamamen kapatın. İzole check canlı worker’a bağlanmaz.')
    except Exception:p.error('Çalışan CAN denetimi yapılamadı; test başlamadı.')
    initial=snapshot()
    # Eski enable eşiği yalnız dev testin koruyucu önkontrolüdür, yeni admission önerisi değil.
    if not initial['valid'] or initial['available_mib']<384:
        p.error('Geçerli sayaç ve en az384MiB available gerekir; eşik aşılmaz.')
    journal=ResourceJournal()
    engine=LocalSpeech(stt_model='small',profile='vad_padded',allow_recycling=True,journal=journal)
    report=dict(kind='isolated_developer_recycling_check',mode=args.mode,audio_devices_opened=False,
        production_recycling_enabled=False,status='running',source_sha256=fingerprint(),
        script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),model_hashes=assets(),
        configuration=dict(stt_model='small',profile='vad_padded',padding_ms=300,device='cpu',compute_type='int8'),
        initial=initial,checks=[],native_voice_acceptance='OPEN')
    out=ROOT/'.nova-smoke/phase07b-m3a'/(datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:8])
    out.mkdir(parents=True,exist_ok=False)
    print(f'İzole {args.mode} kontrolü: {out}\nMikrofon ve speaker açılmaz; model çıktısı yalnız RAM içindedir.',flush=True)
    def checkpoint(stage,**extra):
        import psutil
        root=psutil.Process()
        tree,_=tree_sample(root,root.create_time(),psutil)
        pid=engine.process.pid if engine.process else None
        report['checks'].append(dict(stage=stage,models=engine.model_status(),system=snapshot(),
            worker=process_counters(pid) if pid else None,own_cli_tree=tree,**extra))
    def retire():
        if not engine.recycling.writer_done.wait(1):raise RuntimeError('worker_io_not_idle')
        outcome=engine.recycle_idle(engine.recycle_ticket())
        report['checks'].append(dict(stage='explicit_recycle',result=outcome))
        if outcome['status']!='recycled':raise RuntimeError('recycle_not_confirmed')
        exited=time.monotonic()
        for target in (0,1,5):
            time.sleep(max(0,target-(time.monotonic()-exited)))
            checkpoint(f'after_exit_{target}s',generation=outcome['generation'],
                       observed_after_exit_ms=(time.monotonic()-exited)*1000)
    try:
        checkpoint('baseline')
        if args.mode=='idle':
            engine._start()  # Model yüklemez; gerçek fixed child ve EOF yolu.
            checkpoint('idle_process');retire()
        else:
            began=time.monotonic()
            pcm,rate=engine.synthesize(TEST_SENTENCE,threading.Event())
            report['checks'].append(dict(stage='initial_synthesis',seconds=time.monotonic()-began))
            checkpoint('piper_loaded')
            if args.mode=='synthetic-cycle':
                clip=AudioClip(bytearray(pcm),rate,1)
                try:
                    began=time.monotonic();recognized=engine.recognize_detailed(clip,threading.Event())
                    report['checks'].append(dict(stage='synthetic_stt',seconds=time.monotonic()-began,
                                                 recognized_nonempty=bool(recognized.text)))
                finally:clip.data[:]=b'\0'*len(clip.data);clip.data.clear()
                checkpoint('whisper_and_piper_loaded')
            del pcm
            retire()
            # Komutun açık kapsamı: ikinci, yeni bir istek. Başarısız ilk istek tekrarlanmıyor.
            began=time.monotonic();pcm,rate=engine.synthesize(TEST_SENTENCE,threading.Event());del pcm
            report['checks'].append(dict(stage='new_piper_synthesis',seconds=time.monotonic()-began))
            checkpoint('new_piper_only');retire()
        report['status']='completed'
    except KeyboardInterrupt:report['status']='cancelled'
    except Exception:report['status']='failed'  # Serbest exception/driver/ses/metin rapora girmez.
    finally:
        engine.close()
        report['journal']=journal.view()
        report['final']=snapshot()
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
        print(f"{report['status']}: {out/'report.json'}; mic/speaker açılmadı, Phase07B OPEN.")
    return 0 if report['status']=='completed' else 1


if __name__=='__main__':raise SystemExit(main())
