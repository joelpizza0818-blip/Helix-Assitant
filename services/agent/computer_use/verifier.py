"""Verificación observable de acciones.

Una acción solo se declara ``verified`` cuando una señal del sistema confirma
el efecto esperado. Si la acción se envió pero no existe una señal fiable, el
resultado es ``unverifiable``; nunca se asume éxito por el mero envío. El bucle
de espera respeta la cancelación para que la parada de emergencia corte en
menos de 500 ms.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from .errors import TaskCancelled
from .models import (
    ActionKind,
    ActionOutcome,
    ElementInfo,
    Expectation,
    VerificationResult,
)

CancellationCheck = Callable[[], bool]
Probe = Callable[[], "ObservationProbe"]


@dataclass(frozen=True)
class ObservationProbe:
    """Estado observable recogido en un instante concreto."""

    tree_digest: str | None = None
    element: ElementInfo | None = None
    focused_element_id: str | None = None
    capture_digest: str | None = None
    text_found: bool | None = None
    window_title: str | None = None
    window_id: str | None = None
    error: str | None = None


def default_expectation(
    action: ActionKind,
    *,
    element_id: str | None = None,
    text: str | None = None,
    timeout_s: float = 3.0,
    poll_s: float = 0.12,
) -> Expectation:
    """Deduce la condición verificable más fuerte disponible para una acción."""
    kind = "tree_changed"
    value = None
    if action is ActionKind.SET_VALUE:
        kind = "element_value"
        value = text
    elif action in {ActionKind.TYPE_TEXT}:
        kind = "element_value" if element_id else "tree_changed"
        value = text
    elif action in {
        ActionKind.TOGGLE,
        ActionKind.SELECT,
        ActionKind.EXPAND,
        ActionKind.COLLAPSE,
    }:
        kind = "element_exists"
    elif action in {ActionKind.FOCUS, ActionKind.RAISE}:
        kind = "element_focused"
    elif action is ActionKind.READ_TEXT:
        kind = "none"
    elif action in {ActionKind.SCROLL, ActionKind.DRAG}:
        kind = "screen_changed"
    return Expectation(
        kind=kind,
        value=value,
        element_id=element_id,
        timeout_s=timeout_s,
        poll_s=poll_s,
    )


class ActionVerifier:
    """Espera activa hasta que se cumpla la condición o venza el plazo."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._clock = clock
        self._sleep = sleeper

    def verify(
        self,
        expectation: Expectation,
        *,
        baseline: ObservationProbe,
        probe: Probe,
        cancelled: CancellationCheck | None = None,
    ) -> VerificationResult:
        started = self._clock()
        kind = str(expectation.kind or "auto").strip().casefold()
        if kind in {"none", "unverifiable"}:
            return self._result(
                ActionOutcome.UNVERIFIABLE,
                "La acción no expone una señal observable fiable en esta aplicación.",
                expectation,
                baseline,
                attempts=0,
                started=started,
            )

        timeout = max(0.0, float(expectation.timeout_s))
        poll = min(max(0.02, float(expectation.poll_s)), 1.0)
        deadline = started + timeout
        attempts = 0
        last_error: str | None = None
        last_probe = baseline

        while True:
            if cancelled is not None and cancelled():
                raise TaskCancelled("Verificación cancelada por el usuario.")
            attempts += 1
            try:
                current = probe()
            except Exception as error:  # La observación nunca debe tumbar la tarea.
                last_error = f"{type(error).__name__}: {error}"
                current = ObservationProbe(error=last_error)
            last_probe = current
            matched, reason = _matches(kind, expectation, baseline, current)
            if matched:
                return self._result(
                    ActionOutcome.VERIFIED,
                    reason,
                    expectation,
                    current,
                    attempts=attempts,
                    started=started,
                )
            now = self._clock()
            if now >= deadline:
                if last_error and _is_probe_failure(last_probe):
                    return self._result(
                        ActionOutcome.UNVERIFIABLE,
                        (
                            "La acción se envió pero no se pudo observar el "
                            f"resultado ({last_error})."
                        ),
                        expectation,
                        last_probe,
                        attempts=attempts,
                        started=started,
                    )
                return self._result(
                    ActionOutcome.FAILED,
                    f"No se observó el efecto esperado: {reason}",
                    expectation,
                    last_probe,
                    attempts=attempts,
                    started=started,
                )
            remaining = max(0.0, deadline - now)
            if cancelled is not None:
                # Esperas cortas para que la cancelación se note de inmediato.
                self._sleep(min(poll, remaining, 0.05))
            else:
                self._sleep(min(poll, remaining))

    def _result(
        self,
        outcome: ActionOutcome,
        reason: str,
        expectation: Expectation,
        observed: ObservationProbe,
        *,
        attempts: int,
        started: float,
    ) -> VerificationResult:
        return VerificationResult(
            outcome=outcome,
            reason=reason,
            expectation=expectation.to_dict(),
            observed=_observed_dict(observed),
            attempts=int(attempts),
            elapsed_ms=int(round((self._clock() - started) * 1000)),
        )


def _matches(
    kind: str,
    expectation: Expectation,
    baseline: ObservationProbe,
    current: ObservationProbe,
) -> tuple[bool, str]:
    expected = (expectation.value or "").strip()

    if kind == "element_value":
        element = current.element
        if element is None:
            return False, "el elemento ya no está presente"
        if element.password:
            return False, "el valor del campo de contraseña no se puede leer"
        value = (element.value or "").strip()
        if not expected:
            return bool(value), "el campo tiene un valor"
        if value == expected:
            return True, "el valor coincide exactamente"
        if expected.casefold() in value.casefold():
            return True, "el valor contiene el texto esperado"
        return False, "el valor del elemento todavía no coincide"

    if kind == "element_exists":
        if current.element is not None:
            return True, "el elemento está presente"
        return False, "el elemento no está presente"

    if kind == "element_focused":
        if current.focused_element_id and expectation.element_id:
            if current.focused_element_id == expectation.element_id:
                return True, "el elemento tiene el foco"
        element = current.element
        if element is not None and element.focused:
            return True, "el elemento tiene el foco"
        return False, "el elemento no tiene el foco"

    if kind == "tree_changed":
        if baseline.tree_digest is None or current.tree_digest is None:
            return False, "no hay huella del árbol para comparar"
        if baseline.tree_digest != current.tree_digest:
            return True, "el árbol de accesibilidad cambió"
        return False, "el árbol de accesibilidad no cambió"

    if kind == "screen_changed":
        if baseline.capture_digest is None or current.capture_digest is None:
            return False, "no hay huella de captura para comparar"
        if baseline.capture_digest != current.capture_digest:
            return True, "la captura de la ventana cambió"
        return False, "la captura de la ventana no cambió"

    if kind == "text_visible":
        if current.text_found is None:
            return False, "el OCR no está disponible para confirmar el texto"
        if current.text_found:
            return True, "el texto es visible en la captura"
        return False, "el texto no aparece en la captura"

    if kind == "window_title":
        title = (current.window_title or "").casefold()
        if not expected:
            return (True, "la ventana tiene título") if title else (False, "la ventana no tiene título")
        if expected.casefold() in title:
            return True, "el título de la ventana coincide"
        return False, "el título de la ventana no coincide"

    if kind == "window_changed":
        if not baseline.window_id or not current.window_id:
            return False, "no hay ventana para comparar"
        if baseline.window_id != current.window_id:
            return True, "la ventana activa cambió"
        return False, "la ventana activa no cambió"

    # Una condición desconocida no se puede verificar: se informa, no se finge.
    return False, f"condición de verificación desconocida ({kind})"


def _is_probe_failure(probe: ObservationProbe) -> bool:
    return bool(probe.error) and all(
        value is None
        for value in (
            probe.tree_digest,
            probe.element,
            probe.focused_element_id,
            probe.capture_digest,
            probe.text_found,
            probe.window_title,
        )
    )


def _observed_dict(probe: ObservationProbe) -> dict[str, object]:
    element = probe.element
    return {
        "tree_digest": probe.tree_digest,
        "element_id": element.element_id if element else None,
        "element_role": element.role if element else None,
        "element_name": (element.name[:120] if element else None),
        "element_value": (
            None
            if element is None or element.password
            else (element.value or "")[:200]
        ),
        "element_focused": bool(element.focused) if element else False,
        "focused_element_id": probe.focused_element_id,
        "capture_digest": probe.capture_digest,
        "text_found": probe.text_found,
        "window_title": (probe.window_title[:160] if probe.window_title else None),
        "window_id": probe.window_id,
        "error": probe.error,
    }
