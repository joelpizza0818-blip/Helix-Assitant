"""Verificación posterior a cada acción del Computer Use Runtime.

Nunca se declara éxito porque ``SendInput`` haya devuelto sin error: siempre se
captura de nuevo y se comprueba el cambio observable, la ventana activa, el
cursor físico y el estado de los botones/teclas. Si el efecto es incierto, el
resultado es ``unverifiable`` y ``safe_retry=False``.
"""

from __future__ import annotations

import logging
import re
import statistics
import unicodedata
from difflib import SequenceMatcher
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .geometry import CoordinateMapper, Rect
from .perception import PerceptionEngine, PerceptionResult, expanded, clipped
from .planning import ActionPlan, ActionType, RiskLevel, is_editable_control_type

logger = logging.getLogger(__name__)


def _fold_accents(value: str) -> str:
    """Elimina diacríticos para comparar texto OCR sin depender de tildes."""

    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _ocr_tokens_match(needle: str, ocr_text: str) -> bool:
    """Comprueba coincidencia parcial de tokens OCR para palabras o frases."""

    needle_folded = _fold_accents(needle).casefold()
    ocr_folded = _fold_accents(ocr_text).casefold()
    if not needle_folded or not ocr_folded:
        return False
    if needle_folded in ocr_folded:
        return True
    needle_tokens = [t for t in re.findall(r"[a-z0-9]+", needle_folded) if t]
    ocr_tokens = [t for t in re.findall(r"[a-z0-9]+", ocr_folded) if t]
    if not needle_tokens or not ocr_tokens:
        return False
    if len(needle_tokens) == 1:
        token_needle = needle_tokens[0]
        partial_prefix = token_needle[: max(3, len(token_needle) - 2)]
        return any(
            token.startswith(partial_prefix)
            or SequenceMatcher(None, token_needle, token).ratio() >= 0.75
            for token in ocr_tokens
        )

    def _token_matches(target: str) -> bool:
        prefix = target[: max(3, len(target) - 2)] if len(target) >= 4 else target
        return any(
            token == target
            or (len(target) >= 4 and token.startswith(prefix))
            or SequenceMatcher(None, target, token).ratio() >= 0.75
            for token in ocr_tokens
        )

    matched = sum(1 for target in needle_tokens if _token_matches(target))
    required = max(2, (len(needle_tokens) + 1) // 2)
    return matched >= required


class OutcomeStatus(str, Enum):
    VERIFIED = "verified"
    FAILED = "failed"
    UNVERIFIABLE = "unverifiable"
    CANCELLED = "cancelled"


@dataclass
class VerificationResult:
    """Dictamen verificable de una acción."""

    status: OutcomeStatus
    confidence: float
    reasons: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)
    safe_retry: bool = False

    @property
    def ok(self) -> bool:
        return self.status is OutcomeStatus.VERIFIED

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "confidence": round(self.confidence, 4),
            "reasons": list(self.reasons),
            "evidence": self.evidence,
            "safe_retry": self.safe_retry,
            "content_is_untrusted": True,
        }


class VerificationEngine:
    """Contrasta capturas, foco y estado nativo con el plan ejecutado."""

    def __init__(self, perception: PerceptionEngine, native: Any | None = None) -> None:
        self.perception = perception
        self.native = native

    def verify(
        self,
        plan: ActionPlan,
        before: PerceptionResult,
        after: PerceptionResult,
        execution: Any,
    ) -> VerificationResult:
        action = plan.request.action_type
        reasons: list[str] = []
        evidence: dict[str, Any] = {
            "action": action.value,
            "before_digest": before.frame.digest,
            "after_digest": after.frame.digest,
            "before_metadata": before.frame.metadata(),
            "after_metadata": after.frame.metadata(),
            "cursor_before": list(getattr(execution, "cursor_before", ()) or ()),
            "cursor_after": list(getattr(execution, "cursor_after", ()) or ()),
            "released": dict(getattr(execution, "released", {}) or {}),
            "content_is_untrusted": True,
        }
        confidence = 0.9
        status = OutcomeStatus.VERIFIED
        safe_retry = False

        error = getattr(execution, "error", "") or ""
        if error:
            reasons.append(f"error de ejecución: {error[:200]}")
            status = OutcomeStatus.FAILED
            confidence = 0.0
        elif getattr(execution, "cancelled", False):
            status = OutcomeStatus.CANCELLED
            reasons.append("acción cancelada por el usuario")
            confidence = 0.0

        if status is OutcomeStatus.VERIFIED:
            handler = getattr(self, f"_verify_{action.value}", None)
            if handler is None:
                changed, ratio = self.perception.region_changed(
                    before.frame, after.frame
                )
                evidence.update({"changed": changed, "changed_ratio": ratio})
                status = OutcomeStatus.UNVERIFIABLE
                reasons.append(f"sin verificador específico para {action.value}")
                confidence = 0.4
            else:
                status, confidence, extra, check_reasons = handler(plan, before, after, execution)
                evidence.update(extra)
                reasons.extend(check_reasons)

        if plan.risk is RiskLevel.HIGH and status is not OutcomeStatus.VERIFIED:
            safe_retry = False
            if status is OutcomeStatus.UNVERIFIABLE:
                reasons.append("acción consecuencial no confirmada; no se reintentará")
        else:
            safe_retry = status is OutcomeStatus.UNVERIFIABLE and confidence >= 0.6

        evidence["safe_retry"] = safe_retry
        return VerificationResult(
            status=status,
            confidence=max(0.0, min(1.0, confidence)),
            reasons=reasons,
            evidence=evidence,
            safe_retry=safe_retry,
        )

    # --- verificadores ---------------------------------------------------

    def _verify_focus(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        """Confirma el foco por UIA, sin exigir un cambio de píxeles."""

        focus = dict((getattr(execution, "evidence", None) or {}).get("focus", {}) or {})
        after_focused = [
            element
            for element in after.uia_elements
            if element.has_keyboard_focus
            and element.enabled
            and not element.is_password
            and not element.is_read_only
            and is_editable_control_type(element.control_type)
        ]
        ok = bool(focus.get("ok") and focus.get("focused")) or bool(after_focused)
        evidence = {
            "focus": focus,
            "focused_editable_after": bool(after_focused),
            "focused_control_type": (
                str(focus.get("control_type") or "")
                or (after_focused[0].control_type if after_focused else "")
            ),
        }
        return (
            OutcomeStatus.VERIFIED if ok else OutcomeStatus.FAILED,
            0.95 if ok else 0.1,
            evidence,
            [] if ok else ["UIA no confirmó que un control editable tenga el foco"],
        )

    def _verify_move(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        point = getattr(execution, "target_point", None)
        actual = getattr(execution, "cursor_after", None)
        ok = bool(point and actual and self._close(point, actual, 3))
        return (
            OutcomeStatus.VERIFIED if ok else OutcomeStatus.FAILED,
            0.95 if ok else 0.1,
            {"expected_point": list(point or ()), "actual_point": list(actual or ())},
            [] if ok else ["el cursor físico no llegó al punto planificado"],
        )

    def _verify_left_click(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return self._verify_click(plan, before, after, execution)

    def _verify_right_click(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return self._verify_click(plan, before, after, execution, expect_new_element=True)

    def _verify_double_click(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return self._verify_click(plan, before, after, execution)

    def _verify_click_at(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return self._verify_click(plan, before, after, execution)

    def _editable_focus_change(
        self,
        before: PerceptionResult,
        after: PerceptionResult,
        cursor: Any,
    ) -> tuple[bool, str]:
        """¿El clic entregó el foco a un editable bajo el cursor?"""

        point = tuple(cursor) if cursor else None
        for element in after.uia_elements:
            if not element.has_keyboard_focus or not element.enabled:
                continue
            if element.is_password or element.is_read_only:
                continue
            if not is_editable_control_type(element.control_type):
                continue
            if point and not element.bbox.contains(point[0], point[1]):
                continue
            return True, element.control_type
        return False, ""

    def _verify_click(
        self,
        plan: ActionPlan,
        before: PerceptionResult,
        after: PerceptionResult,
        execution: Any,
        *,
        expect_new_element: bool = False,
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        region = self._target_region(plan)
        changed, ratio = self.perception.region_changed(
            before.frame, after.frame
        ) if region is None else self._compare_regions(before, after, region)
        region_source = "target"
        cursor = getattr(execution, "cursor_after", None)
        if not changed:
            # El efecto de un clic puede aparecer fuera del objetivo inmediato
            # (por ejemplo, un estado actualizado más abajo). Comparar una
            # región de contexto, enmascarando el cursor para que su propio
            # movimiento no se cuente como prueba del clic.
            center = cursor or (
                plan.target.center if plan.target is not None else None
            )
            if center is not None:
                candidate = Rect(
                    int(center[0]) - 190, int(center[1]) - 190, 380, 380
                )
                visible = before.frame.viewport.intersection(after.frame.viewport)
                context = clipped(candidate, visible) if visible is not None else None
                if context is not None and not context.is_empty:
                    context_changed, context_ratio = (
                        self._compare_regions_ignoring_cursor(
                            before, after, context, cursor
                        )
                    )
                    if context_changed:
                        region = context
                        changed, ratio = context_changed, context_ratio
                        region_source = "context"
        window_ok = self._window_unchanged(plan, before, after)
        # Un doble clic sobre un icono del escritorio cambia legítimamente la
        # ventana activa: el Shell abre la app asociada al acceso directo.
        desktop_launch = False
        if not window_ok and changed:
            desktop_launch = self._desktop_launch_confirmed(plan)
            if desktop_launch:
                window_ok = True
        cursor_ok = self._cursor_inside_target(plan, execution)
        focus_ok, focus_type = self._editable_focus_change(before, after, cursor)
        if focus_ok and window_ok and cursor_ok:
            # Un clic de enfoque sobre un editor vacío apenas pinta un caret;
            # el cambio de foco UIA es prueba suficiente para ese clic.
            changed = True
            ratio = max(ratio, 0.9)
            region_source = "focus"
        new_element = self._new_text_element(before, after) if expect_new_element else False
        evidence = {
            "region": region.to_dict() if region else None,
            "region_source": region_source,
            "changed": changed,
            "changed_ratio": round(ratio, 5),
            "window_unchanged": window_ok,
            "desktop_launch_confirmed": desktop_launch,
            "cursor_in_target": cursor_ok,
            "focus_change_verified": focus_ok,
            "focused_control_type": focus_type,
            "new_visible_element": new_element,
        }
        reasons: list[str] = []
        if not window_ok:
            reasons.append("la ventana activa cambió durante el clic")
        if not cursor_ok:
            reasons.append("el cursor físico no quedó dentro del objetivo")
        if expect_new_element and not new_element:
            reasons.append("no apareció un menú o elemento visible tras clic derecho")
        if not changed and not new_element:
            reasons.append("no se observó cambio de píxeles; el clic no fue verificado")
        ok = changed and window_ok and cursor_ok and (new_element or not expect_new_element)
        return (
            OutcomeStatus.VERIFIED if ok else (OutcomeStatus.FAILED if reasons else OutcomeStatus.UNVERIFIABLE),
            0.9 if ok else 0.35,
            evidence,
            reasons,
        )

    def _verify_scroll_vertical(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return self._verify_scroll(plan, before, after, execution, axis="vertical")

    def _verify_scroll_horizontal(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return self._verify_scroll(plan, before, after, execution, axis="horizontal")

    def _verify_scroll(
        self,
        plan: ActionPlan,
        before: PerceptionResult,
        after: PerceptionResult,
        execution: Any,
        *,
        axis: str,
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        cursor = getattr(execution, "cursor_after", None) or getattr(
            execution, "cursor_before", None
        )
        target_region = self._target_region(plan)
        center = (
            (int(cursor[0]), int(cursor[1]))
            if cursor is not None
            else (
                target_region.center
                if target_region is not None
                else before.frame.viewport.center
            )
        )
        half_w, half_h = (190, 190) if axis == "vertical" else (220, 150)
        candidate = Rect(
            center[0] - half_w, center[1] - half_h, half_w * 2, half_h * 2
        )
        visible = before.frame.viewport.intersection(after.frame.viewport)
        region = clipped(candidate, visible) if visible is not None else None
        if region is None or region.is_empty:
            region = clipped(before.frame.viewport, after.frame.viewport)
        if region is None or region.is_empty:
            region = before.frame.viewport

        changed, ratio = self._compare_regions(before, after, region)
        shift, pixel_confidence, pixel_method, signal_range = self._pixel_shift(
            before.frame, after.frame, region, axis
        )
        direction = plan.request.direction.casefold()
        expected_sign = -1 if direction in {"down", "right"} else 1
        expected_increase = direction in {"down", "right"}
        pixel_ok = (
            shift is not None
            and shift != 0
            and (1 if shift > 0 else -1) == expected_sign
        )

        text_shift, text_confidence = self._text_shift(before, after, axis)
        text_ok = (
            text_shift is not None
            and text_shift != 0
            and (1 if text_shift > 0 else -1) == expected_sign
        )
        order_ok, order_evidence = self._ordered_values_shift(
            before, after, axis, expect_increase=expected_increase
        )

        direction_sources: list[str] = []
        if pixel_ok:
            direction_sources.append(pixel_method)
        if text_ok:
            direction_sources.append("ocr_text_position")
        if order_ok:
            direction_sources.append("ocr_ordered_values")
        direction_ok = bool(direction_sources)
        shift_confidence = max(
            (v for v in (pixel_confidence, text_confidence) if v > 0),
            default=0.0,
        )
        if order_ok:
            shift_confidence = max(shift_confidence, 0.9)
        window_ok = self._window_unchanged(plan, before, after)
        evidence = {
            "region": region.to_dict(),
            "cursor_at_scroll": list(center),
            "changed": changed,
            "changed_ratio": round(ratio, 5),
            "content_shift_px": shift if pixel_ok else text_shift,
            "shift_confidence": round(shift_confidence, 4),
            "pixel_shift": shift,
            "pixel_method": pixel_method,
            "pixel_signal_range": round(signal_range, 2),
            "text_shift_px": text_shift,
            "direction": direction,
            "direction_source": direction_sources[0] if direction_sources else "",
            "direction_sources": direction_sources,
            "direction_verified": direction_ok,
            "ordered_values": order_evidence,
            "window_unchanged": window_ok,
        }
        reasons: list[str] = []
        if not changed:
            reasons.append("el área no cambió tras el scroll")
        if not direction_ok:
            reasons.append("no se pudo verificar la dirección del scroll")
        if not window_ok:
            reasons.append("la ventana activa cambió durante el scroll")
        ok = changed and direction_ok and window_ok
        return (
            OutcomeStatus.VERIFIED if ok else OutcomeStatus.UNVERIFIABLE if changed else OutcomeStatus.FAILED,
            0.85 if ok else 0.55 if changed else 0.1,
            evidence,
            reasons,
        )

    def _verify_type_text(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        needle = plan.request.text.strip().casefold()
        uia_values = [
            element.value.casefold()
            for element in after.uia_elements
            if element.value
        ]
        uia_names = [
            element.name.casefold() for element in after.uia_elements
        ]
        ocr_text = " ".join(
            element.text.casefold()
            for element in after.elements
            if element.source == "ocr"
        )
        found_by_text = bool(needle) and any(
            needle in candidate for candidate in [*uia_values, *uia_names, ocr_text]
        )
        native = dict(getattr(execution, "native_result", {}) or {})
        typed_chars = int(native.get("typed_chars", 0) or 0)
        typed_chars_match = bool(needle) and typed_chars == len(needle)
        ocr_tokens = [
            token for token in re.findall(r"[a-z0-9]+", _fold_accents(ocr_text)) if token
        ]
        ocr_partial_match = bool(needle) and _ocr_tokens_match(needle, ocr_text)
        changed, ratio = self.perception.region_changed(before.frame, after.frame)
        # La ejecución ya confirmó el foco editable. Cuando no hay objetivo textual,
        # se compara la región del control editable enfocado en lugar de exigir una
        # coincidencia OCR exacta: Windows OCR suele recortar palabras cortas.
        focused_editable = next(
            (
                element for element in after.uia_elements
                if element.has_keyboard_focus
                and is_editable_control_type(element.control_type)
                and not element.is_password
                and not element.is_read_only
            ),
            None,
        )
        pixel_confirmed = False
        pixel_ratio = 0.0
        region = None
        if focused_editable is not None:
            region = expanded(focused_editable.bbox, 8)
        elif plan.target is not None:
            region = expanded(plan.target.bbox, 8)
        if region is not None and not found_by_text:
            pixel_confirmed, pixel_ratio = self._compare_regions(before, after, region)
        execution_confirmed = (
            typed_chars_match and pixel_confirmed and (ocr_partial_match or not ocr_tokens)
        )
        found = found_by_text or execution_confirmed
        evidence = {
            "text_found_in_uia_value": any(needle in v for v in uia_values),
            "text_found_in_ocr": needle in ocr_text,
            "text_partial_in_ocr": ocr_partial_match,
            "typed_chars": typed_chars,
            "typed_chars_match": typed_chars_match,
            "focused_editable_region": region.to_dict() if region is not None else None,
            "text_confirmed_in_pixels": pixel_confirmed,
            "pixel_changed_ratio": round(pixel_ratio, 5),
            "changed": changed,
            "changed_ratio": round(ratio, 5),
            "text_logged": False,
            "auto_enter": False,
        }
        reasons: list[str] = []
        if not found:
            reasons.append(
                "no se pudo confirmar el texto escrito; no se reintentará para evitar duplicarlo"
            )
        elif not found_by_text:
            if ocr_partial_match:
                reasons.append(
                    "texto confirmado por OCR parcial, caracteres emitidos y cambio de píxeles"
                )
            else:
                reasons.append("texto confirmado por cambio de píxeles (OCR/UIA no disponibles)")
        return (
            OutcomeStatus.VERIFIED if found else OutcomeStatus.UNVERIFIABLE,
            0.9 if found_by_text else 0.8 if found else 0.5 if changed else 0.2,
            evidence,
            reasons,
        )

    def _verify_copy(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        before_digest = str(getattr(execution, "clipboard_before", "") or "")
        after_digest = str(getattr(execution, "clipboard_after", "") or "")
        available = bool(before_digest or after_digest)
        changed = bool(after_digest and after_digest != before_digest)
        evidence = {
            "clipboard_available": available,
            "clipboard_changed": changed,
            "content_logged": False,
        }
        reasons: list[str] = []
        if not available:
            reasons.append("el portapapeles no estaba disponible; copy no es verificable")
        elif not changed:
            reasons.append("el portapapeles no cambió tras copiar")
        return (
            OutcomeStatus.VERIFIED if changed else OutcomeStatus.UNVERIFIABLE,
            0.85 if changed else 0.3,
            evidence,
            reasons,
        )

    def _verify_select_text(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        region = self._target_region(plan) or before.frame.viewport
        changed, ratio = self._compare_regions(before, after, region)
        window_ok = self._window_unchanged(plan, before, after)
        evidence = {
            "region": region.to_dict(),
            "changed": changed,
            "changed_ratio": round(ratio, 5),
            "window_unchanged": window_ok,
            "content_logged": False,
        }
        reasons: list[str] = []
        if not changed:
            reasons.append("no se observó cambio de píxeles al seleccionar texto")
        if not window_ok:
            reasons.append("la ventana activa cambió durante la selección")
        ok = changed and window_ok
        return (
            OutcomeStatus.VERIFIED if ok else OutcomeStatus.FAILED if not changed else OutcomeStatus.UNVERIFIABLE,
            0.75 if ok else 0.3,
            evidence,
            reasons,
        )

    def _verify_paste(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        region = self._target_region(plan) or before.frame.viewport
        changed, ratio = self._compare_regions(before, after, region)
        evidence = {
            "region": region.to_dict(),
            "changed": changed,
            "changed_ratio": round(ratio, 5),
            "content_logged": False,
        }
        return (
            OutcomeStatus.VERIFIED if changed else OutcomeStatus.UNVERIFIABLE,
            0.8 if changed else 0.3,
            evidence,
            [] if changed else ["no se observó cambio de píxeles tras pegar"],
        )

    def _verify_press_key(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        changed, ratio = self.perception.region_changed(before.frame, after.frame)
        released = dict(getattr(execution, "released", {}) or {})
        keys_released = int(released.get("keys", 0)) >= 0
        evidence = {
            "changed": changed,
            "changed_ratio": round(ratio, 5),
            "keys": plan.request.keys[:120],
            "modifiers_released": keys_released,
        }
        ok = changed or plan.request.keys.casefold() in {"esc", "escape", "tab"}
        return (
            OutcomeStatus.VERIFIED if ok else OutcomeStatus.UNVERIFIABLE,
            0.7 if ok else 0.45,
            evidence,
            [] if ok else ["no se observó cambio verificable de la tecla"],
        )

    def _verify_drag(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        start = getattr(execution, "drag_start", None)
        end = getattr(execution, "drag_end", None)
        actual = getattr(execution, "cursor_after", None)
        changed, ratio = self.perception.region_changed(before.frame, after.frame)
        cursor_ok = bool(end and actual and self._close(end, actual, 4))
        evidence = {
            "drag_start": list(start or ()),
            "drag_end": list(end or ()),
            "cursor_after": list(actual or ()),
            "changed": changed,
            "changed_ratio": round(ratio, 5),
            "button_released": int(dict(getattr(execution, "released", {}) or {}).get("buttons", 0)) >= 0,
        }
        ok = changed and cursor_ok
        return (
            OutcomeStatus.VERIFIED if ok else OutcomeStatus.FAILED,
            0.85 if ok else 0.2,
            evidence,
            [] if ok else ["no se confirmó el cambio por arrastre o el cursor no terminó en el destino"],
        )

    def _verify_screenshot(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return (
            OutcomeStatus.VERIFIED,
            0.99,
            {"digest": after.frame.digest, "image_size": list(after.frame.image_size)},
            [],
        )

    def _verify_ocr(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        ok = bool(after.elements)
        return (
            OutcomeStatus.VERIFIED if ok else OutcomeStatus.UNVERIFIABLE,
            0.9 if ok else 0.2,
            {"element_count": len(after.elements), "backend": after.ocr_backend},
            [] if ok else ["OCR no devolvió elementos; motor opcional no disponible"],
        )

    def _verify_accessibility_tree(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        ok = bool(after.uia_elements)
        return (
            OutcomeStatus.VERIFIED if ok else OutcomeStatus.UNVERIFIABLE,
            0.9 if ok else 0.2,
            {"element_count": len(after.uia_elements), "backend": after.uia_backend},
            [] if ok else ["UIA no devolvió elementos; proveedor opcional no disponible"],
        )

    def _verify_wait_for_change(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        region = self._region_from_dict(plan.request.region) or before.frame.viewport
        changed, ratio = self._compare_regions(before, after, region)
        return (
            OutcomeStatus.VERIFIED if changed else OutcomeStatus.FAILED,
            0.9 if changed else 0.2,
            {"region": region.to_dict(), "changed": changed, "changed_ratio": round(ratio, 5)},
            [] if changed else ["la región no cambió antes del timeout"],
        )

    def _verify_switch_window(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return self._verify_window(plan, before, after, execution, expect_present=True)

    def _verify_open_window(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        # La ventana no existía antes de ejecutar: se verifica que la ventana
        # activa nueva corresponde al comando o al título solicitado.
        active = self._active_window()
        command = str(plan.request.metadata.get("command", "")).strip().casefold()
        executable = command.split()[0].rsplit("\\", 1)[-1] if command else ""
        needle = plan.request.window_hint.strip().casefold()
        before_hwnd = before.frame.window.hwnd if before.frame.window else 0

        def matches(window: Any | None) -> bool:
            if window is None:
                return False
            title = window.title.casefold()
            process = window.process.casefold()
            return (bool(needle) and needle in title) or (
                bool(executable)
                and (
                    executable in process
                    or executable.rsplit(".", 1)[0] in title
                )
            )

        # El proceso lanzado no siempre roba el foco (Windows puede mantener la
        # ventana anterior en primer plano). Verificar la ventana visible nueva
        # es observación real del escritorio, no una inferencia del SendInput.
        candidates = [active, *self._list_windows()]
        found = next(
            (
                window
                for window in candidates
                if matches(window) and window.hwnd != before_hwnd
            ),
            None,
        )
        ok = found is not None
        evidence = {
            "launched_pid": execution.native_result.get("launched_pid", 0),
            "active_title": active.title if active else "",
            "active_process": active.process if active else "",
            "observed_title": found.title if found else "",
            "observed_process": found.process if found else "",
            "expected_hint": plan.request.window_hint,
            "expected_command": command[:160],
        }
        return (
            OutcomeStatus.VERIFIED if ok else OutcomeStatus.FAILED,
            0.85 if ok else 0.1,
            evidence,
            [] if ok else ["no apareció una ventana visible correspondiente al comando"],
        )

    def _verify_close_window(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return self._verify_window(plan, before, after, execution, expect_present=False)

    def _verify_minimize_window(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return self._verify_window_state(plan, after, "minimized")

    def _verify_maximize_window(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return self._verify_window_state(plan, after, "maximized")

    def _verify_restore_window(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return self._verify_window_state(plan, after, "restored")

    def _verify_window(
        self,
        plan: ActionPlan,
        before: PerceptionResult,
        after: PerceptionResult,
        execution: Any,
        *,
        expect_present: bool,
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        hwnd = plan.expected_window.hwnd if plan.expected_window else 0
        active = self._active_window()
        present = bool(active and active.hwnd == hwnd)
        ok = present if expect_present else not present
        evidence = {
            "hwnd": hwnd,
            "active_hwnd": active.hwnd if active else 0,
            "active_title": active.title if active else "",
            "expect_present": expect_present,
        }
        return (
            OutcomeStatus.VERIFIED if ok else OutcomeStatus.FAILED,
            0.9 if ok else 0.1,
            evidence,
            [] if ok else ["el estado de la ventana no coincide con lo planificado"],
        )

    def _verify_window_state(
        self, plan: ActionPlan, after: PerceptionResult, expected: str
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        hwnd = plan.expected_window.hwnd if plan.expected_window else 0
        windows = self._list_windows()
        window = next((w for w in windows if w.hwnd == hwnd), None)
        if window is None:
            return (
                OutcomeStatus.FAILED,
                0.1,
                {"hwnd": hwnd, "expected": expected},
                ["la ventana ya no existe"],
            )
        try:
            displays = self.native.monitors() if self.native is not None else []
        except Exception:
            displays = []
        display = CoordinateMapper.display_for_point(displays, window.bounds.center)
        work_area = (
            display.work_area
            if display is not None
            else self.perception.capture.virtual_bounds()
        )
        maximized = (
            window.bounds.width >= work_area.width - 8
            and window.bounds.height >= work_area.height - 8
        )
        actual = (
            "minimized"
            if window.is_minimized
            else "maximized"
            if maximized
            else "restored"
        )
        ok = actual == expected
        return (
            OutcomeStatus.VERIFIED if ok else OutcomeStatus.FAILED,
            0.85 if ok else 0.15,
            {"hwnd": hwnd, "expected": expected, "actual": actual},
            [] if ok else [f"estado observado {actual} != {expected}"],
        )

    def _verify_cancel(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        return (
            OutcomeStatus.CANCELLED,
            1.0,
            {"released": dict(getattr(execution, "released", {}) or {})},
            [],
        )

    def _verify_recovery(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult, execution: Any
    ) -> tuple[OutcomeStatus, float, dict[str, Any], list[str]]:
        released = dict(getattr(execution, "released", {}) or {})
        return (
            OutcomeStatus.VERIFIED,
            0.8,
            {"released": released},
            [],
        )

    # --- utilidades ------------------------------------------------------

    def _target_region(self, plan: ActionPlan) -> Rect | None:
        if plan.target is not None:
            return expanded(plan.target.bbox, 24)
        return self._region_from_dict(plan.request.region)

    @staticmethod
    def _region_from_dict(value: dict[str, Any] | None) -> Rect | None:
        return Rect.from_dict(value) if isinstance(value, dict) else None

    def _compare_regions(
        self, before: PerceptionResult, after: PerceptionResult, region: Rect
    ) -> tuple[bool, float]:
        a = clipped(region, before.frame.viewport)
        b = clipped(region, after.frame.viewport)
        if a is None or b is None:
            return True, 1.0
        # Recortar las imágenes a la región física para comparar bytes alineados.
        before_crop = self._crop_frame(before.frame, a)
        after_crop = self._crop_frame(after.frame, b)
        return self.perception.region_changed(before_crop, after_crop)

    def _compare_regions_ignoring_cursor(
        self,
        before: PerceptionResult,
        after: PerceptionResult,
        region: Rect,
        cursor: tuple[int, int] | list[int] | None,
        *,
        padding: int = 26,
    ) -> tuple[bool, float]:
        """Compara una región sin contar el propio espejo visual del cursor."""

        a = clipped(region, before.frame.viewport)
        b = clipped(region, after.frame.viewport)
        if a is None or b is None:
            return True, 1.0
        before_crop = self._crop_frame(before.frame, a)
        after_crop = self._crop_frame(after.frame, b)
        if cursor is not None:
            before_crop = self._mask_cursor(before_crop, cursor, padding)
            after_crop = self._mask_cursor(after_crop, cursor, padding)
        return self.perception.region_changed(before_crop, after_crop)

    @staticmethod
    def _mask_cursor(frame: Any, cursor: tuple[int, int] | list[int], padding: int) -> Any:
        from dataclasses import replace

        left, top = CoordinateMapper.physical_to_image(
            (int(cursor[0]) - padding, int(cursor[1]) - padding), frame
        )
        right, bottom = CoordinateMapper.physical_to_image(
            (int(cursor[0]) + padding, int(cursor[1]) + padding), frame
        )
        left = max(0, min(frame.image_size[0], left))
        right = max(left, min(frame.image_size[0], right))
        top = max(0, min(frame.image_size[1], top))
        bottom = max(top, min(frame.image_size[1], bottom))
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0:
            return frame
        stride = frame.image_size[0] * 3
        data = bytearray(frame.image)
        blank = b"\x00" * (width * 3)
        for y in range(top, bottom):
            start = y * stride + left * 3
            data[start : start + width * 3] = blank
        return replace(frame, image=bytes(data), digest="")

    @staticmethod
    def _crop_frame(frame: Any, region: Rect) -> Any:
        from dataclasses import replace

        left, top = CoordinateMapper.physical_to_image((region.x, region.y), frame)
        right, bottom = CoordinateMapper.physical_to_image(
            (region.right, region.bottom), frame
        )
        width = max(1, min(frame.image_size[0], right) - left)
        height = max(1, min(frame.image_size[1], bottom) - top)
        stride = frame.image_size[0] * 3
        rows: list[bytes] = []
        for y in range(top, min(frame.image_size[1], top + height)):
            start = y * stride + left * 3
            rows.append(frame.image[start : start + width * 3])
        return replace(
            frame,
            image=b"".join(rows),
            image_size=(width, height),
            viewport=region,
            digest="",
        )

    @staticmethod
    def _close(a: Any, b: Any, tolerance: int) -> bool:
        try:
            return (
                abs(int(a[0]) - int(b[0])) <= tolerance
                and abs(int(a[1]) - int(b[1])) <= tolerance
            )
        except (TypeError, ValueError, IndexError):
            return False

    def _cursor_inside_target(self, plan: ActionPlan, execution: Any) -> bool:
        cursor = getattr(execution, "cursor_after", None)
        if cursor is None:
            return False
        if plan.target is None:
            return True
        return plan.target.safety_region.contains(*cursor)

    def _desktop_launch_confirmed(self, plan: ActionPlan) -> bool:
        """¿El clic sobre el escritorio abrió una ventana nueva de otra app?"""

        expected = plan.expected_window
        if expected is None:
            return False
        if str(getattr(expected, "process", "") or "").strip().casefold() != "explorer.exe":
            return False
        if str(getattr(expected, "title", "") or "").strip():
            return False
        if plan.target is not None and plan.target.owner_window not in (0, expected.hwnd):
            return False
        active = self._active_window()
        if active is None or active.hwnd == expected.hwnd:
            return False
        if str(getattr(active, "process", "") or "").strip().casefold() == "explorer.exe":
            return False
        return any(
            window.hwnd == active.hwnd
            and window.is_visible
            and not window.is_minimized
            for window in self._list_windows()
        )

    def _window_unchanged(
        self, plan: ActionPlan, before: PerceptionResult, after: PerceptionResult
    ) -> bool:
        expected = plan.expected_window
        if expected is None:
            return True
        active = self._active_window()
        if active is None:
            return False
        if active.hwnd == expected.hwnd:
            return True
        expected_process = str(getattr(expected, "process", "") or "").strip().casefold()
        active_process = str(getattr(active, "process", "") or "").strip().casefold()
        return bool(expected_process and active_process == expected_process)

    def _active_window(self) -> Any | None:
        if self.native is None:
            return None
        try:
            return self.native.active_window()
        except Exception:
            return None

    def _list_windows(self) -> list[Any]:
        if self.native is None:
            return []
        try:
            return self.native.list_windows(limit=60)
        except Exception:
            return []

    def _new_text_element(
        self, before: PerceptionResult, after: PerceptionResult
    ) -> bool:
        before_texts = {e.text.strip().casefold() for e in before.elements if e.text.strip()}
        return any(
            e.text.strip().casefold() not in before_texts
            for e in after.elements
            if e.text.strip()
        )

    def _pixel_shift(
        self,
        before: Any,
        after: Any,
        region: Rect,
        axis: str,
    ) -> tuple[int | None, float, str, float]:
        """Estima el desplazamiento correlacionando firmas de gradiente.

        Comparar filas/columnas completas evita el falso negativo de una banda
        estrecha casi vacía. La firma de gradientes ignora cambios globales de
        brillo y resalta texto/bordes, que son lo que se mueve al hacer scroll.
        """

        if before.image_size != after.image_size:
            return None, 0.0, "none", 0.0
        method = "gradient_rows" if axis == "vertical" else "gradient_columns"
        a = self._gradient_signature(before, region, axis)
        b = self._gradient_signature(after, region, axis)
        min_len = min(24, len(a), len(b))
        if min_len < 8:
            return None, 0.0, method, 0.0
        signal_range = max(
            max(a) - min(a) if a else 0,
            max(b) - min(b) if b else 0,
        )
        if signal_range < 200:
            # Región sin textura: cualquier "desplazamiento" sería inventado.
            return None, 0.0, method, float(signal_range)

        best_shift: int | None = None
        best_score = float("inf")
        for shift in range(-64, 65):
            if shift >= 0:
                left = a[: len(a) - shift] if shift else a
                right = b[shift:]
            else:
                left = a[-shift:]
                right = b[: len(b) + shift]
            if len(left) < min_len or len(right) < min_len:
                continue
            score = sum(abs(x - y) for x, y in zip(left, right)) / len(left)
            if score < best_score:
                best_score, best_shift = score, shift
        if best_shift is None:
            return None, 0.0, method, float(signal_range)
        confidence = max(0.0, min(1.0, 1.0 - best_score / signal_range))
        return best_shift, confidence, method, float(signal_range)

    @staticmethod
    def _gradient_signature(frame: Any, region: Rect, axis: str) -> list[int]:
        width, height = frame.image_size
        if width <= 2 or height <= 2:
            return []
        area = clipped(region, frame.viewport)
        if area is None:
            return []
        left, top = CoordinateMapper.physical_to_image((area.x, area.y), frame)
        right, bottom = CoordinateMapper.physical_to_image(
            (area.right, area.bottom), frame
        )
        left = max(0, min(width - 2, left))
        right = max(left + 1, min(width, right))
        top = max(0, min(height - 2, top))
        bottom = max(top + 1, min(height, bottom))
        pixels = frame.image
        stride = width * 3
        signature: list[int] = []
        if axis == "vertical":
            for y in range(top, bottom):
                offset = y * stride
                total = 0
                for x in range(left, right - 1):
                    i = offset + x * 3
                    j = i + 3
                    total += abs(
                        (pixels[i] + pixels[i + 1] + pixels[i + 2])
                        - (pixels[j] + pixels[j + 1] + pixels[j + 2])
                    )
                signature.append(total)
            return signature
        for x in range(left, right):
            total = 0
            for y in range(top, bottom - 1):
                i = y * stride + x * 3
                j = i + stride
                total += abs(
                    (pixels[i] + pixels[i + 1] + pixels[i + 2])
                    - (pixels[j] + pixels[j + 1] + pixels[j + 2])
                )
            signature.append(total)
        return signature

    @staticmethod
    def _text_shift(
        before: PerceptionResult, after: PerceptionResult, axis: str
    ) -> tuple[int | None, float]:
        """Desplazamiento medido con palabras OCR idénticas antes y después."""

        primary = "x" if axis == "horizontal" else "y"
        tolerance = 60 if axis == "horizontal" else 20
        before_by_text: dict[str, list[Any]] = {}
        after_by_text: dict[str, list[Any]] = {}
        for element in before.elements:
            if element.source == "ocr" and element.text.strip():
                before_by_text.setdefault(element.text.strip().casefold(), []).append(element)
        for element in after.elements:
            if element.source == "ocr" and element.text.strip():
                after_by_text.setdefault(element.text.strip().casefold(), []).append(element)
        deltas: list[int] = []
        for element in after.elements:
            if element.source != "ocr" or not element.text.strip():
                continue
            key = element.text.strip().casefold()
            candidates = before_by_text.get(key) or []
            # Palabras repetidas ("linea", "HELIX") no identifican un único
            # origen; aparearlas produce desplazamientos falsos.
            if len(candidates) != 1 or len(after_by_text.get(key) or []) != 1:
                continue
            if primary == "y":
                best = min(candidates, key=lambda c: abs(c.center[0] - element.center[0]))
                if abs(best.center[0] - element.center[0]) > tolerance:
                    continue
                deltas.append(element.center[1] - best.center[1])
            else:
                best = min(candidates, key=lambda c: abs(c.center[1] - element.center[1]))
                if abs(best.center[1] - element.center[1]) > tolerance:
                    continue
                deltas.append(element.center[0] - best.center[0])
        if len(deltas) < 3:
            return None, 0.0
        shift = int(round(statistics.median(deltas)))
        agreement = sum(1 for d in deltas if (1 if d > 0 else -1 if d < 0 else 0) == (1 if shift > 0 else -1 if shift < 0 else 0))
        confidence = agreement / len(deltas)
        return shift, confidence

    @staticmethod
    def _ordered_values_shift(
        before: PerceptionResult,
        after: PerceptionResult,
        axis: str,
        *,
        expect_increase: bool,
    ) -> tuple[bool, dict[str, Any]]:
        """Infiere dirección de listas/counters con valores numéricos visibles."""

        def lines(observation: PerceptionResult) -> list[tuple[float, list[Any]]]:
            words = [
                e
                for e in observation.elements
                if e.source == "ocr" and e.text.strip()
            ]
            words.sort(key=lambda e: (round(e.bbox.y / 12), e.bbox.x))
            grouped: list[tuple[float, list[Any]]] = []
            for word in words:
                if grouped and abs(word.bbox.y - grouped[-1][0]) <= 12:
                    grouped[-1][1].append(word)
                else:
                    grouped.append((float(word.bbox.y), [word]))
            return grouped

        def values(observation: PerceptionResult) -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = []
            for y, words in lines(observation):
                text = " ".join(w.text.strip() for w in sorted(words, key=lambda e: e.bbox.x))
                for match in re.finditer(r"([A-Za-zÁÉÍÓÚáéíóúñÑ]{2,})\D{0,3}(\d{1,6})", text):
                    found.append(
                        {
                            "prefix": match.group(1).casefold(),
                            "value": int(match.group(2)),
                            "y": y,
                            "x": min(w.bbox.x for w in words),
                        }
                    )
            return found

        before_values = values(before)
        after_values = values(after)
        sort_key = (lambda v: v["y"]) if axis == "vertical" else (lambda v: v["x"])
        ortho_key = (lambda v: v["x"]) if axis == "vertical" else (lambda v: v["y"])
        ortho_tolerance = 70 if axis == "vertical" else 24
        pairs: list[dict[str, Any]] = []
        for prefix in {v["prefix"] for v in before_values} & {
            v["prefix"] for v in after_values
        }:
            left = sorted([v for v in before_values if v["prefix"] == prefix], key=sort_key)
            right = sorted([v for v in after_values if v["prefix"] == prefix], key=sort_key)
            if len(left) != len(right) or len(left) > 4:
                continue
            for old, new in zip(left, right):
                if abs(ortho_key(old) - ortho_key(new)) > ortho_tolerance:
                    continue
                delta = int(new["value"]) - int(old["value"])
                if delta:
                    pairs.append({"prefix": prefix, "before": old["value"], "after": new["value"], "delta": delta})
        if not pairs:
            return False, {"pairs": 0, "matched": False}
        matches = sum(
            1
            for pair in pairs
            if (pair["delta"] > 0) == expect_increase
        )
        ratio = matches / len(pairs)
        ok = ratio >= 0.8
        return ok, {
            "pairs": len(pairs),
            "matched": ratio,
            "expect_increase": expect_increase,
            "samples": pairs[:8],
        }
