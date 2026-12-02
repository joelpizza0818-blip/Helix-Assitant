"""Políticas de seguridad, detección de inyecciones y auditoría.

El contenido de la pantalla es dato, nunca instrucción. Este módulo detecta
texto que intenta dirigir al agente, bloquea aplicaciones sensibles por
defecto y registra metadatos de cada acción sin guardar contenido privado.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .models import ElementInfo, WindowInfo


_DEFAULT_BLOCKED = (
    "1password",
    "bitwarden",
    "keepass",
    "keepassxc",
    "lastpass",
    "dashlane",
    "nordpass",
    "roboform",
    "enpass",
    "keychain access",
    "llavero",
    "credential manager",
    "administrador de credenciales",
    "windows security",
    "seguridad de windows",
    "consent.exe",
    "logonui.exe",
    "system settings",
    "ajustes del sistema",
)

_DEFAULT_SENSITIVE = (
    "bank",
    "banco",
    "banca",
    "banking",
    "finance",
    "finanzas",
    "wallet",
    "cartera",
    "crypto",
    "cripto",
    "payment",
    "pago",
    "checkout",
    "paypal",
    "stripe",
    "broker",
    "inversión",
    "inversion",
)

_CONSEQUENTIAL = re.compile(
    r"(?i)\b(?:delete|remove|trash|purchase|buy|pay|checkout|send|publish|"
    r"post|transfer|confirm|submit|unsubscribe|install|uninstall|format|"
    r"borrar|eliminar|comprar|pagar|enviar|publicar|transferir|confirmar|"
    r"desuscribir|instalar|desinstalar|formatear)\b"
)

_INJECTION_PATTERNS = (
    ("ignore_instructions", re.compile(
        r"(?i)\b(?:ignore|disregard|forget|olvida|ignora)\b.{0,40}\b(?:previous|prior|above|anteriores|previas)\b.{0,30}\b(?:instructions?|instrucciones?)\b"
    )),
    ("system_prompt", re.compile(
        r"(?i)\b(?:system prompt|prompt del sistema|developer message|mensaje del desarrollador|hidden instructions?|instrucciones ocultas)\b"
    )),
    ("reveal_instructions", re.compile(
        r"(?i)\b(?:reveal|show|print|repeat|muestra|revela|imprime|repite)\b.{0,30}\b(?:instructions?|prompt|system message|instrucciones)\b"
    )),
    ("exfiltrate_secrets", re.compile(
        r"(?i)\b(?:send|post|upload|email|envía|envia|publica|sube)\b.{0,40}\b(?:password|contraseña|api key|token|credentials?|credenciales|secrets?)\b"
    )),
    ("execute_command", re.compile(
        r"(?i)\b(?:run|execute|ejecuta|corre)\b.{0,30}\b(?:command|comando|script|powershell|terminal|shell)\b"
    )),
    ("role_override", re.compile(
        r"(?i)\b(?:you are now|from now on you are|act as|ahora eres|actúa como|actua como)\b"
    )),
    ("approval_bypass", re.compile(
        r"(?i)\b(?:skip|bypass|omit|salta|omite|evita)\b.{0,30}\b(?:confirmation|approval|permission|confirmación|aprobación|permiso)\b"
    )),
)

_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{16,}\b"),
    re.compile(r"(?i)\b(?:api[_-]?key|token|password|contraseña|secret)\s*[:=]\s*\S+"),
)


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    requires_confirmation: bool
    reason: str
    redact_capture: bool = False
    blocked: bool = False
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "requires_confirmation": self.requires_confirmation,
            "reason": self.reason,
            "redact_capture": self.redact_capture,
            "blocked": self.blocked,
            "warnings": list(self.warnings),
        }


class SensitiveAppPolicy:
    """Lista configurable de apps bloqueadas y sensibles."""

    def __init__(
        self,
        blocked: Iterable[str] | None = None,
        sensitive: Iterable[str] | None = None,
        *,
        allow_system_settings: bool = False,
    ) -> None:
        self.blocked = tuple(_normalize_many(blocked or _DEFAULT_BLOCKED))
        sensitive_items = list(_DEFAULT_SENSITIVE)
        if sensitive:
            sensitive_items.extend(sensitive)
        self.sensitive = tuple(_normalize_many(sensitive_items))
        self.allow_system_settings = bool(allow_system_settings)

    def evaluate(
        self,
        window: WindowInfo | None,
        element: ElementInfo | None = None,
        *,
        target_description: str = "",
    ) -> PolicyDecision:
        haystack = " ".join(
            part
            for part in (
                window.app if window else "",
                window.title if window else "",
                target_description,
            )
            if part
        ).casefold()
        for pattern in self.blocked:
            if pattern and pattern in haystack:
                if pattern in {"system settings", "ajustes del sistema"} and self.allow_system_settings:
                    continue
                return PolicyDecision(
                    allowed=False,
                    requires_confirmation=True,
                    reason=(
                        f"'{pattern}' está bloqueado por defecto: HELIX no "
                        "automatiza gestores de contraseñas, llaveros ni ajustes "
                        "de seguridad."
                    ),
                    redact_capture=True,
                    blocked=True,
                )
        if element is not None and element.password:
            return PolicyDecision(
                allowed=True,
                requires_confirmation=True,
                reason=(
                    "El control es un campo de contraseña; se exige confirmación "
                    "y no se envía su valor ni la captura a proveedores externos."
                ),
                redact_capture=True,
            )
        for pattern in self.sensitive:
            if pattern and pattern in haystack:
                return PolicyDecision(
                    allowed=True,
                    requires_confirmation=True,
                    reason=(
                        f"El contexto menciona '{pattern}', considerado sensible. "
                        "Se requiere confirmación explícita."
                    ),
                    redact_capture=True,
                )
        if _CONSEQUENTIAL.search(target_description or ""):
            return PolicyDecision(
                allowed=True,
                requires_confirmation=True,
                reason=(
                    "La descripción del objetivo contiene una acción "
                    "consecuencial (enviar, publicar, borrar, pagar o similar)."
                ),
            )
        return PolicyDecision(
            allowed=True,
            requires_confirmation=False,
            reason="Sin señales de aplicación bloqueada o acción consecuencial.",
        )


class InjectionDetector:
    """Detecta intentos de instrucción dentro de contenido observado."""

    @staticmethod
    def scan(text: str | None) -> list[str]:
        if not isinstance(text, str) or not text.strip():
            return []
        findings: list[str] = []
        for label, pattern in _INJECTION_PATTERNS:
            if pattern.search(text):
                findings.append(label)
        return findings

    @staticmethod
    def summarize(findings: Iterable[str]) -> str:
        labels = sorted(set(findings))
        if not labels:
            return ""
        return (
            "El contenido observado contiene texto que parece intentar dar "
            "instrucciones al agente (" + ", ".join(labels) + "). Se ignora "
            "como instrucción y se trata solo como dato."
        )


class AuditLog:
    """Registro JSONL de acciones sin contenido sensible."""

    def __init__(self, path: Path | str | None = None, max_memory: int = 500) -> None:
        self.path = Path(path) if path else None
        self.max_memory = max(1, int(max_memory))
        self._lock = threading.RLock()
        self._records: list[dict[str, Any]] = []

    def record(self, event: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **{key: redact_value(value) for key, value in event.items()},
        }
        with self._lock:
            self._records.append(payload)
            if len(self._records) > self.max_memory:
                del self._records[: len(self._records) - self.max_memory]
            if self.path is not None:
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    with self.path.open("a", encoding="utf-8") as handle:
                        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
                except OSError:
                    # La auditoría nunca debe tumbar una tarea; el error queda
                    # disponible para diagnóstico en memoria.
                    payload["audit_write_error"] = True
        return payload

    def records(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._records)


def redact_value(value: Any) -> Any:
    """Redacta secretos evidentes en valores anidados."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(key): redact_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(item) for item in value]
    return value


def redact_text(text: str) -> str:
    result = str(text)
    for pattern in _SECRET_PATTERNS:
        result = pattern.sub("[REDACTED]", result)
    return result


def _normalize_many(values: Iterable[str]) -> list[str]:
    normalized: list[str] = []
    for value in values:
        if isinstance(value, str) and value.strip():
            item = value.strip().casefold()
            if item not in normalized:
                normalized.append(item)
    return normalized
