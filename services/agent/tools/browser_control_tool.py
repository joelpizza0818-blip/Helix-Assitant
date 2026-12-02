from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

try:
    from ..browser.recovery_controller import BrowserRecoveryController
    from ..browser.state_validator import BrowserStateValidator
except ImportError:
    from browser.recovery_controller import BrowserRecoveryController
    from browser.state_validator import BrowserStateValidator

from .base_tool import BaseTool, ToolResult
from .permission_utils import (
    has_consequential_action_text,
    has_sensitive_input_target_text,
    is_search_input_target,
)
try:
    from ..core.browser_page_context import update_current_page
except ImportError:
    from core.browser_page_context import update_current_page

logger = logging.getLogger(__name__)

# Singleton or managed browser session
_active_browser_session = None
_active_extension_session_id: str | None = None
_active_extension_session_url: str | None = None
# Set when a browser action cannot be followed by a verified page snapshot.
# While it is set, no further browser action is allowed: the agent must stop
# and report the Companion diagnostic instead of opening more sites.
_extension_snapshot_failure: str | None = None
# Un bridge que acepta la conexión pero no responde no debe bloquear al agente
# durante minutos: /control hace trabajo de página; el resto son sondeos cortos.
_EXTENSION_CONTROL_TIMEOUT_S = 30
_EXTENSION_STATUS_TIMEOUT_S = 10


def _is_valid_extension_session_id(session_id: Any) -> bool:
    """Misma regla para ids del modelo y para ids devueltos por el bridge."""

    return (
        isinstance(session_id, str)
        and bool(session_id)
        and session_id.isdecimal()
        and len(session_id) <= 20
    )


def _uses_companion_extension() -> bool:
    """Resolve the active browser route from the authoritative runtime mode."""

    mode = os.environ.get("HELIX_BROWSER_CONTROL_MODE")
    if mode in {"extension", "playwright"}:
        return mode == "extension"
    try:
        from ..browser.browser_session import BrowserSession
    except ImportError:
        from browser.browser_session import BrowserSession
    return BrowserSession.default_browser_target == "main"


def reset_extension_bridge_health() -> None:
    global _extension_snapshot_failure
    _extension_snapshot_failure = None


def _e2e_capture_enabled() -> bool:
    return (
        os.environ.get("HELIX_BROWSER_E2E_VERIFY", "").strip().lower()
        in {"1", "true", "yes"}
        and bool(os.environ.get("HELIX_BROWSER_E2E_CAPTURE_DIR", "").strip())
    )


def _write_e2e_screenshot(action: str, screenshot_bytes: bytes) -> str | None:
    if not _e2e_capture_enabled() or not isinstance(screenshot_bytes, bytes):
        return None
    capture_dir = Path(os.environ["HELIX_BROWSER_E2E_CAPTURE_DIR"])
    try:
        capture_dir.mkdir(parents=True, exist_ok=True)
        safe_action = re.sub(r"[^a-zA-Z0-9_-]+", "_", action).strip("_") or "action"
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = capture_dir / f"{stamp}_{safe_action}.jpg"
        path.write_bytes(screenshot_bytes)
        return str(path)
    except OSError as exc:
        logger.warning("Could not save E2E browser screenshot: %s", exc)
        return None


def _mark_extension_snapshot_failure(action: str, error: str) -> str:
    global _extension_snapshot_failure
    detail = str(error)[:400]
    _extension_snapshot_failure = (
        f"Stop this web investigation: the browser snapshot bridge failed after "
        f"'{action}' ({detail}). Do not open another site. Reload the HELIX "
        "Companion extension, verify the pairing, and retry only after a page "
        "snapshot is available again."
    )
    return _extension_snapshot_failure


def set_active_extension_session(session_id: str, url: str) -> None:
    global _active_extension_session_id, _active_extension_session_url
    if not _is_valid_extension_session_id(session_id):
        raise ValueError("The active browser session ID is invalid.")
    parsed_url = urlparse(url)
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
        raise ValueError("The active browser session URL is invalid.")
    _active_extension_session_id = session_id
    _active_extension_session_url = url
    reset_extension_bridge_health()


def update_active_extension_session_url(url: str) -> None:
    global _active_extension_session_url
    if _active_extension_session_id is None:
        return
    parsed_url = urlparse(url)
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
        raise ValueError("The active browser session URL is invalid.")
    if parsed_url.username is not None or parsed_url.password is not None:
        return
    _active_extension_session_url = url


class BrowserControlTool(BaseTool):
    """Direct browser automation control tool (Operator mode for HELIX).

    Allows HELIX to navigate the web, click elements, fill forms, scroll,
    press keys, capture screenshots, and read interactive web pages directly.
    """

    @property
    def name(self) -> str:
        return "browser_control"

    @property
    def description(self) -> str:
        if _uses_companion_extension():
            target_description = (
                "Control the user's main Chrome or Edge profile through the paired HELIX browser companion. "
                "The companion uses Chrome's debugger transport for the selected personal-browser tab and can access "
                "its active page and signed-in session. Do not claim the browser is isolated."
            )
        else:
            target_description = (
                "Control a dedicated Playwright browser session using an isolated HELIX profile. "
                "The installed Chrome/Edge choice launches with a separate HELIX profile; it does not attach to the user's normal browser profile."
            )
        return (
            target_description + " A virtual orange cursor and border show HELIX actions in the controlled viewport. "
            "The profile preserves cookies and site state across sessions. Navigate, inspect the page controls, "
            "click/fill using the exact CSS selector shown in the latest snapshot, text=Visible label for clicks, "
            "or label=Form label for inputs; drag, scroll, or use fresh screenshot coordinates. "
            "For coordinate clicks, double-clicks, or drags, describe a consequential target using its visible label. "
            "Opening a site reuses a matching tab; HELIX keeps its current path only when the full origin (scheme, hostname, and port) matches. "
            "Only one tab is managed per task: create_own_tab replaces that tab instead of accumulating tabs and is closed if no snapshot can be verified. "
            "If the page snapshot fails, stop the investigation and report the Companion diagnostic; do not open other sites. "
            "Typing does not submit by default; submit only when the user requested it. Ask before sending, "
            "publishing, purchasing, deleting, or other irreversible actions. After a browser failure, inspect the current "
            "page before taking another action; HELIX will not replay an action whose result may be uncertain."
        )

    @property
    def permission_level(self) -> str:
        return "LOW_RISK"

    def permission_level_for(self, params: Dict[str, Any]) -> str:
        action = params.get("action")
        target_description = params.get("target_description")
        selector = params.get("selector")
        if action == "type":
            target = " ".join(
                value
                for value in (selector, target_description)
                if isinstance(value, str)
            )
            if has_sensitive_input_target_text(target):
                return "EXECUTE"
            if params.get("submit") is True and not is_search_input_target(target):
                return "EXECUTE"
        if (
            action == "press_key"
            and str(params.get("key", "Enter")).casefold() == "enter"
            and (
                not isinstance(target_description, str)
                or not target_description.strip()
                or has_consequential_action_text(target_description)
                or has_sensitive_input_target_text(target_description)
            )
        ):
            return "EXECUTE"
        if (
            action == "press_key"
            and has_consequential_action_text(target_description)
        ):
            return "EXECUTE"
        selector_action = action in {"click", "type"}
        visual_action = action in {"click_at", "double_click_at", "drag"}
        if (
            selector_action
            and has_consequential_action_text(selector)
        ) or (
            visual_action
            and has_consequential_action_text(target_description)
        ):
            return "EXECUTE"
        return self.permission_level

    @property
    def requires_confirmation(self) -> bool:
        # Confirmation is driven by ``permission_level_for`` and the session
        # approval store. A static flag here forced a prompt before every
        # browser call (including reads) and stole focus from the browser,
        # which in turn broke page snapshots.
        return False

    def get_schema(self) -> Dict[str, Any]:
        actions = [
            "navigate",
            "create_own_tab",
            "click",
            "move_mouse",
            "click_at",
            "double_click_at",
            "drag",
            "type",
            "scroll",
            "scroll_at",
            "press_key",
            "screenshot",
            "get_content",
            "go_back",
            "refresh",
            "close",
        ]
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": actions,
                    "description": (
                        "The browser action to perform. Use navigate to reuse the single HELIX-managed tab. "
                        "create_own_tab only replaces that tab: it is closed automatically when no page "
                        "snapshot can be verified. After a snapshot failure, stop and report the diagnostic "
                        "instead of trying other websites."
                    ),
                },
                "url": {
                    "type": "string",
                    "description": "The website URL to navigate to (e.g., https://google.com).",
                },
                "selector": {
                    "type": "string",
                    "description": (
                        "Copy the exact selector provided by the latest page snapshot, "
                        "use text=Visible label for clicks, or label=Form label for inputs. "
                        "Do not use a list position."
                    ),
                },
                "x": {
                    "type": "integer",
                    "description": "Horizontal page coordinate in CSS pixels.",
                },
                "y": {
                    "type": "integer",
                    "description": "Vertical page coordinate in CSS pixels.",
                },
                "end_x": {
                    "type": "integer",
                    "description": "Horizontal destination coordinate for a drag.",
                },
                "end_y": {
                    "type": "integer",
                    "description": "Vertical destination coordinate for a drag.",
                },
                "button": {
                    "type": "string",
                    "enum": ["left", "right", "middle"],
                    "description": "Mouse button for click_at or drag (default: left).",
                },
                "text": {
                    "type": "string",
                    "description": "The text to type into the selected input field.",
                },
                "submit": {
                    "type": "boolean",
                    "description": "Press Enter after filling only when the user asked to submit (default: false).",
                },
                "direction": {
                    "type": "string",
                    "enum": ["down", "up", "left", "right"],
                    "description": "Direction to scroll (default: 'down').",
                },
                "amount": {
                    "type": "integer",
                    "description": "Number of pixels to scroll (default: 500).",
                },
                "key": {
                    "type": "string",
                    "description": "Key name to press (e.g., 'Enter', 'Tab', 'Escape').",
                },
                "target_description": {
                    "type": "string",
                    "description": (
                        "Visible label or purpose of a coordinate action's target "
                        "or the focused control for a non-Enter key action, when "
                        "consequential."
                    ),
                },
            },
            "required": ["action"],
        }

    def validate_params(self, params: Dict[str, Any]) -> bool:
        if not isinstance(params, dict):
            return False
        action = params.get("action")
        target_description = params.get("target_description")
        if target_description is not None and (
            not isinstance(target_description, str)
            or len(target_description) > 300
        ):
            return False
        allowed = {
            "navigate", "create_own_tab", "click", "move_mouse", "click_at", "double_click_at",
            "drag", "type", "scroll", "scroll_at", "press_key", "screenshot",
            "get_content", "go_back", "refresh", "close",
        }
        if action not in allowed:
            return False
        coordinate_actions = {
            "move_mouse", "click_at", "double_click_at", "scroll_at",
        }
        if action in coordinate_actions or action == "drag":
            coordinate_keys = ["x", "y"]
            if action == "drag":
                coordinate_keys.extend(["end_x", "end_y"])
            if any(
                not isinstance(params.get(key), int)
                or isinstance(params.get(key), bool)
                or not 0 <= params[key] <= 10000
                for key in coordinate_keys
            ):
                return False
            if action in {"click_at", "double_click_at", "drag"} and params.get("button", "left") not in {
                "left", "right", "middle",
            }:
                return False
            if action == "scroll_at":
                direction = params.get("direction", "down")
                amount = params.get("amount", 500)
                return (
                    direction in {"up", "down", "left", "right"}
                    and isinstance(amount, int)
                    and not isinstance(amount, bool)
                    and 1 <= amount <= 3000
                )
            return True
        if action in {"navigate", "create_own_tab"}:
            url = params.get("url")
            if not isinstance(url, str) or not url.strip():
                return False
            candidate = url.strip()
            if "://" not in candidate:
                authority = candidate.split("/", 1)[0]
                if ":" in authority and not authority.startswith("["):
                    host, _, port = authority.partition(":")
                    if not host or not port.isdecimal() or not 1 <= int(port) <= 65535:
                        return False
                candidate = f"https://{candidate}"
            parsed = urlparse(candidate)
            try:
                port = parsed.port
            except ValueError:
                return False
            return (
                parsed.scheme in {"http", "https"}
                and bool(parsed.hostname)
                and parsed.username is None
                and parsed.password is None
                and (port is None or 1 <= port <= 65535)
            )
        if action in {"click", "type"}:
            if not isinstance(params.get("selector"), str) or not params["selector"].strip():
                return False
            if action == "type":
                return isinstance(params.get("text"), str) and isinstance(
                    params.get("submit", False), bool
                )
            return True
        if action == "scroll":
            direction = params.get("direction", "down")
            amount = params.get("amount", 500)
            return (
                direction in {"up", "down", "left", "right"}
                and isinstance(amount, int)
                and not isinstance(amount, bool)
                and 1 <= amount <= 3000
            )
        if action == "press_key":
            return isinstance(params.get("key", "Enter"), str) and bool(
                params.get("key", "Enter").strip()
            )
        return True

    async def _get_or_create_session(self):
        global _active_browser_session
        try:
            from ..browser.browser_session import BrowserSession
        except ImportError:
            from browser.browser_session import BrowserSession
        if _active_browser_session is not None:
            matches_defaults = getattr(_active_browser_session, "matches_defaults", None)
            configuration_changed = callable(matches_defaults) and not matches_defaults()
            if not _active_browser_session.is_running() or configuration_changed:
                try:
                    await _active_browser_session.stop()
                finally:
                    _active_browser_session = None
        if _active_browser_session is None:
            session = BrowserSession()
            await session.start()
            _active_browser_session = session
        return _active_browser_session

    async def capture_live_frame(self) -> bytes | None:
        if _active_extension_session_id is not None:
            result = await self._extension_command({
                "action": "screenshot",
                "session_id": _active_extension_session_id,
            })
            data_url = result.get("data_url") if isinstance(result, dict) else None
            prefix = "data:image/jpeg;base64,"
            if not isinstance(data_url, str) or not data_url.startswith(prefix):
                raise RuntimeError(
                    "The browser companion did not return a valid screenshot."
                )
            return base64.b64decode(data_url[len(prefix):], validate=True)

        if _active_browser_session is None or not _active_browser_session.is_running():
            return None
        return await _active_browser_session.screenshot()

    @staticmethod
    def _extension_request(method: str, path: str, payload: dict | None = None) -> dict:
        token = os.environ.get("HELIX_BROWSER_EXTENSION_TOKEN", "")
        if not re.fullmatch(r"[a-f0-9]{64}", token):
            raise RuntimeError(
                "The paired browser extension is not configured. Open HELIX Toolbox "
                "and pair the Desktop Companion extension."
            )
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = Request(
            f"http://127.0.0.1:47831{path}",
            data=body,
            headers={
                "Authorization": f"Bearer {token}",
                **({"Content-Type": "application/json"} if body is not None else {}),
            },
            method=method,
        )
        try:
            timeout = (
                _EXTENSION_CONTROL_TIMEOUT_S
                if path == "/control"
                else _EXTENSION_STATUS_TIMEOUT_S
            )
            with urlopen(request, timeout=timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            try:
                message = json.loads(detail).get("error", detail)
            except json.JSONDecodeError:
                message = detail or str(error)
            raise RuntimeError(f"Browser companion request failed: {message}") from error
        except (URLError, TimeoutError, OSError) as error:
            raise RuntimeError(
                "The local browser companion is unavailable. Restart HELIX Desktop "
                "and verify the extension bridge."
            ) from error
        if not isinstance(result, dict):
            raise RuntimeError("The browser companion returned an invalid response.")
        return result

    async def _extension_command_raw(self, command: dict) -> Any:
        result = await asyncio.to_thread(
            self._extension_request,
            "POST",
            "/control",
            command,
        )
        if result.get("ok") is not True:
            raise RuntimeError(str(result.get("error", "Browser command failed.")))
        return result.get("result")

    async def _extension_command(self, command: dict) -> Any:
        global _active_extension_session_id, _active_extension_session_url
        try:
            return await self._extension_command_raw(command)
        except RuntimeError as error:
            if (
                command.get("session_id") is None
                or "not managed" not in str(error).casefold()
                or not _active_extension_session_url
            ):
                raise

            opened = await self._extension_command_raw({
                "action": "open_session",
                "url": _active_extension_session_url,
            })
            if (
                not isinstance(opened, dict)
                or not _is_valid_extension_session_id(opened.get("session_id"))
                or not isinstance(opened.get("url"), str)
            ):
                raise RuntimeError("The browser companion could not restore the selected HELIX tab.")
            _active_extension_session_id = opened["session_id"]
            _active_extension_session_url = opened["url"]
            raise RuntimeError(
                "The managed browser tab was reopened after session loss. "
                "The original action was not retried; verify the page before "
                "issuing a new action."
            ) from error

    @staticmethod
    def _extension_action_details(command_result: Any) -> Dict[str, Any]:
        if not isinstance(command_result, dict):
            return {}
        return {
            k: v
            for k, v in (
                ("verified", command_result.get("verified")),
                ("action_warning", command_result.get("warning")),
            )
            if v is not None
        }

    @staticmethod
    def _adopt_new_tab_from_result(command_result: Any) -> str | None:
        """If the extension auto-adopted a new tab (opened by a click), update
        the global session so the follow-up snapshot targets the new tab.

        Returns the new session_id string, or None when no tab switch occurred.
        """
        global _active_extension_session_id, _active_extension_session_url
        if not isinstance(command_result, dict):
            return None
        if "new_session_id" not in command_result:
            return None
        new_id = command_result.get("new_session_id")
        if new_id is None:
            return None
        if not _is_valid_extension_session_id(new_id):
            raise RuntimeError("The browser companion returned an invalid session ID.")
        new_url = command_result.get("new_session_url")
        _active_extension_session_id = new_id
        if isinstance(new_url, str) and new_url:
            _active_extension_session_url = new_url
        logger.info(
            "HELIX browser: nueva pestaña adoptada automáticamente (session_id=%s url=%s)",
            new_id,
            new_url,
        )
        return new_id

    async def _extension_result(
        self,
        action: str,
        *,
        session_id: str,
        include_page: bool = True,
        include_screenshot: bool = False,
        strict_page: bool = False,
        require_page: bool = False,
        **details: Any,
    ) -> ToolResult:
        global _active_extension_session_url
        output = {"action": action, **details}
        snapshot_ok = False
        if include_page:
            try:
                page = await self._extension_command({
                    "action": "snapshot",
                    "session_id": session_id,
                })
                page_data = self._parse_extension_page(page)
            except RuntimeError as error:
                diagnostic = _mark_extension_snapshot_failure(action, str(error))
                if strict_page or require_page:
                    raise RuntimeError(diagnostic) from error
                # A successful action must not be reported as a failure just
                # because the follow-up read could not be published, but the
                # bridge is now unhealthy and the next action is blocked.
                logger.warning("HELIX browser page unavailable after %s.", action)
                output["page_status"] = "unavailable"
                output["page_warning"] = diagnostic
            else:
                snapshot_ok = True
                reset_extension_bridge_health()
                _active_extension_session_url = page_data["_url"]
                output.update(page_data["page_output"])
        if include_screenshot:
            try:
                screenshot = await self._extension_command({
                    "action": "screenshot",
                    "session_id": session_id,
                })
                data_url = screenshot.get("data_url") if isinstance(screenshot, dict) else None
                if not isinstance(data_url, str) or not data_url.startswith(
                    "data:image/jpeg;base64,"
                ):
                    raise RuntimeError(
                        "The browser companion did not return a valid screenshot."
                    )
                screenshot_bytes = base64.b64decode(
                    data_url.split(",", 1)[1],
                    validate=True,
                )
            except (RuntimeError, ValueError, binascii.Error) as error:
                logger.warning(
                    "HELIX browser screenshot unavailable for %s (%s).",
                    action,
                    type(error).__name__,
                )
                if action == "screenshot":
                    return ToolResult(
                        success=False,
                        output=None,
                        error=(
                            "The page snapshot was captured, but Chrome could not return a "
                            "screenshot. The browser session remains available; use the page "
                            "snapshot instead."
                        ),
                    )
                output["screenshot_status"] = "unavailable"
                output["screenshot_warning"] = (
                    "Screenshot unavailable; the page snapshot is still available."
                )
            else:
                output["mime_type"] = "image/jpeg"
                output["screenshot_bytes"] = screenshot_bytes
                output["screenshot_status"] = "captured"
        if action == "type" and "verified" not in output:
            # El bridge no informó de verificación: solo la captura posterior
            # puede acreditarla. Si no hubo snapshot, queda como no verificada.
            output["verified"] = snapshot_ok
        if output.get("verified") is False and output.get("page_status") == "unavailable":
            return ToolResult(
                success=False,
                output=output,
                error=str(
                    output.get("action_warning")
                    or output.get("page_warning")
                    or f"The browser action '{action}' could not be verified."
                ),
            )
        return ToolResult(success=True, output=output)

    @staticmethod
    def _extension_page_unavailable(result: ToolResult) -> bool:
        output = result.output
        return (
            isinstance(output, dict)
            and output.get("page_status") == "unavailable"
        )

    def _parse_extension_page(self, page: Any) -> Dict[str, Any]:
        """Validate a page snapshot and build the agent-facing page output."""

        if not isinstance(page, dict):
            raise RuntimeError("The browser companion returned an invalid page snapshot.")
        title = page.get("title")
        page_url = page.get("url")
        raw_text = page.get("text")
        captured_at = page.get("captured_at")
        links = page.get("links", [])
        forms = page.get("forms", [])
        if (
            not isinstance(title, str)
            or len(title) > 500
            or not isinstance(page_url, str)
            or len(page_url) > 4096
            or urlparse(page_url).scheme not in {"http", "https"}
            or not isinstance(raw_text, str)
            or len(raw_text) > 80000
            or not isinstance(links, list)
            or len(links) > 120
            or not isinstance(forms, list)
            or len(forms) > 80
        ):
            raise RuntimeError("The browser companion returned an invalid page snapshot.")
        if not isinstance(captured_at, str):
            captured_at = datetime.now(timezone.utc).isoformat()

        safe_links = []
        for link in links:
            if not isinstance(link, dict):
                continue
            link_text = link.get("text")
            link_url = link.get("url")
            if (
                isinstance(link_text, str)
                and len(link_text) <= 300
                and isinstance(link_url, str)
                and len(link_url) <= 4096
                and urlparse(link_url).scheme in {"http", "https"}
            ):
                safe_links.append({"text": link_text, "url": link_url})

        safe_forms = []
        for form in forms:
            if not isinstance(form, dict):
                continue
            label = form.get("label")
            field_type = form.get("type")
            if (
                isinstance(label, str)
                and len(label) <= 300
                and isinstance(field_type, str)
                and len(field_type) <= 40
            ):
                safe_forms.append({"label": label, "type": field_type})

        controls = [
            control for control in page.get("controls", [])[:80]
            if isinstance(control, dict)
        ]
        update_current_page({
            "title": title,
            "url": page_url,
            "text": raw_text,
            "links": safe_links,
            "forms": safe_forms,
            "captured_at": captured_at,
        })
        truncated = len(raw_text) > 12000
        return {
            "_url": page_url,
            "page_output": {
                "page": {
                    "title": title,
                    "url": page_url,
                    "text": (
                        raw_text[:12000]
                        + "\n[...Page text truncated at 12 000 chars. Use scroll or get_content to read more.]"
                        if truncated
                        else raw_text
                    ),
                    "links": safe_links[:50],
                    "forms": safe_forms[:50],
                    "controls": controls,
                }
            },
        }

    async def _execute_with_extension(self, params: Dict[str, Any]) -> ToolResult:
        global _active_extension_session_id, _active_extension_session_url, _extension_snapshot_failure
        action = params["action"]
        supported = {
            "navigate", "create_own_tab", "click", "click_at", "double_click_at", "drag", "move_mouse",
            "type", "scroll", "scroll_at", "press_key", "go_back", "refresh",
            "get_content", "screenshot", "close",
        }
        if action not in supported:
            return ToolResult(
                success=False,
                output=None,
                error=(
                    f"Browser action '{action}' is not supported in the paired browser tab. "
                    "Use semantic controls from get_content instead."
                ),
            )

        if action != "close" and _extension_snapshot_failure:
            return ToolResult(success=False, output=None, error=_extension_snapshot_failure)

        previous_id = _active_extension_session_id
        previous_url = _active_extension_session_url

        status = await asyncio.to_thread(
            self._extension_request,
            "GET",
            "/status",
        )
        if status.get("connected") is not True:
            raise RuntimeError(
                "Main browser control is enabled, but the HELIX Desktop Companion is not connected. "
                "Open Toolbox > Browser Companion, install or reload the extension, save the pairing token, "
                "and use Test connection before retrying. The isolated Playwright browser is not used in this mode."
            )

        if action == "close":
            session_id = _active_extension_session_id
            if session_id is not None:
                await self._extension_command({
                    "action": "close",
                    "session_id": session_id,
                })
                _active_extension_session_id = None
                _active_extension_session_url = None
            reset_extension_bridge_health()
            return ToolResult(success=True, output={"action": action, "status": "closed"})

        if action == "create_own_tab":
            url = params["url"].strip()
            if not url.startswith(("http://", "https://")):
                url = f"https://{url}"
            if _active_extension_session_id is not None:
                # Only one tab is managed per task. Opening a fresh tab for
                # every source is what left the browser full of dead pages.
                opened = await self._extension_command({
                    "action": "navigate",
                    "session_id": _active_extension_session_id,
                    "url": url,
                })
                actual_url = opened.get("url", url) if isinstance(opened, dict) else url
                _active_extension_session_url = actual_url
                return await self._extension_result(
                    action,
                    session_id=_active_extension_session_id,
                    include_screenshot=True,
                    url=actual_url,
                    require_page=True,
                    reused_managed_tab=True,
                )
            try:
                opened = await self._extension_command({"action": "create_own_tab", "url": url})
            except RuntimeError as error:
                if "snapshot" in str(error).casefold():
                    raise RuntimeError(
                        _mark_extension_snapshot_failure(action, str(error))
                    ) from error
                raise
            if (
                not isinstance(opened, dict)
                or not _is_valid_extension_session_id(opened.get("session_id"))
            ):
                raise RuntimeError("The browser companion could not create a new tab.")
            new_session_id = opened["session_id"]
            previous_id = _active_extension_session_id
            previous_url = _active_extension_session_url
            _active_extension_session_id = new_session_id
            _active_extension_session_url = opened.get("url", url)
            try:
                return await self._extension_result(
                    action,
                    session_id=new_session_id,
                    include_screenshot=True,
                    url=_active_extension_session_url,
                    require_page=True,
                )
            except RuntimeError as error:
                # The extension closes its own tab on a missing snapshot;
                # close defensively in case an older extension did not.
                try:
                    await self._extension_command({
                        "action": "close",
                        "session_id": new_session_id,
                    })
                except RuntimeError:
                    logger.debug("The failed HELIX tab was already closed.")
                _active_extension_session_id = previous_id
                _active_extension_session_url = previous_url
                return ToolResult(success=False, output=None, error=str(error))

        if action == "navigate":
            url = params["url"].strip()
            if not url.startswith(("http://", "https://")):
                url = f"https://{url}"
            actual_url = url
            if _active_extension_session_id is None:
                try:
                    opened = await self._extension_command({
                        "action": "open_session",
                        "url": url,
                    })
                except RuntimeError as error:
                    if "snapshot" in str(error).casefold():
                        raise RuntimeError(
                            _mark_extension_snapshot_failure(action, str(error))
                        ) from error
                    raise
                if (
                    not isinstance(opened, dict)
                    or not _is_valid_extension_session_id(opened.get("session_id"))
                    or not isinstance(opened.get("url"), str)
                ):
                    raise RuntimeError("The browser companion could not open a HELIX tab.")
                previous_id = _active_extension_session_id
                previous_url = _active_extension_session_url
                _active_extension_session_id = opened["session_id"]
                _active_extension_session_url = opened["url"]
                actual_url = opened["url"]
            else:
                previous_id = _active_extension_session_id
                previous_url = _active_extension_session_url
                navigated = await self._extension_command({
                    "action": "navigate",
                    "session_id": _active_extension_session_id,
                    "url": url,
                })
                if isinstance(navigated, dict) and isinstance(navigated.get("url"), str):
                    actual_url = navigated["url"]
                    _active_extension_session_url = navigated["url"]
            result = await self._extension_result(
                action,
                session_id=_active_extension_session_id,
                include_screenshot=True,
                url=actual_url,
            )
            if result.success or not self._extension_page_unavailable(result):
                return result
            _active_extension_session_id = previous_id
            _active_extension_session_url = previous_url
            return result

        session_id = _active_extension_session_id
        if session_id is None:
            if action not in {"get_content", "screenshot"}:
                raise RuntimeError(
                    "No HELIX-managed browser tab is active. First use get_content or screenshot "
                    "to inspect the active HTTP(S) tab, or navigate to open a managed page."
                )
            opened = await self._extension_command({"action": "adopt_active_tab"})
            if (
                not isinstance(opened, dict)
                or not _is_valid_extension_session_id(opened.get("session_id"))
                or not isinstance(opened.get("url"), str)
            ):
                raise RuntimeError("The browser companion could not adopt the active page.")
            previous_id = _active_extension_session_id
            previous_url = _active_extension_session_url
            _active_extension_session_id = opened["session_id"]
            _active_extension_session_url = opened["url"]
            session_id = _active_extension_session_id

        if action in {"click", "type"}:
            selector = params["selector"].strip()
            if selector.isdecimal():
                raise RuntimeError(
                    "Numbered browser controls can become stale. Refresh page content and use the exact selector shown for that control."
                )
            command = {
                "action": action,
                "session_id": session_id,
                "selector": selector,
            }
            if action == "type":
                command["text"] = params["text"]
                command["submit"] = params.get("submit", False)
            command_result = await self._extension_command(command)
            session_id = self._adopt_new_tab_from_result(command_result) or session_id
            action_details = self._extension_action_details(command_result)
            return await self._extension_result(
                action,
                session_id=session_id,
                include_screenshot=True,
                **action_details,
            )

        if action == "scroll":
            direction = params.get("direction", "down")
            amount = params.get("amount", 500)
            command_result = await self._extension_command({
                "action": "scroll",
                "session_id": session_id,
                "direction": direction,
                "amount": amount,
            })
            session_id = self._adopt_new_tab_from_result(command_result) or session_id
            return await self._extension_result(
                action,
                session_id=session_id,
                include_screenshot=True,
                direction=direction,
                amount=amount,
                **self._extension_action_details(command_result),
            )

        if action in {"move_mouse", "click_at", "double_click_at", "drag", "scroll_at"}:
            command = {
                "action": action,
                "session_id": session_id,
                "x": params["x"],
                "y": params["y"],
            }
            if action == "click_at":
                command["button"] = params.get("button", "left")
            if action == "double_click_at":
                command["button"] = params.get("button", "left")
            if action == "drag":
                command.update({
                    "end_x": params["end_x"],
                    "end_y": params["end_y"],
                    "button": params.get("button", "left"),
                })
            if action == "scroll_at":
                command["direction"] = params.get("direction", "down")
                command["amount"] = params.get("amount", 500)
            command_result = await self._extension_command(command)
            session_id = self._adopt_new_tab_from_result(command_result) or session_id
            return await self._extension_result(
                action,
                session_id=session_id,
                include_screenshot=True,
                **self._extension_action_details(command_result),
            )

        if action == "press_key":
            command_result = await self._extension_command({
                "action": action,
                "session_id": session_id,
                "key": params.get("key", "Enter"),
            })
            session_id = self._adopt_new_tab_from_result(command_result) or session_id
            return await self._extension_result(
                action,
                session_id=session_id,
                include_screenshot=True,
                **self._extension_action_details(command_result),
            )

        if action in {"go_back", "refresh"}:
            await self._extension_command({
                "action": action,
                "session_id": session_id,
            })
            return await self._extension_result(
                action,
                session_id=session_id,
                include_screenshot=True,
            )

        result = await self._extension_result(
            action,
            session_id=session_id,
            include_screenshot=(action == "screenshot"),
            strict_page=(action == "get_content"),
        )
        page_unavailable = self._extension_page_unavailable(result)
        if (
            not result.success
            and (page_unavailable or action == "get_content")
            and _active_extension_session_id != previous_id
        ):
            # A failed first read of an adopted tab must not leave a stale
            # session id behind.
            _active_extension_session_id = previous_id
            _active_extension_session_url = previous_url
        return result

    @staticmethod
    def _is_navigation_context_error(exc: Exception) -> bool:
        message = str(exc).lower()
        return (
            "locator.evaluate_all" in message
            or "execution context was destroyed" in message
        )

    async def _observe_with_navigation_retry(self, session, *, max_attempts: int = 3):
        last_error: Exception | None = None
        for attempt in range(max_attempts):
            try:
                return await session.observe()
            except Exception as exc:
                if not self._is_navigation_context_error(exc) or attempt >= max_attempts - 1:
                    raise
                last_error = exc
                logger.info(
                    "Navigation interrupted session.observe() (attempt %d/%d): %s",
                    attempt + 1,
                    max_attempts,
                    exc,
                )
                page = getattr(session, "page", None) or getattr(session, "_page", None)
                wait_fn = getattr(session, "wait_for_load_state", None) or (
                    getattr(page, "wait_for_load_state", None) if page is not None else None
                )
                if callable(wait_fn):
                    try:
                        await wait_fn("domcontentloaded")
                    except Exception as wait_exc:
                        logger.debug(
                            "wait_for_load_state('domcontentloaded') failed during retry: %s",
                            wait_exc,
                        )
                        await asyncio.sleep(0.1)
                else:
                    await asyncio.sleep(0.1)
        if last_error is not None:  # pragma: no cover - defensive
            raise last_error

    async def _visual_result(
        self,
        session,
        action: str,
        *,
        include_page: bool = True,
        before_observation=None,
        **details,
    ) -> ToolResult:
        output = {"action": action, **details}
        after_observation = await self._observe_with_navigation_retry(session)
        if include_page:
            output["page"] = after_observation.to_text(5000)
        if before_observation is not None:
            output["state_validation"] = BrowserStateValidator.compare(
                before_observation, after_observation
            )
        output["screenshot_bytes"] = await session.screenshot()
        output["browser_target"] = getattr(session, "browser_target", "isolated")
        output["browser_connection"] = (
            "main_cdp" if getattr(session, "browser_target", "isolated") == "main"
            else "isolated_profile"
        )
        if _e2e_capture_enabled():
            dom_snapshot = getattr(session, "e2e_dom_state", None)
            if callable(dom_snapshot):
                try:
                    output["e2e_dom_state"] = await dom_snapshot()
                except Exception as exc:
                    logger.warning("Could not capture E2E DOM state: %s", exc)
            screenshot_path = _write_e2e_screenshot(action, output["screenshot_bytes"])
            if screenshot_path:
                output["e2e_screenshot_path"] = screenshot_path
        return ToolResult(success=True, output=output)

    def configure(self, settings: dict) -> None:
        target = settings.get("browser_target", "main")
        if target not in {"isolated", "main"}:
            target = "isolated"
        os.environ["HELIX_BROWSER_CONTROL_MODE"] = "extension" if target == "main" else "playwright"
        reset_extension_bridge_health()
        logger.info("Browser control target configured: %s", target)
        if target != "main":
            self._main_browser_session_warned = False

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        global _active_browser_session
        if not self.validate_params(params):
            return ToolResult(success=False, output=None, error="Invalid browser action or parameters.")
        if _uses_companion_extension():
            action = params["action"]
            try:
                if action == "close":
                    _active_browser_session = None
                result = await self._execute_with_extension(params)
            except Exception as error:
                # The extension bridge must fail like any other tool: returning
                # a ToolResult lets the harness report the diagnostics instead
                # of aborting the whole tool execution with an exception.
                logger.exception("Browser extension action %s failed", action)
                failure = BrowserRecoveryController.handle_failure(action, error, None)
                return ToolResult(
                    success=False,
                    output=None,
                    error=(
                        f"Browser action '{action}' failed "
                        f"({failure['error_category']}): {error} "
                        f"{BrowserRecoveryController.user_message(failure)}"
                    ),
                )
            if result.success:
                # The user's browser is now controlled for this session: never
                # ask for the same one-time warning again.
                self._main_browser_session_warned = True
            if result.success and isinstance(result.output, dict):
                result.output["browser_target"] = "main"
                result.output["browser_connection"] = "chrome_debugger_extension"
            return result
        action = params["action"]
        before_observation = None
        try:
            if action == "close":
                if _active_browser_session is not None:
                    await _active_browser_session.stop()
                    _active_browser_session = None
                closed_output: Dict[str, Any] = {"action": action, "status": "closed"}
                if _e2e_capture_enabled():
                    closed_output["e2e_browser_closed"] = True
                return ToolResult(success=True, output=closed_output)

            session = await self._get_or_create_session()
            if getattr(session, "browser_target", "isolated") == "main":
                self._main_browser_session_warned = True
            if action == "navigate":
                current_url = await session.get_current_url()
                if urlparse(current_url).scheme in {"http", "https"}:
                    before_observation = await session.observe()
            elif action != "get_content":
                before_observation = await session.observe()
            if action == "navigate":
                url = params["url"].strip()
                if not url.startswith(("http://", "https://")):
                    url = f"https://{url}"
                await session.navigate(url)
                return await self._visual_result(
                    session,
                    action,
                    before_observation=before_observation,
                    url=await session.get_current_url(),
                )
            if action == "create_own_tab":
                url = params["url"].strip()
                if not url.startswith(("http://", "https://")):
                    url = f"https://{url}"
                await session.create_own_tab(url)
                return await self._visual_result(
                    session,
                    action,
                    before_observation=before_observation,
                    url=await session.get_current_url(),
                )
            if action == "click":
                await session.click(params["selector"].strip())
                return await self._visual_result(
                    session, action, before_observation=before_observation
                )
            if action == "move_mouse":
                await session.move_mouse(
                    params["x"], params["y"], scroll_into_view=True
                )
                return await self._visual_result(
                    session,
                    action,
                    before_observation=before_observation,
                    x=params["x"],
                    y=params["y"],
                )
            if action == "click_at":
                button = params.get("button", "left")
                await session.click_at(
                    params["x"], params["y"], button, scroll_into_view=True
                )
                return await self._visual_result(
                    session,
                    action,
                    before_observation=before_observation,
                    x=params["x"],
                    y=params["y"],
                    button=button,
                )
            if action == "double_click_at":
                await session.double_click_at(
                    params["x"], params["y"], scroll_into_view=True
                )
                return await self._visual_result(
                    session,
                    action,
                    before_observation=before_observation,
                    x=params["x"],
                    y=params["y"],
                )
            if action == "drag":
                await session.drag(
                    params["x"],
                    params["y"],
                    params["end_x"],
                    params["end_y"],
                    scroll_into_view=True,
                )
                return await self._visual_result(
                    session,
                    action,
                    before_observation=before_observation,
                    x=params["x"],
                    y=params["y"],
                    end_x=params["end_x"],
                    end_y=params["end_y"],
                )
            if action == "type":
                control_type = await session.type_text(
                    params["selector"].strip(),
                    params["text"],
                )
                submit = params.get("submit", False)
                if submit:
                    await session.press_key("Enter")
                return await self._visual_result(
                    session,
                    action,
                    before_observation=before_observation,
                    selector=params["selector"],
                    characters_typed=len(params["text"]),
                    control_type=control_type,
                    verified=True,
                    submitted=submit,
                )
            if action == "scroll":
                await session.scroll(params.get("direction", "down"), params.get("amount", 500))
                return await self._visual_result(
                    session,
                    action,
                    before_observation=before_observation,
                    direction=params.get("direction", "down"),
                    amount=params.get("amount", 500),
                )
            if action == "scroll_at":
                direction = params.get("direction", "down")
                amount = params.get("amount", 500)
                await session.scroll_at(
                    params["x"], params["y"], direction, amount, scroll_into_view=True
                )
                return await self._visual_result(
                    session,
                    action,
                    before_observation=before_observation,
                    x=params["x"],
                    y=params["y"],
                    direction=direction,
                    amount=amount,
                )
            if action == "press_key":
                await session.press_key(params.get("key", "Enter"))
                return await self._visual_result(
                    session,
                    action,
                    before_observation=before_observation,
                    key=params.get("key", "Enter"),
                )
            if action == "get_content":
                return ToolResult(
                    success=True,
                    output={"action": action, "content": await session.get_visible_text()},
                )
            if action == "screenshot":
                return await self._visual_result(
                    session,
                    action,
                    include_page=False,
                    before_observation=before_observation,
                    mime_type="image/jpeg",
                )
            if action == "go_back":
                await session.go_back()
            elif action == "refresh":
                await session.refresh()
            return await self._visual_result(
                session, action, before_observation=before_observation
            )
        except Exception as error:
            logger.exception("Browser action %s failed", action)
            failure = BrowserRecoveryController.handle_failure(
                action, error, before_observation
            )
            return ToolResult(
                success=False,
                output=None,
                error=(
                    f"Browser action '{action}' failed "
                    f"({failure['error_category']}): {error} "
                    f"{BrowserRecoveryController.user_message(failure)}"
                ),
            )
