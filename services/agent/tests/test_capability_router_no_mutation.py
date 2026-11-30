from services.agent.core.capability_router import select_v2_candidates
from services.agent.core.tool_registry import ToolRegistry
from services.agent.tools.base_tool import BaseTool, ToolResult


class _Tool(BaseTool):
    def __init__(self, name, description):
        self._name = name
        self._description = description

    @property
    def name(self):
        return self._name

    @property
    def description(self):
        return self._description

    @property
    def permission_level(self):
        return "READ_ONLY"

    @property
    def requires_confirmation(self):
        return False

    def validate_params(self, params):
        return True

    def get_schema(self):
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {"type": "object"},
        }

    async def execute(self, params):
        return ToolResult(success=True, output={})


def test_select_v2_candidates_does_not_mutate_caller_sticky_set():
    sticky = {"orchestration"}

    selected, families, confidence = select_v2_candidates(
        [], {}, "abre https://example.com", sticky_families=sticky
    )

    assert sticky == {"orchestration"}
    assert {"browser", "research"} <= families
    assert confidence == 1.0
    assert selected == []


def test_tool_registry_persists_returned_families_without_relying_on_side_effect():
    registry = ToolRegistry()
    registry.register_tool(_Tool("background_search", "lightweight web search"))

    registry.get_tool_schemas(
        "abre https://example.com",
        routing_mode="v2",
        sticky_key="task-no-mutation",
    )

    # Persisted explicitly by the registry, not by mutating the argument.
    assert {"browser", "research"} <= registry._v2_sticky_families[
        "task-no-mutation"
    ]
