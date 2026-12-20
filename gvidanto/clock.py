"""Time helpers.

Every component that needs the current time takes a clock, so that tests are
deterministic. Times are stored as UTC ISO-8601 text with a ``Z`` suffix.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable

Clock = Callable[[], str]

_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def format_time(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime(_FORMAT)


def utc_now() -> str:
    return format_time(datetime.now(timezone.utc))


def parse_time(text: str) -> datetime:
    """Parse a time written by :func:`format_time`; ``ValueError`` otherwise."""
    return datetime.strptime(text, _FORMAT).replace(tzinfo=timezone.utc)


def is_time(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parse_time(value)
    except ValueError:
        return False
    return True


def shifted(text: str, seconds: float) -> str:
    return format_time(parse_time(text) + timedelta(seconds=seconds))


def seconds_between(earlier: str, later: str) -> float:
    return (parse_time(later) - parse_time(earlier)).total_seconds()


def compact(text: str) -> str:
    """The same moment in a form that is safe inside a file name."""
    return parse_time(text).strftime("%Y%m%dT%H%M%SZ")
