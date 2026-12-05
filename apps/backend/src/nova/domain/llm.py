"""Sağlayıcı ve framework bağımsız, araç çalıştırma yetkisi olmayan sohbet portu."""
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol
import json


ERRORS = {
    'PROVIDER_DISABLED': 'Bulut yanıtları kapalı. Sağlayıcıyı ve iki harcama limitini ayarlayın; yerel komutları kullanabilirsiniz.',
    'PROVIDER_AUTH': 'Sağlayıcı kimlik doğrulamasını reddetti. Yerel API anahtarı yapılandırmasını kontrol edin.',
    'PROVIDER_RATE_LIMIT': 'Sağlayıcı istek sınırına ulaşıldı. Otomatik tekrar yapılmadı.',
    'PROVIDER_UNAVAILABLE': 'Sağlayıcıya ulaşılamadı. Sonuç belirsiz olabilir; otomatik tekrar yapılmadı.',
    'PROVIDER_TIMEOUT': 'Sağlayıcı yanıtı süre sınırını aştı. İstek sağlayıcıda sürüyor olabilir; rezervasyon korunuyor.',
    'PROVIDER_RESPONSE': 'Sağlayıcı yanıtı doğrulanamadı. Belirsiz maliyet rezervasyonu korunuyor.',
    'CONTEXT_LIMIT': 'Sohbet bağlamı veya çıktı sınırı aşıldı. Yeni bir oturum başlatın.',
    'PRICING_INVALID': 'Model fiyatı eksik, geçersiz veya süresi dolmuş; bulut çağrısı kapalı.',
    'BUDGET_INVALID': 'Aylık ve görev başına pozitif USD limitlerini açıkça ayarlayın.',
    'BUDGET_EXHAUSTED': 'Kalan aylık veya görev bütçesi tahmini üst maliyeti karşılamıyor; çağrı yapılmadı.',
    'REQUEST_REPLAY': 'Bu sohbet isteği daha önce kaydedildi; otomatik tekrar yapılmaz.',
    'CHAT_BUSY': 'Bir sohbet isteği hâlâ sürüyor. Sonuçlanmasını bekleyin.',
    'CHAT_CANCELLED': 'Yerel bekleme durduruldu. Sağlayıcı isteği sürüyor olabilir; belirsiz rezervasyon korunur.',
}


class ProviderError(Exception):
    def __init__(self, code: str):
        self.code = code if code in ERRORS else 'PROVIDER_UNAVAILABLE'
        self.message = ERRORS[self.code]
        super().__init__(self.message)


@dataclass(frozen=True)
class ModelProfile:
    model_id: str
    provider_id: str
    input_usd_per_million: Decimal
    output_usd_per_million: Decimal
    price_version: str
    context_tokens: int = 8192
    max_output_tokens: int = 256

    def validate(self):
        rates = (self.input_usd_per_million, self.output_usd_per_million)
        if (not self.model_id or not self.provider_id or not self.price_version or
            any(type(r) is not Decimal or not r.is_finite() or r < Decimal('0.000001') or r > 100 for r in rates)):
            raise ProviderError('PRICING_INVALID')
        if (type(self.context_tokens) is not int or not 512 <= self.context_tokens <= 32768 or
            type(self.max_output_tokens) is not int or not 1 <= self.max_output_tokens <= 1024):
            raise ProviderError('CONTEXT_LIMIT')


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int
    output_tokens: int

    def validate(self):
        if any(type(n) is not int or not 0 <= n <= 1_000_000 for n in (self.input_tokens, self.output_tokens)):
            raise ProviderError('PROVIDER_RESPONSE')


@dataclass(frozen=True)
class LlmRequest:
    model: ModelProfile
    messages: tuple[ChatMessage, ...]
    max_output_tokens: int = 256
    timeout_seconds: float = 10.0
    response_schema: dict | None = None
    # Backend-only diagnostic context; never serialized to provider transport.
    diagnostic_goal: str | None = None

    def validate(self):
        self.model.validate()
        if self.diagnostic_goal is not None and (type(self.diagnostic_goal) is not str or not 1<=len(self.diagnostic_goal)<=500):raise ProviderError('CONTEXT_LIMIT')
        if self.response_schema is not None and (type(self.response_schema) is not dict or len(json.dumps(self.response_schema))>16384):
            raise ProviderError('CONTEXT_LIMIT')
        if (type(self.max_output_tokens) is not int or not 1 <= self.max_output_tokens <= self.model.max_output_tokens or
            not 0 < self.timeout_seconds <= 15 or not 1 <= len(self.messages) <= 10 or
            any(m.role not in ('system', 'user', 'assistant') or not m.content or len(m.content) > 4096 for m in self.messages)):
            raise ProviderError('CONTEXT_LIMIT')
        if self.input_upper_tokens() + self.max_output_tokens > self.model.context_tokens:
            raise ProviderError('CONTEXT_LIMIT')

    def input_upper_tokens(self) -> int:
        # UTF-8 byte başına bir token + her mesaj için 64 + envelope için 256.
        # Desteklenen text tokenizer'lar için muhafazakâr sınır; genel tokenizer garantisi değil.
        schema_bytes=len(json.dumps(self.response_schema,separators=(',',':')).encode('utf-8')) if self.response_schema else 0
        return 256 + schema_bytes + sum(len(m.content.encode('utf-8')) + 64 for m in self.messages)


@dataclass(frozen=True)
class LlmResponse:
    text: str
    model_id: str
    usage: TokenUsage | None
    observations: dict | None = None


class LlmProvider(Protocol):
    def complete(self, request: LlmRequest) -> LlmResponse: ...
