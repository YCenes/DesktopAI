"""Açık developer kurulumu; sabit public varlıklar, credential/env/Hub cache yok."""
import hashlib
from pathlib import Path
import sys
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'apps/backend/src'))
from nova.infrastructure.voice_assets import ROOT, TTS_FILES, TTS_REVISION, STT_CANDIDATES, verify


def download(stt_model='tiny', stt_only=False):
    revision, files, _ = STT_CANDIDATES[stt_model]
    for kind, repo, revision, prefix, files in (
        ('stt', f'Systran/faster-whisper-{stt_model}', revision, '', files),
        ('tts', 'rhasspy/piper-voices', TTS_REVISION, 'tr/tr_TR/dfki/medium/', TTS_FILES),
    ):
        if stt_only and kind == 'tts':
            continue
        directory = ROOT / (f'stt-{stt_model}' if kind == 'stt' and stt_model != 'tiny' else kind)
        directory.mkdir(parents=True, exist_ok=True)
        if ROOT.is_symlink() or ROOT.is_junction() or directory.is_symlink() or directory.is_junction():
            raise RuntimeError('Model dizini yönlendirme içeremez.')
        for name, digest in files.items():
            target = directory / name
            if target.is_symlink() or target.is_junction():
                raise RuntimeError('Model dosyası yönlendirme içeremez.')
            if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
                continue
            url = f'https://huggingface.co/{repo}/resolve/{revision}/{prefix}{name}'
            # Yalnızca public indirme; ortam proxy/credential bilgisi kullanılmaz.
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            temporary = target.with_suffix(target.suffix + '.part')
            try:
                with opener.open(url, timeout=60) as response, temporary.open('xb') as output:
                    total = 0
                    while chunk := response.read(1024 * 1024):
                        total += len(chunk)
                        if total > 500_000_000:
                            raise RuntimeError('Model indirme sınırı aşıldı.')
                        output.write(chunk)
                if hashlib.sha256(temporary.read_bytes()).hexdigest() != digest:
                    raise RuntimeError('Model SHA256 doğrulanamadı.')
                temporary.replace(target)
                print(f'{kind}/{name}: SHA256 doğrulandı', flush=True)
            finally:
                temporary.unlink(missing_ok=True)
        verify(kind, stt_model)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--stt-model', choices=['tiny', 'base', 'small'], default='tiny')
    parser.add_argument('--stt-only', action='store_true')
    args = parser.parse_args()
    download(args.stt_model, args.stt_only)
