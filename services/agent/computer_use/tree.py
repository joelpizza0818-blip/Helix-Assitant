"""Poda del árbol de accesibilidad, IDs estables y caché de instantáneas.

El modelo recibe un árbol compacto, no el árbol nativo completo. Los IDs se
derivan de la ruta y de la identidad del control para que sigan siendo válidos
entre pasos de una misma tarea; la caché caduca y la resolución vuelve a
comprobar rol, nombre e identificador antes de actuar.
"""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from .coordinates import Rect
from .errors import ElementNotFound, ElementStale
from .models import ElementInfo, TreeSnapshot


@dataclass(frozen=True)
class RawNode:
    """Nodo sin podar entregado por un adaptador de accesibilidad."""

    path: tuple[int, ...]
    role: str
    name: str
    value: str | None = None
    description: str = ""
    automation_id: str = ""
    bounds: Rect = field(default_factory=lambda: Rect(0, 0, 0, 0))
    enabled: bool = True
    focused: bool = False
    offscreen: bool = False
    password: bool = False
    actions: tuple[str, ...] = ()
    focusable: bool = False


@dataclass(frozen=True)
class ElementRecord:
    """Referencia interna necesaria para volver a resolver un elemento."""

    element_id: str
    window_id: str
    path: tuple[int, ...]
    role: str
    name: str
    automation_id: str
    bounds: Rect
    password: bool
    actions: tuple[str, ...]
    created_at: float = field(default_factory=time.monotonic)

    @property
    def identity(self) -> tuple[str, str, str]:
        return (self.role, self.name, self.automation_id)


class AccessibilityTreeBuilder:
    """Convierte nodos nativos en un árbol pequeño y estable."""

    def __init__(
        self,
        max_elements: int = 120,
        max_depth: int = 8,
        max_text: int = 200,
        include_non_interactive: bool = True,
    ) -> None:
        self.max_elements = max(1, int(max_elements))
        self.max_depth = max(0, int(max_depth))
        self.max_text = max(20, int(max_text))
        self.include_non_interactive = include_non_interactive

    def build(self, window_id: str, nodes: Sequence[RawNode]) -> tuple[TreeSnapshot, dict[str, ElementRecord]]:
        total_raw = len(nodes)
        by_path = {node.path: node for node in nodes}
        # La raíz tiene una ruta vacía; se agrupa bajo None para que no sea
        # hija de sí misma al recorrer el árbol.
        children: dict[tuple[int, ...] | None, list[RawNode]] = {}
        for node in nodes:
            if len(node.path) > self.max_depth:
                continue
            parent = node.path[:-1] if node.path else None
            children.setdefault(parent, []).append(node)

        keep: set[tuple[int, ...]] = set()
        for node in nodes:
            if len(node.path) > self.max_depth:
                continue
            if self._relevant(node):
                keep.add(node.path)
                parent = node.path[:-1]
                while parent and parent not in keep:
                    keep.add(parent)
                    parent = parent[:-1]
        # Los contenedores con un único hijo y sin identidad propia se colapsan.
        transparent: set[tuple[int, ...]] = set()
        for path in keep:
            node = by_path.get(path)
            if node is None:
                continue
            own_children = children.get(path, [])
            if (
                not node.name
                and not node.actions
                and not node.value
                and len(own_children) == 1
                and path
            ):
                transparent.add(path)

        ordered = self._preorder(children, keep)
        elements: list[ElementInfo] = []
        records: dict[str, ElementRecord] = {}
        used_ids: set[str] = set()
        truncated = False
        for path in ordered:
            if len(elements) >= self.max_elements:
                truncated = True
                break
            node = by_path[path]
            if path in transparent:
                continue
            element_id = _stable_id(window_id, node)
            if element_id in used_ids:
                suffix = 2
                while f"{element_id}-{suffix}" in used_ids:
                    suffix += 1
                element_id = f"{element_id}-{suffix}"
            used_ids.add(element_id)
            parent_path = path[:-1]
            while parent_path and parent_path not in keep:
                parent_path = parent_path[:-1]
            parent_id = None
            if parent_path:
                parent_node = by_path.get(parent_path)
                if parent_node is not None:
                    parent_id = _stable_id(window_id, parent_node)
            value = node.value
            if node.password:
                value = None
            elements.append(
                ElementInfo(
                    element_id=element_id,
                    window_id=window_id,
                    role=node.role[:80],
                    name=node.name[: self.max_text],
                    value=(value or "")[:400] if value is not None else None,
                    description=node.description[:300],
                    bounds=node.bounds,
                    enabled=node.enabled,
                    focused=node.focused,
                    offscreen=node.offscreen,
                    password=node.password,
                    actions=tuple(node.actions)[:20],
                    parent_id=parent_id,
                    depth=max(0, len(path) - 1),
                )
            )
            records[element_id] = ElementRecord(
                element_id=element_id,
                window_id=window_id,
                path=path,
                role=node.role,
                name=node.name,
                automation_id=node.automation_id,
                bounds=node.bounds,
                password=node.password,
                actions=tuple(node.actions),
            )
        snapshot = TreeSnapshot(
            window_id=window_id,
            elements=tuple(elements),
            total_raw=total_raw,
            pruned=max(0, total_raw - len(elements)),
            truncated=truncated or len(elements) >= self.max_elements,
            captured_at=_now_iso(),
            digest=tree_digest(elements),
        )
        return snapshot, records

    def _relevant(self, node: RawNode) -> bool:
        if node.offscreen and not node.focused:
            return False
        if node.password:
            return True
        if node.actions:
            return True
        if node.name or node.value:
            return True
        if node.focusable:
            return True
        if self.include_non_interactive:
            return True
        return node.role.casefold() in {
            "button",
            "textfield",
            "edit",
            "combobox",
            "checkbox",
            "radiobutton",
            "menuitem",
            "tab",
            "link",
            "slider",
        }

    @staticmethod
    def _preorder(
        children: dict[tuple[int, ...] | None, list[RawNode]],
        keep: set[tuple[int, ...]],
    ) -> list[tuple[int, ...]]:
        result: list[tuple[int, ...]] = []

        def visit(parent: tuple[int, ...] | None) -> None:
            for child in sorted(
                children.get(parent, []),
                key=lambda item: item.path[-1] if item.path else -1,
            ):
                if child.path not in keep:
                    continue
                result.append(child.path)
                visit(child.path)

        visit(None)
        return result


class SnapshotStore:
    """Caché de instantáneas por ventana con TTL y generación."""

    def __init__(self, ttl_seconds: float = 20.0) -> None:
        self._ttl = max(0.0, float(ttl_seconds))
        self._lock = threading.RLock()
        self._snapshots: dict[str, tuple[float, TreeSnapshot]] = {}
        self._records: dict[str, ElementRecord] = {}
        self._retired_records: dict[str, ElementRecord] = {}
        self._generation: dict[str, int] = {}

    def put(
        self,
        window_id: str,
        snapshot: TreeSnapshot,
        records: dict[str, ElementRecord],
    ) -> None:
        with self._lock:
            self._snapshots[window_id] = (time.monotonic(), snapshot)
            self._records.update(records)
            self._generation[window_id] = self._generation.get(window_id, 0) + 1

    def snapshot(self, window_id: str) -> TreeSnapshot | None:
        with self._lock:
            entry = self._snapshots.get(window_id)
            if entry is None:
                return None
            created_at, snapshot = entry
            if self._ttl and time.monotonic() - created_at > self._ttl:
                self.invalidate_window(window_id)
                return None
            return snapshot

    def record(self, element_id: str) -> ElementRecord:
        with self._lock:
            record = self._records.get(element_id)
            if record is None:
                raise ElementNotFound(
                    "El elemento no pertenece a ninguna instantánea reciente; "
                    "inspecciona la ventana de nuevo."
                )
            entry = self._snapshots.get(record.window_id)
            if entry is None:
                raise ElementStale("La instantánea del elemento ya no está disponible.")
            created_at, _snapshot = entry
            if self._ttl and time.monotonic() - created_at > self._ttl:
                self.invalidate_window(record.window_id)
                raise ElementStale(
                    "La instantánea caducó; vuelve a inspeccionar la ventana."
                )
            return record

    def records_for(self, window_id: str) -> list[ElementRecord]:
        with self._lock:
            return [
                record
                for record in self._records.values()
                if record.window_id == window_id
            ]

    def last_known_record(self, element_id: str) -> ElementRecord | None:
        with self._lock:
            return self._records.get(element_id) or self._retired_records.get(element_id)

    def invalidate_window(self, window_id: str) -> None:
        with self._lock:
            self._snapshots.pop(window_id, None)
            stale = [
                element_id
                for element_id, record in self._records.items()
                if record.window_id == window_id
            ]
            for element_id in stale:
                removed = self._records.pop(element_id, None)
                if removed is not None:
                    self._retired_records[element_id] = removed
            if len(self._retired_records) > 512:
                excess = len(self._retired_records) - 512
                for key in list(self._retired_records.keys())[:excess]:
                    self._retired_records.pop(key, None)

    def invalidate_all(self) -> None:
        with self._lock:
            self._snapshots.clear()
            self._retired_records.update(self._records)
            self._records.clear()
            self._generation.clear()

    def generation(self, window_id: str) -> int:
        with self._lock:
            return self._generation.get(window_id, 0)


def tree_digest(elements: Iterable[ElementInfo]) -> str:
    """Huella barata del estado observable del árbol."""
    digest = hashlib.sha256()
    for element in elements:
        digest.update(element.element_id.encode("utf-8", "replace"))
        digest.update(b"|")
        digest.update(element.role.encode("utf-8", "replace"))
        digest.update(b"|")
        digest.update(element.name.encode("utf-8", "replace"))
        digest.update(b"|")
        digest.update((element.value or "").encode("utf-8", "replace"))
        digest.update(b"|")
        digest.update(
            f"{element.bounds.x},{element.bounds.y},{element.bounds.width},{element.bounds.height}".encode()
        )
        digest.update(b"|")
        digest.update(
            f"{int(element.enabled)},{int(element.focused)},{int(element.offscreen)}".encode()
        )
        digest.update(b";")
    return digest.hexdigest()


def find_elements(
    snapshot: TreeSnapshot,
    query: str = "",
    *,
    role: str | None = None,
    name_contains: str | None = None,
    interactive_only: bool = False,
    limit: int = 20,
) -> list[ElementInfo]:
    """Busca elementos por nombre, rol o descripción con una puntuación simple."""
    terms = [
        term.casefold()
        for term in str(query or "").replace("_", " ").split()
        if len(term) >= 2
    ]
    role_filter = (role or "").casefold().strip()
    name_filter = (name_contains or "").casefold().strip()
    scored: list[tuple[int, ElementInfo]] = []
    for element in snapshot.elements:
        if interactive_only and not element.interactive:
            continue
        if role_filter and role_filter not in element.role.casefold():
            continue
        if name_filter and name_filter not in element.name.casefold():
            continue
        haystack = f"{element.name} {element.role} {element.description} {element.value or ''}".casefold()
        score = 0
        for term in terms:
            if term in element.name.casefold():
                score += 6
            elif term in element.role.casefold():
                score += 2
            elif term in haystack:
                score += 1
        if terms and score == 0:
            continue
        if not terms:
            score = 1 if element.interactive else 0
        scored.append((score, element))
    scored.sort(
        key=lambda item: (
            item[0],
            item[1].focused,
            item[1].enabled,
            -item[1].depth,
            item[1].bounds.area,
        ),
        reverse=True,
    )
    return [element for _score, element in scored[: max(1, int(limit))]]


def _stable_id(window_id: str, node: RawNode) -> str:
    material = "|".join(
        (
            str(window_id),
            "/".join(str(part) for part in node.path),
            node.role,
            node.name,
            node.automation_id,
        )
    )
    return "cu-" + hashlib.sha1(material.encode("utf-8", "replace")).hexdigest()[:12]


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
