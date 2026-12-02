"""Session-scoped tool approvals.

The old confirmation gate was stateless: approving an action once did not
affect the next call, so a single task could ask the user dozens of times.
This store remembers approvals for the lifetime of one conversation/task and
supports wildcard grants (used by ``ALLOW_ALL`` after the one-time personal
browser approval).

Grants are intentionally in-memory: restarting HELIX starts a fresh session.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Set, Tuple
from urllib.parse import urlsplit


@dataclass(frozen=True)
class ApprovalKey:
    session_id: str
    tool: str = "*"
    action: str = "*"
    domain: str = "*"

    def as_tuple(self) -> Tuple[str, str, str, str]:
        return self.session_id, self.tool, self.action, self.domain


@dataclass(frozen=True)
class Grant:
    key: ApprovalKey
    level_rank: int


class SessionApprovalStore:
    """Remember which tool actions were already approved in a session."""

    def __init__(self) -> None:
        self._grants: Dict[str, Set[Tuple[str, str, str, str]]] = {}
        self._ranks: Dict[Tuple[str, str, str, str], int] = {}

    def grant(self, key: ApprovalKey, level_rank: int = 0) -> None:
        bucket = self._grants.setdefault(key.session_id, set())
        bucket.add(key.as_tuple())
        previous = self._ranks.get(key.as_tuple())
        if previous is None or level_rank > previous:
            self._ranks[key.as_tuple()] = level_rank

    def is_granted(self, key: ApprovalKey, level_rank: int = 0) -> bool:
        for granted in self._grants.get(key.session_id, set()):
            granted_session, granted_tool, granted_action, granted_domain = granted
            if granted_session != key.session_id:
                continue
            if granted_tool not in {"*", key.tool}:
                continue
            if granted_action not in {"*", key.action}:
                continue
            if granted_domain not in {"*", key.domain}:
                continue
            if self._ranks.get(granted, 0) >= level_rank:
                return True
        return False

    def clear_session(self, session_id: str) -> None:
        for granted in self._grants.pop(session_id, set()):
            self._ranks.pop(granted, None)

    def clear_all(self) -> None:
        self._grants.clear()
        self._ranks.clear()


def _hostname(url: object) -> str:
    if not isinstance(url, str) or not url:
        return ""
    try:
        return (urlsplit(url).hostname or "").casefold()
    except ValueError:
        return ""


_SHELL_TOOLS = {"shell_tool", "cmd_tool", "powershell_tool", "script_runner_tool"}


def approval_scope(tool_name: str, arguments: dict | None) -> Tuple[str, str]:
    """Return the ``(action, domain)`` scope used as an approval key."""

    arguments = arguments or {}
    action = str(arguments.get("action") or "*")
    domain = ""
    if tool_name in _SHELL_TOOLS:
        # Approving one shell command must not silently approve a different
        # command in the same session.
        command = arguments.get("command") or arguments.get("cmd") or ""
        if isinstance(command, str) and command.strip():
            return f"shell:{command.strip()[:120]}", "*"
    if tool_name == "browser_control":
        domain = _hostname(arguments.get("url"))
        if action in {"open_session", "create_own_tab"} and not domain:
            domain = "*"
    return action, domain or "*"


def approval_key(session_id: str | None, tool_name: str, arguments: dict | None) -> ApprovalKey:
    """Build the approval key for one tool call."""

    session = session_id or "default-session"
    action, domain = approval_scope(tool_name, arguments)
    return ApprovalKey(session_id=session, tool=tool_name, action=action, domain=domain)


def wildcard_key(session_id: str | None) -> ApprovalKey:
    """One grant that suppresses every further prompt in the session."""

    return ApprovalKey(session_id=session_id or "default-session")
