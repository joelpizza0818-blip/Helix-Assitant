import re

# Events that always carry a conversation identity and must never be broadcast.
_STRICT_CONVERSATION_EVENTS = {
    "BROWSER_FRAME",
    "BROWSER_PROGRESS",
    "DESKTOP_FRAME",
    "USER_QUESTION",
    "USER_QUESTION_RESOLVED",
}

# Desktop telemetry may be scoped when the producer supplies an identity. Older
# producers (for example the global gesture engine) still emit these events
# without one; those keep their historical broadcast behavior.
_IDENTITY_SCOPED_EVENTS = {"DESKTOP_CURSOR", "HAND_LANDMARKS", "COMPUTER_RUNTIME"}


def conversation_id_for_desktop_request(message: dict) -> str | None:
    payload = message.get("payload")
    if not isinstance(payload, dict):
        return None
    if message.get("type") == "USER_TEXT":
        conversation_id = payload.get("conversation_id")
        return conversation_id if isinstance(conversation_id, str) else None
    if message.get("type") == "DESKTOP_STREAM_START":
        device_id = payload.get("source_device_id")
        if isinstance(device_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{20,64}", device_id):
            return f"mobile_{device_id}"
    return None


def select_desktop_event_recipients(
    event_name: str,
    payload: dict,
    clients: set,
    conversation_clients: dict[str, set],
) -> set:
    has_identity = isinstance(payload.get("conversation_id"), str) or isinstance(
        payload.get("source_device_id"), str
    )
    if event_name not in _STRICT_CONVERSATION_EVENTS and not (
        event_name in _IDENTITY_SCOPED_EVENTS and has_identity
    ):
        return clients.copy()
    conversation_id = payload.get("conversation_id")
    if not isinstance(conversation_id, str):
        device_id = payload.get("source_device_id")
        if isinstance(device_id, str):
            conversation_id = f"mobile_{device_id}"
        else:
            return set()
    return conversation_clients.get(conversation_id, set()).copy()
