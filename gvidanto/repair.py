"""What an interrupted command left behind, and the repairs that need no decision.

:func:`scan` reads and lists what it finds. A finding is repaired only when
the repair is safe (what it touches belongs to Gvidanto) and reversible
(moved into a quarantine or rolled back, never deleted), and every repair is
logged in ``repairs.jsonl`` beside what was repaired, with the way back:

* a lock of the run directory or of the settings whose process ended;
* a directory for a check, a review or a Planner that was never finished;
* a temporary file of a write that was cut off;
* the directory of a run whose start ended before the run was stored;
* the line that keeps the run directory out of Git;
* an installation or removal of the fallback that was cut off;
* the list of runs, when it is lost or older than the runs and their records
  prove which one is open (only with ``--fix``).

A start or a resume (:func:`automatic`) repairs only what is proven: the
process that left it is known to be gone (:mod:`gvidanto.locks`). What only
its age speaks for (another machine, no claim) is repaired by ``doctor
--fix``, which the owner types after seeing it named. Everything else is
named with what the owner can do.

Rolling a cut-off change of the fallback back restores the files of the
installation under ``.claude/``, which the project may have committed; a file
somebody changed since stops it. No other file of the project, no setting,
no branch, no run and nothing of the system is changed. ``doctor`` alone
calls :func:`scan` and changes nothing.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from gvidanto import beginning, config, locks, proc, quarantine, runindex, transaction, workspace, writing
from gvidanto.clock import Clock, utc_now
from gvidanto.errors import GvidantoError
from gvidanto.gitio import Git
from gvidanto.store import BRANCH_MARKER_NAME, INDEX_NAME, LOCK_GUARD_NAME, LOCK_NAME, LocalStore
from gvidanto.textutil import dump_json

LOCK, LEFTOVER, EXCLUDE, INSTALLATION, WORKTREE, TEMPORARY = (
    "dead_lock", "leftover", "exclude_line", "installation", "partial_worktree", "cut_off_write"
)
RUN_INDEX, RUN_STATE, JOURNAL = "run_index", "run_state", "journal"
#: What is wrong with the records of the runs, apart from what an interrupted command left.
RECORDS = (RUN_INDEX, RUN_STATE, JOURNAL)
#: Directories below the run directory in which no temporary file of the module is looked for: what was moved
#: aside, the work trees of the phases and every copy of the project's own files.
_NOT_OURS = (quarantine.QUARANTINE, workspace.WORK_DIRECTORY, "tree")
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
    #: Whether the process that left it is known to be gone, so that a start or resume may repair it.
    proven: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "where": self.where, "detail": self.detail, "advice": self.advice,
                "repairable": self.repair is not None, "proven": self.proven}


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
        if not writing.create(held, data, mode=0o600):
            raise GvidantoError("another process is replacing this lock")
    try:
        if _bytes(path) != seen or locks.holder(locks.fields_of(seen)) != locks.DEAD:
            raise GvidantoError("it changed hands")
        # Compared once more after the rename: a guard is replaced by others without any lock around it.
        target = quarantine.put_aside(root, path, LOCK, "its process has ended", clock, seen=seen)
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
                lambda name=name, data=data: _move_lock(root, name, names[1], data, clock), proven=True))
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


def _cut_off(root: Path, shown: str, clock: Clock, *, only: str | None = None) -> list[Finding]:
    """Temporary files of writes whose process is gone (``gvidanto.writing``), in and below ``root``.

    With ``only`` in ``root`` and in that one directory of it.
    """
    found = []

    def aside(path: Path) -> str:
        if path not in writing.left(path.parent):
            return "it was gone already"
        target = quarantine.put_aside(root, path, TEMPORARY, "the command that wrote it ended before it was whole", clock)
        return f"moved to {target.relative_to(root).as_posix()}"

    for place, folders, _ in os.walk(root):
        folders[:] = sorted(name for name in folders if (name == only if only is not None else
                            name not in _NOT_OURS and not name.startswith(quarantine.PREFIXES)))
        for path in writing.left(Path(place)):
            found.append(Finding(
                TEMPORARY, shown + path.relative_to(root).as_posix(), "a file a command was writing when it ended",
                "it is never read; it only takes room", lambda path=path: aside(path), proven=True))
    return found


def _unfinished_starts(root: Path, shown: str, clock: Clock) -> list[Finding]:
    """What starts left that ended before their run was stored (``gvidanto.beginning``)."""
    if os.path.lexists(root / BRANCH_MARKER_NAME) or locks.holder(locks.fields_of(_bytes(root / LOCK_NAME))) == locks.LIVE:
        return []  # a copy of a service branch; or a start is at work right now

    store = LocalStore(root, clock)

    def named() -> set[str]:
        index = store.read_index()
        return {index["active"], *index["archived"]}

    def aside(path: Path) -> str:
        with LocalStore.guard(root, clock):
            if path.name in named() or not beginning.unfinished(path):
                return "it is a stored run by now"
            beginning.clear(root, path, clock)
        return f"moved into {quarantine.QUARANTINE}/"

    try:
        runs = named()
        places = sorted(item for item in (root / "projects").iterdir() if item.name not in runs)
    except (OSError, GvidantoError):
        return []  # none was started; or the list of the runs cannot be read, and nothing is judged without it
    return [Finding(
        beginning.CODE, shown + path.relative_to(root).as_posix(), "a start ended before its run was stored",
        "the name can be used again; the files are never read", lambda path=path: aside(path), proven=True)
        for path in places if beginning.unfinished(path)]


def _exclude(project: Path, root: Path, runner: proc.Runner, clock: Clock) -> str:
    quarantine.log(root, {
        "code": EXCLUDE, "added": workspace.EXCLUDE_LINE, "to": "info/exclude of the repository",
        "why": "the run directory was not kept out of Git", "undo": "remove the line from that file",
    }, clock)
    workspace.ensure_excluded(project, runner=runner)
    return f"added {workspace.EXCLUDE_LINE} to the repository's own exclude file"


def _installation(project: Path, clock: Clock, proven: bool) -> str:
    from gvidanto import fallback

    done = fallback.recover(project, proven=proven)
    root = project / workspace.RUN_DIRECTORY
    if root.is_dir() and not root.is_symlink():
        quarantine.log(root, {"code": INSTALLATION, "done": done or "nothing", "why": "its process has ended",
                              "undo": "run install-fallback or uninstall-fallback again"}, clock)
    return done or "it was finished already"


def _installation_finding(project: Path, runner: proc.Runner, clock: Clock) -> list[Finding]:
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
    dead = found.holder == locks.DEAD
    # A directory that Git tracks came with a commit: what its journal says was not written here.
    done = Git(str(project), runner=runner).read_raw(["ls-files", "-z", "--cached", "--", transaction.DIRECTORY])
    proven = dead and done.ok and not done.stdout
    detail = f"an {action} was interrupted"
    if not dead:
        detail += "; its process cannot be asked, only its age speaks for it"
    elif not proven:
        detail += "; Git tracks its directory, or could not say"
    return [Finding(INSTALLATION, transaction.DIRECTORY, detail,
                    "the next install-fallback or uninstall-fallback finishes it or rolls it back as well; this "
                    "restores files of the installation under .claude/",
                    lambda: _installation(project, clock, dead), proven=proven)]


def _rebuild(root: Path, clock: Clock) -> str:
    made = LocalStore(root, clock).rebuild_index()
    active = made["active"]
    return "made the list of runs again from the runs; " + (
        f"{active!r} is the active one" if active is not None else "no run is open")


def _record_findings(root: Path, shown: str, clock: Clock) -> list[Finding]:
    """What the list of runs, the state and the journal of the active run say against each other. Reads only."""
    if os.path.lexists(root / BRANCH_MARKER_NAME):
        return []  # a copy of the service branch: the next command brings it to the branch, which is the record
    store, found = LocalStore(root, clock), []
    index, wrong = None, None
    data = _bytes(root / INDEX_NAME)
    if data is not None:
        try:
            index = store.read_index()
        except GvidantoError as error:
            wrong = "; ".join([error.message.partition(";")[0], *getattr(error, "problems", [])])
    runs = store.runs()
    if not runs and wrong is None and (index is None or index["active"] is None):
        return []
    looked = runindex.look(index, runs)
    if wrong is None and data is None:
        wrong = "the list of runs is missing"
    if wrong is None and looked.unlisted:
        wrong = "the list of runs does not know " + "; ".join(run.text for run in looked.unlisted)
    if wrong is None and looked.rebuilt is not None and looked.rebuilt != index:
        wrong = f"the list of runs names {index['active']!r} as active, but its records say that it was closed"
    if wrong is None and index is not None and index["active"] is not None and index["active"] not in runs:
        wrong = looked.why
    if wrong is not None:
        if looked.rebuilt is not None:
            active = looked.rebuilt["active"]
            advice = "the records prove the list: " + (f"{active!r} is open" if active is not None else "no run is open")
        else:
            advice = f"it is not made again by itself, because {looked.why}. Put a good copy of the file back, or move " \
                     "the directory of a run you closed out of .gvidanto/projects"
        found.append(Finding(RUN_INDEX, shown + INDEX_NAME, wrong, advice,
                             None if looked.rebuilt is None else lambda: _rebuild(root, clock)))
    active = index["active"] if index is not None else (looked.rebuilt or {}).get("active")
    if active in runs:
        run, journal = runs[active], store.read_only_journal(active)
        if run.problem is not None:
            known = runindex.top_revision(journal)
            detail = run.problem + (f"; the last revision its journal records is {known}" if known is not None else "")
            found.append(Finding(RUN_STATE, f"{shown}projects/{active}/state.json", detail,
                                 "keep a copy of it, and put back the newest one that is not older than the journal; "
                                 "without one the run can only be closed (archive)"))
        damage = runindex.damage_text(journal)
        if damage is not None:
            found.append(Finding(JOURNAL, f"{shown}projects/{active}/events.jsonl", damage,
                                 "it is kept as it is: the run goes on from its state, and the next entry gets a line "
                                 "of its own"))
    return found


def scan(
    project: Path | None, *, settings: Path | None = None, runner: proc.Runner = proc.run, clock: Clock = utc_now
) -> list[Finding]:
    """What interrupted commands left in ``project`` and in the directory of the settings. Reads only.

    Without a project only the settings are looked at.
    """
    found: list[Finding] = []
    root = None
    if project is not None:
        project = Path(project)
        found = _installation_finding(project, runner, clock)
        root = project / workspace.RUN_DIRECTORY
    if project is not None and root is not None and root.is_dir() and not root.is_symlink():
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
                    lambda item=item: _leftover(root, item, clock), proven=item.proven))
            found += _cut_off(root, shown, clock) + _unfinished_starts(root, shown, clock)
            for note in sorted((root / workspace.WORK_DIRECTORY).glob("*/.making-*.json")):
                fields = locks.fields_of(_bytes(note))
                if locks.holder(fields) != locks.LIVE:
                    name = note.name.removeprefix(".making-").removesuffix(".json")
                    found.append(Finding(
                        WORKTREE, (note.parent.relative_to(project) / name).as_posix(),
                        "the work tree of a phase was not made completely", RESUME_ADVICE))
            found += _record_findings(root, shown, clock)
            probe = Git(str(project), runner=runner).read_raw(["check-ignore", "-q", workspace.RUN_DIRECTORY + "/"])
            if probe.returncode == 1:
                found.append(Finding(
                    EXCLUDE, shown, "Git does not ignore the run directory", "a start or resume adds the line as well",
                    lambda: _exclude(project, root, runner, clock), proven=True))
    if settings is not None and settings.is_dir():
        found += _lock_findings(settings, "settings directory: ", (config.LOCK_NAME, config.LOCK_GUARD_NAME), clock)
        found += _cut_off(settings, "settings directory: ", clock, only=config.PROJECTS_DIR)
    return found


def apply(findings: list[Finding], *, proven_only: bool = False) -> list[Repaired]:
    """Carry out the repairs, with ``proven_only`` those a start or resume may make. One that fails is named and stops nothing else."""
    done = []
    for item in findings:
        if item.repair is None or (proven_only and not item.proven):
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
        return apply(scan(project, settings=settings, runner=runner, clock=clock), proven_only=True)
    except (GvidantoError, OSError):
        return []


__all__ = [
    "EXCLUDE", "Finding", "INSTALLATION", "JOURNAL", "LEFTOVER", "LOCK", "RECORDS", "RUN_INDEX", "RUN_STATE", "Repaired",
    "TEMPORARY", "WORKTREE", "apply", "automatic", "scan",
]
