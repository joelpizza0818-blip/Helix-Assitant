"""Respaldo visual: huellas de captura y localización por OCR existente.

La vía visual no es el mecanismo principal. Solo se usa cuando la
accesibilidad no expone el control y el usuario autorizó una acción concreta.
No se añade un proveedor de IA nuevo: se reutiliza ``OCREngine`` del proyecto.
"""

from __future__ import annotations

import hashlib
import io
from typing import Any

from .coordinates import Rect


def image_digest(image_bytes: bytes) -> str:
    """Huella estable de una captura para detectar cambios."""
    return hashlib.sha256(image_bytes).hexdigest()


def region_hashes(image_bytes: bytes, *, grid: int = 4) -> tuple[str, ...]:
    """Huellas por celdas para un diff barato sin volver a comparar píxeles."""
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - Pillow es dependencia del proyecto
        return (image_digest(image_bytes),)
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            gray = image.convert("L")
            width, height = gray.size
            cells = max(1, min(8, int(grid)))
            hashes: list[str] = []
            for row in range(cells):
                for column in range(cells):
                    left = width * column // cells
                    top = height * row // cells
                    right = max(left + 1, width * (column + 1) // cells)
                    bottom = max(top + 1, height * (row + 1) // cells)
                    cell = gray.crop((left, top, right, bottom)).tobytes()
                    hashes.append(hashlib.sha256(cell).hexdigest()[:16])
            return tuple(hashes)
    except Exception:
        return (image_digest(image_bytes),)


def image_size(image_bytes: bytes) -> tuple[int, int]:
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover
        return (0, 0)
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            return (int(image.size[0]), int(image.size[1]))
    except Exception:
        return (0, 0)


def is_uniform_image(image_bytes: bytes, *, max_colors: int = 2) -> bool:
    """Detecta capturas vacías o casi monocromas.

    ``PrintWindow`` devuelve a veces una imagen válida pero en blanco en
    ventanas aceleradas por GPU. Esta comprobación permite intentar una
    captura de respaldo sin cambiar el mecanismo principal.
    """
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover
        return False
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            sample = image.convert("RGB")
            sample.thumbnail((64, 64))
            colors = sample.getcolors(maxcolors=max(2, int(max_colors)))
            if colors is None:
                # getcolors devuelve None cuando hay más colores que el límite.
                return False
            return len(colors) <= max(1, int(max_colors))
    except Exception:
        return False


class VisualTextLocator:
    """Localiza texto dentro de una captura usando el OCR del proyecto."""

    def __init__(self, ocr_engine: Any | None = None) -> None:
        self._ocr_engine = ocr_engine

    def _engine(self) -> Any | None:
        if self._ocr_engine is not None:
            return self._ocr_engine
        try:
            from ..perception.ocr_engine import OCREngine

            self._ocr_engine = OCREngine()
        except Exception:
            self._ocr_engine = None
        return self._ocr_engine

    def locate(self, image_bytes: bytes, text: str) -> tuple[int, int] | None:
        engine = self._engine()
        if engine is None or not text:
            return None
        try:
            return engine.find_text(image_bytes, text)
        except Exception:
            return None

    def locate_rect(
        self,
        image_bytes: bytes,
        text: str,
        *,
        capture_bounds: Rect,
    ) -> Rect | None:
        point = self.locate(image_bytes, text)
        if point is None:
            return None
        width, height = image_size(image_bytes)
        if width <= 0 or height <= 0 or capture_bounds.is_empty:
            return None
        scale_x = capture_bounds.width / width
        scale_y = capture_bounds.height / height
        # El OCR devuelve el centro del texto; se estima una caja pequeña.
        box_width = max(8, int(round(120 * scale_x)))
        box_height = max(8, int(round(28 * scale_y)))
        center_x = int(round(capture_bounds.x + point[0] * scale_x))
        center_y = int(round(capture_bounds.y + point[1] * scale_y))
        return Rect(
            center_x - box_width // 2,
            center_y - box_height // 2,
            box_width,
            box_height,
        )

    def visible(self, image_bytes: bytes, text: str) -> bool | None:
        if self._engine() is None:
            return None
        return self.locate(image_bytes, text) is not None
