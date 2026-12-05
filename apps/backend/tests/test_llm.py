from decimal import Decimal
import pytest
from nova.domain.llm import ChatMessage, LlmRequest, ModelProfile, ProviderError, TokenUsage
from nova.integrations.fake_llm import FakeLlmProvider


def profile(**changes):
    return ModelProfile(**(dict(model_id='test/small', provider_id='fake', input_usd_per_million=Decimal('0.1'),
        output_usd_per_million=Decimal('0.4'), price_version='test-v1') | changes))


def request(**changes):
    return LlmRequest(**(dict(model=profile(), messages=(ChatMessage('user','Python nedir?'),)) | changes))


def test_fake_contract_has_no_key_or_tool_capability():
    fake=FakeLlmProvider()
    result=fake.complete(request())
    assert result.text.startswith('Simülasyon:') and result.usage == TokenUsage(120,25)
    assert len(fake.calls)==1 and not hasattr(fake.calls[0],'tools')


@pytest.mark.parametrize('changes', [dict(timeout_seconds=0),dict(timeout_seconds=16),dict(max_output_tokens=257),
    dict(messages=(ChatMessage('tool','komut'),)),dict(messages=(ChatMessage('user','a'*4097),)),dict(messages=())])
def test_request_bounds(changes):
    with pytest.raises(ProviderError): request(**changes).validate()


@pytest.mark.parametrize('rate',[Decimal('NaN'),Decimal('Infinity'),Decimal('-1'),Decimal('0'),Decimal('1e-999999'),None])
def test_invalid_prices(rate):
    with pytest.raises(ProviderError): profile(input_usd_per_million=rate).validate()


def test_context_and_usage_bounds():
    with pytest.raises(ProviderError): request(model=profile(context_tokens=512)).validate()
    with pytest.raises(ProviderError): TokenUsage(True,1).validate()
    assert request().input_upper_tokens() >= len('Python nedir?'.encode('utf-8'))


def test_error_never_echoes_provider_details():
    error=ProviderError('secret-value-from-provider')
    assert 'secret-value' not in str(error) and error.code=='PROVIDER_UNAVAILABLE'
