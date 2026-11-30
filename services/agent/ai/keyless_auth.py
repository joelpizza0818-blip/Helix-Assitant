"""Authentication and session management for keyless AI providers.

Keyless providers reuse an existing account session instead of an API key:

1. GitHub Copilot — OAuth Device Flow
   - Starts the device authorization grant (user code + verification URI).
   - Polls GitHub respecting the advertised ``interval`` and ``slow_down``
     responses. Polling faster than allowed makes GitHub answer
     ``slow_down`` forever, which used to leave the UI "waiting" even after
     the browser said the device was connected.
   - Exchanges the GitHub token for a short-lived Copilot session token.
     When the internal exchange endpoint rejects the token (some plans /
     token origins), the raw GitHub token is validated against the Copilot
     API instead of being assumed to work.
   - Reads the real model catalog from the Copilot API.
2. OpenAI Codex — reuses the official Codex session in ``~/.codex/auth.json``
   (ChatGPT plan or API-key mode) and refreshes it with its refresh token.
3. Credential persistence through the OS keyring with a local file fallback.

Nothing in this module logs tokens or secrets.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import keyring

logger = logging.getLogger(__name__)

KEYRING_SERVICE = "helix_agent"

# GitHub Copilot OAuth application (same public client used by Copilot clients).
COPILOT_CLIENT_ID = "Iv1.b507a08c87ecfe98"
GITHUB_DEVICE_CODE_URL = "https://github.com/login/device/code"
GITHUB_ACCESS_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_URL = "https://api.github.com/user"
COPILOT_TOKEN_URL = "https://api.github.com/copilot_internal/v2/token"
COPILOT_USER_URL = "https://api.github.com/copilot_internal/user"
COPILOT_API_BASE = "https://api.githubcopilot.com"

COPILOT_DEFAULT_HEADERS = {
    "Copilot-Integration-Id": "vscode-chat",
    "Editor-Version": "vscode/1.99.0",
    "Editor-Plugin-Version": "copilot-chat/0.26.7",
    "User-Agent": "GitHubCopilotChat/0.26.7",
    "X-GitHub-Api-Version": "2025-04-01",
}

# Models known to exist on Copilot's API. Only used when the catalog cannot be
# fetched (offline / no entitlement); every id here was verified against
# https://api.githubcopilot.com/models.
COPILOT_FALLBACK_MODELS: List[Dict[str, Any]] = [
    {"id": "gpt-4o", "name": "GPT-4o", "context": 128000, "tools": True, "vision": True, "vendor": "OpenAI"},
    {"id": "gpt-4.1", "name": "GPT-4.1", "context": 128000, "tools": True, "vision": True, "vendor": "OpenAI"},
    {"id": "gpt-4o-mini", "name": "GPT-4o mini", "context": 128000, "tools": True, "vision": True, "vendor": "OpenAI"},
]

CODEX_BASE_URL = "https://api.openai.com/v1"
CODEX_CHATGPT_RESPONSES_URL = "https://chatgpt.com/backend-api/codex/responses"
CODEX_CLIENT_ID_FALLBACK = "app_EMoamEEZ73f0CkXaXp7hrann"


def _b64url_json(segment: str) -> Optional[dict]:
    """Decode a JWT payload segment without verifying the signature."""
    try:
        padded = segment + "=" * (-len(segment) % 4)
        return json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    except Exception:
        return None


def _jwt_payload(token: Optional[str]) -> Optional[dict]:
    if not token or token.count(".") != 2:
        return None
    return _b64url_json(token.split(".")[1])


@dataclass
class DeviceFlowState:
    """Server-side state for one GitHub device authorization attempt."""

    device_code: str
    user_code: str
    verification_uri: str
    interval: int
    expires_at: float
    next_poll_at: float
    status: str = "pending"
    last_error: Optional[str] = None

    def public(self) -> Dict[str, Any]:
        now = time.time()
        return {
            "device_code": self.device_code,
            "user_code": self.user_code,
            "verification_uri": self.verification_uri,
            "verification_uri_complete": (
                f"{self.verification_uri}?user_code={self.user_code}"
                if self.user_code
                else self.verification_uri
            ),
            "interval": self.interval,
            "expires_in": max(0, int(self.expires_at - now)),
            "retry_after": max(0, int(self.next_poll_at - now)),
            "status": self.status,
        }


@dataclass
class ProviderSessionStatus:
    """Normalized session state shared by every keyless provider."""

    provider_id: str
    state: str  # connected | disconnected | pending | expired | error | unsupported
    authenticated: bool = False
    connected: bool = False
    account: Optional[str] = None
    detail: str = ""
    hint: str = ""
    error_code: Optional[str] = None
    models: List[str] = field(default_factory=list)
    extra: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "state": self.state,
            "authenticated": self.authenticated,
            "connected": self.connected,
            "account": self.account,
            "detail": self.detail,
            "hint": self.hint,
            "error_code": self.error_code,
            "models": self.models,
            **self.extra,
        }


class KeylessAuthManager:
    """Manages credentials and OAuth session life cycles for keyless providers."""

    def __init__(self, storage_dir: Optional[Path] = None, use_keyring: bool = True):
        self._copilot_session_token: Optional[str] = None
        self._copilot_token_expires_at: float = 0.0
        self._lock = asyncio.Lock()
        self._use_keyring = use_keyring

        self._copilot_flows: Dict[str, DeviceFlowState] = {}
        self._copilot_account: Optional[Dict[str, Any]] = None
        self._copilot_plan: Optional[str] = None
        self._copilot_last_error: Optional[Dict[str, str]] = None
        self._copilot_models_cache: List[Dict[str, Any]] = []
        self._copilot_models_cached_at: float = 0.0
        self._codex_last_error: Optional[Dict[str, str]] = None

        # Local fallback directory if keyring is unavailable
        if storage_dir:
            self._storage_file = storage_dir / "keyless_auth.json"
        else:
            base_dir = os.environ.get("HELIX_STORAGE_DIR")
            if base_dir:
                self._storage_file = Path(base_dir) / "keyless_auth.json"
            else:
                self._storage_file = Path(os.environ.get("APPDATA", ".")) / "helix" / "keyless_auth.json"

    # =========================================================================
    # Credential Persistence (Keyring with Fallback)
    # =========================================================================

    def _get_credential(self, key_name: str) -> Optional[str]:
        if self._use_keyring:
            try:
                val = keyring.get_password(KEYRING_SERVICE, key_name)
                if val and val.strip():
                    return val.strip()
            except Exception as e:
                logger.debug("Keyring get_password failed for %s: %s", key_name, e)

        # Fallback to local storage file
        try:
            if self._storage_file.exists():
                data = json.loads(self._storage_file.read_text(encoding="utf-8"))
                val = data.get(key_name)
                if val and str(val).strip():
                    return str(val).strip()
        except Exception as e:
            logger.debug("Local storage read failed for %s: %s", key_name, e)
        return None

    def _set_credential(self, key_name: str, value: Optional[str]) -> None:
        if self._use_keyring:
            try:
                if value and value.strip():
                    keyring.set_password(KEYRING_SERVICE, key_name, value.strip())
                else:
                    try:
                        keyring.delete_password(KEYRING_SERVICE, key_name)
                    except Exception:
                        try:
                            keyring.set_password(KEYRING_SERVICE, key_name, "")
                        except Exception:
                            pass
            except Exception as e:
                logger.debug("Keyring set_password failed for %s: %s", key_name, e)

        # Fallback sync
        try:
            self._storage_file.parent.mkdir(parents=True, exist_ok=True)
            data = {}
            if self._storage_file.exists():
                try:
                    data = json.loads(self._storage_file.read_text(encoding="utf-8"))
                except Exception:
                    data = {}
            if value and value.strip():
                data[key_name] = value.strip()
            else:
                data.pop(key_name, None)
            self._storage_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as e:
            logger.warning("Local storage write failed for %s: %s", key_name, e)

    # =========================================================================
    # GitHub Copilot Authentication
    # =========================================================================

    def get_saved_copilot_token(self) -> Optional[str]:
        return self._get_credential("copilot_github_token")

    def get_saved_github_token(self) -> Optional[str]:
        return self.get_saved_copilot_token()

    def save_copilot_token(self, token: str) -> None:
        self._set_credential("copilot_github_token", token)
        # A new account invalidates every cached artifact.
        self._copilot_session_token = None
        self._copilot_token_expires_at = 0.0
        self._copilot_account = None
        self._copilot_plan = None
        self._copilot_last_error = None
        self._copilot_models_cache = []
        self._copilot_models_cached_at = 0.0

    def save_github_token(self, token: str) -> None:
        self.save_copilot_token(token)

    def clear_copilot_auth(self) -> None:
        self._set_credential("copilot_github_token", None)
        self._copilot_session_token = None
        self._copilot_token_expires_at = 0.0
        self._copilot_account = None
        self._copilot_plan = None
        self._copilot_last_error = None
        self._copilot_models_cache = []
        self._copilot_models_cached_at = 0.0
        self._copilot_flows.clear()

    @property
    def copilot_last_error(self) -> Optional[Dict[str, str]]:
        return self._copilot_last_error

    @staticmethod
    def extract_gh_cli_token() -> Optional[str]:
        """Try to extract a token from the ``gh`` CLI as a last resort."""
        if not shutil.which("gh"):
            return None
        try:
            result = subprocess.run(
                ["gh", "auth", "token"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            token = (result.stdout or "").strip()
            if token and token.startswith(("gho_", "ghp_", "github_pat_")):
                return token
        except Exception as e:
            logger.debug("gh auth token extraction failed: %s", e)
        return None

    async def refresh_copilot_session_if_needed(self) -> Optional[str]:
        return await self.get_copilot_session_token()

    # ── Device flow ──────────────────────────────────────────────────────────

    async def start_copilot_device_flow(self) -> Dict[str, Any]:
        """Initiate the GitHub OAuth Device Authorization Grant."""
        # Purge stale flows so the map cannot grow forever.
        now = time.time()
        self._copilot_flows = {
            code: flow for code, flow in self._copilot_flows.items() if flow.expires_at > now
        }

        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            resp = await client.post(
                GITHUB_DEVICE_CODE_URL,
                headers={"Accept": "application/json"},
                # GitHub expects form-encoded parameters; JSON happens to work
                # today but is not part of the documented contract.
                data={"client_id": COPILOT_CLIENT_ID, "scope": "read:user"},
            )
            if resp.status_code != 200:
                raise RuntimeError(
                    "GitHub rechazó la solicitud de inicio de sesión "
                    f"(HTTP {resp.status_code}). Comprueba tu conexión e inténtalo de nuevo."
                )
            try:
                data = resp.json()
            except Exception:
                raise RuntimeError("GitHub devolvió una respuesta no válida al iniciar sesión.")

            if not data.get("device_code"):
                raise RuntimeError(
                    data.get("error_description")
                    or "GitHub no devolvió un código de dispositivo. Inténtalo de nuevo."
                )

            interval = max(int(data.get("interval") or 5), 5)
            expires_in = int(data.get("expires_in") or 900)
            flow = DeviceFlowState(
                device_code=data["device_code"],
                user_code=data.get("user_code", ""),
                verification_uri=data.get("verification_uri") or "https://github.com/login/device",
                interval=interval,
                expires_at=now + expires_in,
                # First poll after one full interval: polling immediately is
                # what triggers GitHub's slow_down penalty.
                next_poll_at=now + interval,
            )
            self._copilot_flows[flow.device_code] = flow
            payload = flow.public()
            payload["message"] = (
                "Código generado. Abre GitHub, introduce el código y vuelve aquí; "
                "la ventana se actualizará sola."
            )
            return payload

    def get_copilot_device_flow(self, device_code: str) -> Optional[Dict[str, Any]]:
        flow = self._copilot_flows.get(device_code)
        return flow.public() if flow else None

    async def poll_copilot_device_flow(self, device_code: str) -> Dict[str, Any]:
        """Poll GitHub once, honouring the advertised polling interval."""
        flow = self._copilot_flows.get(device_code)
        if flow is None:
            return {
                "status": "unknown_flow",
                "message": (
                    "Esta solicitud de inicio de sesión ya no está activa "
                    "(puede haber caducado o HELIX se reinició). Genera un código nuevo."
                ),
            }

        now = time.time()
        if flow.expires_at <= now:
            self._copilot_flows.pop(device_code, None)
            return {
                "status": "expired",
                "message": "El código caducó. Genera uno nuevo para continuar.",
            }

        if now < flow.next_poll_at:
            retry_after = max(1, int(flow.next_poll_at - now + 0.999))
            return {
                "status": "wait",
                "retry_after": retry_after,
                "message": f"Esperando autorización en GitHub… (siguiente comprobación en {retry_after}s)",
            }

        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            try:
                resp = await client.post(
                    GITHUB_ACCESS_TOKEN_URL,
                    headers={"Accept": "application/json"},
                    data={
                        "client_id": COPILOT_CLIENT_ID,
                        "device_code": device_code,
                        "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    },
                )
            except Exception as e:
                flow.next_poll_at = now + flow.interval
                logger.warning("GitHub device flow poll failed: %s", e)
                return {
                    "status": "network_error",
                    "retry_after": flow.interval,
                    "message": "No se pudo contactar con GitHub. Comprueba tu conexión; se reintentará solo.",
                }

            if resp.status_code != 200:
                flow.next_poll_at = now + flow.interval
                return {
                    "status": "error",
                    "retry_after": flow.interval,
                    "message": f"GitHub devolvió un error HTTP {resp.status_code} al verificar el código.",
                }

            try:
                data = resp.json()
            except Exception:
                flow.next_poll_at = now + flow.interval
                return {
                    "status": "error",
                    "retry_after": flow.interval,
                    "message": "GitHub devolvió una respuesta no válida al verificar el código.",
                }

        error = data.get("error")
        if error:
            if error == "authorization_pending":
                flow.next_poll_at = now + flow.interval
                return {
                    "status": "pending",
                    "retry_after": flow.interval,
                    "message": "Todavía no has autorizado el acceso en GitHub.",
                }
            if error == "slow_down":
                # GitHub asks for +5s permanently; keep the new interval so the
                # client stops hammering the endpoint.
                flow.interval = max(flow.interval + 5, int(data.get("interval") or 0) or 0)
                flow.next_poll_at = now + flow.interval
                flow.last_error = "slow_down"
                return {
                    "status": "slow_down",
                    "retry_after": flow.interval,
                    "interval": flow.interval,
                    "message": (
                        "GitHub pidió reducir la frecuencia de comprobación. "
                        f"Se reintentará automáticamente en {flow.interval}s."
                    ),
                }
            if error == "expired_token":
                self._copilot_flows.pop(device_code, None)
                return {
                    "status": "expired",
                    "message": "El código caducó antes de autorizarlo. Genera uno nuevo.",
                }
            if error == "access_denied":
                self._copilot_flows.pop(device_code, None)
                return {
                    "status": "denied",
                    "message": "Cancelaste la autorización en GitHub. Puedes volver a intentarlo.",
                }
            if error == "device_flow_disabled":
                self._copilot_flows.pop(device_code, None)
                return {
                    "status": "error",
                    "message": "GitHub desactivó el flujo de dispositivo para esta aplicación.",
                }
            flow.next_poll_at = now + flow.interval
            return {
                "status": "error",
                "retry_after": flow.interval,
                "message": data.get("error_description") or f"GitHub devolvió el error: {error}",
            }

        access_token = data.get("access_token")
        if not access_token:
            flow.next_poll_at = now + flow.interval
            return {
                "status": "pending",
                "retry_after": flow.interval,
                "message": "GitHub aún no ha confirmado la autorización.",
            }

        # Authorized: persist the GitHub token and verify Copilot access.
        self._copilot_flows.pop(device_code, None)
        self.save_copilot_token(access_token)
        session_token = await self.get_copilot_session_token(access_token)
        account = await self.get_copilot_account_info(force=True)

        warning = None
        if not session_token:
            err = self._copilot_last_error or {}
            warning = err.get("message") or (
                "La cuenta de GitHub se conectó, pero Copilot no está disponible para ella."
            )

        return {
            "status": "authorized",
            "access_token": access_token,
            "has_copilot": bool(session_token),
            "account": account,
            "message": (
                "GitHub Copilot conectado correctamente."
                if session_token
                else "GitHub conectado, pero no se pudo activar Copilot."
            ),
            "warning": warning,
        }

    async def get_copilot_account_info(self, force: bool = False) -> Optional[Dict[str, Any]]:
        """Return the GitHub account behind the saved Copilot token."""
        if self._copilot_account and not force:
            return self._copilot_account

        token = self.get_saved_copilot_token()
        if not token:
            return None

        headers = {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            try:
                resp = await client.get(GITHUB_USER_URL, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    self._copilot_account = {
                        "login": data.get("login"),
                        "name": data.get("name"),
                        "email": data.get("email"),
                        "avatar_url": data.get("avatar_url"),
                    }
            except Exception as e:
                logger.debug("Could not read GitHub account info: %s", e)

            try:
                resp = await client.get(
                    COPILOT_USER_URL,
                    headers={**COPILOT_DEFAULT_HEADERS, "Authorization": f"Bearer {token}"},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    self._copilot_plan = data.get("copilot_plan") or data.get("access_type_sku")
                    if self._copilot_account is None and data.get("login"):
                        self._copilot_account = {"login": data.get("login")}
            except Exception as e:
                logger.debug("Could not read Copilot plan info: %s", e)

        return self._copilot_account

    def _set_copilot_error(self, code: str, message: str, hint: str = "") -> None:
        self._copilot_last_error = {"code": code, "message": message, "hint": hint}

    async def get_copilot_session_token(
        self, github_token: Optional[str] = None, force: bool = False
    ) -> Optional[str]:
        """Return a usable Copilot API token for the saved GitHub account.

        Two token kinds are accepted by ``api.githubcopilot.com``:
        * the short-lived session token from ``copilot_internal/v2/token``;
        * the GitHub OAuth token itself (accepted for some accounts/plans).

        Both paths are verified with a real request. The previous behaviour of
        assuming the GitHub token worked produced 401s later with a confusing
        message.
        """
        token_to_use = github_token or self.get_saved_copilot_token()
        if not token_to_use:
            # Last resort: reuse the gh CLI session.
            token_to_use = await asyncio.to_thread(self.extract_gh_cli_token)
        if not token_to_use:
            self._set_copilot_error(
                "not_authenticated",
                "No hay ninguna cuenta de GitHub conectada.",
                "Pulsa «Conectar con GitHub» para iniciar sesión.",
            )
            return None

        async with self._lock:
            now = time.time()
            if (
                not force
                and self._copilot_session_token
                and self._copilot_token_expires_at > now + 120
            ):
                return self._copilot_session_token

            headers = {
                **COPILOT_DEFAULT_HEADERS,
                "Authorization": f"token {token_to_use}",
                "Accept": "application/json",
            }

            try:
                async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                    resp = await client.get(COPILOT_TOKEN_URL, headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        session_token = data.get("token")
                        if session_token:
                            expires_at = data.get("expires_at") or (now + 1800)
                            try:
                                expires_at = float(expires_at)
                            except (TypeError, ValueError):
                                expires_at = now + 1800
                            self._copilot_session_token = session_token
                            self._copilot_token_expires_at = expires_at
                            self._copilot_last_error = None
                            logger.info("Copilot session token refreshed successfully.")
                            return session_token

                    # The internal exchange can reject valid tokens (e.g. a
                    # token issued by another GitHub app). Verify the raw token
                    # against the Copilot API before giving up.
                    verified = await self._probe_copilot_api(client, token_to_use)
                    if verified:
                        self._copilot_session_token = token_to_use
                        # GitHub OAuth tokens do not expose a reliable expiry;
                        # revalidate after a conservative window.
                        self._copilot_token_expires_at = now + 1800
                        self._copilot_last_error = None
                        logger.info(
                            "copilot_internal exchange returned HTTP %s; "
                            "using the verified GitHub token directly.",
                            resp.status_code,
                        )
                        return token_to_use

                    if resp.status_code in (401, 403):
                        self._set_copilot_error(
                            "copilot_not_enabled",
                            "GitHub aceptó la cuenta, pero Copilot no está activo para ella.",
                            "Activa GitHub Copilot en tu cuenta o usa otro proveedor.",
                        )
                    else:
                        self._set_copilot_error(
                            "session_exchange_failed",
                            f"No se pudo obtener la sesión de Copilot (HTTP {resp.status_code}).",
                            "Comprueba tu conexión e inténtalo de nuevo.",
                        )
                    return None
            except Exception as e:
                logger.error("Error refreshing Copilot session token: %s", e)
                self._set_copilot_error(
                    "network_error",
                    "No se pudo contactar con la API de Copilot.",
                    "Comprueba tu conexión a Internet e inténtalo de nuevo.",
                )
                return None

    async def _probe_copilot_api(self, client: httpx.AsyncClient, token: str) -> bool:
        try:
            resp = await client.get(
                f"{COPILOT_API_BASE}/models",
                headers={**COPILOT_DEFAULT_HEADERS, "Authorization": f"Bearer {token}"},
            )
            return resp.status_code == 200
        except Exception:
            return False

    async def get_copilot_models(self, force: bool = False) -> List[Dict[str, Any]]:
        """Return the real model catalog available to this Copilot account."""
        now = time.time()
        if not force and self._copilot_models_cache and now - self._copilot_models_cached_at < 600:
            return self._copilot_models_cache

        token = await self.get_copilot_session_token()
        if not token:
            return list(COPILOT_FALLBACK_MODELS)

        try:
            async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as client:
                resp = await client.get(
                    f"{COPILOT_API_BASE}/models",
                    headers={**COPILOT_DEFAULT_HEADERS, "Authorization": f"Bearer {token}"},
                )
                if resp.status_code != 200:
                    logger.debug("Copilot model catalog HTTP %s", resp.status_code)
                    return list(COPILOT_FALLBACK_MODELS)
                payload = resp.json()
        except Exception as e:
            logger.debug("Copilot model catalog unavailable: %s", e)
            return list(COPILOT_FALLBACK_MODELS)

        models: List[Dict[str, Any]] = []
        for item in payload.get("data", []):
            caps = item.get("capabilities") or {}
            if caps.get("type") != "chat":
                continue
            policy = (item.get("policy") or {}).get("state")
            if policy == "disabled":
                continue
            endpoints = item.get("supported_endpoints") or []
            # ``/chat/completions`` is the transport used by Helix. Models that
            # only expose ``/responses`` cannot be served by it. Legacy entries
            # report no endpoints at all and do support chat completions.
            if endpoints and "/chat/completions" not in endpoints:
                continue
            supports = caps.get("supports") or {}
            limits = caps.get("limits") or {}
            models.append(
                {
                    "id": item.get("id"),
                    "name": item.get("name") or item.get("id"),
                    "vendor": item.get("vendor") or "",
                    "context": int(limits.get("max_context_window_tokens") or 128000),
                    "max_output": int(limits.get("max_output_tokens") or 0),
                    "tools": bool(supports.get("tool_calls")),
                    "vision": bool(supports.get("vision")),
                    "streaming": bool(supports.get("streaming", True)),
                    "structured_output": bool(supports.get("structured_outputs")),
                    "reasoning": bool(supports.get("reasoning_effort")),
                    "preview": bool(item.get("preview")),
                }
            )

        models.sort(key=lambda m: (m["vendor"], m["name"]))
        if models:
            self._copilot_models_cache = models
            self._copilot_models_cached_at = now
            return models
        return list(COPILOT_FALLBACK_MODELS)

    def mark_copilot_model_unsupported(self, model_id: str) -> None:
        """Remember that this account cannot use a model (``model_not_supported``)."""
        self._copilot_models_cache = [
            m for m in self._copilot_models_cache if m.get("id") != model_id
        ]

    async def copilot_status(self) -> ProviderSessionStatus:
        token = self.get_saved_copilot_token()
        if not token:
            return ProviderSessionStatus(
                provider_id="copilot",
                state="disconnected",
                detail="Sin sesión de GitHub.",
                hint="Conecta tu cuenta de GitHub con el flujo de dispositivo.",
            )

        account = await self.get_copilot_account_info()
        session = await self.get_copilot_session_token()
        if not session:
            err = self._copilot_last_error or {}
            return ProviderSessionStatus(
                provider_id="copilot",
                state="error",
                authenticated=True,
                account=(account or {}).get("login"),
                detail=err.get("message") or "La sesión de Copilot no es válida.",
                hint=err.get("hint") or "",
                error_code=err.get("code"),
            )

        models = await self.get_copilot_models()
        return ProviderSessionStatus(
            provider_id="copilot",
            state="connected",
            authenticated=True,
            connected=True,
            account=(account or {}).get("login"),
            detail=f"Copilot listo · {len(models)} modelos disponibles.",
            extra={
                "plan": self._copilot_plan,
                "account_name": (account or {}).get("name"),
                "avatar_url": (account or {}).get("avatar_url"),
                "models_count": len(models),
            },
        )

    # =========================================================================
    # Codex Desktop Token Extraction (~/.codex/auth.json)
    # =========================================================================

    @staticmethod
    def get_codex_home() -> Optional[Path]:
        """Return the first existing ~/.codex directory."""
        candidates = [Path.home() / ".codex"]
        userprofile = os.environ.get("USERPROFILE")
        if userprofile:
            candidates.append(Path(userprofile) / ".codex")
        for c in candidates:
            if c and c.is_dir():
                return c
        return None

    def read_codex_desktop_auth(self) -> Optional[Dict[str, Any]]:
        """Read and return the parsed ~/.codex/auth.json, or None if unavailable."""
        codex_home = self.get_codex_home()
        if not codex_home:
            return None
        auth_file = codex_home / "auth.json"
        if not auth_file.exists():
            return None
        try:
            data = json.loads(auth_file.read_text(encoding="utf-8"))
            return data
        except Exception as e:
            logger.debug("Failed to read Codex Desktop auth.json: %s", e)
            return None

    def get_codex_auth_mode(self) -> Optional[str]:
        data = self.read_codex_desktop_auth()
        if not data:
            return None
        mode = data.get("auth_mode")
        if mode:
            return str(mode)
        if data.get("OPENAI_API_KEY"):
            return "apikey"
        if data.get("tokens"):
            return "chatgpt"
        return None

    def get_codex_desktop_token(self) -> Optional[str]:
        """
        Extract the access_token from Codex Desktop's ~/.codex/auth.json.
        Returns None if not installed or not logged in.
        """
        data = self.read_codex_desktop_auth()
        if not data:
            return None
        tokens = data.get("tokens")
        if not isinstance(tokens, dict):
            return None
        access_token = tokens.get("access_token")
        if access_token and isinstance(access_token, str) and access_token.strip():
            return access_token.strip()
        return None

    def get_codex_desktop_refresh_token(self) -> Optional[str]:
        """Return the refresh_token from ~/.codex/auth.json."""
        data = self.read_codex_desktop_auth()
        if not data:
            return None
        tokens = data.get("tokens")
        if not isinstance(tokens, dict):
            return None
        rt = tokens.get("refresh_token")
        return rt.strip() if rt and isinstance(rt, str) else None

    def get_codex_account_id(self) -> Optional[str]:
        data = self.read_codex_desktop_auth() or {}
        tokens = data.get("tokens") or {}
        account = tokens.get("account_id")
        return account.strip() if isinstance(account, str) and account.strip() else None

    def is_codex_desktop_installed(self) -> bool:
        """Return True if Codex Desktop appears to be installed (auth.json exists)."""
        codex_home = self.get_codex_home()
        if not codex_home:
            return False
        return (codex_home / "auth.json").exists()

    def get_codex_token_expiry(self) -> Optional[Dict[str, Any]]:
        """Decode the access token expiry without verifying the signature."""
        token = self.get_codex_desktop_token()
        payload = _jwt_payload(token)
        if not payload or not payload.get("exp"):
            return None
        exp = float(payload["exp"])
        return {
            "expires_at": exp,
            "expires_in": int(exp - time.time()),
            "expired": exp <= time.time(),
            "scopes": payload.get("scp"),
            "client_id": payload.get("client_id"),
        }

    async def refresh_codex_desktop_token(self) -> Optional[str]:
        """
        Attempt to refresh the Codex Desktop access_token using the refresh_token.
        Updates ~/.codex/auth.json in-place on success.
        """
        data = self.read_codex_desktop_auth()
        if not data:
            self._set_codex_error(
                "codex_not_installed",
                "Codex Desktop no está instalado o no tiene sesión.",
                "Abre Codex, inicia sesión y vuelve a intentarlo.",
            )
            return None
        tokens = data.get("tokens") or {}
        refresh_token = tokens.get("refresh_token")
        if not refresh_token:
            self._set_codex_error(
                "no_refresh_token",
                "La sesión de Codex no incluye un token de renovación.",
                "Abre Codex Desktop y vuelve a iniciar sesión.",
            )
            return None

        # Prefer the client id embedded in the id_token; it is the one that
        # issued the refresh token.
        id_payload = _jwt_payload(tokens.get("id_token"))
        client_id = (id_payload or {}).get("client_id") or CODEX_CLIENT_ID_FALLBACK

        try:
            async with httpx.AsyncClient(timeout=25.0) as client:
                resp = await client.post(
                    "https://auth.openai.com/oauth/token",
                    data={
                        "grant_type": "refresh_token",
                        "refresh_token": refresh_token,
                        "client_id": client_id,
                    },
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                if resp.status_code != 200:
                    self._set_codex_error(
                        "refresh_rejected",
                        f"OpenAI rechazó la renovación de la sesión (HTTP {resp.status_code}).",
                        "Abre Codex Desktop e inicia sesión de nuevo.",
                    )
                    return None

                result = resp.json()
                new_access = result.get("access_token")
                new_refresh = result.get("refresh_token", refresh_token)
                new_id = result.get("id_token", tokens.get("id_token"))

                if not new_access:
                    self._set_codex_error(
                        "refresh_empty",
                        "OpenAI no devolvió un token nuevo.",
                        "Abre Codex Desktop e inicia sesión de nuevo.",
                    )
                    return None

                # Update auth.json in-place
                codex_home = self.get_codex_home()
                if codex_home:
                    auth_file = codex_home / "auth.json"
                    try:
                        updated = dict(data)
                        updated["tokens"] = {
                            **tokens,
                            "access_token": new_access,
                            "refresh_token": new_refresh,
                            "id_token": new_id,
                        }
                        from datetime import datetime, timezone

                        updated["last_refresh"] = datetime.now(timezone.utc).isoformat()
                        auth_file.write_text(json.dumps(updated, indent=2), encoding="utf-8")
                        logger.info("Codex Desktop auth.json refreshed successfully.")
                    except Exception as write_err:
                        logger.warning("Could not write updated auth.json: %s", write_err)

                self._codex_last_error = None
                return new_access

        except Exception as e:
            logger.error("Error refreshing Codex Desktop token: %s", e)
            self._set_codex_error(
                "network_error",
                "No se pudo contactar con el servidor de OpenAI.",
                "Comprueba tu conexión e inténtalo de nuevo.",
            )
            return None

    async def get_codex_desktop_token_or_refresh(self) -> Optional[str]:
        """
        Return the current Codex Desktop access_token.
        If it looks expired (based on the JWT ``exp`` claim), refresh first.
        Falls back to the stored token if refresh fails.
        """
        token = self.get_codex_desktop_token()
        if not token:
            return None

        expiry = self.get_codex_token_expiry()
        if expiry and expiry["expires_in"] < 300:
            logger.info("Codex Desktop token expires soon; attempting refresh...")
            refreshed = await self.refresh_codex_desktop_token()
            if refreshed:
                return refreshed

        return token

    def get_codex_desktop_user_info(self) -> Optional[Dict[str, Any]]:
        """Return basic user info decoded from the Codex Desktop id_token JWT (no verification)."""
        data = self.read_codex_desktop_auth()
        if not data:
            return None
        tokens = data.get("tokens", {})
        id_token = tokens.get("id_token")
        payload = _jwt_payload(id_token)
        if not payload:
            return None
        return {
            "name": payload.get("name"),
            "email": payload.get("email"),
            "picture": payload.get("picture"),
            "sub": payload.get("sub"),
        }

    def _set_codex_error(self, code: str, message: str, hint: str = "") -> None:
        self._codex_last_error = {"code": code, "message": message, "hint": hint}

    @property
    def codex_last_error(self) -> Optional[Dict[str, str]]:
        return self._codex_last_error

    def codex_status(self) -> ProviderSessionStatus:
        installed = self.is_codex_desktop_installed()
        mode = self.get_codex_auth_mode()
        token = self.get_codex_desktop_token()
        manual = bool(self.get_saved_codex_token() or os.environ.get("OPENAI_CODEX_TOKEN"))

        if not installed and not manual:
            return ProviderSessionStatus(
                provider_id="openai_codex",
                state="disconnected",
                detail="Codex Desktop no está instalado y no hay token manual.",
                hint="Instala Codex Desktop e inicia sesión, o guarda un token de API de OpenAI.",
            )

        if installed and not token:
            return ProviderSessionStatus(
                provider_id="openai_codex",
                state="disconnected",
                detail="Codex Desktop está instalado pero no hay sesión activa.",
                hint="Abre Codex e inicia sesión.",
                extra={"codex_desktop_installed": True, "auth_mode": mode},
            )

        if not token and manual:
            return ProviderSessionStatus(
                provider_id="openai_codex",
                state="connected",
                authenticated=True,
                connected=True,
                detail="Token de OpenAI guardado manualmente.",
                extra={"auth_mode": "apikey", "source": "manual"},
            )

        expiry = self.get_codex_token_expiry()
        user = self.get_codex_desktop_user_info()
        account = (user or {}).get("email") or (user or {}).get("name")
        extra = {
            "codex_desktop_installed": installed,
            "auth_mode": mode,
            "account_id": self.get_codex_account_id(),
            "user_info": user,
            "expires_in": (expiry or {}).get("expires_in"),
        }

        if expiry and expiry["expired"]:
            return ProviderSessionStatus(
                provider_id="openai_codex",
                state="expired",
                authenticated=True,
                account=account,
                detail="La sesión de Codex caducó.",
                hint="Helix puede renovarla automáticamente; si falla, abre Codex y vuelve a iniciar sesión.",
                error_code="token_expired",
                extra=extra,
            )

        return ProviderSessionStatus(
            provider_id="openai_codex",
            state="connected",
            authenticated=True,
            connected=True,
            account=account,
            detail=(
                "Sesión de Codex Desktop activa (plan ChatGPT)."
                if mode == "chatgpt"
                else "Token de OpenAI activo."
            ),
            extra=extra,
        )

    # =========================================================================
    # Codex / OpenAI OAuth Credentials (manual / saved token)
    # =========================================================================

    def get_saved_codex_token(self) -> Optional[str]:
        return self._get_credential("codex_oauth_token") or os.environ.get("OPENAI_CODEX_TOKEN")

    def save_codex_token(self, token: str) -> None:
        self._set_credential("codex_oauth_token", token)
        self._codex_last_error = None

    def clear_codex_auth(self) -> None:
        self._set_credential("codex_oauth_token", None)
        self._codex_last_error = None
