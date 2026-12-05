"""Ağ veya anahtar kullanmayan açıkça etiketli test sağlayıcısı."""
from nova.domain.llm import LlmRequest, LlmResponse, TokenUsage


class FakeLlmProvider:
    def __init__(self, text='Simülasyon: Python, genel amaçlı bir programlama dilidir.', usage=TokenUsage(120, 25), error=None, record_calls=True):
        self.text, self.usage, self.error = text, usage, error
        self.record_calls=record_calls
        self.calls = []

    def complete(self, request: LlmRequest) -> LlmResponse:
        request.validate()
        if self.record_calls:
            self.calls.append(request)
            self.calls=self.calls[-20:]
        if self.error:
            raise self.error
        return LlmResponse(self.text, request.model.model_id, self.usage)
