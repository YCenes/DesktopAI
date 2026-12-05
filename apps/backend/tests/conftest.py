"""Otomatik testler repo .env içindeki gerçek credential'ı okumaz."""
import pytest


@pytest.fixture(autouse=True)
def isolate_local_env(monkeypatch):
    monkeypatch.setenv('NOVA_LOAD_LOCAL_ENV', '0')
