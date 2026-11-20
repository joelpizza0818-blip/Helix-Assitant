"""Instancia compartida del motor.

La creación es perezosa y no toca código nativo hasta la primera operación. Un
fallo al inicializar el adaptador se guarda en el motor y se devuelve como
error tipado en cada herramienta; nunca se propaga hasta el proceso del agente.
"""

from __future__ import annotations

import json
import threading
from typing import Any

from .engine import ComputerUseEngine

_ENGINE: ComputerUseEngine | None = None
_LOCK = threading.RLock()
_LAST_SETTINGS_KEY: str | None = None


def get_engine(settings: dict[str, Any] | None = None) -> ComputerUseEngine:
    global _ENGINE, _LAST_SETTINGS_KEY
    with _LOCK:
        if _ENGINE is None:
            _ENGINE = ComputerUseEngine(settings=settings)
            _LAST_SETTINGS_KEY = _settings_key(settings)
        elif settings is not None:
            key = _settings_key(settings)
            if key != _LAST_SETTINGS_KEY:
                _ENGINE.configure(settings)
                _LAST_SETTINGS_KEY = key
        return _ENGINE


def configure_engine(settings: dict[str, Any]) -> ComputerUseEngine:
    return get_engine(settings)


def reset_engine() -> None:
    """Descarta la instancia; útil en pruebas y al cambiar de plataforma."""
    global _ENGINE, _LAST_SETTINGS_KEY
    with _LOCK:
        if _ENGINE is not None:
            try:
                _ENGINE.stop_emergency_stop()
            except Exception:
                pass
        _ENGINE = None
        _LAST_SETTINGS_KEY = None


def _settings_key(settings: dict[str, Any] | None) -> str:
    if not isinstance(settings, dict):
        return "default"
    try:
        relevant = {
            key: value
            for key, value in settings.items()
            if str(key).startswith("computer_use_")
        }
        return json.dumps(relevant, sort_keys=True, default=str)
    except Exception:
        return f"fallback:{id(settings)}"
