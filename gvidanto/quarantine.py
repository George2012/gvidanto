"""Leftovers of an interrupted command: named while they are made, moved aside instead of deleted.

A directory the module fills for itself is noted under ``making/`` in the
run directory before it is made, with the process that makes it
(:mod:`gvidanto.locks`), and the note goes when the directory is complete or
removed. So a leftover is known to be the module's own, and its maker is
known to be gone, before anything happens to it.

:func:`put_aside` renames a leftover into ``quarantine/`` in the run
directory and writes a line into ``repairs.jsonl``: what was moved, why, and
where it is. Nothing is deleted; moving it back undoes the repair. Neither
directory is ever read to decide anything about a run.
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from gvidanto import locks
from gvidanto.clock import Clock, utc_now
from gvidanto.textutil import dump_json, replace_file, write_text_atomic

RUN_DIRECTORY = ".gvidanto"
MAKING, QUARANTINE, LOG_NAME = "making", "quarantine", "repairs.jsonl"

#: The names of the directories that are made this way: the checkout of a check, the snapshot of a review,
#: the files a Planner reads.
PREFIXES = ("verify-", "snapshot-", "reading-")
#: How old a note must be when nobody can say whether its process still runs, in seconds.
STALE_SECONDS = 24 * 3600.0


def run_root(path: Path) -> Path | None:
    """The run directory ``path`` lies in, or ``None``."""
    for parent in Path(os.path.abspath(path)).parents:
        if parent.name == RUN_DIRECTORY:
            return parent
    return None


def _inside(root: Path, relative: Any) -> Path | None:
    """``relative`` as a path below ``root`` that reaches it through no link, or ``None``."""
    if not isinstance(relative, str) or "\\" in relative or ":" in relative:
        return None
    parts = relative.split("/")
    if not parts or any(part in ("", ".", "..") for part in parts):
        return None
    path = root
    for part in parts:
        if path.is_symlink():
            return None
        path = path / part
    return path


# -- directories the module makes for itself ------------------------------------------------


def make(prefix: str, directory: Path) -> Path:
    """A new empty directory in ``directory``, noted as being made by this process."""
    if prefix not in PREFIXES:
        raise ValueError(f"not a prefix of a directory of the module: {prefix!r}")
    root = run_root(Path(directory) / "x")
    if root is None:
        return Path(tempfile.mkdtemp(prefix=prefix, dir=directory))
    path = Path(directory) / f"{prefix}{secrets.token_hex(6)}"
    note = root / MAKING / f"{path.name}.json"
    write_text_atomic(note, dump_json({
        **locks.stamp(), "path": Path(os.path.abspath(path)).relative_to(root).as_posix(),
    }))
    path.mkdir(mode=0o700)
    return path


def made(path: Path) -> None:
    """The directory is complete, moved to its place or removed: the note goes."""
    root = run_root(path)
    if root is None:
        return
    try:
        (root / MAKING / f"{Path(path).name}.json").unlink()
    except OSError:
        pass  # a note without its directory is cleared by the next repair


@dataclass(frozen=True)
class Leftover:
    """A note whose process is gone, with the directory it left (``None``: only the note is left)."""

    note: Path
    path: Path | None


def leftovers(root: Path) -> Iterator[Leftover]:
    """What interrupted commands left in the run directory ``root``. Reads only."""
    folder = root / MAKING
    if folder.is_symlink() or not folder.is_dir():
        return
    for note in sorted(folder.iterdir()):
        if note.suffix != ".json" or note.is_symlink() or not note.is_file():
            continue
        try:
            fields = locks.fields_of(note.read_bytes())
            age = time.time() - note.stat().st_mtime
        except OSError:
            continue
        path = _inside(root, fields.get("path"))
        # The note says what it is about under its own name, and only below ``run/``.
        if (
            path is None or path.name != note.stem or not path.name.startswith(PREFIXES)
            or path.relative_to(root).parts[0] != "run" or path.is_symlink()
        ):
            continue
        if locks.left_behind(fields, age, STALE_SECONDS):
            yield Leftover(note, path if path.is_dir() else None)


# -- moving aside ---------------------------------------------------------------------------


def log(root: Path, entry: dict[str, Any], clock: Clock = utc_now) -> None:
    """Add one line about a repair to ``repairs.jsonl`` in ``root``."""
    line = json.dumps({"at": clock(), **entry}, ensure_ascii=False, sort_keys=True) + "\n"
    handle = os.open(root / LOG_NAME, os.O_CREAT | os.O_APPEND | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    try:
        os.write(handle, line.encode("utf-8"))
    finally:
        os.close(handle)


def put_aside(root: Path, path: Path, code: str, why: str, clock: Clock = utc_now) -> Path:
    """Rename ``path``, which lies in ``root``, into the quarantine there, and log it. Returns the new place."""
    folder = root / QUARANTINE / f"{code}-{secrets.token_hex(4)}"
    folder.mkdir(parents=True)
    target = folder / path.name
    was = path.relative_to(root).as_posix()
    # The log comes first: a crash in between leaves a line about a move that is easy to check, not a file
    # that is gone without a word.
    log(root, {"code": code, "moved": was, "to": target.relative_to(root).as_posix(), "why": why,
               "undo": "move it back to where it was"}, clock)
    replace_file(path, target)
    return target


__all__ = [
    "LOG_NAME", "Leftover", "MAKING", "PREFIXES", "QUARANTINE", "leftovers", "log", "made", "make", "put_aside",
    "run_root",
]
