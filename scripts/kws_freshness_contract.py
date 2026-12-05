"""Sonlu, mikrofon/hoparlörsüz native sözleşme kontrolü; üretime bağlı değildir."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def setup():
    sys.path[:0] = [str(ROOT / '.nova-smoke/phase07b1/deps'),
                   str(ROOT / 'apps/backend/src'), str(ROOT / '.venv/Lib/site-packages')]
    from nova.integrations.kws_offline_profile import HardwareImportBlocker
    from nova.integrations.wake_poc_worker import disable_network
    sys.meta_path.insert(0, HardwareImportBlocker())
    disable_network()


def synth_child():
    # Ayrı child, Piper/ORT DLL'lerini KWS process'ine yüklemez. Yalnız sabit sentetik metin.
    setup()
    from nova.infrastructure.voice_assets import verify
    from piper import PiperVoice, SynthesisConfig
    voice = PiperVoice.load(str(verify('tts') / 'tr_TR-dfki-medium.onnx'), use_cuda=False)
    clips = []
    for text in ('Hey Carvis.', 'Hey Jarvis.'):
        pcm = bytearray()
        for chunk in voice.synthesize(text, syn_config=SynthesisConfig(noise_scale=0., noise_w_scale=0.)):
            if chunk.sample_rate != 22050 or chunk.sample_channels != 1:
                raise ValueError('FIXTURE_FORMAT')
            pcm.extend(chunk.audio_int16_bytes)
            if len(pcm) > 220500:
                raise ValueError('FIXTURE_LIMIT')
        clips.append(base64.b64encode(pcm).decode('ascii'))
        pcm[:] = b'\0' * len(pcm)
    print(json.dumps(dict(rate=22050, clips=clips)))


def trace_case(engine, clip, prefix_seconds, *, reset=False, split=None):
    import numpy as np
    engine.reset()
    rows = []
    cursor = 0
    prefix_frames = round(prefix_seconds * 16000)
    signals = (np.zeros(prefix_frames, np.float32), clip, np.zeros(16000, np.float32))
    for index, signal in enumerate(signals):
        for offset in range(0, len(signal), 320):
            data = signal[offset:offset + 320]
            hits = engine.feed(data)
            cursor += len(data)
            for hit in hits:
                if len(rows) >= 16:
                    raise ValueError('RESULT_LIMIT')
                rows.append(dict(input_end_s=cursor / 16000,
                    token_timestamps_s=hit['token_timestamps'],
                    replay=split is not None and cursor <= split))
        if index == 0 and reset:
            engine.kws.reset_stream(engine.stream)
    return dict(prefix_s=prefix_seconds, explicit_native_reset=reset,
        replay_boundary_s=split / 16000 if split is not None else None,
        source_fixture_start_s=prefix_seconds, source_fixture_end_s=prefix_seconds + len(clip) / 16000,
        detections=rows, input_frames=cursor)


def run():
    setup()
    import psutil
    import numpy as np
    import sherpa_onnx
    from sherpa_onnx.lib._sherpa_onnx import KeywordResult, OnlineStream
    from nova.integrations.wake_poc import WakeEngine, StreamingPCM, production_closed, REGISTRY
    if not production_closed() or psutil.virtual_memory().available < 384 * 1048576:
        raise ValueError('PREFLIGHT_FAILED')
    env = {k: os.environ[k] for k in ('SystemRoot', 'WINDIR', 'TEMP', 'TMP') if k in os.environ}
    env.update(OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1')
    child = subprocess.run([getattr(sys, '_base_executable', sys.executable), '-I', '-S',
        str(Path(__file__).resolve()), '--synth-child'], cwd=ROOT, env=env,
        capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
    if child.returncode or len(child.stdout) > 1048576:
        raise ValueError('SYNTHETIC_FIXTURE_FAILED')
    payload = json.loads(child.stdout)
    fixtures = []
    for encoded in payload['clips']:
        pcm = bytearray(base64.b64decode(encoded, validate=True))
        converter = StreamingPCM(payload['rate'], 1)
        blocks = [converter.feed(pcm[n:n + 882]) for n in range(0, len(pcm), 882)]
        fixtures.append(np.concatenate(blocks))
        converter.close()
        pcm[:] = b'\0' * len(pcm)
    del payload, child
    engine = None
    cases = []
    try:
        engine = WakeEngine()
        for i, fixture in enumerate(fixtures):
            cases.append(dict(fixture=i, case='fresh', **trace_case(engine, fixture, .2)))
        selected = next((row['fixture'] for row in cases if row['detections']), None)
        if selected is not None:
            fixture = fixtures[selected]
            for prefix, reset in ((4., False), (8., False), (4., True)):
                cases.append(dict(fixture=selected, case='silence_or_reset',
                    **trace_case(engine, fixture, prefix, reset=reset)))
            for boundary in (len(fixture) + 3200, 3200 + len(fixture) // 2):
                cases.append(dict(fixture=selected, case='replay_partition',
                    **trace_case(engine, fixture, .2, split=boundary)))
        else:
            # Yokluk tespit başarısı veya contract başarısı değildir; deneme kampanyasına dönüşmez.
            selected = None
        value = dict(version=1, engine_version=sherpa_onnx.__version__, git_sha1=sherpa_onnx.git_sha1,
            result_fields=[n for n in dir(KeywordResult) if not n.startswith('_')],
            stream_fields=[n for n in dir(OnlineStream) if not n.startswith('_')],
            synthetic_fixture_detected=selected is not None, cases=cases,
            fixture_sha256=[hashlib.sha256(x.tobytes()).hexdigest() for x in fixtures],
            model_sha256={n: v['sha256'] for n, v in REGISTRY['files'].items()},
            source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            microphone_accessed=False, speaker_accessed=False, audio_persisted=False,
            contract_verified=False, natural_stall_reproduced=False,
            scope='Finite native result observations; not timestamp origin proof or resilience acceptance')
    finally:
        if engine is not None:
            engine.close()
        for fixture in fixtures:
            fixture.fill(0)
    directory = ROOT / '.nova-smoke/phase07b-kws4-contract' / uuid4().hex
    directory.mkdir(parents=True, exist_ok=False)
    destination = directory / 'report.json'
    destination.write_text(json.dumps(value, indent=2, allow_nan=False), encoding='utf-8')
    print(destination.relative_to(ROOT))
    print(json.dumps(dict(cases=len(cases), detections=sum(len(c['detections']) for c in cases),
                         synthetic_fixture_detected=selected is not None, contract_verified=False)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--synth-child', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.synth_child:
        synth_child()
    elif args.run:
        run()
    else:
        print('Kapalı. --run yalnız RAM sentetik PCM + native KWS; mikrofon/hoparlör açılmaz.')


if __name__ == '__main__':
    main()
