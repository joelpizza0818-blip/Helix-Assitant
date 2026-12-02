import logging
from typing import List, Optional
from .base_provider import BaseAIProvider, ModelDefinition
from .key_manager import KeyManager

logger = logging.getLogger(__name__)

class ProviderRegistry:
    def __init__(self, key_manager: KeyManager):
        self._providers = {}
        self.key_manager = key_manager

    def register_provider(self, provider: BaseAIProvider):
        self._providers[provider.provider_id] = provider
        logger.info(f"Registered provider: {provider.provider_id}")

    def get_provider(self, provider_id: str) -> Optional[BaseAIProvider]:
        if not self.is_provider_available(provider_id):
            return None
        return self._providers.get(provider_id)

    def get_registered_provider(self, provider_id: str) -> Optional[BaseAIProvider]:
        return self._providers.get(provider_id)

    def get_available_providers(self) -> List[BaseAIProvider]:
        available = []
        for pid, provider in self._providers.items():
            if self.is_provider_available(pid):
                available.append(provider)
        return available

    def is_provider_available(self, provider_id: str) -> bool:
        if provider_id not in self._providers:
            return False
        provider = self._providers[provider_id]
        if provider_id == "free":
            return self.key_manager.is_provider_configured("openrouter")
        if provider_id == "copilot":
            has_session = getattr(provider, "has_session", None)
            if callable(has_session):
                return bool(has_session())
            auth_mgr = getattr(provider, "_auth_manager", None)
            return bool(auth_mgr and auth_mgr.get_saved_copilot_token())
        if provider_id == "openai_codex":
            resolve_fn = getattr(provider, "_resolve_token", None)
            if resolve_fn and resolve_fn():
                return True
            return self.key_manager.is_provider_configured("openai_codex") or self.key_manager.is_provider_configured("openai")
        if provider_id in {"opencode", "claude_code"}:
            # These providers only work when their local service/bridge is
            # actually reachable. Advertising them unconditionally produced
            # requests against endpoints that did not exist.
            return bool(getattr(provider, "available", False))
        if provider_id == "antigravity":
            has_session = getattr(provider, "has_session", None)
            return bool(has_session()) if callable(has_session) else False
        if getattr(provider, "no_key_required", False) or provider_id in {"ollama", "local"}:
            return True
        return self.key_manager.is_provider_configured(provider_id)

    def get_provider_health(self, provider_id: str) -> dict:
        if provider_id not in self._providers:
            return {"status": "NOT_FOUND"}
        keys = self.key_manager.get_all_keys_for_provider(provider_id)
        return {
            "status": "CONFIGURED" if keys else "UNCONFIGURED",
            "keys": [{"slot": slot, "health": health.value} for slot, key, health in keys]
        }

    def get_available_models(self, task_requirements: dict = None) -> List[ModelDefinition]:
        models = []
        for provider in self.get_available_providers():
            provider_models = provider.get_available_models()
            for m in provider_models:
                models.append(m)
        return models
