"""One change of an installation's files that happens as a whole or not at all, also when the process dies.

The files of a fallback installation belong together: a mixture of two
versions is a program nobody tested. So a change is prepared beside them
first, in :data:`DIRECTORY`, and described in a journal:

1. ``preparing``: the new files and copies of the ones they replace are
   written. Nothing of the installation has changed.
2. ``applying``: the new files are moved to their places, one by one, and
   the files to remove are removed.
3. ``done``: the change stands; only the directory is left to clear.

A failure in between is rolled back at once. After a crash the next command
finds the journal and finishes: before ``applying`` and after ``done`` by
clearing the directory, during ``applying`` by putting every file back as it
was. A file that is neither the old nor the new one was changed by somebody
else since: then nothing is touched and the file is named.

The directory is also the lock: it is made by one process only, and it is
taken over only when that process is gone (:mod:`gvidanto.locks`).

Files are compared as :func:`same` says: known text without regard to its
line ends and a byte order mark, because Git may rewrite both in a checkout,
and everything else byte for byte.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable, Mapping

from gvidanto import locks, writing
from gvidanto.errors import GvidantoError
from gvidanto.textutil import dump_json, replace_file

#: Where a change is prepared, relative to the project.
DIRECTORY = ".claude/gvidanto-transaction"
JOURNAL = "journal.json"
_CLAIM = "claim.json"
_NEXT = _CLAIM + ".next"
_NEW, _OLD, _RESTORE = "new", "old", "restore.tmp"
SCHEMA = 1

PREPARING, APPLYING, DONE = "preparing", "applying", "done"

#: A change whose process cannot be asked is taken for abandoned after this many seconds.
STALE_SECONDS = 600.0
UNCLAIMED_SECONDS = 10.0

#: The names and endings of the files whose line ends mean nothing. Every other file is compared exactly.
TEXT_SUFFIXES = frozenset({".py", ".md", ".json", ".txt", ".toml", ".cfg", ".ini", ".yml", ".yaml"})
TEXT_NAMES = frozenset({"LICENSE"})
_MARK = b"\xef\xbb\xbf"


class TransactionError(GvidantoError):
    """The change was not made, or an interrupted one cannot be finished here."""

    code = "TRANSACTION"

    def __init__(self, message: str, *, problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.problems = list(problems or [])


# -- comparing files ------------------------------------------------------------------


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_text(name: str) -> bool:
    path = PurePosixPath(name)
    return path.suffix.lower() in TEXT_SUFFIXES or path.name in TEXT_NAMES


def plain(name: str, data: bytes) -> bytes:
    """``data`` with LF line ends and no byte order mark when ``name`` is known text that holds text; else as it is."""
    if not is_text(name) or b"\0" in data:
        return data
    return data.removeprefix(_MARK).replace(b"\r\n", b"\n")


def forms(name: str, data: bytes) -> set[str]:
    """The digests under which a file with this content may be recorded: as it is, and with either line end."""
    lf = plain(name, data)
    found = {sha(data), sha(lf)}
    if is_text(name) and b"\0" not in data:
        # An installation made from files with CRLF recorded those bytes; Git may have rewritten them since.
        found.add(sha(lf.replace(b"\n", b"\r\n")))
    return found


def same(name: str, first: bytes, second: bytes) -> bool:
    return first == second or plain(name, first) == plain(name, second)


# -- the steps, each through one function, so that a test can stop at every one ----------


def _point(name: str) -> None:
    """Called before every change of the disk. Tests replace it to stop there."""


def _put(path: Path, data: bytes) -> None:
    _point(f"write {path.name}")
    writing.fill(path, data)


def _sync(directory: Path) -> None:
    """Make the names in ``directory`` durable where the system can; Windows has no such call."""
    if os.name == "nt":
        return
    try:
        handle = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(handle)
    except OSError:
        pass  # a file system without it: the content of the files was written out all the same
    finally:
        os.close(handle)


def _journal(base: Path, journal: Mapping[str, Any]) -> None:
    temporary = base / (JOURNAL + ".tmp")
    _point("write journal")
    writing.fill(temporary, dump_json(journal).encode("utf-8"))
    _point("replace journal")
    replace_file(temporary, base / JOURNAL)
    _sync(base)


def _move(source: Path, target: Path) -> None:
    _point(f"replace {target.name}")
    replace_file(source, target)


def _drop(path: Path) -> None:
    _point(f"remove {path.name}")
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _drop_directory(path: Path) -> None:
    _point(f"rmdir {path.name}")
    try:
        path.rmdir()
    except FileNotFoundError:
        pass


def _read(path: Path) -> bytes | None:
    """The bytes of a regular file, ``None`` when there is none; a link or a directory is refused."""
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise TransactionError(f"{path.name} is not a regular file; nothing was changed")
    try:
        return path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return None


# -- what an earlier process left ------------------------------------------------------------


@dataclass(frozen=True)
class Found:
    """An unfinished change as it was found. ``state`` is ``None`` when its journal was never written."""

    state: str | None
    action: str | None
    #: ``live``, ``dead``, ``remote`` or ``unknown`` (:mod:`gvidanto.locks`).
    holder: str
    #: Whether it was left behind: its process is gone, or it is old and nobody can say.
    abandoned: bool
    journal: dict[str, Any] = field(default_factory=dict)
    #: The bytes of the claim this was judged by, or ``None`` when there was none.
    claim: bytes | None = None


def _valid(journal: Any, allowed: Callable[[str], bool]) -> bool:
    if not isinstance(journal, dict) or journal.get("schema") != SCHEMA:
        return False
    if journal.get("state") not in (PREPARING, APPLYING, DONE) or not isinstance(journal.get("action"), str):
        return False
    items, made, unwanted = journal.get("items"), journal.get("made"), journal.get("unwanted")
    if not all(isinstance(part, list) for part in (items, made, unwanted)):
        return False
    if not all(isinstance(name, str) and allowed(name) for name in [*made, *unwanted]):
        return False
    return all(
        isinstance(item, dict) and set(item) == {"name", "old", "new"} and isinstance(item["name"], str)
        and allowed(item["name"]) and all(item[key] is None or isinstance(item[key], str) for key in ("old", "new"))
        for item in items
    )


def find(project: Path, allowed: Callable[[str], bool], *, retry: bool = True) -> Found | None:
    """The unfinished change of this project, or ``None``. Reads only, also while another process is at it."""
    base = Path(project) / DIRECTORY
    if not os.path.lexists(base):
        return None
    if base.is_symlink() or not base.is_dir():
        raise TransactionError(f"{DIRECTORY} is not a directory of this command; nothing was changed",
                               problems=[DIRECTORY])
    # The claim is read first: whoever takes the directory over later compares exactly these bytes.
    claim = _read(base / _CLAIM)
    data = _read(base / JOURNAL)
    fields = locks.fields_of(claim)
    try:
        age = time.time() - base.stat().st_mtime
    except OSError:
        age = 0.0
    # The claim follows the directory at once: a directory without one was left between the two.
    abandoned = locks.left_behind(fields, age, STALE_SECONDS if fields else UNCLAIMED_SECONDS)
    if data is None:
        try:
            strange = sorted(set(os.listdir(base)) - {_CLAIM, _NEXT, JOURNAL + ".tmp"})
        except FileNotFoundError:
            return None  # finished and cleared between the two looks
        if strange and retry and (JOURNAL in strange or os.path.lexists(base / JOURNAL) or not base.is_dir()):
            return find(project, allowed, retry=False)  # its journal was written, or cleared, in between
        if strange:
            raise TransactionError(f"{DIRECTORY} holds files this command did not write; nothing was changed",
                                   problems=[f"{DIRECTORY}/{name}" for name in strange])
        return Found(None, None, locks.holder(fields), abandoned, claim=claim)
    try:
        journal = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        journal = None
    if not _valid(journal, allowed):
        raise TransactionError("the journal of an interrupted installation is not one this command wrote; nothing "
                               "was changed", problems=[f"{DIRECTORY}/{JOURNAL}"])
    return Found(journal["state"], journal["action"], locks.holder(fields), abandoned, journal, claim)


def _clear(project: Path, journal: Mapping[str, Any], unused: set[str], tidy: Callable[[Path, set[str]], Any]
           ) -> list[str]:
    """Remove the directory of a change that is over: only what this module writes there, the journal last.

    ``unused`` are the directories the outcome leaves empty; those removed are returned. They go before the
    journal, so that nothing is forgotten after a crash, and once more after it for the one that held it.
    """
    base = project / DIRECTORY
    for folder in (_NEW, _OLD):
        for number in range(len(journal["items"])):
            if os.path.lexists(base / folder / str(number)):
                _drop(base / folder / str(number))
        if (base / folder).is_dir():
            _drop_directory(base / folder)
    removed = list(tidy(project, unused) or [])
    for name in (_RESTORE, JOURNAL + ".tmp", JOURNAL, _NEXT, _CLAIM):
        if os.path.lexists(base / name):
            _drop(base / name)
    try:
        _drop_directory(base)
    except OSError:
        # Another command looked at it at this moment and left its own file; it removes both itself.
        if set(os.listdir(base)) - {_NEXT}:
            raise
    return removed + list(tidy(project, unused - set(removed)) or [])


def _roll_back(project: Path, journal: Mapping[str, Any]) -> None:
    base = project / DIRECTORY
    todo: list[tuple[int, Path, bytes | None]] = []
    problems = []
    for number, item in enumerate(journal["items"]):
        path = project / item["name"]
        now = _read(path)
        if os.path.lexists(base / _NEW / str(number)) or (item["new"] is None and now is not None):
            # Not reached: the new file still waits, or the file to remove is there. Whatever it holds is not
            # this change's doing, an edit made since included.
            continue
        old: bytes | None = None
        if item["old"] is not None:
            old = _read(base / _OLD / str(number))
            if old is None or sha(old) != item["old"]:
                problems.append(f"the kept copy of {item['name']} is damaged or missing")
                continue
        if (now is None and old is None) or (now is not None and old is not None and same(item["name"], now, old)):
            continue
        if now is not None and item["new"] not in forms(item["name"], now):
            problems.append(f"changed since: {item['name']}")
            continue
        todo.append((number, path, old))
    if problems:
        raise TransactionError(
            f"an interrupted {journal['action']} cannot be rolled back without losing a change made since; nothing was "
            f"changed. The files as they were before are kept in {DIRECTORY}/{_OLD}", problems=problems)
    for number, path, old in reversed(todo):
        if old is None:
            _drop(path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            _put(base / _RESTORE, old)
            shutil.copymode(base / _OLD / str(number), base / _RESTORE)
            _move(base / _RESTORE, path)


def recover(
    project: Path, *, allowed: Callable[[str], bool], tidy: Callable[[Path, set[str]], Any], proven: bool = False
) -> str | None:
    """Finish what an interrupted process left; what was done in words, ``None`` when there was nothing.

    :class:`TransactionError` while that process may still run, and when
    somebody changed a file since. Repeating it after another crash is safe.
    With ``proven`` the age is no reason: the process must be known to be gone.
    """
    found = find(project, allowed)
    if found is None:
        return None
    if not found.abandoned or (proven and found.holder != locks.DEAD):
        raise TransactionError(
            "another installation or removal is under way in this project (by "
            + {locks.LIVE: "a running process of this machine", locks.REMOTE: "a process on another machine"}.get(
                found.holder, "a process that cannot be identified")
            + "); nothing was changed. Try again when it is over")
    base = Path(project) / DIRECTORY
    # One process at a time finishes it: the claim of the dead one is replaced under a name only one can make.
    mine = dump_json({**locks.stamp(), "token": secrets.token_hex(8)}).encode("utf-8")
    following = base / _NEXT
    taken = TransactionError("another command took over the interrupted installation; try again")
    try:
        if not _create(following, mine):
            left = _read(following)
            if left is not None and locks.holder(locks.fields_of(left)) != locks.DEAD and (proven or not _older(following)):
                raise taken
            if left is not None and not locks.remove_if(following, left):
                raise taken
            if not _create(following, mine):
                raise taken
        # Exactly the claim that was judged is replaced. The one of a process that began since is another one.
        if found.claim is None:
            got = _create(base / _CLAIM, mine)
            _drop(following)
        else:
            got = _read(base / _CLAIM) == found.claim
            if got:
                _move(following, base / _CLAIM)
            else:
                _drop(following)
    except FileNotFoundError:
        raise taken from None  # the directory is gone: somebody finished it
    if not got:
        try:
            base.rmdir()  # only when it is empty
        except OSError:
            pass
        raise taken
    # Read again now that nobody else changes it: it may have moved on since it was judged.
    found = find(project, allowed)
    if found is None or found.claim != mine:
        raise taken
    if found.state is None:
        _clear(project, {"items": []}, set(), tidy)
        return "removed the empty working directory of an installation that never began"
    journal = found.journal
    if found.state == APPLYING:
        _roll_back(project, journal)
        journal = {**journal, "state": PREPARING}
        _journal(base, journal)
    _clear(project, journal, set(journal["unwanted" if found.state == DONE else "made"]), tidy)
    if found.state == DONE:
        return f"finished the interrupted {journal['action']}: its change was complete"
    return f"rolled the interrupted {journal['action']} back: every file is as it was before it"


def _older(path: Path) -> bool:
    try:
        return time.time() - path.stat().st_mtime > STALE_SECONDS
    except OSError:
        return False


def _create(path: Path, data: bytes) -> bool:
    _point(f"create {path.name}")
    return writing.create(path, data, sync=True)


def run(
    project: Path,
    action: str,
    changes: Iterable[tuple[str, bytes | None, bytes | None]],
    *,
    unwanted: set[str],
    tidy: Callable[[Path, set[str]], Any],
) -> list[str]:
    """Make ``changes`` (name, content now, content after; ``None`` for no file) as a whole.

    ``unwanted`` are directories to remove afterwards when they are empty.
    Returns the directories removed. The content now is read again and
    compared before anything happens.
    """
    project = Path(project)
    wanted = [(name, old, new) for name, old, new in changes if old != new]
    made: set[str] = set()
    for name, _, new in wanted:
        parent = PurePosixPath(name).parent
        while new is not None and str(parent) not in ("", "."):
            if not (project / parent).exists():
                made.add(parent.as_posix())
            parent = parent.parent
    base = project / DIRECTORY
    begun = TransactionError("another installation or removal began in this project; nothing was changed. Try again")
    if not (project / ".claude").exists():
        made.add(".claude")
        (project / ".claude").mkdir(exist_ok=True)
    _point("mkdir transaction")
    try:
        base.mkdir()
    except FileExistsError:
        raise begun from None
    journal: dict[str, Any] = {
        "schema": SCHEMA, "action": action, "state": PREPARING, "made": sorted(made), "unwanted": sorted(unwanted),
        "items": [{"name": name, "old": sha(old) if old is not None else None,
                   "new": sha(new) if new is not None else None} for name, old, new in wanted],
    }
    try:
        # Made only when nobody took the directory in between; then it is not this command's to clear.
        claimed = _create(base / _CLAIM, dump_json({**locks.stamp(), "token": secrets.token_hex(8)}).encode("utf-8"))
    except FileNotFoundError:
        claimed = False
    except (Exception, KeyboardInterrupt, SystemExit):
        _undo(project, tidy)
        raise
    if not claimed:
        raise begun
    try:
        _journal(base, journal)
        for folder in (_NEW, _OLD):
            _point(f"mkdir {folder}")
            (base / folder).mkdir()
        for number, (name, old, new) in enumerate(wanted):
            if _read(project / name) != old:
                raise TransactionError("a file changed while the command was reading it; nothing was changed",
                                       problems=[name])
            if old is not None:
                _put(base / _OLD / str(number), old)
                shutil.copymode(project / name, base / _OLD / str(number))
            if new is not None:
                _put(base / _NEW / str(number), new)
                if old is not None:
                    shutil.copymode(project / name, base / _NEW / str(number))
        for folder in (_NEW, _OLD):
            _sync(base / folder)
        journal["state"] = APPLYING
        _journal(base, journal)
        for number, (name, old, new) in enumerate(wanted):
            if _read(project / name) != old:
                raise TransactionError("a file was changed while the command was at work; the change was kept and "
                                       "everything else is as it was", problems=[f"changed: {name}"])
            if new is None:
                _drop(project / name)
            else:
                (project / name).parent.mkdir(parents=True, exist_ok=True)
                _move(base / _NEW / str(number), project / name)
        journal["state"] = DONE
        _journal(base, journal)
    except (Exception, KeyboardInterrupt, SystemExit) as error:
        try:
            _undo(project, tidy)
        except OSError as again:
            # The way back writes as well. What is kept stays, and the next command finishes from there.
            raise TransactionError(
                f"the {action} did not end, and could not be rolled back now ({again.strerror or type(again).__name__}): "
                "the next install-fallback or uninstall-fallback does it, or doctor --fix. The files as they were are "
                f"kept in {DIRECTORY}/{_OLD}" + writing.advice(again)) from error
        if isinstance(error, OSError):
            raise TransactionError(
                f"the {action} failed ({error.strerror or type(error).__name__}) and was rolled back; every file is "
                "as it was" + writing.advice(error)) from error
        raise
    return _clear(project, journal, set(unwanted), tidy)


def _undo(project: Path, tidy: Callable[[Path, set[str]], Any]) -> None:
    """Roll back in the process that failed. What cannot be undone now stays for the next command to finish."""
    base = project / DIRECTORY
    data = _read(base / JOURNAL)
    journal = json.loads(data.decode("utf-8")) if data is not None else {"items": [], "made": [], "state": PREPARING}
    if journal["state"] == APPLYING:
        _roll_back(project, journal)
        journal["state"] = PREPARING
        _journal(base, journal)
    _clear(project, journal, set(journal["made"]), tidy)


__all__ = [
    "APPLYING", "DIRECTORY", "DONE", "Found", "PREPARING", "TransactionError", "find", "forms", "is_text", "plain",
    "recover", "run", "same", "sha",
]
