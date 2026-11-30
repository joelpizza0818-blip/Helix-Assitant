import re

MCP_URL_UNSUPPORTED_ERROR = (
    "URL-based MCP servers are not supported; configure a local stdio launch command."
)
_MCP_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")


def _desired_mcp_servers(server_configs: list[dict]) -> dict[str, dict]:
    """Normalize enabled stdio servers into launch configurations.

    Returning a dict (instead of just the command string) lets activated
    drafts carry their script arguments, working directory and environment
    without fragile shell quoting.
    """

    desired: dict[str, dict] = {}
    for config in server_configs or []:
        if not isinstance(config, dict):
            continue
        if "url" in config or "server_url" in config:
            continue
        if config.get("enabled", True) is not True:
            continue
        name = config.get("name")
        command = config.get("command")
        if (
            not isinstance(name, str)
            or _MCP_NAME.fullmatch(name) is None
            or not isinstance(command, str)
            or not command.strip()
        ):
            continue

        raw_args = config.get("args", [])
        args = (
            [str(item) for item in raw_args]
            if isinstance(raw_args, list)
            and all(isinstance(item, (str, int, float)) for item in raw_args)
            else []
        )
        cwd = config.get("cwd")
        if not isinstance(cwd, str) or not cwd.strip():
            cwd = None
        raw_env = config.get("env", {})
        env = (
            {str(key): str(value) for key, value in raw_env.items()}
            if isinstance(raw_env, dict)
            else {}
        )
        desired[name] = {
            "command": command.strip(),
            "args": args,
            "cwd": cwd,
            "env": env,
        }
    return desired


def _mcp_server_statuses(
    server_configs: list[dict],
    active_servers: dict[str, str],
    connecting_servers: set[str],
    server_errors: dict[str, str],
    tools_cache: dict[str, list],
) -> list[dict]:
    statuses = []
    for config in server_configs:
        if not isinstance(config, dict):
            continue
        name = config.get("name")
        if not isinstance(name, str):
            continue

        unsupported_url = "url" in config or "server_url" in config
        enabled = config.get("enabled", True) is True
        if unsupported_url:
            status = "unsupported"
            error = MCP_URL_UNSUPPORTED_ERROR
        elif not enabled:
            status = "disabled"
            error = None
        elif name in connecting_servers:
            status = "connecting"
            error = None
        elif name in active_servers:
            status = "connected"
            error = None
        elif name in server_errors:
            status = "error"
            error = server_errors[name]
        else:
            status = "pending"
            error = None

        item = {
            "name": name,
            "enabled": enabled,
            "status": status,
            "tool_count": len(tools_cache.get(name, [])),
            "error": error,
        }
        if not unsupported_url and isinstance(config.get("command"), str):
            item["command"] = config["command"]
        if isinstance(config.get("origin"), str):
            item["origin"] = config["origin"]
        statuses.append(item)
    return statuses
