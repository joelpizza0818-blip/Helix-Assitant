import asyncio
import sys
import pytest
from unittest.mock import AsyncMock, MagicMock
from services.agent.tools.script_runner_tool import ScriptRunnerTool
from services.agent.ai.base_provider import ChatMessage, ChatResponse, ToolCall, ToolCallResponse
from services.agent.core.react_loop import ReActLoop


@pytest.mark.asyncio
async def test_script_runner_python_execution():
    tool = ScriptRunnerTool()
    assert tool.name == "script_runner_tool"
    assert tool.permission_level == "EXECUTE"
    assert tool.requires_confirmation is True

    # Valid Python execution
    result = await tool.execute({
        "language": "python",
        "code": "import sys; print('Hello from Helix Script Runner'); sys.exit(0)",
    })
    assert result.success is True
    assert isinstance(result.output, dict)
    assert result.output["exit_code"] == 0
    assert "Hello from Helix Script Runner" in result.output["stdout"]
    assert result.output["duration_ms"] > 0


@pytest.mark.asyncio
async def test_script_runner_can_persist_reusable_script(tmp_path):
    destination = tmp_path / "scripts" / "hello.py"
    result = await ScriptRunnerTool().execute({
        "language": "python",
        "code": "print('saved')",
        "output_path": str(destination),
    })
    assert result.success is True
    assert destination.read_text(encoding="utf-8") == "print('saved')"
    assert result.output["output_path"] == str(destination.resolve())


@pytest.mark.asyncio
async def test_script_runner_failure_and_stderr():
    tool = ScriptRunnerTool()
    result = await tool.execute({
        "language": "python",
        "code": "import sys; sys.stderr.write('Simulated error\\n'); sys.exit(1)",
    })
    assert result.success is False
    assert result.output["exit_code"] == 1
    assert "Simulated error" in result.output["stderr"]
    assert "Last stderr line: Simulated error" in result.error
    assert result.safe_to_retry is True
    assert result.allow_replan is True


@pytest.mark.asyncio
async def test_script_runner_invalid_params():
    tool = ScriptRunnerTool()
    assert not tool.validate_params({})
    assert not tool.validate_params({"language": "unsupported_lang", "code": "echo 1"})
    assert not tool.validate_params({"language": "python", "code": ""})

    result = await tool.execute({"language": "unsupported", "code": "print(1)"})
    assert result.success is False
    assert "Invalid parameters" in result.output


@pytest.mark.asyncio
async def test_script_runner_schema():
    tool = ScriptRunnerTool()
    schema = tool.get_schema()
    assert schema["name"] == "script_runner_tool"
    assert "parameters" in schema
    assert "language" in schema["parameters"]["properties"]
    assert "code" in schema["parameters"]["properties"]


@pytest.mark.asyncio
async def test_model_rotation_after_two_turns():
    # Setup mocks for ReActLoop
    provider_registry = MagicMock()
    model_router = MagicMock()
    fallback_manager = MagicMock()
    tool_registry = MagicMock()
    key_manager = MagicMock()
    event_bus = MagicMock()
    event_bus.publish = AsyncMock()
    event_bus.subscribe = AsyncMock()
    role_config = MagicMock()

    assignment = MagicMock()
    assignment.requirements = MagicMock()
    assignment.requirements.tool_calling = True
    assignment.requirements.vision = False
    assignment.requirements.strict_model_route = False
    role_config.get_assignment.return_value = assignment

    key_manager.get_key.return_value = "dummy-key"
    tool_registry.get_tool_schemas.return_value = []
    tool_registry.get_tool.return_value = None

    # Two candidate models available: Model-A and Model-B
    cand_a = MagicMock(provider_id="mock_provider", model_id="model-a", key_slot=0)
    cand_b = MagicMock(provider_id="mock_provider", model_id="model-b", key_slot=0)
    model_router.get_fallback_candidates.return_value = [cand_a, cand_b]

    react_loop = ReActLoop(
        provider_registry=provider_registry,
        model_router=model_router,
        fallback_manager=fallback_manager,
        tool_registry=tool_registry,
        key_manager=key_manager,
        event_bus=event_bus,
        role_config=role_config,
    )

    # Simulate fallback_manager responses:
    # Turn 1: model-a requests a tool
    # Turn 2: model-a requests a tool again (reaches 2 turns!)
    # Turn 3: rotated to model-b, which finishes
    turn = 0
    async def fake_execute_with_fallback(call_fn, reqs, context):
        nonlocal turn
        turn += 1
        failed_models = context.get("_execution_failed_models", set())
        if ("mock_provider", "model-a") not in failed_models:
            return ToolCallResponse(
                content="I need to use a tool",
                model="model-a",
                provider="mock_provider",
                tool_calls=[ToolCall(id=f"call-{turn}", name="dummy_tool", arguments={})],
            )
        else:
            return ChatResponse(
                content="I am Model-B and I resolved the task.",
                model="model-b",
                provider="mock_provider",
                usage=None,
                finish_reason="stop",
            )

    fallback_manager.execute_with_fallback.side_effect = fake_execute_with_fallback

    messages = [ChatMessage(role="user", content="Solve this difficult problem")]
    result = await react_loop.execute(messages, max_iterations=5, task_id="test-task-1")

    assert result.model == "model-b"
    assert "Model-B" in result.content
    assert turn == 3
    # Verify MODEL_FALLBACK event was published indicating rotation
    published_events = [call.args[0] for call in event_bus.publish.call_args_list]
    assert "MODEL_FALLBACK" in published_events


@pytest.mark.asyncio
async def test_anti_stagnation_directive_injected_on_repetitive_loop():
    provider_registry = MagicMock()
    model_router = MagicMock()
    fallback_manager = MagicMock()
    tool_registry = MagicMock()
    key_manager = MagicMock()
    event_bus = MagicMock()
    event_bus.publish = AsyncMock()
    event_bus.subscribe = AsyncMock()
    role_config = MagicMock()

    assignment = MagicMock()
    assignment.requirements = MagicMock()
    assignment.requirements.tool_calling = True
    assignment.requirements.vision = False
    assignment.requirements.strict_model_route = False
    role_config.get_assignment.return_value = assignment

    cand = MagicMock(provider_id="mock_provider", model_id="model-a", key_slot=0)
    model_router.get_fallback_candidates.return_value = [cand]

    react_loop = ReActLoop(
        provider_registry=provider_registry,
        model_router=model_router,
        fallback_manager=fallback_manager,
        tool_registry=tool_registry,
        key_manager=key_manager,
        event_bus=event_bus,
        role_config=role_config,
    )

    turn = 0
    captured_messages = []
    async def fake_execute_with_fallback(call_fn, reqs, context):
        nonlocal turn
        turn += 1
        captured_messages.append(list(context["messages"]))
        if turn < 3:
            # Model repeats "I can't see the screen. Let me try again."
            return ToolCallResponse(
                content="I can't see the screen. Let me try again.",
                model="model-a",
                provider="mock_provider",
                tool_calls=[ToolCall(id=f"c-{turn}", name="screenshot_tool", arguments={})],
            )
        else:
            return ChatResponse(
                content="Switching approach to script runner.",
                model="model-a",
                provider="mock_provider",
                usage=None,
                finish_reason="stop",
            )

    fallback_manager.execute_with_fallback.side_effect = fake_execute_with_fallback

    messages = [ChatMessage(role="user", content="Read active window")]
    await react_loop.execute(messages, max_iterations=5, task_id="stagnation-task-1")

    # In turn 2 or 3, an ANTI-STAGNATION DIRECTIVE message must be present in the conversation
    all_content = [
        msg.content for turn_msgs in captured_messages for msg in turn_msgs if isinstance(msg.content, str)
    ]
    assert any("ANTI-STAGNATION DIRECTIVE" in c for c in all_content)


def test_extract_thinking_and_clean_content():
    from services.agent.core.conversation_execution import extract_thinking_and_content

    # No thinking tag
    thinking, content = extract_thinking_and_content("Simple answer")
    assert thinking is None
    assert content == "Simple answer"

    # Legacy thinking tags are stripped and never exposed as private content.
    raw = "<think>Analyzing user intent and checking tools</think>Here is the final response."
    thinking, content = extract_thinking_and_content(raw)
    assert thinking is None
    assert content == "Here is the final response."

    # With <thought> tag multiline
    raw_multi = "<thought>\nStep 1: Check windows\nStep 2: Run powershell\n</thought>\nDone."
    thinking_multi, content_multi = extract_thinking_and_content(raw_multi)
    assert thinking_multi is None
    assert content_multi == "Done."


