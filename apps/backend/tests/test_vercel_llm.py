import json
from datetime import datetime,timezone
import pytest
from nova.domain.llm import ProviderError
from nova.infrastructure.model_catalog import ModelCatalog
from nova.integrations.vercel_llm import VercelLlmProvider
from test_llm import request

KEY='synthetic-gateway-secret'


class Connection:
    def __init__(self,status=200,body=None,error=None):
        self.status=status;self.sock=None;self.closed=False;self.error=error
        self.body=json.dumps(body or {'model':'test/small','choices':[{'message':{'content':'Python bir programlama dilidir.'}}],
            'usage':{'prompt_tokens':120,'completion_tokens':25,'total_tokens':145}}).encode()
    def request(self,*args,**kw):
        self.sent=(args,kw)
        if self.error:raise self.error
    def getresponse(self):return self
    def read1(self,n):chunk=self.body[:n];self.body=self.body[n:];return chunk
    def close(self):self.closed=True


def provider(connection):return VercelLlmProvider(KEY,lambda host,timeout:connection)


def test_wire_contract_single_provider_no_tools_or_fallback():
    conn=Connection(); result=provider(conn).complete(request())
    args,kwargs=conn.sent;payload=json.loads(kwargs['body'])
    assert args==('POST','/v1/chat/completions')
    assert kwargs['headers']['Authorization']=='Bearer '+KEY
    assert payload['providerOptions']=={'gateway':{'only':['fake']}}
    assert not set(payload)&{'tools','tool_choice','models','reasoning_effort'}
    assert payload['max_tokens']==256 and payload['stream'] is False
    assert result.usage.input_tokens==120 and conn.closed


@pytest.mark.parametrize('status,code',[(401,'PROVIDER_AUTH'),(403,'PROVIDER_AUTH'),(429,'PROVIDER_RATE_LIMIT'),(500,'PROVIDER_UNAVAILABLE'),(503,'PROVIDER_UNAVAILABLE'),(302,'PROVIDER_UNAVAILABLE')])
def test_status_no_retry_no_secret(status,code):
    conn=Connection(status)
    with pytest.raises(ProviderError) as exc:provider(conn).complete(request())
    assert exc.value.code==code and KEY not in str(exc.value) and conn.closed


@pytest.mark.parametrize('error,code',[(TimeoutError(KEY),'PROVIDER_TIMEOUT'),(OSError(KEY),'PROVIDER_UNAVAILABLE')])
def test_network_redacted(error,code):
    with pytest.raises(ProviderError) as exc:provider(Connection(error=error)).complete(request())
    assert exc.value.code==code and KEY not in str(exc.value)


@pytest.mark.parametrize('body',[
    {'model':'other','choices':[]},
    {'model':'test/small','choices':[{'message':{'content':KEY}}]},
    {'model':'test/small','choices':[{'message':{'content':'x','tool_calls':[{}]}}]},
    {'model':'test/small','choices':[{'message':{'content':'x'}}],'usage':{'prompt_tokens':True,'completion_tokens':1}},
    {'model':'test/small','choices':[{'message':{'content':'x'}}],'usage':{'prompt_tokens':1,'completion_tokens':1,'total_tokens':9}},
])
def test_bad_response(body):
    with pytest.raises(ProviderError):provider(Connection(body=body)).complete(request())


def test_missing_usage_preserved_as_unknown():
    assert provider(Connection(body={'model':'test/small','choices':[{'message':{'content':'Yanıt.'}}]})).complete(request()).usage is None

@pytest.mark.parametrize('finish',['stop','length','tool_calls',None])
def test_planner_structured_wire_and_incomplete_rejection(finish):
    from nova.domain.planning import response_schema
    schema=response_schema()
    conn=Connection(body={'model':'test/small','choices':[{'finish_reason':finish,'message':{'content':'{"kind":"unsupported","reason":"unsupported_scope"}'}}],
                          'usage':{'prompt_tokens':120,'completion_tokens':25}})
    if finish=='stop':provider(conn).complete(request(response_schema=schema))
    else:
        with pytest.raises(ProviderError):provider(conn).complete(request(response_schema=schema))
    payload=json.loads(conn.sent[1]['body'])
    assert payload['response_format']=={'type':'json_schema','json_schema':{'name':'read_plan','strict':True,'schema':schema}}
    assert 'tools' not in payload and conn.closed


def test_catalog_expired_and_unknown_model_fail_closed():
    catalog=ModelCatalog(clock=lambda:datetime(2099,1,1,tzinfo=timezone.utc))
    with pytest.raises(ProviderError):catalog.get('mistral/ministral-8b')
    with pytest.raises(ProviderError):ModelCatalog().get('expensive/reasoning')


def test_response_size_and_bad_json_are_bounded():
    for data in (b'x'*32769,b'not-json'):
        conn=Connection();conn.body=data
        with pytest.raises(ProviderError):provider(conn).complete(request())
        assert conn.closed
