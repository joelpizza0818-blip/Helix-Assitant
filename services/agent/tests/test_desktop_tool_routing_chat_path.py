"""Chat-path checks for desktop tool selection.

These tests do not stub the tool catalog: they build the real ``ToolRegistry``
through native discovery and run the real ``ReActLoop`` against a scripted
provider, so the offered schemas and the rejection/failure messages are the ones
the product would produce for the same model output.
"""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from services.agent.ai.base_provider import (
    ChatMessage,
    ChatResponse,
    ToolCall,
    ToolCallResponse,
)
from services.agent.ai.model_router import RouteCandidate, TaskRequirements
from services.agent.core.react_loop import ReActLoop
from services.agent.core.tool_registry import ToolRegistry


def _real_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.auto_discover(str(Path(__file__).resolve().parents[1] / "tools"))
    return registry


def _run_chat(
    *,
    registry: ToolRegistry,
    prompt: str,
    tool_name: str,
    tool_arguments: dict,
    sticky_key: str,
    preferred_tool_names=None,
    screen_context_enabled: bool = False,
    screen_request_active: bool = False,
) -> tuple[list[str], list[tuple[str, str]]]:
    """Run one ReAct turn and capture the offered schemas and the messages."""
    candidate = RouteCandidate(
        provider_id="mock-provider",
        model_id="mock-model",
        key_slot=0,
        score=1,
        fallback_available=False,
    )
    responses = [
        ToolCallResponse(
            tool_calls=[
                ToolCall(id="call-1", name=tool_name, arguments=tool_arguments)
            ],
            content="",
            model=candidate.model_id,
            provider=candidate.provider_id,
        ),
        ChatResponse(
            content="Done.",
            model=candidate.model_id,
            provider=candidate.provider_id,
            usage=None,
            finish_reason="stop",
        ),
    ]
    offered: list[list[str]] = []
    messages_seen: list[list[tuple[str, str]]] = []

    async def call_model(messages, tools, *_args, **_kwargs):
        offered.append([schema["name"] for schema in tools or []])
        messages_seen.append(
            [(message.role, message.content) for message in messages]
        )
        return responses.pop(0)

    provider = SimpleNamespace(
        tool_call=AsyncMock(side_effect=call_model),
        chat=AsyncMock(
            return_value=ChatResponse(
                content="Done.",
                model=candidate.model_id,
                provider=candidate.provider_id,
                usage=None,
                finish_reason="stop",
            )
        ),
    )

    class _Fallback:
        async def execute_with_fallback(self, call, requirements, context):
            return await call(candidate, context)

    loop = ReActLoop(
        provider_registry=SimpleNamespace(
            get_provider=lambda _provider_id: provider
        ),
        model_router=None,
        fallback_manager=_Fallback(),
        tool_registry=registry,
        key_manager=SimpleNamespace(
            get_key=lambda _provider_id, _slot: "mock-key"
        ),
        event_bus=SimpleNamespace(publish=AsyncMock()),
        role_config=SimpleNamespace(
            get_assignment=lambda _role: SimpleNamespace(
                requirements=TaskRequirements()
            )
        ),
    )

    # ``execute`` derives the V2 sticky key from ``task_id``, so the families
    # added with ``add_v2_family(sticky_key, ...)`` apply to this turn.
    loop.screen_context_enabled = screen_context_enabled
    asyncio.run(
        loop.execute(
            [ChatMessage(role="user", content=prompt)],
            task_id=sticky_key,
            preferred_tool_names=preferred_tool_names,
            screen_request_active=screen_request_active,
        )
    )
    return offered[0], messages_seen[-1]


def test_chat_turn_offers_computer_runtime_and_not_legacy_mouse_tool():
    registry = _real_registry()
    registry.add_v2_family("chat-windows", "windows")
    registry.add_v2_family("chat-windows", "vision")

    offered, _messages = _run_chat(
        registry=registry,
        prompt="continúa",
        tool_name="computer.runtime",
        tool_arguments={"action": "get_windows"},
        sticky_key="chat-windows",
        screen_context_enabled=True,
        screen_request_active=True,
    )

    assert "computer.runtime" in offered
    assert "mouse_tool" not in offered
    assert "keyboard.press_key" not in offered


def test_chat_turn_offers_no_desktop_input_tool_without_screen_context():
    registry = _real_registry()
    registry.add_v2_family("chat-noscreen", "windows")
    registry.add_v2_family("chat-noscreen", "vision")

    offered, messages = _run_chat(
        registry=registry,
        prompt="continúa",
        tool_name="mouse_tool",
        tool_arguments={"operation": "move", "x": 10, "y": 10},
        sticky_key="chat-noscreen",
    )

    # ``mouse_tool`` no longer slips past the screen-action policy: it is hidden
    # by the router, so it cannot be offered while ``computer.runtime`` is
    # registered even though the policy would have filtered the latter out.
    assert "mouse_tool" not in offered
    assert "computer.runtime" not in offered
    transcript = "\n".join(content or "" for _role, content in messages)
    assert "Tool call rejected: tool was not offered to the model." in transcript


def test_chat_turn_shows_legacy_failure_reason_when_explicitly_requested():
    registry = _real_registry()

    _offered, messages = _run_chat(
        registry=registry,
        prompt="usa mouse_tool para mover el cursor",
        tool_name="mouse_tool",
        tool_arguments={"operation": "teleport", "x": 10, "y": 10},
        sticky_key="chat-preferred",
        preferred_tool_names=["mouse_tool"],
    )

    transcript = "\n".join(content or "" for _role, content in messages)
    assert "Desktop input failed:" in transcript
    assert "Invalid parameters for tool mouse_tool." in transcript
    assert (
        "The action could not be completed. Please try a different approach "
        "or try again."
    ) not in transcript
