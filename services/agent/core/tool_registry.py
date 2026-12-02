import logging
from collections import Counter
from typing import Dict, List, Optional

try:
    from services.agent.tools.base_tool import BaseTool
except ImportError:  # Frozen and standalone entry points use a different package root.
    from tools.base_tool import BaseTool

try:
    from services.agent.core.tool_discovery import discover_native_tools
    from services.agent.core.tool_registry_selection import (
        _tool_terms,
        normalize_tool_schema,
        select_tool_candidates,
    )
    from services.agent.core.capability_router import select_v2_candidates
except ImportError:
    from core.tool_discovery import discover_native_tools
    from core.tool_registry_selection import (
        _tool_terms,
        normalize_tool_schema,
        select_tool_candidates,
    )
    from core.capability_router import select_v2_candidates

logger = logging.getLogger(__name__)


class ToolRegistry:
    """Store tools, resolve their sources, and expose model-ready tool schemas."""

    def __init__(self):
        """Create an empty registry with a parallel source index."""
        self._tools: Dict[str, 'BaseTool'] = {}
        self._tool_sources: Dict[str, str] = {}
        self._v2_sticky_families: Dict[str, set[str]] = {}
        self._schema_cache: Dict[tuple[str, int], dict] = {}
        self._routing_metrics = Counter()
        self.shadow_enabled = False

    def register_tool(self, tool: 'BaseTool', source: str = "native"):
        """Register or replace a tool and associate it with its origin."""
        self._tools[tool.name] = tool
        self._tool_sources[tool.name] = source
        self._schema_cache = {
            key: value for key, value in self._schema_cache.items() if key[0] != tool.name
        }

    def get_tool(self, name: str) -> Optional['BaseTool']:
        """Return one registered tool by name, or ``None`` when it is absent."""
        return self._tools.get(name)

    def unregister_tool(self, name: str) -> None:
        """Remove a tool and its source metadata when it exists."""
        self._tools.pop(name, None)
        self._tool_sources.pop(name, None)
        self._schema_cache = {
            key: value for key, value in self._schema_cache.items() if key[0] != name
        }

    def get_all_tools(self) -> List['BaseTool']:
        """Return the registered tools in insertion order."""
        return list(self._tools.values())

    def get_tools_by_source(self, source: str) -> List['BaseTool']:
        """Return tools registered under the requested source identifier."""
        return [
            tool
            for name, tool in self._tools.items()
            if self._tool_sources.get(name) == source
        ]

    def get_tools_for_capability(self, capability: str) -> List['BaseTool']:
        """Find tools whose name or description mentions a capability."""
        return [t for t in self._tools.values() if capability.lower() in t.description.lower() or capability.lower() in t.name.lower()]

    def get_tool_schemas(
        self,
        query: Optional[str] = None,
        preferred_tool_names: Optional[List[str]] = None,
        max_external_tools: int = 8,
        routing_mode: str = "v1",
        sticky_key: Optional[str] = None,
        has_images: bool = False,
    ) -> List[dict]:
        """Return model-ready schemas using the selected routing engine."""
        if routing_mode == "v2":
            self._routing_metrics["v2_requests"] += 1
            key = sticky_key or "__default__"
            sticky = self._v2_sticky_families.setdefault(key, set())
            shadow_candidates = None
            if self.shadow_enabled:
                shadow_candidates = select_tool_candidates(
                    list(self._tools.items()),
                    self._tool_sources,
                    query,
                    preferred_tool_names,
                    max_external_tools,
                )
            candidates, families, confidence = select_v2_candidates(
                list(self._tools.items()),
                self._tool_sources,
                query,
                preferred_tool_names,
                sticky,
                max_external_tools=max_external_tools,
                has_images=has_images,
            )
            # select_v2_candidates does not mutate the caller's set; persist
            # detected families here so they remain sticky across turns.
            if confidence >= 0.5:
                sticky.update(families)
            self._routing_metrics["v2_tools_selected"] += len(candidates)
            if shadow_candidates is not None:
                v2_names = {name for name, _tool in candidates}
                shadow_names = {name for name, _tool in shadow_candidates}
                self._routing_metrics["shadow_v1_tools"] += len(shadow_names)
                self._routing_metrics["shadow_v2_missed_tools"] += len(shadow_names - v2_names)
        else:
            self._routing_metrics["v1_requests"] += 1
            candidates = select_tool_candidates(
                list(self._tools.items()),
                self._tool_sources,
                query,
                preferred_tool_names,
                max_external_tools,
            )
        schemas = []
        for name, tool in candidates:
            cache_key = (name, id(tool))
            schema = self._schema_cache.get(cache_key)
            if schema is None:
                schema = normalize_tool_schema(tool)
                self._schema_cache[cache_key] = schema
                self._routing_metrics["schema_cache_misses"] += 1
            else:
                self._routing_metrics["schema_cache_hits"] += 1
            schemas.append(schema)
        return schemas

    def clear_v2_sticky(self, sticky_key: Optional[str] = None) -> None:
        """Forget V2 families at task boundaries without affecting V1."""
        if sticky_key is None:
            self._v2_sticky_families.clear()
        else:
            self._v2_sticky_families.pop(sticky_key, None)

    def add_v2_family(self, sticky_key: Optional[str], family: str) -> None:
        """Extend the current V2 task snapshot after request_capability."""
        if not sticky_key or not isinstance(family, str):
            return
        self._v2_sticky_families.setdefault(sticky_key, set()).add(family)

    def get_routing_metrics(self) -> dict[str, int]:
        """Return a copy suitable for diagnostics without exposing counters."""
        return dict(self._routing_metrics)

    def configure_routing(self, settings: dict | None) -> None:
        if isinstance(settings, dict) and isinstance(settings.get("tool_routing_shadow_enabled"), bool):
            self.shadow_enabled = settings["tool_routing_shadow_enabled"]

    def auto_discover(self, tools_dir: str):
        """Discover constructible tool classes under the configured tools folder."""
        discover_native_tools(self, tools_dir)
