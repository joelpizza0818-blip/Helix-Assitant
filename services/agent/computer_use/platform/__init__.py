"""Adaptadores de plataforma del Computer Use Engine."""

from .base import ExecutionResult, PlatformBackend
from .factory import create_backend, current_platform, platform_supported

__all__ = [
    "ExecutionResult",
    "PlatformBackend",
    "create_backend",
    "current_platform",
    "platform_supported",
]
