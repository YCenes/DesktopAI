"""İncelenmiş fiyat snapshot'ı; başlangıçta ağ keşfi veya kendiliğinden yenileme yok."""
from datetime import datetime, timezone
from dataclasses import replace
from decimal import Decimal
from nova.domain.llm import ModelProfile, ProviderError
from nova.infrastructure.pricing_snapshot import VERSION,EXPIRES_AT,VERIFIED_AT,PRICES

SOURCE = 'https://ai-gateway.vercel.sh/v1/models'
PRICE_VERSION = VERSION
VALID_UNTIL = EXPIRES_AT
MODELS = tuple(ModelProfile(model,'mistral',Decimal(rates[0]),Decimal(rates[1]),PRICE_VERSION) for model,rates in PRICES.items())


class ModelCatalog:
    def __init__(self, models=MODELS, valid_until=VALID_UNTIL, clock=None):
        # Legacy model-name/diagnostic state is inert. Only backend-reviewed
        # exact evidence admits planning; no runtime file or UI import.
        self.structured_models=frozenset()
        self.capability_evidence=()
        self.lifecycle=None
        self.models={m.model_id:m for m in models}
        self.valid_until=valid_until
        self.clock=clock or (lambda:datetime.now(timezone.utc))

    def get(self, model_id):
        now=self.clock()
        if now >= self.valid_until or self.valid_until==VALID_UNTIL and now<VERIFIED_AT or model_id not in self.models:
            raise ProviderError('PRICING_INVALID')
        model=self.models[model_id]; model.validate(); return model

    def public(self):
        return [dict(model_id=m.model_id,input_usd_per_million=str(m.input_usd_per_million),
            output_usd_per_million=str(m.output_usd_per_million),price_version=m.price_version) for m in self.models.values()]

    def supports_planner(self,request):
        from nova.infrastructure.planner_admission import admits
        try:
            request.validate()
            # The shared planner builder intentionally replaces the chat
            # profile's 256-token output cap with its reviewed 768-token cap.
            if replace(self.get(request.model.model_id),max_output_tokens=768)!=request.model:return False
            return self.lifecycle(request) if self.lifecycle is not None else admits(request,self.clock())
        except (ProviderError,ValueError,TypeError,AttributeError):
            return False
