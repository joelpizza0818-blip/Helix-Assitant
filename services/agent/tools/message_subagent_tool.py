from typing import Any, Dict

from .base_tool import BaseTool, ToolResult


class MessageSubagentTool(BaseTool):
    """Send one bounded turn to another persistent subagent."""

    def __init__(self, agent_manager):
        self.agent_manager = agent_manager

    @property
    def name(self) -> str:
        return "message_subagent"

    @property
    def description(self) -> str:
        return (
            "Ask another HELIX teammate a focused question and receive its reply "
            "in this request, or send a follow-up adjustment to a delegated agent "
            "by its agent_id so the revision applies to the same deliverable. Use "
            "this after reviewing delegate_task output when a result needs a "
            "change, then continue with the next step of the request. Messages are "
            "separate model turns and cannot recurse without a depth limit."
        )

    @property
    def permission_level(self) -> str:
        return "READ_ONLY"

    @property
    def requires_confirmation(self) -> bool:
        return False

    def _profile_ids(self) -> list[str]:
        return [
            profile.profile_id
            for profile in self.agent_manager.profile_store.list_profiles()
        ]

    def _live_agent_ids(self) -> set[str]:
        agents = getattr(self.agent_manager, "agents", None)
        return set(agents) if isinstance(agents, dict) else set()

    def validate_params(self, params: Dict[str, Any]) -> bool:
        return (
            isinstance(params, dict)
            and isinstance(params.get("agent_id"), str)
            and (
                params.get("agent_id") in self._profile_ids()
                or params.get("agent_id") in self._live_agent_ids()
            )
            and isinstance(params.get("message"), str)
            and (
                bool(params["message"].strip())
                or params.get("share_latest_screenshot") is True
            )
            and len(params["message"]) <= 4000
            and isinstance(params.get("share_latest_screenshot", False), bool)
        )

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {
                        "type": "string",
                        "description": (
                            "Persistent teammate profile to contact, or the "
                            "agent_id returned by delegate_task when requesting "
                            "an adjustment to that specific delegated agent."
                        ),
                    },
                    "message": {
                        "type": "string",
                        "description": "One focused question or request, up to 4000 characters.",
                    },
                    "share_latest_screenshot": {
                        "type": "boolean",
                        "description": "Attach this agent's latest screenshot for the recipient to inspect.",
                    },
                },
                "required": ["agent_id", "message"],
            },
            "permission_level": self.permission_level,
            "requires_confirmation": False,
        }

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        return ToolResult(
            success=False,
            output=None,
            error="Subagent messaging requires an active parent task.",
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
            return ToolResult(
                success=False,
                output=None,
                error="Invalid teammate or message.",
            )
        if not parent_id:
            return ToolResult(
                success=False,
                output=None,
                error="Could not identify the sending subagent.",
            )
        target = params["agent_id"]
        if target in self._live_agent_ids():
            if params.get("share_latest_screenshot"):
                return ToolResult(
                    success=False,
                    output=None,
                    error="Screenshots can only be shared with a persistent teammate profile.",
                )
            try:
                reply = await self.agent_manager.follow_up_with_agent(
                    target,
                    params["message"],
                    sender_id=parent_id,
                )
            except (ValueError, RuntimeError) as error:
                return ToolResult(success=False, output=None, error=str(error))
            return ToolResult(success=True, output=reply)
        reply = await self.agent_manager.message_agent_from_task(
            parent_id,
            target,
            params["message"],
            share_latest_screenshot=params.get("share_latest_screenshot", False),
        )
        return ToolResult(success=True, output=reply)
