"""Matriz de capacidades y selección automática de mecanismos.

El orden de prioridad es siempre: accesibilidad semántica, API de la
aplicación y, solo como respaldo autorizado, entrada nativa. Cada mecanismo
declara si exige foco, si mueve el cursor físico y si funciona en segundo plano.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from .errors import UnsafeAction
from .models import ActionKind, Mechanism


@dataclass(frozen=True)
class MechanismCapability:
    mechanism: Mechanism
    actions: frozenset[ActionKind]
    requires_focus: bool
    moves_cursor: bool
    works_background: bool
    works_minimized: bool
    works_elevated: bool
    works_protected: bool
    reliability: str
    verifiable: bool
    notes: str

    @property
    def uses_shared_input(self) -> bool:
        return self.requires_focus or self.moves_cursor

    def to_dict(self) -> dict[str, object]:
        return {
            "mechanism": self.mechanism.value,
            "actions": sorted(action.value for action in self.actions),
            "requires_focus": self.requires_focus,
            "moves_cursor": self.moves_cursor,
            "works_background": self.works_background,
            "works_minimized": self.works_minimized,
            "works_elevated": self.works_elevated,
            "works_protected": self.works_protected,
            "reliability": self.reliability,
            "verifiable": self.verifiable,
            "uses_shared_input": self.uses_shared_input,
            "notes": self.notes,
        }


_SEMANTIC_ACTIONS = frozenset(
    {
        ActionKind.CLICK,
        ActionKind.DOUBLE_CLICK,
        ActionKind.RIGHT_CLICK,
        ActionKind.SET_VALUE,
        ActionKind.TYPE_TEXT,
        ActionKind.FOCUS,
        ActionKind.INVOKE,
        ActionKind.TOGGLE,
        ActionKind.SELECT,
        ActionKind.EXPAND,
        ActionKind.COLLAPSE,
        ActionKind.READ_TEXT,
        ActionKind.OPEN_MENU,
        ActionKind.RAISE,
        ActionKind.SCROLL,
    }
)

_WINDOWS = (
    MechanismCapability(
        mechanism=Mechanism.ACCESSIBILITY,
        actions=_SEMANTIC_ACTIONS,
        requires_focus=False,
        moves_cursor=False,
        works_background=True,
        works_minimized=False,
        works_elevated=False,
        works_protected=False,
        reliability="alta",
        verifiable=True,
        notes=(
            "UI Automation con patrones (Invoke, Value, Toggle, SelectionItem, "
            "ExpandCollapse, Scroll, Text, Window). UIPI impide automatizar "
            "ventanas de mayor integridad."
        ),
    ),
    MechanismCapability(
        mechanism=Mechanism.APPLICATION_API,
        actions=frozenset(
            {
                ActionKind.SET_VALUE,
                ActionKind.CLICK,
                ActionKind.PRESS_KEY,
                ActionKind.READ_TEXT,
                ActionKind.FOCUS,
            }
        ),
        requires_focus=False,
        moves_cursor=False,
        works_background=True,
        works_minimized=False,
        works_elevated=False,
        works_protected=False,
        reliability="media-alta",
        verifiable=True,
        notes=(
            "CLI o COM propio de la aplicación (por ejemplo, la CLI de VS Code). "
            "Solo se usa cuando el adaptador de la app está registrado."
        ),
    ),
    MechanismCapability(
        mechanism=Mechanism.KEYBOARD,
        actions=frozenset({ActionKind.TYPE_TEXT, ActionKind.PRESS_KEY}),
        requires_focus=True,
        moves_cursor=False,
        works_background=False,
        works_minimized=False,
        works_elevated=False,
        works_protected=False,
        reliability="media",
        verifiable=True,
        notes=(
            "SendInput con eventos Unicode. Requiere foco en la ventana objetivo "
            "y comparte el teclado físico del usuario."
        ),
    ),
    MechanismCapability(
        mechanism=Mechanism.MOUSE,
        actions=frozenset(
            {
                ActionKind.CLICK,
                ActionKind.DOUBLE_CLICK,
                ActionKind.RIGHT_CLICK,
                ActionKind.SCROLL,
                ActionKind.DRAG,
            }
        ),
        requires_focus=True,
        moves_cursor=True,
        works_background=False,
        works_minimized=False,
        works_elevated=False,
        works_protected=False,
        reliability="media",
        verifiable=True,
        notes=(
            "SendInput con coordenadas absolutas del escritorio virtual. Mueve "
            "el cursor real y comparte la entrada del usuario."
        ),
    ),
)

_MACOS = (
    MechanismCapability(
        mechanism=Mechanism.ACCESSIBILITY,
        actions=_SEMANTIC_ACTIONS,
        requires_focus=False,
        moves_cursor=False,
        works_background=True,
        works_minimized=False,
        works_elevated=False,
        works_protected=False,
        reliability="alta",
        verifiable=True,
        notes=(
            "AXUIElement con AXPress, AXValue, AXSelectedText, AXExpanded, "
            "AXRaise y observadores AXObserver. Requiere el permiso TCC de "
            "Accesibilidad."
        ),
    ),
    MechanismCapability(
        mechanism=Mechanism.APPLICATION_API,
        actions=frozenset(
            {
                ActionKind.SET_VALUE,
                ActionKind.CLICK,
                ActionKind.PRESS_KEY,
                ActionKind.READ_TEXT,
                ActionKind.FOCUS,
            }
        ),
        requires_focus=False,
        moves_cursor=False,
        works_background=True,
        works_minimized=False,
        works_elevated=False,
        works_protected=False,
        reliability="media",
        verifiable=True,
        notes=(
            "AppleScript/JXA, Shortcuts o CLI de la app. La automatización de "
            "System Events exige el permiso TCC de Automatización."
        ),
    ),
    MechanismCapability(
        mechanism=Mechanism.KEYBOARD,
        actions=frozenset({ActionKind.TYPE_TEXT, ActionKind.PRESS_KEY}),
        requires_focus=True,
        moves_cursor=False,
        works_background=False,
        works_minimized=False,
        works_elevated=False,
        works_protected=False,
        reliability="media",
        verifiable=True,
        notes=(
            "CGEvent por el HID event tap. Requiere ventana activa y comparte el "
            "teclado. Secure Input puede bloquear la inyección."
        ),
    ),
    MechanismCapability(
        mechanism=Mechanism.NATIVE_INPUT,
        actions=frozenset({ActionKind.TYPE_TEXT, ActionKind.PRESS_KEY}),
        requires_focus=False,
        moves_cursor=False,
        works_background=True,
        works_minimized=False,
        works_elevated=False,
        works_protected=False,
        reliability="baja (no verificada por app)",
        verifiable=True,
        notes=(
            "CGEventPostToPid dirige eventos a un proceso concreto. Puede evitar "
            "mover el cursor y el foco en algunas apps, pero no está verificado "
            "empíricamente app por app; por eso no se selecciona por defecto."
        ),
    ),
    MechanismCapability(
        mechanism=Mechanism.MOUSE,
        actions=frozenset(
            {
                ActionKind.CLICK,
                ActionKind.DOUBLE_CLICK,
                ActionKind.RIGHT_CLICK,
                ActionKind.SCROLL,
                ActionKind.DRAG,
            }
        ),
        requires_focus=True,
        moves_cursor=True,
        works_background=False,
        works_minimized=False,
        works_elevated=False,
        works_protected=False,
        reliability="media",
        verifiable=True,
        notes=(
            "CGEvent de ratón. Mueve el cursor real y comparte la entrada del "
            "usuario; no existe un segundo cursor nativo."
        ),
    ),
)


_MATRIX: dict[str, tuple[MechanismCapability, ...]] = {
    "windows": _WINDOWS,
    "macos": _MACOS,
}

_PRIORITY: dict[ActionKind, tuple[Mechanism, ...]] = {
    ActionKind.CLICK: (Mechanism.ACCESSIBILITY, Mechanism.APPLICATION_API, Mechanism.MOUSE),
    ActionKind.DOUBLE_CLICK: (Mechanism.ACCESSIBILITY, Mechanism.MOUSE),
    ActionKind.RIGHT_CLICK: (Mechanism.ACCESSIBILITY, Mechanism.MOUSE),
    ActionKind.SET_VALUE: (Mechanism.ACCESSIBILITY, Mechanism.APPLICATION_API, Mechanism.KEYBOARD),
    ActionKind.TYPE_TEXT: (Mechanism.ACCESSIBILITY, Mechanism.APPLICATION_API, Mechanism.KEYBOARD, Mechanism.NATIVE_INPUT),
    ActionKind.PRESS_KEY: (Mechanism.APPLICATION_API, Mechanism.KEYBOARD, Mechanism.NATIVE_INPUT),
    ActionKind.SCROLL: (Mechanism.ACCESSIBILITY, Mechanism.MOUSE),
    ActionKind.DRAG: (Mechanism.MOUSE,),
    ActionKind.FOCUS: (Mechanism.ACCESSIBILITY, Mechanism.APPLICATION_API),
    ActionKind.INVOKE: (Mechanism.ACCESSIBILITY, Mechanism.APPLICATION_API),
    ActionKind.TOGGLE: (Mechanism.ACCESSIBILITY,),
    ActionKind.SELECT: (Mechanism.ACCESSIBILITY,),
    ActionKind.EXPAND: (Mechanism.ACCESSIBILITY,),
    ActionKind.COLLAPSE: (Mechanism.ACCESSIBILITY,),
    ActionKind.READ_TEXT: (Mechanism.ACCESSIBILITY, Mechanism.APPLICATION_API),
    ActionKind.OPEN_MENU: (Mechanism.ACCESSIBILITY, Mechanism.APPLICATION_API),
    ActionKind.RAISE: (Mechanism.ACCESSIBILITY, Mechanism.APPLICATION_API),
}


def capability_matrix(platform: str) -> list[dict[str, object]]:
    """Devuelve la matriz documentable de una plataforma."""
    return [entry.to_dict() for entry in _MATRIX.get(platform, ())]


def capability_for(platform: str, mechanism: Mechanism) -> MechanismCapability | None:
    for entry in _MATRIX.get(platform, ()):
        if entry.mechanism is mechanism:
            return entry
    return None


def select_mechanism(
    platform: str,
    action: ActionKind,
    available: Iterable[Mechanism],
    *,
    allow_physical_input: bool = False,
    allow_pid_targeted_events: bool = False,
) -> tuple[MechanismCapability, str]:
    """Elige el mecanismo más seguro disponible y explica la decisión."""
    available_set = set(available)
    if not allow_pid_targeted_events:
        available_set.discard(Mechanism.NATIVE_INPUT)
    for mechanism in _PRIORITY.get(action, ()):
        if mechanism not in available_set:
            continue
        capability = capability_for(platform, mechanism)
        if capability is None or action not in capability.actions:
            continue
        if capability.uses_shared_input and not allow_physical_input:
            continue
        reason = (
            f"Seleccionado {mechanism.value} para {action.value}: "
            f"foco={'sí' if capability.requires_focus else 'no'}, "
            f"cursor={'sí' if capability.moves_cursor else 'no'}, "
            f"segundo plano={'sí' if capability.works_background else 'no'}."
        )
        return capability, reason
    requires_shared = any(
        (capability_for(platform, mechanism) or MechanismCapability(
            mechanism, frozenset(), False, False, False, False, False, False, "", False, ""
        )).uses_shared_input
        for mechanism in _PRIORITY.get(action, ())
        if mechanism in set(available)
    )
    if requires_shared and not allow_physical_input:
        raise UnsafeAction(
            "La acción solo está disponible mediante entrada compartida "
            "(foco o cursor físico) y el usuario no la autorizó para esta "
            "llamada. Usa una acción de accesibilidad o pide autorización."
        )
    raise UnsafeAction(
        f"Ningún mecanismo disponible puede ejecutar {action.value} en esta "
        "plataforma o en este control."
    )


def shared_input_actions(platform: str) -> list[str]:
    """Acciones que necesariamente comparten entrada en una plataforma."""
    entries = _MATRIX.get(platform, ())
    shared: set[str] = set()
    for action, priority in _PRIORITY.items():
        if not any(
            entry.mechanism is mechanism and entry.uses_shared_input
            for entry in entries
            for mechanism in priority
        ):
            continue
        semantic = any(
            entry.mechanism is mechanism
            and action in entry.actions
            and not entry.uses_shared_input
            for entry in entries
            for mechanism in priority
        )
        if not semantic:
            shared.add(action.value)
    return sorted(shared)


def describe_selection(capability: MechanismCapability, reason: str) -> dict[str, object]:
    return {**capability.to_dict(), "selection_reason": reason}
