"""Feedback visual del Computer Use Runtime.

El cursor dibujado es un *espejo* del cursor físico real: nunca se mueve de
forma independiente. Este módulo publica eventos para el overlay de Electron,
calcula rectángulos lógicos multi-monitor/DPI y mantiene estados visuales
separados del estado lógico del runtime.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

from .geometry import CoordinateMapper, Display, Rect, WindowBounds
from .states import RuntimeState

logger = logging.getLogger(__name__)


class CursorVisualState(str, Enum):
    IDLE = "idle"
    MOVE = "move"
    TARGET = "target"
    CLICK = "click"
    DOUBLE_CLICK = "double_click"
    RIGHT_CLICK = "right_click"
    DRAG_START = "drag_start"
    DRAG_END = "drag_end"
    TYPING = "typing"
    WAIT = "wait"
    ERROR = "error"
    CANCEL = "cancel"
    RELEASE = "release"


@dataclass
class FeedbackEvent:
    """Evento enviado al overlay/renderer de Electron."""

    kind: str
    payload: dict[str, Any]
    timestamp: str = field(
        default_factory=lambda: __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat()
    )

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "payload": self.payload, "timestamp": self.timestamp}


class VisualFeedback:
    """Publica el estado visual sin poseer ventanas ni hooks."""

    def __init__(
        self,
        native: Any | None = None,
        displays: list[Display] | None = None,
        emitter: Callable[[FeedbackEvent], None] | None = None,
    ) -> None:
        self.native = native
        self.displays = displays or []
        self.emitter = emitter
        self.physical_cursor: tuple[int, int] | None = None
        self.logical_cursor: tuple[float, float] | None = None
        self.cursor_state = CursorVisualState.IDLE
        self.runtime_state = RuntimeState.IDLE
        self.frame: dict[str, Any] | None = None
        self.card_visible = False
        self.last_pulse: dict[str, Any] | None = None
        self.warning: str = ""

    def set_emitter(self, emitter: Callable[[FeedbackEvent], None] | None) -> None:
        self.emitter = emitter

    def _emit(self, kind: str, **payload: Any) -> None:
        if self.emitter is None:
            return
        try:
            self.emitter(FeedbackEvent(kind=kind, payload=payload))
        except Exception:
            logger.debug("Emitter de feedback falló", exc_info=True)

    # --- cursor ----------------------------------------------------------

    def sync_physical_cursor(self) -> tuple[int, int] | None:
        """Lee el cursor real y actualiza el espejo visual."""

        if self.native is None:
            return None
        try:
            point = self.native.cursor_position()
        except Exception:
            return None
        self.update_cursor(point, self.cursor_state)
        return point

    def update_cursor(
        self,
        point: tuple[int, int],
        state: CursorVisualState | str = CursorVisualState.MOVE,
    ) -> None:
        x, y = int(point[0]), int(point[1])
        self.physical_cursor = (x, y)
        display = self._display_for((x, y))
        self.logical_cursor = CoordinateMapper.physical_to_logical(
            (x, y), display
        )
        visual_state = (
            state if isinstance(state, CursorVisualState) else CursorVisualState(str(state))
        )
        self.cursor_state = visual_state
        self._emit(
            "cursor",
            physical={"x": x, "y": y},
            logical={"x": self.logical_cursor[0], "y": self.logical_cursor[1]},
            state=visual_state.value,
            display_id=(display.id if display else None),
        )

    def pulse(self, kind: str) -> None:
        """Animación breve: el overlay decide la duración exacta."""

        mapping: dict[str, CursorVisualState] = {
            "idle": CursorVisualState.IDLE,
            "click": CursorVisualState.CLICK,
            "double_click": CursorVisualState.DOUBLE_CLICK,
            "right_click": CursorVisualState.RIGHT_CLICK,
            "drag_start": CursorVisualState.DRAG_START,
            "drag_end": CursorVisualState.DRAG_END,
            "typing": CursorVisualState.TYPING,
            "wait": CursorVisualState.WAIT,
            "error": CursorVisualState.ERROR,
            "cancel": CursorVisualState.CANCEL,
            "release": CursorVisualState.RELEASE,
        }
        state = mapping.get(kind, CursorVisualState.TARGET)
        self.cursor_state = state
        self.last_pulse = {"kind": kind, "at": time.time()}
        self._emit("pulse", animation=kind, state=state.value, duration_ms=220)

    def target_detected(self, bbox: Rect, confidence: float) -> None:
        self.cursor_state = CursorVisualState.TARGET
        self._emit(
            "target",
            bbox=bbox.to_dict(),
            confidence=round(confidence, 4),
            state=CursorVisualState.TARGET.value,
        )

    # --- frame y tarjeta --------------------------------------------------

    def set_frame(
        self,
        *,
        window: WindowBounds | None = None,
        region: Rect | None = None,
        warning: str = "",
    ) -> None:
        rect = window.bounds if window is not None else region
        if rect is None:
            self.frame = None
            self.warning = warning
            self._emit("frame", visible=False, warning=warning)
            return
        display = CoordinateMapper.display_for_rect(self.displays, rect)
        p1 = CoordinateMapper.physical_to_logical((rect.x, rect.y), display)
        p2 = CoordinateMapper.physical_to_logical((rect.right, rect.bottom), display)
        logical = Rect(
            int(round(p1[0])),
            int(round(p1[1])),
            max(1, int(round(p2[0] - p1[0]))),
            max(1, int(round(p2[1] - p1[1]))),
        )
        self.warning = warning
        self.frame = {
            "visible": True,
            "physical": rect.to_dict(),
            "logical": logical.to_dict(),
            "display_id": (display.id if display else None),
            "warning": warning,
        }
        self._emit("frame", **self.frame)

    def show_card(self, text: str = "ESC para salir") -> None:
        self.card_visible = True
        self._emit("card", visible=True, text=text, exit_button=True)

    def hide_card(self) -> None:
        self.card_visible = False
        self._emit("card", visible=False)

    def show_warning(self, reason: str) -> None:
        self.warning = reason[:200]
        self._emit("warning", reason=self.warning)

    # --- ciclo de vida ---------------------------------------------------

    def set_runtime_state(self, state: RuntimeState | str) -> None:
        value = state if isinstance(state, RuntimeState) else RuntimeState(str(state))
        self.runtime_state = value
        self._emit("state", state=value.value)

    def release(self) -> None:
        """Quita frame, tarjeta y estados speciales; devuelve el control al usuario."""

        self.cursor_state = CursorVisualState.RELEASE
        self.frame = None
        self.warning = ""
        self.hide_card()
        self._emit("frame", visible=False)
        self._emit("cursor", state=CursorVisualState.RELEASE.value, released=True)

    def snapshot(self) -> dict[str, Any]:
        return {
            "physical_cursor": list(self.physical_cursor or ()),
            "logical_cursor": list(self.logical_cursor or ()),
            "cursor_state": self.cursor_state.value,
            "runtime_state": self.runtime_state.value,
            "frame": self.frame,
            "card_visible": self.card_visible,
            "warning": self.warning,
            "last_pulse": self.last_pulse,
        }

    # --- auxiliares ------------------------------------------------------

    def _display_for(self, point: tuple[int, int]) -> Display | None:
        return CoordinateMapper.display_for_point(self.displays, point)
