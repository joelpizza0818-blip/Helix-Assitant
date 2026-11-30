"""Orquestador del Computer Use Runtime de HELIX.

Separa rigorosamente:
* estado lógico (RuntimeStateMachine),
* estado visual del overlay (VisualFeedback),
* posición física del cursor (NativeInput),
* ventana activa real (NativeInput.active_window),
* resultado verificado (VerificationEngine).

La fuente de verdad para actuar es una captura reciente; nunca se reutilizan
coordenadas después de un cambio de ventana, viewport, zoom, DPI o monitor.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from .confirmation import ConfirmationManager
from .execution import Executor, ExecutionResult
from .feedback import FeedbackEvent, VisualFeedback
from .geometry import Display, Rect, WindowBounds
from .native import EscHook, NativeInput, NativeInputError
from .perception import (
    OCRProvider,
    PerceptionEngine,
    PerceptionResult,
    UIAProvider,
)
from .planning import ActionPlan, ActionRequest, ActionType, Planner
from .recovery import RecoveryAction, RecoveryManager
from .states import (
    CancellationToken,
    EscController,
    RuntimeCancelled,
    RuntimeState,
    RuntimeStateMachine,
)
from .targeting import Target, TargetingEngine
from .verification import OutcomeStatus, VerificationEngine, VerificationResult

logger = logging.getLogger(__name__)


@dataclass
class RuntimeResult:
    """Resultado estructurado devuelto al agente/renderer."""

    action: str
    status: str
    ok: bool
    session_id: str = ""
    confidence: float = 0.0
    failure_reason: str = ""
    safe_retry: bool = False
    plan: dict[str, Any] | None = None
    target: dict[str, Any] | None = None
    window: dict[str, Any] | None = None
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    execution: dict[str, Any] | None = None
    verification: dict[str, Any] | None = None
    recovery: dict[str, Any] | None = None
    confirmation_required: bool = False
    confirmation_token: str = ""
    content_is_untrusted: bool = True
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "status": self.status,
            "ok": self.ok,
            "session_id": self.session_id,
            "confidence": round(self.confidence, 4),
            "failure_reason": self.failure_reason[:300],
            "safe_retry": self.safe_retry,
            "plan": self.plan,
            "target": self.target,
            "window": self.window,
            "before": self.before,
            "after": self.after,
            "execution": self.execution,
            "verification": self.verification,
            "recovery": self.recovery,
            "confirmation_required": self.confirmation_required,
            "confirmation_token": self.confirmation_token,
            "content_is_untrusted": self.content_is_untrusted,
            "evidence": self.evidence,
        }


class ComputerUseRuntime:
    """Fachada pública: sesión, acciones, cancelación y recuperación."""

    def __init__(
        self,
        *,
        native: NativeInput | None = None,
        emitter: Callable[[FeedbackEvent], None] | None = None,
        allowed_commands: tuple[str, ...] = (),
        ocr_enabled: bool = True,
        uia_enabled: bool = True,
        esc_grace_s: float = 2.5,
        capture_fn: Callable[[Any], tuple[int, int, bytes]] | None = None,
        displays: tuple[Display, ...] | None = None,
    ) -> None:
        self.native = native or NativeInput()
        self.states = RuntimeStateMachine()
        self.feedback = VisualFeedback(self.native, emitter=emitter)
        self.perception = PerceptionEngine(
            self.native,
            capture_fn=capture_fn,
            displays=displays,
            ocr=OCRProvider(enabled=ocr_enabled),
            uia=UIAProvider(enabled=uia_enabled),
        )
        self.targeting = TargetingEngine(self.perception, self.native)
        self.planner = Planner(self.targeting)
        self.confirmations = ConfirmationManager()
        self.executor = Executor(
            self.native,
            self.perception,
            self.targeting,
            allowed_commands=allowed_commands,
        )
        self.verification = VerificationEngine(self.perception, self.native)
        self.recovery = RecoveryManager(self.native)

        self._lock = threading.RLock()
        self._session_active = False
        self._session_id = ""
        self._session_token = CancellationToken()
        self._action_token = CancellationToken()
        self._esc = EscController(grace_s=esc_grace_s)
        self._hook = EscHook(on_escape=self._on_esc)
        self._displays: list[Display] = []
        self._last_result: RuntimeResult | None = None
        self._external_emitter = emitter

        self._esc.configure(
            on_cancel=lambda reason: self.cancel_action(reason),
            on_stop=lambda reason: self.stop(reason),
        )
        self.states.subscribe(self._on_state_event)

    # --- sesión ----------------------------------------------------------

    def start(
        self,
        *,
        session_id: str | None = None,
        window_hwnd: int = 0,
        monitor_index: int | None = None,
    ) -> dict[str, Any]:
        """Inicia una sesión, instala Esc y muestra frame/tarjeta."""

        with self._lock:
            if self._session_active:
                status = self.status()
                ignored: dict[str, Any] = {}
                if session_id is not None:
                    ignored["session_id"] = session_id
                if window_hwnd:
                    ignored["window_hwnd"] = window_hwnd
                if monitor_index is not None:
                    ignored["monitor_index"] = monitor_index
                detail = (
                    f" y se ignoraron {', '.join(ignored)}" if ignored else ""
                )
                status.update(
                    {
                        "ok": False,
                        "was_active": True,
                        "already_active": True,
                        "ignored_parameters": ignored,
                        "failure_reason": (
                            "La sesión ya estaba activa; no se inició una nueva sesión"
                            f"{detail}."
                        ),
                    }
                )
                return status
            self.states.reset("Iniciando Computer Use Runtime")
            self.states.transition(RuntimeState.STARTING, "start()", force=True)
            self._session_active = True
            self._session_token = CancellationToken()
            self._action_token = CancellationToken()
            self._session_id = session_id or f"cu-{uuid.uuid4().hex[:12]}"
            # Secreto nuevo por sesión: tokens de sesiones anteriores nunca sirven.
            self.confirmations = ConfirmationManager()
            self.states.transition(
                RuntimeState.OBSERVING, "Sesión iniciada", session_id=self._session_id
            )
            try:
                self._displays = self.native.monitors()
            except Exception:
                self._displays = []
            self.feedback.displays = self._displays
            self.feedback.set_runtime_state(RuntimeState.OBSERVING)
            self.feedback.set_frame(
                window=self._window_by_hwnd(window_hwnd) if window_hwnd else None,
                region=(
                    self._displays[monitor_index].bounds
                    if monitor_index is not None and 0 <= monitor_index < len(self._displays)
                    else None
                ),
            )
            self.feedback.show_card()
            self.feedback.sync_physical_cursor()
            self._hide_system_cursor()
            self._esc.configure(
                on_cancel=lambda reason: self.cancel_action(reason),
                on_stop=lambda reason: self.stop(reason),
                enabled=True,
            )
            try:
                self._hook.start()
            except Exception as exc:
                logger.warning("No se pudo instalar el hook de Esc: %s", exc)
        self._emit_status("started")
        status = self.status()
        status["ok"] = True
        status["was_active"] = False
        status["started"] = True
        return status

    def _hide_system_cursor(self) -> None:
        """Oculta el puntero nativo para que solo se vea el cursor naranja."""

        hider = getattr(self.native, "hide_system_cursor", None)
        if not callable(hider):
            return
        try:
            if not hider():
                logger.warning(
                    "No se pudo ocultar el cursor del sistema; se mantiene visible."
                )
        except Exception as exc:
            logger.warning("No se pudo ocultar el cursor del sistema: %s", exc)

    def _restore_system_cursor(self) -> None:
        restorer = getattr(self.native, "restore_system_cursor", None)
        if not callable(restorer):
            return
        try:
            restorer()
        except Exception as exc:
            logger.debug("No se pudo restaurar el cursor del sistema: %s", exc)

    def stop(self, reason: str = "Cierre solicitado") -> dict[str, Any]:
        """Cierra la sesión y libera todos los recursos de entrada y overlay."""

        with self._lock:
            was_active = self._session_active
            self._session_active = False
            # Invalida de inmediato cualquier challenge pendiente.
            self.confirmations = ConfirmationManager()
            self._action_token.cancel(reason)
            self._session_token.cancel(reason)
            self._esc.disable()
            state = self.states.state
            if state is not RuntimeState.IDLE:
                self.states.transition(RuntimeState.STOPPING, reason, force=True)
        try:
            self._hook.stop()
        except Exception as exc:
            logger.debug("Fallo al detener hook: %s", exc)
        try:
            self.perception.stop()
        except Exception as exc:
            logger.debug("Fallo al cerrar proveedores de percepción: %s", exc)
        released: dict[str, int] = {}
        try:
            released = self.native.force_release()
            released["modifiers"] = self.native.release_all_modifiers()
        except Exception as exc:
            logger.debug("Fallo al liberar entrada al cerrar: %s", exc)
        self._restore_system_cursor()
        self.feedback.release()
        self.feedback.set_runtime_state(RuntimeState.IDLE)
        self.states.reset("Sesión finalizada")
        status = self.status()
        status["released"] = released
        status["was_active"] = was_active
        status["ok"] = was_active
        self._emit_status("stopped", reason=reason, released=released)
        return status

    def cancel_action(self, reason: str = "ESC") -> dict[str, Any]:
        """Cancela la acción en curso sin cerrar la sesión."""

        with self._lock:
            if not self._session_active:
                status = self.status()
                status.update(
                    {
                        "ok": False,
                        "was_active": False,
                        "cancelled": False,
                        "failure_reason": (
                            "No hay una sesión activa; no se canceló ninguna acción."
                        ),
                    }
                )
                return status
            self._action_token.cancel(reason)
            self.feedback.pulse("cancel")
            self.feedback.show_warning("Acción cancelada; suelta cualquier tecla o botón.")
            if self.states.state is not RuntimeState.CANCELLED:
                self.states.transition(
                    RuntimeState.CANCELLED, reason, force=True
                )
        # La cancelación debe liberar la entrada aunque la ejecución esté entre
        # pasos o esperando en una verificación; no basta con el token.
        released: dict[str, int] = {}
        try:
            released = self.native.force_release()
            released["modifiers"] = self.native.release_all_modifiers()
        except Exception as exc:
            logger.debug("Fallo al liberar entrada tras cancelar: %s", exc)
        self._emit_status("cancelled", reason=reason, released=released)
        status = self.status()
        status.update({"ok": True, "was_active": True, "cancelled": True})
        return status

    def status(self) -> dict[str, Any]:
        with self._lock:
            active = self._session_active
            session_id = self._session_id if active else None
        try:
            active_window = self.native.active_window()
        except Exception:
            active_window = None
        try:
            cursor = self.native.cursor_position()
        except Exception:
            cursor = None
        try:
            cursor_hidden = bool(self.native.system_cursor_hidden())
        except Exception:
            cursor_hidden = False
        return {
            "ok": True,
            "state": self.states.state.value,
            "session_id": session_id,
            "active": active,
            "system_cursor_hidden": cursor_hidden,
            "history": self.states.history(12),
            "feedback": self.feedback.snapshot(),
            "physical_cursor": list(cursor or ()),
            "cursor_physical": list(cursor or ()),
            "active_window": active_window.to_dict() if active_window else None,
            "displays": [d.to_dict() for d in self._displays],
            "last_result": (self._last_result.to_dict() if self._last_result else None),
        }

    # --- ejecución de acciones -------------------------------------------

    def perform(self, request: ActionRequest | dict[str, Any]) -> RuntimeResult:
        """Observa, planifica, ejecuta y verifica una acción."""

        if isinstance(request, dict):
            request = self._coerce_request(request)
        action = request.action_type
        if not self._session_active:
            self.start(window_hwnd=request.window_hwnd, monitor_index=request.monitor_index)

        with self._lock:
            self._action_token = CancellationToken()
            token = self._action_token
            session_id = self._session_id
        self.states.transition(RuntimeState.OBSERVING, "Nueva acción", force=True)
        self.feedback.set_runtime_state(RuntimeState.OBSERVING)
        try:
            self._displays = self.native.monitors() or self._displays
            self.feedback.displays = self._displays
            expected_window = self._resolve_window(request)
            before = self._capture(request, expected_window)
            displays_before = list(self._displays)
            self.feedback.sync_physical_cursor()

            target, destination = self.planner.resolve_targets(
                request, before, expected_window
            )
            if target is not None:
                self.feedback.target_detected(target.bbox, target.confidence)
            plan = self.planner.plan(
                request,
                before,
                expected_window=expected_window,
                target=target,
                destination=destination,
            )
            base_evidence = {
                "session_id": session_id,
                "before_digest": before.frame.digest,
                "displays": [d.to_dict() for d in self._displays],
            }
            if plan.confirmation_required:
                if request.session_authorized:
                    # El usuario aprobó Computer Use para toda la sesión: no se
                    # emite challenge y no se pide al modelo que reenvíe tokens.
                    plan = self.planner.plan(
                        request,
                        before,
                        expected_window=expected_window,
                        target=target,
                        destination=destination,
                        confirmation_satisfied=True,
                    )
                    base_evidence["confirmation_satisfied_by_session"] = True
                elif request.confirmation_token:
                    valid, reason = self.confirmations.validate(
                        request.confirmation_token,
                        action=action.value,
                        request=request,
                        session_id=session_id,
                    )
                    if not valid:
                        return self._finish(
                            action.value,
                            "confirmation_rejected",
                            False,
                            confidence=0.0,
                            plan=plan,
                            before=before,
                            window=expected_window,
                            failure_reason=reason,
                            evidence={
                                **base_evidence,
                                "confirmation_reasons": plan.confirmation_reasons,
                                "confirmation_valid": False,
                            },
                        )
                    # Solo después de validar el HMAC se re-planifica sin exigir
                    # confirmación; el token queda consumido de un solo uso.
                    plan = self.planner.plan(
                        request,
                        before,
                        expected_window=expected_window,
                        target=target,
                        destination=destination,
                        confirmation_satisfied=True,
                    )
                    base_evidence["confirmation_valid"] = True
                else:
                    challenge = self.confirmations.issue(
                        action=action.value,
                        request=request,
                        session_id=session_id,
                        reasons=list(plan.confirmation_reasons),
                    )
                    return self._finish(
                        action.value,
                        "confirmation_required",
                        False,
                        confidence=0.0,
                        plan=plan,
                        before=before,
                        window=expected_window,
                        confirmation_token=challenge.token,
                        evidence={
                            **base_evidence,
                            "confirmation_reasons": plan.confirmation_reasons,
                            "confirmation_fingerprint": challenge.fingerprint,
                            "confirmation_expires_at": round(challenge.expires_at, 3),
                        },
                    )
            if not plan.feasible:
                return self._finish(
                    action.value,
                    "rejected",
                    False,
                    plan=plan,
                    before=before,
                    window=expected_window,
                    failure_reason="; ".join(plan.rejection_reasons),
                    evidence=base_evidence,
                )

            self.states.transition(RuntimeState.PLANNING, "Plan listo")
            self.feedback.set_runtime_state(RuntimeState.PLANNING)
            validations = self.planner.validate_plan_targets(plan, before)
            failed = [v for v in validations if not v.valid]
            if failed:
                reason = "; ".join(
                    item for validation in failed for item in validation.reasons
                )
                recovery = self.recovery.classify(
                    reason,
                    before=before,
                    expected_window=expected_window,
                    displays_before=displays_before,
                    displays_after=self.native.monitors(),
                )
                self.feedback.show_warning(reason)
                return self._finish(
                    action.value,
                    "target_rejected",
                    False,
                    plan=plan,
                    before=before,
                    window=expected_window,
                    failure_reason=reason,
                    recovery=recovery,
                    evidence={**base_evidence, "validations": [v.to_dict() for v in validations]},
                )

            self.states.transition(RuntimeState.ACTING, "Ejecutando entrada física")
            self.feedback.set_runtime_state(RuntimeState.ACTING)
            execution = self.executor.execute(plan, before, token, self.feedback)
            self.feedback.sync_physical_cursor()

            if execution.cancelled or token.cancelled:
                self.states.transition(
                    RuntimeState.CANCELLED, "Cancelado durante ejecución", force=True
                )
                self.feedback.set_runtime_state(RuntimeState.CANCELLED)
                return self._finish(
                    action.value,
                    "cancelled",
                    False,
                    plan=plan,
                    before=before,
                    window=expected_window,
                    failure_reason=execution.error or "Cancelado por el usuario",
                    execution=execution,
                    evidence=base_evidence,
                )
            if not execution.ok:
                recovery = self.recovery.classify(
                    execution.error,
                    before=before,
                    expected_window=expected_window,
                    input_sent=bool(execution.native_result),
                    displays_before=displays_before,
                    displays_after=self.native.monitors(),
                )
                self.states.transition(RuntimeState.FAILED, "Fallo de ejecución", force=True)
                self.feedback.set_runtime_state(RuntimeState.FAILED)
                self.feedback.show_warning(execution.error)
                return self._finish(
                    action.value,
                    "execution_failed",
                    False,
                    plan=plan,
                    before=before,
                    window=expected_window,
                    failure_reason=execution.error,
                    execution=execution,
                    recovery=recovery,
                    evidence=base_evidence,
                )

            self.states.transition(RuntimeState.VERIFYING, "Captura posterior")
            self.feedback.set_runtime_state(RuntimeState.VERIFYING)
            if action in {ActionType.TYPE_TEXT, ActionType.PASTE}:
                # Algunas aplicaciones (p. ej. Word) pintan el texto unos
                # milisegundos después de recibirlo. Sin esta espera la captura
                # posterior puede tomarse antes de que OCR vea el texto nuevo y
                # la escritura quedaría marcada como no verificable.
                time.sleep(0.35)
            after = self._capture(request, expected_window)
            verification = self.verification.verify(plan, before, after, execution)
            self.feedback.sync_physical_cursor()

            if verification.status is OutcomeStatus.VERIFIED:
                next_state = RuntimeState.OBSERVING
            elif verification.status is OutcomeStatus.CANCELLED:
                next_state = RuntimeState.CANCELLED
            else:
                next_state = RuntimeState.FAILED
            self.states.transition(next_state, "Verificación completada", force=True)
            self.feedback.set_runtime_state(next_state)

            recovery = None
            if not verification.ok:
                recovery = self.recovery.classify(
                    verification.reasons[0] if verification.reasons else "verificación fallida",
                    before=before,
                    after=after,
                    expected_window=expected_window,
                    input_sent=True,
                    displays_before=displays_before,
                    displays_after=self.native.monitors(),
                )
                self.feedback.show_warning(verification.reasons[0] if verification.reasons else "")
            return self._finish(
                action.value,
                verification.status.value,
                verification.ok,
                confidence=verification.confidence,
                plan=plan,
                target=target,
                before=before,
                after=after,
                window=expected_window,
                execution=execution,
                verification=verification,
                recovery=recovery,
                failure_reason="; ".join(verification.reasons),
                safe_retry=verification.safe_retry,
                evidence={
                    **base_evidence,
                    "after_digest": after.frame.digest,
                    "physical_cursor": list(self.feedback.physical_cursor or ()),
                },
            )
        except RuntimeCancelled as exc:
            self.states.transition(RuntimeState.CANCELLED, str(exc), force=True)
            self.feedback.set_runtime_state(RuntimeState.CANCELLED)
            return self._finish(
                action.value,
                "cancelled",
                False,
                failure_reason=str(exc),
            )
        except Exception as exc:
            logger.exception("Fallo del runtime ejecutando %s", action.value)
            recovery = self.recovery.classify(
                f"{type(exc).__name__}: {exc}", input_sent=False
            )
            self.states.transition(RuntimeState.FAILED, "Excepción del runtime", force=True)
            self.feedback.set_runtime_state(RuntimeState.FAILED)
            self.feedback.show_warning(str(exc)[:200])
            return self._finish(
                action.value,
                "failed",
                False,
                failure_reason=f"{type(exc).__name__}: {exc}",
                recovery=recovery,
            )

    # --- utilidades públicas ---------------------------------------------

    def screenshot(self, *, base64_png: bool = True) -> dict[str, Any]:
        """Captura reciente codificada para IPC; PNG si PIL está disponible."""

        observation = self.perception.observe(use_ocr=False, use_uia=False)
        frame = observation.frame
        encoded = self._encode(frame, prefer_png=base64_png)
        return {
            "image": encoded["data"],
            "screenshot_bytes": frame.image,
            "mime_type": encoded["mime_type"],
            "metadata": frame.metadata(),
            "content_is_untrusted": True,
        }

    def list_windows(self, limit: int = 40) -> dict[str, Any]:
        """Enumera las ventanas visibles del escritorio completo."""

        try:
            windows = self.native.list_windows(limit=limit)
        except Exception as exc:
            return {
                "ok": False,
                "windows": [],
                "error": f"{type(exc).__name__}: {exc}",
                "content_is_untrusted": True,
            }
        try:
            active = self.native.active_window()
        except Exception:
            active = None
        return {
            "ok": True,
            "windows": [window.to_dict() for window in windows],
            "active_window": active.to_dict() if active else None,
            "count": len(windows),
            "desktop_backend": "windows_host",
            "content_is_untrusted": True,
        }

    def launch_application(self, application: str) -> dict[str, Any]:
        """Abre una aplicación del escritorio real sin usar un shell."""

        from .launch import ApplicationLaunchError, launch_application

        try:
            result = launch_application(application)
        except ApplicationLaunchError as error:
            return {
                "ok": False,
                "launched": False,
                "application": application,
                "error": str(error),
                "content_is_untrusted": True,
            }
        return {
            "ok": True,
            "launched": True,
            "application": application,
            **result,
            "desktop_backend": "windows_host",
            "content_is_untrusted": True,
        }

    def list_directory(self, path: str, limit: int = 200) -> dict[str, Any]:
        """Enumera una carpeta real para encontrar apps o archivos sin acceso directo."""

        from .launch import ApplicationLaunchError, list_directory

        try:
            result = list_directory(path, limit=limit)
        except ApplicationLaunchError as error:
            return {
                "ok": False,
                "path": path,
                "error": str(error),
                "content_is_untrusted": True,
            }
        return {
            "ok": True,
            **result,
            "desktop_backend": "windows_host",
        }

    def open_path(self, path: str) -> dict[str, Any]:
        """Abre un archivo o carpeta concreta con la app asociada del sistema."""

        from .launch import ApplicationLaunchError, open_path

        try:
            result = open_path(path)
        except ApplicationLaunchError as error:
            return {
                "ok": False,
                "opened": False,
                "path": path,
                "error": str(error),
                "content_is_untrusted": True,
            }
        return {
            "ok": True,
            "opened": True,
            "path": path,
            **result,
            "desktop_backend": "windows_host",
            "content_is_untrusted": True,
        }

    def ocr(self) -> dict[str, Any]:
        observation = self.perception.observe(use_ocr=True, use_uia=False)
        return {
            "elements": [
                {
                    "text": e.text[:200],
                    "bbox": e.bbox.to_dict(),
                    "confidence": round(e.confidence, 4),
                }
                for e in observation.elements
            ],
            "backend": observation.ocr_backend,
            "metadata": observation.frame.metadata(),
            "content_is_untrusted": True,
        }

    def accessibility_tree(self, *, hwnd: int = 0) -> dict[str, Any]:
        elements = self.perception.uia.elements(hwnd=hwnd)
        return {
            "elements": [
                {
                    "name": e.name[:200],
                    "control_type": e.control_type[:80],
                    "bbox": e.bbox.to_dict(),
                    "automation_id": e.automation_id[:120],
                    "value": e.value[:200],
                    "enabled": e.enabled,
                    "focusable": e.focusable,
                    "has_keyboard_focus": e.has_keyboard_focus,
                    "is_password": e.is_password,
                    "is_read_only": e.is_read_only,
                }
                for e in elements[:400]
            ],
            "backend": self.perception.uia.backend,
            "content_is_untrusted": True,
        }

    def set_emitter(self, emitter: Callable[[FeedbackEvent], None] | None) -> None:
        self._external_emitter = emitter
        self.feedback.set_emitter(emitter)

    def set_allowed_commands(self, commands: tuple[str, ...] | list[str]) -> None:
        """Actualiza la lista blanca de aplicaciones que pueden abrirse."""

        self.executor.allowed_commands = tuple(
            str(command).strip().casefold()
            for command in commands
            if str(command).strip()
        )

    # --- internos --------------------------------------------------------

    def _on_esc(self) -> None:
        try:
            self._esc.press_escape(source="keyboard")
        except Exception as exc:
            logger.debug("Fallo procesando Esc: %s", exc)

    def _on_state_event(self, event: Any) -> None:
        if self._external_emitter is not None:
            try:
                self._external_emitter(
                    FeedbackEvent(kind="state", payload=event.to_dict())
                )
            except Exception:
                pass

    def _emit_status(self, kind: str, **payload: Any) -> None:
        if self._external_emitter is None:
            return
        try:
            self._external_emitter(
                FeedbackEvent(kind="status", payload={"event": kind, **payload})
            )
        except Exception:
            pass

    @staticmethod
    def _coerce_request(payload: dict[str, Any]) -> ActionRequest:
        """Convierte un payload IPC laxo en :class:`ActionRequest` validado."""

        data = dict(payload)
        allowed = set(ActionRequest.__dataclass_fields__)
        data = {key: value for key, value in data.items() if key in allowed}
        region = data.get("region")
        if isinstance(region, dict):
            data["region"] = Rect.from_dict(region)
        for key in (
            "coordinate",
            "source_coordinate",
            "destination_coordinate",
        ):
            value = data.get(key)
            if isinstance(value, (list, tuple)) and len(value) >= 2:
                data[key] = (int(value[0]), int(value[1]))
        for key in ("allowed_window_hwnds", "allowed_monitors"):
            value = data.get(key)
            if isinstance(value, (list, tuple)):
                data[key] = tuple(value)
        return ActionRequest(**data)

    def _resolve_window(self, request: ActionRequest) -> WindowBounds | None:
        try:
            windows = self.native.list_windows(limit=60)
        except Exception:
            windows = []
        active = None
        try:
            active = self.native.active_window()
        except Exception:
            pass
        window = self.planner.resolve_window(request, windows, active)
        if request.window_hwnd and window is None and active and active.hwnd == request.window_hwnd:
            window = active
        return window

    def _window_by_hwnd(self, hwnd: int) -> WindowBounds | None:
        try:
            for window in self.native.list_windows(limit=80):
                if window.hwnd == hwnd:
                    return window
            active = self.native.active_window()
            return active if active and active.hwnd == hwnd else None
        except Exception:
            return None

    def _capture(
        self, request: ActionRequest, window: WindowBounds | None
    ) -> PerceptionResult:
        return self.perception.observe(
            region=request.region,
            window=window,
            monitor_index=request.monitor_index,
        )

    def _finish(
        self,
        action: str,
        status: str,
        ok: bool,
        *,
        confidence: float = 0.0,
        failure_reason: str = "",
        safe_retry: bool = False,
        plan: ActionPlan | None = None,
        target: Target | None = None,
        before: PerceptionResult | None = None,
        after: PerceptionResult | None = None,
        window: WindowBounds | None = None,
        execution: ExecutionResult | None = None,
        verification: VerificationResult | None = None,
        recovery: Any | None = None,
        confirmation_token: str = "",
        evidence: dict[str, Any] | None = None,
    ) -> RuntimeResult:
        result = RuntimeResult(
            action=action,
            status=status,
            ok=ok,
            session_id=(self._session_id if self._session_active else ""),
            confidence=confidence,
            failure_reason=failure_reason,
            safe_retry=safe_retry,
            plan=plan.to_dict() if plan else None,
            target=target.to_dict() if target else None,
            window=window.to_dict() if window else None,
            before=(before.to_dict() if before else None),
            after=(after.to_dict() if after else None),
            execution=(execution.to_dict() if execution else None),
            verification=(verification.to_dict() if verification else None),
            recovery=(recovery.to_dict() if recovery else None),
            confirmation_required=(plan.confirmation_required if plan else False),
            confirmation_token=confirmation_token,
            evidence=evidence or {},
        )
        self._last_result = result
        if self._external_emitter is not None:
            try:
                self._external_emitter(
                    FeedbackEvent(kind="action_result", payload=result.to_dict())
                )
            except Exception:
                pass
        return result

    @staticmethod
    def _encode(frame: Any, *, prefer_png: bool) -> dict[str, str]:
        if prefer_png:
            try:
                import io

                from PIL import Image  # type: ignore

                image = Image.frombytes("RGB", frame.image_size, frame.image)
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                return {
                    "data": base64.b64encode(buffer.getvalue()).decode("ascii"),
                    "mime_type": "image/png",
                }
            except Exception:
                pass
        return {
            "data": base64.b64encode(frame.image).decode("ascii"),
            "mime_type": "image/raw-rgb24",
        }


_singleton: ComputerUseRuntime | None = None
_singleton_lock = threading.RLock()


def get_runtime(**kwargs: Any) -> ComputerUseRuntime:
    """Devuelve la instancia compartida del runtime."""

    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = ComputerUseRuntime(**kwargs)
        return _singleton


def reset_runtime() -> None:
    """Cierra y descarta la instancia compartida (para pruebas o recarga)."""

    global _singleton
    with _singleton_lock:
        if _singleton is not None:
            try:
                _singleton.stop("reset_runtime")
            except Exception:
                pass
            _singleton = None
