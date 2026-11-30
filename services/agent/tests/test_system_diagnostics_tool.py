import pytest

from services.agent.tools.system_diagnostics_tool import SystemDiagnosticsTool


@pytest.mark.asyncio
async def test_runtime_info_returns_safe_host_diagnostics():
    result = await SystemDiagnosticsTool().execute({})

    assert result.success is True
    assert result.output["os"]
    assert result.output["architecture"]
    assert result.output["processor_count"] >= 1
    assert result.output["disk"]["total_bytes"] >= result.output["disk"]["free_bytes"]


@pytest.mark.asyncio
async def test_runtime_info_rejects_arguments():
    result = await SystemDiagnosticsTool().execute({"path": "C:\\"})

    assert result.success is False
    assert "does not accept parameters" in result.error
