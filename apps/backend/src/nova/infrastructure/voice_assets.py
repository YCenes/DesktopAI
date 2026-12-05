"""Sabit kaynak/sürüm/SHA256; runtime indirme veya serbest model yolu yok."""
import hashlib
from pathlib import Path
from nova.domain.voice import VoiceError

ROOT = Path(__file__).resolve().parents[5] / '.nova-models'
STT_REVISION = 'd90ca5fe260221311c53c58e660288d3deb8d356'
TTS_REVISION = 'ae9d8352b73c1b1750748843e753a504b00e05b0'
STT_FILES = {
    'config.json': 'a73a28cdfe1c43ccc7202fa333d1f89c202477271407ae9a7f19afa52039cac8',
    'tokenizer.json': 'fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab',
    'vocabulary.txt': '34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913',
    'model.bin': 'dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1',
    'README.md': '29fb8444a02c1f133ab7e538525aa478ff68845964f21cf42500842b0e4a7b20',
}
TTS_FILES = {
    'tr_TR-dfki-medium.onnx': '2844717f524ab965d3fe86e60562cbb601d3e456836efcc2196cc3a14112a8fb',
    'tr_TR-dfki-medium.onnx.json': '13ebd7810f1b61b5027583cf3131a0a233b6ea81c38f2200ebc4ff41c3cca039',
    'MODEL_CARD': 'a3e08c57b9c6d428f8e4fb146512c8b1fb96a68c99d43820ed1dfea6d39cb35f',
}
STT_CANDIDATES = {
    'tiny': (STT_REVISION, STT_FILES, 78_205_610),
    'base': ('ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66', {
        'README.md': 'b922acef3616e27b1d416260b63ba7114c732f0315012006781af2da69cd1ebf',
        'config.json': '56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a',
        'model.bin': 'd01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9',
        'tokenizer.json': STT_FILES['tokenizer.json'], 'vocabulary.txt': STT_FILES['vocabulary.txt'],
    }, 147_884_932),
    'small': ('536b0662742c02347bc0e980a01041f333bce120', {
        'README.md': '329373481008c7c38654aff8ecdcf0163c211557cc7ba8e2ef6f2f84b4f75ec8',
        'config.json': 'b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828',
        'model.bin': '3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671',
        'tokenizer.json': STT_FILES['tokenizer.json'], 'vocabulary.txt': STT_FILES['vocabulary.txt'],
    }, 486_214_370),
}


def verify(kind, stt_model='tiny'):
    if kind not in ('stt', 'tts') or stt_model not in STT_CANDIDATES:
        raise VoiceError('VOICE_MODELS')
    directory = ROOT / (f'stt-{stt_model}' if kind == 'stt' and stt_model != 'tiny' else kind)
    files = STT_CANDIDATES[stt_model][1] if kind == 'stt' else TTS_FILES
    try:
        for name, expected in files.items():
            path = directory / name
            if any(p.is_symlink() or p.is_junction() for p in [ROOT, directory, path]):
                raise VoiceError('VOICE_MODELS')
            with path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                    raise VoiceError('VOICE_MODELS')
    except OSError:
        raise VoiceError('VOICE_MODELS') from None
    return directory
