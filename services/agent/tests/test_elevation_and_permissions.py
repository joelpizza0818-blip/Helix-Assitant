from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from services.agent.core.react_loop import ReActLoop
from services.agent.security import elevation as elevation_mod
from services.agent.tools.filesystem_tool import FilesystemTool
from services.agent.tools.powershell_tool import PowerShellTool


def test_describe_permission_error_detects_office_lock(tmp_path):
    doc = tmp_path / "Arquitecturas_de_Software.docx"
    doc.write_text("dummy", encoding="utf-8")
    (tmp_path / "~$Arquitecturas_de_Software.docx").write_text("lock", encoding="utf-8")

    msg = elevation_mod.describe_windows_permission_error(
        doc, "write_file", PermissionError(13, "Permission denied", str(doc))
    )
    assert "bloqueado por otra aplicación" in msg
    assert "Word" in msg


def test_describe_permission_error_detects_non_elevated_windows(monkeypatch, tmp_path):
    target = tmp_path / "protected.txt"
    monkeypatch.setattr(elevation_mod.os, "name", "nt")
    monkeypatch.setattr(elevation_mod, "is_process_elevated", lambda: False)
    monkeypatch.setattr(elevation_mod, "_is_windows_readonly", lambda _p: False)

    msg = elevation_mod.describe_windows_permission_error(
        target, "write_file", PermissionError(13, "Permission denied", str(target))
    )
    assert "elevated=true" in msg
    assert "Administrador" in msg


def test_react_loop_always_requires_confirmation_for_elevated_requests():
    loop = ReActLoop.__new__(ReActLoop)
    loop.permissions_mode = "ALLOW_ALL"
    loop.auto_approve_up_to = "MODIFY"
    loop.permission_manager = None
    loop.is_subagent_task = lambda: False

    tool = FilesystemTool()
    level, requires_conf = loop._tool_confirmation_decision(
        tool, {"operation": "write_file", "path": "C:/test.txt", "elevated": True}
    )
    assert level == "CRITICAL"
    assert requires_conf is True


@pytest.mark.asyncio
async def test_filesystem_tool_returns_clear_error_on_permission_denied(monkeypatch, tmp_path):
    tool = FilesystemTool()
    target = tmp_path / "locked.docx"
    monkeypatch.setattr(elevation_mod, "is_process_elevated", lambda: False)

    def raise_perm(*_args, **_kwargs):
        raise PermissionError(13, "Permission denied", str(target))

    monkeypatch.setattr("builtins.open", raise_perm)
    res = await tool.execute({"operation": "write_file", "path": str(target), "content": "abc"})
    assert res.success is False
    assert res.error is not None
    assert "Permiso denegado" in res.error or "bloqueado" in res.error


@pytest.mark.asyncio
async def test_filesystem_tool_elevated_calls_run_elevated_powershell(monkeypatch, tmp_path):
    tool = FilesystemTool()
    target = tmp_path / "admin.txt"
    mock_run = AsyncMock(return_value=(True, "", "", 0))

    monkeypatch.setattr("services.agent.tools.filesystem_tool.is_process_elevated", lambda: False)
    monkeypatch.setattr("services.agent.tools.filesystem_tool.run_elevated_powershell", mock_run)

    res = await tool.execute({
        "operation": "write_file",
        "path": str(target),
        "content": "hello",
        "elevated": True,
    })
    assert res.success is True
    assert mock_run.await_count == 1


@pytest.mark.asyncio
async def test_powershell_tool_elevated_blocks_dangerous_and_runs_safe(monkeypatch):
    tool = PowerShellTool()
    mock_run = AsyncMock(return_value=(True, "ok", "", 0))

    monkeypatch.setattr("services.agent.tools.shell_tool.is_process_elevated", lambda: False)
    monkeypatch.setattr("services.agent.tools.shell_tool.run_elevated_powershell", mock_run)

    blocked = await tool.execute({"command": "Remove-Item -Recurse C:\\Temp", "elevated": True})
    assert blocked.success is False
    assert "invalid shell parameters" in (blocked.error or "").lower()
    assert mock_run.await_count == 0

    allowed = await tool.execute({"command": "Get-Process", "elevated": True})
    assert allowed.success is True
    assert mock_run.await_count == 1


@pytest.mark.asyncio
async def test_filesystem_create_does_not_confuse_files_with_folders(tmp_path):
    tool = FilesystemTool()
    file_path = tmp_path / "notes.txt"
    folder_path = tmp_path / "projects"

    res_file = await tool.execute({"operation": "create", "path": str(file_path)})
    assert res_file.success is True
    assert file_path.is_file()
    assert not file_path.is_dir()

    res_dir = await tool.execute({"operation": "create", "path": str(folder_path)})
    assert res_dir.success is True
    assert folder_path.is_dir()


@pytest.mark.asyncio
async def test_filesystem_write_file_prevents_accidental_empty_files_and_supports_nested_dirs(tmp_path):
    tool = FilesystemTool()
    nested = tmp_path / "a" / "b" / "report.md"

    missing_content = await tool.execute({"operation": "write_file", "path": str(nested)})
    assert missing_content.success is False
    assert "content" in (missing_content.error or "").lower()
    assert not nested.exists()

    with_alias = await tool.execute({"operation": "write_file", "path": str(nested), "text": "# Hola"})
    assert with_alias.success is True
    assert nested.is_file()
    assert nested.read_text(encoding="utf-8") == "# Hola"
    assert with_alias.output["bytes"] == 6


@pytest.mark.asyncio
async def test_filesystem_rejects_file_folder_type_collisions(tmp_path):
    tool = FilesystemTool()
    folder = tmp_path / "existing_dir"
    folder.mkdir()
    file_target = tmp_path / "existing_file.txt"
    file_target.write_text("data", encoding="utf-8")

    err_write_dir = await tool.execute({"operation": "write_file", "path": str(folder), "content": "x"})
    assert err_write_dir.success is False
    assert "carpeta" in (err_write_dir.error or "").lower()

    err_mkdir_file = await tool.execute({"operation": "create_directory", "path": str(file_target)})
    assert err_mkdir_file.success is False
    assert "archivo" in (err_mkdir_file.error or "").lower()
