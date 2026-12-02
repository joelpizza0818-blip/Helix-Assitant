"""Planificación y política de seguridad del Computer Use Runtime.

Convierte una petición de acción en pasos explicitos: observar → resolver
objetivo → validar → ejecutar → verificar. ``ALLOW_ALL`` solo evita diálogos
externos; nunca desactiva las comprobaciones internas de este módulo.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Sequence

from .geometry import Rect, WindowBounds
from .perception import PerceptionResult
from .targeting import Target, TargetingEngine, ValidationResult

logger = logging.getLogger(__name__)


class ActionType(str, Enum):
    MOVE = "move"
    LEFT_CLICK = "left_click"
    RIGHT_CLICK = "right_click"
    DOUBLE_CLICK = "double_click"
    CLICK_AT = "click_at"
    SCROLL_VERTICAL = "scroll_vertical"
    SCROLL_HORIZONTAL = "scroll_horizontal"
    DRAG = "drag"
    TYPE_TEXT = "type_text"
    FOCUS = "focus"
    PRESS_KEY = "press_key"
    SELECT_TEXT = "select_text"
    COPY = "copy"
    PASTE = "paste"
    OPEN_WINDOW = "open_window"
    CLOSE_WINDOW = "close_window"
    SWITCH_WINDOW = "switch_window"
    MINIMIZE_WINDOW = "minimize_window"
    MAXIMIZE_WINDOW = "maximize_window"
    RESTORE_WINDOW = "restore_window"
    SCREENSHOT = "screenshot"
    OCR = "ocr"
    ACCESSIBILITY_TREE = "accessibility_tree"
    WAIT_FOR_CHANGE = "wait_for_change"
    CANCEL = "cancel"
    RECOVERY = "recovery"


class RiskLevel(str, Enum):
    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass
class ActionRequest:
    """Petición declarativa recibida desde el agente o desde Electron."""

    action: ActionType | str
    target_text: str = ""
    destination_text: str = ""
    coordinate: tuple[int, int] | None = None
    source_coordinate: tuple[int, int] | None = None
    destination_coordinate: tuple[int, int] | None = None
    text: str = ""
    keys: str = ""
    direction: str = "down"
    amount: int = 1
    window_hint: str = ""
    window_hwnd: int = 0
    monitor_index: int | None = None
    region: Rect | None = None
    allowed_window_hwnds: tuple[int, ...] = ()
    allowed_monitors: tuple[int, ...] = ()
    allow_all: bool = False
    confirmation_token: str = ""
    # Marcado solo por el loop ReAct tras la aprobación única de la sesión.
    # No es un parámetro público de la herramienta ni puede enviarlo el modelo.
    session_authorized: bool = False
    timeout_s: float = 8.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Las peticiones pueden venir como dict desde IPC o construirse
        # directamente con un region/custom coordinate sin convertir. Normalizar
        # aquí evita que el planificador reciba tipos mezclados.
        if isinstance(self.region, dict):
            parsed = Rect.from_dict(self.region)
            if parsed is not None:
                self.region = parsed
        for key in ("coordinate", "source_coordinate", "destination_coordinate"):
            value = getattr(self, key)
            if isinstance(value, (list, tuple)) and len(value) >= 2:
                setattr(self, key, (int(value[0]), int(value[1])))
        for key in ("allowed_window_hwnds", "allowed_monitors"):
            value = getattr(self, key)
            if isinstance(value, (list, tuple)):
                setattr(self, key, tuple(value))

    @property
    def action_type(self) -> ActionType:
        return (
            self.action
            if isinstance(self.action, ActionType)
            else ActionType(str(self.action).strip().casefold())
        )

    def to_dict(self) -> dict[str, Any]:
        # El texto a escribir puede ser una contraseña o un secreto: nunca se
        # replica en planes, eventos ni resultados. Solo se expone su longitud.
        return {
            "action": self.action_type.value,
            "target_text": self.target_text[:200],
            "has_text": bool(self.text),
            "text_length": len(self.text),
            "keys": self.keys[:120],
            "direction": self.direction,
            "amount": self.amount,
            "window_hwnd": self.window_hwnd,
            "monitor_index": self.monitor_index,
            "allow_all": bool(self.allow_all),
            "has_confirmation": bool(self.confirmation_token),
        }


@dataclass
class PlanStep:
    """Paso atómico del plan. El ejecutor interpreta ``kind``."""

    kind: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "payload": dict(self.payload)}


@dataclass
class ActionPlan:
    """Plan completo con precondiciones, pasos y criterios de verificación."""

    request: ActionRequest
    steps: list[PlanStep]
    risk: RiskLevel
    confirmation_required: bool
    confirmation_reasons: list[str]
    target: Target | None = None
    destination: Target | None = None
    expected_window: WindowBounds | None = None
    verification: dict[str, Any] = field(default_factory=dict)
    rejection_reasons: list[str] = field(default_factory=list)

    @property
    def feasible(self) -> bool:
        return not self.rejection_reasons

    def to_dict(self) -> dict[str, Any]:
        return {
            "request": self.request.to_dict(),
            "steps": [s.to_dict() for s in self.steps],
            "risk": self.risk.value,
            "confirmation_required": self.confirmation_required,
            "confirmation_reasons": list(self.confirmation_reasons),
            "target": self.target.to_dict() if self.target else None,
            "destination": self.destination.to_dict() if self.destination else None,
            "expected_window": (
                self.expected_window.to_dict() if self.expected_window else None
            ),
            "verification": dict(self.verification),
            "rejection_reasons": list(self.rejection_reasons),
        }


_CONSEQUENTIAL_WORDS: tuple[str, ...] = (
    "pagar",
    "comprar",
    "enviar",
    "publicar",
    "borrar",
    "eliminar",
    "transferir",
    "transferencia",
    "confirmar pedido",
    "iniciar sesión",
    "cambiar contraseña",
    "delete",
    "purchase",
    "pay now",
    "send message",
    "publish",
    "transfer",
    "sign in",
)

_HIGH_RISK_ACTIONS = frozenset(
    {
        ActionType.CLOSE_WINDOW,
        ActionType.RECOVERY,
    }
)

_READ_ONLY_ACTIONS = frozenset(
    {
        ActionType.SCREENSHOT,
        ActionType.OCR,
        ActionType.ACCESSIBILITY_TREE,
        ActionType.MOVE,
        ActionType.FOCUS,
        ActionType.CANCEL,
    }
)

_EDITABLE_CONTROL_TYPES = frozenset(
    {"edit", "document", "richedit", "text", "combobox"}
)


def is_editable_control_type(control_type: str) -> bool:
    """¿Este tipo de control UIA admite escritura de texto?"""

    return str(control_type or "").strip().casefold() in _EDITABLE_CONTROL_TYPES


class Planner:
    """Crea planes verificables y aplica políticas de confirmación/alcance."""

    def __init__(self, targeting: TargetingEngine) -> None:
        self.targeting = targeting

    def plan(
        self,
        request: ActionRequest,
        observation: PerceptionResult,
        *,
        expected_window: WindowBounds | None = None,
        target: Target | None = None,
        destination: Target | None = None,
        confirmation_satisfied: bool = False,
    ) -> ActionPlan:
        action = request.action_type
        rejection: list[str] = []
        confirmation_reasons: list[str] = []

        if expected_window is None and self._needs_window(action):
            rejection.append("no se identificó una ventana objetivo autorizada")
        if request.allowed_window_hwnds and expected_window is not None:
            if expected_window.hwnd not in request.allowed_window_hwnds:
                rejection.append("la ventana objetivo está fuera del alcance autorizado")
        if request.allowed_monitors and observation.frame.monitor is not None:
            monitor_id = observation.frame.monitor.id
            allowed = set(request.allowed_monitors)
            if monitor_id not in allowed and str(request.monitor_index) not in allowed:
                rejection.append("el monitor objetivo está fuera del alcance autorizado")

        risk = self._risk_for(action, request)
        if action in _HIGH_RISK_ACTIONS:
            confirmation_reasons.append(f"acción de alto impacto: {action.value}")
        lower_text = " ".join(
            [
                request.target_text,
                request.destination_text,
                request.text,
                expected_window.title if expected_window else "",
            ]
        ).casefold()
        for word in _CONSEQUENTIAL_WORDS:
            if word in lower_text:
                confirmation_reasons.append(f"texto consecuencial detectado: {word}")
                break
        if risk is RiskLevel.HIGH and not confirmation_reasons:
            confirmation_reasons.append("operación marcada como consecuencial")
        confirmation_required = bool(confirmation_reasons)
        if request.allow_all and confirmation_reasons:
            # ALLOW_ALL no elimina la validación: eleva el riesgo y exige token.
            rejection.append(
                "ALLOW_ALL no permite omitir confirmación; se requiere confirmation_token"
            )
        # Un token arbitrario nunca basta: solo el runtime, tras validar el HMAC,
        # puede marcar la confirmación como satisfecha y re-planificar.
        if confirmation_required and confirmation_satisfied:
            confirmation_required = False
            rejection = [
                reason
                for reason in rejection
                if "confirmation_token" not in reason
            ]

        steps = self._steps_for(
            action,
            request,
            target=target,
            destination=destination,
            expected_window=expected_window,
            observation=observation,
        )
        verification = self._verification_for(action, request, target, destination)
        return ActionPlan(
            request=request,
            steps=steps,
            risk=risk,
            confirmation_required=confirmation_required,
            confirmation_reasons=confirmation_reasons,
            target=target,
            destination=destination,
            expected_window=expected_window,
            verification=verification,
            rejection_reasons=rejection,
        )

    def resolve_window(
        self,
        request: ActionRequest,
        windows: Sequence[WindowBounds],
        current: WindowBounds | None = None,
    ) -> WindowBounds | None:
        """Selecciona la ventana objetivo por hwnd o título, sin heurísticas ocultas."""

        if request.window_hwnd:
            return next((w for w in windows if w.hwnd == request.window_hwnd), None)
        needle = request.window_hint.strip().casefold()
        if not needle:
            return current
        return next((w for w in windows if needle in w.title.casefold()), None)

    def resolve_targets(
        self,
        request: ActionRequest,
        observation: PerceptionResult,
        expected_window: WindowBounds | None = None,
    ) -> tuple[Target | None, Target | None]:
        """Resuelve objetivo y destino usando la prioridad de targeting."""

        target: Target | None = None
        destination: Target | None = None
        if request.target_text:
            target = self.targeting.find_by_text(
                observation, request.target_text, expected_window=expected_window
            )
        elif request.coordinate is not None:
            target = self.targeting.find_by_point(
                observation,
                request.coordinate,
                expected_window=expected_window,
                description="Coordenada indicada por el usuario",
            )
        elif request.source_coordinate is not None:
            target = self.targeting.find_by_point(
                observation,
                request.source_coordinate,
                expected_window=expected_window,
                description="Origen del arrastre",
            )
        if request.destination_text:
            destination = self.targeting.find_by_text(
                observation, request.destination_text, expected_window=expected_window
            )
        elif request.destination_coordinate is not None:
            destination = self.targeting.find_by_point(
                observation,
                request.destination_coordinate,
                expected_window=expected_window,
                description="Destino del arrastre",
            )
        return target, destination

    def validate_plan_targets(
        self,
        plan: ActionPlan,
        observation: PerceptionResult,
        *,
        require_focus: bool = True,
    ) -> list[ValidationResult]:
        """Valida todos los objetivos del plan contra una captura fresca."""

        results: list[ValidationResult] = []
        for target in (plan.target, plan.destination):
            if target is None:
                continue
            consequential = plan.risk is RiskLevel.HIGH
            results.append(
                self.targeting.validate(
                    target,
                    observation,
                    expected_window=plan.expected_window,
                    require_focus=require_focus,
                    allow_consequential=consequential,
                )
            )
        return results

    # --- internos --------------------------------------------------------

    @staticmethod
    def _needs_window(action: ActionType) -> bool:
        # OPEN_WINDOW crea la ventana; no puede exigir que ya exista antes del plan.
        return action not in {
            ActionType.OPEN_WINDOW,
            ActionType.SCREENSHOT,
            ActionType.OCR,
            ActionType.ACCESSIBILITY_TREE,
            ActionType.CANCEL,
            ActionType.RECOVERY,
        }

    @staticmethod
    def _risk_for(action: ActionType, request: ActionRequest) -> RiskLevel:
        if action in _HIGH_RISK_ACTIONS:
            return RiskLevel.HIGH
        if action in _READ_ONLY_ACTIONS:
            return RiskLevel.NONE
        lower = " ".join([request.text, request.target_text, request.keys]).casefold()
        if any(word in lower for word in _CONSEQUENTIAL_WORDS):
            return RiskLevel.HIGH
        if action in {
            ActionType.TYPE_TEXT,
            ActionType.PASTE,
            ActionType.DRAG,
            ActionType.COPY,
            ActionType.SELECT_TEXT,
        }:
            return RiskLevel.MEDIUM
        return RiskLevel.LOW

    @staticmethod
    def _steps_for(
        action: ActionType,
        request: ActionRequest,
        *,
        target: Target | None,
        destination: Target | None,
        expected_window: WindowBounds | None,
        observation: PerceptionResult | None = None,
    ) -> list[PlanStep]:
        region_dict = (
            request.region.to_dict()
            if isinstance(request.region, Rect)
            else request.region
        )
        observe = PlanStep("observe", {"region": region_dict})
        resolve = PlanStep(
            "resolve_target",
            {
                "has_target": target is not None,
                "has_destination": destination is not None,
            },
        )
        validate = PlanStep(
            "validate_target",
            {
                "require_focus": True,
                "allow_consequential": action in _HIGH_RISK_ACTIONS,
            },
        )
        before = PlanStep("capture_before", {})
        common_tail = [
            PlanStep("capture_after", {}),
            PlanStep("verify", {"expect_change": action not in _READ_ONLY_ACTIONS}),
            PlanStep("emit_evidence", {}),
        ]
        focus_hwnd = expected_window.hwnd if expected_window is not None else 0
        already_focused = bool(
            observation
            and any(
                element.has_keyboard_focus
                and element.enabled
                and not element.is_password
                and not element.is_read_only
                and is_editable_control_type(element.control_type)
                for element in observation.uia_elements
            )
        )

        if action is ActionType.FOCUS:
            specific = [PlanStep("focus", {"hwnd": focus_hwnd})]
        elif action in _READ_ONLY_ACTIONS:
            specific = [PlanStep(action.value, {})]
        elif action in {
            ActionType.LEFT_CLICK,
            ActionType.RIGHT_CLICK,
            ActionType.DOUBLE_CLICK,
            ActionType.CLICK_AT,
        }:
            specific = [
                PlanStep("pre_move", {"point": target.center if target else request.coordinate}),
                PlanStep("verify_cursor_landed", {}),
                PlanStep(
                    "click",
                    {
                        "button": (
                            "right"
                            if action is ActionType.RIGHT_CLICK
                            else "left"
                        ),
                        "double": action is ActionType.DOUBLE_CLICK,
                    },
                ),
            ]
        elif action in {ActionType.SCROLL_VERTICAL, ActionType.SCROLL_HORIZONTAL}:
            specific = [
                PlanStep("pre_move", {"point": target.center if target else request.coordinate}),
                PlanStep("verify_cursor_landed", {}),
                PlanStep(
                    "scroll",
                    {
                        "axis": (
                            "vertical"
                            if action is ActionType.SCROLL_VERTICAL
                            else "horizontal"
                        ),
                        "direction": request.direction,
                        "amount": request.amount,
                    },
                ),
            ]
        elif action is ActionType.DRAG:
            specific = [
                PlanStep(
                    "drag",
                    {
                        "start": target.center if target else request.source_coordinate,
                        "end": (
                            destination.center
                            if destination
                            else request.destination_coordinate
                        ),
                        "duration": 0.4,
                    },
                )
            ]
        elif action in {
            ActionType.TYPE_TEXT,
            ActionType.PRESS_KEY,
            ActionType.SELECT_TEXT,
            ActionType.COPY,
            ActionType.PASTE,
        }:
            auto_focus = (
                action in {ActionType.TYPE_TEXT, ActionType.PASTE}
                and target is None
                and not already_focused
            )
            specific: list[PlanStep] = []
            if auto_focus:
                # Un documento en blanco no tiene texto por el que buscar: antes
                # de escribir se enfoca el primer control editable de la ventana.
                specific.append(PlanStep("focus_editable", {"hwnd": focus_hwnd}))
            specific.extend(
                [
                    PlanStep(
                        "verify_focused_editable",
                        {"allow_password": False, "require_editable": action in {
                            ActionType.TYPE_TEXT,
                            ActionType.PASTE,
                            ActionType.SELECT_TEXT,
                        }},
                    ),
                    PlanStep(
                        action.value,
                        {
                            # El ejecutor toma el texto del request; el plan no debe
                            # replicarlo en metadatos enviados al renderer.
                            "has_text": bool(request.text),
                            "keys": request.keys,
                            "auto_enter": False,
                        },
                    ),
                    PlanStep("release_modifiers", {}),
                ]
            )
        elif action in {
            ActionType.OPEN_WINDOW,
            ActionType.CLOSE_WINDOW,
            ActionType.SWITCH_WINDOW,
            ActionType.MINIMIZE_WINDOW,
            ActionType.MAXIMIZE_WINDOW,
            ActionType.RESTORE_WINDOW,
        }:
            specific = [
                PlanStep(
                    action.value,
                    {
                        "hwnd": expected_window.hwnd if expected_window else 0,
                        "title": request.window_hint,
                    },
                ),
                PlanStep("verify_window_state", {}),
            ]
        elif action is ActionType.WAIT_FOR_CHANGE:
            specific = [
                PlanStep(
                    "wait_for_region_change",
                    {"timeout_s": request.timeout_s, "region": region_dict},
                )
            ]
        else:
            specific = [PlanStep(action.value, {})]
        return [observe, resolve, validate, before, *specific, *common_tail]

    @staticmethod
    def _verification_for(
        action: ActionType,
        request: ActionRequest,
        target: Target | None,
        destination: Target | None,
    ) -> dict[str, Any]:
        return {
            "expect_changed_region": action not in _READ_ONLY_ACTIONS,
            "expect_window_hwnd": target.owner_window if target else 0,
            "target_id": target.target_id if target else "",
            "destination_id": destination.target_id if destination else "",
            "expect_text": bool(request.text) if action is ActionType.TYPE_TEXT else False,
            "expect_text_length": len(request.text) if action is ActionType.TYPE_TEXT else 0,
            "expect_scroll_direction": request.direction if "SCROLL" in action.value.upper() else "",
            "auto_enter": False,
            "content_is_untrusted": True,
        }
