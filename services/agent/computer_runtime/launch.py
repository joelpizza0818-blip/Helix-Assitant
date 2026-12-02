"""Resolución y apertura genérica de aplicaciones, archivos y directorios.

El Computer Use Runtime controla todo el escritorio, no una app concreta.
Acepta un nombre visible o una ruta: busca en ``PATH``, App Paths, el menú
Inicio, Program Files y las carpetas del usuario; si no hay acceso directo,
permite explorar directorios y abrir cualquier archivo por su ruta.
Nunca ejecuta una cadena de texto mediante un shell.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path, PureWindowsPath
from typing import Any, Iterable

logger = logging.getLogger(__name__)

_WINDOWS = os.name == "nt"
_MAX_SCAN_SECONDS = 3.0
_MAX_SCAN_ENTRIES = 20_000
_LAUNCHABLE_SUFFIXES = {
    ".exe",
    ".com",
    ".bat",
    ".cmd",
    ".msc",
    ".cpl",
    ".lnk",
    ".url",
    ".appref-ms",
}
_SHELL_PREFIXES = ("shell:", "ms-settings:", "ms-", "http://", "https://")


class ApplicationLaunchError(RuntimeError):
    """No se pudo resolver o iniciar la aplicación solicitada."""


def _tokens(value: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[a-z0-9]+", str(value or "").casefold()))


def _match_score(candidate: str, requested: str) -> int:
    """Puntúa un nombre de archivo/acceso contra el nombre pedido."""

    candidate_tokens = _tokens(PureWindowsPath(candidate).stem)
    requested_tokens = _tokens(requested)
    if not candidate_tokens or not requested_tokens:
        return 0
    if candidate_tokens == requested_tokens:
        return 1000
    if candidate_tokens[: len(requested_tokens)] == requested_tokens:
        return 800
    if all(token in candidate_tokens for token in requested_tokens):
        # Menos tokens extra = mejor coincidencia ("Mi Aplicación 2.0").
        return 600 - (len(candidate_tokens) - len(requested_tokens))
    if all(token in requested_tokens for token in candidate_tokens):
        return 300 - (len(requested_tokens) - len(candidate_tokens))
    return 0


def _app_paths(application: str) -> str | None:
    if not _WINDOWS:
        return None
    try:
        import winreg
    except ImportError:
        return None

    names = [application]
    if not application.casefold().endswith(".exe"):
        names.append(f"{application}.exe")
    roots = (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\App Paths"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\App Paths"),
    )
    for hive, root in roots:
        for name in names:
            try:
                with winreg.OpenKey(hive, f"{root}\\{name}") as key:
                    value, _ = winreg.QueryValueEx(key, "")
            except OSError:
                continue
            if isinstance(value, str) and value.strip():
                path = os.path.expandvars(value.strip().strip('"'))
                if os.path.exists(path):
                    return path
    return None


def _start_menu_roots() -> Iterable[Path]:
    if not _WINDOWS:
        return ()
    roots = []
    for env_name in ("ProgramData", "APPDATA"):
        base = os.environ.get(env_name)
        if not base:
            continue
        roots.append(
            Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        )
    return tuple(root for root in roots if root.is_dir())


def _start_menu_match(application: str) -> str | None:
    best: tuple[int, int, str] | None = None
    for root in _start_menu_roots():
        try:
            entries = root.rglob("*")
        except OSError:
            continue
        for entry in entries:
            try:
                if not entry.is_file() or entry.suffix.casefold() not in {".lnk", ".url", ".appref-ms"}:
                    continue
            except OSError:
                continue
            score = _match_score(entry.name, application)
            if score <= 0:
                continue
            candidate = (score, -len(str(entry)), str(entry))
            if best is None or candidate > best:
                best = candidate
    return best[2] if best else None


def _search_roots() -> list[str]:
    """Raíces donde buscar apps/archivos cuando no existe acceso directo."""

    roots = [
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")
        if os.environ.get("LOCALAPPDATA")
        else None,
    ]
    profile = Path(os.path.expanduser("~"))
    roots.extend(
        str(profile / name)
        for name in ("Desktop", "Downloads", "Documents")
    )
    return [root for root in roots if root and Path(root).is_dir()]


def _program_files_match(application: str) -> str | None:
    if not _WINDOWS:
        return None
    roots = _search_roots()
    deadline = time.monotonic() + _MAX_SCAN_SECONDS
    inspected = 0
    best: tuple[int, int, str] | None = None
    for raw_root in roots:
        if not raw_root:
            continue
        root = Path(raw_root)
        if not root.is_dir():
            continue
        for directory, _subdirs, files in os.walk(root):
            if time.monotonic() > deadline or inspected > _MAX_SCAN_ENTRIES:
                break
            depth = len(Path(directory).relative_to(root).parts)
            if depth > 4:
                _subdirs[:] = []
                continue
            for filename in files:
                inspected += 1
                if Path(filename).suffix.casefold() not in _LAUNCHABLE_SUFFIXES:
                    continue
                score = _match_score(filename, application)
                if score <= 0:
                    continue
                path = str(Path(directory) / filename)
                candidate = (score, -len(path), path)
                if best is None or candidate > best:
                    best = candidate
    return best[2] if best else None


def resolve_application(application: str) -> str | None:
    """Devuelve una ruta o identificador lanzable para el nombre solicitado."""

    requested = os.path.expandvars(
        os.path.expanduser(str(application or "").strip().strip('"').strip("'"))
    )
    if not requested:
        return None
    folded = requested.casefold()
    if folded.startswith(_SHELL_PREFIXES):
        return requested
    if os.path.exists(requested):
        return requested
    for suffix in ("", ".exe"):
        found = shutil.which(requested + suffix)
        if found:
            return found
    registry_match = _app_paths(requested)
    if registry_match:
        return registry_match
    shortcut = _start_menu_match(requested)
    if shortcut:
        return shortcut
    return _program_files_match(requested)


def launch_application(application: str) -> dict[str, object]:
    """Resuelve y abre una aplicación sin usar un shell."""

    resolved = resolve_application(application)
    if not resolved:
        raise ApplicationLaunchError(
            f"No se encontró ninguna aplicación instalada que coincida con "
            f"'{str(application)[:120]}'."
        )
    try:
        if (
            resolved.startswith(_SHELL_PREFIXES)
            or Path(resolved).suffix.casefold() not in {".exe", ".com", ".bat", ".cmd"}
        ):
            # Accesos directos, documentos y protocolos usan el Shell de Windows.
            os.startfile(resolved)  # type: ignore[attr-defined]
            return {
                "launched": application,
                "resolved": resolved,
                "pid": None,
                "method": "shell",
            }
        process = subprocess.Popen(
            [resolved],
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            cwd=str(Path(resolved).parent),
        )
        return {
            "launched": application,
            "resolved": resolved,
            "pid": int(process.pid),
            "method": "exec",
        }
    except OSError as error:
        raise ApplicationLaunchError(
            f"Windows no pudo abrir '{resolved}': {error}"
        ) from error


def list_directory(path: str, limit: int = 200) -> dict[str, Any]:
    """Enumera entradas de una carpeta real sin leer el contenido de archivos."""

    requested = os.path.expandvars(
        os.path.expanduser(str(path or "").strip().strip('"').strip("'"))
    )
    directory = Path(requested)
    if not requested or not directory.is_dir():
        raise ApplicationLaunchError(
            f"La ruta '{requested[:260]}' no es una carpeta existente."
        )
    entries: list[dict[str, Any]] = []
    try:
        children = sorted(
            directory.iterdir(), key=lambda child: child.name.casefold()
        )
    except OSError as error:
        raise ApplicationLaunchError(
            f"No se pudo enumerar '{requested[:260]}': {error}"
        ) from error
    for child in children:
        try:
            is_dir = child.is_dir()
            is_file = child.is_file()
        except OSError:
            continue
        entries.append(
            {
                "name": child.name,
                "path": str(child),
                "is_dir": is_dir,
                "is_file": is_file,
                "extension": child.suffix.casefold() if is_file else "",
            }
        )
        if len(entries) >= max(1, min(int(limit), 500)):
            break
    return {
        "ok": True,
        "path": str(directory),
        "entries": entries,
        "count": len(entries),
        "truncated": len(entries) < len(children),
        "content_is_untrusted": True,
    }


def open_path(path: str) -> dict[str, Any]:
    """Abre un archivo o carpeta por ruta, con la app asociada de Windows."""

    requested = os.path.expandvars(
        os.path.expanduser(str(path or "").strip().strip('"').strip("'"))
    )
    if not requested or not os.path.exists(requested):
        raise ApplicationLaunchError(
            f"La ruta '{requested[:260]}' no existe en este equipo."
        )
    return launch_application(requested)
