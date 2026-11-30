import asyncio
from types import SimpleNamespace

from services.agent.ai.model_router import TaskRequirements
from services.agent.core.react_loop import ReActLoop, _is_desktop_readiness_check
from services.agent.core.tool_registry import ToolRegistry
from services.agent.security.permission_manager import PermissionManager
from services.agent.tools.base_tool import ToolResult


class _ProbeRuntimeTool:
    name = "computer.runtime"
    description = "Probe runtime tool."
    permission_level = "READ_ONLY"
    requires_confirmation = False

    def validate_params(self, params):
        return isinstance(params, dict) and "action" in params

    async def execute(self, params):
        return ToolResult(
            success=True,
            output={"state": "idle", "active": False, "action": params["action"]},
            error=None,
        )


class _EventBus:
    def __init__(self):
        self.events = []

    async def publish(self, event_type, payload=None):
        self.events.append((event_type, payload or {}))


def _build_loop():
    registry = ToolRegistry()
    registry.register_tool(_ProbeRuntimeTool())
    return ReActLoop(
        provider_registry=SimpleNamespace(get_provider=lambda _provider: None),
        model_router=None,
        fallback_manager=None,
        tool_registry=registry,
        key_manager=SimpleNamespace(get_key=lambda _provider, _slot: "probe"),
        event_bus=_EventBus(),
        role_config=SimpleNamespace(
            get_assignment=lambda _role: SimpleNamespace(
                requirements=TaskRequirements()
            )
        ),
        permission_manager=PermissionManager(mode="ALLOW_ALL"),
    )


def test_only_status_counts_as_readiness_check():
    assert _is_desktop_readiness_check("computer.runtime", {"action": "status"})
    assert _is_desktop_readiness_check("computer.runtime", {"action": "STATUS"})
    assert not _is_desktop_readiness_check("computer.runtime", {"action": "start"})
    assert not _is_desktop_readiness_check("computer.runtime", None)
    assert not _is_desktop_readiness_check("browser_control", {"action": "status"})


def test_status_is_allowed_without_screen_request_but_actions_are_not():
    loop = _build_loop()

    status = asyncio.run(
        loop.execute_planned_tool(
            "computer.runtime",
            {"action": "status"},
            task_id="readiness-probe",
            task_description="Comprueba el estado del runtime.",
            verify_result=False,
        )
    )
    assert status.success is True
    assert "active" in str(status.output)

    screenshot = asyncio.run(
        loop.execute_planned_tool(
            "computer.runtime",
            {"action": "screenshot"},
            task_id="readiness-probe",
            task_description="Comprueba el estado del runtime.",
            verify_result=False,
        )
    )
    assert screenshot.success is False
    assert "Desktop actions require" in screenshot.output
