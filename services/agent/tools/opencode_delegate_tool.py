from typing import Any, Dict, Optional

from .base_tool import BaseTool, ToolResult

ALLOWED_AGENTS = {"build", "plan", "general", "explore"}


class OpenCodeDelegateTool(BaseTool):
    """Delegate a complete task to OpenCode's native agent runtime.

    OpenCode runs its own tools (shell, file read/write/edit, search) and can
    spawn its own subagents. HELIX keeps control of the conversation and only
    receives the final answer plus a short tool trace.
    """

    def __init__(self, provider=None):
        self.provider = provider

    @property
    def name(self) -> str:
        return "opencode_delegate"

    @property
    def description(self) -> str:
        return (
            "Delegate a complete multi-step task to OpenCode's native agent "
            "runtime. OpenCode executes its own tools (shell, file read/write/"
            "edit, search) and may spawn its own subagents, then returns the "
            "final answer and a short tool trace. Use it when a task needs many "
            "repository or system steps and another agent can complete it "
            "end-to-end. Provide a self-contained task with a concrete goal."
        )

    @property
    def permission_level(self) -> str:
        return "EXECUTE"

    @property
    def requires_confirmation(self) -> bool:
        return False

    def _resolve_provider(self):
        if self.provider is not None:
            return self.provider
        try:
            from ai.keyless_providers import OpenCodeProvider
        except Exception:  # pragma: no cover - import layout fallback
            from services.agent.ai.keyless_providers import OpenCodeProvider
        self.provider = OpenCodeProvider()
        return self.provider

    def validate_params(self, params: Dict[str, Any]) -> bool:
        if not isinstance(params, dict):
            return False
        task = params.get("task")
        if not isinstance(task, str) or not task.strip() or len(task) > 8000:
            return False
        agent = params.get("agent")
        if agent is not None and (
            not isinstance(agent, str) or agent.strip().lower() not in ALLOWED_AGENTS
        ):
            return False
        model = params.get("model")
        if model is not None and (not isinstance(model, str) or not model.strip()):
            return False
        timeout = params.get("timeout")
        if timeout is not None and (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not 30 <= float(timeout) <= 1800
        ):
            return False
        if not isinstance(params.get("keep_session", False), bool):
            return False
        return True

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {
                        "type": "string",
                        "description": (
                            "Self-contained task with the goal, constraints and "
                            "expected deliverable."
                        ),
                    },
                    "agent": {
                        "type": "string",
                        "enum": sorted(ALLOWED_AGENTS),
                        "description": (
                            "OpenCode agent profile: build (default, can edit "
                            "files), plan, general or explore."
                        ),
                    },
                    "model": {
                        "type": "string",
                        "description": (
                            "Optional OpenCode model id such as "
                            "'opencode/beam-free'. Defaults to the first "
                            "available model."
                        ),
                    },
                    "timeout": {
                        "type": "integer",
                        "minimum": 30,
                        "maximum": 1800,
                        "description": "Maximum seconds for the whole task.",
                    },
                    "keep_session": {
                        "type": "boolean",
                        "description": (
                            "Keep the OpenCode session after finishing so it can "
                            "be inspected in the OpenCode app."
                        ),
                    },
                },
                "required": ["task"],
            },
            "permission_level": self.permission_level,
            "requires_confirmation": self.requires_confirmation,
        }

    def _default_model(self, provider) -> Optional[str]:
        models = provider.get_available_models()
        if not models:
            return None
        preferred = [m for m in models if "beam-free" in m.id]
        return (preferred[0] if preferred else models[0]).id

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        if not self.validate_params(params):
            return ToolResult(
                success=False,
                output=None,
                error=(
                    "Invalid OpenCode delegation. Provide a non-empty 'task' and, "
                    "if set, a known agent, a model id and a timeout in range."
                ),
            )

        provider = self._resolve_provider()
        model = (params.get("model") or "").strip() or self._default_model(provider)
        if not model:
            return ToolResult(
                success=False,
                output=None,
                error=(
                    "OpenCode has no available models. Open the OpenCode app or "
                    "sign in there first."
                ),
            )

        agent = params.get("agent")
        try:
            result = await provider.run_agent(
                params["task"].strip(),
                model,
                agent=(agent.strip().lower() if isinstance(agent, str) else None),
                title="HELIX delegation",
                timeout=float(params.get("timeout") or 900),
                keep_session=bool(params.get("keep_session", False)),
            )
        except Exception as exc:  # noqa: BLE001 - provider errors are normalized
            message = str(exc) or exc.__class__.__name__
            return ToolResult(
                success=False,
                output=None,
                error=f"OpenCode could not complete the delegated task: {message}",
            )

        tool_calls = result.get("tool_calls") or []
        output = {
            "provider": "opencode",
            "model": result.get("model"),
            "agent": result.get("agent"),
            "status": "completed",
            "result": result.get("text"),
            "steps": result.get("steps", len(tool_calls)),
            "tool_calls": tool_calls[:25],
            "usage": result.get("usage"),
        }
        if params.get("keep_session") and result.get("session_id"):
            output["session_id"] = result["session_id"]
        return ToolResult(success=True, output=output)
