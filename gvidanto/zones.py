"""The time zone in which times are shown to a person.

Times are stored in UTC and nothing else is ever stored. Only what a person
reads is converted, and every shown time carries its date and its offset
from UTC, so that it cannot be taken for a time of another zone and a wait
that crosses midnight is seen to do so.

The zone is, in this order: the one the run was started with (``timezone``
of the state: a name such as ``Europe/Berlin``, ``UTC``, or ``local``), the
one of this computer, UTC. A name this computer has no data for (Windows
has none without an extra package) falls through to the next.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone, tzinfo

from gvidanto.clock import is_time, parse_time

UTC = timezone.utc
#: The word for the zone of this computer.
LOCAL = "local"
#: What the setting ``reports.timezone`` accepts.
CHOICES = ("auto", "utc", LOCAL)

_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_+-]{0,31}(?:/[A-Za-z0-9_+-]{1,32}){0,2}\Z")


def is_name(value: object) -> bool:
    """Whether ``value`` has the form of a time zone name. Whether this computer knows it is not asked."""
    return isinstance(value, str) and bool(_NAME.match(value))


class _Local(tzinfo):
    """The zone of this computer, with the offset it had at the moment that is shown."""

    def _offset(self, moment: datetime | None) -> timedelta:
        if moment is None:
            return timedelta(0)
        try:
            return moment.replace(tzinfo=None).astimezone().utcoffset() or timedelta(0)
        except (OSError, OverflowError, ValueError):
            return timedelta(0)

    def utcoffset(self, moment: datetime | None) -> timedelta:
        return self._offset(moment)

    def dst(self, moment: datetime | None) -> timedelta:
        return timedelta(0)

    def tzname(self, moment: datetime | None) -> str:
        return LOCAL

    def fromutc(self, moment: datetime) -> datetime:
        try:
            return moment.replace(tzinfo=UTC).astimezone().replace(tzinfo=self)
        except (OSError, OverflowError, ValueError):
            return moment


def local() -> tzinfo:
    """The zone of this computer."""
    return _Local()


def is_known(name: object) -> bool:
    """Whether times can be shown in the zone a run names; a run that names none is shown in the computer's."""
    if name is None or name == LOCAL or isinstance(name, str) and name.upper() == "UTC":
        return True
    return _named(name) is not None


def _named(name: object) -> tzinfo | None:
    if not is_name(name):
        return None
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(str(name))
    except Exception:  # noqa: BLE001 - no data for the name, or damaged data: the next zone is used
        return None


def resolve(name: object = None) -> tzinfo:
    """The zone to show times in for a run whose recorded zone is ``name``."""
    if isinstance(name, str) and name.upper() == "UTC":
        return UTC
    return (_named(name) if name != LOCAL else None) or local()


def shown(value: object, zone: tzinfo = UTC) -> str | None:
    """A stored time as a person reads it, with its date and offset; ``None`` when it is no time."""
    if not is_time(value):
        return None
    moment = parse_time(str(value))
    try:
        moment = moment.astimezone(zone)
        offset = moment.utcoffset() or timedelta(0)
    except (OverflowError, ValueError):
        offset = timedelta(0)
    text = moment.isoformat(" ", "minutes")[:16]
    minutes = round(offset.total_seconds() / 60)
    if minutes == 0:
        return text + " UTC"
    hours, rest = divmod(abs(minutes), 60)
    return f"{text} UTC{'+' if minutes > 0 else '-'}{hours:02d}:{rest:02d}"


__all__ = ["CHOICES", "LOCAL", "UTC", "is_known", "is_name", "local", "resolve", "shown"]
