"""Yalnızca development: sabit repo .env, iki izinli alan, literal değerler."""
from dataclasses import dataclass, field
import os
from pathlib import Path
import stat

PROJECT_ENV = Path(__file__).resolve().parents[5] / '.env'
ALLOWED = {'AI_GATEWAY_API_KEY', 'NOVA_LLM_MODE'}


class DevEnvError(ValueError):
    def __init__(self):
        super().__init__('Yerel .env okunamadı veya biçimi geçersiz. Yalnızca API anahtarı ve sağlayıcı modunu kontrol edin.')


@dataclass(frozen=True)
class DevLlmConfig:
    mode: str
    api_key: str = field(repr=False)


def read_dev_env(path: Path, environ) -> dict[str, str]:
    if environ.get('NOVA_LOAD_LOCAL_ENV') == '0':
        return {}
    try:
        try:
            info = path.lstat()
        except FileNotFoundError:
            return {}
        if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise DevEnvError()
        with path.open('rb') as source:
            data = source.read(16_385)
        if len(data) > 16_384:
            raise DevEnvError()
        values = {}
        for line in data.decode('utf-8-sig').splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            name, separator, value = line.partition('=')
            name, value = name.strip(), value.strip()
            if not separator or name not in ALLOWED or name in values:
                raise DevEnvError()
            if value.startswith(('"', "'")):
                if len(value) < 2 or value[-1] != value[0]:
                    raise DevEnvError()
                value = value[1:-1]
            if name == 'NOVA_LLM_MODE' and value not in ('disabled', 'fake', 'vercel'):
                raise DevEnvError()
            if name == 'AI_GATEWAY_API_KEY' and (len(value) > 4096 or any(not 33 <= ord(c) <= 126 for c in value)):
                raise DevEnvError()
            values[name] = value
        return values
    except (OSError, UnicodeError, DevEnvError):
        raise DevEnvError() from None


def load_dev_llm_config(path=None, environ=None) -> DevLlmConfig:
    env = os.environ if environ is None else environ
    # Açık offline/fake tercihi dosyayı ve gerçek anahtarı hiç okumaz.
    if 'NOVA_LLM_MODE' in env and env['NOVA_LLM_MODE'] != 'vercel':
        mode = env['NOVA_LLM_MODE']
        return DevLlmConfig(mode if mode in ('disabled', 'fake') else 'disabled', '')
    values = read_dev_env(PROJECT_ENV if path is None else path, env)
    mode = env.get('NOVA_LLM_MODE', values.get('NOVA_LLM_MODE', 'disabled'))
    key = env.get('AI_GATEWAY_API_KEY', values.get('AI_GATEWAY_API_KEY', ''))
    return DevLlmConfig(mode, key)


def load_gateway_key(path=None, environ=None) -> str:
    env = os.environ if environ is None else environ
    if 'AI_GATEWAY_API_KEY' in env:
        return env['AI_GATEWAY_API_KEY']
    return read_dev_env(PROJECT_ENV if path is None else path, env).get('AI_GATEWAY_API_KEY', '')
