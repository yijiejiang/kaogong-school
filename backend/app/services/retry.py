"""统一识别临时性错误，供后台任务决定是否自动重试。"""

from __future__ import annotations

import asyncio

from sqlalchemy.exc import OperationalError

_RETRYABLE_TOKENS = (
    "connection",
    "timeout",
    "timed out",
    "time out",
    "network",
    "temporarily",
    "temporary",
    "unavailable",
    "reset by peer",
    "broken pipe",
    "eof",
    "rate limit",
    "too many requests",
    "server error",
    "bad gateway",
    "overloaded",
    "try again",
    "retry",
)

_PERMANENT_TOKENS = (
    "authentication",
    "api key",
    "api_key",
    "unauthorized",
    "forbidden",
    "permission",
    "invalid model",
    "model_not_found",
    "does not exist",
    "invalid request",
    "bad request",
    "validation",
)


def is_retryable_error(exc: BaseException) -> bool:
    flag = getattr(exc, "retryable", None)
    if isinstance(flag, bool):
        return flag
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int):
        if status in {408, 409, 425, 429} or status >= 500:
            return True
        if 400 <= status < 500:
            return False
    if isinstance(
        exc, (ConnectionError, TimeoutError, asyncio.TimeoutError, OSError)
    ):
        return True
    if isinstance(exc, OperationalError):
        text = str(exc).lower()
        return "locked" in text or "busy" in text
    text = f"{type(exc).__name__} {exc}".lower()
    if any(token in text for token in _RETRYABLE_TOKENS):
        return True
    if any(token in text for token in _PERMANENT_TOKENS):
        return False
    return False


def error_text(exc: BaseException, limit: int = 300) -> str:
    text = str(exc).strip()
    return (text or exc.__class__.__name__)[:limit]
