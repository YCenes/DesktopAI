from dataclasses import dataclass, field
import re
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    session_token: str = field(repr=False)
    port: int
    host: str = "127.0.0.1"
    task_database: Path | None = None
    windows_tools_config: Path | None = None
    windows_tools_temporary: bool = False
    permission_management_token: str | None = field(default=None, repr=False)
    chat_mode: str = 'disabled'
    budget_database: Path | None = None
    gateway_api_key: str | None = field(default=None, repr=False)
    voice_stt_model: str = 'small'
    voice_stt_profile: str = 'vad_padded'

    def __post_init__(self) -> None:
        if self.permission_management_token is not None and not re.fullmatch(r'[a-f0-9]{64}', self.permission_management_token):
            raise ValueError('İzin yönetimi oturumu geçersiz.')
        if self.permission_management_token == self.session_token:
            raise ValueError('İzin yönetimi yetkisi normal oturum anahtarından ayrı olmalı.')
        if self.voice_stt_model not in ('tiny', 'base', 'small'):
            raise ValueError('Yerel STT modeli tiny, base veya small olmalı.')
        if self.voice_stt_profile not in ('baseline','vad_padded'):
            raise ValueError('Yerel STT profili baseline veya vad_padded olmalı.')
        if self.host != "127.0.0.1":
            raise ValueError("Yalnızca loopback adresi kullanılabilir.")
        if not 1 <= self.port <= 65535:
            raise ValueError("Backend portu geçersiz.")
        if not re.fullmatch(r"[a-f0-9]{64}", self.session_token):
            raise ValueError("Oturum yapılandırması geçersiz.")

    @property
    def authority(self) -> str:
        return f"{self.host}:{self.port}"
