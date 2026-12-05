"""Pure capability binding; evidence is not automatic user-facing authorization."""
import hashlib
import json
from datetime import datetime,timedelta,timezone
from nova.domain.planning import GROUNDING_VERSION

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf-8')).hexdigest()

def binding(request):
    return dict(model_id=request.model.model_id,provider_id=request.model.provider_id,
        schema_sha256=digest(request.response_schema),instructions_sha256=digest(request.messages[0].content),
        grounding_version=GROUNDING_VERSION,max_output_tokens=request.max_output_tokens,
        timeout_seconds=request.timeout_seconds,input_upper_limit=6144,context_limit=request.model.context_tokens,
        stream=False,response_format='json_schema',strict=True,provider_only=[request.model.provider_id],
        retries=0,provider_fallback=False)

def evidence(request,observations,report,verified_at,expires_at):
    return dict(version=1,status='PASS',binding=binding(request),
        actual_model_identity=observations.get('model_identity'),actual_provider=observations.get('provider_identity'),
        system_fingerprint_sha256=observations.get('system_fingerprint_sha256'),
        upstream_alias_mutable=True,verified_at_utc=verified_at.isoformat(),expires_at_utc=expires_at.isoformat(),
        evidence_sha256=digest(report),approved_for_live=False)

def authorizes(record,request,now):
    try:
        if type(record) is not dict or set(record)!={'version','status','binding','actual_model_identity','actual_provider','system_fingerprint_sha256','upstream_alias_mutable','verified_at_utc','expires_at_utc','evidence_sha256','approved_for_live'}:return False
        if type(record['version']) is not int or record['version']!=1 or record['status']!='PASS' or record['approved_for_live'] is not True or record['upstream_alias_mutable'] is not True:return False
        if digest(record['binding'])!=digest(binding(request)):return False
        if record['actual_model_identity']!=request.model.model_id or record['actual_provider'] not in (None,request.model.provider_id):return False
        for key in ('evidence_sha256','system_fingerprint_sha256'):
            value=record[key]
            if key=='system_fingerprint_sha256' and value is None:continue
            if type(value) is not str or len(value)!=64 or any(c not in '0123456789abcdef' for c in value):return False
        start=datetime.fromisoformat(record['verified_at_utc']);end=datetime.fromisoformat(record['expires_at_utc'])
        if any(d.tzinfo is None or d.utcoffset()!=timedelta(0) for d in (start,end,now)):return False
        return start<=now<end<=start+timedelta(hours=24)
    except (KeyError,ValueError,TypeError,OverflowError):return False
