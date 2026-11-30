"""Keyless AI providers: GitHub Copilot, OpenCode, Claude Code and OpenAI Codex.

These providers reuse a session the user already has on this machine instead of
asking for an API key:

* **GitHub Copilot** — OAuth device flow + Copilot session token.
* **OpenCode** — the local OpenCode background service, reached through its own
  ``opencode api`` CLI (the service is *not* an OpenAI-compatible endpoint).
* **Claude Code** — a local OpenAI-compatible bridge, if the user runs one.
* **OpenAI Codex** — the official Codex session (ChatGPT plan or API key).

Every provider reports *why* it cannot answer instead of failing with a generic
message, so the UI can tell the user what to do.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import httpx

from .base_provider import (
    AgentError,
    ChatMessage,
    ChatResponse,
    KeyHealth,
    ModelCapabilities,
    ModelDefinition,
    StreamChunk,
    ToolCall,
    ToolCallResponse,
    Usage,
)
from .openai_provider import OpenAIProvider
from .error_normalization import detect_common_error_code

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Shared helpers
# ─────────────────────────────────────────────────────────────────────────────

def _no_window_flags() -> int:
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return subprocess.CREATE_NO_WINDOW
    return 0


def resolve_cli(name: str) -> Optional[str]:
    """Locate a CLI executable, skipping non-executable Windows shims.

    ``shutil.which`` returns the ``.ps1`` wrapper on Windows for npm-installed
    tools, and ``CreateProcess`` cannot run those. Prefer a real ``.exe`` and
    fall back to the ``.cmd`` shim.

    ``.cmd`` shims are launched through ``cmd.exe``, which re-interprets
    characters such as ``&`` inside arguments. The packaged binary is therefore
    preferred when it exists so JSON bodies and query strings arrive intact.
    """
    candidates: List[str] = []
    exe = shutil.which(f"{name}.exe")
    if exe:
        candidates.append(exe)
    if sys.platform != "win32":
        plain = shutil.which(name)
        if plain:
            candidates.append(plain)

    appdata = os.environ.get("APPDATA")
    if appdata:
        if name == "opencode":
            candidates.append(
                os.path.join(
                    appdata, "npm", "node_modules", "@opencode", "cli", "bin", f"{name}.exe"
                )
            )
        candidates.append(os.path.join(appdata, "npm", f"{name}.exe"))

    cmd = shutil.which(f"{name}.cmd")
    if cmd:
        candidates.append(cmd)
    if appdata:
        candidates.append(os.path.join(appdata, "npm", f"{name}.cmd"))

    for candidate in candidates:
        if not candidate:
            continue
        if candidate.lower().endswith(".ps1"):
            continue
        if os.path.exists(candidate):
            return candidate
    return None


def _error(code: str, message: str, provider: str, model: str = "unknown", retryable: bool = False) -> AgentError:
    return AgentError(
        code=code,
        message=message,
        provider=provider,
        model=model,
        retryable=retryable,
    )


# ─────────────────────────────────────────────────────────────────────────────
# GitHub Copilot Provider
# ─────────────────────────────────────────────────────────────────────────────

COPILOT_API_BASE = "https://api.githubcopilot.com"
COPILOT_DEFAULT_HEADERS = {
    "Copilot-Integration-Id": "vscode-chat",
    "Editor-Version": "vscode/1.99.0",
    "Editor-Plugin-Version": "copilot-chat/0.26.7",
    "User-Agent": "GitHubCopilotChat/0.26.7",
}

# Model used when the requested one is not entitled for this account.
COPILOT_SAFE_MODEL = "gpt-4o"

_VENDOR_PRIORITY = {
    "OpenAI": 88,
    "Anthropic": 86,
    "Google": 84,
    "xAI": 78,
    "Microsoft": 74,
    "Moonshot AI": 72,
}


class CopilotProvider(OpenAIProvider):
    """GitHub Copilot via OAuth Device Flow + session token."""

    no_key_required = True

    def __init__(self, auth_manager=None):
        self._auth_manager = auth_manager
        self._unsupported_models: set[str] = set()

    @property
    def provider_id(self) -> str:
        return "copilot"

    @property
    def provider_name(self) -> str:
        return "GitHub Copilot (sesión de GitHub)"

    # ── session ──────────────────────────────────────────────────────────────

    def has_session(self) -> bool:
        """Cheap synchronous check: is a GitHub token stored?"""
        return bool(self._auth_manager and self._auth_manager.get_saved_copilot_token())

    async def _get_session_token(self) -> Optional[str]:
        if self._auth_manager is None:
            return None
        return await self._auth_manager.refresh_copilot_session_if_needed()

    @staticmethod
    def _strip_images(messages: List[ChatMessage]) -> Tuple[List[ChatMessage], bool]:
        """Copilot's chat/completions endpoint does not accept image inputs.

        Dropping the bytes keeps the conversation working; the model is told
        that an image was present but could not be transmitted.
        """
        had_images = False
        result: List[ChatMessage] = []
        for message in messages:
            if getattr(message, "image_bytes", None):
                had_images = True
                new_message = ChatMessage(
                    role=message.role,
                    content=(
                        (message.content or "")
                        + "\n\n[Se adjuntó una imagen, pero GitHub Copilot no admite "
                          "entrada de imágenes en este endpoint; se omite.]"
                    ).strip(),
                    tool_call_id=message.tool_call_id,
                    tool_name=message.tool_name,
                    tool_calls=message.tool_calls,
                )
                result.append(new_message)
            else:
                result.append(message)
        return result, had_images

    def _resolve_model(self, model: str) -> str:
        if model in ("copilot-auto", "auto", "", None):
            return COPILOT_SAFE_MODEL
        return model

    def _client(self, api_key: str, base_url: str | None = None, default_headers=None):
        return super()._client(
            api_key=api_key,
            base_url=base_url or COPILOT_API_BASE,
            default_headers=COPILOT_DEFAULT_HEADERS,
        )

    @staticmethod
    def _is_unsupported_model_error(exc: Exception) -> bool:
        text = str(exc).lower()
        return "model_not_supported" in text or "requested model is not supported" in text

    def _fallback_model_for(self, requested: str) -> Optional[str]:
        if requested == COPILOT_SAFE_MODEL:
            return None
        return COPILOT_SAFE_MODEL

    async def _token_or_raise(self, model: str) -> str:
        token = await self._get_session_token()
        if token:
            return token
        err = getattr(self._auth_manager, "copilot_last_error", None) or {}
        raise _error(
            "AUTH_ERROR",
            err.get("message")
            or "No hay una sesión de GitHub Copilot activa. Conecta tu cuenta en Ajustes → IA.",
            self.provider_id,
            model,
        )

    # ── chat ─────────────────────────────────────────────────────────────────

    async def chat(self, messages: List[ChatMessage], model: str, **kwargs) -> ChatResponse:
        token = await self._token_or_raise(model)
        resolved = self._resolve_model(model)
        messages, _ = self._strip_images(messages)
        try:
            call_kwargs = {**kwargs, "api_key": token, "base_url": COPILOT_API_BASE}
            return await super().chat(messages=messages, model=resolved, **call_kwargs)
        except Exception as exc:
            fallback = (
                self._fallback_model_for(resolved)
                if self._is_unsupported_model_error(exc)
                else None
            )
            if not fallback:
                raise
            logger.warning(
                "Copilot model %s is not entitled for this account; retrying with %s.",
                resolved, fallback,
            )
            if self._auth_manager:
                self._auth_manager.mark_copilot_model_unsupported(resolved)
            self._unsupported_models.add(resolved)
            call_kwargs = {**kwargs, "api_key": token, "base_url": COPILOT_API_BASE}
            response = await super().chat(messages=messages, model=fallback, **call_kwargs)
            response.model = fallback
            return response

    async def stream(self, messages: List[ChatMessage], model: str, **kwargs) -> AsyncIterator[StreamChunk]:
        token = await self._token_or_raise(model)
        resolved = self._resolve_model(model)
        messages, _ = self._strip_images(messages)
        try:
            call_kwargs = {**kwargs, "api_key": token, "base_url": COPILOT_API_BASE}
            async for chunk in super().stream(messages=messages, model=resolved, **call_kwargs):
                yield chunk
        except Exception as exc:
            fallback = (
                self._fallback_model_for(resolved)
                if self._is_unsupported_model_error(exc)
                else None
            )
            if not fallback:
                raise
            logger.warning("Copilot stream model %s unsupported; retrying with %s.", resolved, fallback)
            if self._auth_manager:
                self._auth_manager.mark_copilot_model_unsupported(resolved)
            self._unsupported_models.add(resolved)
            call_kwargs = {**kwargs, "api_key": token, "base_url": COPILOT_API_BASE}
            async for chunk in super().stream(messages=messages, model=fallback, **call_kwargs):
                yield chunk

    async def tool_call(self, messages: List[ChatMessage], tools: List, model: str, **kwargs) -> ToolCallResponse:
        token = await self._token_or_raise(model)
        resolved = self._resolve_model(model)
        messages, _ = self._strip_images(messages)
        try:
            call_kwargs = {**kwargs, "api_key": token, "base_url": COPILOT_API_BASE}
            return await super().tool_call(messages=messages, tools=tools, model=resolved, **call_kwargs)
        except Exception as exc:
            fallback = (
                self._fallback_model_for(resolved)
                if self._is_unsupported_model_error(exc)
                else None
            )
            if not fallback:
                raise
            if self._auth_manager:
                self._auth_manager.mark_copilot_model_unsupported(resolved)
            self._unsupported_models.add(resolved)
            call_kwargs = {**kwargs, "api_key": token, "base_url": COPILOT_API_BASE}
            response = await super().tool_call(messages=messages, tools=tools, model=fallback, **call_kwargs)
            response.model = fallback
            return response

    async def stream_tool_call(self, messages: List[ChatMessage], tools: List, model: str, **kwargs) -> ToolCallResponse:
        token = await self._token_or_raise(model)
        resolved = self._resolve_model(model)
        messages, _ = self._strip_images(messages)
        try:
            call_kwargs = {**kwargs, "api_key": token, "base_url": COPILOT_API_BASE}
            return await super().stream_tool_call(messages=messages, tools=tools, model=resolved, **call_kwargs)
        except Exception as exc:
            fallback = (
                self._fallback_model_for(resolved)
                if self._is_unsupported_model_error(exc)
                else None
            )
            if not fallback:
                raise
            if self._auth_manager:
                self._auth_manager.mark_copilot_model_unsupported(resolved)
            self._unsupported_models.add(resolved)
            call_kwargs = {**kwargs, "api_key": token, "base_url": COPILOT_API_BASE}
            response = await super().stream_tool_call(messages=messages, tools=tools, model=fallback, **call_kwargs)
            response.model = fallback
            return response

    async def structured_output(self, messages: List[ChatMessage], schema: dict, model: str, **kwargs) -> dict:
        token = await self._token_or_raise(model)
        messages, _ = self._strip_images(messages)
        call_kwargs = {**kwargs, "api_key": token, "base_url": COPILOT_API_BASE}
        return await super().structured_output(
            messages=messages, schema=schema, model=self._resolve_model(model), **call_kwargs
        )

    # ── catalog ──────────────────────────────────────────────────────────────

    async def _catalog(self) -> List[Dict[str, Any]]:
        if self._auth_manager and hasattr(self._auth_manager, "get_copilot_models"):
            return await self._auth_manager.get_copilot_models()
        return []

    def get_available_models(self) -> List[ModelDefinition]:
        """Return the models this Copilot account can actually use.

        The catalog is fetched from the Copilot API and cached by the auth
        manager. Hardcoding model ids used to advertise models that do not exist
        (or that the plan does not include), which then failed at request time.
        """
        # Synchronous API: use the cached catalog when available.
        catalog = []
        if self._auth_manager is not None:
            catalog = list(getattr(self._auth_manager, "_copilot_models_cache", []) or [])
        if not catalog:
            catalog = [
                {"id": "gpt-4o", "name": "GPT-4o", "context": 128000, "tools": True, "vision": True, "vendor": "OpenAI"},
                {"id": "gpt-4.1", "name": "GPT-4.1", "context": 128000, "tools": True, "vision": True, "vendor": "OpenAI"},
            ]

        models: List[ModelDefinition] = [
            ModelDefinition(
                id="copilot-auto",
                provider="copilot",
                display_name="Copilot Auto (recomendado)",
                capabilities=ModelCapabilities(
                    text=True, vision=True, tool_calling=True, streaming=True,
                    structured_output=True, coding=True, long_context=True,
                    reasoning=True, context_window=128000, cost_tier="low",
                ),
                priority=95,
            )
        ]
        seen = {"copilot-auto"}
        for item in catalog:
            model_id = item.get("id")
            if not model_id or model_id in seen or model_id in self._unsupported_models:
                continue
            seen.add(model_id)
            context = int(item.get("context") or 128000)
            models.append(
                ModelDefinition(
                    id=model_id,
                    provider="copilot",
                    display_name=f"{item.get('name') or model_id} (Copilot)",
                    capabilities=ModelCapabilities(
                        text=True,
                        vision=bool(item.get("vision")),
                        tool_calling=bool(item.get("tools", True)),
                        streaming=bool(item.get("streaming", True)),
                        structured_output=bool(item.get("structured_output")),
                        coding=True,
                        reasoning=bool(item.get("reasoning")),
                        long_context=context >= 200000,
                        context_window=context,
                        cost_tier="low",
                    ),
                    priority=_VENDOR_PRIORITY.get(item.get("vendor") or "", 70),
                )
            )
        return models

    def get_capabilities(self, model_id: str) -> ModelCapabilities:
        for model in self.get_available_models():
            if model.id == model_id:
                return model.capabilities
        return ModelCapabilities(
            text=True, vision=True, tool_calling=True, streaming=True,
            structured_output=True, coding=True, long_context=True,
            reasoning=True, context_window=128000, cost_tier="low",
        )

    async def validate_key(self, api_key: str) -> KeyHealth:
        """Validate the stored session against the Copilot API."""
        token = api_key or await self._get_session_token()
        if not token:
            return KeyHealth.UNCONFIGURED
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.get(
                    f"{COPILOT_API_BASE}/models",
                    headers={"Authorization": f"Bearer {token}", **COPILOT_DEFAULT_HEADERS},
                )
                if resp.status_code == 200:
                    return KeyHealth.HEALTHY
                if resp.status_code in (401, 403):
                    return KeyHealth.AUTH_ERROR
                if resp.status_code == 429:
                    return KeyHealth.RATE_LIMITED
                return KeyHealth.UNAVAILABLE
        except Exception as exc:
            logger.debug("Copilot validate_key error: %s", exc)
            return KeyHealth.UNAVAILABLE

    async def is_available(self) -> bool:
        if not self.has_session():
            return False
        return await self.validate_key("") == KeyHealth.HEALTHY

    def normalize_error(self, exception: Exception) -> AgentError:
        msg = str(exception)
        lower = msg.lower()
        if self._is_unsupported_model_error(exception):
            return _error(
                "INVALID_REQUEST",
                "Tu plan de GitHub Copilot no incluye el modelo seleccionado. "
                "Helix probará automáticamente con GPT-4o; si el problema continúa, "
                "elige otro modelo en el selector.",
                self.provider_id,
            )
        common_code = detect_common_error_code(msg)
        if common_code == "INVALID_REQUEST_IMAGE":
            return _error(
                "INVALID_REQUEST",
                "GitHub Copilot no admite entrada de imágenes en este endpoint. "
                "Helix omitirá las imágenes y continuará solo con texto.",
                self.provider_id,
            )
        if common_code == "AUTH_ERROR":
            return _error(
                "AUTH_ERROR",
                "La sesión de GitHub Copilot caducó o no es válida. "
                "Desconecta y vuelve a conectar tu cuenta de GitHub.",
                self.provider_id,
            )
        if "403" in lower or "forbidden" in lower:
            return _error(
                "AUTH_ERROR",
                "GitHub rechazó la petición. Comprueba que tu cuenta tiene Copilot activo "
                "y que el plan permite el modelo elegido.",
                self.provider_id,
            )
        if common_code == "RATE_LIMIT" or "429" in lower or "rate limit" in lower:
            return _error(
                "RATE_LIMIT",
                "GitHub Copilot alcanzó el límite de uso. Espera unos minutos o cambia de modelo.",
                self.provider_id,
                retryable=True,
            )
        return super().normalize_error(exception)


# ─────────────────────────────────────────────────────────────────────────────
# OpenCode Provider (local service, native API)
# ─────────────────────────────────────────────────────────────────────────────

OPENCODE_DEFAULT_BASE_URL = "http://127.0.0.1:4096/v1"
# The native agent loop (prompt + wait + message history) runs real tools, so
# it needs a much longer budget than a single text generation.
OPENCODE_AGENT_TIMEOUT = 900.0
OPENCODE_AGENT_DEFAULT = "build"
_OPENCODE_NOT_OPENAI = (
    "OpenCode no expone una API compatible con OpenAI en /v1. HELIX usa el "
    "servicio oficial de OpenCode a través de `opencode api`."
)


class OpenCodeProvider(OpenAIProvider):
    """OpenCode background service (native v2 API through the CLI).

    The previous implementation assumed ``http://127.0.0.1:4096/v1`` was an
    OpenAI-compatible endpoint. It is not: that URL serves the OpenCode web app,
    so every request failed. This provider talks to the real service instead.
    """

    no_key_required = True
    requires_local_server = True
    supports_tool_calling = False

    def __init__(self, base_url: str = OPENCODE_DEFAULT_BASE_URL):
        # ``base_url`` is kept for backwards compatibility with the settings UI.
        self.base_url = os.environ.get("OPENCODE_API_URL", base_url).rstrip("/")
        self.available = False
        self._service_info: Optional[Dict[str, Any]] = None
        self._models_cache: List[Dict[str, Any]] = []
        self._models_cached_at: float = 0.0

    @property
    def provider_id(self) -> str:
        return "opencode"

    @property
    def provider_name(self) -> str:
        return "OpenCode (servicio local)"

    # ── CLI plumbing ─────────────────────────────────────────────────────────

    @staticmethod
    def _binary() -> Optional[str]:
        return resolve_cli("opencode")

    def _run_api_sync(
        self,
        method: str,
        path: str,
        data: Optional[dict] = None,
        timeout: float = 60.0,
        allow_empty: bool = False,
        params: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        binary = self._binary()
        if not binary:
            raise _error(
                "UNAVAILABLE",
                "OpenCode no está instalado. Instálalo con: npm install -g opencode-ai",
                self.provider_id,
            )
        args = [binary, "api", method, path]
        for key, value in (params or {}).items():
            args += ["--param", f"{key}={value}"]
        if data is not None:
            args += ["-d", json.dumps(data)]
        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=_no_window_flags(),
            )
        except subprocess.TimeoutExpired:
            raise _error(
                "TIMEOUT",
                "El servicio de OpenCode no respondió a tiempo. Comprueba que está activo.",
                self.provider_id,
                retryable=True,
            )
        except Exception as exc:
            raise _error(
                "UNAVAILABLE",
                f"No se pudo ejecutar el CLI de OpenCode: {exc}",
                self.provider_id,
            )

        raw = (proc.stdout or "").strip()
        payload: Optional[dict] = None
        if raw.startswith("{") or raw.startswith("["):
            try:
                parsed = json.loads(raw)
                payload = parsed if isinstance(parsed, dict) else {"data": parsed}
            except Exception:
                payload = None

        if payload is None:
            # Several routes answer 204 No Content (wait, delete, interrupt).
            if allow_empty and proc.returncode == 0:
                return {}
            detail = (proc.stderr or raw or "").strip().splitlines()
            detail_text = detail[-1] if detail else f"código de salida {proc.returncode}"
            raise _error(
                "UNAVAILABLE",
                f"OpenCode no devolvió una respuesta válida ({detail_text}). "
                "Comprueba que el servicio está activo con `opencode service status`.",
                self.provider_id,
            )

        if proc.returncode != 0 and "_tag" not in payload and "error" not in payload:
            raise self._error_from_payload(payload)
        return payload

    def _error_from_payload(self, payload: Dict[str, Any]) -> AgentError:
        tag = str(payload.get("_tag") or payload.get("error") or "OpenCodeError")
        message = str(payload.get("message") or payload.get("reason") or tag)
        status = payload.get("status")
        if tag in ("UnauthorizedError",) or status == 401:
            return _error(
                "AUTH_ERROR",
                "OpenCode no autorizó la petición. Inicia sesión en OpenCode y vuelve a intentarlo.",
                self.provider_id,
            )
        common_code = detect_common_error_code(message)
        if common_code == "INVALID_REQUEST_IMAGE":
            return _error(
                "INVALID_REQUEST",
                "OpenCode no admite entrada de imágenes con este modelo. "
                "Helix omitirá las imágenes y continuará solo con texto.",
                self.provider_id,
            )
        if common_code == "RATE_LIMIT":
            return _error("RATE_LIMIT", message, self.provider_id, retryable=True)
        if common_code == "AUTH_ERROR":
            return _error(
                "AUTH_ERROR",
                "OpenCode no autorizó la petición. Inicia sesión en OpenCode y vuelve a intentarlo.",
                self.provider_id,
            )
        if tag in ("ProviderRequestError",) and payload.get("reason") == "rate_limit":
            retry = payload.get("retryAfterMs")
            wait = f" Espera ~{max(1, int(retry / 1000))}s." if isinstance(retry, (int, float)) else ""
            return _error("RATE_LIMIT", f"{message}{wait}", self.provider_id, retryable=True)
        if tag in ("ModelNotFoundError", "ProviderNotFoundError"):
            return _error(
                "INVALID_REQUEST",
                f"OpenCode no reconoce el modelo o proveedor solicitado: {message}",
                self.provider_id,
            )
        if tag in ("InvalidRequestError", "PayloadError", "QueryError"):
            return _error("INVALID_REQUEST", message, self.provider_id)
        if tag in ("ServiceUnavailableError",):
            return _error("UNAVAILABLE", message, self.provider_id, retryable=True)
        return _error("UNKNOWN", f"OpenCode devolvió un error: {message}", self.provider_id)

    async def _api(
        self,
        method: str,
        path: str,
        data: Optional[dict] = None,
        timeout: float = 60.0,
        allow_empty: bool = False,
        params: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        return await asyncio.to_thread(
            self._run_api_sync, method, path, data, timeout, allow_empty, params
        )

    async def ensure_service(self, start: bool = True) -> Optional[Dict[str, Any]]:
        """Return service info, starting the background service when needed."""
        try:
            info = await self._api("GET", "/api/info", timeout=15)
            self._service_info = info
            urls = info.get("urls") or []
            if urls:
                self.base_url = urls[0]
            self.available = True
            return info
        except Exception:
            self.available = False
            if not start:
                return None

        binary = self._binary()
        if not binary:
            return None
        try:
            await asyncio.to_thread(
                subprocess.run,
                [binary, "service", "start"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
                creationflags=_no_window_flags(),
            )
        except Exception as exc:
            logger.debug("opencode service start failed: %s", exc)
            return None

        for _ in range(6):
            await asyncio.sleep(0.8)
            try:
                info = await self._api("GET", "/api/info", timeout=10)
                self._service_info = info
                urls = info.get("urls") or []
                if urls:
                    self.base_url = urls[0]
                self.available = True
                return info
            except Exception:
                continue
        self.available = False
        return None

    async def stop_service(self) -> Dict[str, Any]:
        """Stop the background OpenCode service through its own CLI."""
        binary = self._binary()
        if not binary:
            return {"ok": False, "error": "OpenCode no está instalado."}
        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                [binary, "service", "stop"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
                creationflags=_no_window_flags(),
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        self.available = False
        return {
            "ok": proc.returncode == 0,
            "output": (proc.stdout or proc.stderr or "").strip()[:300],
        }

    # ── session / catalog ────────────────────────────────────────────────────

    async def list_credentials(self) -> List[Dict[str, Any]]:
        """Return stored integrations without their secret values."""
        try:
            payload = await self._api("GET", "/api/credential", timeout=20)
        except Exception:
            return []
        entries = []
        for item in payload.get("data", []) or []:
            if not isinstance(item, dict):
                continue
            entries.append(
                {
                    "id": item.get("id"),
                    "integration": item.get("integrationID"),
                    "label": item.get("label"),
                    "active": bool(item.get("active")),
                }
            )
        return entries

    async def list_models(self, force: bool = False) -> List[Dict[str, Any]]:
        import time

        now = time.time()
        if not force and self._models_cache and now - self._models_cached_at < 300:
            return self._models_cache
        try:
            payload = await self._api("GET", "/api/model", timeout=30)
        except Exception:
            return []
        models = [
            item
            for item in payload.get("data", []) or []
            if isinstance(item, dict) and item.get("type", "chat") == "chat" and item.get("enabled", True)
        ]
        self._models_cache = models
        self._models_cached_at = now
        self.available = bool(models)
        return models

    async def status(self) -> Dict[str, Any]:
        info = await self.ensure_service(start=False)
        if not info:
            self.available = False
            return {
                "provider_id": self.provider_id,
                "state": "disconnected",
                "running": False,
                "detail": "El servicio de OpenCode no está activo.",
                "hint": "Pulsa «Iniciar servicio» o ejecuta `opencode service start`.",
            }
        credentials = await self.list_credentials()
        models = await self.list_models()
        self.available = bool(models)
        return {
            "provider_id": self.provider_id,
            "state": "connected" if credentials or models else "disconnected",
            "running": True,
            "url": self.base_url,
            "version": info.get("version"),
            "models_count": len(models),
            "credentials": credentials,
            "accounts": [
                {"integration": c.get("integration"), "label": c.get("label")}
                for c in credentials
            ],
            "detail": (
                f"Servicio activo · {len(models)} modelos"
                + (f" · {len(credentials)} cuenta(s) conectada(s)" if credentials else "")
            ),
            "hint": "" if credentials else (
                "OpenCode funciona sin cuenta con sus modelos gratuitos; "
                "conecta un proveedor para usar tus modelos de pago."
            ),
        }

    async def create_pairing_link(self) -> Dict[str, Any]:
        """Create a fresh single-use pairing link (valid ~5 minutes)."""
        info = await self.ensure_service(start=True)
        if not info:
            raise _error(
                "UNAVAILABLE",
                "El servicio de OpenCode no está activo. Inícialo y vuelve a intentarlo.",
                self.provider_id,
            )
        payload = await self._api("POST", "/api/pair", timeout=20)
        code = payload.get("code")
        if not code:
            raise _error(
                "UNKNOWN",
                "OpenCode no devolvió un código de emparejamiento.",
                self.provider_id,
            )
        urls = info.get("urls") or []
        base = (urls[0] if urls else self.base_url).rstrip("/")
        return {
            "ok": True,
            "pairing_url": f"{base}/auth/connect/{code}",
            "expires_in": int(payload.get("expires_in") or 300),
            "single_use": True,
            "url": base,
        }

    async def sign_out(self, target: Optional[str] = None) -> Dict[str, Any]:
        """Log out of an OpenCode integration (``opencode auth logout``)."""
        binary = self._binary()
        if not binary:
            return {"ok": False, "error": "OpenCode no está instalado."}
        if not target:
            return {
                "ok": False,
                "error": "Indica qué cuenta quieres desconectar (por ejemplo: google).",
            }
        try:
            proc = await asyncio.to_thread(
                subprocess.run,
                [binary, "auth", "logout", target],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=45,
                creationflags=_no_window_flags(),
            )
            return {
                "ok": proc.returncode == 0,
                "output": (proc.stdout or proc.stderr or "").strip()[:300],
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ── native agent runtime ────────────────────────────────────────────────

    @staticmethod
    def _tool_output_text(state: Dict[str, Any], limit: int = 600) -> str:
        chunks: List[str] = []
        for item in state.get("content") or []:
            if isinstance(item, dict) and item.get("type") == "text":
                chunks.append(str(item.get("text") or ""))
        text = "\n".join(part for part in chunks if part).strip()
        if len(text) > limit:
            text = text[:limit].rstrip() + "…"
        return text

    @classmethod
    def extract_agent_turn(cls, messages: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Summarize one OpenCode agent loop: final text, tool trace, usage."""
        tool_calls: List[Dict[str, Any]] = []
        assistant_texts: List[str] = []
        last_text = ""
        outcome: Optional[str] = None
        failure: Optional[Dict[str, Any]] = None
        usage = {"input": 0, "output": 0, "reasoning": 0}

        for message in messages:
            if not isinstance(message, dict):
                continue
            msg_type = message.get("type")
            if msg_type == "idle":
                outcome = message.get("outcome") or outcome
                if isinstance(message.get("error"), dict):
                    failure = message["error"]
                continue
            if msg_type != "assistant":
                continue
            tokens = message.get("tokens") or {}
            for key in usage:
                usage[key] += int(tokens.get(key) or 0)
            current_text: List[str] = []
            for item in message.get("content") or []:
                if not isinstance(item, dict):
                    continue
                item_type = item.get("type")
                if item_type == "text":
                    text = str(item.get("text") or "").strip()
                    if text:
                        current_text.append(text)
                elif item_type == "tool":
                    state = item.get("state") or {}
                    tool_calls.append(
                        {
                            "name": item.get("name") or "tool",
                            "status": state.get("status") or "unknown",
                            "input": (
                                state.get("input")
                                if isinstance(state.get("input"), dict)
                                else {}
                            ),
                            "output": cls._tool_output_text(state),
                        }
                    )
            if current_text:
                last_text = "\n".join(current_text).strip()
                assistant_texts.append(last_text)

        return {
            "text": last_text,
            "all_text": "\n\n".join(assistant_texts),
            "tool_calls": tool_calls,
            "usage": usage,
            "outcome": outcome,
            "error": failure,
        }

    async def _interrupt_session(self, session_id: str) -> None:
        try:
            await self._api(
                "POST",
                f"/api/session/{session_id}/interrupt",
                timeout=20,
                allow_empty=True,
            )
        except Exception:
            logger.debug(
                "No se pudo interrumpir la sesión de OpenCode %s", session_id, exc_info=True
            )

    async def _agent_messages(
        self, session_id: str, max_pages: int = 5
    ) -> List[Dict[str, Any]]:
        """Read a whole agent turn, following the pagination cursor."""
        messages: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        for _ in range(max_pages):
            params = {"limit": "200"}
            if cursor:
                params["cursor"] = cursor
            else:
                params["order"] = "asc"
            payload = await self._api(
                "GET",
                f"/api/session/{session_id}/message",
                timeout=60,
                params=params,
            )
            if "_tag" in payload or "error" in payload:
                raise self._error_from_payload(payload)
            messages.extend(payload.get("data") or [])
            cursor = (payload.get("cursor") or {}).get("next")
            if not cursor:
                break
        return messages

    async def run_agent(
        self,
        prompt: str,
        model: str,
        *,
        agent: Optional[str] = None,
        title: str = "HELIX",
        timeout: float = OPENCODE_AGENT_TIMEOUT,
        keep_session: bool = False,
    ) -> Dict[str, Any]:
        """Run OpenCode's native agent loop (tools and subagents) for one task.

        ``chat`` only performs one text generation. This follows the same path
        as ``opencode run``: a real session receives a prompt, the OpenCode
        agent executes its own tools, and the final answer plus the tool trace
        are returned. HELIX uses it to delegate complete tasks to OpenCode.
        """
        if not (prompt or "").strip():
            raise _error(
                "INVALID_REQUEST",
                "No hay ninguna tarea para enviar a OpenCode.",
                self.provider_id,
                model,
            )

        info = await self.ensure_service(start=True)
        if not info:
            raise _error(
                "UNAVAILABLE",
                "El servicio de OpenCode no está activo. Ábrelo o ejecuta "
                "`opencode service start`.",
                self.provider_id,
                model,
            )

        session_payload = await self._api(
            "POST",
            "/api/session",
            {"title": title, "model": self._split_model(model)},
            timeout=30,
        )
        if "_tag" in session_payload or "error" in session_payload:
            raise self._error_from_payload(session_payload)
        session_id = (session_payload.get("data") or {}).get("id")
        if not session_id:
            raise _error(
                "UNKNOWN",
                "OpenCode no devolvió una sesión válida.",
                self.provider_id,
                model,
            )

        try:
            if agent:
                switched = await self._api(
                    "POST",
                    f"/api/session/{session_id}/agent",
                    {"agent": agent},
                    timeout=20,
                    allow_empty=True,
                )
                if "_tag" in switched or "error" in switched:
                    logger.debug(
                        "OpenCode no pudo cambiar al agente %s; se usa el agente por defecto",
                        agent,
                    )

            admitted = await self._api(
                "POST",
                f"/api/session/{session_id}/prompt",
                {"text": prompt},
                timeout=60,
            )
            if "_tag" in admitted or "error" in admitted:
                raise self._error_from_payload(admitted)

            try:
                await self._api(
                    "POST",
                    f"/api/experimental/session/{session_id}/wait",
                    timeout=timeout,
                    allow_empty=True,
                )
            except AgentError as exc:
                if getattr(exc, "code", "") == "TIMEOUT":
                    await self._interrupt_session(session_id)
                raise

            history = await self._agent_messages(session_id)
            turn = self.extract_agent_turn(history)
            if turn["error"] and turn["outcome"] in {"failed", "interrupted"}:
                detail = turn["error"]
                message = str(detail.get("message") or detail.get("type") or "error")
                code = detect_common_error_code(message) or "UNKNOWN"
                raise _error(
                    code,
                    f"OpenCode falló al ejecutar la tarea: {message}",
                    self.provider_id,
                    model,
                )

            text = turn["text"] or turn["all_text"]
            if not text:
                raise _error(
                    "UNKNOWN",
                    "OpenCode terminó la tarea sin devolver una respuesta de texto.",
                    self.provider_id,
                    model,
                )

            usage = turn["usage"]
            return {
                "ok": True,
                "text": text,
                "session_id": session_id,
                "model": model,
                "agent": agent or OPENCODE_AGENT_DEFAULT,
                "tool_calls": turn["tool_calls"],
                "steps": len(turn["tool_calls"]),
                "usage": {
                    "input": usage["input"],
                    "output": usage["output"],
                    "reasoning": usage["reasoning"],
                    "total": usage["input"] + usage["output"],
                },
                "outcome": turn["outcome"],
            }
        finally:
            if not keep_session:
                try:
                    await self._api(
                        "DELETE",
                        f"/api/session/{session_id}",
                        timeout=20,
                        allow_empty=True,
                    )
                except Exception:
                    logger.debug(
                        "No se pudo eliminar la sesión de OpenCode %s",
                        session_id,
                        exc_info=True,
                    )

    # ── generation ───────────────────────────────────────────────────────────

    @staticmethod
    def _split_model(model: str) -> Dict[str, str]:
        if "/" in model:
            provider_id, model_id = model.split("/", 1)
            return {"id": model_id, "providerID": provider_id}
        return {"id": model, "providerID": "opencode"}

    @staticmethod
    def _flatten(messages: List[ChatMessage]) -> str:
        parts: List[str] = []
        for message in messages:
            role = (message.role or "user").lower()
            content = (message.content or "").strip()
            if not content:
                continue
            if role == "system":
                parts.append(f"[Instrucciones del sistema]\n{content}")
            elif role == "assistant":
                parts.append(f"[Asistente]\n{content}")
            elif role == "tool":
                parts.append(f"[Resultado de herramienta]\n{content}")
            else:
                parts.append(content)
        return "\n\n".join(parts)

    @staticmethod
    def _strip_images(messages: List[ChatMessage]) -> Tuple[List[ChatMessage], bool]:
        """OpenCode's generate endpoint is text-only.

        Dropping the bytes keeps the conversation working; the model is told
        that an image was present but could not be transmitted.
        """
        had_images = False
        result: List[ChatMessage] = []
        for message in messages:
            if getattr(message, "image_bytes", None):
                had_images = True
                new_message = ChatMessage(
                    role=message.role,
                    content=(
                        (message.content or "")
                        + "\n\n[Se adjuntó una imagen, pero OpenCode solo admite "
                          "entrada de texto en este endpoint; se omite.]"
                    ).strip(),
                    tool_call_id=message.tool_call_id,
                    tool_name=message.tool_name,
                    tool_calls=message.tool_calls,
                )
                result.append(new_message)
            else:
                result.append(message)
        return result, had_images

    async def chat(self, messages: List[ChatMessage], model: str, **kwargs) -> ChatResponse:
        messages, had_images = self._strip_images(messages)
        prompt = self._flatten(messages)
        if had_images:
            prompt = (
                prompt
                + "\n\n[Se adjuntó una imagen, pero OpenCode solo admite entrada de texto "
                  "en este endpoint; se omite.]"
            )
        if not prompt.strip():
            raise _error("INVALID_REQUEST", "No hay contenido para enviar a OpenCode.", self.provider_id, model)

        await self.ensure_service(start=True)
        # The experimental /generate/text endpoint applies a stricter "free usage"
        # limit to free OpenCode models. Going through a real session (the same
        # path `opencode run` uses) keeps those models usable.
        session_payload = await self._api(
            "POST",
            "/api/session",
            {"title": "HELIX", "model": self._split_model(model)},
            timeout=30,
        )
        if "_tag" in session_payload or "error" in session_payload:
            raise self._error_from_payload(session_payload)
        session = session_payload.get("data") or {}
        session_id = session.get("id")
        if not session_id:
            raise _error(
                "UNKNOWN",
                "OpenCode no devolvió una sesión válida.",
                self.provider_id,
                model,
            )

        payload = await self._api(
            "POST",
            f"/api/session/{session_id}/generate",
            {"prompt": prompt},
            timeout=80,
        )
        if "_tag" in payload or "error" in payload:
            raise self._error_from_payload(payload)
        data = payload.get("data") or {}
        text = data.get("text")
        if text is None:
            raise _error(
                "UNKNOWN",
                "OpenCode no devolvió texto en la respuesta.",
                self.provider_id,
                model,
            )
        tokens = data.get("tokens") or {}
        usage = Usage(
            prompt_tokens=int(tokens.get("input") or 0),
            completion_tokens=int(tokens.get("output") or 0),
            total_tokens=int((tokens.get("input") or 0) + (tokens.get("output") or 0)),
        )
        return ChatResponse(
            content=text,
            model=model,
            provider=self.provider_id,
            usage=usage,
            finish_reason="stop",
        )

    async def stream(self, messages: List[ChatMessage], model: str, **kwargs) -> AsyncIterator[StreamChunk]:
        response = await self.chat(messages, model, **kwargs)
        if response.content:
            yield StreamChunk(delta=response.content, done=False, model=model, provider=self.provider_id)
        yield StreamChunk(delta="", done=True, model=model, provider=self.provider_id)

    async def tool_call(self, messages: List[ChatMessage], tools: List, model: str, **kwargs) -> ToolCallResponse:
        raise _error(
            "UNSUPPORTED",
            "OpenCode no puede invocar las herramientas de HELIX una por una: su "
            "runtime ejecuta sus propias herramientas. Usa la herramienta "
            "opencode_delegate para delegarle una tarea completa.",
            self.provider_id,
            model,
        )

    async def stream_tool_call(self, messages: List[ChatMessage], tools: List, model: str, **kwargs) -> ToolCallResponse:
        return await self.tool_call(messages, tools, model, **kwargs)

    async def structured_output(self, messages: List[ChatMessage], schema: dict, model: str, **kwargs) -> dict:
        prompt = (
            self._flatten(messages)
            + "\n\nResponde únicamente con JSON válido que cumpla este esquema:\n"
            + json.dumps(schema)
        )
        response = await self.chat([ChatMessage(role="user", content=prompt)], model)
        text = response.content.strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
        return json.loads(text)

    # ── models ───────────────────────────────────────────────────────────────

    def get_available_models(self) -> List[ModelDefinition]:
        models: List[ModelDefinition] = []
        for item in self._models_cache:
            provider_id = item.get("providerID") or "opencode"
            model_id = item.get("modelID") or item.get("id")
            if not model_id:
                continue
            caps = item.get("capabilities") or {}
            limits = item.get("limit") or {}
            models.append(
                ModelDefinition(
                    id=f"{provider_id}/{model_id}",
                    provider="opencode",
                    display_name=f"{item.get('name') or model_id} (OpenCode)",
                    capabilities=ModelCapabilities(
                        text=True,
                        vision="image" in (caps.get("input") or []),
                        tool_calling=False,  # one-shot generation has no tool loop
                        streaming=False,
                        coding=True,
                        reasoning=True,
                        long_context=int(limits.get("context") or 128000) >= 200000,
                        context_window=int(limits.get("context") or 128000),
                        cost_tier="low",
                    ),
                    priority=60,
                )
            )
        return models

    def get_capabilities(self, model_id: str) -> ModelCapabilities:
        for model in self.get_available_models():
            if model.id == model_id:
                return model.capabilities
        return ModelCapabilities(text=True, coding=True, cost_tier="low")

    async def validate_key(self, api_key: str) -> KeyHealth:
        return KeyHealth.HEALTHY if await self.is_available() else KeyHealth.UNAVAILABLE

    async def is_available(self) -> bool:
        info = await self.ensure_service(start=False)
        if not info:
            self.available = False
            return False
        models = await self.list_models()
        self.available = bool(models)
        return self.available

    def normalize_error(self, exception: Exception) -> AgentError:
        if isinstance(exception, AgentError):
            return exception
        return _error("UNKNOWN", str(exception), self.provider_id, retryable=True)


# ─────────────────────────────────────────────────────────────────────────────
# Claude Code Provider (local OpenAI-compatible bridge)
# ─────────────────────────────────────────────────────────────────────────────

CLAUDE_CODE_DEFAULT_BASE_URL = "http://127.0.0.1:3100/v1"


class ClaudeCodeProvider(OpenAIProvider):
    """Claude Code CLI server (OpenAI-compatible API).

    Claude Code itself does not expose an HTTP API. HELIX only uses it when the
    user runs an OpenAI-compatible bridge and points ``CLAUDE_CODE_API_URL`` at
    it. Otherwise the provider reports the real state instead of pretending a
    server is running.
    """

    no_key_required = True
    requires_local_server = True

    def __init__(self, base_url: str = CLAUDE_CODE_DEFAULT_BASE_URL):
        self.base_url = os.environ.get("CLAUDE_CODE_API_URL", base_url).rstrip("/")
        self._bridge_configured = bool(os.environ.get("CLAUDE_CODE_API_URL"))
        self.available = False

    @property
    def provider_id(self) -> str:
        return "claude_code"

    @property
    def provider_name(self) -> str:
        return "Claude Code (puente local)"

    def _client(self, api_key: str, base_url: str | None = None, default_headers=None):
        return super()._client(api_key="claude-code", base_url=base_url or self.base_url)

    async def chat(self, messages, model: str, **kwargs) -> ChatResponse:
        return await super().chat(messages=messages, model=model, api_key="claude-code", base_url=self.base_url, **kwargs)

    async def stream(self, messages, model: str, **kwargs) -> AsyncIterator[StreamChunk]:
        async for chunk in super().stream(messages=messages, model=model, api_key="claude-code", base_url=self.base_url, **kwargs):
            yield chunk

    async def tool_call(self, messages, tools, model: str, **kwargs) -> ToolCallResponse:
        return await super().tool_call(messages=messages, tools=tools, model=model, api_key="claude-code", base_url=self.base_url, **kwargs)

    async def stream_tool_call(self, messages, tools, model: str, **kwargs) -> ToolCallResponse:
        call_kwargs = {**kwargs, "api_key": "claude-code", "base_url": self.base_url}
        return await super().stream_tool_call(messages=messages, tools=tools, model=model, **call_kwargs)

    async def structured_output(self, messages, schema: dict, model: str, **kwargs) -> dict:
        call_kwargs = {**kwargs, "api_key": "claude-code", "base_url": self.base_url}
        return await super().structured_output(messages=messages, schema=schema, model=model, **call_kwargs)

    def get_available_models(self) -> List[ModelDefinition]:
        return [
            ModelDefinition(
                id="claude-3-7-sonnet-20250219",
                provider="claude_code",
                display_name="Claude 3.7 Sonnet (Claude Code)",
                capabilities=ModelCapabilities(
                    text=True, vision=True, tool_calling=True, streaming=True,
                    coding=True, reasoning=True, long_context=True, context_window=200000, cost_tier="low",
                ),
                priority=75,
            ),
            ModelDefinition(
                id="claude-3-5-sonnet-20241022",
                provider="claude_code",
                display_name="Claude 3.5 Sonnet (Claude Code)",
                capabilities=ModelCapabilities(
                    text=True, vision=True, tool_calling=True, streaming=True,
                    coding=True, reasoning=True, long_context=True, context_window=200000, cost_tier="low",
                ),
                priority=74,
            ),
            ModelDefinition(
                id="claude-3-5-haiku-20241022",
                provider="claude_code",
                display_name="Claude 3.5 Haiku (Claude Code)",
                capabilities=ModelCapabilities(
                    text=True, tool_calling=True, streaming=True, low_latency=True,
                    context_window=200000, cost_tier="low",
                ),
                priority=66,
            ),
            ModelDefinition(
                id="claude-3-opus-20240229",
                provider="claude_code",
                display_name="Claude 3 Opus (Claude Code)",
                capabilities=ModelCapabilities(
                    text=True, vision=True, tool_calling=True, streaming=True,
                    coding=True, reasoning=True, long_context=True, context_window=200000, cost_tier="low",
                ),
                priority=70,
            ),
        ]

    def get_capabilities(self, model_id: str) -> ModelCapabilities:
        for m in self.get_available_models():
            if m.id == model_id:
                return m.capabilities
        return ModelCapabilities(text=True, tool_calling=True, streaming=True, cost_tier="low")

    async def validate_key(self, api_key: str) -> KeyHealth:
        return KeyHealth.HEALTHY if await self.is_available() else KeyHealth.UNAVAILABLE

    @staticmethod
    def _credentials_present() -> bool:
        home = os.path.expanduser("~")
        if os.path.exists(os.path.join(home, ".claude", ".credentials.json")):
            return True
        config = os.path.join(home, ".claude.json")
        if not os.path.exists(config):
            return False
        try:
            with open(config, encoding="utf-8") as handle:
                data = json.load(handle)
            return bool(data.get("oauthAccount") or data.get("hasCompletedOnboarding"))
        except Exception:
            return False

    async def status(self) -> Dict[str, Any]:
        running = await self.is_available()
        cli = resolve_cli("claude") is not None
        creds = self._credentials_present()
        if running:
            return {
                "provider_id": self.provider_id,
                "state": "connected",
                "running": True,
                "url": self.base_url,
                "detail": "Puente OpenAI-compatible de Claude Code activo.",
                "hint": "",
            }
        if cli and creds:
            return {
                "provider_id": self.provider_id,
                "state": "unsupported",
                "running": False,
                "cli_installed": True,
                "credentials": True,
                "detail": "Claude Code está instalado y con sesión, pero no expone una API HTTP.",
                "hint": (
                    "HELIX necesita un puente local OpenAI-compatible y la variable "
                    "CLAUDE_CODE_API_URL. Mientras tanto usa Copilot o Codex."
                ),
            }
        if cli:
            return {
                "provider_id": self.provider_id,
                "state": "disconnected",
                "running": False,
                "cli_installed": True,
                "credentials": False,
                "detail": "Claude Code está instalado pero no hay sesión iniciada.",
                "hint": "Ejecuta `claude` en una terminal e inicia sesión.",
            }
        return {
            "provider_id": self.provider_id,
            "state": "unsupported",
            "running": False,
            "cli_installed": False,
            "credentials": False,
            "detail": "Claude Code no está instalado y no hay puente local configurado.",
            "hint": "Instala Claude Code y configura un puente OpenAI-compatible, o usa otro proveedor.",
        }

    async def is_available(self) -> bool:
        if not self._bridge_configured and not os.environ.get("CLAUDE_CODE_API_URL"):
            # Without an explicit bridge, the default URL is not expected to exist.
            pass
        base = self.base_url.rstrip("/v1").rstrip("/")
        endpoints = [f"{base}/health", f"{self.base_url}/models"]
        async with httpx.AsyncClient(timeout=3.0) as client:
            for url in endpoints:
                try:
                    resp = await client.get(url)
                    if resp.status_code < 500:
                        # /v1/models must be JSON, not the app's HTML shell.
                        if url.endswith("/models") and "json" not in resp.headers.get("content-type", ""):
                            continue
                        self.available = True
                        return True
                except Exception:
                    continue
        self.available = False
        return False

    def normalize_error(self, exception: Exception) -> AgentError:
        if isinstance(exception, AgentError):
            return exception
        return _error(
            "UNAVAILABLE",
            "No se pudo contactar con el puente de Claude Code. Comprueba que está "
            f"activo en {self.base_url} y que CLAUDE_CODE_API_URL apunta a él.",
            self.provider_id,
            retryable=True,
        )


# ─────────────────────────────────────────────────────────────────────────────
# OpenAI Codex Provider
# ─────────────────────────────────────────────────────────────────────────────

CODEX_BASE_URL = "https://api.openai.com/v1"
CODEX_CHATGPT_RESPONSES_URL = "https://chatgpt.com/backend-api/codex/responses"
CODEX_KEYRING_SERVICE = "helix_agent"
CODEX_OAUTH_TOKEN_KEY = "codex_oauth_token"

_CODEX_FALLBACK_MODELS = ["gpt-4o", "gpt-4o-mini", "o3-mini", "o1", "gpt-4-turbo"]


def _codex_jwt(token: Optional[str]) -> Optional[dict]:
    if not token or token.count(".") != 2:
        return None
    try:
        import base64

        segment = token.split(".")[1]
        padded = segment + "=" * (-len(segment) % 4)
        return json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except Exception:
        return None


class CodexProvider(OpenAIProvider):
    """OpenAI through the official Codex session (ChatGPT plan or API key).

    ChatGPT-plan Codex tokens are **not** valid on ``api.openai.com/v1``. They
    are only accepted by the Codex responses backend, so this provider uses that
    backend for ChatGPT sessions and keeps the OpenAI-compatible path for real
    API keys.
    """

    no_key_required = True

    def __init__(self, auth_manager=None):
        self._auth_manager = auth_manager

    @property
    def provider_id(self) -> str:
        return "openai_codex"

    @property
    def provider_name(self) -> str:
        return "OpenAI (sesión de Codex)"

    def has_session(self) -> bool:
        """Cheap synchronous check without exposing or printing the token."""
        try:
            return bool(self._resolve_token())
        except Exception:
            return False

    # ── token resolution ─────────────────────────────────────────────────────

    def _manual_token(self) -> Optional[str]:
        token = os.environ.get("OPENAI_CODEX_TOKEN")
        if token:
            return token.strip()
        if self._auth_manager and hasattr(self._auth_manager, "get_saved_codex_token"):
            return self._auth_manager.get_saved_codex_token()
        return None

    def _resolve_token(self) -> Optional[str]:
        """Synchronous resolution used by availability checks."""
        manual = self._manual_token()
        if manual:
            return manual
        if self._auth_manager and hasattr(self._auth_manager, "get_codex_desktop_token"):
            token = self._auth_manager.get_codex_desktop_token()
            if token:
                return token
        api_key = os.environ.get("OPENAI_API_KEY")
        return api_key.strip() if api_key else None

    def _mode(self) -> Tuple[str, Optional[str]]:
        """Return (mode, token) where mode is ``chatgpt`` or ``apikey``."""
        manual = self._manual_token()
        if manual and manual.startswith("sk-"):
            return "apikey", manual
        if self._auth_manager and hasattr(self._auth_manager, "get_codex_auth_mode"):
            mode = self._auth_manager.get_codex_auth_mode()
            desktop = self._auth_manager.get_codex_desktop_token()
            if desktop:
                return ("apikey" if mode == "apikey" else "chatgpt"), desktop
        if manual:
            payload = _codex_jwt(manual)
            if payload and "https://api.openai.com/auth" in payload:
                return "chatgpt", manual
            return "apikey", manual
        api_key = os.environ.get("OPENAI_API_KEY")
        if api_key:
            return "apikey", api_key.strip()
        return "chatgpt", None

    async def _resolve_token_async(self) -> Optional[str]:
        mode, token = self._mode()
        if mode == "apikey":
            return token
        if self._auth_manager and hasattr(self._auth_manager, "get_codex_desktop_token_or_refresh"):
            refreshed = await self._auth_manager.get_codex_desktop_token_or_refresh()
            if refreshed:
                return refreshed
        return token

    def _client(self, api_key: str, base_url: str | None = None, default_headers=None):
        return super()._client(api_key=api_key, base_url=base_url or CODEX_BASE_URL)

    async def _require(self, model: str) -> Tuple[str, str]:
        token = await self._resolve_token_async()
        if token:
            mode, _ = self._mode()
            return mode, token
        err = getattr(self._auth_manager, "codex_last_error", None) or {}
        raise _error(
            "AUTH_ERROR",
            err.get("message")
            or "No hay una sesión de OpenAI disponible. Abre Codex e inicia sesión, "
               "o guarda un token de API en Ajustes → IA.",
            self.provider_id,
            model,
        )

    # ── ChatGPT responses backend ────────────────────────────────────────────

    @staticmethod
    def _strip_images(messages: List[ChatMessage]) -> Tuple[List[ChatMessage], bool]:
        had_images = False
        result: List[ChatMessage] = []
        for message in messages:
            if getattr(message, "image_bytes", None):
                had_images = True
                result.append(
                    ChatMessage(
                        role=message.role,
                        content=(
                            (message.content or "")
                            + "\n\n[Se adjuntó una imagen, pero este modo de Codex no admite "
                              "entrada de imágenes; se omite.]"
                        ).strip(),
                        tool_call_id=message.tool_call_id,
                        tool_name=message.tool_name,
                        tool_calls=message.tool_calls,
                    )
                )
            else:
                result.append(message)
        return result, had_images

    @staticmethod
    def _responses_input(messages: List[ChatMessage]) -> Tuple[str, List[Dict[str, Any]]]:
        instructions: List[str] = []
        items: List[Dict[str, Any]] = []
        for message in messages:
            role = (message.role or "user").lower()
            if role in ("system", "developer"):
                if message.content:
                    instructions.append(message.content)
                continue
            if role == "tool":
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": message.tool_call_id or "",
                        "output": message.content or "",
                    }
                )
                continue
            if role == "assistant":
                if message.content:
                    items.append(
                        {
                            "type": "message",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": message.content}],
                        }
                    )
                for call in message.tool_calls or []:
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": call.get("id") or "",
                            "name": call.get("name") or "",
                            "arguments": json.dumps(call.get("arguments") or {}),
                        }
                    )
                continue

            content: List[Dict[str, Any]] = []
            if message.content:
                content.append({"type": "input_text", "text": message.content})
            if message.image_bytes:
                import base64 as _b64

                content.append(
                    {
                        "type": "input_image",
                        "image_url": (
                            f"data:{message.image_mime_type};base64,"
                            + _b64.b64encode(message.image_bytes).decode("ascii")
                        ),
                    }
                )
            items.append({"type": "message", "role": "user", "content": content})
        return "\n\n".join(instructions), items

    @staticmethod
    def _codex_tool_name(name: str) -> str:
        normalized = re.sub(r"[^a-zA-Z0-9_-]", "_", name.strip())
        return normalized or "helix_tool"

    @staticmethod
    def _reasoning_payload(kwargs: Dict[str, Any]) -> Optional[Dict[str, str]]:
        """Translate HELIX reasoning kwargs to the Codex Responses payload.

        Codex expects ``reasoning: {"effort": "low"}``. ``reasoning_effort`` is
        accepted as a convenience and Spanish values are normalized so callers
        can request ``bajo`` directly.
        """
        reasoning = kwargs.get("reasoning")
        if isinstance(reasoning, dict) and reasoning:
            return {str(key): str(value) for key, value in reasoning.items()}
        effort = kwargs.get("reasoning_effort") or kwargs.get("effort")
        if not effort:
            return None
        aliases = {"bajo": "low", "medio": "medium", "alto": "high"}
        value = str(effort).strip().casefold()
        return {"effort": aliases.get(value, value)}

    @classmethod
    def _responses_tools(cls, tools: List[Dict]) -> List[Dict[str, Any]]:
        return [
            {
                "type": "function",
                "name": cls._codex_tool_name(tool["name"]),
                "description": tool.get("description") or "",
                "parameters": tool.get("parameters") or {"type": "object", "properties": {}},
                "strict": False,
            }
            for tool in tools
            if isinstance(tool.get("name"), str) and tool["name"].strip()
        ]

    async def _iter_responses_events(
        self,
        messages: List[ChatMessage],
        model: str,
        tools: Optional[List[Dict]] = None,
        reasoning: Optional[Dict[str, str]] = None,
    ) -> AsyncIterator[Dict[str, Any]]:
        """Yield ``text``/``tool_call``/``usage`` events from the Codex backend."""
        mode, token = await self._require(model)
        if mode != "chatgpt":
            raise _error(
                "INVALID_REQUEST",
                "El token guardado es una clave de API de OpenAI, no una sesión de Codex.",
                self.provider_id,
                model,
            )

        instructions, items = self._responses_input(messages)
        tool_name_map = {
            self._codex_tool_name(tool["name"]): tool["name"]
            for tool in (tools or [])
            if isinstance(tool, dict)
            and isinstance(tool.get("name"), str)
            and tool["name"].strip()
        }
        account_id = None
        if self._auth_manager and hasattr(self._auth_manager, "get_codex_account_id"):
            account_id = self._auth_manager.get_codex_account_id()

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "OpenAI-Beta": "responses=experimental",
            "originator": "codex_cli_rs",
            "User-Agent": "codex_cli_rs/0.0.0",
            "session_id": str(uuid.uuid4()),
        }
        if account_id:
            headers["chatgpt-account-id"] = account_id

        body: Dict[str, Any] = {
            "model": model,
            "instructions": instructions or "You are a helpful assistant.",
            "input": items,
            "stream": True,
            "store": False,
            "parallel_tool_calls": True,
        }
        if reasoning:
            body["reasoning"] = reasoning
        if tools:
            body["tools"] = self._responses_tools(tools)
            body["tool_choice"] = "auto"

        text_parts: List[str] = []
        tool_calls: List[Dict[str, Any]] = []
        error_detail: Optional[str] = None

        async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=20.0)) as client:
            async with client.stream("POST", CODEX_CHATGPT_RESPONSES_URL, headers=headers, json=body) as response:
                if response.status_code != 200:
                    raw = (await response.aread()).decode("utf-8", "replace")
                    raise self._codex_http_error(response.status_code, raw, model)

                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if raw == "[DONE]":
                        break
                    try:
                        event = json.loads(raw)
                    except Exception:
                        continue
                    event_type = event.get("type") or ""
                    if event_type == "response.output_text.delta":
                        delta = event.get("delta") or ""
                        if delta:
                            text_parts.append(delta)
                            yield {"type": "text", "delta": delta}
                    elif event_type == "response.output_item.done":
                        item = event.get("item") or {}
                        if item.get("type") == "function_call":
                            call = {
                                "id": item.get("call_id") or item.get("id") or str(uuid.uuid4()),
                                "name": tool_name_map.get(item.get("name"), item.get("name") or ""),
                                "arguments": item.get("arguments") or "{}",
                            }
                            tool_calls.append(call)
                            yield {"type": "tool_call", **call}
                    elif event_type == "response.completed":
                        response_obj = event.get("response") or {}
                        usage_obj = response_obj.get("usage") or {}
                        yield {
                            "type": "usage",
                            "usage": Usage(
                                prompt_tokens=int(usage_obj.get("input_tokens") or 0),
                                completion_tokens=int(usage_obj.get("output_tokens") or 0),
                                total_tokens=int(usage_obj.get("total_tokens") or 0),
                            ),
                        }
                    elif event_type in ("response.failed", "response.error", "error"):
                        err = event.get("error") or (event.get("response") or {}).get("error") or {}
                        error_detail = err.get("message") or str(err)

        if error_detail:
            raise _error("UNKNOWN", f"Codex devolvió un error: {error_detail}", self.provider_id, model)

    async def _collect_responses(
        self,
        messages: List[ChatMessage],
        model: str,
        tools: Optional[List[Dict]] = None,
        on_text_delta=None,
        reasoning: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        text_parts: List[str] = []
        tool_calls: List[Dict[str, Any]] = []
        usage = Usage(0, 0, 0)
        async for event in self._iter_responses_events(
            messages, model, tools=tools, reasoning=reasoning
        ):
            if event["type"] == "text":
                text_parts.append(event["delta"])
                if callable(on_text_delta):
                    await on_text_delta(event["delta"])
            elif event["type"] == "tool_call":
                tool_calls.append(event)
            elif event["type"] == "usage":
                usage = event["usage"]
        return {"text": "".join(text_parts), "tool_calls": tool_calls, "usage": usage}

    def _codex_http_error(self, status: int, raw: str, model: str) -> AgentError:
        detail = raw.strip()
        try:
            parsed = json.loads(raw)
            detail = (
                (parsed.get("error") or {}).get("message")
                if isinstance(parsed.get("error"), dict)
                else parsed.get("detail") or parsed.get("message") or detail
            )
        except Exception:
            pass

        if status == 401:
            return _error(
                "AUTH_ERROR",
                "La sesión de Codex caducó. Helix intentará renovarla; si falla, "
                "abre Codex Desktop e inicia sesión de nuevo.",
                self.provider_id,
                model,
            )
        if status == 403:
            return _error(
                "AUTH_ERROR",
                "OpenAI rechazó el acceso con esta cuenta. Comprueba que tu plan de "
                "ChatGPT incluye Codex.",
                self.provider_id,
                model,
            )
        if status == 429:
            return _error(
                "RATE_LIMIT",
                "Alcanzaste el límite de uso de Codex/ChatGPT. Espera un rato o usa otro proveedor.",
                self.provider_id,
                model,
                retryable=True,
            )
        if status == 400 and ("not supported" in str(detail).lower() or "model" in str(detail).lower()):
            return _error(
                "INVALID_REQUEST",
                f"El modelo «{model}» no está disponible para tu cuenta de Codex. "
                f"Detalle: {detail}",
                self.provider_id,
                model,
            )
        if status >= 500:
            return _error(
                "TEMPORARY_PROVIDER_ERROR",
                f"OpenAI no está disponible en este momento (HTTP {status}). Inténtalo más tarde.",
                self.provider_id,
                model,
                retryable=True,
            )
        return _error(
            "UNKNOWN",
            f"Codex devolvió HTTP {status}: {detail}",
            self.provider_id,
            model,
        )

    # ── public API ───────────────────────────────────────────────────────────

    async def chat(self, messages, model: str, **kwargs) -> ChatResponse:
        mode, token = await self._require(model)
        if mode == "apikey":
            call_kwargs = {**kwargs, "api_key": token, "base_url": CODEX_BASE_URL}
            return await super().chat(messages=messages, model=model, **call_kwargs)
        messages, _ = self._strip_images(messages)
        reasoning = self._reasoning_payload(kwargs)
        result = await self._collect_responses(messages, model, reasoning=reasoning)
        return ChatResponse(
            content=result["text"],
            model=model,
            provider=self.provider_id,
            usage=result["usage"],
            finish_reason="tool_calls" if result["tool_calls"] else "stop",
        )

    async def stream(self, messages, model: str, **kwargs) -> AsyncIterator[StreamChunk]:
        mode, token = await self._require(model)
        if mode == "apikey":
            call_kwargs = {**kwargs, "api_key": token, "base_url": CODEX_BASE_URL}
            async for chunk in super().stream(messages=messages, model=model, **call_kwargs):
                yield chunk
            return
        messages, _ = self._strip_images(messages)
        reasoning = self._reasoning_payload(kwargs)
        async for event in self._iter_responses_events(messages, model, reasoning=reasoning):
            if event["type"] == "text":
                yield StreamChunk(delta=event["delta"], done=False, model=model, provider=self.provider_id)
        yield StreamChunk(delta="", done=True, model=model, provider=self.provider_id)

    async def tool_call(self, messages, tools, model: str, **kwargs) -> ToolCallResponse:
        mode, token = await self._require(model)
        if mode == "apikey":
            call_kwargs = {**kwargs, "api_key": token, "base_url": CODEX_BASE_URL}
            return await super().tool_call(messages=messages, tools=tools, model=model, **call_kwargs)
        messages, _ = self._strip_images(messages)
        reasoning = self._reasoning_payload(kwargs)
        result = await self._collect_responses(messages, model, tools=tools, reasoning=reasoning)
        return ToolCallResponse(
            tool_calls=[
                ToolCall(
                    id=call["id"],
                    name=call["name"],
                    arguments=self._parse_arguments(call.get("arguments")),
                )
                for call in result["tool_calls"]
            ],
            content=result["text"],
            model=model,
            provider=self.provider_id,
        )

    async def stream_tool_call(self, messages, tools, model: str, **kwargs) -> ToolCallResponse:
        mode, token = await self._require(model)
        if mode == "apikey":
            call_kwargs = {**kwargs, "api_key": token, "base_url": CODEX_BASE_URL}
            return await super().stream_tool_call(messages=messages, tools=tools, model=model, **call_kwargs)
        on_text_delta = kwargs.get("on_text_delta")
        messages, _ = self._strip_images(messages)
        reasoning = self._reasoning_payload(kwargs)
        result = await self._collect_responses(
            messages, model, tools=tools, on_text_delta=on_text_delta, reasoning=reasoning
        )
        return ToolCallResponse(
            tool_calls=[
                ToolCall(
                    id=call["id"],
                    name=call["name"],
                    arguments=self._parse_arguments(call.get("arguments")),
                )
                for call in result["tool_calls"]
            ],
            content=result["text"],
            model=model,
            provider=self.provider_id,
        )

    @staticmethod
    def _parse_arguments(raw: Any) -> Dict[str, Any]:
        if isinstance(raw, dict):
            return raw
        try:
            return json.loads(raw or "{}")
        except Exception:
            return {}

    async def structured_output(self, messages, schema: dict, model: str, **kwargs) -> dict:
        prompt = (
            "Responde únicamente con JSON válido que cumpla este esquema:\n"
            + json.dumps(schema)
        )
        response = await self.chat(
            [*messages, ChatMessage(role="user", content=prompt)], model, **kwargs
        )
        text = response.content.strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
        return json.loads(text)

    def get_available_models(self) -> List[ModelDefinition]:
        models: List[ModelDefinition] = []
        seen = set()

        if self._auth_manager and hasattr(self._auth_manager, "get_codex_home"):
            codex_home = self._auth_manager.get_codex_home()
            if codex_home:
                cache_file = codex_home / "models_cache.json"
                if cache_file.exists():
                    try:
                        data = json.loads(cache_file.read_text(encoding="utf-8"))
                        for item in data.get("models", []) or []:
                            slug = item.get("slug")
                            if not slug or slug in seen:
                                continue
                            seen.add(slug)
                            models.append(
                                ModelDefinition(
                                    id=slug,
                                    provider="openai_codex",
                                    display_name=f"{item.get('display_name') or slug} (Codex)",
                                    capabilities=ModelCapabilities(
                                        text=True, vision=True, tool_calling=True, streaming=True,
                                        coding=True, reasoning=True, long_context=True,
                                        context_window=400000, cost_tier="free",
                                    ),
                                    priority=80,
                                )
                            )
                    except Exception as e:
                        logger.debug("Failed to read models_cache.json: %s", e)

        if not models:
            for slug in _CODEX_FALLBACK_MODELS:
                models.append(
                    ModelDefinition(
                        id=slug,
                        provider="openai_codex",
                        display_name=f"{slug} (Codex)",
                        capabilities=ModelCapabilities(
                            text=True, vision=True, tool_calling=True, streaming=True,
                            coding=True, reasoning=True, long_context=True,
                            context_window=400000, cost_tier="free",
                        ),
                        priority=78,
                    )
                )
        return models

    def get_capabilities(self, model_id: str) -> ModelCapabilities:
        for m in self.get_available_models():
            if m.id == model_id:
                return m.capabilities
        return ModelCapabilities(text=True, tool_calling=True, streaming=True, coding=True, cost_tier="medium")

    async def validate_key(self, api_key: str) -> KeyHealth:
        mode, token = self._mode()
        token = api_key or token
        if not token:
            return KeyHealth.UNCONFIGURED
        if mode == "apikey":
            try:
                client = self._client(token)
                await client.models.list()
                return KeyHealth.HEALTHY
            except Exception as exc:
                err = self.normalize_error(exc)
                if err.code == "AUTH_ERROR":
                    return KeyHealth.AUTH_ERROR
                if err.code == "QUOTA_EXCEEDED":
                    return KeyHealth.QUOTA_EXCEEDED
                if err.code == "RATE_LIMIT":
                    return KeyHealth.RATE_LIMITED
                return KeyHealth.UNAVAILABLE

        # ChatGPT plan: api.openai.com rejects these tokens, so validate the
        # session shape instead of probing an endpoint that will always 403.
        payload = _codex_jwt(token)
        if not payload:
            return KeyHealth.AUTH_ERROR
        exp = float(payload.get("exp") or 0)
        if exp and exp <= __import__("time").time():
            return KeyHealth.AUTH_ERROR
        return KeyHealth.HEALTHY

    async def is_available(self) -> bool:
        return bool(self._resolve_token())

    async def status(self) -> Dict[str, Any]:
        mode, token = self._mode()
        if not token:
            return {
                "provider_id": self.provider_id,
                "state": "disconnected",
                "authenticated": False,
                "detail": "No hay sesión de OpenAI disponible.",
                "hint": "Abre Codex Desktop e inicia sesión, o guarda un token de API.",
            }
        health = await self.validate_key("")
        if health == KeyHealth.HEALTHY:
            return {
                "provider_id": self.provider_id,
                "state": "connected",
                "authenticated": True,
                "auth_mode": mode,
                "detail": (
                    "Sesión de Codex (plan ChatGPT) activa."
                    if mode == "chatgpt"
                    else "Clave de API de OpenAI activa."
                ),
                "hint": "",
            }
        return {
            "provider_id": self.provider_id,
            "state": "error",
            "authenticated": True,
            "auth_mode": mode,
            "detail": "La sesión de OpenAI no es válida o caducó.",
            "hint": "Abre Codex Desktop e inicia sesión de nuevo.",
        }

    def normalize_error(self, exception: Exception) -> AgentError:
        if isinstance(exception, AgentError):
            return exception
        return super().normalize_error(exception)
