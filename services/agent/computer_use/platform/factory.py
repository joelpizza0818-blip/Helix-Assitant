"""Selección del adaptador según el sistema operativo real."""

from __future__ import annotations

import platform
from typing import Any

from ..errors import PlatformUnsupported
from .base import PlatformBackend


def current_platform() -> str:
    system = platform.system().lower()
    if system == "windows":
        return "windows"
    if system == "darwin":
        return "macos"
    return system or "unknown"


def platform_supported(value: str | None = None) -> bool:
    return (value or current_platform()) in {"windows", "macos"}


def create_backend(settings: dict[str, Any] | None = None) -> PlatformBackend:
    """Crea el adaptador sin importar código nativo del otro sistema."""
    settings = settings or {}
    name = current_platform()
    options = {
        "max_elements": _bounded_int(settings.get("computer_use_max_elements"), 120, 20, 400),
        "max_depth": _bounded_int(settings.get("computer_use_max_depth"), 8, 1, 20),
        "snapshot_ttl_s": _bounded_float(
            settings.get("computer_use_snapshot_ttl_s"), 20.0, 1.0, 300.0
        ),
        "restore_cursor": settings.get("computer_use_restore_cursor") is True,
    }
    if name == "windows":
        from .windows.backend import WindowsBackend

        return WindowsBackend(**options)
    if name == "macos":
        from .macos.backend import MacOSBackend

        options["allow_pid_targeted_events"] = (
            settings.get("computer_use_macos_pid_events") is True
        )
        return MacOSBackend(**options)
    raise PlatformUnsupported(
        f"Computer Use no admite '{name}'. Solo Windows y macOS."
    )


def _bounded_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return max(minimum, min(maximum, value))


def _bounded_float(value: Any, default: float, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return max(minimum, min(maximum, float(value)))
