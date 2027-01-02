"""Who holds a lock file: a process that still runs, one that is gone, or one that cannot be asked from here.

A lock file of Gvidanto names the process that made it: its number, when
that process started, and the machine it runs on. The number alone proves
nothing, because a number is used again: the holder is gone when no process
has the number, or when the process that has it now started at another time.

:func:`holder` answers from these facts only. ``DEAD`` and ``LIVE`` are
proven. ``REMOTE`` (another machine or container) and ``UNKNOWN`` (a lock of
an earlier version, a restart since, a system that does not answer) are not:
such a lock is judged by its age and never by its number.

The machine is written as a short hash, so the file names no computer. The
file is never sent anywhere.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import platform
import secrets
import sys
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from gvidanto import proc
from gvidanto.errors import GvidantoError

LIVE = "live"
DEAD = "dead"
REMOTE = "remote"
UNKNOWN = "unknown"

#: How old a lock of another machine must be before it counts as left behind, in seconds. Clocks of two
#: machines differ, and a copy of a service branch may take this long.
REMOTE_STALE_SECONDS = 1500.0

#: The keys :func:`stamp` adds to a lock file.
KEYS = ("pid", "started", "host", "boot")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _text(path: str) -> str | None:
    try:
        with open(path, "r", encoding="ascii", errors="replace") as handle:
            return handle.read().strip() or None
    except OSError:
        return None


@functools.lru_cache(maxsize=1)
def host() -> str:
    """This machine, and on Linux this container: process numbers mean something only inside one."""
    space = ""
    try:
        space = os.readlink("/proc/self/ns/pid")
    except (OSError, AttributeError):
        pass
    return _hash(f"{platform.node()}|{space}")


@functools.lru_cache(maxsize=1)
def boot() -> str | None:
    """The current start of the machine where start times count from it (Linux); else ``None``."""
    found = _text("/proc/sys/kernel/random/boot_id")
    return _hash(found) if found else None


#: What :func:`_started` answers for a process that does not exist.
_GONE = "gone"


def _started_linux(pid: int) -> str | None:
    text = _text(f"/proc/{pid}/stat")
    if text is None:
        # Without /proc, or with one that hides other users' processes, a missing entry says nothing.
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return _GONE
        except OSError:
            return None
        return None
    # The name of the program stands in brackets and may hold any character: count from the last one.
    fields = text.rpartition(")")[2].split()
    if len(fields) < 20:
        return None
    return _GONE if fields[0] in ("Z", "X", "x") else f"ticks:{fields[19]}"


def _started_posix(pid: int) -> str | None:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return _GONE
    except OSError:
        pass  # it exists and belongs to somebody else
    try:
        done = proc.run(["ps", "-o", "lstart=", "-p", str(pid)],
                        env={**proc.base_env(), "LC_ALL": "C", "TZ": "UTC"}, timeout=5.0)
    except (GvidantoError, OSError):
        return None
    found = " ".join(done.stdout.split())
    return f"time:{found}" if done.ok and found else None


def _started_windows(pid: int) -> str | None:  # pragma: no cover - only on Windows
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    # PROCESS_QUERY_LIMITED_INFORMATION and SYNCHRONIZE
    handle = kernel.OpenProcess(0x1000 | 0x00100000, False, pid)
    if not handle:
        # ERROR_INVALID_PARAMETER: no process has the number. Anything else (access denied) proves nothing.
        return _GONE if ctypes.get_last_error() == 87 else None  # type: ignore[attr-defined]
    try:
        if kernel.WaitForSingleObject(handle, 0) == 0:
            return _GONE  # it ended; another program still holds a handle of it
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(item) for item in times)):
            return None
        return f"filetime:{(times[0].dwHighDateTime << 32) | times[0].dwLowDateTime}"
    finally:
        kernel.CloseHandle(handle)


def _started(pid: int) -> str | None:
    """When process ``pid`` started, :data:`_GONE` when there is none, ``None`` when it is not known."""
    if os.name == "nt":  # ``os.kill`` would end the process there
        return _started_windows(pid)
    return _started_linux(pid) if sys.platform.startswith("linux") else _started_posix(pid)


@functools.lru_cache(maxsize=4)
def _own_start(pid: int) -> str | None:
    found = _started(pid)
    return None if found == _GONE else found


def stamp() -> dict[str, Any]:
    """What a lock file says about this process."""
    pid = os.getpid()
    return {"pid": pid, "started": _own_start(pid), "host": host(), "boot": boot()}


def holder(fields: Mapping[str, Any]) -> str:
    """:data:`LIVE`, :data:`DEAD`, :data:`REMOTE` or :data:`UNKNOWN` for what a lock file says."""
    pid, started, where = fields.get("pid"), fields.get("started"), fields.get("host")
    if (
        isinstance(pid, bool) or not isinstance(pid, int) or not 0 < pid < 2**32
        or not isinstance(started, str) or not isinstance(where, str)
    ):
        return UNKNOWN
    if where != host():
        return REMOTE
    if fields.get("boot") != boot():
        return UNKNOWN  # the machine started again, or another one has the same name
    try:
        found = _started(pid)
    except (OSError, OverflowError):
        return UNKNOWN
    if found is None:
        return UNKNOWN
    return LIVE if found == started else DEAD


def ended(pid: int, same_start: Callable[[str], bool]) -> bool:
    """Whether the process ``pid`` of this machine is proven gone, given how its start time is recognised."""
    try:
        found = _started(pid)
    except (OSError, OverflowError):
        return False
    return found is not None and (found == _GONE or not same_start(found))


def left_behind(fields: Mapping[str, Any], age: float, stale_seconds: float) -> bool:
    """Whether a lock with these fields that is ``age`` seconds old was left behind by its writer.

    A proven answer decides alone. Without one the age does, with a longer
    bound for another machine.
    """
    who = holder(fields)
    if who in (LIVE, DEAD):
        return who == DEAD
    return age > (max(stale_seconds, REMOTE_STALE_SECONDS) if who == REMOTE else stale_seconds)


#: Pauses between the tries to remove a lock that something else has open for a moment, about two seconds.
RELEASE_TRIES = (0.0, 0.01, 0.02, 0.05, 0.1, 0.2, 0.4, 0.5, 0.7)
#: The locks this process gave back and could not remove, by path, each with its token.
_kept: dict[str, str] = {}


def release(path: Path, token: str) -> bool:
    """Give back the lock ``path`` that this process took with ``token``; ``False`` when its file is still there.

    On Windows a file cannot be removed while a virus scanner or another
    writer that reads it has it open. That is over in a moment, so it is
    tried again, and every time only after the file was read and still holds
    this very token: a lock somebody else took is never touched. It raises
    nothing, because the work under the lock is done and stored by now. A
    file that stays is noted (:func:`kept`): this process may take it up
    again (:func:`adopt`), and for every other one it is the lock of an
    ended process as soon as this one is over.
    """
    for pause in RELEASE_TRIES:
        time.sleep(pause)
        try:
            if fields_of(path.read_bytes()).get("token") != token:
                break  # it is not ours any more
            os.unlink(path)
            break
        except FileNotFoundError:
            break
        except OSError:
            continue
    else:
        _kept[str(path)] = token
        return False
    _kept.pop(str(path), None)
    return True


def adopt(path: Path, seen: bytes) -> str | None:
    """The token of a lock this process gave back and could not remove, which it holds again now; else ``None``."""
    token = fields_of(seen).get("token")
    if token is None or _kept.get(str(path)) != token or holder(fields_of(seen)) != LIVE:
        return None
    _kept.pop(str(path), None)
    return str(token)


def kept() -> list[Path]:
    """The locks that were given back and are still there, after one more try for each."""
    return [path for path, token in [(Path(name), token) for name, token in _kept.items()] if not release(path, token)]


def in_the_way(path: Path, error: OSError) -> bool:
    """Whether ``error`` may only say that a lock is being read or removed this moment, and not that the place is closed."""
    return isinstance(error, PermissionError) and (os.name == "nt" or os.path.lexists(path))


def remove_if(path: Path, seen: bytes) -> bool:
    """Remove a file that still holds ``seen``; ``False``, with the file in place, when it holds something else.

    A file that is another one by now is not touched. Between that look and
    the removal another process may still put its own file there, so the file
    is renamed first, which one process only can do, read again, and put
    back when it is not the one that was judged.

    What remains, only where nothing keeps others from replacing the file in
    that instant (the guard of a lock): its name is free until it is put
    back, so a third process can take it; and a file whose owner removed it
    in that time comes back although it was released. It then counts as
    left behind once that owner has ended.
    """
    aside = path.with_name(f"{path.name}.{secrets.token_hex(6)}.gone")
    try:
        if path.read_bytes() != seen:
            return False
        os.rename(path, aside)
    except OSError:
        return False
    try:
        found: bytes | None = aside.read_bytes()
    except OSError:
        found = None
    if found == seen:
        aside.unlink(missing_ok=True)
        return True
    put_back(aside, path)
    return False


def put_back(aside: Path, path: Path) -> None:
    """Give a renamed file its name again, unless somebody took the name meanwhile.

    It cannot be told whether its owner released it since (:func:`remove_if`).
    """
    try:
        os.link(aside, path)  # never replaces
    except FileExistsError:
        pass
    except OSError:  # a file system without hard links
        if not os.path.lexists(path):
            os.rename(aside, path)
            return
    aside.unlink(missing_ok=True)


def fields_of(data: bytes | None) -> dict[str, Any]:
    """What a lock file says; empty when it cannot be read."""
    try:
        value = json.loads((data or b"").decode("utf-8"))
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def describe(fields: Mapping[str, Any]) -> str:
    """Who holds a lock, in words for a refusal."""
    who = holder(fields)
    if who == LIVE:
        return f"process {fields['pid']} of this machine, which is running"
    if who == DEAD:
        return f"process {fields['pid']} of this machine, which has ended"
    if who == REMOTE:
        return "a process on another machine or in another container, which cannot be asked from here"
    return "a process that cannot be identified (a lock of an earlier version, or of before a restart)"


__all__ = [
    "DEAD", "KEYS", "LIVE", "REMOTE", "REMOTE_STALE_SECONDS", "UNKNOWN", "boot", "describe", "ended", "fields_of", "holder",
    "host", "left_behind", "put_back", "remove_if", "stamp",
]
