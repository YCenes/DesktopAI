from pathlib import Path
import pytest
from nova.infrastructure.dev_env import DevEnvError, PROJECT_ENV, load_dev_llm_config, load_gateway_key
from nova.infrastructure.config import Settings


def fixture_file(tmp_path, text):
    path=tmp_path/'.env';path.write_text(text,encoding='utf-8');return path


def test_fixed_project_path():
    assert PROJECT_ENV == Path(__file__).parents[3]/'.env'


def test_file_key_and_mode_are_backend_only_and_not_exported(tmp_path,monkeypatch):
    path=fixture_file(tmp_path,'NOVA_LLM_MODE=vercel\nAI_GATEWAY_API_KEY=synthetic-file-secret\n')
    monkeypatch.delenv('AI_GATEWAY_API_KEY',raising=False)
    config=load_dev_llm_config(path,{})
    assert config.mode=='vercel' and config.api_key=='synthetic-file-secret'
    assert 'synthetic-file-secret' not in repr(config)
    import os
    assert 'AI_GATEWAY_API_KEY' not in os.environ
    assert load_gateway_key(path,{})=='synthetic-file-secret'
    assert 'synthetic-file-secret' not in repr(Settings('a'*64,43210,gateway_api_key=config.api_key))


def test_process_environment_wins_including_explicit_empty_key(tmp_path):
    path=fixture_file(tmp_path,'NOVA_LLM_MODE=vercel\nAI_GATEWAY_API_KEY=synthetic-file\n')
    assert load_dev_llm_config(path,{'AI_GATEWAY_API_KEY':'synthetic-env'}).api_key=='synthetic-env'
    assert load_gateway_key(path,{'AI_GATEWAY_API_KEY':''})==''
    assert load_dev_llm_config(path,{'AI_GATEWAY_API_KEY':''}).api_key==''


@pytest.mark.parametrize('mode',['disabled','fake','invalid'])
def test_explicit_offline_does_not_read_secret_file(tmp_path,mode):
    path=fixture_file(tmp_path,'this file must never be parsed')
    result=load_dev_llm_config(path,{'NOVA_LLM_MODE':mode})
    assert not result.api_key and result.mode in ('disabled','fake')


def test_test_optout_missing_file_and_key_alone_do_not_enable_provider(tmp_path):
    path=fixture_file(tmp_path,'AI_GATEWAY_API_KEY=synthetic-key\n')
    assert load_dev_llm_config(path,{}).mode=='disabled'
    assert load_gateway_key(path,{'NOVA_LOAD_LOCAL_ENV':'0'})==''
    assert load_dev_llm_config(tmp_path/'missing',{}).mode=='disabled'


@pytest.mark.parametrize('text',[
    'AI_GATEWAY_API_KEY=synthetic-sensitive\nAI_GATEWAY_API_KEY=second',
    'ROOT_PATH=C:/sensitive', 'NOVA_LLM_MODE=unknown', 'AI_GATEWAY_API_KEY="synthetic-sensitive',
    'AI_GATEWAY_API_KEY=synthetic-sensitive with spaces', 'x'*16385,
])
def test_malformed_or_unknown_config_is_redacted(tmp_path,text):
    with pytest.raises(DevEnvError) as exc:load_dev_llm_config(fixture_file(tmp_path,text),{})
    assert 'synthetic-sensitive' not in str(exc.value)


def test_literals_not_commands_expansion_or_escape_sequences(tmp_path):
    value='$(synthetic)${NAME}\\path'
    path=fixture_file(tmp_path,'# test\nNOVA_LLM_MODE="vercel"\nAI_GATEWAY_API_KEY="'+value+'"\n')
    assert load_gateway_key(path,{})==value


def test_non_file_and_invalid_utf8_fail_without_echo(tmp_path):
    with pytest.raises(DevEnvError):load_gateway_key(tmp_path,{})
    path=tmp_path/'.env';path.write_bytes(b'AI_GATEWAY_API_KEY=synthetic\xffsecret')
    with pytest.raises(DevEnvError) as exc:load_gateway_key(path,{})
    assert 'synthetic' not in str(exc.value)


def test_key_file_does_not_authorize_cloud_without_limits(tmp_path):
    from nova.api.app import create_app
    from fastapi.testclient import TestClient
    from uuid import uuid4
    config=load_dev_llm_config(fixture_file(tmp_path,'NOVA_LLM_MODE=vercel\nAI_GATEWAY_API_KEY=synthetic-secret\n'),{})
    app=create_app(Settings('a'*64,43210,chat_mode=config.mode,gateway_api_key=config.api_key,budget_database=tmp_path/'budget.sqlite3'))
    with TestClient(app,base_url='http://127.0.0.1:43210',headers={'Authorization':'Bearer '+'a'*64}) as client:
        state=client.get('/api/v1/cloud/settings')
        assert state.json()['credential_ready'] and not state.json()['enabled']
        assert 'synthetic-secret' not in state.text
        response=client.post('/api/v1/chat',json={'request_id':str(uuid4()),'text':'Python nedir?'}).json()
        assert response['source']=='offline' and response['external_calls']==0
