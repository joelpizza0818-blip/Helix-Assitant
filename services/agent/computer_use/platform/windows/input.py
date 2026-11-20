"""Entrada nativa en Windows mediante ``SendInput`` (ctypes).

No se usa PyAutoGUI como núcleo. Este módulo es el respaldo autorizado cuando
la accesibilidad no expone el control. Cada función es bloqueante y debe
llamarse fuera del bucle de eventos del agente.
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from typing import Callable

from ...errors import ActionFailed, TaskCancelled

ULONG_PTR = ctypes.c_size_t

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
WHEEL_DELTA = 120

_VK = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "printscreen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "meta": 0x5B,
    "super": 0x5B,
    "apps": 0x5D,
    "numlock": 0x90,
    "scrolllock": 0x91,
}
for _index in range(1, 25):
    _VK[f"f{_index}"] = 0x6F + _index


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [
        ("ki", _KEYBDINPUT),
        ("mi", _MOUSEINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("union",)
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUTUNION)]


def _user32() -> ctypes.WinDLL:  # type: ignore[name-defined]
    return ctypes.windll.user32  # type: ignore[attr-defined]


def _send(inputs: list[_INPUT]) -> None:
    if not inputs:
        return
    array = (_INPUT * len(inputs))(*inputs)
    sent = _user32().SendInput(len(inputs), array, ctypes.sizeof(_INPUT))
    if int(sent) != len(inputs):
        raise ActionFailed(
            "SendInput no pudo inyectar la entrada; otra aplicación puede "
            "estar bloqueando la entrada sintética."
        )


def _check_cancelled(cancelled: Callable[[], bool] | None) -> None:
    """Corta la inyección en curso antes del siguiente evento nativo."""
    if cancelled is not None and cancelled():
        raise TaskCancelled("Entrada cancelada por el usuario.")


def _key_input(vk: int, *, up: bool, unicode_scan: int | None = None) -> _INPUT:
    flags = KEYEVENTF_KEYUP if up else 0
    if unicode_scan is not None:
        flags |= KEYEVENTF_UNICODE
        return _INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUTUNION(
                ki=_KEYBDINPUT(
                    wVk=0,
                    wScan=int(unicode_scan),
                    dwFlags=flags,
                    time=0,
                    dwExtraInfo=0,
                )
            ),
        )
    return _INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUTUNION(
            ki=_KEYBDINPUT(
                wVk=int(vk),
                wScan=0,
                dwFlags=flags,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )


def _mouse_input(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> _INPUT:
    return _INPUT(
        type=INPUT_MOUSE,
        union=_INPUTUNION(
            mi=_MOUSEINPUT(
                dx=int(dx),
                dy=int(dy),
                mouseData=int(data),
                dwFlags=int(flags),
                time=0,
                dwExtraInfo=0,
            )
        ),
    )


def type_text(
    text: str,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    """Escribe texto Unicode carácter a carácter, respetando la cancelación."""
    if not isinstance(text, str) or not text:
        return
    for character in text:
        _check_cancelled(cancelled)
        if character == "\n":
            _send([_key_input(_VK["enter"], up=False), _key_input(_VK["enter"], up=True)])
            continue
        if character == "\t":
            _send([_key_input(_VK["tab"], up=False), _key_input(_VK["tab"], up=True)])
            continue
        for unit in _utf16_units(character):
            _check_cancelled(cancelled)
            _send(
                [
                    _key_input(0, up=False, unicode_scan=unit),
                    _key_input(0, up=True, unicode_scan=unit),
                ]
            )
        time.sleep(0.001)
    _check_cancelled(cancelled)


def _utf16_units(character: str) -> list[int]:
    encoded = character.encode("utf-16-le", "surrogatepass")
    return [int.from_bytes(encoded[index : index + 2], "little") for index in range(0, len(encoded), 2)]


def press_key(
    combo: str,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    """Pulsa una tecla o combinación, por ejemplo ``ctrl+shift+s``."""
    keys = [part.strip().lower() for part in str(combo or "").split("+") if part.strip()]
    if not keys:
        raise ActionFailed("La combinación de teclas está vacía.")
    virtual_keys = [_virtual_key(key) for key in keys]
    try:
        for vk in virtual_keys:
            _check_cancelled(cancelled)
            _send([_key_input(vk, up=False)])
            time.sleep(0.01)
    finally:
        # Las teclas pulsadas se liberan aunque la cancelación haya cortado la
        # combinación para no dejar modificadores pegados.
        for vk in reversed(virtual_keys):
            _send([_key_input(vk, up=True)])
            time.sleep(0.01)
    _check_cancelled(cancelled)


def _virtual_key(key: str) -> int:
    if key in _VK:
        return _VK[key]
    if len(key) == 1:
        upper = key.upper()
        if "A" <= upper <= "Z" or "0" <= upper <= "9":
            return ord(upper)
    raise ActionFailed(f"Tecla no soportada: {key}")


def cursor_position() -> tuple[int, int]:
    point = wintypes.POINT()
    _user32().GetCursorPos(ctypes.byref(point))
    return (int(point.x), int(point.y))


def move_cursor(x: int, y: int) -> None:
    _send([_mouse_input(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, *_normalized(x, y))])


def _normalized(x: int, y: int) -> tuple[int, int]:
    user32 = _user32()
    left = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
    top = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
    width = max(1, int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)))
    height = max(1, int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)))
    nx = int(round((int(x) - left) * 65535 / max(1, width - 1)))
    ny = int(round((int(y) - top) * 65535 / max(1, height - 1)))
    return (max(0, min(65535, nx)), max(0, min(65535, ny)))


def click(
    x: int,
    y: int,
    *,
    button: str = "left",
    double: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    _check_cancelled(cancelled)
    down, up = _button_flags(button)
    move_cursor(x, y)
    time.sleep(0.02)
    presses = 2 if double else 1
    for _ in range(presses):
        _check_cancelled(cancelled)
        _send([_mouse_input(down)])
        time.sleep(0.02)
        _send([_mouse_input(up)])
        if presses > 1:
            time.sleep(0.06)
    _check_cancelled(cancelled)


def _button_flags(button: str) -> tuple[int, int]:
    value = str(button or "left").casefold()
    if value in {"right", "secondary"}:
        return MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
    if value in {"middle", "wheel"}:
        return MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
    return MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP


def scroll(
    x: int,
    y: int,
    *,
    direction: str,
    amount: int = 3,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    _check_cancelled(cancelled)
    move_cursor(x, y)
    time.sleep(0.02)
    steps = max(1, min(20, int(amount)))
    value = str(direction or "down").casefold()
    if value in {"up", "down"}:
        delta = WHEEL_DELTA * steps * (-1 if value == "down" else 1)
        _send([_mouse_input(MOUSEEVENTF_WHEEL, data=delta)])
    else:
        delta = WHEEL_DELTA * steps * (-1 if value == "left" else 1)
        _send([_mouse_input(MOUSEEVENTF_HWHEEL, data=delta)])
    _check_cancelled(cancelled)


def drag(
    from_point: tuple[int, int],
    to_point: tuple[int, int],
    *,
    duration: float = 0.4,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    _check_cancelled(cancelled)
    move_cursor(*from_point)
    time.sleep(0.05)
    _send([_mouse_input(MOUSEEVENTF_LEFTDOWN)])
    steps = max(4, min(60, int(duration / 0.02)))
    try:
        for index in range(1, steps + 1):
            _check_cancelled(cancelled)
            ratio = index / steps
            x = int(round(from_point[0] + (to_point[0] - from_point[0]) * ratio))
            y = int(round(from_point[1] + (to_point[1] - from_point[1]) * ratio))
            move_cursor(x, y)
            time.sleep(max(0.005, duration / steps))
    finally:
        # El botón se suelta incluso si la cancelación interrumpe el arrastre.
        _send([_mouse_input(MOUSEEVENTF_LEFTUP)])
    _check_cancelled(cancelled)
