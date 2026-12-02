import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from services.agent.ai.base_provider import (
    ChatMessage,
    ChatResponse,
    ToolCall,
    ToolCallResponse,
)
from services.agent.ai.capability_registry import CapabilityRegistry
from services.agent.ai.key_manager import KeyManager
from services.agent.ai.model_router import RouteCandidate, TaskRequirements
from services.agent.ai.provider_registry import ProviderRegistry
from services.agent.core.orchestrator import (
    _append_requested_screen_observation,
    _should_control_desktop,
    _should_observe_screen,
    _requires_desktop_control_tool,
)
from services.agent.core.react_loop import ReActLoop
from services.agent.core.desktop_bridge import DesktopRequestHandler
from services.agent.core.event_bus import EventBus
from services.agent.core.task_manager import TaskManager
from services.agent.perception.screen_observation_policy import (
    screen_observation_scope,
    screen_observation_is_allowed,
)
from services.agent.tools.computer_tool import ScreenObserveTool
from services.agent.tools.keyboard_tool import KeyboardTool
from services.agent.perception.screen_engine import ScreenEngine
from services.agent.tools.computer_tool import ComputerTool
from services.agent.tools.screenshot_tool import ScreenshotTool
from services.agent.tools.desktop_control_tool import DesktopControlTool


@pytest.fixture
def settings_handler(tmp_path):
    key_manager = KeyManager()
    return DesktopRequestHandler(
        TaskManager(EventBus()),
        ProviderRegistry(key_manager),
        CapabilityRegistry(),
        key_manager,
        tmp_path / "settings.json",
    )


def _make_loop(
    *,
    enabled,
    request_active,
    capture_tool,
    continuous_enabled=False,
    model_decides_enabled=False,
    tool_name="computer.observe_screen",
    description="What is on my screen?",
    event_bus=None,
    tool_arguments=None,
    confirmation_calls=None,
    tool_sequence=None,
    extra_tool_schemas=None,
    schemas_seen=None,
    messages_seen=None,
    tools_by_name=None,
):
    candidate = RouteCandidate(
        provider_id="mock-provider",
        model_id="mock-vision-model",
        key_slot=0,
        score=1,
        fallback_available=False,
    )
    sequence = tool_sequence or [(tool_name, tool_arguments or {})]
    responses = [
        ToolCallResponse(
            tool_calls=[
                ToolCall(
                    id=f"capture-{index}",
                    name=name,
                    arguments=arguments,
                )
            ],
            content="",
            model=candidate.model_id,
            provider=candidate.provider_id,
        )
        for index, (name, arguments) in enumerate(sequence, start=1)
    ]
    responses.append(
        ChatResponse(
            content="Done.",
            model=candidate.model_id,
            provider=candidate.provider_id,
            usage=None,
            finish_reason="stop",
        )
    )
    async def call_model(_messages, tools, *_args, **_kwargs):
        if messages_seen is not None:
            messages_seen.append([
                (message.role, message.content)
                for message in _messages
            ])
        if schemas_seen is not None:
            schemas_seen.append([schema["name"] for schema in tools])
        return responses.pop(0)

    provider = SimpleNamespace(
        tool_call=AsyncMock(side_effect=call_model),
        chat=AsyncMock(return_value=ChatResponse(
            content="Done.",
            model=candidate.model_id,
            provider=candidate.provider_id,
            usage=None,
            finish_reason="stop",
        )),
    )
    requirements_seen = []

    class Fallback:
        async def execute_with_fallback(self, call, requirements, context):
            requirements_seen.append(requirements.vision)
            return await call(candidate, context)

    schema_names = dict.fromkeys(name for name, _arguments in sequence)
    schemas = [
        {
            "name": name,
            "description": "Perform the requested screen operation.",
            "parameters": {"type": "object", "properties": {}},
        }
        for name in schema_names
    ]
    schemas.extend(extra_tool_schemas or [])

    tool_registry = SimpleNamespace(
        get_tool_schemas=lambda **_kwargs: schemas,
        get_tool=lambda name: (tools_by_name or {}).get(name, capture_tool),
    )
    event_bus = event_bus or SimpleNamespace(publish=AsyncMock())
    loop = ReActLoop(
        provider_registry=SimpleNamespace(
            get_provider=lambda _provider_id: provider
        ),
        model_router=None,
        fallback_manager=Fallback(),
        tool_registry=tool_registry,
        key_manager=SimpleNamespace(
            get_key=lambda _provider_id, _slot: "mock-key"
        ),
        event_bus=event_bus,
        role_config=SimpleNamespace(
            get_assignment=lambda _role: SimpleNamespace(
                requirements=TaskRequirements()
            )
        ),
    )
    loop.screen_context_enabled = enabled
    loop.continuous_screen_vision_enabled = continuous_enabled
    loop.model_decides_screen_vision_enabled = model_decides_enabled

    async def confirm_desktop_control(*_args, **_kwargs):
        if confirmation_calls is not None:
            confirmation_calls.append(True)
        return True

    loop._request_tool_confirmation = AsyncMock(
        side_effect=confirm_desktop_control
    )
    response = asyncio.run(loop.execute(
        [ChatMessage(role="user", content=description)],
        screen_request_active=request_active,
    ))
    return response, provider, requirements_seen


def test_screen_context_settings_are_independent_and_default_off(settings_handler):
    settings = settings_handler.get_settings()

    assert settings["screen_context_enabled"] is False
    assert settings["model_decides_screen_vision_enabled"] is False
    assert settings["continuous_screen_vision_enabled"] is False
    assert settings["continuous_screen_vision_interval_ms"] == 10_000


def test_screen_context_settings_round_trip(settings_handler):
    runtime = SimpleNamespace(
        screen_context_enabled=False,
        model_decides_screen_vision_enabled=False,
        on_demand_screen_context_enabled=False,
        continuous_screen_vision_enabled=False,
    )
    settings_handler.react_loop = runtime

    async def save_and_load():
        saved = await settings_handler._save_settings({
            "screen_context_enabled": True,
            "model_decides_screen_vision_enabled": True,
            "continuous_screen_vision_enabled": True,
            "continuous_screen_vision_interval_ms": 12_000,
        })
        loaded = settings_handler.get_settings()
        return saved, loaded

    saved, loaded = asyncio.run(save_and_load())

    assert saved["screen_context_enabled"] is True
    assert saved["model_decides_screen_vision_enabled"] is True
    assert saved["continuous_screen_vision_enabled"] is True
    assert saved["continuous_screen_vision_interval_ms"] == 12_000
    assert loaded["screen_context_enabled"] is True
    assert loaded["model_decides_screen_vision_enabled"] is True
    assert loaded["continuous_screen_vision_enabled"] is True
    assert loaded["continuous_screen_vision_interval_ms"] == 12_000
    assert runtime.screen_context_enabled is True
    assert runtime.on_demand_screen_context_enabled is True
    assert runtime.continuous_screen_vision_enabled is True
    assert runtime.model_decides_screen_vision_enabled is True

    settings_handler._apply_runtime_settings({
        **loaded,
        "screen_context_enabled": False,
        "model_decides_screen_vision_enabled": False,
        "continuous_screen_vision_enabled": True,
    })
    assert runtime.screen_context_enabled is False
    assert runtime.model_decides_screen_vision_enabled is False
    assert runtime.on_demand_screen_context_enabled is False
    assert runtime.continuous_screen_vision_enabled is True


def test_legacy_five_second_interval_is_migrated_to_ten_seconds(
    settings_handler,
):
    settings_handler.settings_path.write_text(
        json.dumps({"continuous_screen_vision_interval_ms": 5_000}),
        encoding="utf-8",
    )

    settings = settings_handler.get_settings()

    assert settings["continuous_screen_vision_interval_ms"] == 10_000


@pytest.mark.parametrize("interval", [10_000, 60_000])
def test_screen_vision_sampling_interval_accepts_safe_bounds(
    settings_handler, interval
):
    settings_handler._apply_runtime_settings({
        **settings_handler.get_settings(),
        "continuous_screen_vision_interval_ms": interval,
    })


@pytest.mark.parametrize("interval", [9_999, 60_001, True, 10.0, "10000"])
def test_screen_vision_sampling_interval_rejects_invalid_values(
    settings_handler, interval
):
    with pytest.raises(ValueError, match="continuous_screen_vision_interval_ms"):
        settings_handler._apply_runtime_settings({
            **settings_handler.get_settings(),
            "continuous_screen_vision_interval_ms": interval,
        })


def test_screen_context_requires_setting_and_relevant_request():
    assert not _should_observe_screen(False, "Inspect the screen")
    assert not _should_observe_screen(False, "What is on my screen?")
    assert not _should_observe_screen(True, "Tell me a joke")
    assert _should_observe_screen(True, "Take a screenshot of the desktop")
    assert _should_control_desktop(
        True,
        "I want you to open Word and type this text",
    )
    assert not _should_control_desktop(True, "Tell me a joke")
    assert _requires_desktop_control_tool(
        True,
        "Open Notepad and type a test sentence",
    )
    assert _requires_desktop_control_tool(
        True,
        "Use desktop control to inspect the open Explorer window",
    )
    assert _requires_desktop_control_tool(
        True,
        "Click Save on my screen",
    )
    assert _requires_desktop_control_tool(
        True,
        "Quiero usar computer use para escribir en el Bloc de notas",
    )
    assert _requires_desktop_control_tool(
        True,
        "Quiero que uses computer use para abrir el Bloc de notas",
    )
    assert _requires_desktop_control_tool(
        True,
        "Controla el escritorio y abre Configuración",
    )


def test_continuous_screen_vision_allows_model_selected_screen_capture():
    capture_tool = SimpleNamespace(
        name="computer.observe_screen",
        description="Screen observation tool",
        permission_level="READ_ONLY",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(),
    )
    _make_loop(
        enabled=False,
        request_active=False,
        continuous_enabled=True,
        capture_tool=capture_tool,
        description="Help me with this task.",
    )

    capture_tool.execute.assert_awaited_once()


def test_desktop_action_uses_only_desktop_control_not_shell_tools():
    call_count = {"n": 0}

    async def execute(params):
        assert screen_observation_is_allowed()
        call_count["n"] += 1
        # First call is the legacy preflight (list_windows).
        if params.get("action") == "list_windows":
            return SimpleNamespace(
                success=True,
                output=json.dumps({
                    "desktop_backend": "windows_host",
                    "windows": [],
                }),
                error=None,
            )
        return SimpleNamespace(
            success=True,
            output={"clicked": "Save", "screenshot_bytes": b"verified-frame"},
            error=None,
        )

    action_tool = SimpleNamespace(
        name="computer.desktop_control",
        description="Control the desktop on explicit request.",
        permission_level="LOW_RISK",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(side_effect=execute),
    )
    schemas_seen = []
    messages_seen = []
    _make_loop(
        enabled=False,
        request_active=True,
        continuous_enabled=True,
        capture_tool=action_tool,
        tool_sequence=[
            (
                "computer.desktop_control",
                {"action": "observe_ui", "window_handle": 42},
            ),
            (
                "computer.desktop_control",
                {
                    "action": "click_element",
                    "window_handle": 42,
                    "element_id": "save-1",
                    "target_description": "Save button",
                },
            ),
        ],
        extra_tool_schemas=[
            {
                "name": "powershell_tool",
                "description": "Run a PowerShell command.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "filesystem_tool",
                "description": "Read or write files.",
                "parameters": {"type": "object", "properties": {}},
            },
        ],
        schemas_seen=schemas_seen,
        messages_seen=messages_seen,
        description="Click Save on my screen.",
    )

    assert action_tool.execute.await_count == 3
    assert action_tool.execute.await_args_list[0].args[0] == {
        "action": "list_windows",
    }
    assert len(schemas_seen) >= 2
    assert all(
        names == ["computer.desktop_control"]
        for names in schemas_seen
    )
    preflight_message = next(
        content
        for role, content in messages_seen[0]
        if role == "user"
        and isinstance(content, str)
        and "escritorio real del usuario" in content
    )
    assert "computer.runtime" in preflight_message
    assert "computer.desktop_control" in preflight_message
    assert "shell commands" in preflight_message


def test_desktop_control_preflight_failure_stops_without_calling_model():
    action_tool = SimpleNamespace(
        name="computer.desktop_control",
        description="Control the desktop on explicit request.",
        permission_level="LOW_RISK",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(return_value=SimpleNamespace(
            success=False,
            output=None,
            error="Desktop session unavailable.",
        )),
    )

    with pytest.raises(RuntimeError, match="Desktop-control preflight failed"):
        _make_loop(
            enabled=False,
            request_active=True,
            capture_tool=action_tool,
            tool_name="computer.desktop_control",
            description="Open Notepad and type a test sentence.",
        )

    action_tool.execute.assert_awaited_once_with({
        "action": "list_windows",
    })


def test_desktop_control_ignores_general_screen_setting_but_requires_explicit_request():
    async def execute(_params):
        assert screen_observation_is_allowed()
        return SimpleNamespace(
            success=True,
            output={"action": "click", "screenshot_bytes": b"verified-frame"},
            error=None,
        )

    action_tool = SimpleNamespace(
        name="computer.desktop_control",
        description="Control the desktop on explicit request.",
        permission_level="LOW_RISK",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(side_effect=execute),
    )

    confirmation_calls = []
    _make_loop(
        enabled=False,
        request_active=True,
        capture_tool=action_tool,
        tool_name="computer.desktop_control",
        description="Open Notepad and type a test sentence.",
        confirmation_calls=confirmation_calls,
    )
    assert action_tool.execute.await_count == 2
    assert action_tool.execute.await_args_list[0].args[0] == {
        "action": "list_windows",
    }
    assert confirmation_calls == [True]

    action_tool.execute.reset_mock()
    _make_loop(
        enabled=False,
        request_active=False,
        capture_tool=action_tool,
        tool_name="computer.desktop_control",
        description="Tell me a joke.",
    )
    action_tool.execute.assert_not_awaited()


def test_desktop_control_allows_coordinate_actions_on_explicit_request():
    action_tool = SimpleNamespace(
        name="computer.desktop_control",
        description="Control the desktop on explicit request.",
        permission_level="LOW_RISK",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(),
    )
    _make_loop(
        enabled=False,
        request_active=True,
        capture_tool=action_tool,
        tool_name="computer.desktop_control",
        description="Open Notepad and type a test sentence.",
        tool_arguments={
            "action": "click",
            "window_handle": 42,
            "x": 20,
            "y": 30,
            "target_description": "Notepad document",
        },
    )

    assert action_tool.execute.await_count == 2
    assert action_tool.execute.await_args_list[0].args[0] == {
        "action": "list_windows",
    }
    assert action_tool.execute.await_args_list[1].args[0] == {
        "action": "click",
        "window_handle": 42,
        "x": 20,
        "y": 30,
        "target_description": "Notepad document",
    }


def test_desktop_request_offers_browser_control_for_web_pages():
    desktop_tool = SimpleNamespace(
        name="computer.desktop_control",
        description="Native desktop UIA controls.",
        permission_level="LOW_RISK",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(return_value=SimpleNamespace(
            success=True,
            output={"action": "list_windows", "result": []},
            error=None,
            safe_to_retry=True,
        )),
    )
    browser_tool = SimpleNamespace(
        name="browser_control",
        description="Page-scoped browser controls.",
        permission_level="LOW_RISK",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(return_value=SimpleNamespace(
            success=True,
            output={"action": "snapshot"},
            error=None,
            safe_to_retry=True,
        )),
    )
    schemas_seen = []

    _make_loop(
        enabled=False,
        request_active=True,
        capture_tool=desktop_tool,
        tool_name="browser_control",
        tool_arguments={"action": "snapshot"},
        description="Open Chrome and then click the search field.",
        extra_tool_schemas=[
            {"name": "computer.desktop_control"},
            {"name": "browser_control"},
        ],
        schemas_seen=schemas_seen,
        tools_by_name={
            "computer.desktop_control": desktop_tool,
            "browser_control": browser_tool,
        },
    )

    assert "computer.desktop_control" in schemas_seen[0]
    assert "browser_control" in schemas_seen[0]
    browser_tool.execute.assert_awaited_once_with({"action": "snapshot"})


@pytest.mark.parametrize(
    "tool_name",
    ["computer.observe_screen", "screenshot_tool"],
)
def test_continuous_screen_vision_allows_screen_capture_when_requested(tool_name):
    capture_tool = SimpleNamespace(
        name=tool_name,
        description="Screen observation tool",
        permission_level="READ_ONLY",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(),
    )
    _make_loop(
        enabled=False,
        request_active=True,
        continuous_enabled=True,
        capture_tool=capture_tool,
        tool_name=tool_name,
        description="Describe my screen.",
    )

    capture_tool.execute.assert_awaited_once()


@pytest.mark.parametrize(
    "description",
    [
        "Explain what a word means",
        "Write a word in the answer",
        "Select a word in this sentence",
        "What is Microsoft Excel?",
        "¿Qué es Excel?",
        "¿Qué significa word?",
        "What does Word mean?",
        "What does the phrase 'click the Save button' mean?",
        "Explain what click the Save button means",
        "Explain the phrase 'inspect my screen'",
        "Explica la frase 'mira mi pantalla'",
        "Translate the phrase 'click the Save button'",
        "Traduce la frase 'click the Save button'",
        "¿Qué significa la frase 'click the Save button'?",
        "What is Notepad?",
        "Tell me about Excel",
        "Tell me a joke",
        "Open Word",
        "Abre Word",
    ],
)
def test_general_questions_and_app_launches_do_not_request_screen_capture(
    description,
):
    assert not _should_observe_screen(True, description)

    capture_tool = SimpleNamespace(
        name="computer.observe_screen",
        description="Screen observation tool",
        permission_level="READ_ONLY",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(),
    )
    _make_loop(
        enabled=False,
        request_active=_should_observe_screen(True, description),
        capture_tool=capture_tool,
        description=description,
    )

    capture_tool.execute.assert_not_awaited()


@pytest.mark.parametrize(
    "description",
    [
        "Mira mi pantalla",
        "Describe my screen",
        "What is in the open window?",
        "What is visible in the active window?",
        "Describe the open Excel app",
        "Inspect my open Word window",
        "inspect my screen",
        "What is in the open Excel window?",
        "¿Qué ves en mi pantalla?",
        "¿Qué hay en la ventana abierta?",
        "Haz clic en la aplicación Word",
        "Click the Word application icon",
        "Click the Save button on screen",
        "Take a screenshot of the desktop",
    ],
)
def test_explicit_screen_inspection_and_actions_request_capture(description):
    assert _should_observe_screen(True, description)


def test_orchestrator_forwards_explicit_screen_context_as_ephemeral_image():
    screenshot = b"mock-screen-frame"
    context = {
        "screenshot_bytes": screenshot,
        "active_window": {"title": "Mock app"},
    }
    observe = SimpleNamespace(
        success=True,
        output=context,
        error=None,
    )
    tool = SimpleNamespace(
        execute=AsyncMock(return_value=observe),
        select_window_for_request=Mock(return_value=42),
    )
    messages = []

    asyncio.run(_append_requested_screen_observation(
        messages,
        SimpleNamespace(get_tool=lambda _name: tool),
        "task-1",
        "Read the spreadsheet behind the HELIX window",
    ))

    tool.select_window_for_request.assert_called_once_with(
        "Read the spreadsheet behind the HELIX window"
    )
    tool.execute.assert_awaited_once_with({"window_handle": 42})
    assert messages[0].image_bytes == screenshot
    assert "Mock app" in messages[0].content
    assert context["screenshot_bytes"] == screenshot
    assert not screen_observation_is_allowed()


def test_orchestrator_reports_screen_observation_exceptions(caplog):
    tool = SimpleNamespace(
        execute=AsyncMock(side_effect=RuntimeError("capture failed")),
    )
    messages = []

    asyncio.run(_append_requested_screen_observation(
        messages,
        SimpleNamespace(get_tool=lambda _name: tool),
        "task-2",
    ))

    tool.execute.assert_awaited_once_with({})
    assert "RuntimeError" in messages[0].content
    assert "Do not claim to know what is visible" in messages[0].content
    assert "On-demand screen observation raised an error" in caplog.text
    assert not screen_observation_is_allowed()


def test_react_loop_blocks_capture_when_feature_is_off():
    capture_tool = SimpleNamespace(
        name="computer.observe_screen",
        description="Screen observation tool",
        permission_level="READ_ONLY",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(),
    )
    schemas_seen = []
    response, provider, requirements_seen = _make_loop(
        enabled=False,
        request_active=True,
        capture_tool=capture_tool,
        schemas_seen=schemas_seen,
    )

    assert response.content == "Done."
    capture_tool.execute.assert_not_awaited()
    assert requirements_seen == [False]
    provider.tool_call.assert_not_awaited()
    provider.chat.assert_awaited_once()
    assert all("computer.observe_screen" not in names for names in schemas_seen)


def test_desktop_actions_are_not_offered_without_explicit_request():
    action_tool = SimpleNamespace(
        name="computer.desktop_control",
        description="Control the desktop on explicit request.",
        permission_level="LOW_RISK",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(),
    )
    schemas_seen = []

    _make_loop(
        enabled=False,
        request_active=False,
        capture_tool=action_tool,
        tool_name="computer.desktop_control",
        description="Tell me a joke.",
        schemas_seen=schemas_seen,
    )

    action_tool.execute.assert_not_awaited()
    assert all("computer.desktop_control" not in names for names in schemas_seen)


def test_react_loop_routes_ephemeral_capture_to_vision_model(tmp_path):
    screenshot = b"mock image bytes"

    async def observe(_arguments):
        assert screen_observation_is_allowed()
        return SimpleNamespace(
            success=True,
            output={"screenshot_bytes": screenshot, "active_window": "Mock app"},
            error=None,
        )

    capture_tool = SimpleNamespace(
        name="computer.observe_screen",
        description="Screen observation tool",
        permission_level="READ_ONLY",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(side_effect=observe),
    )
    response, provider, requirements_seen = _make_loop(
        enabled=True,
        request_active=True,
        capture_tool=capture_tool,
    )

    assert response.content == "Done."
    capture_tool.execute.assert_awaited_once()
    assert requirements_seen == [False, True]
    assert any(
        message.image_bytes == screenshot
        for message in provider.tool_call.await_args_list[1].args[0]
    )
    assert list(tmp_path.iterdir()) == []


def test_screenshot_tool_image_is_attached_to_next_model_turn_when_enabled():
    screenshot = b"mock screenshot bytes"
    event_bus = SimpleNamespace(publish=AsyncMock())

    async def capture(_arguments):
        assert screen_observation_is_allowed()
        return SimpleNamespace(success=True, output=screenshot, error=None)

    screenshot_tool = SimpleNamespace(
        name="screenshot_tool",
        description="Capture a screenshot.",
        permission_level="READ_ONLY",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(side_effect=capture),
    )
    response, provider, requirements_seen = _make_loop(
        enabled=True,
        continuous_enabled=True,
        request_active=True,
        capture_tool=screenshot_tool,
        tool_name="screenshot_tool",
        description="Take a screenshot of the desktop.",
        event_bus=event_bus,
    )

    assert response.content == "Done."
    screenshot_tool.execute.assert_awaited_once()
    assert requirements_seen == [False, True]
    follow_up_messages = provider.tool_call.await_args_list[1].args[0]
    assert any(message.image_bytes == screenshot for message in follow_up_messages)
    assert any(
        message.role == "tool"
        and "Screenshot captured successfully" in message.content
        for message in follow_up_messages
    )
    published_events = [call.args[0] for call in event_bus.publish.await_args_list]
    assert "AGENT_MESSAGE" not in published_events
    assert all(
        screenshot.decode() not in repr(call.args[1])
        for call in event_bus.publish.await_args_list
    )


def test_disabled_screen_context_blocks_model_selected_observation():
    capture_tool = SimpleNamespace(
        name="computer.observe_screen",
        description="Screen observation tool",
        permission_level="READ_ONLY",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(),
    )
    _make_loop(
        enabled=False,
        request_active=True,
        capture_tool=capture_tool,
    )

    capture_tool.execute.assert_not_awaited()


@pytest.mark.parametrize(
    ("enabled", "continuous_enabled", "model_decides_enabled"),
    [
        (False, True, False),
        (False, False, True),
    ],
    ids=["continuous", "model-decides"],
)
def test_enabled_screen_vision_mode_allows_model_selected_capture(
    enabled,
    continuous_enabled,
    model_decides_enabled,
):
    screenshot = b"model-selected-frame"

    async def observe(_arguments):
        assert screen_observation_is_allowed()
        return SimpleNamespace(
            success=True,
            output={"screenshot_bytes": screenshot, "active_window": "Mock app"},
            error=None,
        )

    capture_tool = SimpleNamespace(
        name="computer.observe_screen",
        description="Capture the current screen.",
        permission_level="READ_ONLY",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(side_effect=observe),
    )
    response, provider, requirements_seen = _make_loop(
        enabled=enabled,
        request_active=False,
        continuous_enabled=continuous_enabled,
        model_decides_enabled=model_decides_enabled,
        capture_tool=capture_tool,
        description="Help me with this task.",
    )

    assert response.content == "Done."
    capture_tool.execute.assert_awaited_once()
    assert requirements_seen == [False, True]
    assert any(
        message.image_bytes == screenshot
        for message in provider.tool_call.await_args_list[1].args[0]
    )


def test_on_demand_screen_context_does_not_allow_unsolicited_capture():
    capture_tool = SimpleNamespace(
        name="computer.observe_screen",
        description="Capture the current screen.",
        permission_level="READ_ONLY",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(),
    )
    _make_loop(
        enabled=True,
        request_active=False,
        capture_tool=capture_tool,
        description="Help me with this task.",
    )

    capture_tool.execute.assert_not_awaited()


def test_model_decides_screen_vision_does_not_enable_desktop_actions():
    action_tool = SimpleNamespace(
        name="computer.click_element",
        description="Click a visible control.",
        permission_level="LOW_RISK",
        requires_confirmation=False,
        validate_params=lambda _args: True,
        execute=AsyncMock(),
    )
    _make_loop(
        enabled=False,
        request_active=False,
        model_decides_enabled=True,
        capture_tool=action_tool,
        tool_name="computer.click_element",
        description="Help me with this task.",
    )

    action_tool.execute.assert_not_awaited()


def test_observe_tool_requires_explicit_policy_and_keeps_image_in_memory():
    tool = ScreenObserveTool()
    tool.capture_context = AsyncMock(return_value={
        "screenshot_bytes": b"ephemeral",
        "active_window": {"title": "Mock window"},
    })
    tool.screen_engine.list_windows = lambda: [
        {
            "window_handle": 123,
            "title": "Mock window",
            "is_foreground": True,
            "bounds": {"width": 640, "height": 480},
        },
    ]
    tool.screen_engine.get_active_window_info = lambda: {
        "hwnd": 123,
        "title": "Mock window",
    }

    blocked = asyncio.run(tool.execute({}))
    assert not blocked.success
    tool.capture_context.assert_not_awaited()

    with screen_observation_scope(True):
        allowed = asyncio.run(tool.execute({}))

    assert allowed.success
    assert allowed.output["screenshot_bytes"] == b"ephemeral"
    tool.capture_context.assert_awaited_once_with(window_handle=123)
    assert not screen_observation_is_allowed()


def test_screen_observation_selects_requested_app_and_excludes_helix_windows():
    tool = ScreenObserveTool()
    tool.screen_engine.list_windows = lambda: [
        {
            "window_handle": 10,
            "title": "HELIX",
            "is_foreground": True,
            "bounds": {"width": 400, "height": 600},
        },
        {
            "window_handle": 20,
            "title": "Google Chrome - Inbox",
            "is_foreground": False,
            "bounds": {"width": 1200, "height": 800},
        },
        {
            "window_handle": 30,
            "title": "Microsoft Word - Draft",
            "is_foreground": False,
            "bounds": {"width": 900, "height": 700},
        },
    ]
    tool.screen_engine.get_active_window_info = lambda: {
        "hwnd": 10,
        "title": "HELIX",
    }

    with screen_observation_scope(True):
        assert (
            tool.select_window_for_request("Read the open Microsoft Word draft")
            == 30
        )


def test_keyboard_action_skips_screenshot_when_screen_context_is_disabled(monkeypatch):
    keyboard = KeyboardTool.__new__(KeyboardTool)
    keyboard.press_key = AsyncMock()
    capture = Mock(return_value={"screenshot_bytes": b"mock"})
    monkeypatch.setattr(ScreenEngine, "capture_context", capture)

    result = asyncio.run(keyboard.execute({"key": "tab"}))

    assert result.success
    assert result.output == {"key": "tab"}
    keyboard.press_key.assert_awaited_once_with("tab")
    capture.assert_not_called()


def test_desktop_capture_and_uia_tools_do_not_access_screen_without_consent():
    computer = ComputerTool()
    active_window = Mock(return_value={"hwnd": 1})
    computer.screen_engine = SimpleNamespace(
        get_active_window_info=active_window,
        capture_full=Mock(return_value=b"must-not-capture"),
    )

    with pytest.raises(RuntimeError, match="disabled"):
        asyncio.run(computer.click_on_element("Save"))

    assert not active_window.called
    assert not computer.screen_engine.capture_full.called

    screenshot_tool = ScreenshotTool()
    screenshot_tool.capture_screen = AsyncMock(return_value=b"must-not-capture")
    result = asyncio.run(screenshot_tool.execute({"operation": "capture_screen"}))
    assert not result.success
    screenshot_tool.capture_screen.assert_not_awaited()


def test_deferred_desktop_control_runs_browser_and_delegation_before_computer_use():
    from services.agent.core.orchestrator_intents import (
        _has_explicit_desktop_control_intent,
        _requires_desktop_control_tool,
    )
    from services.agent.core.tool_registry import ToolRegistry
    from services.agent.tools.base_tool import BaseTool, ToolResult
    from services.agent.tools.request_capability_tool import RequestCapabilityTool

    prompt = (
        "utiliza el control de navegador para ver cual es el precio de vida en "
        "piantini vs naco y luego usa el computer use para generar un informe "
        "dado por un agente(prompt de ejemplo)"
    )
    assert _has_explicit_desktop_control_intent(True, prompt)
    assert not _requires_desktop_control_tool(True, prompt)

    class _MockTool(BaseTool):
        def __init__(self, tool_name: str, output_value: dict):
            self._name = tool_name
            self._output_value = output_value
            self.calls = []

        @property
        def name(self):
            return self._name

        @property
        def description(self):
            return self._name

        @property
        def permission_level(self):
            return "LOW_RISK"

        @property
        def requires_confirmation(self):
            return False

        def validate_params(self, _params):
            return True

        def get_schema(self):
            return {"name": self.name, "description": self.description, "parameters": {"type": "object"}}

        async def execute(self, params):
            self.calls.append(params)
            return ToolResult(success=True, output=self._output_value)

    browser_tool = _MockTool("browser_control", {"title": "Piantini vs Naco"})
    delegate_tool = _MockTool("delegate_task", {"report": "Informe generado"})
    runtime_tool = _MockTool("computer.runtime", {"ok": True, "status": "started"})

    registry = ToolRegistry()
    registry.register_tool(browser_tool)
    registry.register_tool(delegate_tool)
    registry.register_tool(runtime_tool)
    registry.register_tool(RequestCapabilityTool())

    steps = iter([
        SimpleNamespace(
            content="",
            tool_calls=[SimpleNamespace(id="tc-1", name="browser_control", arguments={"action": "navigate", "url": "https://example.com"})],
        ),
        SimpleNamespace(
            content="",
            tool_calls=[SimpleNamespace(id="tc-2", name="delegate_task", arguments={"task": "Generar informe"})],
        ),
        SimpleNamespace(
            content="",
            tool_calls=[SimpleNamespace(id="tc-3", name="request_capability", arguments={"family": "windows", "reason": "Now run computer use"})],
        ),
        SimpleNamespace(
            content="",
            tool_calls=[SimpleNamespace(id="tc-4", name="computer.runtime", arguments={"action": "start"})],
        ),
        ChatResponse(content="Listo", model="mock-model", provider="mock", usage=None, finish_reason="stop"),
    ])
    schemas_seen = []

    async def tool_call(messages, tools=None, model=None, **_kwargs):
        schemas_seen.append([t["name"] for t in (tools or [])])
        return next(steps)

    provider = SimpleNamespace(
        tool_call=AsyncMock(side_effect=tool_call),
        chat=AsyncMock(return_value=ChatResponse(
            content="Listo",
            model="mock-model",
            provider="mock",
            usage=None,
            finish_reason="stop",
        )),
        supports_tool_calling=True,
    )
    provider_registry = SimpleNamespace(
        get_provider=lambda _pid: provider,
        get_registered_provider=lambda _pid: provider,
    )
    candidate = SimpleNamespace(provider_id="mock", model_id="mock-model", key_slot=0, vision=True)
    async def execute_with_fallback(fn, _req, ctx):
        return await fn(candidate, ctx)

    fallback_manager = SimpleNamespace(
        execute_with_fallback=execute_with_fallback,
    )
    loop = ReActLoop(
        model_router=None,
        provider_registry=provider_registry,
        fallback_manager=fallback_manager,
        tool_registry=registry,
        key_manager=SimpleNamespace(get_key=lambda _pid, _slot: "mock-key"),
        event_bus=SimpleNamespace(publish=AsyncMock()),
        role_config=SimpleNamespace(
            get_assignment=lambda _role: SimpleNamespace(requirements=TaskRequirements())
        ),
    )

    loop._request_tool_confirmation = AsyncMock(return_value=True)
    result = asyncio.run(
        loop.execute(
            messages=[ChatMessage(role="user", content=prompt)],
            task_id="task-multi-stage",
            screen_request_active=True,
        )
    )

    assert result.content == "Listo"
    # Step 1 must have browser_control and delegate_task without prematurely starting computer.runtime.
    assert "browser_control" in schemas_seen[0]
    assert "delegate_task" in schemas_seen[0]
    assert "computer.runtime" not in schemas_seen[0]
    # After request_capability(family="windows"), computer.runtime becomes available and runs.
    assert "computer.runtime" in schemas_seen[3]
    assert len(browser_tool.calls) == 1
    assert len(delegate_tool.calls) == 1
    assert runtime_tool.calls == [{"action": "start"}]


def test_immediate_desktop_control_in_v2_keeps_computer_runtime():
    from services.agent.core.tool_registry import ToolRegistry
    from services.agent.tools.base_tool import BaseTool, ToolResult

    class _RuntimeTool(BaseTool):
        def __init__(self):
            self.calls = []

        @property
        def name(self):
            return "computer.runtime"

        @property
        def description(self):
            return "Desktop runtime"

        @property
        def permission_level(self):
            return "EXECUTE"

        @property
        def requires_confirmation(self):
            return False

        def validate_params(self, _params):
            return True

        def get_schema(self):
            return {"name": self.name, "description": self.description, "parameters": {"type": "object"}}

        async def execute(self, params):
            self.calls.append(params)
            if params.get("action") == "screenshot":
                return ToolResult(success=True, output=b"img")
            return ToolResult(success=True, output={"ok": True, "status": "started"})

    runtime_tool = _RuntimeTool()
    registry = ToolRegistry()
    registry.register_tool(runtime_tool)

    steps = iter([
        SimpleNamespace(
            content="",
            tool_calls=[SimpleNamespace(id="tc-1", name="computer.runtime", arguments={"action": "launch", "application": "notepad"})],
        ),
        ChatResponse(content="Abierto", model="mock-model", provider="mock", usage=None, finish_reason="stop"),
    ])
    schemas_seen = []

    async def tool_call(messages, tools=None, model=None, **_kwargs):
        schemas_seen.append([t["name"] for t in (tools or [])])
        return next(steps)

    provider = SimpleNamespace(
        tool_call=AsyncMock(side_effect=tool_call),
        chat=AsyncMock(return_value=ChatResponse(
            content="Listo",
            model="mock-model",
            provider="mock",
            usage=None,
            finish_reason="stop",
        )),
        supports_tool_calling=True,
    )
    provider_registry = SimpleNamespace(
        get_provider=lambda _pid: provider,
        get_registered_provider=lambda _pid: provider,
    )
    candidate = SimpleNamespace(provider_id="mock", model_id="mock-model", key_slot=0, vision=True)
    async def execute_with_fallback(fn, _req, ctx):
        return await fn(candidate, ctx)

    fallback_manager = SimpleNamespace(
        execute_with_fallback=execute_with_fallback,
    )
    loop = ReActLoop(
        model_router=None,
        provider_registry=provider_registry,
        fallback_manager=fallback_manager,
        tool_registry=registry,
        key_manager=SimpleNamespace(get_key=lambda _pid, _slot: "mock-key"),
        event_bus=SimpleNamespace(publish=AsyncMock()),
        role_config=SimpleNamespace(
            get_assignment=lambda _role: SimpleNamespace(requirements=TaskRequirements())
        ),
    )

    loop._request_tool_confirmation = AsyncMock(return_value=True)
    prompt = "Usa computer use para abrir el Bloc de notas"
    result = asyncio.run(
        loop.execute(
            messages=[ChatMessage(role="user", content=prompt)],
            task_id="task-immediate-v2",
            screen_request_active=True,
        )
    )

    assert result.content == "Abierto"
    assert schemas_seen[0] == ["computer.runtime"]
    assert any(call.get("action") == "launch" for call in runtime_tool.calls)


def test_desktop_control_can_chain_to_other_capabilities_via_request_capability():
    from services.agent.core.tool_registry import ToolRegistry
    from services.agent.tools.base_tool import BaseTool, ToolResult
    from services.agent.tools.request_capability_tool import RequestCapabilityTool

    class _MockTool(BaseTool):
        def __init__(self, tool_name: str, output_value):
            self._name = tool_name
            self._output_value = output_value
            self.calls = []

        @property
        def name(self):
            return self._name

        @property
        def description(self):
            return self._name

        @property
        def permission_level(self):
            return "LOW_RISK"

        @property
        def requires_confirmation(self):
            return False

        def validate_params(self, _params):
            return True

        def get_schema(self):
            return {"name": self.name, "description": self.description, "parameters": {"type": "object"}}

        async def execute(self, params):
            self.calls.append(params)
            if callable(self._output_value):
                return self._output_value(params)
            return ToolResult(success=True, output=self._output_value)

    runtime_tool = _MockTool(
        "computer.runtime",
        lambda params: ToolResult(success=True, output=b"img")
        if params.get("action") == "screenshot"
        else ToolResult(success=True, output={"ok": True, "status": "started"}),
    )
    shell_tool = _MockTool("shell_tool", {"stdout": "done"})
    delegate_tool = _MockTool("delegate_task", {"ok": True})

    registry = ToolRegistry()
    registry.register_tool(runtime_tool)
    registry.register_tool(shell_tool)
    registry.register_tool(delegate_tool)
    registry.register_tool(RequestCapabilityTool())

    steps = iter([
        SimpleNamespace(
            content="",
            tool_calls=[SimpleNamespace(id="tc-1", name="computer.runtime", arguments={"action": "launch", "application": "notepad"})],
        ),
        SimpleNamespace(
            content="",
            tool_calls=[SimpleNamespace(id="tc-2", name="request_capability", arguments={"family": "coding", "reason": "Run verification script next"})],
        ),
        SimpleNamespace(
            content="",
            tool_calls=[SimpleNamespace(id="tc-3", name="shell_tool", arguments={"command": "echo ok"})],
        ),
        ChatResponse(content="Encadenado", model="mock-model", provider="mock", usage=None, finish_reason="stop"),
    ])
    schemas_seen = []

    async def tool_call(messages, tools=None, model=None, **_kwargs):
        schemas_seen.append([t["name"] for t in (tools or [])])
        return next(steps)

    provider = SimpleNamespace(
        tool_call=AsyncMock(side_effect=tool_call),
        chat=AsyncMock(return_value=ChatResponse(
            content="Encadenado",
            model="mock-model",
            provider="mock",
            usage=None,
            finish_reason="stop",
        )),
        supports_tool_calling=True,
    )
    provider_registry = SimpleNamespace(
        get_provider=lambda _pid: provider,
        get_registered_provider=lambda _pid: provider,
    )
    candidate = SimpleNamespace(provider_id="mock", model_id="mock-model", key_slot=0, vision=True)

    async def execute_with_fallback(fn, _req, ctx):
        return await fn(candidate, ctx)

    loop = ReActLoop(
        model_router=None,
        provider_registry=provider_registry,
        fallback_manager=SimpleNamespace(execute_with_fallback=execute_with_fallback),
        tool_registry=registry,
        key_manager=SimpleNamespace(get_key=lambda _pid, _slot: "mock-key"),
        event_bus=SimpleNamespace(publish=AsyncMock()),
        role_config=SimpleNamespace(
            get_assignment=lambda _role: SimpleNamespace(requirements=TaskRequirements())
        ),
    )
    loop._request_tool_confirmation = AsyncMock(return_value=True)
    prompt = "Usa computer use para abrir el Bloc de notas y luego ejecuta un script"
    result = asyncio.run(
        loop.execute(
            messages=[ChatMessage(role="user", content=prompt)],
            task_id="task-chain-from-desktop",
            screen_request_active=True,
        )
    )

    assert result.content == "Encadenado"
    assert "shell_tool" not in schemas_seen[0]
    assert "request_capability" in schemas_seen[0]
    assert "shell_tool" in schemas_seen[2]
    assert len(shell_tool.calls) == 1


def test_goal_mode_offers_all_tools_and_disables_ask_user_question():
    from services.agent.core.tool_registry import ToolRegistry
    from services.agent.tools.base_tool import BaseTool, ToolResult

    class _MockTool(BaseTool):
        def __init__(self, tool_name: str):
            self._name = tool_name

        @property
        def name(self):
            return self._name

        @property
        def description(self):
            return self._name

        @property
        def permission_level(self):
            return "LOW_RISK"

        @property
        def requires_confirmation(self):
            return False

        def validate_params(self, _params):
            return True

        def get_schema(self):
            return {"name": self.name, "description": self.description, "parameters": {"type": "object"}}

        async def execute(self, _params):
            return ToolResult(success=True, output={})

    registry = ToolRegistry()
    for name in ("ask_user_question", "browser_control", "shell_tool", "delegate_task", "filesystem_tool"):
        registry.register_tool(_MockTool(name))

    schemas_seen = []

    async def tool_call(messages, tools=None, model=None, **_kwargs):
        schemas_seen.append({t["name"] for t in (tools or [])})
        return ChatResponse(content="Objetivo completado", model="mock-model", provider="mock", usage=None, finish_reason="stop")

    provider = SimpleNamespace(tool_call=AsyncMock(side_effect=tool_call), supports_tool_calling=True)
    provider_registry = SimpleNamespace(get_provider=lambda _pid: provider, get_registered_provider=lambda _pid: provider)
    candidate = SimpleNamespace(provider_id="mock", model_id="mock-model", key_slot=0, vision=True)

    async def execute_with_fallback(fn, _req, ctx):
        return await fn(candidate, ctx)

    loop = ReActLoop(
        model_router=None,
        provider_registry=provider_registry,
        fallback_manager=SimpleNamespace(execute_with_fallback=execute_with_fallback),
        tool_registry=registry,
        key_manager=SimpleNamespace(get_key=lambda _pid, _slot: "mock-key"),
        event_bus=SimpleNamespace(publish=AsyncMock()),
        role_config=SimpleNamespace(get_assignment=lambda _role: SimpleNamespace(requirements=TaskRequirements())),
    )
    assert loop.tool_routing_mode == "v2"

    result = asyncio.run(
        loop.execute(
            messages=[ChatMessage(role="user", content="Completa la tarea")],
            task_id="task-goal-all-tools",
            goal_mode=True,
        )
    )

    assert result.content == "Objetivo completado"
    assert "ask_user_question" not in schemas_seen[0]
    assert {"browser_control", "shell_tool", "delegate_task", "filesystem_tool"} <= schemas_seen[0]
