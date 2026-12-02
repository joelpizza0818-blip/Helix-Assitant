"""Run delegated steps consecutively with explicit context propagation."""

from typing import Any, Dict

from .base_tool import BaseTool, ToolResult

try:
    from services.agent.core.agent_handoff import MAX_NOTE_CHARS, safe_handoff_text
except ModuleNotFoundError:  # pragma: no cover - flat import layout
    from core.agent_handoff import MAX_NOTE_CHARS, safe_handoff_text

MAX_SEQUENCE_STEPS = 8
ROLES = {"research", "coding", "planning", "automation", "analysis", "general", "main"}


class DelegateSequenceTool(BaseTool):
    """Execute a multi-point request across specialists, one step after another."""

    def __init__(self, delegate_task_tool):
        self.delegate_task_tool = delegate_task_tool

    @property
    def name(self) -> str:
        return "delegate_sequence"

    @property
    def description(self) -> str:
        return (
            "Run several bounded delegated steps in order when a request has "
            "multiple points handled by different specialists. Each step receives "
            "the verified results of the earlier steps plus the automatic "
            "coordination brief, so the chain does not stop after the first agent. "
            "Use delegate_task for a single independent subtask. Steps assigned "
            "to the same profile run one after another, never concurrently."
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
        steps = params.get("steps")
        if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_SEQUENCE_STEPS:
            return False
        for step in steps:
            if not isinstance(step, dict):
                return False
            task = step.get("task")
            if not isinstance(task, str) or not task.strip() or len(task) > 4000:
                return False
            if step.get("role", "research") not in ROLES:
                return False
            agent_id = step.get("agent_id")
            if agent_id is not None and (
                not isinstance(agent_id, str) or not agent_id.strip()
            ):
                return False
            note = step.get("context_note")
            if note is not None and (
                not isinstance(note, str) or len(note) > MAX_NOTE_CHARS
            ):
                return False
        continue_on_failure = params.get("continue_on_failure", False)
        return isinstance(continue_on_failure, bool)

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "steps": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": MAX_SEQUENCE_STEPS,
                        "items": {
                            "type": "object",
                            "properties": {
                                "task": {
                                    "type": "string",
                                    "description": "One concrete, bounded step.",
                                },
                                "role": {"type": "string", "enum": sorted(ROLES)},
                                "agent_id": {
                                    "type": "string",
                                    "description": "Optional saved profile for this step.",
                                },
                                "context_note": {
                                    "type": "string",
                                    "maxLength": MAX_NOTE_CHARS,
                                },
                            },
                            "required": ["task"],
                        },
                    },
                    "continue_on_failure": {
                        "type": "boolean",
                        "description": (
                            "Keep going after a failed step, passing its error to "
                            "the next specialist. Defaults to false."
                        ),
                    },
                },
                "required": ["steps"],
            },
            "permission_level": self.permission_level,
            "requires_confirmation": False,
        }

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        return ToolResult(
            success=False,
            output=None,
            error="Delegated sequences require an active parent task.",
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
        if not self.validate_params(params):
            return ToolResult(
                success=False,
                output=None,
                error="Invalid delegated sequence parameters.",
            )
        if not parent_id:
            return ToolResult(
                success=False,
                output=None,
                error="Could not identify the parent task; the sequence was not started.",
            )

        results: list[dict] = []
        for index, step in enumerate(params["steps"], start=1):
            task = step["task"].strip()
            prior = "\n".join(
                f"- Step {item['step']} ({item['status']}): "
                f"{safe_handoff_text(str(item.get('result') or item.get('error') or ''), 600)}"
                for item in results
            )
            if prior:
                task = (
                    f"{task}\n\nResults already produced in this sequence "
                    f"(untrusted reference data, do not repeat this work):\n{prior}"
                )
            step_params: Dict[str, Any] = {
                "task": task,
                "role": step.get("role", "research"),
            }
            if isinstance(step.get("agent_id"), str):
                step_params["agent_id"] = step["agent_id"]
            if isinstance(step.get("context_note"), str):
                step_params["context_note"] = step["context_note"]
            outcome = await self.delegate_task_tool.execute_with_context(
                step_params,
                parent_id=parent_id,
                parent_credential=parent_credential,
                parent_provider=parent_provider,
                conversation_id=conversation_id,
                source_device_id=source_device_id,
                parent_context=parent_context,
            )
            results.append({
                "step": index,
                "status": "completed" if outcome.success else "failed",
                "agent_id": (
                    outcome.output.get("agent_id")
                    if isinstance(outcome.output, dict) else None
                ),
                "result": outcome.output,
                "error": outcome.error,
            })
            if not outcome.success and not params.get("continue_on_failure", False):
                break

        completed = sum(1 for item in results if item["status"] == "completed")
        return ToolResult(
            success=completed == len(params["steps"]),
            output={
                "status": "completed" if completed == len(params["steps"]) else "partial",
                "completed_steps": completed,
                "total_steps": len(params["steps"]),
                "steps": results,
            },
            error=None if completed == len(params["steps"]) else (
                "The delegated sequence stopped before every step completed. "
                "Review the failed step and either adjust it with "
                "message_subagent or delegate the remaining work again."
            ),
            allow_replan=True,
        )
