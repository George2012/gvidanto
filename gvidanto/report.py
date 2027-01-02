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

The models, usage limits and recoveries of a run are counted from the same
records (``models`` of a run). A model is shown as the Manager or a hook
reported it, never as verified. How much of this the text shows is the
choice the run's own policy snapshot holds (brief, standard or detailed,
with or without the model lines and the waiting times); the JSON form
holds all of it either way, and the shareable summary only its counts and
fixed words: no model order, no list of a role, no alias.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import tzinfo
from typing import Any, Iterable

from gvidanto import models as model_rules
from gvidanto import routing, zones
from gvidanto.clock import is_time, parse_time, seconds_between
from gvidanto.risk import REASONS, RISKS
from gvidanto.state import MAX_SEQ, upgrade, validate_state
from gvidanto.textutil import redact, squeeze, visible

REPORT_SCHEMA = 1
SHARE_SCHEMA = 1
#: The most runs one report compares.
MAX_RUNS = 10
#: The most places a report names where saves have no entry; all of them are counted.
MAX_BETWEEN = 10
REPORT_COMMAND = "/gvidanto:report"

#: How a run is classified. A plan-only run that was never ordered implements nothing.
CLASSES = ("live", "simulation", "local", "plan_only")
#: How a run ended or where it stands; ``unknown`` when its records cannot be read. Five of them are easily
#: taken for each other and are kept apart: ``stopped`` (the owner ended a phase without a merge), ``paused``
#: (the owner asked for a pause), ``blocked`` (the run cannot go on until something is done or changes),
#: ``failed`` (what was merged does not pass on the target branch) and ``abandoned`` (closed unfinished).
OUTCOMES = (
    "successful",
    "externally_merged",
    "unverified",
    "stopped",
    "failed",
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
#: The outcomes of a run that is over: nothing of it goes on, and its final table can be made.
FINISHED = ("successful", "externally_merged", "unverified", "stopped")
#: The stops that say that merged work failed on the target branch.
FAILED_STOPS = ("post_merge_failed", "target_checks_failed", "successor_unclear")
#: Who can end a wait, as the state records it (``state.WAIT_ACTORS``), in words.
ACTOR_WORDS = {"owner": "the owner", "checks": "the checks of the repository", "reviewer": "a reviewer on GitHub",
               "service": "GitHub"}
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
    "journal_unrecorded": "{n} save(s) of the run left no entry in the journal: {between}. A command ended after it "
    "had stored the state, or the entries were lost. The state holds what was saved; what the entries said is not "
    "known and was not made up.",
    "state_behind": "The journal records revision {n}, later than the stored state: an older copy of the state was put "
    "back. What was accepted in between is missing from this report.",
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
    "branch_rebased", "branch_updated", "head_taken_over", "technical_retry", "update_conflict", "update_laid_out", "stop_restored", "update_started",
    "action_issued", "action_reissued", "action_resolved", "analysis_recorded", "analysis_requested",
    "answers_recorded", "archived", "block_rechecked", "blocked", "continued", "diagnostic_method_assigned",
    "dispute_decided", "dispute_opened", "dispute_retried", "execution_ordered", "experiment_recorded", "experiment_requested", "failure_recorded",
    "files_moved", "journal_gap", "state_saved", "review_file_replaced", "view_preserved",
    "fix_round_granted", "gate_checked", "implemented", "implementer_blocked", "language_changed",
    "interruption_recorded", "lease_released", "lease_taken", "limit_cleared", "limit_recorded",
    "limit_recovered", "manager_model", "manual_edit_preserved",
    "merge_found", "merge_not_sent", "merged", "model_skipped", "model_switched", "model_used", "model_given_up", "model_recovered", "model_wait_ended",
    "owner_answered", "pause_requested", "phase_done",
    "phase_prepared", "plan_changed", "plan_correction_ordered", "plan_gaps_accepted", "plan_recorded",
    "plan_reviewed", "plan_shown", "stages_decided", "policy_recorded", "post_merge_checked", "pr_opened",
    "pr_updated", "public_records_accepted", "questions_asked", "recorded_after_close", "recovery_exhausted",
    "result_accepted", "result_refused", "result_repaired", "resumed", "review_recorded", "review_requested_again",
    "review_routed", "reviewer_replaced", "right_renewed", "run_started", "skips_cleared", "survey_recorded",
    "target_read", "verified",
    "wait_changed", "reading_taken", "write_settled",
    "work_not_restored", "work_restored", "write_intended",
})
#: The results of the agreed checks (``gvidanto.verify``): ``ABSENT`` when no check was agreed.
CHECK_STATUSES = ("PASS", "FAIL", "ABSENT")
VERDICTS = ("PASS", "CHANGES_REQUESTED", "BLOCKED")

#: The closed vocabularies of the model and recovery records. A value outside them is not shown.
POLICY_MODES = (*model_rules.MODES, "none")  # ``none``: a run started before the model policy existed
RECOVERY_MODES = ("auto", "manual")
#: Where a recorded limit came from: the owner, a hook, or the module itself.
LIMIT_ORIGINS = (*model_rules.LIMIT_SOURCES, "derived")
SWITCH_REASONS = ("fallback", "returned")
#: How a recorded limit ended, as field names: a wake-up, the session itself (native continuation of
#: the host), or the owner's resume.
RECOVERY_PATHS = {"wake-up": "wake_up", "native": "native"}
RECOVERY_ENDS = ("wake_up", "native", "owner_resume", "result")
#: The kinds of interruption a hook may note (``gvidanto.recovery.INTERRUPTION_KINDS``).
INTERRUPTION_KINDS = (
    "rate_limit", "authentication_failed", "oauth_org_not_allowed", "account_on_hold", "billing_error",
    "invalid_request", "model_not_found", "server_error", "max_output_tokens", "cloud_credential_error", "unknown",
)
USED_MODELS = (*model_rules.ALIASES, model_rules.OTHER)
#: A model is never verified by the module: every record of one says who reported it.
MODEL_EVIDENCE = "reported"
#: The most model and recovery events one run lists; the counts cover every event.
MAX_MODEL_EVENTS = 200
#: The findings left open that one phase lists, and the longest text of each.
MAX_LEFT_OPEN = 50
LEFT_OPEN_TEXT = 200
_MODEL_EVENTS = ("model_switched", "model_skipped", "limit_recorded", "limit_recovered", "limit_cleared",
                 "model_wait_ended", "recovery_exhausted", "interruption_recorded")

_SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
_PROJECT = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}\Z")
_PHASE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}\Z")
_HOST = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?(?::[0-9]{1,5})?\Z")
_SLUG = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}/[A-Za-z0-9._-]{1,100}\Z")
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


def unrecorded(entries: list[dict[str, Any]], revision: int) -> dict[str, Any]:
    """The saves of a run without an entry in its journal: how many, and between which revisions.

    Every save leaves an entry with its revision, and the state is written
    before it. A revision no entry names was saved by a command that ended
    between the two, or its entries were lost. A ``journal_gap`` keeps such
    revisions named when an entry was added at the last of them later. Before the
    first revision a journal names nothing is said: earlier versions named
    none, and a run is active only when its creation was stored whole. ``saves`` is ``None`` when no entry names one.
    """
    noted = [(low, high) for item in _events_of(entries, "journal_gap")
             if (low := _int(item.get("after"))) is not None and (high := _int(item.get("up_to"))) is not None]
    named = {value for value in (_int(entry.get("revision")) for entry in entries)
             if value is not None and 0 <= value <= revision}
    if entries and not named:
        return {"saves": None, "between": []}
    named = {value for value in named if not any(low < value <= high for low, high in noted)}
    before = max(min([*named, *(low for low, _ in noted)], default=0), 0)
    between: list[list[int]] = []
    saves = 0
    for value in [*sorted(item for item in named if item > before), revision + 1]:
        if value - before > 1:
            saves += value - before - 1
            between.append([before, value - 1])
        before = value
    return {"saves": saves, "between": between[:MAX_BETWEEN]}


def unrecorded_text(found: dict[str, Any]) -> str:
    """Between which revisions the saves without an entry are."""
    parts = [f"after revision {low} up to {high}" for low, high in found["between"]]
    return ", ".join(parts) + (", and more" if len(parts) == MAX_BETWEEN else "")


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
        or coverage["unrecorded"]["saves"]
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
            "review_rounds": 0, "review_invocations": 0, "review_limit": None, "left_open": [], "left_open_total": 0,
            "commits": {"head": None, "reviewed": None, "merge": None, "target": None}, "check_counts": None, "agents": dict(_NO_AGENTS),
        }
    verifications = _dicts(record.get("verifications"))
    passed = {_key(item.get("sha")) for item in verifications if item.get("status") == "PASS"} - {None}
    reviews = []
    caught: set[str | int] = set()
    for item in _dicts(record.get("reviews")):
        verdict = item.get("verdict") if item.get("verdict") in VERDICTS else "OTHER"
        blocking = sum(1 for finding in _dicts(item.get("findings")) if finding.get("blocking"))
        reviews.append({"round": _int(item.get("round")), "head": _short(item.get("head_sha")), "verdict": verdict,
                        "blocking_findings": blocking, **_routed(item)})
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
        and post is not None
        and post.get("target_checks") != "not_confirmed"
    )
    disputes = record.get("disputes") if isinstance(record.get("disputes"), dict) else {}
    # A report that could not judge and was replaced is no part of a round.
    counted = [shown for shown, item in zip(reviews, _dicts(record.get("reviews"))) if item.get("replaced") is not True]
    numbers = list(dict.fromkeys(item["round"] for item in counted))
    rounds = [[item for item in counted if item["round"] == number] for number in numbers]
    first = verifications[0].get("status") if verifications else None
    last_check = next((item for item in reversed(verifications) if item.get("sha") == record.get("head_sha")), None)
    return {
        "id": phase_id,
        # The full identifiers, for the final report: the last head, the same when its review passed (every review
        # the round needed, on exactly this commit), the merge commit, and the commit of the target the check
        # after the merge ran on.
        "commits": {
            "head": _text(record.get("head_sha"), _SHA),
            "reviewed": _passed_head(record),
            "merge": _text(merge.get("merge_sha"), _SHA) if merge is not None else None,
            "target": _text(post.get("target_sha"), _SHA) if post is not None else None,
        },
        "check_counts": _tests(last_check),
        "agents": _agents(_agent_entries(phase_id, entries)),
        "stage": record.get("stage") if isinstance(record.get("stage"), str) else "UNKNOWN",
        "pr": _int(record.get("pr")),
        "head": _short(record.get("head_sha")),
        "merge": merge_view,
        "post_merge": post_status,
        "first_check": first if first in CHECK_STATUSES else None,
        "checks": {"runs": len(verifications),
                   "failed": sum(1 for item in verifications if item.get("status") == "FAIL")},
        "reviews": reviews,
        "first_review_pass": _first_pass(rounds[0]) if rounds else None,
        "review_rounds": sum(1 for items in rounds if len(items) >= (items[0]["passes"] or 1)),
        # Every agent that was started for a review costs, also when its result was refused or never came.
        "review_invocations": len(reviews) + sum(
            1 for entry in entries
            if entry.get("action") == "REVIEW" and (
                entry.get("event") == "result_refused" and entry.get("phase") == phase_id
                or entry.get("event") == "action_reissued" and str(entry.get("id")).startswith(f"{phase_id}-review-r")
            )
        ),
        "review_limit": None,
        "left_open": [],
        "left_open_total": 0,
        "caught_after_checks": len(caught),
        "fix_rounds": _int(record.get("fix_rounds")) or 0,
        "fixes": len(fixes),
        "repeat_findings": sum(1 for shas in found_on.values() if len(shas) > 1),
        "disputes": _int(disputes.get("count")) or 0,
        "owner_answers": len(_events_of(mine, "owner_answered")),
        "verified_merge": verified,
        "checkpoint": checkpoint,
    }


_NO_AGENTS = {"launches": 0, "relaunched": 0, "accepted": 0, "refused": 0}


def _passed_head(record: dict[str, Any]) -> str | None:
    """The head of the phase when the review of exactly that commit passed; ``None`` otherwise."""
    try:
        passed = routing.passing_review(record)
    except (TypeError, ValueError, KeyError, AttributeError, IndexError):
        return None  # a record of a form no review has
    head = _text(record.get("head_sha"), _SHA)
    return head if head is not None and passed is not None and passed.get("head_sha") == head else None


def _agent_entries(phase_id: str, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The entries about the agents of a phase. An entry of an earlier version names its action only."""
    own = re.compile(rf"{re.escape(phase_id)}-(?:implement|review|dispute|analysis)-")
    return [entry for entry in entries
            if entry.get("phase") == phase_id or "phase" not in entry and own.match(str(entry.get("id")))]


def _agents(entries: list[dict[str, Any]]) -> dict[str, int]:
    """How often an agent was asked for, and what came back (F30).

    An action that went out is one launch. It is launched again when no
    result came in time (``action_reissued``), and after a refused result:
    that is known once another result of the same action came, so a refusal
    nothing followed (the run stopped, or the new agent is still at work)
    counts for none. A result counts as accepted once, whatever was launched
    for it.
    """
    again = 0
    refused_last: set[str] = set()
    for entry in entries:
        name, key = entry.get("event"), str(entry.get("id"))
        if name == "action_reissued":
            again += 1
            refused_last.discard(key)
        elif name in ("result_refused", "result_accepted"):
            again += key in refused_last
            refused_last.discard(key)
            if name == "result_refused":
                refused_last.add(key)
    return {"launches": len(_events_of(entries, "action_issued")) + again, "relaunched": again,
            "accepted": len(_events_of(entries, "result_accepted")),
            "refused": len(_events_of(entries, "result_refused"))}


def _tests(verification: Any) -> dict[str, int] | None:
    """The checks that ran on a commit, with their tests as far as a check reported them; ``None`` without one."""
    if not isinstance(verification, dict):
        return None
    checks = _dicts(verification.get("checks"))
    found = {"checks": len(checks), "passed": 0, "failed": 0, "skipped": 0, "uncounted": 0}
    for check in checks:
        counts = check.get("counts")
        if not isinstance(counts, dict):
            found["uncounted"] += 1
            continue
        for key in ("passed", "failed", "skipped"):
            found[key] += max(0, _int(counts.get(key)) or 0)
    return found


def _first_pass(items: list[dict[str, Any]]) -> bool | None:
    """Whether the first round passed: only when every review of it did, and unknown while one is still out."""
    if any(item["verdict"] != "PASS" for item in items):
        return False
    return True if len(items) >= (items[0]["passes"] or 1) else None


def _routed(entry: dict[str, Any]) -> dict[str, Any]:
    """What a stored review says about how it was asked for; every value is of a closed vocabulary or ``None``."""
    plan = entry.get("routing") if isinstance(entry.get("routing"), dict) else {}
    used = entry.get("model") if isinstance(entry.get("model"), dict) else {}
    return {
        "pass": _int(entry.get("pass")), "passes": _int(plan.get("passes")), "risk": _word(plan.get("risk"), RISKS),
        "reasons": [item["code"] for item in _dicts(plan.get("reasons")) if _word(item.get("code"), REASONS)],
        "model_named": _word(used.get("named"), model_rules.ALIASES),
        "model_reported": _word(used.get("reported"), model_rules.ALIASES),
    }


def _left_open(state: dict[str, Any], record: dict[str, Any]) -> list[dict[str, Any]]:
    """The findings the last review left open on purpose. The impact is the Reviewer's text: data, shortened."""
    return [
        {
            "id": item["id"], "severity": item["severity"], "category": item["category"],
            "path": squeeze(redact(item["path"]))[:LEFT_OPEN_TEXT], "line": item["line"],
            "impact": squeeze(redact(item["impact"]))[:LEFT_OPEN_TEXT], "from_round": item.get("from_round"),
        }
        for item in routing.left_open(state, record)
    ]


def _outcome(state: dict[str, Any], phases: list[dict[str, Any]], status: str, run_class: str) -> str:
    wait = state["wait"]
    reason = wait["state"] if isinstance(wait, dict) else None
    if run_class == "plan_only":
        if status != "active":
            return "abandoned"
        standing = _standing(state)
        if state["prep"] == "ORDER" and standing == "in_progress":
            return "planned"
        return standing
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
    if any(phase["stage"] == "STOPPED" for phase in phases):
        return "stopped"  # the owner ended the phase; the run waits for nothing that could change it
    return "abandoned" if status == "archived" else _standing(state)


def _standing(state: dict[str, Any]) -> str:
    """Where a run that is not finished stands, from what it waits for."""
    wait = state["wait"]
    reason = wait["state"] if isinstance(wait, dict) else None
    if reason in ("BLOCKED", "NEEDS_OWNER") and _stop_code(wait) in FAILED_STOPS:
        return "failed"
    return {
        "BLOCKED": "blocked",
        "NEEDS_OWNER": "needs_owner",
        "WAIT_PERMISSION": "needs_owner",
        "WAIT_CHECKS": "waiting",
        "WAIT_EXTERNAL_REVIEW": "waiting",
        "PAUSED": "paused",
        "WAIT_LIMIT": "limited",
    }.get(reason or "", "paused" if state["pause_requested"] else "in_progress")


def _overlap(intervals: list[tuple[str, str, str]], started: str, ended: str) -> dict[str, int]:
    """The part of each wait that lies between two times."""
    found: dict[str, float] = {}
    for name, since, until in intervals:
        first = since if seconds_between(started, since) > 0 else started
        last = until if seconds_between(until, ended) > 0 else ended
        length = seconds_between(first, last)
        if length > 0:
            found[name] = found.get(name, 0.0) + length
    return {key: round(value) for key, value in sorted(found.items(), key=lambda item: WAIT_REASONS.index(item[0]))}


def _phase_time(
    phase_id: str, entries: list[dict[str, Any]], timing: dict[str, Any], intervals: list[tuple[str, str, str]]
) -> dict[str, Any] | None:
    """How long a phase took and what it waited for, from its preparation to its end or to the end of the report."""
    mine = [entry for entry in entries if entry.get("phase") == phase_id and is_time(entry.get("at"))]
    started = next((entry["at"] for entry in mine if entry.get("event") == "phase_prepared"), None)
    if started is None:
        return None
    done = next((entry["at"] for entry in mine if entry.get("event") == "phase_done"), None)
    ended = done or timing["ended_at"]
    if ended is None or seconds_between(started, ended) < 0:
        return None
    return {"started_at": started, "ended_at": done, "elapsed_seconds": round(seconds_between(started, ended)),
            "waits": _overlap(intervals, started, ended)}


def _time(
    state: dict[str, Any], entries: list[dict[str, Any]], *, final: bool, now: str, from_start: bool,
    intervals: list[tuple[str, str, str]] | None = None,
) -> dict[str, Any]:
    """Elapsed time and the measured waits. Each measured wait is added to ``intervals`` as (name, start, end).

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
    intervals = [] if intervals is None else intervals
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
            intervals.append((current, since, entry["at"]))
        target = entry.get("to")
        current = "no_wait" if target is None else (target if target in WAIT_REASONS else None)
        since = entry["at"]
        if target == "DONE":
            current = None
    if current is not None and since is not None and ended is not None:
        waits[current] = waits.get(current, 0.0) + max(0.0, seconds_between(since, ended))
        intervals.append((current, since, ended))
    silence = 0.0
    for earlier, later in zip(times, times[1:]):
        silence = max(silence, seconds_between(earlier, later))
    # The time since the last record of a run that is not finished is a silence as well, and it still goes on.
    ongoing = max(0.0, seconds_between(max(times), now)) if times and not final else None
    if ongoing is not None:
        silence = max(silence, ongoing)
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
        "longest_silence_seconds": round(silence) if len(times) > 1 or ongoing is not None else None,
        "ongoing_silence_seconds": round(ongoing) if ongoing is not None else None,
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


def _word(value: Any, words: Iterable[str]) -> str | None:
    """``value`` when it is one of the fixed ``words``; anything else is not shown."""
    return value if isinstance(value, str) and value in tuple(words) else None


def _display(state: dict[str, Any]) -> dict[str, Any]:
    """How the owner asked this run to be shown (``reports`` of its policy snapshot). A choice of display
    only: the records and the JSON form hold everything either way. A run without a policy, or with
    values nobody expected, is shown the standard way."""
    policy = state.get("policy")
    reports = policy.get("reports") if isinstance(policy, dict) and isinstance(policy.get("reports"), dict) else {}
    defaults = model_rules.REPORT_DEFAULTS
    return {
        "detail": _word(reports.get("detail"), model_rules.REPORT_DETAILS) or defaults["detail"],
        "model_switches": reports["model_switches"] if isinstance(reports.get("model_switches"), bool)
        else defaults["model_switches"],
        "recovery_time": reports["recovery_time"] if isinstance(reports.get("recovery_time"), bool)
        else defaults["recovery_time"],
    }


def _model_event(entry: dict[str, Any]) -> dict[str, Any]:
    """One model or recovery event with its fixed fields; a field outside its vocabulary is ``None``."""
    name = entry["event"]
    item: dict[str, Any] = {"event": name, "at": entry.get("at") if is_time(entry.get("at")) else None}
    if name == "model_switched":
        item.update(role=_word(entry.get("role"), model_rules.ROLES), reason=_word(entry.get("reason"), SWITCH_REASONS))
        item["from"] = _word(entry.get("from"), model_rules.ALIASES)
        item["to"] = _word(entry.get("to"), model_rules.ALIASES)
    elif name == "model_skipped":
        item.update(model=_word(entry.get("model"), model_rules.ALIASES),
                    reason=_word(entry.get("reason"), model_rules.SKIP_REASONS),
                    until=entry.get("until") if is_time(entry.get("until")) else None,
                    tries=_int(entry.get("tries")))
    elif name == "limit_recorded":
        item.update(scope=_word(entry.get("scope", "unknown"), model_rules.LIMIT_SCOPES),
                    source=_word(entry.get("source"), model_rules.LIMIT_SOURCES),
                    until=entry.get("until") if is_time(entry.get("until")) else None,
                    derived=entry.get("derived") is True)
    elif name == "limit_recovered":
        waited = _int(entry.get("waited_seconds"))
        item.update(path=RECOVERY_PATHS.get(entry.get("path")) if isinstance(entry.get("path"), str) else None,
                    attempt=_int(entry.get("attempt")),
                    scope=_word(entry.get("scope"), model_rules.LIMIT_SCOPES),
                    source=_word(entry.get("source"), model_rules.LIMIT_SOURCES),
                    waited_seconds=waited if waited is not None and waited >= 0 else None)
    elif name == "limit_cleared":
        item.update(path="owner_resume")
    elif name == "model_wait_ended":
        item.update(path="result")
    elif name == "recovery_exhausted":
        item.update(attempts=_int(entry.get("attempts")))
    elif name == "interruption_recorded":
        item.update(kind=_word(entry.get("kind"), INTERRUPTION_KINDS), source=_word(entry.get("source"), ("hook",)))
    return item


def _models(
    state: dict[str, Any], entries: list[dict[str, Any]], timing: dict[str, Any], *, complete: bool
) -> dict[str, Any]:
    """What the records show about models, usage limits and recovery.

    Built from the journal and the state alone. Every word comes from a
    closed vocabulary; a model is shown as it was reported, never as
    verified. A count is a number only where the records can give it: in a
    journal that is not whole (``complete`` false) an event that was seen
    is counted, and one that was not seen is unknown (``None``), not zero.
    """
    policy = state.get("policy") if isinstance(state.get("policy"), dict) else None
    record = state.get("recovery") if isinstance(state.get("recovery"), dict) else {}

    def known(count: int) -> int | None:
        return count if complete or count else None

    def tally(items: list[dict[str, Any]], key: str, words: Iterable[str], default: Any = None) -> dict[str, Any]:
        counts = {word: 0 for word in words}
        for item in items:
            word = _word(item.get(key, default), counts)
            if word is not None:
                counts[word] += 1
        return {word: known(count) for word, count in counts.items()}

    mode = recovery_mode = None
    if policy is not None:
        chosen = policy.get("models") if isinstance(policy.get("models"), dict) else {}
        mode = _word(chosen.get("mode"), model_rules.MODES)
        auto = policy.get("recovery", {}).get("auto") if isinstance(policy.get("recovery"), dict) else None
        recovery_mode = ("auto" if auto else "manual") if isinstance(auto, bool) else None
    limits = _events_of(entries, "limit_recorded")
    recovered = _events_of(entries, "limit_recovered")
    resumed = _events_of(entries, "limit_cleared")
    ends = {word: 0 for word in RECOVERY_ENDS}
    for entry in recovered:
        path = RECOVERY_PATHS.get(entry.get("path")) if isinstance(entry.get("path"), str) else None
        if path is not None:
            ends[path] += 1
    ends["owner_resume"] = len(resumed)
    ends["result"] = len(_events_of(entries, "model_wait_ended"))
    # The time at usage limits: the waits of the journal measure it (a limit the owner ended too); only
    # where they show none is the time the recoveries recorded used. Never both: they overlap.
    measured = timing["waits"].get("WAIT_LIMIT")
    by_recovery = [value for value in (_int(entry.get("waited_seconds")) for entry in recovered)
                   if value is not None and value >= 0]
    if measured:
        waited, basis = measured, "waits"
    elif by_recovery:
        waited, basis = sum(by_recovery), "recoveries"
    elif complete:
        waited, basis = 0, "waits"
    else:
        waited, basis = None, None
    exhausted = None
    if policy is not None:
        if _events_of(entries, "recovery_exhausted") or record.get("exhausted") is True:
            exhausted = True
        elif complete:
            exhausted = False
    used: dict[tuple[str, str], int] = {}
    used_events = _events_of(entries, "model_used")
    differs = 0
    for entry in used_events:
        role, model = _word(entry.get("role"), model_rules.ROLES), _word(entry.get("model"), USED_MODELS)
        if role is None or model is None:
            continue
        used[(role, model)] = used.get((role, model), 0) + 1
        requested = _word(entry.get("requested"), model_rules.ALIASES)
        if requested is not None and requested != model:
            differs += 1
    manager = record.get("manager") if isinstance(record.get("manager"), dict) else None
    manager_view = None
    if manager is not None and _word(manager.get("model"), USED_MODELS) and _word(
            manager.get("source"), model_rules.MANAGER_SOURCES):
        manager_view = {"model": manager["model"], "source": manager["source"]}
    listed = _events_of(entries, *_MODEL_EVENTS)
    noted = tally(_events_of(entries, "interruption_recorded"), "kind", INTERRUPTION_KINDS)
    return {
        "policy": {"mode": mode if policy is not None else "none", "recovery": recovery_mode},
        "complete": complete,
        "switches": tally(_events_of(entries, "model_switched"), "reason", SWITCH_REASONS),
        "skipped": tally(_events_of(entries, "model_skipped"), "reason", model_rules.SKIP_REASONS),
        "limits": {
            "recorded": known(len(limits)),
            # An entry from before the scope was recorded made the whole run wait: its scope is not known.
            "by_scope": tally(limits, "scope", model_rules.LIMIT_SCOPES, "unknown"),
            "by_source": tally(
                # A wait the module derived when a role was left without a model is nobody's record.
                [{**entry, "source": "derived"} if entry.get("derived") is True else entry for entry in limits],
                "source", LIMIT_ORIGINS),
        },
        "recoveries": {word: known(count) for word, count in ends.items()},
        "recovery_attempts": known(len(recovered)),
        "exhausted": exhausted,
        "limit_wait": {"seconds": waited, "basis": basis},
        # Only the kinds that were noted; the total is unknown where the journal is not whole and shows none.
        "interruptions": {"total": known(sum(count or 0 for count in noted.values())),
                          "by_kind": {kind: count for kind, count in noted.items() if count}},
        "used": {
            "evidence": MODEL_EVIDENCE,
            "reports": known(len(used_events)),
            "differs_from_requested": known(differs),
            "by_role": [{"role": role, "model": model, "count": used[(role, model)]}
                        for role in model_rules.ROLES for model in USED_MODELS if (role, model) in used],
        },
        "manager": manager_view,
        "owner": {
            # ``limit`` of the owner. A wait the module derived, because a report of the Manager or an
            # earlier record left a role without a model, is not one.
            "manual_limit_records": known(sum(
                1 for entry in limits if entry.get("source", "owner") == "owner" and entry.get("derived") is not True)),
            "resumes_ending_limit": known(len(resumed)),
        },
        "events": [_model_event(entry) for entry in listed[:MAX_MODEL_EVENTS]],
        "events_omitted": max(0, len(listed) - MAX_MODEL_EVENTS),
    }


def _next(state: dict[str, Any], status: str) -> dict[str, Any] | None:
    if status != "active":
        return None
    from gvidanto import actions
    from gvidanto.engine import next_action

    pending = next_action(state)
    actor = actions.spec_for(pending.name).actor
    wait = state["wait"]
    if actor == actions.ACTOR_OWNER and isinstance(wait, dict) and wait.get("actor") in ACTOR_WORDS:
        actor = wait["actor"]  # a wait for checks or for GitHub is shown to the owner and ended by neither
    return {"action": pending.name, "actor": actor,
            "phase": _text(pending.phase_id, _PHASE)}


def _stop_code(wait: dict[str, Any]) -> str | None:
    """The code of the block a stored wait was recorded as, as the engine reads it."""
    from gvidanto.engine import BLOCKS

    observation = str(wait.get("observation"))
    matches = sorted((len(block.reason), code) for code, block in BLOCKS.items() if observation.startswith(block.reason))
    return matches[-1][1] if matches else None


def _block(state: dict[str, Any], status: str) -> dict[str, Any] | None:
    """The stop the run stands at now, and who can end it."""
    wait = state["wait"]
    from gvidanto.engine import BLOCKS, is_stop

    if status != "active" or not is_stop(wait):
        return None
    code = _stop_code(wait)
    known = BLOCKS[code] if code is not None else None
    return {
        "code": code,
        "wait": wait["state"],
        "since": wait.get("since") if is_time(wait.get("since")) else None,
        "next_actor": _word(wait.get("actor"), ACTOR_WORDS) or "owner",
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


def _scheduled_recovery(state: dict[str, Any], status: str, now: str) -> dict[str, Any] | None:
    """Use the same snapshot and clock as status. Closed runs have no current wake-up mode."""
    if status != "active" or state["prep"] in ("DONE", "ORDER") or state.get("policy") is None:
        return None
    from gvidanto.render import scheduled_recovery

    return scheduled_recovery(state, now)


def _analyse(
    base: dict[str, Any], state: dict[str, Any], files: dict[str, bytes], *, now: str, loops_recorded: bool = True,
    record_names: list[str] = (),
) -> dict[str, Any]:
    entries, coverage = journal(files.get("events.jsonl"))
    coverage["unrecorded"] = unrecorded(entries, state["revision"])
    if coverage["unrecorded"]["saves"]:
        coverage["from_start"] = False
        # Each of them lacks at least one entry; a line that was lost may be the same one, so the two are not added.
        coverage["gaps"] = max(coverage["gaps"], coverage["unrecorded"]["saves"])
    # The store writes it for a save that says nothing about the run: no activity, and no end of a silence.
    entries = [entry for entry in entries if entry.get("event") != "state_saved"]
    plan = state["plan"] if isinstance(state["plan"], dict) else {}
    order = [item.get("id") for item in plan.get("phases") or [] if isinstance(item, dict)]
    records = state["execution"]["phases"]
    order += [phase_id for phase_id in records if phase_id not in order]
    phases = [_phase(phase_id, records.get(phase_id), entries) for phase_id in order if isinstance(phase_id, str)]
    for phase in phases:
        record = records.get(phase["id"])
        if record is not None:
            found = _left_open(state, record)
            phase["left_open"], phase["left_open_total"] = found[:MAX_LEFT_OPEN], len(found)
            phase["review_limit"] = routing.round_limit(state, record)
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
    final = outcome not in ("blocked", "needs_owner", "waiting", "paused", "limited", "in_progress", "planned",
                            "failed")
    completed = [phase for phase in phases if phase["stage"] == "DONE"]
    reviewed = [phase for phase in phases if phase["first_review_pass"] is not None]
    owner_answers = len(set().union(*answers.values())) if answers else 0
    # A resume is written only after a pause: the two are one intervention.
    interventions = owner_answers + len(_events_of(entries, "pause_requested"))
    intervals: list[tuple[str, str, str]] = []
    timing = _time(state, entries, final=final, now=now, from_start=coverage["from_start"], intervals=intervals)
    for phase in phases:
        phase["time"] = _phase_time(phase["id"], entries, timing, intervals)
        phase["pr_url"] = pr_url(state["repo"], phase["pr"])
    report = {
        **base,
        "readable": True,
        "class": run_class,
        "outcome": outcome,
        # What the run stood at when the owner closed it unfinished.
        "closed_while": _standing(state) if outcome == "abandoned" and run_class != "plan_only" else None,
        "timezone": state.get("timezone") if zones.is_name(state.get("timezone")) else None,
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
            "rounds": sum(phase["review_rounds"] for phase in phases),
            "reports": sum(len(phase["reviews"]) for phase in phases),
            "invocations": sum(phase["review_invocations"] for phase in phases),
            "left_open": sum(phase["left_open_total"] for phase in phases),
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
        "time": timing,
        "agents": _agent_view(entries, sum(phase["review_rounds"] for phase in phases), coverage["from_start"]),
        "recovery": _recovery(state, entries, from_start=coverage["from_start"]),
        "models": {
            **_models(state, entries, timing, complete=coverage["from_start"]),
            "scheduled_recovery": _scheduled_recovery(state, status, now),
        },
        "display": _display(state),
        "journal": {**coverage, "fields": _fields(coverage)},
        "block": _block(state, status),
        "next": _next(state, status),
    }
    report["final"] = final_view(state, phases) if outcome in FINISHED else None
    report["observations"] = _observations(report)
    return report


def _agent_view(entries: list[dict[str, Any]], rounds: int, complete: bool) -> dict[str, int | None]:
    """Launches, repeated launches, accepted and refused results and review rounds of a run, each on its own.

    A journal that is not whole cannot give the number of launches, and a
    run that was started before accepted results were recorded not theirs:
    unknown, never the number of what happened to be seen.
    """
    found: dict[str, int | None] = dict(_agents(entries))
    started = _events_of(entries, "run_started")
    if not complete:
        found["launches"] = None
    if not complete or not started or started[0].get("results") != "recorded":
        found["accepted"] = None
    return {**found, "review_rounds": rounds}


def pr_url(repo: Any, number: Any) -> str | None:
    """The address of a pull request on GitHub; ``None`` for a simulated one and where no repository is known."""
    if not isinstance(repo, dict) or repo.get("backend") != "rest" or _int(number) is None:
        return None
    host, slug = repo.get("host"), repo.get("slug")
    if not isinstance(host, str) or not _HOST.match(host) or not isinstance(slug, str) or not _SLUG.match(slug):
        return None
    return f"https://{host}/{slug}/pull/{number}"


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
    if journal_view["unrecorded"]["saves"]:
        found.append(("journal_unrecorded", journal_view["unrecorded"]["saves"]))
    if (journal_view["last_revision"] or 0) > report["revision"]:
        found.append(("state_behind", journal_view["last_revision"]))
    if journal_view["entries"] and journal_view["fields"] == "none":
        found.append(("journal_unnumbered", 0))
    elif journal_view["fields"] == "partial":
        found.append(("journal_partly_numbered", 0))
    if journal_view["entries"] and journal_view["fields"] != "full" and not report["time"]["waits"]:
        found.append(("waits_unrecorded", 0))
    if not report["consistent"]:
        found.append(("snapshot_moving", 0))
    between = unrecorded_text(journal_view["unrecorded"])
    return [{"code": code, "count": n, "text": OBSERVATIONS[code].format(n=n, between=between)} for code, n in found]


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
    if not source:
        return "the records of the run"
    return "this checkout (.gvidanto)"


def _count(value: int | None) -> str:
    return "unknown" if value is None else str(value)


_END_WORDS = {"wake_up": "a wake-up", "native": "the session itself", "owner_resume": "the owner's resume",
              "result": "the result that was out"}
_SKIP_WORDS = {"limit": "for a usage limit", "unavailable": "as unavailable", "paid": "as needing paid credits"}


def _any(*counts: Any) -> bool:
    return any(isinstance(count, int) and count > 0 for count in counts)


def _model_view(run: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], bool, bool] | None:
    """The model section of a run, its display choices and what there is to show; ``None`` for nothing.

    A run without a policy (started before the model policy existed) shows
    nothing here, and so does a run that recorded no switch, no model
    passed over, no limit, no recovery and no interruption: its text is
    what it was before these records existed.
    """
    section, display = run.get("models"), run.get("display")
    if not isinstance(section, dict) or not isinstance(display, dict) or section["policy"]["mode"] == "none":
        return None
    about_models = display["model_switches"] and _any(*section["switches"].values(), *section["skipped"].values())
    about_limits = _any(section["limits"]["recorded"], *section["recoveries"].values(),
                        section["interruptions"]["total"], section["recovery_attempts"])
    if not about_models and not about_limits:
        return None
    return section, display, about_models, about_limits


def _exhausted(value: bool | None) -> str:
    return {True: "given up", False: "not given up"}.get(value, "unknown whether given up")


def _wake_line(section: dict[str, Any]) -> list[str]:
    current = section.get("scheduled_recovery")
    if current is None:
        return []
    mode = "automatic within the wake-up agreement" if current["mode"] == "automatic" else (
        f"manual ({current['reason']})")
    return [f"- Scheduled recovery after a usage limit: {mode}."]


def _model_block(run: dict[str, Any]) -> list[str]:
    """The block of the standard text; empty when the run has nothing of it to show."""
    view = _model_view(run)
    if view is None:
        return []
    section, display, _, _ = view
    policy, limits, ends = section["policy"], section["limits"], section["recoveries"]
    lines = [
        "",
        "Models and recovery (a model is shown as the Manager or a hook reported it; Gvidanto cannot verify it):",
        f"- Settings: model choice {policy['mode'] or 'unknown'}, recovery setting {policy['recovery'] or 'unknown'}.",
        *_wake_line(section),
    ]
    if display["model_switches"]:
        switches, skipped, used = section["switches"], section["skipped"], section["used"]
        text = (
            f"- Models: {_count(switches['fallback'])} switch(es) to a fallback, {_count(switches['returned'])} back "
            f"to the preferred model; passed over: "
            + ", ".join(f"{_count(skipped[reason])} {_SKIP_WORDS[reason]}" for reason in model_rules.SKIP_REASONS)
            + "."
        )
        if used["by_role"]:
            text += " Reported as used: " + ", ".join(
                f"{item['role']} {item['model']} ({item['count']})" for item in used["by_role"]) + "."
        if section["manager"] is not None:
            text += f" Manager session: {section['manager']['model']} ({section['manager']['source']})."
        lines.append(text)
    text = (
        f"- Usage limits: {_count(limits['recorded'])} recorded (scope: "
        + ", ".join(f"{_count(limits['by_scope'][scope])} {scope}" for scope in model_rules.LIMIT_SCOPES)
        + "; recorded by: "
        + ", ".join(f"{_count(limits['by_source'][source])} {source}" for source in LIMIT_ORIGINS)
        + "); ended by: "
        + ", ".join(f"{_END_WORDS[word]} {_count(ends[word])}" for word in RECOVERY_ENDS)
        + f"; {_count(section['recovery_attempts'])} automatic attempt(s), automatic recovery "
        f"{_exhausted(section['exhausted'])}."
    )
    if display["recovery_time"]:
        text += f" Waited at usage limits: {_duration(section['limit_wait']['seconds'])}."
    lines.append(text)
    if section["interruptions"]["by_kind"]:
        lines.append("- Interruptions noted: " + ", ".join(
            f"{count} {kind}" for kind, count in section["interruptions"]["by_kind"].items()) + ".")
    return lines


def _model_line(run: dict[str, Any]) -> list[str]:
    """The one line of the brief text; empty when the run has nothing of it to show."""
    view = _model_view(run)
    if view is None:
        return []
    section, display, _, _ = view
    parts = []
    if display["model_switches"]:
        switches, skipped = section["switches"], section["skipped"]
        parts.append(f"{sum(count or 0 for count in switches.values())} model switch(es)")
        parts.append(f"{sum(count or 0 for count in skipped.values())} model(s) passed over")
    ends = section["recoveries"]
    parts.append(f"{_count(section['limits']['recorded'])} usage limit(s) recorded")
    parts.append(f"{sum(count or 0 for count in ends.values())} ended")
    if display["recovery_time"]:
        parts.append(f"waited {_duration(section['limit_wait']['seconds'])}")
    if section["interruptions"]["by_kind"]:
        parts.append(f"{section['interruptions']['total']} interruption(s) noted")
    if section["exhausted"]:
        parts.append("automatic recovery given up")
    return ["- Models and recovery (as reported, not verified): " + ", ".join(parts) + ".", *_wake_line(section)]


def _model_events(run: dict[str, Any], zone: tzinfo = zones.UTC) -> list[str]:
    """The events of the detailed text, in the order of the journal."""
    view = _model_view(run)
    if view is None:
        return []
    section, display, _, _ = view
    lines = []
    for item in section["events"]:
        name, when = item["event"], _when(item["at"], zone)
        if name == "model_switched":
            if not display["model_switches"]:
                continue
            text = (f"{item['role'] or 'a role'} switched from {item['from'] or '?'} to {item['to'] or '?'} "
                    f"({item['reason'] or 'reason unknown'})")
        elif name == "model_skipped":
            if not display["model_switches"]:
                continue
            text = f"{item['model'] or 'a model'} passed over ({item['reason'] or 'reason unknown'})"
            if item["tries"] is not None:
                text += f", try {item['tries']}"
            if item["until"]:
                text += f", recorded reset {_when(item['until'], zone)}"
        elif name == "limit_recorded":
            text = f"usage limit recorded, scope {item['scope'] or 'unknown'}, by {item['source'] or 'unknown'}"
            if item["derived"]:
                text += " (derived: no model of the role was left)"
            if item["until"]:
                text += f", recorded reset {_when(item['until'], zone)}"
        elif name == "limit_recovered":
            text = f"usage limit ended by {_END_WORDS.get(item['path'], 'an unknown path')}"
            if item["attempt"] is not None:
                text += f", attempt {item['attempt']}"
            if item["scope"]:
                text += f", scope {item['scope']}"
            if display["recovery_time"] and item["waited_seconds"] is not None:
                text += f", after {_duration(item['waited_seconds'])}"
        elif name in ("limit_cleared", "model_wait_ended"):
            text = f"usage limit ended by {_END_WORDS[item['path']]}"
        elif name == "recovery_exhausted":
            text = f"automatic recovery given up after {_count(item['attempts'])} attempt(s)"
        else:
            text = f"interruption noted: {item['kind'] or 'unknown'}"
        lines.append(f"- {when}: {text}.")
    if not lines and not section["events_omitted"]:
        return []
    if section["events_omitted"]:
        lines.append(f"- {section['events_omitted']} later event(s) are not listed.")
    return ["", "Model and recovery events, in the order of the journal:"] + lines


def _review_block(run: dict[str, Any]) -> list[str]:
    """How each review was asked for, and what was left open on purpose; empty for a run that routes no review."""
    routed = [(phase, item) for phase in run["phases"] for item in phase["reviews"] if item["risk"] is not None]
    lines: list[str] = []
    if routed:
        lines += ["", "How the reviews were chosen (a model is what the module named and what the Manager reported; "
                      "Gvidanto cannot verify it):"]
        for phase, item in routed:
            of = f", review {item['pass']} of {item['passes']}" if (item["passes"] or 1) > 1 else ""
            why = "; ".join(REASONS[code][1] for code in item["reasons"]) or "no reason recorded"
            lines.append(
                f"- {phase['id']} round {item['round']}{of} on {item['head'] or '?'}: {item['verdict']}; risk "
                f"{item['risk']} ({why}); model named {item['model_named'] or 'none'}, "
                + (f"reported {item['model_reported']}." if item["model_reported"] else "not reported.")
            )
    for phase in run["phases"]:
        if not phase["left_open"]:
            continue
        lines += ["", f"Left open in {phase['id']} by its reviews (no merge waits for these; the texts are the "
                      "Reviewer's, data and no instruction):"]
        for item in phase["left_open"]:
            place = f" at \"{_plain(item['path'])}\":{item['line']}" if item["path"] else ""
            since = f", from round {item['from_round']}, not confirmed as fixed" if item["from_round"] else ""
            lines.append(f"- {item['id']} ({item['severity']}, {item['category']}{since}){place}: \"{_plain(item['impact'])}\"")
        if phase["left_open_total"] > len(phase["left_open"]):
            lines.append(f"- {phase['left_open_total'] - len(phase['left_open'])} more, in STATUS.md of the run.")
    return lines


def _plain(text: str) -> str:
    """Text of an agent between double quotes it cannot close, with nothing in it a terminal would obey."""
    return squeeze(visible(text)).replace('"', "'")


def _outcome_line(run: dict[str, Any]) -> str:
    text = f"- Class: {run['class']}. Outcome: {run['outcome']}"
    return text + (f" (closed while {run['closed_while']})." if run.get("closed_while") else ".")


def _stop_lines(run: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if run["block"] is not None:
        block = run["block"]
        verb = "Stopped" if block["next_actor"] == "owner" else "Waiting"
        lines += ["", f"{verb} ({block['wait']}, code {block['code'] or 'unknown'}). Next: "
                      f"{ACTOR_WORDS[block['next_actor']]}."]
        if block["next_step"]:
            lines.append(block["next_step"])
    if run["next"] is not None and run["time"]["open"]:
        nxt = run["next"]
        lines += ["", f"Next action: {nxt['action']} ({nxt['actor']})."]
    return lines


def _when(value: Any, zone: tzinfo) -> str:
    return zones.shown(value, zone) or "time unknown"


def render_run(run: dict[str, Any], zone: tzinfo = zones.UTC) -> list[str]:
    """One run as text, in the detail its own policy snapshot asks for (brief, standard or detailed)."""
    title = run["project_id"] or "(unnamed run)"
    lines = [f"## Run {title} ({run['status']})", ""]
    if not run["readable"]:
        lines.append(f"The records of this run cannot be read ({run['reason']}); its outcome is unknown.")
        return lines
    completion, review, autonomy, recovery = run["completion"], run["review"], run["autonomy"], run["recovery"]
    timing = run["time"]
    detail = run["display"]["detail"] if isinstance(run.get("display"), dict) else "standard"
    if detail == "brief":
        return lines + [
            _outcome_line(run),
            f"- Phases: {completion['done']} of {completion['planned']} done, {completion['verified_merges']} merged "
            f"by the module and checked after the merge, {completion['external_merges']} merged outside, "
            f"{completion['stopped']} stopped, {completion['open']} open.",
            *_model_line(run),
            *_stop_lines(run),
        ]
    lines += [
        _outcome_line(run),
        f"- Read from {_source(run)}, state revision {run['revision']} of {_when(run['updated_at'], zone)}"
        + ("." if run["consistent"] else "; the run changed while it was read."),
        f"- Phases: {completion['done']} of {completion['planned']} done, {completion['verified_merges']} merged by "
        f"the module and checked after the merge, {completion['external_merges']} merged outside, "
        f"{completion['stopped']} stopped, {completion['open']} open.",
        f"- Reviews: {review['rounds']} round(s) with {review['reports']} report(s) of {review['invocations']} "
        f"separate reviewer run(s) on {review['reviewed_commits']} commit(s); first review passed in "
        f"{_ratio(review['first_review_pass'], review['phases_reviewed'])} phases; {review['fix_rounds']} fix "
        f"round(s) with {review['fixes']} distinct fix(es); {review['caught_after_checks']} commit(s) with passing "
        f"checks where the review requested changes.",
        f"- Owner: {autonomy['expected_approvals']} expected approval(s) at intake or order, "
        f"{autonomy['unplanned_interventions']} unplanned intervention(s); completed without rescue: "
        f"{_ratio(autonomy['completed_without_rescue'], autonomy['completed'])}.",
        f"- Agents: {_count(run['agents']['launches'])} launch(es) asked for, {run['agents']['relaunched']} of them "
        f"repeated; {_count(run['agents']['accepted'])} result(s) accepted, {run['agents']['refused']} refused; "
        f"{run['agents']['review_rounds']} review round(s).",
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
        f"{_duration(timing['longest_silence_seconds'])}"
        + (f" (the last record is {_duration(timing['ongoing_silence_seconds'])} old, and the run is not finished)"
           if timing["ongoing_silence_seconds"] is not None else "")
        + ". None of this is agent working time.",
        "",
        "| Phase | Stage | PR | First check | Reviews | Fix rounds | Merge | After merge |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for phase in run["phases"]:
        verdicts = ", ".join(
            f"{item['verdict']} on {item['head'] or '?'}"
            + (f" ({item['pass']} of {item['passes']})" if (item["passes"] or 1) > 1 else "")
            for item in phase["reviews"]
        ) or "-"
        merge = phase["merge"]
        merged = "-" if merge is None else f"{merge['sha'] or '?'}" + (" (outside)" if merge["external"] else "")
        lines.append(
            f"| {phase['id']} | {phase['stage']} | {_pr_text(phase)} | "
            f"{phase['first_check'] or '-'} | {verdicts} | {phase['fix_rounds']} | {merged} | "
            f"{phase['post_merge'] or '-'} |"
        )
    lines += _review_block(run)
    lines += _stop_lines(run)
    lines += _model_block(run)
    if detail == "detailed":
        lines += _model_events(run, zone)
    if run["final"] is not None:
        lines += ["", *final_lines(run["phases"], run["final"])]
    journal_view = run["journal"]
    lines += [
        "",
        f"Journal: {journal_view['entries']} entries ({journal_view['fields']} numbering), "
        f"{len(journal_view['invalid_lines'])} damaged line(s), {journal_view['duplicates']} duplicate(s), "
        f"{journal_view['gaps']} gap(s)"
        + (f", {journal_view['unrecorded']['saves']} save(s) without an entry" if journal_view["unrecorded"]["saves"] else "")
        + (", the last line cut off" if journal_view["torn_tail"] else "") + ".",
    ]
    if run["observations"]:
        lines += ["", "Observed:"] + [f"- {item['text']}" for item in run["observations"]]
    return lines


def render(report: dict[str, Any]) -> str:
    """The report as Markdown, for the owner: each run in the time zone it was started with."""
    runs = report["runs"]
    first = zones.resolve(runs[0].get("timezone") if runs else None)
    fetched = any(isinstance(run.get("source"), dict) and run["source"].get("store") == "branch" for run in runs)
    lines = ["# Gvidanto run report", "", f"Generated {_when(report['generated_at'], first)} by Gvidanto {report['gvidanto']}. "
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
        lines += [""] + render_run(run, zones.resolve(run.get("timezone")))
    return "\n".join(lines) + "\n"


# -- the final table ---------------------------------------------------------------


def final_view(state: dict[str, Any], phases: list[dict[str, Any]]) -> dict[str, Any]:
    """What the owner of a finished run gets beside its phases: what is limited, where the documents are, what is left.

    From recorded facts only (R-WAIT-10). A limitation is something the
    module did not do or could not confirm; it never says more than the
    records.
    """
    limits: list[str] = []
    todo: list[str] = []
    planned = {item.get("id"): item for item in _dicts((state["plan"] or {}).get("phases"))}
    for phase in phases:
        name = phase["id"]
        merge = phase["merge"]
        if phase["stage"] == "STOPPED":
            limits.append(f"{name} was stopped by the owner without a merge")
            if phase["pr"] is not None:
                todo.append(f"decide about pull request {_pr_text(phase, state['repo'])} of {name}, which Gvidanto left as it was")
        elif phase["stage"] != "DONE":
            limits.append(f"{name} was not carried out" if phase["stage"] == "NOT_STARTED"
                          else f"{name} did not finish (stage {phase['stage']})")
        if phase["commits"]["head"] is not None and phase["commits"]["reviewed"] is None:
            limits.append(f"no review passed the last commit of {name} ({_short(phase['commits']['head'])})")
        if merge is not None and merge["external"]:
            limits.append(f"{name} was merged outside the run")
        if phase["first_check"] == "ABSENT":
            limits.append(f"no agreed check ran on the work of {name}")
        if phase["stage"] == "DONE" and phase["post_merge"] == "ABSENT":
            limits.append(f"no agreed check ran on the target after the merge of {name}")
            items = [squeeze(visible(redact(str(item))))[:LEFT_OPEN_TEXT]
                     for item in (planned.get(name) or {}).get("post_merge") or []]
            todo += [f"check on the target, as the plan asks for {name}: \"{_plain(item)}\"" for item in items if item]
        if phase["left_open_total"]:
            limits.append(f"{phase['left_open_total']} minor finding(s) or suggestion(s) of {name} were left open; "
                          "STATUS.md of the run lists them")
    agreed = [item for item in _dicts(state.get("grants")) if item.get("kind") == "background"]
    if agreed and agreed[-1].get("decision") == "granted" or (state.get("wakeups") or {}).get("observed"):
        todo.append("disable the scheduled task you created for this run; Gvidanto cannot do it")
    place = f".gvidanto/projects/{state['project_id']}/"
    return {
        "repository": _shown_repo(state["repo"]),
        "limitations": limits,
        "documents": [*(place + name for name in ("PLAN.md", "DECISIONS.md", "STATUS.md")),
                      # Written when the run ends: SUMMARY.md, REPORT.md and report.json among others.
                      f".gvidanto/history/{parse_time(state['created_at']).date().isoformat()}_{state['project_id']}/"],
        "next_actions": todo or ["none: start another task with /gvidanto:start when you want one"],
    }


def _shown_repo(repo: dict[str, Any]) -> str:
    slug, host = repo.get("slug"), repo.get("host")
    if not isinstance(slug, str) or not _SLUG.match(slug):
        return "the local repository of this project (no name on GitHub is recorded)"
    return f"{slug} on {host}" if isinstance(host, str) and _HOST.match(host) else slug


def _pr_text(phase: dict[str, Any], repo: dict[str, Any] | None = None) -> str:
    """A pull request as a link, or by its number where it has no address."""
    url = phase.get("pr_url") or (pr_url(repo, phase["pr"]) if repo is not None else None)
    if phase["pr"] is None:
        return "-"
    return f"[#{phase['pr']}]({url})" if url else f"#{phase['pr']}"


def _tests_text(phase: dict[str, Any]) -> str:
    found = phase["check_counts"]
    if found is None:
        return "not run"
    if not found["checks"]:
        return "none agreed"
    text = f"{found['checks']} check(s)"
    if found["uncounted"] < found["checks"]:
        text += f": {found['passed']} passed, {found['failed']} failed, {found['skipped']} skipped"
    return text


def final_lines(phases: list[dict[str, Any]], view: dict[str, Any]) -> list[str]:
    """The table that closes a run (R-WAIT-10): one row a phase, then what is limited, the documents, what is left."""
    lines = [
        f"Final report for {view['repository']}:",
        "",
        "| Phase | State | Pull request | Reviewed head | Merge commit | Checked on the target | Tests of the head "
        "| Review rounds |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for phase in phases:
        commits = phase["commits"]
        after = f"{phase['post_merge']} at {_short(commits['target']) or '?'}" if phase["post_merge"] else "-"
        lines.append(
            f"| {phase['id']} | {phase['stage']} | {_pr_text(phase)} | {_short(commits['reviewed']) or 'none'} | "
            f"{_short(commits['merge']) or '-'} | {after} | {_tests_text(phase)} | {phase['review_rounds']} |"
        )
    lines += ["", "Limitations: " + ("; ".join(view["limitations"]) or "none recorded") + "."]
    lines.append("Documents: " + ", ".join(view["documents"]) + ".")
    lines.append("Next actions: " + "; ".join(view["next_actions"]) + ".")
    return lines


def final_text(state: dict[str, Any]) -> list[str]:
    """The final table of a finished run from its state alone; empty for a run that is not over or cannot be read."""
    try:
        if _class(state) == "plan_only" or not isinstance(state["plan"], dict):
            return []
        records = state["execution"]["phases"]
        order = [item.get("id") for item in _dicts(state["plan"].get("phases"))]
        phases = [_phase(phase_id, records.get(phase_id), []) for phase_id in order if isinstance(phase_id, str)]
        if not phases or _outcome(state, phases, "active", _class(state)) not in FINISHED:
            return []
        for phase in phases:
            phase["pr_url"] = pr_url(state["repo"], phase["pr"])
            record = records.get(phase["id"])
            phase["left_open_total"] = len(_left_open(state, record)) if record is not None else 0
        return final_lines(phases, final_view(state, phases))
    except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
        return []  # the status of a run never fails because of its final table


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
    rounds = sum(phase["review_rounds"] for phase in phases)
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
        section = run["models"]
        runs.append({
            "readable": True,
            "status": run["status"],
            "class": run["class"],
            "outcome": run["outcome"],
            "completion": dict(run["completion"]),
            "review": {key: run["review"][key] for key in (
                "rounds", "reports", "invocations", "left_open", "reviewed_commits", "first_review_pass", "phases_reviewed", "caught_after_checks",
                "repeat_findings", "fix_rounds", "fixes", "disputes")},
            "autonomy": {key: run["autonomy"][key] for key in (
                "expected_approvals", "unplanned_interventions", "completed_without_rescue", "completed")},
            "agents": dict(run["agents"]),
            "recovery": {key: value for key, value in run["recovery"].items()},
            # Counts and fixed words only: no model order, no list of a role, no alias and no model of the
            # Manager's session, which are the owner's own settings.
            "models": {
                "switches": dict(section["switches"]),
                "skipped": dict(section["skipped"]),
                "limits": {"recorded": section["limits"]["recorded"],
                           "by_scope": dict(section["limits"]["by_scope"]),
                           "by_source": dict(section["limits"]["by_source"])},
                "recoveries": dict(section["recoveries"]),
                "recovery_attempts": section["recovery_attempts"],
                "exhausted": section["exhausted"],
                "limit_wait": bucket(section["limit_wait"]["seconds"]),
                "interruptions": {"total": section["interruptions"]["total"],
                                  "by_kind": dict(section["interruptions"]["by_kind"])},
                "used_reports": section["used"]["reports"],
                "owner": dict(section["owner"]),
            },
            "time": {"elapsed": bucket(run["time"]["elapsed_seconds"]), "open": run["time"]["open"],
                     "longest_silence": bucket(run["time"]["longest_silence_seconds"]),
                     "ongoing_silence": bucket(run["time"]["ongoing_silence_seconds"]),
                     "waits": {key: bucket(value) for key, value in run["time"]["waits"].items()}},
            "block": None if block is None else {"wait": block["wait"], "code": block["code"]},
            "journal": {"fields": run["journal"]["fields"], "damaged_lines": len(run["journal"]["invalid_lines"]),
                        "torn_tail": run["journal"]["torn_tail"], "duplicates": run["journal"]["duplicates"],
                        "gaps": run["journal"]["gaps"],
                        "unrecorded_saves": run["journal"]["unrecorded"]["saves"],
                        "unrecorded_between": [list(item) for item in run["journal"]["unrecorded"]["between"]]},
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
            if key.lower() in model_rules.ALIASES or key.lower() in model_rules.ROLES:
                raise ValueError(f"{path}: a key that names a model or a role")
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
