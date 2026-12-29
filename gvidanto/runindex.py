"""Whether the list of runs (``gvidanto.json``) and the records of the runs agree, and what to do when they do not.

Pure rules: the store reads the files and hands them over. The list names
one active run and the closed ones. It can be lost, or an older copy of it
can be put back; the records of a run lie beside it and are then the only
sign of that run. Nothing here guesses. A run is taken as closed when its
journal or its export says that its owner closed it, as open when its
records are whole and say no such thing, and otherwise as unknown. A new
list is made (``doctor --fix``) only when that leaves at most one open run
and none that is unknown.

A state that is older than its journal is the other half: somebody put an
earlier ``state.json`` back. Going on from it would take results a second
time that were taken already.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Mapping

from gvidanto.state import upgrade, validate_state

INDEX_FILE = ".gvidanto/gvidanto.json"
CLOSE_IT = "tell the session to close it, which runs `archive`"
_REVISION = re.compile(rb'"revision":\s*([0-9]{1,18})')


def index_advice(branch: str | None = None) -> str:
    """What to do about a list of runs that cannot be read."""
    if branch is not None:
        return (f"nothing was changed. The file is gvidanto.json on the service branch {branch}: put its last good "
                "version back with a commit there. Do not start another task before that")
    return (f"nothing was changed. The file is {INDEX_FILE}, the list of the runs of this checkout: the runs themselves "
            "are kept beside it. `doctor` names what is there, and `doctor --fix` moves the damaged file aside and "
            "makes the list again where the records prove it. Do not start another task before that")


def state_file(project_id: str) -> str:
    return f".gvidanto/projects/{project_id}/state.json"


def gone_text(project_id: str, branch: str | None = None) -> str:
    """The list names an active run, and nothing of its records is there."""
    place = f".gvidanto/projects/{project_id}"
    said = f"the list of runs names {project_id!r} as the active run, but its records in {place} are gone; nothing was changed. "
    if branch is not None:
        return said + (f"Put that directory back on the service branch {branch} from an earlier commit of the branch, "
                       "then resume")
    return said + (f"Put that directory back from a backup, then resume. Without one the run can only be closed "
                   f"({CLOSE_IT}), which makes this checkout free for another task; its branches and pull requests "
                   "stay as they are")


def state_advice(project_id: str) -> str:
    """What to do about a state that cannot be read."""
    return (f"nothing was changed. The file is {state_file(project_id)}. Keep a copy of it, and put back the newest "
            "backup of it if you have one: `doctor` names the last revision of the journal, and an older state is "
            "refused. On a service branch the commits of the branch hold every earlier version. Without a backup a "
            f"run kept in this checkout can only be closed ({CLOSE_IT}); its branches, pull requests and files "
            "stay, and nothing about them is known to the next task")


def top_revision(journal: bytes, above: int = -1) -> int | None:
    """The highest revision an entry of the journal names, when it is higher than ``above``; else ``None``.

    Only a whole entry of the store counts, not a number inside a text or a
    damaged line. The lines are read only when a higher number is there.
    """
    if not any(int(found) > above for found in _REVISION.findall(journal)):
        return None
    top = None
    for line in journal.split(b"\n"):
        entry = entry_of(line)
        value = entry.get("revision") if entry is not None else None
        if isinstance(value, int) and not isinstance(value, bool) and value > above and (top is None or value > top):
            top = value
    return top


def behind_text(project_id: str, stored: int, known: int) -> str:
    """What is wrong with a state that is older than its journal, and what to do."""
    return (
        f"{state_file(project_id)} is at revision {stored}, but the journal of the run records revision {known}: an "
        f"older copy of the state was put back. What was accepted from revision {stored + 1} to {known} is not in it, "
        "so going on would do and count it a second time. Nothing was changed. Put the state of revision "
        f"{known} or later back; where it is gone, the run can only be closed ({CLOSE_IT}), and its branches "
        "and pull requests stay as they are"
    )


def entry_of(line: bytes) -> dict[str, Any] | None:
    """The entry a line of a journal holds; ``None`` when it holds none."""
    try:
        entry = json.loads(line.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        return None
    return entry if isinstance(entry, dict) and isinstance(entry.get("event"), str) else None


def _cut_off(line: bytes) -> bool:
    """Whether a line is the beginning of an entry whose writer ended while it wrote."""
    text = line.decode("utf-8", "ignore")
    try:
        json.loads(text)
    except json.JSONDecodeError as error:
        rest = text.rstrip()[error.pos:]
        return text.startswith("{") and (
            not rest or error.msg.startswith("Unterminated string")
            or any(word.startswith(rest) for word in ("true", "false", "null"))
        )
    except (ValueError, RecursionError):
        return False
    return False


def damaged_lines(journal: bytes) -> tuple[list[int], bool]:
    """The numbers of the lines of a journal that are no entry, and whether the last line was cut off."""
    lines = journal.split(b"\n")
    bad = [number for number, line in enumerate(lines, start=1) if line.strip() and entry_of(line) is None]
    torn = bool(lines[-1].strip())
    return [number for number in bad if not (torn and number == len(lines))], torn


def damage_text(journal: bytes) -> str | None:
    """What of a journal cannot be read, for a person; ``None`` when all of it can."""
    bad, torn = damaged_lines(journal)
    parts = []
    if bad:
        parts.append(f"{len(bad)} line(s) cannot be read (" + ", ".join(str(number) for number in bad[:5])
                     + (", and more)" if len(bad) > 5 else ")"))
    if torn:
        parts.append("the last line was cut off")
    return " and ".join(parts) or None


def says_closed(journal: bytes) -> bool:
    """Whether the journal records that the owner closed the run."""
    return b'"archived"' in journal and any(
        (entry_of(line) or {}).get("event") == "archived" for line in journal.split(b"\n") if b'"archived"' in line
    )


@dataclass(frozen=True)
class Run:
    """What the records of one run say about it, whatever the list says."""

    project_id: str
    #: Whether its owner closed it; ``None`` when the records do not prove it either way.
    closed: bool | None
    #: Why its state cannot be used; ``None`` when it can.
    problem: str | None = None
    state: dict[str, Any] | None = None
    #: Whether the files are those of a run at all: a state or a journal entry that can be read.
    known: bool = True

    @property
    def text(self) -> str:
        """The run in a sentence: its name, where it stands and its open pull requests."""
        if not self.known:
            return f"{self.project_id!r} (a directory whose files are no records Gvidanto can read)"
        if self.state is None:
            return f"{self.project_id!r} (its state cannot be used: {self.problem})"
        numbers = [
            f"#{record['pr']}" for record in self.state["execution"]["phases"].values()
            if record["pr"] is not None and not (record["merge"] or {}).get("merge_sha")
        ] if self.state["prep"] != "DONE" else []
        said = f"revision {self.state['revision']}"
        said += ", finished" if self.state["prep"] == "DONE" else ""
        said += f", pull request {', '.join(numbers)} not merged by it" if numbers else ""
        if self.problem is not None:
            said += f"; {self.problem}"
        elif self.closed is None:
            said += "; its journal is damaged or missing, so it is not known whether you closed it"
        return f"{self.project_id!r} ({said})"


def judge(project_id: str, state_data: bytes | None, journal: bytes | None, *, exported_closed: bool = False) -> Run:
    """What the records of a run say about it."""
    lines = journal or b""
    closed: bool | None = exported_closed or says_closed(lines)
    problem, state = None, None
    try:
        state = validate_state(upgrade(json.loads((state_data or b"").decode("utf-8"))))
        if state["project_id"] != project_id:
            problem, state = "it belongs to another run", None
    except Exception as error:  # noqa: BLE001 - whatever a damaged file holds, it is a state that cannot be used
        problem = getattr(error, "message", None) or type(error).__name__
    if state is not None:
        known = top_revision(lines, state["revision"])
        if known is not None:
            problem = f"an older state was put back, the journal records revision {known}"
    if not closed:
        # The entry that closes a run is written before the list. A line that was cut off belongs to a command that
        # got no further, so the run stayed open; any other damage may hide that entry.
        lost = any(not _cut_off(line) for line in lines.split(b"\n") if line.strip() and entry_of(line) is None)
        missing = not lines and (state is None or state["revision"] > 0)
        closed = None if lost or missing else False
    known = state is not None or any(entry_of(line) is not None for line in lines.split(b"\n"))
    return Run(project_id, closed, problem, state, known)


@dataclass(frozen=True)
class Look:
    """What a list of runs lacks. ``rebuilt`` is the list the records prove, or ``None`` with the reason in ``why``."""

    unlisted: tuple[Run, ...]
    rebuilt: dict[str, Any] | None
    why: str | None

    @property
    def open(self) -> tuple[Run, ...]:
        """Runs the list does not know and nobody is known to have closed."""
        return tuple(run for run in self.unlisted if run.closed is not True)


def look(index: Mapping[str, Any] | None, runs: Mapping[str, Run]) -> Look:
    """Compare a list of runs (``None``: it cannot be read) with the runs on disk."""
    base = dict(index) if index is not None else {"schema": 1, "target": None, "active": None, "archived": []}
    closed = list(base["archived"])
    listed = {*closed, *([base["active"]] if base["active"] is not None else [])}
    unlisted = tuple(runs[name] for name in sorted(runs) if name not in listed)
    active = base["active"]
    if active is not None and active not in runs:
        return Look(unlisted, None, f"the state of the active run {active!r} is missing")
    rest = [runs[name] for name in sorted(runs) if name not in closed]
    unknown = [run for run in rest if run.closed is None or (run.closed is False and run.problem is not None)]
    if unknown:
        return Look(unlisted, None, "whether a run is open cannot be proven: " + "; ".join(run.text for run in unknown))
    going = [run for run in rest if run.closed is False]
    if len(going) > 1:
        return Look(unlisted, None, "more than one run is open: " + "; ".join(run.text for run in going))
    ended = sorted((run for run in rest if run.closed), key=lambda run: (
        run.state["created_at"] if run.state is not None else "", run.project_id))
    closed += [run.project_id for run in ended]
    known = going or [run for run in ended[-1:] if base["target"] is None]
    target = known[0].state["repo"]["target"] if known and known[0].state is not None else base["target"]
    return Look(unlisted, {
        "schema": base["schema"], "target": target, "active": going[0].project_id if going else None, "archived": closed,
    }, None)


def unlisted_text(found: tuple[Run, ...], *, branch: str | None = None) -> str:
    """The refusal of a command that found runs the list does not know."""
    way = (
        f"The list lies on the service branch {branch}: put its last good version back with a commit there"
        if branch is not None else
        "`doctor --fix` makes the list again where the records prove which run is open, and says why where they do not; "
        "then /gvidanto:resume goes on, or the run is closed first"
    )
    return (
        f"the list of runs ({INDEX_FILE}) is missing, damaged or older than the runs: it names no active run, but "
        f"there is {'; '.join(run.text for run in found)}. Nothing was started, continued or changed, because a "
        f"second run would hide this one. {way}"
    )


__all__ = [
    "INDEX_FILE", "Look", "Run", "behind_text", "damage_text", "damaged_lines", "entry_of", "index_advice", "judge", "look",
    "says_closed", "state_advice", "state_file", "top_revision", "unlisted_text",
]
