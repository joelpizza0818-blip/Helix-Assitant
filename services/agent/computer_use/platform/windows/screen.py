"""Captura y enumeración de ventanas en Windows.

Reutiliza ``ScreenEngine`` para capturar una ventana concreta con
``PrintWindow`` (sin incluir ventanas superpuestas) y usa ``mss`` solo para el
monitor. No se implementa aquí Windows Graphics Capture: requeriría un
componente nativo que este proyecto no tiene; queda documentado como objetivo.
"""

from __future__ import annotations

import ctypes
import logging
from typing import Any

from ...coordinates import MonitorInfo, Rect
from ...errors import BackendUnavailable, ElementNotFound
from ...models import CaptureFrame, WindowInfo
from ...visual import image_digest, image_size, is_uniform_image, region_hashes

logger = logging.getLogger(__name__)

_WINDOW_PREFIX = "win:"
_PROTECTED_PROCESSES = {
    "logonui.exe",
    "consent.exe",
    "credentialuibroker.exe",
    "securityhealthsystray.exe",
    "lsass.exe",
}


_DPI_INITIALIZED = False


def ensure_dpi_aware() -> None:
    """Fija DPI awareness antes de consultar GetWindowRect o mss."""
    global _DPI_INITIALIZED
    if _DPI_INITIALIZED:
        return
    _DPI_INITIALIZED = True
    try:
        user32 = ctypes.windll.user32
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return
        if hasattr(ctypes.windll, "shcore"):
            # PROCESS_PER_MONITOR_DPI_AWARE = 2
            if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
                return
        if hasattr(user32, "SetProcessDPIAware"):
            user32.SetProcessDPIAware()
    except Exception:
        pass


class WindowsScreen:
    """Enumeración, geometría y captura de ventanas Windows."""

    def __init__(self, screen_engine: Any | None = None) -> None:
        self._screen_engine = screen_engine
        ensure_dpi_aware()

    # --- Dependencias --------------------------------------------------
    def _engine(self) -> Any:
        if self._screen_engine is None:
            try:
                from ....perception.screen_engine import ScreenEngine
            except ImportError:  # pragma: no cover - ejecución como paquete plano
                from perception.screen_engine import ScreenEngine  # type: ignore

            self._screen_engine = ScreenEngine()
        return self._screen_engine

    @staticmethod
    def _win32() -> tuple[Any, Any]:
        try:
            import win32gui
            import win32process
        except ImportError as error:  # pragma: no cover - depende de Windows
            raise BackendUnavailable(
                "La enumeración de ventanas requiere pywin32."
            ) from error
        return win32gui, win32process

    # --- Ventanas ------------------------------------------------------
    def list_windows(self, *, limit: int = 60) -> list[WindowInfo]:
        raw = self._engine().list_windows()
        windows: list[WindowInfo] = []
        for item in raw[: max(1, int(limit))]:
            try:
                windows.append(self._to_window(item))
            except Exception as error:  # Una ventana rara no invalida el listado.
                logger.debug("Ventana omitida del listado: %s", error)
        return windows

    def get_window(self, window_id: str) -> WindowInfo:
        hwnd = parse_window_id(window_id)
        win32gui, _win32process = self._win32()
        if not win32gui.IsWindow(hwnd):
            raise ElementNotFound(
                f"La ventana {window_id} ya no existe; vuelve a enumerar."
            )
        title = str(win32gui.GetWindowText(hwnd) or "").strip()
        if title.casefold().startswith("helix"):
            raise ElementNotFound(
                "Las ventanas de la interfaz de HELIX están excluidas."
            )
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        info = self._engine().get_window_info(hwnd)
        return WindowInfo(
            window_id=window_id,
            pid=int(info.get("pid") or 0),
            app=self._process_name(int(info.get("pid") or 0)),
            title=title[:200],
            bounds=Rect(
                int(left),
                int(top),
                max(0, int(right - left)),
                max(0, int(bottom - top)),
            ),
            is_foreground=bool(hwnd == win32gui.GetForegroundWindow()),
            is_minimized=bool(win32gui.IsIconic(hwnd)),
            is_visible=bool(win32gui.IsWindowVisible(hwnd)),
            is_protected=self._is_protected(int(info.get("pid") or 0)),
        )

    def _to_window(self, item: dict[str, Any]) -> WindowInfo:
        hwnd = int(item["window_handle"])
        pid = int(item.get("pid") or 0)
        bounds = item.get("bounds") or {}
        return WindowInfo(
            window_id=f"{_WINDOW_PREFIX}{hwnd}",
            pid=pid,
            app=self._process_name(pid),
            title=str(item.get("title") or "")[:200],
            bounds=Rect(
                int(bounds.get("x", 0)),
                int(bounds.get("y", 0)),
                max(0, int(bounds.get("width", 0))),
                max(0, int(bounds.get("height", 0))),
            ),
            is_foreground=bool(item.get("is_foreground")),
            is_minimized=bool(item.get("is_minimized")),
            is_visible=True,
            is_protected=self._is_protected(pid),
        )

    @staticmethod
    def _process_name(pid: int) -> str:
        if pid <= 0:
            return ""
        try:
            import psutil

            return str(psutil.Process(pid).name() or "")[:120]
        except Exception:
            return ""

    def _is_protected(self, pid: int) -> bool:
        name = self._process_name(pid).casefold()
        return bool(name and name in _PROTECTED_PROCESSES)

    # --- Captura -------------------------------------------------------
    def capture(self, *, window_id: str | None = None) -> CaptureFrame:
        if window_id:
            hwnd = parse_window_id(window_id)
            window = self.get_window(window_id)
            try:
                image = self._engine().capture_window(hwnd)
            except Exception as error:
                raise BackendUnavailable(
                    f"No se pudo capturar la ventana {window_id}: {error}"
                ) from error
            method = "printwindow"
            if window.is_foreground and is_uniform_image(image):
                # PrintWindow falla en silencio en algunas ventanas aceleradas.
                # Solo se rescata la región de una ventana en primer plano para
                # no sustituir el objetivo por otra ventana superpuesta.
                try:
                    fallback = self._engine().capture_region(
                        window.bounds.x,
                        window.bounds.y,
                        window.bounds.width,
                        window.bounds.height,
                    )
                    if not is_uniform_image(fallback):
                        image = fallback
                        method = "mss_foreground_crop"
                except Exception as error:  # pragma: no cover - depende de mss
                    logger.debug("No se pudo rescatar la captura de ventana: %s", error)
            width, height = image_size(image)
            return CaptureFrame(
                image=image,
                mime_type="image/png",
                width=width,
                height=height,
                bounds=window.bounds,
                target="window",
                method=method,
                digest=image_digest(image),
                region_hashes=region_hashes(image),
            )

        method = "mss"
        try:
            image = self._engine().capture_full()
        except Exception as error:
            logger.warning("capture_full() falló (%s); intentando fallback GDI/primer plano.", error)
            image = None
            gdi_fn = getattr(self._engine(), "_capture_desktop_gdi", None)
            if callable(gdi_fn):
                try:
                    image = gdi_fn()
                    method = "gdi_no_captureblt"
                except Exception as gdi_error:
                    logger.debug("Fallback GDI en WindowsScreen falló: %s", gdi_error)
            if image is None:
                try:
                    win32gui, _ = self._win32()
                    fg_hwnd = int(win32gui.GetForegroundWindow() or 0)
                    if fg_hwnd > 0:
                        return self.capture(window_id=f"{_WINDOW_PREFIX}{fg_hwnd}")
                except Exception as fg_error:
                    logger.debug("Fallback de ventana en primer plano falló: %s", fg_error)
                raise BackendUnavailable(
                    f"No se pudo capturar el monitor ni la ventana en primer plano: {error}"
                ) from error

        width, height = image_size(image)
        monitors = self.monitors()
        primary = next((item for item in monitors if item.is_primary), None)
        bounds = primary.bounds if primary else Rect(0, 0, width, height)
        return CaptureFrame(
            image=image,
            mime_type="image/png",
            width=width,
            height=height,
            bounds=bounds,
            target="monitor",
            method=method,
            digest=image_digest(image),
            region_hashes=region_hashes(image),
        )

    # --- Monitores -----------------------------------------------------
    def monitors(self) -> list[MonitorInfo]:
        try:
            import win32api
        except ImportError as error:  # pragma: no cover
            raise BackendUnavailable(
                "La geometría de monitores requiere pywin32."
            ) from error
        result: list[MonitorInfo] = []
        try:
            handles = win32api.EnumDisplayMonitors()
        except Exception:
            return result
        for index, handle in enumerate(handles):
            try:
                monitor_handle = handle[0]
                info = win32api.GetMonitorInfo(monitor_handle)
                left, top, right, bottom = info["Monitor"]
                work = info.get("Work") or info["Monitor"]
                flags = int(info.get("Flags", 0))
                scale = _monitor_scale(monitor_handle)
                result.append(
                    MonitorInfo(
                        index=index,
                        display_id=f"win-mon-{index}",
                        name=str(info.get("Device", f"Monitor {index}")),
                        bounds=Rect(left, top, right - left, bottom - top),
                        work_area=Rect(
                            work[0], work[1], work[2] - work[0], work[3] - work[1]
                        ),
                        scale=scale,
                        is_primary=bool(flags & 1),
                    )
                )
            except Exception:
                continue
        return result


def _monitor_scale(monitor_handle: object) -> float:
    try:
        dpi_x = ctypes.c_uint()
        dpi_y = ctypes.c_uint()
        res = ctypes.windll.shcore.GetDpiForMonitor(
            int(monitor_handle), 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)
        )
        if int(res) == 0 and dpi_x.value > 0:
            return round(float(dpi_x.value) / 96.0, 4)
    except Exception:
        pass
    try:
        dpi = int(ctypes.windll.user32.GetDpiForSystem())
        if dpi > 0:
            return round(float(dpi) / 96.0, 4)
    except Exception:
        pass
    return 1.0


def parse_window_id(window_id: str) -> int:
    value = str(window_id or "").strip()
    if not value.startswith(_WINDOW_PREFIX):
        raise ElementNotFound(
            f"El identificador de ventana '{value}' no es de Windows."
        )
    try:
        hwnd = int(value[len(_WINDOW_PREFIX):])
    except ValueError as error:
        raise ElementNotFound(f"Identificador de ventana inválido: {value}") from error
    if hwnd <= 0:
        raise ElementNotFound(f"Identificador de ventana inválido: {value}")
    return hwnd


def make_window_id(hwnd: int) -> str:
    return f"{_WINDOW_PREFIX}{int(hwnd)}"
