import asyncio
import json

import pytest

from services.agent.core.event_bus import EventBus
from services.agent.tools.draft_mcp_server_tool import DraftMCPServerTool


async def _tool(tmp_path):
    bus = EventBus()
    published = []

    async def capture(event_name, payload):
        published.append((event_name, payload))

    await bus.subscribe("SETTINGS_UPDATED", capture)
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(json.dumps({"mcp_servers": []}), encoding="utf-8")
    tool = DraftMCPServerTool(
        tmp_path / "mcp-drafts",
        settings_path=settings_path,
        event_bus=bus,
    )
    return tool, settings_path, published


@pytest.mark.asyncio
async def test_draft_create_then_activate_becomes_reusable_server(tmp_path):
    tool, settings_path, published = await _tool(tmp_path)

    created = await tool.execute({
        "action": "create",
        "name": "demo_server",
        "description": "Demo server",
        "language": "python",
        "source": "import sys\nprint('ready', file=sys.stderr)\n",
    })
    assert created.success
    assert created.output["status"] == "draft_only"

    activated = await tool.execute({
        "action": "activate",
        "name": "demo_server",
        "env": {"DEMO_MODE": "1"},
    })
    assert activated.success

    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    entry = saved["mcp_servers"][0]
    assert entry["name"] == "demo_server"
    assert entry["enabled"] is True
    assert entry["origin"] == "agent_draft"
    assert entry["args"][0].endswith("server.py")
    assert entry["env"] == {"DEMO_MODE": "1"}
    await asyncio.sleep(0)
    assert published[0][0] == "SETTINGS_UPDATED"


@pytest.mark.asyncio
async def test_activation_refuses_embedded_credentials(tmp_path):
    tool, settings_path, published = await _tool(tmp_path)
    await tool.execute({
        "action": "create",
        "name": "unsafe_server",
        "description": "Unsafe",
        "language": "node",
        "source": "console.log('ready');\n",
    })
    source_path = tmp_path / "mcp-drafts" / "unsafe_server" / "server.js"
    source_path.write_text("const token = 'supersecretvalue';\n", encoding="utf-8")
    result = await tool.execute({"action": "activate", "name": "unsafe_server"})
    assert not result.success
    assert "credentials" in result.error
    assert json.loads(settings_path.read_text(encoding="utf-8"))["mcp_servers"] == []
    assert published == []
