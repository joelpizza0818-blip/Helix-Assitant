from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Optional

_current_page: Optional[dict[str, Any]] = None
_stale_until: Optional[datetime] = None


def update_current_page(page: dict[str, Any]) -> None:
    global _current_page, _stale_until
    _current_page = deepcopy(page)
    _stale_until = None


def get_current_page(max_age_seconds: int = 300) -> Optional[dict[str, Any]]:
    if _current_page is None:
        return None
    captured_at = _current_page.get("captured_at")
    if not isinstance(captured_at, str):
        return None
    try:
        timestamp = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if timestamp.tzinfo is None:
        return None
    age = (datetime.now(timezone.utc) - timestamp).total_seconds()
    if age < -60 or age > max_age_seconds:
        return None
    if _stale_until is not None:
        return None
    return deepcopy(_current_page)


def clear_current_page() -> None:
    """Mark the page stale without destroying the last usable snapshot.

    Companion navigation briefly clears the published page before the new
    snapshot arrives. Keeping it in memory prevents a transient empty read;
    callers still receive it only through the explicit stale recovery path.
    """
    global _stale_until
    if _current_page is not None:
        _stale_until = datetime.now(timezone.utc)


def get_stale_page(max_age_seconds: int = 30) -> Optional[dict[str, Any]]:
    if _current_page is None or _stale_until is None:
        return None
    captured_at = _current_page.get("captured_at")
    if not isinstance(captured_at, str):
        return None
    try:
        timestamp = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if timestamp.tzinfo is None or (datetime.now(timezone.utc) - timestamp).total_seconds() > max_age_seconds:
        return None
    page = deepcopy(_current_page)
    page["stale"] = True
    return page
