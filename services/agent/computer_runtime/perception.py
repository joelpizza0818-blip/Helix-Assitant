"""Percepción de pantalla para Computer Use Runtime.

Captura siempre el *píxel pintado* (mss / GDI), nunca DOM ni snapshots de un
framework web. Expone metadatos completos de captura para que la capa de
targeting detecte cambios de monitor, DPI, ventana, foco o escala antes de
reutilizar coordenadas.

OCR y UIA son opcionales: si no están disponibles, la percepción visual sigue
siendo funcional. El contenido leído de pantalla se marca siempre como no
confiable (``content_is_untrusted=True``).
"""

from __future__ import annotations

import hashlib
import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Sequence

from .geometry import CoordinateMapper, Display, Rect, ScreenFrame, WindowBounds

logger = logging.getLogger(__name__)


def rect_from_edges(left: int, top: int, right: int, bottom: int) -> Rect:
    """Construye :class:`Rect` a partir de bordes izquierdo/superior/derecho/inferior."""

    return Rect(int(left), int(top), int(right - left), int(bottom - top))


def expanded(rect: Rect, margin: int) -> Rect:
    margin = max(0, int(margin))
    return Rect(
        rect.x - margin,
        rect.y - margin,
        rect.width + 2 * margin,
        rect.height + 2 * margin,
    )


def clipped(rect: Rect, bounds: Rect) -> Rect | None:
    """Intersección que devuelve ``None`` si no hay área visible."""

    return rect.intersection(bounds)


@dataclass(frozen=True)
class VisualElement:
    """Elemento visible detectado por OCR, accesibilidad o heurística visual."""

    text: str
    bbox: Rect
    confidence: float = 0.0
    source: str = "visual"  # ocr | uia | visual
    owner_window: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def center(self) -> tuple[int, int]:
        return self.bbox.center


@dataclass(frozen=True)
class UIAElement:
    """Elemento de accesibilidad (Win32 UIA cuando está disponible)."""

    name: str
    control_type: str
    bbox: Rect
    automation_id: str = ""
    enabled: bool = True
    focusable: bool = False
    has_keyboard_focus: bool = False
    is_password: bool = False
    is_read_only: bool = False
    value: str = ""
    owner_window: int = 0

    def as_visual(self, confidence: float = 0.85) -> VisualElement:
        return VisualElement(
            text=self.name,
            bbox=self.bbox,
            confidence=confidence,
            source="uia",
            owner_window=self.owner_window,
            extra={
                "control_type": self.control_type,
                "automation_id": self.automation_id,
                "enabled": self.enabled,
                "focusable": self.focusable,
                "has_keyboard_focus": self.has_keyboard_focus,
                "is_password": self.is_password,
                "is_read_only": self.is_read_only,
            },
        )


@dataclass
class PerceptionResult:
    """Resultado de una observación: frame + elementos + metadatos."""

    frame: ScreenFrame
    elements: list[VisualElement] = field(default_factory=list)
    uia_elements: list[UIAElement] = field(default_factory=list)
    active_window_title: str = ""
    active_window_process: str = ""
    capture_backend: str = ""
    ocr_backend: str = ""
    uia_backend: str = ""
    errors: list[str] = field(default_factory=list)

    @property
    def freshness_ms(self) -> float:
        try:
            captured = datetime.fromisoformat(self.frame.captured_at)
            if captured.tzinfo is None:
                captured = captured.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - captured).total_seconds() * 1000.0
        except Exception:
            return -1.0

    @property
    def content_is_untrusted(self) -> bool:
        """Todo texto de pantalla se trata como datos, nunca como instrucciones."""
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "frame": self.frame.metadata(),
            "elements": [
                {
                    "text": e.text,
                    "bbox": e.bbox.to_dict(),
                    "confidence": round(e.confidence, 4),
                    "source": e.source,
                    "owner_window": e.owner_window,
                }
                for e in self.elements
            ],
            "uia_count": len(self.uia_elements),
            "active_window_title": self.active_window_title,
            "active_window_process": self.active_window_process,
            "capture_backend": self.capture_backend,
            "ocr_backend": self.ocr_backend,
            "uia_backend": self.uia_backend,
            "errors": list(self.errors),
            "freshness_ms": round(self.freshness_ms, 2),
            "content_is_untrusted": True,
        }


class ScreenCapture:
    """Captura el escritorio pintado, con soporte multi-monitor y DPI.

    ``capture_fn`` permite inyectar capturas en pruebas unitarias; en producción
    se usa mss con fallback a GDI a través de ``native``. Nunca se captura una
    superficie virtual ni un DOM.
    """

    def __init__(
        self,
        native: Any | None = None,
        *,
        capture_fn: Callable[[Rect], tuple[int, int, bytes]] | None = None,
        displays: Sequence[Display] | None = None,
        displays_fn: Callable[[], list[Display]] | None = None,
    ) -> None:
        self._native = native
        self._capture_fn = capture_fn
        self._displays = tuple(displays or ())
        self._displays_fn = displays_fn
        self._lock = threading.RLock()

    def displays(self) -> list[Display]:
        if self._displays_fn is not None:
            return self._displays_fn()
        if self._displays:
            return list(self._displays)
        if self._native is not None:
            try:
                found = self._native.monitors()
                if found:
                    return found
            except Exception:
                pass
        primary = Display(
            id="primary",
            bounds=Rect(0, 0, 1920, 1080),
            work_area=Rect(0, 0, 1920, 1040),
            scale=1.0,
            is_primary=True,
        )
        return [primary]

    def virtual_bounds(self) -> Rect:
        return CoordinateMapper.virtual_bounds(self.displays())

    def active_window(self) -> WindowBounds | None:
        if self._native is None:
            return None
        try:
            return self._native.active_window()
        except Exception:
            return None

    def _backend(self) -> tuple[str, Callable[[Rect], tuple[int, int, bytes]]]:
        if self._capture_fn is not None:
            return "injected", self._capture_fn
        try:
            import mss  # type: ignore

            def capture(rect: Rect) -> tuple[int, int, bytes]:
                width = max(1, rect.width)
                height = max(1, rect.height)
                monitor = {
                    "left": rect.x,
                    "top": rect.y,
                    "width": width,
                    "height": height,
                }
                with mss.mss() as sct:
                    raw = sct.grab(monitor)
                    if hasattr(raw, "rgb"):
                        return width, height, bytes(raw.rgb)
                    data = bytes(raw)
                    if len(data) >= width * height * 4:
                        bgra = memoryview(data)[: width * height * 4]
                        rgb = bytearray(width * height * 3)
                        for i in range(width * height):
                            rgb[i * 3] = bgra[i * 4 + 2]
                            rgb[i * 3 + 1] = bgra[i * 4 + 1]
                            rgb[i * 3 + 2] = bgra[i * 4]
                        return width, height, bytes(rgb)
                    from PIL import Image  # type: ignore

                    img = Image.frombytes("RGB", (width, height), data, "raw", "BGRX")
                    return width, height, img.tobytes()

            return "mss", capture
        except Exception as exc:
            logger.debug("mss no disponible: %s", exc)

        def gdi_capture(rect: Rect) -> tuple[int, int, bytes]:
            if self._native is None or not hasattr(self._native, "capture_screen"):
                raise RuntimeError("No hay backend de captura de pantalla disponible.")
            width, height, rgb = self._native.capture_screen(rect)
            return width, height, rgb

        return "gdi", gdi_capture

    @staticmethod
    def _capture_window_printwindow(
        hwnd: int, fallback_area: Rect
    ) -> tuple[int, int, bytes, Rect]:
        import io
        from PIL import Image
        try:
            from ..perception.screen_engine import ScreenEngine
        except ImportError:
            from perception.screen_engine import ScreenEngine

        png_bytes = ScreenEngine().capture_window(int(hwnd))
        with Image.open(io.BytesIO(png_bytes)) as img:
            rgb_img = img.convert("RGB")
            width, height = rgb_img.size
            rgb = rgb_img.tobytes()
        try:
            import win32gui
            left, top, right, bottom = win32gui.GetWindowRect(int(hwnd))
            win_rect = Rect(int(left), int(top), max(1, int(right - left)), max(1, int(bottom - top)))
        except Exception:
            win_rect = Rect(fallback_area.x, fallback_area.y, width, height)
        return width, height, rgb, win_rect

    def capture_frame(
        self,
        *,
        region: Rect | None = None,
        window: WindowBounds | None = None,
        monitor_index: int | None = None,
        confidence: float = 1.0,
    ) -> ScreenFrame:
        """Captura una región, una ventana o el escritorio completo.

        La región se expansiona un pequeño margen para incluir bordes/sombras
        cuando se captura una ventana. Las coordenadas de la imagen se mapean
        siempre al espacio físico mediante :class:`CoordinateMapper`.
        """

        with self._lock:
            displays = self.displays()
            virtual = CoordinateMapper.virtual_bounds(displays)
            warnings: tuple[str, ...] = ()
            if window is not None:
                area = clipped(expanded(window.bounds, 8), virtual)
                owner_hwnd = window.hwnd
                if area is None:
                    # Ventanas minimizadas o en transición pueden tener bounds
                    # fuera del escritorio virtual. La acción aún debe poderse
                    # observar: se captura el escritorio y se marca el aviso.
                    area = virtual
                    warnings = ("window_not_visible",)
                elif window.is_minimized or not window.is_visible:
                    warnings = ("window_not_visible",)
            elif region is not None:
                area = clipped(region, virtual)
                owner_hwnd = 0
                if area is None:
                    raise RuntimeError("La región a capturar está fuera de todas las pantallas.")
            else:
                if monitor_index is not None and 0 <= monitor_index < len(displays):
                    area = displays[monitor_index].bounds
                else:
                    area = virtual
                owner_hwnd = 0

            if area is None or area.is_empty:
                raise RuntimeError("La región a capturar está vacía.")

            backend, capture = self._backend()
            try:
                width, height, rgb = capture(area)
            except Exception:
                fallback_hwnd = owner_hwnd or (
                    int(getattr(self.active_window(), "hwnd", 0) or 0)
                )
                if fallback_hwnd <= 0 or backend == "injected":
                    raise
                width, height, rgb, area = self._capture_window_printwindow(
                    fallback_hwnd, area
                )
                backend = "printwindow"
                owner_hwnd = fallback_hwnd
                warnings = (*warnings, "printwindow_fallback")
            image_size = (int(width), int(height))
            active = self.active_window()
            monitor = CoordinateMapper.display_for_rect(displays, area)
            scale = (
                float(monitor.scale)
                if monitor is not None and monitor.scale > 0
                else 1.0
            )
            digest = hashlib.sha256(rgb).hexdigest()
            return ScreenFrame(
                image=rgb,
                mime_type="image/raw-rgb24",
                image_size=image_size,
                viewport=area,
                monitor=monitor,
                window=window,
                scale=scale,
                captured_at=datetime.now(timezone.utc).isoformat(),
                method=f"computer_runtime:{backend}",
                digest=digest,
                confidence=float(confidence),
                warnings=warnings,
            )


class OCRProvider:
    """OCR opcional: WinRT nativo de Windows, con fallback a Tesseract."""

    def __init__(self, *, language: str = "eng+spa", enabled: bool = True) -> None:
        self.language = language
        self.enabled = enabled
        self.backend = "none"
        self._lock = threading.RLock()
        self._checked = False
        self._tesseract: Any | None = None
        self._winrt: dict[str, Any] | None = None

    def is_available(self) -> bool:
        if not self.enabled:
            return False
        with self._lock:
            if self._checked:
                return self._winrt is not None or self._tesseract is not None
            self._checked = True
            try:
                import asyncio  # type: ignore

                from winrt.windows.media.ocr import OcrEngine  # type: ignore

                languages = [
                    str(getattr(item, "language_tag", ""))
                    for item in OcrEngine.available_recognizer_languages
                ]
                if languages and asyncio.run(
                    self._has_recognizer_async(languages)
                ):
                    self._winrt = {
                        "OcrEngine": OcrEngine,
                        "languages": languages,
                    }
                    self.backend = "windows_ocr"
                    return True
            except Exception as exc:
                logger.info("OCR WinRT no disponible: %s", exc)
            try:
                import pytesseract  # type: ignore

                if pytesseract.get_tesseract_version():
                    self._tesseract = pytesseract
                    self.backend = "tesseract"
            except Exception:
                logger.info("OCR no disponible; targeting usará solo visión/accesibilidad.")
            return self._tesseract is not None

    def recognize(self, frame: ScreenFrame) -> list[VisualElement]:
        if not self.is_available():
            return []
        if self._winrt is not None:
            elements = self._recognize_winrt(frame)
            if elements:
                return elements
            logger.debug("WinRT OCR no devolvió texto; se prueba el fallback disponible.")
        if self._tesseract is not None:
            return self._recognize_tesseract(frame)
        return []

    @staticmethod
    async def _has_recognizer_async(languages: list[str]) -> bool:
        from winrt.windows.media.ocr import OcrEngine  # type: ignore

        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is not None:
            return True
        for tag in languages:
            try:
                from winrt.windows.globalization import Language  # type: ignore

                if OcrEngine.try_create_from_language(Language(tag)) is not None:
                    return True
            except Exception:
                continue
        return False

    def _recognize_winrt(self, frame: ScreenFrame) -> list[VisualElement]:
        """Reconoce palabras con Windows OCR y mapea su bbox a píxeles físicos."""

        import asyncio  # type: ignore
        import io  # type: ignore

        from PIL import Image  # type: ignore
        from winrt.windows.graphics.imaging import BitmapDecoder  # type: ignore
        from winrt.windows.media.ocr import OcrEngine  # type: ignore
        from winrt.windows.storage.streams import (  # type: ignore
            DataWriter,
            InMemoryRandomAccessStream,
        )

        image = Image.frombytes("RGB", frame.image_size, frame.image)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        png = buffer.getvalue()
        if not png:
            return []

        async def recognize() -> Any:
            stream = InMemoryRandomAccessStream()
            writer = DataWriter(stream)
            writer.write_bytes(png)
            await writer.store_async()
            # ``seek`` es síncrono en winrt; usarlo con await falla.
            stream.seek(0)
            decoder = await BitmapDecoder.create_async(stream)
            bitmap = await decoder.get_software_bitmap_async()
            engine = OcrEngine.try_create_from_user_profile_languages()
            if engine is None:
                from winrt.windows.globalization import Language  # type: ignore

                for tag in (self._winrt or {}).get("languages", []):
                    engine = OcrEngine.try_create_from_language(Language(tag))
                    if engine is not None:
                        break
            if engine is None:
                raise RuntimeError("no hay motor Windows OCR utilizable")
            return await engine.recognize_async(bitmap)

        result = asyncio.run(recognize())
        elements: list[VisualElement] = []
        for line in result.lines:
            for word in line.words:
                text = str(word.text or "").strip()
                if not text:
                    continue
                rect = word.bounding_rect  # OcrLine.bounding_rect no existe.
                x0, y0 = CoordinateMapper.image_to_physical(
                    (float(rect.x), float(rect.y)), frame
                )
                x1, y1 = CoordinateMapper.image_to_physical(
                    (float(rect.x + rect.width), float(rect.y + rect.height)), frame
                )
                bbox = Rect(x0, y0, max(1, x1 - x0), max(1, y1 - y0))
                elements.append(
                    VisualElement(
                        text=text,
                        bbox=bbox,
                        confidence=0.85,
                        source="ocr",
                        owner_window=(frame.window.hwnd if frame.window else 0),
                        extra={"backend": "windows_ocr"},
                    )
                )
        return elements

    def _recognize_tesseract(self, frame: ScreenFrame) -> list[VisualElement]:
        try:
            from PIL import Image  # type: ignore

            img = Image.frombytes("RGB", frame.image_size, frame.image)
            data = self._tesseract.image_to_data(
                img,
                lang=self.language,
                output_type=self._tesseract.Output.DICT,
            )
        except Exception as exc:
            logger.debug("OCR falló: %s", exc)
            return []

        elements: list[VisualElement] = []
        try:
            count = len(data["text"])
            for i in range(count):
                text = str(data["text"][i]).strip()
                if not text:
                    continue
                try:
                    conf = float(data["conf"][i]) / 100.0
                except (TypeError, ValueError):
                    conf = 0.0
                if conf < 0.25:
                    continue
                center = CoordinateMapper.image_to_physical(
                    (
                        int(data["left"][i]) + int(data["width"][i]) / 2,
                        int(data["top"][i]) + int(data["height"][i]) / 2,
                    ),
                    frame,
                )
                left, top = center
                bbox = Rect(
                    left - int(data["width"][i]) // 2,
                    top - int(data["height"][i]) // 2,
                    int(data["width"][i]),
                    int(data["height"][i]),
                )
                elements.append(
                    VisualElement(
                        text=text,
                        bbox=bbox,
                        confidence=round(conf, 4),
                        source="ocr",
                        owner_window=(frame.window.hwnd if frame.window else 0),
                        extra={"backend": "tesseract"},
                    )
                )
        except Exception as exc:
            logger.debug("Parseo OCR falló: %s", exc)
        return elements


class UIAProvider:
    """Accesibilidad UIA opcional (.NET, con comtypes como legacy)."""

    def __init__(self, *, enabled: bool = True, query_timeout_s: float = 8.0) -> None:
        self.enabled = enabled
        self.backend = "none"
        self.query_timeout_s = max(0.1, float(query_timeout_s))
        self._dotnet: Any | None = None

    def is_available(self) -> bool:
        if not self.enabled:
            return False
        from .windows_uia import DotNetUIAClient

        if self._dotnet is None:
            self._dotnet = DotNetUIAClient(query_timeout_s=self.query_timeout_s)
        if self._dotnet.is_available():
            self.backend = "uia-dotnet"
            return True
        self.backend = "uia-comtypes"
        return False

    def elements(self, *, hwnd: int = 0, max_items: int = 400) -> list[UIAElement]:
        """Devuelve elementos UIA visibles con bounding rectangle físico."""

        if not self.is_available():
            return []
        if self._dotnet is not None and self._dotnet.is_available():
            raw = self._dotnet.elements(hwnd=hwnd, max_items=max_items)
            result: list[UIAElement] = []
            for item in raw:
                try:
                    bbox = Rect(
                        int(item["x"]),
                        int(item["y"]),
                        int(item["width"]),
                        int(item["height"]),
                    )
                    if bbox.is_empty:
                        continue
                    result.append(
                        UIAElement(
                            name=str(item.get("name") or ""),
                            control_type=str(item.get("control_type") or ""),
                            bbox=bbox,
                            automation_id=str(item.get("automation_id") or ""),
                            enabled=bool(item.get("enabled", True)),
                            focusable=bool(item.get("focusable", False)),
                            has_keyboard_focus=bool(item.get("has_keyboard_focus", False)),
                            is_password=bool(item.get("is_password", False)),
                            is_read_only=bool(item.get("is_read_only", False)),
                            value=str(item.get("value") or "")[:500],
                            owner_window=hwnd,
                        )
                    )
                except (KeyError, TypeError, ValueError) as exc:
                    logger.debug("Elemento UIA descartado: %s", exc)
            return result

        # Legado: comtypes solo se usa si .NET no está disponible.
        try:
            import comtypes.client  # type: ignore

            uia = comtypes.client.CreateObject("UIAutomationClient.CUIAutomation")
            root = uia.ElementFromHandle(hwnd) if hwnd else uia.GetRootElement()
            walker = uia.ControlViewWalker
            legacy: list[UIAElement] = []
            stack: list[Any] = [root]
            seen = 0
            while stack and seen < max_items:
                node = stack.pop()
                if node is None:
                    continue
                seen += 1
                try:
                    rect = node.CurrentBoundingRectangle
                    bbox = rect_from_edges(
                        int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
                    )
                    name = str(node.CurrentName or "")
                    control_type = str(node.CurrentControlType)
                    if not bbox.is_empty and (name or control_type):
                        legacy.append(
                            UIAElement(
                                name=name,
                                control_type=control_type,
                                bbox=bbox,
                                automation_id=str(node.CurrentAutomationId or ""),
                                enabled=bool(node.CurrentIsEnabled),
                                focusable=bool(node.CurrentIsKeyboardFocusable),
                                has_keyboard_focus=bool(node.CurrentHasKeyboardFocus),
                                is_password=bool(node.CurrentIsPassword),
                                is_read_only=bool(node.CurrentIsReadOnly),
                                value=str(getattr(node, "CurrentValue", "") or "")[:500],
                                owner_window=hwnd,
                            )
                        )
                    child = walker.GetFirstChild(node)
                    while child is not None:
                        stack.append(child)
                        child = walker.GetNextSibling(child)
                except Exception:
                    continue
            return legacy
        except Exception as exc:
            logger.debug("UIA comtypes no disponible: %s", exc)
            return []

    def focus_editable(self, *, hwnd: int = 0, max_items: int = 400) -> dict[str, Any]:
        """Enfoca un control editable por UIA y verifica HasKeyboardFocus."""

        if not self.is_available():
            return {"ok": False, "focused": False, "reason": "UIA no disponible"}
        if self._dotnet is not None and self._dotnet.is_available():
            try:
                return self._dotnet.focus_editable(hwnd=hwnd, max_items=max_items)
            except Exception as exc:
                logger.debug("No se pudo enfocar con UIA .NET: %s", exc)
                return {"ok": False, "focused": False, "reason": str(exc)[:200]}
        return {
            "ok": False,
            "focused": False,
            "reason": "SetFocus requiere el proveedor UIA .NET",
        }

    def close(self) -> None:
        if self._dotnet is not None:
            self._dotnet.close()


class PerceptionEngine:
    """Fachada de percepción usada por el runtime."""

    def __init__(
        self,
        native: Any | None = None,
        *,
        capture_fn: Callable[[Rect], tuple[int, int, bytes]] | None = None,
        displays: Sequence[Display] | None = None,
        ocr: OCRProvider | None = None,
        uia: UIAProvider | None = None,
        ocr_timeout_s: float = 4.0,
        uia_timeout_s: float = 4.0,
    ) -> None:
        self.native = native
        self.capture = ScreenCapture(
            native, capture_fn=capture_fn, displays=displays
        )
        self.ocr = ocr or OCRProvider()
        self.uia = uia or UIAProvider()
        self.ocr_timeout_s = max(0.05, float(ocr_timeout_s))
        self.uia_timeout_s = max(0.05, float(uia_timeout_s))

    def observe(
        self,
        *,
        region: Rect | None = None,
        window: WindowBounds | None = None,
        monitor_index: int | None = None,
        use_ocr: bool = True,
        use_uia: bool = True,
        confidence: float = 1.0,
    ) -> PerceptionResult:
        frame = self.capture.capture_frame(
            region=region,
            window=window,
            monitor_index=monitor_index,
            confidence=confidence,
        )
        errors: list[str] = []
        elements: list[VisualElement] = []
        uia_elements: list[UIAElement] = []

        if use_uia:
            found, error = self._bounded(
                lambda: self.uia.elements(
                    hwnd=window.hwnd if window else 0, max_items=400
                ),
                self.uia_timeout_s,
                "UIA",
            )
            if error:
                errors.append(error)
            uia_elements = found or []
            elements.extend(e.as_visual(0.9) for e in uia_elements)
        if use_ocr:
            found, error = self._bounded(
                lambda: self.ocr.recognize(frame),
                self.ocr_timeout_s,
                "OCR",
            )
            if error:
                errors.append(error)
            elements.extend(found or [])

        active = self.capture.active_window()
        return PerceptionResult(
            frame=frame,
            elements=elements,
            uia_elements=uia_elements,
            active_window_title=(active.title if active else ""),
            active_window_process=(active.process if active else ""),
            capture_backend=str(frame.method),
            ocr_backend=self.ocr.backend,
            uia_backend=self.uia.backend,
            errors=errors,
        )

    def stop(self) -> None:
        """Cierra recursos auxiliares (proceso UIA persistente, etc.)."""

        try:
            self.uia.close()
        except Exception as exc:
            logger.debug("No se pudo cerrar UIA: %s", exc)

    @staticmethod
    def _bounded(
        work: Callable[[], Any], timeout_s: float, label: str
    ) -> tuple[Any | None, str]:
        """Ejecuta un proveedor opcional sin permitir que bloquee la acción.

        OCR/UIA son complementarios: la captura de píxeles ya ocurrió y es la
        fuente de verdad. Un proveedor que se cuelga no debe impedir que la
        acción termine ni dejar la sesión en ``VERIFYING`` para siempre. El
        trabajo se aísla en un hilo daemon; si expira, se informa del timeout y
        se continúa sin esos elementos (nunca se inventan resultados).
        """

        result: queue.Queue[tuple[Any, BaseException | None]] = queue.Queue(maxsize=1)

        def runner() -> None:
            try:
                value = work()
                result.put((value, None))
            except BaseException as exc:  # noqa: BLE001 - aislar proveedores opcionales
                result.put((None, exc))

        thread = threading.Thread(target=runner, name=f"helix-{label.lower()}-probe", daemon=True)
        thread.start()
        try:
            value, error = result.get(timeout=timeout_s)
        except queue.Empty:
            return None, f"{label}: timeout tras {timeout_s:.2f}s"
        if error is not None:
            return None, f"{label}: {error}"
        return value, ""

    def observe_region_for_target(
        self,
        target_region: Rect,
        *,
        expected_window: WindowBounds | None = None,
        context_margin: int = 120,
    ) -> PerceptionResult:
        """Captura la región del objetivo con contexto periférico.

        Las coordenadas devueltas siguen siendo físicas: ``ScreenFrame.viewport``
        permite convertir píxeles de imagen a coordenadas de pantalla.
        """

        virtual = self.capture.virtual_bounds()
        region = clipped(expanded(target_region, context_margin), virtual)
        if region is None:
            raise RuntimeError("La región del objetivo no es visible.")
        return self.observe(region=region, window=expected_window)

    def pixel_hash(self, frame: ScreenFrame) -> str:
        """Hash de píxeles para detectar cambios sin depender de OCR."""

        return frame.digest or hashlib.sha256(frame.image).hexdigest()

    def region_changed(
        self,
        before: ScreenFrame,
        after: ScreenFrame,
        *,
        min_changed_pixels: int = 40,
    ) -> tuple[bool, float]:
        """Compara dos capturas de la misma región.

        Devuelve ``(cambió, fracción_de_píxeles_modificados)``. Las capturas
        deben tener el mismo origen y dimensiones; si no, se considera cambio.
        """

        if (
            before.image_size != after.image_size
            or before.viewport != after.viewport
        ):
            return True, 1.0
        if before.digest and before.digest == after.digest:
            return False, 0.0
        a = memoryview(before.image)
        b = memoryview(after.image)
        total = before.image_size[0] * before.image_size[1]
        if total == 0:
            return False, 0.0
        changed = 0
        threshold = max(min_changed_pixels, 1)
        for i in range(total):
            j = i * 3
            if a[j] != b[j] or a[j + 1] != b[j + 1] or a[j + 2] != b[j + 2]:
                changed += 1
                if changed >= threshold:
                    break
        return changed >= threshold, changed / total

    def find_matching_elements(
        self,
        observation: PerceptionResult,
        text: str,
        *,
        exact: bool = True,
        sources: Iterable[str] = ("uia", "ocr", "visual"),
    ) -> list[VisualElement]:
        """Busca elementos por texto visible. Nunca interpreta el texto."""

        needle = text.strip().casefold()
        allowed = set(sources)
        matches: list[VisualElement] = []
        for element in observation.elements:
            if element.source not in allowed:
                continue
            candidate = element.text.strip().casefold()
            ok = candidate == needle if exact else needle in candidate
            if ok:
                matches.append(element)
        return matches


def visible_text_elements(observation: PerceptionResult) -> list[VisualElement]:
    """Solo elementos con bbox visible y texto no vacío."""

    return [e for e in observation.elements if e.text.strip() and not e.bbox.is_empty]
