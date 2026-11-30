from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from services.agent.voice.confirmations import ConversationConfirmationManager
from services.agent.voice.manager import VoiceSessionManager
from services.agent.voice.protocol import VoiceConfig
from services.agent.voice.session import LIVE_CONTINUATION_GRACE_MS, VoiceSession


def _make_session(sent: list[dict]) -> VoiceSession:
    event_bus = MagicMock()
    event_bus.publish = AsyncMock()
    stt = MagicMock()
    stt.name = "stub-stt"
    stt.available = True
    tts = None
    return VoiceSession(
        session_id="meet-session-1234",
        event_bus=event_bus,
        send=AsyncMock(side_effect=lambda payload: sent.append(payload)),
        stt=stt,
        tts=tts,
        confirmation_manager=ConversationConfirmationManager(event_bus),
        config=VoiceConfig(mode="live", tts_enabled=False).normalized(),
    )


def test_live_continuation_grace_is_low_latency():
    assert LIVE_CONTINUATION_GRACE_MS <= 250


@pytest.mark.asyncio
async def test_subagent_lifecycle_narrates_task_and_dialogued_failure():
    sent: list[dict] = []
    session = _make_session(sent)
    await session.start()
    session.collaboration = {"group_id": None, "profile_ids": ["harvey"], "started_at": 1.0}

    await session.on_subagent_lifecycle(
        "SUBAGENT_SPAWNED",
        {"profile_id": "harvey", "name": "Harvey", "role": "research", "task": "Revisar logs"},
    )
    await session.on_subagent_lifecycle(
        "SUBAGENT_FAILED",
        {"profile_id": "harvey", "name": "Harvey", "role": "research", "error": "Timeout en API"},
    )
    await asyncio.sleep(0.15)
    await session.close()

    texts = [item["payload"] for item in sent if item.get("type") == "VOICE_ASSISTANT_TEXT"]
    kinds = [item.get("utterance_kind") for item in texts]
    assert "task_update" in kinds
    assert "failure_report" in kinds
    failure_msg = next(item for item in texts if item.get("utterance_kind") == "failure_report")
    assert "Timeout en API" in failure_msg["text"]


@pytest.mark.asyncio
async def test_group_message_marks_cross_agent_communication():
    sent: list[dict] = []
    session = _make_session(sent)
    await session.start()

    await session.on_group_message(
        {
            "sender_id": "harvey",
            "sender_name": "Harvey",
            "recipient_id": "joel",
            "recipient_name": "Joel",
            "content": "Joel, pásame los logs de red.",
            "mentions": ["joel"],
        }
    )
    await asyncio.sleep(0.15)
    await session.close()

    texts = [item["payload"] for item in sent if item.get("type") == "VOICE_ASSISTANT_TEXT"]
    assert len(texts) == 1
    assert texts[0]["utterance_kind"] == "cross_agent"
    assert texts[0]["target_agent_id"] == "joel"
    assert texts[0]["agent_name"] == "Harvey"


@pytest.mark.asyncio
async def test_orchestration_failed_emits_dialogued_failure_report():
    sent: list[dict] = []
    session = _make_session(sent)
    await session.start()

    await session.on_orchestration_failed({"error": "RATE_LIMIT", "message": "Límite de peticiones"})
    await session.close()

    texts = [item["payload"] for item in sent if item.get("type") == "VOICE_ASSISTANT_TEXT"]
    assert any(item.get("utterance_kind") == "failure_report" for item in texts)


@pytest.mark.asyncio
async def test_manager_routes_ephemeral_collaboration_group_messages():
    event_bus = MagicMock()
    event_bus.subscribe = AsyncMock()
    event_bus.unsubscribe = AsyncMock()
    stt = MagicMock()
    stt.name = "stub-stt"
    stt.available = True
    manager = VoiceSessionManager(
        event_bus,
        ConversationConfirmationManager(event_bus),
        stt_factory=lambda: stt,
        tts_factory=lambda _v: None,
    )
    sent: list[dict] = []

    async def send(payload: dict):
        sent.append(payload)

    await manager.handle_message(
        "VOICE_SESSION_START",
        {"session_id": "meet-ephemeral-1", "mode": "live", "tts_enabled": False},
        send,
    )
    await manager.handle_message(
        "VOICE_COLLABORATION_START",
        {"session_id": "meet-ephemeral-1", "profile_ids": ["harvey", "joel"]},
        send,
    )
    await manager._on_group_message(
        "SUBAGENT_GROUP_MESSAGE",
        {
            "group_id": "grp-auto-1",
            "message": {
                "sender_id": "harvey",
                "sender_name": "Harvey",
                "mentions": ["joel"],
                "content": "Joel, revisa la latencia.",
            },
        },
    )
    await asyncio.sleep(0.15)
    await manager.shutdown()

    texts = [item["payload"] for item in sent if item.get("type") == "VOICE_ASSISTANT_TEXT"]
    assert any(item.get("utterance_kind") == "cross_agent" for item in texts)
