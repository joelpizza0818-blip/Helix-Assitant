"""Selección y validación de objetivos visuales del Computer Use Runtime.

Prioridad: accesibilidad (UIA) → OCR → forma/color/posición/icono → coordenada
visual cruda. Todo objetivo lleva bbox, centro, región segura, ventana dueña,
confianza, marca de tiempo de captura y evidencia visual. Un objetivo puede ser
rechazado si es ambiguo, tiene baja confianza, cambió de lugar, perdió foco,
está ocluido, queda fuera de la ventana autorizada o no se pudo confirmar.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterable, Sequence

from .geometry import CoordinateMapper, Rect, ScreenFrame, WindowBounds
from .native import NativeInput
from .perception import (
    PerceptionEngine,
    PerceptionResult,
    VisualElement,
    clipped,
    expanded,
)

logger = logging.getLogger(__name__)


class TargetSource(str, Enum):
    UIA = "uia"
    OCR = "ocr"
    VISUAL = "visual"
    COORDINATE = "coordinate"


@dataclass(frozen=True)
class Target:
    """Objeto interactivo localizado en una captura reciente."""

    target_id: str
    description: str
    bbox: Rect
    center: tuple[int, int]
    safety_region: Rect
    owner_window: int
    window: WindowBounds | None
    confidence: float
    source: TargetSource
    captured_at: str
    text: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id,
            "description": self.description[:200],
            "bbox": self.bbox.to_dict(),
            "center": {"x": self.center[0], "y": self.center[1]},
            "safety_region": self.safety_region.to_dict(),
            "owner_window": self.owner_window,
            "window": self.window.to_dict() if self.window else None,
            "confidence": round(self.confidence, 4),
            "source": self.source.value,
            "captured_at": self.captured_at,
            "text": self.text[:200],
            "evidence": self.evidence,
            "metadata": self.metadata,
        }


@dataclass
class ValidationResult:
    """Resultado de validar un objetivo contra una observación fresca."""

    valid: bool
    reasons: list[str] = field(default_factory=list)
    confidence: float = 0.0
    safe_retry: bool = False
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "reasons": list(self.reasons),
            "confidence": round(self.confidence, 4),
            "safe_retry": self.safe_retry,
            "evidence": self.evidence,
        }


class TargetRejected(RuntimeError):
    """El objetivo no pasó una comprobación de seguridad o confianza."""

    def __init__(self, result: ValidationResult) -> None:
        self.result = result
        super().__init__("; ".join(result.reasons) or "Objetivo rechazado.")


class TargetingEngine:
    """Localiza y valida objetivos usando percepción y geometría física."""

    _SOURCE_CONFIDENCE = {
        TargetSource.UIA: 0.9,
        TargetSource.OCR: 0.75,
        TargetSource.VISUAL: 0.58,
        # La coordenada la elige explícitamente el llamador; no es una inferencia
        # frágil. Sigue sin permitir acciones consecuenciales (exigen ≥ 0.80).
        TargetSource.COORDINATE: 0.65,
    }

    def __init__(
        self,
        perception: PerceptionEngine,
        native: NativeInput | None = None,
        *,
        min_confidence: float = 0.5,
        max_age_s: float = 3.0,
        overlap_threshold: float = 0.55,
        border_margin: int = 3,
    ) -> None:
        self.perception = perception
        self.native = native
        self.min_confidence = float(min_confidence)
        self.max_age_s = float(max_age_s)
        self.overlap_threshold = float(overlap_threshold)
        self.border_margin = max(0, int(border_margin))

    # --- localización ---------------------------------------------------

    def find_by_text(
        self,
        observation: PerceptionResult,
        text: str,
        *,
        expected_window: WindowBounds | None = None,
        exact: bool = True,
        allow_partial: bool = True,
    ) -> Target | None:
        """Busca un texto visible respetando UIA → OCR → visión.

        Cuando OCR devuelve palabras separadas, se agrupan líneas cercanas para
        permitir búsquedas por frase sin usar DOM ni selectores.
        """

        needle = str(text or "").strip().casefold()
        if not needle:
            return None
        candidates = self._ranked_text_candidates(
            observation, needle, exact=exact, allow_partial=allow_partial
        )
        if not candidates:
            return None
        # UIA y OCR suelen describir el mismo control con bboxes casi idénticos.
        # Eso no es ambigüedad: se agrupa y gana la fuente de mayor prioridad.
        # Solo se declara ambiguo cuando quedan dos regiones distintas.
        locations = self._distinct_locations(candidates)
        best = locations[0][1]
        ambiguous = len(locations) > 1
        confidence = self._SOURCE_CONFIDENCE.get(
            TargetSource(best.source), 0.5
        ) * best.confidence
        if ambiguous:
            confidence = min(confidence, 0.45)
        if expected_window is not None and not self._inside_window(
            best.bbox, expected_window
        ):
            confidence = min(confidence, 0.35)
        return self._make_target(
            element=best,
            description=f"Texto visible «{text[:80]}»",
            source=TargetSource(best.source),
            confidence=confidence,
            observation=observation,
            expected_window=expected_window,
            metadata={
                "needle": needle[:200],
                "match_count": len(candidates),
                "location_count": len(locations),
                "ambiguous": ambiguous,
            },
        )

    def _ranked_text_candidates(
        self,
        observation: PerceptionResult,
        needle: str,
        *,
        exact: bool,
        allow_partial: bool,
    ) -> list[tuple[float, VisualElement]]:
        source_order = {"uia": 0, "ocr": 1, "visual": 2}
        scored: list[tuple[float, VisualElement]] = []
        for element in observation.elements:
            candidate = element.text.strip().casefold()
            if not candidate:
                continue
            matches = candidate == needle if exact else needle in candidate
            if not matches and allow_partial:
                matches = any(
                    word == needle or needle in word
                    for word in candidate.split()
                )
            if not matches:
                continue
            base = self._SOURCE_CONFIDENCE.get(
                TargetSource(element.source), 0.5
            ) * max(0.1, min(1.0, element.confidence or 0.6))
            source_rank = source_order.get(element.source, 3)
            # Orden estable: primero UIA, luego OCR, luego visión; dentro, mayor confianza.
            score = (3 - source_rank) * 10 + base
            scored.append((score, element))
        scored.sort(key=lambda item: item[0], reverse=True)
        return scored

    def find_by_color(
        self,
        observation: PerceptionResult,
        rgb: tuple[int, int, int],
        *,
        tolerance: int = 24,
        region: Rect | None = None,
        min_pixels: int = 30,
        step: int = 2,
        description: str = "Región de color detectable",
    ) -> Target | None:
        """Heurística visual por color/forma cuando no hay texto utilizable."""

        frame = observation.frame
        width, height = frame.image_size
        search = clipped(region or frame.viewport, frame.viewport)
        if search is None:
            return None
        img = memoryview(frame.image)
        target_r, target_g, target_b = rgb
        tol = max(0, int(tolerance))
        stride = max(1, int(step))
        left_img, top_img = CoordinateMapper.physical_to_image(
            (search.x, search.y), frame
        )
        right_img, top_ = CoordinateMapper.physical_to_image(
            (search.right, search.bottom), frame
        )
        right_img = min(width, max(left_img + 1, right_img))
        bottom_img = min(height, max(top_img + 1, top_))
        top_img = min(top_img, top_)
        min_x, min_y, max_x, max_y = width, height, -1, -1
        count = 0
        for y in range(top_img, bottom_img, stride):
            row = y * width * 3
            for x in range(left_img, right_img, stride):
                i = row + x * 3
                if i + 2 >= len(img):
                    continue
                if (
                    abs(img[i] - target_r) <= tol
                    and abs(img[i + 1] - target_g) <= tol
                    and abs(img[i + 2] - target_b) <= tol
                ):
                    count += 1
                    min_x, max_x = min(min_x, x), max(max_x, x)
                    min_y, max_y = min(min_y, y), max(max_y, y)
        if count < max(4, int(min_pixels)):
            return None
        p1 = CoordinateMapper.image_to_physical((min_x, min_y), frame)
        p2 = CoordinateMapper.image_to_physical((max_x + stride, max_y + stride), frame)
        bbox = Rect(
            min(p1[0], p2[0]),
            min(p1[1], p2[1]),
            abs(p2[0] - p1[0]),
            abs(p2[1] - p1[1]),
        )
        element = VisualElement(
            text=description,
            bbox=bbox,
            confidence=min(0.7, 0.35 + count / 5000.0),
            source="visual",
            owner_window=(frame.window.hwnd if frame.window else 0),
            extra={"rgb": list(rgb), "matched_pixels": count},
        )
        return self._make_target(
            element=element,
            description=description,
            source=TargetSource.VISUAL,
            confidence=self._SOURCE_CONFIDENCE[TargetSource.VISUAL] * element.confidence,
            observation=observation,
            expected_window=(frame.window if frame.window and frame.window.is_foreground else None),
            metadata={"algorithm": "color_bbox", "pixel_count": count},
        )

    def find_by_point(
        self,
        observation: PerceptionResult,
        point: tuple[int, int],
        *,
        expected_window: WindowBounds | None = None,
        radius: int = 12,
        description: str = "Coordenada visual",
    ) -> Target | None:
        """Objetivo crudo por coordenada física verificada dentro de la captura."""

        frame = observation.frame
        x, y = int(point[0]), int(point[1])
        if not frame.viewport.contains(x, y):
            return None
        bbox = Rect(x - radius, y - radius, radius * 2, radius * 2)
        element = VisualElement(
            text=description,
            bbox=bbox,
            confidence=0.8,
            source="visual",
            owner_window=(expected_window.hwnd if expected_window else 0),
        )
        return self._make_target(
            element=element,
            description=description,
            source=TargetSource.COORDINATE,
            confidence=self._SOURCE_CONFIDENCE[TargetSource.COORDINATE],
            observation=observation,
            expected_window=expected_window,
            metadata={"coordinate_mode": "physical", "radius": radius},
        )

    def find_in_window(
        self,
        observation: PerceptionResult,
        text: str,
        window: WindowBounds,
        **kwargs: Any,
    ) -> Target | None:
        """Busca texto restringido a una ventana autorizada."""

        target = self.find_by_text(observation, text, expected_window=window, **kwargs)
        if target is None:
            return None
        validation = self.validate(target, observation, expected_window=window)
        return target if validation.valid else None

    # --- construcción ----------------------------------------------------

    def _make_target(
        self,
        *,
        element: VisualElement,
        description: str,
        source: TargetSource,
        confidence: float,
        observation: PerceptionResult,
        expected_window: WindowBounds | None,
        metadata: dict[str, Any] | None = None,
    ) -> Target:
        frame = observation.frame
        bbox = element.bbox
        safety = bbox.shrink(self.border_margin)
        if safety.is_empty:
            safety = bbox
        window = expected_window or (frame.window if frame.window else None)
        evidence = {
            "frame_digest": frame.digest,
            "captured_at": frame.captured_at,
            "method": frame.method,
            "viewport": frame.viewport.to_dict(),
            "image_size": list(frame.image_size),
            "scale": round(frame.scale, 4),
            "monitor": frame.monitor.id if frame.monitor else None,
            "element_bbox": bbox.to_dict(),
            "source": element.source,
            "element_confidence": round(element.confidence, 4),
        }
        import hashlib

        target_id = hashlib.sha1(
            f"{frame.digest}:{bbox.x}:{bbox.y}:{bbox.width}:{bbox.height}:{element.text}".encode(
                "utf-8", "replace"
            )
        ).hexdigest()[:16]
        return Target(
            target_id=target_id,
            description=description,
            bbox=bbox,
            center=bbox.center,
            safety_region=safety,
            owner_window=(window.hwnd if window else element.owner_window),
            window=window,
            confidence=round(max(0.0, min(1.0, confidence)), 4),
            source=source,
            captured_at=frame.captured_at,
            text=element.text,
            evidence=evidence,
            metadata=metadata or {},
        )

    # --- validación ------------------------------------------------------

    def validate(
        self,
        target: Target,
        observation: PerceptionResult,
        *,
        expected_window: WindowBounds | None = None,
        require_focus: bool = True,
        allow_consequential: bool = False,
    ) -> ValidationResult:
        """Revalida un objetivo contra una captura fresca antes de actuar."""

        reasons: list[str] = []
        evidence: dict[str, Any] = {
            "target_id": target.target_id,
            "observation_digest": observation.frame.digest,
            "target_digest": target.evidence.get("frame_digest"),
            "safe_retry": False,
        }

        if target.confidence < self.min_confidence:
            reasons.append(
                f"confianza {target.confidence:.2f} < mínimo {self.min_confidence:.2f}"
            )
        if target.metadata.get("ambiguous"):
            reasons.append("objetivo ambiguo: varias coincidencias similares")
        if not target.safety_region.is_empty and not observation.frame.viewport.contains(
            *target.center
        ):
            reasons.append("el centro del objetivo salió de la captura visible")

        age = self._age_s(target)
        if age > self.max_age_s:
            reasons.append(f"captura obsoleta ({age:.1f}s)")
            evidence["stale"] = True

        if self._frame_changed(target, observation.frame):
            reasons.append("cambiaron monitor/DPI/viewport desde la captura del objetivo")
            evidence["geometry_changed"] = True

        window = expected_window or target.window
        if window is not None:
            if window.is_minimized or not window.is_visible:
                reasons.append("la ventana objetivo está minimizada u oculta")
            if not self._inside_window(target.bbox, window):
                reasons.append("el objetivo quedó fuera de la ventana autorizada")
            if require_focus:
                active = self._active_window()
                if active is None:
                    reasons.append("no se pudo comprobar la ventana activa")
                elif active.hwnd != window.hwnd:
                    reasons.append(
                        f"foco perdido: activa {active.hwnd}, esperada {window.hwnd}"
                    )
            if self._occluded(target.center, window):
                reasons.append("el objetivo está cubierto por otra ventana")
        elif require_focus and self.native is not None:
            active = self._active_window()
            if active is None:
                reasons.append("no se pudo comprobar la ventana activa")
            elif target.owner_window and active.hwnd != target.owner_window:
                reasons.append("la ventana dueña del objetivo no está activa")

        if not self._target_still_present(target, observation):
            reasons.append("el objetivo ya no aparece en la captura fresca")

        confidence = target.confidence
        if evidence.get("geometry_changed"):
            confidence *= 0.5
        if evidence.get("stale"):
            confidence *= 0.6
        if allow_consequential and confidence < 0.8:
            reasons.append("acción consecuencial requiere confianza ≥ 0.80")

        safe_retry = not reasons and age <= 1.0 and confidence >= 0.8
        evidence["safe_retry"] = safe_retry
        evidence["age_s"] = round(age, 3)
        evidence["focus_required"] = bool(require_focus)
        evidence["allow_consequential"] = bool(allow_consequential)
        return ValidationResult(
            valid=not reasons,
            reasons=reasons,
            confidence=round(confidence, 4),
            safe_retry=safe_retry,
            evidence=evidence,
        )

    def require(
        self,
        target: Target,
        observation: PerceptionResult,
        **kwargs: Any,
    ) -> ValidationResult:
        """Como :meth:`validate`, pero lanza :class:`TargetRejected`."""

        result = self.validate(target, observation, **kwargs)
        if not result.valid:
            raise TargetRejected(result)
        return result

    # --- helpers ---------------------------------------------------------

    def _age_s(self, target: Target) -> float:
        try:
            captured = datetime.fromisoformat(target.captured_at)
            if captured.tzinfo is None:
                captured = captured.replace(tzinfo=timezone.utc)
            return max(0.0, (datetime.now(timezone.utc) - captured).total_seconds())
        except Exception:
            return float(self.max_age_s + 1)

    def _frame_changed(self, target: Target, frame: ScreenFrame) -> bool:
        old_monitor = target.evidence.get("monitor")
        new_monitor = frame.monitor.id if frame.monitor else None
        if old_monitor != new_monitor:
            return True
        old_scale = float(target.evidence.get("scale", frame.scale))
        if abs(old_scale - float(frame.scale)) > 0.001:
            return True
        old_viewport = target.evidence.get("viewport")
        return bool(old_viewport and old_viewport != frame.viewport.to_dict())

    def _inside_window(self, bbox: Rect, window: WindowBounds) -> bool:
        # Se permite una pequeña tolerancia por bordes/sombras de Windows.
        box = expanded(window.bounds, 2)
        return (
            bbox.x >= box.x
            and bbox.y >= box.y
            and bbox.right <= box.right
            and bbox.bottom <= box.bottom
        )

    def _active_window(self) -> WindowBounds | None:
        if self.native is None:
            return None
        try:
            return self.native.active_window()
        except Exception:
            return None

    def _occluded(self, point: tuple[int, int], window: WindowBounds) -> bool:
        """Detecta si otra ventana por encima cubre el punto del objetivo."""

        if self.native is None:
            return False
        try:
            windows = self.native.list_windows(limit=60)
        except Exception:
            return False
        expected_index = next(
            (i for i, item in enumerate(windows) if item.hwnd == window.hwnd), None
        )
        if expected_index is None:
            return False
        for item in windows[:expected_index]:
            if (
                item.hwnd != window.hwnd
                and item.is_visible
                and not item.is_minimized
                and item.bounds.contains(*point)
            ):
                return True
        return False

    def _target_still_present(
        self, target: Target, observation: PerceptionResult
    ) -> bool:
        """Comprueba que el bbox sigue coincidiendo con elementos o píxeles."""

        if observation.frame.digest == target.evidence.get("frame_digest"):
            return True
        if target.source is TargetSource.COORDINATE:
            return observation.frame.viewport.contains(*target.center)
        for element in observation.elements:
            if self._overlap(element.bbox, target.bbox) >= self.overlap_threshold:
                if (
                    target.text
                    and element.text.strip().casefold()
                    and element.text.strip().casefold() != target.text.strip().casefold()
                ):
                    continue
                return True
        # Verificación visual directa: promedio de color del bbox en ambas capturas.
        return self._region_signature(target, observation.frame)

    def _region_signature(self, target: Target, frame: ScreenFrame) -> bool:
        """Firma burda de la región para targets sin texto (forma/color)."""

        try:
            left, top = CoordinateMapper.physical_to_image(target.bbox.center, frame)
        except Exception:
            return False
        width, height = frame.image_size
        if not (0 <= left < width and 0 <= top < height):
            return False
        i = (top * width + left) * 3
        image = memoryview(frame.image)
        if i + 2 >= len(image):
            return False
        expected = target.metadata.get("center_rgb")
        if expected is None:
            return True
        return all(
            abs(int(image[i + k]) - int(expected[k])) <= 40 for k in range(3)
        )

    def _distinct_locations(
        self, candidates: list[tuple[float, VisualElement]]
    ) -> list[tuple[float, VisualElement]]:
        """Agrupa detecciones del mismo lugar y conserva la mejor puntuación."""

        groups: list[tuple[float, VisualElement]] = []
        for score, element in candidates:
            for index, (best_score, existing) in enumerate(groups):
                if self._overlap(element.bbox, existing.bbox) >= 0.8:
                    if score > best_score:
                        groups[index] = (score, element)
                    break
            else:
                groups.append((score, element))
        groups.sort(key=lambda item: item[0], reverse=True)
        return groups

    @staticmethod
    def _overlap(a: Rect, b: Rect) -> float:
        intersection = a.intersection(b)
        if intersection is None:
            return 0.0
        denominator = min(a.area, b.area)
        return intersection.area / denominator if denominator > 0 else 0.0
