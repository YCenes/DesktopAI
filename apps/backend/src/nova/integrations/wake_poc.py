"""Üretime bağlanmayan yerel KWS adaptörü. Import mikrofon/model açmaz."""
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile
import time

ROOT = Path(__file__).resolve().parents[5]
POC = ROOT / '.nova-smoke/phase07b1'
MODEL = POC / 'model'
MANIFEST = ROOT / 'contracts/wake_poc_model.json'
REGISTRY = json.loads(MANIFEST.read_text(encoding='utf-8'))
DEFAULT_PHRASE = REGISTRY['default_phrase']
DEFAULT_THRESHOLD = REGISTRY['default_threshold']


class WakeError(Exception):
    """Yalnız sabit hata kodu; driver/SDK çıktısı log'a taşınmaz."""


@dataclass(frozen=True)
class WakeConfig:
    phrase: str = DEFAULT_PHRASE
    threshold: float = DEFAULT_THRESHOLD
    score: float = 1.0

    def __post_init__(self):
        if (not isinstance(self.phrase, str) or not re.fullmatch(r'[A-Z]+(?: [A-Z]+){1,3}', self.phrase)
                or len(self.phrase) > 48):
            raise WakeError('KEYWORD_INVALID')
        if type(self.threshold) not in (int, float) or not math.isfinite(self.threshold) or not 0 < self.threshold <= 1:
            raise WakeError('THRESHOLD_INVALID')
        if type(self.score) not in (int,float) or not math.isfinite(self.score) or not .1<=self.score<=3:
            raise WakeError('SCORE_INVALID')


def verified_model(directory=MODEL, manifest_path=MANIFEST):
    spec = json.loads(manifest_path.read_text(encoding='utf-8'))
    for name, item in spec['files'].items():
        path = directory / name
        if (Path(name).name != name or path.is_symlink() or path.resolve().parent != directory.resolve()
                or not path.is_file() or path.stat().st_size != item['size']
                or hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']):
            raise WakeError('MODEL_INTEGRITY')
    if 'license: Apache License 2.0' not in (directory / 'README.md').read_text(encoding='utf-8'):
        raise WakeError('MODEL_LICENSE')
    return spec


def production_closed(ps=None):
    if ps is None:
        import psutil as ps
    try:
        for p in ps.process_iter(['name']):
            if not isinstance(p.info.get('name'),str):raise WakeError('HOST_CHECK_FAILED')
            if p.info['name'].lower() in {'nova-desktop.exe','nova-desktop','can-desktop.exe'}:return False
        return True
    except Exception:
        raise WakeError('HOST_CHECK_FAILED') from None


class WakeEngine:
    def __init__(self, config=WakeConfig(), directory=MODEL):
        started = time.perf_counter()
        verified_model(directory)
        import importlib.metadata as metadata
        for name, version in [('sherpa-onnx', '2.0.2'), ('sherpa-onnx-core', '2.0.2'), ('sentencepiece', '0.2.3')]:
            if metadata.version(name) != version:
                raise WakeError('ENGINE_VERSION')
        import sentencepiece as spm
        import sherpa_onnx
        self.config = config
        tokenizer = spm.SentencePieceProcessor(model_file=str(directory / 'bpe.model'))
        self.pieces = tokenizer.encode(config.phrase, out_type=str)
        allowed = {line.rsplit(' ', 1)[0] for line in (directory / 'tokens.txt').read_text(encoding='utf-8').splitlines()}
        if not self.pieces or '<unk>' in self.pieces or any(x not in allowed for x in self.pieces):
            raise WakeError('KEYWORD_UNREPRESENTABLE')
        # text2token pypinyin'i de import ediyor; English BPE için yalnız SentencePiece gerekir.
        keyword = ' '.join(self.pieces) + ' @' + config.phrase.replace(' ', '_')
        self.expected = config.phrase.replace(' ', '_')
        # Native init boş keywords_file için process exit yapıyor; gerçek bounded dosya gerekir.
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',prefix='can-wake-',suffix='.txt',delete=False) as f:
            f.write(keyword+'\n');keyword_path=Path(f.name)
        try:
            self.kws = sherpa_onnx.KeywordSpotter(
                tokens=str(directory / 'tokens.txt'),
                encoder=str(directory / 'encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx'),
                decoder=str(directory / 'decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx'),
                joiner=str(directory / 'joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx'),
                keywords_file=str(keyword_path), num_threads=1, provider='cpu', max_active_paths=4,
                keywords_score=float(config.score), keywords_threshold=float(config.threshold), num_trailing_blanks=1)
        finally:keyword_path.unlink(missing_ok=True)
        self.keyword = keyword
        self.reset()
        self.load_seconds = time.perf_counter() - started

    def reset(self):
        # Yeni stream: eski attempt'in decoder/feature geçmişini taşımayın.
        self.stream = self.kws.create_stream()

    def feed(self, samples):
        import numpy as np
        data = np.asarray(samples, dtype=np.float32)
        if data.ndim != 1 or len(data) > 16000 or not np.isfinite(data).all():
            raise WakeError('AUDIO_FORMAT')
        self.stream.accept_waveform(16000, data)
        results = []
        steps = 0
        while self.kws.is_ready(self.stream):
            steps += 1
            if steps > 100:
                raise WakeError('DECODE_LIMIT')
            self.kws.decode_stream(self.stream)
            # Native get_result tüketicidir; keyword/timestamps aynı snapshot'tan okunur.
            result = self.kws.keyword_spotter.get_result(self.stream)
            keyword = result.keyword.strip()
            if keyword:
                if keyword != self.expected:
                    raise WakeError('KEYWORD_RESULT')
                results.append({'keyword': keyword, 'token_timestamps': list(result.timestamps)})
                self.kws.reset_stream(self.stream)
        return results

    def close(self):
        self.release_stream()
        self.kws = None

    def release_stream(self):
        # Stream modelden önce bırakılır; capture sonrasında gereksiz yeni stream oluşturulmaz.
        self.stream = None


class StreamingPCM:
    """Bounded20ms native int16 paketleri; tek, stateful mono16k resampler."""
    def __init__(self, rate, channels):
        if rate not in (16000, 22050, 24000, 32000, 44100, 48000) or channels not in (1, 2):
            raise WakeError('AUDIO_FORMAT')
        self.rate, self.channels = rate, channels
        self.resampler = None
        if rate != 16000:
            import av
            self.resampler = av.AudioResampler(format='flt', layout='mono', rate=16000)

    def feed(self, pcm):
        import numpy as np
        if not pcm or len(pcm) % (2*self.channels) or len(pcm) > self.rate*self.channels*2//10:
            raise WakeError('AUDIO_FORMAT')
        mono = np.frombuffer(pcm, dtype='<i2').reshape(-1, self.channels).astype(np.float32).mean(axis=1)/32768
        if self.resampler is None:
            return mono
        import av
        frame = av.AudioFrame.from_ndarray(mono.reshape(1, -1), format='flt', layout='mono')
        frame.sample_rate = self.rate
        frames = self.resampler.resample(frame)
        return np.concatenate([x.to_ndarray().reshape(-1) for x in frames]) if frames else np.empty(0, np.float32)

    def close(self):
        # Cancel/end: converter tail'i yeni attempt'e taşımayın; atın, persist etmeyin.
        self.resampler = None


def trial_summary(rows):
    positives = [r for r in rows if r['kind'] == 'positive' and not r.get('error') and not r.get('cancelled') and r['audio_seconds']>=.5]
    negative = [r for r in rows if r['kind'] in ('negative', 'noise') and not r.get('error') and not r.get('cancelled')]
    exposure = sum(r['audio_seconds'] for r in negative)
    false = sum(len(r['detections']) for r in negative)
    true = sum(bool(r['detections']) for r in positives)
    return dict(valid_attempts=len(positives), true_detections=true, missed=len(positives)-true,
                excluded_attempts=sum(r['kind']=='positive' for r in rows)-len(positives),
                duplicate_positive_events=sum(max(0, len(r['detections'])-1) for r in positives),
                negative_seconds=exposure, false_activations=false,
                false_per_hour=false*3600/exposure if exposure>=600 else None,
                false_rate_note='Gözlenen hız, uzun dönem garanti değil.' if exposure>=600 else '600sn altı örnek; saatlik hız raporlanmaz.',
                zero_event_poisson_upper95_per_hour=-math.log(.05)*3600/exposure if exposure and false==0 else None,
                trial_complete=len(positives)>=20 and {'negative','noise'} <= {r['kind'] for r in negative if r['audio_seconds']>=15},
                native_microphone_acceptance='OPEN: kullanıcı konuşma/ortam onayı ve ölçüm incelemesi gerekir')
