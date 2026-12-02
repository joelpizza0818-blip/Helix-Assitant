from typing import Any, Dict

from .base_tool import BaseTool, ToolResult


class ManageSubagentsTool(BaseTool):
    """Inspect direct child agents and safely restart eligible terminal tasks."""

    def __init__(self, agent_manager):
        self.agent_manager = agent_manager

    @property
    def name(self) -> str:
        return "manage_subagents"

    @property
    def description(self) -> str:
        return (
            "Inspect your own delegated agents, including their status, failure "
            "reason, cancellation reason, and retry eligibility. Retry a failed "
            "or unexpectedly cancelled child at most twice, using a changed approach."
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
            and params.get("action") in {"list", "retry"}
            and (
                params.get("action") != "retry"
                or isinstance(params.get("agent_id"), str)
            )
        )

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "retry"]},
                    "agent_id": {"type": "string"},
                    "recovery_instruction": {
                        "type": "string",
                        "maxLength": 1000,
                        "description": "A materially changed approach for the retry.",
                    },
                },
                "required": ["action"],
            },
            "permission_level": self.permission_level,
            "requires_confirmation": False,
        }

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        return ToolResult(
            success=False,
            output=None,
            error="Subagent management requires the current parent task context.",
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
            return ToolResult(success=False, output=None, error="Invalid subagent management request.")
        if not parent_id:
            return ToolResult(success=False, output=None, error="Could not identify the parent task.")
        if params["action"] == "list":
            records = await self.agent_manager.get_all_statuses(parent_id=parent_id)
            return ToolResult(success=True, output={"agents": records})
        try:
            result = await self.agent_manager.retry_agent(
                params["agent_id"],
                parent_id=parent_id,
                recovery_instruction=params.get("recovery_instruction", ""),
            )
        except (ValueError, RuntimeError) as error:
            return ToolResult(success=False, output=None, error=str(error))
        return ToolResult(success=True, output=result)
