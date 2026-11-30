"""Ejecución física de acciones del Computer Use Runtime.

Cada entrada nativa se envuelve en comprobaciones de cancelación,
registro de botones/teclas pulsados y liberación garantizada en ``finally``.
El ejecutor no decide éxito: solo reporta lo que hizo; la verificación posterior
decide si la acción se confirmó en pantalla.
"""

from __future__ import annotations

import logging
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .geometry import Rect
from .native import NativeInput, NativeInputError
from .perception import PerceptionEngine, PerceptionResult, expanded
from .planning import ActionPlan, ActionType, PlanStep, is_editable_control_type
from .states import CancellationToken, RuntimeCancelled
from .targeting import TargetRejected, TargetingEngine

logger = logging.getLogger(__name__)


@dataclass
class ExecutionResult:
    """Registro saneado de lo que el ejecutor realmente hizo."""

    ok: bool
    action: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    cursor_before: tuple[int, int] | None = None
    cursor_after: tuple[int, int] | None = None
    target_point: tuple[int, int] | None = None
    drag_start: tuple[int, int] | None = None
    drag_end: tuple[int, int] | None = None
    released: dict[str, int] = field(default_factory=dict)
    native_result: dict[str, Any] = field(default_factory=dict)
    clipboard_before: str = ""
    clipboard_after: str = ""
    error: str = ""
    cancelled: bool = False
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "action": self.action,
            "steps": self.steps,
            "cursor_before": list(self.cursor_before or ()),
            "cursor_after": list(self.cursor_after or ()),
            "target_point": list(self.target_point or ()),
            "drag_start": list(self.drag_start or ()),
            "drag_end": list(self.drag_end or ()),
            "released": self.released,
            "native_result": self.native_result,
            "clipboard_changed": bool(
                self.clipboard_before or self.clipboard_after
            )
            and self.clipboard_before != self.clipboard_after,
            "error": self.error[:300],
            "cancelled": self.cancelled,
            "evidence": self.evidence,
        }


class Executor:
    """Ejecuta los pasos de un :class:`ActionPlan` contra Windows."""

    def __init__(
        self,
        native: NativeInput,
        perception: PerceptionEngine,
        targeting: TargetingEngine,
        *,
        allowed_commands: Iterable[str] = (),
    ) -> None:
        self.native = native
        self.perception = perception
        self.targeting = targeting
        self.allowed_commands = tuple(
            str(command).strip().casefold() for command in allowed_commands if str(command).strip()
        )

    def execute(
        self,
        plan: ActionPlan,
        before: PerceptionResult,
        token: CancellationToken,
        feedback: Any | None = None,
    ) -> ExecutionResult:
        """Ejecuta el plan. Nunca lanza excepciones de entrada al llamador."""

        action = plan.request.action_type
        result = ExecutionResult(
            ok=False,
            action=action.value,
            cursor_before=self._safe_cursor(),
            target_point=(plan.target.center if plan.target else plan.request.coordinate),
        )
        if action is ActionType.COPY:
            result.clipboard_before = self._clipboard_digest()
        try:
            for step in plan.steps:
                token.raise_if_cancelled()
                if step.kind in {"capture_after", "verify", "emit_evidence"}:
                    # El runtime captura y verifica después de que esta función vuelve.
                    result.steps.append({"kind": step.kind, "skipped": "runtime"})
                    continue
                self._execute_step(step, plan, before, token, feedback, result)
                result.steps.append({"kind": step.kind, "ok": True})
            result.ok = True
            if action is ActionType.COPY:
                result.clipboard_after = self._clipboard_digest()
        except RuntimeCancelled as exc:
            result.cancelled = True
            result.error = str(exc)[:300]
            self._feedback(feedback, "warning", result.error)
        except (TargetRejected, NativeInputError, RuntimeError, ValueError) as exc:
            result.error = str(exc)[:300]
            self._feedback(feedback, "warning", result.error)
        except Exception as exc:  # pragma: no cover - defensa ante fallo nativo inesperado
            result.error = f"{type(exc).__name__}: {exc}"[:300]
            logger.exception("Fallo inesperado ejecutando %s", action.value)
        finally:
            try:
                result.released = self.native.force_release()
                result.released["modifiers"] = self.native.release_all_modifiers()
            except Exception as exc:
                result.error = result.error or f"fallo al liberar entrada: {exc}"[:300]
            result.cursor_after = self._safe_cursor()
            # Se suelta la entrada, no la sesión: ``release()`` ocultaría el
            # frame y la tarjeta de salida durante el resto de la sesión. El
            # El cursor vuelve a idle para no quedar semitransparente.
            self._feedback(feedback, "pulse", "idle")
        return result

    def _execute_step(
        self,
        step: PlanStep,
        plan: ActionPlan,
        before: PerceptionResult,
        token: CancellationToken,
        feedback: Any | None,
        result: ExecutionResult,
    ) -> None:
        kind = step.kind
        request = plan.request

        if kind in {"observe", "resolve_target"}:
            self._feedback(feedback, "observing")
            return

        if kind == "validate_target":
            self._validate_targets(plan, before)
            return

        if kind == "capture_before":
            result.evidence["before_digest"] = before.frame.digest
            return

        if kind in {"move", "pre_move"}:
            point = (
                step.payload.get("point")
                or (plan.target.center if plan.target else None)
                or request.coordinate
            )
            if point is None:
                raise NativeInputError("No hay punto para mover el cursor.")
            x, y = int(point[0]), int(point[1])
            self._feedback(feedback, "cursor_state", "move", (x, y))
            actual = self.native.move_cursor(x, y)
            result.target_point = (x, y)
            result.native_result["pre_move"] = list(actual)
            self._feedback(feedback, "cursor_state", "move", actual)
            return

        if kind == "verify_cursor_landed":
            cursor = self.native.cursor_position()
            target_point = result.target_point or (
                plan.target.center if plan.target else request.coordinate
            )
            if target_point is None:
                raise NativeInputError("No se pudo verificar el destino del cursor.")
            if plan.target is not None:
                if not plan.target.safety_region.contains(*cursor):
                    raise NativeInputError(
                        f"El cursor {cursor} no cayó en la región segura del objetivo."
                    )
            elif (
                abs(cursor[0] - int(target_point[0])) > 3
                or abs(cursor[1] - int(target_point[1])) > 3
            ):
                raise NativeInputError("El cursor no llegó a la coordenada indicada.")
            result.native_result["cursor_landed"] = list(cursor)
            return

        if kind in {"focus", "focus_editable"}:
            self._focus_editable(step, plan, result, feedback, token)
            return

        if kind == "verify_focused_editable":
            self._verify_focused_editable(plan, before, result)
            return

        if kind == "click":
            point = result.target_point or (
                plan.target.center if plan.target else request.coordinate
            )
            if point is None:
                raise NativeInputError("Clic sin objetivo ni coordenada.")
            self._feedback(
                feedback, "pulse", "double_click" if step.payload.get("double") else "click"
            )
            actual = self.native.click(
                int(point[0]),
                int(point[1]),
                button=str(step.payload.get("button", "left")),
                double=bool(step.payload.get("double")),
                cancelled=token.cancelled,
            )
            result.native_result["click"] = list(actual)
            result.cursor_after = actual
            return

        if kind == "scroll":
            point = result.target_point or (
                plan.target.center if plan.target else request.coordinate
            )
            if point is None:
                raise NativeInputError("Scroll sin objetivo ni coordenada.")
            axis = str(step.payload.get("axis", "vertical"))
            direction = str(step.payload.get("direction", "down"))
            if axis == "horizontal" and direction not in {"left", "right"}:
                raise NativeInputError("Dirección horizontal inválida para scroll.")
            if axis == "vertical" and direction not in {"up", "down"}:
                raise NativeInputError("Dirección vertical inválida para scroll.")
            self._feedback(feedback, "pulse", "scroll")
            actual = self.native.scroll(
                int(point[0]),
                int(point[1]),
                direction=direction,
                amount=int(step.payload.get("amount", 1)),
                cancelled=token.cancelled,
            )
            result.native_result["scroll"] = list(actual)
            result.cursor_after = actual
            return

        if kind == "drag":
            start = step.payload.get("start")
            end = step.payload.get("end")
            if start is None or end is None:
                raise NativeInputError("Arrastre sin origen o destino.")
            result.drag_start = (int(start[0]), int(start[1]))
            result.drag_end = (int(end[0]), int(end[1]))
            self._feedback(feedback, "cursor_state", "drag_start", result.drag_start)
            try:
                actual = self.native.drag(
                    result.drag_start,
                    result.drag_end,
                    duration=float(step.payload.get("duration", 0.4)),
                    cancelled=token.cancelled,
                )
            finally:
                self._feedback(feedback, "cursor_state", "drag_end", result.drag_end)
            result.native_result["drag"] = list(actual)
            result.cursor_after = actual
            return

        if kind == "type_text":
            self._feedback(feedback, "pulse", "typing")
            count = self.native.type_text(request.text, cancelled=token.cancelled)
            result.native_result["typed_chars"] = count
            return

        if kind == "press_key":
            self._feedback(feedback, "pulse", "key")
            self.native.press_key(request.keys, cancelled=token.cancelled)
            result.native_result["keys"] = request.keys[:120]
            return

        if kind == "select_text":
            self.native.press_key("ctrl+a", cancelled=token.cancelled)
            result.native_result["selection"] = "ctrl+a"
            return

        if kind == "copy":
            self.native.press_key("ctrl+c", cancelled=token.cancelled)
            result.native_result["clipboard"] = "copied"
            return

        if kind == "paste":
            self._feedback(feedback, "pulse", "typing")
            self.native.press_key("ctrl+v", cancelled=token.cancelled)
            result.native_result["clipboard"] = "pasted"
            return

        if kind == "release_modifiers":
            result.native_result["modifiers_released"] = self.native.release_all_modifiers()
            return

        if kind == "wait_for_region_change":
            region = Rect.from_dict(step.payload.get("region")) if step.payload.get("region") else before.frame.viewport
            timeout = max(0.1, float(step.payload.get("timeout_s", request.timeout_s)))
            deadline = time.monotonic() + timeout
            # La línea base debe tener el mismo tamaño/enquadre que las muestras:
            # ``before.frame`` es la captura completa de la ventana, no de la región.
            baseline = self.perception.observe(
                region=region, use_ocr=False, use_uia=False
            ).frame
            changed = False
            while time.monotonic() < deadline:
                token.raise_if_cancelled()
                fresh = self.perception.observe(
                    region=region, use_ocr=False, use_uia=False
                )
                changed, ratio = self.perception.region_changed(
                    baseline, fresh.frame
                )
                if changed:
                    result.native_result["wait_changed_ratio"] = ratio
                    break
                time.sleep(0.08)
            if not changed:
                raise NativeInputError("La región no cambió antes del timeout.")
            return

        if kind == "open_window":
            self._open_window(plan, result)
            return

        if kind == "switch_window":
            hwnd = int(step.payload.get("hwnd") or 0)
            ok = self.native.focus_window(hwnd)
            result.native_result["focused_hwnd"] = hwnd
            if not ok:
                raise NativeInputError("No se pudo activar la ventana indicada.")
            return

        if kind in {"close_window", "minimize_window", "maximize_window", "restore_window"}:
            hwnd = int(step.payload.get("hwnd") or 0)
            if kind == "close_window":
                ok = self.native.close_window(hwnd)
            else:
                command = {
                    "minimize_window": "minimize",
                    "maximize_window": "maximize",
                    "restore_window": "restore",
                }[kind]
                ok = self.native.show_window(hwnd, command)
            result.native_result["window_action"] = kind
            if not ok:
                raise NativeInputError(f"No se pudo completar {kind}.")
            return

        if kind in {
            "screenshot",
            "ocr",
            "accessibility_tree",
            "verify_window_state",
            "cancel",
            "recovery",
        }:
            self._feedback(feedback, "pulse", kind)
            return

        raise NativeInputError(f"Paso no soportado por el ejecutor: {kind}")

    def _focus_editable(
        self,
        step: PlanStep,
        plan: ActionPlan,
        result: ExecutionResult,
        feedback: Any | None = None,
        token: Any | None = None,
    ) -> None:
        """Enfoca un control editable y exige HasKeyboardFocus.

        UIA ``SetFocus`` falla en controles WinUI (por ejemplo el Bloc de notas
        de Windows 11): el elemento es enfocable pero rechaza ``SetFocus``. En
        ese caso se hace clic físico sobre el área editable, que es la misma
        entrada que haría el usuario, y se vuelve a comprobar el foco.
        """

        hwnd = int(
            step.payload.get("hwnd")
            or plan.request.window_hwnd
            or (plan.expected_window.hwnd if plan.expected_window else 0)
            or 0
        )
        provider = getattr(self.perception, "uia", None)
        focus_fn = getattr(provider, "focus_editable", None)
        if not callable(focus_fn):
            raise NativeInputError(
                "El proveedor UIA no permite enfocar controles editables."
            )
        try:
            info = focus_fn(hwnd=hwnd)
        except Exception as exc:
            logger.debug("UIA SetFocus falló; se prueba con clic físico: %s", exc)
            info = {"ok": False, "focused": False, "reason": str(exc)[:200]}
        info = dict(info or {})
        if (not info.get("ok") or not info.get("focused")) and hwnd:
            clicked = self._focus_editable_by_click(
                provider, hwnd, feedback=feedback, token=token
            )
            if clicked is not None:
                info = clicked
        evidence = {
            "ok": bool(info.get("ok", False)),
            "focused": bool(info.get("focused", False)),
            "control_type": str(info.get("control_type") or "")[:80],
            "reason": str(info.get("reason") or "")[:200],
            "method": str(info.get("method") or "uia_set_focus")[:40],
        }
        result.evidence["focus"] = evidence
        result.native_result["focus"] = {
            "hwnd": hwnd,
            "focused": evidence["focused"],
            "method": evidence["method"],
        }
        if not evidence["ok"] or not evidence["focused"]:
            raise NativeInputError(
                evidence["reason"]
                or "No se pudo enfocar un control editable con UIA; no se escribirá."
            )

    def _focus_editable_by_click(
        self,
        provider: Any,
        hwnd: int,
        *,
        feedback: Any | None,
        token: Any | None,
    ) -> dict[str, Any] | None:
        """Enfoca el editor con un clic real cuando UIA SetFocus no funciona."""

        elements_fn = getattr(provider, "elements", None)
        if not callable(elements_fn):
            return None
        try:
            elements = list(elements_fn(hwnd=hwnd) or [])
        except Exception as exc:
            logger.debug("No se pudo enumerar UIA para el clic de foco: %s", exc)
            return None
        candidates = [
            element
            for element in elements
            if (
                is_editable_control_type(element.control_type)
                or (
                    str(element.control_type).strip().casefold() == "pane"
                    and str(element.automation_id).strip() == "15"
                )
            )
            and element.enabled
            and not element.is_password
            and not element.is_read_only
            and element.bbox.width > 8
            and element.bbox.height > 8
            and (not element.owner_window or element.owner_window == hwnd)
        ]
        if not candidates:
            return None
        chosen = max(candidates, key=lambda element: element.bbox.width * element.bbox.height)
        point = chosen.bbox.center
        self._feedback(feedback, "cursor_state", "move", point)
        try:
            self.native.click(
                point[0],
                point[1],
                cancelled=token.cancelled if token is not None else None,
            )
        finally:
            self._feedback(feedback, "pulse", "click")
        try:
            refreshed = list(elements_fn(hwnd=hwnd) or [])
        except Exception:
            refreshed = []
        focused = next(
            (
                element
                for element in refreshed
                if element.has_keyboard_focus
                and (
                    is_editable_control_type(element.control_type)
                    or (
                        str(element.control_type).strip().casefold() == "pane"
                        and str(element.automation_id).strip() == "15"
                    )
                )
            ),
            None,
        )
        active = self.native.active_window()
        focused_ok = focused is not None or (
            active is not None and active.hwnd == hwnd
        )
        return {
            "ok": focused_ok,
            "focused": focused_ok,
            "control_type": (
                focused.control_type if focused is not None else chosen.control_type
            ),
            "name": chosen.name,
            "reason": "" if focused_ok else "el clic no confirmó el foco editable",
            "method": "physical_click",
        }

    def _validate_targets(self, plan: ActionPlan, before: PerceptionResult) -> None:
        if plan.target is None and plan.request.action_type in {
            ActionType.LEFT_CLICK,
            ActionType.RIGHT_CLICK,
            ActionType.DOUBLE_CLICK,
            ActionType.CLICK_AT,
            ActionType.SCROLL_VERTICAL,
            ActionType.SCROLL_HORIZONTAL,
            ActionType.DRAG,
        }:
            raise NativeInputError("La acción requiere un objetivo visible.")
        for target in (plan.target, plan.destination):
            if target is None:
                continue
            self.targeting.require(
                target,
                before,
                expected_window=plan.expected_window,
                require_focus=True,
                allow_consequential=plan.risk.value == "high",
            )

    def _verify_focused_editable(
        self,
        plan: ActionPlan,
        before: PerceptionResult,
        result: ExecutionResult | None = None,
    ) -> None:
        action = plan.request.action_type
        needs_editable = action in {
            ActionType.TYPE_TEXT,
            ActionType.PASTE,
            ActionType.SELECT_TEXT,
            ActionType.COPY,
        }
        fresh_focus = (result.evidence.get("focus") if result is not None else None) or {}
        if fresh_focus.get("ok") and fresh_focus.get("focused"):
            # `before` se capturó antes del SetFocus; la comprobación ya la hizo
            # el proveedor UIA con HasKeyboardFocus sobre el elemento enfocado.
            return
        focused = [
            element
            for element in before.uia_elements
            if element.has_keyboard_focus
        ]
        if not focused:
            if not needs_editable:
                return
            # UIA es opcional. Si el proveedor no expone foco, se usa la única
            # fuente de verdad disponible: el píxel pintado. Un campo con foco
            # muestra un caret parpadeante; con el texto ya seleccionado el
            # caret puede dejar de parpadear, así que también se acepta la
            # combinación de ventana activa correcta + objetivo verificado +
            # píxeles con texto/selección. Sin objetivo no se escribe nada.
            if plan.target is None:
                raise NativeInputError(
                    "No se pudo confirmar un campo editable con foco; no se escribirá."
                )
            region = expanded(plan.target.bbox, 6)
            caret_blink = False
            try:
                previous = self.perception.observe(
                    region=region, use_ocr=False, use_uia=False
                )
                for _ in range(3):
                    time.sleep(0.28)
                    current = self.perception.observe(
                        region=region, use_ocr=False, use_uia=False
                    )
                    caret_blink, _ = self.perception.region_changed(
                        previous.frame, current.frame
                    )
                    if caret_blink:
                        break
                    previous = current
            except Exception:
                caret_blink = False
            if not caret_blink:
                active = self.native.active_window()
                expected_hwnd = (
                    plan.expected_window.hwnd if plan.expected_window else 0
                )
                window_ok = active is not None and (
                    not expected_hwnd or active.hwnd == expected_hwnd
                )
                textual = False
                try:
                    sample = self.perception.observe(
                        region=region, use_ocr=False, use_uia=False
                    )
                    textual = self._region_has_textual_pixels(sample.frame)
                except Exception:
                    textual = False
                if not (
                    window_ok
                    and textual
                    and plan.target.confidence >= 0.65
                    and (
                        plan.target.owner_window == 0
                        or not expected_hwnd
                        or plan.target.owner_window == expected_hwnd
                    )
                ):
                    raise NativeInputError(
                        "No se pudo confirmar un campo editable con foco; no se escribirá."
                    )
            return
        element = focused[0]
        if element.is_password:
            raise NativeInputError(
                "El campo con foco es una contraseña; se bloquea la escritura para no revelar secretos."
            )
        if needs_editable and element.is_read_only:
            raise NativeInputError("El campo con foco es de solo lectura.")
        if not element.enabled:
            raise NativeInputError("El campo con foco no está habilitado.")

    @staticmethod
    def _region_has_textual_pixels(frame: Any) -> bool:
        """Detecta trazos de texto/selección sin depender de OCR ni UIA."""

        width, height = frame.image_size
        if width < 4 or height < 4:
            return False
        data = frame.image
        counts: dict[tuple[int, int, int], int] = {}
        samples = 0
        for y in range(0, height, 3):
            row = y * width * 3
            for x in range(0, width, 3):
                i = row + x * 3
                color = (data[i], data[i + 1], data[i + 2])
                counts[color] = counts.get(color, 0) + 1
                samples += 1
        if samples < 8:
            return False
        dominant = max(counts.values())
        non_dominant = samples - dominant
        dark = sum(
            count
            for (r, g, b), count in counts.items()
            if 0.299 * r + 0.587 * g + 0.114 * b < 110
        )
        return len(counts) >= 8 and non_dominant >= max(12, samples * 0.05) and dark >= 4

    def _open_window(self, plan: ActionPlan, result: ExecutionResult) -> None:
        """Abre una aplicación permitida, sin shell ni comandos arbitrarios."""

        command = str(plan.request.metadata.get("command", "")).strip()
        if not command:
            raise NativeInputError(
                "open_window requiere un command explícito en metadata y permitido por configuración."
            )
        parts = command.split()
        if command.casefold() not in self.allowed_commands and parts[0].casefold() not in self.allowed_commands:
            raise NativeInputError("El comando no está en la lista blanca del runtime.")
        try:
            process = subprocess.Popen(
                parts, shell=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        except Exception as exc:
            raise NativeInputError(f"No se pudo iniciar la aplicación: {exc}") from exc
        result.native_result["launched_pid"] = int(process.pid)

    def _safe_cursor(self) -> tuple[int, int] | None:
        try:
            return self.native.cursor_position()
        except Exception:
            return None

    def _clipboard_digest(self) -> str:
        try:
            return str(getattr(self.native, "clipboard_digest")())
        except Exception:
            return ""

    @staticmethod
    def _feedback(feedback: Any | None, method: str, *args: Any) -> None:
        if feedback is None:
            return
        callback = getattr(feedback, method, None)
        if callable(callback):
            try:
                callback(*args)
            except Exception:
                pass
