import asyncio
import logging
import time

import pytest
from websockets.exceptions import InvalidURI

import services.agent.relay_client as relay_client


@pytest.mark.parametrize(
    "connect_error",
    [
        ValueError("Invalid URI: not-a-wss-url"),
        InvalidURI("not-a-wss-url", "invalid relay scheme"),
    ],
    ids=["value-error", "invalid-uri"],
)
def test_invalid_relay_url_is_logged_and_retried(monkeypatch, caplog, connect_error):
    attempts = []
    sleeps = []

    async def failing_connect(url, headers):
        attempts.append(url)
        raise connect_error

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(relay_client, "_connect", failing_connect)
    monkeypatch.setattr(
        relay_client,
        "_read_pairing",
        lambda path: ("pairing-token", time.time() + 3600),
    )
    monkeypatch.setattr(relay_client.asyncio, "sleep", fake_sleep)

    with caplog.at_level(logging.WARNING, logger="helix.relay.client"):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(
                relay_client.run_relay_connector(
                    "not-a-wss-url", "pairing.json", 18765, "desktop-token"
                )
            )

    assert attempts == ["not-a-wss-url"] * 3
    assert sleeps == [2.0, 4.0, 8.0]
    assert "Relay connector unavailable" in caplog.text
