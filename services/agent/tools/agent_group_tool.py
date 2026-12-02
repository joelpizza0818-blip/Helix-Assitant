import base64
from typing import Any, Dict

from .base_tool import BaseTool, ToolResult


class AgentGroupTool(BaseTool):
    """Create shared agent groups and exchange attributed messages."""

    def __init__(self, agent_manager):
        self.agent_manager = agent_manager

    @property
    def name(self) -> str:
        return "agent_group"

    @property
    def description(self) -> str:
        return (
            "Create or join shared agent groups, read attributed message history, "
            "and send messages. When creating a group for a user task, include "
            "the complete task in message; the coordinator decides which members "
            "receive each turn, so do not manually target agents. Creation without "
            "dispatching a task is invalid. "
            "Use message_subagent for private chat."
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

    def _group_ids(self) -> list[str]:
        return [group["group_id"] for group in self.agent_manager._groups.values()]

    def validate_params(self, params: Dict[str, Any]) -> bool:
        if not isinstance(params, dict):
            return False
        action = params.get("action")
        if action == "create":
            participants = params.get("participants", [])
            return (
                isinstance(params.get("name"), str)
                and 0 < len(params["name"].strip()) <= 80
                and isinstance(participants, list)
                and all(item in self._profile_ids() for item in participants)
                and isinstance(params.get("message"), str)
                and bool(params["message"].strip())
                and len(params["message"]) <= 8000
            )
        if action == "join":
            return (
                params.get("group_id") in self._group_ids()
                and params.get("profile_id") in self._profile_ids()
            )
        if action == "read":
            return params.get("group_id") in self._group_ids()
        if action == "send":
            message = params.get("message", "")
            return (
                params.get("group_id") in self._group_ids()
                and isinstance(message, str)
                and (bool(message.strip()) or params.get("share_latest_screenshot") is True)
                and len(message) <= 8000
                and isinstance(params.get("share_latest_screenshot", False), bool)
            )
        return action == "list"

    def get_schema(self) -> Dict[str, Any]:
        profiles = self._profile_ids()
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["create", "join", "list", "read", "send"],
                    },
                    "name": {"type": "string", "maxLength": 80},
                    "group_id": {"type": "string", "enum": self._group_ids()},
                    "participants": {
                        "type": "array",
                        "items": {"type": "string", "enum": profiles},
                    },
                    "profile_id": {"type": "string", "enum": profiles},
                    "message": {
                        "type": "string",
                        "maxLength": 8000,
                        "description": (
                            "For action=create, the concrete task to dispatch immediately; "
                            "for action=send, the next group message."
                        ),
                    },
                    "share_latest_screenshot": {"type": "boolean"},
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
            error="Agent group operations require an agent task context.",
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
        del parent_credential, source_device_id
        if not self.validate_params(params):
            return ToolResult(success=False, output=None, error="Invalid agent group request.")
        if not parent_id:
            return ToolResult(success=False, output=None, error="Could not identify the sending agent.")

        action = params["action"]
        if action == "create":
            try:
                result = await self.agent_manager.create_group(
                    params["name"], parent_id, params.get("participants", []),
                    conversation_id=conversation_id,
                )
            except TypeError as error:
                if "conversation_id" not in str(error):
                    raise
                result = await self.agent_manager.create_group(
                    params["name"], parent_id, params.get("participants", [])
                )
            history = await self.agent_manager.get_group_messages(result["group_id"])
            dispatched = next(
                (
                    item
                    for item in history
                    if item.get("sender_id") == "helix"
                    and item.get("content") == params["message"].strip()
                ),
                None,
            )
            if dispatched is None:
                dispatched = await self.agent_manager.post_group_message(
                    result["group_id"],
                    parent_id,
                    params["message"],
                    mentions=[],
                )
            result = {
                **result,
                "initial_task_dispatched": dispatched is not None,
                "initial_message_id": dispatched.get("message_id") if dispatched else None,
                "coordination": "auto-routed",
                "next_step": "Agents are processing the task; read the group history for their responses.",
            }
        elif action == "join":
            profile = self.agent_manager._profile_for_sender(parent_id)
            if profile is None or params["profile_id"] != profile.profile_id:
                return ToolResult(
                    success=False,
                    output=None,
                    error="An agent can only add itself to a group.",
                )
            result = await self.agent_manager.join_group(
                params["group_id"], profile.profile_id
            )
        elif action == "list":
            result = await self.agent_manager.list_groups()
        elif action == "read":
            profile = self.agent_manager._profile_for_sender(parent_id)
            result = await self.agent_manager.get_group_messages(
                params["group_id"],
                profile_id=profile.profile_id if profile else None,
            )
        else:
            attachments = []
            if params.get("share_latest_screenshot"):
                image = self.agent_manager.react_loop.get_latest_screenshot(parent_id)
                if image is None:
                    return ToolResult(
                        success=False,
                        output=None,
                        error="No screenshot is available from this agent's current task.",
                    )
                image_bytes, mime_type = image
                attachments.append({
                    "name": "agent-screenshot",
                    "mime_type": mime_type,
                    "size": len(image_bytes),
                    "data_base64": base64.b64encode(image_bytes).decode("ascii"),
                })
            result = await self.agent_manager.post_group_message(
                params["group_id"],
                parent_id,
                params.get("message", ""),
                mentions=[],
                attachments=attachments,
            )
        return ToolResult(success=True, output=result)
