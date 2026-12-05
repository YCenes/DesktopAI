"""2026-12-02 reviewed public metadata. No runtime discovery or implicit renewal."""
from datetime import datetime, timezone

VERSION = 'gateway-2026-12-02'
VERIFIED_AT = datetime(2026,12,2,17,13,56,tzinfo=timezone.utc)
EXPIRES_AT = datetime(2026,12,9,17,13,56,tzinfo=timezone.utc)
CURRENCY = 'USD'
UNIT = 'per_million_text_tokens'
PRICES = {'mistral/ministral-8b': ('0.15','0.15'), 'mistral/mistral-small': ('0.15','0.60')}
SOURCES = {
    model: 'https://ai-gateway.vercel.sh/v1/models/'+model+'/endpoints'
    for model in ('mistral/mistral-small','mistral/ministral-8b')
}
RESTRICTIONS = {
    'provider': 'mistral', 'text_only': True, 'cache_discount_assumed': False,
    'image_search_priority': False, 'reasoning_separate_price': '0',
    'cache_input_usd_per_million': '0.015',
    'completion_includes_any_billable_reasoning': 'required_not_endpoint_verified',
    'alias_identity_not_immutable': True,
}
HISTORICAL = {
    'version':'gateway-2026-11-12', 'expired_at_utc':'2026-11-19T00:00:00Z',
    'mistral/ministral-8b':('0.15','0.15'), 'mistral/mistral-small':('0.15','0.60'),
}
