"""Accesibilidad macOS con AXUIElement (no verificado en este equipo)."""

from __future__ import annotations

import logging
from typing import Any

from ...coordinates import Rect
from ...errors import BackendUnavailable, ElementStale, PatternUnavailable
from ...models import ActionKind, ActionRequest
from ...tree import RawNode

logger = logging.getLogger(__name__)

_INTERACTIVE_ROLES = {
    "button",
    "textfield",
    "textarea",
    "combobox",
    "checkbox",
    "radiobutton",
    "menuitem",
    "tab",
    "link",
    "slider",
    "spinner",
    "cell",
}


def normalize_role(value: Any) -> str:
    raw = str(value or "").strip()
    if raw.startswith("AX"):
        raw = raw[2:]
    return raw.casefold()[:80]


class MacAccessibility:
    """Lectura y acciones AX; requiere el permiso TCC de Accesibilidad."""

    def __init__(self, quartz: Any | None = None) -> None:
        self._quartz = quartz

    def quartz(self) -> Any:
        if self._quartz is None:
            try:
                import Quartz  # type: ignore
            except ImportError as error:  # pragma: no cover
                raise BackendUnavailable(
                    "La accesibilidad macOS requiere pyobjc (Quartz)."
                ) from error
            self._quartz = Quartz
        return self._quartz

    # --- Utilidades AX -------------------------------------------------
    def attribute(self, element: Any, name: str, default: Any = None) -> Any:
        quartz = self.quartz()
        try:
            result = quartz.AXUIElementCopyAttributeValue(element, name, None)
        except Exception:
            return default
        if not isinstance(result, tuple) or len(result) < 2:
            return default
        error, value = result[0], result[1]
        if int(error) != 0 or value is None:
            return default
        return value

    def action_names(self, element: Any) -> tuple[str, ...]:
        quartz = self.quartz()
        try:
            result = quartz.AXUIElementCopyActionNames(element, None)
        except Exception:
            return ()
        if not isinstance(result, tuple) or len(result) < 2:
            return ()
        if int(result[0]) != 0 or result[1] is None:
            return ()
        return tuple(str(item) for item in result[1])

    def _point(self, value: Any) -> tuple[int, int] | None:
        if value is None:
            return None
        quartz = self.quartz()
        try:
            success, point = quartz.AXValueGetValue(
                value, quartz.kAXValueCGPointType, None
            )
            if success:
                return (int(round(point.x)), int(round(point.y)))
        except Exception:
            pass
        return None

    def _size(self, value: Any) -> tuple[int, int] | None:
        if value is None:
            return None
        quartz = self.quartz()
        try:
            success, size = quartz.AXValueGetValue(
                value, quartz.kAXValueCGSizeType, None
            )
            if success:
                return (int(round(size.width)), int(round(size.height)))
        except Exception:
            pass
        return None

    def bounds(self, element: Any) -> Rect:
        quartz = self.quartz()
        point = self._point(self.attribute(element, quartz.kAXPositionAttribute))
        size = self._size(self.attribute(element, quartz.kAXSizeAttribute))
        if point is None or size is None:
            return Rect(0, 0, 0, 0)
        return Rect(point[0], point[1], max(0, size[0]), max(0, size[1]))

    # --- Árbol ---------------------------------------------------------
    def window_element(self, pid: int, index: int) -> Any:
        quartz = self.quartz()
        app = quartz.AXUIElementCreateApplication(int(pid))
        windows = self.attribute(app, quartz.kAXWindowsAttribute, []) or []
        if index >= len(windows):
            raise ElementStale(
                "La ventana cambió o desapareció; vuelve a enumerar."
            )
        return windows[index]

    def collect(self, pid: int, index: int, *, max_nodes: int = 360) -> list[RawNode]:
        window = self.window_element(pid, index)
        nodes: list[RawNode] = []
        self._visit(window, (), 0, nodes, max_nodes)
        return nodes

    def _visit(
        self,
        element: Any,
        path: tuple[int, ...],
        depth: int,
        nodes: list[RawNode],
        max_nodes: int,
    ) -> None:
        if len(nodes) >= max_nodes:
            return
        try:
            nodes.append(self._node(element, path))
        except Exception as error:
            logger.debug("Nodo AX omitido en %s: %s", path, error)
            return
        if len(nodes) >= max_nodes:
            return
        children = self.attribute(
            element, self.quartz().kAXChildrenAttribute, []
        ) or []
        for child_index, child in enumerate(children):
            if len(nodes) >= max_nodes:
                break
            self._visit(child, path + (child_index,), depth + 1, nodes, max_nodes)

    def _node(self, element: Any, path: tuple[int, ...]) -> RawNode:
        quartz = self.quartz()
        role = normalize_role(self.attribute(element, quartz.kAXRoleAttribute))
        subrole = str(self.attribute(element, quartz.kAXSubroleAttribute, "") or "")
        title = str(self.attribute(element, quartz.kAXTitleAttribute, "") or "")
        description = str(
            self.attribute(element, quartz.kAXDescriptionAttribute, "") or ""
        )
        value = self.attribute(element, quartz.kAXValueAttribute)
        if not isinstance(value, (str, int, float)):
            value = None
        else:
            value = str(value)[:400]
        password = normalize_role(subrole) in {"securetextfield", "securetextfieldcell"}
        identifier = str(
            self.attribute(element, quartz.kAXIdentifierAttribute, "") or ""
        )
        return RawNode(
            path=path,
            role=role,
            name=(title or description or (value or ""))[:200],
            value=None if password else value,
            description=description[:300],
            automation_id=identifier,
            bounds=self.bounds(element),
            enabled=bool(self.attribute(element, quartz.kAXEnabledAttribute, True)),
            focused=bool(self.attribute(element, quartz.kAXFocusedAttribute, False)),
            offscreen=False,
            password=password,
            actions=self.action_names(element),
            focusable=role in _INTERACTIVE_ROLES
            or "AXPress" in self.action_names(element),
        )

    def resolve(self, pid: int, index: int, record: Any) -> Any:
        element = self.window_element(pid, index)
        try:
            for child_index in record.path:
                children = self.attribute(
                    element, self.quartz().kAXChildrenAttribute, []
                ) or []
                if child_index >= len(children):
                    raise IndexError(child_index)
                element = children[child_index]
        except Exception as error:
            raise ElementStale(
                "El elemento cambió o desapareció; inspecciona la ventana de nuevo."
            ) from error
        role = normalize_role(
            self.attribute(element, self.quartz().kAXRoleAttribute)
        )
        name = str(self.attribute(element, self.quartz().kAXTitleAttribute, "") or "")
        if (role, name) != (record.role, record.name):
            raise ElementStale(
                "La identidad del elemento ya no coincide; inspecciona de nuevo."
            )
        return element

    def element_info(self, element: Any, record: Any) -> "ElementInfo":
        from ...models import ElementInfo

        quartz = self.quartz()
        role = normalize_role(self.attribute(element, quartz.kAXRoleAttribute))
        subrole = normalize_role(
            self.attribute(element, quartz.kAXSubroleAttribute, "")
        )
        password = subrole in {"securetextfield", "securetextfieldcell"}
        value = self.attribute(element, quartz.kAXValueAttribute)
        if not isinstance(value, (str, int, float)):
            value = None
        else:
            value = str(value)[:400]
        title = str(self.attribute(element, quartz.kAXTitleAttribute, "") or "")
        description = str(
            self.attribute(element, quartz.kAXDescriptionAttribute, "") or ""
        )
        return ElementInfo(
            element_id=record.element_id,
            window_id=record.window_id,
            role=role,
            name=(title or description or (value or ""))[:200],
            value=None if password else value,
            description=description[:300],
            bounds=self.bounds(element),
            enabled=bool(self.attribute(element, quartz.kAXEnabledAttribute, True)),
            focused=bool(self.attribute(element, quartz.kAXFocusedAttribute, False)),
            offscreen=False,
            password=password,
            actions=tuple(record.actions),
            depth=max(0, len(record.path) - 1),
        )

    # --- Acciones ------------------------------------------------------
    def perform(self, element: Any, request: ActionRequest) -> str:
        quartz = self.quartz()
        action = request.kind
        if action in {
            ActionKind.CLICK,
            ActionKind.INVOKE,
            ActionKind.OPEN_MENU,
            ActionKind.DOUBLE_CLICK,
            ActionKind.RIGHT_CLICK,
        }:
            if "AXPress" not in self.action_names(element):
                raise PatternUnavailable(
                    "El elemento no expone la acción AXPress."
                )
            result = quartz.AXUIElementPerformAction(element, quartz.kAXPressAction)
            if int(result) != 0:
                raise PatternUnavailable("AXPress falló en el elemento.")
            return "AXPress"

        if action in {ActionKind.SET_VALUE, ActionKind.TYPE_TEXT}:
            if request.text is None:
                raise PatternUnavailable("La acción requiere texto.")
            result = quartz.AXUIElementSetAttributeValue(
                element, quartz.kAXValueAttribute, str(request.text)
            )
            if int(result) != 0:
                raise PatternUnavailable("El elemento no acepta AXValue.")
            return "AXValue"

        if action is ActionKind.TOGGLE:
            if "AXPress" in self.action_names(element):
                quartz.AXUIElementPerformAction(element, quartz.kAXPressAction)
                return "AXPress"
            current = self.attribute(element, quartz.kAXValueAttribute, 0)
            result = quartz.AXUIElementSetAttributeValue(
                element, quartz.kAXValueAttribute, 0 if int(current or 0) else 1
            )
            if int(result) != 0:
                raise PatternUnavailable("El elemento no se puede alternar.")
            return "AXValue"

        if action is ActionKind.SELECT:
            result = quartz.AXUIElementSetAttributeValue(
                element, quartz.kAXSelectedAttribute, True
            )
            if int(result) != 0:
                raise PatternUnavailable("El elemento no admite AXSelected.")
            return "AXSelected"

        if action in {ActionKind.EXPAND, ActionKind.COLLAPSE}:
            expanded = action is ActionKind.EXPAND
            result = quartz.AXUIElementSetAttributeValue(
                element, quartz.kAXExpandedAttribute, expanded
            )
            if int(result) != 0:
                if "AXPress" in self.action_names(element):
                    quartz.AXUIElementPerformAction(element, quartz.kAXPressAction)
                    return "AXPress"
                raise PatternUnavailable("El elemento no se puede expandir o contraer.")
            return "AXExpanded"

        if action is ActionKind.FOCUS:
            result = quartz.AXUIElementSetAttributeValue(
                element, quartz.kAXFocusedAttribute, True
            )
            if int(result) != 0:
                raise PatternUnavailable("El elemento no acepta foco.")
            return "AXFocused"

        if action is ActionKind.RAISE:
            if "AXRaise" in self.action_names(element):
                quartz.AXUIElementPerformAction(element, "AXRaise")
                return "AXRaise"
            result = quartz.AXUIElementSetAttributeValue(
                element, quartz.kAXFocusedAttribute, True
            )
            if int(result) != 0:
                raise PatternUnavailable("La ventana no se puede elevar.")
            return "AXFocused"

        if action is ActionKind.READ_TEXT:
            return "AXValue"

        if action is ActionKind.SCROLL:
            direction = str(request.direction or "down").casefold()
            action_name = {
                "down": "AXScrollDownByPage",
                "up": "AXScrollUpByPage",
                "right": "AXScrollRightByPage",
                "left": "AXScrollLeftByPage",
            }.get(direction, "AXScrollDownByPage")
            if action_name not in self.action_names(element):
                raise PatternUnavailable(
                    f"El elemento no expone {action_name}."
                )
            quartz.AXUIElementPerformAction(element, action_name)
            return action_name

        raise PatternUnavailable(f"Acción sin soporte AX: {action.value}")

    def read_text(self, element: Any, *, limit: int = 6000) -> str:
        quartz = self.quartz()
        for attribute in (
            quartz.kAXValueAttribute,
            quartz.kAXTitleAttribute,
            quartz.kAXDescriptionAttribute,
        ):
            value = self.attribute(element, attribute)
            if isinstance(value, str) and value.strip():
                return value[:limit]
        return ""

    def focus(self, element: Any) -> bool:
        try:
            result = self.quartz().AXUIElementSetAttributeValue(
                element, self.quartz().kAXFocusedAttribute, True
            )
            return int(result) == 0
        except Exception:
            return False
