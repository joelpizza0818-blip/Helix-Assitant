"""Google Antigravity keyless provider.

Implements the OAuth + Cloud Code Assist flow documented by the Antigravity
gateway. Tokens are stored locally under the user's home directory.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import http.server
import json
import logging
import os
import secrets
import threading
import time
import urllib.parse
import uuid
import webbrowser
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx

from .base_provider import (
    AgentError,
    ChatMessage,
    ChatResponse,
    KeyHealth,
    ModelDefinition,
    ModelCapabilities,
    StreamChunk,
    ToolCallResponse,
    Usage,
)

logger = logging.getLogger(__name__)

CLIENT_ID_HEX = "313037313030363036303539312d746d687373696e326832316c63726532333576746f6c6f6a68346734303365702e617070732e676f6f676c6575736572636f6e74656e742e636f6d"
CLIENT_SECRET_HEX = "474f435350582d4b35384657523438364c644c4a316d4c4238735843347a3671444166"
CLIENT_ID = bytes.fromhex(CLIENT_ID_HEX).decode()
CLIENT_SECRET = bytes.fromhex(CLIENT_SECRET_HEX).decode()

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CALLBACK_PORT = 36742
CALLBACK_PATH = "/oauth-callback"
REDIRECT_URI = f"http://localhost:{CALLBACK_PORT}{CALLBACK_PATH}"
SCOPES = " ".join([
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/cclog",
    "https://www.googleapis.com/auth/experimentsandconfigs",
])

API_BASE = "https://cloudcode-pa.googleapis.com/v1internal"
GENERATE_CONTENT_URL = f"{API_BASE}:generateContent"
STREAM_GENERATE_CONTENT_URL = f"{API_BASE}:streamGenerateContent?alt=sse"
VERIFY_MODEL = "gemini-3-flash"

ANTIGRAVITY_HEADERS = {
    "User-Agent": "antigravity/1.15.8 windows/amd64",
    "X-Goog-Api-Client": "google-cloud-sdk vscode_cloudshelleditor/0.1",
    "Client-Metadata": '{"ideType":"ANTIGRAVITY","platform":"MACOS","pluginType":"GEMINI"}',
}

LOAD_METADATA = {"ideType": "ANTIGRAVITY", "platform": "PLATFORM_UNSPECIFIED", "pluginType": "GEMINI"}

MODELS = [
    "gemini-4-hydrogen",
    "gemini-3-flash",
    "gemini-3-pro-low",
    "gemini-3-pro-high",
    "claude-sonnet-4-6",
    "claude-opus-4-6-thinking",
    "gpt-oss-120b-medium",
]


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


def _creds_path() -> Path:
    home = Path(os.path.expanduser("~"))
    d = home / ".helix"
    d.mkdir(parents=True, exist_ok=True)
    return d / "antigravity.json"


class AntigravityProvider:
    no_key_required = True
    # Antigravity's Cloud Code Assist gateway is used here as text generation
    # only; HELIX runs the turn in conversation mode.
    supports_tool_calling = False

    def __init__(self, storage_dir=None):
        self._storage_dir = storage_dir
        self.available = False

    @property
    def provider_id(self) -> str:
        return "antigravity"

    @property
    def provider_name(self) -> str:
        return "Google Antigravity"

    def _load_creds(self) -> Optional[dict]:
        path = _creds_path()
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _save_creds(self, creds: dict) -> None:
        _creds_path().write_text(json.dumps(creds, indent=2), encoding="utf-8")

    def has_session(self) -> bool:
        return self._load_creds() is not None

    def logout(self) -> None:
        """Remove the stored Antigravity credentials."""
        path = _creds_path()
        try:
            if path.exists():
                path.unlink()
        except OSError:
            logger.warning("Could not delete Antigravity credentials at %s", path)
        self.available = False

    async def _refresh_if_needed(self, creds: dict) -> dict:
        expires_at = creds.get("expires_at", 0)
        if time.time() < expires_at - 60:
            return creds
        refresh_token = creds.get("refresh_token")
        if not refresh_token:
            return creds
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(
                TOKEN_URL,
                data={
                    "client_id": CLIENT_ID,
                    "client_secret": CLIENT_SECRET,
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                },
            )
        if r.status_code != 200:
            return creds
        data = r.json()
        creds["access_token"] = data["access_token"]
        creds["expires_at"] = int(time.time()) + int(data.get("expires_in", 3600))
        if data.get("refresh_token"):
            creds["refresh_token"] = data["refresh_token"]
        self._save_creds(creds)
        return creds

    async def login(self) -> dict:
        verifier, challenge = _pkce()
        state = secrets.token_urlsafe(32)

        # local redirect server
        result = {"code": None, "state": None, "error": None}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self_inner):
                parsed = urllib.parse.urlparse(self_inner.path)
                if parsed.path != CALLBACK_PATH:
                    self_inner.send_response(404)
                    self_inner.end_headers()
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                result["code"] = qs.get("code", [None])[0]
                result["state"] = qs.get("state", [None])[0]
                result["error"] = qs.get("error", [None])[0]
                self_inner.send_response(200)
                self_inner.send_header("Content-Type", "text/html")
                self_inner.end_headers()
                self_inner.wfile.write(b"<h1>Antigravity auth complete. You can close this tab.</h1>")

            def log_message(self_inner, *a):
                pass

        httpd = http.server.HTTPServer(("127.0.0.1", CALLBACK_PORT), Handler)

        def serve_once():
            httpd.handle_request()
            httpd.server_close()

        threading.Thread(target=serve_once, daemon=True).start()

        params = urllib.parse.urlencode({
            "client_id": CLIENT_ID,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "scope": SCOPES,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "access_type": "offline",
            "prompt": "consent",
        })
        auth_url = f"{AUTHORIZE_URL}?{params}"
        webbrowser.open(auth_url)

        # wait for callback
        for _ in range(120):
            await asyncio.sleep(1)
            if result["code"] or result["error"]:
                break

        if result["error"]:
            raise AgentError("AUTH_ERROR", result["error"], self.provider_id, retryable=False)
        if not result["code"]:
            raise AgentError("AUTH_ERROR", "No se recibió código OAuth de Antigravity.", self.provider_id, retryable=False)
        if result["state"] != state:
            raise AgentError("AUTH_ERROR", "Estado OAuth inválido.", self.provider_id, retryable=False)

        # exchange code
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(
                TOKEN_URL,
                data={
                    "client_id": CLIENT_ID,
                    "client_secret": CLIENT_SECRET,
                    "code": result["code"],
                    "grant_type": "authorization_code",
                    "redirect_uri": REDIRECT_URI,
                    "code_verifier": verifier,
                },
            )
        if r.status_code != 200:
            raise AgentError("AUTH_ERROR", f"Token exchange failed: {r.status_code} {r.text}", self.provider_id, retryable=False)
        data = r.json()
        access_token = data["access_token"]
        refresh_token = data.get("refresh_token", "")
        expires_in = int(data.get("expires_in", 3600))

        # discover project
        project_id = await self._discover_project(access_token)

        creds = {
            "provider": "google-antigravity",
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expires_at": int(time.time()) + expires_in,
            "project": project_id,
            "headers": ANTIGRAVITY_HEADERS,
        }
        self._save_creds(creds)
        self.available = True
        return {"status": "connected", "project": project_id}

    async def _discover_project(self, access_token: str) -> str:
        headers = {"Authorization": f"Bearer {access_token}", "content-type": "application/json", **ANTIGRAVITY_HEADERS}
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(f"{API_BASE}:loadCodeAssist", headers=headers, json={"metadata": LOAD_METADATA})
            if r.status_code != 200:
                raise AgentError("AUTH_ERROR", f"loadCodeAssist failed: {r.status_code} {r.text}", self.provider_id, retryable=False)
            data = r.json()
            project = data.get("cloudaicompanionProject")
            if isinstance(project, str) and project:
                return project
            tier_id = "free-tier"
            allowed = data.get("allowedTiers") or []
            for t in allowed:
                if t.get("isDefault"):
                    tier_id = t.get("id", tier_id)
                    break
            r2 = await client.post(f"{API_BASE}:onboardUser", headers=headers, json={"tierId": tier_id, "metadata": LOAD_METADATA})
            if r2.status_code != 200:
                raise AgentError("AUTH_ERROR", f"onboardUser failed: {r2.status_code} {r2.text}", self.provider_id, retryable=False)
            lro = r2.json()
            deadline = time.time() + 120
            while not lro.get("done") and lro.get("name"):
                if time.time() > deadline:
                    raise AgentError("AUTH_ERROR", "onboardUser polling timed out.", self.provider_id, retryable=False)
                await asyncio.sleep(5)
                pr = await client.get(f"{API_BASE}/{lro['name']}", headers=headers)
                if pr.status_code != 200:
                    raise AgentError("AUTH_ERROR", f"onboardUser poll failed: {pr.status_code}", self.provider_id, retryable=False)
                lro = pr.json()
            project_id = (lro.get("response") or {}).get("cloudaicompanionProject", {}).get("id")
            if not project_id:
                raise AgentError("AUTH_ERROR", "Could not discover Antigravity project.", self.provider_id, retryable=False)
            return project_id

    def _flatten(self, messages: List[ChatMessage]) -> str:
        parts = []
        for m in messages:
            content = (m.content or "").strip()
            if not content:
                continue
            role = (m.role or "user").lower()
            if role == "system":
                parts.append(f"[System]\n{content}")
            elif role == "assistant":
                parts.append(f"[Assistant]\n{content}")
            else:
                parts.append(content)
        return "\n\n".join(parts)

    async def chat(self, messages: List[ChatMessage], model: str, **kwargs) -> ChatResponse:
        creds = self._load_creds()
        if not creds:
            raise AgentError("AUTH_ERROR", "Antigravity no está conectado. Usa 'Conectar' en Ajustes → IA.", self.provider_id, model, retryable=False)
        creds = await self._refresh_if_needed(creds)
        prompt = self._flatten(messages)
        if not prompt.strip():
            raise AgentError("INVALID_REQUEST", "No hay contenido para enviar a Antigravity.", self.provider_id, model)
        project = creds.get("project")
        body = {
            "project": project,
            "model": model,
            "request": {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"maxOutputTokens": 1024},
            },
            "userAgent": "antigravity",
            "requestId": str(uuid.uuid4()),
        }
        headers = {"Authorization": f"Bearer {creds['access_token']}", "content-type": "application/json", **creds.get("headers", ANTIGRAVITY_HEADERS)}
        async with httpx.AsyncClient(timeout=120) as client:
            r = await client.post(GENERATE_CONTENT_URL, headers=headers, json=body)
        if r.status_code != 200:
            raise AgentError("UNKNOWN", f"Antigravity error {r.status_code}: {r.text}", self.provider_id, model, retryable=True)
        data = r.json()
        text = ""
        try:
            text = data["response"]["candidates"][0]["content"]["parts"][0]["text"]
        except Exception:
            text = data.get("text", "")
        if not text:
            raise AgentError("UNKNOWN", "Antigravity no devolvió texto.", self.provider_id, model)
        return ChatResponse(content=text, model=model, provider=self.provider_id, usage=Usage(0, 0, 0), finish_reason="stop")

    async def stream(self, messages: List[ChatMessage], model: str, **kwargs) -> AsyncIterator[StreamChunk]:
        response = await self.chat(messages, model, **kwargs)
        if response.content:
            yield StreamChunk(delta=response.content, done=False, model=model, provider=self.provider_id)
        yield StreamChunk(delta="", done=True, model=model, provider=self.provider_id)

    async def tool_call(self, messages, tools, model, **kwargs) -> ToolCallResponse:
        raise AgentError("UNSUPPORTED", "Antigravity no expone llamadas a herramientas en HELIX.", self.provider_id, model)

    async def stream_tool_call(self, messages, tools, model, **kwargs) -> ToolCallResponse:
        return await self.tool_call(messages, tools, model, **kwargs)

    async def structured_output(self, messages, schema, model, **kwargs) -> dict:
        import json as _json
        resp = await self.chat(messages, model, **kwargs)
        text = resp.content.strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
        return _json.loads(text)

    def get_available_models(self) -> List[ModelDefinition]:
        models = []
        for mid in MODELS:
            models.append(ModelDefinition(
                id=mid,
                provider=self.provider_id,
                display_name=f"{mid} (Antigravity)",
                capabilities=ModelCapabilities(text=True, coding=True, reasoning=True, context_window=128000, cost_tier="low"),
                priority=70,
            ))
        return models

    def get_capabilities(self, model_id: str) -> ModelCapabilities:
        return ModelCapabilities(text=True, coding=True, reasoning=True, context_window=128000, cost_tier="low")

    async def validate_key(self, api_key: str) -> KeyHealth:
        creds = self._load_creds()
        if not creds:
            return KeyHealth.UNCONFIGURED
        creds = await self._refresh_if_needed(creds)
        return KeyHealth.HEALTHY if creds.get("access_token") else KeyHealth.AUTH_ERROR

    async def is_available(self) -> bool:
        return self._load_creds() is not None

    def normalize_error(self, exception: Exception) -> AgentError:
        if isinstance(exception, AgentError):
            return exception
        return AgentError("UNKNOWN", str(exception), self.provider_id, retryable=True)

    async def status(self) -> dict:
        creds = self._load_creds()
        if not creds:
            return {"provider_id": self.provider_id, "state": "disconnected", "running": False, "detail": "No conectado.", "hint": "Pulsa «Conectar» para iniciar OAuth."}
        return {"provider_id": self.provider_id, "state": "connected", "running": True, "detail": "Sesión de Antigravity activa.", "hint": "", "models_count": len(MODELS)}
