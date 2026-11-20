"""Entrada nativa en macOS con CoreGraphics (no verificada en este equipo).

Se prefiere ``CGHIDEventTap`` como respaldo físico autorizado. La variante
``CGEventPostToPid`` existe pero no está verificada app por app y permanece
desactivada por defecto.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from ...errors import ActionFailed, BackendUnavailable, TaskCancelled

_KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7,
    "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14, "r": 15,
    "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22,
    "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29,
    "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "l": 37,
    "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44,
    "n": 45, "m": 46, ".": 47,
    "return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51,
    "backspace": 51, "esc": 53, "escape": 53, "left": 123, "right": 124,
    "down": 125, "up": 126, "home": 115, "end": 119, "pageup": 116,
    "pagedown": 121,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97,
    "f7": 98, "f8": 100, "f9": 101, "f10": 109, "f11": 103, "f12": 111,
}

_MODIFIER_FLAGS = {
    "cmd": 1 << 20,
    "command": 1 << 20,
    "meta": 1 << 20,
    "shift": 1 << 17,
    "alt": 1 << 19,
    "option": 1 << 19,
    "ctrl": 1 << 18,
    "control": 1 << 18,
}


def _quartz() -> Any:
    try:
        import Quartz  # type: ignore
    except ImportError as error:  # pragma: no cover
        raise BackendUnavailable(
            "La entrada nativa de macOS requiere pyobjc (Quartz)."
        ) from error
    return Quartz


def _post(event: Any, *, pid: int | None = None) -> None:
    quartz = _quartz()
    if pid is not None:
        # Envío dirigido a un proceso: no verificado; solo se usa si el
        # llamador lo habilita explícitamente.
        quartz.CGEventPostToPid(int(pid), event)
        return
    quartz.CGEventPost(quartz.kCGHIDEventTap, event)


def _check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    """Corta la inyección en curso antes del siguiente evento nativo."""
    if cancelled is not None and cancelled():
        raise TaskCancelled("Entrada cancelada por el usuario.")


def type_text(
    text: str,
    *,
    pid: int | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    if not isinstance(text, str) or not text:
        return
    quartz = _quartz()
    for character in text:
        _check_cancelled(cancelled)
        if character in {"\n", "\r"}:
            press_key("return", pid=pid, cancelled=cancelled)
            continue
        if character == "\t":
            press_key("tab", pid=pid, cancelled=cancelled)
            continue
        for down in (True, False):
            _check_cancelled(cancelled)
            event = quartz.CGEventCreateKeyboardEvent(None, 0, down)
            try:
                quartz.CGEventKeyboardSetUnicodeString(event, len(character), character)
            except Exception as error:
                raise ActionFailed(
                    "No se pudo preparar el evento Unicode de macOS."
                ) from error
            _post(event, pid=pid)
        time.sleep(0.002)
    _check_cancelled(cancelled)


def press_key(
    combo: str,
    *,
    pid: int | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    quartz = _quartz()
    parts = [part.strip().lower() for part in str(combo or "").split("+") if part.strip()]
    if not parts:
        raise ActionFailed("La combinación de teclas está vacía.")
    key = parts[-1]
    code = _KEYCODES.get(key)
    if code is None and len(key) == 1:
        code = _KEYCODES.get(key.casefold())
    if code is None:
        raise ActionFailed(f"Tecla no soportada en macOS: {key}")
    flags = 0
    for part in parts[:-1]:
        flag = _MODIFIER_FLAGS.get(part)
        if flag is None:
            raise ActionFailed(f"Modificador no soportado en macOS: {part}")
        flags |= flag
    _check_cancelled(cancelled)
    down = quartz.CGEventCreateKeyboardEvent(None, code, True)
    if flags:
        quartz.CGEventSetFlags(down, flags)
    _post(down, pid=pid)
    time.sleep(0.01)
    # El evento de liberación se envía siempre para no dejar modificadores
    # pulsados si la cancelación se produjo entre ambos eventos.
    up = quartz.CGEventCreateKeyboardEvent(None, code, False)
    if flags:
        quartz.CGEventSetFlags(up, flags)
    _post(up, pid=pid)
    time.sleep(0.01)
    _check_cancelled(cancelled)


def cursor_position() -> tuple[int, int]:
    quartz = _quartz()
    try:
        event = quartz.CGEventCreate(None)
        point = quartz.CGEventGetLocation(event)
        return (int(round(point.x)), int(round(point.y)))
    except Exception:
        return (0, 0)


def move_cursor(x: int, y: int) -> None:
    quartz = _quartz()
    point = quartz.CGPointMake(float(x), float(y))
    event = quartz.CGEventCreateMouseEvent(
        None, quartz.kCGEventMouseMoved, point, quartz.kCGMouseButtonLeft
    )
    _post(event)


def click(
    x: int,
    y: int,
    *,
    button: str = "left",
    double: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    _check_cancelled(cancelled)
    quartz = _quartz()
    point = quartz.CGPointMake(float(x), float(y))
    value = str(button or "left").casefold()
    if value in {"right", "secondary"}:
        down_type, up_type = quartz.kCGEventRightMouseDown, quartz.kCGEventRightMouseUp
        mouse_button = quartz.kCGMouseButtonRight
    elif value in {"middle", "wheel"}:
        down_type, up_type = quartz.kCGEventOtherMouseDown, quartz.kCGEventOtherMouseUp
        mouse_button = quartz.kCGMouseButtonCenter
    else:
        down_type, up_type = quartz.kCGEventLeftMouseDown, quartz.kCGEventLeftMouseUp
        mouse_button = quartz.kCGMouseButtonLeft
    move_cursor(x, y)
    time.sleep(0.02)
    clicks = 2 if double else 1
    for index in range(clicks):
        for event_type in (down_type, up_type):
            _check_cancelled(cancelled)
            event = quartz.CGEventCreateMouseEvent(
                None, event_type, point, mouse_button
            )
            if double:
                quartz.CGEventSetIntegerValueField(
                    event, quartz.kCGMouseEventClickState, index + 1
                )
            _post(event)
            time.sleep(0.02)
        if double:
            time.sleep(0.06)
    _check_cancelled(cancelled)


def scroll(
    x: int,
    y: int,
    *,
    direction: str,
    amount: int = 3,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    _check_cancelled(cancelled)
    quartz = _quartz()
    move_cursor(x, y)
    time.sleep(0.02)
    value = str(direction or "down").casefold()
    steps = max(1, min(20, int(amount)))
    vertical = 0
    horizontal = 0
    if value == "up":
        vertical = steps
    elif value == "down":
        vertical = -steps
    elif value == "left":
        horizontal = -steps
    else:
        horizontal = steps
    event = quartz.CGEventCreateScrollWheelEvent(
        None,
        quartz.kCGScrollEventUnitLine,
        2,
        vertical,
        horizontal,
    )
    _post(event)
    _check_cancelled(cancelled)


def drag(
    from_point: tuple[int, int],
    to_point: tuple[int, int],
    *,
    duration: float = 0.4,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    _check_cancelled(cancelled)
    quartz = _quartz()
    start = quartz.CGPointMake(float(from_point[0]), float(from_point[1]))
    move_cursor(*from_point)
    time.sleep(0.05)
    down = quartz.CGEventCreateMouseEvent(
        None, quartz.kCGEventLeftMouseDown, start, quartz.kCGMouseButtonLeft
    )
    _post(down)
    steps = max(4, min(60, int(duration / 0.02)))
    try:
        for index in range(1, steps + 1):
            _check_cancelled(cancelled)
            ratio = index / steps
            x = from_point[0] + (to_point[0] - from_point[0]) * ratio
            y = from_point[1] + (to_point[1] - from_point[1]) * ratio
            point = quartz.CGPointMake(float(x), float(y))
            move = quartz.CGEventCreateMouseEvent(
                None,
                quartz.kCGEventLeftMouseDragged,
                point,
                quartz.kCGMouseButtonLeft,
            )
            _post(move)
            time.sleep(max(0.005, duration / steps))
    finally:
        end = quartz.CGPointMake(float(to_point[0]), float(to_point[1]))
        up = quartz.CGEventCreateMouseEvent(
            None, quartz.kCGEventLeftMouseUp, end, quartz.kCGMouseButtonLeft
        )
        _post(up)
    _check_cancelled(cancelled)
