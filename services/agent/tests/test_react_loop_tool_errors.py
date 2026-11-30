import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from services.agent.ai.base_provider import ChatMessage
from services.agent.core.react_loop import ReActLoop, _tool_failure_output


def _minimal_loop(event_bus=None):
    return ReActLoop(
        provider_registry=SimpleNamespace(),
        model_router=None,
        fallback_manager=SimpleNamespace(),
        tool_registry=SimpleNamespace(
            get_routing_metrics=lambda: {},
            get_all_tools=lambda: [],
        ),
        key_manager=SimpleNamespace(),
        event_bus=event_bus or SimpleNamespace(publish=AsyncMock()),
        role_config=SimpleNamespace(),
    )


def test_browser_page_failure_explains_missing_managed_page():
    message = _tool_failure_output(
        "read_active_browser_page",
        (
            "No recent browser page is available because browser_control has not supplied "
            "a fresh snapshot. First use browser_control with get_content, screenshot, or "
            "navigate; then retry."
        ),
        None,
    )

    assert "browser_control has not supplied a fresh snapshot" in message


def test_browser_control_failure_exposes_redacted_actionable_error():
    message = _tool_failure_output(
        "browser_control",
        "Could not capture page at https://github.com/account/settings?token=secret api_key=sk-test12345678",
        None,
    )

    assert message.startswith("Browser control failed:")
    assert "Could not capture page" in message
    assert "https://github.com/account/settings" in message
    assert "token=secret" not in message
    assert "sk-test12345678" not in message


def test_shell_failure_reports_exit_code_without_forwarding_stderr():
    message = _tool_failure_output(
        "powershell_tool",
        "Sensitive command output",
        SimpleNamespace(exit_code=1, stderr="Sensitive command output"),
    )

    assert "exit code 1" in message
    assert "Sensitive command output" not in message


def test_shell_failure_exposes_non_sensitive_command_diagnostic():
    message = _tool_failure_output(
        "powershell_tool",
        "The term 'Get-Thing' is not recognized as the name of a cmdlet.",
        SimpleNamespace(exit_code=1, stderr="same"),
    )

    assert "Get-Thing" in message
    assert "exit code 1" in message


def test_delegation_failure_preserves_safe_diagnostic():
    message = _tool_failure_output(
        "delegate_task",
        "Provider rejected request for https://example.test/private?token=secret",
        None,
    )

    assert message.startswith("Delegated agent failed:")
    assert "Provider rejected request" in message
    assert "token=secret" not in message


def test_filesystem_failure_preserves_operation_diagnostic():
    message = _tool_failure_output(
        "filesystem_tool",
        "[WinError 2] The system cannot find the file specified",
        None,
    )

    assert message == (
        "Filesystem operation failed: [WinError 2] The system cannot find the file specified"
    )


def test_desktop_control_failure_preserves_backend_diagnostic():
    message = _tool_failure_output(
        "computer.desktop_control",
        "Desktop action failed (BackendUnavailable): host desktop bridge is offline",
        None,
    )

    assert message.startswith("Desktop action failed:")
    assert "bridge is offline" in message


def test_computer_runtime_failure_preserves_diagnostic():
    message = _tool_failure_output(
        "computer.runtime",
        "no se pudo confirmar el texto escrito; no se reintentará para evitar duplicarlo",
        None,
    )

    assert message.startswith("Desktop action failed:")
    assert "no se pudo confirmar el texto escrito" in message


def test_mouse_tool_failure_preserves_invalid_parameter_diagnostic():
    message = _tool_failure_output(
        "mouse_tool",
        "Invalid mouse operation or parameters.",
        None,
    )

    assert message == "Desktop input failed: Invalid mouse operation or parameters."


def test_mouse_tool_failure_preserves_screen_bounds_diagnostic():
    message = _tool_failure_output(
        "mouse_tool",
        (
            "Mouse operation failed (ValueError): Mouse coordinates must be "
            "within the current screen (0..1919, 0..1079)."
        ),
        None,
    )

    assert message.startswith("Desktop input failed:")
    assert "within the current screen" in message


def test_keyboard_tool_failure_preserves_diagnostic():
    message = _tool_failure_output(
        "keyboard.press_key",
        "Keyboard input is not available (pynput could not be imported).",
        None,
    )

    assert message.startswith("Desktop input failed:")
    assert "pynput could not be imported" in message


def test_computer_use_engine_failure_preserves_diagnostic():
    message = _tool_failure_output(
        "computer.get_screen",
        "El adaptador nativo no está disponible. Revisa dependencias y permisos.",
        None,
    )

    assert message.startswith("Desktop action failed:")
    assert "adaptador nativo" in message


def test_runtime_diagnostics_failure_preserves_safe_diagnostic():
    message = _tool_failure_output(
        "system_diagnostics.get_runtime_info",
        "Runtime diagnostics unavailable: OSError",
        None,
    )

    assert message == "Runtime diagnostics failed: Runtime diagnostics unavailable: OSError"


def test_sensitive_shell_commands_force_confirmation_even_for_allow_all():
    assert ReActLoop._command_may_expose_sensitive_data(
        "powershell_tool", {"command": "Get-ChildItem Env:"}
    ) is True
    assert ReActLoop._command_may_expose_sensitive_data(
        "shell_tool", {"command": "echo hello"}
    ) is False


def test_delegation_context_comes_from_provider_context():
    captured = {}

    class _DelegateTool:
        name = "delegate_task"

        async def execute_with_context(self, _params, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(success=True, output={"ok": True})

    loop = _minimal_loop()
    messages = [
        ChatMessage(role="user", content="Revisa el incidente"),
        ChatMessage(role="assistant", content="Prepara un informe"),
    ]
    provider_context = {
        "messages": messages,
        "_helix_task_description": "Revisa el incidente y prepara un informe",
    }

    result = asyncio.run(
        loop._execute_tool(
            _DelegateTool(),
            {"task": "Generar informe"},
            "task-delegation",
            provider_context,
        )
    )

    assert result.success is True
    assert captured["parent_context"]["conversation_history"] == [
        {"role": "user", "content": "Revisa el incidente"},
        {"role": "assistant", "content": "Prepara un informe"},
    ]
    assert captured["parent_context"]["goal"] == (
        "Revisa el incidente y prepara un informe"
    )


def test_routing_kpi_ignores_schemas_without_a_name():
    published = []

    async def publish(event, payload):
        published.append((event, payload))

    loop = _minimal_loop(event_bus=SimpleNamespace(publish=publish))

    async def failing_inner(**_kwargs):
        loop._routing_trace_context.get()["offered_tool_names"].update(
            [None, "delegate_task"]
        )
        raise RuntimeError("inner failed")

    loop._execute_inner = failing_inner

    with pytest.raises(RuntimeError, match="inner failed"):
        asyncio.run(
            loop.execute(
                [ChatMessage(role="user", content="Prueba")],
                task_id="task-kpi",
            )
        )

    kpi = next(
        payload
        for event, payload in published
        if event == "TOOL_ROUTING_SESSION_KPI"
    )
    assert kpi["offered_tool_names"] == ["delegate_task"]
    assert kpi["unique_tools"] == 1


def test_text_only_provider_gets_an_explicit_screenshot_notice():
    from services.agent.ai.base_provider import ChatMessage, ChatResponse, ToolCall, ToolCallResponse
    from services.agent.ai.model_router import RouteCandidate, TaskRequirements
    from services.agent.tools.base_tool import ToolResult

    candidate = RouteCandidate(
        provider_id="copilot",
        model_id="copilot-auto",
        key_slot=0,
        score=1,
        fallback_available=False,
    )
    responses = [
        ToolCallResponse(
            tool_calls=[ToolCall(id="shot-1", name="screenshot_tool", arguments={})],
            content="",
            model="copilot-auto",
            provider="copilot",
        ),
        ChatResponse(
            content="Hecho",
            model="copilot-auto",
            provider="copilot",
            usage=None,
            finish_reason="stop",
        ),
    ]
    provider_calls = []

    async def tool_call(messages, _tools, _model, **_kwargs):
        provider_calls.append(
            [
                {
                    "content": message.content or "",
                    "has_image": bool(getattr(message, "image_bytes", None)),
                }
                for message in messages
            ]
        )
        return responses.pop(0)

    provider = SimpleNamespace(
        tool_call=AsyncMock(side_effect=tool_call),
    )
    tool = SimpleNamespace(
        name="screenshot_tool",
        execute=AsyncMock(
            return_value=ToolResult(
                success=True,
                output={"screenshot_bytes": b"\x89PNG\r\n\x1a\nfake"},
            )
        ),
        validate_params=lambda _arguments: True,
    )

    class Fallback:
        async def execute_with_fallback(self, call, _requirements, context):
            return await call(candidate, context)

    loop = ReActLoop(
        provider_registry=SimpleNamespace(
            get_provider=lambda _provider: provider,
            get_registered_provider=lambda _provider: provider,
        ),
        model_router=None,
        fallback_manager=Fallback(),
        tool_registry=SimpleNamespace(
            get_tool_schemas=lambda: [{
                "name": "screenshot_tool",
                "description": "Capture the screen.",
                "parameters": {"type": "object", "properties": {}},
            }],
            get_tool=lambda _name: tool,
        ),
        key_manager=SimpleNamespace(get_key=lambda _provider, _slot: "test-key"),
        event_bus=SimpleNamespace(publish=AsyncMock()),
        role_config=SimpleNamespace(
            get_assignment=lambda _role: SimpleNamespace(
                requirements=TaskRequirements()
            )
        ),
    )
    loop.screen_context_enabled = True
    loop.tool_verification_enabled = False

    asyncio.run(loop.execute(
        [ChatMessage(role="user", content="Take a screenshot")],
        role="main",
        max_iterations=2,
        screen_request_active=True,
    ))

    assert len(provider_calls) == 2
    follow_up = provider_calls[1]
    assert any("provider cannot receive images" in message["content"] for message in follow_up)
    assert any("no visual detail" in message["content"] for message in follow_up)
    assert not any(message["has_image"] for message in follow_up)
