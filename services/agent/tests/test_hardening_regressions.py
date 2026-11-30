"""Regressiones para los fallos de seguridad/integración encontrados en la auditoría."""

import asyncio
import json
from contextvars import ContextVar
from types import SimpleNamespace

from services.agent.core.conversation_execution import ConversationExecutionMixin
from services.agent.core.desktop_event_routing import select_desktop_event_recipients
from services.agent.core.react_loop import (
    _DENY_WITHOUT_PROMPT,
    ReActLoop,
)
from services.agent.relay_client import _read_relay_url
from services.agent.security.approval_store import SessionApprovalStore
from services.agent.security.permission_manager import PermissionManager
from services.agent.tools.browser_control_tool import BrowserControlTool
from services.agent.tools.filesystem_tool import FilesystemTool


def _confirmation_loop():
    loop = ReActLoop.__new__(ReActLoop)
    loop.permissions_mode = "SMART_APPROVAL"
    loop.auto_approve_up_to = "MODIFY"
    loop.permission_manager = PermissionManager(
        mode="SMART_APPROVAL", auto_approve_up_to="MODIFY"
    )
    loop.approval_store = SessionApprovalStore()
    return loop


def test_elevated_action_is_critical_for_subagents_too():
    loop = _confirmation_loop()
    tool = SimpleNamespace(
        name="filesystem_tool",
        permission_level="MODIFY",
        requires_confirmation=True,
    )
    args = {
        "operation": "write_file",
        "path": "C:/temp/x.txt",
        "content": "x",
        "elevated": True,
    }

    assert loop._tool_confirmation_decision(tool, args, "session-1") == (
        "CRITICAL",
        True,
    )
    token = ReActLoop.subagent_scope()
    try:
        assert loop._tool_confirmation_decision(tool, args, "session-1") == (
            "CRITICAL",
            True,
        )
        assert (
            loop._confirmation_why(tool, args, "CRITICAL", True)
            == _DENY_WITHOUT_PROMPT
        )
    finally:
        ReActLoop.reset_subagent_scope(token)


class _EventBus:
    def __init__(self):
        self.events = []

    async def publish(self, name, payload=None):
        self.events.append((name, payload or {}))


class _Tasks:
    async def update_status(self, *_args, **_kwargs):
        return None


def test_compact_command_completes_and_publishes_summary():
    mixin = ConversationExecutionMixin.__new__(ConversationExecutionMixin)
    mixin.tool_registry = SimpleNamespace(get_tool_schemas=lambda *_a, **_k: [])
    mixin.memory_manager = SimpleNamespace(
        context_limit=20, compact_threshold=10, auto_compaction=True
    )
    mixin.task_manager = _Tasks()
    mixin.event_bus = _EventBus()

    context = {
        "input_source": "chat",
        "conversation_history": [
            {"role": "user", "content": f"mensaje {index}"} for index in range(12)
        ],
    }
    asyncio.run(mixin._execute_conversation_task("t-compact", "/compact resume", context))

    names = [name for name, _payload in mixin.event_bus.events]
    assert "AGENT_MESSAGE" in names
    assert "ORCHESTRATION_COMPLETED" in names
    message = next(
        payload for name, payload in mixin.event_bus.events if name == "AGENT_MESSAGE"
    )
    assert "Conversación compactada" in message["content"]


def test_relay_url_is_derived_from_desktop_credentials(tmp_path):
    credentials = tmp_path / "mobile-relay.json"
    credentials.write_text(
        json.dumps(
            {
                "workerApiUrl": "https://relay.example",
                "roomId": "room_1234567890",
                "desktopCredentialCiphertext": "cipher",
            }
        ),
        encoding="utf-8",
    )
    assert _read_relay_url(str(credentials)) == (
        "wss://relay.example/v1/rooms/room_1234567890/socket"
    )

    credentials.write_text(
        json.dumps({"url": "wss://override.example/socket"}), encoding="utf-8"
    )
    assert _read_relay_url(str(credentials)) == "wss://override.example/socket"


def test_extension_failure_returns_tool_result(monkeypatch):
    monkeypatch.setenv("HELIX_BROWSER_CONTROL_MODE", "extension")
    monkeypatch.setenv("HELIX_BROWSER_EXTENSION_TOKEN", "a" * 64)
    result = asyncio.run(
        asyncio.wait_for(
            BrowserControlTool().execute({"action": "get_content"}), timeout=10
        )
    )
    assert result.success is False
    assert "companion is unavailable" in result.error


def test_copy_into_protected_destination_is_denied(tmp_path, monkeypatch):
    protected = tmp_path / "protected"
    protected.mkdir()
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    source = source_dir / "origen.txt"
    source.write_text("contenido", encoding="utf-8")
    monkeypatch.setattr(FilesystemTool, "PROTECTED_PATHS", [protected])

    result = asyncio.run(
        FilesystemTool().execute(
            {
                "operation": "copy_file",
                "path": str(source),
                "dest": str(protected / "copia.txt"),
            }
        )
    )

    assert result.success is False
    assert "protected" in result.error.lower()
    assert not (protected / "copia.txt").exists()

    # La comprobación debe resolver `..` antes de comparar con la ruta protegida.
    traversed = asyncio.run(
        FilesystemTool().execute(
            {
                "operation": "copy_file",
                "path": str(source),
                "dest": str(protected / "sub" / ".." / "copia.txt"),
            }
        )
    )
    assert traversed.success is False


def test_nested_execute_keeps_sticky_families():
    from services.agent.core.tool_registry import ToolRegistry

    loop = ReActLoop.__new__(ReActLoop)
    loop.tool_registry = ToolRegistry()
    loop.tool_routing_mode = "v2"
    loop._resource_lease_context = ContextVar("lease", default=None)
    loop._routing_trace_context = ContextVar("trace", default=None)
    loop._browser_live_stream_context = ContextVar("stream", default=None)
    loop._routing_seen_sessions = set()
    loop.event_bus = SimpleNamespace(
        publish=lambda *_args, **_kwargs: asyncio.sleep(0)
    )

    calls = {"count": 0}
    observed = {}

    async def execute_inner(**_kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            await loop.execute([], task_id="t-nested")
            observed["sticky_after_nested"] = set(
                loop.tool_registry._v2_sticky_families.get("t-nested") or set()
            )
        return SimpleNamespace(content="ok")

    loop._execute_inner = execute_inner
    loop.tool_registry.add_v2_family("t-nested", "windows")

    asyncio.run(loop.execute([], task_id="t-nested"))

    assert calls["count"] == 2
    assert observed["sticky_after_nested"] == {"windows"}
    # La ejecución exterior sí limpia al cerrar el turno.
    assert loop.tool_registry._v2_sticky_families.get("t-nested") is None
    assert loop._resource_lease_context.get() is None


def test_gesture_approval_keeps_the_originating_device():
    from services.agent.core.agent import Agent
    from services.agent.core.state_manager import AgentState, StateManager

    agent = Agent.__new__(Agent)
    agent.state_manager = StateManager()
    agent.event_bus = _EventBus()

    asyncio.run(
        agent.handle_confirmation_pending(
            "WAIT_CONFIRMATION",
            {"id": "req-1", "source_device_id": "device-mobile-001"},
        )
    )
    asyncio.run(agent.handle_gesture_confirm("GESTURE_ACTION", {"action": "CONFIRM"}))

    assert agent.event_bus.events == [
        (
            "CONFIRMATION_GRANTED",
            {"request_id": "req-1", "source_device_id": "device-mobile-001"},
        )
    ]

    plain = AgentState(active_confirmation_id="req-2")
    assert agent._gesture_confirmation_payload(plain) == {"request_id": "req-2"}


def test_already_active_runtime_session_is_usable_for_preflight():
    usable = SimpleNamespace(
        success=False,
        output={"already_active": True, "active": True, "ok": False},
    )
    failed = SimpleNamespace(success=False, output={"ok": False})
    started = SimpleNamespace(success=True, output={"ok": True})

    assert ReActLoop._runtime_start_usable(usable) is True
    assert ReActLoop._runtime_start_usable(started) is True
    assert ReActLoop._runtime_start_usable(failed) is False


def test_desktop_cursor_is_scoped_when_identity_is_available():
    first = object()
    second = object()
    clients = {first, second}
    conversation_clients = {"conversation-1": {first}}

    assert select_desktop_event_recipients(
        "DESKTOP_CURSOR",
        {"conversation_id": "conversation-1"},
        clients,
        conversation_clients,
    ) == {first}
    # Eventos sin identidad conservan el comportamiento de broadcast histórico.
    assert (
        select_desktop_event_recipients("DESKTOP_CURSOR", {}, clients, conversation_clients)
        == clients
    )
