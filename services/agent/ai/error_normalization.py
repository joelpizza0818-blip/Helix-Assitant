"""Shared helpers for normalising provider errors.

Several providers repeat the same detection logic (quota, rate limit, image
input, authentication). Centralising the *detection* keeps the messages
provider-specific while avoiding duplicated conditionals.
"""

from __future__ import annotations

from typing import Optional


def detect_common_error_code(message: Optional[str]) -> Optional[str]:
    """Return a coarse error code for a provider message, or None."""
    lower = (message or "").lower()
    if not lower:
        return None
    if "image" in lower and ("input" in lower or "media type" in lower):
        return "INVALID_REQUEST_IMAGE"
    if any(
        term in lower
        for term in (
            "quota",
            "rate limit",
            "limit reached",
            "free usage",
            "resource_exhausted",
            "too many requests",
            "429",
        )
    ):
        return "RATE_LIMIT"
    if any(
        term in lower
        for term in ("401", "bad credentials", "unauthorized", "session token unavailable")
    ):
        return "AUTH_ERROR"
    return None