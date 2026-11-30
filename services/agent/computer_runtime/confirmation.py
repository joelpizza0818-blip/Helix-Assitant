"""Challenge de confirmación firmado para acciones consecuenciales.

El runtime emite un token opaco con HMAC-SHA256. El secreto vive solo en la
instancia activa, el token expira, solo se acepta una vez y está ligado a la
huella canónica de la acción y de la sesión. ``ALLOW_ALL`` no puede fabricar ni
eludir este challenge.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class ConfirmationChallenge:
    token: str
    expires_at: float
    fingerprint: str
    session_id: str


class ConfirmationManager:
    """Emite y valida tokens de confirmación de un solo uso."""

    def __init__(self, *, ttl_s: float = 30.0) -> None:
        self.ttl_s = max(1.0, float(ttl_s))
        self._secret = secrets.token_bytes(32)
        self._used: set[str] = set()

    @staticmethod
    def fingerprint(
        action: str,
        request: Mapping[str, Any] | Any,
        *,
        session_id: str = "",
    ) -> str:
        """Huella estable de la acción, sin incluir el propio token."""

        if isinstance(request, Mapping):
            values = dict(request)
        elif hasattr(request, "__dict__"):
            values = dict(vars(request))
        else:
            values = {"value": request}
        values.pop("confirmation_token", None)
        values.pop("allow_all", None)
        values.pop("session_authorized", None)
        canonical = json.dumps(
            {
                "action": str(action),
                "request": _jsonable(values),
                "session_id": str(session_id),
            },
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def issue(
        self,
        *,
        action: str,
        request: Mapping[str, Any] | Any,
        session_id: str = "",
        reasons: list[str] | None = None,
    ) -> ConfirmationChallenge:
        fingerprint = self.fingerprint(action, request, session_id=session_id)
        expires_at = time.time() + self.ttl_s
        payload = f"{session_id}|{action}|{fingerprint}|{int(expires_at * 1000)}".encode()
        signature = hmac.new(self._secret, payload, hashlib.sha256).hexdigest()
        token = f"{int(expires_at * 1000)}.{signature}"
        return ConfirmationChallenge(
            token=token,
            expires_at=expires_at,
            fingerprint=fingerprint,
            session_id=session_id,
        )

    def validate(
        self,
        token: str,
        *,
        action: str,
        request: Mapping[str, Any] | Any,
        session_id: str = "",
    ) -> tuple[bool, str]:
        """Devuelve ``(válido, motivo)``; consume el token si es correcto."""

        if not token or not isinstance(token, str):
            return False, "falta el token de confirmación emitido por el runtime"
        try:
            expires_ms_raw, signature = token.split(".", 1)
            expires_ms = int(expires_ms_raw)
        except (ValueError, TypeError):
            return False, "token de confirmación mal formado"
        if time.time() * 1000 >= expires_ms:
            return False, "el token de confirmación expiró"
        fingerprint = self.fingerprint(action, request, session_id=session_id)
        payload = f"{session_id}|{action}|{fingerprint}|{expires_ms}".encode()
        expected = hmac.new(self._secret, payload, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return False, "token de confirmación inválido para esta acción o sesión"
        if token in self._used:
            return False, "el token de confirmación ya fue usado"
        self._used.add(token)
        return True, ""


def _jsonable(value: Any) -> Any:
    """Convierte dataclasses/enums/bytes en valores serializables de forma estable."""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        return list(value)
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "value") and isinstance(getattr(value, "value"), (str, int, float, bool)):
        return getattr(value, "value")
    if hasattr(value, "__dict__"):
        return _jsonable(vars(value))
    return str(value)
