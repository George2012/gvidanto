"""What an interrupted command left behind, and the repairs that need no decision.

:func:`scan` reads and lists what it finds. A finding is repaired only when
the repair is safe (what it touches belongs to Gvidanto), proven (the
process that left it is gone, :mod:`gvidanto.locks`) and reversible (moved
into a quarantine or rolled back, never deleted), and every repair is
logged in ``repairs.jsonl`` beside what was repaired, with the way back:

* a lock of the run directory or of the settings whose process ended;
* a directory for a check, a review or a Planner that was never finished;
* the line that keeps the run directory out of Git;
* an installation or removal of the fallback that was cut off.

Everything else is only named with what the owner can do. Nothing here
changes a file of the project, a setting, a branch, the system or a run.
``doctor`` calls :func:`scan` alone, ``doctor --fix`` and the start of a
command that writes call :func:`apply` as well.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from gvidanto import config, locks, proc, quarantine, transaction, workspace
from gvidanto.clock import Clock, utc_now
from gvidanto.errors import GvidantoError
from gvidanto.store import LOCK_GUARD_NAME, LOCK_NAME
from gvidanto.textutil import dump_json

LOCK, LEFTOVER, EXCLUDE, INSTALLATION, WORKTREE = (
    "dead_lock", "leftover", "exclude_line", "installation", "partial_worktree"
)
RESUME_ADVICE = "/gvidanto:resume completes it, or names what stands in the way"


@dataclass(frozen=True)
class Finding:
    """One thing an interrupted command left. ``repair`` is ``None`` when it needs a decision or another command."""

    code: str
    #: Where it is, relative to the project or, for the settings, by its file name.
    where: str
    detail: str
    advice: str
    repair: Callable[[], str] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "where": self.where, "detail": self.detail, "advice": self.advice,
                "repairable": self.repair is not None}


@dataclass(frozen=True)
class Repaired:
    """What became of one repair."""

    code: str
    where: str
    done: bool
    text: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _bytes(path: Path) -> bytes | None:
    try:
        return None if path.is_symlink() else path.read_bytes()
    except OSError:
        return None


# -- locks -----------------------------------------------------------------------------------


def _move_lock(root: Path, name: str, guard: str, seen: bytes, clock: Clock) -> str:
    """Move the lock of an ended process aside, under the same guard a writer replaces it with."""
    path = root / name
    held = None
    if name != guard:
        held = root / guard
        data = dump_json({**locks.stamp(), "token": secrets.token_hex(8), "created_at": clock()}).encode("utf-8")
        try:
            handle = os.open(held, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
        except FileExistsError:
            raise GvidantoError("another process is replacing this lock") from None
        try:
            os.write(handle, data)
        finally:
            os.close(handle)
    try:
        if _bytes(path) != seen or locks.holder(locks.fields_of(seen)) != locks.DEAD:
            raise GvidantoError("the lock changed hands")
        target = quarantine.put_aside(root, path, LOCK, "its process has ended", clock)
    finally:
        if held is not None:
            held.unlink(missing_ok=True)
    return f"moved to {target.relative_to(root).as_posix()}"


def _lock_findings(root: Path, shown: str, names: tuple[str, str], clock: Clock) -> list[Finding]:
    found = []
    # The guard comes first: a dead one would stand in the way of the other repair.
    for name in reversed(names):
        data = _bytes(root / name)
        if data is None:
            continue
        fields = locks.fields_of(data)
        who = locks.holder(fields)
        if who == locks.LIVE:
            continue  # somebody works: that is what a lock is for
        where = f"{shown}{name}"
        if who == locks.DEAD:
            found.append(Finding(
                LOCK, where, f"held by {locks.describe(fields)}", "the next command that writes takes it over as well",
                lambda name=name, data=data: _move_lock(root, name, names[1], data, clock)))
        else:
            found.append(Finding(
                LOCK, where, f"held by {locks.describe(fields)}",
                "a command that writes takes it over once it is old enough; remove it by hand only when you know that "
                "no Gvidanto command runs there"))
    return found


# -- the scan --------------------------------------------------------------------------------


def _leftover(root: Path, item: quarantine.Leftover, clock: Clock) -> str:
    text = "only its note was left"
    if item.path is not None and item.path.is_dir():
        target = quarantine.put_aside(root, item.path, LEFTOVER, "the command that filled it ended before it was done",
                                      clock)
        text = f"moved to {target.relative_to(root).as_posix()}"
    item.note.unlink(missing_ok=True)
    return text


def _exclude(project: Path, root: Path, runner: proc.Runner, clock: Clock) -> str:
    quarantine.log(root, {
        "code": EXCLUDE, "added": workspace.EXCLUDE_LINE, "to": "info/exclude of the repository",
        "why": "the run directory was not kept out of Git", "undo": "remove the line from that file",
    }, clock)
    workspace.ensure_excluded(project, runner=runner)
    return f"added {workspace.EXCLUDE_LINE} to the repository's own exclude file"


def _installation(project: Path, clock: Clock) -> str:
    from gvidanto import fallback

    done = fallback.recover(project)
    root = project / workspace.RUN_DIRECTORY
    if root.is_dir() and not root.is_symlink():
        quarantine.log(root, {"code": INSTALLATION, "done": done or "nothing", "why": "its process has ended",
                              "undo": "run install-fallback or uninstall-fallback again"}, clock)
    return done or "it was finished already"


def _installation_finding(project: Path, clock: Clock) -> list[Finding]:
    from gvidanto import fallback

    try:
        found = fallback.unfinished(project)
    except GvidantoError as error:
        return [Finding(INSTALLATION, transaction.DIRECTORY, error.message,
                        "look at the directory; it is yours to move away when no installation runs")]
    if found is None:
        return []
    action = found.action or "installation"
    if not found.abandoned:
        return [] if found.holder == locks.LIVE else [Finding(
            INSTALLATION, transaction.DIRECTORY, f"an {action} did not end, and its process cannot be asked",
            "install-fallback or uninstall-fallback finishes it once it is old enough")]
    return [Finding(INSTALLATION, transaction.DIRECTORY, f"an {action} was interrupted",
                    "the next install-fallback or uninstall-fallback finishes it or rolls it back as well",
                    lambda: _installation(project, clock))]


def scan(
    project: Path, *, settings: Path | None = None, runner: proc.Runner = proc.run, clock: Clock = utc_now
) -> list[Finding]:
    """What interrupted commands left in ``project`` and in the directory of the settings. Reads only."""
    project = Path(project)
    found = _installation_finding(project, clock)
    root = project / workspace.RUN_DIRECTORY
    if root.is_dir() and not root.is_symlink():
        tracked = workspace.tracked_run(project, runner=runner)
        # Files that came with a commit are not the module's: nothing there is judged or repaired.
        if not tracked.paths and tracked.error is None:
            shown = workspace.RUN_DIRECTORY + "/"
            found += _lock_findings(root, shown, (LOCK_NAME, LOCK_GUARD_NAME), clock)
            for item in quarantine.leftovers(root):
                name = (item.path or item.note).relative_to(root).as_posix()
                found.append(Finding(
                    LEFTOVER, shown + name, "a directory a command was filling when it ended" if item.path
                    else "the note of a directory that is gone", "it is never read; it only takes room",
                    lambda item=item: _leftover(root, item, clock)))
            for note in sorted((root / workspace.WORK_DIRECTORY).glob("*/.making-*.json")):
                fields = locks.fields_of(_bytes(note))
                if locks.holder(fields) != locks.LIVE:
                    name = note.name.removeprefix(".making-").removesuffix(".json")
                    found.append(Finding(
                        WORKTREE, (note.parent.relative_to(project) / name).as_posix(),
                        "the work tree of a phase was not made completely", RESUME_ADVICE))
            from gvidanto.gitio import Git

            probe = Git(str(project), runner=runner).read_raw(["check-ignore", "-q", workspace.RUN_DIRECTORY + "/"])
            if probe.returncode == 1:
                found.append(Finding(
                    EXCLUDE, shown, "Git does not ignore the run directory", "a start or resume adds the line as well",
                    lambda: _exclude(project, root, runner, clock)))
    if settings is not None and settings.is_dir():
        found += _lock_findings(settings, "settings directory: ", (config.LOCK_NAME, config.LOCK_GUARD_NAME), clock)
    return found


def apply(findings: list[Finding]) -> list[Repaired]:
    """Carry out the repairs. One that fails is named and stops nothing else."""
    done = []
    for item in findings:
        if item.repair is None:
            continue
        try:
            done.append(Repaired(item.code, item.where, True, item.repair()))
        except (GvidantoError, OSError) as error:
            text = error.message if isinstance(error, GvidantoError) else (error.strerror or type(error).__name__)
            done.append(Repaired(item.code, item.where, False, text))
    return done


def automatic(
    project: Path, *, settings: Path | None, runner: proc.Runner = proc.run, clock: Clock = utc_now
) -> list[Repaired]:
    """The repairs before a start or a resume. A command never fails because of them."""
    try:
        return apply(scan(project, settings=settings, runner=runner, clock=clock))
    except (GvidantoError, OSError):
        return []


__all__ = [
    "EXCLUDE", "Finding", "INSTALLATION", "LEFTOVER", "LOCK", "Repaired", "WORKTREE", "apply", "automatic", "scan",
]
