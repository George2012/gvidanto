"""Whether a write to GitHub that was begun can still leave, or is over.

A lease says who may send. It cannot call back what a session already sent,
nor stop a process that was suspended between its last look and its request
and wakes up after the lease ended. So whoever finds a write whose result was
never stored has to know that the command that made it is through with it,
and until then sends nothing of the kind (D-184).

What can be known is kept in two places. The entry of the journal names the
attempt (``sender``) and the time by which its request has ended (``until``):
the lease of the sender lasts at least that long, and the sender asks its
clock right before the request. A small file of the checkout,
``run/<project>/sending/<sender>.json``, says which process sends, whether
the request was begun and when it ended. The file never leaves the checkout.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from gvidanto import journal, locks
from gvidanto.clock import is_time, reached, shifted
from gvidanto.textutil import read_json, write_json_atomic

#: How long a request of each kind takes at most, with the end of its program: the lease has to last that long.
#: A call of ``gh`` is ended after 60 seconds and opening a pull request makes two; a push is ended after 600.
SEND_SECONDS = {"merge": 90, "pull_request": 180, "push": 630}
#: How long GitHub may still work on a request nobody waits for any more. It ends one after 10 seconds itself.
SETTLE_SECONDS = 60
#: The time of an attempt whose entry names none (an earlier version), from its intent.
_UNNAMED_SECONDS = 900

_TOKEN = re.compile(r"[0-9a-f]{16}\Z")
#: The attempts this very process has under way.
_UNDER_WAY: set[str] = set()


@dataclass(frozen=True)
class Out:
    """A write that may still take effect: why, until when at most, and whether only the owner can say it is over."""

    why: str
    until: str | None = None
    ask: bool = False


def _file(directory: Path, token: str) -> Path:
    return directory / f"{token}.json"


def begin(directory: Path, known: Iterable[str]) -> str:
    """Note an attempt before its intent is stored, and return its name. Notes of no ``known`` attempt go."""
    kept = set(known)
    with contextlib.suppress(OSError):
        for name in os.listdir(directory):
            if _TOKEN.match(name.removesuffix(".json")) and name.removesuffix(".json") not in kept:
                os.unlink(directory / name)
    token = secrets.token_hex(8)
    write_json_atomic(_file(directory, token), {**locks.stamp(), "sent": False, "ended": None})
    _UNDER_WAY.add(token)
    return token


def sending(directory: Path, token: str) -> None:
    """Note that the request leaves now. When that cannot be written, nothing may be sent."""
    write_json_atomic(_file(directory, token), {**locks.stamp(), "sent": True, "ended": None})


def ended(directory: Path, token: str, now: str) -> None:
    """Note that the program of the request has ended, whatever it said. Without the note it counts as running."""
    with contextlib.suppress(OSError):
        write_json_atomic(_file(directory, token), {**locks.stamp(), "sent": True, "ended": now})


def refused(directory: Path, token: str) -> None:
    """Note that GitHub refused the request for good: it took no effect and takes none."""
    with contextlib.suppress(OSError):
        write_json_atomic(_file(directory, token), {**locks.stamp(), "sent": False, "ended": None})


def leave(tokens: Iterable[str]) -> None:
    """This process is through with these attempts."""
    _UNDER_WAY.difference_update(tokens)


def _note(directory: Path, token: str) -> dict[str, Any] | None:
    try:
        found = read_json(_file(directory, token))
    except (OSError, ValueError):
        return None
    if not isinstance(found, dict) or not isinstance(found.get("sent"), bool):
        return None
    return found if found.get("ended") is None or is_time(found["ended"]) else None


def still_out(directory: Path, entry: dict[str, Any] | None, now: str) -> Out | None:
    """Why the last attempt of a journal entry may still take effect; ``None`` when that is ruled out.

    A process of this machine is asked for itself: one that has ended sends
    nothing, one that only sleeps still may. About any other one nothing can
    be proven once the time of its request has passed. A merge, and a push
    that replaces the branch, are then the owner's to judge. An ordinary
    push and the opening of a pull request are not held up: a second one has
    no second effect, since the remote moves a branch to a commit it has not
    yet, and opens one pull request for a branch at a time (D-184).
    """
    if entry is None or entry["status"] not in (journal.INTENDED, journal.UNKNOWN):
        return None
    intent = entry["intent"]
    given = intent.get("until")
    quiet = shifted(given if is_time(given) else shifted(entry["intended_at"], _UNNAMED_SECONDS), SETTLE_SECONDS)

    def until(moment: str, why: str) -> Out | None:
        return None if reached(moment, now) else Out(why, moment)

    repeats = entry["kind"] in ("push", "pull_request") and "replaces" not in intent
    if entry["status"] == journal.UNKNOWN and entry["kind"] == "push":
        return None  # its program ended, and the same commit on the same branch changes nothing
    if entry["status"] == journal.UNKNOWN:
        return until(quiet, "a request was sent and no answer came")
    token = intent.get("sender")
    if not isinstance(token, str) or not _TOKEN.match(token):
        token = None
    if token in _UNDER_WAY:
        return Out("another part of this command is sending it")
    note = _note(directory, token) if token is not None else None
    if note is not None:
        who = locks.holder(note)
        here = who == locks.LIVE and note["pid"] == os.getpid()  # it is not under way, so it is over
        if who == locks.DEAD or here or (who == locks.LIVE and note["ended"] is not None):
            if not note["sent"]:
                return None
            if note["ended"] is None:
                return until(quiet, "the command that sent it ended before it stored the answer")
            if entry["kind"] == "push":
                return None  # the same commit on the same branch: a second push changes nothing
            return until(shifted(note["ended"], SETTLE_SECONDS), "it was sent and its answer was not stored")
        if who == locks.LIVE:
            return Out(f"process {note['pid']} of this machine, which was about to send it, is still running (it may be "
                       "suspended). It is left alone; let it finish, or end it")
    if not reached(quiet, now):
        return Out("a command of another session or checkout was about to send it", quiet)
    if repeats or intent.get("released"):
        return None
    return Out("a command that cannot be asked from this checkout was about to send it and never said what became of it",
               ask=True)


__all__ = ["Out", "SEND_SECONDS", "SETTLE_SECONDS", "begin", "ended", "leave", "refused", "sending", "still_out"]
