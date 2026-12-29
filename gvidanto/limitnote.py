"""A usage limit a hook reports, noted beside the store until the run holds it (D-179).

The hook of a session writes the note before its first try to save the
limit, without the lock of the store, and removes it once the run is dealt
with. When the store is busy for too long, does not answer, or the hook ends
in the middle, the note is what is left of the report. It has no authority of
its own: it names the run, the session and the generation of the lease it was
written under, and whoever takes it up records the limit only while exactly
that lease still stands, untouched since. There is one note for a session,
written by that session's hook alone. It stays in the private run directory
of the checkout, also for a run on a service branch.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

from gvidanto.clock import is_time, reached
from gvidanto.state import is_owner_id, is_project_id
from gvidanto.textutil import dump_json, read_json, sha256_text, write_text_atomic

_PREFIX = "limit-note-"
_KEYS = {"project", "session", "generation", "at"}


def _path(root: Path, session: str) -> Path:
    # The identifier is no file name on every system: its hash is.
    return root / "run" / f"{_PREFIX}{sha256_text(session)[:24]}.json"


def write(root: Path, *, project: str, session: str, generation: int, at: str) -> bool:
    """Keep the report of ``session``; ``False`` when not even this could be written."""
    try:
        write_text_atomic(_path(root, session), dump_json(
            {"project": project, "session": session, "generation": generation, "at": at}))
    except OSError:
        return False
    return True


def remove(root: Path, session: str) -> None:
    with contextlib.suppress(OSError):
        _path(root, session).unlink()


def any_left(root: Path) -> bool:
    """Whether a hook left a note in this checkout, whoever it was: nearly always not, so nothing else is read."""
    with contextlib.suppress(OSError):
        return any(True for _ in (root / "run").glob(f"{_PREFIX}*.json"))
    return False


def _read(path: Path) -> dict[str, Any] | None:
    try:
        found = read_json(path)
    except (OSError, ValueError):
        return None
    if (
        not isinstance(found, dict) or set(found) != _KEYS or not is_project_id(found["project"])
        or not is_owner_id(found["session"]) or not is_time(found["at"])
        or isinstance(found["generation"], bool) or not isinstance(found["generation"], int)
        or _path(path.parent.parent, found["session"]) != path
    ):
        return None
    return found


def standing(root: Path, state: dict[str, Any], now: str) -> dict[str, Any] | None:
    """The note about the lease ``state`` is held under now, or ``None``. Reads only.

    The lease must be in force, of the noted session and generation, and
    neither taken nor renewed after the note: a session that saved since is
    at work again.
    """
    lease = state["lease"]
    if lease is None or not is_owner_id(lease["owner"]) or reached(lease["expires_at"], now):
        return None
    found = _read(_path(root, lease["owner"]))
    if found is None or (found["project"], found["session"], found["generation"]) != (
        state["project_id"], lease["owner"], lease["generation"]
    ):
        return None
    return found if reached(lease["renewed_at"], found["at"]) else None


__all__ = ["any_left", "remove", "standing", "write"]
