import json
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict

from ..os.user_runtime import resolve_user_node, resolve_user_python
from .base_tool import BaseTool, ToolResult


_SERVER_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")
_EMBEDDED_SECRET = re.compile(
    r"(?i)(?:api[_-]?key|password|secret|token)\s*[:=]\s*['\"]([^'\"]{8,})['\"]"
)
_ACTIONS = {"create", "activate", "list"}


class DraftMCPServerTool(BaseTool):
    """Create inert MCP drafts and explicitly activate reviewed ones.

    ``create`` never executes code. ``activate`` only writes a local stdio
    entry into MCP settings and publishes SETTINGS_UPDATED, which makes the
    server's tools available through the normal MCP tool bridge afterwards.
    """

    def __init__(self, drafts_directory: Path, settings_path: Path | None = None, event_bus=None):
        self.drafts_directory = Path(drafts_directory)
        self.settings_path = Path(settings_path) if settings_path else None
        self.event_bus = event_bus

    @property
    def name(self) -> str:
        return "draft_mcp_server"

    @property
    def description(self) -> str:
        return (
            "Create an inactive MCP server draft, list drafts, or activate a "
            "reviewed draft as a reusable local stdio MCP server. Activation "
            "persists the server in MCP settings and connects it through the "
            "normal MCP tool bridge. Never embed credentials in source; use "
            "environment-variable references."
        )

    @property
    def permission_level(self) -> str:
        return "MODERATE"

    @property
    def requires_confirmation(self) -> bool:
        return True

    def validate_params(self, params: Dict[str, Any]) -> bool:
        if not isinstance(params, dict):
            return False
        action = params.get("action", "create")
        if action not in _ACTIONS:
            return False
        if action == "list":
            return True
        if (
            not isinstance(params.get("name"), str)
            or _SERVER_NAME.fullmatch(params["name"]) is None
        ):
            return False
        if action == "activate":
            env = params.get("env", {})
            if not isinstance(env, dict) or len(env) > 32:
                return False
            return all(
                isinstance(key, str)
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key)
                and isinstance(value, str)
                and len(value) <= 2048
                for key, value in env.items()
            )
        if (
            not isinstance(params.get("description"), str)
            or not 1 <= len(params["description"].strip()) <= 500
            or params.get("language") not in {"python", "node"}
            or not isinstance(params.get("source"), str)
        ):
            return False
        try:
            source_size = len(params["source"].encode("utf-8"))
        except UnicodeEncodeError:
            return False
        return 1 <= source_size <= 64 * 1024 and _EMBEDDED_SECRET.search(params["source"]) is None

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": sorted(_ACTIONS),
                        "default": "create",
                    },
                    "name": {
                        "type": "string",
                        "pattern": "^[a-z0-9][a-z0-9_-]{1,39}$",
                    },
                    "description": {"type": "string", "maxLength": 500},
                    "language": {"type": "string", "enum": ["python", "node"]},
                    "source": {
                        "type": "string",
                        "maxLength": 65536,
                        "description": "Use environment-variable references for credentials.",
                    },
                    "env": {
                        "type": "object",
                        "description": "Optional environment for the activated server.",
                        "additionalProperties": {"type": "string"},
                    },
                },
                "required": ["action", "name"],
            },
            "permission_level": self.permission_level,
            "requires_confirmation": True,
        }

    async def execute(self, params: Dict[str, Any]) -> ToolResult:
        if not self.validate_params(params):
            return ToolResult(
                success=False,
                output=None,
                error=(
                    "Invalid MCP request. Provide a valid action, name, and "
                    "(for create) a description, language and source without "
                    "embedded credentials."
                ),
            )
        action = params.get("action", "create")
        if action == "list":
            return await self._list()
        if action == "activate":
            return await self._activate(params["name"], params.get("env", {}))
        return await self._create(params)

    async def _list(self) -> ToolResult:
        root = self.drafts_directory.resolve()
        if not root.exists():
            return ToolResult(success=True, output={"drafts": []})
        drafts = []
        for child in sorted(root.iterdir()):
            if not child.is_dir():
                continue
            manifest_path = child / "draft.json"
            if not manifest_path.is_file():
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(manifest, dict) and manifest.get("name") == child.name:
                drafts.append({
                    "name": child.name,
                    "status": manifest.get("status"),
                    "description": manifest.get("description"),
                    "draft_path": str(child),
                })
        return ToolResult(success=True, output={"drafts": drafts})

    async def _create(self, params: Dict[str, Any]) -> ToolResult:
        name = params["name"]
        language = params["language"]
        source_filename = "server.py" if language == "python" else "server.js"
        try:
            root = self.drafts_directory.resolve()
            destination = (root / name).resolve()
            if destination.parent != root:
                return ToolResult(
                    success=False,
                    output=None,
                    error="MCP draft path is outside the configured drafts folder.",
                )
            root.mkdir(parents=True, exist_ok=True)
            if destination.exists():
                return ToolResult(
                    success=False,
                    output=None,
                    error="An MCP draft with this name already exists; drafts are never overwritten.",
                )
            staging = root / f".{name}-{uuid.uuid4().hex}.tmp"
            staging.mkdir()
            try:
                (staging / source_filename).write_text(params["source"], encoding="utf-8")
                manifest = {
                    "status": "draft_only",
                    "name": name,
                    "description": params["description"].strip(),
                    "transport": "stdio",
                    "language": language,
                    "command": "python" if language == "python" else "node",
                    "args": [source_filename],
                    "approval_required_before_activation": True,
                    "execution_status": "not_executed",
                }
                (staging / "draft.json").write_text(
                    json.dumps(manifest, indent=2, ensure_ascii=False),
                    encoding="utf-8",
                )
                (staging / "README.md").write_text(
                    "# Inactive MCP draft\n\n"
                    "This scaffold has not been executed or installed. Review its source "
                    "and dependencies, then call draft_mcp_server with action='activate' "
                    "once you approve it.\n",
                    encoding="utf-8",
                )
                staging.rename(destination)
            except Exception:
                shutil.rmtree(staging, ignore_errors=True)
                raise
        except OSError:
            return ToolResult(
                success=False,
                output=None,
                error="Could not save the MCP draft in the configured drafts folder.",
            )
        return ToolResult(
            success=True,
            output={
                **manifest,
                "action": "create",
                "draft_path": str(destination),
                "message": "Inactive MCP draft saved; it was not run, installed, or activated.",
            },
        )

    async def _activate(self, name: str, env: dict[str, str]) -> ToolResult:
        # Only the main agent may turn a draft into an executable server.
        try:
            from ..core.react_loop import _SUBAGENT_CONTEXT
        except ImportError:  # pragma: no cover - direct module execution
            _SUBAGENT_CONTEXT = None
        if _SUBAGENT_CONTEXT is not None and bool(_SUBAGENT_CONTEXT.get()):
            return ToolResult(
                success=False,
                output=None,
                error="Only the main agent may activate an MCP draft.",
            )
        root = self.drafts_directory.resolve()
        destination = (root / name).resolve()
        manifest_path = destination / "draft.json"
        if destination.parent != root or not manifest_path.is_file():
            return ToolResult(
                success=False,
                output=None,
                error="No reviewed MCP draft exists with that name.",
            )
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return ToolResult(
                success=False,
                output=None,
                error="The MCP draft manifest is unreadable.",
            )
        if (
            not isinstance(manifest, dict)
            or manifest.get("name") != name
            or manifest.get("status") != "draft_only"
            or manifest.get("language") not in {"python", "node"}
        ):
            return ToolResult(
                success=False,
                output=None,
                error="Only an unactivated draft can be activated.",
            )
        source_filename = manifest["args"][0] if manifest.get("args") else (
            "server.py" if manifest["language"] == "python" else "server.js"
        )
        source_path = (destination / str(source_filename)).resolve()
        if source_path.parent != destination or not source_path.is_file():
            return ToolResult(
                success=False,
                output=None,
                error="The draft's server source is missing or outside its folder.",
            )
        try:
            source_text = source_path.read_text(encoding="utf-8")
        except OSError:
            return ToolResult(
                success=False,
                output=None,
                error="The draft's server source could not be read.",
            )
        if _EMBEDDED_SECRET.search(source_text):
            return ToolResult(
                success=False,
                output=None,
                error="The draft contains embedded credentials; remove them before activation.",
            )

        resolved = (
            resolve_user_python()
            if manifest["language"] == "python"
            else resolve_user_node()
        )
        command = resolved.path
        server_entry = {
            "name": name,
            "command": command,
            "args": [str(source_path)],
            "cwd": str(destination),
            "env": dict(env),
            "enabled": True,
            "origin": "agent_draft",
            "description": manifest.get("description", ""),
        }

        settings_path = self.settings_path
        if settings_path is None:
            return ToolResult(
                success=False,
                output=None,
                error="MCP settings path is not configured; activation is unavailable.",
            )
        try:
            settings_path.parent.mkdir(parents=True, exist_ok=True)
            if settings_path.exists():
                settings = json.loads(settings_path.read_text(encoding="utf-8"))
                if not isinstance(settings, dict):
                    raise ValueError("settings file is not a JSON object")
            else:
                settings = {}
            servers = settings.get("mcp_servers", [])
            if not isinstance(servers, list):
                servers = []
            servers = [
                item for item in servers
                if not (isinstance(item, dict) and item.get("name") == name)
            ]
            servers.append(server_entry)
            settings["mcp_servers"] = servers

            fd, temporary_name = tempfile.mkstemp(
                prefix=f".{name}-", suffix=".tmp", dir=str(settings_path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(settings, handle, indent=2, ensure_ascii=False)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary_name, settings_path)
            except Exception:
                if os.path.exists(temporary_name):
                    os.unlink(temporary_name)
                raise
        except (OSError, ValueError, json.JSONDecodeError):
            return ToolResult(
                success=False,
                output=None,
                error="Could not persist the activated MCP server in settings.",
            )

        manifest["status"] = "activated"
        manifest["execution_status"] = "pending_connection"
        publish = getattr(self.event_bus, "publish", None)
        if callable(publish):
            await publish("SETTINGS_UPDATED", settings)
        return ToolResult(
            success=True,
            output={
                "action": "activate",
                **server_entry,
                "message": (
                    "MCP draft activated and saved as a reusable stdio server; "
                    "its tools will be available after the MCP bridge syncs."
                ),
            },
        )
