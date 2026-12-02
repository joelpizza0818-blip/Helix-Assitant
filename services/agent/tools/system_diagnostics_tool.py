import os
import platform
import shutil
from typing import Any, Dict

from .base_tool import BaseTool, ToolResult


class SystemDiagnosticsTool(BaseTool):
    @property
    def name(self) -> str:
        return "system_diagnostics.get_runtime_info"

    @property
    def description(self) -> str:
        return "Get operating system, architecture, processor count, and available disk space."

    @property
    def required_capability(self) -> str:
        return "system-diagnostics"

    @property
    def permission_level(self) -> str:
        return "READ_ONLY"

    @property
    def requires_confirmation(self) -> bool:
        return False

    def validate_params(self, params: Dict[str, Any]) -> bool:
        return not params

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {"type": "object", "properties": {}, "required": []},
        }

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        if not self.validate_params(params):
            return ToolResult(success=False, output=None, error="This diagnostic tool does not accept parameters.")
        try:
            disk = shutil.disk_usage(os.path.abspath(os.sep))
            return ToolResult(
                success=True,
                output={
                    "os": platform.system(),
                    "os_version": platform.version(),
                    "architecture": platform.machine(),
                    "processor_count": os.cpu_count() or 1,
                    "disk": {
                        "total_bytes": disk.total,
                        "free_bytes": disk.free,
                        "used_bytes": disk.used,
                    },
                },
            )
        except OSError as error:
            return ToolResult(success=False, output=None, error=f"Runtime diagnostics unavailable: {type(error).__name__}")
