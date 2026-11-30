from pathlib import Path

from services.agent.core.agent_manager import AgentManager
from services.agent.core.agent_profiles import AgentProfileStore
from services.agent.core.event_bus import EventBus


def _manager(store: AgentProfileStore) -> AgentManager:
    return AgentManager(
        react_loop=None,
        context_manager=None,
        event_bus=EventBus(),
        role_config=None,
        tool_registry=None,
        profile_store=store,
    )


def test_create_profile_forwards_tools_budget_and_memory(tmp_path: Path):
    store = AgentProfileStore(tmp_path / "profiles.json")
    manager = _manager(store)

    created = manager.create_profile(
        name="Profile Loader",
        role="analysis",
        description="Checks forwarded profile settings.",
        capabilities=["analysis"],
        color="#123abc",
        instructions="Be precise.",
        allowed_tools=["read_active_browser_page"],
        max_iterations=4,
        memory_enabled=False,
        created_by="user",
    )

    stored = store.get("profile-loader")
    assert stored is not None
    for profile in (created, stored.public_dict()):
        assert profile["allowed_tools"] == ["read_active_browser_page"]
        assert profile["max_iterations"] == 4
        assert profile["memory_enabled"] is False


def test_update_profile_forwards_and_preserves_tools_budget_and_memory(tmp_path: Path):
    store = AgentProfileStore(tmp_path / "profiles.json")
    manager = _manager(store)
    manager.create_profile(
        name="Profile Loader",
        role="analysis",
        description="Checks forwarded profile settings.",
        capabilities=["analysis"],
        color="#123abc",
        instructions="Be precise.",
        allowed_tools=["read_active_browser_page"],
        max_iterations=4,
        memory_enabled=False,
    )

    def update(**settings):
        return manager.update_profile(
            "profile-loader",
            name="Profile Loader",
            role="analysis",
            description="Checks forwarded profile settings.",
            capabilities=["analysis"],
            color="#123abc",
            instructions="Be precise.",
            **settings,
        )

    updated = update(
        allowed_tools=["read_file"],
        max_iterations=7,
        memory_enabled=True,
    )
    assert updated["allowed_tools"] == ["read_file"]
    assert updated["max_iterations"] == 7
    assert updated["memory_enabled"] is True

    preserved = update(allowed_tools=None, max_iterations=None, memory_enabled=None)
    stored = store.get("profile-loader")
    assert stored is not None
    for profile in (preserved, stored.public_dict()):
        assert profile["allowed_tools"] == ["read_file"]
        assert profile["max_iterations"] == 7
        assert profile["memory_enabled"] is True
