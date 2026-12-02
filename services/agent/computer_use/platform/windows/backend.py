"""Adaptador Windows del Computer Use Engine."""

from __future__ import annotations

import importlib.util
import logging
import time
from typing import Any, Callable

from ...coordinates import MonitorInfo
from ...errors import (
    ActionFailed,
    BackendUnavailable,
    ElementNotFound,
    PatternUnavailable,
    UnsafeAction,
)
from ...models import (
    ActionKind,
    ActionRequest,
    CaptureFrame,
    ElementInfo,
    Mechanism,
    PermissionStatus,
    WindowInfo,
)
from ...tree import ElementRecord, RawNode
from ..base import ExecutionResult, PlatformBackend
from .accessibility import WindowsAccessibility
from .input import (
    SendInputAccessDenied,
    click as native_click,
    cursor_position,
    drag as native_drag,
    move_cursor,
    press_key as native_press_key,
    scroll as native_scroll,
    type_text as native_type_text,
)
from .screen import WindowsScreen, parse_window_id

logger = logging.getLogger(__name__)

_SEMANTIC_VALUE_ACTIONS = {
    ActionKind.SET_VALUE,
    ActionKind.TYPE_TEXT,
}


class WindowsBackend(PlatformBackend):
    """Windows real: UIA primero, SendInput solo con autorización explícita."""

    platform_name = "windows"

    def __init__(
        self,
        *,
        screen: WindowsScreen | None = None,
        accessibility: WindowsAccessibility | None = None,
        max_elements: int = 120,
        max_depth: int = 8,
        snapshot_ttl_s: float = 20.0,
        restore_cursor: bool = False,
    ) -> None:
        super().__init__(
            max_elements=max_elements,
            max_depth=max_depth,
            snapshot_ttl_s=snapshot_ttl_s,
        )
        self.screen = screen or WindowsScreen()
        self.accessibility = accessibility or WindowsAccessibility()
        self.restore_cursor = bool(restore_cursor)

    # --- Disponibilidad ------------------------------------------------
    def available(self) -> bool:
        return (
            importlib.util.find_spec("win32gui") is not None
            and importlib.util.find_spec("uiautomation") is not None
        )

    def permissions(self) -> list[PermissionStatus]:
        def check(module: str, label: str, guidance: str) -> PermissionStatus:
            present = importlib.util.find_spec(module) is not None
            return PermissionStatus(
                name=label,
                granted=present,
                required=module in {"win32gui", "uiautomation"},
                detail=(
                    f"Dependencia '{module}' disponible."
                    if present
                    else f"Dependencia '{module}' no instalada."
                ),
                guidance=guidance if not present else "",
            )

        return [
            check(
                "win32gui",
                "pywin32",
                "Instala pywin32 para enumerar y capturar ventanas.",
            ),
            check(
                "uiautomation",
                "UI Automation",
                "Instala uiautomation para la vía semántica principal.",
            ),
            check(
                "mss",
                "captura de monitor",
                "Instala mss para capturar el monitor.",
            ),
            check(
                "PIL",
                "Pillow",
                "Instala Pillow para codificar capturas PNG.",
            ),
        ]

    # --- Ventanas ------------------------------------------------------
    def list_windows(self, *, limit: int = 60) -> list[WindowInfo]:
        self.require_ready()
        return self.screen.list_windows(limit=limit)

    def get_window(self, window_id: str) -> WindowInfo:
        self.require_ready()
        return self.screen.get_window(window_id)

    def capture(self, *, window_id: str | None = None) -> CaptureFrame:
        self.require_ready()
        return self.screen.capture(window_id=window_id)

    def monitors(self) -> list[MonitorInfo]:
        self.require_ready()
        return self.screen.monitors()

    def collect_nodes(self, window_id: str) -> list[RawNode]:
        self.require_ready()
        hwnd = parse_window_id(window_id)
        return self.accessibility.collect(
            hwnd,
            max_nodes=max(60, self.builder.max_elements * 3),
        )

    def element_state(self, record: ElementRecord) -> ElementInfo | None:
        hwnd = parse_window_id(record.window_id)
        try:
            control = self.accessibility.resolve(hwnd, record)
            return self.accessibility.element_info(control, record)
        except Exception:
            return None

    # --- Mecanismos ----------------------------------------------------
    def supported_mechanisms(
        self,
        request: ActionRequest,
        record: ElementRecord | None,
    ) -> set[Mechanism]:
        available: set[Mechanism] = set()
        if request.kind in {ActionKind.TYPE_TEXT, ActionKind.PRESS_KEY}:
            available.add(Mechanism.KEYBOARD)
        if request.kind in {
            ActionKind.CLICK,
            ActionKind.DOUBLE_CLICK,
            ActionKind.RIGHT_CLICK,
            ActionKind.SCROLL,
            ActionKind.DRAG,
        }:
            available.add(Mechanism.MOUSE)
        if record is not None:
            if (
                request.kind in _SEMANTIC_VALUE_ACTIONS
                and "value" not in record.actions
            ):
                # Sin ValuePattern la escritura semántica no es posible; se
                # ofrece el teclado como respaldo sujeto a autorización.
                if request.kind is ActionKind.SET_VALUE:
                    available.add(Mechanism.KEYBOARD)
            else:
                available.add(Mechanism.ACCESSIBILITY)
        return available

    def _execute(
        self,
        request: ActionRequest,
        mechanism: Mechanism,
        record: ElementRecord | None,
        allow_physical_input: bool,
        cancelled: Callable[[], bool] | None = None,
    ) -> ExecutionResult:
        self.require_ready()
        if mechanism is Mechanism.ACCESSIBILITY:
            try:
                return self._execute_accessibility(request, record)
            except PatternUnavailable as error:
                if not allow_physical_input:
                    raise
                fallback = self._physical_fallback(
                    request,
                    record,
                    reason=str(error),
                    cancelled=cancelled,
                )
                if fallback is not None:
                    return fallback
                raise
        if mechanism in {Mechanism.KEYBOARD}:
            return self._execute_keyboard(
                request, record, allow_physical_input, cancelled=cancelled
            )
        if mechanism is Mechanism.MOUSE:
            return self._execute_mouse(
                request, record, allow_physical_input, cancelled=cancelled
            )
        raise PatternUnavailable(f"Mecanismo no soportado: {mechanism.value}")

    # --- Accesibilidad -------------------------------------------------
    def _execute_accessibility(
        self,
        request: ActionRequest,
        record: ElementRecord | None,
    ) -> ExecutionResult:
        if record is None:
            raise PatternUnavailable(
                "La acción semántica requiere un element_id de la instantánea."
            )
        hwnd = parse_window_id(record.window_id)
        control = self.accessibility.resolve(hwnd, record)
        if request.kind is ActionKind.READ_TEXT:
            text = self.accessibility.read_text(control)
            return ExecutionResult(
                mechanism=Mechanism.ACCESSIBILITY,
                performed=True,
                message="Texto leído con TextPattern.",
                point=record.bounds.center if not record.bounds.is_empty else None,
                data={"pattern": "text", "text": text},
            )
        foreground_before = _foreground_window()
        pattern = self.accessibility.perform(control, request)
        foreground_after = _foreground_window()
        self.store.invalidate_window(record.window_id)
        return ExecutionResult(
            mechanism=Mechanism.ACCESSIBILITY,
            performed=True,
            message=f"Acción ejecutada con el patrón {pattern}.",
            focus_changed=foreground_before != foreground_after,
            point=record.bounds.center if not record.bounds.is_empty else None,
            data={"pattern": pattern},
        )

    # --- Teclado -------------------------------------------------------
    def _execute_keyboard(
        self,
        request: ActionRequest,
        record: ElementRecord | None,
        allow_physical_input: bool,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> ExecutionResult:
        if not allow_physical_input:
            raise UnsafeAction(
                "El teclado comparte la entrada del usuario y requiere "
                "allow_physical_input=true."
            )
        window_id = request.window_id or (record.window_id if record else None)
        if not window_id:
            raise ActionFailed("La acción de teclado necesita una ventana objetivo.")
        hwnd = parse_window_id(window_id)
        focus_changed = _focus_window(hwnd)
        control = None
        if record is not None:
            try:
                control = self.accessibility.resolve(hwnd, record)
                self.accessibility.focus(control)
            except Exception:
                control = None
        data: dict[str, Any] = {"physical_keyboard": True}
        mechanism_used = Mechanism.KEYBOARD
        if request.kind is ActionKind.TYPE_TEXT or (
            request.kind in _SEMANTIC_VALUE_ACTIONS and request.text
        ):
            if not request.text:
                raise ActionFailed("La acción de escritura no incluye texto.")
            try:
                native_type_text(request.text, hwnd=hwnd, cancelled=cancelled)
                message = "Texto escrito con SendInput Unicode."
            except SendInputAccessDenied:
                if control is None or record is None:
                    raise
                pattern = self.accessibility.perform(
                    control,
                    ActionRequest(
                        kind=ActionKind.SET_VALUE,
                        window_id=window_id,
                        element_id=record.element_id,
                        text=request.text,
                    ),
                )
                mechanism_used = Mechanism.ACCESSIBILITY
                data = {"physical_keyboard": False, "pattern": pattern, "fallback_from": "sendinput_uipi"}
                message = f"Texto escrito con el patrón {pattern} (respaldo UIPI)."
        elif request.kind is ActionKind.PRESS_KEY:
            if not request.key:
                raise ActionFailed("La acción de tecla no incluye una tecla.")
            native_press_key(request.key, hwnd=hwnd, cancelled=cancelled)
            message = f"Tecla {request.key} enviada con SendInput."
        else:
            raise PatternUnavailable(
                f"El teclado no puede ejecutar {request.kind.value}."
            )
        self.store.invalidate_window(window_id)
        return ExecutionResult(
            mechanism=mechanism_used,
            performed=True,
            message=message,
            focus_changed=focus_changed,
            data=data,
        )

    # --- Ratón ---------------------------------------------------------
    def _execute_mouse(
        self,
        request: ActionRequest,
        record: ElementRecord | None,
        allow_physical_input: bool,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> ExecutionResult:
        if not allow_physical_input:
            raise UnsafeAction(
                "El ratón mueve el cursor físico del usuario y requiere "
                "allow_physical_input=true."
            )
        window_id = request.window_id or (record.window_id if record else None)
        window = self.get_window(window_id) if window_id else None
        point = self._target_point(request, record, window)
        if point is None:
            raise ActionFailed("No hay coordenadas ni elemento para el clic.")
        before = cursor_position()
        focus_changed = False
        if request.kind == ActionKind.DRAG:
            from_point = (
                (int(request.from_x), int(request.from_y))
                if request.from_x is not None and request.from_y is not None
                else point
            )
            to_point = (
                (int(request.to_x), int(request.to_y))
                if request.to_x is not None and request.to_y is not None
                else point
            )
            native_drag(from_point, to_point, duration=0.4, cancelled=cancelled)
            message = "Arrastre ejecutado con SendInput."
        elif request.kind is ActionKind.SCROLL:
            native_scroll(
                point[0],
                point[1],
                direction=request.direction,
                amount=request.amount or 3,
                cancelled=cancelled,
            )
            message = "Desplazamiento ejecutado con la rueda."
        else:
            native_click(
                point[0],
                point[1],
                button=request.button,
                double=request.kind is ActionKind.DOUBLE_CLICK,
                cancelled=cancelled,
            )
            if request.kind is ActionKind.RIGHT_CLICK:
                message = "Clic derecho ejecutado con SendInput."
            elif request.kind is ActionKind.DOUBLE_CLICK:
                message = "Doble clic ejecutado con SendInput."
            else:
                message = "Clic ejecutado con SendInput."
        if self.restore_cursor:
            try:
                move_cursor(*before)
            except Exception:
                logger.debug("No se pudo restaurar el cursor físico.")
        if window_id:
            self.store.invalidate_window(window_id)
        return ExecutionResult(
            mechanism=Mechanism.MOUSE,
            performed=True,
            message=message,
            focus_changed=focus_changed,
            cursor_moved=True,
            point=point,
            data={"physical_mouse": True, "cursor_before": list(before)},
        )

    def _physical_fallback(
        self,
        request: ActionRequest,
        record: ElementRecord | None,
        *,
        reason: str,
        cancelled: Callable[[], bool] | None = None,
    ) -> ExecutionResult | None:
        if request.kind in {ActionKind.TYPE_TEXT, ActionKind.SET_VALUE}:
            result = self._execute_keyboard(
                request, record, True, cancelled=cancelled
            )
            return ExecutionResult(
                mechanism=result.mechanism,
                performed=result.performed,
                message=f"{result.message} (respaldo: {reason})",
                focus_changed=result.focus_changed,
                cursor_moved=result.cursor_moved,
                point=result.point,
                data={**result.data, "fallback_from": "accessibility"},
            )
        if request.kind in {
            ActionKind.CLICK,
            ActionKind.DOUBLE_CLICK,
            ActionKind.RIGHT_CLICK,
            ActionKind.SCROLL,
        }:
            result = self._execute_mouse(request, record, True, cancelled=cancelled)
            return ExecutionResult(
                mechanism=result.mechanism,
                performed=result.performed,
                message=f"{result.message} (respaldo: {reason})",
                focus_changed=result.focus_changed,
                cursor_moved=result.cursor_moved,
                point=result.point,
                data={**result.data, "fallback_from": "accessibility"},
            )
        return None

    def _target_point(
        self,
        request: ActionRequest,
        record: ElementRecord | None,
        window: WindowInfo | None,
    ) -> tuple[int, int] | None:
        if request.from_x is not None and request.from_y is not None:
            return (int(request.from_x), int(request.from_y))
        if record is not None and not record.bounds.is_empty:
            return record.bounds.center
        if window is not None and not window.bounds.is_empty:
            return window.bounds.center
        return None


def _foreground_window() -> int:
    try:
        import win32gui

        return int(win32gui.GetForegroundWindow())
    except Exception:
        return 0


def _focus_window(hwnd: int) -> bool:
    """Trae una ventana al frente; devuelve ``True`` si cambió el primer plano."""
    try:
        import win32gui
        import win32process

        foreground = int(win32gui.GetForegroundWindow())
        if foreground == int(hwnd):
            return False
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, 9)  # SW_RESTORE
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        if int(win32gui.GetForegroundWindow()) != int(hwnd):
            # Windows puede bloquear el cambio de primer plano; se adjunta la
            # entrada del hilo actual para completar el intento.
            current = win32api_thread_id()
            target = int(win32process.GetWindowThreadProcessId(hwnd)[0])
            if current and target and current != target:
                import ctypes

                user32 = ctypes.windll.user32  # type: ignore[attr-defined]
                user32.AttachThreadInput(current, target, True)
                try:
                    try:
                        win32gui.BringWindowToTop(hwnd)
                    except Exception:
                        pass
                    win32gui.SetForegroundWindow(hwnd)
                finally:
                    user32.AttachThreadInput(current, target, False)
        time.sleep(0.05)
        return int(win32gui.GetForegroundWindow()) != foreground
    except Exception:
        return False


def win32api_thread_id() -> int:
    try:
        import win32api

        return int(win32api.GetCurrentThreadId())
    except Exception:
        return 0
