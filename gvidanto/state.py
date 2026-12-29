"""The stored state of one run: plain data and the rules it must satisfy.

``state.json`` is the single source of truth. Everything else on disk
(``PLAN.md``, ``STATUS.md``, briefs for agents) is generated from it. This
module does no input or output.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from gvidanto import models, risk
from gvidanto.clock import compact, is_time, parse_time, seconds_between
from gvidanto.errors import StateError, ValidationError

SCHEMA = 9
#: The highest number the store gives a journal entry (``seq``); a larger one was not written by the store.
MAX_SEQ = 2**53

#: Rights the owner decides one by one. Nothing here is implied by another.
PERMISSION_KINDS = (
    "state_write",
    "push",
    "pull_request",
    "merge",
    "comment",
    "deploy",
    "paid",
    "background",
    "run_checks",
    # Replacing the run's own published phase branch after a rebase (D-135). Nothing else is ever replaced.
    "rewrite",
)

MODES = ("GOAL", "PLAN")
BACKENDS = ("sim", "rest", "none")

#: Where the preparation of a run stands. ``EXEC`` means phases are executed.
PREP_STAGES = ("SURVEY", "ASK", "PLAN", "COVERAGE", "SHOW", "ORDER", "EXEC", "DONE")

PHASE_STAGES = (
    "READY",
    "IMPLEMENT",
    "VERIFY",
    "PR",
    "REVIEW",
    "FIX",
    "DISPUTE",
    "ANALYZE",
    "MERGE_CHECK",
    "MERGING",
    "POST_MERGE",
    "DONE",
    # The owner ended the phase without a merge (P4-AC9); the run does not go on.
    "STOPPED",
)

WAIT_STATES = (
    "NEEDS_OWNER",
    "WAIT_PERMISSION",
    "WAIT_CHECKS",
    "WAIT_EXTERNAL_REVIEW",
    "WAIT_LIMIT",
    "PAUSED",
    "BLOCKED",
    "DONE",
)
#: Who has to act before a wait ends (P8-AC1): the owner, the checks of the
#: repository, a reviewer on GitHub, the service itself (an answer it did not
#: give), or nobody, when the run is finished.
WAIT_ACTORS = ("owner", "checks", "reviewer", "service", "none")
_WAIT_ACTOR = {"WAIT_CHECKS": "checks", "WAIT_EXTERNAL_REVIEW": "reviewer", "DONE": "none"}
#: What a phase can wait for outside the run: the checks of its pull request,
#: a review on GitHub, the checks of the target branch after its merge.
PHASE_WAITS = ("checks", "review", "target_checks")

QUESTION_KINDS = ("product", "permission")
#: External writes that are journalled: the intent before, the result after.
OPERATION_KINDS = ("push", "pull_request", "comment", "merge")
#: The ways GitHub merges a pull request (``gvidanto.github.MERGE_METHODS``).
MERGE_METHODS = ("merge", "squash", "rebase")
#: What the owner asked for about the remote checks of the target branch after a
#: merge: ``auto`` uses a result of the merge commit when one is reported,
#: ``required`` waits for one and never takes silence for a pass (P8-AC3).
TARGET_CHECKS = ("auto", "required")
#: ``intended``: the write may or may not have happened; ``unknown``: it was sent and no answer came.
#: How a phase is brought up to date and how often a technical fault is tried again (D-134, D-139).
WORKFLOW_DEFAULTS: dict[str, Any] = {
    "auto_update": True, "update_method": "rebase", "max_updates": 3, "auto_recover": True, "max_recoveries": 3,
}
UPDATE_METHODS = ("rebase", "merge")
#: Technical faults: the stop each one is recorded as. The attempts are counted for each of them alone.
TECHNICAL_CAUSES = ("gate_wait", "merge_unknown", "post_merge_unknown", "costs_unknown", "target_unread")
WORKFLOW_BOUNDS = {"max_updates": (1, 3), "max_recoveries": (1, 3)}

OPERATION_STATUSES = ("intended", "done", "failed", "unknown")
GRANT_DECISIONS = ("granted", "refused")

#: Names of the generated views, in the order they are written.
VIEW_NAMES = ("PLAN.md", "DECISIONS.md", "STATUS.md")

# ``\Z`` and not ``$``: a trailing line break is not part of an identifier.
_PROJECT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}\Z")
_PHASE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}\Z")

# Both identifiers become directory names. Windows treats these names as
# devices, with or without an extension, and may drop what is written there.
_DEVICE_NAMES = frozenset(
    ["con", "prn", "aux", "nul"] + [f"com{n}" for n in range(1, 10)] + [f"lpt{n}" for n in range(1, 10)]
)

_TOP_LEVEL = {
    "schema": int,
    "project_id": str,
    "revision": int,
    "created_at": str,
    "updated_at": str,
    "language": (str, type(None)),
    "timezone": (str, type(None)),
    "repo": dict,
    "request": dict,
    "mode": str,
    "detection": dict,
    "prep": str,
    "survey": (dict, type(None)),
    "questions": list,
    "grants": list,
    "agreed_checks": list,
    "plan": (dict, type(None)),
    "plan_version": int,
    "execution": dict,
    "wait": (dict, type(None)),
    "operations": list,
    "lease": (dict, type(None)),
    "pause_requested": bool,
    "counters": dict,
    "views": dict,
    "views_before": dict,
    "loop_limits": dict,
    "issued": (dict, type(None)),
    "limit": (dict, type(None)),
    "answers": list,
    "wakeups": dict,
    "policy": (dict, type(None)),
    "recovery": dict,
    "workflow": (dict, type(None)),
    "technical": dict,
    "planning": dict,
    "history": dict,
}

#: Loop protection (R-WAIT-9): the defaults and the bounds of each counter.
#: ``same_error``: how often the same error is seen on new heads in a row before the
#: diagnostic method changes; ``fix_rounds``: unsuccessful fix rounds before an
#: independent analysis; ``after_analysis``: further fix rounds allowed after it. The
#: first review, two fixes and the one after the analysis are four review rounds (P11).
LOOP_DEFAULTS = {"same_error": 2, "fix_rounds": 2, "after_analysis": 1}
#: The defaults before P11: what a run of schema 3 gets, which named no limits.
_LOOP_DEFAULTS_BEFORE_8 = {"same_error": 2, "fix_rounds": 3, "after_analysis": 1}
LOOP_BOUNDS = {"same_error": (2, 10), "fix_rounds": (1, 20), "after_analysis": (0, 10)}

#: How a supplied plan is read: by the fixed rules (``auto``), as binding stages, or as input of a plan of its own.
PLAN_MODES = ("auto", "fixed", "generated")
#: The plan of a run beside its content (schema 9): how it is read (``mode``); whether an independent agent checks
#: it (``review``) and whether each phase needs the evidence its files call for (``evidence``), both false for a
#: run started before; whether the execution was ordered; the module's own questions (``asked``); which agent
#: checks the plan now (``stage``); the corrections made, the open gaps, the reports, and every version.
_PLANNING_KEYS = {
    "mode", "review", "evidence", "ordered", "asked", "stage", "corrections", "gaps", "reviews", "versions",
}
PLANNING_STAGES = (None, "review", "dispute")
_ASKED_ABOUT = ("stages", "section", "reading", "gaps")
_VERSION_KEYS = {"version", "at", "reason", "actor", "approval", "digest", "impact", "rechecks"}
_VERSION_ACTORS = ("planner", "manager", "owner")
#: What the owner decided about the history of a run at its start: whether it may go to the service branch and
#: why (``no``, always for a local store; ``private``: only while the repository is private; ``consent``: the
#: owner's own yes to a public one), whether the records of the run may be on the branch of a public repository
#: (``records_public``, the consent ``--store-public``), for how many days a finished run is kept, and how much
#: detail is written.
HISTORY_UPLOADS = ("no", "private", "consent")
HISTORY_DETAILS = ("standard", "full")
HISTORY_DEFAULTS = {"upload": "no", "records_public": False, "retention_days": 90, "detail": HISTORY_DETAILS[0]}
RETENTION_BOUNDS = (1, 3650)

_QUESTION_KEYS = {
    "id",
    "kind",
    "permission",
    "text",
    "options",
    "recommended",
    "material",
    "round",
    "reason",
    "status",
    "answer",
}
_ANSWER_KEYS = {"choice", "text", "delegated", "quote", "at"}
_GRANT_KEYS = {"kind", "decision", "scope", "question_id", "quote", "at", "expires_at"}
_PHASE_EXEC_KEYS = {
    "stage",
    "branch",
    "worktree",
    "base_sha",
    "head_sha",
    "pr",
    "round",
    "review_run",
    "commits",
    "verifications",
    "reviews",
    "open_findings",
    "fix_rounds",
    "pending_fix",
    "merge",
    "post_merge",
    "loop",
    "disputes",
    "waiting",
    "routing",
    "review_limit",
    "accepted",
    "technical",
    "experiments",
    "updates",
    "voided",
}
#: What a change of the plan left of the reviews before it: up to which round they count no more (``round``), the
#: blocking findings nobody had fixed or decided, which the next round has to answer (``findings``, each with the
#: commit it was found on and the criteria it is about), and how many extra review rounds the phase got for a
#: change nobody approved (``free``).
_VOIDED_KEYS = {"round", "findings", "free", "found"}
_VOIDED_FINDING_KEYS = {"sha", "about", "finding", "given"}
#: What a phase keeps of changes from outside (``gvidanto.updating``): ``count`` of updates in a row, the update
#: under way (``active``), the published commit a rebased branch has to replace (``published``), the last pair of
#: head and base that passed its review when only documents came in since (``unchanged``), what an expert was asked
#: about (``asked``) and said (``analyses``), a commit from outside that needs the owner (``foreign``), who merged
#: the pull request (``merged_by``), the checks that failed on the merge commit (``target_failed``) and the local
#: branches that keep work nothing else names (``kept``).
_UPDATES_KEYS = {
    "count", "active", "published", "unchanged", "asked", "analyses", "foreign", "merged_by", "target_failed", "kept",
    "held",
}
#: The attempts at one review that failed for a technical reason (F08): which review of which round, how often
#: another reviewer was asked, the failures in a row, the models tried and what the owner gave as evidence.
_TECHNICAL_KEYS = {"round", "pass", "asked", "failures", "avoid", "evidence"}
#: Why the current review round is reviewed as it is (``gvidanto.routing``): the risk of the change with its
#: reasons, how many reports the round needs, and which model families wrote the change.
_ROUTING_KEYS = {"round", "base_sha", "head_sha", "risk", "reasons", "files", "lines", "passes", "authors"}
#: Since when a phase waits for something outside the run, until when, and how
#: often the fact was read again (P8-AC1). ``since`` and ``deadline`` stay while
#: the same wait lasts, however often it is rechecked.
_WAITING_KEYS = {"kind", "since", "deadline", "rechecks"}
#: The wake-ups the run saw (P8-AC2): how many continued it and when the last
#: one did. ``complete`` is false for a run of an earlier schema, whose earlier
#: wake-ups were not counted. An agreement is not kept here: only an observed
#: wake-up shows that a schedule exists.
_WAKEUP_KEYS = {"observed", "last_at", "complete"}
#: What loop protection keeps per phase (``gvidanto.loop``).
_LOOP_KEYS = {
    "unsuccessful", "since_analysis", "failures", "streaks", "methods", "analysis", "analyses", "owner_rounds",
    "owner_since",
}
#: The owner's answers to stops that need the owner (P4-AC9).
#: An answer is recorded and applied in one save: it is never kept for later.
_OWNER_ANSWER_KEYS = {"n", "phase", "stop", "choice", "quote", "observation", "revision", "at"}
#: The stops an answer of the owner fits, and what the owner can answer.
STOP_CHOICES = {
    "loop": ("fix", "stop-phase"),
    "dispute_unsettled": ("fix", "stop-phase"),
    # The merge is done and no result of the target can be had: the phase ends with that said (D-129).
    "target_unconfirmed": ("accept-unconfirmed",),
    "update_conflict": ("fix", "stop-phase"),
    # ``accept`` is about exactly one commit somebody else made.
    "head_unexpected": ("accept", "stop-phase"),
    "merged_unreviewed": ("accept", "stop-phase"),
    "successor_unclear": ("accept",),
    # No remote result came for the reviewed head, no rule asks for one, and the agreed local checks passed.
    "checks_unreported": ("accept-unreported",),
}
ANSWER_STOPS = tuple(STOP_CHOICES)
ANSWER_CHOICES = ("fix", "stop-phase", "accept-unconfirmed", "accept-unreported", "accept")
#: What a phase keeps of its disputes: the open one, the settled results, and the
#: findings an expert rejected that wait for an updated verdict.
_DISPUTE_KEYS = {"pending", "results", "contested", "count"}
_ISSUED_KEYS = {"id", "action", "phase_id", "at", "last_at", "deadline", "count"}
#: A recorded usage limit: when it was recorded, the reset time when one is known, the revision of
#: the action that was out, what it covers (``models.LIMIT_SCOPES``), who recorded it
#: (``models.LIMIT_SOURCES``) and, for a record of a hook, the session whose turn ended.
_LIMIT_KEYS = {"at", "until", "revision", "scope", "source", "session"}
#: What a phase record keeps of its merge, once the gate allowed it.
#: ``accepted``: the number of the owner's answer that let the merge go on without a remote result.
_MERGE_KEYS = {"head", "base", "method", "merge_sha", "merged_at", "external", "accepted"}
#: What a phase record keeps of the check after its merge.
#: ``target_checks``: what the remote checks of the merge commit came to; ``not_confirmed`` when the owner had the
#: phase recorded without them.
_POST_MERGE_KEYS = {"status", "target_sha", "file", "at", "checks", "reason", "target_checks"}
#: An answer that sets aside a missing result: it counts for the look right after it and for no other.
#: ``head`` is the reviewed head it was given for.
_ACCEPTED_KEYS = {"stop", "n", "head"}
_WAIT_KEYS = {"state", "since", "observation", "next_step", "wake", "actor", "deadline"}
_OPERATION_KEYS = {
    "key", "kind", "phase_id", "intent", "status", "result", "error", "attempts", "intended_at", "finished_at",
}
_LEASE_KEYS = {"owner", "generation", "acquired_at", "renewed_at", "expires_at"}
_OPERATION_KEY = re.compile(r"^[a-z_]+(?::[A-Za-z0-9][A-Za-z0-9._-]{0,63}){1,4}\Z")
_OWNER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{5,63}\Z")


def _is_device_name(value: str) -> bool:
    return value.split(".", 1)[0].lower() in _DEVICE_NAMES


def is_project_id(value: object) -> bool:
    return isinstance(value, str) and bool(_PROJECT_ID.match(value)) and not _is_device_name(value)


def is_phase_id(value: object) -> bool:
    """Whether ``value`` can name a phase.

    A phase identifier ends up in a directory name and, in lower case, in
    the name of the phase branch, so it must be valid as both.
    """
    if not isinstance(value, str) or not _PHASE_ID.match(value) or _is_device_name(value):
        return False
    return not value.endswith(".") and ".." not in value and not value.lower().endswith(".lock")


def make_project_id(text: str, now: str) -> str:
    """A readable identifier from the first words of a request and the time."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    stem = "-".join(words[:4])[:24].strip("-") or "run"
    return f"{stem}-{compact(now).lower()}"[:48]


def new_phase_exec() -> dict[str, Any]:
    return {
        "stage": "READY",
        "branch": None,
        "worktree": None,
        "base_sha": None,
        "head_sha": None,
        "pr": None,
        "round": 0,
        "review_run": None,
        "commits": [],
        "verifications": [],
        "reviews": [],
        "open_findings": [],
        "fix_rounds": 0,
        "pending_fix": None,
        "merge": None,
        "post_merge": None,
        "loop": new_loop(),
        "disputes": new_disputes(),
        "waiting": None,
        "routing": None,
        # The completed review rounds the owner's last "fix" allows, when that is more than the run's own limit.
        "review_limit": None,
        "updates": new_updates(),
        "accepted": None,
        "technical": None,
        # What the experiments of experts showed (``gvidanto.experiments``).
        "experiments": [],
        "voided": None,
    }


def new_updates() -> dict[str, Any]:
    """The record of a phase nothing outside the run has changed yet."""
    return {"count": 0, "active": None, "published": None, "unchanged": None, "asked": None, "analyses": [],
            "foreign": None, "merged_by": None, "target_failed": [], "kept": [], "held": None}


def new_planning(mode: str = "auto", *, review: bool = True, evidence: bool = True) -> dict[str, Any]:
    return {
        "mode": mode, "review": review, "evidence": evidence, "ordered": False, "asked": [], "stage": None,
        "corrections": 0, "gaps": [], "reviews": [], "versions": [],
    }


def new_loop() -> dict[str, Any]:
    """The loop-protection record of a phase that has not failed yet."""
    return {
        "unsuccessful": 0,
        "since_analysis": 0,
        "failures": [],
        "streaks": {},
        "methods": [],
        "analysis": None,
        "analyses": [],
        # Fix rounds the owner granted after a stop (P4-AC9), and the unsuccessful rounds at the last
        # one: a round that fails after it goes back to the owner (review round 4 of P4, F1).
        "owner_rounds": 0,
        "owner_since": None,
    }


def new_disputes() -> dict[str, Any]:
    return {"pending": None, "results": [], "contested": [], "count": 0}


def workflow_problems(value: Any) -> list[str]:
    """What is wrong with how a run updates its branches; nothing for ``None``, a run that does not."""
    if value is None:
        return []
    if not isinstance(value, dict) or set(value) != set(WORKFLOW_DEFAULTS):
        return ["workflow: expected exactly " + ", ".join(sorted(WORKFLOW_DEFAULTS))]
    problems = [f"workflow.{key}: expected true or false" for key in ("auto_update", "auto_recover")
                if not isinstance(value[key], bool)]
    if value["update_method"] not in UPDATE_METHODS:
        problems.append(f"workflow.update_method: expected {' or '.join(UPDATE_METHODS)}")
    for key, (low, high) in WORKFLOW_BOUNDS.items():
        if not _is(value[key], int) or not low <= value[key] <= high:
            problems.append(f"workflow.{key}: expected a number from {low} to {high}")
    return problems


def loop_limits(value: Any = None) -> dict[str, int]:
    """The loop limits of a request: the defaults with what it names; :class:`ValidationError` otherwise."""
    if value is None:
        return dict(LOOP_DEFAULTS)
    problems = loop_limit_problems(value, "request.loop")
    if problems:
        raise ValidationError("the loop limits are not valid", problems=problems)
    return {**LOOP_DEFAULTS, **value}


def loop_limit_problems(value: Any, where: str, *, complete: bool = False) -> list[str]:
    """What is wrong with loop limits; ``complete`` asks for every counter."""
    if not isinstance(value, dict):
        return [f"{where}: expected an object with {', '.join(LOOP_DEFAULTS)}"]
    problems: list[str] = []
    unknown = sorted(str(key) for key in value if key not in LOOP_DEFAULTS)
    if unknown:
        problems.append(f"{where}: unknown {', '.join(unknown)}")
    if complete:
        missing = [key for key in LOOP_DEFAULTS if key not in value]
        if missing:
            problems.append(f"{where}: missing {', '.join(missing)}")
    for key, (low, high) in LOOP_BOUNDS.items():
        if key in value:
            number = value[key]
            if not _is(number, int) or not low <= number <= high:
                problems.append(f"{where}.{key}: expected a whole number from {low} to {high}")
    return problems


def new_state(
    *,
    project_id: str,
    request_text: str,
    mode: str,
    detection: dict[str, Any],
    target: str,
    now: str,
    host: str | None = None,
    slug: str | None = None,
    backend: str = "none",
    push: bool = False,
    plan_source: dict[str, Any] | None = None,
    plan_only: bool = False,
    requester: str | None = None,
    language: str | None = None,
    timezone: str | None = None,
    merge_method: str | None = None,
    loop: dict[str, Any] | None = None,
    target_checks: str = "auto",
    policy: dict[str, Any] | None = None,
    workflow: dict[str, Any] | None = None,
    planning: dict[str, Any] | None = None,
    history: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The state of a run that has just been started.

    ``workflow`` says how a phase is brought up to date and how often a
    technical fault is tried again; without it neither happens by itself.

    ``policy`` is the snapshot of the settings the run was started with
    (``gvidanto.models``); without one the run gets the built-in policy.
    Only a run of an earlier schema has none.
    """
    state: dict[str, Any] = {
        "schema": SCHEMA,
        "project_id": project_id,
        "revision": 0,
        "created_at": now,
        "updated_at": now,
        "language": language,
        "timezone": timezone,
        "repo": {"host": host, "slug": slug, "target": target, "backend": backend, "push": push},
        "request": {
            "text": request_text,
            "plan_source": plan_source,
            "plan_only": plan_only,
            "requester": requester,
            "merge_method": merge_method,
            "target_checks": target_checks,
        },
        "mode": mode,
        "detection": detection,
        "prep": "SURVEY" if mode == "GOAL" else "PLAN",
        "survey": None,
        "questions": [],
        "grants": [],
        "agreed_checks": [],
        "plan": None,
        "plan_version": 0,
        "execution": {"current": None, "phases": {}},
        "wait": None,
        "operations": [],
        "lease": None,
        "pause_requested": False,
        "counters": {"survey_rounds": 0, "actions": 0},
        "views": {},
        # What the module's own views held before the last save, to know them after one that was cut off.
        "views_before": {},
        "loop_limits": loop_limits(loop),
        "issued": None,
        "limit": None,
        "answers": [],
        "wakeups": {"observed": 0, "last_at": None, "complete": True},
        "policy": copy.deepcopy(policy) if policy is not None else models.default_policy(),
        "recovery": models.new_recovery(),
        "workflow": dict(workflow) if workflow is not None else None,
        "technical": {},
        "planning": copy.deepcopy(planning) if planning is not None else new_planning(),
        "history": {**HISTORY_DEFAULTS, **(history or {})},
    }
    return validate_state(state)


# -- questions and grants ---------------------------------------------------


def open_questions(state: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in state["questions"] if item["status"] == "open"]


def find_question(state: dict[str, Any], question_id: str) -> dict[str, Any] | None:
    for item in state["questions"]:
        if item["id"] == question_id:
            return item
    return None


def grant_for(state: dict[str, Any], kind: str) -> dict[str, Any] | None:
    """The latest decision of the owner about one right, or ``None``."""
    found = None
    for item in state["grants"]:
        if item["kind"] == kind:
            found = item
    return found


def is_granted(state: dict[str, Any], kind: str, *, now: str | None = None) -> bool:
    """True only for an explicit grant that has not expired.

    Without ``now`` a grant with an expiry time is treated as expired: a
    caller that cannot say what time it is cannot rely on it.
    """
    grant = grant_for(state, kind)
    if grant is None or grant["decision"] != "granted":
        return False
    expires = grant.get("expires_at")
    if expires is None:
        return True
    if now is None:
        return False
    try:
        # Compared as moments: two spellings of a time do not sort as text.
        return parse_time(now) < parse_time(expires)
    except (TypeError, ValueError):
        return False


# -- plan and execution -----------------------------------------------------


def phase_ids(state: dict[str, Any]) -> list[str]:
    plan = state.get("plan")
    return [phase["id"] for phase in plan["phases"]] if plan else []


def phase_plan(state: dict[str, Any], phase_id: str) -> dict[str, Any]:
    plan = state.get("plan")
    for phase in plan["phases"] if plan else []:
        if phase["id"] == phase_id:
            return phase
    raise StateError(f"the plan has no phase {phase_id!r}")


def phase_exec(state: dict[str, Any], phase_id: str) -> dict[str, Any]:
    """The execution record of a phase; it is created on first use."""
    phase_plan(state, phase_id)
    phases = state["execution"]["phases"]
    if phase_id not in phases:
        phases[phase_id] = new_phase_exec()
    return phases[phase_id]


def current_phase(state: dict[str, Any]) -> str | None:
    return state["execution"]["current"]


def next_phase(state: dict[str, Any]) -> str | None:
    """The first phase of the plan that is not done, in plan order."""
    phases = state["execution"]["phases"]
    for phase_id in phase_ids(state):
        if phases.get(phase_id, {}).get("stage") != "DONE":
            return phase_id
    return None


def phase_branch(project_id: str, phase_id: str) -> str:
    """The single branch of a phase. Its name follows from the identifiers."""
    return f"gvidanto/{project_id}/{phase_id.lower()}"


# -- waiting ----------------------------------------------------------------


def set_wait(
    state: dict[str, Any],
    wait_state: str,
    *,
    now: str,
    observation: str,
    next_step: str,
    wake: str = "manual",
    actor: str | None = None,
    deadline: str | None = None,
) -> None:
    """Record why nothing happens now, who acts next and what continues the run.

    ``since`` is kept while the same wait state lasts, so that the length
    of a wait stays visible. ``actor`` follows the wait state unless it is
    named; ``deadline`` is the end of a bounded wait.
    """
    if wait_state not in WAIT_STATES:
        raise StateError(f"unknown wait state: {wait_state!r}")
    actor = _WAIT_ACTOR.get(wait_state, "owner") if actor is None else actor
    if actor not in WAIT_ACTORS:
        raise StateError(f"unknown actor of a wait: {actor!r}")
    previous = state.get("wait")
    since = previous["since"] if previous and previous["state"] == wait_state else now
    state["wait"] = {
        "state": wait_state,
        "since": since,
        "observation": observation,
        "next_step": next_step,
        "wake": wake,
        "actor": actor,
        "deadline": deadline,
    }


def clear_wait(state: dict[str, Any]) -> None:
    state["wait"] = None


# -- validation -------------------------------------------------------------


def _type_name(expected: Any) -> str:
    if isinstance(expected, tuple):
        return " or ".join("null" if item is type(None) else item.__name__ for item in expected)
    return expected.__name__


def _is(value: Any, expected: Any) -> bool:
    if isinstance(value, bool) and expected is int:
        return False
    return isinstance(value, expected)


def _keys(problems: list[str], where: str, value: dict[str, Any], expected: set[str]) -> bool:
    missing = sorted(expected - set(value))
    unknown = sorted(str(key) for key in set(value) - expected)
    if missing:
        problems.append(f"{where}: missing {', '.join(missing)}")
    if unknown:
        problems.append(f"{where}: unknown {', '.join(unknown)}")
    return not missing and not unknown


def _optional_text(problems: list[str], where: str, value: Any) -> None:
    if value is not None and not isinstance(value, str):
        problems.append(f"{where}: expected text or null")


def _check_question(problems: list[str], where: str, item: Any) -> None:
    if not isinstance(item, dict):
        problems.append(f"{where}: expected an object")
        return
    if not _keys(problems, where, item, _QUESTION_KEYS):
        return
    if not isinstance(item["id"], str) or not item["id"]:
        problems.append(f"{where}.id: expected text")
    if item["kind"] not in QUESTION_KINDS:
        problems.append(f"{where}.kind: expected one of {', '.join(QUESTION_KINDS)}")
    if item["kind"] == "permission":
        if item["permission"] not in PERMISSION_KINDS:
            problems.append(f"{where}.permission: unknown right")
    elif item["permission"] is not None:
        problems.append(f"{where}.permission: only a permission question names a right")
    if not isinstance(item["text"], str) or not item["text"].strip():
        problems.append(f"{where}.text: expected text")
    if not isinstance(item["options"], list):
        problems.append(f"{where}.options: expected a list")
    else:
        for index, option in enumerate(item["options"]):
            if not isinstance(option, dict) or set(option) != {"id", "text", "consequence"}:
                problems.append(f"{where}.options[{index}]: expected id, text and consequence")
            elif not all(isinstance(part, str) for part in option.values()):
                problems.append(f"{where}.options[{index}]: id, text and consequence are texts")
    _optional_text(problems, f"{where}.recommended", item["recommended"])
    _optional_text(problems, f"{where}.reason", item["reason"])
    if not isinstance(item["material"], bool):
        problems.append(f"{where}.material: expected true or false")
    if not _is(item["round"], int) or item["round"] < 0:
        problems.append(f"{where}.round: expected a number")
    answer = item["answer"]
    if item["status"] == "open":
        if answer is not None:
            problems.append(f"{where}: an open question has no answer")
    elif item["status"] == "resolved":
        if not isinstance(answer, dict) or set(answer) != _ANSWER_KEYS:
            problems.append(f"{where}.answer: expected {', '.join(sorted(_ANSWER_KEYS))}")
        else:
            if not isinstance(answer["quote"], str) or not answer["quote"].strip():
                problems.append(f"{where}.answer.quote: the owner's words are required")
            if not isinstance(answer["delegated"], bool):
                problems.append(f"{where}.answer.delegated: expected true or false")
            elif answer["delegated"] and item["kind"] == "permission":
                problems.append(f"{where}.answer: a right cannot be delegated")
            if not is_time(answer["at"]):
                problems.append(f"{where}.answer.at: expected a time")
            _optional_text(problems, f"{where}.answer.choice", answer["choice"])
            _optional_text(problems, f"{where}.answer.text", answer["text"])
    else:
        problems.append(f"{where}.status: expected open or resolved")


def _check_grant(problems: list[str], where: str, item: Any, project_id: Any) -> None:
    if not isinstance(item, dict):
        problems.append(f"{where}: expected an object")
        return
    if not _keys(problems, where, item, _GRANT_KEYS):
        return
    if item["kind"] not in PERMISSION_KINDS:
        problems.append(f"{where}.kind: unknown right")
    if item["decision"] not in GRANT_DECISIONS:
        problems.append(f"{where}.decision: expected granted or refused")
    scope = item["scope"]
    if not isinstance(scope, dict) or set(scope) != {"project_id", "repo", "branch"}:
        problems.append(f"{where}.scope: expected project_id, repo and branch")
    elif scope["project_id"] != project_id:
        problems.append(f"{where}.scope: a decision made for another task does not apply here")
    else:
        _optional_text(problems, f"{where}.scope.repo", scope["repo"])
        if not isinstance(scope["branch"], str) or not scope["branch"]:
            problems.append(f"{where}.scope.branch: expected a branch name")
    if not isinstance(item["quote"], str) or not item["quote"].strip():
        problems.append(f"{where}.quote: the owner's words are required")
    if not is_time(item["at"]):
        problems.append(f"{where}.at: expected a time")
    if item["expires_at"] is not None and not is_time(item["expires_at"]):
        problems.append(f"{where}.expires_at: expected a time or null")
    _optional_text(problems, f"{where}.question_id", item["question_id"])


def _check_phase_exec(problems: list[str], where: str, item: Any) -> None:
    if not isinstance(item, dict):
        problems.append(f"{where}: expected an object")
        return
    if not _keys(problems, where, item, _PHASE_EXEC_KEYS):
        return
    if item["stage"] not in PHASE_STAGES:
        problems.append(f"{where}.stage: unknown stage")
    for key in ("branch", "worktree", "base_sha", "head_sha", "review_run"):
        _optional_text(problems, f"{where}.{key}", item[key])
    if item["pr"] is not None and (not _is(item["pr"], int) or item["pr"] < 1):
        problems.append(f"{where}.pr: expected a pull-request number or null")
    for key in ("round", "fix_rounds"):
        if not _is(item[key], int) or item[key] < 0:
            problems.append(f"{where}.{key}: expected a number")
    for key in ("commits", "verifications", "reviews", "open_findings"):
        if not isinstance(item[key], list):
            problems.append(f"{where}.{key}: expected a list")
    if item["pending_fix"] is not None and not isinstance(item["pending_fix"], dict):
        problems.append(f"{where}.pending_fix: expected an object or null")
    merge = item["merge"]
    if merge is not None and not isinstance(merge, dict):
        problems.append(f"{where}.merge: expected an object or null")
    elif merge is not None and _keys(problems, f"{where}.merge", merge, _MERGE_KEYS):
        for key in ("head", "base"):
            if not isinstance(merge[key], str) or not merge[key]:
                problems.append(f"{where}.merge.{key}: expected a commit")
        if merge["method"] is not None and merge["method"] not in MERGE_METHODS:
            problems.append(f"{where}.merge.method: expected one of {', '.join(MERGE_METHODS)} or null")
        _optional_text(problems, f"{where}.merge.merge_sha", merge["merge_sha"])
        if merge["merged_at"] is not None and not is_time(merge["merged_at"]):
            problems.append(f"{where}.merge.merged_at: expected a time or null")
        if not isinstance(merge["external"], bool):
            problems.append(f"{where}.merge.external: expected true or false")
    checked = item["post_merge"]
    if checked is not None and not isinstance(checked, dict):
        problems.append(f"{where}.post_merge: expected an object or null")
    elif checked is not None and _keys(problems, f"{where}.post_merge", checked, _POST_MERGE_KEYS):
        if checked["status"] not in ("PASS", "FAIL", "ABSENT"):
            problems.append(f"{where}.post_merge.status: expected PASS, FAIL or ABSENT")
        if not is_time(checked["at"]):
            problems.append(f"{where}.post_merge.at: expected a time")
        if not isinstance(checked["checks"], list):
            problems.append(f"{where}.post_merge.checks: expected a list")
        for key in ("target_sha", "file", "reason"):
            _optional_text(problems, f"{where}.post_merge.{key}", checked[key])
    if item["stage"] in ("MERGING", "POST_MERGE") and merge is None:
        problems.append(f"{where}: a phase that is merged or being merged records its merge")
    _check_loop(problems, f"{where}.loop", item["loop"])
    _check_disputes(problems, f"{where}.disputes", item["disputes"])
    waiting = item["waiting"]
    if waiting is not None and not isinstance(waiting, dict):
        problems.append(f"{where}.waiting: expected an object or null")
    elif waiting is not None and _keys(problems, f"{where}.waiting", waiting, _WAITING_KEYS):
        if waiting["kind"] not in PHASE_WAITS:
            problems.append(f"{where}.waiting.kind: expected one of {', '.join(PHASE_WAITS)}")
        for key in ("since", "deadline"):
            if not is_time(waiting[key]):
                problems.append(f"{where}.waiting.{key}: expected a time")
        if is_time(waiting["since"]) and is_time(waiting["deadline"]) and seconds_between(
            waiting["since"], waiting["deadline"]
        ) < 0:
            problems.append(f"{where}.waiting.deadline: expected a time not before the start of the wait")
        if not _is(waiting["rechecks"], int) or waiting["rechecks"] < 0:
            problems.append(f"{where}.waiting.rechecks: expected a number from 0")
    _check_routing(problems, f"{where}.routing", item["routing"])
    accepted = item["accepted"]
    if accepted is not None and not (isinstance(accepted, dict) and set(accepted) == _ACCEPTED_KEYS):
        problems.append(f"{where}.accepted: expected null or an object with {', '.join(sorted(_ACCEPTED_KEYS))}")
    elif accepted is not None and (
        accepted["stop"] not in ("target_unconfirmed", "checks_unreported") or not _is(accepted["n"], int) or accepted["n"] < 1
        or not isinstance(accepted["head"], str)
    ):
        problems.append(f"{where}.accepted: expected the stop, the number of an answer and the head it is about")
    if item["review_limit"] is not None and (not _is(item["review_limit"], int) or item["review_limit"] < 1):
        problems.append(f"{where}.review_limit: expected null or a number from 1")
    updates = item["updates"]
    if not isinstance(updates, dict):
        problems.append(f"{where}.updates: expected an object")
    elif _keys(problems, f"{where}.updates", updates, _UPDATES_KEYS):
        if not _is(updates["count"], int) or updates["count"] < 0:
            problems.append(f"{where}.updates.count: expected a number from 0")
        for key in ("active", "unchanged", "foreign", "held"):
            if updates[key] is not None and not isinstance(updates[key], dict):
                problems.append(f"{where}.updates.{key}: expected an object or null")
        for key in ("published", "merged_by"):
            _optional_text(problems, f"{where}.updates.{key}", updates[key])
        if updates["asked"] not in (None, "conflict", "updates"):
            problems.append(f"{where}.updates.asked: expected conflict, updates or null")
        if not isinstance(updates["analyses"], list) or not all(isinstance(one, dict) for one in updates["analyses"]):
            problems.append(f"{where}.updates.analyses: expected a list of objects")
        for key in ("target_failed", "kept"):
            if not isinstance(updates[key], list) or not all(isinstance(one, str) for one in updates[key]):
                problems.append(f"{where}.updates.{key}: expected a list of names")
    technical = item["technical"]
    if technical is not None and not isinstance(technical, dict):
        problems.append(f"{where}.technical: expected an object or null")
    elif technical is not None and _keys(problems, f"{where}.technical", technical, _TECHNICAL_KEYS):
        for key, low in (("round", 0), ("pass", 1), ("asked", 0), ("failures", 0)):
            if not _is(technical[key], int) or technical[key] < low:
                problems.append(f"{where}.technical.{key}: expected a number from {low}")
        if not isinstance(technical["avoid"], list) or any(name not in models.ALIASES for name in technical["avoid"]):
            problems.append(f"{where}.technical.avoid: expected a list of model aliases")
        _optional_text(problems, f"{where}.technical.evidence", technical["evidence"])
    if not isinstance(item["experiments"], list) or not all(isinstance(entry, dict) for entry in item["experiments"]):
        problems.append(f"{where}.experiments: expected a list of objects")
    voided = item["voided"]
    if voided is not None and not isinstance(voided, dict):
        problems.append(f"{where}.voided: expected an object or null")
    elif voided is not None and _keys(problems, f"{where}.voided", voided, _VOIDED_KEYS):
        for key in ("round", "free", "found"):
            if not _is(voided[key], int) or voided[key] < 0:
                problems.append(f"{where}.voided.{key}: expected a number from 0")
        if not isinstance(voided["findings"], list) or not all(
            isinstance(one, dict) and set(one) == _VOIDED_FINDING_KEYS and isinstance(one["sha"], str)
            and isinstance(one["given"], bool) and isinstance(one["about"], list) and all(isinstance(name, str) for name in one["about"])
            and isinstance(one["finding"], dict) and isinstance(one["finding"].get("id"), str)
            for one in voided["findings"]
        ):
            problems.append(f"{where}.voided.findings: expected a list of objects with "
                            f"{', '.join(sorted(_VOIDED_FINDING_KEYS))}")
    if item["stage"] == "DISPUTE" and not (isinstance(item["disputes"], dict) and item["disputes"].get("pending")):
        problems.append(f"{where}: a phase in DISPUTE records the open dispute")
    if item["stage"] == "ANALYZE" and not (isinstance(item["loop"], dict) and item["loop"].get("analysis")):
        problems.append(f"{where}: a phase in ANALYZE records the requested analysis")


def _check_routing(problems: list[str], where: str, plan: Any) -> None:
    if plan is None:
        return
    if not isinstance(plan, dict):
        problems.append(f"{where}: expected an object or null")
        return
    if not _keys(problems, where, plan, _ROUTING_KEYS):
        return
    if plan["risk"] not in risk.RISKS:
        problems.append(f"{where}.risk: expected one of {', '.join(risk.RISKS)}")
    if not _is(plan["round"], int) or plan["round"] < 1:
        problems.append(f"{where}.round: expected a number from 1")
    if not _is(plan["passes"], int) or plan["passes"] not in (1, 2):
        problems.append(f"{where}.passes: expected 1 or 2")
    for key in ("files", "lines"):
        if not _is(plan[key], int) or plan[key] < 0:
            problems.append(f"{where}.{key}: expected a number from 0")
    for key in ("base_sha", "head_sha"):
        if not isinstance(plan[key], str) or not plan[key]:
            problems.append(f"{where}.{key}: expected a commit")
    if not isinstance(plan["reasons"], list) or not plan["reasons"] or not all(
        isinstance(item, dict) and set(item) == {"code", "files", "count"}
        and isinstance(item["code"], str) and item["code"] in risk.REASONS
        and isinstance(item["files"], list) and all(isinstance(path, str) for path in item["files"])
        and _is(item["count"], int) and item["count"] >= len(item["files"])
        for item in plan["reasons"]
    ):
        problems.append(f"{where}.reasons: expected reasons with a known code, the files and their count")
    if not isinstance(plan["authors"], list) or not all(
        isinstance(item, dict) and set(item) == {"model", "basis"} and item["model"] in models.ALIASES
        and item["basis"] in ("reported", "named") for item in plan["authors"]
    ):
        problems.append(f"{where}.authors: expected model aliases, each reported or named")


def _check_loop(problems: list[str], where: str, loop: Any) -> None:
    if not isinstance(loop, dict):
        problems.append(f"{where}: expected an object")
        return
    if not _keys(problems, where, loop, _LOOP_KEYS):
        return
    for key in ("unsuccessful", "since_analysis", "owner_rounds"):
        if not _is(loop[key], int) or loop[key] < 0:
            problems.append(f"{where}.{key}: expected a number from 0")
    since, rounds, unsuccessful = loop["owner_since"], loop["owner_rounds"], loop["unsuccessful"]
    if since is not None and (not _is(since, int) or since < 0):
        problems.append(f"{where}.owner_since: expected null or a number from 0")
    elif _is(rounds, int) and (since is None) != (rounds == 0):
        problems.append(f"{where}.owner_since: expected a number exactly when the owner granted a round")
    elif since is not None and _is(unsuccessful, int) and since > unsuccessful:
        problems.append(f"{where}.owner_since: more than the unsuccessful rounds")
    for key in ("failures", "methods", "analyses"):
        if not isinstance(loop[key], list) or not all(isinstance(entry, dict) for entry in loop[key]):
            problems.append(f"{where}.{key}: expected a list of objects")
    streaks = loop["streaks"]
    if not isinstance(streaks, dict) or not all(
        isinstance(entry, dict) and _is(entry.get("count"), int) and entry["count"] >= 1 for entry in streaks.values()
    ):
        problems.append(f"{where}.streaks: expected an object of counts from 1")
    if loop["analysis"] is not None and not isinstance(loop["analysis"], dict):
        problems.append(f"{where}.analysis: expected an object or null")


def _check_disputes(problems: list[str], where: str, disputes: Any) -> None:
    if not isinstance(disputes, dict):
        problems.append(f"{where}: expected an object")
        return
    if not _keys(problems, where, disputes, _DISPUTE_KEYS):
        return
    if disputes["pending"] is not None and not isinstance(disputes["pending"], dict):
        problems.append(f"{where}.pending: expected an object or null")
    for key in ("results", "contested"):
        if not isinstance(disputes[key], list) or not all(isinstance(entry, dict) for entry in disputes[key]):
            problems.append(f"{where}.{key}: expected a list of objects")
    if not _is(disputes["count"], int) or disputes["count"] < 0:
        problems.append(f"{where}.count: expected a number from 0")


def _check_planning(problems: list[str], planning: Any, prep: Any) -> None:
    if not _keys(problems, "planning", planning, _PLANNING_KEYS):
        return
    if planning["mode"] not in PLAN_MODES:
        problems.append(f"planning.mode: expected one of {', '.join(PLAN_MODES)}")
    for key in ("review", "evidence", "ordered"):
        if not isinstance(planning[key], bool):
            problems.append(f"planning.{key}: expected true or false")
    if planning["stage"] not in PLANNING_STAGES:
        problems.append("planning.stage: expected review, dispute or null")
    elif (planning["stage"] is None) == (prep == "COVERAGE"):
        problems.append("planning.stage: an agent checks the plan exactly in the stage COVERAGE")
    if not _is(planning["corrections"], int) or planning["corrections"] < 0:
        problems.append("planning.corrections: expected a number from 0")
    for key in ("asked", "gaps", "reviews", "versions"):
        if not isinstance(planning[key], list) or not all(isinstance(item, dict) for item in planning[key]):
            problems.append(f"planning.{key}: expected a list of objects")
            return
    for index, item in enumerate(planning["asked"]):
        if set(item) != {"id", "about"} or not isinstance(item["id"], str) or item["about"] not in _ASKED_ABOUT:
            problems.append(f"planning.asked[{index}]: expected id and about")
    for index, item in enumerate(planning["versions"]):
        where = f"planning.versions[{index}]"
        if not _keys(problems, where, item, _VERSION_KEYS):
            continue
        if not _is(item["version"], int) or item["version"] < 1:
            problems.append(f"{where}.version: expected a number from 1")
        if not is_time(item["at"]):
            problems.append(f"{where}.at: expected a time")
        if item["actor"] not in _VERSION_ACTORS:
            problems.append(f"{where}.actor: expected one of {', '.join(_VERSION_ACTORS)}")
        for key in ("reason", "digest"):
            if not isinstance(item[key], str) or not item[key]:
                problems.append(f"{where}.{key}: expected text")
        _optional_text(problems, f"{where}.approval", item["approval"])
        if (item["actor"] == "owner") != (item["approval"] is not None):
            problems.append(f"{where}.approval: the words of the owner go with a version of the owner, and only there")
        for key in ("impact", "rechecks"):
            if not isinstance(item[key], list):
                problems.append(f"{where}.{key}: expected a list")


def _check_plan(problems: list[str], plan: dict[str, Any]) -> None:
    """Only what the helpers of this module rely on; ``plan.py`` checks the rest."""
    phases = plan.get("phases")
    if not isinstance(phases, list):
        problems.append("plan.phases: expected a list")
        return
    seen: set[str] = set()
    for index, phase in enumerate(phases):
        identifier = phase.get("id") if isinstance(phase, dict) else None
        if not is_phase_id(identifier):
            problems.append(f"plan.phases[{index}].id: expected a phase identifier")
        elif identifier.lower() in seen:
            # The branch and, on some file systems, the directory ignore case.
            problems.append(f"plan.phases[{index}].id: {identifier!r} is used twice")
        else:
            seen.add(identifier.lower())


def is_owner_id(value: Any) -> bool:
    """Whether ``value`` can name a manager: a session identifier or a generated one."""
    return isinstance(value, str) and bool(_OWNER.match(value))


def is_operation_key(value: Any) -> bool:
    return isinstance(value, str) and bool(_OPERATION_KEY.match(value))


def _check_operation(problems: list[str], where: str, item: Any, seen: set[str]) -> None:
    if not isinstance(item, dict):
        problems.append(f"{where}: expected an object")
        return
    if not _keys(problems, where, item, _OPERATION_KEYS):
        return
    if not is_operation_key(item["key"]):
        problems.append(f"{where}.key: not an operation key")
    elif item["key"] in seen:
        problems.append(f"{where}.key: {item['key']!r} is used twice")
    else:
        seen.add(item["key"])
    if item["kind"] not in OPERATION_KINDS:
        problems.append(f"{where}.kind: unknown operation")
    if item["status"] not in OPERATION_STATUSES:
        problems.append(f"{where}.status: unknown status")
    _optional_text(problems, f"{where}.phase_id", item["phase_id"])
    _optional_text(problems, f"{where}.error", item["error"])
    if not isinstance(item["intent"], dict):
        problems.append(f"{where}.intent: expected an object")
    if item["result"] is not None and not isinstance(item["result"], dict):
        problems.append(f"{where}.result: expected an object or null")
    if not _is(item["attempts"], int) or item["attempts"] < 1:
        problems.append(f"{where}.attempts: expected a number from 1")
    if not is_time(item["intended_at"]):
        problems.append(f"{where}.intended_at: expected a time")
    if item["finished_at"] is not None and not is_time(item["finished_at"]):
        problems.append(f"{where}.finished_at: expected a time or null")
    if item["status"] == "done" and item["result"] is None:
        problems.append(f"{where}: an operation that is done has a result")
    if item["status"] in ("done", "failed") and item["finished_at"] is None:
        problems.append(f"{where}: an operation that ended has the time it ended")


def _check_answer(problems: list[str], where: str, item: Any, number: int, phases: Any) -> None:
    if not isinstance(item, dict):
        problems.append(f"{where}: expected an object")
        return
    if not _keys(problems, where, item, _OWNER_ANSWER_KEYS):
        return
    if item["n"] != number or not _is(item["n"], int):
        problems.append(f"{where}.n: expected {number}")
    if not isinstance(item["phase"], str) or not isinstance(phases, dict) or item["phase"] not in phases:
        problems.append(f"{where}.phase: expected a phase of the run")
    if item["stop"] not in ANSWER_STOPS:
        problems.append(f"{where}.stop: expected one of {', '.join(ANSWER_STOPS)}")
    elif item["choice"] not in STOP_CHOICES[item["stop"]]:
        problems.append(f"{where}.choice: expected one of {', '.join(STOP_CHOICES[item['stop']])}")
    for key in ("quote", "observation"):
        if not isinstance(item[key], str) or not item[key].strip():
            problems.append(f"{where}.{key}: expected text")
    if not _is(item["revision"], int) or item["revision"] < 0:
        problems.append(f"{where}.revision: expected a number from 0")
    if not is_time(item["at"]):
        problems.append(f"{where}.at: expected a time")


def _check_lease(problems: list[str], lease: Any) -> None:
    if lease is None:
        return
    if not _keys(problems, "lease", lease, _LEASE_KEYS):
        return
    if not _is(lease["generation"], int) or lease["generation"] < 1:
        problems.append("lease.generation: expected a number from 1")
    if lease["owner"] is None:
        # Released: the generation stays, so that a later holder gets a higher one.
        return
    if not is_owner_id(lease["owner"]):
        problems.append("lease.owner: not a manager identifier")
    for key in ("acquired_at", "renewed_at", "expires_at"):
        if not is_time(lease[key]):
            problems.append(f"lease.{key}: expected a time")


#: The reason of the stop an earlier version made at a disputed finding, and what continues it now.
EARLIER_DISPUTE_STOP = "dispute handling is not part of this version"
EARLIER_DISPUTE_NEXT = (
    "This version settles a disputed finding with a fresh expert. Resume asks the Implementer for the fix "
    "again; a finding it still disputes goes to an expert, who decides by evidence."
)

#: The reason of the stop P2 made where the merge gate allowed a merge, and what continues it now.
EARLIER_MERGE_STOP = "the merge gate allows the merge, but merging is not part of this version"
EARLIER_MERGE_SEEN = "an earlier version, which did not merge, stopped where the merge gate allowed the merge"
EARLIER_MERGE_NEXT = (
    "An earlier version stopped here because it did not merge. This version merges: resume asks the merge gate "
    "again on fresh facts and, when it allows the merge, merges the pull request once at the reviewed head."
)


def _loop_of_schema_4() -> dict[str, Any]:
    return {key: item for key, item in new_loop().items() if key not in ("owner_rounds", "owner_since")}


def upgrade(value: Any) -> Any:
    """A stored state in the form this version reads.

    Schema 1 had no operation journal and no lease; both start empty.
    Schema 2 had no merge: every phase record gets an empty merge and
    post-merge record, and the request names no merge method; a run that P2
    stopped where the merge gate allowed a merge, because P2 did not merge,
    gets a stop that says that ``resume`` now merges. Schema 3 had
    no loop protection, disputes or wait records: the run gets the default
    loop limits, no issued action and no recorded limit, and every phase an
    empty loop and dispute record. A run that an earlier version stopped at a
    disputed finding (a stop without a way on) gets a stop that ``resume``
    ends: the Implementer is asked again. A pause of an earlier version kept
    the revision of the action it waits for as ``paused_from``; it becomes
    ``held_from`` and ``held_at``. Schema 4 had no answers of the owner:
    the run gets an empty list, and every loop record no rounds granted by
    the owner (``owner_rounds`` 0) and no count recorded at the owner's last
    ``fix`` (``owner_since`` ``None``). Schema 5 named neither who acts on a
    wait nor a deadline, kept no wait of a phase and counted no wake-up: a
    stored wait gets the actor of its state and no deadline, every phase no
    wait, and the count of wake-ups starts at zero, marked as incomplete.
    Schema 6 had no model policy and no record of models passed over: the
    run gets no policy (``None``: no model is named for an agent and a usage
    limit is left only by ``resume``, as before) and an empty record; a
    recorded limit covers an unknown scope and was recorded by the owner.
    Schema 7 routed no review by risk and had no limit of review rounds: a
    policy gets no review part (``None``), so the run goes on with the format,
    the order and the loop limits it was started with, and every phase no
    routing and no granted round.
    Anything else is returned as it is, for :func:`validate_state` to judge.
    """
    if isinstance(value, dict) and value.get("schema") == 1 and "operations" not in value and "lease" not in value:
        value = dict(value)
        value["schema"] = 2
        value["operations"] = []
        value["lease"] = None
    if isinstance(value, dict) and value.get("schema") == 2:
        request, execution = value.get("request"), value.get("execution")
        phases = execution.get("phases") if isinstance(execution, dict) else None
        if (
            isinstance(request, dict)
            and "merge_method" not in request
            and isinstance(phases, dict)
            and all(isinstance(item, dict) and "merge" not in item and "post_merge" not in item
                    for item in phases.values())
        ):
            value = dict(value)
            value["schema"] = 3
            value["request"] = {**request, "merge_method": None}
            value["execution"] = {
                **execution,
                "phases": {key: {**item, "merge": None, "post_merge": None} for key, item in phases.items()},
            }
            wait, counters = value.get("wait"), value.get("counters")
            if (
                isinstance(wait, dict)
                and wait.get("state") == "BLOCKED"
                and isinstance(wait.get("observation"), str)
                and wait["observation"].startswith(EARLIER_MERGE_STOP)
                and isinstance(counters, dict)
            ):
                # P2 never merged and said so in its stop; this version merges once the gate
                # allows it again (review round 4 of P3, F5).
                observation = EARLIER_MERGE_SEEN + wait["observation"][len(EARLIER_MERGE_STOP):]
                value["wait"] = {**wait, "observation": observation, "next_step": EARLIER_MERGE_NEXT}
                value["counters"] = {**counters, "recheck": 1}
    if isinstance(value, dict) and value.get("schema") == 3:
        execution = value.get("execution")
        phases = execution.get("phases") if isinstance(execution, dict) else None
        if (
            not {"loop_limits", "issued", "limit"} & set(value)
            and isinstance(phases, dict)
            and all(isinstance(item, dict) and "loop" not in item and "disputes" not in item
                    for item in phases.values())
        ):
            value = dict(value)
            value["schema"] = 4
            value["loop_limits"] = dict(_LOOP_DEFAULTS_BEFORE_8)
            value["issued"] = None
            value["limit"] = None
            value["execution"] = {
                **execution,
                # Schema 4 had no rounds granted by the owner; the step to 5 adds them.
                "phases": {key: {**item, "loop": _loop_of_schema_4(), "disputes": new_disputes()}
                           for key, item in phases.items()},
            }
            wait, counters = value.get("wait"), value.get("counters")
            if (
                isinstance(wait, dict)
                and wait.get("state") == "BLOCKED"
                and isinstance(wait.get("observation"), str)
                and wait["observation"].startswith(EARLIER_DISPUTE_STOP)
                and isinstance(counters, dict)
            ):
                # An earlier version stopped at every disputed finding and had no
                # way on. This one settles a dispute with a fresh expert: resume
                # asks the Implementer for the fix again (review round 2 of P3, F5).
                value["wait"] = {**wait, "next_step": EARLIER_DISPUTE_NEXT}
                value["counters"] = {**counters, "recheck": 1}
            counters = value.get("counters")
            held = counters.get("paused_from") if isinstance(counters, dict) else None
            if isinstance(held, int) and not isinstance(held, bool):
                # An earlier version kept the revision of the action a paused run waits for
                # as ``paused_from``, saved with the pause one revision later. This one keeps
                # ``held_from`` and ``held_at``, the revision after the record (review round 3
                # of P3, F5): the result of that action is still taken once.
                counters = {key: item for key, item in counters.items() if key != "paused_from"}
                if "held_from" not in counters and "held_at" not in counters:
                    counters.update(held_from=held, held_at=held + 1)
                value["counters"] = counters
    if isinstance(value, dict) and value.get("schema") == 4:
        execution = value.get("execution")
        phases = execution.get("phases") if isinstance(execution, dict) else None
        if "answers" not in value and isinstance(phases, dict) and all(
            isinstance(item, dict)
            and isinstance(item.get("loop"), dict)
            and "owner_rounds" not in item["loop"]
            and "owner_since" not in item["loop"]
            and "owner_extends" not in item["loop"]
            for item in phases.values()
        ):
            value = dict(value)
            value["schema"] = 5
            value["answers"] = []
            value["execution"] = {
                **execution,
                "phases": {
                    key: {**item, "loop": {"owner_rounds": 0, "owner_since": None, **item["loop"]}}
                    for key, item in phases.items()
                },
            }
    if isinstance(value, dict) and value.get("schema") == 5:
        execution, wait, request = value.get("execution"), value.get("wait"), value.get("request")
        phases = execution.get("phases") if isinstance(execution, dict) else None
        if (
            "wakeups" not in value
            and isinstance(request, dict)
            and "target_checks" not in request
            and isinstance(phases, dict)
            and all(isinstance(item, dict) and "waiting" not in item for item in phases.values())
            and (wait is None or (isinstance(wait, dict) and not {"actor", "deadline"} & set(wait)))
        ):
            value = dict(value)
            value["schema"] = 6
            # Nothing is guessed about the past: wake-ups before this version were not counted.
            value["wakeups"] = {"observed": 0, "last_at": None, "complete": False}
            # An earlier run never waited for the remote checks of a merge commit: it goes on as it was started.
            value["request"] = {**request, "target_checks": "auto"}
            value["execution"] = {**execution, "phases": {key: {**item, "waiting": None} for key, item in phases.items()}}
            if wait is not None:
                # A damaged state may hold anything here; what it is, the validation says.
                was = wait.get("state")
                actor = _WAIT_ACTOR.get(was, "owner") if isinstance(was, str) else "owner"
                value["wait"] = {**wait, "actor": actor, "deadline": None}
    if isinstance(value, dict) and value.get("schema") == 6:
        limit = value.get("limit")
        if (
            not {"policy", "recovery"} & set(value)
            and (limit is None or (isinstance(limit, dict) and not {"scope", "source", "session"} & set(limit)))
        ):
            value = dict(value)
            value["schema"] = 7
            # Nothing is added to a run under way: it names no model and recovers from no limit by itself.
            value["policy"] = None
            value["recovery"] = {key: item for key, item in models.new_recovery().items()
                                 if key not in ("since", "step", "issue", "waited")}  # those came with schema 9
            if limit is not None:
                value["limit"] = {**limit, "scope": "unknown", "source": "owner", "session": None}
    if isinstance(value, dict) and value.get("schema") == 7:
        execution, policy = value.get("execution"), value.get("policy")
        phases = execution.get("phases") if isinstance(execution, dict) else None
        if (
            isinstance(phases, dict)
            and all(isinstance(item, dict) and not {"routing", "review_limit"} & set(item) for item in phases.values())
            and (policy is None or (isinstance(policy, dict) and "review" not in policy))
        ):
            value = dict(value)
            value["schema"] = 8
            # A run under way keeps how it reviews: nothing is routed, no round is limited beyond its loop limits.
            if policy is not None:
                value["policy"] = {**policy, "review": None}
            value["execution"] = {
                **execution,
                "phases": {key: {**item, "routing": None, "review_limit": None} for key, item in phases.items()},
            }
    if isinstance(value, dict) and value.get("schema") == 8:
        value = _to_schema_9(value)
    elif isinstance(value, dict) and value.get("schema") == 9 and "views_before" not in value:
        value = {**value, "views_before": {}}  # a run of the first candidate of 0.5.0, which knew no such field
    return value


def _to_schema_9(value: dict[str, Any]) -> dict[str, Any]:
    """A run of version 0.4.0 as version 0.5.0 reads it. A run under way gets no new behaviour it did not ask for.

    A state that already holds a field of schema 9, or is damaged, is
    returned as it is: the validation then says what is wrong.
    """
    execution = value.get("execution")
    phases = execution.get("phases") if isinstance(execution, dict) else None
    if (
        not isinstance(phases, dict) or {"workflow", "technical", "views_before"} & set(value)
        or not all(isinstance(item, dict) and "updates" not in item for item in phases.values())
    ):
        return value
    policy, recovery = value.get("policy"), value.get("recovery")
    rules = policy.get("recovery") if isinstance(policy, dict) else None
    added = {"intervals", "long_interval_minutes", "max_wait_days", "reset_margin_minutes"}
    if {"planning", "history"} & set(value) or isinstance(rules, dict) and added & set(rules) or isinstance(recovery, dict) and (
        {"since", "step", "issue", "waited"} & set(recovery)
    ) or any({"accepted", "technical", "experiments", "voided"} & set(item) for item in phases.values()) or (
        isinstance(policy, dict) and "expert" in policy
    ):
        return value
    if isinstance(policy, dict) and isinstance(rules, dict):
        # A run under way keeps when it tries a limit again: one waiting time, a fixed number of times.
        value = {**value, "policy": {**policy, "recovery": {
            **rules, "intervals": None,
            "long_interval_minutes": models.RECOVERY_DEFAULTS["long_interval_minutes"],
            "max_wait_days": models.RECOVERY_DEFAULTS["max_wait_days"], "reset_margin_minutes": 0,
        }}}
    if isinstance(recovery, dict):
        skipped = recovery.get("skipped")
        if isinstance(skipped, dict):
            skipped = {
                key: {**item, "resets": 0, "began": None, "regular": None, "waited": 0}
                if isinstance(item, dict) and not {"resets", "began", "regular", "waited"} & set(item) else item
                for key, item in skipped.items()
            }
        value = {**value, "recovery": {
            **recovery, "skipped": skipped, "since": None, "step": 0, "issue": None, "waited": 0,
        }}
    moved = {}
    for key, item in phases.items():
        merge, after = item.get("merge"), item.get("post_merge")
        moved[key] = {
            **item,
            "accepted": None,
            "updates": new_updates(),
            "technical": None,
            "experiments": [],
            "voided": None,
            **({"merge": {**merge, "accepted": None}} if isinstance(merge, dict) else {}),
            # What an earlier version saw on the merge commit is in the journal; nothing is guessed here.
            **({"post_merge": {**after, "target_checks": None}} if isinstance(after, dict) else {}),
        }
    if isinstance(policy, dict):
        value = {**value, "policy": {**value["policy"], "expert": None}}  # disputes are settled as before
    # A plan made before is not checked again, and its phases are verified as they were started.
    planning = new_planning(review=False, evidence=False)
    planning["ordered"] = value.get("prep") in ("EXEC", "DONE")
    # The history of a run under way stays in this checkout: nobody was asked about a branch. Whether its
    # records were accepted in a public repository was not recorded, so it counts as not given.
    return {**value, "schema": 9, "execution": {**execution, "phases": moved}, "planning": planning,
            # No branch is updated and no fault is tried again by itself: the owner was not asked.
            "workflow": None, "technical": {}, "views_before": {},
            "history": dict(HISTORY_DEFAULTS)}


def validate_state(value: Any) -> dict[str, Any]:
    """Return ``value`` when it is a well-formed state; raise otherwise.

    Every problem is reported at once (``ValidationError.problems``).
    """
    if not isinstance(value, dict):
        raise ValidationError("the state is not an object", problems=["expected an object"])
    problems: list[str] = []
    found = value.get("schema")
    if isinstance(found, int) and not isinstance(found, bool) and found > SCHEMA:
        # Said before the fields are compared: a later schema has fields this version does not know,
        # and "unknown field" would hide the reason.
        raise ValidationError(
            "the state was saved by a later version of Gvidanto",
            problems=[f"schema: this version reads schema {SCHEMA}, found {found}; update the plugin and start a new session"],
        )
    if not _keys(problems, "state", value, set(_TOP_LEVEL)):
        raise ValidationError("the state has the wrong fields", problems=problems)
    for key, expected in _TOP_LEVEL.items():
        if not _is(value[key], expected):
            problems.append(f"{key}: expected {_type_name(expected)}")
    if problems:
        raise ValidationError("the state has fields of the wrong type", problems=problems)

    if value["schema"] != SCHEMA:
        problems.append(f"schema: this version reads schema {SCHEMA}, found {value['schema']}")
    if not is_project_id(value["project_id"]):
        problems.append("project_id: expected lower-case letters, digits and dashes")
    if value["revision"] < 0:
        problems.append("revision: expected a number from 0")
    for key in ("created_at", "updated_at"):
        if not is_time(value[key]):
            problems.append(f"{key}: expected a time")
    if value["mode"] not in MODES:
        problems.append(f"mode: expected one of {', '.join(MODES)}")
    if value["prep"] not in PREP_STAGES:
        problems.append(f"prep: expected one of {', '.join(PREP_STAGES)}")

    repo = value["repo"]
    if _keys(problems, "repo", repo, {"host", "slug", "target", "backend", "push"}):
        _optional_text(problems, "repo.host", repo["host"])
        _optional_text(problems, "repo.slug", repo["slug"])
        if not isinstance(repo["target"], str) or not repo["target"]:
            problems.append("repo.target: expected a branch name")
        if repo["backend"] not in BACKENDS:
            problems.append(f"repo.backend: expected one of {', '.join(BACKENDS)}")
        if not isinstance(repo["push"], bool):
            problems.append("repo.push: expected true or false")

    request = value["request"]
    if _keys(problems, "request", request,
             {"text", "plan_source", "plan_only", "requester", "merge_method", "target_checks"}):
        if request["target_checks"] not in TARGET_CHECKS:
            problems.append(f"request.target_checks: expected one of {', '.join(TARGET_CHECKS)}")
        if request["merge_method"] is not None and request["merge_method"] not in MERGE_METHODS:
            problems.append(f"request.merge_method: expected one of {', '.join(MERGE_METHODS)} or null")
        if not isinstance(request["text"], str) or not request["text"].strip():
            problems.append("request.text: expected the text of the request")
        source = request["plan_source"]
        if source is not None and (not isinstance(source, dict) or set(source) != {"path", "sha256", "commit"}):
            problems.append("request.plan_source: expected path, sha256 and commit")
        elif source is not None:
            for key in ("path", "sha256"):
                if not isinstance(source[key], str) or not source[key]:
                    problems.append(f"request.plan_source.{key}: expected text")
            _optional_text(problems, "request.plan_source.commit", source["commit"])
        if not isinstance(request["plan_only"], bool):
            problems.append("request.plan_only: expected true or false")
        _optional_text(problems, "request.requester", request["requester"])

    problems.extend(workflow_problems(value["workflow"]))
    for cause, count in value["technical"].items():
        if cause not in TECHNICAL_CAUSES or not _is(count, int) or count < 1:
            problems.append("technical: expected a number from 1 for a known cause")

    seen: set[str] = set()
    for index, item in enumerate(value["questions"]):
        _check_question(problems, f"questions[{index}]", item)
        identifier = item.get("id") if isinstance(item, dict) else None
        if isinstance(identifier, str):
            if identifier in seen:
                problems.append(f"questions[{index}].id: {identifier!r} is used twice")
            seen.add(identifier)
    for index, item in enumerate(value["grants"]):
        _check_grant(problems, f"grants[{index}]", item, value["project_id"])
    for index, item in enumerate(value["agreed_checks"]):
        if not isinstance(item, list) or not item or not all(isinstance(part, str) for part in item):
            problems.append(f"agreed_checks[{index}]: expected a command as a list of texts")

    execution = value["execution"]
    if _keys(problems, "execution", execution, {"current", "phases"}):
        _optional_text(problems, "execution.current", execution["current"])
        phases = execution["phases"]
        if not isinstance(phases, dict):
            problems.append("execution.phases: expected an object")
        else:
            for phase_id, item in phases.items():
                if not is_phase_id(phase_id):
                    problems.append(f"execution.phases[{phase_id}]: not a phase identifier")
                _check_phase_exec(problems, f"execution.phases[{phase_id}]", item)
            current = execution["current"]
            if isinstance(current, str) and current not in phases:
                problems.append("execution.current: names a phase without a record")

    wait = value["wait"]
    if wait is not None and _keys(problems, "wait", wait, _WAIT_KEYS):
        if wait["state"] not in WAIT_STATES:
            problems.append("wait.state: unknown wait state")
        if not is_time(wait["since"]):
            problems.append("wait.since: expected a time")
        for key in ("observation", "next_step", "wake"):
            if not isinstance(wait[key], str):
                problems.append(f"wait.{key}: expected text")
        if wait["actor"] not in WAIT_ACTORS:
            problems.append(f"wait.actor: expected one of {', '.join(WAIT_ACTORS)}")
        if wait["deadline"] is not None and not is_time(wait["deadline"]):
            problems.append("wait.deadline: expected a time or null")

    problems.extend(loop_limit_problems(value["loop_limits"], "loop_limits", complete=True))
    issued = value["issued"]
    if issued is not None and _keys(problems, "issued", issued, _ISSUED_KEYS):
        if not isinstance(issued["id"], str) or not issued["id"]:
            problems.append("issued.id: expected an action identifier")
        if not isinstance(issued["action"], str) or not issued["action"]:
            problems.append("issued.action: expected the name of an action")
        _optional_text(problems, "issued.phase_id", issued["phase_id"])
        for key in ("at", "last_at", "deadline"):
            if not is_time(issued[key]):
                problems.append(f"issued.{key}: expected a time")
        if not _is(issued["count"], int) or issued["count"] < 1:
            problems.append("issued.count: expected a number from 1")
    limit = value["limit"]
    if limit is not None and _keys(problems, "limit", limit, _LIMIT_KEYS):
        if not is_time(limit["at"]):
            problems.append("limit.at: expected a time")
        if limit["until"] is not None and not is_time(limit["until"]):
            problems.append("limit.until: expected a time or null")
        if not _is(limit["revision"], int) or limit["revision"] < 0:
            problems.append("limit.revision: expected a number from 0")
        if limit["scope"] not in models.LIMIT_SCOPES:
            problems.append(f"limit.scope: expected one of {', '.join(models.LIMIT_SCOPES)}")
        if limit["source"] not in models.LIMIT_SOURCES:
            problems.append(f"limit.source: expected one of {', '.join(models.LIMIT_SOURCES)}")
        if limit["session"] is not None and not is_owner_id(limit["session"]):
            problems.append("limit.session: expected a session identifier or null")
        elif limit["source"] == "hook" and limit["session"] is None:
            problems.append("limit.session: a limit recorded by a hook names the session whose turn ended")
        if limit["scope"] == "model" and value["policy"] is None:
            problems.append("limit.scope: a run without a model policy records no limit of a model")
    if value["policy"] is not None:
        problems.extend(models.policy_problems(value["policy"]))
    phases = value["execution"].get("phases")
    if (value["policy"] or {}).get("review") is None and isinstance(phases, dict) and any(
        isinstance(item, dict) and (item.get("routing") is not None or item.get("review_limit") is not None)
        for item in phases.values()
    ):
        problems.append("execution.phases: a run without a review policy routes no review and limits no round")
    _check_planning(problems, value["planning"], value["prep"])
    problems.extend(models.recovery_problems(value["recovery"]))
    history = value["history"]
    if _keys(problems, "history", history, set(HISTORY_DEFAULTS)):
        if history["upload"] not in HISTORY_UPLOADS:
            problems.append(f"history.upload: expected one of {', '.join(HISTORY_UPLOADS)}")
        if not isinstance(history["records_public"], bool):
            problems.append("history.records_public: expected true or false")
        days = history["retention_days"]
        if not _is(days, int) or not RETENTION_BOUNDS[0] <= days <= RETENTION_BOUNDS[1]:
            problems.append("history.retention_days: expected a number from "
                            f"{RETENTION_BOUNDS[0]} to {RETENTION_BOUNDS[1]}")
        if history["detail"] not in HISTORY_DETAILS:
            problems.append(f"history.detail: expected one of {', '.join(HISTORY_DETAILS)}")
    if value["policy"] is None and value["recovery"] != models.new_recovery():
        problems.append("recovery: a run without a model policy records nothing here")

    seen_keys: set[str] = set()
    for index, item in enumerate(value["operations"]):
        _check_operation(problems, f"operations[{index}]", item, seen_keys)
    _check_lease(problems, value["lease"])
    for index, item in enumerate(value["answers"]):
        _check_answer(problems, f"answers[{index}]", item, index + 1, value["execution"]["phases"])
    wakeups = value["wakeups"]
    if _keys(problems, "wakeups", wakeups, _WAKEUP_KEYS):
        observed = wakeups["observed"]
        counted = _is(observed, int) and observed >= 0
        if not counted:
            problems.append("wakeups.observed: expected a number from 0")
        if not isinstance(wakeups["complete"], bool):
            problems.append("wakeups.complete: expected true or false")
        last = wakeups["last_at"]
        if last is not None and not is_time(last):
            problems.append("wakeups.last_at: expected a time or null")
        elif counted and (last is None) != (observed == 0):
            problems.append("wakeups.last_at: expected the time of the last observed wake-up, and null without one")

    for key, count in value["counters"].items():
        if not _is(count, int) or count < 0:
            problems.append(f"counters.{key}: expected a number from 0")
    for key in ("views", "views_before"):
        for name, digest in value[key].items():
            if name not in VIEW_NAMES or not isinstance(digest, str):
                problems.append(f"{key}.{name}: expected the hash of a generated view")
    if value["plan"] is None and value["prep"] in ("COVERAGE", "SHOW", "ORDER", "EXEC", "DONE"):
        problems.append("plan: a run cannot be past planning without a plan")
    if value["plan"] is not None:
        _check_plan(problems, value["plan"])

    if problems:
        raise ValidationError("the state is not valid", problems=problems)
    return value
