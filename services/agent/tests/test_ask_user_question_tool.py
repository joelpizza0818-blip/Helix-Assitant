import asyncio

import pytest

from services.agent.core.event_bus import EventBus
from services.agent.core.react_loop import _SUBAGENT_IDENTITY
from services.agent.tools.answer_user_question_tool import AnswerUserQuestionTool
from services.agent.tools.ask_user_question_tool import AskUserQuestionTool


async def _answered_bus(answer_key="b", answer_text="opción b"):
    bus = EventBus()
    published = []

    async def auto_answer(event_name, payload):
        if event_name != "USER_QUESTION":
            return
        published.append(payload)
        await bus.publish(
            "USER_QUESTION_ANSWER",
            {
                "request_id": payload["id"],
                "key": answer_key,
                "text": answer_text,
            },
        )

    await bus.subscribe("USER_QUESTION", auto_answer)
    return bus, published


@pytest.mark.asyncio
async def test_question_card_adds_free_text_option_and_returns_choice():
    bus, published = await _answered_bus()
    tool = AskUserQuestionTool(bus)

    result = await tool.execute({
        "question": "¿cómo quieres continuar?",
        "options": [{"label": "x"}, {"label": "y"}, {"label": "z"}],
    })

    assert result.success
    assert published[0]["options"] == [
        {"key": "a", "label": "x", "free_text": False},
        {"key": "b", "label": "y", "free_text": False},
        {"key": "c", "label": "z", "free_text": False},
        {"key": "d", "label": "Escribe tu respuesta", "free_text": True},
    ]
    assert result.output["selected_option"] == "b"
    assert result.output["answer"] == "opción b"
    assert result.output["answered_by"] == "user"


@pytest.mark.asyncio
async def test_mobile_question_is_scoped_and_rejects_an_answer_from_another_device():
    bus = EventBus()
    published = []
    device_id = "abcdefghijklmnopqrstuvwxyz123456"

    async def auto_answer(event_name, payload):
        if event_name != "USER_QUESTION":
            return
        published.append(payload)
        await bus.publish("USER_QUESTION_ANSWER", {
            "request_id": payload["id"],
            "key": "a",
            "text": "Selected",
            "source_device_id": "another-device",
        })
        await bus.publish("USER_QUESTION_ANSWER", {
            "request_id": payload["id"],
            "key": "a",
            "text": "Selected",
            "source_device_id": device_id,
        })

    await bus.subscribe("USER_QUESTION", auto_answer)
    tool = AskUserQuestionTool(bus)
    result = await tool.execute_with_context(
        {"question": "Choose", "options": [{"label": "A"}]},
        conversation_id=f"mobile_{device_id}",
        source_device_id=device_id,
    )

    assert result.success
    assert published[0]["conversation_id"] == f"mobile_{device_id}"
    assert published[0]["source_device_id"] == device_id
    assert result.output["answer"] == "Selected"


@pytest.mark.asyncio
async def test_question_card_supports_more_than_three_options():
    bus, published = await _answered_bus(answer_key="f", answer_text="otra")
    tool = AskUserQuestionTool(bus)

    result = await tool.execute({
        "question": "Elige",
        "options": [{"label": str(index)} for index in range(5)],
    })

    assert result.success
    assert [option["key"] for option in published[0]["options"]] == [
        "a", "b", "c", "d", "e", "f",
    ]
    assert published[0]["options"][-1]["free_text"] is True
    assert result.output["selected_option"] == "f"


@pytest.mark.asyncio
async def test_question_card_rejects_more_than_eight_options():
    tool = AskUserQuestionTool(EventBus())
    result = await tool.execute({
        "question": "Elige",
        "options": [{"label": str(index)} for index in range(9)],
    })
    assert not result.success
    assert "1-8" in result.error


@pytest.mark.asyncio
async def test_subagent_question_is_published_with_parent_review():
    bus, published = await _answered_bus()
    tool = AskUserQuestionTool(bus)
    token = _SUBAGENT_IDENTITY.set({
        "agent_id": "child",
        "parent_id": "parent",
        "profile_id": "researcher",
    })
    try:
        result = await tool.execute({
            "question": "¿Qué ruta uso?",
            "options": [{"label": "rápida"}, {"label": "completa"}],
        })
    finally:
        _SUBAGENT_IDENTITY.reset(token)

    assert result.success
    assert published[0]["origin"] == "subagent"
    assert published[0]["origin_agent_id"] == "child"
    assert published[0]["parent_id"] == "parent"
    assert published[0]["requires_parent_review"] is True


@pytest.mark.asyncio
async def test_answer_tool_allows_parent_and_main_but_denies_asking_subagent():
    bus = EventBus()
    question_tool = AskUserQuestionTool(bus)
    answer_tool = AnswerUserQuestionTool(question_tool)
    future = asyncio.get_running_loop().create_future()
    metadata = {
        "origin_agent_id": "child",
        "parent_id": "parent",
        "profile_id": "researcher",
        "conversation_id": None,
    }
    options = [
        {"key": "a", "label": "rápida", "free_text": False},
        {"key": "b", "label": "Escribe tu respuesta", "free_text": True},
    ]
    question_tool._pending["req-1"] = {
        "future": future,
        "metadata": metadata,
        "options": options,
    }
    params = {"request_id": "req-1", "key": "a", "text": "rápida"}

    child_token = _SUBAGENT_IDENTITY.set({
        "agent_id": "child",
        "parent_id": "parent",
    })
    try:
        denied = await answer_tool.execute_with_context(params, parent_id="child")
    finally:
        _SUBAGENT_IDENTITY.reset(child_token)
    assert not denied.success
    assert "orchestrator or the parent agent" in denied.error
    assert not future.done()

    parent_token = _SUBAGENT_IDENTITY.set({
        "agent_id": "parent",
        "parent_id": None,
    })
    try:
        allowed = await answer_tool.execute_with_context(params, parent_id="parent")
    finally:
        _SUBAGENT_IDENTITY.reset(parent_token)
    assert allowed.success
    assert future.done()
    assert future.result()["answered_by"] == "agent:parent"

    question_tool._pending["req-2"] = {
        "future": asyncio.get_running_loop().create_future(),
        "metadata": {
            "origin_agent_id": None,
            "parent_id": None,
            "profile_id": None,
            "conversation_id": None,
        },
        "options": options,
    }
    orchestrator = await answer_tool.execute({
        "request_id": "req-2",
        "key": "a",
        "text": "rápida",
    })
    assert orchestrator.success
