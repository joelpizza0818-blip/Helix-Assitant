"""Modelos comunes del Computer Use Engine.

Las herramientas devuelven siempre la misma forma en Windows y macOS. Las
diferencias de sistema se resuelven en los adaptadores; el planificador solo ve
ventanas, elementos, acciones y resultados tipados.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from .coordinates import Rect


class Mechanism(str, Enum):
    """Mecanismo usado para ejecutar una acción."""

    ACCESSIBILITY = "accessibility"
    APPLICATION_API = "application_api"
    NATIVE_INPUT = "native_input"
    KEYBOARD = "keyboard"
    MOUSE = "mouse"
    NONE = "none"


class ActionOutcome(str, Enum):
    """Resultado honesto de una acción."""

    VERIFIED = "verified"
    FAILED = "failed"
    UNVERIFIABLE = "unverifiable"


class ActionKind(str, Enum):
    """Acciones con contrato; no se acepta código arbitrario."""

    CLICK = "click"
    DOUBLE_CLICK = "double_click"
    RIGHT_CLICK = "right_click"
    SET_VALUE = "set_value"
    TYPE_TEXT = "type_text"
    PRESS_KEY = "press_key"
    SCROLL = "scroll"
    DRAG = "drag"
    FOCUS = "focus"
    INVOKE = "invoke"
    TOGGLE = "toggle"
    SELECT = "select"
    EXPAND = "expand"
    COLLAPSE = "collapse"
    READ_TEXT = "read_text"
    OPEN_MENU = "open_menu"
    RAISE = "raise"


@dataclass(frozen=True)
class WindowInfo:
    """Ventana nativa identificada de forma estable dentro de una tarea."""

    window_id: str
    pid: int
    app: str
    title: str
    bounds: Rect
    is_foreground: bool = False
    is_minimized: bool = False
    is_visible: bool = True
    is_elevated: bool = False
    is_protected: bool = False
    display_id: str | None = None
    scale: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_id": self.window_id,
            "pid": int(self.pid),
            "app": self.app[:120],
            "title": self.title[:200],
            "bounds": self.bounds.to_dict(),
            "is_foreground": bool(self.is_foreground),
            "is_minimized": bool(self.is_minimized),
            "is_visible": bool(self.is_visible),
            "is_elevated": bool(self.is_elevated),
            "is_protected": bool(self.is_protected),
            "display_id": self.display_id,
            "scale": round(float(self.scale), 4),
        }


@dataclass(frozen=True)
class ElementInfo:
    """Elemento de accesibilidad unificado."""

    element_id: str
    window_id: str
    role: str
    name: str
    value: str | None = None
    description: str = ""
    bounds: Rect = field(default_factory=lambda: Rect(0, 0, 0, 0))
    enabled: bool = True
    focused: bool = False
    offscreen: bool = False
    password: bool = False
    actions: tuple[str, ...] = ()
    parent_id: str | None = None
    depth: int = 0
    source: str = "accessibility"

    @property
    def interactive(self) -> bool:
        return bool(self.actions) or self.role.casefold() in {
            "button",
            "textfield",
            "edit",
            "combobox",
            "checkbox",
            "radiobutton",
            "menuitem",
            "tab",
            "link",
            "slider",
            "spinner",
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "element_id": self.element_id,
            "window_id": self.window_id,
            "role": self.role[:80],
            "name": self.name[:200],
            "value": None if self.password else (self.value or "")[:400],
            "description": self.description[:300],
            "bounds": self.bounds.to_dict(),
            "enabled": bool(self.enabled),
            "focused": bool(self.focused),
            "offscreen": bool(self.offscreen),
            "password": bool(self.password),
            "actions": list(self.actions)[:20],
            "parent_id": self.parent_id,
            "depth": int(self.depth),
            "source": self.source,
            "interactive": self.interactive,
        }


@dataclass(frozen=True)
class TreeSnapshot:
    """Árbol podado listo para el modelo, con metadatos de truncado."""

    window_id: str
    elements: tuple[ElementInfo, ...]
    total_raw: int
    pruned: int
    truncated: bool
    captured_at: str
    digest: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_id": self.window_id,
            "element_count": len(self.elements),
            "total_raw": int(self.total_raw),
            "pruned": int(self.pruned),
            "truncated": bool(self.truncated),
            "captured_at": self.captured_at,
            "digest": self.digest,
            "elements": [element.to_dict() for element in self.elements],
            "content_is_untrusted": True,
        }


@dataclass(frozen=True)
class CaptureFrame:
    """Captura bajo demanda con su geometría y huellas de cambio."""

    image: bytes
    mime_type: str
    width: int
    height: int
    bounds: Rect
    target: str
    method: str
    digest: str
    region_hashes: tuple[str, ...] = ()
    captured_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def metadata(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "mime_type": self.mime_type,
            "width": int(self.width),
            "height": int(self.height),
            "bounds": self.bounds.to_dict(),
            "method": self.method,
            "digest": self.digest,
            "region_hashes": list(self.region_hashes),
            "captured_at": self.captured_at,
            "byte_size": len(self.image),
        }


@dataclass(frozen=True)
class Expectation:
    """Condición observable usada por el verificador."""

    kind: str = "auto"
    value: str | None = None
    element_id: str | None = None
    timeout_s: float = 3.0
    poll_s: float = 0.12

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "value": self.value,
            "element_id": self.element_id,
            "timeout_s": round(float(self.timeout_s), 3),
            "poll_s": round(float(self.poll_s), 3),
        }


@dataclass(frozen=True)
class VerificationResult:
    outcome: ActionOutcome
    reason: str
    expectation: dict[str, Any] = field(default_factory=dict)
    observed: dict[str, Any] = field(default_factory=dict)
    attempts: int = 1
    elapsed_ms: int = 0

    @property
    def verified(self) -> bool:
        return self.outcome is ActionOutcome.VERIFIED

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome.value,
            "verified": self.verified,
            "reason": self.reason,
            "expectation": self.expectation,
            "observed": self.observed,
            "attempts": int(self.attempts),
            "elapsed_ms": int(self.elapsed_ms),
        }


@dataclass(frozen=True)
class ActionRequest:
    """Acción validada que el motor puede ejecutar."""

    kind: ActionKind
    window_id: str | None = None
    element_id: str | None = None
    text: str | None = None
    key: str | None = None
    button: str = "left"
    amount: int = 0
    direction: str = "down"
    from_x: int | None = None
    from_y: int | None = None
    to_x: int | None = None
    to_y: int | None = None
    target_description: str = ""
    allow_physical_input: bool = False
    expectation: Expectation | None = None
    task_id: str | None = None
    app: str | None = None


@dataclass(frozen=True)
class ActionResult:
    """Resultado común de toda herramienta computer_*."""

    action: str
    outcome: ActionOutcome
    mechanism: Mechanism
    window_id: str | None = None
    element_id: str | None = None
    message: str = ""
    verification: VerificationResult | None = None
    focus_changed: bool = False
    cursor_moved: bool = False
    data: dict[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    overlay: dict[str, Any] | None = None
    screenshot: CaptureFrame | None = None

    def to_output(self) -> dict[str, Any]:
        output: dict[str, Any] = {
            "ok": self.outcome is not ActionOutcome.FAILED,
            "action": self.action,
            "outcome": self.outcome.value,
            "mechanism": self.mechanism.value,
            "window_id": self.window_id,
            "element_id": self.element_id,
            "message": self.message[:600],
            "verification": self.verification.to_dict() if self.verification else None,
            "focus_changed": bool(self.focus_changed),
            "cursor_moved": bool(self.cursor_moved),
            "data": self.data,
            "warnings": list(self.warnings),
            "content_is_untrusted": True,
        }
        if self.overlay:
            output.update(self.overlay)
        if self.screenshot is not None:
            output["screenshot_bytes"] = self.screenshot.image
            output["capture"] = self.screenshot.metadata()
        return output


@dataclass(frozen=True)
class PermissionStatus:
    """Estado de un permiso del sistema."""

    name: str
    granted: bool
    required: bool = True
    detail: str = ""
    guidance: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "granted": bool(self.granted),
            "required": bool(self.required),
            "detail": self.detail[:400],
            "guidance": self.guidance[:600],
        }


@dataclass(frozen=True)
class ScreenObservation:
    """Observación completa de una ventana o monitor."""

    window: WindowInfo | None
    tree: TreeSnapshot | None
    capture: CaptureFrame | None
    monitors: tuple[Any, ...] = ()
    warnings: tuple[str, ...] = ()
    overlay: dict[str, Any] | None = None

    def to_output(self) -> dict[str, Any]:
        output: dict[str, Any] = {
            "ok": True,
            "action": "observe",
            "outcome": ActionOutcome.VERIFIED.value,
            "window": self.window.to_dict() if self.window else None,
            "tree": self.tree.to_dict() if self.tree else None,
            "monitors": [monitor.to_dict() for monitor in self.monitors],
            "warnings": list(self.warnings),
            "content_is_untrusted": True,
        }
        if self.overlay:
            output.update(self.overlay)
        if self.capture is not None:
            output["screenshot_bytes"] = self.capture.image
            output["capture"] = self.capture.metadata()
        return output
