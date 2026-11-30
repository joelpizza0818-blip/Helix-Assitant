"""Pruebas unitarias e integración del Computer Use Runtime independiente.

Usan un adaptador nativo y una captura inyectados: no sustituyen la E2E real,
pero comprueban geometría, estados, targeting, verificación, cancelación,
confirmación y saneamiento de secretos de forma determinista.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any

import pytest

from services.agent.computer_runtime.confirmation import ConfirmationManager
from services.agent.computer_runtime.execution import Executor
from services.agent.computer_runtime.feedback import FeedbackEvent, VisualFeedback
from services.agent.computer_runtime.geometry import (
    CoordinateMapper,
    Display,
    Rect,
    WindowBounds,
)
from services.agent.computer_runtime.native import NativeInputError
from services.agent.computer_runtime.perception import (
    PerceptionEngine,
    UIAElement,
    UIAProvider,
    VisualElement,
)
from services.agent.computer_runtime.planning import (
    ActionPlan,
    ActionRequest,
    ActionType,
    Planner,
    is_editable_control_type,
)
from services.agent.computer_runtime.recovery import RecoveryAction, RecoveryManager
from services.agent.computer_runtime.runtime import ComputerUseRuntime
from services.agent.computer_runtime.states import (
    EscController,
    InvalidStateTransition,
    RuntimeState,
    RuntimeStateMachine,
)
from services.agent.computer_runtime.targeting import (
    TargetRejected,
    TargetingEngine,
    ValidationResult,
)
from services.agent.computer_runtime.verification import (
    OutcomeStatus,
    VerificationEngine,
)


class FakeNative:
    """Adaptador nativo determinista para pruebas de integración."""

    def __init__(self) -> None:
        self.position = (100, 100)
        self.pressed_keys: set[str] = set()
        self.pressed_buttons: set[str] = set()
        self.clicks: list[tuple[int, int]] = []
        self.scrolls: list[tuple[str, int]] = []
        self.typed_texts: list[str] = []
        self.released = 0
        self.cancelled = False
        self.window = WindowBounds(
            window_id="win:42",
            hwnd=42,
            title="Bloc de notas",
            process="notepad.exe",
            bounds=Rect(0, 0, 800, 600),
            is_foreground=True,
        )
        self.displays = [
            Display("display-0", Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1040), 1.0, True),
        ]

    def cursor_position(self) -> tuple[int, int]:
        return self.position

    def move_cursor(self, x: int, y: int) -> tuple[int, int]:
        self.position = (int(x), int(y))
        return self.position

    def click(self, x, y, *, button="left", double=False, cancelled=None):
        self.move_cursor(x, y)
        if cancelled and cancelled():
            raise NativeInputError("Clic cancelado.")
        self.clicks.append((int(x), int(y)))
        return self.position

    def scroll(self, x, y, *, direction, amount=1, cancelled=None):
        self.move_cursor(x, y)
        if cancelled and cancelled():
            raise NativeInputError("Scroll cancelado.")
        self.scrolls.append((direction, amount))
        return self.position

    def drag(self, start, end, *, duration=0.4, cancelled=None):
        self.position = tuple(int(v) for v in end)
        return self.position

    def press_key(self, combo, *, cancelled=None):
        if cancelled and cancelled():
            raise NativeInputError("Cancelado.")
        self.pressed_keys.add(combo)

    def type_text(self, text, *, cancelled=None):
        if cancelled and cancelled():
            raise NativeInputError("Cancelado.")
        self.typed_texts.append(text)
        return len(text)

    def release_all_modifiers(self) -> int:
        self.released += 1
        return 4

    def force_release(self) -> dict[str, int]:
        self.pressed_keys.clear()
        self.pressed_buttons.clear()
        return {"keys": 0, "buttons": 0}

    def active_window(self) -> WindowBounds:
        return self.window

    def list_windows(self, limit=40) -> list[WindowBounds]:
        return [self.window]

    def monitors(self) -> list[Display]:
        return self.displays

    def focus_window(self, hwnd: int) -> bool:
        return hwnd == self.window.hwnd

    def show_window(self, hwnd: int, command: str) -> bool:
        return hwnd == self.window.hwnd

    def close_window(self, hwnd: int) -> bool:
        return hwnd == self.window.hwnd


class FakeUIA(UIAProvider):
    """UIA controlado, con valor editable opcional."""

    def __init__(self, elements: list[UIAElement] | None = None) -> None:
        super().__init__(enabled=True)
        self.elements_list = elements or []
        self.backend = "fake-uia"

    def is_available(self) -> bool:
        return True

    def elements(self, *, hwnd: int = 0, max_items: int = 400) -> list[UIAElement]:
        return self.elements_list[:max_items]


class FocusableUIA(FakeUIA):
    """Proveedor UIA que simula SetFocus y HasKeyboardFocus."""

    def __init__(self, elements: list[UIAElement] | None = None) -> None:
        super().__init__(elements)
        self.focus_calls: list[int] = []

    def focus_editable(self, *, hwnd: int = 0, max_items: int = 400) -> dict[str, Any]:
        self.focus_calls.append(hwnd)
        changed: list[UIAElement] = []
        focused_type = ""
        for element in self.elements_list:
            should_focus = (
                element.enabled
                and not element.is_password
                and not element.is_read_only
                and is_editable_control_type(element.control_type)
            )
            if should_focus:
                focused_type = element.control_type
                changed.append(
                    replace(
                        element,
                        has_keyboard_focus=True,
                        name="texto escrito",
                        value="texto escrito",
                    )
                )
            else:
                changed.append(replace(element, has_keyboard_focus=False))
        self.elements_list = changed
        return {
            "ok": bool(focused_type),
            "focused": bool(focused_type),
            "control_type": focused_type,
            "reason": "" if focused_type else "sin editable",
        }


@dataclass
class CaptureState:
    color: bytes = b"\x20\x20\x20" * (100 * 100)
    after_color: bytes | None = None
    counter: int = 0
    frames: list[bytes] = field(default_factory=list)

    def __call__(self, rect: Rect) -> tuple[int, int, bytes]:
        self.counter += 1
        payload = self.color if self.counter == 1 or self.after_color is None else self.after_color
        self.frames.append(payload)
        return 100, 100, payload


def _frame(rgb: bytes = b"\x10\x10\x10" * 100, region: Rect | None = None) -> Any:
    # 10x10 píxeles de imagen que representan 100x100 píxeles físicos.
    from datetime import datetime, timezone

    from services.agent.computer_runtime.geometry import ScreenFrame

    return ScreenFrame(
        image=rgb,
        mime_type="image/raw-rgb24",
        image_size=(10, 10),
        viewport=region or Rect(0, 0, 100, 100),
        monitor=Display("display-0", Rect(0, 0, 100, 100), Rect(0, 0, 100, 100), 1.0, True),
        window=None,
        scale=1.0,
        captured_at=datetime.now(timezone.utc).isoformat(),
    )


def _observation(rgb: bytes = b"\x10\x10\x10" * 100, elements=None, uia=None) -> Any:
    from services.agent.computer_runtime.perception import PerceptionResult

    return PerceptionResult(
        frame=_frame(rgb),
        elements=list(elements or []),
        uia_elements=list(uia or []),
    )


# --- geometría y estados -------------------------------------------------

def test_negative_monitor_and_dpi_mapping():
    displays = [
        Display("left", Rect(-1920, 0, 1920, 1080), Rect(-1920, 0, 1920, 1040), 1.5, False),
        Display("primary", Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1040), 1.0, True),
    ]
    virtual = CoordinateMapper.virtual_bounds(displays)
    assert virtual == Rect(-1920, 0, 3840, 1080)
    assert CoordinateMapper.display_for_point(displays, (-10, 20)).id == "left"
    assert CoordinateMapper.display_for_rect(
        displays, Rect(-100, 10, 50, 50)
    ).id == "left"
    logical = CoordinateMapper.physical_to_logical((-960, 300), displays[0])
    assert logical == (-640.0, 200.0)
    physical = CoordinateMapper.logical_to_physical(logical, displays[0])
    assert physical == (-960, 300)


def test_image_physical_roundtrip_with_scaled_capture():
    frame = _frame(b"\xff\x00\x00" * 100, Rect(-100, 40, 200, 100))
    import dataclasses

    frame = dataclasses.replace(frame, image_size=(10, 10))
    point = CoordinateMapper.image_to_physical((5, 5), frame)
    assert point == (0, 90)
    image_point = CoordinateMapper.physical_to_image(point, frame)
    assert image_point == (5, 5)


def test_state_machine_rejects_invalid_transition():
    machine = RuntimeStateMachine()
    with pytest.raises(InvalidStateTransition):
        machine.transition(RuntimeState.VERIFYING)
    machine.transition(RuntimeState.STARTING)
    machine.transition(RuntimeState.OBSERVING)
    assert machine.state is RuntimeState.OBSERVING


def test_esc_controller_first_cancel_second_stop():
    events: list[str] = []
    controller = EscController(grace_s=1.0)
    controller.configure(
        on_cancel=lambda reason: events.append("cancel"),
        on_stop=lambda reason: events.append("stop"),
    )
    assert controller.press_escape() == "cancel"
    assert controller.press_escape() == "stop"
    assert events == ["cancel", "stop"]


def test_slow_uia_provider_does_not_block_observation():
    class SlowUIA:
        backend = "uia"

        def is_available(self) -> bool:
            return True

        def elements(self, *, hwnd: int = 0, max_items: int = 400) -> list[UIAElement]:
            time.sleep(0.5)
            return []

    native = FakeNative()
    perception = PerceptionEngine(
        native,
        capture_fn=CaptureState(),
        displays=native.displays,
        uia=SlowUIA(),  # type: ignore[arg-type]
        uia_timeout_s=0.05,
    )
    started = time.monotonic()
    observation = perception.observe(use_ocr=False, use_uia=True)
    elapsed = time.monotonic() - started
    assert elapsed < 0.3
    assert observation.uia_elements == []
    assert any("UIA: timeout" in error for error in observation.errors)


# --- targeting y planificación ------------------------------------------

def test_targeting_prefers_uia_over_ocr():
    native = FakeNative()
    perception = PerceptionEngine(native, capture_fn=CaptureState(), displays=native.displays)
    targeting = TargetingEngine(perception, native)
    observation = _observation(
        elements=[
            VisualElement("Aceptar", Rect(10, 10, 80, 30), 0.9, "ocr"),
            VisualElement("Aceptar", Rect(10, 10, 80, 30), 0.95, "uia"),
        ]
    )
    target = targeting.find_by_text(observation, "Aceptar")
    assert target is not None
    assert target.source.value == "uia"
    assert target.confidence >= 0.8


def test_targeting_rejects_ambiguous_and_stale_targets():
    native = FakeNative()
    perception = PerceptionEngine(native, capture_fn=CaptureState(), displays=native.displays)
    targeting = TargetingEngine(perception, native)
    observation = _observation(
        elements=[
            VisualElement("Guardar", Rect(10, 10, 80, 30), 0.9, "uia"),
            VisualElement("Guardar", Rect(300, 10, 80, 30), 0.9, "uia"),
        ]
    )
    target = targeting.find_by_text(observation, "Guardar")
    assert target is not None
    result = targeting.validate(target, observation, require_focus=False)
    assert not result.valid
    assert any("ambiguo" in reason for reason in result.reasons)


def test_planner_allow_all_still_requires_confirmation_token():
    native = FakeNative()
    perception = PerceptionEngine(native, capture_fn=CaptureState(), displays=native.displays)
    targeting = TargetingEngine(perception, native)
    planner = Planner(targeting)
    request = ActionRequest(
        action=ActionType.LEFT_CLICK,
        target_text="Comprar",
        allow_all=True,
    )
    plan = planner.plan(request, _observation(), expected_window=native.window)
    assert plan.confirmation_required is True
    assert not plan.feasible
    assert any("ALLOW_ALL" in reason for reason in plan.rejection_reasons)


def test_planner_consequential_text_requires_confirmation():
    native = FakeNative()
    perception = PerceptionEngine(native, capture_fn=CaptureState(), displays=native.displays)
    planner = Planner(TargetingEngine(perception, native))
    plan = planner.plan(
        ActionRequest(action=ActionType.TYPE_TEXT, text="Transferir 100 EUR"),
        _observation(),
        expected_window=native.window,
    )
    assert plan.confirmation_required is True
    assert plan.risk.value == "high"


def test_confirmation_token_is_hmac_one_time_and_action_bound():
    manager = ConfirmationManager()
    request = ActionRequest(action=ActionType.CLOSE_WINDOW, window_hwnd=42)
    challenge = manager.issue(
        action="close_window", request=request, session_id="session-1"
    )
    forged = challenge.token[:-1] + ("0" if challenge.token[-1] != "0" else "1")
    assert manager.validate(
        forged, action="close_window", request=request, session_id="session-1"
    )[0] is False
    assert manager.validate(
        challenge.token,
        action="close_window",
        request=ActionRequest(action=ActionType.CLOSE_WINDOW, window_hwnd=43),
        session_id="session-1",
    )[0] is False
    assert manager.validate(
        challenge.token,
        action="close_window",
        request=request,
        session_id="session-2",
    )[0] is False
    assert manager.validate(
        challenge.token,
        action="close_window",
        request=request,
        session_id="session-1",
    )[0] is True
    assert manager.validate(
        challenge.token,
        action="close_window",
        request=request,
        session_id="session-1",
    )[0] is False


def test_planner_never_accepts_an_arbitrary_confirmation_token():
    native = FakeNative()
    perception = PerceptionEngine(native, capture_fn=CaptureState(), displays=native.displays)
    planner = Planner(TargetingEngine(perception, native))
    request = ActionRequest(
        action=ActionType.CLOSE_WINDOW,
        window_hwnd=42,
        confirmation_token="forged-token",
    )
    pending = planner.plan(request, _observation(), expected_window=native.window)
    assert pending.confirmation_required is True
    satisfied = planner.plan(
        request,
        _observation(),
        expected_window=native.window,
        confirmation_satisfied=True,
    )
    assert satisfied.confirmation_required is False
    assert satisfied.feasible


def test_scroll_direction_from_visible_ordinal():
    native = FakeNative()
    perception = PerceptionEngine(native, capture_fn=CaptureState(), displays=native.displays)
    planner = Planner(TargetingEngine(perception, native))
    plan = ActionPlan(
        request=ActionRequest(
            action=ActionType.SCROLL_VERTICAL,
            direction="down",
            amount=3,
        ),
        steps=[],
        risk="low",
        confirmation_required=False,
        confirmation_reasons=[],
    )
    before = _observation(
        b"\x10\x10\x10" * 10000,
        elements=[
            VisualElement("TOP", Rect(10, 10, 30, 16), 0.9, "ocr"),
            VisualElement("003", Rect(48, 10, 30, 16), 0.9, "ocr"),
        ],
    )
    after = _observation(
        b"\x20\x20\x20" * 10000,
        elements=[
            VisualElement("TOP", Rect(10, 10, 30, 16), 0.9, "ocr"),
            VisualElement("006", Rect(48, 10, 30, 16), 0.9, "ocr"),
        ],
    )
    execution = SimpleNamespace(cursor_after=(50, 50), cursor_before=(50, 50), released={})
    result = VerificationEngine(perception).verify(plan, before, after, execution)
    assert result.status is OutcomeStatus.VERIFIED, result.reasons
    assert result.evidence["direction_verified"] is True
    assert result.evidence["direction_source"] == "ocr_ordered_values"


# --- verificación, recuperación y feedback -------------------------------

def test_sendinput_error_after_input_is_not_safe_to_retry():
    recovery = RecoveryManager(FakeNative())
    plan = recovery.classify("SendInput falló", input_sent=True)
    assert plan.action is RecoveryAction.RELEASE_AND_ABORT
    assert plan.safe_retry is False


def test_feedback_mirrors_physical_cursor():
    native = FakeNative()
    events: list[FeedbackEvent] = []
    feedback = VisualFeedback(native, native.displays, events.append)
    feedback.update_cursor((150, 200), "move")
    cursor_event = next(event for event in events if event.kind == "cursor")
    assert cursor_event.payload["physical"] == {"x": 150, "y": 200}
    assert cursor_event.payload["logical"] == {"x": 150.0, "y": 200.0}
    assert feedback.physical_cursor == (150, 200)


def test_click_verification_requires_visible_change():
    native = FakeNative()
    perception = PerceptionEngine(native, capture_fn=CaptureState(), displays=native.displays)
    target = TargetingEngine(perception, native).find_by_point(
        _observation(), (30, 30), expected_window=native.window
    )
    assert target is not None
    plan = ActionPlan(
        request=ActionRequest(action=ActionType.LEFT_CLICK, coordinate=(30, 30)),
        steps=[],
        risk="low",
        confirmation_required=False,
        confirmation_reasons=[],
        target=target,
        expected_window=native.window,
    )
    before = _observation(b"\x00\x00\x00" * 100, elements=[VisualElement("x", target.bbox, 1, "visual")])
    after = _observation(b"\x00\x00\x00" * 100, elements=[VisualElement("x", target.bbox, 1, "visual")])
    from services.agent.computer_runtime.execution import ExecutionResult

    execution = ExecutionResult(ok=True, action="left_click", cursor_after=(30, 30), target_point=(30, 30))
    result = VerificationEngine(perception, native).verify(plan, before, after, execution)
    assert result.status is OutcomeStatus.FAILED
    assert result.safe_retry is False


def test_click_verification_accepts_change_outside_target_but_in_context():
    """Un clic puede cambiar un estado lejos del punto pulsado."""

    from services.agent.computer_runtime.execution import ExecutionResult

    native = FakeNative()
    perception = PerceptionEngine(native, capture_fn=CaptureState(), displays=native.displays)
    target = TargetingEngine(perception, native).find_by_point(
        _observation(), (30, 30), expected_window=native.window
    )
    assert target is not None
    plan = ActionPlan(
        request=ActionRequest(action=ActionType.LEFT_CLICK, coordinate=(30, 30)),
        steps=[],
        risk="low",
        confirmation_required=False,
        confirmation_reasons=[],
        target=target,
        expected_window=native.window,
    )
    from dataclasses import replace

    from services.agent.computer_runtime.geometry import Rect

    def observation(rgb: bytes) -> Any:
        result = _observation(
            rgb, elements=[VisualElement("x", target.bbox, 1, "visual")]
        )
        return replace(
            result,
            frame=replace(
                result.frame, image_size=(20, 20), viewport=Rect(0, 0, 200, 200)
            ),
        )

    before_image = bytearray(b"\x00\x00\x00" * 400)
    after_image = bytearray(before_image)
    # 7x7 píxeles lejos del objetivo y del cursor enmascarado.
    for y in range(10, 17):
        for x in range(10, 17):
            index = (y * 20 + x) * 3
            after_image[index : index + 3] = b"\xff\x00\x00"
    before = observation(bytes(before_image))
    after = observation(bytes(after_image))
    execution = ExecutionResult(
        ok=True, action="left_click", cursor_after=(30, 30), target_point=(30, 30)
    )
    result = VerificationEngine(perception, native).verify(plan, before, after, execution)
    assert result.status is OutcomeStatus.VERIFIED, result.reasons
    assert result.evidence["region_source"] == "context"
    assert result.evidence["changed"] is True


# --- integración del runtime --------------------------------------------

def _runtime_with_capture(native: FakeNative, capture: CaptureState, uia=None) -> ComputerUseRuntime:
    events: list[FeedbackEvent] = []
    runtime = ComputerUseRuntime(
        native=native,
        emitter=events.append,
        capture_fn=capture,
        displays=tuple(native.displays),
        ocr_enabled=False,
        uia_enabled=False,
    )
    if uia is not None:
        runtime.perception.uia = uia
    runtime._events = events
    return runtime


def test_runtime_click_verified_with_physical_cursor_sync():
    native = FakeNative()
    capture = CaptureState(
        color=b"\x11\x22\x33" * 10000,
        after_color=b"\x44\x55\x66" * 10000,
    )
    runtime = _runtime_with_capture(native, capture)
    runtime.start()

    bbox = Rect(20, 20, 60, 40)
    runtime.perception.uia = FakeUIA([
        UIAElement(
            name="Aceptar",
            control_type="Button",
            bbox=bbox,
            enabled=True,
            has_keyboard_focus=False,
        )
    ])

    result = runtime.perform(
        ActionRequest(action=ActionType.LEFT_CLICK, target_text="Aceptar")
    )
    assert result.status == "verified", result.failure_reason
    assert native.clicks, "debe haberse enviado un clic físico"
    assert runtime.feedback.physical_cursor == native.clicks[-1]
    assert result.before is not None and result.after is not None
    assert result.verification["content_is_untrusted"] is True
    runtime.stop()


def test_copy_verification_observes_clipboard_change_without_logging_content():
    native = FakeNative()
    perception = PerceptionEngine(native, capture_fn=CaptureState(), displays=native.displays)
    verifier = VerificationEngine(perception, native)
    plan = SimpleNamespace(
        request=SimpleNamespace(action_type=ActionType.COPY, text="", keys="", direction="", region=None),
        risk=SimpleNamespace(value="low"),
    )
    execution = SimpleNamespace(
        clipboard_before="a" * 64,
        clipboard_after="b" * 64,
        cursor_before=(1, 2),
        cursor_after=(1, 2),
        released={},
        error="",
        cancelled=False,
    )
    result = verifier.verify(plan, _observation(), _observation(), execution)
    assert result.status is OutcomeStatus.VERIFIED
    assert result.evidence["clipboard_changed"] is True
    assert "a" * 64 not in str(result.to_dict())
    assert "b" * 64 not in str(result.to_dict())


def test_runtime_cancel_action_releases_input_and_marks_cancelled():
    native = FakeNative()
    capture = CaptureState(color=b"\x44\x55\x66" * 10000)
    runtime = _runtime_with_capture(native, capture)
    runtime.start()
    runtime.cancel_action("ESC de prueba")
    status = runtime.status()
    assert status["state"] == "CANCELLED"
    assert native.released >= 1
    runtime.stop()
    assert runtime.status()["state"] == "IDLE"


def test_runtime_type_text_never_logs_secret():
    native = FakeNative()
    capture = CaptureState(color=b"\x77\x88\x99" * 10000)
    runtime = _runtime_with_capture(native, capture)
    runtime.start()
    focused = UIAElement(
        name="Campo",
        control_type="Edit",
        bbox=Rect(10, 10, 200, 30),
        enabled=True,
        focusable=True,
        has_keyboard_focus=True,
        is_read_only=False,
    )
    runtime.perception.uia = FakeUIA([focused])
    result = runtime.perform(
        ActionRequest(
            action=ActionType.TYPE_TEXT,
            text="contraseña-super-secreta",
            confirmation_token="test-token",
        )
    )
    assert result.action == "type_text"
    assert "contraseña-super-secreta" not in str(result.to_dict())
    assert all("contraseña-super-secreta" not in str(event.payload) for event in runtime._events)
    runtime.stop()


def test_session_authorized_action_skips_runtime_challenge():
    native = FakeNative()
    capture = CaptureState(
        color=b"\x77\x88\x99" * 10000,
        after_color=b"\xaa\xbb\xcc" * 10000,
    )
    runtime = _runtime_with_capture(native, capture)
    runtime.start()
    focused = UIAElement(
        name="enviar informe",
        control_type="Document",
        bbox=Rect(10, 10, 200, 30),
        enabled=True,
        focusable=True,
        has_keyboard_focus=True,
        is_read_only=False,
        value="enviar informe",
    )
    runtime.perception.uia = FakeUIA([focused])

    result = runtime.perform(
        ActionRequest(
            action=ActionType.TYPE_TEXT,
            text="enviar informe",
            session_authorized=True,
        )
    )
    assert result.confirmation_required is False
    assert result.confirmation_token == ""
    assert native.typed_texts == ["enviar informe"]
    assert result.status == "verified", result.failure_reason
    runtime.stop()


def test_type_text_focuses_empty_editor_without_visible_target():
    native = FakeNative()
    capture = CaptureState(
        color=b"\x77\x88\x99" * 10000,
        after_color=b"\xaa\xbb\xcc" * 10000,
    )
    runtime = _runtime_with_capture(native, capture)
    runtime.start()
    editor = UIAElement(
        name="",
        control_type="Document",
        bbox=Rect(10, 10, 200, 30),
        enabled=True,
        focusable=True,
        has_keyboard_focus=False,
        is_read_only=False,
    )
    uia = FocusableUIA([editor])
    runtime.perception.uia = uia

    plan = runtime.planner.plan(
        ActionRequest(action=ActionType.TYPE_TEXT, text="texto escrito"),
        runtime.perception.observe(),
        expected_window=native.window,
    )
    assert any(step.kind in {"focus", "focus_editable"} for step in plan.steps)

    result = runtime.perform(
        ActionRequest(
            action=ActionType.TYPE_TEXT,
            text="texto escrito",
            session_authorized=True,
        )
    )
    assert uia.focus_calls, "debe llamar a SetFocus por UIA"
    assert native.typed_texts == ["texto escrito"]
    assert result.status == "verified", result.failure_reason
    runtime.stop()


def test_type_text_falls_back_to_physical_click_when_setfocus_fails():
    native = FakeNative()
    capture = CaptureState(
        color=b"\x77\x88\x99" * 10000,
        after_color=b"\xaa\xbb\xcc" * 10000,
    )
    runtime = _runtime_with_capture(native, capture)
    runtime.start()
    editor = UIAElement(
        name="",
        control_type="Pane",
        automation_id="15",
        bbox=Rect(10, 10, 200, 30),
        enabled=True,
        focusable=False,
        has_keyboard_focus=False,
        is_read_only=False,
    )

    class RejectingSetFocusUIA(FakeUIA):
        def __init__(self) -> None:
            super().__init__([editor])
            self.focus_calls: list[int] = []
            self.clicked = False

        def focus_editable(self, *, hwnd: int = 0, max_items: int = 400) -> dict[str, Any]:
            self.focus_calls.append(hwnd)
            return {
                "ok": False,
                "focused": False,
                "reason": "El elemento de destino no puede recibir el foco.",
            }

        def elements(self, *, hwnd: int = 0, max_items: int = 400) -> list[UIAElement]:
            if native.typed_texts:
                return [
                    replace(
                        editor,
                        has_keyboard_focus=True,
                        value=native.typed_texts[-1],
                    )
                ]
            if self.clicked:
                return [replace(editor, has_keyboard_focus=True)]
            return [editor]

    uia = RejectingSetFocusUIA()
    original_click = native.click

    def click_and_mark(x, y, **kwargs):
        result = original_click(x, y, **kwargs)
        uia.clicked = True
        return result

    native.click = click_and_mark
    runtime.perception.uia = uia

    result = runtime.perform(
        ActionRequest(
            action=ActionType.TYPE_TEXT,
            text="texto escrito",
            session_authorized=True,
        )
    )
    assert uia.focus_calls, "debe intentar SetFocus por UIA"
    assert native.clicks == [(110, 25)], "debe enfocar con clic físico sobre el editor"
    assert native.typed_texts == ["texto escrito"]
    assert result.execution["evidence"]["focus"]["method"] == "physical_click"
    assert result.status == "verified", result.failure_reason
    runtime.stop()


def test_click_focus_verified_by_uia_without_pixel_change():
    native = FakeNative()
    perception = PerceptionEngine(native, capture_fn=CaptureState(), displays=native.displays)
    target = TargetingEngine(perception, native).find_by_point(
        _observation(), (30, 30), expected_window=native.window
    )
    assert target is not None
    plan = ActionPlan(
        request=ActionRequest(action=ActionType.LEFT_CLICK, coordinate=(30, 30)),
        steps=[],
        risk="low",
        confirmation_required=False,
        confirmation_reasons=[],
        target=target,
        expected_window=native.window,
    )
    editable = UIAElement(
        name="",
        control_type="Edit",
        bbox=Rect(25, 25, 40, 20),
        enabled=True,
        focusable=True,
        has_keyboard_focus=False,
        is_read_only=False,
    )
    before = _observation(b"\x00\x00\x00" * 100)
    after = _observation(
        b"\x00\x00\x00" * 100,
        uia=[replace(editable, has_keyboard_focus=True)],
    )
    from services.agent.computer_runtime.execution import ExecutionResult

    execution = ExecutionResult(
        ok=True, action="left_click", cursor_after=(30, 30), target_point=(30, 30)
    )
    result = VerificationEngine(perception, native).verify(plan, before, after, execution)
    assert result.status is OutcomeStatus.VERIFIED, result.reasons
    assert result.evidence["focus_change_verified"] is True
    assert result.evidence["region_source"] == "focus"


def test_target_rejected_formats_all_validation_reasons(monkeypatch):
    """Un rechazo con varias razones no debe romper el manejo del error."""

    native = FakeNative()
    capture = CaptureState(color=b"\x77\x88\x99" * 10000)
    runtime = _runtime_with_capture(native, capture)
    runtime.start()
    monkeypatch.setattr(
        runtime.planner,
        "validate_plan_targets",
        lambda *_args, **_kwargs: [
            ValidationResult(valid=False, reasons=["captura obsoleta"]),
            ValidationResult(valid=False, reasons=["objetivo ambiguo"]),
        ],
    )
    result = runtime.perform(
        ActionRequest(action=ActionType.MOVE, coordinate=(120, 120))
    )
    assert result.status == "target_rejected"
    assert "captura obsoleta" in result.failure_reason
    assert "objetivo ambiguo" in result.failure_reason
    runtime.stop()


def test_release_all_modifiers_does_not_send_vk_apps(monkeypatch):
    """VK_APPS abre el menú contextual de Chrome; nunca debe liberarse aquí."""

    from services.agent.computer_runtime import native as native_module

    released: list[int] = []

    def fake_key_input(vk: int, *, up: bool, unicode_unit: int | None = None):
        released.append(int(vk))
        return object()

    monkeypatch.setattr(native_module, "_key_input", fake_key_input)
    monkeypatch.setattr(native_module, "_send", lambda inputs: None)
    native = native_module.NativeInput()
    assert native.release_all_modifiers() == 4
    assert 0x10 in released  # Shift
    assert 0x11 in released  # Control
    assert 0x12 in released  # Alt
    assert 0x5B in released  # Windows
    assert 0x5D not in released  # VK_APPS / tecla de menú


def test_verify_click_already_focused_editable_and_same_pid_dialog():
    native = FakeNative()
    capture = CaptureState(color=b"\x77\x88\x99" * 10000)
    runtime = _runtime_with_capture(native, capture)
    runtime.start()
    focused = UIAElement(
        name="Documento",
        control_type="Document",
        bbox=Rect(10, 10, 200, 100),
        enabled=True,
        focusable=True,
        has_keyboard_focus=True,
        is_read_only=False,
    )
    runtime.perception.uia = FakeUIA([focused])
    result = runtime.perform(
        ActionRequest(action=ActionType.CLICK_AT, coordinate=(50, 50))
    )
    assert result.status == "verified"
    assert result.verification["evidence"]["focus_change_verified"] is True

    # Simula clic que abre un diálogo hijo del mismo proceso (hwnd distinto, mismo process)
    dialog_window = WindowBounds(
        window_id="win:99999",
        hwnd=99999,
        title="Guardar como",
        process=native.window.process,
        bounds=Rect(20, 20, 400, 300),
        is_foreground=True,
        is_visible=True,
    )
    plan = runtime.planner.plan(
        ActionRequest(action=ActionType.CLICK_AT, coordinate=(50, 50)),
        runtime.perception.observe(),
        expected_window=native.window,
    )
    native.active_window = lambda: dialog_window
    assert runtime.verification._window_unchanged(plan, runtime.perception.observe(), runtime.perception.observe()) is True
    runtime.stop()


def test_desktop_shortcut_click_verified_when_it_opens_new_app():
    desktop = WindowBounds(
        window_id="win:1",
        hwnd=1,
        title="",
        process="explorer.exe",
        bounds=Rect(0, 0, 1920, 1080),
        is_foreground=True,
    )
    app = WindowBounds(
        window_id="win:2",
        hwnd=2,
        title="Sin título: Bloc de notas",
        process="notepad.exe",
        bounds=Rect(100, 100, 800, 600),
        is_foreground=True,
    )

    class DesktopLaunchNative(FakeNative):
        def __init__(self) -> None:
            super().__init__()
            self.window = desktop
            self.clicked = False

        def click(self, x, y, *, button="left", double=False, cancelled=None):
            self.clicked = True
            return super().click(
                x, y, button=button, double=double, cancelled=cancelled
            )

        def active_window(self) -> WindowBounds:
            return app if self.clicked else desktop

        def list_windows(self, limit: int = 40) -> list[WindowBounds]:
            return [desktop, app]

    native = DesktopLaunchNative()
    capture = CaptureState(
        color=b"\x77\x88\x99" * 10000,
        after_color=b"\xaa\xbb\xcc" * 10000,
    )
    runtime = _runtime_with_capture(native, capture)
    runtime.start()

    result = runtime.perform(
        ActionRequest(
            action=ActionType.DOUBLE_CLICK,
            coordinate=(50, 50),
            session_authorized=True,
        )
    )
    assert native.clicked
    assert result.status == "verified", result.failure_reason
    assert result.verification["evidence"]["desktop_launch_confirmed"] is True
    runtime.stop()
