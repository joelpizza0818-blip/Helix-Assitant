"""Construcción de payloads para el overlay Electron de HELIX.

El motor no dibuja nada por sí mismo: produce un payload validado y acotado que
el proceso Electron convierte en un cursor virtual y un resaltado, sin mover el
cursor físico ni robar el foco. El resaltado permite señalar el elemento
objetivo cuando la acción fue semántica y el puntero real nunca se movió.
"""

from __future__ import annotations

from typing import Any

from .coordinates import MonitorInfo, Rect
from .models import WindowInfo

_MAX_LABEL = 64


def cursor_payload(
    window: WindowInfo | None,
    *,
    point: tuple[float, float] | None,
    action: str,
    clicked: bool = False,
    visible: bool = True,
    backend: str = "computer_use",
    monitor: MonitorInfo | None = None,
) -> dict[str, Any]:
    """Payload de cursor virtual relativo a los límites de la ventana."""
    bounds = window.bounds if window is not None else (monitor.bounds if monitor else None)
    if point is not None and bounds is not None and not bounds.is_empty:
        x = _clamp01((float(point[0]) - bounds.x) / max(1, bounds.width))
        y = _clamp01((float(point[1]) - bounds.y) / max(1, bounds.height))
    else:
        x, y = 0.5, 0.5
    payload: dict[str, Any] = {
        "desktop_backend": backend,
        "virtual_cursor": {
            "x": round(x, 6),
            "y": round(y, 6),
            "visible": bool(visible),
        },
        "cursor_action": str(action or "")[:_MAX_LABEL],
        "cursor_clicked": bool(clicked),
    }
    if bounds is not None and not bounds.is_empty:
        payload["screen_bounds"] = {
            "left": int(bounds.x),
            "top": int(bounds.y),
            "width": int(bounds.width),
            "height": int(bounds.height),
        }
    return payload


def highlight_payload(
    *,
    rect: Rect | None,
    window: WindowInfo | None,
    label: str = "",
    visible: bool = True,
) -> dict[str, Any]:
    """Payload de resaltado en coordenadas normalizadas de la ventana."""
    if rect is None or window is None or window.bounds.is_empty or rect.is_empty:
        return {"overlay_highlight": None}
    bounds = window.bounds
    left = _clamp01((rect.x - bounds.x) / max(1, bounds.width))
    top = _clamp01((rect.y - bounds.y) / max(1, bounds.height))
    right = _clamp01((rect.right - bounds.x) / max(1, bounds.width))
    bottom = _clamp01((rect.bottom - bounds.y) / max(1, bounds.height))
    width = max(0.0, right - left)
    height = max(0.0, bottom - top)
    if width <= 0.0 or height <= 0.0:
        return {"overlay_highlight": None}
    return {
        "overlay_highlight": {
            "x": round(left, 6),
            "y": round(top, 6),
            "width": round(width, 6),
            "height": round(height, 6),
            "label": str(label or "")[:_MAX_LABEL],
            "visible": bool(visible),
        }
    }


def merge_overlay(*payloads: dict[str, Any] | None) -> dict[str, Any]:
    """Combina payloads descartando valores nulos."""
    merged: dict[str, Any] = {}
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        for key, value in payload.items():
            if value is None:
                continue
            merged[key] = value
    return merged


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))
