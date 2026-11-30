"""Tests for the legacy ``computer.desktop_control`` alias.

The isolated Docker desktop and its preview were removed. The alias now only
translates legacy ``host_*`` actions to the unified Computer Use Runtime and
rejects every ``guest_*`` action with an explicit error.
"""

from pathlib import Path
from typing import Any

import pytest

from services.agent.ai.google_provider import GoogleProvider
from services.agent.core.orchestrator import _should_observe_screen
from services.agent.core.tool_registry import ToolRegistry
from services.agent.tools import computer_runtime_tool as runtime_module
from services.agent.tools import desktop_control_tool as desktop_module
from services.agent.tools.computer_runtime_tool import (
    ComputerRuntimeTool,
    _desktop_control_session_authorized,
)
from services.agent.tools.desktop_control_tool import DesktopControlTool


class FakeRuntime:
    def __init__(self) -> None:
        self.perform_requests: list[dict[str, Any]] = []
        self.launches: list[str] = []
        self.directory_queries: list[tuple[str, int]] = []
        self.opened_paths: list[str] = []
        self.screenshots = 0
        self.window_queries = 0
        self.cancelled = 0

    def set_allowed_commands(self, commands: tuple[str, ...]) -> None:
        self.allowed_commands = commands

    def perform(self, request: dict[str, Any]) -> Any:
        self.perform_requests.append(dict(request))

        class _Result:
            ok = True

            def to_dict(self) -> dict[str, Any]:
                return {"ok": True, "status": "verified", "action": request.get("action")}

        return _Result()

    def launch_application(self, application: str) -> dict[str, Any]:
        self.launches.append(application)
        return {"ok": True, "launched": True, "application": application}

    def list_windows(self, limit: int = 40) -> dict[str, Any]:
        self.window_queries += 1
        return {"ok": True, "windows": [], "count": 0}

    def list_directory(self, path: str, limit: int = 200) -> dict[str, Any]:
        self.directory_queries.append((path, limit))
        return {"ok": True, "path": path, "entries": []}

    def open_path(self, path: str) -> dict[str, Any]:
        self.opened_paths.append(path)
        return {"ok": True, "opened": True, "path": path}

    def screenshot(self, *, base64_png: bool = True) -> dict[str, Any]:
        self.screenshots += 1
        return {"image": "base64", "screenshot_bytes": b"frame", "mime_type": "image/png"}

    def status(self) -> dict[str, Any]:
        return {"state": "observing", "active": True}

    def start(self, **_kwargs: Any) -> dict[str, Any]:
        return {"state": "observing", "active": True}

    def stop(self, _reason: str = "") -> dict[str, Any]:
        return {"state": "idle", "active": False}

    def cancel_action(self, _reason: str = "") -> dict[str, Any]:
        self.cancelled += 1
        return {"state": "observing", "active": True}

    def ocr(self) -> dict[str, Any]:
        return {"elements": []}

    def accessibility_tree(self, hwnd: int = 0) -> dict[str, Any]:
        return {"elements": [], "hwnd": hwnd}


@pytest.fixture()
def fake_runtime(monkeypatch: pytest.MonkeyPatch) -> FakeRuntime:
    runtime = FakeRuntime()
    monkeypatch.setattr(desktop_module, "get_runtime", lambda: runtime)
    return runtime


def test_alias_validates_known_actions_only():
    tool = DesktopControlTool()

    assert tool.validate_params({"action": "left_click", "x": 10, "y": 20})
    assert tool.validate_params({"action": "list_windows"})
    assert tool.validate_params({"action": "launch", "application": "Mi Aplicación"})
    assert tool.validate_params({"action": "list_directory", "path": r"C:\Datos\Proyectos"})
    assert tool.validate_params({"action": "open_path", "path": r"C:\Datos\informe.pdf"})
    assert tool.validate_params({"action": "guest_click", "x": 10, "y": 20})
    assert not tool.validate_params({"action": "click_element", "window_handle": 42})
    assert not tool.validate_params({"action": "capture_monitor"})
    assert not tool.validate_params({"action": "left_click", "unexpected": True})


@pytest.mark.asyncio
async def test_alias_rejects_guest_actions_with_explicit_error(fake_runtime: FakeRuntime):
    tool = DesktopControlTool()

    result = await tool.execute({"action": "guest_click", "x": 10, "y": 20})

    assert not result.success
    assert "escritorio aislado" in result.error.lower()
    assert result.output["desktop_backend"] == "windows_host"
    assert fake_runtime.perform_requests == []


@pytest.mark.asyncio
async def test_alias_translates_host_click_to_runtime(fake_runtime: FakeRuntime):
    tool = DesktopControlTool()

    result = await tool.execute({
        "action": "host_click",
        "x": 12,
        "y": 24,
        "target_description": "Abrir el menú Inicio",
    })

    assert result.success
    assert result.output["desktop_backend"] == "windows_host"
    assert fake_runtime.perform_requests == [
        {"action": "left_click", "coordinate": [12, 24], "target_text": "Abrir el menú Inicio"}
    ]


@pytest.mark.asyncio
async def test_alias_translates_host_windows_to_list_windows(fake_runtime: FakeRuntime):
    tool = DesktopControlTool()

    result = await tool.execute({"action": "host_windows"})

    assert result.success
    assert fake_runtime.window_queries == 1
    assert result.output["desktop_backend"] == "windows_host"


@pytest.mark.asyncio
async def test_alias_launch_accepts_names_with_spaces(fake_runtime: FakeRuntime):
    tool = DesktopControlTool()

    result = await tool.execute({
        "action": "launch",
        "application": "Mi Aplicación",
    })

    assert result.success
    assert fake_runtime.launches == ["Mi Aplicación"]


@pytest.mark.asyncio
async def test_alias_host_launch_maps_application(fake_runtime: FakeRuntime):
    tool = DesktopControlTool()

    result = await tool.execute({
        "action": "host_launch",
        "application": "Mi Aplicación",
    })

    assert result.success
    assert fake_runtime.launches == ["Mi Aplicación"]


@pytest.mark.asyncio
async def test_alias_lists_and_opens_real_paths(fake_runtime: FakeRuntime):
    tool = DesktopControlTool()
    folder = r"C:\Datos\Proyectos"
    document = r"C:\Datos\informe.pdf"

    listed = await tool.execute({
        "action": "host_list_directory",
        "path": folder,
        "limit": 25,
    })
    opened = await tool.execute({
        "action": "host_open_path",
        "path": document,
    })

    assert listed.success
    assert opened.success
    assert fake_runtime.directory_queries == [(folder, 25)]
    assert fake_runtime.opened_paths == [document]


@pytest.mark.asyncio
async def test_alias_screenshot_does_not_expose_base64_text(fake_runtime: FakeRuntime):
    tool = DesktopControlTool()

    result = await tool.execute({"action": "host_screenshot"})

    assert result.success
    assert fake_runtime.screenshots == 1
    assert "image" not in result.output
    assert result.output["screenshot_bytes"] == b"frame"


@pytest.mark.asyncio
async def test_alias_cancel_active_delegates_to_runtime(fake_runtime: FakeRuntime):
    tool = DesktopControlTool()

    tool.cancel_active()

    assert fake_runtime.cancelled == 1


def test_alias_permission_levels():
    tool = DesktopControlTool()

    assert tool.permission_level_for({"action": "host_windows"}) == "READ_ONLY"
    assert tool.permission_level_for({"action": "left_click"}) == "EXECUTE"
    assert tool.permission_level_for({"action": "launch"}) == "SYSTEM"
    assert tool.permission_level_for({"action": "type_text"}) == "SYSTEM"


def test_native_tool_discovery_registers_desktop_control():
    registry = ToolRegistry()

    registry.auto_discover(str(Path(__file__).resolve().parents[1] / "tools"))

    tool = registry.get_tool("computer.desktop_control")
    assert isinstance(tool, DesktopControlTool)
    assert "computer.runtime" in tool.description
    assert "escritorio" in tool.description.lower()


def test_desktop_tool_schema_is_accepted_by_google_function_declaration():
    schema = DesktopControlTool().get_schema()

    converted = GoogleProvider._convert_tools([{
        "name": schema["name"],
        "description": schema["description"],
        "parameters": schema["parameters"],
    }])

    assert converted[0].function_declarations[0].parameters is not None
    actions = schema["parameters"]["properties"]["action"]["enum"]
    assert "left_click" in actions
    assert "launch" in actions
    assert "list_windows" in actions
    assert "host_click" in actions
    assert "guest_click" in actions
    assert "click_element" not in actions
    assert "capture_monitor" not in actions


@pytest.mark.parametrize(
    "description",
    [
        "Open Notepad and type a test sentence",
        "Abre el bloc de notas y escribe una prueba",
        "Launch Calculator then click its display",
        "Use desktop control to inspect the open Explorer window",
    ],
)
def test_compound_desktop_requests_enable_on_demand_observation(description):
    assert _should_observe_screen(True, description)


@pytest.mark.parametrize("description", ["Open Word", "Abre Word", "Tell me a joke"])
def test_app_mentions_alone_do_not_enable_desktop_observation(description):
    assert not _should_observe_screen(True, description)


def test_approved_session_marks_runtime_request_without_exposing_a_tool_param(monkeypatch):
    fake = FakeRuntime()
    monkeypatch.setattr(runtime_module, "get_runtime", lambda: fake)
    tool = ComputerRuntimeTool()
    params = {"action": "type_text", "text": "prueba"}

    without_grant = tool._run(fake, "type_text", params)
    assert without_grant["ok"] is True
    assert "session_authorized" not in fake.perform_requests[-1]

    token = _desktop_control_session_authorized.set(True)
    try:
        with_grant = tool._run(fake, "type_text", params)
    finally:
        _desktop_control_session_authorized.reset(token)
    assert with_grant["ok"] is True
    assert fake.perform_requests[-1]["session_authorized"] is True

    # El modelo no puede concederse el permiso enviando el campo.
    assert tool.validate_params({**params, "session_authorized": True}) is False


@pytest.mark.asyncio
async def test_alias_propagates_approved_session_grant_to_runtime(fake_runtime: FakeRuntime):
    tool = DesktopControlTool()
    params = {"action": "host_type", "text": "ENVIAR"}

    token = _desktop_control_session_authorized.set(True)
    try:
        result = await tool.execute(params)
    finally:
        _desktop_control_session_authorized.reset(token)

    assert result.success
    assert fake_runtime.perform_requests[-1] == {
        "action": "type_text",
        "text": "ENVIAR",
        "session_authorized": True,
    }


@pytest.mark.asyncio
async def test_runtime_maps_public_hwnd_to_window_hwnd(monkeypatch):
    fake = FakeRuntime()
    monkeypatch.setattr(runtime_module, "get_runtime", lambda: fake)
    tool = ComputerRuntimeTool()

    result = await tool.execute({"action": "focus", "hwnd": 4242})

    assert result.success
    assert fake.perform_requests[-1]["window_hwnd"] == 4242
    assert "hwnd" not in fake.perform_requests[-1]


def test_uia_default_timeout_allows_full_desktop_scan():
    from services.agent.computer_runtime.windows_uia import DotNetUIAClient

    assert DotNetUIAClient().query_timeout_s >= 8.0
