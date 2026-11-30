"""Motor común de Computer Use.

Orquesta política, selección de mecanismo, ejecución, verificación, auditoría y
overlay. Los adaptadores de plataforma solo resuelven operaciones nativas; el
motor garantiza que herramientas, resultados y límites sean idénticos en
Windows y macOS.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from .cancellation import (
    CancellationRegistry,
    CancellationToken,
    EmergencyStop,
)
from .capabilities import (
    capability_matrix,
    describe_selection,
    select_mechanism,
    shared_input_actions,
)
from .coordinates import MonitorInfo
from .errors import (
    ActionFailed,
    BackendUnavailable,
    ComputerUseError,
    ConfirmationRequired,
    ElementNotFound,
    ElementStale,
    SensitiveAppBlocked,
    StepBudgetExceeded,
    TaskCancelled,
    UnsafeAction,
)
from .models import (
    ActionKind,
    ActionOutcome,
    ActionRequest,
    ActionResult,
    CaptureFrame,
    ElementInfo,
    Expectation,
    Mechanism,
    PermissionStatus,
    ScreenObservation,
    TreeSnapshot,
    VerificationResult,
    WindowInfo,
)
from .overlay import cursor_payload, highlight_payload, merge_overlay
from .platform.base import ExecutionResult, PlatformBackend
from .platform.factory import create_backend, current_platform, platform_supported
from .policy import (
    AuditLog,
    InjectionDetector,
    PolicyDecision,
    SensitiveAppPolicy,
)
from .tree import ElementRecord, find_elements
from .verifier import ActionVerifier, ObservationProbe, default_expectation
from .visual import VisualTextLocator

logger = logging.getLogger(__name__)

_CLICK_ACTIONS = {
    ActionKind.CLICK,
    ActionKind.DOUBLE_CLICK,
    ActionKind.RIGHT_CLICK,
    ActionKind.INVOKE,
    ActionKind.OPEN_MENU,
}

_ACTION_LABELS = {
    ActionKind.CLICK: "Clic semántico",
    ActionKind.DOUBLE_CLICK: "Doble clic",
    ActionKind.RIGHT_CLICK: "Clic derecho",
    ActionKind.SET_VALUE: "Estableciendo valor",
    ActionKind.TYPE_TEXT: "Escribiendo",
    ActionKind.PRESS_KEY: "Tecla",
    ActionKind.SCROLL: "Desplazando",
    ActionKind.DRAG: "Arrastrando",
    ActionKind.FOCUS: "Enfocando",
    ActionKind.INVOKE: "Invocando",
    ActionKind.TOGGLE: "Alternando",
    ActionKind.SELECT: "Seleccionando",
    ActionKind.EXPAND: "Expandiendo",
    ActionKind.COLLAPSE: "Contrayendo",
    ActionKind.READ_TEXT: "Leyendo",
    ActionKind.OPEN_MENU: "Abriendo menú",
    ActionKind.RAISE: "Elevando ventana",
}


class ComputerUseEngine:
    """Fachada única para las herramientas ``computer_*``."""

    def __init__(
        self,
        backend: PlatformBackend | None = None,
        *,
        settings: dict[str, Any] | None = None,
        backend_factory: Callable[[dict[str, Any]], PlatformBackend] | None = None,
        audit_log: AuditLog | None = None,
        policy: SensitiveAppPolicy | None = None,
        verifier: ActionVerifier | None = None,
        visual: VisualTextLocator | None = None,
        cancellation: CancellationRegistry | None = None,
        emergency_stop: EmergencyStop | None = None,
    ) -> None:
        self._settings: dict[str, Any] = dict(settings or {})
        self._injected_backend = backend
        self._backend_instance: PlatformBackend | None = backend
        self._backend_factory = backend_factory or create_backend
        self._backend_error: str | None = None
        self._injected_policy = policy is not None
        self.policy = policy or SensitiveAppPolicy()
        self.verifier = verifier or ActionVerifier()
        self.visual = visual or VisualTextLocator()
        self.cancellation = cancellation or CancellationRegistry()
        self.audit = audit_log or self._build_audit_log(self._settings)
        self._lock = threading.RLock()
        self._actions_since_observation = 0
        self._emergency_stop = emergency_stop or EmergencyStop(self.cancellation)
        self._configure_policy(self._settings)

    # --- Configuración -------------------------------------------------
    def configure(self, settings: dict[str, Any]) -> None:
        """Aplica ajustes sin tumbar la app si el backend no está disponible."""
        if not isinstance(settings, dict):
            return
        with self._lock:
            self._settings = dict(settings)
            if not self._injected_policy:
                self._configure_policy(settings)
            if "computer_use_audit_path" in settings:
                self.audit = self._build_audit_log(settings)
            if self._injected_backend is None:
                # El adaptador se recrea de forma perezosa con la nueva
                # configuración; las instantáneas se descartan a propósito.
                self._backend_instance = None
                self._backend_error = None
            elif isinstance(self._backend_instance, PlatformBackend):
                restore = settings.get("computer_use_restore_cursor")
                if hasattr(self._backend_instance, "restore_cursor"):
                    self._backend_instance.restore_cursor = restore is True
            emergency = settings.get("computer_use_emergency_stop")
            if emergency is False:
                self._emergency_stop.stop()
            elif emergency is True:
                try:
                    self._emergency_stop.start()
                except Exception:
                    logger.debug("No se pudo iniciar la parada de emergencia.")

    def _configure_policy(self, settings: dict[str, Any]) -> None:
        blocked = settings.get("computer_use_blocked_apps")
        sensitive = settings.get("computer_use_sensitive_apps")
        self.policy = SensitiveAppPolicy(
            blocked if isinstance(blocked, (list, tuple)) else None,
            sensitive if isinstance(sensitive, (list, tuple)) else None,
            allow_system_settings=settings.get("computer_use_allow_system_settings")
            is True,
        )

    @staticmethod
    def _build_audit_log(settings: dict[str, Any]) -> AuditLog:
        path = settings.get("computer_use_audit_path")
        return AuditLog(path if isinstance(path, str) and path.strip() else None)

    # --- Estado --------------------------------------------------------
    def backend(self) -> PlatformBackend:
        with self._lock:
            if self._backend_instance is not None:
                return self._backend_instance
            if self._backend_error:
                raise BackendUnavailable(self._backend_error)
            if not platform_supported():
                self._backend_error = (
                    f"Computer Use no admite '{current_platform()}'. "
                    "Solo Windows y macOS."
                )
                raise BackendUnavailable(self._backend_error)
            try:
                self._backend_instance = self._backend_factory(self._settings)
            except Exception as error:
                self._backend_error = (
                    f"No se pudo inicializar el adaptador de "
                    f"{current_platform()}: {type(error).__name__}: {error}"
                )
                logger.warning("Computer Use no disponible: %s", self._backend_error)
                raise BackendUnavailable(self._backend_error) from error
            return self._backend_instance

    def platform(self) -> str:
        return current_platform()

    def capabilities(self) -> dict[str, Any]:
        """Matriz documentable y estado real de capacidades."""
        platform = self.platform()
        supported = platform_supported(platform)
        backend_available = False
        backend_error = ""
        permissions: list[PermissionStatus] = []
        try:
            backend = self.backend()
            backend_available = bool(backend.available())
            permissions = backend.permissions()
            warnings = backend.warnings()
        except ComputerUseError as error:
            backend_error = str(error)
            warnings = []
        return {
            "platform": platform,
            "supported": supported,
            "backend_available": backend_available,
            "backend_error": backend_error,
            "matrix": capability_matrix(platform),
            "shared_input_actions": shared_input_actions(platform),
            "permissions": [item.to_dict() for item in permissions],
            "warnings": warnings,
            "physical_input_allowed": self._settings.get(
                "computer_use_allow_physical_input"
            )
            is True,
            "emergency_stop": {
                "running": self._emergency_stop.running,
                "hotkey": self._emergency_stop.hotkey,
                "error": self._emergency_stop.error,
            },
            "limits": {
                "max_actions_without_observation": self._max_actions_without_observation(),
                "snapshot_ttl_s": self._settings.get(
                    "computer_use_snapshot_ttl_s", 20.0
                ),
            },
            "content_is_untrusted": True,
        }

    def permissions(self) -> list[dict[str, Any]]:
        try:
            return [item.to_dict() for item in self.backend().permissions()]
        except ComputerUseError:
            return []

    def monitors(self) -> list[dict[str, Any]]:
        return [monitor.to_dict() for monitor in self.backend().monitors()]

    # --- Observación ---------------------------------------------------
    def observe(
        self,
        window_id: str | None = None,
        *,
        include_capture: bool = True,
        include_tree: bool = True,
        capture_reason: str = "",
    ) -> ScreenObservation:
        backend = self.backend()
        backend.require_ready()
        warnings: list[str] = list(backend.warnings())
        monitors = tuple(backend.monitors())
        if not window_id:
            capture = None
            if include_capture:
                capture = backend.capture()
            overlay = merge_overlay(
                cursor_payload(
                    None,
                    point=None,
                    action="observe",
                    visible=False,
                    backend="computer_use",
                    monitor=next(
                        (item for item in monitors if item.is_primary),
                        monitors[0] if monitors else None,
                    ),
                ),
                highlight_payload(rect=None, window=None),
            )
            return ScreenObservation(
                window=None,
                tree=None,
                capture=capture,
                monitors=monitors,
                warnings=tuple(warnings),
                overlay=overlay,
            )

        window = backend.get_window(window_id)
        decision = self.policy.evaluate(window)
        if decision.blocked:
            raise SensitiveAppBlocked(window.app or window.title, decision.reason)

        tree: TreeSnapshot | None = None
        if include_tree:
            tree = backend.observe(window_id)
            injection = self._scan_tree(tree)
            if injection:
                warnings.append(injection)
        capture: CaptureFrame | None = None
        if include_capture:
            try:
                capture = backend.capture(window_id=window_id)
            except Exception as error:
                warnings.append(
                    "No se pudo capturar la ventana objetivo; no se sustituyó "
                    f"por el monitor. {type(error).__name__}: {error}"
                )
        with self._lock:
            self._actions_since_observation = 0
        label = window.title or window.app
        overlay = merge_overlay(
            cursor_payload(
                window,
                point=None,
                action="observe",
                visible=False,
                backend="computer_use",
            ),
            highlight_payload(
                rect=window.bounds,
                window=window,
                label=label,
                visible=False,
            ),
        )
        return ScreenObservation(
            window=window,
            tree=tree,
            capture=capture,
            monitors=monitors,
            warnings=tuple(warnings),
            overlay=overlay,
        )

    def inspect_window(self, window_id: str, *, include_capture: bool = False) -> ScreenObservation:
        return self.observe(
            window_id,
            include_capture=include_capture,
            include_tree=True,
        )

    def find_element(
        self,
        window_id: str,
        query: str = "",
        *,
        role: str | None = None,
        name_contains: str | None = None,
        interactive_only: bool = False,
        limit: int = 20,
        refresh: bool = False,
    ) -> dict[str, Any]:
        backend = self.backend()
        window = backend.get_window(window_id)
        decision = self.policy.evaluate(window, target_description=query)
        if decision.blocked:
            raise SensitiveAppBlocked(window.app or window.title, decision.reason)
        elements = backend.find(
            window_id,
            query,
            role=role,
            name_contains=name_contains,
            interactive_only=interactive_only,
            limit=max(1, min(50, int(limit))),
            refresh=refresh,
        )
        snapshot = backend.snapshot(window_id)
        warnings: list[str] = []
        injection = self._scan_tree(snapshot) if snapshot else ""
        if injection:
            warnings.append(injection)
        return {
            "ok": True,
            "action": "find_element",
            "window": window.to_dict(),
            "query": str(query or "")[:120],
            "count": len(elements),
            "elements": [element.to_dict() for element in elements],
            "tree_digest": snapshot.digest if snapshot else None,
            "truncated": snapshot.truncated if snapshot else False,
            "warnings": warnings,
            "content_is_untrusted": True,
        }

    def _resolve_record_with_refresh(
        self,
        backend: PlatformBackend,
        element_id: str,
        window_id: str | None = None,
    ) -> ElementRecord:
        try:
            return backend.store.record(element_id)
        except (ElementNotFound, ElementStale):
            retired = backend.store.last_known_record(element_id)
            target_window = window_id or (retired.window_id if retired is not None else None)
            if not target_window:
                raise
            if retired is not None and window_id and window_id != retired.window_id:
                raise ElementStale(
                    "La ventana indicada no coincide con la del elemento; "
                    "inspecciona de nuevo."
                )
            backend.observe(target_window)
            try:
                return backend.store.record(element_id)
            except (ElementNotFound, ElementStale):
                if retired is not None:
                    candidates = backend.store.records_for(target_window)
                    for cand in candidates:
                        if (
                            cand.role == retired.role
                            and cand.name == retired.name
                            and (not retired.automation_id or cand.automation_id == retired.automation_id)
                        ):
                            return cand
                raise

    def element_properties(self, element_id: str) -> dict[str, Any]:
        backend = self.backend()
        record = self._resolve_record_with_refresh(backend, element_id)
        element = backend.element(record.element_id) or backend.element_state(record)
        if element is None:
            # La instantánea existe pero el control ya no es legible: se
            # reconstruye una vez el árbol de su ventana.
            try:
                backend.observe(record.window_id)
                element = backend.element(record.element_id)
            except Exception:
                element = None
        if element is None:
            raise ElementStale(
                "El elemento ya no está presente; inspecciona la ventana de nuevo."
            )
        window = backend.get_window(record.window_id)
        return {
            "ok": True,
            "action": "get_element_properties",
            "element": element.to_dict(),
            "window": window.to_dict(),
            "identity": {
                "role": record.role,
                "name": record.name[:200],
                "automation_id": record.automation_id,
                "path": list(record.path),
            },
            "content_is_untrusted": True,
        }

    # --- Ejecución -----------------------------------------------------
    def execute(self, request: ActionRequest) -> ActionResult:
        if not isinstance(request, ActionRequest):
            raise ActionFailed("Solicitud de acción inválida.")
        backend = self.backend()
        backend.require_ready()
        self._ensure_emergency_stop()
        token = self.cancellation.token_for(request.task_id)
        token.raise_if_cancelled()
        self._consume_step()

        record: ElementRecord | None = None
        if request.element_id:
            record = self._resolve_record_with_refresh(
                backend, request.element_id, window_id=request.window_id
            )
        window_id = request.window_id or (record.window_id if record else None)
        if record is not None and request.window_id and request.window_id != record.window_id:
            raise ElementStale(
                "La ventana indicada no coincide con la del elemento; "
                "inspecciona de nuevo."
            )
        window = backend.get_window(window_id) if window_id else None
        element = backend.element(record.element_id) if record is not None else None
        decision = self.policy.evaluate(
            window,
            element,
            target_description=request.target_description,
        )
        if not decision.allowed or decision.blocked:
            raise SensitiveAppBlocked(
                (window.app or window.title) if window else "objetivo",
                decision.reason,
            )

        warnings: list[str] = list(decision.warnings)
        if decision.requires_confirmation:
            warnings.append(
                "La política marca esta acción como sensible o consecuencial; "
                "la confirmación se exige en la capa de permisos."
            )

        allow_physical = (
            self._settings.get("computer_use_allow_physical_input") is True
            and bool(request.allow_physical_input)
        )
        available = backend.supported_mechanisms(request, record)
        capability, selection_reason = select_mechanism(
            self.platform(),
            request.kind,
            available,
            allow_physical_input=allow_physical,
            allow_pid_targeted_events=getattr(
                backend, "allow_pid_targeted_events", False
            ),
        )
        expectation = request.expectation or default_expectation(
            request.kind,
            element_id=request.element_id,
            text=request.text,
        )
        if (
            request.expectation is None
            and request.kind in {ActionKind.CLICK, ActionKind.DOUBLE_CLICK}
            and record is not None
            and str(record.role or "").strip().casefold()
            in {"edit", "document", "richedit", "text", "combobox", "textbox"}
        ):
            expectation = Expectation(
                kind="element_focused",
                element_id=record.element_id,
                timeout_s=expectation.timeout_s,
                poll_s=expectation.poll_s,
            )
        need_capture = expectation.kind in {"screen_changed", "text_visible"}
        baseline = self._probe(
            window_id,
            record,
            expectation,
            capture=need_capture,
            text=expectation.value if expectation.kind == "text_visible" else None,
        )

        started = time.monotonic()
        try:
            execution = backend.execute(
                request,
                capability.mechanism,
                record,
                allow_physical_input=allow_physical,
                cancelled=lambda: token.cancelled,
            )
        except (TaskCancelled, StepBudgetExceeded, UnsafeAction, ConfirmationRequired):
            raise
        except ComputerUseError as error:
            # Si la vía semántica falla en tiempo de ejecución (p. ej. PatternUnavailable
            # por COMError en DoDefaultAction) y el usuario autorizó entrada física,
            # intentar automáticamente el siguiente mecanismo disponible.
            fallback_execution = None
            if (
                capability.mechanism is Mechanism.ACCESSIBILITY
                and allow_physical
                and len(available) > 1
            ):
                remaining = set(available) - {Mechanism.ACCESSIBILITY}
                try:
                    fb_cap, fb_reason = select_mechanism(
                        self.platform(),
                        request.kind,
                        remaining,
                        allow_physical_input=allow_physical,
                        allow_pid_targeted_events=getattr(
                            backend, "allow_pid_targeted_events", False
                        ),
                    )
                    fallback_execution = backend.execute(
                        request,
                        fb_cap.mechanism,
                        record,
                        allow_physical_input=allow_physical,
                        cancelled=lambda: token.cancelled,
                    )
                    warnings.append(
                        f"Respaldo automático desde accesibilidad a {fb_cap.mechanism.value}: {error}"
                    )
                    capability = fb_cap
                    selection_reason = f"{fb_reason} (fallback tras fallo UIA)"
                except (TaskCancelled, StepBudgetExceeded, UnsafeAction, ConfirmationRequired):
                    raise
                except ComputerUseError:
                    fallback_execution = None
            if fallback_execution is not None:
                execution = fallback_execution
            else:
                result = self._failure_result(
                    request,
                    window,
                    element,
                    mechanism=capability.mechanism,
                    message=str(error),
                    warnings=warnings,
                    selection_reason=selection_reason,
                    decision=decision,
                    started=started,
                )
                self._audit(request, result, decision, record)
                return result

        verification: VerificationResult | None = None
        outcome = ActionOutcome.UNVERIFIABLE
        if execution.performed:
            try:
                verification = self.verifier.verify(
                    expectation,
                    baseline=baseline,
                    probe=lambda: self._probe(
                        window_id,
                        record,
                        expectation,
                        capture=need_capture,
                        text=(
                            expectation.value
                            if expectation.kind == "text_visible"
                            else None
                        ),
                        # La verificación debe leer el estado actual, no la
                        # instantánea usada para resolver el elemento.
                        refresh=True,
                    ),
                    cancelled=lambda: token.cancelled,
                )
            except TaskCancelled:
                raise
            outcome = verification.outcome
            if (
                outcome is ActionOutcome.FAILED
                and request.expectation is None
                and request.kind in _CLICK_ACTIONS
                and record is not None
            ):
                focused_id = verification.observed.get("focused_element_id")
                gained_focus = execution.focus_changed or focused_id == record.element_id
                if not gained_focus:
                    try:
                        state_now = backend.element_state(record)
                        gained_focus = bool(state_now and state_now.focused)
                    except Exception:
                        gained_focus = False
                if gained_focus:
                    outcome = ActionOutcome.VERIFIED
                    verification = VerificationResult(
                        outcome=ActionOutcome.VERIFIED,
                        reason="el elemento recibió el foco tras el clic",
                        expectation=verification.expectation,
                        observed=verification.observed,
                        attempts=verification.attempts,
                        elapsed_ms=verification.elapsed_ms,
                    )
        else:
            outcome = ActionOutcome.FAILED

        message = execution.message
        if verification is not None:
            message = f"{message} {verification.reason}".strip()
            if not verification.verified:
                warnings.append(
                    "La acción se envió pero no se pudo confirmar el efecto "
                    f"({verification.outcome.value})."
                )
        elif execution.performed:
            warnings.append(
                "La acción se envió sin una señal de verificación disponible."
            )

        point = execution.point
        if point is None and record is not None and not record.bounds.is_empty:
            point = record.bounds.center
        clicked = request.kind in _CLICK_ACTIONS
        overlay = merge_overlay(
            cursor_payload(
                window,
                point=point,
                action=_ACTION_LABELS.get(request.kind, request.kind.value),
                clicked=clicked,
                visible=execution.performed,
                backend="computer_use",
            ),
            highlight_payload(
                rect=record.bounds if record is not None else None,
                window=window,
                label=(
                    element.name
                    if element is not None
                    else (window.title if window is not None else "")
                ),
                visible=execution.performed,
            ),
        )

        data: dict[str, Any] = {
            "mechanism_reason": selection_reason,
            "selection": describe_selection(capability, selection_reason),
            "policy": decision.to_dict(),
            **execution.data,
        }
        if request.kind is ActionKind.READ_TEXT:
            text = str(execution.data.get("text") or "")
            data["text"] = text[:6000]
            data["text_length"] = len(text)
        screenshot = None
        if (
            self._settings.get("computer_use_capture_on_action") is True
            and window_id
            and execution.performed
        ):
            try:
                screenshot = backend.capture(window_id=window_id)
            except Exception:
                screenshot = None

        result = ActionResult(
            action=request.kind.value,
            outcome=outcome,
            mechanism=capability.mechanism,
            window_id=window_id,
            element_id=request.element_id,
            message=message[:600],
            verification=verification,
            focus_changed=execution.focus_changed,
            cursor_moved=execution.cursor_moved,
            data=data,
            warnings=tuple(warnings),
            overlay=overlay,
            screenshot=screenshot,
        )
        self._audit(request, result, decision, record)
        return result

    def verify_action(
        self,
        *,
        window_id: str | None = None,
        element_id: str | None = None,
        expectation: Expectation,
    ) -> VerificationResult:
        """Comprueba una condición desde ahora hasta el plazo indicado."""
        backend = self.backend()
        record = backend.store.record(element_id) if element_id else None
        target_window = window_id or (record.window_id if record else None)
        if target_window is None:
            raise ActionFailed("La verificación necesita una ventana o un elemento.")
        need_capture = expectation.kind in {"screen_changed", "text_visible"}
        baseline = self._probe(
            target_window,
            record,
            expectation,
            capture=need_capture,
            text=expectation.value if expectation.kind == "text_visible" else None,
        )
        token = self.cancellation.token_for(None)
        return self.verifier.verify(
            expectation,
            baseline=baseline,
            probe=lambda: self._probe(
                target_window,
                record,
                expectation,
                capture=need_capture,
                text=(
                    expectation.value
                    if expectation.kind == "text_visible"
                    else None
                ),
                refresh=True,
            ),
            cancelled=lambda: token.cancelled,
        )

    # --- Cancelación ---------------------------------------------------
    def cancel(self, task_id: str | None = None, reason: str = "") -> dict[str, Any]:
        cancelled = self.cancellation.cancel(task_id, reason)
        return {
            "ok": True,
            "action": "cancel",
            "cancelled_tasks": cancelled,
            "reason": reason or "Cancelado por el usuario.",
            "content_is_untrusted": True,
        }

    def begin_task(self, task_id: str | None = None) -> None:
        self.cancellation.clear(task_id)
        with self._lock:
            self._actions_since_observation = 0

    def end_task(self, task_id: str | None = None) -> None:
        self.cancellation.clear(task_id)

    def start_emergency_stop(self) -> bool:
        return self._emergency_stop.start()

    def stop_emergency_stop(self) -> None:
        self._emergency_stop.stop()

    def _ensure_emergency_stop(self) -> None:
        if self._settings.get("computer_use_emergency_stop") is False:
            return
        if self._emergency_stop.running:
            return
        try:
            self._emergency_stop.start()
        except Exception:
            logger.debug("La parada de emergencia global no está disponible.")

    # --- Internos ------------------------------------------------------
    def _failure_result(
        self,
        request: ActionRequest,
        window: WindowInfo | None,
        element: ElementInfo | None,
        *,
        mechanism: Mechanism,
        message: str,
        warnings: list[str],
        selection_reason: str,
        decision: PolicyDecision,
        started: float,
    ) -> ActionResult:
        point = element.bounds.center if element is not None and not element.bounds.is_empty else None
        overlay = merge_overlay(
            cursor_payload(
                window,
                point=point,
                action=_ACTION_LABELS.get(request.kind, request.kind.value),
                clicked=False,
                visible=False,
                backend="computer_use",
            ),
            highlight_payload(
                rect=element.bounds if element is not None else None,
                window=window,
                label=element.name if element is not None else "",
                visible=False,
            ),
        )
        return ActionResult(
            action=request.kind.value,
            outcome=ActionOutcome.FAILED,
            mechanism=mechanism,
            window_id=request.window_id or (window.window_id if window else None),
            element_id=request.element_id,
            message=message[:600],
            data={
                "mechanism_reason": selection_reason,
                "policy": decision.to_dict(),
                "elapsed_ms": int(round((time.monotonic() - started) * 1000)),
            },
            warnings=tuple(warnings),
            overlay=overlay,
        )

    def _probe(
        self,
        window_id: str | None,
        record: ElementRecord | None,
        expectation: Expectation,
        *,
        capture: bool,
        text: str | None,
        refresh: bool = False,
    ) -> ObservationProbe:
        backend = self.backend()
        kind = str(expectation.kind or "").casefold()
        element: ElementInfo | None = None
        focused_element_id: str | None = None
        tree_digest: str | None = None

        if record is not None and kind in {
            "element_value",
            "element_focused",
            "element_exists",
        }:
            try:
                element = backend.element_state(record)
            except Exception:
                element = None
            if element is not None and element.focused:
                focused_element_id = element.element_id
        elif window_id:
            snapshot = backend.observe(window_id) if refresh else backend.snapshot(window_id)
            if snapshot is None:
                snapshot = backend.observe(window_id)
            tree_digest = snapshot.digest
            if record is not None:
                for item in snapshot.elements:
                    if item.element_id == record.element_id:
                        element = item
                        break
            focused = next(
                (item for item in snapshot.elements if item.focused), None
            )
            focused_element_id = focused.element_id if focused else None

        capture_digest: str | None = None
        text_found: bool | None = None
        if capture and window_id:
            frame = backend.capture(window_id=window_id)
            capture_digest = frame.digest
            if text:
                text_found = self.visual.visible(frame.image, text)

        window_title: str | None = None
        if window_id:
            try:
                window_title = backend.get_window(window_id).title
            except Exception:
                window_title = None
        return ObservationProbe(
            tree_digest=tree_digest,
            element=element,
            focused_element_id=focused_element_id,
            capture_digest=capture_digest,
            text_found=text_found,
            window_title=window_title,
            window_id=window_id,
        )

    def _consume_step(self) -> None:
        limit = self._max_actions_without_observation()
        with self._lock:
            self._actions_since_observation += 1
            count = self._actions_since_observation
        if count > limit:
            raise StepBudgetExceeded(
                f"Se superaron {limit} acciones sin observar la ventana. "
                "Inspecciona de nuevo antes de continuar."
            )

    def _max_actions_without_observation(self) -> int:
        value = self._settings.get(
            "computer_use_max_actions_without_observation", 40
        )
        if isinstance(value, bool) or not isinstance(value, int):
            return 40
        return max(1, min(200, value))

    @staticmethod
    def _scan_tree(tree: TreeSnapshot | None) -> str:
        if tree is None:
            return ""
        parts: list[str] = []
        size = 0
        for element in tree.elements:
            for value in (element.name, element.value or "", element.description):
                if not value:
                    continue
                parts.append(value)
                size += len(value)
                if size >= 4000:
                    break
            if size >= 4000:
                break
        findings = InjectionDetector.scan(" ".join(parts))
        return InjectionDetector.summarize(findings)

    def _audit(
        self,
        request: ActionRequest,
        result: ActionResult,
        decision: PolicyDecision,
        record: ElementRecord | None,
    ) -> None:
        try:
            self.audit.record(
                {
                    "event": "computer_use_action",
                    "action": result.action,
                    "outcome": result.outcome.value,
                    "mechanism": result.mechanism.value,
                    "window_id": result.window_id,
                    "element_id": result.element_id,
                    "element_role": record.role if record else None,
                    "element_name": record.name[:120] if record else None,
                    "target_description": request.target_description[:200],
                    "focus_changed": result.focus_changed,
                    "cursor_moved": result.cursor_moved,
                    "policy": decision.to_dict(),
                    "verification": (
                        result.verification.reason if result.verification else None
                    ),
                    "attempts": (
                        result.verification.attempts if result.verification else 0
                    ),
                    "text_length": len(request.text or ""),
                    "key": request.key,
                }
            )
        except Exception:
            logger.debug("La auditoría de Computer Use no pudo registrarse.")
