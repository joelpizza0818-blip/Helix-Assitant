"""Recuperación controlada de fallos del Computer Use Runtime.

La regla central: si el efecto de una acción es incierto, no se repite. La
recuperación puede reobservar, reenfoques o liberar entrada, pero nunca reenvía
un clic o una tecla que pudo tener efecto parcial.
"""

from __future__ import annotations

import ctypes
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .geometry import Display, WindowBounds
from .perception import PerceptionResult
from .states import RuntimeState

logger = logging.getLogger(__name__)


class RecoveryAction(str, Enum):
    NONE = "none"
    REOBSERVE = "reobserve"
    REFOCUS = "refocus"
    RELEASE_INPUT = "release_input"
    RELEASE_AND_ABORT = "release_and_abort"
    ABORT = "abort"
    PAUSE = "pause"


@dataclass
class RecoveryPlan:
    """Decisión de recuperación con evidencia y bandera de reintento seguro."""

    action: RecoveryAction
    reason: str
    safe_retry: bool = False
    reobserve: bool = False
    target_state: RuntimeState | None = None
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action.value,
            "reason": self.reason[:250],
            "safe_retry": self.safe_retry,
            "reobserve": self.reobserve,
            "target_state": (self.target_state.value if self.target_state else None),
            "evidence": self.evidence,
        }


class RecoveryManager:
    """Clasifica fallos y propone recuperación sin reintentos ciegos."""

    def __init__(self, native: Any | None = None) -> None:
        self.native = native

    def classify(
        self,
        reason: str,
        *,
        before: PerceptionResult | None = None,
        after: PerceptionResult | None = None,
        expected_window: WindowBounds | None = None,
        input_sent: bool = False,
        displays_before: list[Display] | None = None,
        displays_after: list[Display] | None = None,
    ) -> RecoveryPlan:
        text = str(reason or "").casefold()
        evidence: dict[str, Any] = {"reason": reason[:250], "input_sent": input_sent}

        if "cancel" in text:
            return RecoveryPlan(
                RecoveryAction.RELEASE_INPUT,
                "Cancelación del usuario: liberar entrada y cerrar la sesión si corresponde.",
                safe_retry=False,
                target_state=RuntimeState.CANCELLED,
                evidence=evidence,
            )
        if self._display_change(displays_before, displays_after):
            evidence["monitor_change"] = True
            return RecoveryPlan(
                RecoveryAction.RELEASE_AND_ABORT,
                "Cambió la configuración de monitores/DPI; las coordenadas ya no son válidas.",
                safe_retry=False,
                target_state=RuntimeState.FAILED,
                evidence=evidence,
            )
        if "dpi" in text or "monitor" in text or "viewport" in text:
            return RecoveryPlan(
                RecoveryAction.REOBSERVE,
                "Cambio geométrico detectado; se requiere nueva captura.",
                safe_retry=not input_sent,
                reobserve=True,
                target_state=RuntimeState.OBSERVING,
                evidence=evidence,
            )
        if "sendinput" in text or "native" in text or "no se pudo" in text:
            return RecoveryPlan(
                RecoveryAction.RELEASE_AND_ABORT if input_sent else RecoveryAction.RELEASE_INPUT,
                "Fallo nativo de entrada; se liberan botones/teclas antes de continuar.",
                safe_retry=False,
                target_state=RuntimeState.FAILED,
                evidence=evidence,
            )
        if "foco" in text or "foreground" in text or "activa" in text:
            if expected_window is not None and self.native is not None:
                try:
                    self.native.focus_window(expected_window.hwnd)
                    evidence["refocus_hwnd"] = expected_window.hwnd
                except Exception as exc:
                    evidence["refocus_error"] = str(exc)[:200]
            return RecoveryPlan(
                RecoveryAction.REFOCUS,
                "Pérdida de foco; reenfocar y reobservar antes de reintentar.",
                safe_retry=not input_sent,
                reobserve=True,
                target_state=RuntimeState.OBSERVING,
                evidence=evidence,
            )
        if "ocr" in text and ("vac" in text or "empty" in text):
            return RecoveryPlan(
                RecoveryAction.REOBSERVE,
                "OCR vacío; reobservar con targeting visual/accesibilidad.",
                safe_retry=not input_sent,
                reobserve=True,
                target_state=RuntimeState.OBSERVING,
                evidence=evidence,
            )
        if "ambig" in text or "confianza" in text or "confidence" in text:
            return RecoveryPlan(
                RecoveryAction.REOBSERVE,
                "Objetivo ambiguo o de baja confianza; no se actuará hasta desambiguar.",
                safe_retry=False,
                reobserve=True,
                target_state=RuntimeState.PLANNING,
                evidence=evidence,
            )
        if "ocluid" in text or "cubierto" in text or "overlay" in text:
            return RecoveryPlan(
                RecoveryAction.PAUSE,
                "Objetivo cubierto por otra ventana; se pausa en lugar de clicar a ciegas.",
                safe_retry=False,
                target_state=RuntimeState.PAUSED,
                evidence=evidence,
            )
        if "timeout" in text or "tiempo" in text:
            return RecoveryPlan(
                RecoveryAction.REOBSERVE,
                "Timeout esperando cambio; reobservar antes de decidir.",
                safe_retry=not input_sent,
                reobserve=True,
                target_state=RuntimeState.OBSERVING,
                evidence=evidence,
            )
        if expected_window is not None and self.is_app_hung(expected_window.hwnd):
            evidence["hung_hwnd"] = expected_window.hwnd
            return RecoveryPlan(
                RecoveryAction.RELEASE_AND_ABORT,
                "La aplicación objetivo no responde; liberar entrada y abortar.",
                safe_retry=False,
                target_state=RuntimeState.FAILED,
                evidence=evidence,
            )
        if "capture" in text or "captur" in text or "inválid" in text or "invalid" in text:
            return RecoveryPlan(
                RecoveryAction.REOBSERVE,
                "Captura inválida; reobservar con nueva captura.",
                safe_retry=not input_sent,
                reobserve=True,
                target_state=RuntimeState.OBSERVING,
                evidence=evidence,
            )
        return RecoveryPlan(
            RecoveryAction.RELEASE_AND_ABORT if input_sent else RecoveryAction.ABORT,
            "Fallo no clasificado; no se reintentará una acción con efecto incierto.",
            safe_retry=False,
            target_state=RuntimeState.FAILED,
            evidence=evidence,
        )

    @staticmethod
    def _display_change(
        before: list[Display] | None, after: list[Display] | None
    ) -> bool:
        if before is None or after is None:
            return False
        signature = lambda items: tuple(
            (d.id, d.bounds.x, d.bounds.y, d.bounds.width, d.bounds.height, round(d.scale, 3))
            for d in items
        )
        return signature(before) != signature(after)

    @staticmethod
    def is_app_hung(hwnd: int, timeout_ms: int = 900) -> bool:
        """Comprueba si la ventana responde usando SendMessageTimeout WM_NULL."""

        if not hwnd:
            return False
        try:
            result = ctypes.windll.user32.SendMessageTimeoutW(  # type: ignore[attr-defined]
                ctypes.c_void_p(hwnd),
                0x0000,  # WM_NULL
                0,
                0,
                0x0002,  # SMTO_ABORTIFHUNG
                ctypes.c_uint(timeout_ms),
                ctypes.byref(ctypes.c_size_t(0)),
            )
            return int(result) == 0
        except Exception:
            return False
