"""Let the orchestrator or a parent agent answer an active question card.

The user can always answer from the UI. This tool adds the agent-controlled
path required when a sub-agent raises the question: its parent (or the main
orchestrator) reviews and resolves the card without waiting for the user.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from .base_tool import BaseTool, ToolResult


class AnswerUserQuestionTool(BaseTool):
    """Resolve an active ``ask_user_question`` card from an authorized agent."""

    def __init__(self, question_tool):
        self.question_tool = question_tool

    @property
    def name(self) -> str:
        return "answer_user_question"

    @property
    def description(self) -> str:
        return (
            "Answer an active question card raised by a sub-agent. Use the "
            "request_id published with USER_QUESTION and choose one of its "
            "option keys (the final free-text key accepts a custom answer). "
            "Only the main orchestrator or that sub-agent's parent may answer; "
            "sub-agents cannot answer their own questions."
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
            and isinstance(params.get("request_id"), str)
            and bool(params["request_id"].strip())
            and isinstance(params.get("key"), str)
            and bool(params["key"].strip())
            and len(params["key"]) <= 8
            and (params.get("text") is None or isinstance(params.get("text"), str))
        )

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "request_id": {
                        "type": "string",
                        "description": "id of the active USER_QUESTION card.",
                    },
                    "key": {
                        "type": "string",
                        "description": "Option key from the card, including its free-text key.",
                    },
                    "text": {
                        "type": "string",
                        "maxLength": 4000,
                        "description": "Required for the free-text option; optional otherwise.",
                    },
                },
                "required": ["request_id", "key"],
            },
            "permission_level": self.permission_level,
            "requires_confirmation": False,
        }

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        return await self._answer(params, caller=None)

    async def execute_with_context(
        self,
        params: Dict[str, Any],
        *,
        parent_id: str | None = None,
        parent_credential: str | None = None,
        conversation_id: str | None = None,
        source_device_id: str | None = None,
        **_kwargs,
    ) -> ToolResult:
        del parent_id, parent_credential, conversation_id, source_device_id
        caller = self.question_tool._current_identity()
        return await self._answer(params, caller=caller)

    async def _answer(
        self,
        params: Dict[str, Any],
        *,
        caller: Optional[dict],
    ) -> ToolResult:
        if not self.validate_params(params):
            return ToolResult(
                success=False,
                output=None,
                error=(
                    "Invalid answer: provide the card's 'request_id' and an option 'key'."
                ),
            )
        return await self.question_tool.answer(
            params["request_id"].strip(),
            params["key"].strip(),
            params.get("text"),
            caller=caller,
        )
