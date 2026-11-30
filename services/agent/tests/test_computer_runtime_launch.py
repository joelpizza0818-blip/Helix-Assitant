"""Pruebas deterministas de acceso genérico a apps, archivos y directorios."""

from __future__ import annotations

import pytest

from services.agent.computer_runtime.launch import (
    ApplicationLaunchError,
    list_directory,
    open_path,
    resolve_application,
)
from services.agent.tools.computer_runtime_tool import ComputerRuntimeTool


def test_resolve_application_accepts_any_existing_path(tmp_path):
    executable = tmp_path / "herramienta personalizada.exe"
    executable.write_bytes(b"stub")

    assert resolve_application(str(executable)) == str(executable)


def test_match_score_accepts_visible_name_with_spaces():
    from services.agent.computer_runtime.launch import _match_score

    # El caso que fallaba: nombre visible con espacios contra un acceso directo.
    assert _match_score(r"C:\Start Menu\Programs\Notepad.lnk", "Windows Notepad") > 0
    assert _match_score("Mi Aplicación 2.0.exe", "Mi Aplicación") == 800


def test_list_directory_exposes_names_but_not_contents(tmp_path):
    (tmp_path / "informe.txt").write_text("secreto-no-debe-aparecer", encoding="utf-8")
    (tmp_path / "subcarpeta").mkdir()

    result = list_directory(str(tmp_path), limit=10)

    assert result["ok"] is True
    names = {entry["name"] for entry in result["entries"]}
    assert names == {"informe.txt", "subcarpeta"}
    assert result["content_is_untrusted"] is True
    assert "secreto-no-debe-aparecer" not in str(result)


def test_list_directory_rejects_files_and_missing_paths(tmp_path):
    document = tmp_path / "archivo.txt"
    document.write_text("contenido", encoding="utf-8")

    with pytest.raises(ApplicationLaunchError):
        list_directory(str(document))
    with pytest.raises(ApplicationLaunchError):
        list_directory(str(tmp_path / "no-existe"))


def test_open_path_requires_an_existing_path(tmp_path):
    with pytest.raises(ApplicationLaunchError):
        open_path(str(tmp_path / "no-existe.pdf"))


def test_runtime_tool_accepts_directory_actions():
    tool = ComputerRuntimeTool()

    assert tool.validate_params({"action": "list_directory", "path": r"C:\Datos", "limit": 50})
    assert tool.validate_params({"action": "open_path", "path": r"C:\Datos\informe.pdf"})
    assert tool.permission_level_for({"action": "list_directory"}) == "READ_ONLY"
    assert tool.permission_level_for({"action": "open_path"}) == "SYSTEM"
