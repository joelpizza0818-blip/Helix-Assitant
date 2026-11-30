import asyncio
from types import SimpleNamespace

import pytest

from services.agent.core.agent_manager import AgentManager
from services.agent.core.agent_profiles import AgentProfileStore
from services.agent.core.event_bus import EventBus
from services.agent.core.task_manager import TaskManager, TaskStatus


class FakeContextManager:
    def __init__(self):
        self.messages = {}

    def get_system_prompt(self, _role):
        return "You are a test agent."

    def add_message(self, conversation_id, message):
        self.messages.setdefault(conversation_id, []).append(message)

    def get_messages(self, conversation_id):
        return self.messages.get(conversation_id, [])


class FakeReactLoop:
    def __init__(self, delay=0, fail=False, fail_message="provider failed"):
        self.delay = delay
        self.fail = fail
        self.fail_message = fail_message
        self.active = 0
        self.max_active = 0
        self.execute_kwargs = None

    async def execute(self, **kwargs):
        self.execute_kwargs = kwargs
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(self.delay)
            if self.fail:
                raise RuntimeError(self.fail_message)
            return SimpleNamespace(content="done")
        finally:
            self.active -= 1


async def make_manager(loop, task_manager=None):
    manager = AgentManager(
        react_loop=loop,
        context_manager=FakeContextManager(),
        event_bus=EventBus(),
        role_config=None,
        tool_registry=None,
        task_manager=task_manager,
    )
    if task_manager is not None:
        await manager.attach_task_manager(task_manager)
    return manager


@pytest.mark.asyncio
async def test_delegate_parallel_runs_agents_concurrently_and_persists_results():
    task_manager = TaskManager(EventBus())
    loop = FakeReactLoop(delay=0.02)
    manager = await make_manager(loop, task_manager)

    results = await manager.delegate_parallel([
        {"task": "first", "role": "research", "parent_id": "parent"},
        {"task": "second", "role": "coding", "parent_id": "parent"},
    ])

    assert loop.max_active == 2
    assert [result["status"] for result in results] == ["success", "success"]
    child_tasks = await task_manager.get_tasks()
    assert len(child_tasks) == 2
    assert all(task.status == TaskStatus.COMPLETED for task in child_tasks)
    assert all(task.result == "done" for task in child_tasks)
    assert all(task.parent_id == "parent" for task in child_tasks)


@pytest.mark.asyncio
async def test_parent_cancellation_stops_all_active_children():
    task_manager = TaskManager(EventBus())
    await task_manager.create_task("parent", "parent task")
    started = asyncio.Event()

    class BlockingLoop(FakeReactLoop):
        async def execute(self, **kwargs):
            started.set()
            return await super().execute(**kwargs)

    manager = await make_manager(BlockingLoop(delay=10), task_manager)
    handle = await manager.delegate_task("child", role="research", parent_id="parent")
    await asyncio.wait_for(started.wait(), timeout=1)
    child_id = next(iter(manager.tasks))

    assert await task_manager.cancel("parent") is True
    result = await asyncio.wait_for(handle, timeout=1)

    assert result["status"] == "cancelled"
    child = await task_manager.get_task(child_id)
    assert child.status == TaskStatus.CANCELLED
    assert (await manager.get_status(child_id))["status"] == "cancelled"


@pytest.mark.asyncio
async def test_follow_up_reuses_a_delegated_agent_conversation():
    task_manager = TaskManager(EventBus())
    loop = FakeReactLoop()
    manager = await make_manager(loop, task_manager)

    handle = await manager.delegate_task(
        "Draft the summary", role="research", parent_id="parent"
    )
    result = await handle
    child_id = result["agent_id"]
    child_conversation = f"conv_{child_id}"
    before = len(manager.context_manager.messages[child_conversation])

    reply = await manager.follow_up_with_agent(
        child_id, "Make it shorter.", sender_id="parent"
    )

    assert reply["agent_id"] == child_id
    assert reply["response"] == "done"
    assert len(manager.context_manager.messages[child_conversation]) == before + 2
    assert any(
        "Make it shorter." in message.content
        for message in manager.context_manager.messages[child_conversation]
        if getattr(message, "content", None)
    )


@pytest.mark.asyncio
async def test_agent_failure_is_retained_as_failed_task_result():
    task_manager = TaskManager(EventBus())
    manager = await make_manager(FakeReactLoop(fail=True), task_manager)

    handle = await manager.delegate_task("broken", role="coding")
    result = await handle
    agent_id = result["agent_id"]
    task = await task_manager.get_task(agent_id)

    assert result["status"] == "failed"
    assert "provider failed" in result["error"]
    assert task.status == TaskStatus.FAILED
    assert task.error == "provider failed"


@pytest.mark.asyncio
async def test_failed_child_can_be_retried_twice_with_larger_iteration_budget():
    class AlwaysFailingLoop(FakeReactLoop):
        async def execute(self, **kwargs):
            self.execute_kwargs = kwargs
            raise RuntimeError("iteration limit reached")

    loop = AlwaysFailingLoop()
    manager = await make_manager(loop, TaskManager(EventBus()))
    first = await manager.delegate_task("inspect the repository", role="research", parent_id="parent")
    first_result = await first

    retry_one = await manager.retry_agent(
        first_result["agent_id"],
        parent_id="parent",
        recovery_instruction="Inspect progress before continuing.",
    )
    retry_one_result = await manager.tasks[retry_one["agent_id"]]

    assert retry_one_result["status"] == "failed"
    assert manager.records[retry_one["agent_id"]].retry_count == 1
    assert loop.execute_kwargs["max_iterations"] == 20

    retry_two = await manager.retry_agent(
        retry_one["agent_id"],
        parent_id="parent",
        recovery_instruction="Use another approach and verify the prior work.",
    )
    await manager.tasks[retry_two["agent_id"]]
    with pytest.raises(RuntimeError, match="two recovery attempts"):
        await manager.retry_agent(
            retry_two["agent_id"],
            parent_id="parent",
            recovery_instruction="Try once more.",
        )


@pytest.mark.asyncio
async def test_private_message_publishes_directed_signal_event():
    manager = await make_manager(FakeReactLoop())
    profiles = manager.profile_store.list_profiles()
    sender = profiles[0]
    recipient = profiles[1]
    manager._execution_profiles["sender-task"] = sender.profile_id
    events = []

    async def capture(_event_name, payload):
        events.append(payload)

    await manager.event_bus.subscribe("SUBAGENT_DIRECT_MESSAGE", capture)
    reply = await manager.message_agent_from_task(
        "sender-task", recipient.profile_id, "Please review the draft."
    )
    await asyncio.sleep(0)

    assert reply["profile_id"] == recipient.profile_id
    signal = events[0]
    assert signal["sender_id"] == "sender-task"
    assert signal["sender_profile_id"] == sender.profile_id
    assert signal["recipient_id"] == recipient.profile_id
    assert signal["sender_name"] == sender.name
    assert signal["recipient_name"] == recipient.name


@pytest.mark.asyncio
async def test_group_mentions_return_attributed_agent_replies():
    manager = await make_manager(FakeReactLoop())
    profiles = manager.profile_store.list_profiles()
    profile = profiles[0]
    group = await manager.create_group("Review group", "helix", [profile.profile_id])

    await manager.post_group_message(
        group["group_id"],
        "helix",
        "Please review this.",
        mentions=[profile.profile_id],
    )

    messages = await manager.get_group_messages(group["group_id"])
    assert [message["sender_id"] for message in messages] == [
        "helix",
        profile.profile_id,
    ]
    assert messages[1]["sender_name"] == profile.name
    assert messages[1]["role"] == "assistant"
    assert messages[1]["content"] == "done"


@pytest.mark.asyncio
async def test_group_creation_is_idempotent_for_retried_orchestration_calls():
    manager = await make_manager(FakeReactLoop())
    profile = manager.profile_store.list_profiles()[0]

    first = await manager.create_group("Restaurant research", "helix", [profile.profile_id])
    second = await manager.create_group("Restaurant research", "helix", [profile.profile_id])

    assert first["group_id"] == second["group_id"]
    assert len(await manager.list_groups()) == 1


@pytest.mark.asyncio
async def test_group_message_routes_broad_task_without_manual_mentions():
    manager = await make_manager(FakeReactLoop())
    profiles = manager.profile_store.list_profiles()[:2]
    group = await manager.create_group(
        "Restaurant research",
        "helix",
        [profile.profile_id for profile in profiles],
    )

    await manager.post_group_message(
        group["group_id"],
        "helix",
        "Compare the best restaurants in Santo Domingo and bring sources.",
    )

    messages = await manager.get_group_messages(group["group_id"])
    assert {message["sender_id"] for message in messages[1:]} == {
        profile.profile_id for profile in profiles
    }


@pytest.mark.asyncio
async def test_group_image_is_processed_once_and_shared_as_transcript():
    class ImageCountingLoop(FakeReactLoop):
        def __init__(self):
            super().__init__()
            self.image_counts = []
            self.context_texts = []

        async def execute(self, **kwargs):
            self.context_texts.append("\n".join(
                message.content
                for message in kwargs["messages"]
                if isinstance(message.content, str)
            ))
            self.image_counts.append(
                sum(
                    getattr(message, "image_bytes", None) is not None
                    for message in kwargs["messages"]
                )
            )
            return await super().execute(**kwargs)

    loop = ImageCountingLoop()
    manager = await make_manager(loop)
    profiles = manager.profile_store.list_profiles()[:2]
    assert len(profiles) == 2
    member_ids = [profile.profile_id for profile in profiles]
    group = await manager.create_group("Image review", "helix", member_ids)

    await manager.post_group_message(
        group["group_id"],
        "helix",
        "Describe this screenshot.",
        mentions=member_ids,
        attachments=[{
            "name": "screenshot.png",
            "mime_type": "image/png",
            "data_base64": "aW1hZ2U=",
        }],
    )

    assert loop.image_counts == [1, 0]
    messages = await manager.get_group_messages(group["group_id"])
    assert [message["sender_id"] for message in messages] == [
        "helix",
        member_ids[0],
        member_ids[1],
    ]
    assert "A teammate already inspected the shared image" in loop.context_texts[1]
    assert "done" in loop.context_texts[1]


@pytest.mark.asyncio
async def test_unrequested_runtime_cancellation_is_retryable():
    class CancelledLoop(FakeReactLoop):
        async def execute(self, **kwargs):
            raise asyncio.CancelledError

    manager = await make_manager(CancelledLoop(), TaskManager(EventBus()))
    handle = await manager.delegate_task("retry this task", role="research", parent_id="parent")
    result = await handle
    status = await manager.get_status(result["agent_id"])

    assert result["status"] == "cancelled"
    assert result["retryable"] is True
    assert "without a cancellation request" in result["cancellation_reason"]
    assert status["retryable"] is True


@pytest.mark.asyncio
async def test_self_reported_cancellation_is_not_retryable():
    task_manager = TaskManager(EventBus())

    class SelfCancellingLoop(FakeReactLoop):
        async def execute(self, **kwargs):
            await task_manager.update_status(
                kwargs["task_id"],
                TaskStatus.CANCELLED,
            )
            return SimpleNamespace(content="Cannot proceed after recovery attempts.")

    manager = await make_manager(SelfCancellingLoop(), task_manager)
    handle = await manager.delegate_task(
        "finish safely", role="research", parent_id="parent"
    )
    result = await handle

    assert result["status"] == "cancelled"
    assert result["retryable"] is False
    assert "deliberately marked" in result["cancellation_reason"]


@pytest.mark.asyncio
async def test_profile_cannot_delegate_to_itself_and_deadlock_on_its_lock(tmp_path):
    store = AgentProfileStore(tmp_path / "profiles.json")
    profile = store.create(
        name="Lock Coordinator", role="planning", description="Coordinates work", capabilities=["planning"], color="#ee6018"
    )
    manager = AgentManager(
        react_loop=FakeReactLoop(), context_manager=FakeContextManager(),
        event_bus=EventBus(), role_config=None, tool_registry=None,
        profile_store=store,
    )
    parent = await manager.spawn_agent("planning", "parent", profile_id=profile.profile_id)
    with pytest.raises(ValueError, match="Cannot delegate to Lock Coordinator"):
        await manager.delegate_task("child", role="planning", parent_id=parent.agent_id, profile_id=profile.profile_id)

@pytest.mark.asyncio
async def test_subagent_retains_mobile_routing_for_task_updates_and_confirmations():
    task_manager = TaskManager(EventBus())
    loop = FakeReactLoop()
    manager = await make_manager(loop, task_manager)
    device_id = "abcdefghijklmnopqrstuvwxyz123456"

    handle = await manager.delegate_task(
        "Check the requested action",
        role="research",
        parent_id="parent-id",
        context={
            "input_source": "subagent delegation",
            "conversation_id": f"mobile_{device_id}",
            "source_device_id": device_id,
        },
    )
    result = await handle
    task_context = await task_manager.get_task_context(result["agent_id"])

    assert task_context["conversation_id"] == f"mobile_{device_id}"
    assert task_context["source_device_id"] == device_id
    assert loop.execute_kwargs["conversation_id"] == f"mobile_{device_id}"
    assert loop.execute_kwargs["source_device_id"] == device_id


@pytest.mark.asyncio
async def test_delegated_agent_excludes_parent_credential_without_persisting_or_logging_it(caplog):
    secret = "configured-private-credential"
    loop = FakeReactLoop(
        fail=True,
        fail_message=f"provider rejected credential={secret}",
    )
    loop.key_manager = SimpleNamespace(
        redact_configured_credentials=lambda value: str(value).replace(secret, "[REDACTED]")
    )
    event_bus = EventBus()
    events = []

    async def capture_event(event_name, payload):
        events.append((event_name, payload))

    await event_bus.subscribe("*", capture_event)
    task_manager = TaskManager(event_bus)
    manager = AgentManager(
        react_loop=loop,
        context_manager=FakeContextManager(),
        event_bus=event_bus,
        role_config=None,
        tool_registry=None,
        task_manager=task_manager,
    )
    await manager.attach_task_manager(task_manager)

    handle = await manager.delegate_task(
        "Research safely",
        role="research",
        parent_id="parent-id",
        context={"input_source": "subagent delegation"},
        excluded_api_keys=[secret],
    )
    result = await handle
    await asyncio.sleep(0.01)
    child_id = result["agent_id"]
    task = await task_manager.get_task(child_id)
    task_context = await task_manager.get_task_context(child_id)

    assert result["status"] == "failed"
    assert "[REDACTED]" in result["error"]
    assert loop.execute_kwargs["excluded_api_keys"] == [secret]
    assert secret not in str(task_context)
    assert secret not in str(task)
    assert secret not in caplog.text
    assert secret not in str(events)
