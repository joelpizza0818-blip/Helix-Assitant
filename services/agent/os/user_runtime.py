"""Resolve the user's own execution environment for non-sandboxed tools.

HELIX runs its agent from a bundled Python (``.venv``/PyInstaller). Tools that
execute user scripts must not silently inherit that interpreter, its
``PYTHONPATH`` or the agent working directory: the user asked for their own
environment unless the sandbox is explicitly enabled.

This module is the single place that answers:

* which ``python``/``node`` executable belongs to the user,
* which environment variables are safe to forward to a user process,
* which working directory a relative path should resolve against.
"""

from __future__ import annotations

import functools
import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Mapping, Optional

logger = logging.getLogger(__name__)

# Any path containing one of these markers belongs to the HELIX installation
# and must never be offered as "the user's environment".
_HELIX_PATH_MARKERS = ("helix assitant", "helix-assistant", "helix-storage")

# Environment variables that carry credentials and therefore never reach a
# user process started outside the sandbox.
_SECRET_ENV_HINTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASS", "AUTH", "CREDENTIAL")

_VALIDATION_TIMEOUT_SECONDS = 8


@dataclass(frozen=True)
class ResolvedExecutable:
    """Outcome of resolving an interpreter for user code."""

    path: str
    origin: str  # configured | user_venv | user_path | helix_fallback | path_lookup

    @property
    def is_user_environment(self) -> bool:
        return self.origin in {"configured", "user_venv", "user_path", "path_lookup"}

    def as_dict(self) -> Dict[str, str]:
        return {"path": self.path, "origin": self.origin}


def _is_helix_path(value: str) -> bool:
    if not value:
        return False
    normalized = str(value).replace("\\", "/").casefold()
    return any(marker in normalized for marker in _HELIX_PATH_MARKERS)


def _is_usable_executable(candidate: str) -> bool:
    """Reject missing files and the Windows Store 0-byte ``python.exe`` stub."""

    if not candidate:
        return False
    path = Path(candidate)
    if not path.is_file():
        return False
    try:
        if path.stat().st_size == 0:
            return False
    except OSError:
        return False
    return True


def _probe_python(executable: str) -> Optional[str]:
    """Run ``executable`` once and return the interpreter it really points to."""

    try:
        completed = subprocess.run(
            [executable, "-c", "import sys;print(sys.executable)"],
            capture_output=True,
            text=True,
            timeout=_VALIDATION_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    reported = (completed.stdout or "").strip().splitlines()
    if not reported:
        return None
    resolved = reported[-1].strip()
    return resolved if resolved and Path(resolved).exists() else None


def _probe_binary(executable: str, flag: str = "--version") -> Optional[str]:
    try:
        completed = subprocess.run(
            [executable, flag],
            capture_output=True,
            text=True,
            timeout=_VALIDATION_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return executable if completed.returncode == 0 else None


def _windows_py_launcher_python() -> Optional[str]:
    if os.name != "nt":
        return None
    launcher = shutil.which("py")
    if not launcher:
        return None
    return _probe_python(launcher)


def _project_venv_python(working_dir: Optional[str]) -> Optional[str]:
    """Prefer a venv that belongs to the user's project directory."""

    if not working_dir:
        return None
    root = Path(working_dir).expanduser()
    for relative in ("Scripts/python.exe" if os.name == "nt" else "bin/python",):
        for directory in (".venv", "venv", "env"):
            candidate = root / directory / relative
            if _is_usable_executable(str(candidate)):
                probed = _probe_python(str(candidate))
                if probed:
                    return probed
    return None


@functools.lru_cache(maxsize=32)
def _resolve_python_cached(configured: str, working_dir: str) -> ResolvedExecutable:
    if configured:
        probed = _probe_python(configured)
        if probed:
            return ResolvedExecutable(probed, "configured")
        logger.warning(
            "Configured user_python_path is not a working interpreter: %s", configured
        )

    project_python = _project_venv_python(working_dir or None)
    if project_python and not _is_helix_path(project_python):
        return ResolvedExecutable(project_python, "user_venv")

    launcher_python = _windows_py_launcher_python()
    if launcher_python and not _is_helix_path(launcher_python):
        return ResolvedExecutable(launcher_python, "user_path")

    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory or _is_helix_path(directory):
            continue
        names = ["python.exe"] if os.name == "nt" else ["python3", "python"]
        for name in names:
            candidate = str(Path(directory) / name)
            if "_helix" in candidate.casefold():
                continue
            if not _is_usable_executable(candidate):
                continue
            probed = _probe_python(candidate)
            if probed and not _is_helix_path(probed):
                return ResolvedExecutable(probed, "user_path")

    if sys.executable and _is_usable_executable(sys.executable):
        logger.warning(
            "No user Python interpreter found; falling back to the HELIX runtime (%s).",
            sys.executable,
        )
        return ResolvedExecutable(sys.executable, "helix_fallback")

    return ResolvedExecutable("python", "path_lookup")


def resolve_user_python(
    configured_path: Optional[str] = None,
    working_dir: Optional[str] = None,
) -> ResolvedExecutable:
    """Return the interpreter that should run the user's Python code."""

    return _resolve_python_cached(
        str(configured_path or ""),
        str(Path(working_dir).expanduser()) if working_dir else "",
    )


@functools.lru_cache(maxsize=8)
def resolve_user_node(configured_path: str = "") -> ResolvedExecutable:
    if configured_path:
        probed = _probe_binary(configured_path)
        if probed:
            return ResolvedExecutable(probed, "configured")

    candidate = shutil.which("node")
    if candidate and not _is_helix_path(candidate):
        return ResolvedExecutable(candidate, "path_lookup")

    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory or _is_helix_path(directory):
            continue
        for name in ("node.exe", "node"):
            candidate = str(Path(directory) / name)
            if _is_usable_executable(candidate):
                return ResolvedExecutable(candidate, "user_path")

    return ResolvedExecutable("node", "path_lookup")


def clear_runtime_cache() -> None:
    """Drop cached resolutions (called when settings change)."""

    _resolve_python_cached.cache_clear()
    resolve_user_node.cache_clear()


def build_user_env(
    *,
    sandbox: bool = False,
    environ: Optional[Mapping[str, str]] = None,
) -> Dict[str, str]:
    """Environment variables for a non-sandboxed user process.

    Keeps the user's PATH and locale, but removes HELIX internals: the repo
    ``PYTHONPATH`` (which would shadow the user's own modules), a HELIX
    ``VIRTUAL_ENV``/``PYTHONHOME`` and credential-bearing ``HELIX_*`` values.
    """

    source = dict(os.environ if environ is None else environ)
    env = dict(source)

    pythonpath = env.get("PYTHONPATH")
    if pythonpath:
        kept = [
            entry
            for entry in pythonpath.split(os.pathsep)
            if entry and not _is_helix_path(entry)
        ]
        if kept:
            env["PYTHONPATH"] = os.pathsep.join(kept)
        else:
            env.pop("PYTHONPATH", None)

    for key in ("PYTHONHOME", "VIRTUAL_ENV", "CONDA_PREFIX"):
        value = env.get(key)
        if value and _is_helix_path(value):
            env.pop(key, None)

    for key in list(env):
        if not key.startswith("HELIX_"):
            continue
        if any(hint in key.upper() for hint in _SECRET_ENV_HINTS):
            env.pop(key, None)

    if sandbox:
        env["HELIX_SANDBOX"] = "1"

    return env


def resolve_working_dir(
    working_dir: Optional[str],
    *,
    workspace_dir: Optional[str] = None,
) -> str:
    """Resolve a possibly relative working directory against the user workspace."""

    base = Path(workspace_dir).expanduser() if workspace_dir else Path.home()
    if not working_dir:
        return str(base)
    candidate = Path(os.path.expanduser(str(working_dir)))
    if not candidate.is_absolute():
        candidate = base / candidate
    return str(candidate.resolve())


def describe_environment(executable: ResolvedExecutable, cwd: str) -> Dict[str, str]:
    """Small, UI-friendly description of the chosen execution environment."""

    return {
        "interpreter": executable.path,
        "interpreter_origin": executable.origin,
        "cwd": cwd,
    }
