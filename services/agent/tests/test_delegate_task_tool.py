import asyncio

import pytest

from services.agent.tools.delegate_task_tool import DelegateTaskTool
from services.agent.core.subagent_delegation import (
    configure_subagent_delegation,
    safe_subagent_lifecycle_payload,
)
from services.agent.core.tool_registry import ToolRegistry


class StubKeyManager:
    def __init__(self, configured_count, available):
        self.configured_count = configured_count
        self.available = available

    def get_distinct_configured_credential_count(self):
        return self.configured_count

    def get_configured_providers(self):
        return list(self.available)

    def get_available_keys(self, provider):
        return self.available.get(provider, [])


class StubAgentManager:
    def __init__(self):
        self.calls = []

    async def delegate_task(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        task = asyncio.get_running_loop().create_future()
        task.set_result({
            "status": "success",
            "agent_id": "child-id",
            "result": "Research completed.",
        })
        return task


@pytest.mark.asyncio
async def test_delegate_tool_excludes_parent_credential_and_returns_child_metadata():
    manager = StubAgentManager()
    tool = DelegateTaskTool(
        manager,
        StubKeyManager(2, {"google": [(0, "parent-key"), (1, "child-key")]}),
    )

    result = await tool.execute_with_context(
        {"task": "Research the API", "role": "research"},
        parent_id="parent-id",
        parent_credential="parent-key",
    )

    assert result.success is True
    assert result.output == {
        "agent_id": "child-id",
        "status": "completed",
        "result": "Research completed.",
    }
    args, kwargs = manager.calls[0]
    assert args == ("Research the API",)
    assert kwargs["parent_id"] == "parent-id"
    assert kwargs["excluded_api_keys"] == ["parent-key"]
    assert "parent-key" not in str(kwargs["context"])


@pytest.mark.asyncio
async def test_delegate_tool_reuses_active_session_with_one_credential():
    manager = StubAgentManager()
    tool = DelegateTaskTool(
        manager,
        StubKeyManager(2, {"google": [(0, "parent-key"), (1, "parent-key")]}),
    )

    result = await tool.execute_with_context(
        {"task": "Independent work"},
        parent_id="parent-id",
        parent_credential="parent-key",
    )

    assert result.success is True
    assert manager.calls[0][1]["excluded_api_keys"] == ["parent-key"]


@pytest.mark.asyncio
async def test_delegate_tool_allows_delegation_without_parent_credential():
    manager = StubAgentManager()
    tool = DelegateTaskTool(
        manager,
        StubKeyManager(2, {"google": [(0, "parent-key")]}),
    )

    result = await tool.execute_with_context(
        {"task": "Independent work"},
        parent_id="parent-id",
        parent_credential=None,
    )

    assert result.success is True
    assert manager.calls[0][1]["excluded_api_keys"] == []


@pytest.mark.asyncio
async def test_delegate_tool_retries_an_unrequested_cancellation():
    class RecoveringManager(StubAgentManager):
        def __init__(self):
            super().__init__()
            self.retry_calls = []
            self.tasks = {}

        async def delegate_task(self, *args, **kwargs):
            task = asyncio.get_running_loop().create_future()
            task.set_result({
                "status": "cancelled",
                "agent_id": "first-child",
                "retryable": True,
                "cancellation_reason": "Runtime cancelled without a request.",
            })
            return task

        async def retry_agent(self, agent_id, **kwargs):
            self.retry_calls.append((agent_id, kwargs))
            task = asyncio.get_running_loop().create_future()
            task.set_result({
                "status": "success",
                "agent_id": "retry-child",
                "result": "Completed with a different approach.",
            })
            self.tasks["retry-child"] = task
            return {"agent_id": "retry-child"}

    manager = RecoveringManager()
    tool = DelegateTaskTool(manager, StubKeyManager(1, {}))

    result = await tool.execute_with_context(
        {"task": "Check the repository"},
        parent_id="parent-id",
        parent_credential=None,
    )

    assert result.success
    assert result.output["agent_id"] == "retry-child"
    assert len(manager.retry_calls) == 1
    assert manager.retry_calls[0][0] == "first-child"


@pytest.mark.asyncio
async def test_delegate_tool_preserves_mobile_task_correlation_for_child():
    manager = StubAgentManager()
    tool = DelegateTaskTool(manager, StubKeyManager(1, {"google": [(0, "key")]}))

    await tool.execute_with_context(
        {"task": "Check the requested action"},
        parent_id="parent-id",
        parent_credential=None,
        conversation_id="mobile_abcdefghijklmnopqrstuvwxyz123456",
        source_device_id="abcdefghijklmnopqrstuvwxyz123456",
    )

    child_context = manager.calls[0][1]["context"]
    assert child_context["conversation_id"] == "mobile_abcdefghijklmnopqrstuvwxyz123456"
    assert child_context["source_device_id"] == "abcdefghijklmnopqrstuvwxyz123456"


def test_subagent_tool_registration_uses_the_active_provider_session():
    manager = StubAgentManager()
    key_manager = StubKeyManager(1, {"google": [(0, "one-key")]})
    registry = ToolRegistry()
    tool = DelegateTaskTool(manager, key_manager)

    assert configure_subagent_delegation(
        {}, key_manager, registry, tool
    )
    assert registry.get_tool(tool.name) is tool

    assert configure_subagent_delegation(
        {"subagents_enabled": True}, key_manager, registry, tool
    )
    assert registry.get_tool(tool.name) is tool

    assert not configure_subagent_delegation(
        {"subagents_enabled": False}, key_manager, registry, tool
    )
    assert registry.get_tool(tool.name) is None


@pytest.mark.asyncio
async def test_new_agent_profile_can_set_tools_budget_and_memory():
    manager = StubAgentManager()
    tool = DelegateTaskTool(manager, StubKeyManager(1, {"google": [(0, "key")]}))
    new_profile = {
        "name": "Release Verifier",
        "role": "research",
        "description": "Checks release evidence.",
        "capabilities": ["research", "verification"],
        "color": "#a0ca92",
        "allowed_tools": ["read_active_browser_page"],
        "max_iterations": 4,
        "memory_enabled": False,
    }

    assert tool.validate_params({
        "task": "Verify this release",
        "new_agent": new_profile,
    })
    schema = tool.get_schema()["parameters"]["properties"]["new_agent"]
    assert set(schema["required"]) >= {
        "allowed_tools",
        "max_iterations",
        "memory_enabled",
    }

    result = await tool.execute_with_context(
        {"task": "Verify this release", "new_agent": new_profile},
        parent_id="parent-id",
        parent_credential=None,
    )

    assert result.success is True
    assert manager.calls[0][1]["new_profile"] == new_profile


def test_new_agent_profile_rejects_invalid_budget_and_memory_flag():
    tool = DelegateTaskTool(
        StubAgentManager(),
        StubKeyManager(1, {"google": [(0, "key")]}),
    )
    profile = {
        "name": "Release Verifier",
        "role": "research",
        "description": "Checks release evidence.",
        "capabilities": ["research"],
        "color": "#a0ca92",
        "allowed_tools": [],
        "max_iterations": True,
        "memory_enabled": "yes",
    }

    assert not tool.validate_params({
        "task": "Verify this release",
        "new_agent": profile,
    })


def test_new_agent_profile_fills_safe_defaults_and_accepts_profile_alias():
    tool = DelegateTaskTool(StubAgentManager(), StubKeyManager(1, {"google": [(0, "key")] }))
    params = {
        "task": "Inspect the build",
        "role": "coding",
        "new_agent": {"name": "Build Inspector"},
    }

    assert tool.validate_params(params)
    assert params["new_agent"]["role"] == "coding"
    assert params["new_agent"]["max_iterations"] == 10


@pytest.mark.asyncio
async def test_delegate_start_error_is_returned_as_actionable_tool_result():
    class FailingManager(StubAgentManager):
        async def delegate_task(self, *args, **kwargs):
            raise ValueError("profile is already an ancestor")

    tool = DelegateTaskTool(FailingManager(), StubKeyManager(1, {"google": [(0, "key")] }))
    result = await tool.execute_with_context(
        {"task": "Inspect", "role": "research"},
        parent_id="parent-id",
        parent_credential=None,
    )

    assert result.success is False
    assert "profile is already an ancestor" in result.error


def test_subagent_lifecycle_event_exposes_only_safe_metadata():
    secret = "configured-private-credential"
    event = safe_subagent_lifecycle_payload({
        "agent_id": "child-id",
        "parent_id": "parent-id",
        "role": "research",
        "status": "failed",
        "task": f"prompt mentions {secret}",
        "result": f"response mentions {secret}",
        "error": f"provider error contains {secret}",
        "api_key": secret,
    })

    assert event == {
        "agent_id": "child-id",
        "parent_id": "parent-id",
        "role": "research",
        "status": "failed",
        "has_result": True,
        "failed": True,
    }
    assert secret not in str(event)
