"""CAN M1: salt okunur Windows RAM/commit ölçeri; hiçbir ses/API/tool isteği yapmaz."""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import time
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'apps/backend/src'))
from nova.infrastructure.windows_memory import snapshot
from nova.api.calibration_schemas import Calibration
from nova.domain.memory_replay import STAGES
from nova.infrastructure.voice_assets import STT_CANDIDATES, TTS_FILES
from nova.integrations.wake_poc import REGISTRY
from voice_performance import identify, metadata, cpu_interval


def hash_file(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def assets():
    # Yalnız kontrollü model dosyaları; indir/verify/model-load yapılmaz, sır/env okunmaz.
    paths=[ROOT/'contracts/wake_poc_model.json']
    paths.extend(ROOT/'.nova-models/stt-small'/name for name in STT_CANDIDATES['small'][1])
    paths.extend(ROOT/'.nova-models/tts'/name for name in TTS_FILES)
    paths.extend(ROOT/'.nova-smoke/phase07b1/model'/name for name in REGISTRY['files'])
    result={}
    for p in paths:
        if any(q.is_symlink() or q.is_junction() for q in [p,*p.parents] if q.is_relative_to(ROOT)):
            raise ValueError('Model yolu reparse içeriyor.')
        result[p.relative_to(ROOT).as_posix()]=hash_file(p) if p.is_file() else None
    return result


def tree_sample(root, identity, ps):
    if not root.is_running() or root.create_time()!=identity:raise ValueError('Host kimliği değişti.')
    partial=0
    try:family=[root,*root.children(recursive=True)]
    except ps.Error:family=[root];partial=1
    rss=private=count=0;coverage=True;counters={};deadline=time.monotonic()+.05
    for index,p in enumerate(family):
        if index>=64 or time.monotonic()>deadline:
            partial+=len(family)-index;break
        try:
            identity_key=(p.pid,p.create_time());memory=p.memory_info();cpu=p.cpu_times()
            rss+=memory.rss;value=getattr(memory,'private',None)
            if type(value) is int and value>=0:private+=value
            else:coverage=False
            counters[identity_key]=cpu.user+cpu.system;count+=1
        except ps.Error:partial+=1
    return dict(rss_mib=rss/1048576,private_commit_mib=private/1048576,
                private_coverage=coverage,processes=count,partial_processes=partial),counters


def summary(rows):
    valid=[r for r in rows if r['valid'] and r['partial_processes']==0 and r['private_coverage']]
    duration=sum(r.get('interval_seconds',0) for r in rows)
    return dict(samples=len(rows),valid_complete_samples=len(valid),
        sampled_peak_tree_rss_mib=max((r['rss_mib'] for r in valid),default=None),
        sampled_peak_tree_private_mib=max((r['private_commit_mib'] for r in valid),default=None),
        min_available_mib=min((r['available_mib'] for r in valid),default=None),
        min_commit_headroom_mib=min((r['commit_headroom_mib'] for r in valid),default=None),
        peak_machine_cpu_percent=max((r['cpu_machine_percent'] for r in rows),default=None),
        first_seen_cpu_intervals=sum(int(r.get('first_seen_processes',0))>0 for r in rows),
        mean_machine_cpu_percent=sum(r['cpu_machine_percent']*r.get('interval_seconds',0) for r in rows)/duration if duration else None)


def stage_windows(events):
    """Parent-observed IPC sınırları; fiziksel ses veya saf native decoder zamanı değil."""
    pending={};windows=[];last_idle={};model_load={};loaded={};wake_start=None;wake_listen=None
    def add(stage,path,start,end):
        if start is not None and end>=start:windows.append(dict(stage=stage,path=path,start_utc_ms=start,end_utc_ms=end,observed_seconds=(end-start)/1000))
    for e in events:
        at=e['memory']['utc_ms'];kind=e['event'];worker=e['worker'];op=e['operation']
        if kind=='created':
            loaded[worker]=set()
            for key,request in pending.items():
                if key[0]==worker and len(request)==3:request[1:]=['unknown',None]
            if worker=='wake':wake_start=at
            last_idle.pop(worker,None)
        if kind=='request_start':
            if worker in last_idle:add('loaded_idle','retained',last_idle.pop(worker),at)
            model={'stt':'whisper','tts':'piper'}.get(op)
            pending[(worker,op)]=[at,'warm_model_in_process' if model in loaded.get(worker,set()) else 'unknown',None]
        if kind=='model_state':
            loaded[worker]={model for model in ('whisper','piper') if e[model]=='loaded'}
            for model in ('whisper','piper'):
                key=(worker,model)
                if e[model]=='loading':
                    model_load[key]=at
                    if (worker,op) in pending:pending[(worker,op)][1]='cold_model_in_process'
                elif e[model]=='loaded' and key in model_load:
                    add('stt_load' if model=='whisper' else 'tts_load','cold_model_in_process',model_load.pop(key),at)
                    if (worker,op) in pending:pending[(worker,op)][2]=at
        if kind=='request_end' and (worker,op) in pending:
            start,path,loaded_at=pending.pop((worker,op))
            add({'stt':'stt','tts':'tts','playback':'playback'}.get(op,op),path,start,at)
            if op in ('stt','tts') and (loaded_at is not None or path=='warm_model_in_process'):
                add('stt_inference' if op=='stt' else 'tts_synthesis',path,loaded_at if loaded_at is not None else start,at)
            if worker=='speech':last_idle[worker]=at
        if worker=='wake' and kind=='ready':add('wake_load','cold_process',wake_start,at)
        if worker=='wake' and kind=='listening':wake_listen=at
        if worker=='wake' and kind in ('exit_begin','detected'):
            add('wake_listening','resident',wake_listen,at);wake_listen=None
        if kind=='exit_begin':
            pending[(worker,'shutdown')]=[at,'existing_lifecycle']
            if worker in last_idle:add('loaded_idle','retained',last_idle.pop(worker),at)
        if kind=='exit' and (worker,'shutdown') in pending:
            loaded.pop(worker,None)
            start,path=pending.pop((worker,'shutdown'))
            add('wake_shutdown' if worker=='wake' else 'speech_shutdown' if worker=='speech' else 'playback_shutdown',path,start,at)
    return windows


def read_rows(path):
    rows=[]
    with path.open(encoding='utf-8',newline='') as stream:
        for r in csv.DictReader(stream):
            for k in ('valid','private_coverage'):r[k]=r[k]=='True'
            for k in ('utc_ms','rss_mib','private_commit_mib','available_mib','commit_headroom_mib','partial_processes','cpu_machine_percent','interval_seconds'):
                r[k]=float(r[k]) if r[k] else None
            rows.append(r)
    return rows


def release_windows(events,rows):
    """Salt okunur post-exit0/1/5sn karşılaştırması; actual sample offset saklanır."""
    result=[];begins={}
    for event in events:
        if event['worker']!='speech':continue
        key=event['pid']
        if event['event']=='exit_begin':begins[key]=event
        if event['event']!='exit':continue
        at=event['memory']['utc_ms']
        points=[]
        for seconds in (0,1,5):
            candidates=[r for r in rows if r['utc_ms']>=at+seconds*1000 and r['valid']
                        and r['private_coverage'] and r['partial_processes']==0]
            row=min(candidates,key=lambda r:r['utc_ms']) if candidates else None
            offset=row['utc_ms']-at-seconds*1000 if row else None
            #100ms hedefinin5katı: yalnız measurement coverage, RAM guard/SLA değil.
            valid=row is not None and offset<=500
            def value(name):
                v=row.get(name) if valid else None
                return float(v) if v not in (None,'') else None
            points.append(dict(target_seconds=seconds,sample_offset_ms=offset,
                coverage='sampled' if valid else 'OPEN_missing_or_late',
                tree_rss_mib=value('rss_mib'),tree_private_mib=value('private_commit_mib'),
                available_mib=value('available_mib'),commit_total_mib=value('commit_total_mib'),
                commit_limit_mib=value('commit_limit_mib'),commit_headroom_mib=value('commit_headroom_mib')))
        result.append(dict(pid=key,exit_utc_ms=at,exit_code=event['exit_code'],forced=event['forced'],ack=event['ack'],
            before=begins.get(key),exit_observation=event,after=points))
    return result


def merge_events(directory,path):
    if path.stat().st_size>200_000:raise ValueError('Event dosyası çok büyük.')
    events=Calibration.model_validate_json(path.read_text(encoding='utf-8-sig')).model_dump()
    report=json.loads((directory/'report.json').read_text(encoding='utf-8'))
    report['worker_events']=events
    report['event_coverage']='partial' if events['dropped'] or events['failures'] else 'bounded_observations'
    rows=read_rows(directory/'samples.csv') if (directory/'samples.csv').exists() else []
    windows=stage_windows(events['events'])
    for window in windows:
        selected=[r for r in rows if window['start_utc_ms']<=r['utc_ms']-r['interval_seconds']*1000 and r['utc_ms']<=window['end_utc_ms']]
        window.update(summary(selected))
        window['coverage']='sampled_proxy' if selected else 'OPEN_no_complete_sample'
    report['stage_windows']=windows
    report['release_windows']=release_windows(events['events'],rows)
    # Kaynak report/samples değişmez; her import yeni türetilmiş rapordur.
    target=directory/f'events-{uuid4().hex[:8]}.json'
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    if windows:
        with target.with_suffix('.csv').open('w',encoding='utf-8',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(windows[0]));writer.writeheader();writer.writerows(windows)
    return target


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list',action='store_true')
    parser.add_argument('--pid',type=int)
    parser.add_argument('--seconds',type=int,default=60)
    parser.add_argument('--phase',choices=('baseline',*STAGES),default='baseline')
    parser.add_argument('--path',choices=('cold','warm','unknown'),default='unknown')
    parser.add_argument('--collect',action='store_true',help='Yalnız sayaçlar; ses için CAN UI içinde ayrı açık kullanıcı eylemi gerekir')
    parser.add_argument('--run',type=Path,help='Önceki kalibrasyon dizinine event import')
    parser.add_argument('--events',type=Path,help='UI’dan elle kopyalanan yalnız Kalibrasyon JSON')
    args=parser.parse_args()
    if args.run or args.events:
        try:
            directory=args.run.resolve()
            if not directory.is_relative_to(ROOT/'.nova-smoke/phase07b-m1'):raise ValueError()
            print(merge_events(directory,args.events))
        except (ValueError,TypeError,OSError,AttributeError):parser.error('M1 run dizini ve geçerli Kalibrasyon JSON gerekir.')
        return 0
    if args.list:
        import voice_performance
        old=sys.argv
        try:sys.argv=[old[0],'--list'];return voice_performance.main()
        finally:sys.argv=old
    if not args.collect:
        print('Kapalı. --collect yalnız sayaç ölçer; mikrofon/speaker açılmaz.');return 0
    if args.pid is None or not 1<=args.seconds<=900:parser.error('Gerçek host PID ve1..900sn gerekir.')
    import psutil as ps
    try:
        root,identity=identify(args.pid,ps)
        info=metadata(root,ps,args.phase)
        info.update(kind='manual_ui_memory_calibration',path_label=args.path,
            model_asset_sha256=assets(),calibration_script_sha256=hash_file(Path(__file__)),
            cold_definition='Yeni worker/model nesnesi; model hash okuması OS dosya cacheini ısıtabilir, reboot/disk-cold değildir',
            audio_control='NONE: yalnız kullanıcı CAN UI içinde opt-in/PTT/test-sesi/submit yapabilir',
            phase_coverage='manual_label: gerçek worker olayları ayrıca import edilmeli',
            metric_coverage='GetPerformanceInfo + own tree RSS/private; sampled peak, OS sorguları atomik değil')
    except (OSError,ValueError,ps.Error):parser.error('Host/metadata okunamadı; sır veya env gerekmez.')
    output=ROOT/'.nova-smoke/phase07b-m1'/(datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:8])
    output.mkdir(parents=True,exist_ok=False)
    print(f'Yalnız sayaç ölçümü: {output}\nSes otomatik açılmaz. İptal Ctrl+C.',flush=True)
    rows=[];status='complete';previous={};previous_time=start=time.monotonic()
    try:
        with (output/'samples.csv').open('w',encoding='utf-8',newline='') as stream:
            writer=None
            while time.monotonic()-start<args.seconds:
                began=time.monotonic();row,current=tree_sample(root,identity,ps);system=snapshot()
                now=time.monotonic()
                _,machine=cpu_interval(previous,current,now-previous_time,info['logical_cpus'])
                row.update(system,interval_seconds=now-previous_time,cpu_machine_percent=machine,
                    first_seen_processes=len(current.keys()-previous.keys()),
                    collection_ms=(now-began)*1000)
                if row['collection_ms']>1000:row.update(valid=False,reason='stale')
                if writer is None:writer=csv.DictWriter(stream,fieldnames=list(row));writer.writeheader()
                writer.writerow(row);stream.flush();rows.append(row)
                previous,previous_time=current,now
                time.sleep(.1)
    except KeyboardInterrupt:status='cancelled'
    except (ValueError,OSError,ps.Error):status='host_lost_or_partial'
    finally:
        info.update(summary(rows),status=status,production_policy_changed=False,native_audio_acceptance='OPEN',
                    worker_event_coverage='OPEN: UI Kalibrasyon JSON ayrıca import edilmeli')
        (output/'report.json').write_text(json.dumps(info,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
        print(f'{status}; {len(rows)} örnek; JSON/CSV yazıldı. Native kabul OPEN.')
    return 0 if status=='complete' else 1


if __name__=='__main__':raise SystemExit(main())
