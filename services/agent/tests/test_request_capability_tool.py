import pytest

from services.agent.tools.request_capability_tool import RequestCapabilityTool


@pytest.mark.asyncio
async def test_request_capability_returns_family_for_next_step():
    result = await RequestCapabilityTool().execute({
        "family": "browser",
        "reason": "The user asked to inspect a specific page.",
    })
    assert result.success
    assert result.output["family"] == "browser"
    assert result.output["status"] == "capability_added"


@pytest.mark.asyncio
async def test_request_capability_rejects_unknown_family():
    result = await RequestCapabilityTool().execute({
        "family": "shell",
        "reason": "not registered",
    })
    assert not result.success
