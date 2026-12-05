"""Real authenticated desktop entrypoints, without providers or execution."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from nova.api.app import create_app
from nova.infrastructure.config import Settings


@pytest.mark.parametrize('text,kind', [
    ('Not Defteri üzerinden boş bir pencere açabilir misin?', 'tool_request'),
    ('onu aç', 'clarification'),
    ('Notepad açma', 'conversation'),
    ('Lütfen Notepad açar mısın?', 'tool_request'),
    ('"Notepad aç" sözünü açıkla', 'conversation'),
    ('Chrome aç', 'unsupported'),
])
def test_text_and_chat_use_same_canonical_resolver(tmp_path, text, kind):
    app = create_app(Settings('c'*64, 43210, task_database=tmp_path/'tasks.sqlite3',
                              budget_database=tmp_path/'budget.sqlite3'))
    with TestClient(app, base_url='http://127.0.0.1:43210',
                    headers={'Authorization': 'Bearer '+'c'*64}) as client:
        local = client.post('/api/v1/text', json={'text': text})
        assert not (tmp_path/'budget.sqlite3').exists()
        chat = client.post('/api/v1/chat', json={'text': text, 'request_id': str(uuid4())})
        assert local.status_code == chat.status_code == 200
        a, b = local.json(), chat.json()
        assert a['routing'] == b['routing']
        assert a['routing']['kind'] == kind
        assert a['original_text'] == text
        assert a['external_calls'] == b['external_calls'] == 0
        if kind == 'tool_request':
            assert a['routing']['tool_id'] == 'windows.open_app'
            assert a['routing']['arguments'] == {'app_id': 'windows.notepad'}
        else:
            assert a['action'] is None
        assert app.state.tasks.service is None
        assert not (tmp_path/'tasks.sqlite3').exists()
