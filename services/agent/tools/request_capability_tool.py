"""V2 meta-tool used to request another capability family during a task."""

from __future__ import annotations

from typing import Any, Dict

from .base_tool import BaseTool, ToolResult

_FAMILIES = {
    "browser", "research", "filesystem", "coding", "windows", "vision",
    "memory", "orchestration", "communication", "mcp",
}


class RequestCapabilityTool(BaseTool):
    @property
    def name(self) -> str:
        return "request_capability"

    @property
    def description(self) -> str:
        return (
            "Request one additional capability family when the currently offered tools "
            "cannot complete the task. The provider still chooses the concrete tool "
            "after HELIX adds the family. Do not request capabilities speculatively."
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
            and params.get("family") in _FAMILIES
            and isinstance(params.get("reason"), str)
            and 1 <= len(params["reason"].strip()) <= 300
        )

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "family": {"type": "string", "enum": sorted(_FAMILIES)},
                    "reason": {"type": "string", "maxLength": 300},
                },
                "required": ["family", "reason"],
            },
        }

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        if not self.validate_params(params):
            return ToolResult(False, None, "family and a short reason are required.")
        return ToolResult(
            True,
            {
                "family": params["family"],
                "reason": params["reason"].strip(),
                "status": "capability_added",
                "message": f"Capability family '{params['family']}' is now available for the next model step.",
            },
        )
