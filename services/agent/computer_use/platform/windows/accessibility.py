"""Accesibilidad Windows con UI Automation.

Se usa ``uiautomation`` (UIA) como primera vía: permite leer y accionar
controles sin mover el cursor ni cambiar el foco. Los patrones disponibles se
descubren con ``GetPattern``; un control que no expone el patrón necesario
produce ``PatternUnavailable`` y el motor decide si existe un respaldo
autorizado.
"""

from __future__ import annotations

import logging
from typing import Any

from ...coordinates import Rect
from ...errors import (
    BackendUnavailable,
    ElementStale,
    PatternUnavailable,
)
from ...models import ActionKind, ActionRequest
from ...tree import RawNode

logger = logging.getLogger(__name__)

_ROLE_NAMES = {
    "ButtonControl": "button",
    "CalendarControl": "calendar",
    "CheckBoxControl": "checkbox",
    "ComboBoxControl": "combobox",
    "CustomControl": "custom",
    "DataGridControl": "datagrid",
    "DataItemControl": "dataitem",
    "DocumentControl": "document",
    "EditControl": "edit",
    "GroupControl": "group",
    "HeaderControl": "header",
    "HeaderItemControl": "headeritem",
    "HyperlinkControl": "link",
    "ImageControl": "image",
    "ListControl": "list",
    "ListItemControl": "listitem",
    "MenuBarControl": "menubar",
    "MenuControl": "menu",
    "MenuItemControl": "menuitem",
    "PaneControl": "pane",
    "ProgressBarControl": "progressbar",
    "RadioButtonControl": "radiobutton",
    "ScrollBarControl": "scrollbar",
    "SemanticZoomControl": "semanticzoom",
    "SeparatorControl": "separator",
    "SliderControl": "slider",
    "SpinnerControl": "spinner",
    "SplitButtonControl": "splitbutton",
    "StatusBarControl": "statusbar",
    "TabControl": "tab",
    "TabItemControl": "tabitem",
    "TableControl": "table",
    "TextControl": "text",
    "ThumbControl": "thumb",
    "TitleBarControl": "titlebar",
    "ToolBarControl": "toolbar",
    "ToolTipControl": "tooltip",
    "TreeControl": "tree",
    "TreeItemControl": "treeitem",
    "WindowControl": "window",
}


def normalize_role(value: Any) -> str:
    raw = str(value or "").strip()
    if raw in _ROLE_NAMES:
        return _ROLE_NAMES[raw]
    if raw.endswith("Control"):
        raw = raw[: -len("Control")]
    return raw.casefold()[:80]


class WindowsAccessibility:
    """Lectura de árbol y ejecución de patrones UIA."""

    def __init__(self, module: Any | None = None) -> None:
        self._module = module

    def module(self) -> Any:
        if self._module is None:
            try:
                import uiautomation
            except ImportError as error:  # pragma: no cover - depende del entorno
                raise BackendUnavailable(
                    "La accesibilidad Windows requiere el paquete 'uiautomation'."
                ) from error
            self._module = uiautomation
        return self._module

    # --- Árbol ---------------------------------------------------------
    def collect(self, hwnd: int, *, max_nodes: int = 360) -> list[RawNode]:
        module = self.module()
        try:
            root = module.ControlFromHandle(int(hwnd))
        except Exception as error:
            raise BackendUnavailable(
                f"No se pudo abrir la ventana {hwnd} con UI Automation: {error}"
            ) from error
        nodes: list[RawNode] = []
        self._visit(root, (), 0, nodes, max_nodes)
        return nodes

    def _visit(
        self,
        control: Any,
        path: tuple[int, ...],
        depth: int,
        nodes: list[RawNode],
        max_nodes: int,
    ) -> None:
        if len(nodes) >= max_nodes:
            return
        try:
            node = self._node(control, path)
        except Exception as error:  # Un nodo ilegible no invalida el resto.
            logger.debug("Nodo UIA omitido en %s: %s", path, error)
            return
        nodes.append(node)
        if len(nodes) >= max_nodes:
            return
        try:
            children = control.GetChildren()
        except Exception:
            return
        for index, child in enumerate(children):
            if len(nodes) >= max_nodes:
                break
            self._visit(child, path + (index,), depth + 1, nodes, max_nodes)

    def _node(self, control: Any, path: tuple[int, ...]) -> RawNode:
        module = self.module()
        rectangle = control.BoundingRectangle
        role = normalize_role(control.ControlTypeName)
        name = str(control.Name or "")
        password = bool(control.IsPassword)
        value: str | None = None
        if not password:
            value_pattern = self._pattern(control, module.PatternId.ValuePattern)
            if value_pattern is not None:
                try:
                    value = str(value_pattern.Value or "")
                except Exception:
                    value = None
        return RawNode(
            path=path,
            role=role,
            name=name[:200],
            value=value,
            description="",
            automation_id=str(control.AutomationId or ""),
            bounds=Rect(
                int(rectangle.left),
                int(rectangle.top),
                max(0, int(rectangle.right - rectangle.left)),
                max(0, int(rectangle.bottom - rectangle.top)),
            ),
            enabled=bool(control.IsEnabled),
            focused=bool(control.HasKeyboardFocus),
            offscreen=bool(control.IsOffscreen),
            password=password,
            actions=self._actions(control, role),
            focusable=bool(control.IsKeyboardFocusable),
        )

    def _actions(self, control: Any, role: str) -> tuple[str, ...]:
        module = self.module()
        candidates = {
            "invoke": module.PatternId.InvokePattern,
            "value": module.PatternId.ValuePattern,
            "toggle": module.PatternId.TogglePattern,
            "select": module.PatternId.SelectionItemPattern,
            "expand": module.PatternId.ExpandCollapsePattern,
            "scroll": module.PatternId.ScrollPattern,
            "text": module.PatternId.TextPattern,
            "window": module.PatternId.WindowPattern,
        }
        actions: list[str] = []
        for name, pattern_id in candidates.items():
            try:
                if self._pattern(control, pattern_id) is not None:
                    actions.append(name)
            except Exception:
                continue
        if role in {"window", "pane"} and "window" not in actions:
            actions.append("focus")
        return tuple(actions)

    def _pattern(self, control: Any, pattern_id: int) -> Any | None:
        try:
            return control.GetPattern(pattern_id)
        except Exception:
            return None

    # --- Resolución ----------------------------------------------------
    def resolve(self, hwnd: int, record: Any) -> Any:
        module = self.module()
        try:
            control = module.ControlFromHandle(int(hwnd))
            for index in record.path:
                children = control.GetChildren()
                if index >= len(children):
                    raise IndexError(index)
                control = children[index]
            role = normalize_role(control.ControlTypeName)
            name = str(control.Name or "")
            automation_id = str(control.AutomationId or "")
        except Exception as error:
            raise ElementStale(
                "El elemento cambió o desapareció; inspecciona la ventana de nuevo."
            ) from error
        if (role, name, automation_id) != (
            record.role,
            record.name,
            record.automation_id,
        ):
            raise ElementStale(
                "La identidad del elemento ya no coincide con la instantánea; "
                "inspecciona la ventana de nuevo."
            )
        return control

    def element_info(self, control: Any, record: Any) -> "ElementInfo":
        """Estado actual de un control ya resuelto, sin recorrer el árbol."""
        from ...models import ElementInfo

        module = self.module()
        rectangle = control.BoundingRectangle
        password = bool(record.password)
        value: str | None = None
        if not password:
            pattern = self._pattern(control, module.PatternId.ValuePattern)
            if pattern is not None:
                try:
                    value = str(pattern.Value or "")
                except Exception:
                    value = None
        return ElementInfo(
            element_id=record.element_id,
            window_id=record.window_id,
            role=normalize_role(control.ControlTypeName),
            name=str(control.Name or "")[:200],
            value=value,
            bounds=Rect(
                int(rectangle.left),
                int(rectangle.top),
                max(0, int(rectangle.right - rectangle.left)),
                max(0, int(rectangle.bottom - rectangle.top)),
            ),
            enabled=bool(control.IsEnabled),
            focused=bool(control.HasKeyboardFocus),
            offscreen=bool(control.IsOffscreen),
            password=password,
            actions=tuple(record.actions),
            depth=max(0, len(record.path) - 1),
        )

    # --- Acciones semánticas -------------------------------------------
    def perform(self, control: Any, request: ActionRequest) -> str:
        """Ejecuta la acción mediante patrones; devuelve el patrón usado."""
        try:
            return self._perform_pattern(control, request)
        except PatternUnavailable:
            raise
        except Exception as error:
            # _ctypes.COMError / OSError en patrones UIA (p. ej. DoDefaultAction
            # sobre EditControl) indican que el patrón no es utilizable aquí.
            raise PatternUnavailable(
                f"El patrón UIA no pudo completar la acción: {type(error).__name__}: {error}"
            ) from error

    def _perform_pattern(self, control: Any, request: ActionRequest) -> str:
        module = self.module()
        action = request.kind
        if action in {ActionKind.CLICK, ActionKind.INVOKE, ActionKind.OPEN_MENU}:
            pattern = self._pattern(control, module.PatternId.InvokePattern)
            if pattern is not None:
                pattern.Invoke()
                return "invoke"
            pattern = self._pattern(control, module.PatternId.LegacyIAccessiblePattern)
            if pattern is not None:
                pattern.DoDefaultAction()
                return "legacy_default_action"
            raise PatternUnavailable("El control no expone Invoke ni acción por defecto.")

        if action in {ActionKind.DOUBLE_CLICK, ActionKind.RIGHT_CLICK}:
            pattern = self._pattern(control, module.PatternId.InvokePattern)
            if pattern is not None:
                pattern.Invoke()
                return "invoke"
            raise PatternUnavailable(
                "El doble clic y el clic derecho requieren entrada nativa en este control."
            )

        if action in {ActionKind.SET_VALUE, ActionKind.TYPE_TEXT}:
            if request.text is None:
                raise PatternUnavailable("La acción requiere texto.")
            pattern = self._pattern(control, module.PatternId.ValuePattern)
            if pattern is None:
                raise PatternUnavailable("El control no expone ValuePattern.")
            if bool(getattr(pattern, "IsReadOnly", False)):
                raise PatternUnavailable("El control es de solo lectura.")
            pattern.SetValue(str(request.text))
            return "value"

        if action is ActionKind.TOGGLE:
            pattern = self._pattern(control, module.PatternId.TogglePattern)
            if pattern is None:
                raise PatternUnavailable("El control no expone TogglePattern.")
            pattern.Toggle()
            return "toggle"

        if action is ActionKind.SELECT:
            pattern = self._pattern(control, module.PatternId.SelectionItemPattern)
            if pattern is None:
                raise PatternUnavailable("El control no expone SelectionItemPattern.")
            pattern.Select()
            return "selection_item"

        if action is ActionKind.EXPAND:
            pattern = self._pattern(control, module.PatternId.ExpandCollapsePattern)
            if pattern is None:
                raise PatternUnavailable("El control no expone ExpandCollapsePattern.")
            pattern.Expand()
            return "expand"

        if action is ActionKind.COLLAPSE:
            pattern = self._pattern(control, module.PatternId.ExpandCollapsePattern)
            if pattern is None:
                raise PatternUnavailable("El control no expone ExpandCollapsePattern.")
            pattern.Collapse()
            return "collapse"

        if action is ActionKind.FOCUS:
            control.SetFocus()
            return "focus"

        if action is ActionKind.RAISE:
            control.SetFocus()
            window_pattern = self._pattern(control, module.PatternId.WindowPattern)
            if window_pattern is not None:
                try:
                    window_pattern.SetWindowVisualState(1)  # Normal
                except Exception:
                    pass
            return "raise"

        if action is ActionKind.READ_TEXT:
            pattern = self._pattern(control, module.PatternId.TextPattern)
            if pattern is None:
                raise PatternUnavailable("El control no expone TextPattern.")
            return "text"

        if action is ActionKind.SCROLL:
            pattern = self._pattern(control, module.PatternId.ScrollPattern)
            if pattern is None:
                raise PatternUnavailable("El control no expone ScrollPattern.")
            amount = module.ScrollAmount
            direction = str(request.direction or "down").casefold()
            horizontal = amount.NoAmount
            vertical = amount.NoAmount
            if direction == "down":
                vertical = amount.LargeIncrement
            elif direction == "up":
                vertical = amount.LargeDecrement
            elif direction == "right":
                horizontal = amount.LargeIncrement
            elif direction == "left":
                horizontal = amount.LargeDecrement
            pattern.Scroll(horizontal, vertical)
            return "scroll"

        raise PatternUnavailable(f"Acción sin patrón semántico: {action.value}")

    def read_text(self, control: Any, *, limit: int = 6000) -> str:
        module = self.module()
        pattern = self._pattern(control, module.PatternId.TextPattern)
        if pattern is None:
            raise PatternUnavailable("El control no expone TextPattern.")
        try:
            return str(pattern.DocumentRange.GetText(-1) or "")[:limit]
        except Exception as error:
            raise PatternUnavailable(
                "No se pudo leer el texto del control con TextPattern."
            ) from error

    def focus(self, control: Any) -> bool:
        try:
            control.SetFocus()
            return bool(control.HasKeyboardFocus)
        except Exception:
            return False
