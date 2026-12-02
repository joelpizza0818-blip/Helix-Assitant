import json

import pytest

from services.agent.tools.draft_mcp_server_tool import DraftMCPServerTool


@pytest.mark.asyncio
async def test_mcp_server_is_saved_as_inactive_reviewable_draft(tmp_path):
    tool = DraftMCPServerTool(tmp_path / "drafts")
    result = await tool.execute({
        "name": "issue_lookup",
        "description": "Look up issues in a configured service.",
        "language": "python",
        "source": "from mcp.server import Server\nserver = Server('issue_lookup')\n",
    })

    draft = tmp_path / "drafts" / "issue_lookup"
    manifest = json.loads((draft / "draft.json").read_text(encoding="utf-8"))
    assert result.success
    assert manifest["status"] == "draft_only"
    assert manifest["approval_required_before_activation"] is True
    assert manifest["execution_status"] == "not_executed"
    assert (draft / "server.py").is_file()
    assert not (tmp_path / "active-mcp.json").exists()
    assert tool.requires_confirmation is True


@pytest.mark.asyncio
async def test_mcp_draft_rejects_embedded_credentials_and_never_overwrites(tmp_path):
    tool = DraftMCPServerTool(tmp_path / "drafts")
    unsafe = await tool.execute({
        "name": "unsafe_server",
        "description": "A test server.",
        "language": "node",
        "source": "const api_key = 'ghp_123456789012345678';",
    })
    assert not unsafe.success

    valid = {
        "name": "safe_server",
        "description": "A test server.",
        "language": "node",
        "source": "console.log('draft only');",
    }
    assert (await tool.execute(valid)).success
    duplicate = await tool.execute(valid)
    assert not duplicate.success
    assert "never overwritten" in duplicate.error
