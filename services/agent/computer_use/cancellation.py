"""Cancelación cooperativa y parada de emergencia.

La cancelación se propaga mediante tokens comprobados antes de cada acción y
durante cada espera del verificador. En Windows se registra además un atajo
global que cancela todas las tareas de Computer Use sin depender del bucle del
agente. En macOS el atajo global no está implementado: requiere un event tap
con permiso de Accesibilidad y se documenta como pendiente.
"""

from __future__ import annotations

import logging
import platform
import threading
import time
from typing import Iterable

from .errors import TaskCancelled

logger = logging.getLogger(__name__)

_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_MOD_NOREPEAT = 0x4000

_VK_CODES = {
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pause": 0x13,
}


class CancellationToken:
    """Señal de cancelación compartida entre herramienta, motor y verificador."""

    def __init__(self, task_id: str = "default") -> None:
        self.task_id = task_id
        self._event = threading.Event()
        self._reason = ""

    def cancel(self, reason: str = "Cancelado por el usuario.") -> None:
        if not self._event.is_set():
            self._reason = str(reason or "Cancelado por el usuario.")
        self._event.set()

    def reset(self) -> None:
        self._reason = ""
        self._event.clear()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return self._reason

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise TaskCancelled(self._reason or "Tarea cancelada.")

    def wait(self, timeout_s: float) -> bool:
        """Espera corta; devuelve ``True`` si la tarea fue cancelada."""
        return self._event.wait(max(0.0, float(timeout_s)))


class CancellationRegistry:
    """Tokens por tarea y un token global para la parada de emergencia."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tokens: dict[str, CancellationToken] = {}
        self.default_token = CancellationToken("default")
        self._emergency_reason = ""

    def token_for(self, task_id: str | None) -> CancellationToken:
        key = str(task_id or "").strip() or "default"
        with self._lock:
            token = self._tokens.get(key)
            if token is None:
                token = CancellationToken(key)
                self._tokens[key] = token
            return token

    def cancel(self, task_id: str | None, reason: str = "") -> list[str]:
        """Cancela una tarea (o todas si ``task_id`` está vacío)."""
        reason = reason or "Cancelado por el usuario."
        if not task_id:
            return self.cancel_all(reason)
        token = self.token_for(task_id)
        token.cancel(reason)
        self.default_token.cancel(reason)
        return [token.task_id]

    def cancel_all(self, reason: str = "") -> list[str]:
        reason = reason or "Parada de emergencia de Computer Use."
        with self._lock:
            self._emergency_reason = reason
            self.default_token.cancel(reason)
            for token in self._tokens.values():
                token.cancel(reason)
            return sorted(self._tokens) or ["default"]

    def clear(self, task_id: str | None = None) -> None:
        """Prepara una tarea nueva; no afecta a otras tareas activas."""
        with self._lock:
            if task_id:
                self.token_for(task_id).reset()
            else:
                self._tokens.clear()
                self.default_token.reset()
                self._emergency_reason = ""

    def active(self) -> list[str]:
        with self._lock:
            return sorted(
                task_id
                for task_id, token in self._tokens.items()
                if token.cancelled
            )

    @property
    def emergency_reason(self) -> str:
        return self._emergency_reason


class EmergencyStop:
    """Atajo global de parada de emergencia.

    Windows: ``RegisterHotKey`` en un hilo dedicado. macOS: no implementado
    todavía; se informa con ``False`` y se ofrece la herramienta
    ``computer.cancel_task`` como alternativa.
    """

    DEFAULT_HOTKEY = "ctrl+alt+shift+f12"

    def __init__(
        self,
        registry: CancellationRegistry,
        *,
        hotkey: str = DEFAULT_HOTKEY,
    ) -> None:
        self.registry = registry
        self.hotkey = hotkey
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._stop = threading.Event()
        self._started = threading.Event()
        self._error = ""
        self._lock = threading.RLock()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @property
    def error(self) -> str:
        return self._error

    def start(self) -> bool:
        with self._lock:
            if self.running:
                return True
            system = platform.system().lower()
            if system == "windows":
                return self._start_windows()
            self._error = (
                "La parada de emergencia global solo está implementada en "
                "Windows. En macOS usa computer.cancel_task."
            )
            logger.info("Emergency stop unavailable: %s", self._error)
            return False

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
            thread = self._thread
            thread_id = self._thread_id
            self._thread = None
            self._thread_id = None
        if thread_id is not None:
            try:
                import ctypes

                ctypes.windll.user32.PostThreadMessageW(  # type: ignore[attr-defined]
                    thread_id, _WM_QUIT, 0, 0
                )
            except Exception:  # pragma: no cover - depende de Win32
                logger.debug("No se pudo cerrar el hilo del atajo global.")
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

    def _start_windows(self) -> bool:
        try:
            modifiers, vk = _parse_hotkey(self.hotkey)
        except ValueError as error:
            self._error = str(error)
            return False
        self._stop.clear()
        self._started.clear()
        self._error = ""
        thread = threading.Thread(
            target=self._hotkey_loop,
            args=(modifiers, vk),
            name="helix-computer-use-emergency-stop",
            daemon=True,
        )
        self._thread = thread
        thread.start()
        if not self._started.wait(timeout=1.5):
            self._error = "No se pudo registrar el atajo global de emergencia."
            self.stop()
            return False
        return not self._error

    def _hotkey_loop(self, modifiers: int, vk: int) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        self._thread_id = int(kernel32.GetCurrentThreadId())
        hotkey_id = 0xB1E5
        registered = bool(
            user32.RegisterHotKey(None, hotkey_id, modifiers | _MOD_NOREPEAT, vk)
        )
        if not registered:
            self._error = (
                "RegisterHotKey falló; el atajo puede estar en uso por otra "
                "aplicación."
            )
            self._started.set()
            return
        self._started.set()
        message = wintypes.MSG()
        try:
            while not self._stop.is_set():
                result = user32.GetMessageW(ctypes.byref(message), None, 0, 0)
                if result <= 0:
                    break
                if message.message == _WM_HOTKEY and message.wParam == hotkey_id:
                    logger.warning(
                        "Parada de emergencia activada con %s.", self.hotkey
                    )
                    self.registry.cancel_all(
                        "Parada de emergencia activada por el usuario."
                    )
        finally:
            try:
                user32.UnregisterHotKey(None, hotkey_id)
            except Exception:  # pragma: no cover
                pass
            self._thread_id = None


def _parse_hotkey(value: str) -> tuple[int, int]:
    parts = [part.strip().lower() for part in str(value).split("+") if part.strip()]
    if not parts:
        raise ValueError("El atajo de emergencia está vacío.")
    key = parts[-1]
    vk = _VK_CODES.get(key)
    if vk is None:
        raise ValueError(f"Tecla de emergencia no soportada: {key}")
    modifiers = 0
    for part in parts[:-1]:
        if part in {"ctrl", "control"}:
            modifiers |= _MOD_CONTROL
        elif part == "alt":
            modifiers |= _MOD_ALT
        elif part == "shift":
            modifiers |= _MOD_SHIFT
        elif part in {"win", "meta", "super"}:
            modifiers |= _MOD_WIN
        else:
            raise ValueError(f"Modificador de emergencia no soportado: {part}")
    return modifiers, vk


def cancellation_wait(
    tokens: Iterable[CancellationToken],
    timeout_s: float,
) -> bool:
    """Espera hasta que cualquiera de los tokens se cancele."""
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    while time.monotonic() < deadline:
        if any(token.cancelled for token in tokens):
            return True
        time.sleep(0.02)
    return any(token.cancelled for token in tokens)
