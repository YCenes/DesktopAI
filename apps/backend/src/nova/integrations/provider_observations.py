"""Allowlisted numeric/enum observations; never retain content, headers or reasoning."""
import hashlib
import re
from nova.integrations.gateway_usage import normalize_usage

def observe(status,body,request):
    result=dict(http_status=status,finish_status=None,model_identity=None,provider_identity=None,
        content_kind='unavailable',reasoning_content_present=False,usage=None,token_categories={},
        unknown_usage_fields=0,reported_cost_usd=None,reported_cost_source=None,system_fingerprint_sha256=None,generation_id=None)
    if type(body) is not dict:return result
    generation_id=body.get('id')
    if type(generation_id) is str and re.fullmatch(r'gen_[0-9A-HJKMNP-TV-Z]{26}',generation_id):result['generation_id']=generation_id
    result['model_identity']=request.model.model_id if body.get('model')==request.model.model_id else 'mismatch'
    if type(body.get('provider')) is str:result['provider_identity']=request.model.provider_id if body['provider']==request.model.provider_id else 'mismatch'
    fingerprint=body.get('system_fingerprint')
    if type(fingerprint) is str and len(fingerprint)<=256:result['system_fingerprint_sha256']=hashlib.sha256(fingerprint.encode()).hexdigest()
    choices=body.get('choices')
    if type(choices) is list and len(choices)==1 and type(choices[0]) is dict:
        choice=choices[0];finish=choice.get('finish_reason')
        result['finish_status']=finish if finish in ('stop','length','tool_calls','function_call','content_filter',None) else 'other'
        message=choice.get('message')
        if type(message) is dict:
            content=message.get('content')
            result['content_kind']='string' if type(content) is str else 'list' if type(content) is list else 'other'
            result['reasoning_content_present']=any(message.get(k) for k in ('reasoning','reasoning_content')) or type(content) is list
    result.update(normalize_usage(body.get('usage'), request))
    return result
