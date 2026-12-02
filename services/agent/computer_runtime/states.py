"""Estados explícitos y cancelación del Computer Use Runtime.

El estado del runtime, el estado del overlay, la posición física del cursor, la
ventana activa y el resultado verificado son cinco cosas distintas y se guardan
por separado. Este módulo solo gobierna el ciclo de vida lógico.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Callable, Iterable


class RuntimeState(str, Enum):
    """Ciclo de vida de una sesión de Computer Use."""

    IDLE = "IDLE"
    STARTING = "STARTING"
    OBSERVING = "OBSERVING"
    PLANNING = "PLANNING"
    ACTING = "ACTING"
    VERIFYING = "VERIFYING"
    PAUSED = "PAUSED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    STOPPING = "STOPPING"


_ALLOWED: dict[RuntimeState, frozenset[RuntimeState]] = {
    RuntimeState.IDLE: frozenset({RuntimeState.STARTING}),
    RuntimeState.STARTING: frozenset(
        {RuntimeState.OBSERVING, RuntimeState.FAILED, RuntimeState.STOPPING}
    ),
    RuntimeState.OBSERVING: frozenset(
        {
            RuntimeState.PLANNING,
            RuntimeState.PAUSED,
            RuntimeState.STOPPING,
            RuntimeState.FAILED,
        }
    ),
    RuntimeState.PLANNING: frozenset(
        {
            RuntimeState.ACTING,
            RuntimeState.OBSERVING,
            RuntimeState.PAUSED,
            RuntimeState.STOPPING,
            RuntimeState.FAILED,
        }
    ),
    RuntimeState.ACTING: frozenset(
        {
            RuntimeState.VERIFYING,
            RuntimeState.CANCELLED,
            RuntimeState.FAILED,
            RuntimeState.STOPPING,
        }
    ),
    RuntimeState.VERIFYING: frozenset(
        {
            RuntimeState.OBSERVING,
            RuntimeState.PLANNING,
            RuntimeState.PAUSED,
            RuntimeState.CANCELLED,
            RuntimeState.FAILED,
            RuntimeState.STOPPING,
        }
    ),
    RuntimeState.PAUSED: frozenset(
        {RuntimeState.OBSERVING, RuntimeState.STOPPING, RuntimeState.FAILED}
    ),
    RuntimeState.CANCELLED: frozenset({RuntimeState.IDLE, RuntimeState.STOPPING}),
    RuntimeState.FAILED: frozenset({RuntimeState.IDLE, RuntimeState.OBSERVING, RuntimeState.STOPPING}),
    RuntimeState.STOPPING: frozenset({RuntimeState.IDLE}),
}

_TERMINAL = frozenset(
    {RuntimeState.IDLE, RuntimeState.CANCELLED, RuntimeState.FAILED}
)


class InvalidStateTransition(ValueError):
    """Transición no permitida por la máquina de estados."""


@dataclass(frozen=True)
class StateEvent:
    """Cambio de estado observable, con marca de tiempo y motivo saneado."""

    state: RuntimeState
    previous: RuntimeState | None
    reason: str
    at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "state": self.state.value,
            "previous": self.previous.value if self.previous else None,
            "reason": self.reason[:200],
            "at": self.at,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class RuntimeStateMachine:
    """Máquina de estados thread-safe con historial acotado y suscriptores."""

    def __init__(self, history_limit: int = 80) -> None:
        self._lock = threading.RLock()
        self._state = RuntimeState.IDLE
        self._history: deque[StateEvent] = deque(maxlen=max(8, int(history_limit)))
        self._listeners: list[Callable[[StateEvent], None]] = []
        self._session_id: str | None = None

    @property
    def state(self) -> RuntimeState:
        with self._lock:
            return self._state

    @property
    def session_id(self) -> str | None:
        with self._lock:
            return self._session_id

    @property
    def is_active(self) -> bool:
        return self.state not in _TERMINAL

    def subscribe(self, listener: Callable[[StateEvent], None]) -> Callable[[], None]:
        """Registra un observador y devuelve una función para darlo de baja."""

        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    def transition(
        self,
        target: RuntimeState,
        reason: str = "",
        *,
        force: bool = False,
        session_id: str | None = None,
    ) -> StateEvent:
        with self._lock:
            previous = self._state
            if target is previous:
                return StateEvent(target, previous, reason[:200], _now())
            if not force and target not in _ALLOWED.get(previous, frozenset()):
                raise InvalidStateTransition(
                    f"Transición inválida: {previous.value} → {target.value}"
                )
            self._state = target
            if session_id is not None:
                self._session_id = session_id
            if target is RuntimeState.IDLE:
                self._session_id = None
            event = StateEvent(target, previous, reason[:200], _now())
            self._history.append(event)
            listeners = tuple(self._listeners)
        for listener in listeners:
            try:
                listener(event)
            except Exception:
                # Un observador roto nunca debe bloquear la cancelación.
                continue
        return event

    def history(self, limit: int = 20) -> list[dict[str, object]]:
        with self._lock:
            items = list(self._history)[-max(1, int(limit)) :]
        return [item.to_dict() for item in items]

    def reset(self, reason: str = "Sesión cerrada") -> StateEvent:
        """Vuelve a IDLE desde cualquier estado, sin violar el grafo normal."""

        return self.transition(RuntimeState.IDLE, reason, force=True)


class CancellationToken:
    """Token liviano, comprobado antes y durante cada entrada nativa."""

    def __init__(self, reason: str = "") -> None:
        self._event = threading.Event()
        self._reason = reason
        self._lock = threading.RLock()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def cancel(self, reason: str = "") -> bool:
        with self._lock:
            if self._event.is_set():
                return False
            if reason:
                self._reason = reason[:200]
            self._event.set()
            return True

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise RuntimeCancelled(self.reason or "Operación cancelada.")

    def wait(self, timeout: float) -> bool:
        return self._event.wait(max(0.0, float(timeout)))


class RuntimeCancelled(Exception):
    """La sesión o la acción actual fue cancelada por el usuario."""


class EscController:
    """Dos pulsaciones de Esc: cancelar acción, después cerrar la sesión.

    La primera pulsación cancela únicamente la acción en curso; la segunda
    dentro de la ventana de gracia cierra el runtime y libera todos los
    recursos. El overlay también puede invocar ``cancel`` y ``stop``
    directamente mediante su botón de salida.
    """

    def __init__(self, grace_s: float = 2.5) -> None:
        self._lock = threading.RLock()
        self._grace_s = max(0.2, float(grace_s))
        self._last_esc: float | None = None
        self._on_cancel: Callable[[str], None] | None = None
        self._on_stop: Callable[[str], None] | None = None
        self._enabled = False

    def configure(
        self,
        on_cancel: Callable[[str], None],
        on_stop: Callable[[str], None],
        *,
        enabled: bool = True,
    ) -> None:
        with self._lock:
            self._on_cancel = on_cancel
            self._on_stop = on_stop
            self._enabled = bool(enabled)
            self._last_esc = None

    def disable(self) -> None:
        with self._lock:
            self._enabled = False
            self._last_esc = None

    def press_escape(self, *, source: str = "keyboard") -> str:
        """Registra una pulsación de Esc y devuelve ``cancel``, ``stop`` o ``ignored``."""

        with self._lock:
            if not self._enabled:
                return "ignored"
            now = time.monotonic()
            second = self._last_esc is not None and (now - self._last_esc) <= self._grace_s
            self._last_esc = now if not second else None
            callback = self._on_stop if second else self._on_cancel
            action = "stop" if second else "cancel"
        if callback is not None:
            try:
                callback(f"ESC ({source})")
            except Exception:
                pass
        return action

    def reset(self) -> None:
        with self._lock:
            self._last_esc = None


def states_in_order(values: Iterable[RuntimeState | str]) -> list[str]:
    """Utilidad para pruebas: normaliza una secuencia de estados a strings."""

    return [value.value if isinstance(value, RuntimeState) else str(value) for value in values]
