from services.agent.core.tool_registry import ToolRegistry
from services.agent.tools.base_tool import BaseTool, ToolResult


class _Tool(BaseTool):
    def __init__(self, name, description):
        self._name = name
        self._description = description

    @property
    def name(self):
        return self._name

    @property
    def description(self):
        return self._description

    @property
    def permission_level(self):
        return "READ_ONLY"

    @property
    def requires_confirmation(self):
        return False

    def validate_params(self, params):
        return True

    def get_schema(self):
        return {"name": self.name, "description": self.description, "parameters": {"type": "object"}}

    async def execute(self, params):
        return ToolResult(success=True, output={})


def _registry():
    registry = ToolRegistry()
    registry.register_tool(_Tool("background_search", "lightweight web search"))
    registry.register_tool(_Tool("browser_control", "control a browser page"))
    registry.register_tool(_Tool("shell_tool", "run shell commands"))
    return registry


def test_v2_keeps_lightweight_research_out_of_browser_tools():
    schemas = _registry().get_tool_schemas(
        "¿cuál es el precio actual?", routing_mode="v2", sticky_key="task-1"
    )
    assert [schema["name"] for schema in schemas] == ["background_search"]


def test_v2_adds_browser_and_keeps_it_sticky_for_the_task():
    registry = _registry()
    first = registry.get_tool_schemas(
        "abre https://example.com", routing_mode="v2", sticky_key="task-2"
    )
    second = registry.get_tool_schemas(
        "continúa", routing_mode="v2", sticky_key="task-2"
    )
    assert "browser_control" in [schema["name"] for schema in first]
    assert "browser_control" in [schema["name"] for schema in second]
    assert "shell_tool" not in [schema["name"] for schema in second]


def test_v1_remains_available_without_v2_filtering():
    schemas = _registry().get_tool_schemas("hola", routing_mode="v1")
    assert {schema["name"] for schema in schemas} == {
        "background_search", "browser_control", "shell_tool"
    }


def test_v2_keeps_delegate_task_and_adds_orchestration_via_capability():
    registry = _registry()
    registry.register_tool(_Tool("delegate_task", "delegate work to a specialist"))
    registry.register_tool(_Tool("message_subagent", "send follow-up to a subagent"))

    general = registry.get_tool_schemas("dame un dato aleatorio", routing_mode="v2", sticky_key="task-3")
    assert "delegate_task" in [schema["name"] for schema in general]
    assert "message_subagent" not in [schema["name"] for schema in general]

    # V2 does not use textual term similarity; additional families are added via capability/sticky state.
    no_text_match = registry.get_tool_schemas("usa un subagente para esto", routing_mode="v2", sticky_key="task-4")
    assert "message_subagent" not in [schema["name"] for schema in no_text_match]

    registry.add_v2_family("task-4", "orchestration")
    with_capability = registry.get_tool_schemas("continúa", routing_mode="v2", sticky_key="task-4")
    names = [schema["name"] for schema in with_capability]
    assert "delegate_task" in names
    assert "message_subagent" in names


def test_v1_owns_textual_family_similarity():
    from services.agent.core.tool_registry_selection import detect_textual_families

    assert "orchestration" in detect_textual_families("usa un subagente para esto")


def test_v2_adds_browser_on_explicit_browser_control_request():
    registry = _registry()
    registry.register_tool(_Tool("delegate_task", "delegate work to a specialist"))
    registry.register_tool(_Tool("request_capability", "request capability family"))

    schemas = registry.get_tool_schemas(
        "utiliza el control de navegador para ver cual es el precio de vida en "
        "piantini vs naco y luego usa el computer use para generar un informe "
        "dado por un agente",
        routing_mode="v2",
        sticky_key="task-5",
    )
    names = [schema["name"] for schema in schemas]
    assert "browser_control" in names
    assert "delegate_task" in names
    assert "request_capability" in names


def test_v2_maps_all_coding_windows_and_diagnostics_tools():
    registry = _registry()
    for name in (
        "cmd_tool",
        "powershell_tool",
        "script_runner_tool",
        "draft_mcp_server",
        "keyboard.press_key",
        "keyboard.hotkey",
        "mouse_tool",
        "system_diagnostics.get_runtime_info",
    ):
        registry.register_tool(_Tool(name, name))

    registry.add_v2_family("task-coding", "coding")
    coding_names = {
        s["name"]
        for s in registry.get_tool_schemas("continúa", routing_mode="v2", sticky_key="task-coding")
    }
    assert {"cmd_tool", "powershell_tool", "script_runner_tool", "draft_mcp_server"} <= coding_names

    registry.add_v2_family("task-win", "windows")
    win_names = {
        s["name"]
        for s in registry.get_tool_schemas("continúa", routing_mode="v2", sticky_key="task-win")
    }
    assert {"keyboard.press_key", "keyboard.hotkey", "mouse_tool", "system_diagnostics.get_runtime_info"} <= win_names


def test_v2_hides_legacy_desktop_input_tools_when_runtime_is_registered():
    registry = _registry()
    for name in (
        "computer.runtime",
        "computer.get_windows",
        "computer.click_element",
        "mouse_tool",
        "keyboard.press_key",
        "keyboard.hotkey",
        "computer.click_text",
        "computer.click_at",
        "computer.type_in_field",
        "computer.observe_screen",
    ):
        registry.register_tool(_Tool(name, name))

    registry.add_v2_family("task-runtime", "windows")
    names = {
        schema["name"]
        for schema in registry.get_tool_schemas(
            "continúa", routing_mode="v2", sticky_key="task-runtime"
        )
    }

    assert "computer.runtime" in names
    assert "computer.get_windows" in names
    assert "computer.click_element" in names
    assert "computer.observe_screen" in names
    assert names.isdisjoint(
        {
            "mouse_tool",
            "keyboard.press_key",
            "keyboard.hotkey",
            "computer.click_text",
            "computer.click_at",
            "computer.type_in_field",
        }
    )


def test_v2_still_offers_legacy_desktop_input_when_explicitly_preferred():
    registry = _registry()
    registry.register_tool(_Tool("computer.runtime", "runtime"))
    registry.register_tool(_Tool("mouse_tool", "mouse"))

    registry.add_v2_family("task-preferred-mouse", "windows")
    schemas = registry.get_tool_schemas(
        "continúa",
        preferred_tool_names=["mouse_tool"],
        routing_mode="v2",
        sticky_key="task-preferred-mouse",
    )

    names = [schema["name"] for schema in schemas]
    assert "mouse_tool" in names
    assert "computer.runtime" in names


def test_v2_keeps_legacy_desktop_input_when_runtime_is_absent():
    registry = _registry()
    registry.register_tool(_Tool("mouse_tool", "mouse"))

    registry.add_v2_family("task-no-runtime", "windows")
    names = {
        schema["name"]
        for schema in registry.get_tool_schemas(
            "continúa", routing_mode="v2", sticky_key="task-no-runtime"
        )
    }

    assert "mouse_tool" in names


def test_real_registry_hides_legacy_desktop_input_for_windows_family():
    from pathlib import Path

    registry = ToolRegistry()
    registry.auto_discover(str(Path(__file__).resolve().parents[1] / "tools"))

    registry.add_v2_family("task-real-windows", "windows")
    registry.add_v2_family("task-real-windows", "vision")
    schemas = registry.get_tool_schemas(
        "haz clic en el botón Guardar", routing_mode="v2", sticky_key="task-real-windows"
    )
    names = {schema["name"] for schema in schemas}

    assert "computer.runtime" in names
    assert "computer.click_element" in names
    assert names.isdisjoint(
        {
            "mouse_tool",
            "keyboard.press_key",
            "keyboard.hotkey",
            "computer.click_named_control",
            "computer.click_text",
            "computer.click_at",
            "computer.type_in_field",
        }
    )


def test_v2_preserves_preferred_native_and_external_tools_at_high_confidence():
    registry = _registry()
    registry.register_tool(_Tool("github_search", "Search GitHub issues"), source="mcp")
    registry.register_tool(_Tool("github_delete", "Delete GitHub repo"), source="mcp")

    schemas = registry.get_tool_schemas(
        "revisa https://github.com/org/repo",
        preferred_tool_names=["github_search", "shell_tool"],
        routing_mode="v2",
        sticky_key="task-pref",
    )
    names = {s["name"] for s in schemas}
    assert "browser_control" in names
    assert "github_search" in names
    assert "shell_tool" in names
    assert "github_delete" not in names


def test_v2_supports_mcp_capability_with_external_limit_and_ranking():
    registry = _registry()
    registry.register_tool(_Tool("notes_search", "Search project notes"), source="mcp")
    registry.register_tool(_Tool("weather_get", "Get weather forecast"), source="mcp")
    registry.register_tool(_Tool("calendar_list", "List calendar events"), source="plugin")

    # Without mcp capability, external tools stay hidden.
    before = {
        s["name"]
        for s in registry.get_tool_schemas("find project notes", routing_mode="v2", sticky_key="task-mcp")
    }
    assert not (before & {"notes_search", "weather_get", "calendar_list"})

    # After requesting mcp capability, V2 ranks and caps external tools by max_external_tools.
    registry.add_v2_family("task-mcp", "mcp")
    after = [
        s["name"]
        for s in registry.get_tool_schemas(
            "find project notes",
            max_external_tools=1,
            routing_mode="v2",
            sticky_key="task-mcp",
        )
    ]
    assert "notes_search" in after
    assert "weather_get" not in after
    assert "calendar_list" not in after


def test_v2_detects_relative_paths_errors_and_image_attachments():
    registry = _registry()
    registry.register_tool(_Tool("filesystem_tool", "Read or write files"))
    registry.register_tool(_Tool("screenshot_tool", "Inspect visual input"))

    code_names = {
        s["name"]
        for s in registry.get_tool_schemas(
            "TypeError en services/agent/core/react_loop.py al correr pytest",
            routing_mode="v2",
            sticky_key="task-signals",
        )
    }
    assert {"filesystem_tool", "shell_tool"} <= code_names

    vision_names = {
        s["name"]
        for s in registry.get_tool_schemas(
            "qué ves aquí",
            routing_mode="v2",
            sticky_key="task-img",
            has_images=True,
        )
    }
    assert "screenshot_tool" in vision_names
