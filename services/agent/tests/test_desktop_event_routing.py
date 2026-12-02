from services.agent.core.desktop_event_routing import (
    conversation_id_for_desktop_request,
    select_desktop_event_recipients,
)


def test_browser_frames_only_reach_clients_registered_for_the_conversation():
    cli_client = object()
    mobile_client = object()
    unrelated_client = object()
    clients = {cli_client, mobile_client, unrelated_client}
    conversation_clients = {
        "cli_conv_1": {cli_client},
        "mobile_device_1": {mobile_client},
    }

    recipients = select_desktop_event_recipients(
        "BROWSER_FRAME",
        {"conversation_id": "cli_conv_1"},
        clients,
        conversation_clients,
    )

    assert recipients == {cli_client}


def test_browser_frames_without_a_conversation_have_no_recipients():
    assert select_desktop_event_recipients(
        "BROWSER_FRAME",
        {},
        {object()},
        {},
    ) == set()


def test_desktop_stream_start_registers_its_mobile_conversation():
    device_id = "abcdefghijklmnopqrstuvwxyz123456"
    assert conversation_id_for_desktop_request({
        "type": "DESKTOP_STREAM_START",
        "payload": {"source_device_id": device_id},
    }) == f"mobile_{device_id}"
    assert conversation_id_for_desktop_request({
        "type": "DESKTOP_STREAM_START",
        "payload": {"source_device_id": "invalid"},
    }) is None


def test_browser_progress_only_reaches_clients_registered_for_the_conversation():
    first_client = object()
    second_client = object()

    recipients = select_desktop_event_recipients(
        "BROWSER_PROGRESS",
        {"conversation_id": "conversation-1"},
        {first_client, second_client},
        {"conversation-1": {first_client}},
    )

    assert recipients == {first_client}


def test_question_cards_only_reach_the_conversation_device():
    mobile_client = object()
    unrelated_client = object()
    conversation_id = "mobile_abcdefghijklmnopqrstuvwxyz123456"

    recipients = select_desktop_event_recipients(
        "USER_QUESTION",
        {"conversation_id": conversation_id},
        {mobile_client, unrelated_client},
        {conversation_id: {mobile_client}},
    )

    assert recipients == {mobile_client}


def test_non_browser_events_keep_the_existing_broadcast_behavior():
    clients = {object(), object()}
    recipients = select_desktop_event_recipients(
        "AGENT_MESSAGE",
        {},
        clients,
        {},
    )

    assert recipients == clients
    assert recipients is not clients
