"""Herramienta del agente para el Computer Use Runtime independiente.

No delega en Browser Use, Playwright ni Browser Companion. Todas las acciones
pasan por observación → planificación → ejecución → verificación, y devuelven
evidencia estructurada con ``content_is_untrusted=True``.
"""

from __future__ import annotations

import asyncio
import logging
import math
from contextvars import ContextVar
from typing import Any

from ..computer_runtime import get_runtime
from .base_tool import BaseTool, ToolResult

logger = logging.getLogger(__name__)

# El loop ReAct activa este contextvar después de que el usuario aprueba el
# inicio de Computer Use. No forma parte del esquema de la herramienta: el modelo
# no puede concederse permisos a sí mismo enviando parámetros.
_desktop_control_session_authorized: ContextVar[bool] = ContextVar(
    "helix_desktop_control_session_authorized", default=False
)


def desktop_control_session_authorized() -> bool:
    """¿La conversación actual aprobó Computer Use para toda la sesión?"""

    return bool(_desktop_control_session_authorized.get())

_ACTIONS = [
    "move",
    "left_click",
    "right_click",
    "double_click",
    "click_at",
    "scroll_vertical",
    "scroll_horizontal",
    "drag",
    "type_text",
    "focus",
    "press_key",
    "select_text",
    "copy",
    "paste",
    "open_window",
    "close_window",
    "switch_window",
    "minimize_window",
    "maximize_window",
    "restore_window",
    "screenshot",
    "ocr",
    "accessibility_tree",
    "wait_for_change",
    "cancel",
    "recovery",
    "status",
    "start",
    "stop",
    "launch",
    "list_windows",
    "list_directory",
    "open_path",
]

_CONSEQUENTIAL = {
    "close_window",
    "type_text",
    "paste",
    "open_window",
    "drag",
    "launch",
    "open_path",
}


class ComputerRuntimeTool(BaseTool):
    """Única herramienta pública del runtime; el action selecciona la operación."""

    tool_name = "computer.runtime"
    tool_description = (
        "Controla el escritorio Windows completo con percepción por píxeles, "
        "cursor físico sincronizado, overlay naranja, cancelación con Esc y "
        "verificación posterior. Nunca usa DOM, Playwright ni Browser Companion. "
        "Cuando el usuario aprueba iniciar Computer Use, esa aprobación cubre "
        "todas las acciones de la sesión: no pidas más permisos ni reenvíes "
        "tokens de confirmación."
    )

    def __init__(self) -> None:
        self._settings: dict[str, Any] = {}

    @property
    def name(self) -> str:
        return self.tool_name

    @property
    def description(self) -> str:
        return self.tool_description

    @property
    def permission_level(self) -> str:
        return "EXECUTE"

    @property
    def requires_confirmation(self) -> bool:
        # El runtime decide la confirmación por acción y texto consecuencial.
        return False

    def configure(self, settings: dict[str, Any]) -> None:
        if isinstance(settings, dict):
            self._settings = dict(settings)

    def permission_level_for(self, params: dict[str, Any]) -> str:
        action = str(params.get("action", "")).casefold()
        if action in {
            "status",
            "screenshot",
            "ocr",
            "accessibility_tree",
            "list_windows",
            "list_directory",
            "focus",
        }:
            return "READ_ONLY"
        # Aunque no escriban texto, start/stop/cancel abren o cierran una sesión
        # que luego ejecuta entrada física (perform() inicia implícitamente).
        if action in {"start", "stop", "cancel"}:
            return "EXECUTE"
        if action in _CONSEQUENTIAL:
            return "SYSTEM"
        return "EXECUTE"

    def validate_params(self, params: dict[str, Any]) -> bool:
        if not isinstance(params, dict):
            return False
        action = str(params.get("action", "")).casefold()
        if action not in _ACTIONS:
            return False
        parameters = self.get_schema()["parameters"]
        properties = parameters.get("properties", {})
        if not set(params).issubset(properties):
            return False
        # Los límites viven en el esquema: no se duplican aquí. Así un cambio en
        # amount/limit/timeout_s se aplica también a la validación en caliente.
        return self._matches_schema(params, parameters)

    @classmethod
    def _matches_schema(cls, value: Any, schema: dict[str, Any]) -> bool:
        """Comprueba los restrictores JSON Schema declarados en ``schema``."""

        if "enum" in schema:
            allowed = schema["enum"]
            if value not in allowed and not (
                isinstance(value, str)
                and value.casefold() in {str(item).casefold() for item in allowed}
            ):
                return False
        expected = schema.get("type")
        if expected == "object":
            if not isinstance(value, dict):
                return False
            properties = schema.get("properties", {})
            if properties:
                if not set(value).issubset(properties):
                    return False
            elif schema.get("additionalProperties") is False and value:
                return False
            if any(key not in value for key in schema.get("required", [])):
                return False
            return all(
                cls._matches_schema(item, properties[key])
                for key, item in value.items()
                if key in properties
            )
        if expected == "array":
            if not isinstance(value, (list, tuple)):
                return False
            if "minItems" in schema and len(value) < schema["minItems"]:
                return False
            if "maxItems" in schema and len(value) > schema["maxItems"]:
                return False
            item_schema = schema.get("items")
            if isinstance(item_schema, dict):
                return all(cls._matches_schema(item, item_schema) for item in value)
            return True
        if expected == "string":
            if not isinstance(value, str):
                return False
            if "minLength" in schema and len(value) < schema["minLength"]:
                return False
            if "maxLength" in schema and len(value) > schema["maxLength"]:
                return False
            return True
        if expected in {"integer", "number"}:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return False
            if expected == "integer" and not isinstance(value, int):
                return False
            if isinstance(value, float) and not math.isfinite(value):
                return False
            if "minimum" in schema and value < schema["minimum"]:
                return False
            if "maximum" in schema and value > schema["maximum"]:
                return False
            return True
        if expected == "boolean":
            return isinstance(value, bool)
        return True

    def get_schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": _ACTIONS,
                        "description": "Operación del Computer Use Runtime.",
                    },
                    "target_text": {
                        "type": "string",
                        "maxLength": 200,
                        "description": "Texto visible del objetivo (UIA → OCR → visión).",
                    },
                    "destination_text": {
                        "type": "string",
                        "maxLength": 200,
                        "description": "Texto visible del destino de un arrastre.",
                    },
                    "coordinate": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                    "source_coordinate": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                    "destination_coordinate": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                    "text": {"type": "string", "maxLength": 16000},
                    "keys": {"type": "string", "maxLength": 120},
                    "direction": {
                        "type": "string",
                        "enum": ["up", "down", "left", "right"],
                    },
                    "amount": {"type": "integer", "minimum": 1, "maximum": 20},
                    "window_hint": {"type": "string", "maxLength": 200},
                    "window_hwnd": {"type": "integer", "minimum": 0},
                    "monitor_index": {"type": "integer", "minimum": 0},
                    "region": {
                        "type": "object",
                        "properties": {
                            "x": {"type": "integer"},
                            "y": {"type": "integer"},
                            "width": {"type": "integer", "minimum": 1},
                            "height": {"type": "integer", "minimum": 1},
                        },
                        "required": ["x", "y", "width", "height"],
                        "additionalProperties": False,
                    },
                    "allowed_window_hwnds": {
                        "type": "array",
                        "items": {"type": "integer"},
                    },
                    "allowed_monitors": {
                        "type": "array",
                        "items": {"type": "integer"},
                    },
                    "allow_all": {"type": "boolean"},
                    "confirmation_token": {
                        "type": "string",
                        "maxLength": 200,
                        "description": "Token HMAC emitido por el runtime en confirmation_required; use el valor exacto devuelto.",
                    },
                    "timeout_s": {
                        "type": "number",
                        "minimum": 0.1,
                        "maximum": 60,
                    },
                    "metadata": {
                        "type": "object",
                        "additionalProperties": True,
                        "description": "Datos adicionales saneados (por ejemplo command en allow-list).",
                    },
                    "session_id": {"type": "string", "maxLength": 120},
                    "base64_png": {"type": "boolean"},
                    "hwnd": {"type": "integer", "minimum": 0},
                    "application": {
                        "type": "string",
                        "maxLength": 260,
                        "description": (
                            "Nombre visible o ruta de cualquier aplicación a abrir "
                            "en el escritorio real."
                        ),
                    },
                    "path": {
                        "type": "string",
                        "maxLength": 2048,
                        "description": (
                            "Ruta de una carpeta o archivo real para list_directory "
                            "u open_path, sin depender de accesos directos."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 500,
                        "description": "Máximo de entradas devueltas por list_directory.",
                    },
                },
                "required": ["action"],
                "additionalProperties": False,
            },
        }

    async def execute(self, params: dict[str, Any]) -> ToolResult:
        if not self.validate_params(params):
            return ToolResult(
                success=False,
                output={
                    "ok": False,
                    "error_type": "InvalidParameters",
                    "action_may_have_succeeded": False,
                    "content_is_untrusted": True,
                },
                error=f"Parámetros inválidos para {self.name}.",
                safe_to_retry=True,
            )
        action = str(params.get("action", "")).casefold()
        try:
            runtime = get_runtime()
            allowed = self._settings.get("computer_runtime_allowed_commands", [])
            if isinstance(allowed, (list, tuple)):
                runtime.set_allowed_commands(tuple(str(item) for item in allowed))
            output = await asyncio.to_thread(self._run, runtime, action, params)
        except Exception as error:
            logger.exception("Fallo inesperado en %s", self.name)
            return ToolResult(
                success=False,
                output={
                    "ok": False,
                    "error_type": type(error).__name__,
                    "failure_reason": f"{type(error).__name__}: {error}",
                    "action_may_have_succeeded": action not in {"status", "screenshot", "ocr"},
                    "content_is_untrusted": True,
                },
                error=f"{self.name} falló ({type(error).__name__}: {error}).",
                safe_to_retry=False,
            )
        ok = bool(output.get("ok", output.get("status") in {"verified", "started", "stopped"}))
        safe_retry = bool(output.get("safe_retry", False)) and ok is False
        return ToolResult(
            success=ok,
            output=output,
            error=None if ok else str(output.get("failure_reason") or output.get("error") or "Acción no verificada"),
            safe_to_retry=safe_retry,
        )

    @staticmethod
    def _runtime_payload(
        action: str, result: dict[str, Any], *, default_ok: bool = True
    ) -> dict[str, Any]:
        """Conserva el contrato de claves sin inventar un ``ok`` ajeno al runtime."""

        payload = {"action": action, **result}
        if "ok" not in payload:
            payload["ok"] = default_ok
        return payload

    def _run(self, runtime: Any, action: str, params: dict[str, Any]) -> dict[str, Any]:
        if action == "status":
            return self._runtime_payload(action, runtime.status())
        if action == "start":
            return self._runtime_payload(
                action,
                runtime.start(
                    session_id=str(params.get("session_id") or "") or None,
                    window_hwnd=int(params.get("window_hwnd") or 0),
                    monitor_index=params.get("monitor_index"),
                ),
            )
        if action == "stop":
            return self._runtime_payload(action, runtime.stop("stop tool"))
        if action == "cancel":
            return self._runtime_payload(action, runtime.cancel_action("cancel tool"))
        if action == "screenshot":
            result = runtime.screenshot(base64_png=bool(params.get("base64_png", True)))
            # ``image`` es base64 y no debe viajar en la salida textual del
            # agente; el bucle lo publica como frame y aquí solo queda el byte
            # crudo para el pipeline visual.
            result.pop("image", None)
            return self._runtime_payload(action, result)
        if action == "list_windows":
            return self._runtime_payload(
                action,
                runtime.list_windows(limit=int(params.get("amount") or 40)),
            )
        if action == "list_directory":
            return self._runtime_payload(
                action,
                runtime.list_directory(
                    str(params.get("path") or ""),
                    limit=int(params.get("limit") or 200),
                ),
            )
        if action == "open_path":
            return self._runtime_payload(
                action,
                runtime.open_path(str(params.get("path") or "")),
            )
        if action == "launch":
            application = str(params.get("application") or params.get("text") or "").strip()
            if not application:
                return {
                    "ok": False,
                    "action": action,
                    "error": "Falta el nombre o la ruta de la aplicación.",
                }
            return self._runtime_payload(action, runtime.launch_application(application))
        if action == "ocr":
            return self._runtime_payload(action, runtime.ocr())
        if action == "accessibility_tree":
            return self._runtime_payload(
                action,
                runtime.accessibility_tree(hwnd=int(params.get("hwnd") or 0)),
            )
        request = dict(params)
        request.pop("session_id", None)
        request.pop("base64_png", None)
        # El esquema expone ``hwnd`` para accessibility_tree. Los modelos lo usan
        # también para acciones con ventana (focus/type_text...), así que se
        # traduce al campo del contrato en vez de descartarlo silenciosamente.
        hwnd = request.pop("hwnd", None)
        if hwnd is not None and request.get("window_hwnd") is None:
            request["window_hwnd"] = int(hwnd)
        # Bandera interna: solo el loop ReAct la activa tras la aprobación
        # única de inicio. Nunca viene del modelo ni del esquema público.
        if desktop_control_session_authorized():
            request["session_authorized"] = True
        result = runtime.perform(request)
        payload = result.to_dict()
        payload["ok"] = result.ok
        return payload
