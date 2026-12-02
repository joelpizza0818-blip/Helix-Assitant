"""Desktop-side connector for the HELIX Mobile relay."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import websockets
from websockets.exceptions import ConnectionClosed, InvalidURI

LOGGER = logging.getLogger("helix.relay.client")


def _read_pairing(path: str | None) -> tuple[str, float] | None:
    if not path:
        return None
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        token = payload.get("token")
        expires_at = payload.get("expires_at")
        if not isinstance(token, str) or not token:
            return None
        if not isinstance(expires_at, (int, float)) or expires_at <= time.time():
            return None
        return token, float(expires_at)
    except (OSError, ValueError, TypeError):
        return None


def _derive_relay_socket_url(payload: dict[str, Any]) -> str:
    """Build the room socket URL from the credentials file written by Desktop.

    Electron stores ``workerApiUrl`` and ``roomId`` (not a ready-made ``url``)
    in ``mobile-relay.json``. Mirror ``socketUrl()`` from mobile-relay-client.ts
    so the Python connector uses the same room endpoint and ws/wss scheme.
    """

    if not isinstance(payload, dict):
        return ""
    worker = payload.get("workerApiUrl")
    room_id = payload.get("roomId")
    if not isinstance(worker, str) or not worker.strip():
        return ""
    if not isinstance(room_id, str) or not room_id.strip():
        return ""
    room_id = room_id.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", room_id):
        return ""
    parts = urlsplit(worker.strip())
    if parts.scheme not in {"http", "https", "ws", "wss"} or not parts.netloc:
        return ""
    scheme = "wss" if parts.scheme in {"https", "wss"} else "ws"
    return urlunsplit((scheme, parts.netloc, f"/v1/rooms/{room_id}/socket", "", ""))


def _read_relay_url(source: str | None) -> str:
    if not source:
        return ""
    try:
        candidate = Path(source)
        if candidate.is_file():
            payload = json.loads(candidate.read_text(encoding="utf-8"))
            value = payload.get("url")
            if isinstance(value, str) and value.strip():
                return value.strip()
            return _derive_relay_socket_url(payload)
    except (OSError, ValueError, TypeError):
        return ""
    return source.strip()


async def _pipe(source: Any, target: Any) -> None:
    async for message in source:
        await target.send(message)


async def _connect(url: str, headers: dict[str, str]) -> Any:
    """Support websockets 12 (extra_headers) and 15+ (additional_headers)."""
    kwargs = {
        "max_size": 16 * 1024 * 1024,
        "ping_interval": 20,
        "ping_timeout": 20,
    }
    try:
        return await websockets.connect(url, additional_headers=headers, **kwargs)
    except TypeError as error:
        if "additional_headers" not in str(error):
            raise
        return await websockets.connect(url, extra_headers=headers, **kwargs)


async def _watch_pairing(path: str, token: str, relay: Any, local: Any) -> None:
    transient_misses = 0
    while True:
        await asyncio.sleep(1)
        current = _read_pairing(path)
        if current is None:
            transient_misses += 1
            if transient_misses < 3:
                continue
        elif current[0] == token:
            transient_misses = 0
            continue
        await relay.close(code=4003, reason="Pairing rotated or expired")
        await local.close()
        return


async def run_relay_connector(
    relay_url: str | None,
    pairing_file: str | None,
    local_port: int,
    desktop_token: str,
) -> None:
    """Keep a Desktop agent connected to the relay while a pairing is live."""
    if not relay_url or not pairing_file:
        return
    backoff_seconds = 2.0
    while True:
        configured_url = _read_relay_url(relay_url)
        if not configured_url:
            await asyncio.sleep(1)
            continue
        pairing = _read_pairing(pairing_file)
        if pairing is None:
            await asyncio.sleep(1)
            continue
        token, expires_at = pairing
        relay = None
        local = None
        try:
            relay = await _connect(
                configured_url,
                {
                    "Authorization": f"Bearer {token}",
                    "X-HELIX-Role": "desktop",
                    "X-HELIX-Pairing-Expires": str(expires_at),
                },
            )
            local = await _connect(
                f"ws://127.0.0.1:{local_port}",
                {"Authorization": f"Bearer {desktop_token}"},
            )
            LOGGER.info("Desktop relay connector established")
            backoff_seconds = 2.0
            tasks = [
                asyncio.create_task(_pipe(local, relay)),
                asyncio.create_task(_pipe(relay, local)),
                asyncio.create_task(_watch_pairing(pairing_file, token, relay, local)),
            ]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            for task in done:
                if not task.cancelled():
                    task.exception()
        except (
            OSError,
            ConnectionClosed,
            asyncio.TimeoutError,
            InvalidURI,
            ValueError,
        ) as error:
            LOGGER.warning("Relay connector unavailable: %s", error)
        finally:
            if relay is not None:
                await relay.close()
            if local is not None:
                await local.close()
        await asyncio.sleep(backoff_seconds)
        backoff_seconds = min(backoff_seconds * 2.0, 15.0)
