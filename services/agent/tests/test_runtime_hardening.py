"""Regresiones de la auditoría del Computer Use Runtime.

Cubre los contratos que antes permitían parámetros fuera del esquema, éxitos
declarados a pesar de no haber cambiado el estado y permisos demasiado bajos
para acciones que abren/cierran la sesión de escritorio.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from services.agent.computer_runtime.geometry import Display, Rect, WindowBounds
from services.agent.computer_runtime.runtime import ComputerUseRuntime
from services.agent.tools.computer_runtime_tool import ComputerRuntimeTool


class StubNative:
    """Adaptador mínimo para start/stop/cancel, sin entrada física real."""

    def __init__(self) -> None:
        self.window = WindowBounds(
            window_id="win:1",
            hwnd=42,
            title="Stub",
            process="stub.exe",
            bounds=Rect(0, 0, 800, 600),
            is_foreground=True,
        )
        self.displays = [
            Display("display-0", Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1040), 1.0, True),
        ]

    def monitors(self):
        return list(self.displays)

    def active_window(self):
        return self.window

    def cursor_position(self) -> tuple[int, int]:
        return (10, 20)

    def system_cursor_hidden(self) -> bool:
        return False

    def list_windows(self, limit: int = 40):
        return [self.window]

    def force_release(self) -> dict[str, int]:
        return {"keys": 0, "buttons": 0}

    def release_all_modifiers(self) -> int:
        return 0


def _runtime() -> ComputerUseRuntime:
    runtime = ComputerUseRuntime(
        native=StubNative(), ocr_enabled=False, uia_enabled=False
    )
    # El hook global de Esc no es necesario para estas comprobaciones de estado.
    runtime._hook = SimpleNamespace(start=lambda: True, stop=lambda: None)
    return runtime


class HonestRuntime:
    """Runtime de prueba que devuelve exactamente lo que ocurrió."""

    def status(self) -> dict:
        return {"ok": False, "state": "IDLE", "active": False, "failure_reason": "probe failed"}

    def start(self, **_kwargs) -> dict:
        return {"ok": False, "was_active": True, "already_active": True, "active": True}

    def stop(self, _reason: str = "") -> dict:
        return {"ok": False, "was_active": False, "active": False}

    def cancel_action(self, _reason: str = "") -> dict:
        return {"ok": False, "was_active": False, "active": False}

    def screenshot(self, **_kwargs) -> dict:
        return {"ok": False, "screenshot_bytes": b""}

    def ocr(self) -> dict:
        return {"ok": False, "elements": []}

    def accessibility_tree(self, **_kwargs) -> dict:
        return {"ok": False, "elements": []}


def test_validate_params_applies_schema_minimum_and_maximum():
    tool = ComputerRuntimeTool()

    assert not tool.validate_params({"action": "scroll_vertical", "amount": -5})
    assert not tool.validate_params({"action": "scroll_vertical", "amount": 21})
    assert tool.validate_params({"action": "scroll_vertical", "amount": 20})
    assert not tool.validate_params({"action": "list_directory", "path": "C:\\", "limit": 9999})
    assert tool.validate_params({"action": "list_directory", "path": "C:\\", "limit": 500})
    # La validación es genérica: no solo afecta a amount/limit.
    assert not tool.validate_params({"action": "status", "timeout_s": 61})
    assert not tool.validate_params({"action": "focus", "hwnd": True})
    assert not tool.validate_params({"action": "focus", "coordinate": [1]})
    assert not tool.validate_params({
        "action": "focus",
        "region": {"x": 0, "y": 0, "width": 0, "height": 10},
    })
    assert tool.validate_params({
        "action": "focus",
        "region": {"x": 0, "y": 0, "width": 10, "height": 10},
    })


def test_session_control_actions_are_execute_but_status_stays_read_only():
    tool = ComputerRuntimeTool()

    assert tool.permission_level_for({"action": "start"}) == "EXECUTE"
    assert tool.permission_level_for({"action": "stop"}) == "EXECUTE"
    assert tool.permission_level_for({"action": "cancel"}) == "EXECUTE"
    assert tool.permission_level_for({"action": "status"}) == "READ_ONLY"


def test_start_on_active_session_reports_ignored_request_without_lying():
    runtime = _runtime()
    first = runtime.start(session_id="123", window_hwnd=42, monitor_index=0)

    assert first["ok"] is True
    assert first["was_active"] is False
    assert first["session_id"] == "123"

    second = runtime.start(session_id="999", window_hwnd=7, monitor_index=1)

    assert second["ok"] is False
    assert second["was_active"] is True
    assert second["already_active"] is True
    assert second["active"] is True
    assert second["session_id"] == "123"
    assert second["ignored_parameters"] == {
        "session_id": "999",
        "window_hwnd": 7,
        "monitor_index": 1,
    }
    assert "no se inició una nueva sesión" in second["failure_reason"]
    runtime.stop("cleanup")


def test_stop_and_cancel_report_whether_there_was_anything_to_stop_or_cancel():
    runtime = _runtime()

    idle_stop = runtime.stop("nunca iniciada")
    assert idle_stop["was_active"] is False
    assert idle_stop["ok"] is False

    idle_cancel = runtime.cancel_action("sin sesión")
    assert idle_cancel["was_active"] is False
    assert idle_cancel["cancelled"] is False
    assert idle_cancel["ok"] is False

    runtime.start()
    active_cancel = runtime.cancel_action("ESC de prueba")
    assert active_cancel["was_active"] is True
    assert active_cancel["cancelled"] is True
    assert active_cancel["ok"] is True

    active_stop = runtime.stop("cierre de prueba")
    assert active_stop["was_active"] is True
    assert active_stop["ok"] is True


@pytest.mark.parametrize(
    "action",
    ["status", "start", "stop", "cancel", "screenshot", "ocr", "accessibility_tree"],
)
def test_tool_never_overrides_a_false_ok_from_the_runtime(action):
    payload = ComputerRuntimeTool()._run(HonestRuntime(), action, {})

    assert payload["ok"] is False
    assert payload["action"] == action
