import asyncio
from types import SimpleNamespace

import pytest

from services.agent.core.react_loop import ReActLoop
from services.agent.security.approval_store import (
    SessionApprovalStore,
    approval_key,
    wildcard_key,
)
from services.agent.security.permission_manager import PermissionManager


def _loop(mode, manager=True):
    permission_manager = (
        PermissionManager(mode=mode, auto_approve_up_to="MODIFY") if manager else None
    )
    loop = ReActLoop.__new__(ReActLoop)
    loop.permissions_mode = mode
    loop.auto_approve_up_to = "MODIFY"
    loop.permission_manager = permission_manager
    loop.approval_store = SessionApprovalStore()
    return loop


def _tool(name="shell_tool", level="EXECUTE"):
    return SimpleNamespace(
        name=name, permission_level=level, requires_confirmation=True
    )


def test_allow_all_prompts_once_for_browser_then_remembers_session_grant():
    loop = _loop("ALLOW_ALL")
    args = {"action": "open_session", "url": "https://example.org"}
    _, first = loop._tool_confirmation_decision(
        _tool("browser_control", "LOW_RISK"), args, session_key="session-1"
    )
    assert first is True

    loop.approval_store.grant(
        wildcard_key("session-1"), 1
    )
    _, second = loop._tool_confirmation_decision(
        _tool("browser_control", "LOW_RISK"), args, session_key="session-1"
    )
    assert second is False

    # A different session still asks once.
    _, other = loop._tool_confirmation_decision(
        _tool("browser_control", "LOW_RISK"), args, session_key="session-2"
    )
    assert other is True


def test_smart_approval_remembers_exact_scope_only():
    loop = _loop("SMART_APPROVAL")
    args = {"command": "git status"}
    loop.approval_store.grant(approval_key("session-1", "shell_tool", args), 3)

    _, granted = loop._tool_confirmation_decision(
        _tool("shell_tool", "EXECUTE"), args, session_key="session-1"
    )
    _, other_command = loop._tool_confirmation_decision(
        _tool("shell_tool", "EXECUTE"),
        {"command": "git log"},
        session_key="session-1",
    )
    assert granted is False
    assert other_command is True


def test_approved_desktop_control_session_skips_every_action_prompt():
    loop = _loop("SMART_APPROVAL")
    loop._desktop_control_approved_conversations = {"conversation-1"}
    loop.is_subagent_task = lambda: False

    tool = _tool("computer.runtime", "SYSTEM")
    args = {"action": "type_text", "text": "escribir en Word"}
    level, requires = loop._tool_confirmation_decision(
        tool,
        args,
        session_key="conversation-1",
        desktop_control_authorized=loop._desktop_control_session_authorized(
            "conversation-1", "task-1"
        ),
    )
    assert level == "SYSTEM"
    assert requires is False

    # La aprobación de Computer Use no autoriza herramientas ajenas.
    _, shell_requires = loop._tool_confirmation_decision(
        _tool("shell_tool", "SYSTEM"),
        {"command": "format C:"},
        session_key="conversation-1",
        desktop_control_authorized=True,
    )
    assert shell_requires is True

    loop.clear_desktop_control_approvals()
    _, after_revoke = loop._tool_confirmation_decision(
        tool,
        args,
        session_key="conversation-1",
        desktop_control_authorized=loop._desktop_control_session_authorized(
            "conversation-1", "task-1"
        ),
    )
    assert after_revoke is True


def test_subagents_never_prompt_but_still_refuse_system_actions():
    loop = _loop("SMART_APPROVAL")
    token = loop.subagent_scope()
    try:
        _, low = loop._tool_confirmation_decision(
            _tool("browser_control", "LOW_RISK"), {"action": "navigate"}
        )
        _, critical = loop._tool_confirmation_decision(
            _tool("filesystem_tool", "SYSTEM"), {"path": "C:\\Windows"}
        )
        assert loop._confirmation_why(_tool(), {}, "EXECUTE", True) == (
            "__helix_deny_without_prompt__"
        )
    finally:
        loop.reset_subagent_scope(token)
    assert low is False
    assert critical is True


@pytest.mark.asyncio
async def test_deny_without_prompt_does_not_wait_for_timeout():
    loop = _loop("SMART_APPROVAL")
    assert (
        await loop._request_tool_confirmation(
            _tool(), {}, "task-1", confirmation_why="__helix_deny_without_prompt__"
        )
        is False
    )
