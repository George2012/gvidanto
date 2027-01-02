"""The local store of runs: the directory ``<project>/.gvidanto``.

``state.json`` is the single source of truth of a run. Every change goes
through :meth:`LocalStore.save`, which compares the stored revision with the
one the caller read and writes nothing when they differ. The readable views
are generated from the state and never parsed back; a view somebody edited
by hand is copied aside before it is regenerated.

Reading never creates a file or a directory, so ``status`` stays read-only.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, ClassVar, Iterable, Iterator

from gvidanto import beginning, history, locks, quarantine, render, runindex, writing
from gvidanto import lease as leases
from gvidanto.clock import Clock, compact, is_time, seconds_between, utc_now
from gvidanto.errors import (
    GvidantoError,
    NoActiveRun,
    RunClosed,
    RunUnlisted,
    StateBehind,
    StoreConflict,
    ValidationError,
)
from gvidanto.state import MAX_SEQ, SCHEMA, VIEW_NAMES, is_phase_id, is_project_id, upgrade, validate_state
from gvidanto.textutil import dump_json, redact, sha256_bytes, sha256_text, write_text_atomic
from gvidanto.workspace import REMOTE_TIMEOUT

INDEX_NAME = "gvidanto.json"
INDEX_SCHEMA = 1
STATE_NAME = "state.json"
EVENTS_NAME = "events.jsonl"
#: The copy of the plan file the owner gave, as it was when the run was started.
SOURCE_PLAN_NAME = "source-plan.md"
#: Present where the directory is the copy of a service branch (``gvidanto.branchstore``).
BRANCH_MARKER_NAME = "branch-store.json"
LOCK_NAME = "store.lock"
LOCK_GUARD_NAME = "store.lock.break"

#: The version of the fields the store adds to every journal entry: ``v``,
#: ``seq`` (its line in the journal, from 1) and ``revision`` (the revision of
#: the state stored with it). Entries written before them have none.
EVENT_SCHEMA = 1
#: The folders of a run that hold records: review reports and verification results.
RECORD_FOLDERS = ("reviews", "verifications")
#: The detail of the refusal of a state that is whole, but newer than this version reads.
LATER_VERSION = {"state": "later_version"}
#: Keys of a journal entry that only the store sets.
EVENT_KEYS = ("v", "seq", "revision")

#: A lock whose writer cannot be asked (``gvidanto.locks``) and that is older than this was left behind.
LOCK_STALE_SECONDS = 60
#: The same lock may cover two remote Git calls while a branch is copied.
BRANCH_LOCK_STALE_SECONDS = 2 * REMOTE_TIMEOUT + 300

#: How often a start under way in another process is waited for before its run is called unlisted, and how long each time.
UNLISTED_TRIES, UNLISTED_PAUSE = 40, 0.05

_INDEX_KEYS = {"schema", "target", "active", "archived"}
_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


def _last_seq(journal: bytes | None) -> int:
    """The number of the last numbered entry of a journal; 0 when it has none.

    A number outside ``1..MAX_SEQ`` is not taken as one: somebody else wrote it.
    """
    for line in reversed((journal or b"").split(b"\n")):
        try:
            entry = json.loads(line.decode("utf-8", "replace"))  # read as the report reads it
        except (ValueError, RecursionError):
            continue
        # Only an entry the report counts as one (an object with an event name) gives the number.
        seq = entry.get("seq") if isinstance(entry, dict) and isinstance(entry.get("event"), str) else None
        if isinstance(seq, int) and not isinstance(seq, bool) and 1 <= seq <= MAX_SEQ:
            return seq
    return 0


def _last_revision(journal: bytes) -> int | None:
    """The revision of the last entry of a journal that names one; ``None`` when none does."""
    for line in reversed(journal.split(b"\n")):
        try:
            entry = json.loads(line.decode("utf-8", "replace"))
        except (ValueError, RecursionError):
            continue
        if isinstance(entry, dict) and isinstance(entry.get("event"), str) and _is_revision(entry.get("revision")):
            return int(entry["revision"])
    return None


def _has_entry(journal: bytes) -> bool:
    """Whether a journal holds any entry that can be read."""
    for line in journal.split(b"\n"):
        with contextlib.suppress(ValueError, RecursionError):
            entry = json.loads(line.decode("utf-8", "replace"))
            if isinstance(entry, dict) and isinstance(entry.get("event"), str):
                return True
    return False


def _read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _create_exclusive(path: Path, data: bytes) -> bool:
    """Create ``path`` with ``data``; ``False`` when the name is taken."""
    return writing.create(path, data)


def redacted(value: Any) -> Any:
    """A copy of ``value`` with every text inside it passed through ``redact``."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: redacted(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redacted(item) for item in value]
    return value


def _json_text(value: Any, what: str) -> str:
    """``value`` as stored JSON; anything JSON cannot hold is refused."""
    try:
        json.dumps(value, allow_nan=False)
        return dump_json(value)
    except (TypeError, ValueError, RecursionError) as error:
        raise ValidationError(f"{what} cannot be stored as JSON", problems=[str(error)]) from None


def _wait_state(state: dict[str, Any] | None) -> str | None:
    wait = state.get("wait") if state is not None else None
    return wait.get("state") if isinstance(wait, dict) else None


def _out(state: dict[str, Any] | None) -> dict[str, Any] | None:
    issued = state.get("issued") if state is not None else None
    return issued if isinstance(issued, dict) else None


def transitions(previous: dict[str, Any] | None, fresh: dict[str, Any]) -> list[dict[str, Any]]:
    """The journal entries that one change of the state implies, derived from the state alone.

    ``wait_changed`` when the wait state changes (``None`` while the run
    works), ``action_issued`` when an agent action goes out and
    ``action_resolved`` when it is no longer out. The identifier of an
    action stays the same across attempts, so an action issued again is
    one action (``action_reissued``, journalled by the engine).
    """
    found: list[dict[str, Any]] = []
    before, after = _wait_state(previous), _wait_state(fresh)
    if before != after:
        found.append({"event": "wait_changed", "from": before, "to": after})
    was, now = _out(previous), _out(fresh)
    if was is not None and (now is None or now.get("id") != was.get("id")):
        found.append({"event": "action_resolved", "id": was.get("id"), "action": was.get("action"),
                      "phase": was.get("phase_id"), "count": was.get("count")})
    if now is not None and (was is None or was.get("id") != now.get("id")):
        found.append({"event": "action_issued", "id": now.get("id"), "action": now.get("action"),
                      "phase": now.get("phase_id")})
    return found


def _is_revision(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


class LocalStore:
    """Runs kept in one directory of the user's project.

    ``root`` is ``<project>/.gvidanto``. Every operation that needs the time
    asks ``clock`` exactly once.
    """

    #: The last revision any store of this process saved, for the message about a fault that comes after it.
    landed: ClassVar[tuple[str, int] | None] = None

    #: A lock older than this was left behind by a writer that died.
    lock_stale_seconds: float = LOCK_STALE_SECONDS
    #: How long a writer waits for one that holds the lock, in seconds: a save takes a moment.
    lock_patience: float = 2.0
    #: The run and the revision this object saved last: what it did stands, whatever is refused after it.
    recorded: tuple[str, int] | None = None

    def __init__(self, root: Path, clock: Clock = utc_now) -> None:
        self.root = Path(root)
        self._clock = clock

    # -- the three ways a file is written -------------------------------------
    #
    # Every write of the store goes through one of them, inside the lock, so
    # that a store which keeps its files somewhere else changes only these.

    def _put(self, path: Path, text: str) -> None:
        write_text_atomic(path, text)

    def _put_new(self, path: Path, data: bytes) -> bool:
        """Create ``path`` with ``data``; ``False`` when the name is taken."""
        path.parent.mkdir(parents=True, exist_ok=True)
        return _create_exclusive(path, data)

    def _add(self, path: Path, data: bytes) -> None:
        # All entries of a change or none: a change without any is found by its revision.
        writing.append(path, data, undo=True)

    # -- places ---------------------------------------------------------------

    def project_dir(self, project_id: str) -> Path:
        """Where a run is kept. A malformed identifier never becomes a path."""
        if not is_project_id(project_id):
            raise ValidationError(f"not a project identifier: {project_id!r}")
        return self.root / "projects" / project_id

    def run_dir(self, project_id: str) -> Path:
        """The exchange area between the module, the Manager and the agents."""
        if not is_project_id(project_id):
            raise ValidationError(f"not a project identifier: {project_id!r}")
        return self.root / "run" / project_id

    def _state_path(self, project_id: str) -> Path:
        return self.project_dir(project_id) / STATE_NAME

    def _require(self, project_id: str) -> Path:
        directory = self.project_dir(project_id)
        if not (directory / STATE_NAME).is_file():
            raise NoActiveRun(f"there is no stored run {project_id!r}")
        return directory

    # -- reading --------------------------------------------------------------

    def read_index(self) -> dict[str, Any]:
        """The list of runs. A missing file is an empty index; nothing is created."""
        return self._parse_index(_read_bytes(self.root / INDEX_NAME), self.branch)

    def read_only_index(self) -> dict[str, Any]:
        """The list of runs, read without creating or changing a file of the store."""
        return self.read_index()

    #: The service branch the files are the copy of; ``None`` for runs kept in this checkout.
    branch: str | None = None

    @staticmethod
    def _parse_index(data: bytes | None, branch: str | None = None) -> dict[str, Any]:
        if data is None:
            return {"schema": INDEX_SCHEMA, "target": None, "active": None, "archived": []}
        try:
            value = json.loads(data.decode("utf-8"))
        except (ValueError, RecursionError) as error:
            raise ValidationError(f"{INDEX_NAME} is damaged; {runindex.index_advice(branch)}",
                                  problems=[str(error)]) from None
        problems: list[str] = []
        if not isinstance(value, dict) or set(value) != _INDEX_KEYS:
            problems.append("expected exactly: " + ", ".join(sorted(_INDEX_KEYS)))
        else:
            if isinstance(value["schema"], bool) or value["schema"] != INDEX_SCHEMA:
                problems.append(f"schema: this version reads schema {INDEX_SCHEMA}")
            if value["target"] is not None and (not isinstance(value["target"], str) or not value["target"]):
                problems.append("target: expected a branch name or null")
            if value["active"] is not None and not is_project_id(value["active"]):
                problems.append("active: expected a project identifier or null")
            archived = value["archived"]
            if not isinstance(archived, list) or not all(is_project_id(item) for item in archived):
                problems.append("archived: expected a list of project identifiers")
        if problems:
            raise ValidationError(f"{INDEX_NAME} is not valid; {runindex.index_advice(branch)}", problems=problems)
        return value

    # -- the list of runs and the runs themselves ------------------------------

    def _run_files(self, read_only: bool, skip: set[str]) -> dict[str, tuple[bytes, bytes]]:
        """The state and the journal of every run on disk but those in ``skip``, by the name of its directory."""
        found: dict[str, tuple[bytes, bytes]] = {}
        top = self.root / "projects"
        for name in sorted(os.listdir(top)) if top.is_dir() else []:
            # What a start left that was cut off was never a run anybody was shown (D-185): it hides nothing.
            if is_project_id(name) and name not in skip and not beginning.unfinished(top / name):
                journal = _read_bytes(top / name / EVENTS_NAME)
                state = _read_bytes(top / name / STATE_NAME)
                if state is not None or journal is not None:
                    found[name] = (state or b"", journal or b"")
        return found

    def runs(self, read_only: bool = False, skip: Iterable[str] = ()) -> dict[str, runindex.Run]:
        """What the records of each run say about it, whatever the list of runs says; without those in ``skip``."""
        files = self._run_files(read_only, set(skip))
        closed = set()
        if files:
            with contextlib.suppress(OSError, GvidantoError, ValueError):
                area = history.LocalArea(self.root)
                for folder in area.folders():
                    value = history.read_report(area.read(f"{history.FOLDER}/{folder}/{history.REPORT}"))
                    if value is not None and value.get("status") == "archived":
                        closed.add(value.get("run"))
        return {name: runindex.judge(name, state, journal, exported_closed=name in closed)
                for name, (state, journal) in files.items()}

    def unlisted(self, index: dict[str, Any], *, read_only: bool = False) -> tuple[runindex.Run, ...]:
        """The runs ``index`` does not know and nobody is known to have closed: the list was lost or is an old one."""
        listed = {*index["archived"], *([index["active"]] if index["active"] is not None else [])}
        return tuple(run for run in self.runs(read_only, listed).values() if run.closed is not True)

    def refuse_unlisted(self, *, read_only: bool = False) -> None:
        """:class:`RunUnlisted` when no run is active by the list, but one that is not closed is there.

        A start stores its run before the list. One that is under way holds
        the lock, so it is waited for before anything is said about its run.
        """
        quiet = 0  # how often in a row it was seen while no writer held the lock, before and after
        for _ in range(UNLISTED_TRIES):
            busy = self.branch is None and os.path.lexists(self.root / LOCK_NAME)
            index = self.read_only_index() if read_only else self.read_index()
            found = self.unlisted(index, read_only=read_only) if index["active"] is None else ()
            if not found:
                return
            if self.branch is not None:
                break
            quiet = 0 if busy or os.path.lexists(self.root / LOCK_NAME) else quiet + 1
            if quiet > 1:
                break
            if not quiet:
                time.sleep(UNLISTED_PAUSE)
        raise RunUnlisted(runindex.unlisted_text(found, branch=self.branch),
                          detail={"runs": [run.project_id for run in found]})

    def closing_recorded(self, project_id: str) -> bool:
        """Whether the journal says that the owner closed the run, whatever the list of runs says."""
        return runindex.says_closed(_read_bytes(self.project_dir(project_id) / EVENTS_NAME) or b"")

    def rebuild_index(self) -> dict[str, Any]:
        """Make the list of runs from the runs, where their records prove it; the old one is moved aside first."""
        with self._locked() as now:
            path = self.root / INDEX_NAME
            old = _read_bytes(path)
            index = None
            with contextlib.suppress(ValidationError):
                index = self._parse_index(old, self.branch) if old is not None else None
            found = runindex.look(index, self.runs())
            if found.rebuilt is None:
                raise ValidationError(f"{INDEX_NAME} was not changed: {found.why}")
            if found.rebuilt == index:
                return found.rebuilt
            if old is not None:
                quarantine.put_aside(self.root, path, "run_index", "it did not match the runs", lambda: now, seen=old)
            else:
                quarantine.log(self.root, {"code": "run_index", "made": INDEX_NAME, "why": "it was missing",
                                           "undo": "remove the file"}, lambda: now)
            self._put(path, dump_json(found.rebuilt))
        return found.rebuilt

    def is_closed(self, project_id: str) -> bool:
        """Whether the run was closed, by the files read last: right after ``load`` that is now."""
        return project_id in self._parse_index(_read_bytes(self.root / INDEX_NAME), self.branch)["archived"]

    def active_project(self) -> str | None:
        return self.read_index()["active"]

    def exists(self, project_id: str) -> bool:
        """Whether a run of this name is stored. What a start left that was cut off is none (D-185)."""
        return (is_project_id(project_id) and self._state_path(project_id).is_file()
                and not (beginning.unfinished(self.project_dir(project_id)) and not self._listed(project_id)))

    def _listed(self, project_id: str) -> bool:
        index = self._parse_index(_read_bytes(self.root / INDEX_NAME))
        return project_id == index["active"] or project_id in index["archived"]

    def load(self, project_id: str) -> dict[str, Any]:
        """The validated state of a run.

        A missing run is :class:`NoActiveRun`. A damaged file is a
        :class:`ValidationError`: it is reported, never repaired silently.
        """
        # The journal first: a writer stores the state before the entry, so an entry seen here never names a
        # revision the state read after it does not have yet.
        journal = _read_bytes(self.project_dir(project_id) / EVENTS_NAME)
        data = _read_bytes(self._state_path(project_id))
        if data is None and journal is None:
            self._refuse_gone(project_id, _read_bytes(self.root / INDEX_NAME))
        return self._checked(project_id, data, journal)

    def _refuse_gone(self, project_id: str, index: bytes | None) -> None:
        """Say what is missing when the list names the run as the active one; an unknown name is only unknown."""
        if index is not None and self._parse_index(index)["active"] == project_id:
            raise NoActiveRun(runindex.gone_text(project_id, self.branch))

    @staticmethod
    def _checked(project_id: str, data: bytes | None, journal: bytes | None) -> dict[str, Any]:
        """The state in ``data``, when it is whole and not older than ``journal``; every refusal says what to do."""
        if data is None:
            if journal is not None:
                raise NoActiveRun(f"the state of the run {project_id!r} is missing, but its journal is there; "
                                  + runindex.state_advice(project_id))
            raise NoActiveRun(f"there is no stored run {project_id!r}")
        try:
            value = json.loads(data.decode("utf-8"))
        except (ValueError, RecursionError) as error:
            raise ValidationError(f"{STATE_NAME} of {project_id!r} is damaged; {runindex.state_advice(project_id)}",
                                  problems=[str(error)]) from None
        try:
            state = validate_state(upgrade(value))
        except ValidationError as error:
            if isinstance(value, dict) and _is_revision(value.get("schema")) and value["schema"] > SCHEMA:
                # It is whole: a later version wrote it, and the text says so.
                raise ValidationError(error.message, problems=error.problems, detail=LATER_VERSION) from None
            raise ValidationError(f"{error.message} ({STATE_NAME} of {project_id!r}); "
                                  f"{runindex.state_advice(project_id)}", problems=error.problems) from None
        if state["project_id"] != project_id:
            raise ValidationError(
                f"{STATE_NAME} of {project_id!r} belongs to another run; {runindex.state_advice(project_id)}",
                problems=[f"project_id: found {state['project_id']!r}"],
            )
        known = runindex.top_revision(journal or b"", state["revision"])
        if known is not None:
            raise StateBehind(runindex.behind_text(project_id, state["revision"], known),
                              detail={"stored": state["revision"], "journal": known})
        return state

    @contextlib.contextmanager
    def read_only_pinned(self) -> Iterator[None]:
        """Read-only calls inside see one version of the store. Locally that is what reading gives."""
        yield

    def read_only_load(self, project_id: str) -> dict[str, Any]:
        """The same as :meth:`load`, under the name read-only commands use.

        Loading creates nothing: no directory, no lock, no view.
        """
        return self.load(project_id)

    def events(self, project_id: str) -> list[dict[str, Any]]:
        """The journal of a run, oldest entry first; a damaged one is refused. For a decision see :meth:`entries`."""
        data = _read_bytes(self._require(project_id) / EVENTS_NAME)
        if data is None:
            return []
        entries: list[dict[str, Any]] = []
        try:
            # Not ``splitlines``: it also splits at characters JSON leaves as they are.
            lines = data.decode("utf-8").split("\n")
            for number, line in enumerate(lines, start=1):
                if not line.strip():
                    continue
                entry = json.loads(line)
                if not isinstance(entry, dict):
                    raise ValueError(f"line {number} is not an object")
                entries.append(entry)
        except (ValueError, RecursionError) as error:
            raise ValidationError(f"{EVENTS_NAME} of {project_id!r} is damaged", problems=[str(error)]) from None
        return entries

    def entries(self, project_id: str) -> list[dict[str, Any] | None]:
        """The journal of a run line by line, with ``None`` for a line that cannot be read.

        What the module decides from the journal uses this: damage neither
        stops the decision nor counts as something the run did.
        """
        lines = (_read_bytes(self._require(project_id) / EVENTS_NAME) or b"").split(b"\n")
        return [runindex.entry_of(line) for line in lines if line.strip()]

    def read_only_journal(self, project_id: str) -> bytes:
        """The bytes of the journal of a run; empty when it has none. Nothing is created or changed."""
        return _read_bytes(self.project_dir(project_id) / EVENTS_NAME) or b""

    def read_only_run(self, project_id: str) -> dict[str, Any]:
        """Every record of one run, read without the lock: nothing is created or changed.

        The state and the journal by their name, and the names of the stored
        review reports and verification records (``records``), by their path
        below the run's directory: the report counts those, so their content
        is not read. A writer may store
        a change while they are read: it writes the state first and the
        journal last, all inside the lock of the store. So the snapshot is
        ``consistent`` only when no lock was held before or after the read
        and the state and the journal were the same before and after it (up
        to three tries). Looking at the lock does not take it. The generated
        views are left out: they are made from the state.
        """
        directory = self.project_dir(project_id)
        lock = self.root / LOCK_NAME
        consistent = False
        files: dict[str, bytes] = {}
        records: list[str] = []
        for _ in range(3):
            unlocked = not os.path.lexists(lock)
            before = _read_bytes(directory / STATE_NAME)
            if before is None:
                raise NoActiveRun(f"there is no stored run {project_id!r}")
            files = {STATE_NAME: before}
            journal = _read_bytes(directory / EVENTS_NAME)
            if journal is not None:
                files[EVENTS_NAME] = journal
            records = []
            for folder in RECORD_FOLDERS:
                top = directory / folder
                if not top.is_dir():
                    continue
                for place, _, names in os.walk(top):
                    records += [(Path(place) / name).relative_to(directory).as_posix()
                                for name in names if name.endswith(".json")]
            if (
                unlocked
                and _read_bytes(directory / STATE_NAME) == before
                and _read_bytes(directory / EVENTS_NAME) == journal
                and not os.path.lexists(lock)
            ):
                consistent = True
                break
        return {"files": files, "records": sorted(records), "source": {"store": "local"}, "consistent": consistent}

    # -- writing --------------------------------------------------------------

    def create(
        self, state: dict[str, Any], *, events: Iterable[dict[str, Any]] = (), plan_text: str | None = None
    ) -> dict[str, Any]:
        """Store a new run at revision 0 and make it the active one.

        :class:`StoreConflict` when the identifier was used before or another
        run is active: a second run never replaces the first. ``plan_text``
        is the text of the plan file the owner gave: its copy belongs to the
        records and is stored with them, on a service branch in the same commit.
        """
        fresh = validate_state(copy.deepcopy(state))
        if fresh["revision"] != 0:
            raise ValidationError("a new run starts at revision 0", problems=[f"revision: {fresh['revision']}"])
        project_id = fresh["project_id"]
        directory = self.project_dir(project_id)
        records = self._event_records(events)
        with self._locked() as now:
            index = self.read_index()
            if index["active"] is not None:
                raise StoreConflict(f"another run is active: {index['active']!r}")
            hidden = self.unlisted(index)
            if hidden and any(run.project_id != project_id for run in hidden):
                raise RunUnlisted(runindex.unlisted_text(hidden, branch=self.branch),
                                  detail={"runs": [run.project_id for run in hidden]})
            taken = os.path.lexists(directory)
            if project_id in index["archived"] or taken and not beginning.unfinished(directory):
                raise StoreConflict(f"the project identifier {project_id!r} is already used; choose another one")
            if taken:
                beginning.clear(self.root, directory, lambda: now)
            index = {
                "schema": INDEX_SCHEMA,
                "target": fresh["repo"]["target"],
                "active": project_id,
                "archived": index["archived"],
            }
            with self._beginning(directory, project_id):
                self._commit(fresh, {}, now, records, previous=None)
                if plan_text is not None:
                    self._put(directory / SOURCE_PLAN_NAME, plan_text)
                self._put(self.root / INDEX_NAME, dump_json(index))
            # The new run's own folder was written with its first change; the runs before it follow here.
            self._keep_history(now, index)
        for key in ("views", "views_before"):
            state[key] = fresh[key]
        return state

    @contextlib.contextmanager
    def _beginning(self, directory: Path, project_id: str) -> Iterator[None]:
        """The files of a new run are written inside: all of them, the index last, or the name stays free (D-185)."""
        beginning.begin(directory, project_id)
        try:
            yield
        except BaseException:
            if self._parse_index(_read_bytes(self.root / INDEX_NAME))["active"] != project_id:
                beginning.undo(directory)
            raise
        beginning.end(directory)

    def save(
        self,
        state: dict[str, Any],
        *,
        expected_revision: int,
        events: Iterable[dict[str, Any]] = (),
        closed: bool = False,
    ) -> dict[str, Any]:
        """Store ``state`` as the successor of revision ``expected_revision``.

        The stored revision is read again under the lock. When it is not the
        expected one, another writer was first: :class:`StoreConflict`, and
        no file is touched. On success ``state`` itself gets the new
        revision, time and view hashes and is returned; after a failure it
        is unchanged.

        A closed run goes no further: :class:`RunClosed`. Only the record of
        what was sent before it was closed is stored with ``closed``.
        """
        if not isinstance(state, dict):
            raise ValidationError("the state is not an object", problems=["expected an object"])
        if not _is_revision(expected_revision):
            raise ValidationError("the expected revision is a number from 0")
        project_id = state.get("project_id")
        if not is_project_id(project_id):
            raise ValidationError(f"not a project identifier: {project_id!r}")
        self._require(project_id)
        records = self._event_records(events)
        with self._locked() as now:
            stored = self.load(project_id)
            if not closed and self.is_closed(project_id):
                raise RunClosed(f"the run {project_id!r} was closed; nothing more is stored for it")
            if stored["revision"] != expected_revision:
                raise StoreConflict(
                    f"the stored state is at revision {stored['revision']}, not {expected_revision}",
                    detail={"stored": stored["revision"], "expected": expected_revision},
                )
            if not _is_revision(state.get("revision")) or state["revision"] != expected_revision:
                raise StoreConflict(
                    f"the state to save was not read at revision {expected_revision}",
                    detail={"given": state.get("revision"), "expected": expected_revision},
                )
            held, on_record = ((item["lease"] or {}).get("generation", 0) for item in (state, stored))
            if held < on_record:
                # A writer whose lease another manager took meanwhile, whatever revision it names.
                raise StoreConflict(
                    "another manager took the run since this state was read; nothing was saved",
                    detail={"generation": held, "stored_generation": on_record},
                )
            fresh = copy.deepcopy(state)
            fresh["revision"] = expected_revision + 1
            fresh["updated_at"] = now
            self._commit(fresh, stored["views"], now, records, previous=stored)
        for key in ("revision", "updated_at", "views", "views_before"):
            state[key] = fresh[key]
        return state

    def archive(self, project_id: str) -> None:
        """Close the active run: the index keeps its identifier as history."""
        if self.read_index()["active"] != project_id or not is_project_id(project_id):
            raise NoActiveRun(f"{project_id!r} is not the active run")
        with self._locked() as now:
            index = self.read_index()
            if index["active"] != project_id:
                raise NoActiveRun(f"{project_id!r} is not the active run")
            index["active"] = None
            if project_id not in index["archived"]:
                index["archived"].append(project_id)
            self._put(self.root / INDEX_NAME, dump_json(index))
            self._keep_history(now, index, project_id)

    @contextlib.contextmanager
    def _beside(
        self, project_id: str, held: leases.Fence | None, holding: bool = False
    ) -> Iterator[tuple[str, dict[str, Any] | None]]:
        """The one entrance of a write that is no save of the state: the lock, and ``held`` compared inside it.

        A session whose lease another one took, or that read an earlier
        revision, writes nothing (D-184). Without ``held`` the caller speaks
        for the owner, whom no lease stops. With ``holding`` the lease of
        ``held`` has to be in force as well, at a time read after the lock was
        taken: the wait for it counts (D-190). Yields the time and the state
        that was compared, if one was.
        """
        with self._locked() as now:
            stored = self.load(project_id) if held is not None else None
            if stored is not None and held is not None:
                leases.pass_fence(stored, held, self._clock() if holding else now, holding=holding)
            yield now, stored

    def append_closing(self, project_id: str, event: dict[str, Any]) -> None:
        """Journal the owner's order to close a run whose state cannot be used; the state is not read."""
        records = self._event_records([event])
        with self._locked() as now:
            path = self.project_dir(project_id) / EVENTS_NAME
            if path.parent.is_dir():
                self._append(project_id, records, now, runindex.top_revision(self._current(path)) or 0)

    def append_event(
        self, project_id: str, event: dict[str, Any], *, held: leases.Fence | None = None, holding: bool = False
    ) -> None:
        """Add one entry to the journal. Token-like text never reaches the file."""
        self._require(project_id)
        records = self._event_records([event])
        with self._beside(project_id, held, holding) as (now, stored):
            revision = (stored if stored is not None else self.load(project_id))["revision"]
            self._append(project_id, self._gap(project_id, revision) + records, now, revision)

    def write_source_plan(self, project_id: str, text: str, *, held: leases.Fence | None = None) -> Path:
        """Keep the copy of the supplied plan again, for a run whose copy is missing."""
        path = self._require(project_id) / SOURCE_PLAN_NAME
        with self._beside(project_id, held):
            self._put(path, text)
        return path

    def write_review(
        self,
        project_id: str,
        phase_id: str,
        head_sha: str,
        round: int,  # noqa: A002 - the name is part of the shared contract
        report: dict[str, Any],
        number: int | None = None,
        attempt: int | None = None,
        *,
        held: leases.Fence | None = None,
        by_state: bool = False,
    ) -> Path:
        """Keep a review report under ``reviews/<phase>/<head>/<round>.json``.

        ``number`` is the pass of a round that has more than one: its report
        is kept beside the other one as ``<round>-p<number>.json``. ``attempt``
        numbers the report of a Reviewer that took the place of one that could
        not judge the change: ``-t<attempt>`` before the suffix.

        A stored report is evidence: writing the same report again is
        accepted, a different one for the same round is a conflict. With
        ``by_state`` the report is the one the state holds, and the state is
        the record: a file that says something else was left by a state that
        no longer stands. It is kept aside, and the journal names it.
        """
        directory = self._require(project_id)
        problems: list[str] = []
        if not is_phase_id(phase_id):
            problems.append(f"phase_id: not a phase identifier: {phase_id!r}")
        if not isinstance(head_sha, str) or not _SHA.match(head_sha):
            problems.append("head_sha: expected a full commit SHA in lower case")
        if isinstance(round, bool) or not isinstance(round, int) or round < 1:
            problems.append("round: expected a number from 1")
        if number is not None and (isinstance(number, bool) or not isinstance(number, int) or number < 1):
            problems.append("number: expected a number from 1")
        if attempt is not None and (isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1):
            problems.append("attempt: expected a number from 1")
        if not isinstance(report, dict):
            problems.append("report: expected an object")
        else:
            # A report filed under another phase, head or round would be a false record.
            for key, expected in (
                ("phase_id", phase_id), ("head_sha", head_sha), ("round", round),
                *([("pass", number)] if number is not None else []),
            ):
                if key in report and report[key] != expected:
                    problems.append(f"report.{key}: {report[key]!r} does not match {expected!r}")
        if problems:
            raise ValidationError("the review report cannot be stored", problems=problems)
        text = _json_text(redacted(report), "the review report")
        path = directory / "reviews" / phase_id / head_sha / (
            f"{round}" + (f"-p{number}" if number is not None else "") + (f"-t{attempt}" if attempt else "") + ".json"
        )
        with self._beside(project_id, held) as (now, _):
            found = _read_bytes(path)
            if found is None:
                self._put(path, text)
            elif found != text.encode("utf-8") and by_state:
                number = 1
                while not self._put_new(path.with_name(f"{path.stem}.replaced-{compact(now)}-{number}.txt"), found):
                    number += 1
                kept = path.with_name(f"{path.stem}.replaced-{compact(now)}-{number}.txt")
                self._put(path, text)
                revision = self.load(project_id)["revision"]
                self._append(project_id, self._gap(project_id, revision) + [{
                    "event": "review_file_replaced", "phase": phase_id, "round": round,
                    "file": path.relative_to(directory).as_posix(), "copy": kept.relative_to(directory).as_posix(),
                }], now, revision)
            elif found != text.encode("utf-8"):
                raise StoreConflict(f"another report is already stored for round {round} of {phase_id}")
        return path

    def write_verification(
        self, project_id: str, phase_id: str, sha: str, record: dict[str, Any], *, held: leases.Fence | None = None
    ) -> Path:
        """Keep a verification record as ``verifications/<phase>/<sha>-<n>.json``.

        ``n`` counts up, so a repeated run for the same commit never replaces
        an earlier result.
        """
        directory = self._require(project_id)
        problems: list[str] = []
        if not is_phase_id(phase_id):
            problems.append(f"phase_id: not a phase identifier: {phase_id!r}")
        if not isinstance(sha, str) or not _SHA.match(sha):
            problems.append("sha: expected a full commit SHA in lower case")
        if not isinstance(record, dict):
            problems.append("record: expected an object")
        elif "sha" in record and record["sha"] != sha:
            problems.append(f"record.sha: {record['sha']!r} does not match {sha!r}")
        if problems:
            raise ValidationError("the verification record cannot be stored", problems=problems)
        text = _json_text(redacted(record), "the verification record")
        folder = directory / "verifications" / phase_id
        name = re.compile(rf"^{sha}-([1-9][0-9]*)\.json\Z")
        with self._beside(project_id, held):
            taken = [0]
            if folder.is_dir():
                for entry in os.listdir(folder):
                    match = name.match(entry)
                    if match:
                        taken.append(int(match.group(1)))
            path = folder / f"{sha}-{max(taken) + 1}.json"
            self._put(path, text)
        return path

    # -- one change set -------------------------------------------------------

    def _commit(
        self,
        fresh: dict[str, Any],
        known_views: dict[str, Any],
        now: str,
        records: list[dict[str, Any]],
        *,
        previous: dict[str, Any] | None,
    ) -> None:
        """Write the state, the views and the journal entries of one change.

        Everything that can fail on bad input happens before the first
        write. ``fresh["views"]`` receives the hashes of the new views.
        ``previous`` is the stored state this change replaces: what changed
        in its wait and in the action that is out is journalled with it.
        """
        fresh["views"], fresh["views_before"] = {}, {}  # the hashes are the store's to set, never the caller's
        validate_state(fresh)
        directory = self.project_dir(fresh["project_id"])
        texts = render.views(fresh)
        fresh["views"] = {name: sha256_text(texts[name]) for name in VIEW_NAMES}
        # A save that was cut off after the state left the views of the save before it. Their hashes are kept, so
        # that the next save knows them as the module's own.
        before = previous["views_before"] if previous is not None else {}
        on_disk = {name: _read_bytes(directory / name) for name in VIEW_NAMES}
        fresh["views_before"] = {
            name: digest for name, data in on_disk.items() if data is not None
            and (digest := sha256_bytes(data)) in (known_views.get(name), before.get(name))
        }
        validate_state(fresh)
        state_text = _json_text(fresh, "the state")

        gap = self._gap(fresh["project_id"], previous["revision"]) if previous is not None else []
        derived = gap + records + transitions(previous, fresh)
        # The entries are made once before the copies of edited views are written: an entry that cannot be
        # written stops the change here, with nothing written. The copies only add entries of fixed form.
        self._journal_bytes(fresh["project_id"], derived, now, fresh["revision"])
        preserved: list[dict[str, Any]] = []
        for name in VIEW_NAMES:
            found = on_disk[name]
            if found is None or name in fresh["views_before"]:
                continue
            # Not a view of the module: keep its text before it is replaced. It is an edit when the last save was
            # finished or what it found is on record; otherwise the file may be older than that save.
            edited = not gap or name in before
            kept = self._kept_already(directory, name, found) if gap else None
            kept = kept or self._keep_copy(directory, name, found, now)
            preserved.append({
                "event": "manual_edit_preserved" if edited else "view_preserved", "file": name, "copy": kept,
                "sha256": sha256_bytes(found),
            })

        if not derived and not preserved and previous is not None:
            derived = [{"event": "state_saved"}]  # every later revision leaves an entry: one without any was cut off
        # The journal entries are made before the first write, so a text they cannot hold stops the change
        # before the state is replaced.
        journal = self._journal_bytes(fresh["project_id"], preserved + derived, now, fresh["revision"])
        self._put(directory / STATE_NAME, state_text)
        self._stands(fresh["project_id"], fresh["revision"])
        for name in VIEW_NAMES:
            self._put(directory / name, texts[name])
        if journal is not None:
            self._add(journal[0], journal[1])
        if any(item.get("event") in history.MILESTONES for item in derived):
            # The folder of a closed run says so: which run is the active one is then read, not assumed.
            index = self._parse_index(self._current(self.root / INDEX_NAME) or None, self.branch)
            closed = fresh["project_id"] in index["archived"]
            self._keep_history(now, index if closed else None, fresh["project_id"])

    def _stands(self, project_id: str, revision: int) -> None:
        """The state of this change is written: from here on it counts, also when something after it fails."""
        self.recorded = LocalStore.landed = (project_id, revision)

    # -- the history of the runs ------------------------------------------------

    def _keep_history(self, now: str, index: dict[str, Any] | None, project_id: str | None = None) -> None:
        """Bring the folder of a run up to date, give earlier runs theirs, and drop the ones whose days are over.

        Called inside the lock, after the records were written. ``index`` is
        given when the list of runs changed: then runs without a folder get
        one (a run of an earlier version, or one whose export was cut off),
        and finished runs older than their days are removed. The history is
        made from the records and is never needed to go on, so nothing that
        goes wrong with it stops or undoes the change it belongs to: the
        next change of the kind makes it again.
        """
        try:
            area: history.Area = history.LocalArea(self.root)
            self._export(area, now, index, project_id, upload=None)
        except (OSError, GvidantoError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return

    def _export(
        self, area: history.Area, now: str, index: dict[str, Any] | None, project_id: str | None, *, upload: bool | None
    ) -> None:
        """One export into ``area``. With ``upload`` only runs whose owner let their history leave this checkout."""
        listed = index if index is not None else {"active": project_id, "archived": []}
        writer = project_id if project_id is not None else listed["active"]
        if writer is None:
            return
        # The days of the run that writes now hold for every finished run: the owner's latest word.
        days = int(self._history_of(writer)["retention_days"])
        folders = area.folders()
        wanted = [project_id] if project_id is not None else []
        if index is not None:
            wanted += [name for name in reversed(listed["archived"])
                       if name != project_id and self._lacks_export(area, folders, name)]
        made = 0
        passed_over: list[str] = []
        for name in wanted:
            if made >= history.CATCH_UP and name != project_id:
                break  # the others follow with the next change; a run that gets no folder does not count
            directory = self.project_dir(name)
            folder = None
            try:
                if upload and not self._may_upload(self._history_of(name)):
                    continue
                state, journal = self._current(directory / STATE_NAME), self._current(directory / EVENTS_NAME)
                status = "active" if name == listed["active"] else "archived"
                if status == "archived" and history.records_over(state, journal, now=now, days=days):
                    # Its days are over: it is not made again, and what an export that was cut off left goes.
                    for left in folders:
                        if left.partition("_")[2] == name:
                            history.discard(area, left)
                    continue
                folder, files, _ = history.files_of(
                    state, journal, status=status, now=now, places=history.local_places(self.root.parent))
                history.apply(area, folder, files, now=now)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, GvidantoError):
                # A run whose records cannot be read, or whose folder cannot be written, gets none; the others do.
                if area.atomic and folder is not None:
                    raise  # half of an export never goes into a commit
                if folder is not None:
                    passed_over.append(folder)
                continue
            made += 1
        changed = made > 0 or bool(passed_over)
        if index is not None:
            changed = bool(history.expire(area, now=now, days=days, active=index["active"])) or changed
        if changed or folders:
            history.write_index(area, now=now, days=days, passed_over=passed_over)

    def _lacks_export(self, area: history.Area, folders: list[str], project_id: str) -> bool:
        """Whether a closed run has no folder, one that was cut off, or one from before it was closed.

        A folder whose report somebody edited is theirs: it is left as it is.
        """
        for folder in folders:
            if folder.partition("_")[2] == project_id:
                data = area.read(f"{history.FOLDER}/{folder}/{history.REPORT}")
                value = history.read_report(data)
                return data is None or value is not None and value.get("status") != "archived"
        return True

    def _may_upload(self, decided: dict[str, Any]) -> bool:
        """Whether the history of a run may leave this checkout. A local store has nowhere to send one."""
        return False

    def _history_of(self, project_id: str) -> dict[str, Any]:
        """What the owner decided about the history of a run, from its stored state."""
        data = self._current(self.project_dir(project_id) / STATE_NAME)
        return dict(upgrade(json.loads(data.decode("utf-8")))["history"])

    @staticmethod
    def _kept_already(directory: Path, name: str, data: bytes) -> str | None:
        """The copy of an edited view the save that was cut off made already, if it did."""
        stem, _, suffix = name.rpartition(".")
        return next((path.name for path in sorted(directory.glob(f"{stem}.manual-*.{suffix}"))
                     if path.is_file() and _read_bytes(path) == data), None)

    def _keep_copy(self, directory: Path, name: str, data: bytes, now: str) -> str:
        stem, _, suffix = name.rpartition(".")
        base = f"{stem}.manual-{compact(now)}"
        number = 1
        while True:
            candidate = f"{base}.{suffix}" if number == 1 else f"{base}-{number}.{suffix}"
            if self._put_new(directory / candidate, data):
                return candidate
            number += 1

    # -- journal --------------------------------------------------------------

    def _gap(self, project_id: str, revision: int) -> list[dict[str, Any]]:
        """``journal_gap`` when the stored ``revision`` has no entry: its writer ended after the state was written.

        The state is written first, so what the journal lacks was saved.
        The entry says between which revisions the entries are missing. What
        they said is not made up from the state.
        """
        current = self._current(self.project_dir(project_id) / EVENTS_NAME)
        last = _last_revision(current)
        if last is None and _has_entry(current):
            return []  # entries of a version that did not name the revision, nor perhaps a number
        after = last if last is not None else 0  # a run whose creation was cut off is not the active one
        if after >= revision:
            return []
        return [{"event": "journal_gap", "after": after, "up_to": revision, "saves": revision - after}]

    @staticmethod
    def _event_records(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """Redacted copies of ``events``, checked before anything is written."""
        records: list[dict[str, Any]] = []
        for event in events:
            if not isinstance(event, dict) or not all(isinstance(key, str) for key in event):
                raise ValidationError("an event is an object with text keys")
            reserved = [key for key in EVENT_KEYS if key in event]
            if reserved:
                raise ValidationError("an event carries keys only the store sets", problems=reserved)
            record = redacted(event)
            if "at" in record and not is_time(record["at"]):
                raise ValidationError("an event carries a UTC time in 'at'", problems=[f"at: {record['at']!r}"])
            _json_text(record, "an event")
            records.append(record)
        return records

    def _current(self, path: Path) -> bytes:
        """What a file of the store holds now, inside the lock; empty when it does not exist."""
        return _read_bytes(path) or b""

    def _append(self, project_id: str, records: list[dict[str, Any]], now: str, revision: int) -> None:
        """Add ``records`` to the journal, each with its line number and the revision of the state.

        A last line without its line break was cut off by a writer that
        stopped: it is closed first, so that it cannot swallow the next
        entry, and it keeps its number. When lines were lost, the next number
        follows the number of the last numbered entry rather than the line
        count, so that the loss stays visible as a gap.
        """
        journal = self._journal_bytes(project_id, records, now, revision)
        if journal is not None:
            self._add(journal[0], journal[1])

    def _journal_bytes(
        self, project_id: str, records: list[dict[str, Any]], now: str, revision: int
    ) -> tuple[Path, bytes] | None:
        """The journal and the bytes :meth:`_append` adds to it; ``None`` when there is nothing to add.

        Writes nothing, so a record that cannot be written fails before any change.
        """
        if not records:
            return None
        path = self.project_dir(project_id) / EVENTS_NAME
        current = self._current(path)
        torn = bool(current) and not current.endswith(b"\n")
        last = _last_seq(current)
        if last + len(records) > MAX_SEQ:
            last = 0  # a number at the bound was not written by the store, and would leave no room
        seq = max(current.count(b"\n") + (1 if torn else 0), last)
        lines = ["\n"] if torn else []
        for record in records:
            entry = dict(record)
            entry.setdefault("at", now)
            seq += 1
            entry.update(v=EVENT_SCHEMA, seq=seq, revision=revision)
            lines.append(json.dumps(entry, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")
        return path, "".join(lines).encode("utf-8")

    # -- lock -----------------------------------------------------------------

    @classmethod
    @contextlib.contextmanager
    def guard(cls, root: Path, clock: Clock) -> Iterator[None]:
        """Hold the lock of the store in ``root`` to look at it, whichever store is kept there."""
        store = LocalStore(root, clock)
        token = store._acquire(clock())
        try:
            yield
        finally:
            store._release(token)

    @contextlib.contextmanager
    def _locked(self) -> Iterator[str]:
        """Hold the lock of the store; yields the time of this operation."""
        now = self._clock()
        self.root.mkdir(parents=True, exist_ok=True)
        token = self._acquire(now)
        try:
            self._check_place()
            yield now
        finally:
            self._release(token)

    def _check_place(self) -> None:
        """Refuse to write into a directory that became the copy of a service branch.

        Read under the lock: a session that chose the local store before
        another one copied a branch here would mix its run into that copy.
        """
        if os.path.lexists(self.root / BRANCH_MARKER_NAME):
            raise StoreConflict(
                "another session made this checkout the copy of a service branch; nothing was written. Run the "
                "command again, or use a separate clone to keep a task locally"
            )

    def _acquire(self, now: str) -> str:
        """Take the lock, waiting a moment for a writer that holds it: two short writes at once are no conflict."""
        until = time.monotonic() + self.lock_patience
        while True:
            try:
                return self._take_lock(now)
            except PermissionError as error:  # Windows: somebody reads or removes the file this moment
                if time.monotonic() >= until or not locks.in_the_way(self.root / LOCK_NAME, error):
                    raise
            except StoreConflict as busy:
                if time.monotonic() >= until or self._is_own_lock():
                    raise busy  # a lock of this very process is not given back while it waits
            time.sleep(0.02)

    def _is_own_lock(self) -> bool:
        fields = locks.fields_of(_read_bytes(self.root / LOCK_NAME))
        return fields.get("pid") == os.getpid() and locks.holder(fields) == locks.LIVE

    def _take_lock(self, now: str) -> str:
        path = self.root / LOCK_NAME
        token = secrets.token_hex(8)
        data = dump_json({
            **locks.stamp(), "created_at": now, "token": token, "stale_seconds": self.lock_stale_seconds,
        }).encode("utf-8")
        if _create_exclusive(path, data):
            return token
        seen = _read_bytes(path)
        if seen is None:  # released between the two calls
            if _create_exclusive(path, data):
                return token
            raise StoreConflict("another writer holds the lock of the store")
        ours = locks.adopt(path, seen)
        if ours is not None:
            return ours  # given back before, by this process, and something kept the file from being removed
        if not self._is_stale(path, seen, now):
            fields = locks.fields_of(seen)
            since = fields.get("created_at")
            raise StoreConflict(
                "another writer holds the lock of the store; read the state again and retry. It was taken by "
                + locks.describe(fields),
                detail={"since": since if is_time(since) else None, "holder": locks.holder(fields)},
            )
        # Only one writer at a time may remove a stale lock, and only the one
        # it examined; otherwise two of them could each remove the other's.
        guard = self.root / LOCK_GUARD_NAME
        if not _create_exclusive(guard, data):
            abandoned = _read_bytes(guard)
            if abandoned is not None and self._is_stale(guard, abandoned, now):
                locks.remove_if(guard, abandoned)
            raise StoreConflict("another writer is replacing a stale lock; retry")
        try:
            # Another writer may have replaced the stale lock before this one had the guard. Its lock is never
            # renamed, not even for a moment: a third writer would find the name free.
            if _read_bytes(path) not in (None, seen):
                raise StoreConflict("another writer took the lock of the store first")
            if not locks.remove_if(path, seen) and _read_bytes(path) is not None:
                if _read_bytes(path) == seen:
                    raise StoreConflict(
                        f"the lock an ended command left ({LOCK_NAME}) cannot be removed: another program has the file open "
                        "or it is protected. Nothing was written; close that program and run the command again"
                    )
                raise StoreConflict("another writer took the lock of the store first")
            if not _create_exclusive(path, data):
                raise StoreConflict("another writer took the lock of the store first")
        finally:
            locks.release(guard, token)
        return token

    def _is_stale(self, path: Path, data: bytes, now: str) -> bool:
        """Whether the writer of the lock is gone: proven, or by the age of a lock nobody here can judge."""
        fields = locks.fields_of(data)
        created = fields.get("created_at")
        # A local writer can arrive while the first branch copy is still fetching,
        # before any marker exists. Only the holder knows how long it needs.
        timeout = fields.get("stale_seconds")
        if timeout not in (LOCK_STALE_SECONDS, BRANCH_LOCK_STALE_SECONDS):
            timeout = self.lock_stale_seconds  # old or incomplete lock
        if is_time(created):
            return locks.left_behind(fields, seconds_between(created, now), timeout)
        # No readable time inside: a writer died while creating the file.
        try:
            return locks.left_behind(fields, time.time() - path.stat().st_mtime, timeout)
        except OSError:
            return False

    def _release(self, token: str) -> None:
        """Give the lock back. What was stored under it stands, so a file that cannot be removed is no error (D-188)."""
        locks.release(self.root / LOCK_NAME, token)
