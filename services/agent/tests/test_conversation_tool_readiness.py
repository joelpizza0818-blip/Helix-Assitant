from services.agent.core.conversation_execution import (
    _stateful_tool_readiness_instruction,
)


def test_stateful_tool_readiness_checks_status_and_recovers_the_session():
    instruction = _stateful_tool_readiness_instruction()

    assert "action='status'" in instruction
    assert "'active' is false" in instruction
    assert "action='start'" in instruction
    assert "action='stop'" in instruction
    for state in ("paused", "cancelled", "failed"):
        assert state in instruction
    assert "re-observe before acting" in instruction


def test_stateful_tool_readiness_keeps_browser_and_permission_guards():
    instruction = _stateful_tool_readiness_instruction()

    assert "'browser_control'" in instruction
    assert "reopen the managed session once" in instruction
    assert "snapshot failure" in instruction
    assert "never bypass approvals or confirmation tokens" in instruction
    assert "replay an uncertain mutating action" in instruction
