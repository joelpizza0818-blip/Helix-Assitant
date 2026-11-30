from typing import Any, Dict

from .base_tool import BaseTool, ToolResult


class ReportOwnTaskStatusTool(BaseTool):
    """Allow an agent to finish or cancel only its own task."""

    def __init__(self, task_manager):
        self.task_manager = task_manager

    @property
    def name(self) -> str:
        return "report_own_task_status"

    @property
    def description(self) -> str:
        return (
            "When you decide your delegated task is complete, or must stop after "
            "trying recovery, mark only your own active task completed or cancelled. "
            "This ends your current model turn immediately."
        )

    @property
    def permission_level(self) -> str:
        return "READ_ONLY"

    @property
    def requires_confirmation(self) -> bool:
        return False

    def validate_params(self, params: Dict[str, Any]) -> bool:
        return (
            isinstance(params, dict)
            and params.get("status") in {"completed", "cancelled"}
            and isinstance(params.get("reason", ""), str)
            and len(params.get("reason", "")) <= 1000
            and (
                params.get("status") != "cancelled"
                or bool(params.get("reason", "").strip())
            )
        )

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["completed", "cancelled"],
                    },
                    "reason": {"type": "string", "maxLength": 1000},
                },
                "required": ["status", "reason"],
            },
            "permission_level": self.permission_level,
            "requires_confirmation": False,
        }

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        return ToolResult(
            success=False,
            output=None,
            error="Reporting task status requires an active agent task context.",
        )

    async def execute_with_context(
        self,
        params: Dict[str, Any],
        *,
        parent_id: str | None,
        parent_credential: str | None,
        conversation_id: str | None = None,
        source_device_id: str | None = None,
    ) -> ToolResult:
        del parent_credential, conversation_id, source_device_id
        if not self.validate_params(params):
            return ToolResult(success=False, output=None, error="Invalid self-status request.")
        if not isinstance(parent_id, str) or not parent_id:
            return ToolResult(success=False, output=None, error="Could not identify your own task.")
        task = await self.task_manager.get_task(parent_id)
        if (
            task is None
            or task.metadata.get("task_type") != "subagent"
            or task.status.value not in {"running", "waiting_confirmation"}
        ):
            return ToolResult(
                success=False,
                output=None,
                error="Only your own active task can be marked completed or cancelled.",
            )
        try:
            from services.agent.core.task_manager import TaskStatus
        except ModuleNotFoundError:
            from core.task_manager import TaskStatus
        status_name = params["status"]
        status = TaskStatus.COMPLETED if status_name == "completed" else TaskStatus.CANCELLED
        if not await self.task_manager.update_status(parent_id, status):
            return ToolResult(
                success=False,
                output=None,
                error="Your task already reached a terminal state.",
            )
        reason = params.get("reason", "").strip()
        return ToolResult(success=True, output={
            "stop_agent": True,
            "status": status_name,
            "reason": reason,
            "message": f"Your task was marked {status_name}."
            + (f" Reason: {reason}" if reason else ""),
        })
