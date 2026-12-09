"""Sırlar yalnızca backend'de. Development env anahtarı kurulum/onay yerine geçmez."""
import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from nova.application.chat import ChatService
from nova.domain.llm import ProviderError
from nova.infrastructure.budget_store import BudgetStore
from nova.infrastructure.model_catalog import ModelCatalog


class ChatRuntime:
    def __init__(self, path: Path | None, mode='disabled', api_key=None, roots=lambda:(),mcp_repositories=lambda:()):
        self.path,self.mode=path,mode
        self._api_key=api_key
        self.service=None
        self.lock=threading.RLock()
        self.temporary=None
        self.roots=roots
        self.mcp_repositories=mcp_repositories

    def get(self):
        with self.lock:
            if self.service:return self.service
            if self.path is None:
                self.temporary=TemporaryDirectory(prefix='nova-chat-')
                self.path=Path(self.temporary.name)/'budget.sqlite3'
            if self.mode=='fake':
                self.path=self.path.with_name('budget-fake.sqlite3')
            provider=None
            if self.mode=='fake':
                from nova.integrations.fake_llm import FakeLlmProvider
                provider=FakeLlmProvider(record_calls=False)
            elif self.mode=='vercel':
                from nova.integrations.vercel_llm import VercelLlmProvider
                try:provider=VercelLlmProvider(self._api_key if self._api_key is not None else os.environ.get('AI_GATEWAY_API_KEY',''))
                except ProviderError:pass
            # Fake, gerçek fiyat snapshot'ı süresi dolsa da ağsız contract testi olarak çalışır.
            # Bu istisna gerçek adapter/benchmark için geçerli değildir.
            catalog=ModelCatalog(valid_until=datetime.max.replace(tzinfo=timezone.utc)) if self.mode=='fake' else ModelCatalog()
            self.service=ChatService(BudgetStore(self.path),catalog,provider,self.mode=='fake',roots=self.roots,mcp_repositories=self.mcp_repositories)
            from nova.application.capability_lifecycle import CapabilityLifecycle
            self.service.capabilities=CapabilityLifecycle(self.service)
            self.service.instruction_capabilities=CapabilityLifecycle(self.service,profile='instruction')
            catalog.lifecycle=self.service.capabilities.authorized
            return self.service

    def close(self):
        with self.lock:
            if self.service:self.service.close();self.service=None
            if self.temporary:self.temporary.cleanup();self.temporary=None
