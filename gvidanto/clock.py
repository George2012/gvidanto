"""Time helpers.

Every component that needs the current time takes a clock, so that tests are
deterministic. Times are stored as UTC ISO-8601 text with a ``Z`` suffix.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Callable

Clock = Callable[[], str]

_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

#: A time as a person or a host writes it. Leading zeros may be missing; the zone is ``Z``, ``UTC`` or an offset.
_GIVEN = re.compile(
    r"\A(\d{4})-(\d{1,2})-(\d{1,2})[Tt ] ?(\d{1,2}):(\d{1,2})(?::(\d{1,2})(?:\.\d{1,9})?)?"
    r"(?: ?([Zz]|UTC|utc)| ?([+-])(\d{1,2})(?::?(\d{2}))?)?\Z", re.ASCII
)

#: The years a typed time may name. Beyond them it is a slip, and adding a wait to it could leave the calendar.
_YEARS = (2000, 2199)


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


def read_time(text: object, zone: tzinfo | None = None) -> str:
    """A time somebody typed, as the canonical UTC text this module stores; ``ValueError`` when it is none.

    Used only where a time enters: ``2030-1-5T7:03+02:00`` and
    ``2030-01-05T05:03:00Z`` are the same moment and are stored alike. The
    offset may move the date, over a month or a year too. A time without a
    zone is read in ``zone`` when the caller knows the owner's, and refused
    otherwise: guessing could be wrong by hours. In ``zone``, a time that a
    clock change skips or repeats is refused as well, because it names no
    single moment.
    """
    found = _GIVEN.match(text.strip()) if isinstance(text, str) else None
    if found is None:
        raise ValueError("not a time such as 2030-01-31T18:00:00Z")
    year, month, day, hour, minute = (int(part) for part in found.groups()[:5])
    second = int(found.group(6) or 0)
    if found.group(7):
        given: tzinfo = timezone.utc
    elif found.group(8):
        hours, minutes = int(found.group(9)), int(found.group(10) or 0)
        if hours > 14 or minutes > 59 or (hours == 14 and minutes):
            raise ValueError("no time zone has this offset")
        given = timezone((1 if found.group(8) == "+" else -1) * timedelta(hours=hours, minutes=minutes))
    elif zone is not None:
        given = zone
    else:
        raise ValueError("the time names no time zone: end it with Z for UTC, or with an offset such as +02:00")
    if not _YEARS[0] <= year <= _YEARS[1]:
        raise ValueError(f"the year is out of range: expected {_YEARS[0]} to {_YEARS[1]}")
    moment = datetime(year, month, day, hour, minute, second, tzinfo=given)
    try:
        if given.utcoffset(moment) != given.utcoffset(moment.replace(fold=1)):
            raise ValueError("a clock change skips or repeats this time: give it with an offset such as +02:00")
        return format_time(moment)
    except OverflowError:
        raise ValueError("the time is out of range") from None


def reached(moment: str, now: str) -> bool:
    """Whether ``moment`` has come: at the exact second it has.

    The one comparison behind every "may it be tried now", "is it overdue"
    and "is this record news", so that no two of them disagree at the edge.
    """
    return parse_time(now) >= parse_time(moment)


def shifted(text: str, seconds: float) -> str:
    return format_time(parse_time(text) + timedelta(seconds=seconds))


def seconds_between(earlier: str, later: str) -> float:
    return (parse_time(later) - parse_time(earlier)).total_seconds()


def compact(text: str) -> str:
    """The same moment in a form that is safe inside a file name."""
    return parse_time(text).strftime("%Y%m%dT%H%M%SZ")
