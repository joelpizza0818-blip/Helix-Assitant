"""Contrato común de los adaptadores de plataforma.

Toda la lógica de política, verificación, presupuesto y formato de salida vive
en el motor. Un adaptador solo resuelve operaciones nativas: enumerar ventanas,
capturar, leer accesibilidad, ejecutar patrones semánticos y, si el usuario lo
autoriza, inyectar entrada. Así Windows y macOS exponen exactamente las mismas
herramientas.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

from ..coordinates import MonitorInfo, Rect
from ..errors import BackendUnavailable, PatternUnavailable
from ..models import (
    ActionKind,
    ActionRequest,
    CaptureFrame,
    ElementInfo,
    Mechanism,
    PermissionStatus,
    TreeSnapshot,
    WindowInfo,
)
from ..tree import AccessibilityTreeBuilder, ElementRecord, RawNode, SnapshotStore, find_elements


@dataclass(frozen=True)
class ExecutionResult:
    """Resultado nativo antes de verificar."""

    mechanism: Mechanism
    performed: bool
    message: str
    focus_changed: bool = False
    cursor_moved: bool = False
    point: tuple[int, int] | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mechanism": self.mechanism.value,
            "performed": bool(self.performed),
            "message": self.message[:400],
            "focus_changed": bool(self.focus_changed),
            "cursor_moved": bool(self.cursor_moved),
            "point": list(self.point) if self.point else None,
            "data": self.data,
        }


class PlatformBackend(ABC):
    """Base de los adaptadores; comparte poda, IDs y caché de instantáneas."""

    platform_name: str = "unknown"

    def __init__(
        self,
        *,
        max_elements: int = 120,
        max_depth: int = 8,
        snapshot_ttl_s: float = 20.0,
    ) -> None:
        self.builder = AccessibilityTreeBuilder(
            max_elements=max_elements,
            max_depth=max_depth,
        )
        self.store = SnapshotStore(ttl_seconds=snapshot_ttl_s)
        self._lock = threading.RLock()
        self._warned: list[str] = []

    # --- Ciclo de vida -------------------------------------------------
    def available(self) -> bool:
        return True

    def warnings(self) -> list[str]:
        with self._lock:
            return list(self._warned)

    def note_warning(self, message: str) -> None:
        with self._lock:
            if message and message not in self._warned:
                self._warned.append(message)

    def close(self) -> None:
        self.store.invalidate_all()

    # --- Observación ---------------------------------------------------
    @abstractmethod
    def list_windows(self, *, limit: int = 60) -> list[WindowInfo]:
        """Enumera ventanas de aplicaciones, excluyendo la interfaz de HELIX."""

    @abstractmethod
    def get_window(self, window_id: str) -> WindowInfo:
        """Devuelve la ventana actual o lanza ``ElementNotFound``."""

    @abstractmethod
    def collect_nodes(self, window_id: str) -> list[RawNode]:
        """Recorre la accesibilidad nativa y devuelve nodos sin podar."""

    @abstractmethod
    def capture(self, *, window_id: str | None = None) -> CaptureFrame:
        """Captura una ventana o el monitor principal, sin sustituir objetivos."""

    def observe(self, window_id: str) -> TreeSnapshot:
        nodes = self.collect_nodes(window_id)
        snapshot, records = self.builder.build(window_id, nodes)
        self.store.put(window_id, snapshot, records)
        return snapshot

    def snapshot(self, window_id: str) -> TreeSnapshot | None:
        return self.store.snapshot(window_id)

    def record(self, element_id: str) -> ElementRecord:
        return self.store.record(element_id)

    def find(
        self,
        window_id: str,
        query: str = "",
        *,
        role: str | None = None,
        name_contains: str | None = None,
        interactive_only: bool = False,
        limit: int = 20,
        refresh: bool = False,
    ) -> list[ElementInfo]:
        snapshot = None if refresh else self.store.snapshot(window_id)
        if snapshot is None:
            snapshot = self.observe(window_id)
        return find_elements(
            snapshot,
            query,
            role=role,
            name_contains=name_contains,
            interactive_only=interactive_only,
            limit=limit,
        )

    def element(self, element_id: str) -> ElementInfo | None:
        record = self.store.record(element_id)
        snapshot = self.store.snapshot(record.window_id)
        if snapshot is None:
            return None
        for element in snapshot.elements:
            if element.element_id == element_id:
                return element
        return None

    def element_state(self, record: ElementRecord) -> ElementInfo | None:
        """Relee el estado actual de un elemento sin reconstruir todo el árbol."""
        return None

    # --- Capacidades y ejecución ---------------------------------------
    def supported_mechanisms(
        self,
        request: ActionRequest,
        record: ElementRecord | None,
    ) -> set[Mechanism]:
        """Mecanismos que el adaptador puede intentar para esta acción."""
        available: set[Mechanism] = {Mechanism.MOUSE, Mechanism.KEYBOARD}
        if record is not None:
            available.add(Mechanism.ACCESSIBILITY)
        return available

    def execute(
        self,
        request: ActionRequest,
        mechanism: Mechanism,
        record: ElementRecord | None,
        *,
        allow_physical_input: bool,
        cancelled: Callable[[], bool] | None = None,
    ) -> ExecutionResult:
        if mechanism is Mechanism.NONE:
            raise PatternUnavailable("No hay mecanismo seleccionado para la acción.")
        return self._execute(
            request,
            mechanism,
            record,
            allow_physical_input,
            cancelled=cancelled,
        )

    @abstractmethod
    def _execute(
        self,
        request: ActionRequest,
        mechanism: Mechanism,
        record: ElementRecord | None,
        allow_physical_input: bool,
        cancelled: Callable[[], bool] | None = None,
    ) -> ExecutionResult:
        """Ejecuta la acción; ``cancelled`` se comprueba durante la entrada física."""

    @abstractmethod
    def monitors(self) -> list[MonitorInfo]:
        ...

    @abstractmethod
    def permissions(self) -> list[PermissionStatus]:
        ...

    def require_ready(self) -> None:
        if not self.available():
            raise BackendUnavailable(
                f"El adaptador de {self.platform_name} no está disponible."
            )

    # --- Utilidades ----------------------------------------------------
    def window_bounds(self, window_id: str) -> Rect:
        return self.get_window(window_id).bounds

    def center_of(self, element: ElementInfo | None, window: WindowInfo | None) -> tuple[int, int] | None:
        if element is not None and not element.bounds.is_empty:
            return element.bounds.center
        if window is not None and not window.bounds.is_empty:
            return window.bounds.center
        return None

    def summarize_windows(self, windows: Iterable[WindowInfo]) -> list[dict[str, Any]]:
        return [window.to_dict() for window in windows]

    @staticmethod
    def same_identity(record: ElementRecord, role: str, name: str, automation_id: str) -> bool:
        return record.identity == (role, name, automation_id)

    def _sequence(self, items: Sequence[Any]) -> list[Any]:
        return list(items)
