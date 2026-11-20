"""Geometría y conversión de coordenadas para escritorios multimonitor.

Windows entrega píxeles físicos con orígenes que pueden ser negativos cuando
un monitor está a la izquierda o arriba del principal. macOS mezcla puntos
lógicos (DIP) con píxeles de respaldo (Retina). Toda conversión del motor pasa
por este módulo para que el planificador nunca manipule dos espacios a la vez.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence


@dataclass(frozen=True)
class Rect:
    """Rectángulo en píxeles físicos (o puntos, según la plataforma)."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)

    @property
    def area(self) -> int:
        return max(0, self.width) * max(0, self.height)

    @property
    def is_empty(self) -> bool:
        return self.width <= 0 or self.height <= 0

    def contains_point(self, x: float, y: float) -> bool:
        return self.x <= x < self.right and self.y <= y < self.bottom

    def intersects(self, other: "Rect") -> bool:
        return (
            self.x < other.right
            and other.x < self.right
            and self.y < other.bottom
            and other.y < self.bottom
        )

    def intersection(self, other: "Rect") -> "Rect | None":
        left = max(self.x, other.x)
        top = max(self.y, other.y)
        right = min(self.right, other.right)
        bottom = min(self.bottom, other.bottom)
        if right <= left or bottom <= top:
            return None
        return Rect(left, top, right - left, bottom - top)

    def union(self, other: "Rect") -> "Rect":
        left = min(self.x, other.x)
        top = min(self.y, other.y)
        right = max(self.right, other.right)
        bottom = max(self.bottom, other.bottom)
        return Rect(left, top, right - left, bottom - top)

    def clamp(self, bounds: "Rect") -> "Rect":
        intersection = self.intersection(bounds)
        return intersection or Rect(bounds.x, bounds.y, 0, 0)

    def translated(self, dx: int, dy: int) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.width, self.height)

    def scaled(self, scale: float) -> "Rect":
        if scale <= 0:
            return Rect(self.x, self.y, 0, 0)
        return Rect(
            int(round(self.x * scale)),
            int(round(self.y * scale)),
            int(round(self.width * scale)),
            int(round(self.height * scale)),
        )

    def to_dict(self) -> dict[str, int]:
        return {
            "x": int(self.x),
            "y": int(self.y),
            "width": int(self.width),
            "height": int(self.height),
        }

    @classmethod
    def from_dict(cls, value: dict[str, object] | None) -> "Rect | None":
        if not isinstance(value, dict):
            return None
        try:
            return cls(
                int(value["x"]),
                int(value["y"]),
                int(value["width"]),
                int(value["height"]),
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass(frozen=True)
class MonitorInfo:
    """Monitor con su rectángulo nativo y su factor de escala."""

    index: int
    display_id: str
    name: str
    bounds: Rect
    work_area: Rect
    scale: float = 1.0
    is_primary: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "index": self.index,
            "display_id": self.display_id,
            "name": self.name,
            "bounds": self.bounds.to_dict(),
            "work_area": self.work_area.to_dict(),
            "scale": round(float(self.scale), 4),
            "is_primary": self.is_primary,
        }


class CoordinateMapper:
    """Conversión única entre píxeles de pantalla, capturas y coordenadas normalizadas."""

    @staticmethod
    def normalize(rect: Rect, x: float, y: float) -> tuple[float, float]:
        if rect.width <= 0 or rect.height <= 0:
            return (0.0, 0.0)
        return (
            _clamp((float(x) - rect.x) / rect.width),
            _clamp((float(y) - rect.y) / rect.height),
        )

    @staticmethod
    def denormalize(rect: Rect, nx: float, ny: float) -> tuple[int, int]:
        return (
            int(round(rect.x + _clamp(nx) * max(0, rect.width))),
            int(round(rect.y + _clamp(ny) * max(0, rect.height))),
        )

    @staticmethod
    def image_to_screen(
        point: tuple[float, float],
        image_size: tuple[int, int],
        capture_bounds: Rect,
    ) -> tuple[int, int]:
        """Convierte un punto de una captura (posiblemente reducida) a pantalla."""
        image_width, image_height = image_size
        if image_width <= 0 or image_height <= 0:
            raise ValueError("La captura no tiene dimensiones válidas.")
        scale_x = capture_bounds.width / image_width
        scale_y = capture_bounds.height / image_height
        return (
            int(round(capture_bounds.x + float(point[0]) * scale_x)),
            int(round(capture_bounds.y + float(point[1]) * scale_y)),
        )

    @staticmethod
    def screen_to_image(
        point: tuple[float, float],
        image_size: tuple[int, int],
        capture_bounds: Rect,
    ) -> tuple[int, int]:
        image_width, image_height = image_size
        if capture_bounds.width <= 0 or capture_bounds.height <= 0:
            raise ValueError("El área capturada no tiene dimensiones válidas.")
        return (
            int(round((float(point[0]) - capture_bounds.x) * image_width / capture_bounds.width)),
            int(round((float(point[1]) - capture_bounds.y) * image_height / capture_bounds.height)),
        )

    @staticmethod
    def monitor_for_point(
        monitors: Sequence[MonitorInfo],
        x: float,
        y: float,
    ) -> MonitorInfo | None:
        for monitor in monitors:
            if monitor.bounds.contains_point(x, y):
                return monitor
        return None

    @staticmethod
    def monitor_for_rect(
        monitors: Sequence[MonitorInfo],
        rect: Rect,
    ) -> MonitorInfo | None:
        best: MonitorInfo | None = None
        best_area = 0
        for monitor in monitors:
            intersection = rect.intersection(monitor.bounds)
            if intersection and intersection.area > best_area:
                best = monitor
                best_area = intersection.area
        return best

    @staticmethod
    def virtual_bounds(monitors: Iterable[MonitorInfo]) -> Rect:
        items = list(monitors)
        if not items:
            return Rect(0, 0, 0, 0)
        result = items[0].bounds
        for monitor in items[1:]:
            result = result.union(monitor.bounds)
        return result

    @staticmethod
    def to_dip(point: tuple[float, float], monitor: MonitorInfo) -> tuple[float, float]:
        """Convierte píxeles físicos del monitor a puntos lógicos (macOS/Electron)."""
        scale = monitor.scale if monitor.scale > 0 else 1.0
        return (
            (float(point[0]) - monitor.bounds.x) / scale + monitor.bounds.x / scale,
            (float(point[1]) - monitor.bounds.y) / scale + monitor.bounds.y / scale,
        )

    @staticmethod
    def from_dip(point: tuple[float, float], monitor: MonitorInfo) -> tuple[float, float]:
        scale = monitor.scale if monitor.scale > 0 else 1.0
        return (
            (float(point[0]) - monitor.bounds.x / scale) * scale + monitor.bounds.x,
            (float(point[1]) - monitor.bounds.y / scale) * scale + monitor.bounds.y,
        )


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))
