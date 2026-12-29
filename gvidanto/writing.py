"""The one way a file of the module reaches the disk: whole, or not at all (D-185).

A disk that is nearly full takes a part of a write and says so only at the
next try, so every byte is counted. :func:`replace` writes into a temporary
file beside the target, checks what the disk took, and only then gives it
the name: whatever goes wrong before, the old file is untouched, the error
is raised and the temporary file is removed. :func:`create` makes a file
that must not exist, :func:`append` adds lines to a log and :func:`fill`
writes a file inside a directory that has a journal of its own.

The name of a temporary file says which process of which machine made it
(:func:`_name`), so what a killed process left is known to be its own.
:func:`left` finds it; the next successful write of the same file, and the
repair of a start or resume (:mod:`gvidanto.repair`), take it away.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import re
import secrets
import time
from pathlib import Path
from typing import Callable, Iterator

from gvidanto import locks
from gvidanto.textutil import replace_file

_BINARY = getattr(os, "O_BINARY", 0)  # without it Windows rewrites every "\n"
#: ``<file>.<machine and its start><process start><random>.<process>.tmp``. It ends like the names of earlier
#: versions (``<file>.<process>.tmp``), so every reader that passes those over passes these over as well.
_OURS = re.compile(r"\A(?P<file>.+)\.(?P<machine>[0-9a-f]{8})(?P<start>[0-9a-f]{8})[0-9a-f]{6}\.(?P<pid>[1-9][0-9]{0,9})\.tmp\Z")
#: How old a leftover must be, in seconds, although its process is known to have ended.
OLD_SECONDS = 60.0
#: How long the removal of a temporary file is tried again: a scanner may hold it for a moment.
_REMOVE_TRIES = (0.0, 0.05, 0.1, 0.2, 0.4)
#: What a system answers when there is no room: a full disk, a full quota, the largest allowed file.
_NO_ROOM = tuple(getattr(errno, name) for name in ("ENOSPC", "EDQUOT", "EFBIG") if hasattr(errno, name))


def advice(error: OSError) -> str:
    """What the user can do about a write that failed, as the end of a sentence; empty when nothing is known."""
    if error.errno in _NO_ROOM:
        return "; free some space there and run the command again"
    if error.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
        return "; make the place writable and run the command again"
    return ""


def _short(*parts: object) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode("utf-8")).hexdigest()[:8]


def _name(target: Path) -> Path:
    mine = locks.stamp()
    return target.with_name(
        f"{target.name}.{_short(mine['host'], mine['boot'])}{_short(mine['started'])}{secrets.token_hex(3)}"
        f".{mine['pid']}.tmp")


def write_all(handle: int, data: bytes) -> None:
    """Write every byte of ``data``, however few the system takes at a time."""
    rest = memoryview(data)
    while rest:
        taken = os.write(handle, rest)
        if taken <= 0:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))  # it takes nothing and gives no reason
        rest = rest[taken:]


def _finish(handle: int, data: bytes, *, sync: bool) -> None:
    """Write ``data`` into the new or emptied file ``handle`` and see that all of it is there."""
    write_all(handle, data)
    if sync:
        os.fsync(handle)
    if os.fstat(handle).st_size != len(data):
        raise OSError(errno.EIO, "the file is not as long as what was written")


def _unlink(path: Path) -> None:
    os.unlink(path)


def remove(path: Path) -> None:
    """Remove ``path``; one that is gone is fine. Tried again for a moment while something has it open, then raised."""
    for pause in _REMOVE_TRIES:
        time.sleep(pause)
        try:
            _unlink(path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            continue
    with contextlib.suppress(FileNotFoundError):
        _unlink(path)


def _discard(path: Path) -> None:
    """Remove a file of this process that is not wanted. The error that led here is the one to report."""
    for pause in _REMOVE_TRIES:
        time.sleep(pause)
        try:
            _unlink(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            continue


def _into(path: Path, flags: int, data: bytes, mode: int, *, sync: bool) -> None:
    handle = os.open(path, flags | os.O_WRONLY | _BINARY, mode)
    try:
        try:
            _finish(handle, data, sync=sync)
        finally:
            os.close(handle)  # some file systems report a full disk only here
    except BaseException:
        if flags & os.O_EXCL:
            _discard(path)
        raise


def create(path: Path, data: bytes, *, mode: int = 0o666, sync: bool = False) -> bool:
    """Create ``path`` with ``data``; ``False`` when the name is taken. Half of a file is not left under it."""
    try:
        _into(path, os.O_CREAT | os.O_EXCL, data, mode, sync=sync)
    except FileExistsError:
        return False
    return True


def fill(path: Path, data: bytes) -> None:
    """Write a file inside a directory of a change that has its own journal: a failure is raised, not undone."""
    _into(path, os.O_CREAT | os.O_TRUNC, data, 0o666, sync=True)


def replace(
    path: os.PathLike[str] | str, data: bytes, *, mode: int = 0o666,
    move: Callable[[Path, Path], None] = replace_file,
) -> None:
    """Give ``path`` the content ``data`` in one step. After an error the file is what it was before."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = _name(target)
    _into(temporary, os.O_CREAT | os.O_EXCL, data, mode, sync=True)
    try:
        move(temporary, target)
    except BaseException:
        _discard(temporary)
        raise
    for old in left(target.parent, target.name):  # an unfinished write of this very file, which is whole now
        with contextlib.suppress(OSError):
            _unlink(old)


def append(path: Path, data: bytes, *, mode: int = 0o666, undo: bool) -> None:
    """Add ``data``, whole lines, at the end of ``path``.

    With ``undo`` the file is cut back to its old length when not all of it
    could be written; only for a file nobody else writes at the same time.
    Without it the torn line stays as it is, and the next call closes it
    with a line break first, so it never swallows an entry.
    """
    handle = os.open(path, os.O_CREAT | os.O_APPEND | os.O_RDWR | _BINARY, mode)
    try:
        size = os.fstat(handle).st_size
        if not undo and size:
            os.lseek(handle, -1, os.SEEK_END)
            if os.read(handle, 1) != b"\n":
                data = b"\n" + data
        try:
            write_all(handle, data)
        except BaseException:
            if undo:
                with contextlib.suppress(OSError):
                    os.ftruncate(handle, size)
            raise
    finally:
        os.close(handle)


def left(directory: Path, name: str | None = None) -> Iterator[Path]:
    """Temporary files in ``directory`` whose process is known to have ended, of the file ``name`` or of any.

    Reads only. A file of a running process, of another machine, of before a
    restart, of an earlier version, or one younger than :data:`OLD_SECONDS`
    is not among them, nor is a link or a directory with such a name.
    """
    mine = locks.stamp()
    machine = _short(mine["host"], mine["boot"])
    try:
        with os.scandir(directory) as entries:
            found = sorted(entry.name for entry in entries if entry.name.endswith(".tmp"))
    except OSError:
        return
    for entry in found:
        match = _OURS.match(entry)
        if match is None or (name is not None and match["file"] != name) or match["machine"] != machine:
            continue
        path = Path(directory) / entry
        try:
            fact = path.lstat()
        except OSError:
            continue
        if path.is_symlink() or not path.is_file() or time.time() - fact.st_mtime <= OLD_SECONDS:
            continue
        if locks.ended(int(match["pid"]), lambda start, wanted=match["start"]: _short(start) == wanted):
            yield path


__all__ = ["OLD_SECONDS", "advice", "append", "create", "fill", "left", "remove", "replace", "write_all"]
