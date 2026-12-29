"""The journal of external writes: the intent before, the result after.

A write to GitHub is not a transaction with the stored state. The answer
can be lost, or the process can stop between the answer and the next save.
So the intent is stored first, under a key that is the same on every
attempt. After a restart the open entries say what to look up on GitHub
before anything is sent again. A journal does not make GitHub operations
atomic; it makes a repeated step look before it writes.
"""

from __future__ import annotations

from typing import Any

from gvidanto.errors import StateError
from gvidanto.state import OPERATION_KINDS, is_operation_key

INTENDED = "intended"
DONE = "done"
FAILED = "failed"
UNKNOWN = "unknown"


def key_for(kind: str, *parts: str) -> str:
    """The stable key of one operation: its kind and what it is for.

    The same kind and parts give the same key on every attempt, which is
    what lets a restart find the entry of the attempt before it.
    """
    key = ":".join([kind, *parts])
    if kind not in OPERATION_KINDS or not is_operation_key(key):
        raise ValueError(f"not an operation key: {key!r}")
    return key


def find(state: dict[str, Any], key: str) -> dict[str, Any] | None:
    for item in state["operations"]:
        if item["key"] == key:
            return item
    return None


def open_operations(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Entries whose write may have happened without its result being stored."""
    return [item for item in state["operations"] if item["status"] in (INTENDED, UNKNOWN)]


def intend(
    state: dict[str, Any], key: str, *, kind: str, phase_id: str | None, intent: dict[str, Any], now: str
) -> dict[str, Any]:
    """Record that a write is about to be made, and return its entry.

    An entry that is done is returned unchanged: the caller reads the
    result and sends nothing. An entry that failed, or is still open, gets
    the new intent and one more attempt. The caller must save the state
    before it sends the write.
    """
    if kind not in OPERATION_KINDS or not key.startswith(kind + ":") or not is_operation_key(key):
        raise ValueError(f"not an operation key for {kind!r}: {key!r}")
    entry = find(state, key)
    if entry is None:
        entry = {
            "key": key,
            "kind": kind,
            "phase_id": phase_id,
            "intent": dict(intent),
            "status": INTENDED,
            "result": None,
            "error": None,
            "attempts": 1,
            "intended_at": now,
            "finished_at": None,
        }
        state["operations"].append(entry)
        return entry
    if entry["status"] == DONE:
        return entry
    entry.update(
        intent=dict(intent), status=INTENDED, result=None, error=None, attempts=entry["attempts"] + 1,
        intended_at=now, finished_at=None,
    )
    return entry


def _open(state: dict[str, Any], key: str) -> dict[str, Any]:
    entry = find(state, key)
    if entry is None:
        raise StateError(f"no intent was stored for {key}; a result cannot come before its intent")
    return entry


def complete(state: dict[str, Any], key: str, *, result: dict[str, Any], now: str) -> dict[str, Any]:
    """Record the result of a write, as GitHub or Git reported it."""
    entry = _open(state, key)
    entry.update(status=DONE, result=dict(result), error=None, finished_at=now)
    return entry


def fail(state: dict[str, Any], key: str, *, error: str, now: str) -> dict[str, Any]:
    """Record that the write was refused: nothing changed on the other side."""
    entry = _open(state, key)
    entry.update(status=FAILED, result=None, error=error, finished_at=now)
    return entry


def lose(state: dict[str, Any], key: str, *, error: str, now: str | None = None) -> dict[str, Any]:
    """Record that the write was sent and no answer came.

    Whether it happened is not known. Such an entry is looked up on the
    other side before anything is sent again; it is never retried blindly.
    ``now`` is when its program ended: only what GitHub still does with it
    can follow (:mod:`gvidanto.outbound`).
    """
    entry = _open(state, key)
    if now is not None:
        entry["intent"] = {**entry["intent"], "until": now}
    entry.update(status=UNKNOWN, result=None, error=error, finished_at=None)
    return entry
