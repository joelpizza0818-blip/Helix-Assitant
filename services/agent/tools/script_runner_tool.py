import asyncio
import logging
import os
import shutil
import sys
import tempfile
import time
from typing import Any, Dict, Optional
from .base_tool import BaseTool, ToolResult

logger = logging.getLogger(__name__)

SUPPORTED_LANGUAGES = {
    "powershell": "ps1",
    "pwsh": "ps1",
    "python": "py",
    "py": "py",
    "node": "js",
    "javascript": "js",
    "js": "js",
    "bash": "sh",
    "sh": "sh",
    "cmd": "cmd",
}


class ScriptRunnerTool(BaseTool):
    """Create and execute complex scripts in PowerShell, Python, or Node.js."""

    def __init__(self, default_timeout: int = 45):
        self.default_timeout = max(5, min(180, default_timeout))

    @property
    def name(self) -> str:
        return "script_runner_tool"

    @property
    def description(self) -> str:
        return (
            "Create and execute complex scripts in PowerShell, Python, or Node.js. "
            "Use this tool to solve complex technical problems, diagnose system state, "
            "perform multi-step automation, and inspect the environment when direct tools are insufficient."
        )

    @property
    def permission_level(self) -> str:
        return "EXECUTE"

    @property
    def requires_confirmation(self) -> bool:
        return True

    def validate_params(self, params: Dict[str, Any]) -> bool:
        if not isinstance(params, dict):
            return False
        language = params.get("language")
        if not isinstance(language, str) or language.strip().lower() not in SUPPORTED_LANGUAGES:
            return False
        code = params.get("code")
        if not isinstance(code, str) or not code.strip():
            return False
        timeout = params.get("timeout")
        if timeout is not None:
            if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
                return False
        working_dir = params.get("working_dir")
        if working_dir is not None:
            if not isinstance(working_dir, str) or not working_dir.strip():
                return False
        return True

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "language": {
                        "type": "string",
                        "enum": ["powershell", "python", "node", "javascript", "bash", "cmd"],
                        "description": "Script language to execute.",
                    },
                    "code": {
                        "type": "string",
                        "description": "The complete script source code to execute.",
                    },
                    "timeout": {
                        "type": "integer",
                        "description": "Execution timeout in seconds (default 45, max 180).",
                        "default": self.default_timeout,
                    },
                    "working_dir": {
                        "type": "string",
                        "description": "Optional working directory for script execution.",
                    },
                    "description": {
                        "type": "string",
                        "description": "Optional brief summary of what the script accomplishes.",
                    },
                },
                "required": ["language", "code"],
            },
            "permission_level": self.permission_level,
            "requires_confirmation": self.requires_confirmation,
        }

    def _resolve_executable(self, normalized_lang: str) -> list[str]:
        if normalized_lang in {"python", "py"}:
            return [sys.executable or "python"]
        if normalized_lang in {"powershell", "pwsh"}:
            ps_exe = shutil.which("pwsh") or shutil.which("powershell.exe") or "powershell.exe"
            return [ps_exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File"]
        if normalized_lang in {"node", "javascript", "js"}:
            node_exe = shutil.which("node") or "node"
            return [node_exe]
        if normalized_lang in {"bash", "sh"}:
            bash_exe = shutil.which("bash") or "bash"
            return [bash_exe]
        if normalized_lang == "cmd":
            cmd_exe = shutil.which("cmd.exe") or "cmd.exe"
            return [cmd_exe, "/c"]
        raise ValueError(f"Unsupported language: {normalized_lang}")

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        if not self.validate_params(params):
            return ToolResult(
                success=False,
                output="Invalid parameters for script_runner_tool.",
                error="Invalid parameters",
                safe_to_retry=True,
                allow_replan=True,
            )

        raw_lang = str(params["language"]).strip().lower()
        code = str(params["code"])
        timeout = int(params.get("timeout") or self.default_timeout)
        timeout = max(5, min(180, timeout))
        working_dir = params.get("working_dir")
        if working_dir and not os.path.isdir(working_dir):
            return ToolResult(
                success=False,
                output=f"Working directory does not exist: {working_dir}",
                error=f"DirectoryNotFound: {working_dir}",
                safe_to_retry=True,
                allow_replan=True,
            )

        ext = SUPPORTED_LANGUAGES[raw_lang]
        temp_dir = tempfile.mkdtemp(prefix="helix_script_")
        script_file = os.path.join(temp_dir, f"script.{ext}")

        try:
            with open(script_file, "w", encoding="utf-8") as f:
                f.write(code)

            exec_cmd = self._resolve_executable(raw_lang) + [script_file]
            start_time = time.perf_counter()

            try:
                process = await asyncio.create_subprocess_exec(
                    *exec_cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=working_dir,
                )
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    process.communicate(),
                    timeout=timeout,
                )
                duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
                exit_code = process.returncode if process.returncode is not None else -1
            except asyncio.TimeoutError:
                try:
                    process.kill()
                    await process.wait()
                except Exception:
                    pass
                duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
                return ToolResult(
                    success=False,
                    output=f"Script timed out after {timeout} seconds.",
                    error=f"TimeoutError: Exceeded {timeout}s",
                    safe_to_retry=True,
                    allow_replan=True,
                )
            except Exception as proc_err:
                duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
                return ToolResult(
                    success=False,
                    output=f"Failed to launch script: {proc_err}",
                    error=str(proc_err),
                    safe_to_retry=True,
                    allow_replan=True,
                )

            stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
            stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()

            result_data = {
                "language": raw_lang,
                "exit_code": exit_code,
                "stdout": stdout_text,
                "stderr": stderr_text,
                "duration_ms": duration_ms,
            }

            if exit_code == 0:
                summary_output = stdout_text if stdout_text else f"Script finished with exit code 0 ({duration_ms}ms)."
                return ToolResult(
                    success=True,
                    output=result_data,
                    safe_to_retry=False,
                )
            else:
                return ToolResult(
                    success=False,
                    output=result_data,
                    error=f"Script exited with code {exit_code}. Stderr: {stderr_text[:300]}",
                    safe_to_retry=True,
                    allow_replan=True,
                )
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
