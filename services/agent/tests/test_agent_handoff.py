import asyncio
from types import SimpleNamespace

import pytest

from services.agent.core import agent_handoff
from services.agent.core.agent_handoff import build_handoff_brief, handoff_messages
from services.agent.core.workflow_recovery import WorkflowRecoveryMixin
from services.agent.tools.delegate_sequence_tool import DelegateSequenceTool
from services.agent.tools.delegate_task_tool import DelegateTaskTool
from services.agent.tools.message_subagent_tool import MessageSubagentTool
from services.agent.tools.base_tool import ToolResult


class StubKeyManager:
    def redact_configured_credentials(self, text):
        return text.replace("super-secret", "[redacted]")


class StubContextManager:
    def __init__(self, messages):
        self.messages = messages

    def get_messages(self, _conversation_id):
        return self.messages


class StubAgentManager:
    def __init__(self, *, parent_task="Investigate the API", messages=None):
        self.key_manager = StubKeyManager()
        self.context_manager = StubContextManager(messages or [])
        self.records = {
            "parent": SimpleNamespace(
                agent_id="parent", task=parent_task, parent_id=None, status="running"
            ),
            "sibling": SimpleNamespace(
                agent_id="sibling",
                task="Older step",
                parent_id="parent",
                status="completed",
                result="The endpoint needs OAuth.",
                role="research",
                name="Eliot",
            ),
        }
        self.task_manager = None
        self.profile_store = SimpleNamespace(list_profiles=lambda: [])
        self.agents = {}
        self.delegate_calls = []
        self.follow_up_calls = []

    async def delegate_task(self, *args, **kwargs):
        self.delegate_calls.append((args, kwargs))
        future = asyncio.get_running_loop().create_future()
        future.set_result({
            "status": "success",
            "agent_id": "child-" + str(len(self.delegate_calls)),
            "result": "Done.",
        })
        return future

    async def follow_up_with_agent(self, agent_id, message, **kwargs):
        self.follow_up_calls.append((agent_id, message, kwargs))
        return {"agent_id": agent_id, "response": "Revised."}


def test_handoff_brief_gathers_context_and_redacts_secrets(monkeypatch):
    monkeypatch.setattr(agent_handoff, "_durable_memory", lambda: "Prefers Spanish")
    manager = StubAgentManager(messages=[
        SimpleNamespace(role="user", content="Check the repo and use api_key: super-secret"),
        SimpleNamespace(role="assistant", content="Inspecting services/agent."),
    ])

    brief = build_handoff_brief(
        manager,
        parent_id="parent",
        conversation_id="chat-1",
        task="Write the migration guide",
        note="Keep it under one page",
    )

    assert "Overall goal: Investigate the API" in brief
    assert "assistant: Inspecting services/agent." in brief
    assert "Prefers Spanish" in brief
    assert "Eliot (completed): The endpoint needs OAuth." in brief
    assert "Parent's explicit guidance: Keep it under one page" in brief
    assert "super-secret" not in brief
    assert "INTERNAL COORDINATION CONTEXT" in brief
    assert len(brief) <= agent_handoff.MAX_BRIEF_CHARS
    assert handoff_messages(brief)[0].content == brief


@pytest.mark.asyncio
async def test_delegate_tool_passes_handoff_messages_to_child(monkeypatch):
    monkeypatch.setattr(agent_handoff, "_durable_memory", lambda: "")
    manager = StubAgentManager(messages=[
        SimpleNamespace(role="user", content="api_key: super-secret review the plan"),
    ])
    tool = DelegateTaskTool(manager, StubKeyManager())

    result = await tool.execute_with_context(
        {
            "task": "Review the plan",
            "role": "planning",
            "context_note": "Do not change the public API.",
        },
        parent_id="parent",
        parent_credential=None,
        conversation_id="chat-1",
    )

    assert result.success is True
    context = manager.delegate_calls[0][1]["context"]
    assert "Do not change the public API." in context["handoff_brief"]
    assert context["messages"][0].content == context["handoff_brief"]
    assert "super-secret" not in str(context)
    assert "input_source" in context


def test_handoff_brief_includes_explicit_history_and_tool_evidence(monkeypatch):
    monkeypatch.setattr(agent_handoff, "_durable_memory", lambda: "")
    manager = StubAgentManager(messages=[])
    brief = build_handoff_brief(
        manager,
        parent_id="parent",
        conversation_id="chat-1",
        task="Write the report",
        history=[
            {"role": "user", "content": "Busca los tops actuales"},
            {"role": "assistant", "content": "Ya tengo los resultados"},
        ],
        tool_outputs=["browser_control: Creep (juego) https://example.test/creep"],
    )

    assert "user: Busca los tops actuales" in brief
    assert "assistant: Ya tengo los resultados" in brief
    assert "browser_control: Creep (juego)" in brief


@pytest.mark.asyncio
async def test_delegate_tool_passes_parent_context_to_child(monkeypatch):
    monkeypatch.setattr(agent_handoff, "_durable_memory", lambda: "")
    manager = StubAgentManager(messages=[])
    tool = DelegateTaskTool(manager, StubKeyManager())

    result = await tool.execute_with_context(
        {"task": "Write the report"},
        parent_id="parent",
        parent_credential=None,
        parent_context={
            "conversation_history": [
                {"role": "user", "content": "Busca los tops actuales"}
            ],
            "tool_evidence": ["browser_control: Top 1 es Creep"],
        },
    )

    assert result.success is True
    brief = manager.delegate_calls[0][1]["context"]["handoff_brief"]
    assert "Busca los tops actuales" in brief
    assert "Top 1 es Creep" in brief


@pytest.mark.asyncio
async def test_delegate_tool_can_opt_out_of_handoff(monkeypatch):
    monkeypatch.setattr(agent_handoff, "_durable_memory", lambda: "")
    manager = StubAgentManager(messages=[
        SimpleNamespace(role="user", content="Sensitive unrelated conversation"),
    ])
    tool = DelegateTaskTool(manager, StubKeyManager())

    result = await tool.execute_with_context(
        {"task": "Isolated check", "include_context": False},
        parent_id="parent",
        parent_credential=None,
        conversation_id="chat-1",
    )

    assert result.success is True
    context = manager.delegate_calls[0][1]["context"]
    assert "messages" not in context
    assert "handoff_brief" not in context


@pytest.mark.asyncio
async def test_delegate_sequence_runs_every_step_with_prior_results():
    calls = []

    class InnerTool:
        async def execute_with_context(self, params, **kwargs):
            calls.append(params)
            return ToolResult(
                success=True,
                output={"status": "completed", "result": f"Result {len(calls)}"},
            )

    tool = DelegateSequenceTool(InnerTool())

    result = await tool.execute_with_context(
        {
            "steps": [
                {"task": "Research sources", "role": "research"},
                {"task": "Write the summary", "role": "planning"},
            ]
        },
        parent_id="parent",
        parent_credential=None,
    )

    assert result.success is True
    assert result.output["completed_steps"] == 2
    assert len(calls) == 2
    assert "Result 1" in calls[1]["task"]
    assert "do not repeat this work" in calls[1]["task"]


@pytest.mark.asyncio
async def test_delegate_sequence_stops_after_failure_by_default():
    class FailingInnerTool:
        def __init__(self):
            self.calls = 0

        async def execute_with_context(self, params, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return ToolResult(success=False, output=None, error="Provider unavailable")
            return ToolResult(success=True, output={"result": "Late step"})

    inner = FailingInnerTool()
    tool = DelegateSequenceTool(inner)

    result = await tool.execute_with_context(
        {"steps": [{"task": "First"}, {"task": "Second"}]},
        parent_id="parent",
        parent_credential=None,
    )

    assert result.success is False
    assert inner.calls == 1
    assert result.output["completed_steps"] == 0
    assert "review the failed step" in result.error.lower()


@pytest.mark.asyncio
async def test_message_subagent_follows_up_on_a_live_delegated_agent(monkeypatch):
    monkeypatch.setattr(agent_handoff, "_durable_memory", lambda: "")
    manager = StubAgentManager()
    manager.agents["child-1"] = SimpleNamespace(role="coding")
    tool = MessageSubagentTool(manager)

    result = await tool.execute_with_context(
        {"agent_id": "child-1", "message": "Use the shorter variant."},
        parent_id="parent",
        parent_credential=None,
    )

    assert result.success is True
    assert manager.follow_up_calls[0][0] == "child-1"
    assert "Use the shorter variant." in manager.follow_up_calls[0][1]
    assert manager.follow_up_calls[0][2]["sender_id"] == "parent"


@pytest.mark.asyncio
async def test_workflow_agent_step_sends_previous_outputs_to_child(monkeypatch):
    monkeypatch.setattr(agent_handoff, "_durable_memory", lambda: "")

    class Workflow(WorkflowRecoveryMixin):
        def __init__(self, manager):
            self.agent_manager = manager

    manager = StubAgentManager(parent_task="Build the pilot")
    workflow = Workflow(manager)
    outcome = await workflow._execute_workflow_agent(
        {"task": "Summarize {{input}}", "role": "analysis"},
        task_id="parent",
        task_description="Build the pilot",
        conversation_id=None,
        step_outputs={"research": "Found three candidates."},
    )

    assert outcome.success is True
    context = manager.delegate_calls[0][1]["context"]
    assert "Found three candidates." in context["handoff_brief"]
    assert context["messages"][0].content == context["handoff_brief"]
