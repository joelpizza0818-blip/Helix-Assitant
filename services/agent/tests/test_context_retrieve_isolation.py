import asyncio

from services.agent.core.context_compression import close_ccl, get_ccl
from services.agent.core.task_routing import TaskRoutingMixin
from services.agent.tools.context_retrieve_tool import (
    ContextRetrieveTool,
    ccl_session_scope,
    current_ccl_session_id,
)


class _AsyncRecorder:
    def __init__(self):
        self.calls = []

    async def update_status(self, *args, **kwargs):
        self.calls.append(("status", args, kwargs))

    async def publish(self, *args, **kwargs):
        self.calls.append(("publish", args, kwargs))


def _pack_block(session_id: str, content: str) -> str:
    ccl = get_ccl(session_id, max_inline_chars=1, enable_disk_spill=False)
    _packed, block_id = ccl.pack("log", content, block_type="log")
    return block_id


def test_two_concurrent_tasks_keep_ccl_blocks_isolated():
    session_a, session_b = "task-A2", "task-B2"
    block_ids = {
        session_a: _pack_block(session_a, "alpha-content"),
        session_b: _pack_block(session_b, "beta-content"),
    }
    tool = ContextRetrieveTool(session_id="orchestrator")

    async def run():
        barrier = asyncio.Barrier(2)

        async def retrieve(session_id):
            with ccl_session_scope(session_id):
                assert current_ccl_session_id() == session_id
                # Both tasks hold their own context while paused here.
                await barrier.wait()
                return await tool.execute({"block_id": block_ids[session_id][:12]})

        return await asyncio.gather(retrieve(session_a), retrieve(session_b))

    result_a, result_b = asyncio.run(run())

    assert result_a.success and result_b.success
    assert result_a.output["content"] == "alpha-content"
    assert result_b.output["content"] == "beta-content"
    assert tool._session_id == "orchestrator"
    assert current_ccl_session_id() is None

    close_ccl(session_a)
    close_ccl(session_b)


def test_tool_without_scope_keeps_constructor_session():
    session_id = "fallback-session"
    block_id = _pack_block(session_id, "fallback-content")
    tool = ContextRetrieveTool(session_id)

    result = asyncio.run(tool.execute({"block_id": block_id[:12]}))

    assert result.success
    assert result.output["content"] == "fallback-content"
    close_ccl(session_id)


def test_execute_task_binds_session_without_mutating_tool():
    session_id = "routing-session"
    block_id = _pack_block(session_id, "routed-content")
    tool = ContextRetrieveTool("orchestrator")
    seen = {}

    class Routing(TaskRoutingMixin):
        def __init__(self):
            self.tool_registry = None
            self.task_manager = _AsyncRecorder()
            self.event_bus = _AsyncRecorder()

        async def _execute_direct_task(self, task_id, description, context):
            seen["session_id"] = current_ccl_session_id()
            seen["result"] = await tool.execute({"block_id": block_id[:12]})
            return {"status": "completed"}

    result = asyncio.run(Routing()._execute_task(session_id, "description"))

    assert result["status"] == "completed"
    assert seen["session_id"] == session_id
    assert seen["result"].success
    assert seen["result"].output["content"] == "routed-content"
    assert tool._session_id == "orchestrator"
    assert current_ccl_session_id() is None

    close_ccl(session_id)
