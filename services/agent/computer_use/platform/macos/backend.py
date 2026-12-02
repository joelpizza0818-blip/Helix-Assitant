"""Adaptador macOS del Computer Use Engine (implementado, no verificado)."""

from __future__ import annotations

import importlib.util
import logging
import time
from typing import Any, Callable

from ...coordinates import MonitorInfo
from ...errors import (
    ActionFailed,
    BackendUnavailable,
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
from .accessibility import MacAccessibility
from .input import (
    click as native_click,
    cursor_position,
    drag as native_drag,
    move_cursor,
    press_key as native_press_key,
    scroll as native_scroll,
    type_text as native_type_text,
)
from .screen import MacScreen, parse_window_id

logger = logging.getLogger(__name__)

_SEMANTIC_VALUE_ACTIONS = {ActionKind.SET_VALUE, ActionKind.TYPE_TEXT}


class MacOSBackend(PlatformBackend):
    """macOS real: AX primero, CoreGraphics solo con autorización explícita."""

    platform_name = "macos"

    def __init__(
        self,
        *,
        screen: MacScreen | None = None,
        accessibility: MacAccessibility | None = None,
        max_elements: int = 120,
        max_depth: int = 8,
        snapshot_ttl_s: float = 20.0,
        restore_cursor: bool = False,
        allow_pid_targeted_events: bool = False,
    ) -> None:
        super().__init__(
            max_elements=max_elements,
            max_depth=max_depth,
            snapshot_ttl_s=snapshot_ttl_s,
        )
        self.screen = screen or MacScreen()
        self.accessibility = accessibility or MacAccessibility()
        self.restore_cursor = bool(restore_cursor)
        # CGEventPostToPid no está verificado app por app; desactivado por defecto.
        self.allow_pid_targeted_events = bool(allow_pid_targeted_events)

    # --- Disponibilidad ------------------------------------------------
    def available(self) -> bool:
        return (
            importlib.util.find_spec("Quartz") is not None
            and importlib.util.find_spec("AppKit") is not None
        )

    def permissions(self) -> list[PermissionStatus]:
        statuses: list[PermissionStatus] = []
        try:
            import Quartz  # type: ignore
        except ImportError:
            return [
                PermissionStatus(
                    name="pyobjc",
                    granted=False,
                    required=True,
                    detail="pyobjc (Quartz/AppKit) no está instalado.",
                    guidance=(
                        "Instala pyobjc para habilitar Computer Use en macOS."
                    ),
                )
            ]
        accessible = False
        try:
            accessible = bool(Quartz.AXIsProcessTrusted())
        except Exception:
            accessible = False
        statuses.append(
            PermissionStatus(
                name="Accesibilidad (TCC)",
                granted=accessible,
                required=True,
                detail=(
                    "HELIX puede leer y accionar controles AX."
                    if accessible
                    else "HELIX no está autorizado en Accesibilidad."
                ),
                guidance=(
                    ""
                    if accessible
                    else (
                        "Abre Ajustes del Sistema > Privacidad y seguridad > "
                        "Accesibilidad y activa HELIX."
                    )
                ),
            )
        )
        screen_granted = False
        try:
            checker = getattr(Quartz, "CGPreflightScreenCaptureAccess", None)
            screen_granted = bool(checker()) if callable(checker) else False
        except Exception:
            screen_granted = False
        statuses.append(
            PermissionStatus(
                name="Grabación de pantalla (TCC)",
                granted=screen_granted,
                required=False,
                detail=(
                    "La captura de pantalla está autorizada."
                    if screen_granted
                    else "La captura puede fallar o devolver una imagen vacía."
                ),
                guidance=(
                    ""
                    if screen_granted
                    else (
                        "Abre Ajustes del Sistema > Privacidad y seguridad > "
                        "Grabación de pantalla y activa HELIX."
                    )
                ),
            )
        )
        return statuses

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
        pid, index = parse_window_id(window_id)
        return self.accessibility.collect(
            pid,
            index,
            max_nodes=max(60, self.builder.max_elements * 3),
        )

    def element_state(self, record: ElementRecord) -> ElementInfo | None:
        pid, index = parse_window_id(record.window_id)
        try:
            element = self.accessibility.resolve(pid, index, record)
            return self.accessibility.element_info(element, record)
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
            if self.allow_pid_targeted_events:
                available.add(Mechanism.NATIVE_INPUT)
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
        if mechanism in {Mechanism.KEYBOARD, Mechanism.NATIVE_INPUT}:
            return self._execute_keyboard(
                request,
                record,
                allow_physical_input,
                pid_targeted=mechanism is Mechanism.NATIVE_INPUT,
                cancelled=cancelled,
            )
        if mechanism is Mechanism.MOUSE:
            return self._execute_mouse(
                request, record, allow_physical_input, cancelled=cancelled
            )
        raise PatternUnavailable(f"Mecanismo no soportado en macOS: {mechanism.value}")

    def _execute_accessibility(
        self,
        request: ActionRequest,
        record: ElementRecord | None,
    ) -> ExecutionResult:
        if record is None:
            raise PatternUnavailable(
                "La acción semántica requiere un element_id de la instantánea."
            )
        pid, index = parse_window_id(record.window_id)
        element = self.accessibility.resolve(pid, index, record)
        if request.kind is ActionKind.READ_TEXT:
            text = self.accessibility.read_text(element)
            return ExecutionResult(
                mechanism=Mechanism.ACCESSIBILITY,
                performed=True,
                message="Texto leído con AXValue/AXTitle.",
                point=record.bounds.center if not record.bounds.is_empty else None,
                data={"pattern": "AXValue", "text": text},
            )
        pattern = self.accessibility.perform(element, request)
        self.store.invalidate_window(record.window_id)
        return ExecutionResult(
            mechanism=Mechanism.ACCESSIBILITY,
            performed=True,
            message=f"Acción ejecutada con {pattern}.",
            point=record.bounds.center if not record.bounds.is_empty else None,
            data={"pattern": pattern},
        )

    def _execute_keyboard(
        self,
        request: ActionRequest,
        record: ElementRecord | None,
        allow_physical_input: bool,
        *,
        pid_targeted: bool = False,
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
        pid, index = parse_window_id(window_id)
        focus_changed = False
        target_pid = pid if pid_targeted and self.allow_pid_targeted_events else None
        if target_pid is None:
            focus_changed = self._activate_app(pid)
            if record is not None:
                try:
                    element = self.accessibility.resolve(pid, index, record)
                    self.accessibility.focus(element)
                except Exception:
                    pass
        if request.kind is ActionKind.TYPE_TEXT:
            if not request.text:
                raise ActionFailed("La acción de escritura no incluye texto.")
            native_type_text(
                request.text, pid=target_pid, cancelled=cancelled
            )
            message = "Texto escrito con CGEvent."
        elif request.kind is ActionKind.PRESS_KEY:
            if not request.key:
                raise ActionFailed("La acción de tecla no incluye una tecla.")
            native_press_key(request.key, pid=target_pid, cancelled=cancelled)
            message = f"Tecla {request.key} enviada con CGEvent."
        elif request.kind in _SEMANTIC_VALUE_ACTIONS and request.text:
            native_type_text(
                request.text, pid=target_pid, cancelled=cancelled
            )
            message = "Texto escrito con CGEvent."
        else:
            raise PatternUnavailable(
                f"El teclado no puede ejecutar {request.kind.value}."
            )
        self.store.invalidate_window(window_id)
        return ExecutionResult(
            mechanism=Mechanism.NATIVE_INPUT if pid_targeted else Mechanism.KEYBOARD,
            performed=True,
            message=message,
            focus_changed=focus_changed,
            data={
                "physical_keyboard": True,
                "pid_targeted": bool(pid_targeted),
            },
        )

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
        if request.kind is ActionKind.DRAG:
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
            message = "Arrastre ejecutado con CGEvent."
        elif request.kind is ActionKind.SCROLL:
            native_scroll(
                point[0],
                point[1],
                direction=request.direction,
                amount=request.amount or 3,
                cancelled=cancelled,
            )
            message = "Desplazamiento ejecutado con CGEvent."
        else:
            native_click(
                point[0],
                point[1],
                button=request.button,
                double=request.kind is ActionKind.DOUBLE_CLICK,
                cancelled=cancelled,
            )
            message = "Clic ejecutado con CGEvent."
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
        elif request.kind in {
            ActionKind.CLICK,
            ActionKind.DOUBLE_CLICK,
            ActionKind.RIGHT_CLICK,
            ActionKind.SCROLL,
        }:
            result = self._execute_mouse(
                request, record, True, cancelled=cancelled
            )
        else:
            return None
        return ExecutionResult(
            mechanism=result.mechanism,
            performed=result.performed,
            message=f"{result.message} (respaldo: {reason})",
            focus_changed=result.focus_changed,
            cursor_moved=result.cursor_moved,
            point=result.point,
            data={**result.data, "fallback_from": "accessibility"},
        )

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

    @staticmethod
    def _activate_app(pid: int) -> bool:
        """Activa la app objetivo; no cambia el foco de un control concreto."""
        try:
            import AppKit  # type: ignore

            app = AppKit.NSRunningApplication.runningApplicationWithProcessId_(int(pid))
            if app is None:
                return False
            app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
            time.sleep(0.05)
            return True
        except Exception:
            return False
