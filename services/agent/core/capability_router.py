"""Fast, provider-independent capability routing for the V2 tool engine.

V2 uses structural signals, explicit tool capability metadata, CORE_TOOLS, and
sticky families (extended via ``request_capability``) without lexical term
similarity on native tools. Term-based ranking is used only to cap external
(MCP/plugin/hook) tools when external capabilities are requested.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

try:
    from services.agent.core.tool_registry_selection import _tool_terms
except ImportError:
    from core.tool_registry_selection import _tool_terms

CORE_TOOLS = {
    "answer_user_question",
    "ask_user_question",
    "background_search",
    "context_retrieve",
    "delegate_task",
    "manage_memory",
    "request_capability",
}

_EXTERNAL_TOOL_SOURCES = {"mcp", "plugin", "hook"}

# Herramienta unificada del escritorio. Mientras esté registrada, los
# simuladores de entrada heredados dejan de ofrecerse automáticamente: exponer
# ``computer.runtime`` junto a ``mouse_tool``/``keyboard.*``/``computer.click_*``
# daba dos vocabularios incompatibles (``click`` vs ``left_click``) y el modelo
# elegía el heredado. Siguen registrados y accesibles por nombre explícito.
_UNIFIED_DESKTOP_TOOL = "computer.runtime"
_LEGACY_DESKTOP_INPUT_TOOLS = frozenset(
    {
        "mouse_tool",
        "keyboard.press_key",
        "keyboard.hotkey",
        "computer.click_named_control",
        "computer.click_text",
        "computer.click_at",
        "computer.type_in_field",
    }
)

_TOOL_FAMILY_MAP: dict[str, set[str]] = {
    "browser_control": {"browser", "research"},
    "read_active_browser_page": {"browser", "research"},
    "background_search": {"research"},
    "context_retrieve": {"memory"},
    "manage_memory": {"memory"},
    "delegate_task": {"orchestration"},
    "message_subagent": {"orchestration"},
    "manage_subagents": {"orchestration"},
    "promote_subagent": {"orchestration"},
    "agent_group": {"orchestration"},
    "opencode_delegate": {"orchestration"},
    "report_own_task_status": {"orchestration"},
    "filesystem_tool": {"filesystem"},
    "indexed_file_search": {"filesystem"},
    "shell_tool": {"coding"},
    "cmd_tool": {"coding"},
    "powershell_tool": {"coding"},
    "script_runner_tool": {"coding"},
    "draft_mcp_server": {"coding"},
    "screen_observation": {"vision"},
    "screenshot_tool": {"vision"},
    "keyboard.press_key": {"windows", "vision"},
    "keyboard.hotkey": {"windows", "vision"},
    "mouse_tool": {"windows", "vision"},
    "system_diagnostics": {"windows"},
    "system_diagnostics.get_runtime_info": {"windows"},
}

_CODE_RE = re.compile(
    r"```"
    r"|\b(?:traceback|exception|stack\s+trace|"
    r"(?:Syntax|Type|Attribute|Import|Key|Value|Runtime|Assertion|ModuleNotFound)Error|"
    r"pytest|uvicorn|git\s+(?:diff|status|log|commit)|"
    r"(?:npm|pnpm|pip|python|cargo)\s+(?:test|run|install|build))\b",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://|www\.", re.IGNORECASE)
_EXPLICIT_BROWSER_CONTROL_RE = re.compile(
    r"\b(?:"
    r"browser_control"
    r"|read_active_browser_page"
    r"|control\s+de(?:l)?\s+navegador"
    r"|browser\s+control"
    r"|(?:use|uses|utili[sz]e|usa|usar|utiliza|utilice|abre|open)\s+"
    r"(?:(?:the|el|la|mi)\s+)?(?:browser|navegador)"
    r"|(?:p[aá]gina\s+actual|pesta[ñn]a\s+(?:actual|activa)|active\s+tab|current\s+page)"
    r")\b",
    re.IGNORECASE,
)
_PATH_RE = re.compile(
    r"(?:[A-Za-z]:[\\/]|\\\\|\./|\.\\|~/|file:///|/Users/|/home/"
    r"|(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8}\b)"
)
_ATTACHMENT_FILE_RE = re.compile(
    r"(?:^|\n)(?:File\s+\S+\s+\([^)]+\):|The user attached these readable files\b)",
    re.IGNORECASE,
)
_ATTACHMENT_IMAGE_RE = re.compile(r"(?:^|\n)Attached image:\s+", re.IGNORECASE)
_EXPLICIT_MCP_RE = re.compile(r"\bmcp\b", re.IGNORECASE)


def detect_capability_families(
    query: str,
    *,
    has_images: bool = False,
) -> tuple[set[str], float]:
    """Return candidate families from structural signals only (no term similarity)."""
    families: set[str] = set()
    confidence = 0.0

    if _URL_RE.search(query) or _EXPLICIT_BROWSER_CONTROL_RE.search(query):
        families.add("browser")
        confidence = max(confidence, 1.0)
    if _PATH_RE.search(query) or _ATTACHMENT_FILE_RE.search(query):
        families.add("filesystem")
        confidence = max(confidence, 0.9)
    if _CODE_RE.search(query):
        families.add("coding")
        families.add("filesystem")
        confidence = max(confidence, 0.95)
    if has_images or _ATTACHMENT_IMAGE_RE.search(query):
        families.add("vision")
        confidence = max(confidence, 0.9)
    if _EXPLICIT_MCP_RE.search(query):
        families.add("mcp")
        confidence = max(confidence, 0.85)

    # Browser is a refinement of research, not a replacement for it.
    if "browser" in families:
        families.add("research")
    return families, confidence


def _tool_families(name: str, tool: Any, source: str | None = None) -> set[str]:
    families: set[str] = set()
    if name in _TOOL_FAMILY_MAP:
        families.update(_TOOL_FAMILY_MAP[name])
    if name.startswith("computer.") or name.startswith("computer_"):
        families.update({"windows", "vision"})
    if name.startswith("keyboard.") or name.startswith("mouse.") or name.startswith("mouse_"):
        families.update({"windows", "vision"})
    if name.startswith("system_diagnostics."):
        families.add("windows")
    if source in _EXTERNAL_TOOL_SOURCES:
        families.add("mcp")
    explicit_family = getattr(tool, "capability_family", None)
    if isinstance(explicit_family, str) and explicit_family:
        families.add(explicit_family)
    required_capability = getattr(tool, "required_capability", None)
    if isinstance(required_capability, str) and required_capability:
        families.add(required_capability)
    if name in CORE_TOOLS:
        families.add("core")
    return families


def select_v2_candidates(
    candidate_tools: Sequence[tuple[str, Any]],
    tool_sources: Mapping[str, str],
    query: str | None,
    preferred_tool_names: Sequence[str] | None = None,
    sticky_families: set[str] | None = None,
    max_external_tools: int = 8,
    has_images: bool = False,
) -> tuple[list[tuple[str, Any]], set[str], float]:
    """Select a stable, small V2 set while keeping a safe fail-open path."""
    if not isinstance(query, str):
        return list(candidate_tools), set(), 0.0
    families, confidence = detect_capability_families(query, has_images=has_images)
    sticky = set(sticky_families) if sticky_families is not None else set()
    if confidence >= 0.5:
        sticky.update(families)
    selected_families = set(sticky)

    # Low-confidence requests retain the core plus local read/search tools; a
    # clear signal adds only the relevant families. This is intentionally
    # fail-open for ambiguous requests rather than silently hiding tools.
    if confidence < 0.5 and not selected_families:
        selected_families.update({"filesystem", "research"})
    selected_native: list[tuple[str, Any]] = []
    eligible_external: list[tuple[str, Any]] = []
    preferred = set(preferred_tool_names or ())
    hide_legacy_desktop_input = any(
        name == _UNIFIED_DESKTOP_TOOL for name, _tool in candidate_tools
    )

    for name, tool in candidate_tools:
        source = tool_sources.get(name)
        families_for_tool = _tool_families(name, tool, source=source)
        # Browser tools are a deeper research tier and must not leak into a
        # lightweight research turn merely because both share the family.
        requires_browser = name in {"browser_control", "read_active_browser_page"}
        is_preferred = name in preferred
        if (
            hide_legacy_desktop_input
            and not is_preferred
            and name in _LEGACY_DESKTOP_INPUT_TOOLS
        ):
            continue
        eligible = (
            is_preferred
            or "core" in families_for_tool
            or ("browser" in selected_families if requires_browser else bool(families_for_tool & selected_families))
        )
        if not eligible:
            continue
        if source in _EXTERNAL_TOOL_SOURCES:
            eligible_external.append((name, tool))
        else:
            selected_native.append((name, tool))

    # Cap external tools using V1 term relevance while always keeping preferred ones.
    if eligible_external:
        preferred_external = [
            (name, tool) for name, tool in eligible_external if name in preferred
        ]
        other_external = [
            (name, tool) for name, tool in eligible_external if name not in preferred
        ]
        if max_external_tools > 0 and len(other_external) > max_external_tools:
            query_terms = _tool_terms(query)
            ranked = []
            for name, tool in other_external:
                desc = getattr(tool, "description", "") or ""
                score = len(query_terms & _tool_terms(f"{name} {desc}"))
                ranked.append((score, name, tool))
            ranked.sort(key=lambda item: (-item[0], item[1]))
            other_external = [(name, tool) for _score, name, tool in ranked[:max_external_tools]]
        elif max_external_tools <= 0:
            other_external = []
        selected = selected_native + preferred_external + other_external
    else:
        selected = selected_native

    return selected, selected_families, confidence
