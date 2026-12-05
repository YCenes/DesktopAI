"""Bounded Gateway transport normalization, never a planner/authorization contract.

Policy: OpenAI inclusive token totals; known USD metadata cannot exceed the
conservative undiscounted token calculation. Unknown fields are NOT ignored.
See docs/VERCEL_GATEWAY_USAGE_COMPATIBILITY.md for sources and limits.
"""
from decimal import Decimal, InvalidOperation, localcontext, Context
import hashlib
import re
from nova.domain.llm import TokenUsage

VERSION = 'gateway-usage-2'
DETAILS = {
    'prompt_tokens_details': ('cached_tokens', 'audio_tokens', 'image_tokens', 'video_tokens', 'text_tokens', 'cache_write_tokens'),
    'completion_tokens_details': ('reasoning_tokens', 'audio_tokens', 'image_tokens', 'accepted_prediction_tokens', 'rejected_prediction_tokens', 'text_tokens'),
}
# Gateway generation metadata uses these names/meanings. Their appearance in
# Chat Completions usage is an explicit compatibility policy, not observed proof.
COSTS = ('cost', 'market_cost', 'gateway_cost', 'total_cost', 'surcharge_cost', 'upstream_inference_cost')
ZERO_ONLY = ('cache_creation_input_tokens', 'billable_web_search_calls')
BREAKDOWN = ('upstream_inference_cost', 'upstream_inference_prompt_cost', 'upstream_inference_completions_cost')
KNOWN = {'prompt_tokens', 'completion_tokens', 'total_tokens', 'is_byok', 'cost_details', *DETAILS, *COSTS, *ZERO_ONLY}
MAX_DIAGNOSTICS = 24


def normalize_usage(raw, request):
    """Return JSON-safe observations. Only accounting-safe data yields `usage`.

    Missing usage remains unknown for ordinary chat (reservation retained).
    Malformed/potentially unpriced usage blocks response acceptance everywhere.
    Unknown names are hashed, never copied: provider keys can themselves be secrets.
    """
    out = dict(usage=None, observed_token_counts=None, observed_total_tokens=None, usage_field_presence={}, token_categories={},
               accounting_metadata={}, usage_policy=VERSION, usage_status='missing',
               accounting_safe=False, unknown_usage_fields=0, usage_diagnostics=[],
               usage_diagnostics_truncated=False, reported_cost_usd=None, reported_cost_source=None)
    if raw is None:
        return out
    if type(raw) is dict:
        # Fixed public paths only: distinguish absence, null and present without
        # copying arbitrary provider keys or values. Numeric values remain in
        # the validated accounting/token observations below.
        groups = [('', raw, tuple(sorted(KNOWN)))]
        groups += [(field+'.', raw.get(field) if type(raw.get(field)) is dict else {}, keys)
                   for field, keys in DETAILS.items()]
        groups += [('cost_details.', raw.get('cost_details') if type(raw.get('cost_details')) is dict else {}, BREAKDOWN)]
        for prefix, obj, keys in groups:
            for key in keys:
                out['usage_field_presence'][prefix+key] = 'absent' if key not in obj else 'null' if obj[key] is None else 'present'
    issues = False

    def issue(location, reason, value):
        nonlocal issues
        issues = True
        kind = {dict: 'object', list: 'array', str: 'string', int: 'integer', float: 'number', bool: 'boolean', type(None): 'null'}.get(type(value), 'other')
        if len(out['usage_diagnostics']) < MAX_DIAGNOSTICS:
            out['usage_diagnostics'].append(dict(location=location, reason=reason, type=kind))
        else:
            out['usage_diagnostics_truncated'] = True

    def unknown(location, key, value, depth=0):
        # Traverse only two nested levels and at most 24 nodes; no values retained.
        out['unknown_usage_fields'] += 1
        key_id = hashlib.sha256(str(key).encode('utf-8', errors='replace')).hexdigest()[:16]
        path = location + '.field_' + key_id
        issue(path, 'unknown_field', value)
        if depth < 2 and type(value) is dict:
            for i, (k, v) in enumerate(value.items()):
                if i >= 8 or len(out['usage_diagnostics']) >= MAX_DIAGNOSTICS:
                    out['usage_diagnostics_truncated'] = True
                    break
                unknown(path, k, v, depth + 1)

    def count(value, location, maximum=1_000_000):
        if type(value) is not int or not 0 <= value <= maximum:
            issue(location, 'invalid_count', value)
            return None
        return value

    if type(raw) is not dict:
        issue('usage', 'invalid_object', raw)
    elif len(raw) > 64:
        issue('usage', 'field_limit', raw)
    else:
        for key, value in raw.items():
            if key not in KNOWN:
                unknown('usage', key, value)
        p = count(raw.get('prompt_tokens'), 'usage.prompt_tokens')
        c = count(raw.get('completion_tokens'), 'usage.completion_tokens')
        if p is not None and c is not None:
            out['observed_token_counts'] = dict(input_tokens=p, output_tokens=c)
            if 'total_tokens' in raw:
                total = count(raw['total_tokens'], 'usage.total_tokens', 2_000_000)
                out['observed_total_tokens'] = total
                if total is not None and total != p + c:
                    issue('usage.total_tokens', 'inconsistent_total', raw['total_tokens'])
            for field, keys in DETAILS.items():
                detail = raw.get(field)
                if detail is None:  # documented optional nullable detail object
                    continue
                if type(detail) is not dict or len(detail) > 32:
                    issue('usage.' + field, 'invalid_detail_object', detail)
                    continue
                limit = p if field.startswith('prompt') else c
                for key, value in detail.items():
                    if key not in keys:
                        unknown('usage.' + field, key, value)
                        continue
                    location = field + '.' + key
                    n = count(value, 'usage.' + location, limit)
                    if n is not None:
                        out['token_categories'][location] = n
                        if n and key in ('audio_tokens', 'image_tokens', 'video_tokens', 'cache_write_tokens', 'accepted_prediction_tokens', 'rejected_prediction_tokens'):
                            issue('usage.' + location, 'unsupported_billing_category', value)
                # Text/audio/image and text/reasoning are disjoint; cached tokens
                # overlap text, so they must never be added again.
                parts = ('text_tokens', 'audio_tokens', 'image_tokens', 'video_tokens') if field.startswith('prompt') else ('text_tokens', 'audio_tokens', 'image_tokens', 'reasoning_tokens')
                if sum(out['token_categories'].get(field + '.' + k, 0) for k in parts) > limit:
                    issue('usage.' + field, 'inconsistent_subtotals', detail)
            for key in ZERO_ONLY:
                if key in raw:
                    n = count(raw[key], 'usage.' + key)
                    if n is not None:
                        out['accounting_metadata'][key] = n
                        if n:
                            issue('usage.' + key, 'unsupported_billing_category', n)
            if 'is_byok' in raw:
                if type(raw['is_byok']) is not bool:
                    issue('usage.is_byok', 'invalid_boolean', raw['is_byok'])
                else:
                    out['accounting_metadata']['is_byok'] = raw['is_byok']
                    if raw['is_byok']:
                        issue('usage.is_byok', 'unsupported_billing_mode', True)
            with localcontext(Context(prec=40)):
                ceiling = (p * request.model.input_usd_per_million + c * request.model.output_usd_per_million) / Decimal(1_000_000)
                if 'cost_details' in raw:
                    detail = raw['cost_details']
                    if type(detail) is not dict or set(detail) != set(BREAKDOWN):
                        issue('usage.cost_details', 'unsupported_breakdown_shape', detail)
                        if type(detail) is dict:
                            for k, v in list(detail.items())[:8]:
                                if k not in BREAKDOWN:unknown('usage.cost_details', k, v)
                    else:
                        # Exact names match historical hashes and public examples.
                        # Gateway inline positive-component semantics are NOT yet
                        # authoritative: recognize only a numeric zero breakdown,
                        # with nullable aggregate (unavailable is never zero).
                        for key in BREAKDOWN:
                            value = detail[key]
                            location = 'usage.cost_details.' + key
                            if key == 'upstream_inference_cost' and value is None:
                                out['accounting_metadata']['cost_details.' + key] = None
                                continue
                            try:
                                if type(value) not in (int, float, str) or (type(value) is str and
                                        (len(value)>64 or not re.fullmatch(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?', value))):
                                    raise InvalidOperation
                                amount = Decimal(str(value))
                                if not amount.is_finite() or not 0 <= amount <= 100:raise InvalidOperation
                            except (InvalidOperation, ValueError):
                                issue(location, 'invalid_cost', value)
                                continue
                            out['accounting_metadata']['cost_details.' + key] = str(amount)
                            if amount > ceiling:issue(location, 'uncovered_cost', value)
                            elif amount != 0:issue(location, 'unverified_inline_breakdown', value)
                for key in COSTS:
                    if key not in raw:
                        continue
                    value = raw[key]
                    try:
                        if type(value) not in (int, float, str) or (type(value) is str and
                                (len(value) > 64 or not re.fullmatch(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?', value))):
                            raise InvalidOperation
                        amount = Decimal(str(value))
                        if not amount.is_finite() or not 0 <= amount <= 100:
                            raise InvalidOperation
                    except (InvalidOperation, ValueError):
                        issue('usage.' + key, 'invalid_cost', value)
                        continue
                    # Store exact decimal, not a float or rounded-down charge.
                    out['accounting_metadata'][key] = str(amount)
                    if key == 'cost':
                        out['reported_cost_usd'] = str(amount)
                        out['reported_cost_source'] = 'response.usage.cost_unverified'
                    if amount > ceiling or (key in ('surcharge_cost', 'upstream_inference_cost') and amount != 0):
                        issue('usage.' + key, 'uncovered_cost', value)
            if not issues:
                pair = TokenUsage(p, c)
                pair.validate()
                out['usage'] = dict(input_tokens=p, output_tokens=c)
                out['accounting_safe'] = True
    out['usage_status'] = 'invalid' if issues else 'valid'
    return out
