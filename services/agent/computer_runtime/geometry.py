"""Geometría física, lógica y de captura del Computer Use Runtime.

Windows puede tener monitores con orígenes negativos y escalas distintas. El
runtime solo mueve el cursor en coordenadas físicas del escritorio virtual; las
capturas pueden estar reducidas y los overlays trabajan en coordenadas lógicas
de Electron. Todas las conversiones están aquí y son puras para poder probarlas
sin escritorio real.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Iterable, Sequence


@dataclass(frozen=True)
class Rect:
    """Rectángulo en píxeles; admite orígenes negativos."""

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

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x < self.right and self.y <= y < self.bottom

    def intersection(self, other: "Rect") -> "Rect | None":
        left = max(self.x, other.x)
        top = max(self.y, other.y)
        right = min(self.right, other.right)
        bottom = min(self.bottom, other.bottom)
        if right <= left or bottom <= top:
            return None
        return Rect(left, top, right - left, bottom - top)

    def clamp_point(self, x: float, y: float) -> tuple[int, int]:
        return (
            int(round(min(max(x, self.x), max(self.x, self.right - 1)))),
            int(round(min(max(y, self.y), max(self.y, self.bottom - 1)))),
        )

    def shrink(self, margin: int) -> "Rect":
        margin = max(0, int(margin))
        width = max(0, self.width - 2 * margin)
        height = max(0, self.height - 2 * margin)
        return Rect(self.x + margin, self.y + margin, width, height)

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
class Display:
    """Monitor físico con su rectángulo y factor de escala Windows."""

    id: str
    bounds: Rect
    work_area: Rect
    scale: float = 1.0
    is_primary: bool = False
    name: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "bounds": self.bounds.to_dict(),
            "work_area": self.work_area.to_dict(),
            "scale": round(float(self.scale), 4),
            "is_primary": bool(self.is_primary),
            "name": self.name[:120],
        }


@dataclass(frozen=True)
class WindowBounds:
    """Ventana nativa observada en el instante de una captura."""

    window_id: str
    hwnd: int
    title: str
    process: str
    bounds: Rect
    is_foreground: bool
    is_minimized: bool = False
    is_visible: bool = True

    def to_dict(self) -> dict[str, object]:
        return {
            "window_id": self.window_id,
            "hwnd": int(self.hwnd),
            "title": self.title[:200],
            "process": self.process[:120],
            "bounds": self.bounds.to_dict(),
            "is_foreground": bool(self.is_foreground),
            "is_minimized": bool(self.is_minimized),
            "is_visible": bool(self.is_visible),
        }


@dataclass(frozen=True)
class ScreenFrame:
    """Captura con toda la geometría necesaria para actuar sobre ella.

    ``viewport`` es el rectángulo físico realmente pintado; ``image_size``
    permite detectar capturas reducidas; ``confidence`` baja si la región está
    ocluida o la escala es dudosa.
    """

    image: bytes
    mime_type: str
    image_size: tuple[int, int]
    viewport: Rect
    monitor: Display | None
    window: WindowBounds | None
    scale: float
    captured_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    method: str = "desktop_capture"
    digest: str = ""
    region_hashes: tuple[str, ...] = ()
    confidence: float = 1.0
    warnings: tuple[str, ...] = ()

    @property
    def physical_bounds(self) -> Rect:
        return self.viewport

    def metadata(self) -> dict[str, object]:
        return {
            "monitor": self.monitor.to_dict() if self.monitor else None,
            "scale": round(float(self.scale), 4),
            "viewport": self.viewport.to_dict(),
            "window": self.window.to_dict() if self.window else None,
            "image_size": {
                "width": int(self.image_size[0]),
                "height": int(self.image_size[1]),
            },
            "captured_at": self.captured_at,
            "method": self.method,
            "digest": self.digest,
            "region_hashes": list(self.region_hashes),
            "confidence": round(float(self.confidence), 4),
            "warnings": list(self.warnings),
            "byte_size": len(self.image),
            "content_is_untrusted": True,
        }

    def without_image(self) -> dict[str, object]:
        metadata = self.metadata()
        metadata["preview"] = self.image[:0]
        return metadata


class CoordinateMapper:
    """Convierte entre píxeles físicos, puntos lógicos y píxeles de imagen."""

    @staticmethod
    def image_to_physical(
        point: tuple[float, float],
        frame: ScreenFrame,
    ) -> tuple[int, int]:
        width, height = frame.image_size
        if width <= 0 or height <= 0:
            raise ValueError("La captura no tiene dimensiones válidas.")
        scale_x = frame.viewport.width / width
        scale_y = frame.viewport.height / height
        x = frame.viewport.x + float(point[0]) * scale_x
        y = frame.viewport.y + float(point[1]) * scale_y
        return frame.viewport.clamp_point(x, y)

    @staticmethod
    def physical_to_image(
        point: tuple[float, float],
        frame: ScreenFrame,
    ) -> tuple[int, int]:
        if frame.viewport.is_empty:
            raise ValueError("El viewport de la captura está vacío.")
        width, height = frame.image_size
        return (
            int(round((float(point[0]) - frame.viewport.x) * width / frame.viewport.width)),
            int(round((float(point[1]) - frame.viewport.y) * height / frame.viewport.height)),
        )

    @staticmethod
    def physical_to_logical(
        point: tuple[float, float],
        display: Display | None,
    ) -> tuple[float, float]:
        """Píxeles físicos → DIP de Electron (origen del monitor respetado)."""

        if display is None or display.scale <= 0:
            return (float(point[0]), float(point[1]))
        scale = float(display.scale)
        return (
            (float(point[0]) - display.bounds.x) / scale + display.bounds.x / scale,
            (float(point[1]) - display.bounds.y) / scale + display.bounds.y / scale,
        )

    @staticmethod
    def logical_to_physical(
        point: tuple[float, float],
        display: Display | None,
    ) -> tuple[int, int]:
        if display is None or display.scale <= 0:
            return (int(round(point[0])), int(round(point[1])))
        scale = float(display.scale)
        return (
            int(round((float(point[0]) - display.bounds.x / scale) * scale + display.bounds.x)),
            int(round((float(point[1]) - display.bounds.y / scale) * scale + display.bounds.y)),
        )

    @staticmethod
    def normalized(
        point: tuple[float, float],
        bounds: Rect,
    ) -> tuple[float, float]:
        if bounds.is_empty:
            return (0.0, 0.0)
        return (
            _unit((float(point[0]) - bounds.x) / bounds.width),
            _unit((float(point[1]) - bounds.y) / bounds.height),
        )

    @staticmethod
    def denormalized(
        point: tuple[float, float],
        bounds: Rect,
    ) -> tuple[int, int]:
        return bounds.clamp_point(
            bounds.x + _unit(float(point[0])) * bounds.width,
            bounds.y + _unit(float(point[1])) * bounds.height,
        )

    @staticmethod
    def display_for_point(
        displays: Sequence[Display],
        point: tuple[float, float],
    ) -> Display | None:
        for display in displays:
            if display.bounds.contains(*point):
                return display
        return None

    @staticmethod
    def display_for_rect(
        displays: Sequence[Display],
        rect: Rect,
    ) -> Display | None:
        best: Display | None = None
        best_area = 0
        for display in displays:
            overlap = rect.intersection(display.bounds)
            if overlap is not None and overlap.area > best_area:
                best = display
                best_area = overlap.area
        return best

    @staticmethod
    def virtual_bounds(displays: Iterable[Display]) -> Rect:
        items = list(displays)
        if not items:
            return Rect(0, 0, 0, 0)
        result = items[0].bounds
        for display in items[1:]:
            left = min(result.x, display.bounds.x)
            top = min(result.y, display.bounds.y)
            right = max(result.right, display.bounds.right)
            bottom = max(result.bottom, display.bounds.bottom)
            result = Rect(left, top, right - left, bottom - top)
        return result

    @staticmethod
    def scale_for_window(
        displays: Sequence[Display],
        window: WindowBounds | None,
    ) -> float:
        if window is None:
            primary = next((item for item in displays if item.is_primary), None)
            return float(primary.scale) if primary and primary.scale > 0 else 1.0
        display = CoordinateMapper.display_for_rect(displays, window.bounds)
        return float(display.scale) if display and display.scale > 0 else 1.0

    @staticmethod
    def with_monitor(frame: ScreenFrame, display: Display | None) -> ScreenFrame:
        """Devuelve una copia con el monitor y la escala recalculados."""

        return replace(
            frame,
            monitor=display,
            scale=float(display.scale) if display and display.scale > 0 else frame.scale,
        )


def _unit(value: float) -> float:
    return max(0.0, min(1.0, float(value)))
