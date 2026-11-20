"""Captura y enumeración de ventanas en macOS (no verificado en este equipo)."""

from __future__ import annotations

import logging
import os
import subprocess
import tempfile
from typing import Any

from ...coordinates import MonitorInfo, Rect
from ...errors import BackendUnavailable, ElementNotFound
from ...models import CaptureFrame, WindowInfo
from ...visual import image_digest, image_size, region_hashes

logger = logging.getLogger(__name__)

_WINDOW_PREFIX = "mac:"


def parse_window_id(window_id: str) -> tuple[int, int]:
    value = str(window_id or "").strip()
    if not value.startswith(_WINDOW_PREFIX):
        raise ElementNotFound(
            f"El identificador de ventana '{value}' no es de macOS."
        )
    parts = value[len(_WINDOW_PREFIX):].split(":")
    if len(parts) != 2:
        raise ElementNotFound(f"Identificador de ventana inválido: {value}")
    try:
        pid, index = int(parts[0]), int(parts[1])
    except ValueError as error:
        raise ElementNotFound(f"Identificador de ventana inválido: {value}") from error
    if pid <= 0 or index < 0:
        raise ElementNotFound(f"Identificador de ventana inválido: {value}")
    return pid, index


def make_window_id(pid: int, index: int) -> str:
    return f"{_WINDOW_PREFIX}{int(pid)}:{int(index)}"


class MacScreen:
    """Ventanas y capturas mediante CoreGraphics y ``screencapture``."""

    def __init__(self) -> None:
        self._window_cache: dict[str, dict[str, Any]] = {}

    @staticmethod
    def quartz() -> Any:
        try:
            import Quartz  # type: ignore
        except ImportError as error:  # pragma: no cover - requiere macOS
            raise BackendUnavailable(
                "La enumeración de ventanas requiere pyobjc (Quartz)."
            ) from error
        return Quartz

    def _raw_windows(self) -> list[dict[str, Any]]:
        quartz = self.quartz()
        options = (
            quartz.kCGWindowListOptionOnScreenOnly
            | quartz.kCGWindowListExcludeDesktopElements
        )
        try:
            items = quartz.CGWindowListCopyWindowInfo(options, quartz.kCGNullWindowID)
        except Exception as error:  # pragma: no cover
            raise BackendUnavailable(
                f"No se pudo enumerar ventanas de macOS: {error}"
            ) from error
        windows: list[dict[str, Any]] = []
        for item in items or []:
            try:
                layer = int(item.get("kCGWindowLayer", 0))
                if layer != 0:
                    continue
                owner = str(item.get("kCGWindowOwnerName", "") or "")
                title = str(item.get("kCGWindowName", "") or "").strip()
                if not title or title.casefold().startswith("helix"):
                    continue
                if owner.casefold().startswith("helix"):
                    continue
                bounds = item.get("kCGWindowBounds") or {}
                width = int(bounds.get("Width", 0))
                height = int(bounds.get("Height", 0))
                if width <= 0 or height <= 0:
                    continue
                windows.append(
                    {
                        "pid": int(item.get("kCGWindowOwnerPID", 0) or 0),
                        "owner": owner,
                        "title": title,
                        "number": int(item.get("kCGWindowNumber", 0) or 0),
                        "bounds": Rect(
                            int(bounds.get("X", 0)),
                            int(bounds.get("Y", 0)),
                            width,
                            height,
                        ),
                    }
                )
            except Exception:
                continue
        return windows

    def list_windows(self, *, limit: int = 60) -> list[WindowInfo]:
        grouped: dict[int, int] = {}
        result: list[WindowInfo] = []
        for item in self._raw_windows()[: max(1, int(limit))]:
            pid = int(item["pid"])
            index = grouped.get(pid, 0)
            grouped[pid] = index + 1
            window_id = make_window_id(pid, index)
            self._window_cache[window_id] = item
            result.append(
                WindowInfo(
                    window_id=window_id,
                    pid=pid,
                    app=str(item["owner"])[:120],
                    title=str(item["title"])[:200],
                    bounds=item["bounds"],
                    is_foreground=False,
                    is_minimized=False,
                    is_visible=True,
                )
            )
        return result

    def get_window(self, window_id: str) -> WindowInfo:
        pid, index = parse_window_id(window_id)
        candidates = [
            item for item in self._raw_windows() if int(item["pid"]) == pid
        ]
        if index >= len(candidates):
            raise ElementNotFound(
                f"La ventana {window_id} ya no existe; vuelve a enumerar."
            )
        item = candidates[index]
        self._window_cache[window_id] = item
        return WindowInfo(
            window_id=window_id,
            pid=pid,
            app=str(item["owner"])[:120],
            title=str(item["title"])[:200],
            bounds=item["bounds"],
            is_foreground=False,
            is_minimized=False,
            is_visible=True,
        )

    def window_number(self, window_id: str) -> int:
        pid, index = parse_window_id(window_id)
        candidates = [
            int(item["number"])
            for item in self._raw_windows()
            if int(item["pid"]) == pid
        ]
        if index >= len(candidates):
            raise ElementNotFound(f"La ventana {window_id} ya no existe.")
        return candidates[index]

    def capture(self, *, window_id: str | None = None) -> CaptureFrame:
        if window_id:
            window = self.get_window(window_id)
            number = self.window_number(window_id)
            image = self._screencapture(["-l", str(number)])
            target, bounds, method = "window", window.bounds, "screencapture-window"
        else:
            image = self._screencapture([])
            monitors = self.monitors()
            primary = next((item for item in monitors if item.is_primary), None)
            bounds = primary.bounds if primary else Rect(0, 0, 0, 0)
            target, method = "monitor", "screencapture"
        width, height = image_size(image)
        if width <= 0 or height <= 0:
            raise BackendUnavailable(
                "La captura de macOS está vacía; revisa el permiso de grabación "
                "de pantalla."
            )
        return CaptureFrame(
            image=image,
            mime_type="image/png",
            width=width,
            height=height,
            bounds=bounds,
            target=target,
            method=method,
            digest=image_digest(image),
            region_hashes=region_hashes(image),
        )

    @staticmethod
    def _screencapture(arguments: list[str]) -> bytes:
        handle, path = tempfile.mkstemp(prefix="helix-cu-", suffix=".png")
        os.close(handle)
        try:
            command = ["screencapture", "-x", "-o", "-t", "png", *arguments, path]
            completed = subprocess.run(
                command,
                capture_output=True,
                timeout=20,
                check=False,
            )
            if completed.returncode != 0:
                raise BackendUnavailable(
                    "screencapture falló; falta el permiso de grabación de "
                    f"pantalla o la ventana no es capturable: "
                    f"{completed.stderr.decode('utf-8', 'replace')[:200]}"
                )
            with open(path, "rb") as file:
                return file.read()
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def monitors(self) -> list[MonitorInfo]:
        try:
            import AppKit  # type: ignore
        except ImportError:  # pragma: no cover
            return []
        result: list[MonitorInfo] = []
        primary = AppKit.NSScreen.mainScreen()
        primary_frame = primary.frame() if primary is not None else None
        fallback_origin = (0.0, 0.0)
        if primary_frame is not None:
            fallback_origin = (float(primary_frame.origin.x), float(primary_frame.origin.y))
        for index, screen in enumerate(AppKit.NSScreen.screens()):
            frame = screen.frame()
            visible = screen.visibleFrame()
            scale = float(screen.backingScaleFactor())
            result.append(
                MonitorInfo(
                    index=index,
                    display_id=f"mac-mon-{index}",
                    name=str(screen.localizedName() or f"Display {index}"),
                    bounds=Rect(
                        int(round(frame.origin.x)),
                        int(round(fallback_origin[1] - frame.origin.y - frame.size.height)),
                        int(round(frame.size.width)),
                        int(round(frame.size.height)),
                    ),
                    work_area=Rect(
                        int(round(visible.origin.x)),
                        int(round(fallback_origin[1] - visible.origin.y - visible.size.height)),
                        int(round(visible.size.width)),
                        int(round(visible.size.height)),
                    ),
                    scale=scale,
                    is_primary=bool(index == 0),
                )
            )
        return result
