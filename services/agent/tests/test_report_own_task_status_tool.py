from types import SimpleNamespace

import pytest

from services.agent.core.task_manager import TaskStatus
from services.agent.tools.report_own_task_status_tool import ReportOwnTaskStatusTool


class StubTaskManager:
    def __init__(self, task):
        self.task = task

    async def get_task(self, task_id):
        return self.task if task_id == self.task.id else None

    async def update_status(self, task_id, status):
        if task_id != self.task.id or self.task.status in {
            TaskStatus.CANCELLED,
            TaskStatus.COMPLETED,
        }:
            return False
        self.task.status = status
        return True


def active_task(task_type="subagent"):
    return SimpleNamespace(
        id="agent-task",
        status=TaskStatus.RUNNING,
        cancelled=False,
        metadata={"task_type": task_type},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reported_status", "expected_status"),
    [
        ("completed", TaskStatus.COMPLETED),
        ("cancelled", TaskStatus.CANCELLED),
    ],
)
async def test_reports_only_own_active_subagent_status(reported_status, expected_status):
    task = active_task()
    tool = ReportOwnTaskStatusTool(StubTaskManager(task))
    reason = "Recovered by changing strategy." if reported_status == "cancelled" else "Done."

    result = await tool.execute_with_context(
        {"status": reported_status, "reason": reason},
        parent_id="agent-task",
        parent_credential=None,
    )

    assert result.success
    assert result.output["stop_agent"] is True
    assert result.output["status"] == reported_status
    assert task.status is expected_status


@pytest.mark.asyncio
async def test_cannot_report_another_task_or_a_main_task():
    tool = ReportOwnTaskStatusTool(StubTaskManager(active_task("main")))

    result = await tool.execute_with_context(
        {"status": "completed", "reason": ""},
        parent_id="agent-task",
        parent_credential=None,
    )
    another_task = await tool.execute_with_context(
        {"status": "completed", "reason": ""},
        parent_id="other-task",
        parent_credential=None,
    )

    assert not result.success
    assert not another_task.success
