"""Ask the user a multiple-choice question from the main agent or a sub-agent.

This is deliberately separate from permission confirmations: a question is
not an approval gate. HELIX always renders it as a card with concrete options
(a, b, c, ...) and a final free-text option ("Escribe tu respuesta").

Sub-agents may ask, but their question is routed to the orchestrator/parent
first. An authorized agent can answer through ``answer_user_question``; the
user can answer from any visible chat surface.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from .base_tool import BaseTool, ToolResult

_OPTION_KEYS = tuple("abcdefgh")
_FREE_TEXT_LABEL = "Escribe tu respuesta"
_QUESTION_TIMEOUT_SECONDS = 300
_MAX_QUESTION_CHARS = 1000
_MAX_OPTION_CHARS = 300
_MAX_OPTIONS = len(_OPTION_KEYS)
_MAX_ANSWER_CHARS = 4000


class AskUserQuestionTool(BaseTool):
    """Publish a question card and wait for an authorized answer."""

    def __init__(self, event_bus):
        self.event_bus = event_bus
        self._pending: Dict[str, dict] = {}

    @property
    def name(self) -> str:
        return "ask_user_question"

    @property
    def description(self) -> str:
        return (
            "Ask the user to choose or provide information. Call this instead "
            "of ending your reply with a plain-text question: HELIX renders a "
            "card with the options and a free-text answer field. Supply the "
            "concrete/recommended options that are relevant (1-8, no fixed "
            "count and no padding); HELIX always adds the free-text choice. "
            "Use this for genuine user decisions, never for permission "
            "requests. Sub-agents may ask; their card is routed to the "
            "orchestrator/parent for review first."
        )

    @property
    def permission_level(self) -> str:
        return "READ_ONLY"

    @property
    def requires_confirmation(self) -> bool:
        return False

    def validate_params(self, params: Dict[str, Any]) -> bool:
        if not isinstance(params, dict):
            return False
        question = params.get("question")
        options = params.get("options")
        if (
            not isinstance(question, str)
            or not question.strip()
            or len(question) > _MAX_QUESTION_CHARS
        ):
            return False
        if not isinstance(options, list) or not 1 <= len(options) <= _MAX_OPTIONS:
            return False
        return all(
            isinstance(option, dict)
            and isinstance(option.get("label"), str)
            and option["label"].strip()
            and len(option["label"]) <= _MAX_OPTION_CHARS
            for option in options
        )

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "maxLength": _MAX_QUESTION_CHARS,
                        "description": "The question shown at the top of the card.",
                    },
                    "options": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": _MAX_OPTIONS,
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {
                                    "type": "string",
                                    "maxLength": _MAX_OPTION_CHARS,
                                    "description": "Text shown as option a, b, c, etc.",
                                },
                            },
                            "required": ["label"],
                        },
                        "description": (
                            "All concrete or recommended choices that help the user "
                            "decide; do not pad the list."
                        ),
                    },
                },
                "required": ["question", "options"],
            },
            "permission_level": self.permission_level,
            "requires_confirmation": False,
        }

    @staticmethod
    def _current_identity() -> Optional[dict]:
        try:
            from ..core.react_loop import _SUBAGENT_IDENTITY
        except ImportError:  # pragma: no cover - direct module execution
            return None
        identity = _SUBAGENT_IDENTITY.get()
        return dict(identity) if identity else None

    @staticmethod
    def _caller_label(caller: Optional[dict]) -> str:
        if not caller or not caller.get("agent_id"):
            return "orchestrator"
        return f"agent:{caller['agent_id']}"

    @staticmethod
    def _can_answer(metadata: dict, caller: Optional[dict]) -> bool:
        # The main agent is the orchestrator and may always resolve a card.
        if not caller or not caller.get("agent_id"):
            return True
        # A sub-agent must not answer the user's question to the main agent.
        origin = metadata.get("origin_agent_id")
        if not origin:
            return False
        # For a card raised by a sub-agent, only its parent/orchestrator may
        # answer it on behalf of the user. The asking sub-agent cannot answer
        # its own question.
        parent_id = metadata.get("parent_id")
        return bool(parent_id) and caller.get("agent_id") == parent_id

    async def answer(
        self,
        request_id: str,
        key: str,
        text: Optional[str] = None,
        caller: Optional[dict] = None,
    ) -> ToolResult:
        """Resolve a pending card from the UI or from an authorized agent."""
        pending = self._pending.get(request_id)
        if not pending or pending["future"].done():
            return ToolResult(
                success=False,
                output=None,
                error="That question card is no longer active.",
            )
        if not self._can_answer(pending["metadata"], caller):
            return ToolResult(
                success=False,
                output=None,
                error=(
                    "Only the orchestrator or the parent agent may answer this "
                    "question card."
                ),
            )
        pending["future"].set_result(
            {
                "request_id": request_id,
                "key": str(key).casefold(),
                "text": text or "",
                "answered_by": self._caller_label(caller),
            }
        )
        return ToolResult(success=True, output={"request_id": request_id})

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        return await self._execute(params)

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
        del parent_credential
        return await self._execute(
            params,
            parent_id=parent_id,
            conversation_id=conversation_id,
            source_device_id=source_device_id,
        )

    async def _execute(
        self,
        params: Dict[str, Any],
        *,
        parent_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        source_device_id: Optional[str] = None,
    ) -> ToolResult:
        if not self.validate_params(params):
            return ToolResult(
                success=False,
                output=None,
                error=(
                    f"Invalid question card: provide 'question' and 1-{_MAX_OPTIONS} short "
                    "options with a non-empty 'label'."
                ),
            )

        subscribe = getattr(self.event_bus, "subscribe", None)
        unsubscribe = getattr(self.event_bus, "unsubscribe", None)
        publish = getattr(self.event_bus, "publish", None)
        if not callable(subscribe) or not callable(publish):
            return ToolResult(
                success=False,
                output=None,
                error="Question cards require a connected event bus.",
            )

        identity = self._current_identity() or {}
        origin_agent_id = identity.get("agent_id")
        effective_parent_id = identity.get("parent_id") or parent_id
        metadata = {
            "origin_agent_id": origin_agent_id,
            "parent_id": effective_parent_id,
            "profile_id": identity.get("profile_id"),
            "conversation_id": conversation_id,
            "source_device_id": source_device_id,
        }

        request_id = str(uuid.uuid4())
        future = asyncio.get_running_loop().create_future()

        async def handle_answer(event_name: str, payload: Dict[str, Any]) -> None:
            if (
                event_name == "USER_QUESTION_ANSWER"
                and payload.get("request_id") == request_id
                and (
                    source_device_id is None
                    or payload.get("source_device_id") == source_device_id
                )
                and not future.done()
            ):
                future.set_result(dict(payload))

        options = [
            {"key": key, "label": option["label"], "free_text": False}
            for key, option in zip(_OPTION_KEYS, params["options"])
        ]
        free_key = _OPTION_KEYS[len(options)] if len(options) < _MAX_OPTIONS else "i"
        options.append(
            {"key": free_key, "label": _FREE_TEXT_LABEL, "free_text": True}
        )

        self._pending[request_id] = {
            "future": future,
            "metadata": metadata,
            "options": options,
        }
        await subscribe("USER_QUESTION_ANSWER", handle_answer)
        try:
            await publish(
                "USER_QUESTION",
                {
                    "id": request_id,
                    "question": params["question"].strip(),
                    "options": options,
                    "allow_free_text": True,
                    "origin": "subagent" if origin_agent_id else "main",
                    "origin_agent_id": origin_agent_id,
                    "parent_id": effective_parent_id,
                    "profile_id": identity.get("profile_id"),
                    "requires_parent_review": bool(origin_agent_id),
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    **(
                        {"conversation_id": conversation_id}
                        if isinstance(conversation_id, str)
                        else {}
                    ),
                    **(
                        {"source_device_id": source_device_id}
                        if isinstance(source_device_id, str)
                        else {}
                    ),
                },
            )
            answer = await asyncio.wait_for(future, timeout=_QUESTION_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            await publish(
                "USER_QUESTION_RESOLVED",
                {
                    "request_id": request_id,
                    "status": "expired",
                    "answered_by": "timeout",
                    **(
                        {"conversation_id": conversation_id}
                        if isinstance(conversation_id, str)
                        else {}
                    ),
                },
            )
            return ToolResult(
                success=False,
                output=None,
                error="The question card expired without an answer.",
            )
        finally:
            if callable(unsubscribe):
                await unsubscribe("USER_QUESTION_ANSWER", handle_answer)
            self._pending.pop(request_id, None)

        key = str(answer.get("key") or "").casefold()
        text = answer.get("text")
        if key not in {option["key"] for option in options}:
            return ToolResult(
                success=False,
                output=None,
                error="The answer did not match a card option.",
            )
        if not isinstance(text, str) or not text.strip():
            text = next(option["label"] for option in options if option["key"] == key)
        text = text.strip()[:_MAX_ANSWER_CHARS]
        selected = next(option["label"] for option in options if option["key"] == key)
        answered_by = str(answer.get("answered_by") or "user")
        await publish(
            "USER_QUESTION_RESOLVED",
            {
                "request_id": request_id,
                "status": "answered",
                "key": key,
                "selected_label": selected,
                "answer": text,
                "answered_by": answered_by,
                **(
                    {"conversation_id": conversation_id}
                    if isinstance(conversation_id, str)
                    else {}
                ),
            },
        )
        return ToolResult(
            success=True,
            output={
                "request_id": request_id,
                "selected_option": key,
                "selected_label": selected,
                "answer": text,
                "answered_by": answered_by,
            },
        )
