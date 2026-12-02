"""Adaptador nativo de Windows para el Computer Use Runtime.

Entrada física con ``SendInput``, observación del cursor real, ventanas,
monitores y un hook global de teclado para ``Esc``. Todo lo que se pulsa se
registra para poder soltarlo en un ``finally`` o ante una cancelación, incluso
si la aplicación objetivo dejó de responder.
"""

from __future__ import annotations

import atexit
import ctypes
import hashlib
import threading
import time
from ctypes import wintypes
from typing import Callable

from .geometry import CoordinateMapper, Display, Rect, WindowBounds

ULONG_PTR = ctypes.c_size_t
# Python 3.14 eliminó ``LRESULT`` de ``ctypes.wintypes`` en algunas builds.
# En Windows x64 equivale a un puntero con signo; conservamos el alias para
# que el prototipo del hook no trunque el valor devuelto por el callback.
LRESULT = getattr(wintypes, "LRESULT", ctypes.c_ssize_t)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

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

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_QUIT = 0x0012
HC_ACTION = 0
VK_ESCAPE = 0x1B
CF_UNICODETEXT = 13
LLMHF_INJECTED = 0x00000001
LLMHF_LOWER_IL_INJECTED = 0x00000002

# Cursors que Windows dibuja por encima de cualquier ventana. Para que solo se
# vea el cursor naranja del overlay hay que sustituirlos temporalmente por un
# cursor transparente y restaurarlos al cerrar la sesión.
SYSTEM_CURSOR_IDS = (
    32512,  # OCR_NORMAL
    32513,  # OCR_IBEAM
    32514,  # OCR_WAIT
    32515,  # OCR_CROSS
    32516,  # OCR_UP
    32640,  # OCR_SIZE
    32641,  # OCR_ICON
    32642,  # OCR_SIZENWSE
    32643,  # OCR_SIZENESW
    32644,  # OCR_SIZEWE
    32645,  # OCR_SIZENS
    32646,  # OCR_SIZEALL
    32648,  # OCR_NO
    32649,  # OCR_HAND
    32650,  # OCR_APPSTARTING
    32651,  # OCR_HELP
)
SPI_SETCURSORS = 0x0057
SPIF_SENDCHANGE = 0x0002
_CURSOR_MASK_BYTES = 32 * 32 // 8

_cursor_lock = threading.RLock()
_cursor_hidden = False

_VK: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "esc": VK_ESCAPE,
    "escape": VK_ESCAPE,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "meta": 0x5B,
    "apps": 0x5D,
}
for _i in range(1, 25):
    _VK[f"f{_i}"] = 0x6F + _i


class NativeInputError(RuntimeError):
    """Fallo al inyectar o liberar entrada nativa."""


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
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("union",)
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUTUNION)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", _POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


# ctypes exposes WINFUNCTYPE only on Windows; other platforms import this
# adapter for tests but never call its Win32 methods.
_WINFUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
HOOKPROC = _WINFUNCTYPE(
    LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
)


_USER32_CONFIGURED = False
_DPI_AWARE = False

# Ventanas propias del overlay: nunca deben confundirse con una ventana objetivo.
_OVERLAY_TITLE_PREFIXES = (
    "helix computer use overlay",
    "helix computer use controls",
)


def _ensure_dpi_awareness() -> None:
    """Fija la conciencia DPI antes de leer monitores o cursor.

    Sin esto, ``GetCursorPos``/``GetMonitorInfo`` devuelven coordenadas
    virtualizadas mientras ``mss`` captura píxeles físicos: el runtime mezcla
    ambos sistemas y los clics caen desplazados.
    """

    global _DPI_AWARE
    if _DPI_AWARE or not hasattr(ctypes, "windll"):
        return
    _DPI_AWARE = True
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_DPI_AWARE
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _user32() -> ctypes.WinDLL:  # type: ignore[name-defined]
    """Devuelve user32 con prototipos de 64 bits configurados una sola vez."""

    global _USER32_CONFIGURED
    if not hasattr(ctypes, "windll"):
        raise NativeInputError("El adaptador nativo solo está disponible en Windows.")
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    if not _USER32_CONFIGURED:
        # Sin estos prototipos ctypes trunca HHOOK/HWND/LRESULT a 32 bits en
        # Windows x64 y la cancelación no puede desinstalar el hook.
        user32.SendInput.argtypes = [
            wintypes.UINT,
            ctypes.POINTER(_INPUT),
            ctypes.c_int,
        ]
        user32.SendInput.restype = wintypes.UINT
        user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.PostMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.PostMessageW.restype = wintypes.BOOL
        user32.SetWindowsHookExW.argtypes = [
            ctypes.c_int,
            HOOKPROC,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        user32.CallNextHookEx.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.CallNextHookEx.restype = LRESULT
        user32.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.GetMessageW.restype = ctypes.c_int
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.PostThreadMessageW.argtypes = [
            wintypes.DWORD,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.PostThreadMessageW.restype = wintypes.BOOL
        _USER32_CONFIGURED = True
    return user32


def _blank_cursor() -> int:
    """Crea un cursor 32x32 completamente transparente."""

    user32 = _user32()
    user32.CreateCursor.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    user32.CreateCursor.restype = wintypes.HANDLE
    # AND=1 conserva el fondo; XOR=0 no pinta nada: el resultado es invisible.
    and_plane = (ctypes.c_ubyte * _CURSOR_MASK_BYTES)(*([0xFF] * _CURSOR_MASK_BYTES))
    xor_plane = (ctypes.c_ubyte * _CURSOR_MASK_BYTES)(*([0x00] * _CURSOR_MASK_BYTES))
    return int(
        user32.CreateCursor(
            None,
            0,
            0,
            32,
            32,
            ctypes.byref(and_plane),
            ctypes.byref(xor_plane),
        )
        or 0
    )


def hide_system_cursor() -> bool:
    """Sustituye todos los cursores del sistema por uno transparente.

    ``SetSystemCursor`` consume el handle, por lo que se crea uno nuevo para
    cada identificador. La operación es global y reversible con
    :func:`restore_system_cursor`; el runtime la llama solo mientras la sesión
    de Computer Use está activa.
    """

    global _cursor_hidden
    if not hasattr(ctypes, "windll"):
        return False
    with _cursor_lock:
        if _cursor_hidden:
            return True
        user32 = _user32()
        user32.SetSystemCursor.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        user32.SetSystemCursor.restype = wintypes.BOOL
        replaced = 0
        try:
            for cursor_id in SYSTEM_CURSOR_IDS:
                handle = _blank_cursor()
                if not handle:
                    break
                if user32.SetSystemCursor(handle, cursor_id):
                    replaced += 1
                # SetSystemCursor destruye el handle incluso si falla.
        except Exception:
            replaced = 0
        if replaced == 0:
            restore_system_cursor()
            return False
        _cursor_hidden = True
        _mouse_lock.start()
        return True


def restore_system_cursor() -> bool:
    """Recarga los cursores originales definidos por Windows."""

    global _cursor_hidden
    if not hasattr(ctypes, "windll"):
        return False
    with _cursor_lock:
        _mouse_lock.stop()
        if not _cursor_hidden:
            return True
        try:
            user32 = _user32()
            user32.SystemParametersInfoW.argtypes = [
                wintypes.UINT,
                wintypes.UINT,
                ctypes.c_void_p,
                wintypes.UINT,
            ]
            user32.SystemParametersInfoW.restype = wintypes.BOOL
            ok = bool(
                user32.SystemParametersInfoW(
                    SPI_SETCURSORS,
                    0,
                    None,
                    SPIF_SENDCHANGE,
                )
            )
        except Exception:
            ok = False
        _cursor_hidden = False
        return ok


def system_cursor_hidden() -> bool:
    return _cursor_hidden


atexit.register(restore_system_cursor)


def _key_input(vk: int, *, up: bool, unicode_unit: int | None = None) -> _INPUT:
    flags = KEYEVENTF_KEYUP if up else 0
    if unicode_unit is not None:
        flags |= KEYEVENTF_UNICODE
        return _INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUTUNION(
                ki=_KEYBDINPUT(0, int(unicode_unit), flags, 0, 0)
            ),
        )
    return _INPUT(
        type=INPUT_KEYBOARD,
        union=_INPUTUNION(ki=_KEYBDINPUT(int(vk), 0, flags, 0, 0)),
    )


def _mouse_input(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> _INPUT:
    return _INPUT(
        type=INPUT_MOUSE,
        union=_INPUTUNION(mi=_MOUSEINPUT(int(dx), int(dy), int(data), int(flags), 0, 0)),
    )


def _send(inputs: list[_INPUT]) -> None:
    if not inputs:
        return
    array = (_INPUT * len(inputs))(*inputs)
    sent = int(_user32().SendInput(len(inputs), array, ctypes.sizeof(_INPUT)))
    if sent != len(inputs):
        raise NativeInputError(
            "SendInput rechazó la entrada; otra aplicación puede estar "
            "bloqueando la inyección sintética."
        )


def _virtual_key(key: str) -> int:
    name = str(key or "").strip().casefold()
    if name in _VK:
        return _VK[name]
    if len(name) == 1:
        upper = name.upper()
        if ("A" <= upper <= "Z") or ("0" <= upper <= "9"):
            return ord(upper)
    raise NativeInputError(f"Tecla no soportada: {name[:40]}")


class NativeInput:
    """Fachada de entrada física con registro de teclas y botones pulsados."""

    def __init__(self, *, sleep: Callable[[float], None] = time.sleep) -> None:
        _ensure_dpi_awareness()
        self._sleep = sleep
        self._lock = threading.RLock()
        self._pressed_keys: set[int] = set()
        self._pressed_buttons: set[int] = set()

    # --- cursor del sistema --------------------------------------------
    def hide_system_cursor(self) -> bool:
        return hide_system_cursor()

    def restore_system_cursor(self) -> bool:
        return restore_system_cursor()

    def system_cursor_hidden(self) -> bool:
        return system_cursor_hidden()

    # ---_cursor---------------------------------------------------------
    def cursor_position(self) -> tuple[int, int]:
        point = _POINT()
        if not _user32().GetCursorPos(ctypes.byref(point)):
            raise NativeInputError("No se pudo leer la posición física del cursor.")
        return (int(point.x), int(point.y))

    def clipboard_digest(self) -> str:
        """Huella del portapapeles de texto, sin devolver ni registrar su contenido."""

        user32 = _user32()
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = wintypes.HANDLE
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = wintypes.BOOL
        kernel32 = ctypes.windll.kernel32
        kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
        if not user32.OpenClipboard(None):
            return ""
        handle = None
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                return ""
            try:
                text = ctypes.cast(ctypes.c_void_p(pointer), ctypes.c_wchar_p).value or ""
                return hashlib.sha256(text.encode("utf-8")).hexdigest()
            finally:
                kernel32.GlobalUnlock(handle)
        except Exception:
            return ""
        finally:
            user32.CloseClipboard()

    def move_cursor(self, x: int, y: int) -> tuple[int, int]:
        """Mueve el cursor físico usando coordenadas absolutas del escritorio virtual."""

        user32 = _user32()
        left = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        top = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        width = max(1, int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)))
        height = max(1, int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)))
        nx = int(round((int(x) - left) * 65535 / max(1, width - 1)))
        ny = int(round((int(y) - top) * 65535 / max(1, height - 1)))
        nx = max(0, min(65535, nx))
        ny = max(0, min(65535, ny))
        _send(
            [
                _mouse_input(
                    MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                    nx,
                    ny,
                )
            ]
        )
        actual = self.cursor_position()
        tolerance = 3
        if abs(actual[0] - int(x)) > tolerance or abs(actual[1] - int(y)) > tolerance:
            raise NativeInputError(
                f"El cursor terminó en {actual}, fuera del objetivo ({x},{y})."
            )
        return actual

    # --- botones -------------------------------------------------------
    def _button_down(self, button: str) -> int:
        name = str(button or "left").casefold()
        if name in {"right", "secondary"}:
            flag = MOUSEEVENTF_RIGHTDOWN
        elif name in {"middle", "wheel"}:
            flag = MOUSEEVENTF_MIDDLEDOWN
        else:
            flag = MOUSEEVENTF_LEFTDOWN
        with self._lock:
            self._pressed_buttons.add(flag)
        _send([_mouse_input(flag)])
        return flag

    def _button_up(self, button: str) -> int:
        name = str(button or "left").casefold()
        if name in {"right", "secondary"}:
            flag = MOUSEEVENTF_RIGHTUP
        elif name in {"middle", "wheel"}:
            flag = MOUSEEVENTF_MIDDLEUP
        else:
            flag = MOUSEEVENTF_LEFTUP
        with self._lock:
            self._pressed_buttons.discard(flag)
        _send([_mouse_input(flag)])
        return flag

    def click(
        self,
        x: int,
        y: int,
        *,
        button: str = "left",
        double: bool = False,
        cancelled: Callable[[], bool] | None = None,
    ) -> tuple[int, int]:
        self.move_cursor(x, y)
        self._sleep(0.02)
        for index in range(2 if double else 1):
            if cancelled and cancelled():
                raise NativeInputError("Clic cancelado antes de pulsar.")
            self._button_down(button)
            self._sleep(0.02)
            self._button_up(button)
            if index == 0 and double:
                self._sleep(0.06)
        return self.cursor_position()

    def scroll(
        self,
        x: int,
        y: int,
        *,
        direction: str,
        amount: int = 1,
        cancelled: Callable[[], bool] | None = None,
    ) -> tuple[int, int]:
        self.move_cursor(x, y)
        self._sleep(0.02)
        if cancelled and cancelled():
            raise NativeInputError("Scroll cancelado antes de enviarlo.")
        steps = max(1, min(12, int(amount)))
        value = str(direction or "down").casefold()
        if value in {"up", "down"}:
            delta = WHEEL_DELTA * steps * (-1 if value == "down" else 1)
            flag = MOUSEEVENTF_WHEEL
        elif value in {"left", "right"}:
            delta = WHEEL_DELTA * steps * (-1 if value == "left" else 1)
            flag = MOUSEEVENTF_HWHEEL
        else:
            raise NativeInputError(f"Dirección de scroll no soportada: {value}")
        _send([_mouse_input(flag, data=delta & 0xFFFFFFFF)])
        # La rueda se entrega al hilo de UI de forma asíncrona: sin este
        # asentamiento la captura posterior puede ver la imagen anterior.
        self._sleep(0.3)
        return self.cursor_position()

    def drag(
        self,
        start: tuple[int, int],
        end: tuple[int, int],
        *,
        duration: float = 0.4,
        cancelled: Callable[[], bool] | None = None,
    ) -> tuple[int, int]:
        self.move_cursor(*start)
        self._sleep(0.04)
        self._button_down("left")
        steps = max(4, min(40, int(max(0.12, duration) / 0.02)))
        try:
            for index in range(1, steps + 1):
                if cancelled and cancelled():
                    raise NativeInputError("Arrastre cancelado.")
                ratio = index / steps
                x = int(round(start[0] + (end[0] - start[0]) * ratio))
                y = int(round(start[1] + (end[1] - start[1]) * ratio))
                self.move_cursor(x, y)
                self._sleep(max(0.005, duration / steps))
        finally:
            self._button_up("left")
        return self.cursor_position()

    # --- teclado -------------------------------------------------------
    def press_key(
        self,
        combo: str,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> None:
        parts = [part.strip().casefold() for part in str(combo or "").split("+") if part.strip()]
        if not parts:
            raise NativeInputError("La combinación de teclas está vacía.")
        keys = [_virtual_key(part) for part in parts]
        with self._lock:
            self._pressed_keys.update(keys)
        try:
            for vk in keys:
                if cancelled and cancelled():
                    raise NativeInputError("Combinación cancelada antes de completarse.")
                _send([_key_input(vk, up=False)])
                self._sleep(0.01)
        finally:
            # Se liberan en orden inverso aunque haya cancelación o excepción.
            for vk in reversed(keys):
                try:
                    _send([_key_input(vk, up=True)])
                finally:
                    with self._lock:
                        self._pressed_keys.discard(vk)
                self._sleep(0.005)
        if cancelled and cancelled():
            raise NativeInputError("Combinación cancelada.")

    def release_all_modifiers(self) -> int:
        """Envía key-up de Shift/Ctrl/Alt/Win aunque el estado interno esté limpio.

        ``VK_APPS`` (0x5D) no se libera aquí: Windows/Chrome interpretan un
        key-up sintético de la tecla de menú sin keydown previo como apertura
        del menú contextual, que tapa la página objetivo durante la sesión.
        """

        released = 0
        for vk in (0x10, 0x11, 0x12, 0x5B):
            try:
                _send([_key_input(vk, up=True)])
                released += 1
            except Exception:
                continue
            with self._lock:
                self._pressed_keys.discard(vk)
        return released

    def type_text(
        self,
        text: str,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> int:
        chars = 0
        for character in str(text or ""):
            if cancelled and cancelled():
                raise NativeInputError("Escritura cancelada.")
            if character == "\n":
                self.press_key("enter", cancelled=cancelled)
            elif character == "\t":
                self.press_key("tab", cancelled=cancelled)
            else:
                encoded = character.encode("utf-16-le", "surrogatepass")
                for index in range(0, len(encoded), 2):
                    unit = int.from_bytes(encoded[index : index + 2], "little")
                    _send([_key_input(0, up=False, unicode_unit=unit)])
                    _send([_key_input(0, up=True, unicode_unit=unit)])
            chars += 1
            self._sleep(0.001)
        return chars

    def force_release(self) -> dict[str, int]:
        """Suelta todo lo registrado; se llama al cancelar o cerrar la sesión."""

        released_keys = 0
        released_buttons = 0
        with self._lock:
            keys = sorted(self._pressed_keys)
            buttons = sorted(self._pressed_buttons)
            self._pressed_keys.clear()
            self._pressed_buttons.clear()
        for vk in keys:
            try:
                _send([_key_input(vk, up=True)])
                released_keys += 1
            except Exception:
                continue
        for flag in buttons:
            try:
                _send([_mouse_input(_UP_FLAGS.get(flag, MOUSEEVENTF_LEFTUP))])
                released_buttons += 1
            except Exception:
                continue
        return {"keys": released_keys, "buttons": released_buttons}

    # --- ventanas y monitores -----------------------------------------
    def active_window(self) -> WindowBounds | None:
        try:
            import win32gui
            import win32process
        except ImportError:
            return None
        hwnd = int(_user32().GetForegroundWindow() or 0)
        if hwnd <= 0:
            return None
        try:
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            title = str(win32gui.GetWindowText(hwnd) or "")
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            process = ""
            try:
                import psutil

                process = str(psutil.Process(pid).name() or "")
            except Exception:
                pass
            return WindowBounds(
                window_id=f"win:{hwnd}",
                hwnd=hwnd,
                title=title[:200],
                process=process[:120],
                bounds=Rect(left, top, right - left, bottom - top),
                is_foreground=True,
                is_minimized=bool(win32gui.IsIconic(hwnd)),
                is_visible=bool(win32gui.IsWindowVisible(hwnd)),
            )
        except Exception:
            return None

    def list_windows(self, limit: int = 40) -> list[WindowBounds]:
        try:
            import win32gui
            import win32process
        except ImportError:
            return []
        result: list[WindowBounds] = []
        process_names: dict[int, str] = {}

        def visit(hwnd: int, _: object) -> None:
            if len(result) >= max(1, limit):
                return
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = str(win32gui.GetWindowText(hwnd) or "").strip()
            folded = title.casefold()
            if not title or any(
                folded.startswith(prefix) for prefix in _OVERLAY_TITLE_PREFIXES
            ):
                return
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid not in process_names:
                process_name = ""
                try:
                    import psutil

                    process_name = str(psutil.Process(pid).name() or "")
                except Exception:
                    pass
                process_names[pid] = process_name[:120]
            result.append(
                WindowBounds(
                    window_id=f"win:{hwnd}",
                    hwnd=int(hwnd),
                    title=title[:200],
                    process=process_names[pid],
                    bounds=Rect(left, top, right - left, bottom - top),
                    is_foreground=bool(hwnd == _user32().GetForegroundWindow()),
                    is_minimized=bool(win32gui.IsIconic(hwnd)),
                )
            )

        try:
            win32gui.EnumWindows(visit, None)
        except Exception:
            return []
        return result

    def focus_window(self, hwnd: int) -> bool:
        try:
            user32 = _user32()
            if not user32.IsWindow(wintypes.HWND(hwnd)):
                return False
            if user32.IsIconic(wintypes.HWND(hwnd)):
                user32.ShowWindow(wintypes.HWND(hwnd), 9)  # SW_RESTORE
            user32.SetForegroundWindow(wintypes.HWND(hwnd))
            self._sleep(0.12)
            return int(_user32().GetForegroundWindow() or 0) == int(hwnd)
        except Exception:
            return False

    def show_window(self, hwnd: int, command: str) -> bool:
        commands = {"minimize": 6, "restore": 9, "maximize": 3}
        code = commands.get(str(command or "").casefold())
        if code is None:
            raise NativeInputError(f"Acción de ventana no soportada: {command}")
        try:
            _user32().ShowWindow(wintypes.HWND(int(hwnd)), code)
            # El cambio de estado de la ventana se refleja en GetWindowRect de
            # forma asíncrona; esperar evita verificar el bounds anterior.
            self._sleep(0.25)
            return True
        except Exception:
            return False

    def close_window(self, hwnd: int) -> bool:
        try:
            _user32().PostMessageW(wintypes.HWND(int(hwnd)), 0x0010, 0, 0)  # WM_CLOSE
            self._sleep(0.1)
            return True
        except Exception:
            return False

    def monitors(self) -> list[Display]:
        try:
            import win32api
        except ImportError:
            primary = Display("display-0", Rect(0, 0, 0, 0), Rect(0, 0, 0, 0), 1.0, True)
            return [primary]
        result: list[Display] = []
        for index, handle in enumerate(win32api.EnumDisplayMonitors()):
            try:
                info = win32api.GetMonitorInfo(handle[0])
                box = info["Monitor"]
                work = info.get("Work") or box
                flags = int(info.get("Flags", 0))
                result.append(
                    Display(
                        id=f"display-{index}",
                        bounds=Rect(box[0], box[1], box[2] - box[0], box[3] - box[1]),
                        work_area=Rect(work[0], work[1], work[2] - work[0], work[3] - work[1]),
                        scale=_dpi_scale(handle[0]),
                        is_primary=bool(flags & 1),
                        name=str(info.get("Device", f"Monitor {index}")),
                    )
                )
            except Exception:
                continue
        if not result:
            result.append(Display("display-0", Rect(0, 0, 0, 0), Rect(0, 0, 0, 0), 1.0, True))
        return result


_UP_FLAGS = {
    MOUSEEVENTF_LEFTDOWN: MOUSEEVENTF_LEFTUP,
    MOUSEEVENTF_RIGHTDOWN: MOUSEEVENTF_RIGHTUP,
    MOUSEEVENTF_MIDDLEDOWN: MOUSEEVENTF_MIDDLEUP,
}


def _dpi_scale(monitor_handle: object) -> float:
    """Escala real del monitor usando GetDpiForMonitor con respaldo a 96 PPP."""

    try:
        dll = ctypes.windll.shcore  # type: ignore[attr-defined]
        dpi_x = ctypes.c_uint()
        dpi_y = ctypes.c_uint()
        result = dll.GetDpiForMonitor(
            int(monitor_handle), 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)
        )
        if int(result) == 0 and dpi_x.value > 0:
            return round(float(dpi_x.value) / 96.0, 4)
    except Exception:
        pass
    try:
        dpi = int(_user32().GetDpiForSystem())
        if dpi > 0:
            return round(dpi / 96.0, 4)
    except Exception:
        pass
    return 1.0


class EscHook:
    """Hook global de teclado que reporta ``Esc`` sin consumir otros eventos."""

    def __init__(self, on_escape: Callable[[], None]) -> None:
        self._on_escape = on_escape
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._hook_handle: object | None = None
        self._lock = threading.RLock()
        self._running = False
        self._callback = HOOKPROC(self._low_level_keyboard)

    def start(self) -> bool:
        with self._lock:
            if self._running:
                return True
            self._running = True
            self._thread = threading.Thread(
                target=self._loop, name="helix-computer-use-esc", daemon=True
            )
            self._thread.start()
            deadline = time.monotonic() + 2.0
            while self._thread_id is None and time.monotonic() < deadline:
                time.sleep(0.01)
            return self._hook_handle is not None

    def stop(self) -> None:
        with self._lock:
            was_running = self._running
            self._running = False
            thread_id = self._thread_id
            hook = self._hook_handle
            thread = self._thread
        if hook is not None:
            try:
                _user32().UnhookWindowsHookEx(hook)
            except Exception:
                pass
        if thread_id is not None:
            try:
                _user32().PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if (
            was_running
            and thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=1.0)
        with self._lock:
            self._thread = None
            self._thread_id = None
            self._hook_handle = None

    def _loop(self) -> None:
        try:
            with self._lock:
                self._thread_id = int(threading.get_ident())
            user32 = _user32()
            hook = user32.SetWindowsHookExW(
                WH_KEYBOARD_LL,
                self._callback,
                None,
                0,
            )
            if not hook:
                with self._lock:
                    self._running = False
                return
            with self._lock:
                self._hook_handle = hook
            msg = wintypes.MSG()
            while self._running:
                result = int(user32.GetMessageW(ctypes.byref(msg), 0, 0, 0))
                if result <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            with self._lock:
                self._running = False
        finally:
            with self._lock:
                hook = self._hook_handle
                self._hook_handle = None
            if hook:
                try:
                    _user32().UnhookWindowsHookEx(hook)
                except Exception:
                    pass

    def _low_level_keyboard(
        self, code: int, wparam: wintypes.WPARAM, lparam: wintypes.LPARAM
    ) -> int:
        try:
            if code == HC_ACTION and int(wparam) in {0x0100, 0x0104}:  # keydown / syskeydown
                data = ctypes.cast(lparam, ctypes.POINTER(_KBDLLHOOKSTRUCT)).contents
                if data.vkCode == VK_ESCAPE:
                    self._on_escape()
        except Exception:
            pass
        try:
            return int(_user32().CallNextHookEx(None, code, wparam, lparam))
        except Exception:
            return 0


def point_in_display(point: tuple[int, int], displays: list[Display]) -> Display | None:
    return CoordinateMapper.display_for_point(displays, point)


class PhysicalMouseLock:
    """Inmoviliza el mouse físico con WH_MOUSE_LL dejando pasar SendInput."""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._hook_handle: object | None = None
        self._lock = threading.RLock()
        self._running = False
        self._callback = HOOKPROC(self._low_level_mouse)

    @property
    def active(self) -> bool:
        with self._lock:
            return bool(self._running and self._hook_handle is not None)

    def start(self) -> bool:
        if not hasattr(ctypes, "windll"):
            return False
        with self._lock:
            if self._running:
                return True
            self._running = True
            self._thread = threading.Thread(
                target=self._loop, name="helix-computer-use-mouselock", daemon=True
            )
            self._thread.start()
            deadline = time.monotonic() + 2.0
            while self._thread_id is None and time.monotonic() < deadline:
                time.sleep(0.01)
            return self._hook_handle is not None

    def stop(self) -> None:
        with self._lock:
            was_running = self._running
            self._running = False
            thread_id = self._thread_id
            hook = self._hook_handle
            thread = self._thread
        if hook is not None:
            try:
                _user32().UnhookWindowsHookEx(hook)
            except Exception:
                pass
        if thread_id is not None:
            try:
                _user32().PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if (
            was_running
            and thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=1.0)
        with self._lock:
            self._thread = None
            self._thread_id = None
            self._hook_handle = None

    def _loop(self) -> None:
        try:
            with self._lock:
                self._thread_id = int(threading.get_ident())
            user32 = _user32()
            hook = user32.SetWindowsHookExW(
                WH_MOUSE_LL,
                self._callback,
                None,
                0,
            )
            if not hook:
                with self._lock:
                    self._running = False
                return
            with self._lock:
                self._hook_handle = hook
            msg = wintypes.MSG()
            while self._running:
                result = int(user32.GetMessageW(ctypes.byref(msg), 0, 0, 0))
                if result <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            with self._lock:
                self._running = False
        finally:
            with self._lock:
                hook = self._hook_handle
                self._hook_handle = None
            if hook:
                try:
                    _user32().UnhookWindowsHookEx(hook)
                except Exception:
                    pass

    def _low_level_mouse(
        self, code: int, wparam: wintypes.WPARAM, lparam: wintypes.LPARAM
    ) -> int:
        if code == HC_ACTION:
            try:
                data = ctypes.cast(lparam, ctypes.POINTER(_MSLLHOOKSTRUCT)).contents
                if (data.flags & (LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED)) == 0:
                    # Evento físico del mouse del usuario: inmovilizar sin bloquear SendInput.
                    return 1
            except Exception:
                pass
        try:
            return int(_user32().CallNextHookEx(None, code, wparam, lparam))
        except Exception:
            return 0


_mouse_lock = PhysicalMouseLock()


def lock_physical_mouse() -> bool:
    return _mouse_lock.start()


def unlock_physical_mouse() -> None:
    _mouse_lock.stop()


def physical_mouse_locked() -> bool:
    return _mouse_lock.active


atexit.register(unlock_physical_mouse)
