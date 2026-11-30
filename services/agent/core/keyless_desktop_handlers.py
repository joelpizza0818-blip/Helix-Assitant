"""Keyless provider handlers extracted from DesktopRequestHandler."""

from __future__ import annotations

import asyncio
import json
import logging
import re

logger = logging.getLogger(__name__)


class KeylessDesktopHandlers:

    async def _start_copilot_login(self) -> dict:
        """Initiate GitHub OAuth device authorization flow for Copilot."""
        if not self.keyless_auth_manager:
            raise RuntimeError("Keyless authentication manager is not available.")
        return await self.keyless_auth_manager.start_copilot_device_flow()

    async def _poll_copilot_login(self, payload: dict) -> dict:
        """Poll GitHub to verify if device authorization is complete."""
        if not self.keyless_auth_manager:
            raise RuntimeError("Keyless authentication manager is not available.")
        device_code = payload.get("device_code")
        if not device_code or not isinstance(device_code, str):
            raise ValueError("device_code is required.")
        result = await self.keyless_auth_manager.poll_copilot_device_flow(device_code.strip())
        if result.get("status") == "authorized":
            await self._refresh_models_async("copilot")
            if callable(self.credentials_updated_callback):
                self.credentials_updated_callback()
        return result

    def _refresh_keyless_models(self, provider_id: Optional[str] = None) -> dict:
        """Re-register the live model catalog of keyless providers.

        Copilot/OpenCode/Codex only expose their real catalog after the session
        is verified, so the capability registry must be refreshed whenever a
        session is created or removed. Otherwise the model selector keeps
        advertising models the account cannot use.
        """
        targets = (
            [provider_id]
            if provider_id
            else ["copilot", "opencode", "claude_code", "openai_codex", "antigravity"]
        )
        refreshed: dict[str, int] = {}
        for target in targets:
            provider = self.provider_registry.get_registered_provider(target)
            if not provider or not self.capability_registry:
                continue
            try:
                # Never advertise models for a provider the user cannot use.
                usable = True
                if target == "copilot":
                    usable = bool(getattr(provider, "has_session", lambda: False)())
                elif target in {"opencode", "claude_code"}:
                    usable = bool(getattr(provider, "available", False))
                elif target == "openai_codex":
                    resolve = getattr(provider, "_resolve_token", None)
                    usable = bool(resolve()) if callable(resolve) else True
                elif target == "antigravity":
                    usable = bool(getattr(provider, "has_session", lambda: False)())

                self.capability_registry.remove_provider_models(target)
                if not usable:
                    refreshed[target] = 0
                    continue
                models = provider.get_available_models()
                self.capability_registry.register_models(models)
                refreshed[target] = len(models)
            except Exception as exc:
                logger.warning("Could not refresh %s models: %s", target, exc)
                refreshed[target] = 0
        return refreshed

    async def _refresh_models_async(self, provider_id: Optional[str] = None) -> dict:
        return await asyncio.to_thread(self._refresh_keyless_models, provider_id)

    async def _refresh_keyless_models_handler(self, payload: dict) -> dict:
        provider_id = payload.get("provider_id") if isinstance(payload, dict) else None
        refreshed = await self._refresh_models_async(provider_id)
        if callable(self.credentials_updated_callback):
            self.credentials_updated_callback()
        return {"status": "refreshed", "models": refreshed}

    async def _start_opencode_server(self) -> dict:
        """Start (or reuse) the official OpenCode background service."""
        provider = self.provider_registry.get_registered_provider("opencode")
        if not provider or not hasattr(provider, "ensure_service"):
            return {
                "started": False,
                "error": "El proveedor OpenCode no estÃ¡ registrado en HELIX.",
            }
        try:
            info = await asyncio.wait_for(provider.ensure_service(start=True), timeout=60)
        except Exception as exc:
            logger.warning("OpenCode service start failed: %s", exc)
            return {"started": False, "error": f"No se pudo iniciar OpenCode: {exc}"}
        if not info:
            return {
                "started": False,
                "error": (
                    "OpenCode no estÃ¡ instalado o el servicio no respondiÃ³. "
                    "InstÃ¡lalo con: npm install -g opencode-ai"
                ),
            }
        # Populate the catalog and mark the provider usable before refreshing.
        try:
            models = await asyncio.wait_for(provider.list_models(force=True), timeout=30)
            provider.available = bool(models)
        except Exception as exc:
            logger.debug("OpenCode catalog unavailable after start: %s", exc)
        await self._refresh_models_async("opencode")
        urls = info.get("urls") or []
        return {
            "started": True,
            "url": urls[0] if urls else getattr(provider, "base_url", ""),
            "version": info.get("version"),
            "message": "Servicio de OpenCode activo.",
        }

    async def _stop_opencode_server(self) -> dict:
        """Stop the OpenCode background service through its own CLI."""
        provider = self.provider_registry.get_registered_provider("opencode")
        if not provider or not hasattr(provider, "stop_service"):
            return {"stopped": False, "error": "El proveedor OpenCode no estÃ¡ registrado."}
        try:
            result = await asyncio.wait_for(provider.stop_service(), timeout=60)
        except Exception as exc:
            return {"stopped": False, "error": str(exc)}
        await self._refresh_models_async("opencode")
        if result.get("ok"):
            return {"stopped": True, "message": "Servicio de OpenCode detenido."}
        return {
            "stopped": False,
            "error": result.get("error") or result.get("output") or "No se pudo detener OpenCode.",
        }

    async def _get_opencode_pairing_link(self) -> dict:
        """Create a fresh single-use OpenCode pairing link."""
        provider = self.provider_registry.get_registered_provider("opencode")
        if not provider or not hasattr(provider, "create_pairing_link"):
            return {"ok": False, "error": "El proveedor OpenCode no estÃ¡ registrado en HELIX."}
        try:
            return await asyncio.wait_for(provider.create_pairing_link(), timeout=60)
        except Exception as exc:
            message = getattr(exc, "message", None) or str(exc)
            return {"ok": False, "error": message}

    async def _save_copilot_token(self, payload: dict) -> dict:
        """Directly save a GitHub token (e.g. from `gh auth token` or PAT)."""
        token = payload.get("token")
        if not token or not isinstance(token, str):
            raise ValueError("Token is required.")
        token = token.strip()
        if not self.keyless_auth_manager:
            return {"status": "error", "message": "KeylessAuthManager no disponible"}
        self.keyless_auth_manager.save_copilot_token(token)
        session_token = await self.keyless_auth_manager.get_copilot_session_token(token)
        await self._refresh_models_async("copilot")
        if callable(self.credentials_updated_callback):
            self.credentials_updated_callback()
        error = getattr(self.keyless_auth_manager, "copilot_last_error", None) or {}
        return {
            "status": "connected" if session_token else "token_saved",
            "has_copilot_session": bool(session_token),
            "message": (
                "Token de GitHub guardado y Copilot verificado."
                if session_token
                else error.get("message")
                or "Token guardado, pero Copilot no estÃ¡ activo para esta cuenta."
            ),
            "hint": "" if session_token else error.get("hint", ""),
        }

    async def _get_keyless_provider_status(self) -> dict:
        """Return the real session state of every keyless provider.

        Each probe is independent and bounded: a slow/hung provider must not
        block the whole settings panel. Providers report *why* they are not
        usable so the UI can show actionable guidance.
        """
        status: dict[str, Any] = {}

        async def copilot_status() -> dict:
            if not self.keyless_auth_manager:
                return {
                    "provider_id": "copilot",
                    "state": "unsupported",
                    "detail": "El gestor de sesiones no estÃ¡ disponible.",
                }
            try:
                result = await asyncio.wait_for(
                    self.keyless_auth_manager.copilot_status(), timeout=45
                )
                data = result.as_dict()
            except Exception as exc:
                logger.debug("Copilot status probe failed: %s", exc)
                data = {
                    "provider_id": "copilot",
                    "state": "error",
                    "authenticated": bool(self.keyless_auth_manager.get_saved_copilot_token()),
                    "detail": "No se pudo comprobar la sesiÃ³n de Copilot.",
                    "hint": "Comprueba tu conexiÃ³n y vuelve a intentarlo.",
                }
            data["name"] = "GitHub Copilot"
            data["models_count"] = len(
                self.capability_registry.get_models_for_provider("copilot")
            ) if self.capability_registry else 0
            return data

        async def opencode_status() -> dict:
            provider = self.provider_registry.get_registered_provider("opencode")
            if not provider or not hasattr(provider, "status"):
                return {
                    "provider_id": "opencode",
                    "state": "unsupported",
                    "running": False,
                    "detail": "El proveedor OpenCode no estÃ¡ registrado.",
                }
            try:
                data = await asyncio.wait_for(provider.status(), timeout=70)
            except Exception as exc:
                logger.debug("OpenCode status probe failed: %s", exc)
                data = {
                    "provider_id": "opencode",
                    "state": "disconnected",
                    "running": False,
                    "detail": "No se pudo comprobar el servicio de OpenCode.",
                    "hint": "Inicia el servicio desde HELIX o ejecuta `opencode service start`.",
                }
            data["name"] = "OpenCode"
            data["models_count"] = len(
                self.capability_registry.get_models_for_provider("opencode")
            ) if self.capability_registry else 0
            return data

        async def claude_status() -> dict:
            provider = self.provider_registry.get_registered_provider("claude_code")
            if not provider or not hasattr(provider, "status"):
                return {
                    "provider_id": "claude_code",
                    "state": "unsupported",
                    "running": False,
                    "detail": "El proveedor Claude Code no estÃ¡ registrado.",
                }
            try:
                data = await asyncio.wait_for(provider.status(), timeout=15)
            except Exception as exc:
                logger.debug("Claude Code status probe failed: %s", exc)
                data = {
                    "provider_id": "claude_code",
                    "state": "unsupported",
                    "running": False,
                    "detail": "No se pudo comprobar Claude Code.",
                }
            data["name"] = "Claude Code"
            data["models_count"] = len(
                self.capability_registry.get_models_for_provider("claude_code")
            ) if self.capability_registry else 0
            return data

        async def codex_status() -> dict:
            if not self.keyless_auth_manager:
                return {
                    "provider_id": "openai_codex",
                    "state": "unsupported",
                    "detail": "El gestor de sesiones no estÃ¡ disponible.",
                }
            try:
                data = self.keyless_auth_manager.codex_status().as_dict()
            except Exception as exc:
                logger.debug("Codex status probe failed: %s", exc)
                data = {
                    "provider_id": "openai_codex",
                    "state": "error",
                    "detail": "No se pudo leer la sesiÃ³n de Codex.",
                }
            data["name"] = "OpenAI (Codex)"
            data["has_manual_token"] = bool(
                self.keyless_auth_manager.get_saved_codex_token()
            )
            expiry = self.keyless_auth_manager.get_codex_token_expiry()
            data["expires_in"] = (expiry or {}).get("expires_in")
            data["codex_desktop_installed"] = (
                self.keyless_auth_manager.is_codex_desktop_installed()
            )
            data["models_count"] = len(
                self.capability_registry.get_models_for_provider("openai_codex")
            ) if self.capability_registry else 0
            return data

        async def antigravity_status() -> dict:
            provider = self.provider_registry.get_registered_provider("antigravity")
            if not provider or not hasattr(provider, "status"):
                return {
                    "provider_id": "antigravity",
                    "state": "unsupported",
                    "running": False,
                    "detail": "El proveedor Antigravity no estÃ¡ registrado.",
                }
            try:
                data = await asyncio.wait_for(provider.status(), timeout=15)
            except Exception as exc:
                logger.debug("Antigravity status probe failed: %s", exc)
                data = {
                    "provider_id": "antigravity",
                    "state": "disconnected",
                    "running": False,
                    "detail": "No se pudo comprobar Antigravity.",
                }
            data["name"] = "Google Antigravity"
            data["models_count"] = len(
                self.capability_registry.get_models_for_provider("antigravity")
            ) if self.capability_registry else 0
            return data

        results = await asyncio.gather(
            copilot_status(),
            opencode_status(),
            claude_status(),
            codex_status(),
            antigravity_status(),
            return_exceptions=True,
        )
        for provider_id, result in zip(
            ("copilot", "opencode", "claude_code", "openai_codex", "antigravity"), results
        ):
            if isinstance(result, Exception):
                logger.debug("Keyless status for %s failed: %s", provider_id, result)
                status[provider_id] = {
                    "provider_id": provider_id,
                    "state": "error",
                    "detail": "No se pudo comprobar este proveedor.",
                }
            else:
                status[provider_id] = result

        # The probes above populate each provider's live catalog; re-register it
        # so the model selector matches what the account can actually use.
        await self._refresh_models_async()
        if self.capability_registry:
            for provider_id, data in status.items():
                data["models_count"] = len(
                    self.capability_registry.get_models_for_provider(provider_id)
                )
        return status

    async def _disconnect_keyless_provider(self, payload: dict) -> dict:
        """Sign out from a keyless provider and drop its registered models."""
        provider_id = payload.get("provider_id")
        target = payload.get("target") or payload.get("integration")

        if provider_id == "copilot":
            if not self.keyless_auth_manager:
                return {"status": "error", "message": "KeylessAuthManager no disponible"}
            self.keyless_auth_manager.clear_copilot_auth()
        elif provider_id == "openai_codex":
            if not self.keyless_auth_manager:
                return {"status": "error", "message": "KeylessAuthManager no disponible"}
            self.keyless_auth_manager.clear_codex_auth()
        elif provider_id == "opencode":
            provider = self.provider_registry.get_registered_provider("opencode")
            if not provider or not hasattr(provider, "sign_out"):
                return {"status": "error", "message": "Proveedor OpenCode no disponible"}
            result = await provider.sign_out(target)
            if not result.get("ok"):
                return {
                    "status": "error",
                    "provider_id": provider_id,
                    "message": result.get("error") or result.get("output") or "No se pudo cerrar la sesiÃ³n.",
                }
        elif provider_id == "claude_code":
            return {
                "status": "unsupported",
                "provider_id": provider_id,
                "message": "Claude Code no expone una sesiÃ³n que HELIX pueda cerrar.",
            }
        elif provider_id == "antigravity":
            provider = self.provider_registry.get_registered_provider("antigravity")
            if provider and hasattr(provider, "logout"):
                provider.logout()
            else:
                from pathlib import Path
                import os

                path = Path(os.path.expanduser("~")) / ".helix" / "antigravity.json"
                if path.exists():
                    path.unlink()
        else:
            return {"status": "error", "message": f"Proveedor desconocido: {provider_id}"}

        await self._refresh_models_async(provider_id)
        if callable(self.credentials_updated_callback):
            self.credentials_updated_callback()
        return {"status": "disconnected", "provider_id": provider_id}

    async def _save_codex_auth(self, payload: dict) -> dict:
        """Save a Codex OAuth token or OpenAI API key directly."""
        token = payload.get("token")
        if not token or not isinstance(token, str) or not token.strip():
            raise ValueError("A non-empty token is required.")
        if not self.keyless_auth_manager:
            return {"status": "error", "message": "KeylessAuthManager no disponible"}
        self.keyless_auth_manager.save_codex_token(token.strip())
        await self._refresh_models_async("openai_codex")
        if callable(self.credentials_updated_callback):
            self.credentials_updated_callback()
        return {
            "status": "saved",
            "provider_id": "openai_codex",
            "message": "Token de OpenAI guardado.",
        }

    async def _connect_codex_desktop(self) -> dict:
        """Detect and reuse the Codex Desktop session from ~/.codex/auth.json."""
        if not self.keyless_auth_manager:
            return {"status": "error", "message": "Keyless auth manager not available."}

        installed = self.keyless_auth_manager.is_codex_desktop_installed()
        if not installed:
            return {
                "status": "not_installed",
                "message": "Codex Desktop no estÃ¡ instalado. DescÃ¡rgalo en openai.com/codex.",
            }

        token = await self.keyless_auth_manager.get_codex_desktop_token_or_refresh()
        if not token:
            error = getattr(self.keyless_auth_manager, "codex_last_error", None) or {}
            return {
                "status": "not_logged_in",
                "message": error.get("message")
                or "Codex Desktop estÃ¡ instalado pero no hay sesiÃ³n activa. Abre Codex e inicia sesiÃ³n.",
                "hint": error.get("hint", ""),
            }

        user_info = self.keyless_auth_manager.get_codex_desktop_user_info()
        await self._refresh_models_async("openai_codex")
        if callable(self.credentials_updated_callback):
            self.credentials_updated_callback()
        account = (user_info or {}).get("email") or (user_info or {}).get("name")
        return {
            "status": "connected",
            "provider_id": "openai_codex",
            "user_info": user_info,
            "message": f"Conectado como {account or 'usuario de OpenAI'}.",
        }

    async def _refresh_codex_desktop_token(self) -> dict:
        """Force-refresh the Codex Desktop access_token using the refresh_token."""
        if not self.keyless_auth_manager:
            return {"status": "error", "message": "Keyless auth manager not available."}

        token = await self.keyless_auth_manager.refresh_codex_desktop_token()
        if token:
            await self._refresh_models_async("openai_codex")
            if callable(self.credentials_updated_callback):
                self.credentials_updated_callback()
            return {"status": "refreshed", "provider_id": "openai_codex"}
        error = getattr(self.keyless_auth_manager, "codex_last_error", None) or {}
        return {
            "status": "error",
            "message": error.get("message")
            or "No se pudo renovar el token. Abre Codex Desktop e inicia sesiÃ³n de nuevo.",
            "hint": error.get("hint", ""),
        }

    async def _connect_antigravity(self) -> dict:
        """Start Google OAuth for Antigravity without blocking the IPC call.

        ``AntigravityProvider.login`` opens the browser and waits for the
        localhost callback, so it runs as a background task. The settings UI
        polls GET_KEYLESS_PROVIDER_STATUS until the state becomes connected.
        """
        provider = self.provider_registry.get_registered_provider("antigravity")
        if not provider or not hasattr(provider, "login"):
            return {
                "status": "unsupported",
                "provider_id": "antigravity",
                "message": "El proveedor Antigravity no estÃ¡ registrado.",
            }
        if getattr(provider, "has_session", lambda: False)():
            return {
                "status": "connected",
                "provider_id": "antigravity",
                "message": "Antigravity ya tiene una sesiÃ³n activa.",
            }
        task = getattr(self, "_antigravity_login_task", None)
        if task is not None and not task.done():
            return {
                "status": "pending",
                "provider_id": "antigravity",
                "message": "Ya hay un inicio de sesiÃ³n en curso. Completa la autorizaciÃ³n en el navegador.",
            }

        async def run_login() -> None:
            try:
                await provider.login()
                await self._refresh_models_async("antigravity")
                if callable(self.credentials_updated_callback):
                    self.credentials_updated_callback()
            except Exception as exc:  # pragma: no cover - network/browser path
                logger.warning("Antigravity OAuth failed: %s", exc)

        self._antigravity_login_task = asyncio.create_task(run_login())
        return {
            "status": "pending",
            "provider_id": "antigravity",
            "message": "Se abriÃ³ el navegador. Autoriza tu cuenta de Google y vuelve a HELIX.",
        }
