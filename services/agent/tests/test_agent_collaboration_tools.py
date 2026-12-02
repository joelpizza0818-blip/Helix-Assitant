from types import SimpleNamespace

import pytest

from services.agent.tools.agent_group_tool import AgentGroupTool
from services.agent.tools.message_subagent_tool import MessageSubagentTool


class StubProfiles:
    def list_profiles(self):
        return [
            SimpleNamespace(profile_id="eliot"),
            SimpleNamespace(profile_id="joel"),
        ]


class StubAgentManager:
    def __init__(self):
        self.profile_store = StubProfiles()
        self._groups = {"group-1": {"group_id": "group-1"}}
        self.join_calls = []
        self.group_messages = []
        self.create_calls = []
        self.react_loop = SimpleNamespace(
            get_latest_screenshot=lambda _task_id: (b"png-image", "image/png")
        )

    def _profile_for_sender(self, _sender_id):
        return SimpleNamespace(profile_id="eliot")

    async def join_group(self, group_id, profile_id):
        self.join_calls.append((group_id, profile_id))
        return {"group_id": group_id}

    async def create_group(self, name, creator_id, participants):
        self.create_calls.append((name, creator_id, participants))
        return {"group_id": "created-group", "name": name, "members": participants}

    async def post_group_message(self, group_id, sender_id, message, **kwargs):
        record = {
            "group_id": group_id,
            "sender_id": sender_id,
            "message": message,
            **kwargs,
        }
        self.group_messages.append(record)
        return record

    async def get_group_messages(self, _group_id):
        return []


@pytest.mark.asyncio
async def test_agent_can_only_join_group_as_itself():
    manager = StubAgentManager()
    tool = AgentGroupTool(manager)

    denied = await tool.execute_with_context(
        {"action": "join", "group_id": "group-1", "profile_id": "joel"},
        parent_id="eliot-task",
        parent_credential=None,
    )
    allowed = await tool.execute_with_context(
        {"action": "join", "group_id": "group-1", "profile_id": "eliot"},
        parent_id="eliot-task",
        parent_credential=None,
    )

    assert not denied.success
    assert allowed.success
    assert manager.join_calls == [("group-1", "eliot")]


@pytest.mark.asyncio
async def test_agent_group_can_share_its_current_screenshot():
    manager = StubAgentManager()
    tool = AgentGroupTool(manager)

    result = await tool.execute_with_context(
        {
            "action": "send",
            "group_id": "group-1",
            "message": "Current view",
            "share_latest_screenshot": True,
        },
        parent_id="eliot-task",
        parent_credential=None,
    )

    assert result.success
    attachment = manager.group_messages[0]["attachments"][0]
    assert attachment["mime_type"] == "image/png"
    assert attachment["data_base64"] == "cG5nLWltYWdl"


def test_screenshot_sharing_allows_empty_private_or_group_message():
    manager = StubAgentManager()

    assert MessageSubagentTool(manager).validate_params({
        "agent_id": "joel",
        "message": "",
        "share_latest_screenshot": True,
    })
    assert AgentGroupTool(manager).validate_params({
        "action": "send",
        "group_id": "group-1",
        "message": "",
        "share_latest_screenshot": True,
    })


def test_group_creation_requires_a_task_to_dispatch():
    manager = StubAgentManager()
    tool = AgentGroupTool(manager)

    assert not tool.validate_params({
        "action": "create",
        "name": "Food research",
        "participants": ["eliot", "joel"],
    })
    assert tool.validate_params({
        "action": "create",
        "name": "Food research",
        "participants": ["eliot", "joel"],
        "message": "Find the best restaurants in Santo Domingo.",
        "mentions": ["eliot", "joel"],
    })


@pytest.mark.asyncio
async def test_group_creation_dispatches_initial_task_atomically():
    manager = StubAgentManager()
    tool = AgentGroupTool(manager)

    result = await tool.execute_with_context(
        {
            "action": "create",
            "name": "Food research",
            "participants": ["eliot", "joel"],
            "message": "Find the best restaurants in Santo Domingo.",
            "mentions": ["eliot", "joel"],
        },
        parent_id="helix-task",
        parent_credential=None,
    )

    assert result.success
    assert result.output["initial_task_dispatched"] is True
    assert manager.group_messages[0]["message"] == "Find the best restaurants in Santo Domingo."
