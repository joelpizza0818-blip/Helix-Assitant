import asyncio
from typing import Any, Dict

try:
    from services.agent.core.agent_handoff import (
        MAX_NOTE_CHARS,
        build_handoff_brief,
        handoff_messages,
    )
except ModuleNotFoundError:  # pragma: no cover - flat import layout
    from core.agent_handoff import (
        MAX_NOTE_CHARS,
        build_handoff_brief,
        handoff_messages,
    )

from .base_tool import BaseTool, ToolResult


class DelegateTaskTool(BaseTool):
    """Delegate a bounded task to a HELIX-managed child agent."""

    def __init__(self, agent_manager, key_manager):
        self.agent_manager = agent_manager
        self.key_manager = key_manager

    def _profiles(self):
        store = getattr(self.agent_manager, "profile_store", None)
        return store.list_profiles() if store is not None else []

    @property
    def name(self) -> str:
        return "delegate_task"

    @property
    def description(self) -> str:
        return (
            "Delegate a bounded task to a persistent HELIX teammate. Choose an "
            "existing profile by agent_id when its specialty fits. Create new_agent "
            "only when no existing profile is suitable; the model chooses a name "
            "and narrowly scoped capabilities. Independent tasks may run in parallel. "
            "HELIX automatically attaches a bounded coordination brief (original "
            "goal, recent conversation, durable user facts, and teammate results) so "
            "the child does not work blind; use context_note for extra salient "
            "detail. After the reply, review it: send a follow-up with "
            "message_subagent to request an adjustment, then delegate the next step "
            "instead of stopping after a single child finishes."
        )

    @property
    def permission_level(self) -> str:
        return "READ_ONLY"

    @property
    def requires_confirmation(self) -> bool:
        return False

    def validate_params(self, params: Dict[str, Any]) -> bool:
        self._normalize_params(params)
        valid_base = (
            isinstance(params, dict)
            and isinstance(params.get("task"), str)
            and bool(params["task"].strip())
            and len(params["task"]) <= 4000
            and params.get("role", "research")
            in {"research", "coding", "planning", "automation", "analysis", "general", "main"}
        )
        if not valid_base:
            return False
        include_context = params.get("include_context", True)
        context_note = params.get("context_note")
        if not isinstance(include_context, bool):
            return False
        if context_note is not None and (
            not isinstance(context_note, str) or len(context_note) > MAX_NOTE_CHARS
        ):
            return False
        # If profiles exist but no agent_id/new_agent given, try to auto-select by role.
        # This allows the LLM to call delegate_task(task=..., role="research") directly.
        if (
            self._profiles()
            and params.get("agent_id") is None
            and params.get("new_agent") is None
        ):
            # Auto-select: find a profile matching the requested role
            requested_role = params.get("role", "research")
            matching = [
                p for p in self._profiles()
                if p.role == requested_role
            ]
            if matching:
                # Inject the matching profile_id so execute_with_context uses it
                params["agent_id"] = matching[0].profile_id
            # If no match, allow the call anyway (creates ephemeral subagent by role)
        if params.get("agent_id") is not None and (
            not isinstance(params["agent_id"], str)
            or params["agent_id"] not in {
                profile.profile_id
                for profile in self._profiles()
            }
        ):
            return False
        new_profile = params.get("new_agent")
        if new_profile is not None:
            if not isinstance(new_profile, dict):
                return False
            if not isinstance(new_profile.get("name"), str) or not new_profile["name"].strip():
                return False
            if new_profile.get("role") not in {
                "planning", "coding", "automation", "research", "analysis", "general"
            }:
                return False
            if not isinstance(new_profile.get("description"), str) or not new_profile["description"].strip():
                return False
            if not isinstance(new_profile.get("capabilities"), list):
                return False
            if not isinstance(new_profile.get("color"), str):
                return False
            allowed_tools = new_profile.get("allowed_tools", [])
            if (
                not isinstance(allowed_tools, list)
                or len(allowed_tools) > 30
                or any(not isinstance(tool, str) or not tool.strip() for tool in allowed_tools)
            ):
                return False
            max_iterations = new_profile.get("max_iterations", 10)
            if (
                isinstance(max_iterations, bool)
                or not isinstance(max_iterations, int)
                or not 1 <= max_iterations <= 50
            ):
                return False
            if not isinstance(new_profile.get("memory_enabled", True), bool):
                return False
            if params.get("agent_id") is not None:
                return False
        return True

    def _normalize_params(self, params: Dict[str, Any]) -> None:
        """Accept common model-shaped aliases and fill safe profile defaults."""
        if not isinstance(params, dict):
            return
        if params.get("agent_id") is None:
            for alias in ("agent", "profile", "profile_id"):
                if isinstance(params.get(alias), str) and params[alias].strip():
                    params["agent_id"] = params[alias].strip()
                    break
        profile = params.get("new_agent")
        if not isinstance(profile, dict):
            return
        role = params.get("role", "research")
        if role == "main":
            role = "general"
        profile.setdefault("role", role if role in {"planning", "coding", "automation", "research", "analysis", "general"} else "general")
        profile.setdefault("description", f"Specialist delegated for {profile['role']} tasks.")
        profile.setdefault("capabilities", [profile["role"]])
        profile.setdefault("color", {
            "planning": "#ee6018", "coding": "#02b8cc", "automation": "#8b5cf6",
            "research": "#a0ca92", "analysis": "#a0ca92", "general": "#ee6018",
        }.get(profile["role"], "#ee6018"))
        profile.setdefault("allowed_tools", [])
        profile.setdefault("max_iterations", 10)
        profile.setdefault("memory_enabled", True)

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {
                        "type": "string",
                        "description": "A focused, independent subtask with a concrete deliverable.",
                    },
                    "role": {
                        "type": "string",
                        "enum": ["research", "coding", "planning", "automation", "analysis", "general", "main"],
                        "description": "Fallback task role when no saved profile is selected.",
                    },
                    "include_context": {
                        "type": "boolean",
                        "description": (
                            "Attach the automatic coordination brief. Defaults to "
                            "true; disable only for intentionally isolated work."
                        ),
                    },
                    "context_note": {
                        "type": "string",
                        "maxLength": MAX_NOTE_CHARS,
                        "description": (
                            "Salient context the parent wants this specialist to "
                            "have, e.g. constraints or decisions already made."
                        ),
                    },
                    "agent_id": {
                        "type": "string",
                        "enum": [
                            profile.profile_id
                            for profile in self._profiles()
                        ],
                        "description": "Existing profile best suited to this task.",
                    },
                    "new_agent": {
                        "type": "object",
                        "description": "Create a persistent teammate only if no saved profile is suitable.",
                        "properties": {
                            "name": {"type": "string"},
                            "role": {
                                "type": "string",
                                "enum": ["planning", "coding", "automation", "research", "analysis", "general"],
                            },
                            "description": {"type": "string"},
                            "capabilities": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "color": {
                                "type": "string",
                                "enum": ["#ee6018", "#02b8cc", "#8b5cf6", "#a0ca92"],
                            },
                            "allowed_tools": {
                                "type": "array",
                                "items": {"type": "string"},
                                "maxItems": 30,
                                "description": (
                                    "Optional strict tool allowlist. Use an empty "
                                    "array to apply the specialty's recommended tools."
                                ),
                            },
                            "max_iterations": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 50,
                                "description": "Maximum ReAct steps for this specialist.",
                            },
                            "memory_enabled": {
                                "type": "boolean",
                                "description": (
                                    "Whether this specialist may use its private "
                                    "profile memory."
                                ),
                            },
                        },
                        "required": [
                            "name",
                            "role",
                            "description",
                            "capabilities",
                            "color",
                            "allowed_tools",
                            "max_iterations",
                            "memory_enabled",
                        ],
                    },
                },
                "required": ["task"],
            },
            "permission_level": self.permission_level,
            "requires_confirmation": False,
        }

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        return ToolResult(
            success=False,
            output=None,
            error="Subagent delegation requires a parent task and credential context.",
        )

    async def execute_with_context(
        self,
        params: Dict[str, Any],
        *,
        parent_id: str | None,
        parent_credential: str | None,
        parent_provider: str | None = None,
        conversation_id: str | None = None,
        source_device_id: str | None = None,
        parent_context: dict | None = None,
    ) -> ToolResult:
        if not isinstance(params, dict):
            return ToolResult(success=False, output=None, error="Delegation parameters must be an object.")
        self._normalize_params(params)
        if not self.validate_params(params):
            return ToolResult(
                success=False,
                output=None,
                error=(
                    "Invalid delegation. Choose a saved agent_id or define "
                    "new_agent when no saved specialty fits."
                ),
            )
        if not parent_id:
            return ToolResult(
                success=False,
                output=None,
                error="Could not identify the parent task; delegation was not started.",
            )

        # Child agents run inside the managed runtime and reuse the active
        # provider session.  A second credential is neither required nor
        # desirable: it made delegation fail for valid single-provider setups.
        # Keep the optional exclusion for callers that still provide it, so a
        # provider can avoid reusing a specific key when another route exists.
        excluded_api_keys = [parent_credential] if parent_credential else []

        # Give the child a bounded memory of the assignment instead of a bare
        # task string. This is best-effort: a missing conversation or memory
        # store must never prevent delegation.
        handoff_brief = ""
        if params.get("include_context", True) is not False:
            try:
                parent_context = parent_context if isinstance(parent_context, dict) else {}
                explicit_history = parent_context.get("conversation_history")
                tool_evidence = parent_context.get("tool_evidence")
                parent_goal = parent_context.get("goal")
                handoff_brief = build_handoff_brief(
                    self.agent_manager,
                    parent_id=parent_id,
                    conversation_id=conversation_id,
                    task=params["task"].strip(),
                    note=params.get("context_note"),
                    goal=(
                        parent_goal
                        if isinstance(parent_goal, str) and len(parent_goal.strip()) > 3
                        else None
                    ),
                    history=explicit_history if isinstance(explicit_history, list) else None,
                    tool_outputs=tool_evidence if isinstance(tool_evidence, list) else None,
                )
            except Exception:
                handoff_brief = ""
        child_context: Dict[str, Any] = {
            "input_source": "subagent delegation",
            **({"preferred_provider": parent_provider} if isinstance(parent_provider, str) else {}),
            **(
                {
                    "conversation_id": conversation_id,
                    "source_device_id": source_device_id,
                }
                if isinstance(source_device_id, str)
                else {}
            ),
        }
        if handoff_brief:
            child_context["handoff_brief"] = handoff_brief
            child_context["messages"] = handoff_messages(handoff_brief)

        try:
            handle = await self.agent_manager.delegate_task(
                params["task"].strip(),
                role=params.get("role", "research"),
                profile_id=params.get("agent_id"),
                new_profile=params.get("new_agent"),
                parent_id=parent_id,
                context=child_context,
                excluded_api_keys=excluded_api_keys,
            )
        except (ValueError, RuntimeError) as error:
            return ToolResult(
                success=False,
                output=None,
                error=f"Delegation could not start: {error}",
                safe_to_retry=False,
                allow_replan=True,
            )
        # Delegation must never leave the parent ReAct turn waiting forever.
        # The child keeps its own cancellation/terminal state when this limit
        # expires, while the parent receives an actionable failure.
        automatic_retries = 0
        while True:
            while True:
                try:
                    result = await asyncio.wait_for(asyncio.shield(handle), timeout=900)
                    break
                except asyncio.TimeoutError:
                    task_manager = getattr(self.agent_manager, "task_manager", None)
                    agent_id = next(
                        (candidate_id for candidate_id, candidate_handle in getattr(self.agent_manager, "tasks", {}).items() if candidate_handle is handle),
                        None,
                    )
                    task = await task_manager.get_task(agent_id) if task_manager and agent_id else None
                    if handle.done():
                        result = await handle
                        break
                    status = getattr(getattr(task, "status", None), "value", None)
                    if status in {"paused", "waiting_confirmation", "cancelled", "failed", "completed"}:
                        return ToolResult(
                            success=False,
                            output={"status": status, "agent_id": getattr(task, "id", None)},
                            error=f"Delegated agent is {status}; inspect or resume it before continuing.",
                            safe_to_retry=status in {"failed", "cancelled"},
                            allow_replan=True,
                        )
                    continue
            if (
                result.get("status") == "cancelled"
                and result.get("retryable") is True
                and automatic_retries < 2
            ):
                retry = await self.agent_manager.retry_agent(
                    result["agent_id"],
                    parent_id=parent_id,
                    recovery_instruction=(
                        "The prior run was cancelled without an explicit request. "
                        "Resume by checking prior progress and changing the approach."
                    ),
                )
                handle = self.agent_manager.tasks[retry["agent_id"]]
                automatic_retries += 1
                continue
            break
        if result.get("status") != "success":
            details = {
                key: result.get(key)
                for key in (
                    "status", "agent_id", "error", "cancellation_reason",
                    "retryable", "retry_count",
                )
                if result.get(key) is not None
            }
            return ToolResult(
                success=False,
                output=details or "The delegated child agent did not complete.",
                error=result.get("error") or "The delegated child agent did not complete.",
                safe_to_retry=bool(result.get("retryable")),
                allow_replan=True,
            )
        output = {
            "agent_id": result["agent_id"],
            "status": "completed",
            "result": result.get("result"),
        }
        for key in ("profile_id", "name", "color"):
            if result.get(key) is not None:
                output[key] = result[key]
        return ToolResult(
            success=True,
            output=output,
        )
