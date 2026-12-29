"""The directory of a run while its start is storing it, so that a start that failed never keeps the name (D-185).

A run exists once the index names it, which is the last file a start writes.
Until then the directory holds a note, written before any other file. A
directory with that note which the index does not name, neither as the active
run nor as a closed one, is what a start left that was cut off: nobody was
ever shown that run and nothing was done for it. :func:`clear` moves it into
the quarantine, whole and logged, and the name is free again.

Without the note the directory is never judged here: it may be the run of an
index that was lost. The one exception is a directory without any file of a
run. The caller holds the lock of the store, so no start is at work.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from pathlib import Path

from gvidanto import quarantine, writing
from gvidanto.clock import Clock
from gvidanto.textutil import dump_json, read_json

#: In the directory of a run until the index names it.
NOTE = "starting.json"
CODE = "unfinished_start"


def begin(directory: Path, project_id: str) -> None:
    """Make the directory of a new run with its note. A failure leaves neither."""
    directory.parent.mkdir(parents=True, exist_ok=True)
    directory.mkdir()
    try:
        writing.create(directory / NOTE, dump_json({"project": project_id}).encode("utf-8"), sync=True)
    except BaseException:
        undo(directory)
        raise


def end(directory: Path) -> None:
    """The index names the run: the note goes. One that stays says nothing, because the index is read first."""
    with contextlib.suppress(OSError):
        (directory / NOTE).unlink()


def undo(directory: Path) -> None:
    """Remove what this very call of a start made. What cannot be removed keeps its note, which goes last."""
    note = directory / NOTE
    with contextlib.suppress(OSError):
        for item in sorted(directory.iterdir()):
            if item == note:
                continue
            if item.is_dir() and not item.is_symlink():
                shutil.rmtree(item)
            else:
                item.unlink()
        note.unlink(missing_ok=True)
        directory.rmdir()


def unfinished(directory: Path) -> bool:
    """Whether ``directory``, which the index does not name, is what a start left that was cut off. Reads only."""
    if directory.is_symlink() or not directory.is_dir():
        return False
    note = directory / NOTE
    try:
        # Its first save counts the revision up: a run that got that far was the active one, whatever the index says.
        if not note.is_symlink() and note.is_file():
            state = directory / "state.json"
            return read_json(note) == {"project": directory.name} and (
                not os.path.lexists(state) or read_json(state).get("revision") == 0)
        # Ended before the note was whole, or empty directories of a copy that was taken back.
        return all(name.startswith(NOTE) for _, _, names in os.walk(directory) for name in names)
    except (OSError, ValueError, AttributeError, RecursionError):
        return False


def clear(root: Path, directory: Path, clock: Clock) -> None:
    """Move an unfinished start aside, whole; the way back is in ``repairs.jsonl``."""
    quarantine.put_aside(root, directory, CODE, "the start that made it ended before the run was stored", clock)


__all__ = ["CODE", "NOTE", "begin", "clear", "end", "undo", "unfinished"]
