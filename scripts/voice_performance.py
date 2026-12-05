"""Phase06H: salt okunur NOVA process-tree örneklemesi; ses/API erişimi yok."""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
HOSTS = [ROOT / 'apps/desktop/src-tauri/target' / mode / 'nova-desktop.exe' for mode in ('debug', 'release')]


def cpu_interval(previous, current, elapsed, logical_cpus):
    """PID+create_time kimliği; ilk gözlenen süreç CPU'su ilk aralıkta sayılmaz."""
    seconds = sum(max(0, value - previous[key]) for key, value in current.items() if key in previous)
    one_core = seconds / elapsed * 100 if elapsed > 0 else 0
    return one_core, one_core / max(1, logical_cpus)


def identify(pid, ps):
    p = ps.Process(pid)
    if Path(p.exe()).resolve() not in [h.resolve() for h in HOSTS]:
        raise ValueError('PID bu deponun NOVA host süreci değil.')
    return p, p.create_time()


def sample(root, identity, ps):
    if not root.is_running() or root.create_time() != identity:
        raise ValueError('NOVA host kapandı veya PID değişti.')
    # Komut satırı, environment, credential, ses veya transcript okunmaz.
    partial = 0
    try:
        family = [root, *root.children(recursive=True)]
    except (ps.NoSuchProcess, ps.AccessDenied):
        family = [root]
        partial += 1
    counters, rss, private, faults, count = {}, 0, 0, 0, 0
    for p in family:
        try:
            key = (p.pid, p.create_time())
            memory, cpu = p.memory_info(), p.cpu_times()
            rss += memory.rss
            private += getattr(memory, 'private', 0)
            faults += getattr(memory, 'num_page_faults', 0)
            counters[key] = cpu.user + cpu.system
            count += 1
        except (ps.NoSuchProcess, ps.AccessDenied):
            partial += 1
    vm, swap = ps.virtual_memory(), ps.swap_memory()
    return dict(pids=';'.join(str(key[0]) for key in sorted(counters)),rss_mib=rss / 1048576, private_commit_mib=private / 1048576,
                processes=count, partial_processes=partial, page_faults_soft_and_hard=faults,
                system_available_mib=vm.available / 1048576, system_swap_used_mib=swap.used / 1048576), counters


def fingerprint():
    paths = []
    for directory in ['apps/backend/src', 'apps/desktop/src', 'apps/desktop/src-tauri/src']:
        paths.extend(p for p in (ROOT / directory).rglob('*') if p.suffix in ('.py', '.ts', '.tsx', '.rs', '.css'))
    paths.extend(ROOT / p for p in ['apps/backend/requirements-dev.lock.txt', 'apps/desktop/package-lock.json',
        'apps/desktop/src-tauri/Cargo.lock', 'apps/desktop/src-tauri/tauri.conf.json',
        'scripts/voice_worker.py', 'scripts/playback_worker.py', 'scripts/voice_performance.py'])
    digest = hashlib.sha256()
    for p in sorted(paths):
        digest.update(p.relative_to(ROOT).as_posix().encode())
        digest.update(p.read_bytes())
    return digest.hexdigest()


def metadata(root, ps, phase):
    with Path(root.exe()).open('rb') as stream:
        executable_sha256 = hashlib.file_digest(stream, 'sha256').hexdigest()
    return dict(kind='manual_product_resource_sampling', phase_label=phase,
        platform=platform.platform(), processor=platform.processor(), python=platform.python_version(),
        physical_ram_mib=ps.virtual_memory().total / 1048576, logical_cpus=ps.cpu_count() or 1,
        versions={p: importlib.metadata.version(p) for p in ['psutil','faster-whisper','ctranslate2','piper-tts']},
        host_pid=root.pid, host_created=root.create_time(), host_mode=Path(root.exe()).parent.name,
        executable_sha256=executable_sha256, source_sha256=fingerprint(),
        candidate_requested=dict(model='small', device='cpu', compute_type='int8', language='tr',
            profile='vad_padded', padding_ms=300, beam_size=3, temperature=0),
        candidate_observed='OPEN: UI cfg göstergesini ayrıca kaydedin',
        cpu_scale='cpu_one_core_percent: bir logical CPU=100%; cpu_machine_percent=one_core/logical_cpus',
        memory_scale='Süreçlerin toplam RSS/working set; shared sayfalar birden fazla sayılabilir. Private commit fiziksel RAM değildir.',
        coverage='Yalnız host ve recursive descendants; npm/Vite/Cargo/monitor hariç. Kısa ömürlü veya erişilemeyen süreçler eksik kalabilir.',
        swap_attribution='OPEN: sistem swap used ve soft+hard page faults NOVA hard paging kanıtı değildir; Windows swap IO sayaçları kullanılmaz.')


def summarize(rows):
    duration = sum(float(r['interval_seconds']) for r in rows)
    return dict(samples=len(rows), measured_duration_seconds=duration,
        sampled_peak_combined_rss_mib=max((float(r['rss_mib']) for r in rows), default=None),
        mean_combined_rss_mib=sum(float(r['rss_mib'])*float(r['interval_seconds']) for r in rows)/duration if duration else None,
        mean_cpu_machine_percent=sum(float(r['cpu_machine_percent'])*float(r['interval_seconds']) for r in rows)/duration if duration else None,
        peak_cpu_machine_percent=max((float(r['cpu_machine_percent']) for r in rows), default=None),
        min_system_available_mib=min((float(r['system_available_mib']) for r in rows), default=None),
        max_system_swap_used_mib=max((float(r['system_swap_used_mib']) for r in rows), default=None),
        partial_samples=sum(int(r['partial_processes'])>0 for r in rows),
        cpu_first_seen_intervals=sum(int(r['first_seen_processes'])>0 for r in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list', action='store_true', help='Yalnız bu repoya ait NOVA host PIDlerini göster')
    parser.add_argument('--pid', type=int)
    parser.add_argument('--seconds', type=int, default=180)
    parser.add_argument('--phase', choices=['idle_cold','idle_loaded','voice_cycle','tts_cycle','launcher_baseline','launcher_visible','launcher_hidden','launcher_destroyed','launcher_with_dashboard','wake_off','wake_listening','wake_combined','wake_stopped'], default='voice_cycle')
    parser.add_argument('--group',choices=['phase06','phase07','phase07b2'],default='phase06',help='Ayrı ölçüm raporu dizini; önceki raporlar değişmez')
    parser.add_argument('--csv', type=Path, help='Mevcut samples.csv üzerinde salt okunur pencere özeti')
    parser.add_argument('--window', type=int, nargs=2, metavar=('START_UTC_MS','END_UTC_MS'))
    args = parser.parse_args()
    if args.csv:
        directory = (ROOT/f'.nova-smoke/{args.group}/performance').resolve()
        path = args.csv.resolve()
        if not path.is_relative_to(directory) or not args.window or args.window[0]>=args.window[1]:
            parser.error('Performans klasöründeki CSV ve artan iki UTC ms gerekir.')
        with path.open(encoding='utf-8',newline='') as stream:
            # Yalnız aralık içinde bütünüyle kalan CPU örneklerini say.
            rows = [r for r in csv.DictReader(stream) if float(r['utc_ms'])-float(r['interval_seconds'])*1000>=args.window[0] and float(r['utc_ms'])<=args.window[1]]
        print(json.dumps(summarize(rows),ensure_ascii=False,indent=2))
        return 0
    import psutil as ps
    if args.list:
        for p in ps.process_iter(['pid', 'name']):
            if p.info['name'] == 'nova-desktop.exe':
                try:
                    host, _ = identify(p.pid, ps)
                    print(json.dumps(dict(pid=host.pid, mode=Path(host.exe()).parent.name)))
                except (ValueError, ps.NoSuchProcess, ps.AccessDenied):
                    pass
        return 0
    if args.pid is None or not 1 <= args.seconds <= 900:
        parser.error('--pid ve 1..900 saniye gerekir; mikrofon kendiliğinden açılmaz.')
    try:
        root, identity = identify(args.pid, ps)
        info = metadata(root, ps, args.phase)
    except (ValueError, ps.NoSuchProcess, ps.AccessDenied):
        print('NOVA host doğrulanamadı. --list ile güncel PIDyi bulun.', file=sys.stderr)
        return 1
    output = ROOT / f'.nova-smoke/{args.group}/performance' / (datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6])
    output.mkdir(parents=True, exist_ok=False)
    print(f'Kaynak ölçümü başladı: {output}\nSes açılmaz. İptal: Ctrl+C. UI zaman çizelgesini aynı saatle eşleştirin.', flush=True)
    rows = []
    status = 'complete'
    start = previous_time = time.perf_counter()
    try:
        _, previous = sample(root, identity, ps)
        previous_time = time.perf_counter()
        with (output / 'samples.csv').open('w', encoding='utf-8', newline='') as stream:
            writer = None
            while time.perf_counter() - start < args.seconds:
                time.sleep(.1)
                row, current = sample(root, identity, ps)
                now = time.perf_counter()
                one_core, machine = cpu_interval(previous, current, now - previous_time, info['logical_cpus'])
                row.update(utc_ms=time.time_ns() // 1000000, elapsed_seconds=now-start,
                    interval_seconds=now-previous_time, cpu_one_core_percent=one_core, cpu_machine_percent=machine,
                    first_seen_processes=len(current.keys()-previous.keys()))
                if writer is None:
                    writer = csv.DictWriter(stream, fieldnames=list(row))
                    writer.writeheader()
                writer.writerow(row)
                stream.flush()
                rows.append(row)
                previous, previous_time = current, now
    except KeyboardInterrupt:
        status = 'cancelled'
    except (ValueError, ps.NoSuchProcess, ps.AccessDenied):
        status = 'host_lost_or_inaccessible'
    finally:
        info.update(summarize(rows),status=status, interval_target_ms=100,
            hardware_voice_acceptance='OPEN: manuel kayıt gerekir')
        (output/'report.json').write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'Ölçüm sonlandı: {status}; {len(rows)} örnek. report.json ve samples.csv yazıldı. Phase06 kapanmaz.')
    return 0 if status == 'complete' else 1


if __name__ == '__main__':
    raise SystemExit(main())
