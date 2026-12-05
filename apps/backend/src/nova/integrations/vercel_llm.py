"""Sabit HTTPS OpenAI-compatible endpoint. SDK, proxy, redirect, retry veya tools yok."""
from http.client import HTTPSConnection
import json
import socket
import time
import unicodedata
import copy
from nova.integrations.provider_observations import observe
from nova.integrations.retry_after import retry_after_observation

from nova.domain.llm import LlmRequest, LlmResponse, ProviderError, TokenUsage

BASE_URL = 'https://ai-gateway.vercel.sh/v1'


def _response_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:raise ProviderError('PROVIDER_RESPONSE')
        value[key] = item
    return value


class VercelLlmProvider:
    def __init__(self, api_key: str, connection_factory=HTTPSConnection, observer=None, *, candidate_diagnostics=False):
        if not api_key or len(api_key)>4096 or any(ord(c)<33 or ord(c)>126 for c in api_key):
            raise ProviderError('PROVIDER_DISABLED')
        self._api_key=api_key
        self._connection_factory=connection_factory
        self._observer=observer
        self._candidate_diagnostics=candidate_diagnostics is True

    def diagnostic(self,observer):
        # Same adapter/credential/transport; only bounded observations are enabled.
        return VercelLlmProvider(self._api_key,self._connection_factory,observer,candidate_diagnostics=True)

    def _observe(self,observations):
        if self._observer:
            try:self._observer(copy.deepcopy(observations))
            except Exception:pass # Diagnostics must not alter the provider/safety contract.

    def complete(self, request: LlmRequest) -> LlmResponse:
        request.validate()
        payload=dict(model=request.model.model_id,messages=[dict(role=m.role,content=m.content) for m in request.messages],
            max_tokens=request.max_output_tokens,stream=False,
            providerOptions={'gateway':{'only':[request.model.provider_id]}})
        if request.response_schema is not None:
            payload['response_format']={'type':'json_schema','json_schema':{'name':'read_plan','strict':True,'schema':request.response_schema}}
        connection=self._connection_factory('ai-gateway.vercel.sh',timeout=request.timeout_seconds)
        deadline=time.monotonic()+request.timeout_seconds
        try:
            connection.request('POST','/v1/chat/completions',body=json.dumps(payload,ensure_ascii=False).encode('utf-8'),
                headers={'Authorization':'Bearer '+self._api_key,'Content-Type':'application/json'})
            response=connection.getresponse()
            header_reader=getattr(response,'getheader',None)
            pacing_hint=retry_after_observation(header_reader('Retry-After') if header_reader else None)
            self._observe(dict(observe(response.status,None,request),**pacing_hint))
            if response.status in (401,403):raise ProviderError('PROVIDER_AUTH')
            if response.status==429:raise ProviderError('PROVIDER_RATE_LIMIT')
            if response.status!=200:raise ProviderError('PROVIDER_UNAVAILABLE')
            data=bytearray()
            while True:
                remaining=deadline-time.monotonic()
                if remaining<=0:raise ProviderError('PROVIDER_TIMEOUT')
                if connection.sock:connection.sock.settimeout(remaining)
                chunk=response.read1(min(4096,32769-len(data)))
                if not chunk:break
                data.extend(chunk)
                if len(data)>32768:raise ProviderError('PROVIDER_RESPONSE')
            body=json.loads(data,object_pairs_hook=_response_object)
            observations=observe(response.status,body,request)
            observations.update(pacing_hint)
            self._observe(observations)
            if body.get('model')!=request.model.model_id:raise ProviderError('PROVIDER_RESPONSE')
            choices=body['choices']
            if len(choices)!=1:raise ProviderError('PROVIDER_RESPONSE')
            if request.response_schema is not None and (choices[0].get('finish_reason')!='stop' or choices[0].get('message',{}).get('refusal')):raise ProviderError('PROVIDER_RESPONSE')
            if request.response_schema is not None and observations['reasoning_content_present']:raise ProviderError('PROVIDER_RESPONSE')
            message=choices[0]['message']
            if message.get('tool_calls') or message.get('function_call'):raise ProviderError('PROVIDER_RESPONSE')
            text=message['content']
            if not isinstance(text,str) or not text.strip() or len(text)>4096:
                raise ProviderError('PROVIDER_RESPONSE')
            # SÄ±r prompt'a konmaz; saÄŸlayÄ±cÄ± yine de aynÄ± deÄŸeri dÃ¶ndÃ¼rÃ¼rse dÄ±ÅŸarÄ± yansÄ±tÄ±lmaz.
            if self._api_key in text:raise ProviderError('PROVIDER_RESPONSE')
            if any(unicodedata.category(c) in ('Cc','Cs') and c not in '\n\t' for c in text):raise ProviderError('PROVIDER_RESPONSE')
            if self._candidate_diagnostics and request.response_schema is not None:
                from nova.domain.planning import response_schema
                from nova.domain.planner_diagnostics import diagnose_candidate
                if request.response_schema == response_schema():
                    observations['candidate_diagnostics']=diagnose_candidate(text,request.diagnostic_goal if request.diagnostic_goal is not None else request.messages[-1].content)
                    self._observe(observations)
            # One transport normalization boundary for chat, routing and planning.
            # Unknown or unpriced metadata never releases the reservation.
            if observations['usage_status']=='invalid':raise ProviderError('PROVIDER_RESPONSE')
            raw=observations['usage']
            usage=TokenUsage(**raw) if raw is not None else None
            if request.response_schema is not None and usage is None:raise ProviderError('PROVIDER_RESPONSE')
            return LlmResponse(text.strip(),request.model.model_id,usage,observations)
        except ProviderError:raise
        except (TimeoutError,socket.timeout):raise ProviderError('PROVIDER_TIMEOUT') from None
        except (ValueError,KeyError,TypeError,IndexError):raise ProviderError('PROVIDER_RESPONSE') from None
        except Exception:raise ProviderError('PROVIDER_UNAVAILABLE') from None
        finally:connection.close()
