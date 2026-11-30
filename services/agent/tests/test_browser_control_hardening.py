"""Regresiones de la auditoría del bridge del navegador.

La verificación no se inventa, las peticiones al bridge tienen un límite de
tiempo acotado y los identificadores de sesión se validan con una sola regla,
vengan del modelo o del propio bridge.
"""

from __future__ import annotations

import pytest

import services.agent.tools.browser_control_tool as browser_control_module
from services.agent.tools.browser_control_tool import BrowserControlTool


class _Response:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        return b'{"ok": true, "result": {}}'


def test_extension_request_uses_bounded_timeouts(monkeypatch):
    monkeypatch.setenv("HELIX_BROWSER_EXTENSION_TOKEN", "a" * 64)
    seen: dict[str, object] = {}

    def fake_urlopen(request, *, timeout):
        seen["url"] = request.full_url
        seen["timeout"] = timeout
        return _Response()

    monkeypatch.setattr(browser_control_module, "urlopen", fake_urlopen)

    BrowserControlTool._extension_request("GET", "/status")
    assert seen == {
        "url": "http://127.0.0.1:47831/status",
        "timeout": browser_control_module._EXTENSION_STATUS_TIMEOUT_S,
    }
    assert 0 < seen["timeout"] <= 15

    BrowserControlTool._extension_request("POST", "/control", {"action": "get_content"})
    assert seen["url"] == "http://127.0.0.1:47831/control"
    assert 0 < seen["timeout"] <= 30


@pytest.mark.parametrize(
    "session_id",
    ["", "tab-1", "session_42", "123456789012345678901", None, 42],
)
def test_set_active_extension_session_rejects_non_decimal_or_long_ids(
    monkeypatch, session_id
):
    monkeypatch.setattr(browser_control_module, "_active_extension_session_id", None)
    monkeypatch.setattr(browser_control_module, "_active_extension_session_url", None)

    with pytest.raises(ValueError, match="session ID is invalid"):
        browser_control_module.set_active_extension_session(
            session_id, "https://example.org"
        )

    assert browser_control_module._active_extension_session_id is None
    assert browser_control_module._active_extension_session_url is None


def test_adopted_new_tab_rejects_an_invalid_bridge_session_id(monkeypatch):
    monkeypatch.setattr(browser_control_module, "_active_extension_session_id", "42")
    monkeypatch.setattr(
        browser_control_module,
        "_active_extension_session_url",
        "https://example.org/start",
    )

    with pytest.raises(RuntimeError, match="invalid session ID"):
        BrowserControlTool._adopt_new_tab_from_result({
            "clicked": True,
            "new_session_id": "tab-1",
            "new_session_url": "https://example.org/next",
        })

    assert browser_control_module._active_extension_session_id == "42"
    assert browser_control_module._active_extension_session_url == (
        "https://example.org/start"
    )


@pytest.mark.asyncio
async def test_reopened_managed_tab_rejects_an_invalid_bridge_session_id(monkeypatch):
    tool = BrowserControlTool()
    monkeypatch.setattr(browser_control_module, "_active_extension_session_id", "42")
    monkeypatch.setattr(
        browser_control_module,
        "_active_extension_session_url",
        "https://example.org/inbox",
    )

    async def fake_raw(command):
        if command["action"] == "click":
            raise RuntimeError("This tab is not managed by HELIX.")
        return {"session_id": "tab-1", "url": "https://example.org/inbox"}

    monkeypatch.setattr(tool, "_extension_command_raw", fake_raw)

    with pytest.raises(RuntimeError, match="could not restore the selected HELIX tab"):
        await tool._extension_command({
            "action": "click",
            "session_id": "42",
            "selector": "#open",
        })

    assert browser_control_module._active_extension_session_id == "42"


@pytest.mark.asyncio
async def test_adopt_active_tab_does_not_install_an_invalid_bridge_session_id(
    monkeypatch,
):
    tool = BrowserControlTool()
    monkeypatch.setenv("HELIX_BROWSER_CONTROL_MODE", "extension")
    monkeypatch.setenv("HELIX_BROWSER_EXTENSION_TOKEN", "a" * 64)
    monkeypatch.setattr(browser_control_module, "_active_extension_session_id", None)
    monkeypatch.setattr(browser_control_module, "_active_extension_session_url", None)
    monkeypatch.setattr(browser_control_module, "_extension_snapshot_failure", None)
    monkeypatch.setattr(
        tool, "_extension_request", lambda *_args, **_kwargs: {"connected": True}
    )

    async def fake_command(command):
        if command["action"] == "adopt_active_tab":
            return {"session_id": "tab-1", "url": "https://example.org"}
        pytest.fail(f"Unexpected command after adopting an invalid session: {command}")

    monkeypatch.setattr(tool, "_extension_command", fake_command)

    result = await tool.execute({"action": "get_content"})

    assert result.success is False
    assert "could not adopt the active page" in result.error
    assert browser_control_module._active_extension_session_id is None


@pytest.mark.asyncio
async def test_extension_type_without_bridge_verification_and_snapshot_failure_is_unverified(
    monkeypatch,
):
    tool = BrowserControlTool()
    monkeypatch.setenv("HELIX_BROWSER_CONTROL_MODE", "extension")
    monkeypatch.setenv("HELIX_BROWSER_EXTENSION_TOKEN", "a" * 64)
    monkeypatch.setattr(browser_control_module, "_active_extension_session_id", "42")
    monkeypatch.setattr(
        browser_control_module, "_active_extension_session_url", "https://example.org"
    )
    monkeypatch.setattr(browser_control_module, "_extension_snapshot_failure", None)
    monkeypatch.setattr(
        tool, "_extension_request", lambda *_args, **_kwargs: {"connected": True}
    )

    async def fake_command(command):
        if command["action"] == "type":
            # El bridge no devuelve "verified": no se puede afirmar que funcionó.
            return {"typed": True}
        if command["action"] == "snapshot":
            raise RuntimeError("snapshot unavailable")
        if command["action"] == "screenshot":
            return {"data_url": "data:image/jpeg;base64,/9j/4AAQ"}
        pytest.fail(f"Unexpected command: {command}")

    monkeypatch.setattr(tool, "_extension_command", fake_command)

    result = await tool.execute({
        "action": "type",
        "selector": "[data-helix-control=\"c1\"]",
        "text": "hello",
    })

    assert result.success is False
    assert result.output["verified"] is False
    assert result.output["page_status"] == "unavailable"
    assert result.error
