"""A usage limit a hook reports, noted beside the store until the run holds it (D-179).

The hook of a session writes the note before its first try to save the
limit, without the lock of the store, and removes it once the run is dealt
with. When the store is busy for too long, does not answer, or the hook ends
in the middle, the note is what is left of the report. It has no authority of
its own: it names the run, the session and the generation of the lease it was
written under, and whoever takes it up records the limit only while exactly
that lease still stands, untouched since. There is one note for a session,
written by that session's hook alone. A note that no longer stands is removed
by the next command that moves the run, and the notes of a run when it is
closed. It stays in the private run directory
of the checkout, also for a run on a service branch.
"""

from __future__ import annotations

import contextlib
import json
import re
import stat
from pathlib import Path
from typing import Any

from gvidanto.clock import is_time, reached
from gvidanto.state import is_owner_id, is_project_id
from gvidanto.textutil import dump_json, sha256_text, write_text_atomic

_PREFIX = "limit-note-"
_NAME = re.compile(r"limit-note-[0-9a-f]{24}\.json\Z")
#: More bytes than any note has: a longer file is damaged and is not read further.
_LONGEST = 4096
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


def left(root: Path) -> dict[Path, bytes]:
    """The notes in this checkout with what they hold, whoever wrote them: nearly always none.

    Only plain files with a name of the module count. A directory, a link or
    anything else in that place is not the module's: it is neither read nor
    removed.
    """
    found: dict[Path, bytes] = {}
    with contextlib.suppress(OSError):
        for path in sorted((root / "run").iterdir()):
            if _NAME.match(path.name) and (raw := _raw(path)) is not None:
                found[path] = raw
    return found


def any_left(root: Path) -> bool:
    return bool(left(root))


def _raw(path: Path) -> bytes | None:
    """The beginning of a plain file, more than any note is long; ``None`` for anything else."""
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        with path.open("rb") as handle:
            return handle.read(_LONGEST + 1)
    except OSError:
        return None


def _parsed(path: Path, raw: bytes | None) -> dict[str, Any] | None:
    if raw is None or len(raw) > _LONGEST:
        return None
    try:
        found = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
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
    at work again. Its time is never one ahead of ``now``.
    """
    lease = state["lease"]
    if lease is None or not is_owner_id(lease["owner"]) or reached(lease["expires_at"], now):
        return None
    path = _path(root, lease["owner"])
    found = _parsed(path, _raw(path))
    if found is None or (found["project"], found["session"], found["generation"]) != (
        state["project_id"], lease["owner"], lease["generation"]
    ):
        return None
    if not reached(lease["renewed_at"], found["at"]):
        return None
    return found if reached(found["at"], now) else {**found, "at": now}


def _drop(path: Path, raw: bytes) -> None:
    if _raw(path) == raw:  # not one that was written meanwhile
        with contextlib.suppress(OSError):
            path.unlink()


def sweep(root: Path, notes: dict[Path, bytes], keep: str | None) -> None:
    """Remove ``notes`` but the one of the session ``keep``: what does not stand now never will again."""
    for path, raw in notes.items():
        if keep is None or path != _path(root, keep):
            _drop(path, raw)


def close(root: Path, project: str) -> None:
    """The run ``project`` was closed: its notes go, and the damaged ones."""
    for path, raw in left(root).items():
        found = _parsed(path, raw)
        if found is None or found["project"] == project:
            _drop(path, raw)


__all__ = ["any_left", "close", "left", "remove", "standing", "sweep", "write"]
