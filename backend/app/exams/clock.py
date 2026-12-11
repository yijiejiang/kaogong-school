"""Calculate exam time while excluding paused intervals."""

from datetime import UTC, datetime
from math import ceil

from app.db.models import Attempt


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def active_seconds(attempt: Attempt, at: datetime) -> float:
    cutoff = min(_aware(attempt.paused_at), _aware(at)) if attempt.paused_at else _aware(at)
    elapsed = (cutoff - _aware(attempt.started_at)).total_seconds()
    return max(0.0, elapsed - attempt.paused_seconds)


def timer_state(attempt: Attempt, duration_minutes: int, at: datetime) -> dict:
    remaining = max(0.0, duration_minutes * 60 - active_seconds(attempt, at))
    return {
        "timer_paused": attempt.paused_at is not None,
        "remaining_seconds": ceil(remaining),
        "remaining_milliseconds": ceil(remaining * 1000),
    }
