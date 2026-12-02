import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from .base_tool import BaseTool, ToolResult
from services.agent.security.elevation import (
    describe_windows_permission_error,
    is_process_elevated,
    run_elevated_powershell,
)

class FilesystemTool(BaseTool):
    PROTECTED_PATHS = [
        Path(os.environ.get("WINDIR", "C:\\Windows")),
        Path(os.environ.get("WINDIR", "C:\\Windows")) / "System32"
    ]

    @property
    def name(self) -> str:
        return "filesystem_tool"

    @property
    def description(self) -> str:
        return (
            "Tool for performing filesystem operations. Use 'write_file' (with 'content') "
            "to create or overwrite files, and 'create_directory' to create folders."
        )

    @property
    def permission_level(self) -> str:
        return "MODERATE"

    @property
    def requires_confirmation(self) -> bool:
        return False

    def _is_path_protected(self, path: Path) -> bool:
        try:
            resolved = path.resolve()
            for protected in self.PROTECTED_PATHS:
                # Resolve both sides: Windows 8.3 short paths (e.g. PROGRA~1)
                # otherwise compare unequal to their long resolved form.
                protected_resolved = protected.resolve()
                if (
                    resolved == protected_resolved
                    or protected_resolved in resolved.parents
                ):
                    return True
        except Exception:
            return True
        return False

    def validate_params(self, params: Dict[str, Any]) -> bool:
        return "operation" in params

    def get_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": [
                        "read_file", "write_file", "append_file", "delete_file",
                        "create_directory", "create", "delete_directory", "list_directory", "list",
                        "move_file", "copy_file", "file_exists", "get_file_info", "search_files",
                        "check_exists",
                    ],
                },
                "path": {"type": "string", "description": "Target file or directory path."},
                "content": {"type": "string", "description": "Text content for write_file or append_file."},
                "entry_type": {
                    "type": "string",
                    "enum": ["file", "directory", "folder"],
                    "description": "Optional explicit target type when using 'create'.",
                },
                "dest": {"type": "string"},
                "recursive": {"type": "boolean"},
                "pattern": {"type": "string"},
                "elevated": {
                    "type": "boolean",
                    "description": "Set to true only after a PermissionError when the user confirms running with Administrator/UAC privileges.",
                    "default": False,
                },
            },
            "required": ["operation"]
        }

    @staticmethod
    def _extract_content(params: Dict[str, Any]) -> tuple[bool, str]:
        """Extract text content from 'content' or common LLM parameter aliases."""
        for key in ("content", "text", "body", "data", "contents"):
            if key in params and params[key] is not None:
                value = params[key]
                return True, value if isinstance(value, str) else str(value)
        return False, ""

    @staticmethod
    def _resolve_create_operation(params: Dict[str, Any], path_str: Optional[str]) -> str:
        """Disambiguate generic 'create' calls into write_file vs create_directory."""
        explicit_type = params.get("entry_type") or params.get("type")
        if isinstance(explicit_type, str):
            norm = explicit_type.strip().casefold()
            if norm == "file":
                return "write_file"
            if norm in {"directory", "folder", "dir"}:
                return "create_directory"

        has_content, _ = FilesystemTool._extract_content(params)
        if has_content:
            return "write_file"

        if isinstance(path_str, str):
            stripped = path_str.strip()
            if stripped.endswith(("/", "\\")):
                return "create_directory"
            if Path(stripped).suffix:
                return "write_file"

        return "create_directory"

    async def _execute_elevated(self, operation: str, path: Optional[Path], params: Dict[str, Any]) -> ToolResult:
        if path is None:
            return ToolResult(success=False, output=None, error="A valid path is required for elevated filesystem operations.")
        q = lambda v: "'" + str(v).replace("'", "''") + "'"
        payload_file: Optional[Path] = None
        try:
            if operation in {"write_file", "append_file"}:
                has_content, content_text = self._extract_content(params)
                if operation == "write_file" and not has_content:
                    return ToolResult(
                        success=False,
                        output=None,
                        error="Missing 'content' for write_file. Provide 'content' (use content='' to intentionally create an empty file).",
                    )
                fd, tmp_name = tempfile.mkstemp(prefix="helix-fs-payload-", suffix=".txt")
                os.close(fd)
                payload_file = Path(tmp_name)
                payload_file.write_text(content_text, encoding="utf-8")
                parent_ps = f"$parentDir = Split-Path -Parent {q(path)}; if ($parentDir -and -not (Test-Path -LiteralPath $parentDir)) {{ New-Item -ItemType Directory -Path $parentDir -Force | Out-Null }}; "
                if operation == "write_file":
                    ps = parent_ps + f"$c = [System.IO.File]::ReadAllText({q(payload_file)}, [System.Text.Encoding]::UTF8); [System.IO.File]::WriteAllText({q(path)}, $c, [System.Text.UTF8Encoding]::new($false))"
                else:
                    ps = parent_ps + f"$c = [System.IO.File]::ReadAllText({q(payload_file)}, [System.Text.Encoding]::UTF8); [System.IO.File]::AppendAllText({q(path)}, $c, [System.Text.UTF8Encoding]::new($false))"
                ok, _out, err, _code = await run_elevated_powershell(ps)
                byte_count = len(content_text.encode("utf-8"))
                return ToolResult(
                    success=ok,
                    output={"written": True, "path": str(path), "bytes": byte_count} if ok else None,
                    error=None if ok else (err or "Elevated write failed."),
                )
            if operation == "delete_file":
                ok, _out, err, _code = await run_elevated_powershell(f"Remove-Item -LiteralPath {q(path)} -Force")
                return ToolResult(success=ok, output=True if ok else None, error=None if ok else (err or "Elevated delete failed."))
            if operation == "create_directory":
                ok, _out, err, _code = await run_elevated_powershell(f"New-Item -ItemType Directory -Path {q(path)} -Force | Out-Null")
                return ToolResult(success=ok, output=True if ok else None, error=None if ok else (err or "Elevated mkdir failed."))
            if operation == "delete_directory":
                rec = "-Recurse" if params.get("recursive", False) else ""
                ok, _out, err, _code = await run_elevated_powershell(f"Remove-Item -LiteralPath {q(path)} -Force {rec}")
                return ToolResult(success=ok, output=True if ok else None, error=None if ok else (err or "Elevated rmdir failed."))
            if operation in {"move_file", "copy_file"}:
                dest = params.get("dest")
                if not dest:
                    return ToolResult(success=False, output=None, error="Destination path 'dest' is required.")
                verb = "Move-Item" if operation == "move_file" else "Copy-Item"
                ok, _out, err, _code = await run_elevated_powershell(f"{verb} -LiteralPath {q(path)} -Destination {q(dest)} -Force")
                return ToolResult(success=ok, output=True if ok else None, error=None if ok else (err or f"Elevated {operation} failed."))
            if operation == "read_file":
                ok, out, err, _code = await run_elevated_powershell(f"[System.IO.File]::ReadAllText({q(path)}, [System.Text.Encoding]::UTF8)")
                return ToolResult(success=ok, output=out if ok else None, error=None if ok else (err or "Elevated read failed."))
            return ToolResult(success=False, output=None, error=f"Elevated mode is not supported for operation: {operation}")
        finally:
            if payload_file is not None:
                try:
                    payload_file.unlink(missing_ok=True)
                except Exception:
                    pass

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        raw_operation = params.get("operation")
        path_str = params.get("path")
        operation = raw_operation
        was_generic_create = False
        if isinstance(operation, str):
            if operation.casefold() == "create":
                was_generic_create = True
                operation = self._resolve_create_operation(params, path_str)
            else:
                operation = {
                    "list": "list_directory",
                    "ls": "list_directory",
                    "read": "read_file",
                    "write": "write_file",
                    "mkdir": "create_directory",
                    "create_folder": "create_directory",
                    "make_directory": "create_directory",
                    "exists": "file_exists",
                    "check_exists": "file_exists",
                    "stat": "get_file_info",
                }.get(operation.casefold(), operation)

        if not isinstance(path_str, str) or not path_str.strip():
            return ToolResult(success=False, output=None, error="A valid non-empty 'path' parameter is required.")
        path = Path(path_str.strip())

        if self._is_path_protected(path):
            return ToolResult(success=False, output=None, error="Access to protected path denied without CRITICAL permission.")

        if isinstance(operation, str) and operation in {"move_file", "copy_file"}:
            dest_str = params.get("dest")
            if not isinstance(dest_str, str) or not dest_str.strip():
                return ToolResult(success=False, output=None, error="Destination path 'dest' is required.")
            dest = Path(dest_str.strip())
            if self._is_path_protected(dest):
                return ToolResult(
                    success=False,
                    output=None,
                    error="Destination is a protected path; access denied without CRITICAL permission.",
                )

        if params.get("elevated") is True and not is_process_elevated():
            return await self._execute_elevated(str(operation), path, params)

        try:
            if operation == "read_file":
                if path.is_dir():
                    return ToolResult(
                        success=False,
                        output=None,
                        error=f"La ruta '{path}' es una carpeta, no un archivo. Usa 'list_directory' para ver su contenido.",
                    )
                try:
                    with open(path, 'r', encoding='utf-8') as f:
                        return ToolResult(success=True, output=f.read())
                except UnicodeDecodeError:
                    # Binary files are valid filesystem targets; do not turn a
                    # representation mismatch into a failed tool call.
                    data = path.read_bytes()
                    return ToolResult(
                        success=True,
                        output={
                            "binary": True,
                            "size_bytes": len(data),
                            "message": "Binary file; UTF-8 text preview unavailable.",
                        },
                    )
            elif operation == "write_file":
                if path.exists() and path.is_dir():
                    return ToolResult(
                        success=False,
                        output=None,
                        error=f"La ruta '{path}' ya existe como una carpeta, no se puede escribir como archivo.",
                    )
                has_content, content_text = self._extract_content(params)
                if not has_content and not was_generic_create:
                    return ToolResult(
                        success=False,
                        output=None,
                        error="Missing 'content' for write_file. Provide 'content' (use content='' to intentionally create an empty file).",
                    )
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(content_text)
                byte_count = len(content_text.encode('utf-8'))
                result_output: Dict[str, Any] = {
                    "written": True,
                    "path": str(path),
                    "bytes": byte_count,
                }
                if not has_content:
                    result_output["warning"] = "File created empty because no 'content' was provided."
                return ToolResult(success=True, output=result_output)
            elif operation == "append_file":
                if path.exists() and path.is_dir():
                    return ToolResult(
                        success=False,
                        output=None,
                        error=f"La ruta '{path}' es una carpeta, no un archivo.",
                    )
                has_content, content_text = self._extract_content(params)
                if not has_content:
                    return ToolResult(
                        success=False,
                        output=None,
                        error="Missing 'content' for append_file.",
                    )
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, 'a', encoding='utf-8') as f:
                    f.write(content_text)
                return ToolResult(
                    success=True,
                    output={
                        "written": True,
                        "path": str(path),
                        "bytes": len(content_text.encode('utf-8')),
                    },
                )
            elif operation == "delete_file":
                os.remove(path)
                return ToolResult(success=True, output=True)
            elif operation == "create_directory":
                if path.exists() and path.is_file():
                    return ToolResult(
                        success=False,
                        output=None,
                        error=f"La ruta '{path}' ya existe como un archivo, no como carpeta.",
                    )
                path.mkdir(parents=True, exist_ok=True)
                return ToolResult(success=True, output={"created_directory": True, "path": str(path)})
            elif operation == "delete_directory":
                if params.get("recursive", False):
                    shutil.rmtree(path)
                else:
                    path.rmdir()
                return ToolResult(success=True, output=True)
            elif operation == "list_directory":
                items = [{"name": p.name, "is_dir": p.is_dir()} for p in path.iterdir()]
                return ToolResult(success=True, output=items)
            elif operation == "move_file":
                shutil.move(str(path), params.get("dest"))
                return ToolResult(success=True, output=True)
            elif operation == "copy_file":
                shutil.copy2(str(path), params.get("dest"))
                return ToolResult(success=True, output=True)
            elif operation == "file_exists":
                return ToolResult(success=True, output=path.exists())
            elif operation == "get_file_info":
                stat = path.stat()
                return ToolResult(success=True, output={"size": stat.st_size, "is_dir": path.is_dir()})
            elif operation == "search_files":
                directory, pattern = path, params.get("pattern", "*")
                recursive = params.get("recursive", True)
                files = list(directory.rglob(pattern)) if recursive else list(directory.glob(pattern))
                return ToolResult(success=True, output=[str(f) for f in files])
            return ToolResult(success=False, output=None, error=f"Unknown operation: {operation}")
        except PermissionError as e:
            return ToolResult(
                success=False,
                output=None,
                error=describe_windows_permission_error(path, str(operation), e),
            )
        except Exception as e:
            return ToolResult(success=False, output=None, error=str(e))
