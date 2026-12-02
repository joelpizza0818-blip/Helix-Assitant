"""Helpers for Windows elevation status, confirmed UAC execution, and clear PermissionError diagnostics."""

from __future__ import annotations

import asyncio
import ctypes
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional, Tuple


FILE_ATTRIBUTE_READONLY = 0x1


def is_process_elevated() -> bool:
    """Return True when the current process already holds elevated/Administrator privileges."""
    if os.name == "nt":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    geteuid = getattr(os, "geteuid", None)
    if callable(geteuid):
        try:
            return geteuid() == 0
        except Exception:
            return False
    return False


def _is_windows_readonly(path: Path) -> bool:
    if os.name != "nt":
        return False
    try:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        if attrs == -1:
            return False
        return bool(attrs & FILE_ATTRIBUTE_READONLY)
    except Exception:
        return False


def _find_office_lock_file(path: Path) -> Optional[Path]:
    """Return an Office temporary lock file (~$<name>) if one exists next to path."""
    try:
        lock_name = f"~${path.name}"
        candidate = path.parent / lock_name
        if candidate.exists():
            return candidate
    except Exception:
        pass
    return None


def describe_windows_permission_error(
    path: Optional[Path],
    operation: str,
    error: PermissionError,
) -> str:
    """Build an actionable, human-readable explanation for an OS PermissionError."""
    target = str(path) if path is not None else "(unknown path)"
    winerror = getattr(error, "winerror", None)

    if path is not None:
        try:
            if path.is_dir() and operation in {"read_file", "write_file", "append_file", "delete_file"}:
                return (
                    f"La ruta '{target}' es un directorio, no un archivo. "
                    "Usa una operación de directorio (como list_directory o delete_directory)."
                )
        except Exception:
            pass

        lock_file = _find_office_lock_file(path)
        if lock_file is not None or winerror == 32:
            return (
                f"El archivo '{target}' está siendo usado o bloqueado por otra aplicación "
                "(por ejemplo, Microsoft Word). Cierra el archivo en esa aplicación o guarda "
                "con un nombre diferente."
            )

        if _is_windows_readonly(path):
            return (
                f"El archivo '{target}' tiene el atributo de solo lectura (ReadOnly) en Windows. "
                "Quita el atributo de solo lectura o guarda en otra ruta."
            )

    if os.name == "nt" and not is_process_elevated():
        return (
            f"Permiso denegado por Windows ([Errno 13]{f' / WinError {winerror}' if winerror else ''}) "
            f"al ejecutar '{operation}' sobre '{target}'. "
            "HELIX está ejecutándose con permisos estándar (sin elevación de Administrador). "
            "Puedes reintentar la operación solicitando elevación confirmada (elevated=true) "
            "o relanzar HELIX Desktop como Administrador desde Configuración > Seguridad."
        )

    return f"Permiso denegado por el sistema operativo en '{target}' durante '{operation}': {error}"


def _ps_single_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


async def run_elevated_powershell(
    script_content: str,
    *,
    timeout: int = 30,
) -> Tuple[bool, str, str, int]:
    """Execute a PowerShell script with Windows UAC elevation (Verb RunAs).

    Triggers the native Windows UAC confirmation dialog unless the current
    process is already elevated. Returns (ok, stdout, stderr, exit_code).
    """
    if os.name != "nt":
        return False, "", "La elevación UAC solo está disponible en Windows.", 1

    def _run_sync() -> Tuple[bool, str, str, int]:
        with tempfile.TemporaryDirectory(prefix="helix-elevated-") as tmp_dir:
            tmp_path = Path(tmp_dir)
            inner_ps1 = tmp_path / "task.ps1"
            wrapper_ps1 = tmp_path / "run.ps1"
            stdout_file = tmp_path / "stdout.txt"
            stderr_file = tmp_path / "stderr.txt"
            exit_file = tmp_path / "exitcode.txt"

            inner_ps1.write_text(script_content, encoding="utf-8-sig")
            wrapper_script = (
                "$ErrorActionPreference = 'Continue'\n"
                "$exitCode = 0\n"
                "try {\n"
                f"  & {_ps_single_quote(str(inner_ps1))} "
                f"> {_ps_single_quote(str(stdout_file))} "
                f"2> {_ps_single_quote(str(stderr_file))}\n"
                "  if ($LASTEXITCODE -ne $null) { $exitCode = [int]$LASTEXITCODE }\n"
                "} catch {\n"
                f"  ($_ | Out-String) | Out-File -FilePath {_ps_single_quote(str(stderr_file))} -Append -Encoding utf8\n"
                "  $exitCode = 1\n"
                "} finally {\n"
                f"  [string]$exitCode | Out-File -FilePath {_ps_single_quote(str(exit_file))} -Encoding ascii -NoNewline\n"
                "}\n"
            )
            wrapper_ps1.write_text(wrapper_script, encoding="utf-8-sig")

            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE

            if is_process_elevated():
                cmd = [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-WindowStyle",
                    "Hidden",
                    "-File",
                    str(wrapper_ps1),
                ]
            else:
                launch_cmd = (
                    f"$p = Start-Process -FilePath 'powershell.exe' "
                    f"-ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-WindowStyle','Hidden','-File',{_ps_single_quote(str(wrapper_ps1))}) "
                    "-Verb RunAs -PassThru -Wait; "
                    "exit $p.ExitCode"
                )
                cmd = [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    launch_cmd,
                ]

            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=max(5, int(timeout)),
                    startupinfo=startupinfo,
                )
            except subprocess.TimeoutExpired:
                return False, "", f"La operación elevada superó el tiempo límite de {timeout}s.", 124

            if proc.returncode != 0 and not exit_file.exists():
                combined_err = (proc.stderr or proc.stdout or "").strip()
                if "1223" in combined_err or "canceled by the user" in combined_err.casefold() or "cancel" in combined_err.casefold():
                    return False, "", "Elevación cancelada por el usuario en el aviso UAC de Windows.", 1223
                return False, "", combined_err or f"No se pudo iniciar la elevación (código {proc.returncode}).", proc.returncode

            stdout_text = stdout_file.read_text(encoding="utf-8", errors="replace") if stdout_file.exists() else ""
            stderr_text = stderr_file.read_text(encoding="utf-8", errors="replace") if stderr_file.exists() else ""
            raw_exit = exit_file.read_text(encoding="ascii", errors="replace").strip() if exit_file.exists() else "0"
            try:
                exit_code = int(raw_exit)
            except ValueError:
                exit_code = 1
            return exit_code == 0, stdout_text.strip(), stderr_text.strip(), exit_code

    return await asyncio.to_thread(_run_sync)
