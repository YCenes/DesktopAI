"""Single approved diagnostic admission. No TaskService or native adapter access."""
import json
import os
import time
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from uuid import uuid5,NAMESPACE_URL
from nova.application.planning_request import build_request,PROBE_GOAL,binding,digest
from nova.application.tools import ToolRegistry
from nova.domain.planning import parse_candidate,GroundingError
from nova.domain.planner_capability import evidence
from nova.domain.llm import ProviderError,TokenUsage
from nova.infrastructure.budget_store import estimate,usd

AUTHORIZATION_ID='agent-b-mistral-small-single-probe-20261202'
NEW_AUTHORIZATION_ID='agent-b-mistral-small-single-probe-20261202-attempt03'
ATTEMPT04_AUTHORIZATION_ID='agent-b-mistral-small-single-probe-20261202-attempt04'
ATTEMPT05_AUTHORIZATION_ID='agent-b-mistral-small-single-probe-20261202-attempt05'
MODEL='mistral/mistral-small'
PROVIDER='mistral'
CAP=Decimal('0.005')
AUTH_EXPIRES=datetime(2026,12,3,17,13,56,tzinfo=timezone.utc)
APPROVED_BINDING='38b447f9500823488cace4a8fe850d949d5b24566edeebae6ec838196e12093d'
REQUEST_ID=str(uuid5(NAMESPACE_URL,AUTHORIZATION_ID))

def validation_branches(request,response,observations):
    """Non-executing production diagnostics, including adapter accounting failures."""
    from nova.domain.planner_diagnostics import diagnose_candidate
    result=dict(strict_candidate_valid=None,semantic_grounding_valid=None,candidate=None)
    if response is not None:result.update(diagnose_candidate(response.text,PROBE_GOAL))
    else:
        diagnostic=observations.get('candidate_diagnostics') or {}
        if type(diagnostic.get('candidate')) is dict:result.update(diagnose_candidate(json.dumps(diagnostic['candidate']),PROBE_GOAL))
        else:
            for key in ('strict_candidate_valid','semantic_grounding_valid'):
                if type(diagnostic.get(key)) is bool:result[key]=diagnostic[key]
    candidate=result.get('candidate')
    candidate_ok=(result['strict_candidate_valid'] is True and result['semantic_grounding_valid'] is True and type(candidate) is dict and candidate.get('kind')=='plan'
        and {s['tool_id'] for s in candidate['steps']}=={'windows.get_cpu_info','windows.get_memory_info'} and len(candidate['steps'])==2
        and all(s['arguments']=={} and s['condition'] is None for s in candidate['steps']))
    pair=None
    if observations.get('accounting_safe') is True and observations.get('model_identity')==request.model.model_id:
        try:
            pair=TokenUsage(**observations['usage']);pair.validate()
        except (ProviderError,TypeError,KeyError):pair=None
    transport=(response is not None and response.model_id==request.model.model_id and observations.get('http_status')==200 and observations.get('finish_status')=='stop'
        and observations.get('provider_identity') in (None,request.model.provider_id) and observations.get('content_kind')=='string' and not observations.get('reasoning_content_present'))
    return result,pair,candidate_ok,transport

def claim(path,now,authorization_id=AUTHORIZATION_ID):
    if authorization_id not in (AUTHORIZATION_ID,NEW_AUTHORIZATION_ID,ATTEMPT04_AUTHORIZATION_ID,ATTEMPT05_AUTHORIZATION_ID) or now>=AUTH_EXPIRES:raise ProviderError('REQUEST_REPLAY')
    path.parent.mkdir(parents=True,exist_ok=True)
    try:
        with path.open('x',encoding='utf-8') as f:
            json.dump(dict(authorization_id=authorization_id,goal=PROBE_GOAL,model=MODEL,provider=PROVIDER,
                           binding_sha256=APPROVED_BINDING,cap_usd=str(CAP),claimed_at_utc=now.isoformat()),f,ensure_ascii=False)
            f.flush();os.fsync(f.fileno())
    except FileExistsError:raise ProviderError('REQUEST_REPLAY') from None

def run_probe(catalog,store,permit_path,provider_factory,*,clock=None,monotonic=time.monotonic,authorization_id=AUTHORIZATION_ID):
    now=(clock or (lambda:datetime.now(timezone.utc)))()
    request_id=str(uuid5(NAMESPACE_URL,authorization_id))
    result=dict(authorization_id=authorization_id,status='BLOCKED',error_code=None,goal=PROBE_GOAL,
        model_id=MODEL,required_provider=PROVIDER,request_id=request_id,cap_usd=str(CAP),
        request_sent=False,provider_requests_started=0,http_status=None,finish_status=None,
        model_identity=None,provider_identity=None,content_kind=None,reasoning_content_present=None,
        token_categories={},unknown_usage_fields=0,usage_status=None,accounting_safe=False,usage_policy=None,
        usage_diagnostics=[],usage_diagnostics_truncated=False,accounting_metadata={},observed_token_counts=None,observed_total_tokens=None,usage_field_presence={},input_tokens=None,output_tokens=None,
        estimated_usd=None,reserved_usd='0.000000000',computed_usd=None,reported_cost_usd=None,
        reported_cost_source=None,usage_accounting_state='not_reserved',remaining_reservation_usd='0.000000000',
        latency_ms=None,strict_candidate_valid=None,semantic_grounding_valid=None,candidate=None,
        capability_evidence=None,generation_id=None,normal_live_planning_authorized=False,observed_at_utc=now.isoformat())
    latest={};reserved=False;response=None;request=None;start=None
    def observed(value):
        latest.clear();latest.update(value) # bounded one observation, no raw HTTP body/content
    try:
        claim(permit_path,now,authorization_id)
        profile=catalog.get(MODEL)
        if profile.provider_id!=PROVIDER:raise ProviderError('PROVIDER_DISABLED')
        request=build_request(profile,PROBE_GOAL,ToolRegistry(object()))
        if request.messages[-1].content!=PROBE_GOAL or digest(binding(request))!=APPROVED_BINDING:raise ProviderError('PROVIDER_RESPONSE')
        result['request_binding']=binding(request)
        result['price_version']=profile.price_version
        upper=estimate(request);result['estimated_usd']=usd(upper);result['input_upper_tokens']=request.input_upper_tokens()
        if Decimal(usd(upper))>CAP:raise ProviderError('BUDGET_EXHAUSTED')
        settings=store.settings()
        result['budget_preflight']=dict(enabled=bool(settings['enabled']),model=settings['model'],
            monthly_usd=usd(settings['monthly']),per_task_usd=usd(settings['per_task']))
        if not settings['enabled']:raise ProviderError('PROVIDER_DISABLED')
        if settings['model']!=MODEL or settings['monthly']<=0 or settings['per_task']<=0:raise ProviderError('BUDGET_INVALID')
        # Factory only acquires the credential/constructs the existing adapter. No call yet.
        provider=provider_factory(observed)
        store.reserve(request_id,request_id,request);reserved=True;result['reserved_usd']=usd(upper)
        result['provider_requests_started']=1;result['request_sent']=None;start=monotonic()
        response=provider.complete(request) # exactly one call site; no retry/fallback loop
        if response.observations:observed(response.observations)
        if response.model_id!=MODEL:raise ProviderError('PROVIDER_RESPONSE')
        if not latest or latest.get('http_status')!=200 or latest.get('finish_status')!='stop' or latest.get('model_identity')!=MODEL or latest.get('provider_identity') not in (None,PROVIDER) or latest.get('content_kind')!='string' or latest.get('reasoning_content_present') or latest.get('unknown_usage_fields',0) or not latest.get('accounting_safe'):raise ProviderError('PROVIDER_RESPONSE')
        pair=response.usage
        if pair is None:raise ProviderError('PROVIDER_RESPONSE')
        pair.validate()
        if latest.get('usage')!=dict(input_tokens=pair.input_tokens,output_tokens=pair.output_tokens):raise ProviderError('PROVIDER_RESPONSE')
        if any(n>0 for k,n in latest.get('token_categories',{}).items() if 'audio' in k or 'prediction' in k):raise ProviderError('PROVIDER_RESPONSE')
        # Counts are subsets; never add reasoning/cached tokens a second time.
        for k,n in latest.get('token_categories',{}).items():
            if n>(pair.input_tokens if k.startswith('prompt_') else pair.output_tokens):raise ProviderError('PROVIDER_RESPONSE')
        try:candidate=parse_candidate(response.text,PROBE_GOAL)
        except GroundingError:
            result.update(strict_candidate_valid=True,semantic_grounding_valid=False);raise
        except (ValueError,RecursionError):
            result.update(strict_candidate_valid=False,semantic_grounding_valid=None);raise
        result.update(strict_candidate_valid=True,semantic_grounding_valid=True,candidate=candidate)
        if candidate['kind']!='plan':
            result['semantic_grounding_valid']=False;raise ProviderError('PROVIDER_RESPONSE')
        result['status']='PASS'
    except ProviderError as error:
        result['error_code']=error.code
        if result['provider_requests_started']:
            result['status']='UNKNOWN' if error.code in ('PROVIDER_TIMEOUT','PROVIDER_UNAVAILABLE') or not latest.get('http_status') else 'FAIL'
    except Exception:
        result['error_code']='PROBE_VALIDATION_FAILED'
        if result['provider_requests_started']:result['status']='FAIL' if latest.get('http_status') else 'UNKNOWN'
    finally:
        if start is not None:result['latency_ms']=round((monotonic()-start)*1000,4)
        # Diagnostics can finish even when complete() rejects unsafe accounting.
        # Re-validate bounded candidate fields; no raw response text is retained.
        diagnostic=latest.get('candidate_diagnostics')
        if type(diagnostic) is dict:
            from nova.domain.planner_diagnostics import diagnose_candidate
            if diagnostic.get('candidate') is not None:
                checked=diagnose_candidate(json.dumps(diagnostic['candidate']),PROBE_GOAL)
                result.update(checked)
            else:
                for name in ('strict_candidate_valid','semantic_grounding_valid'):
                    if type(diagnostic.get(name)) is bool:result[name]=diagnostic[name]
        result['generation_id']=latest.get('generation_id')
        for key in ('http_status','finish_status','model_identity','provider_identity','content_kind','reasoning_content_present','token_categories','unknown_usage_fields','reported_cost_usd','reported_cost_source','usage_status','usage_policy','accounting_safe','usage_diagnostics','usage_diagnostics_truncated','accounting_metadata','observed_token_counts','observed_total_tokens','usage_field_presence'):
            if key in latest:result[key]=latest[key]
        if latest.get('http_status') is not None:result['request_sent']=True
        if reserved:
            pair=None
            raw=latest.get('usage')
            if latest.get('accounting_safe') and latest.get('model_identity')==MODEL and type(raw) is dict:
                try:pair=TokenUsage(**raw);pair.validate()
                except (ProviderError,TypeError):pair=None
            if pair is None and latest.get('accounting_safe') and response is not None and response.model_id==MODEL:pair=response.usage
            if pair is not None:
                result.update(input_tokens=pair.input_tokens,output_tokens=pair.output_tokens)
                try:
                    actual=store.reconcile(request_id,pair);result['computed_usd']=usd(actual) if actual is not None else None
                except ProviderError:
                    result.update(status='UNKNOWN',error_code='PROBE_USAGE_BOUND_BREACH')
            else:
                result['status']='UNKNOWN' if result['status']=='PASS' else result['status']
            with store.lock:
                row=store.db.execute('SELECT state,upper_cost,actual FROM reservations WHERE request_id=?',(request_id,)).fetchone()
            result['usage_accounting_state']=row['state']
            result['remaining_reservation_usd']=usd(0 if row['state']=='recorded' else max(row['upper_cost'],row['actual'] or 0))
        if result['status']=='PASS' and not (result['accounting_safe'] and result['strict_candidate_valid'] is True and result['semantic_grounding_valid'] is True):
            result.update(status='FAIL',error_code='PROVIDER_RESPONSE')
        if result['status']=='PASS':
            end=min(now+timedelta(hours=24),catalog.valid_until)
            result['capability_evidence']=evidence(request,latest,result,now,end)
    return result
