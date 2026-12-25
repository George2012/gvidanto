"""The report of a run: what finished, what the checks and reviews found, and what took time or the owner.

Reads only. The numbers come from the records the store keeps: the state
(``state.json``) and the journal (``events.jsonl``), read as one snapshot,
and the names of the stored review and verification records, which are
counted, not read. A local store reads the state before and after the
rest, and a service-branch store reads every file from one commit. Making
a report takes no lease and changes no state, right or commit, and uploads
nothing. As for ``status``, Git may ask the origin which branches it has
when the store is looked for, and a service branch is read through Git:
Git may fetch from the origin and update ``FETCH_HEAD`` and the
remote-tracking branch. No model is asked.

What is not recorded is reported as unknown, never guessed: a journal from
before the store numbered its entries (``seq``) cannot show gaps, and one
without ``wait_changed`` entries cannot divide its time into waits. Every
text the records hold is data; the report shows identifiers, numbers and
fixed codes, and the shareable summary (:func:`share`) shows only counts,
fixed codes, the version, the class of the environment and duration
buckets. A run on a service branch is read through Git from one commit of
the branch, as ``status`` reads it.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any, Iterable

from gvidanto.clock import is_time, seconds_between
from gvidanto.state import MAX_SEQ, upgrade, validate_state

REPORT_SCHEMA = 1
SHARE_SCHEMA = 1
#: The most runs one report compares.
MAX_RUNS = 10
REPORT_COMMAND = "/gvidanto:report"

#: How a run is classified. A plan-only run that was never ordered implements nothing.
CLASSES = ("live", "simulation", "local", "plan_only")
#: How a run ended or where it stands; ``unknown`` when its records cannot be read.
OUTCOMES = (
    "successful",
    "externally_merged",
    "unverified",
    "stopped",
    "blocked",
    "needs_owner",
    "waiting",
    "paused",
    "limited",
    "in_progress",
    "planned",
    "abandoned",
    "unknown",
)
#: The wait states of the engine, and ``no_wait`` while no wait is recorded: the run works, or
#: nobody runs it (between sessions). That time is not agent working time.
WAIT_REASONS = (
    "no_wait",
    "NEEDS_OWNER",
    "WAIT_PERMISSION",
    "WAIT_CHECKS",
    "WAIT_EXTERNAL_REVIEW",
    "WAIT_LIMIT",
    "PAUSED",
    "BLOCKED",
)
#: Duration buckets of the shareable summary, by their upper bound in seconds.
BUCKETS = (
    (60, "under 1 min"),
    (600, "1-10 min"),
    (3600, "10-60 min"),
    (6 * 3600, "1-6 h"),
    (24 * 3600, "6-24 h"),
    (7 * 24 * 3600, "1-7 d"),
)
LONGEST_BUCKET = "over 7 d"

#: Observations the report can make; each needs the data it names.
OBSERVATIONS = {
    "review_caught_after_checks": "Independent review requested changes on {n} commit(s) whose checks had "
    "passed.",
    "repeat_findings": "{n} finding(s) came back after a fix.",
    "unplanned_interventions": "The owner stepped in {n} time(s) after the intake.",
    "open_writes": "{n} write(s) to GitHub have no confirmed result: the run looks them up before anything is "
    "sent again.",
    "duplicate_merges": "{n} pull request(s) show more than one merge record.",
    "journal_partial": "The journal is incomplete or damaged; the counts and times that need it may be wrong.",
    "journal_unnumbered": "The journal predates numbered entries: gaps and duplicates cannot be detected.",
    "journal_partly_numbered": "Part of the journal has no numbered entries: duplicates are detected only "
    "among numbered ones, and the agent actions issued are not counted.",
    "waits_unrecorded": "The journal records no wait changes: the time cannot be divided into waits.",
    "snapshot_moving": "The run was being written while it was read, or a writer left its lock behind; run the "
    "report again.",
}

#: Every journal entry the module writes. A name outside this list is shown as ``other``: the
#: journal is data, and a name somebody wrote into it is never repeated.
EVENT_NAMES = frozenset({
    "action_issued", "action_reissued", "action_resolved", "analysis_recorded", "analysis_requested",
    "answers_recorded", "archived", "block_rechecked", "blocked", "continued", "diagnostic_method_assigned",
    "dispute_decided", "dispute_opened", "dispute_retried", "execution_ordered", "failure_recorded",
    "fix_round_granted", "gate_checked", "implemented", "implementer_blocked", "language_changed",
    "lease_released", "lease_taken", "limit_cleared", "limit_recorded", "manual_edit_preserved",
    "merge_found", "merge_not_sent", "merged", "owner_answered", "pause_requested", "phase_done",
    "phase_prepared", "plan_recorded", "plan_shown", "post_merge_checked", "pr_opened", "pr_updated",
    "questions_asked", "result_refused", "result_repaired", "resumed", "review_recorded",
    "review_requested_again", "run_started", "survey_recorded", "target_read", "verified",
    "wait_changed",
    "work_not_restored", "work_restored", "write_intended",
})
#: The results of the agreed checks (``gvidanto.verify``): ``ABSENT`` when no check was agreed.
CHECK_STATUSES = ("PASS", "FAIL", "ABSENT")
VERDICTS = ("PASS", "CHANGES_REQUESTED", "BLOCKED")

_SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
_PROJECT = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}\Z")
_PHASE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}\Z")
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}\Z")


# -- reading the records -------------------------------------------------------------


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _text(value: Any, pattern: re.Pattern[str]) -> str | None:
    """``value`` when it is an identifier of the expected form; anything else is not shown."""
    return value if isinstance(value, str) and pattern.match(value) else None


def _short(sha: Any) -> str | None:
    return sha[:12] if isinstance(sha, str) and _SHA.match(sha) else None


def _key(value: Any) -> str | int | None:
    """``value`` when it can stand for something in a set (a string or a whole number); else ``None``."""
    return value if isinstance(value, str) or _int(value) is not None else None


def _dicts(value: Any) -> list[dict[str, Any]]:
    """The mappings in a list; a value of any other type holds none."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def journal(data: bytes | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The entries of a journal and what is known about its completeness.

    Damaged lines are counted and skipped, never repaired. A last line
    without its line break was cut off. An entry whose number (``seq``) was
    seen before is a duplicate and counted once; entries without numbers are
    all kept, as two alike may both have happened. An empty line keeps its
    number, as a damaged one does.
    """
    coverage: dict[str, Any] = {
        "present": data is not None,
        "entries": 0,
        "numbered": 0,
        "invalid_lines": [],
        "torn_tail": False,
        "duplicates": 0,
        "gaps": 0,
        "out_of_order": 0,
        "last_revision": None,
        "from_start": False,
    }
    entries: list[dict[str, Any]] = []
    if not data:
        return entries, coverage
    text = data.decode("utf-8", "replace")
    lines = text.split("\n")
    torn = not text.endswith("\n")
    seen_seq: set[int] = set()
    numbers: list[int] = []
    line_of: dict[int, int] = {}
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):  # a line nested too deep is damage too
            entry = None
        if not isinstance(entry, dict) or not isinstance(entry.get("event"), str):
            if torn and number == len(lines):
                coverage["torn_tail"] = True
            else:
                coverage["invalid_lines"].append(number)
            continue
        seq = _int(entry.get("seq"))
        if seq is not None and not 1 <= seq <= MAX_SEQ:
            # The store numbers entries from 1 and never beyond MAX_SEQ: any other number is damage.
            coverage["invalid_lines"].append(number)
            continue
        # Only a number shows that an entry is repeated: two unnumbered entries alike may both have happened.
        if seq is not None and seq in seen_seq:
            coverage["duplicates"] += 1
            continue
        if seq is not None:
            seen_seq.add(seq)
            numbers.append(seq)
            line_of[seq] = number
        entries.append(entry)
    coverage["entries"] = len(entries)
    coverage["numbered"] = len(numbers)
    # Numbered from its first line and in every entry: only such a journal holds every change of the store.
    coverage["from_start"] = bool(numbers) and min(numbers) == 1 and len(numbers) == len(entries)
    if numbers:
        # The store numbers an entry by the lines before it, so every line of the file holds one number:
        # damaged, empty, repeated and unnumbered lines too. The entry with the highest number therefore
        # stands on that line unless lines before it were lost; the difference is the gaps. Counted, never
        # walked: a number somebody wrote very high gives many gaps, not a long loop.
        high = max(numbers)
        coverage["gaps"] = max(0, high - line_of[high])
    # A journal that lost or damaged entries no longer holds every change: its waits and actions are not
    # measured from the start, as an older journal's are not.
    if coverage["gaps"] or coverage["invalid_lines"] or coverage["torn_tail"]:
        coverage["from_start"] = False
    previous = None
    for entry in entries:
        at = entry.get("at")
        if not is_time(at):
            continue
        if previous is not None and seconds_between(previous, at) < 0:
            coverage["out_of_order"] += 1
        previous = at
    revisions = [value for value in (_int(entry.get("revision")) for entry in entries) if value is not None]
    coverage["last_revision"] = max(revisions) if revisions else None
    return entries, coverage


def _fields(coverage: dict[str, Any]) -> str:
    if not coverage["entries"] or not coverage["numbered"]:
        return "none"
    return "full" if coverage["numbered"] == coverage["entries"] else "partial"


def _partial(coverage: dict[str, Any]) -> bool:
    return bool(
        not coverage["present"]
        or coverage["invalid_lines"]
        or coverage["torn_tail"]
        or coverage["duplicates"]
        or coverage["gaps"]
    )


# -- one run -------------------------------------------------------------------------


def _class(state: dict[str, Any]) -> str:
    if state["request"].get("plan_only") and state["prep"] not in ("EXEC", "DONE"):
        return "plan_only"
    return {"rest": "live", "sim": "simulation"}.get(state["repo"]["backend"], "local")


def _events_of(entries: Iterable[dict[str, Any]], *names: str) -> list[dict[str, Any]]:
    return [entry for entry in entries if entry.get("event") in names]


def _owner_answers(state: dict[str, Any], entries: list[dict[str, Any]]) -> dict[Any, set[Any]]:
    """The owner's answers by phase, from the state and from the journal together (review of the rebased
    P5A, F1): the state keeps every answer with its phase and number, so a lost or damaged journal line does
    not hide one. An entry without a number counts once on its own. Where the state holds a number, its
    phase is the one counted."""
    found: dict[Any, set[Any]] = {}
    kept = _dicts(state.get("answers"))
    phase_of = {number: _key(item.get("phase")) for item in kept if (number := _int(item.get("n"))) is not None}
    for source, items in (("state", kept), ("journal", _events_of(entries, "owner_answered"))):
        for index, item in enumerate(items):
            number = _int(item.get("n"))
            phase = phase_of.get(number, _key(item.get("phase"))) if number is not None else _key(item.get("phase"))
            found.setdefault(phase, set()).add(("n", number) if number is not None else (source, index))
    return found


def _phase(phase_id: str, record: dict[str, Any] | None, entries: list[dict[str, Any]]) -> dict[str, Any]:
    """What one phase did, from its record in the state and its journal entries."""
    mine = [entry for entry in entries if entry.get("phase") == phase_id]
    last = mine[-1] if mine else None
    checkpoint = (
        {"event": last.get("event") if last.get("event") in EVENT_NAMES else "other",
         "at": last.get("at") if is_time(last.get("at")) else None,
         "seq": _int(last.get("seq"))}
        if last is not None else None
    )
    if record is None:
        return {
            "id": phase_id, "stage": "NOT_STARTED", "pr": None, "head": None, "merge": None, "post_merge": None,
            "first_check": None, "checks": {"runs": 0, "failed": 0}, "reviews": [], "first_review_pass": None,
            "caught_after_checks": 0, "fix_rounds": 0, "fixes": 0, "repeat_findings": 0, "disputes": 0,
            "owner_answers": 0, "verified_merge": False, "checkpoint": checkpoint,
        }
    verifications = _dicts(record.get("verifications"))
    passed = {_key(item.get("sha")) for item in verifications if item.get("status") == "PASS"} - {None}
    reviews = []
    caught: set[str | int] = set()
    for item in _dicts(record.get("reviews")):
        verdict = item.get("verdict") if item.get("verdict") in VERDICTS else "OTHER"
        blocking = sum(1 for finding in _dicts(item.get("findings")) if finding.get("blocking"))
        reviews.append({"round": _int(item.get("round")), "head": _short(item.get("head_sha")), "verdict": verdict,
                        "blocking_findings": blocking})
        # A review that stopped the run (BLOCKED) asked for no fix: only requested changes are counted.
        head = _key(item.get("head_sha"))
        if verdict == "CHANGES_REQUESTED" and head is not None and head in passed:
            caught.add(head)
    # A finding's id (R1, R2...) is unique only within one review, so a fix is the commit and the id together.
    fixes = {
        (_key(commit.get("sha")), _key(fix.get("id")))
        for commit in _dicts(record.get("commits"))
        if commit.get("kind") == "fix"
        for fix in _dicts(commit.get("fixes"))
        if _key(fix.get("id")) is not None
    }
    loop = record.get("loop") if isinstance(record.get("loop"), dict) else {}
    # A finding repeats when the reviews found it on more than one commit, across the whole history of the
    # phase; the streaks the loop keeps start again with each failure, so they cannot show it.
    found_on: dict[str | int, set[str | int]] = {}
    for failure in _dicts(loop.get("failures")):
        sha = _key(failure.get("sha"))
        if failure.get("source") != "review" or sha is None:
            continue
        for error in _dicts(failure.get("errors")):
            fingerprint = _key(error.get("fingerprint"))
            if fingerprint is not None:
                found_on.setdefault(fingerprint, set()).add(sha)
    merge = record.get("merge") if isinstance(record.get("merge"), dict) else None
    post = record.get("post_merge") if isinstance(record.get("post_merge"), dict) else None
    merge_view = None
    if merge is not None:
        merge_view = {"sha": _short(merge.get("merge_sha")), "external": bool(merge.get("external")),
                      "method": merge.get("method") if merge.get("method") in ("merge", "squash", "rebase") else None}
    post_status = post.get("status") if post is not None and post.get("status") in CHECK_STATUSES else None
    verified = bool(
        record.get("stage") == "DONE"
        and merge is not None
        and not merge.get("external")
        and _SHA.match(str(merge.get("merge_sha")))
        and post_status == "PASS"
    )
    disputes = record.get("disputes") if isinstance(record.get("disputes"), dict) else {}
    first = verifications[0].get("status") if verifications else None
    return {
        "id": phase_id,
        "stage": record.get("stage") if isinstance(record.get("stage"), str) else "UNKNOWN",
        "pr": _int(record.get("pr")),
        "head": _short(record.get("head_sha")),
        "merge": merge_view,
        "post_merge": post_status,
        "first_check": first if first in CHECK_STATUSES else None,
        "checks": {"runs": len(verifications),
                   "failed": sum(1 for item in verifications if item.get("status") == "FAIL")},
        "reviews": reviews,
        "first_review_pass": (reviews[0]["verdict"] == "PASS") if reviews else None,
        "caught_after_checks": len(caught),
        "fix_rounds": _int(record.get("fix_rounds")) or 0,
        "fixes": len(fixes),
        "repeat_findings": sum(1 for shas in found_on.values() if len(shas) > 1),
        "disputes": _int(disputes.get("count")) or 0,
        "owner_answers": len(_events_of(mine, "owner_answered")),
        "verified_merge": verified,
        "checkpoint": checkpoint,
    }


def _outcome(state: dict[str, Any], phases: list[dict[str, Any]], status: str, run_class: str) -> str:
    wait = state["wait"]
    reason = wait["state"] if isinstance(wait, dict) else None
    if run_class == "plan_only":
        return "planned" if status == "active" else "abandoned"
    if reason == "DONE" or state["prep"] == "DONE":
        if any(phase["stage"] == "STOPPED" for phase in phases):
            return "stopped"
        if phases and all(phase["verified_merge"] for phase in phases):
            return "successful"
        if phases and all(phase["stage"] == "DONE" for phase in phases) and any(
            phase["merge"] and phase["merge"]["external"] for phase in phases
        ):
            return "externally_merged"
        return "unverified"
    if status == "archived":
        return "abandoned"
    return {
        "BLOCKED": "blocked",
        "NEEDS_OWNER": "needs_owner",
        "WAIT_PERMISSION": "needs_owner",
        "WAIT_CHECKS": "waiting",
        "WAIT_EXTERNAL_REVIEW": "waiting",
        "PAUSED": "paused",
        "WAIT_LIMIT": "limited",
    }.get(reason or "", "paused" if state["pause_requested"] else "in_progress")


def _time(
    state: dict[str, Any], entries: list[dict[str, Any]], *, final: bool, now: str, from_start: bool
) -> dict[str, Any]:
    """Elapsed time and the measured waits.

    A wait is the time from one ``wait_changed`` entry to the next; a wait
    that was resumed and came back is one interval each time. A journal
    numbered from its first entry starts with no wait at the creation of the
    run, as the store records every change after it; in an older journal the
    time before the first such entry, or with no times at all, is
    unclassified. An open run is measured to ``now``: records after it are
    left out. A run that was done ended when it was done: what was recorded
    later (the owner closed it, or a session looked at it) is no time of the
    run.
    """
    if not final:
        entries = [entry for entry in entries
                   if not is_time(entry.get("at")) or seconds_between(entry["at"], now) >= 0]
    else:
        done = [entry["at"] for entry in entries
                if entry.get("event") == "wait_changed" and entry.get("to") == "DONE" and is_time(entry.get("at"))]
        if done:
            entries = [entry for entry in entries
                       if not is_time(entry.get("at")) or seconds_between(entry["at"], done[-1]) >= 0]
    times = [entry["at"] for entry in entries if is_time(entry.get("at"))]
    started = state["created_at"] if is_time(state.get("created_at")) else (times[0] if times else None)
    ended = (times[-1] if times else None) if final else now
    elapsed = max(0.0, seconds_between(started, ended)) if started and ended else None
    changes = [entry for entry in entries if entry.get("event") == "wait_changed" and is_time(entry.get("at"))]
    waits: dict[str, float] = {}
    current = "no_wait" if from_start and started else None
    since = started if from_start and started else None
    measured_from = since if since is not None else (changes[0]["at"] if changes else None)
    for entry in changes:
        if "from" in entry and current is not None and ("no_wait" if entry["from"] is None else entry["from"]) != current:
            # Entries were lost in between (review of the rebased P5A, note 3): the time since the last
            # known change cannot be given to a wait, so it stays unclassified.
            current = None
        if current is not None and since is not None:
            waits[current] = waits.get(current, 0.0) + max(0.0, seconds_between(since, entry["at"]))
        target = entry.get("to")
        current = "no_wait" if target is None else (target if target in WAIT_REASONS else None)
        since = entry["at"]
        if target == "DONE":
            current = None
    if current is not None and since is not None and ended is not None:
        waits[current] = waits.get(current, 0.0) + max(0.0, seconds_between(since, ended))
    silence = 0.0
    for earlier, later in zip(times, times[1:]):
        silence = max(silence, seconds_between(earlier, later))
    unclassified = None
    if elapsed is not None:
        measured = sum(waits.values())
        unclassified = max(0.0, elapsed - measured)
    return {
        "started_at": started,
        "ended_at": ended,
        "open": not final,
        "elapsed_seconds": round(elapsed) if elapsed is not None else None,
        "measured_from": measured_from,
        "waits": {key: round(value) for key, value in sorted(waits.items(), key=lambda item: WAIT_REASONS.index(item[0]))},
        "unclassified_seconds": round(unclassified) if unclassified is not None else None,
        "open_wait": current if not final else None,
        "longest_silence_seconds": round(silence) if len(times) > 1 else None,
    }


def _recovery(state: dict[str, Any], entries: list[dict[str, Any]], *, from_start: bool) -> dict[str, Any]:
    """What recovery the records show. Issued actions are journalled only by a store that numbers its
    entries: in a journal that does not start numbered, their count is unknown (``None``)."""
    operations = [item for item in state["operations"] if isinstance(item, dict)]
    merged: dict[int, set[str]] = {}
    for entry in _events_of(entries, "merged"):
        pr = _int(entry.get("pr"))
        if pr is not None and isinstance(entry.get("merge_sha"), str):
            merged.setdefault(pr, set()).add(entry["merge_sha"])
    issued = {_key(entry.get("id")) for entry in _events_of(entries, "action_issued", "action_reissued")}
    return {
        "actions_issued": len({item for item in issued if isinstance(item, str)}) if from_start else None,
        "reissued": len(_events_of(entries, "action_reissued")),
        "results_refused": len(_events_of(entries, "result_refused")),
        "implementer_blocks": len(_events_of(entries, "implementer_blocked")),
        "restored": len(_events_of(entries, "work_restored")),
        "not_restored": len(_events_of(entries, "work_not_restored")),
        "write_retries": sum(max(0, (_int(item.get("attempts")) or 1) - 1) for item in operations),
        "open_writes": sum(1 for item in operations if item.get("status") == "intended"),
        "unknown_writes": sum(1 for item in operations if item.get("status") == "unknown"),
        "failed_writes": sum(1 for item in operations if item.get("status") == "failed"),
        "external_merges_found": len(_events_of(entries, "merge_found")),
        "pull_requests_merged": len(merged),
        "duplicate_merges": sum(1 for shas in merged.values() if len(shas) > 1),
    }


def _next(state: dict[str, Any], status: str) -> dict[str, Any] | None:
    if status != "active":
        return None
    from gvidanto import actions
    from gvidanto.engine import next_action

    pending = next_action(state)
    return {"action": pending.name, "actor": actions.spec_for(pending.name).actor,
            "phase": _text(pending.phase_id, _PHASE)}


def _block(state: dict[str, Any], status: str) -> dict[str, Any] | None:
    """The stop the run stands at now: its code is read from the stored wait, as the engine reads it."""
    wait = state["wait"]
    from gvidanto.engine import BLOCKS, is_stop

    if status != "active" or not is_stop(wait):
        return None
    observation = wait["observation"]
    matches = sorted((len(block.reason), code) for code, block in BLOCKS.items() if observation.startswith(block.reason))
    code = matches[-1][1] if matches else None
    known = BLOCKS[code] if code is not None else None
    return {
        "code": code,
        "wait": wait["state"],
        "since": wait.get("since") if is_time(wait.get("since")) else None,
        "next_actor": "owner",
        # The advice of a known stop is the module's own text; the stored observation may quote others.
        "next_step": known.recommendation if known is not None else None,
    }


def analyse(snapshot: dict[str, Any], *, now: str) -> dict[str, Any]:
    """The report of one run from its snapshot (:meth:`LocalStore.read_only_run`)."""
    project_id = snapshot.get("project_id")
    base = {
        "project_id": project_id if isinstance(project_id, str) and _PROJECT.match(project_id) else None,
        "status": snapshot.get("status"),
        "source": snapshot.get("source"),
        "consistent": bool(snapshot.get("consistent")),
    }
    files = snapshot.get("files") or {}
    try:
        raw = json.loads(files["state.json"].decode("utf-8"))
        # Failures of the review loop are recorded from schema 4 on; an older run has none to count.
        loops_recorded = isinstance(raw, dict) and _int(raw.get("schema")) is not None and raw["schema"] >= 4
        state = validate_state(upgrade(raw))
    except Exception as error:  # noqa: BLE001 - an unreadable run is reported, never guessed
        reason = snapshot.get("error", {}).get("code") if isinstance(snapshot.get("error"), dict) else None
        return {**base, "readable": False, "class": None, "outcome": "unknown",
                "reason": reason or type(error).__name__}
    try:
        return _analyse(base, state, files, now=now, loops_recorded=loops_recorded,
                        record_names=[name for name in snapshot.get("records") or [] if isinstance(name, str)])
    except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
        # A record of a type no check expected (a service branch can be written by others): unknown, not a crash.
        return {**base, "readable": False, "class": None, "outcome": "unknown", "reason": "malformed_records"}


def _analyse(
    base: dict[str, Any], state: dict[str, Any], files: dict[str, bytes], *, now: str, loops_recorded: bool = True,
    record_names: list[str] = (),
) -> dict[str, Any]:
    entries, coverage = journal(files.get("events.jsonl"))
    plan = state["plan"] if isinstance(state["plan"], dict) else {}
    order = [item.get("id") for item in plan.get("phases") or [] if isinstance(item, dict)]
    records = state["execution"]["phases"]
    order += [phase_id for phase_id in records if phase_id not in order]
    phases = [_phase(phase_id, records.get(phase_id), entries) for phase_id in order if isinstance(phase_id, str)]
    answers = _owner_answers(state, entries)
    for phase in phases:
        phase["owner_answers"] = len(answers.get(phase["id"], set()))
    if not loops_recorded:
        for phase in phases:
            phase["repeat_findings"] = None  # not recorded, so unknown
            phase["disputes"] = None
    status = base["status"] if base["status"] in ("active", "archived") else "archived"
    run_class = _class(state)
    outcome = _outcome(state, phases, status, run_class)
    final = outcome not in ("blocked", "needs_owner", "waiting", "paused", "limited", "in_progress", "planned")
    completed = [phase for phase in phases if phase["stage"] == "DONE"]
    reviewed = [phase for phase in phases if phase["reviews"]]
    owner_answers = len(set().union(*answers.values())) if answers else 0
    # A resume is written only after a pause: the two are one intervention.
    interventions = owner_answers + len(_events_of(entries, "pause_requested"))
    report = {
        **base,
        "readable": True,
        "class": run_class,
        "outcome": outcome,
        "revision": state["revision"],
        "updated_at": state["updated_at"],
        "phases": phases,
        "completion": {
            "planned": len(phases),
            "done": len(completed),
            "verified_merges": sum(1 for phase in phases if phase["verified_merge"]),
            "external_merges": sum(1 for phase in phases if phase["merge"] and phase["merge"]["external"]),
            "stopped": sum(1 for phase in phases if phase["stage"] == "STOPPED"),
            "open": sum(1 for phase in phases if phase["stage"] not in ("DONE", "STOPPED")),
        },
        "review": {
            "rounds": sum(len(phase["reviews"]) for phase in phases),
            "reviewed_commits": len({(phase["id"], item["head"]) for phase in phases for item in phase["reviews"]}),
            "first_review_pass": sum(1 for phase in reviewed if phase["first_review_pass"]),
            "phases_reviewed": len(reviewed),
            "caught_after_checks": sum(phase["caught_after_checks"] for phase in phases),
            "repeat_findings": sum(phase["repeat_findings"] for phase in phases) if loops_recorded else None,
            "fix_rounds": sum(phase["fix_rounds"] for phase in phases),
            "fixes": sum(phase["fixes"] for phase in phases),
            "disputes": sum(phase["disputes"] for phase in phases) if loops_recorded else None,
            "stored_reports": sum(1 for name in record_names if name.startswith("reviews/")),
            "stored_verifications": sum(1 for name in record_names if name.startswith("verifications/")),
        },
        "autonomy": {
            "expected_approvals": len(_events_of(entries, "answers_recorded", "execution_ordered")),
            "unplanned_interventions": interventions,
            "owner_answers": owner_answers,
            # A merge made outside the run may have been the owner's plan or the owner's rescue: the records
            # cannot tell, so such a phase is never counted as completed without the owner.
            "completed_without_rescue": sum(
                1 for phase in completed
                if not phase["owner_answers"] and not (phase["merge"] and phase["merge"]["external"])
            ),
            "completed": len(completed),
        },
        "time": _time(state, entries, final=final, now=now, from_start=coverage["from_start"]),
        "recovery": _recovery(state, entries, from_start=coverage["from_start"]),
        "journal": {**coverage, "fields": _fields(coverage)},
        "block": _block(state, status),
        "next": _next(state, status),
    }
    report["observations"] = _observations(report)
    return report


def _observations(report: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[tuple[str, int]] = []
    review, recovery, journal_view = report["review"], report["recovery"], report["journal"]
    if review["caught_after_checks"]:
        found.append(("review_caught_after_checks", review["caught_after_checks"]))
    if review["repeat_findings"]:
        found.append(("repeat_findings", review["repeat_findings"]))
    if report["autonomy"]["unplanned_interventions"]:
        found.append(("unplanned_interventions", report["autonomy"]["unplanned_interventions"]))
    if recovery["open_writes"] + recovery["unknown_writes"]:
        found.append(("open_writes", recovery["open_writes"] + recovery["unknown_writes"]))
    if recovery["duplicate_merges"]:
        found.append(("duplicate_merges", recovery["duplicate_merges"]))
    if _partial(journal_view):
        found.append(("journal_partial", 0))
    if journal_view["entries"] and journal_view["fields"] == "none":
        found.append(("journal_unnumbered", 0))
    elif journal_view["fields"] == "partial":
        found.append(("journal_partly_numbered", 0))
    if journal_view["entries"] and journal_view["fields"] != "full" and not report["time"]["waits"]:
        found.append(("waits_unrecorded", 0))
    if not report["consistent"]:
        found.append(("snapshot_moving", 0))
    return [{"code": code, "count": n, "text": OBSERVATIONS[code].format(n=n)} for code, n in found]


# -- several runs ----------------------------------------------------------------------


def build(snapshots: list[dict[str, Any]], *, now: str, version: str) -> dict[str, Any]:
    """The report of up to :data:`MAX_RUNS` runs, newest first."""
    runs = [analyse(snapshot, now=now) for snapshot in snapshots[:MAX_RUNS]]
    samples: dict[str, int] = {}
    for run in runs:
        key = run["class"] or "unreadable"
        samples[key] = samples.get(key, 0) + 1
    unfinished = sum(1 for run in runs if run["readable"] and run["time"]["open"])
    return {
        "schema": REPORT_SCHEMA,
        "gvidanto": version,
        "generated_at": now,
        "runs": runs,
        "sample": {"runs": len(runs), "by_class": dict(sorted(samples.items())), "unfinished": unfinished},
    }


# -- text --------------------------------------------------------------------------


def _duration(seconds: int | None) -> str:
    if seconds is None:
        return "unknown"
    minutes, rest = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days} d {hours} h"
    if hours:
        return f"{hours} h {minutes} min"
    if minutes:
        return f"{minutes} min {rest} s"
    return f"{rest} s"


def _ratio(part: int, whole: int) -> str:
    return f"{part}/{whole}" if whole else "none"


def _source(run: dict[str, Any]) -> str:
    source = run.get("source") or {}
    if source.get("store") == "branch":
        return f"service branch {source.get('branch')} at {_short(source.get('commit')) or '?'}"
    return "this checkout (.gvidanto)"


def _count(value: int | None) -> str:
    return "unknown" if value is None else str(value)


def render_run(run: dict[str, Any]) -> list[str]:
    title = run["project_id"] or "(unnamed run)"
    lines = [f"## Run {title} ({run['status']})", ""]
    if not run["readable"]:
        lines.append(f"The records of this run cannot be read ({run['reason']}); its outcome is unknown.")
        return lines
    completion, review, autonomy, recovery = run["completion"], run["review"], run["autonomy"], run["recovery"]
    timing = run["time"]
    lines += [
        f"- Class: {run['class']}. Outcome: {run['outcome']}.",
        f"- Read from {_source(run)}, state revision {run['revision']} of {run['updated_at']}"
        + ("." if run["consistent"] else "; the run changed while it was read."),
        f"- Phases: {completion['done']} of {completion['planned']} done, {completion['verified_merges']} merged by "
        f"the module and checked after the merge, {completion['external_merges']} merged outside, "
        f"{completion['stopped']} stopped, {completion['open']} open.",
        f"- Reviews: {review['rounds']} round(s) on {review['reviewed_commits']} commit(s); first review passed in "
        f"{_ratio(review['first_review_pass'], review['phases_reviewed'])} phases; {review['fix_rounds']} fix "
        f"round(s) with {review['fixes']} distinct fix(es); {review['caught_after_checks']} commit(s) with passing "
        f"checks where the review requested changes.",
        f"- Owner: {autonomy['expected_approvals']} expected approval(s) at intake or order, "
        f"{autonomy['unplanned_interventions']} unplanned intervention(s); completed without rescue: "
        f"{_ratio(autonomy['completed_without_rescue'], autonomy['completed'])}.",
        f"- Recovery: {_count(recovery['actions_issued'])} agent action(s) issued, {recovery['reissued']} reissued, "
        f"{recovery['results_refused']} result(s) of agents refused, {recovery['implementer_blocks']} report(s) of "
        f"an Implementer that the work cannot be done inside the phase, "
        f"{recovery['restored']} work tree(s) restored ({recovery['not_restored']} not), {recovery['write_retries']} "
        f"write retr(ies), {recovery['open_writes'] + recovery['unknown_writes']} write(s) without a confirmed "
        f"result, {recovery['pull_requests_merged']} pull request(s) merged, {recovery['duplicate_merges']} with "
        f"more than one merge record.",
        f"- Time: {_duration(timing['elapsed_seconds'])} elapsed"
        + (" so far" if timing["open"] else "")
        + ". Waits: "
        + (", ".join(f"{key} {_duration(value)}" for key, value in timing["waits"].items()) or "not recorded")
        + f"; unclassified {_duration(timing['unclassified_seconds'])}; longest time without a record "
        f"{_duration(timing['longest_silence_seconds'])}. None of this is agent working time.",
        "",
        "| Phase | Stage | PR | First check | Reviews | Fix rounds | Merge | After merge |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for phase in run["phases"]:
        verdicts = ", ".join(f"{item['verdict']} on {item['head'] or '?'}" for item in phase["reviews"]) or "-"
        merge = phase["merge"]
        merged = "-" if merge is None else f"{merge['sha'] or '?'}" + (" (outside)" if merge["external"] else "")
        lines.append(
            f"| {phase['id']} | {phase['stage']} | {phase['pr'] if phase['pr'] is not None else '-'} | "
            f"{phase['first_check'] or '-'} | {verdicts} | {phase['fix_rounds']} | {merged} | "
            f"{phase['post_merge'] or '-'} |"
        )
    if run["block"] is not None:
        block = run["block"]
        lines += ["", f"Stopped ({block['wait']}, code {block['code'] or 'unknown'}). Next: the owner."]
        if block["next_step"]:
            lines.append(block["next_step"])
    if run["next"] is not None and run["time"]["open"]:
        nxt = run["next"]
        lines += ["", f"Next action: {nxt['action']} ({nxt['actor']})."]
    journal_view = run["journal"]
    lines += [
        "",
        f"Journal: {journal_view['entries']} entries ({journal_view['fields']} numbering), "
        f"{len(journal_view['invalid_lines'])} damaged line(s), {journal_view['duplicates']} duplicate(s), "
        f"{journal_view['gaps']} gap(s)" + (", the last line cut off" if journal_view["torn_tail"] else "") + ".",
    ]
    if run["observations"]:
        lines += ["", "Observed:"] + [f"- {item['text']}" for item in run["observations"]]
    return lines


def render(report: dict[str, Any]) -> str:
    """The report as Markdown, for the owner."""
    runs = report["runs"]
    fetched = any(isinstance(run.get("source"), dict) and run["source"].get("store") == "branch" for run in runs)
    lines = ["# Gvidanto run report", "", f"Generated {report['generated_at']} by Gvidanto {report['gvidanto']}. "
             "Read only: no record was changed and nothing was uploaded. Git may ask the origin which branches "
             "it has, as status does" + ("; the service branch was read with a Git fetch." if fetched else ".")]
    if not runs:
        return "\n".join(lines + ["", "There is no Gvidanto run in this project yet."]) + "\n"
    if len(runs) > 1:
        sample = report["sample"]
        lines += [
            "",
            f"{sample['runs']} run(s): "
            + ", ".join(f"{count} {name}" for name, count in sample["by_class"].items())
            + f"; {sample['unfinished']} unfinished. Runs of different classes are not added together.",
            "",
            "| Run | Class | Outcome | Phases done | Review rounds | First review passed | Interventions | Elapsed |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for run in runs:
            if not run["readable"]:
                lines.append(f"| {run['project_id'] or '?'} | - | unknown | - | - | - | - | - |")
                continue
            lines.append(
                f"| {run['project_id']} | {run['class']} | {run['outcome']} | "
                f"{run['completion']['done']}/{run['completion']['planned']} | {run['review']['rounds']} | "
                f"{_ratio(run['review']['first_review_pass'], run['review']['phases_reviewed'])} | "
                f"{run['autonomy']['unplanned_interventions']} | {_duration(run['time']['elapsed_seconds'])} |"
            )
    for run in runs:
        lines += [""] + render_run(run)
    return "\n".join(lines) + "\n"


def summary_line(state: dict[str, Any]) -> str | None:
    """One line on the outcome of a finished run, from its state alone, with the command for details.

    ``None`` for a plan that waits for its order: nothing was meant to be carried out yet.
    """
    try:
        return _summary_line(state)
    except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
        return None  # the status of a run never fails because of its summary


def _summary_line(state: dict[str, Any]) -> str | None:
    if _class(state) == "plan_only":
        return None
    records = state["execution"]["phases"]
    plan = state["plan"] if isinstance(state["plan"], dict) else {}
    order = [item.get("id") for item in plan.get("phases") or [] if isinstance(item, dict)]
    phases = [_phase(phase_id, records.get(phase_id), []) for phase_id in order if isinstance(phase_id, str)]
    if not phases:
        return f"Outcome: no phase was carried out. Details: {REPORT_COMMAND}"
    verified = sum(1 for phase in phases if phase["verified_merge"])
    rounds = sum(len(phase["reviews"]) for phase in phases)
    outside = [phase for phase in phases if phase["merge"] and phase["merge"]["external"]]
    if not outside:
        return (
            f"Outcome: {verified} of {len(phases)} phases merged and checked after the merge, after {rounds} review "
            f"round(s). Details: {REPORT_COMMAND}"
        )
    # A merge outside the run is named, so that "0 of 1" is never read as "nothing was merged".
    checked = sum(1 for phase in outside if phase["stage"] == "DONE" and phase["post_merge"] == "PASS")
    parts = [f"{verified} of {len(phases)} phases merged by the module and checked after the merge"]
    if checked:
        parts.append(f"{checked} merged outside the run and checked after the merge")
    if len(outside) - checked:
        parts.append(f"{len(outside) - checked} merged outside the run without a passing check after the merge")
    return f"Outcome: {'; '.join(parts)}, after {rounds} review round(s). Details: {REPORT_COMMAND}"


# -- the shareable summary ---------------------------------------------------------------


def bucket(seconds: int | None) -> str | None:
    if seconds is None:
        return None
    for bound, name in BUCKETS:
        if seconds < bound:
            return name
    return LONGEST_BUCKET


def environment() -> dict[str, str]:
    """The class of this environment: the kind of system and the Python version, nothing more."""
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux" if sys.platform.startswith("linux")
                                                          else "other")
    return {"os": system, "python": f"{sys.version_info[0]}.{sys.version_info[1]}"}


def share(report: dict[str, Any], *, env: dict[str, str] | None = None) -> dict[str, Any]:
    """A summary that can be shared for troubleshooting: counts, fixed codes, version, buckets.

    Built from an allowlist: no identifier of a project, phase, commit,
    pull request, branch or person, no time, path, URL or text of any
    record. Nothing is sent: the owner decides whether to share it.
    """
    runs = []
    for run in report["runs"]:
        if not run["readable"]:
            runs.append({"readable": False, "outcome": "unknown"})
            continue
        block = run["block"]
        runs.append({
            "readable": True,
            "status": run["status"],
            "class": run["class"],
            "outcome": run["outcome"],
            "completion": dict(run["completion"]),
            "review": {key: run["review"][key] for key in (
                "rounds", "reviewed_commits", "first_review_pass", "phases_reviewed", "caught_after_checks",
                "repeat_findings", "fix_rounds", "fixes", "disputes")},
            "autonomy": {key: run["autonomy"][key] for key in (
                "expected_approvals", "unplanned_interventions", "completed_without_rescue", "completed")},
            "recovery": {key: value for key, value in run["recovery"].items()},
            "time": {"elapsed": bucket(run["time"]["elapsed_seconds"]), "open": run["time"]["open"],
                     "longest_silence": bucket(run["time"]["longest_silence_seconds"]),
                     "waits": {key: bucket(value) for key, value in run["time"]["waits"].items()}},
            "block": None if block is None else {"wait": block["wait"], "code": block["code"]},
            "journal": {"fields": run["journal"]["fields"], "damaged_lines": len(run["journal"]["invalid_lines"]),
                        "torn_tail": run["journal"]["torn_tail"], "duplicates": run["journal"]["duplicates"],
                        "gaps": run["journal"]["gaps"]},
            "observations": [item["code"] for item in run["observations"]],
        })
    summary = {"schema": SHARE_SCHEMA, "gvidanto": report["gvidanto"], "environment": env or environment(),
               "runs": runs}
    check_shareable(summary)
    return summary


_SHARE_WORDS = frozenset(
    {*CLASSES, *OUTCOMES, *WAIT_REASONS, *(name for _, name in BUCKETS), LONGEST_BUCKET, *OBSERVATIONS,
     "active", "archived", "full", "partial", "none", "windows", "macos", "linux", "other"}
)
_VERSION = re.compile(r"^[0-9]+(?:\.[0-9]+){1,2}(?:[a-z0-9.+-]*)\Z")


def check_shareable(value: Any, *, path: str = "summary") -> None:
    """Refuse any text in the summary that is not a fixed word, a block code, or a version.

    The summary is assembled from an allowlist; this check makes sure that
    stays true when the report grows.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not _CODE.match(key.lower()):
                raise ValueError(f"{path}: a key that is not a field name")
            check_shareable(item, path=f"{path}.{key}")
    elif isinstance(value, list):
        for item in value:
            check_shareable(item, path=path)
    elif isinstance(value, str):
        from gvidanto.engine import BLOCKS

        if value not in _SHARE_WORDS and value not in BLOCKS and not _VERSION.match(value):
            raise ValueError(f"{path}: text that is not a fixed word")
    elif value is not None and not isinstance(value, (bool, int)):
        raise ValueError(f"{path}: a value that is not a count")
