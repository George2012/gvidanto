"""The lease: which manager may move a run, and until when.

The lease is a field of the state, so taking and renewing it is an
ordinary change set: one commit on the revision that was read. Two managers
that start at once both write on the same revision, and the store accepts
exactly one of them. The other reads again, finds the lease of the first,
and does nothing.

A lease ends by itself. A manager that died does not block the run for
longer than the time it asked for, and a manager that comes back after its
lease was taken finds a higher generation and stops.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from gvidanto.clock import parse_time, shifted
from gvidanto.errors import LeaseHeld, StoreConflict
from gvidanto.state import is_owner_id

#: How long a lease lasts without a renewal, in seconds.
DEFAULT_SECONDS = 900

#: How long it lasts while an agent of the manager works on an action
#: (IMPLEMENT, REVIEW, ...): the manager saves nothing until the agent
#: answers, so a short lease would let a second manager start the same work.
AGENT_SECONDS = 2 * 60 * 60

MINE = "mine"
OTHER = "other"
FREE = "free"


def holder(state: dict[str, Any], now: str) -> str | None:
    """The manager whose lease is in force at ``now``, or ``None``."""
    lease = state["lease"]
    if lease is None or lease["owner"] is None:
        return None
    try:
        alive = parse_time(now) < parse_time(lease["expires_at"])
    except (TypeError, ValueError):
        alive = False
    return lease["owner"] if alive else None


def status(state: dict[str, Any], owner: str, now: str) -> str:
    """``mine``, ``other`` or ``free`` for ``owner`` at ``now``."""
    current = holder(state, now)
    if current is None:
        return FREE
    return MINE if current == owner else OTHER


def generation(state: dict[str, Any]) -> int:
    lease = state["lease"]
    return lease["generation"] if lease is not None else 0


@dataclass(frozen=True)
class Fence:
    """What a session read before it writes beside the state: who it is, the revision and the generation it saw."""

    owner: str
    revision: int
    generation: int


def fence(state: dict[str, Any], owner: str) -> Fence:
    return Fence(owner, state["revision"], generation(state))


def pass_fence(stored: dict[str, Any], held: Fence, now: str, *, holding: bool = False) -> None:
    """Refuse a write of a session the run went on without; ``stored`` is read under the lock of that write.

    Taking a lease is a save, so a run at the revision the session read has
    the lease it read. :class:`LeaseHeld` when another manager holds or took
    the run, :class:`StoreConflict` when it only moved.

    With ``holding`` the write is one that only the holder of a lease in
    force may make, as the note of a hook is: a lease that ended or was given
    back since the session read the run refuses it as well, whatever the
    revision is. ``now`` is then the time inside the lock.
    """
    if status(stored, held.owner, now) == OTHER or generation(stored) > held.generation:
        raise LeaseHeld(
            "another manager took the run since this session read it; nothing was written",
            detail={"owner": (stored["lease"] or {}).get("owner"), "generation": generation(stored),
                    "held_generation": held.generation, "expires_at": (stored["lease"] or {}).get("expires_at")},
        )
    if holding and status(stored, held.owner, now) != MINE:
        raise LeaseHeld(
            "the lease of this session ended or was given back since it read the run; nothing was written",
            detail={"owner": None, "generation": generation(stored), "held_generation": held.generation,
                    "expires_at": (stored["lease"] or {}).get("expires_at")},
        )
    if stored["revision"] != held.revision:
        raise StoreConflict(
            f"the run is at revision {stored['revision']}, not {held.revision}, since this session read it; nothing "
            "was written", detail={"stored": stored["revision"], "expected": held.revision},
        )


def acquire(state: dict[str, Any], owner: str, now: str, *, seconds: int = DEFAULT_SECONDS) -> dict[str, Any]:
    """Take or renew the lease for ``owner`` in ``state``; the caller saves the state.

    A renewal keeps the generation. A lease that is taken, after a release,
    after its end or for the first time, gets the next one. While another
    manager's lease is in force this raises :class:`LeaseHeld` and changes
    nothing.
    """
    if not is_owner_id(owner):
        raise ValueError(f"not a manager identifier: {owner!r}")
    if seconds <= 0:
        raise ValueError("a lease lasts a positive number of seconds")
    current = status(state, owner, now)
    lease = state["lease"]
    if current == OTHER:
        raise LeaseHeld(
            f"another manager ({lease['owner']}) is working on this run until {lease['expires_at']}; "
            "nothing was changed. Continue in that session, or wait until its lease ends. Nothing shows whether that "
            "session is still there; when it stopped at a usage limit, a record of that limit gives the run free at "
            "once (`limit` in the guide)",
            detail={"owner": lease["owner"], "generation": lease["generation"], "expires_at": lease["expires_at"]},
        )
    if current == MINE:
        lease.update(renewed_at=now, expires_at=shifted(now, seconds))
        return lease
    state["lease"] = {
        "owner": owner,
        "generation": generation(state) + 1,
        "acquired_at": now,
        "renewed_at": now,
        "expires_at": shifted(now, seconds),
    }
    return state["lease"]


def fit(state: dict[str, Any], owner: str, now: str, seconds: int) -> bool:
    """Make the lease ``owner`` holds end ``seconds`` after ``now``, longer or shorter.

    Nothing changes when ``owner`` does not hold it; ``True`` when its end
    moved. The generation stays: it is the same lease.
    """
    if status(state, owner, now) != MINE:
        return False
    until = shifted(now, seconds)
    if until == state["lease"]["expires_at"]:
        return False
    state["lease"].update(renewed_at=now, expires_at=until)
    return True


def release(state: dict[str, Any], owner: str, now: str) -> bool:
    """Give the lease back at a save point. ``False`` when ``owner`` does not hold it."""
    if status(state, owner, now) != MINE:
        return False
    state["lease"] = {
        "owner": None,
        "generation": state["lease"]["generation"],
        "acquired_at": None,
        "renewed_at": None,
        "expires_at": None,
    }
    return True


def end(state: dict[str, Any], now: str) -> str | None:
    """End the lease whoever holds it, and return the owner whose lease was in force (``None`` when free).

    Only for a record that stops every manager, as a usage limit does: the
    session it stopped cannot give the lease back itself. The generation
    stays, so the next manager takes a higher one and a write of the stopped
    one is refused by it (:func:`confirm`).
    """
    held = holder(state, now)
    if held is None:
        return None
    state["lease"] = {
        "owner": None,
        "generation": state["lease"]["generation"],
        "acquired_at": None,
        "renewed_at": None,
        "expires_at": None,
    }
    return held


def confirm(state: dict[str, Any], owner: str, held_generation: int, now: str) -> None:
    """Raise :class:`LeaseHeld` unless ``owner`` still holds the lease it took.

    Called on freshly read state right before an external write: the
    authority, the generation and the time are all checked again.
    """
    lease = state["lease"]
    if status(state, owner, now) == MINE and lease["generation"] == held_generation:
        return
    raise LeaseHeld(
        "this manager no longer holds the lock of the run; the write was not sent",
        detail={
            "owner": lease["owner"] if lease is not None else None,
            "generation": generation(state),
            "held_generation": held_generation,
            "expires_at": lease["expires_at"] if lease is not None else None,
        },
    )
