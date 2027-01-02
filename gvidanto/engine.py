"""The action engine: one run, one pending action, checked transitions.

The Manager never decides what happens next. It asks this module for the
next action (``step``), performs it, and hands the result back (``submit``).
Every rule that can be checked in code is checked here:

* :func:`next_action` is a pure function of the stored state;
* every handler changes a deep copy of the state and saves it once, on top
  of the revision it read, so a rejected submission changes no stored file;
* ``step`` repeats safely: the same state gives the same action, and a
  module action that was interrupted finds what it already made instead of
  making it a second time;
* nothing the user typed is put on a command line: values travel in files,
  and the arguments this module hands to the Manager are made of action
  names, numbers and identifiers only.

A phase is prepared, implemented, verified, given its pull request and
reviewed; when the merge gate allows it, the module merges the pull request
once (D-057), confirms the merge on the target branch and runs the agreed
checks there (D-058). Only then is the phase done, and the next one starts
from the updated target.
"""

from __future__ import annotations

import contextlib
import copy
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping

from gvidanto import actions, agentio, briefs, ghapi, ghrest, guide, intake, journal, limitnote, models, outbound, partial
from gvidanto import paths, proc
from gvidanto import fileops, gitupdate, quarantine, render, runindex, zones
from gvidanto import grants as rights
from gvidanto import lease as leases
from gvidanto import loop as loops
from gvidanto import plan as planning
from gvidanto import recovery as recovering
from gvidanto import review, routing, survey, verify, workspace
from gvidanto.blocks import (  # noqa: F401 - part of the engine's interface
    _GENERIC_BLOCK,
    BLOCKS,
    DATA_LABEL,
    REFUSED_RESULTS,
    Block,
    _block,
    _data,
    _quoted,
    _short,
    block_for,
    is_stop,
)
from gvidanto.branchstore import MARKER_NAME, BranchStore
from gvidanto.closing import Closing
from gvidanto.clock import Clock, reached, seconds_between, shifted, utc_now
from gvidanto.errors import (
    ActionMismatch,
    Conflict,
    GitError,
    GitHubError,
    GvidantoError,
    LeaseHeld,
    NoActiveRun,
    NotContinued,
    RunClosed,
    RunConflict,
    RunUnlisted,
    ProjectError,
    SourceMissing,
    StaleRevision,
    StateError,
    StateTracked,
    StoreConflict,
    WorkHalted,
    WorkStopped,
    UsageError,
    ValidationError,
)
from gvidanto.gitio import Git, is_branch_name
from gvidanto import planflow, planreview
from gvidanto.evidence import Evidence
from gvidanto.holding import Holding
from gvidanto.planflow import PlanFlow
from gvidanto.merging import CHECKS_WAIT_SECONDS, REVIEW_WAIT_SECONDS, Merging, _names  # noqa: F401 - part of the interface
from gvidanto.renewing import Renewing, ended_rights
from gvidanto.rounds import Rounds, _to_answer, contest
from gvidanto.updating import Updating
from gvidanto.sim import SimGitHub
from gvidanto.submissions import (  # noqa: F401 - part of the engine's interface
    _CONTROL,
    _LANGUAGE,
    _REQUEST_KEYS,
    RECOVERY_MODES,
    STORE_KINDS,
    _clean,
    _is_text,
    _secret_places,
    validate_implementation,
    validate_request,
)
from gvidanto.state import (
    ANSWER_CHOICES,
    ANSWER_STOPS,
    STOP_CHOICES,
    GRANT_DECISIONS,
    MERGE_METHODS,
    TARGET_CHECKS,
    PERMISSION_KINDS,
    grant_for,
    is_granted,
    is_owner_id,
    is_project_id,
    loop_limit_problems,
    loop_limits as state_loop_limits,
    make_project_id,
    new_planning,
    new_state,
    next_phase,
    open_questions,
    phase_exec,
    phase_plan,
    set_wait,
    workflow_problems,
)
from gvidanto.recovery import MODEL_TEXT, held_from, limit_observation, limit_state, model_wait, still_taken
from gvidanto.recovery import owner_behind as behind_limit
from gvidanto.recovery import record_hold as _record_hold
from gvidanto.store import INDEX_NAME, LATER_VERSION, SOURCE_PLAN_NAME, LocalStore, redacted
from gvidanto.textutil import (
    dump_json,
    MASK,
    looks_secret,
    read_json,
    redact,
    redact_apart,
    squeeze,
    write_text_atomic,
)

#: Rights that only matter when something leaves this machine. A run that
#: pushes nothing is not asked about them.
REMOTE_KINDS = ("push", "pull_request", "merge", "comment", "deploy", "paid", "rewrite")

#: Rights every phase needs from the module itself when the run pushes.
MODULE_KINDS = ("push", "pull_request")

ORDER_RESULT_NAME = "order"
ANSWER_RESULT_NAME = "answer"
RENEWAL_RESULT_NAME = "renew"

#: What each answer of the owner does (P4-AC9). No answer approves a change,
#: drops a finding or changes a right; ``accept-unreported`` alone allows a merge.
ANSWER_TEXT: Mapping[str, str] = {
    "fix": "The Implementer gets one more fix round for the open findings or the failed checks, which stay open. "
    "It may not dispute a finding in that round. If that round fails as well (a check fails, the review still "
    "requests changes, or the Implementer disputes), the run stops again and waits for the owner's answer.",
    "stop-phase": "The phase ends without a merge. The run stops; the pull request of the phase, its branch and "
    "its work tree stay as they are. The module never closes the pull request.",
    "accept": "The run goes on from exactly the commit the stop names. A commit on the phase branch is checked and "
    "reviewed like any other. A merge nobody reviewed for the run is recorded as accepted by the owner without a "
    "review, and the target branch is checked as after any merge.",
    "accept-unconfirmed": "The phase is recorded as done with the words \"target checks not confirmed\", once the "
    "agreed local checks pass on the target. The results are read once more first: a failed one stops the run again, "
    "and nothing makes it count as passed.",
    "accept-unreported": "The pull request is merged without a remote result, on the review and the agreed local "
    "checks, which passed on this commit. Every fact is read again first: a failed or running check, a new commit or "
    "any other reason stops the run again. The answer counts for that one look.",
}

#: The same answer where nothing failed and only the review that is due is past the limit of rounds.
ANSWER_REVIEW: Mapping[str, str] = {
    "fix": "The phase gets one more review round, for the plan as it is now. If that round requests changes, the run "
    "stops again and waits for the owner's answer.",
}

AGENT_PREFIX = "gvidanto:"
AGENT_FALLBACK_PREFIX = "gvidanto-"

PAUSED_REASON = "the run is paused; nothing new is issued until it is resumed"
LIMIT_REASON = "the Claude usage limit was reached; nothing new is issued until the run is resumed"

#: The longest reason of a refused result that is kept in the journal, in characters.
REFUSAL_TEXT = 600
ORDER_REASON = "the plan is ready; execution was not ordered"
DONE_REASON = "every phase is done"
NO_RUN_REASON = "there is no Gvidanto run in this project"
#: What the store journals about its own files: nothing the run did.
STORE_EVENTS = ("state_saved", "journal_gap", "review_file_replaced", "view_preserved")
#: A run whose closing was journalled while the list of runs still names it, or names it again.
CLOSED_BY_JOURNAL = (
    "The journal of the run {run!r} records that you closed it, but the list of runs still names it as active: the "
    "command that closed it was interrupted, or an older list was put back. Nothing is done for it. Close it again "
    "(tell the session to close it, which runs `archive`), or let `doctor --fix` correct the list."
)

#: How a request, a survey or a plan names workflow files of GitHub Actions.
_WORKFLOW_WORDS = re.compile(
    # "CI" only in capitals: in lower case it is a word of several languages. A pipeline alone may carry data.
    r"\bCI\b|(?i:\.github/workflows|github[\s_-]+actions?\b|\bworkflow[\s_-]+(?:files?|ya?ml)\b"
    r"|\bcontinuous[\s_-]+integration\b|\b(?:ci|cd|build|deploy(?:ment)?)[\s/_-]+pipelines?\b"
    r"|\bpipelines?[\s_-]+(?:(?:for|to)[\s_-]+(?:the[\s_-]+)?)?(?:ci|build|deploy(?:ment)?)\b)"
)
_TRANSPORT_HELPER = re.compile(r"^[A-Za-z0-9+.-]+::")
# What an argument handed to the Manager may consist of. A value that does
# not fit is never passed on: the action is refused instead.
_SAFE_ARGUMENT = re.compile(r"^[A-Za-z0-9._/-]+\Z")

_EMPTY_SUMMARY = {
    "project_id": None, "revision": None, "mode": None, "prep": None, "wait": None, "language": None, "waiting": None,
}


@dataclass(frozen=True)
class Pending:
    """What a run waits for: the action, its phase and the reason."""

    name: str
    phase_id: str | None
    reason: str


class _NotSent(Exception):
    """An external write was not sent: the stored run changed since it was decided on."""

    not_sent = True

    def __init__(self, why: str, key: str | None = None) -> None:
        super().__init__(why)
        self.key = key


@dataclass(frozen=True)
class Result:
    """The answer of every engine call: the next action and how to perform it."""

    action: dict[str, Any]
    actor: str
    role: str | None
    guide: list[str]
    text: str
    state: dict[str, Any]
    ok: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "action": copy.deepcopy(self.action),
            "actor": self.actor,
            "role": self.role,
            "guide": list(self.guide),
            "text": self.text,
            "state": dict(self.state),
        }


# -- the next action: a pure function of the state ------------------------------


def _phase_action(state: dict[str, Any]) -> Pending:
    execution = state["execution"]
    current = execution["current"]
    record = execution["phases"].get(current) if current is not None else None
    if record is None or record["stage"] == "DONE":
        following = next_phase(state)
        if following is None:
            return Pending("NONE", None, DONE_REASON)
        return Pending("PREPARE_PHASE", following, f"phase {following} needs its branch and its work tree")
    stage = record["stage"]
    if stage == "READY":
        return Pending("PREPARE_PHASE", current, f"phase {current} needs its branch and its work tree")
    if stage == "IMPLEMENT":
        return Pending("IMPLEMENT", current, f"phase {current} is ready to be implemented")
    if stage == "FIX":
        fix = record["pending_fix"] or {}
        if fix.get("source") == "conflict":
            return Pending("IMPLEMENT", current, "the target branch moved: its conflict with the phase has to be resolved")
        if fix.get("upheld"):
            names = ", ".join(fix["upheld"])
            return Pending("IMPLEMENT", current, f"an expert upheld {names}: the findings have to be fixed")
        if fix.get("source") == "review":
            return Pending("IMPLEMENT", current, f"the findings of review round {record['round']} have to be fixed")
        return Pending("IMPLEMENT", current, "the failed checks have to be fixed")
    if stage == "DISPUTE":
        pending = record["disputes"]["pending"]
        names = ", ".join(item["id"] for item in pending["findings"])
        if pending.get("requested"):
            return Pending("EXPERIMENT", current, f"an expert asked for an experiment about {names}")
        return Pending(
            "DISPUTE",
            current,
            f"the Implementer disputes {names} of review round {pending['round']}: a fresh expert decides by evidence",
        )
    if stage == "ANALYZE":
        count = record["loop"]["unsuccessful"]
        if record["updates"]["asked"] == "conflict":
            return Pending("ANALYZE", current, "the conflict with the target branch was not resolved: a fresh expert looks")
        if record["updates"]["asked"] == "updates":
            return Pending("ANALYZE", current, f"{record['updates']['count']} updates in a row were overtaken by the "
                                               "target branch: a fresh expert looks")
        return Pending(
            "ANALYZE",
            current,
            f"{count} unsuccessful fix rounds in phase {current}: a fresh expert analyses the failures",
        )
    if stage == "VERIFY":
        return Pending("VERIFY", current, f"commit {_short(record['head_sha'])} has to be checked in a clean copy")
    if stage == "PR":
        return Pending("OPEN_PR", current, f"the verified commit {_short(record['head_sha'])} needs its pull request")
    if stage == "REVIEW":
        return Pending(
            "REVIEW",
            current,
            f"pull request #{record['pr']} at {_short(record['head_sha'])} needs review round {record['round']}"
            + (f", review {routing.next_pass(record)} of {routing.passes(record)}" if routing.passes(record) > 1
               else ""),
        )
    if stage == "MERGE_CHECK":
        return Pending("MERGE_CHECK", current, f"pull request #{record['pr']} passed its review: the merge gate decides")
    if stage == "MERGING":
        head = (record["merge"] or {}).get("head")
        return Pending("MERGE", current, f"the merge gate allows pull request #{record['pr']} at {_short(head)}")
    if stage == "POST_MERGE":
        return Pending("POST_MERGE", current, f"pull request #{record['pr']} is merged: the target branch is checked")
    if stage == "STOPPED":
        return Pending("ESCALATE", current, BLOCKS["phase_stopped"].reason)
    return Pending("ESCALATE", current, BLOCKS["not_supported"].reason)


def answerable(state: dict[str, Any]) -> tuple[str, str] | None:
    """The stop an answer of the owner can settle now, as (block code, phase), or ``None``.

    Only a stop that needs one decision of the owner (loop protection, an
    unsettled dispute) takes an answer, and only while the current phase is
    where that stop left it.
    """
    wait = state["wait"]
    current = state["execution"]["current"]
    record = state["execution"]["phases"].get(current) if current is not None else None
    if wait is None or record is None or not is_stop(wait):
        return None
    for code in ("head_unexpected", "merged_unreviewed", "successor_unclear"):
        # About exactly one commit somebody else made; the stop recorded it.
        if wait["observation"].startswith(BLOCKS[code].reason):
            return (code, str(current)) if record["updates"]["foreign"] is not None else None
    if wait["state"] != "NEEDS_OWNER":
        return None
    for code, stage in (("target_unconfirmed", "POST_MERGE"), ("checks_unreported", "MERGE_CHECK")):
        if wait["observation"].startswith(BLOCKS[code].reason):
            return (code, str(current)) if record["stage"] == stage else None
    if record["pending_fix"] is None:
        # The rounds were used up before a review nothing failed yet, as after a change of the plan.
        ended = record["stage"] in ("IMPLEMENT", "VERIFY", "PR") and wait["observation"].startswith(BLOCKS["loop"].reason)
        return ("loop", str(current)) if ended else None
    for code in ANSWER_STOPS:
        if wait["observation"].startswith(BLOCKS[code].reason):
            stages = ("FIX", "DISPUTE") if code == "dispute_unsettled" else ("FIX",)
            return (code, str(current)) if record["stage"] in stages else None
    return None


def _owner_need(state: dict[str, Any]) -> tuple[str, str] | None:
    """What a run waits for from its owner, as (what stopped it, what it needs), or ``None``.

    Only texts of the module are used, never an observation that may quote
    an agent. A stop that only an outside fact ends, and that a wake-up reads
    again, is not one (F9).
    """
    wait = state["wait"]
    if is_stop(wait) and block_for(wait["observation"]).wake == "none" and state["counters"].get("recheck"):
        return None
    pending = next_action(state)
    if actions.spec_for(pending.name).actor != actions.ACTOR_OWNER:
        return None
    found = answerable(state)
    if found is not None:
        return (
            BLOCKS[found[0]].reason,
            f"the owner's answer, {' or '.join(STOP_CHOICES[found[0]])}, given in a session (/gvidanto:resume shows "
            "the stop and the command of each answer)",
        )
    if pending.name == "ASK_OWNER":
        return "open questions", "the owner's answers to the open questions, given in a session (/gvidanto:resume)"
    block = block_for(wait["observation"]) if wait is not None else _GENERIC_BLOCK
    return block.reason, f"the owner's decision ({block.question}), then /gvidanto:resume"


def wakeup_agreement(state: dict[str, Any], now: str) -> tuple[str, str | None]:
    """What the owner decided about wake-ups for this run, and the end of an agreement (R-WAIT-8, P8-AC2).

    ``agreed`` while a granted ``background`` right is in force, ``expired``
    after its end, ``manual`` when the owner refused it, and ``unrecorded``
    for a run that was started before the question existed: such a run is
    continued as before, because nothing may be added to its rights now.
    """
    grant = grant_for(state, "background")
    if grant is None:
        return "unrecorded", None
    if grant["decision"] != "granted":
        return "manual", None
    if is_granted(state, "background", now=now):
        return "agreed", grant["expires_at"]
    return "expired", grant["expires_at"]


def next_action(state: dict[str, Any], *, ignore_pause: bool = False) -> Pending:
    """What happens next in a run. No input, no output, no clock.

    ``ignore_pause`` answers "which action is the run waiting for", so that
    the result of an action issued before a pause can still be accepted.
    """
    current = state["execution"]["current"]
    if state["pause_requested"] and not ignore_pause:
        return Pending("NONE", current, PAUSED_REASON)
    wait = state["wait"]
    if is_stop(wait):
        return Pending("ESCALATE", current, wait["observation"].strip() or _GENERIC_BLOCK.reason)
    if state["limit"] is not None and not ignore_pause:
        return Pending("NONE", current, LIMIT_REASON)
    waiting = open_questions(state)
    if waiting:
        # An open question always goes to the owner first: no plan, no phase
        # and no Implementer exists while an answer is missing.
        names = ", ".join(item["id"] for item in waiting)
        count = "1 question waits" if len(waiting) == 1 else f"{len(waiting)} questions wait"
        return Pending("ASK_OWNER", None, f"{count} for the owner's answer: {names}")
    prep = state["prep"]
    if prep == "SURVEY":
        return Pending("SURVEY", None, "the task has to be read and clarified before it is split into phases")
    if prep == "ASK" or (prep == "PLAN" and state["mode"] == "GOAL" and state["survey"] is None):
        return Pending("ESCALATE", None, BLOCKS["inconsistent"].reason)
    if prep == "PLAN":
        if state["mode"] == "PLAN":
            return Pending("PLAN", None, "the supplied plan has to be validated and completed")
        return Pending("PLAN", None, "the answers are recorded; the phases can be planned")
    if prep == "COVERAGE":
        version = state["plan_version"]
        if state["planning"]["stage"] == "dispute":
            return Pending("PLAN_DISPUTE", None, f"two corrections did not close the gaps of plan version {version}: a "
                           "fresh expert settles them")
        return Pending("PLAN_REVIEW", None, f"plan version {version} has to be checked against every requirement")
    if prep == "SHOW":
        return Pending("SHOW_PLAN", None, "the plan is ready to be shown")
    if prep == "ORDER":
        return Pending("NONE", None, ORDER_REASON)
    if prep == "DONE":
        return Pending("NONE", None, DONE_REASON)
    return _phase_action(state)


#: The agent actions whose agent reads the files of the target branch (P8-AC7).
READS_TARGET = ("SURVEY", "PLAN", "PLAN_REVIEW", "PLAN_DISPUTE")


def action_key(state: dict[str, Any], pending: Pending) -> str | None:
    """The identifier of an agent action: the same as long as the same work is asked for.

    It names the brief and the result file, and the record of what was
    issued (``state["issued"]``): issuing the same action again, after an
    interruption or a long silence, gives the same identifier.
    """
    name = pending.name
    counters = state["counters"]
    if name == "SURVEY":
        return f"survey-r{counters['survey_rounds'] + 1}"
    if name == "PLAN":
        return f"plan-v{state['plan_version'] + 1}-r{counters['survey_rounds']}"
    if name in ("PLAN_REVIEW", "PLAN_DISPUTE"):
        return f"plan-{'check' if name == 'PLAN_REVIEW' else 'dispute'}-v{state['plan_version']}"
    record = state["execution"]["phases"].get(pending.phase_id) if pending.phase_id is not None else None
    if record is None:
        return None
    phase_id = pending.phase_id
    if name == "IMPLEMENT":
        # A result that disputes a finding commits nothing: the next one gets its own files.
        count = record["disputes"]["count"]
        return f"{phase_id}-implement-{len(record['commits'])}" + (f"-d{count}" if count else "")
    if name == "REVIEW":
        # Each pass of a round is an action of its own, with its own brief and result file.
        suffix = f"-p{routing.next_pass(record)}" if routing.passes(record) > 1 else ""
        asked = routing.technical(record)["asked"]
        suffix += f"-t{asked}" if asked else ""  # another Reviewer took the place of one that could not work
        return f"{phase_id}-review-r{record['round']}{suffix}"
    if name == "DISPUTE":
        open_dispute = record["disputes"]["pending"]
        return f"{phase_id}-dispute-{open_dispute['n']}-a{open_dispute['attempt']}"
    if name == "ANALYZE":
        return f"{phase_id}-analysis-{record['loop']['analysis']['n']}"
    return None


# -- validation of what comes in --------------------------------------------------


def _say(error: BaseException, note: str | None) -> None:
    """Add to the answer of a failed command what its cleanup had to leave in place."""
    if note is not None and isinstance(error, GvidantoError):
        error.message = f"{error.message}. Note: {note}"
        error.args = (error.message,)


#: The most words of the owner that a resumed review is given.
EVIDENCE_CHARS = 4000


def _resume_payload(payload: Any) -> tuple[str | None, str | None]:
    """The language and the evidence for a blocked review that ``resume`` may be given; nothing else."""
    if isinstance(payload, str):
        with contextlib.suppress(ValidationError):
            payload, _ = agentio.parse_result(payload)
    evidence = None
    if isinstance(payload, dict) and "evidence" in payload:
        evidence = payload["evidence"]
        payload = {**{key: value for key, value in payload.items() if key != "evidence"}}
        payload.setdefault("language", None)
        if not _is_text(evidence) or len(evidence) > EVIDENCE_CHARS:
            raise ValidationError("the evidence is not valid; nothing was recorded",
                                  problems=[f"evidence: expected a text of at most {EVIDENCE_CHARS} characters"])
        if looks_secret(evidence):
            raise ValidationError("the evidence holds what looks like a credential; nothing was recorded",
                                  problems=_secret_places(evidence, "evidence"))
        evidence = evidence.strip()
    return _language_payload(payload), evidence


def _language_payload(payload: Any) -> str | None:
    """The language of ``{"language": tag}``; ``None`` when no switch is named."""
    if isinstance(payload, str):
        try:
            payload, _ = agentio.parse_result(payload)
        except ValidationError:
            payload = None
    language = payload.get("language") if isinstance(payload, dict) else None
    valid = language is None or (isinstance(language, str) and len(language) <= 35 and _LANGUAGE.match(language))
    if not isinstance(payload, dict) or set(payload) != {"language"} or not valid:
        raise ValidationError(
            "the language is not valid; nothing was recorded",
            problems=["expected exactly language, a tag such as en or pt-BR, or null"],
        )
    return language


def _mode_conflicts(state: dict[str, Any], wanted: dict[str, Any]) -> list[str]:
    """Where the execution mode a request asks for differs from the one the run has."""
    found = []
    simulated = state["repo"]["backend"] == "sim"
    if wanted["simulate"] and not simulated:
        found.append("simulation: this request asks for a simulation, and the existing run is not one")
    if simulated and not wanted["simulate"]:
        found.append("simulation: the existing run is a simulation, and this request asks for a real run")
    # A plan-only run whose execution the owner has ordered implements like any other. The order is
    # visible in the stage: only after it are rights asked once a plan exists.
    ordered = state["planning"]["ordered"] or state["prep"] in ("EXEC", "DONE") or (
        state["prep"] == "ASK" and state["plan"] is not None and not state["planning"]["gaps"]
    )
    plan_only = state["request"]["plan_only"] and not ordered
    if wanted["plan_only"] and not plan_only:
        found.append("plan only: this request asks for a plan only, and the existing run implements its plan")
    if plan_only and not wanted["plan_only"]:
        found.append("plan only: the existing run was started for a plan only, and this request asks for execution")
    return found


def _existing_run_options(state: dict[str, Any], *, branch: str | None = None, simulate: bool = False) -> str:
    """What the owner can decide about a run that a new request found."""
    text = "/gvidanto:status shows it. To continue it as it was started, the owner says /gvidanto:resume"
    if state["repo"]["push"] and state["repo"]["backend"] != "sim":
        text += ", which may push, open pull requests and merge with the rights given to that run"
    if state["prep"] == "ORDER":
        text += "; its plan is carried out only on the owner's order to execute it"
    if branch is None:
        return (
            text + ". To carry out the new request instead, the owner says that this run is to be closed, then "
            "starts again; closing deletes nothing."
        )
    if simulate:
        return (
            f"{text}. A simulation cannot run in this checkout, which uses {branch}: run it in a separate clone. "
            "The existing run does not need to be closed for that."
        )
    return (
        text + ". To carry out the new request instead, the owner says that this run is to be closed, then starts "
        f"again: with --store branch (typed as /gvidanto:start --store-branch) to keep the new task on {branch}, or in a separate clone to keep it local. "
        "Closing deletes nothing."
    )




# -- small helpers ----------------------------------------------------------------


def _summary(state: dict[str, Any], now: str | None = None) -> dict[str, Any]:
    wait = state["wait"]
    return {
        "project_id": state["project_id"],
        "revision": state["revision"],
        "mode": state["mode"],
        "prep": state["prep"],
        "wait": wait["state"] if wait is not None else None,
        "language": state["language"],
        "waiting": render.waiting(state, now),
    }


def _write_if_changed(path: Path, text: str) -> bool:
    """Write ``text`` unless the file already holds it; ``True`` when written."""
    try:
        if path.read_bytes() == text.encode("utf-8"):
            return False
    except FileNotFoundError:
        pass
    write_text_atomic(path, text)
    return True


def _under(path: str, touched: list[str]) -> bool:
    """Whether ``path`` is one of ``touched`` or lies in a directory listed there."""
    return any(path == entry or (entry.endswith("/") and path.startswith(entry)) for entry in touched)


#: Added to the stop for missing work whose commit is in no place this checkout reaches.
_LOST_COMMIT_ADVICE = (
    "A commit that was not pushed stays in the checkout that made it: continue the run there when that checkout "
    "still exists. When it is gone (a cloud session that ended, a deleted clone), the commit cannot be brought "
    "back: close this run and start a new one."
)
_UNREAD_COMMIT_ADVICE = (
    "Check the connection and the access to the remote, then resume: the commit is looked for again. Do not close the "
    "run for this: nothing shows that the work is lost."
)

def settle(state: dict[str, Any], now: str) -> None:
    """Make the recorded wait state say what the run is waiting for."""
    if state["prep"] == "EXEC" and state["plan"] is not None and next_phase(state) is None:
        state["prep"] = "DONE"
        state["execution"]["current"] = None
    wait = state["wait"]
    if state["pause_requested"]:
        # A pause hides an ordinary wait and keeps a stop that needs the owner.
        if wait is None or not (wait["state"] in ("PAUSED", "DONE") or is_stop(wait)):
            set_wait(
                state,
                "PAUSED",
                now=now,
                observation="a pause was requested",
                next_step=f"the run is paused; continue with {render.RESUME_COMMAND}",
            )
        return
    pending = next_action(state)
    if pending.name == "ESCALATE":
        if not is_stop(wait):
            block = block_for(pending.reason)
            set_wait(
                state, block.wait_state, now=now, observation=pending.reason, next_step=block.recommendation,
                wake=block.wake,
            )
    elif pending.name == "NONE" and pending.reason == LIMIT_REASON:
        set_wait(
            state,
            limit_state(state),
            now=now,
            observation=limit_observation(state),
            next_step=render.limit_next(state),
            wake="manual" if behind_limit(state) is not None else "none",
        )
    elif pending.name == "NONE":
        ordered = state["prep"] != "ORDER"
        set_wait(
            state,
            "DONE",
            now=now,
            observation=pending.reason,
            next_step="nothing: the run is finished" if ordered else "the owner orders the execution",
        )
    elif pending.name == "ASK_OWNER":
        waiting = open_questions(state)
        product = any(item["kind"] == "product" for item in waiting)
        set_wait(
            state,
            "NEEDS_OWNER" if product else "WAIT_PERMISSION",
            now=now,
            observation=pending.reason,
            next_step="the owner answers the open questions",
        )
    else:
        state["wait"] = None


class _RefusedStore:
    """Stands in for the store of a checkout whose run directory Git tracks: every use is refused.

    The files there came with a commit (for example the head of a pull
    request a wake-up opened), so they are the author's and not a record of
    the module: none of them is read, and nothing is written next to them
    (review round 1 of P4, F1).
    """

    def __init__(self, error: StateTracked) -> None:
        self._error = error

    def __getattr__(self, name: str) -> Any:
        raise StateTracked(self._error.message, detail=self._error.detail)


def _tracked_error(found: list[str], unknown: str | None = None) -> StateTracked:
    if unknown is not None:
        # Git could not say what it tracks there: the directory is treated as tracked (fail closed, F2).
        return StateTracked(
            f"Git could not list what it tracks under the run directory {workspace.RUN_DIRECTORY}/ of this "
            f"checkout ({unknown}), so its files may come from a commit: none of them was read and nothing was "
            "changed. Repair the repository until `git ls-files` works, and keep the directory untracked",
            detail={"git_error": unknown},
        )
    shown = ", ".join(found[:3]) + (f" and {len(found) - 3} more" if len(found) > 3 else "")
    return StateTracked(
        f"Git tracks the run directory {workspace.RUN_DIRECTORY}/ of this checkout ({shown}): its files come from "
        "a commit, not from Gvidanto, so none of them was read and nothing was changed. Remove the directory from "
        f"Git (git rm -r --cached {workspace.RUN_DIRECTORY}) and keep it untracked; a run kept on a service branch "
        "is read from that branch",
        detail={"tracked": found[:20]},
    )


class Engine(recovering.Recovery, Holding, PlanFlow, Evidence, Merging, Updating, Closing, Renewing, Rounds):
    """One project directory and the run stored in it."""

    def __init__(
        self,
        project: os.PathLike[str] | str,
        *,
        store: LocalStore | None = None,
        github: Any = None,
        runner: proc.Runner = proc.run,
        clock: Clock = utc_now,
        plugin_root: os.PathLike[str] | str | None = None,
        ids: Callable[[], str] | None = None,
        session: str | None = None,
        wait_limit: float = 240.0,
        sleep: Callable[[float], None] = time.sleep,
        lease_seconds: int = leases.DEFAULT_SECONDS,
        settings: Callable[[Path, dict[str, Any]], Any] | None = None,
        manager_model: str | None = None,
    ) -> None:
        if session is not None and not is_owner_id(session):
            raise UsageError("a session identifier has 6 to 64 letters, digits, dots, dashes or underscores")
        if manager_model is not None and (not isinstance(manager_model, str) or not MODEL_TEXT.match(manager_model)):
            raise UsageError(
                "the model of the session is an identifier of the host such as opus or claude-opus-5-6; leave the "
                "option out when the model is not known"
            )
        self.project = Path(os.path.abspath(str(project)))
        self.root = self.project / workspace.RUN_DIRECTORY
        self.runner = runner
        # A run directory that Git tracks came with a commit: nothing of it is read, not even the marker
        # of the store (F1). Where there is no directory, nothing can be read from it. Where Git cannot
        # say what it tracks there, the directory counts as tracked (F2).
        self._tracked: list[str] = []
        self._tracked_unknown: str | None = None
        if workspace.run_directory_present(self.project):
            self._note_tracked(workspace.tracked_run(self.project, runner=runner))
        if self._refused():
            self.store: Any = _RefusedStore(self._tracked_refusal())
        else:
            self.store = store if store is not None else self._open_store(clock)
        self._github = github
        self._rest: Any = None
        self._session = session
        self._owner: str | None = None
        self.wait_limit = wait_limit
        self._sleep = sleep
        self.lease_seconds = lease_seconds
        self.clock = clock
        self.plugin_root = Path(plugin_root) if plugin_root is not None else paths.plugin_root()
        self._ids = ids if ids is not None else (lambda: secrets.token_hex(8))
        #: How the settings of a start are resolved: ``(project, explicit) -> Resolved``. Tests pass their own.
        self._settings = settings
        #: The family of the model the Manager said its session runs on (``other`` for none of the aliases),
        #: or ``None`` when it said nothing. The module cannot select or verify it.
        self._manager_model = models.family_of(manager_model)
        #: Said once, in the answer of the call that recorded a model of the session the run does not prefer.
        self._notice: str | None = None
        #: The gate decision this engine made and saved in the current step:
        #: (run, phase, head, revision of that save). A merge is sent only on
        #: it, and only while the stored run is still at that revision (D-057).
        self._decided: tuple[str, str, str, int] | None = None
        #: Seconds the loop waits before it tries a technical fault once more (D-139).
        self._pause_before = 0.0
        #: The rules of the target branch as the gate read them for that decision, in the same step: they limit
        #: the merge method (review round 4 of P3, F3; D-132).
        self._rules_read: Any = None
        #: The rights the next write of the phase needs, by the signs read last (D-131).
        self._needed: tuple[str, ...] = ()
        #: What a start on a service branch found out: whether the repository is private, and whether the
        #: history of the run may go to the branch.
        self._branch_private = False
        self._history_upload: dict[str, Any] = {"upload": "no", "records_public": False}

    #: Whether this command carries out the owner's order to close the run.
    _closing = False

    #: The pure rule of the engine, also reachable from an instance.
    next_action = staticmethod(next_action)
    _settle = staticmethod(settle)

    @property
    def github(self) -> Any:
        """Pull requests of a simulated run: the simulator unless another one was given."""
        if self._github is None:
            self._github = SimGitHub(self.root / "sim" / "pulls.json", self.project, self.runner)
        return self._github

    def _hub(self, state: dict[str, Any]) -> Any:
        """The implementation of the GitHub interface for this run. Every remote write goes through it."""
        if self._github is not None or state["repo"]["backend"] != "rest":
            return self.github
        if self._rest is None:
            owner, _, name = str(state["repo"]["slug"]).partition("/")
            host = state["repo"]["host"] or ghapi.DEFAULT_HOST
            self._rest = ghrest.RestGitHub(ghapi.RepoRef(host, owner, name), ghapi.GhTransport(host, runner=self.runner))
        return self._rest

    def _open_store(self, clock: Clock) -> LocalStore:
        """The store this checkout keeps its runs in: a service branch when its marker says so."""
        marker = self.root / MARKER_NAME
        if not marker.is_file():
            return LocalStore(self.root, clock)
        try:
            found = read_json(marker)
            branch, remote = found["branch"], found["remote"]
        except (OSError, ValueError, TypeError, KeyError):
            raise ValidationError(f"{MARKER_NAME} is damaged; the store of this checkout is not known") from None
        prefix = workspace.STORE_BRANCH_PREFIX
        if not isinstance(branch, str) or not branch.startswith(prefix) or not isinstance(remote, str):
            raise ValidationError(f"{MARKER_NAME} names no service branch")
        return BranchStore(self.root, self.project, target=branch[len(prefix):], remote=remote, clock=clock,
                           runner=self.runner, private=self._private_now)

    def _private_now(self, repo: dict[str, Any]) -> bool:
        """Whether the repository of a run is private now; the error of GitHub when that cannot be read."""
        return self._hub({"repo": repo}).repo_facts().private is True

    # -- the lock of the run ------------------------------------------------------

    @property
    def owner(self) -> str:
        """Who this manager is: the session it runs in, or the manager of this checkout."""
        if self._owner is None:
            self._owner = self._session or self._checkout_manager()
        return self._owner

    def _checkout_manager(self) -> str:
        path = self.root / "run" / "manager.json"
        try:
            found = read_json(path).get("owner")
        except (OSError, ValueError, AttributeError):
            found = None
        if is_owner_id(found):
            return str(found)
        made = f"manager-{secrets.token_hex(8)}"
        write_text_atomic(path, dump_json({"owner": made}))
        return made

    def _lease_free(self, state: dict[str, Any], now: str) -> bool:
        """Whether nobody holds the lease, so that this manager has to take it before it acts.

        :class:`LeaseHeld` while another manager's lease is in force. A lease
        this manager holds is not renewed here: a repeated ``step`` changes
        nothing, so the action it shows keeps its revision.
        """
        held = leases.status(state, self.owner, now)
        if held == leases.OTHER:
            leases.acquire(copy.deepcopy(state), self.owner, now, seconds=self.lease_seconds)  # raises
        return held == leases.FREE

    def _take_lease(self, state: dict[str, Any], now: str) -> list[dict[str, Any]]:
        """Take the lease in ``state``, or renew it when half of it is gone; the caller saves.

        :class:`LeaseHeld` while another manager's lease is in force. An
        event when the lease was taken, none for a renewal.
        """
        held = leases.status(state, self.owner, now)
        if held == leases.MINE and seconds_between(now, state["lease"]["expires_at"]) >= self.lease_seconds / 2:
            return []
        before = leases.generation(state)
        taken = leases.acquire(state, self.owner, now, seconds=self.lease_seconds)
        if taken["generation"] == before:
            return []
        # Kept until the save: the end of the lease may still be fitted to the action that comes next.
        self._lease_event = {"event": "lease_taken", "owner": self.owner, "generation": taken["generation"],
                             "expires_at": taken["expires_at"]}
        return [self._lease_event]

    def _agent_seconds(self) -> int:
        return max(self.lease_seconds, leases.AGENT_SECONDS)

    def _hold_for_agent(self, state: dict[str, Any], now: str) -> list[dict[str, Any]]:
        """Before a save: fit the lease this manager holds to the action that comes next.

        An agent may work for an hour while its manager saves nothing; with
        the short lease a second manager would be shown the same action and
        start the same work. So the lease lasts until an agent can answer,
        and is short again once the next action is not an agent's (D-046).

        It also keeps the record of the agent action that is out
        (``state["issued"]``); the events to store with the save.
        """
        agent = actions.spec_for(next_action(state).name).actor == actions.ACTOR_AGENT
        seconds = self._agent_seconds() if agent else self.lease_seconds
        leases.fit(state, self.owner, now, seconds)
        taken, lease = self._lease_event, state["lease"]
        if taken is not None and lease is not None and (taken["owner"], taken["generation"]) == (lease["owner"], lease["generation"]):
            taken["expires_at"] = lease["expires_at"]  # the entry of the journal says what the save stores
        return self._track_issued(state, now) + self._note_model(state, now)

    def _track_issued(self, state: dict[str, Any], now: str) -> list[dict[str, Any]]:
        """Record which agent action is out, since when, and until when a result is expected.

        The identifier comes from the state (:func:`action_key`), so the
        same work keeps its identifier. When the time for a result has passed
        the same action is issued again: the record counts it, nothing else
        changes. While the run is paused or limited nothing new is recorded.
        """
        waited = next_action(state, ignore_pause=True)
        agent = actions.spec_for(waited.name).actor == actions.ACTOR_AGENT
        key = action_key(state, waited) if agent else None
        issued = state["issued"]
        if key is None:
            state["issued"] = None
            return []
        if issued is not None and issued["id"] != key:
            issued = state["issued"] = None
        if state["pause_requested"] or state["limit"] is not None or is_stop(state["wait"]):
            return []
        found = self._choice(state, waited, now)
        if found is not None and found[1]["model"] is None:
            return []  # no model is left for it: the run waits next, and nothing is handed out
        deadline = shifted(now, self._agent_seconds())
        if issued is None:
            state["issued"] = {
                "id": key, "action": waited.name, "phase_id": waited.phase_id, "at": now, "last_at": now,
                "deadline": deadline, "count": 1,
            }
            return []
        if not reached(issued["deadline"], now):
            return []
        issued.update(last_at=now, deadline=deadline, count=issued["count"] + 1)
        return [{"event": "action_reissued", "id": key, "action": waited.name, "phase": waited.phase_id,
                 "count": issued["count"]}]

    def _overdue(self, state: dict[str, Any], now: str) -> bool:
        issued = state["issued"]
        return issued is not None and reached(issued["deadline"], now)

    # -- public calls ---------------------------------------------------------

    def start(
        self,
        request: Any,
        *,
        local_remote_push: bool = False,
        allow_self: bool = False,
    ) -> Result:
        """Start a run, or show the one that is active.

        A run that exists is never continued by ``start``: it is shown, without
        a write anywhere, or the request is refused when it asks for another
        execution mode (D-113). Going on with it is the owner's own order,
        ``resume``. Everything that can refuse the request is checked before
        the first file is written. ``local_remote_push`` lets a simulation push its
        phase branches to an ``origin`` that is a directory on this machine.
        """
        wanted = validate_request(request)
        if looks_secret(wanted["text"]):
            # A request is stored word for word. A secret is never stored, so
            # the request is refused instead of rewritten.
            raise ValidationError(
                "the request holds what looks like a credential; nothing was started. Remove it from the "
                "request and give the secret to the project another way",
                problems=_secret_places(wanted["text"], "request.text"),
            )
        # The literal value of a password or key may be an example, so it refuses nothing. It is not stored either.
        asked, wanted["text"] = wanted["text"], redact(wanted["text"])
        masked = ["the request"] if wanted["text"] != asked else []
        git = Git(str(self.project), runner=self.runner)
        self._require_project(git, allow_self)
        self._refuse_two_copies()

        # Read without a write: a request that finds a run changes nothing of it.
        active = self.store.read_only_index()["active"]
        if active is not None and wanted["store"] == "branch" and not isinstance(self.store, BranchStore):
            raise StateError(
                f"the run {active!r} is kept in the local store of this checkout; it is not moved to a service "
                "branch, and one run at a time is supported"
            )
        if active is not None:
            return self._existing_run(active, wanted)
        self.store.refuse_unlisted(read_only=True)
        # A new task is kept where its own request says (D-115). That a checkout holds the runs of a
        # service branch never sends a task there, and local files are not mixed into that copy.
        if isinstance(self.store, BranchStore) and wanted["store"] != "branch":
            choice = "" if wanted["simulate"] else (
                "start it with --store branch (typed as /gvidanto:start --store-branch) to keep this task on that branch, or ")
            raise StateError(
                f"this checkout holds the runs of the service branch {self.store.branch}, and a new task goes there "
                f"only when its own request asks for it: nothing was started or written. To go on, {choice}start "
                "it in a separate clone, which keeps it locally"
            )

        # The settings of this start, before the first file is written: saved preferences that cannot be
        # read refuse the start, because the defaults could be wider than what the owner saved.
        resolved = self._resolve_settings(wanted["explicit"])
        policy = resolved.policy()
        problems = models.policy_problems(policy)
        if resolved.merge_method() is not None and resolved.merge_method() not in MERGE_METHODS:
            problems.append(f"workflow.merge_method: expected {', '.join(MERGE_METHODS)} or auto")
        if resolved.target_checks() not in TARGET_CHECKS:
            problems.append(f"workflow.target_checks: expected {' or '.join(TARGET_CHECKS)}")
        problems.extend(loop_limit_problems(resolved.loop(), "limits", complete=True))
        problems.extend(workflow_problems(resolved.workflow()))
        if problems:
            raise ValidationError("the settings of this start are not valid; nothing was started", problems=problems)
        strict = policy["models"]["priority"][0] if policy["models"]["mode"] == "strict" else None
        if strict is not None and self._manager_model not in (None, strict):
            raise StateError(self._strict_text(strict, self._manager_model, started=False))

        plan_text: str | None = None
        source: dict[str, Any] | None = None
        if wanted["plan_file"] is not None:
            plan_text, source = intake.load_plan_file(self.project, wanted["plan_file"], runner=self.runner)
            if looks_secret(plan_text):
                raise ValidationError(
                    "the plan file holds what looks like a credential; nothing was started. Remove it from the "
                    "file and give the secret to the project another way",
                    problems=_secret_places(plan_text, "plan_file"),
                )
            if redact(plan_text) != plan_text:
                masked.append("the copy of the plan file")
                plan_text = redact_apart(plan_text)
        target = self._target(git, wanted["target"])
        host, slug, backend, push = self._backend(git, wanted["simulate"], local_remote_push)
        try:
            fetched = workspace.target_commit(self.project, target, fetch=push, runner=self.runner)
        except GitError as error:
            raise ProjectError(self._unread(target, error)) from error
        held_a_copy = (self.root / MARKER_NAME).exists()
        if wanted["store"] == "branch":
            self._use_branch_store(target, backend, push, host, slug, public=wanted["store_public"],
                                   deploy_unknown=wanted["store_deploy_unknown"])
            # The history goes to the branch with the run's memory where nobody but the repository's own people
            # reads it. In a public repository it needs a consent of its own (D-171).
            # The reason is kept: ``private`` holds only while the repository is (D-171).
            self._history_upload = {
                "upload": "consent" if wanted["history_public"] else "private" if self._branch_private else "no",
                "records_public": wanted["store_public"],
            }
            active = self.store.read_only_index()["active"]
            # Before anything is written into the run directory, as in every other way a checkout
            # comes to a run: its files are never left untracked and not ignored.
            workspace.ensure_excluded(self.project, runner=self.runner)
            if active is not None:
                # Another checkout started a run on this service branch: it is shown, not doubled.
                return self._existing_run(active, wanted)
            self.store.refuse_unlisted(read_only=True)
        try:
            plan_mode = resolved.planning()
            found, source_text = planflow.read_plan(wanted["text"], plan_text)
            detection = planflow.choose(found, plan_mode["mode"], explicit=plan_mode["explicit"], text=source_text)
            now = self.clock()
            project_id = wanted["project"] or make_project_id(wanted["text"], now)
            if self.store.exists(project_id) or project_id in self.store.read_index()["archived"]:
                raise StateError(f"the project identifier {project_id!r} was used before; choose another one")
            state = new_state(
                project_id=project_id,
                request_text=wanted["text"],
                mode=detection.mode,
                detection=planflow.with_reading(detection, source_text, file=plan_text is not None,
                                                mode=plan_mode["mode"]),
                target=target,
                now=now,
                host=host,
                slug=slug,
                backend=backend,
                push=push,
                plan_source=source,
                plan_only=wanted["plan_only"],
                language=wanted["language"],
                merge_method=resolved.merge_method(),
                loop=resolved.loop(),
                target_checks=resolved.target_checks(),
                policy=policy,
                workflow=resolved.workflow(),
                planning=new_planning(plan_mode["mode"], review=plan_mode["review"]),
                timezone=wanted["timezone"] or resolved.timezone(),
                history={**resolved.history(), **self._history_upload},
            )
            if state["mode"] == "PLAN":
                planflow.ask_stages(state)  # a goal has its survey, which asks it beside the other questions
                if open_questions(state):
                    state["prep"] = "ASK"
            for item in wanted["grants"]:
                # A decision given with the request is stored like an answer:
                # for this run only, with the owner's words.
                state["grants"].append(
                    {
                        "kind": item["kind"],
                        "decision": item["decision"],
                        "scope": {"project_id": project_id, "repo": slug, "branch": target},
                        "question_id": None,
                        "quote": redact(item["quote"].strip()),
                        "at": now,
                        "expires_at": survey.grant_expiry(item["kind"], item["decision"] == "granted", None, now),
                    }
                )
            lease_events = self._take_lease(state, now)
            lease_events += self._apply_manager(state, now)
            settle(state, now)
            lease_events += self._hold_for_agent(state, now)
            if state["recovery"]["issue"] is not None:
                state["recovery"]["issue"]["revision"] = state["revision"]  # creating a run does not count it up

            workspace.ensure_excluded(self.project, runner=self.runner)
            self._repair()
            first = next_action(state)
            if first.name in READS_TARGET:
                # What the first Planner reads is made before the run exists: a target that
                # cannot be read refuses the start, and nothing of the run is left behind.
                try:
                    lease_events += self._target_events(state, first, self._ensure_target(state, first, fetched))
                except (GitError, ProjectError) as error:
                    self._drop_exchange(project_id)
                    raise ProjectError(self._unread(target, error)) from error
            event = {
                "event": "run_started",
                "results": "recorded",  # an accepted result of an agent is journalled from the first one on
                "mode": detection.mode,
                "backend": backend,
                "push": push,
                "target": target,
                "plan_only": wanted["plan_only"],
                "grants": [f"{item['kind']}={item['decision']}" for item in wanted["grants"]],
            }
            recorded = {
                "event": "policy_recorded",
                "mode": policy["models"]["mode"],
                "recovery": "auto" if policy["recovery"]["auto"] else "manual",
                # Where a setting came from, never its value: only settings that are not the built-in default.
                "origins": {
                    str(key): str(origin) for key, origin in sorted(dict(resolved.origins).items())
                    if origin in ("user", "project", "run")
                },
            }
            try:
                self.store.create(state, events=[event, recorded, *lease_events], plan_text=plan_text)
            except BaseException:
                self._drop_exchange(project_id)
                raise
        except BaseException as error:
            # A start that stored nothing leaves the storage of this checkout as it found it: reading
            # the service branch copies it here, and that copy would refuse the next local task.
            if wanted["store"] == "branch" and not held_a_copy and isinstance(self.store, BranchStore):
                _say(error, self.store.forget())
            raise
        said = {}
        if masked:
            said["masked_notice"] = (
                f"In {' and '.join(masked)} a value that looks like a password or a key was replaced by {MASK} (numbered "
                "where a plan has several): it is not stored in the run or put into a brief. A plan file in the repository "
                "still holds it, and an agent that reads the repository can see it there. If the task needs the value, give "
                "it to the project another way; if it was only an example, say so in words."
            )
        if not zones.is_known(state["timezone"]):
            said["timezone_notice"] = (
                f"This computer has no data for the time zone {state['timezone']}: times are shown in the zone of the "
                "computer instead, always with their offset from UTC. Check the spelling of the name."
            )
        return self._step(said)

    def step(self) -> Result:
        """Perform the module's own actions and return the first one for somebody else."""
        return self._step({})

    def submit(self, action_name: Any, expected_revision: Any, payload: Any, *, model: Any = None) -> Result:
        """Hand in the result of the pending action.

        The result must name the pending action and the revision it was
        issued for. Anything else is refused before a single byte changes.
        ``model`` is the alias of the model the Manager says the agent ran
        on; it is journalled as reported and never taken as verified.
        """
        if not isinstance(action_name, str):
            raise ValidationError("the action name is not a text")
        actions.spec_for(action_name)
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise ValidationError("the revision is a whole number from 0")
        if model is not None and model not in models.ALIASES:
            raise ValidationError(
                "the model is not a supported alias; nothing was recorded",
                problems=[f"model: expected one of {', '.join(models.ALIASES)}, or nothing when it is not known"],
            )
        state = self.store.load(self._active())
        self._refuse_strict(state)
        accepted = state["revision"]
        if still_taken(state, expected_revision):
            # Records that left the work alone moved the revision (a model that was passed over, the
            # model of the Manager's session, a pause): the result of the action that is out is taken once,
            # for whichever revision of them it was issued at.
            accepted = expected_revision
        if state["pause_requested"] or state["limit"] is not None:
            # A paused or limited run takes one thing: the result of the
            # action that was issued just before the first pause or limit
            # record, for the revision it was issued at. Every record (a pause,
            # a limit, a limit again with its reset time) moved the revision
            # by one; ``held_at`` is the revision after the last of them, so
            # nothing else was saved since when it is the stored one. Once
            # that result is in, or when nothing was pending, nothing is taken.
            if expected_revision == state["revision"]:
                why = "paused" if state["pause_requested"] else "stopped at the Claude usage limit"
                raise ActionMismatch(
                    f"the run is {why}: no action is issued, so no result is recorded until it is resumed",
                    detail={"pending": "NONE", "submitted": action_name},
                )
        if expected_revision != accepted:
            raise StaleRevision(
                f"the result was made for revision {expected_revision}, but the run is at revision "
                f"{state['revision']}; ask for the next step and answer that one",
                detail={"expected": expected_revision, "stored": state["revision"]},
            )
        pending = next_action(state, ignore_pause=True)
        if action_name != pending.name:
            raise ActionMismatch(
                f"the run waits for {pending.name}, not for {action_name}; nothing was recorded",
                detail={"pending": pending.name, "submitted": action_name},
            )
        handler = self._handlers().get(action_name)
        if handler is None:
            raise ActionMismatch(f"nothing can be submitted for {action_name} in this version")
        role = actions.spec_for(action_name).role
        by_agent = actions.spec_for(action_name).actor == actions.ACTOR_AGENT
        if model is not None:
            if state["policy"] is None or not by_agent or role is None:
                raise ValidationError(
                    "a model is named only with the result of an agent action of a run that has a model policy; "
                    "nothing was recorded",
                    problems=["model: leave the option out"],
                )
            order = routing.order_for(state, role)
            if model not in order:
                raise ValidationError(
                    f"the model {model} is not one this run issues for the {role}; nothing was recorded. "
                    "Hand the same result in again without --model; the subagent need not run again",
                    problems=[f"model: expected one of {', '.join(order)}, or nothing when it is not known"],
                )
        new = copy.deepcopy(state)
        now = self.clock()
        self._reported_model = model
        self._stored_lease = state["lease"]
        try:
            if isinstance(payload, str):
                obj, notes = agentio.parse_result(payload)
            elif isinstance(payload, dict):
                obj, notes = copy.deepcopy(payload), []
            else:
                raise ValidationError(
                    "the result is not a JSON object", problems=["expected the text of a JSON object"]
                )
            lease_events = self._take_lease(new, now)
            events = lease_events + handler(new, pending, obj, now)
        except WorkHalted as halted:
            raise halted.error
        except ValidationError as error:
            if actions.spec_for(action_name).actor == actions.ACTOR_AGENT:
                # A handler that changes a work tree saves the lease first: the refusal is counted on that run.
                self._result_refused(self._as_stored(state, new), pending, error, now)
            raise
        now = self.clock()  # a result may have been checked for long
        if notes:
            events.append({"event": "result_repaired", "action": action_name, "notes": notes})
        if by_agent:
            # One result was taken, however often an agent was launched for it.
            events.append({"event": "result_accepted", "id": action_key(state, pending) or action_name,
                           "action": action_name, "phase": pending.phase_id})
        if by_agent and new["policy"] is not None:
            # An agent answered: the run made progress, so a later limit starts a new row of attempts.
            events += self._note_success(new, model, expected_revision)
            if model is not None:
                events.append({
                    "event": "model_used", "id": action_key(state, pending) or action_name, "action": action_name,
                    "role": role, "requested": state["recovery"]["last_models"].get(role), "model": model,
                    "source": "reported",
                })
        events += self._apply_manager(new, now)
        events += self._review_model_wait(new, now)
        settle(new, now)
        events += self._hold_for_agent(new, now)
        if new["limit"] is not None:
            # The last result of a limited run is in: no manager moves it until the owner resumes.
            events += self._give_back(new, now, "limit")
        # The lease may have been saved while the result was checked: ``new`` then carries that revision.
        self._handed = f"the result of {action_name}"
        self.store.save(new, expected_revision=new["revision"], events=self._unrecorded(events))
        self._ensure_records(new)
        return self._step({})

    def _result_refused(self, state: dict[str, Any], pending: Pending, error: ValidationError, now: str) -> None:
        """Record that the result of an agent was refused, and stop the run at the last one allowed in a row.

        The refusal goes into the journal and leaves the state as it is, so
        the command the guide named still takes the result of a new agent.
        Refusals of the same action with nothing else recorded in between
        form a row; the one that makes it ``REFUSED_RESULTS`` long stops the
        run for the owner and is raised with that said (P8-AC7). A paused or
        limited run is not stopped on top, and nothing is written while
        another manager holds the run.
        """
        try:
            self._lease_free(state, now)
        except LeaseHeld:
            return
        project_id = state["project_id"]
        key = action_key(state, pending) or pending.name
        after, known = 1, 1
        for entry in reversed(self.store.entries(project_id)):
            if entry is None or entry.get("event") in STORE_EVENTS:
                # What the store says about itself is nothing the run did. A line that cannot be read ends no row
                # either, so damage never gives a new count. It is not counted: the command whose entry was cut off
                # gave no answer, and its result is handed in again.
                continue
            if entry.get("event") != "result_refused" or entry.get("id") != key:
                break
            counted = entry.get("n")  # its own place in the row: refusals before it whose lines were lost are in it
            known = max(known, after + (counted if isinstance(counted, int) and not isinstance(counted, bool) else 1))
            after += 1
        row = max(known, after)
        reason = squeeze(redact("; ".join([error.message, *error.problems])))[:REFUSAL_TEXT]
        event = {
            "event": "result_refused", "action": pending.name, "id": key, "phase": pending.phase_id, "n": row,
            "limit": REFUSED_RESULTS, "reason": reason,
        }
        if row < REFUSED_RESULTS or state["pause_requested"] or state["limit"] is not None:
            try:
                self._journal(state, event)
            except StoreConflict as busy:
                # Uncounted, the run would ask for the same result without end.
                raise StoreConflict(
                    f"{error.message}; and the store was busy, so this refusal could not be recorded: nothing was "
                    "counted. Hand the same result in again", detail=busy.detail,
                ) from None
            return
        new = copy.deepcopy(state)
        where = pending.name if pending.phase_id is None else f"{pending.name} of phase {pending.phase_id}"
        detail = f"{where}: {row} results in a row were refused; the last reason {DATA_LABEL} {_quoted(reason)}"
        events = [*self._take_lease(new, now), event, _block(new, "results_refused", now=now, detail=detail,
                                                               recheck=True)]
        settle(new, now)
        self.store.save(new, expected_revision=state["revision"], events=events)
        self._ensure_records(new)
        raise ValidationError(
            f"{error.message}; {row} results in a row were refused: the run is stopped for the owner",
            problems=error.problems,
        ) from None

    def run_records(
        self, last: int = 1, target: str | None = None, run: str | None = None
    ) -> list[dict[str, Any]]:
        """The records of the newest ``last`` runs of this project, newest first; reads only.

        ``run`` names one run instead: only its records are read, and an
        unknown one is refused.

        The active run comes first, then the archived ones from the most
        recently closed. Each is one snapshot of the store
        (:meth:`LocalStore.read_only_run`); a run whose records cannot be
        read is returned with the error, so that it is reported as unknown.
        No lease is taken and no file is created or changed.
        """
        self._discover_store(read_only=True, target=target)
        found: list[dict[str, Any]] = []
        # The index and every run are read from one version of the store (one commit of a service branch).
        with self.store.read_only_pinned():
            index = self.store.read_only_index()
            order = [*index["archived"], *([index["active"]] if index["active"] is not None else [])]
            if index["active"] is None and (run is None or run not in order):
                # A run the list lost is not left out without a word.
                self.store.refuse_unlisted(read_only=True)
            if run is not None and run not in order:
                raise NoActiveRun(f"this project has no run {run!r}; history lists the runs it has")
            for project_id in list(reversed(order))[: max(1, last)] if run is None else [run]:
                status = "active" if project_id == index["active"] else "archived"
                try:
                    snapshot = self.store.read_only_run(project_id)
                except GvidantoError as error:
                    snapshot = {"files": {}, "source": None, "consistent": False,
                                "error": {"code": error.code, "message": error.message}}
                except OSError as error:  # a file that cannot be read makes this run unknown, not the report
                    snapshot = {"files": {}, "source": None, "consistent": False,
                                "error": {"code": "UNREADABLE", "message": type(error).__name__}}
                found.append({**snapshot, "project_id": project_id, "status": status})
            # A run closed while it was read would carry the wrong label: the snapshot is then not consistent.
            if self.store.read_only_index() != index:
                for item in found:
                    item["consistent"] = False
        return found

    def status(self, target: str | None = None) -> Result:
        """Where the run stands. Reads only: no file or directory is created.

        In a checkout without a run of its own, a run on the service branch of
        the origin is found and read from the branch (F10).
        """
        self._discover_store(read_only=True, target=target)
        active = self.store.read_only_index()["active"]
        if active is None:
            self.store.refuse_unlisted(read_only=True)
            action = actions.make_action("NONE", NO_RUN_REASON, phase_id=None, expected_revision=0)
            text = "There is no Gvidanto run in this project. Start one with /gvidanto:start\n"
            return Result(action, actions.ACTOR_NONE, None, guide.for_status(), text, dict(_EMPTY_SUMMARY))
        state = self.store.read_only_load(active)
        now = self.clock()
        noted = limitnote.standing(self.root, state, now)
        records = self._records_notice(active)
        pending = next_action(state)
        inputs: dict[str, Any] = {"read_only": True}
        if pending.name == "ASK_OWNER":
            inputs.update(self._question_inputs(state))
        action = actions.make_action(
            pending.name, pending.reason, phase_id=pending.phase_id, expected_revision=state["revision"], inputs=inputs
        )
        return Result(
            action,
            actions.actor_of(action),
            actions.role_of(action),
            guide.for_status(),
            render.status_text(state, now=now, zone=zones.resolve(state["timezone"]))
            + (render.limit_note_line(noted) if noted is not None else "")
            + "".join(f"{line}\n" for line in records),
            {**_summary(state, now), **({"limit_noted_at": noted["at"]} if noted is not None else {}),
             **({"records": records} if records else {})},
        )

    def _records_notice(self, active: str) -> list[str]:
        """What of the records of the active run is not whole, for a person. Reads only; empty when all is well."""
        found = []
        with self.store.read_only_pinned():
            data = self.store.read_only_journal(active)
            others = self.store.unlisted(self.store.read_only_index(), read_only=True)
        damage = runindex.damage_text(data)
        if damage is not None:
            found.append(f"The journal of this run is damaged: {damage}. The run goes on from its state; what the "
                         "damage said is not known, it is kept as it is, and it never gives a new count of attempts.")
        if runindex.says_closed(data):
            found.append(CLOSED_BY_JOURNAL.format(run=active))
        if others:
            found.append("The list of runs does not know " + "; ".join(run.text for run in others) + ". Nothing is done "
                         "for it. Finish or close the active run first; `doctor` says what can be done then.")
        return found

    def pause(self, target: str | None = None, *, store_public: bool = False) -> Result:
        """Store a pause request. Nothing is closed, deleted or undone.

        ``store_public`` is the owner's consent of :meth:`resume`, given with
        this command: it is recorded with the pause, and nothing goes on.

        A run on the service branch of the origin is found from a checkout
        without a run of its own, as ``resume`` finds it (F10).
        """
        with self._found_store(target=target):
            self._for_command("pause", store_public)
            return self._pause(store_public)

    def _for_command(self, name: str, store_public: bool) -> None:
        """Tell a service-branch store which command it works for; the consent is about such a store only."""
        if isinstance(self.store, BranchStore):
            self.store.asked = name
        elif store_public:
            raise StateError("--store-public is about a run kept on a service branch; this one is kept in this checkout")

    @staticmethod
    def _accept_public(state: dict[str, Any]) -> list[dict[str, Any]]:
        """The owner's consent to records in a public repository, in ``state``; the event of a new one."""
        if state["history"]["records_public"]:
            return []
        state["history"]["records_public"] = True
        return [{"event": "public_records_accepted"}]

    def _pause(self, store_public: bool = False) -> Result:
        state = self.store.load(self._active())
        new = copy.deepcopy(state)
        events = self._accept_public(new) if store_public else []
        if not state["pause_requested"]:
            new["pause_requested"] = True
            events.append({"event": "pause_requested"})
        if events:
            _record_hold(new, state)
            settle(new, self.clock())
            self.store.save(new, expected_revision=state["revision"], events=events)
        return self._shown()

    def _shown(self) -> Result:
        """The next step after a record anybody may make (a pause, a limit), or only the status.

        The owner may record from any session: while another manager holds
        the run, or when this session may not move it (a strict policy and
        another model), the record stands and the status is shown.
        """
        if self._strict_problem(self.store.load(self._active())) is not None:
            return self.status()
        try:
            return self._loop({})
        except (LeaseHeld, StoreConflict):
            return self.status()

    @staticmethod
    def _give_back(state: dict[str, Any], now: str, reason: str) -> list[dict[str, Any]]:
        """End the lease of a run that no manager may move now; the event names whose lease it was."""
        generation = leases.generation(state)
        owner = leases.end(state, now)
        if owner is None:
            return []
        return [{"event": "lease_released", "owner": owner, "generation": generation, "reason": reason}]

    def resume(self, payload: Any = None, target: str | None = None, *, store_public: bool = False) -> Result:
        """Continue the run. Resuming carries no answer and grants nothing.

        ``store_public`` is the owner's consent, given with this command, that
        the records of a run on a service branch are in a public repository:
        the one the start asks for, for a repository that was opened since.

        ``payload`` may name the language the user writes in now, as
        ``{"language": tag}``, and give what a blocked review said it needs
        as ``{"evidence": text}``; nothing else can be handed in here. The
        evidence is data for the next Reviewer and settles nothing.
        """
        language, evidence = _resume_payload(payload) if payload is not None else (None, None)
        self._repair()
        with self._found_store(target=target):
            self._for_command("resume", store_public)
            if store_public:
                self._accept_public_records()
            return self._resume(language, evidence)

    def _accept_public_records(self) -> None:
        """Record the owner's consent to records in a public repository, before anything else of a resume."""
        state = self.store.load(self._active())
        new = copy.deepcopy(state)
        events = self._accept_public(new)
        if not events:
            return
        self._lease_free(state, self.clock())  # refused while another manager holds the run
        if actions.spec_for(next_action(state, ignore_pause=True).name).actor == actions.ACTOR_AGENT:
            _record_hold(new, state)  # the result of the agent that is out is still taken once
        self.store.save(new, expected_revision=state["revision"], events=events)

    def _resume(self, language: str | None, evidence: str | None = None) -> Result:
        self._refuse_two_copies()
        self._take_up_note()
        active = self._active()
        state = self.store.load(active)
        now = self.clock()
        self._lease_free(state, now)  # refused while another manager holds the run
        self._owner_resumes = True
        self._refuse_strict(state)
        if evidence is not None and not (
            is_stop(state["wait"]) and state["wait"]["observation"].startswith(BLOCKS["review_blocked"].reason)
        ):
            raise StateError("no review of this run waits for evidence; nothing was recorded")
        read = state
        if self._restores_work(state):
            state = self._claimed(state, now)
        # Only this checkout changed: the journal says so, with what else is saved.
        restored = self._restore_work(state)
        new = copy.deepcopy(state)
        self._stored_lease = state["lease"]
        events: list[dict[str, Any]] = list(restored)
        # The manager of a run that goes on resumes it, for example to state the model of its session: the
        # agent stays at work, so what is recorded here keeps its result like any other such record.
        at_work = (
            leases.status(read, self.owner, now) == leases.MINE and not self._overdue(state, now)
            and state["limit"] is None
            and actions.spec_for(next_action(state).name).actor == actions.ACTOR_AGENT
        )
        if language is not None and language != new["language"]:
            new["language"] = language
            events.append({"event": "language_changed", "language": language})
        if new["pause_requested"]:
            new["pause_requested"] = False
            events.append({"event": "resumed"})
        if new["limit"] is not None:
            if new["policy"] is not None:
                new["recovery"]["waited"] = models.waited_seconds(new["recovery"], new["limit"], now)
                new["recovery"]["issue"] = None  # what goes on is handed out anew
            new["limit"] = None
            events.append({"event": "limit_cleared"})
        if new["policy"] is not None:
            # The owner says: try again. Models passed over for a limit or as unavailable are tried
            # again; one that would need paid credits stays passed over for the whole run.
            recovery = new["recovery"]
            cleared = sorted(name for name, skip in recovery["skipped"].items() if skip["reason"] != "paid")
            for name in cleared:
                del recovery["skipped"][name]
            recovery.update(attempts=0, last_attempt_at=None, exhausted=False, since=None, step=0)
            if cleared:
                events.append({"event": "skips_cleared", "models": cleared})
            events += self._apply_manager(new, now)
            if held_from(state) is not None and model_wait(new)[0] == "paid":
                at_work = True  # nothing can be issued again: the result that is out is all that moves the run on
        for key in () if at_work else ("held_from", "held_at", "paused_from"):
            new["counters"].pop(key, None)
        wait = new["wait"]
        self._owner_looks_again(new)
        if wait is not None and wait["state"] in ("PAUSED", "WAIT_LIMIT"):
            new["wait"] = None
        elif is_stop(wait):
            replaced = self._review_resumed(new, wait["observation"], evidence)
            if replaced or new["counters"].get("recheck"):
                new["wait"] = None
                new["counters"].pop("recheck", None)
                events.append({"event": "block_rechecked", "observation": wait["observation"]})
                events += replaced
        missing = self._missing_work(new)
        blocked = is_stop(new["wait"])
        if missing and not blocked:
            events.append(self._missing_block(new, missing, now))
        elif not blocked:
            # A review of a commit the pull request left would be refused: go on from the facts now.
            changed = self._outside_changes(new, now)
            events += changed
            at_work = at_work and not changed
        elif not missing:
            # A stop that only an answer ends asks the owner to act, also on GitHub: what they did there counts.
            stood = new["wait"]["observation"]
            new, changed = self._look_behind_stop(new, now)
            if changed:
                events += [{"event": "block_rechecked", "observation": stood}, *changed]
                at_work = False
        settle(new, now)
        if new != state or self._overdue(new, now):
            events += self._take_lease(new, now)
            events += self._hold_for_agent(new, now)
            if at_work and not is_stop(new["wait"]):
                _record_hold(new, state)
            self.store.save(new, expected_revision=new["revision"], events=events)
        else:
            for event in restored:
                self._journal(state, event)
        return self._step({})

    def _note_tracked(self, found: workspace.TrackedRun) -> None:
        self._tracked = list(found.paths)
        self._tracked_unknown = found.error if not found.paths else None

    def _refused(self) -> bool:
        """Whether the run directory is tracked by Git, or Git could not say (D-086)."""
        return bool(self._tracked) or self._tracked_unknown is not None

    def _tracked_refusal(self) -> StateTracked:
        return _tracked_error(self._tracked, self._tracked_unknown)

    def continue_run(self) -> Result:
        """The continuation handler of a wake-up (P4-AC4, R-WAIT-5, R-WAIT-7, R-WAIT-8).

        It goes on with a run only when the owner already started and
        permitted it here: an active run of this repository, in execution, not
        archived, not paused, not waiting for the owner, and no other
        manager's lease in force. A recorded usage limit is ended only for a
        run with a model policy that recovers automatically, whose owner
        agreed to wake-ups, and only once the limit may be tried again as
        recorded, a bounded number of times (``gvidanto.recovery``); a session
        whose known model the run does not list drives nothing. Otherwise
        nothing changes and :class:`NotContinued` says why. It never starts a run, never changes a
        right, takes no text of the event that woke it, and answers no
        question of the owner. The policy comes from the installed plugin,
        never from the project, and the state never from a run directory that
        Git tracks; a run on a service branch is decided on as the remote
        branch holds it (F1). A stop that waits for an outside fact
        (``wake == "none"``) is looked at again; a stop for the owner is
        answered ``NOT_CONTINUED`` with the answer it needs (F9). The journal
        gets ``continued`` only with a save.
        """
        if self._refused():
            raise NotContinued(f"nothing was continued: {self._tracked_refusal().message}")
        git = Git(str(self.project), runner=self.runner)
        try:
            self._require_project(git, allow_self=False)
        except ProjectError as error:
            raise NotContinued(f"nothing was continued: {error.message}") from None
        if paths.is_inside(self.plugin_root, self.project):
            raise NotContinued(
                "nothing was continued: the plugin runs from inside the project, so the project would supply its "
                "own rules; a wake-up uses only the installed plugin"
            )
        problem = self._copies_problem()
        if problem is not None:
            raise NotContinued(f"nothing was continued: {problem}")
        try:
            with self._found_store(read_only=True, choose=(
                "a wake-up cannot choose one; the owner continues it with /gvidanto:resume and names the branch"
            )):
                return self._continue(git)
        except StateTracked as error:
            raise NotContinued(f"nothing was continued: {error.message}") from None

    def _continue(self, git: Git) -> Result:
        self._take_up_note()
        on_branch = isinstance(self.store, BranchStore)
        # On a service branch every decision is made on the branch as the remote holds it now.
        index = self.store.read_only_index() if on_branch else self.store.read_index()
        active = index["active"]
        if active is None:
            archived = index["archived"]
            try:
                self.store.refuse_unlisted(read_only=on_branch)
            except RunUnlisted as error:
                raise NotContinued(f"nothing was continued: {error.message}") from None
            raise NotContinued(
                "there is no active Gvidanto run in this repository"
                + (" (the last one was archived)" if archived else "")
                + "; a wake-up never starts one. Disable the scheduled task if it is no longer needed"
            )
        if runindex.says_closed(self.store.read_only_journal(active)):
            raise NotContinued(f"nothing was continued: {CLOSED_BY_JOURNAL.format(run=active)}")
        state = self.store.read_only_load(active) if on_branch else self.store.load(active)
        now = self.clock()
        problem = self._repository_problem(state, git)
        if problem is not None:
            raise NotContinued(f"the run {active!r} belongs to another repository ({problem}); nothing was continued")
        if state["prep"] == "DONE" or (state["wait"] is not None and state["wait"]["state"] == "DONE"):
            raise NotContinued(
                f"the run {active!r} is finished; nothing was continued. Disable the scheduled task: Gvidanto "
                "created none and does not remove one"
            )
        if state["prep"] != "EXEC":
            raise NotContinued(
                f"the run {active!r} is still being prepared with the owner (stage {state['prep']}); only the "
                "owner continues it, with /gvidanto:resume"
            )
        agreement = wakeup_agreement(state, now)
        if agreement[0] == "manual":
            raise NotContinued(
                f"the owner chose manual operation for the run {active!r}: a wake-up continues nothing, and only "
                "the owner continues it, with /gvidanto:resume. Disable the scheduled task: nothing it starts "
                "goes on"
            )
        if agreement[0] == "expired":
            raise NotContinued(
                f"the agreement to wake-ups for the run {active!r} ended at {agreement[1]}; nothing was continued. "
                "The owner continues the run with /gvidanto:resume. Disable the scheduled task if it is no "
                "longer needed"
            )
        if state["pause_requested"]:
            raise NotContinued(f"the run {active!r} is paused; only the owner continues it, with /gvidanto:resume")
        limited = state["limit"] is not None
        probe = state
        if limited:
            # What the run waits for behind the limit: a decision of the owner is not answered by a wake-up,
            # and it is named before the limit, whose end would not help.
            probe = copy.deepcopy(state)
            probe["limit"] = None
            if not is_stop(probe["wait"]):
                probe["wait"] = None
        waiting = _owner_need(probe)
        if waiting is not None:
            raise NotContinued(
                f"the run {active!r} waits for the owner ({waiting[0]}); it needs {waiting[1]}. A wake-up answers "
                "nothing for the owner: nothing was continued"
            )
        spent = self._technical_spent(state)
        if spent is not None:
            raise NotContinued(
                f"the run {active!r} waits for the owner: {spent}. Nothing was continued; the owner looks again with "
                "/gvidanto:resume"
            )
        if limited:
            self._recovery_allowed(state, active, agreement[0])
        try:
            self._lease_free(state, now)
        except LeaseHeld:
            holder = state["lease"] or {}
            raise NotContinued(
                f"another session holds the run {active!r} until {holder.get('expires_at')}; this wake-up did "
                "nothing"
            ) from None
        problem = self._manager_problem(state, active)
        if problem is not None:
            raise NotContinued(problem)
        if limited:
            self._recovery_due(state, active, now)
        if on_branch:
            # Continuing writes the copy of the branch into the checkout: it stays out of Git.
            workspace.ensure_excluded(self.project, runner=self.runner)
            loaded = self.store.load(active)
            if loaded["revision"] != state["revision"]:
                raise NotContinued(
                    f"the run {active!r} changed on its service branch while this wake-up read it; nothing was "
                    "continued, the next wake-up reads it again"
                )
            state = loaded
        recovered: list[dict[str, Any]] = []
        new = copy.deepcopy(state)
        if limited:
            recovered = self._recover(state, new, active, now)
        if self._restores_work(state):
            try:
                claimed = self._claimed(state, now)
            except StoreConflict:
                raise NotContinued(
                    f"the run {active!r} was changed by another session while this wake-up read it; nothing was "
                    "continued, the next wake-up reads it again"
                ) from None
            new.update({name: copy.deepcopy(claimed[name]) for name in ("revision", "updated_at", "views", "lease")})
            state = claimed
        restored = self._restore_work(state)
        self._stored_lease = state["lease"]
        events: list[dict[str, Any]] = list(recovered)
        wait = new["wait"]
        if is_stop(wait) and block_for(wait["observation"]).wake == "none" and new["counters"].get("recheck"):
            # Only a fact outside can end this stop, and a wake-up is the moment to read it again.
            events += self._technical_attempt(new, self._technical_cause(new))
            new["wait"] = None
            new["counters"].pop("recheck", None)
            events.append({"event": "block_rechecked", "observation": wait["observation"], "by": "wake-up"})
        if not is_stop(new["wait"]):
            missing = self._missing_work(new)
            if missing:
                events.append(self._missing_block(new, missing, now))
            else:
                changed = self._outside_changes(new, now)
                events += changed
                if not changed and not limited and self._overdue(new, now):
                    # A Reviewer the usage limit stopped did not fail: the same review goes on.
                    events += self._review_overdue(new, now)
        settle(new, now)
        lease_events = self._take_lease(new, now)
        if new != state or self._overdue(new, now):
            # Something is saved: the wake-up is journalled with it, in the same change set,
            # and counted: only a wake-up that was seen shows that a schedule exists (P8-AC2).
            new["wakeups"] = {**new["wakeups"], "observed": new["wakeups"]["observed"] + 1, "last_at": now}
            events = [*restored, {"event": "continued", "session": self._session}, *events, *lease_events]
            events += self._apply_manager(new, now)
            events += self._hold_for_agent(new, now)
            try:
                self.store.save(new, expected_revision=new["revision"], events=events)
            except StoreConflict:
                raise NotContinued(
                    f"the run {active!r} was changed by another session while this wake-up read it; nothing was "
                    "continued, the next wake-up reads it again"
                ) from None
        else:
            for event in restored:
                # Only this checkout changed: the journal says so, the state stays as it is.
                self._journal(state, event)
        return self._step({"continued": True})

    def _repository_problem(self, state: dict[str, Any], git: Git) -> str | None:
        """Why the stored run is not one of this checkout's repository, or ``None``."""
        url = git.remote_url("origin")
        host = slug = None
        if url is not None:
            try:
                ref = ghapi.RepoRef.from_remote(url)
            except UsageError:
                pass
            else:
                host, slug = ref.host, ref.slug
        repo = state["repo"]
        if repo["slug"] is not None and (repo["slug"], repo["host"]) != (slug, host):
            return f"it was started for {repo['slug']}, and the origin of this checkout is {slug or 'not on GitHub'}"
        if repo["slug"] is None and slug is not None:
            return f"it was started without a repository on GitHub, and the origin of this checkout is {slug}"
        return None

    def _drop_exchange(self, project_id: str) -> None:
        """Remove the exchange area of a start that stored no run.

        Two sessions can name a run alike: once a run of that name is stored,
        the area is that run's and stays. Looked at under the lock, so no run
        appears in between; a busy lock keeps the area.
        """
        with contextlib.suppress(StoreConflict, OSError), LocalStore.guard(self.root, self.clock):
            if not os.path.lexists(self.store.project_dir(project_id)):
                workspace.remove_tree(self.store.run_dir(project_id))

    @contextlib.contextmanager
    def _found_store(
        self, *, read_only: bool = False, target: str | None = None, choose: str | None = None
    ) -> Iterator[None]:
        """Work on the run found by :meth:`_discover_store`; a refusal leaves the checkout as it was.

        A checkout that held no copy of a service branch keeps none when the
        command is refused before it moved the branch, so the refusal does not
        decide where a later task may go (D-115).
        """
        original = self.store
        held = (self.root / MARKER_NAME).exists()
        self._discover_store(read_only=read_only, target=target, choose=choose)
        try:
            yield
        except BaseException as error:
            if not held and isinstance(self.store, BranchStore) and not self.store.wrote:
                _say(error, self.store.forget())
                self.store = original
            raise

    def _discover_store(
        self, *, read_only: bool = False, target: str | None = None, choose: str | None = None
    ) -> None:
        """In a checkout that keeps no run itself, find the run on the service branch of the origin.

        A fresh clone has no ``.gvidanto/``; a run kept on a service branch is
        found there, when the origin holds exactly one. Nothing is written by
        looking. A checkout whose run directory Git tracks is refused first,
        before anything of it is read (F1). Unless ``read_only``, the run
        directory is kept out of Git before the copy of the branch is written
        into it.
        """
        if not self._refused():
            found = workspace.tracked_run(self.project, runner=self.runner)
            if found.paths or workspace.run_directory_present(self.project):
                self._note_tracked(found)
        if self._refused():
            error = self._tracked_refusal()
            self.store = _RefusedStore(error)
            raise error
        named = None if target is None else workspace.store_branch(target)
        if isinstance(self.store, BranchStore):
            if named is not None and named != self.store.branch:
                raise StateError(
                    f"this checkout holds the runs of the service branch {self.store.branch}, not of {named}; use a "
                    "separate clone for that branch"
                )
            return
        if (self.root / INDEX_NAME).exists():
            kept = self.store.read_only_index()["target"]
            if target is not None and kept not in (None, target):
                raise StateError(f"the runs of this checkout are local and aim at {kept}, not at {target}")
            return
        if any(run.known for run in self.store.unlisted(self.store.read_only_index(), read_only=True)):
            return  # the runs are here and only their list is gone: no other store is looked for
        git = Git(str(self.project), runner=self.runner)
        if git.remote_url("origin") is None:
            return
        done = git.read_raw(["ls-remote", "--heads", "origin"])
        if not done.ok:
            return
        prefix = "refs/heads/" + workspace.STORE_BRANCH_PREFIX
        targets = sorted(
            ref[len(prefix):]
            for ref in (line.partition("\t")[2].strip() for line in done.stdout.splitlines())
            if ref.startswith(prefix)
        )
        if target is not None:
            if target not in targets:
                raise StateError(f"the origin has no service branch {named}")
            targets = [target]
        if not targets:
            return
        stores = {
            name: BranchStore(self.root, self.project, target=name, remote="origin", clock=self.clock,
                              runner=self.runner, private=self._private_now)
            for name in targets
        }
        if len(stores) > 1:
            # A closed run leaves its branch behind: only a branch with an active run can be meant.
            stores = {name: store for name, store in stores.items() if store.read_only_index()["active"] is not None}
            if not stores:
                return
        if len(stores) > 1:
            raise StateError(
                "the origin keeps active runs on several service branches (" + ", ".join(stores) + "); "
                + (choose or "repeat this command with --target BRANCH to say which one is meant")
            )
        self.store = next(iter(stores.values()))
        if not read_only:
            workspace.ensure_excluded(self.project, runner=self.runner)

    def _copies_problem(self) -> str | None:
        """Why two copies of Gvidanto would act on this project, or ``None`` (F11, D-083).

        The plugin refuses when the project holds the fallback copy; the
        fallback copy refuses when the plugin is enabled for the project in a
        settings file it can read. Managed settings, ``--plugin-dir`` and a
        plugin added at claude.ai cannot be seen from here.
        """
        copy_dir = self.project / paths.FALLBACK_MODULE_DIR
        if paths.is_inside(self.plugin_root, copy_dir):
            from gvidanto import fallback

            try:
                enabled = fallback.enabled_plugin(self.project, fallback.config_dir())
            except GvidantoError as error:
                enabled = [error.message]
            if enabled:
                return (
                    "this is the fallback copy inside the project, and the plugin is enabled as well ("
                    + "; ".join(enabled) + "); disable the plugin for this project or remove the copy "
                    "(uninstall-fallback)"
                )
            return None
        if (self.project / paths.FALLBACK_RECORD).is_file():
            return (
                f"the project holds the fallback copy of Gvidanto ({paths.FALLBACK_MODULE_DIR.as_posix()}/), and "
                "this is another copy; remove the fallback (uninstall-fallback) or disable the plugin for this project"
            )
        return None

    def _refuse_two_copies(self) -> None:
        problem = self._copies_problem()
        if problem is not None:
            raise ProjectError(f"nothing was started or continued: {problem}")

    def _restores_work(self, state: dict[str, Any]) -> bool:
        """Whether :meth:`_restore_work` would make a branch and a work tree here."""
        record = state["execution"]["phases"].get(state["execution"]["current"])
        return bool(record) and (
            len(self._missing_work(state)) == 2 or record["worktree"] is not None
            and record["stage"] not in ("READY", "DONE", "STOPPED") and partial.noted(self._worktree(record)) is not None)

    def _restore_work(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        """Recreate the branch and the work tree of the current phase when this checkout has neither.

        That is the case in a fresh checkout that continues a run of another
        one (a handover). The commit comes from the remote; when it is not
        there, nothing is recreated and the run stops with the missing work.
        Only the checkout changes: the state stays as it is.
        """
        current = state["execution"]["current"]
        record = state["execution"]["phases"].get(current) if current is not None else None
        if record is None or record["branch"] is None or record["stage"] in ("READY", "DONE", "STOPPED"):
            return []
        self._complete_records(record, state["repo"]["target"])
        if len(self._missing_work(state)) != 2 and partial.noted(self._worktree(record)) is None:
            return []  # one of them is here: what is missing is named, not recreated (missing_work)
        sha = record["head_sha"] or record["base_sha"]
        try:
            work = workspace.restore_phase(self.project, project_id=state["project_id"], phase_id=str(current),
                                           sha=sha, target=state["repo"]["target"], pull=record["pr"], runner=self.runner)
        except (GitError, ProjectError) as error:
            if partial.noted(self._worktree(record)) is not None:
                raise  # an incomplete work tree that is not replaced: the owner is told what is there (F17)
            return [{"event": "work_not_restored", "phase": current, "reason": error.message}]
        if not work.created:
            return []
        return [{"event": "work_restored", "phase": current, "branch": record["branch"], "sha": sha}]

    def _complete_records(self, record: dict[str, Any], target: str) -> None:
        """Give a shallow clone the base and the head of the phase with what lies between them (D-138).

        A session that goes on with a run in such a clone may have neither.
        What cannot be fetched is named afterwards by what needs it.
        """
        base, head = record["base_sha"], record["head_sha"]
        git = Git(str(self.project), runner=self.runner)
        if base is None or git.remote_url("origin") is None or not gitupdate.is_shallow(self.project, runner=self.runner):
            return
        branches = (target, record["branch"])
        workspace.recover_commit(self.project, base, branches=branches, runner=self.runner)
        if head is not None:
            workspace.recover_commit(self.project, head, branches=branches[::-1], pull=record["pr"], runner=self.runner)
            with contextlib.suppress(GitError):
                self._linked(base, head, record["branch"])

    def _existing_run(self, active: str, wanted: dict[str, Any]) -> Result:
        """What ``start`` answers when the project has a run: the run as it stands, read only.

        Nothing of the request is applied to it and no step of it is taken,
        whatever rights it holds: a module action such as a pending push would
        otherwise be carried out on behalf of a request that never asked for
        it. A request for another execution mode or target is refused with
        what differs and what the owner can do.
        """
        state = self.store.read_only_load(active)
        target = state["repo"]["target"]
        if wanted["target"] is not None and wanted["target"] != target:
            raise StateError(
                f"the run {active!r} for target branch {target!r} is active in this project; one run at a time "
                "is supported, so no second run was started"
            )
        conflicts = _mode_conflicts(state, wanted)
        # A checkout that keeps its runs on a service branch refuses a simulation even after the run is
        # closed, so closing it must not be offered as the way to one.
        kept = self.store.branch if isinstance(self.store, BranchStore) else None
        options = _existing_run_options(state, branch=kept, simulate=wanted["simulate"])
        if conflicts:
            raise RunConflict(
                f"the run {active!r} exists and does not match this request. Nothing was started, continued or "
                f"changed. {options}",
                problems=conflicts,
            )
        now = self.clock()
        pending = next_action(state)
        action = actions.make_action(
            "NONE",
            "a run already exists in this project; start does not continue it",
            phase_id=pending.phase_id,
            expected_revision=state["revision"],
            inputs={"resumed_existing": True, "run_action": pending.name},
        )
        text = (
            f"The run {active!r} already exists, so nothing was started, continued or changed. {options}\n\n"
            + render.status_text(state, now=now, zone=zones.resolve(state["timezone"]))
        )
        return Result(
            action, actions.ACTOR_NONE, None, guide.for_existing_run(), text, _summary(state, now)
        )

    def order_execute(self, payload: Any) -> Result:
        """The owner's explicit order to execute a plan that was only requested."""
        if isinstance(payload, str):
            payload, _ = agentio.parse_result(payload)
        if not isinstance(payload, dict) or set(payload) != {"quote"} or not _is_text(payload["quote"]):
            raise ValidationError(
                "the order is not valid; nothing was recorded",
                problems=["order: expected exactly quote, with the owner's own words"],
            )
        state = self.store.load(self._active())
        self._refuse_strict(state)
        if state["prep"] != "ORDER":
            raise StateError("no plan of this run waits for an order to execute; nothing was recorded")
        new = copy.deepcopy(state)
        now = self.clock()
        self._lease_free(state, now)  # refused while another manager holds the run
        events = self._take_lease(new, now)
        self._to_execution(new)
        settle(new, now)
        events += self._hold_for_agent(new, now)
        events.insert(0, {"event": "execution_ordered", "quote": redact(payload["quote"].strip())})
        self.store.save(new, expected_revision=state["revision"], events=events)
        return self._step({})

    def answer(self, choice: Any, revision: Any, payload: Any) -> Result:
        """The owner's answer to a stop that needs one decision of the owner (P4-AC9).

        Each stop takes its own choices (``state.STOP_CHOICES``).
        ``fix`` gives the Implementer one more fix round for what is open;
        ``stop-phase`` ends the phase without a merge and leaves its pull
        request open. The owner's words are stored as data. The answer is
        recorded and applied in one save; anything that does not fit (no
        such stop, another stop, a stale revision, an unknown choice, a
        paused run, another manager's lease) is refused before a byte
        changes. No answer approves a change, drops a finding or changes
        a right, and one allows a merge: ``accept-unreported`` lets a reviewed
        head be merged without a remote result.
        """
        if not isinstance(choice, str) or choice not in ANSWER_CHOICES:
            raise ValidationError(
                "the answer is not one a stop takes; nothing was recorded",
                problems=[f"choice: expected one of {', '.join(ANSWER_CHOICES)}"],
            )
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise ValidationError("the revision is a whole number from 0")
        if isinstance(payload, str):
            payload, _ = agentio.parse_result(payload)
        if not isinstance(payload, dict) or set(payload) != {"quote"} or not _is_text(payload["quote"]):
            raise ValidationError(
                "the answer is not valid; nothing was recorded",
                problems=["answer: expected exactly quote, with the owner's own words"],
            )
        state = self.store.load(self._active())
        self._refuse_strict(state)
        now = self.clock()
        self._lease_free(state, now)  # refused while another manager holds the run
        if state["pause_requested"] or state["limit"] is not None:
            why = "paused" if state["pause_requested"] else "stopped at the Claude usage limit"
            raise StateError(f"the run is {why}; resume it first, then answer; nothing was recorded")
        if revision != state["revision"]:
            raise StaleRevision(
                f"the answer was given for revision {revision}, but the run is at revision {state['revision']}; "
                "show the stop again and answer that one",
                detail={"expected": revision, "stored": state["revision"]},
            )
        found = answerable(state)
        if found is None:
            raise StateError(
                "the run is not stopped where an answer of the owner decides (loop protection, an unsettled dispute, "
                "an unresolved conflict, a commit from outside, or remote checks that never came); nothing was recorded"
            )
        code, phase_id = found
        if choice not in STOP_CHOICES[code]:
            raise StateError(
                f"this stop takes {' or '.join(STOP_CHOICES[code])}, and {choice} does not fit it; nothing was recorded"
            )
        pull_text = ""
        if choice in ("fix", "stop-phase"):
            changed, pull_text = self._changed_behind(state, phase_id, code, choice)
            if changed:
                raise StateError(
                    f"{changed}: that is another situation than the one the answer is about; nothing was recorded. "
                    "Run /gvidanto:resume: the run goes on from the pull request as it is now, or asks about it"
                )
        new = copy.deepcopy(state)
        self._stored_lease = state["lease"]
        number = len(new["answers"]) + 1
        entry = {
            "n": number,
            "phase": phase_id,
            "stop": code,
            "choice": choice,
            "quote": redact(payload["quote"].strip()),
            "observation": state["wait"]["observation"],
            "revision": revision,
            "at": now,
        }
        new["answers"].append(entry)
        events: list[dict[str, Any]] = [
            {"event": "owner_answered", "n": number, "phase": phase_id, "stop": code, "choice": choice,
             "quote": entry["quote"]}
        ]
        events += self._take_lease(new, now)
        record = new["execution"]["phases"][phase_id]
        if choice == "accept":
            new["wait"] = None
            new["counters"].pop("recheck", None)
            events += self._accept(new, phase_id, code, now)
        elif choice in ("accept-unconfirmed", "accept-unreported"):
            # It counts for the look that follows and for no other: that look takes it out of the record, whatever
            # it finds. The wait keeps its deadline, so that no new one begins when the look cannot use it.
            merged = record["merge"]["head"] if record["merge"] is not None else record["head_sha"]
            record["accepted"] = {"stop": code, "n": number, "head": merged}
            new["wait"] = None
            new["counters"].pop("recheck", None)
        elif choice == "fix":
            record["updates"]["held"] = None
            fix = record["pending_fix"] or {}  # without one the owner grants the review that is due
            if record["stage"] == "DISPUTE":
                # The open dispute ends: what no expert decided stands as the Reviewer wrote it, and what an
                # expert of this dispute already decided is kept (F4): a rejection stays open for the updated
                # review, an upheld finding is fixed as upheld.
                disputes = record["disputes"]
                decided = disputes["pending"]["decided"] if disputes["pending"] else []
                for item in decided:
                    if item["outcome"] == "rejected":
                        contest(record, item)
                upheld = [item["finding"] for item in decided if item["outcome"] == "upheld"]
                if upheld:
                    fix["upheld"] = [*fix.get("upheld", []), *(name for name in upheld
                                                               if name not in fix.get("upheld", []))]
                disputes["pending"] = None
                record["stage"] = "FIX"
            if fix.get("source") == "review":
                contested = {item["finding"] for item in record["disputes"]["contested"]}
                fix["findings"] = [item["id"] for item in record["open_findings"] if item["id"] not in contested]
            fix["owner"] = number
            # Exactly one round, whatever stopped the run (review round 4 of P4, F1): when it is unsuccessful
            # as well, the count of unsuccessful rounds passes ``owner_since`` and the run stops for the owner
            # again. The limits are not changed.
            loop = record["loop"]
            loop["owner_rounds"] += 1
            loop["owner_since"] = loop["unsuccessful"]
            limit = routing.round_limit(new, record)
            if limit is not None and routing.completed_rounds(record) >= limit:
                record["review_limit"] = routing.completed_rounds(record) + 1  # one review for the one fix
            new["wait"] = None
            new["counters"].pop("recheck", None)
            events.append({"event": "fix_round_granted", "phase": phase_id, "answer": number,
                           "owner_rounds": loop["owner_rounds"], "since": loop["owner_since"]})
            if fix.get("source") == "conflict" and self._put_back(record, record["updates"]["active"]):
                events += self._ask_layout(record, phase_id)
        else:
            record["stage"] = "STOPPED"
            record["pending_fix"] = None
            record["disputes"]["pending"] = None
            record["updates"].update(asked=None, held=None)
            events.append(_block(new, "phase_stopped", now=now, detail=f"{phase_id}: {pull_text}"))
        settle(new, now)
        events += self._hold_for_agent(new, now)
        self.store.save(new, expected_revision=new["revision"], events=events)
        return self._step({"answered": number})

    def archive(self, payload: Any = None, target: str | None = None, *, store_public: bool = False) -> str:
        """Close the active run, so that a new one can be started; returns its id.

        Nothing is deleted: the branches, the work trees and the records of
        the run stay where they are. A payload is the owner's order in their
        own words; it is kept in the journal of the run. Nothing new is sent
        from then on; a write whose result was not stored yet is looked up
        and recorded as it happened (``gvidanto.closing``). ``store_public``
        is the owner's consent of :meth:`resume`, given with this order: it
        is recorded, the run is closed, and nothing goes on.
        """
        event: dict[str, Any] = {"event": "archived"}
        if payload is not None:
            if isinstance(payload, str):
                payload, _ = agentio.parse_result(payload)
            if not isinstance(payload, dict) or set(payload) != {"quote"} or not _is_text(payload["quote"]):
                raise ValidationError(
                    "the order to close the run is not valid; nothing was changed",
                    problems=["archive: expected exactly quote, with the owner's own words"],
                )
            event["quote"] = redact(payload["quote"].strip())
        # The owner's order reaches a run on a service branch from any checkout, as ``resume`` does.
        with self._found_store(target=target):
            self._for_command("archive", store_public)
            self._closing = True
            active = self._active()
            self._closing = False
            state = self._closable(active)
            if state is None:
                if store_public:
                    raise StateError("the state of the run cannot be used, so no consent can be recorded in it; close "
                                     "it without --store-public")
                self.store.append_closing(active, {**event, "state": "unusable"})
                self.store.archive(active)
                limitnote.close(self.root, active)
                return active
            if store_public:
                state = self.store.load(active)
                new = copy.deepcopy(state)
                accepted = self._accept_public(new)
                if accepted:
                    _record_hold(new, state)
                    self.store.save(new, expected_revision=state["revision"], events=accepted)
            open_writes = [entry["key"] for entry in journal.open_operations(self.store.load(active))]
            if open_writes:
                event["open_operations"] = open_writes
            self.store.append_event(active, event)  # the owner's word: no lease stops it
            self.store.archive(active)
            limitnote.close(self.root, active)
            if open_writes:
                self._look_up_open(active)
        return active

    def _closable(self, active: str) -> dict[str, Any] | None:
        """The state of the run to close; ``None`` when it cannot be used and the run is kept in this checkout.

        The owner's order must reach such a run too, or its project could
        never start another. On a service branch the earlier versions are in
        its commits, so the state is put back there first.
        """
        try:
            return self.store.load(active)
        except (ValidationError, NoActiveRun) as error:
            if isinstance(self.store, BranchStore) or error.detail == LATER_VERSION:
                raise
            return None

    # -- the loop ---------------------------------------------------------------

    def _active(self) -> str:
        """The active run. One its owner closed by the journal is refused, unless it is about to be closed."""
        active = self.store.active_project()
        if active is not None and not self._closing and self.store.closing_recorded(active):
            raise RunClosed(CLOSED_BY_JOURNAL.format(run=active))
        if active is None:
            self.store.refuse_unlisted()
            closed = self.store.read_index()["archived"][-1:]
            last = f" (the last one, {closed[0]!r}, was closed; /gvidanto:report shows it)" if closed else ""
            raise NoActiveRun(f"{NO_RUN_REASON}{last}; start one with /gvidanto:start")
        return active

    def _step(self, extra: dict[str, Any]) -> Result:
        """The loop, with a true answer when the run goes on without a command that did something (D-184)."""
        try:
            result = self._loop(extra)
        except (StoreConflict, LeaseHeld) as error:
            stands = self._what_stands(error)
            if stands is None:
                raise
            return stands
        self._told, self._outgoing, self._handed = getattr(self.store, "recorded", None), {}, None
        return result

    def _loop(self, extra: dict[str, Any]) -> Result:
        self._take_up_note()
        active = self._active()
        for _ in range(64):
            state = self.store.load(active)
            if self.store.is_closed(active):
                return self._closed_result(state)
            # Issuing an action changes nothing, so the lease is taken only by
            # a save; but no action is shown while another manager holds the run.
            seen = self.clock()
            free = self._lease_free(state, seen)
            self._refuse_strict(state)
            try:
                if self._native_recovery(state, seen) or self._record_manager(state, seen):
                    continue
            except StoreConflict:
                continue  # somebody saved first, a wake-up for example: the run is read again
            pending = next_action(state)
            if pending.name in ("SURVEY", "PLAN", "ASK_OWNER") and planflow.lacks_reading(state):
                self._take_reading(state)  # a run of an earlier version, before its plan
                continue
            agent = actions.spec_for(pending.name).actor == actions.ACTOR_AGENT
            found = self._choice(state, pending, seen)
            if found is not None and found[1]["model"] is None:
                # Every model the policy gives this role is passed over: the run waits, nothing is issued.
                self._wait_for_models(state, seen)
                continue
            moved = found is not None and state["recovery"]["last_models"].get(found[0]) != found[1]["model"]
            if agent and (free or moved or self._overdue(state, self.clock())):
                # An agent's work is handed to one manager only: the lease is taken
                # and saved first, so a second manager is refused (D-046). An
                # action whose result did not come in time is issued again here:
                # the same identifier, recorded once more (R-WAIT-2). A model that
                # changed since the action was issued (a reset time passed) is
                # recorded the same way, before the action names it.
                taken = copy.deepcopy(state)
                now = self.clock()
                events = self._take_lease(taken, now)
                if self._overdue(taken, now):
                    events += self._review_overdue(taken, now)
                events += self._hold_for_agent(taken, now)
                if moved and not free:
                    _record_hold(taken, state)  # the result of the agent that is out is still taken once
                self.store.save(taken, expected_revision=state["revision"], events=events)
                continue
            if actions.spec_for(pending.name).actor == actions.ACTOR_MODULE:
                if not self._on_record(state, seen):
                    # The module changes the checkout and the remote: the lease is on record first, for the time of it.
                    taken = copy.deepcopy(state)
                    now = self.clock()
                    events = self._take_lease(taken, now)
                    try:
                        self.store.save(taken, expected_revision=state["revision"], events=events)
                    except StoreConflict:
                        if self._stands(state):
                            raise
                    continue
                # The state was read just now, so a pause that arrived in the
                # meantime is seen before the action, not after it.
                self._perform(state, pending)
                continue
            settled = copy.deepcopy(state)
            settle(settled, self.clock())
            if settled != state:
                self.store.save(settled, expected_revision=state["revision"])
                continue
            if pending.name in READS_TARGET and not self._target_ready(state, pending):
                continue
            return self._issue(state, pending, extra, found[1] if found is not None else None)
        raise StateError("the run does not reach an action for anybody; the stored state needs a look")

    def _take_reading(self, state: dict[str, Any]) -> None:
        """Have the owner confirm how the supplied text of a run is read that an earlier version started (D-182)."""
        source = self._ensure_source_plan(state)
        new = copy.deepcopy(state)
        now = self.clock()
        self._stored_lease = state["lease"]
        events = self._take_lease(new, now)
        events.append(planflow.take_reading(new, source.read_text(encoding="utf-8") if source is not None else None))
        settle(new, now)
        self.store.save(new, expected_revision=state["revision"], events=events)

    def _perform(self, state: dict[str, Any], pending: Pending) -> None:
        performers = {
            "PREPARE_PHASE": self._prepare_phase,
            "VERIFY": self._verify,
            "EXPERIMENT": self._experiment,
            "OPEN_PR": self._open_pr,
            "MERGE_CHECK": self._merge_check,
            "MERGE": self._merge,
            "POST_MERGE": self._post_merge,
        }
        performer = performers.get(pending.name)
        if performer is None:
            raise StateError(f"the module action {pending.name} is not part of this version")
        new = copy.deepcopy(state)
        now = self.clock()
        events: list[dict[str, Any]] = []
        self._stored_lease = state["lease"]
        cut_off: str | None = None  # why the action ended early, for an attempt it began and never sent
        try:
            events = self._take_lease(new, now)
            events += performer(new, pending, now)
            events += self._technical(new, pending.name, events)
            self._settle_attempts(new)  # an intent that led to no request is none any more
            now = self.clock()  # it may have worked for long: the lease is counted from now
            settle(new, now)
            events += self._hold_for_agent(new, now)
            # A performer may have stored the intent of an external write on the way:
            # ``new`` then carries the revision of that save.
            self.store.save(new, expected_revision=new["revision"], events=self._unrecorded(events))
        except WorkHalted as halted:
            if isinstance(halted.error, WorkStopped):
                return  # the run moved: the loop reads it again
            # Another manager holds the run, or it cannot be saved: nothing was sent, and that is the answer.
            raise halted.error
        except (_NotSent, StoreConflict) as error:
            # Somebody changed the run since it was read, a pause for example, or saved first. Nothing that
            # was not sent is sent now, and the loop reads the run again. When the run was closed, what this
            # action did send is recorded first.
            cut_off = str(error) if isinstance(error, _NotSent) else "the run changed since it was read"
            self._settle_attempts(new, cut_off)
            if self._stopped_by_close(new, error=error, events=events) or isinstance(error, _NotSent):
                return
            # A run that did not move could not be saved for another reason (a lock that stays busy):
            # doing the same work again would end the same way.
            if self._stands(new):
                raise
            return
        except GvidantoError as error:
            cut_off = f"the command failed before the request ({error.code})"
            self._settle_attempts(new, cut_off)
            if not self._stopped_by_close(new, error=error, events=events):
                raise
            return
        except OSError:
            cut_off = "a file could not be written before the request"
            raise
        finally:
            if cut_off is not None:
                self._record_attempts(new, cut_off)
            outbound.leave(self._attempts)
            self._attempts, self._ends, self._request_counted = (), {}, False
        if self._pause_before > 0:
            pause, self._pause_before = self._pause_before, 0.0
            self._sleep(pause)
        if pending.name == "MERGE_CHECK":
            record = new["execution"]["phases"][str(pending.phase_id)]
            if record["stage"] == "MERGING":
                # The gate allowed the merge, and its decision is saved. Only the
                # merge that follows at once in this step, on exactly this saved
                # run, may be sent on it.
                self._decided = (new["project_id"], str(pending.phase_id), record["merge"]["head"], new["revision"])

    def _stands(self, state: dict[str, Any]) -> bool:
        """Whether the stored run is still the active one at the revision of ``state``."""
        project_id = state["project_id"]
        return self.store.active_project() == project_id and (
            self.store.load(project_id)["revision"] == state["revision"]
        )

    def _intend(self, state: dict[str, Any], key: str, kind: str, phase_id: str, intent: dict[str, Any], now: str) -> None:
        """Store the intent of an external write before it is sent (R-STORE-4).

        ``now`` is the time of the intent, not of the step: a push or a wait
        for checks may have come before it.

        The save compares revisions: when another manager changed the run
        since it was read, nothing is sent. Right after the save the run is
        read once more, because the write follows at once: a pause requested
        in between, or a lock taken by another manager, stops it (R-CMD-4).
        """
        intent = self._begin_attempt(state, intent, kind, now)
        entry = journal.intend(state, key, kind=kind, phase_id=phase_id, intent=intent, now=now)
        event = {"event": "write_intended", "key": key, "attempt": entry["attempts"]}
        self.store.save(state, expected_revision=state["revision"], events=[event])
        self._before_send(state, key)

    def _before_send(self, state: dict[str, Any], key: str) -> None:
        """Stop an external write unless the stored run is still the one this write was decided on.

        A run that was closed sends nothing, whatever its state says: closing
        changes the list of runs and not the state. A lease that would end
        before the request does is saved again first, and all is read anew.
        """
        self._still_decided(state, key)
        if not self._outlasts(state, journal.find(state, key)["kind"]):
            self._lengthen(state, key)
            self._still_decided(state, key)

    def _still_decided(self, state: dict[str, Any], key: str) -> None:
        now = self.clock()
        fresh = self.store.load(state["project_id"])
        if self.store.is_closed(state["project_id"]):
            raise _NotSent("the run was closed", key)
        if fresh["pause_requested"]:
            raise _NotSent("a pause was requested", key)
        if fresh["revision"] != state["revision"]:
            raise _NotSent("the run changed since it was read", key)
        leases.confirm(fresh, self.owner, leases.generation(state), now)

    def _ended_right(self, state: dict[str, Any], kinds: Iterable[str]) -> str | None:
        """Why one of the rights ``kinds`` does not cover this run at this moment, or ``None``.

        Asked right before every external write, with the time of that
        moment: reading, pushing and waiting for checks take time.
        """
        now = self.clock()
        for kind in kinds:
            answer = rights.permit(state, kind, repo=state["repo"]["slug"], branch=state["repo"]["target"], now=now)
            if not answer.ok:
                return answer.text
        return None

    def _handlers(self) -> dict[str, Callable[[dict[str, Any], Pending, dict[str, Any], str], list[dict[str, Any]]]]:
        return {
            "SURVEY": self._on_survey,
            "ASK_OWNER": self._on_answers,
            "PLAN": self._on_plan,
            "PLAN_REVIEW": self._on_plan_review,
            "PLAN_DISPUTE": self._on_plan_dispute,
            "SHOW_PLAN": self._on_show,
            "IMPLEMENT": self._on_implement,
            "REVIEW": self._on_review,
            "DISPUTE": self._on_dispute,
            "ANALYZE": self._on_analyze,
        }

    # -- start: facts about the project -----------------------------------------

    def _require_project(self, git: Git, allow_self: bool) -> None:
        if not self.project.is_dir():
            raise ProjectError(f"the project directory does not exist: {self.project}")
        top = git.toplevel()
        if top is None:
            raise ProjectError(f"{self.project} is not a Git work tree; Gvidanto works in a Git repository")
        if not paths.same_path(top, self.project):
            raise ProjectError(f"{self.project} is not the top directory of its Git work tree; pass {top}")
        if paths.is_inside(self.project, self.plugin_root) and not allow_self:
            raise ProjectError(
                "the project is the plugin's own directory; pass --allow-self only when Gvidanto itself is "
                "the project to work on"
            )

    def _target(self, git: Git, given: str | None) -> str:
        target = given
        if target is None:
            done = git.read_raw(["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"])
            name = done.stdout.strip()
            if done.ok and name.startswith("origin/"):
                target = name[len("origin/"):]
        if target is None and git.remote_url("origin") is not None:
            # A clone does not always record ``origin/HEAD`` (a cloud session's does not): the remote
            # is asked which branch is its default. The branch that happens to be checked out may be
            # the session's own work, so it is never taken for the target of a repository that has a
            # remote: when the remote does not say, the owner names the branch (D-092).
            target = git.remote_default_branch("origin")
            if target is None:
                raise ProjectError(
                    "the default branch of origin could not be read (the remote did not answer or names none); "
                    "name the target branch with --target"
                )
        if target is None:
            target = git.current_branch()
        if target is None or not is_branch_name(target):
            raise ProjectError("the target branch is not known; name it with --target")
        for ref in (f"refs/remotes/origin/{target}", f"refs/heads/{target}"):
            found = git.read_raw(["rev-parse", "--verify", "--quiet", ref + "^{commit}"])
            if found.ok and found.stdout.strip():
                return target
        raise ProjectError(
            f"the target branch {target!r} has no commit in this repository; fetch it (git fetch origin {target}; "
            f"a clone that follows a single branch first needs git remote set-branches --add origin {target}) "
            "or name another branch with --target"
        )

    def _use_branch_store(
        self, target: str, backend: str, push: bool, host: str | None, slug: str | None, *, public: bool = False,
        deploy_unknown: bool = False,
    ) -> None:
        """Keep the run on the service branch of ``target``, after checking that the repository allows it.

        The branch is written by plain pushes. It is refused where a push
        could start remote automation or where a rule may govern the branch:
        the local store is the alternative that writes nothing remote. The
        memory of a run holds the request, the plan and the reviews, so a
        public repository is refused unless the request says
        ``store_public: true``; a visibility that cannot be read is refused
        too (R-STORE-2, D-047). Environments and deployments that GitHub
        refuses to show may exist: the branch is refused then as well, unless
        the request says ``store_deploy_unknown: true``. Signs that were read
        are never set aside by that option (D-092).
        """
        kept = self.store if isinstance(self.store, BranchStore) else None
        alternative = "; start without store=branch to keep the run in this checkout"
        if kept is not None:
            alternative = "; a separate clone keeps its runs locally"
        elif (self.root / INDEX_NAME).exists():
            raise StateError("this checkout already keeps runs in the local store" + alternative)
        if not push or backend not in ("rest", "sim"):
            where = f"this checkout keeps its runs on {kept.branch}, and " if kept is not None else ""
            raise ProjectError(where + "a service branch needs a repository on GitHub that the run pushes to; a run "
                               "with --simulate pushes nothing, so nothing was started" + alternative)
        branch = workspace.store_branch(target)
        if kept is not None and kept.branch != branch:
            raise StateError(
                f"this checkout holds the runs of the service branch {kept.branch}, not of {branch}: nothing was "
                "started or written" + alternative
            )
        state = {"repo": {"backend": backend, "host": host, "slug": slug}}
        hub = self._hub(state)
        try:
            facts = hub.repo_facts()
        except GvidantoError as error:
            raise ProjectError(
                f"the visibility of the repository could not be read ({error}), so a service branch could make "
                "the memory of the run public" + alternative
            ) from None
        self._branch_private = facts.private is True
        if not facts.private and not public:
            raise ProjectError(
                "the repository is public: the service branch would publish the request, the plan and the reviews "
                "of the run; start with store_public: true to accept that" + alternative,
                detail={"problems": ["visibility: the repository is public"]},
            )
        try:
            rules = hub.branch_rules(branch)
        except GvidantoError as error:
            raise ProjectError(f"the rules of {branch} could not be read ({error})" + alternative) from None
        try:
            automation = hub.automation()
        except GvidantoError as error:
            raise ProjectError(
                f"the workflows and deployments of the repository could not be read ({error}), so a pushed branch "
                "could start automation nobody here can see" + alternative
            ) from None
        problems = []
        if not rules.complete:
            problems += [f"rules: {name} could not be read" for name in rules.unreadable]
            problems += [f"rules: {name} is not understood" for name in rules.unknown]
        if rules.restricted_updates or rules.required_checks or rules.required_approvals or rules.required_signatures:
            problems.append(f"rules: {branch} is governed by a rule of the repository")
        if automation is None or automation.workflows:
            problems.append("workflows: a push could start remote automation, which may cost money")
        if facts.pages or (automation is not None and (automation.deployments or automation.environments)):
            problems.append("deployments: a pushed branch could start a deployment")
        elif automation is not None and automation.unreadable and not deploy_unknown:
            problems.append(
                f"deployments: {' and '.join(automation.unreadable)} could not be read here, so a pushed branch "
                "could start a deployment nobody in this session can see; start with store_deploy_unknown: true "
                "to accept that"
            )
        if problems:
            raise ProjectError(
                "the repository does not allow a service branch safely: " + "; ".join(problems) + alternative,
                detail={"problems": problems},
            )
        if kept is None:
            self.store = BranchStore(self.root, self.project, target=target, remote="origin", clock=self.clock,
                                     runner=self.runner,
                                     repo=(str(host), str(slug)) if backend == "rest" else None,
                                     private=self._private_now)

    def _backend(self, git: Git, simulate: bool, local_remote_push: bool) -> tuple[str | None, str | None, str, bool]:
        """Host, repository, backend and whether phase branches are pushed."""
        url = git.remote_url("origin")
        host = slug = None
        if url is not None:
            try:
                ref = ghapi.RepoRef.from_remote(url)
            except UsageError:
                pass
            else:
                host, slug = ref.host, ref.slug
        if local_remote_push:
            local = (
                simulate
                and url is not None
                and "://" not in url
                and not ghapi.is_scp_like(url)
                and not _TRANSPORT_HELPER.match(url)
                and (self.project / url).is_dir()
            )
            if not local:
                raise ProjectError(
                    "pushing in a simulation needs --simulate and an origin that is a directory on this machine"
                )
            return host, slug, "sim", True
        if simulate:
            return host, slug, "sim", False
        if slug is not None:
            return host, slug, "rest", True
        return host, slug, "none", False

    # -- preparation: survey, answers, plan --------------------------------------

    def _permission_questions(
        self, state: dict[str, Any], kinds: list[str], checks: Any, *, ordered: bool
    ) -> list[dict[str, Any]]:
        wanted = set(kinds)
        if state["repo"]["push"] and state["repo"]["backend"] in ("sim", "rest"):
            wanted.update(MODULE_KINDS)
            wanted.update(self._publishing_rights(state))
            if state["workflow"] is not None and state["workflow"]["auto_update"] and (
                state["workflow"]["update_method"] == "rebase"
            ):
                wanted.add("rewrite")  # asked with the others: no setting stands in for the answer (D-135)
        else:
            # Nothing is published: a right that cannot be used is not asked for.
            wanted.difference_update(REMOTE_KINDS)
        if state["repo"]["backend"] in ("sim", "rest"):
            # Manual operation or wake-ups is agreed at the start, with the rights (R-WAIT-8, P8-AC2).
            wanted.add("background")
        questions = survey.permission_questions(
            state, [kind for kind in PERMISSION_KINDS if kind in wanted], checks, execution_ordered=ordered
        )
        if [item["permission"] for item in questions] == ["rewrite"]:
            # It never holds up a run on its own: a start that is clear and has its rights goes on. Without the
            # right a moved target stops the phase, and nothing is replaced.
            return []
        return questions

    def _publishing_rights(self, state: dict[str, Any]) -> set[str]:
        """Rights beyond push and pull request that publishing a phase may need: ``paid``, ``deploy``.

        Both are asked when the facts cannot be read.
        """
        try:
            hub = self._hub(state)
            facts, automation = hub.repo_facts(), hub.automation()
        except GitHubError:
            return {"paid", "deploy"}
        wanted: set[str] = set()
        if facts.private is not False and automation.actions_enabled is not False and (
            automation.workflows or self._names_workflows(state) or self._target_has_workflows(state, automation)
        ):
            wanted.add("paid")
        if automation.may_deploy or facts.pages:
            wanted.add("deploy")
        return wanted

    def _target_has_workflows(self, state: dict[str, Any], automation: Any) -> bool:
        """Whether the target branch holds workflow files that GitHub does not list; ``True`` when it cannot be read."""
        done = Git(str(self.project), runner=self.runner).read_raw(
            ["rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{state['repo']['target']}^{{commit}}"]
        )
        commit = done.stdout.strip()
        return not (done.ok and commit) or bool(self._costly_files(automation, commit))

    @staticmethod
    def _names_workflows(state: dict[str, Any]) -> bool:
        """Whether the request, the survey or the plan speaks of workflow files, so that a phase may add one.

        This only decides whether the right for paid resources is asked
        early. What is really published is judged from the files.
        """
        told = dump_json({"request": state["request"]["text"], "survey": state["survey"], "plan": state["plan"]})
        return bool(_WORKFLOW_WORDS.search(told))

    def _to_execution(self, state: dict[str, Any]) -> None:
        """Leave preparation: ask every undecided right of the whole plan first."""
        questions = self._permission_questions(
            state, planning.undecided_permissions(state), planning.check_argvs(state["plan"]), ordered=True
        )
        state["planning"]["ordered"] = True
        if questions:
            state["questions"].extend(questions)
            state["prep"] = "ASK"
        else:
            state["prep"] = "EXEC"

    def _on_survey(self, state: dict[str, Any], pending: Pending, obj: dict[str, Any], now: str) -> list[dict[str, Any]]:
        result = survey.validate_survey(
            obj, mode=state["mode"], existing_ids=[item["id"] for item in state["questions"]]
        )
        places = _secret_places(result, "survey")
        if places:
            # A proposed command is run as it is written, and a question is answered as it is
            # asked: masking would change both. The survey is refused instead.
            raise ValidationError(
                "the survey holds what looks like a credential; a survey is stored as it is written, so it "
                "was not recorded",
                problems=places,
            )
        state["counters"]["survey_rounds"] += 1
        number = state["counters"]["survey_rounds"]
        state["survey"] = {
            "understanding": redact(result["understanding"]),
            "facts": _clean(result["facts"]),
            "risks": _clean(result["risks"]),
            "rounds": number,
            "permissions_needed": result["permissions_needed"],
            "proposed_checks": result["proposed_checks"],
        }
        state["questions"].extend(_clean(survey.new_questions(result["questions"], round=number)))
        planflow.ask_stages(state)
        kinds = list(result["permissions_needed"])
        if result["proposed_checks"]:
            kinds.append("run_checks")
        state["questions"].extend(self._permission_questions(state, kinds, result["proposed_checks"], ordered=False))
        state["prep"] = "ASK" if open_questions(state) else "PLAN"
        asked = [item["id"] for item in open_questions(state)]
        return [{"event": "survey_recorded", "round": number, "questions": asked}]

    def _on_answers(self, state: dict[str, Any], pending: Pending, obj: dict[str, Any], now: str) -> list[dict[str, Any]]:
        before = {item["id"] for item in open_questions(state)}
        # The commands a granted run_checks agrees to are the ones its
        # question listed: what the owner saw, and nothing else.
        grants = survey.apply_answers(state, obj, now=now)
        ours = self._module_answers(state, before, now)
        still = [item["id"] for item in open_questions(state)]
        if still:
            state["prep"] = "ASK"
        elif state["prep"] == "ASK" and (state["plan"] is None or state["planning"]["gaps"]):
            # A text the owner called a goal gets the survey of one.
            state["prep"] = "SURVEY" if state["mode"] == "GOAL" and state["survey"] is None else "PLAN"
        elif state["prep"] == "ASK":
            self._to_execution(state)
        return [
            *ours,
            {
                "event": "answers_recorded",
                "answered": sorted(before - set(still)),
                "open": still,
                "grants": [f"{item['kind']}={item['decision']}" for item in grants],
            }
        ]

    def _on_show(self, state: dict[str, Any], pending: Pending, obj: dict[str, Any], now: str) -> list[dict[str, Any]]:
        if obj != {}:
            raise ValidationError(
                "showing the plan is confirmed with an empty object", problems=["result: expected {}"]
            )
        if state["request"]["plan_only"] and not state["planning"]["ordered"]:
            # Only a plan was asked for: nothing is implemented without an order.
            state["prep"] = "ORDER"
        else:
            self._to_execution(state)
        return [{"event": "plan_shown", "version": state["plan_version"], "next": state["prep"]}]

    # -- execution: module actions ------------------------------------------------

    def _worktree(self, record: dict[str, Any]) -> Path:
        return self.project / record["worktree"]

    def _rights_problem(self, state: dict[str, Any], now: str) -> tuple[str, str] | None:
        """Why no phase may start, as a block code and a detail; ``None`` when it may."""
        if state["repo"]["backend"] == "none":
            return "no_adapter", ""
        undecided = set(planning.undecided_permissions(state))
        if state["repo"]["push"]:
            undecided.update(kind for kind in MODULE_KINDS if grant_for(state, kind) is None)
        else:
            undecided.difference_update(REMOTE_KINDS)
        if undecided:
            return "right_undecided", ", ".join(kind for kind in PERMISSION_KINDS if kind in undecided)
        if state["repo"]["push"]:
            refused = [kind for kind in MODULE_KINDS if not is_granted(state, kind, now=now)]
            if refused and set(refused) <= set(ended_rights(state, now)):
                return "right_ended", f"{', '.join(refused)}: the owner allowed it until a time that has passed"
            if refused:
                return "right_refused", ", ".join(refused)
        return None

    def _prepare_phase(self, state: dict[str, Any], pending: Pending, now: str) -> list[dict[str, Any]]:
        phase_id = str(pending.phase_id)
        problem = self._rights_problem(state, now)
        if problem is not None:
            return [_block(state, problem[0], now=now, detail=problem[1], recheck=problem[0] == "right_ended")]
        phase = phase_plan(state, phase_id)
        records = state["execution"]["phases"]
        waiting = [other for other in phase["depends_on"] if records.get(other, {}).get("stage") != "DONE"]
        if waiting:
            return [_block(state, "dependency", now=now, detail=f"{phase_id} needs {', '.join(waiting)}")]
        work = workspace.prepare_phase(
            self.project,
            project_id=state["project_id"],
            phase_id=phase_id,
            target=state["repo"]["target"],
            fetch=state["repo"]["push"],
            runner=self.runner,
        )
        record = phase_exec(state, phase_id)
        record["branch"] = work.branch
        record["worktree"] = work.worktree.relative_to(self.project).as_posix()
        record["base_sha"] = work.base_sha
        record["stage"] = "IMPLEMENT"
        state["execution"]["current"] = phase_id
        return [
            {
                "event": "phase_prepared",
                "phase": phase_id,
                "branch": work.branch,
                "base_sha": work.base_sha,
                "created": work.created,
            }
        ]

    def _verify(self, state: dict[str, Any], pending: Pending, now: str) -> list[dict[str, Any]]:
        phase_id = str(pending.phase_id)
        record = state["execution"]["phases"][phase_id]
        head = record["head_sha"]
        planned = phase_plan(state, phase_id)["checks"]
        agreed = [check for check in planned if check["argv"] in state["agreed_checks"]]
        with self._held(state):
            verification, change = self._phase_checks(state, phase_id, head)
        remote, unchecked = self._unchecked_code(state, change, verification)
        full = verification.to_dict()
        full["phase_id"] = phase_id
        full["not_agreed"] = [check["id"] for check in planned if check not in agreed]
        if change is not None:
            full["kinds"] = {kind: change.of(kind) for kind in change.kinds()}
            full["remote_needed"] = remote
        path = self.store.write_verification(state["project_id"], phase_id, head, full, held=self._fence(state))
        record["verifications"].append(
            {
                "status": verification.status,
                "sha": head,
                "reason": verification.reason,
                "at": now,
                "file": path.relative_to(self.store.project_dir(state["project_id"])).as_posix(),
                "not_agreed": full["not_agreed"],
                "checks": [
                    {key: check[key] for key in ("id", "title", "argv", "cwd", "exit_code", "timed_out", "counts")}
                    for check in verification.checks
                ],
                **({"kinds": change.kinds(), "remote_needed": remote} if change is not None else {}),
            }
        )
        events = [{"event": "verified", "phase": phase_id, "sha": head, "status": verification.status}]
        if verification.status == verify.STATUS_FAIL:
            failures = [
                {key: check[key] for key in ("id", "title", "argv", "exit_code", "timed_out", "error", "excerpt")}
                for check in verification.checks
                if check["exit_code"] != 0
            ]
            record["pending_fix"] = {"source": "verify", "sha": head, "failures": failures}
            record["fix_rounds"] += 1
            record["stage"] = "FIX"
            errors = [
                {"fingerprint": verify.failure_fingerprint(check), "label": verify.failure_label(check)}
                for check in failures
            ]
            events += self._failed(state, phase_id, source="verify", errors=errors, now=now)
        elif unchecked is not None:
            # Code nobody ran anything on is not reviewed as if it had passed (F06).
            events.append(_block(state, "code_unchecked", now=now, detail=f"phase {phase_id}: {unchecked}", recheck=True))
        else:
            # ABSENT is not a pass: it is recorded as what it is, and the
            # review sees that no check ran.
            record["stage"] = "PR"
        return events

    def _open_pr(self, state: dict[str, Any], pending: Pending, now: str) -> list[dict[str, Any]]:
        phase_id = str(pending.phase_id)
        record = state["execution"]["phases"][phase_id]
        phase = phase_plan(state, phase_id)
        branch, target, head = record["branch"], state["repo"]["target"], record["head_sha"]
        tip = workspace.head_sha(self._worktree(record), runner=self.runner)
        if tip != head:
            # A commit that was not verified is on the branch: nothing is published.
            detail = f"the branch of phase {phase_id} is at {_short(tip)}, verified {_short(head)}"
            return [_block(state, "pr_head", now=now, detail=detail, recheck=True)]
        hub = self._hub(state)
        if record["pr"] is not None:
            # Nothing is sent to the branch of a pull request somebody merged, closed or moved.
            changed = self._outside(state, phase_id, hub.get_pull(int(record["pr"])), now)
            if changed is not None:
                return changed
        if routing.rounds_used_up(state, record):
            # Only a change of the plan gets here without a failure; no round begins past the limit in any case.
            return [self._loop_stop(state, phase_id, now)]
        stop = self._publishing_stop(state, hub, now, phase_id)
        if stop is not None:
            return [stop]
        if state["repo"]["push"]:
            key = journal.key_for("push", phase_id, head)
            entry = journal.find(state, key)
            if entry is None or entry["status"] != journal.DONE:
                rest = state["repo"]["backend"] == "rest"
                out = self._still_out(state, key)
                if out is not None and self._remote_tip(state, hub, branch) != head:
                    return [self._in_flight(state, key, f"the push of {_short(head)} to {branch}", out, now)]
                replaced = record["updates"]["published"]
                pushed = {"branch": branch, "sha": head, **({"replaces": replaced} if replaced is not None else {})}
                self._intend(state, key, "push", phase_id, pushed, self.clock())
                arrived = replaced is None and journal.find(state, key)["attempts"] > 1 and (
                    self._remote_tip(state, hub, branch) == head)
                # A push that replaces the branch reads the remote first and is stopped right before it is sent.
                stop = None if arrived or replaced is not None else self._stopped_before(state, key)
                if stop is not None:
                    return [stop]
                if replaced is not None:
                    stopped = self._push_replacing(state, phase_id, key, hub, now)
                    if stopped is not None:
                        return stopped
                elif arrived:
                    # The earlier attempt arrived; its answer was lost. Nothing is sent again.
                    pass
                else:
                    try:
                        with self._request(state, key, f"the push of {_short(head)} to {branch}") as said:
                            if rest:
                                # A push to GitHub carries the user's credentials: it is sent from the
                                # user's checkout, with the hooks folder off (D-044).
                                workspace.push_commit(self.project, branch, sha=head, runner=self.runner)
                            else:
                                workspace.push_branch(self._worktree(record), branch, sha=head, runner=self.runner)
                            said("the remote took it")
                    except GitError:
                        refused = self._push_refused(state, phase_id, key, hub, now)
                        if refused is not None:
                            return refused
                journal.complete(state, key, result={"branch": branch, "sha": head}, now=now)
                # The push took its time and may have started something: the rights, the signs of cost and of
                # a deployment are read again before the pull request.
                stop = self._publishing_stop(state, hub, self.clock(), phase_id)
                if stop is not None:
                    return [stop]
        title = squeeze(f"{phase_id}: {phase['title']}")
        body = briefs.pr_body(state, phase_id)
        key = journal.key_for("pull_request", phase_id, f"r{record['round'] + 1}")
        out = self._still_out(state, key) if record["pr"] is None else None
        if out is not None and hub.find_pull(branch, target) is None and hub.find_pull(branch, target, closed=True) is None:
            return [self._in_flight(state, key, f"the pull request for {branch} at {_short(head)}", out, now)]
        known = journal.find(state, key)
        self._intend(state, key, "pull_request", phase_id, {"branch": branch, "target": target, "head": head}, self.clock())
        if record["pr"] is None and known is not None and known["status"] == journal.DONE and known["result"]:
            # This round already has its pull request: the journal names it. It is
            # read by its number, never looked for or created again (D-051).
            number = int(known["result"]["number"])
            earlier = hub.get_pull(number)
            if earlier.state != "open" or earlier.merged:
                detail = f"pull request #{number} of {branch} is {'merged' if earlier.merged else earlier.state}"
                return [_block(state, "pr_closed_earlier", now=now, detail=detail, recheck=True)]
            pull = earlier
        else:
            # Look before creating: after an interruption the pull request may exist.
            pull = hub.find_pull(branch, target)
        if record["pr"] is not None and (pull is None or pull.number != record["pr"]):
            # The phase has its pull request. Another one, or none, is not
            # written to and not replaced by a second one.
            found = "no pull request" if pull is None else f"#{pull.number}"
            detail = f"phase {phase_id} has pull request #{record['pr']}, but {found} is open for {branch}"
            return [_block(state, "pr_head", now=now, detail=detail, recheck=True)]
        if pull is None and record["pr"] is None and journal.find(state, key)["attempts"] > 1:
            # An earlier attempt may have opened one whose answer was lost, and it may have
            # been closed since: a second pull request for the phase is never opened.
            earlier = hub.find_pull(branch, target, closed=True)
            if earlier is not None:
                detail = f"pull request #{earlier.number} of {branch} is {earlier.state}"
                return [_block(state, "pr_closed_earlier", now=now, detail=detail, recheck=True)]
        created = pull is None
        if journal.find(state, key)["status"] != journal.DONE:
            stop = self._stopped_before(state, key)
            if stop is not None:
                return [stop]
        if pull is None:
            try:
                with self._request(state, key, f"the pull request for {branch} at {_short(head)}") as said:
                    pull = hub.create_pull(branch, target, title, body)
                    said(f"GitHub opened #{pull.number}")
            except Conflict:
                # Created by an earlier attempt whose answer was lost: find it, never create a second one.
                pull = hub.find_pull(branch, target)
                if pull is None:
                    raise
                created = False
        if journal.find(state, key)["status"] != journal.DONE:
            if not created:
                pull = hub.update_pull(pull.number, title=title, body=body)
            journal.complete(
                state, key,
                result={"number": pull.number, "head": pull.head_sha, "created": created, "author": pull.author},
                now=now,
            )
        if pull.head_sha != head or pull.state != "open" or pull.merged:
            detail = f"pull request #{pull.number} is {pull.state} at {_short(pull.head_sha)}, verified {_short(head)}"
            return [_block(state, "pr_head", now=now, detail=detail, recheck=True)]
        record["pr"] = pull.number
        routed = self._begin_round(state, phase_id)
        record["stage"] = "REVIEW"
        self._ensure_snapshot(state, phase_id)
        return [
            {
                "event": "pr_opened" if created else "pr_updated",
                "phase": phase_id,
                "pr": pull.number,
                "head_sha": head,
                "round": record["round"],
                "review_run": record["review_run"],
                "pushed": state["repo"]["push"],
            },
            *routed,
        ]

    def _remote_tip(self, state: dict[str, Any], hub: Any, branch: str) -> str | None:
        """Where the remote has ``branch`` now. The simulator also knows branches that were never pushed."""
        if state["repo"]["backend"] == "rest":
            return hub.branch_sha(branch)
        return Git(str(self.project), runner=self.runner).remote_branch_sha(branch)

    def _publishing_stop(self, state: dict[str, Any], hub: Any, now: str, phase_id: str) -> dict[str, Any] | None:
        """A block when publishing the phase is not allowed now; ``None`` when it is.

        Checked right before every push and pull-request write, fix rounds
        included: the rights in force now (D-043), the push target (D-053),
        and whether a push may start paid workflows or a deployment (D-050).
        A workflow the change itself adds is not in GitHub's list and starts
        all the same: the files of the commit are read for it.
        """
        slug, target = state["repo"]["slug"], state["repo"]["target"]
        self._needed = MODULE_KINDS if state["repo"]["push"] else ()
        current = state["execution"]["phases"].get(state["execution"]["current"])
        if state["repo"]["push"] and current is not None and current["updates"]["published"] is not None:
            self._needed += ("rewrite",)  # the push replaces the published branch
        if state["repo"]["push"]:
            for kind in self._needed:
                answer = rights.permit(state, kind, repo=slug, branch=target, now=now)
                if not answer.ok:
                    return _block(state, "right_ended", now=now, detail=answer.text, recheck=True)
        if state["repo"]["push"] and state["repo"]["backend"] == "rest":
            problem = self._push_target_problem(state)
            if problem is not None:
                return _block(state, "push_target", now=now, detail=problem, recheck=True)
        try:
            facts, automation = hub.repo_facts(), hub.automation()
        except GitHubError as error:
            return _block(state, "costs_unknown", now=now, detail=error.message, recheck=True)
        unlisted = (
            self._unlisted(state, hub, automation, head=state["execution"]["phases"][phase_id]["head_sha"],
                           phase_id=phase_id)
            if facts.private is not False else ()
        )
        if (automation.workflows or unlisted) and facts.private is not False and automation.actions_enabled is not False:
            answer = rights.permit(state, "paid", repo=slug, branch=target, now=now)
            if not answer.ok:
                detail = answer.text
                if automation.workflows:
                    detail += f"; active workflows: {_names(automation.workflows)}"
                if unlisted:
                    detail += f"; workflow files in the commit that may start: {_names(unlisted)}"
                return _block(state, "paid_push", now=now, detail=detail, recheck=True)
            self._needed += ("paid",)
        if automation.may_deploy or facts.pages:
            answer = rights.permit(state, "deploy", repo=slug, branch=target, now=now)
            if not answer.ok:
                signs = [f"environments: {_names(automation.environments)}"] if automation.environments else []
                if automation.deployments:
                    signs.append("deployments were recorded")
                if facts.pages:
                    signs.append("GitHub Pages is enabled")
                if automation.unreadable:
                    signs.append(f"{' and '.join(automation.unreadable)} could not be read, so they may exist")
                return _block(state, "deploy_push", now=now, detail=f"{answer.text}; {'; '.join(signs)}", recheck=True)
            self._needed += ("deploy",)
        return None

    def _stopped_before(self, state: dict[str, Any], key: str) -> dict[str, Any] | None:
        """The last guard of the write ``key``, called with nothing between it and the request.

        Reading GitHub after the intent took time: a run that was closed,
        paused or changed since, or whose lock is lost, sends nothing
        (:meth:`_before_send` raises). A right that ended is returned as a
        block.
        """
        self._before_send(state, key)
        ended = self._ended_right(state, self._needed)
        if ended is None:
            return None
        now = self.clock()
        journal.fail(state, key, error=f"not sent: {ended}", now=now)
        return _block(state, "right_ended", now=now, detail=ended, recheck=True)

    def _push_target_problem(self, state: dict[str, Any]) -> str | None:
        """Why the push URLs of ``origin`` are not the repository of the run; ``None`` when they all are.

        Git answers with the URLs after ``insteadOf`` and ``pushInsteadOf``
        rewriting, and pushes to every one of them.
        """
        urls = Git(str(self.project), runner=self.runner).push_urls("origin")
        return ghapi.push_target_problem(urls, state["repo"]["host"], state["repo"]["slug"])

    # -- execution: results of the agents -------------------------------------------

    def _on_implement(self, state: dict[str, Any], pending: Pending, obj: dict[str, Any], now: str) -> list[dict[str, Any]]:
        phase_id = str(pending.phase_id)
        record = state["execution"]["phases"][phase_id]
        phase = phase_plan(state, phase_id)
        fix = record["pending_fix"] or {}
        kind = "fix" if record["stage"] == "FIX" else "implement"
        self._undo_file_operations(state, phase_id)
        reviewed = _to_answer(record)
        result = _clean(
            validate_implementation(
                obj, criteria_ids=[item["id"] for item in phase["criteria"]], findings=reviewed,
                dispute_minor=routing.review_policy(state) is None, conflict=fix.get("source") == "conflict",
            )
        )
        if fix.get("source") == "conflict":
            if result["blocked"] is not None:
                return self._conflict_failed(state, phase_id, result, now)
            return self._on_conflict(state, phase_id, result, now)
        if result["blocked"] is not None:
            # Nothing is committed and nothing is judged here: the owner decides (P8-AC7).
            return self._implementer_blocked(state, phase_id, kind, result, now)
        disputed = [answer for answer in result["findings"] if answer["resolution"] == "disputed"]
        if disputed:
            # Nothing is committed: a dispute is settled first, with evidence.
            return self._open_dispute(state, phase_id, result, disputed, now)

        worktree = self._worktree(record)
        git = workspace.tree_reader(worktree, self.runner)
        if git.current_branch() != record["branch"]:
            raise StateError(f"the work tree of phase {phase_id} is not on its branch {record['branch']}")
        recorded = record["head_sha"] or record["base_sha"]
        before = workspace.head_sha(worktree, runner=self.runner)
        if not self._in_history(state, phase_id, recorded, before):
            raise StateError(f"the branch of phase {phase_id} no longer contains the recorded commit {_short(recorded)}")
        operations = result["file_operations"]
        if before != recorded:
            # Committed before an interruption: what is done already is not done again.
            operations = [item for item in operations if os.path.lexists(worktree / item["path"])]
        tracked, new = fileops.facts(git, recorded, record["base_sha"]) if operations else (set(), set())
        texts = [phase["title"], phase["result"], *(item["text"] for item in phase["criteria"]),
                 *(str(item.get(key) or "") for item in record["open_findings"] for key in ("impact", "expected"))]
        fileops.refuse(fileops.check(worktree, operations, tracked=tracked, new=new, texts=texts))
        fileops.refuse(fileops.ignored(git, operations))
        self._claim(state)  # the work tree is changed and committed now
        with fileops.applied(worktree, operations, self._operations_dir(state, phase_id)):
            head, before, moved = self._commit_result(state, phase_id, result, operations, tracked, kind, git, before)
        record["head_sha"] = head
        record["commits"].append(
            {
                "sha": head,
                "kind": kind,
                "at": now,
                "summary": result["summary"],
                "criteria": result["criteria"],
                "fixes": result["findings"],
                "proposed_checks": result["proposed_checks"],
                "adopted": head == before,
            }
        )
        if result["file_operations"]:
            record["commits"][-1]["file_operations"] = {"done": result["file_operations"], **moved}
        told = [item["finding"]["id"] for item in routing.waiting(record)]
        if told:
            record["commits"][-1]["told"] = told  # the findings the brief of this work named (``routing.brought``)
        if state["policy"] is not None:
            record["commits"][-1]["model"] = self._used_model(state, "implementer")
            if fix.get("source") == "review":
                record["commits"][-1]["review_round"] = record["round"]
        record["pending_fix"] = None
        record["updates"]["unchanged"] = None  # a new commit: nothing is known to be the same any more
        record["stage"] = "VERIFY"
        events = [{"event": "implemented", "phase": phase_id, "kind": kind, "sha": head, "adopted": head == before}]
        if result["file_operations"]:
            done = [item["op"] for item in result["file_operations"]]
            events.append({"event": "files_moved", "phase": phase_id, "sha": head, "renamed": done.count("rename"),
                           "deleted": done.count("delete"), "mentions": moved["mentions_total"]})
        return events

    def _operations_dir(self, state: dict[str, Any], phase_id: str) -> Path:
        return self.store.run_dir(state["project_id"]) / "files" / phase_id

    def _undo_file_operations(self, state: dict[str, Any], phase_id: str) -> None:
        """Take back what an interrupted result renamed or deleted and never committed (F13)."""
        record = state["execution"]["phases"][phase_id]
        journal = self._operations_dir(state, phase_id) / fileops.JOURNAL_NAME
        if not journal.exists():
            return
        self._claim(state)
        worktree = self._worktree(record)
        if workspace.head_sha(worktree, runner=self.runner) == (record["head_sha"] or record["base_sha"]):
            fileops.undo(journal, worktree)
        else:
            fileops.forget(journal)  # the commit was made; only the record of it was lost

    def _commit_result(
        self, state: dict[str, Any], phase_id: str, result: dict[str, Any], operations: list[dict[str, Any]],
        tracked: set[str], kind: str, git: Git, before: str,
    ) -> tuple[str, str, dict[str, Any]]:
        """Check the changed work tree and commit it: the head, the commit before it, and who still names a moved file."""
        record = state["execution"]["phases"][phase_id]
        phase, fix, worktree = phase_plan(state, phase_id), record["pending_fix"] or {}, self._worktree(record)
        recorded = record["head_sha"] or record["base_sha"]
        touched = git.dirty_paths()
        moved: dict[str, Any] = {"mentions": [], "mentions_total": 0}
        if operations:
            gone = {item["path"] for item in operations}
            names = (tracked - gone) | {item["to"] for item in operations if item["op"] == "rename"}
            broken, mentions = fileops.references(
                worktree, operations, sorted(names | {name for name in touched if not name.endswith("/")})
            )
            fileops.refuse([f"{item}, which would be gone: change the link as well" for item in broken])
            moved = {"mentions": mentions[:fileops.NAMED], "mentions_total": len(mentions)}
        if before != recorded:
            touched += workspace.changed_paths(self.project, recorded, before, runner=self.runner)
        if not touched:
            raise ValidationError(
                "the Implementer changed nothing", problems=["the work tree has no change to commit"]
            )
        problems = []
        for answer in result["findings"]:
            test = answer["regression_test"]
            if test is not None and not (_under(test, touched) and (worktree / test).is_file()):
                problems.append(f"{answer['id']}: the regression test {test} is not a file this change touches")
        if problems:
            raise ValidationError("the result of the Implementer is not valid", problems=problems)

        if kind == "implement":
            message = squeeze(f"{phase_id}: {phase['title']}")
        elif fix.get("source") == "review":
            named = ", ".join(answer["id"] for answer in result["findings"])
            message = f"{phase_id}: fix the findings of review round {record['round']} ({named})"
        else:
            message = f"{phase_id}: fix the failed checks"
        # ``None`` when the work tree is clean: the change was committed
        # before an interruption and is adopted instead of repeated.
        head = workspace.commit_all(worktree, _CONTROL.sub(" ", message), runner=self.runner, accept=(
            lambda names: fileops.refuse(fileops.not_recorded(operations, names))) if operations else None) or before
        if head == recorded:
            raise ValidationError(
                "the Implementer changed nothing", problems=["the work tree has no change to commit"]
            )
        return head, before, moved

    def _implementer_blocked(
        self, state: dict[str, Any], phase_id: str, kind: str, result: dict[str, Any], now: str
    ) -> list[dict[str, Any]]:
        """Stop the run on the Implementer's report that the work cannot be done inside the phase.

        The report is a statement of an agent, so the module adds what it can
        find out itself: when the fix was for failed checks, exactly those
        checks are run on the base of the phase, in a clean copy. A check
        that fails there as well was not broken by the phase. Nothing is
        committed; files the Implementer changed stay in the work tree and
        are named.
        """
        record = state["execution"]["phases"][phase_id]
        fix = record["pending_fix"] or {}
        base = record["base_sha"]
        base_checks: list[dict[str, Any]] = []
        found: list[str] = []
        failed = [item.get("id") for item in fix.get("failures", [])] if fix.get("source") == "verify" else []
        if failed:
            planned = phase_plan(state, phase_id)["checks"]
            again = [check for check in planned if check["id"] in failed and check["argv"] in state["agreed_checks"]]
            with self._held(state):
                verification = verify.run_checks(
                    self.project,
                    base,
                    again,
                    agreed=state["agreed_checks"],
                    workdir=self.store.run_dir(state["project_id"]) / "verify",
                    runner=self.runner,
                    clock=self.clock,
                )
            for check in verification.checks:
                base_checks.append({key: check[key] for key in ("id", "exit_code", "timed_out")})
                if check["exit_code"] != 0:
                    found.append(
                        f"the agreed check {check['id']} fails on the base of the phase as well ({_short(base)}), "
                        "before any change of this phase"
                    )
                else:
                    found.append(
                        f"the agreed check {check['id']} passes on the base of the phase ({_short(base)}): the "
                        "failure came with the change of this phase"
                    )
        left = workspace.tree_reader(self._worktree(record), self.runner).dirty_paths()
        if left:
            found.append(f"left uncommitted in the work tree: {_names(sorted(left))}")
        blocked = result["blocked"]
        said = f"the Implementer {DATA_LABEL} {_quoted(blocked['reason'])}"
        if blocked["needs"] is not None:
            said += f"; it names as needed {DATA_LABEL} {_quoted(blocked['needs'])}"
        detail = "; ".join([f"phase {phase_id}", *found, said])
        return [
            {
                "event": "implementer_blocked",
                "phase": phase_id,
                "kind": kind,
                "base_sha": base,
                "head_sha": record["head_sha"],
                "base_checks": base_checks,
                "reason": squeeze(redact(blocked["reason"]))[:REFUSAL_TEXT],
            },
            _block(state, "outside_plan", now=now, detail=detail, recheck=True),
        ]

    # -- what resume checks -------------------------------------------------------------

    def _repair(self) -> None:
        """Move aside what interrupted commands left, where that is safe, proven and reversible.

        Nothing is done in a checkout whose run directory Git tracks. Each
        repair is logged in ``.gvidanto/repairs.jsonl``. Where this very
        copy of the module was being replaced, the command ends after the
        repair: the files on disk are no longer the ones that run.
        """
        if self._refused():
            return
        from gvidanto import config, repair

        home = None
        if self._settings is None:
            with contextlib.suppress(GvidantoError):
                home = config.home()
        done = repair.automatic(self.project, settings=home, runner=self.runner, clock=self.clock)
        replaced = [item for item in done if item.code == repair.INSTALLATION and item.done]
        if replaced and paths.is_inside(self.plugin_root, self.project / paths.FALLBACK_MODULE_DIR):
            raise ProjectError(f"an interrupted change of this installation was found; this command {replaced[0].text}. "
                               "Nothing else was done: run it again")

    def _missing_work(self, state: dict[str, Any]) -> list[str]:
        """Recorded branch and work tree of the current phase that are gone."""
        current = state["execution"]["current"]
        record = state["execution"]["phases"].get(current) if current is not None else None
        if record is None or record["branch"] is None or record["stage"] in ("READY", "DONE", "STOPPED"):
            return []
        missing: list[str] = []
        git = Git(str(self.project), runner=self.runner)
        found = git.read_raw(["rev-parse", "--verify", "--quiet", f"refs/heads/{record['branch']}^{{commit}}"])
        if not (found.ok and found.stdout.strip()):
            missing.append(f"branch {record['branch']}")
        if not self._worktree(record).is_dir():
            missing.append(f"work tree {record['worktree']}")
        return missing

    def _missing_block(self, state: dict[str, Any], missing: list[str], now: str) -> dict[str, Any]:
        """Stop for recorded work that is gone, and say so when its commit cannot come back.

        This is asked after the attempt to restore the work from the remote.
        A commit that is in no object store this checkout reaches was made by
        another session and not pushed: restoring is not something the owner
        can do here, so the stop names what can be done.
        """
        current = state["execution"]["current"]
        record = state["execution"]["phases"][current]
        sha = record["head_sha"] or record["base_sha"]
        detail, advice = "; ".join(missing), ""
        git = Git(str(self.project), runner=self.runner)
        if not git.read_raw(["cat-file", "-e", f"{sha}^{{commit}}"]).ok:
            if git.remote_url("origin") is not None and not git.read_raw(["ls-remote", "--heads", "origin"]).ok:
                # Nobody could look for it: that is no lost commit.
                detail += (f"; the recorded commit {_short(sha)} is not in this checkout, and the remote could not be "
                           "read, so it is not known whether it is there")
                advice = _UNREAD_COMMIT_ADVICE
            else:
                detail += f"; the recorded commit {_short(sha)} is neither in this checkout nor on the remote"
                advice = _LOST_COMMIT_ADVICE
        return _block(state, "missing_work", now=now, detail=detail, recheck=True, advice=advice)

    # -- files around the state -----------------------------------------------------------

    def _ensure_source_plan(self, state: dict[str, Any]) -> Path | None:
        """The stored copy of the plan file; restored only from identical bytes."""
        source = state["request"]["plan_source"]
        if source is None:
            return None
        path = self.store.project_dir(state["project_id"]) / SOURCE_PLAN_NAME
        if not path.is_file():
            text, found = intake.load_plan_file(self.project, source["path"], runner=self.runner)
            if found["sha256"] != source["sha256"]:
                raise SourceMissing(
                    f"the stored copy of the plan is missing and {source['path']} changed since the run "
                    f"was started; nothing is assumed about its content. To go on, put {source['path']} back as it was"
                    + (f" (commit {_short(source['commit'])} holds it)" if source["commit"] else "")
                    + ", or close the run and start one with the new plan"
                )
            self.store.write_source_plan(state["project_id"], redact_apart(text), held=self._fence(state))
        return path

    def _ensure_records(self, state: dict[str, Any]) -> None:
        """Review reports as files. The state holds them; a missing file is written again.

        That is why a run another session took meanwhile is left alone here.
        """
        project_id = state["project_id"]
        directory = self.store.project_dir(project_id)
        for phase_id, record in state["execution"]["phases"].items():
            for entry in record["reviews"]:
                number = entry["pass"] if (entry.get("routing") or {}).get("passes", 1) > 1 else None
                attempt = entry.get("attempt")
                name = f"{entry['round']}" + (f"-p{number}" if number else "") + (f"-t{attempt}" if attempt else "") + ".json"
                path = directory / "reviews" / phase_id / entry["head_sha"] / name
                if not self._says(path, review.report_of(entry)):
                    try:
                        self.store.write_review(project_id, phase_id, entry["head_sha"], entry["round"],
                                                review.report_of(entry), number, attempt, by_state=True,
                                                held=self._fence(state))
                    except LeaseHeld:
                        return
                    except StoreConflict:
                        if self._stands(state):
                            raise
                        return

    @staticmethod
    def _says(path: Path, expected: dict[str, Any]) -> bool:
        """Whether a review file says what the state holds; a field an earlier version did not write is no difference."""
        try:
            found = read_json(path)
        except FileNotFoundError:
            return False
        except (OSError, ValueError, RecursionError):
            return False
        return isinstance(found, dict) and "verdict" in found and all(
            found[key] == value for key, value in redacted(expected).items() if key in found
        )

    def _snapshot_dir(self, state: dict[str, Any], phase_id: str) -> Path:
        record = state["execution"]["phases"][phase_id]
        run = self.store.run_dir(state["project_id"])
        # A Reviewer that took the place of another one gets files made anew: what was missing may have been there.
        asked = routing.technical(record)["asked"] if record["stage"] == "REVIEW" else 0
        name = f"r{record['round']}" + (f"-t{asked}" if asked else "")
        return run / "review" / phase_id / record["head_sha"][:12] / name

    def _ensure_snapshot(self, state: dict[str, Any], phase_id: str) -> Path:
        """What the Reviewer reads: the files at the head, the diff and the check results."""
        record = state["execution"]["phases"][phase_id]
        final = self._snapshot_dir(state, phase_id)
        marker = {
            "phase_id": phase_id,
            "round": record["round"],
            "base_sha": record["base_sha"],
            "head_sha": record["head_sha"],
        }
        try:
            if read_json(final / "snapshot.json") == marker:
                return final
        except (OSError, ValueError):
            pass
        run = self.store.run_dir(state["project_id"])
        run.mkdir(parents=True, exist_ok=True)
        # Built next to its place and moved there when complete, so that a
        # half-made snapshot is never taken for a whole one.
        temporary = quarantine.make("snapshot-", run)
        try:
            workspace.clean_checkout(
                self.project, record["head_sha"], temporary / "tree", keep_git=False, runner=self.runner
            )
            diff = workspace.diff_text(self.project, record["base_sha"], record["head_sha"], runner=self.runner)
            write_text_atomic(temporary / "diff.patch", diff)
            write_text_atomic(temporary / "checks.json", dump_json(self._check_results(state, phase_id)))
            write_text_atomic(temporary / "snapshot.json", dump_json(marker))
            self._put_in_place(temporary, final)
        except BaseException:
            workspace.remove_tree(temporary)
            quarantine.made(temporary)  # only when it is really gone: the note proves whose leftover it is
            raise
        quarantine.made(temporary)
        return final

    @staticmethod
    def _put_in_place(temporary: Path, final: Path) -> None:
        """Move a directory that was built whole to its place, instead of whatever is there."""
        workspace.remove_tree(final)
        final.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(20):
            try:
                os.replace(temporary, final)
                break
            except PermissionError:
                # A scanner may hold a new file for a moment.
                if attempt == 19:
                    raise
                time.sleep(0.25)

    # -- what a Planner reads ------------------------------------------------------

    @staticmethod
    def _unread(target: str, error: BaseException) -> str:
        return (
            f"the target branch {target!r} could not be read as fetched, so nothing was started: {error}. "
            "The Planner reads the branch as the remote has it, never the checkout"
        )

    def _ensure_target(
        self, state: dict[str, Any], pending: Pending, commit: str | None = None
    ) -> tuple[Path, str, bool]:
        """The files of the target branch for the Planner of ``pending``: directory, commit, made now.

        The commit is the one a phase would start from: the branch as
        fetched where the run pushes, the branch of this repository
        otherwise. The checkout is not read, so another branch there, a
        target behind its remote or unsaved work cannot reach a plan
        (P8-AC7). The same action reads the same files however often it
        is issued; the next action fetches again, and what an earlier
        one read is removed. ``commit`` is a commit fetched just now.
        """
        target = state["repo"]["target"]
        area = self.store.run_dir(state["project_id"]) / "target"
        final = area / str(action_key(state, pending))
        try:
            found = read_json(final / "target.json")
        except (OSError, ValueError):
            found = None
        if (
            isinstance(found, dict)
            and found.get("target") == target
            and workspace.is_commit_sha(found.get("sha"))
            and (final / "tree").is_dir()
        ):
            return final / "tree", found["sha"], False
        if commit is None:
            commit = workspace.target_commit(
                self.project, target, fetch=state["repo"]["push"], runner=self.runner
            )
        area.mkdir(parents=True, exist_ok=True)
        # Built next to its place and moved there when complete, like the snapshot of a review.
        temporary = quarantine.make("reading-", area)
        try:
            workspace.clean_checkout(self.project, commit, temporary / "tree", keep_git=False, runner=self.runner)
            write_text_atomic(temporary / "target.json", dump_json({"target": target, "sha": commit}))
            for other in sorted(area.iterdir()):
                if other != temporary:
                    workspace.remove_tree(other)
            self._put_in_place(temporary, final)
        except BaseException:
            workspace.remove_tree(temporary)
            quarantine.made(temporary)  # only when it is really gone: the note proves whose leftover it is
            raise
        quarantine.made(temporary)
        return final / "tree", commit, True

    @staticmethod
    def _target_events(
        state: dict[str, Any], pending: Pending, read: tuple[Path, str, bool]
    ) -> list[dict[str, Any]]:
        if not read[2]:
            return []
        return [
            {
                "event": "target_read",
                "action": action_key(state, pending),
                "target": state["repo"]["target"],
                "sha": read[1],
                "fetched": bool(state["repo"]["push"]),
            }
        ]

    def _target_ready(self, state: dict[str, Any], pending: Pending) -> bool:
        """Make ready what the Planner of ``pending`` reads; ``False`` when the run was stopped instead.

        A target that cannot be fetched is a recorded stop, not a plan made
        from the files that happen to be at hand: ``resume`` fetches again.
        """
        try:
            read = self._ensure_target(state, pending)
        except (GitError, ProjectError) as error:
            new = copy.deepcopy(state)
            now = self.clock()
            events = self._take_lease(new, now)
            detail = f"{state['repo']['target']}: {error}"
            events.append(_block(new, "target_unread", now=now, detail=detail, recheck=True))
            settle(new, now)
            try:
                self.store.save(new, expected_revision=state["revision"], events=events)
            except StoreConflict:
                pass  # somebody changed the run: the loop reads it again
            return False
        for event in self._target_events(state, pending, read):
            self._journal(state, event)
        return True

    def _check_results(self, state: dict[str, Any], phase_id: str) -> dict[str, Any]:
        """The recorded verification of the head commit, for the Reviewer."""
        record = state["execution"]["phases"][phase_id]
        for item in reversed(record["verifications"]):
            if item["sha"] != record["head_sha"]:
                continue
            try:
                stored = read_json(self.store.project_dir(state["project_id"]) / item["file"])
            except (OSError, ValueError):
                stored = None
            return stored if isinstance(stored, dict) else dict(item)
        return {
            "status": verify.STATUS_ABSENT,
            "sha": record["head_sha"],
            "reason": "no verification is recorded for this commit",
            "checks": [],
        }

    # -- issuing an action -------------------------------------------------------------------

    def _relative(self, path: Path) -> str:
        return path.relative_to(self.project).as_posix()

    def _submit_args(self, name: str, revision: int, result: Path | None) -> list[str]:
        args = ["submit", "--action", name, "--revision", str(revision)]
        args += ["--result-file", self._relative(result)] if result is not None else ["--empty"]
        args.append("--json")
        return self._safe(args)

    @staticmethod
    def _safe(args: list[str]) -> list[str]:
        for arg in args:
            if not _SAFE_ARGUMENT.match(arg):
                raise StateError("an argument for the Manager would contain an unexpected character; nothing is issued")
        return args

    def _question_inputs(self, state: dict[str, Any]) -> dict[str, Any]:
        keys = ("id", "kind", "permission", "text", "options", "recommended", "material", "reason")
        return {
            "understanding": (state["survey"] or {}).get("understanding"),
            "questions": [{key: copy.deepcopy(item[key]) for key in keys} for item in open_questions(state)],
        }

    def _agent_inputs(self, role: str, brief: Path, result: Path) -> dict[str, Any]:
        return {
            "agent": AGENT_PREFIX + role,
            "agent_fallback": AGENT_FALLBACK_PREFIX + role,
            "brief_file": str(brief),
            "result_file": str(result),
            "prompt": briefs.prompt(str(brief)),
            "fresh_context": True,
        }

    def _issue(
        self, state: dict[str, Any], pending: Pending, extra: dict[str, Any], choice: dict[str, Any] | None = None
    ) -> Result:
        """The action as the Manager gets it. Writes a file only when it is missing or differs.

        ``choice`` is the model the policy gives the role of an agent action
        (``models.choose``); a run without a policy names none.
        """
        name, revision = pending.name, state["revision"]
        project_id = state["project_id"]
        run = self.store.run_dir(project_id)
        counters = state["counters"]
        inputs: dict[str, Any] = {}
        brief_text: str | None = None
        stem: str | None = None

        if name == "SURVEY":
            stem = action_key(state, pending)
            source = self._ensure_source_plan(state)
            files, commit, _ = self._ensure_target(state, pending)
            brief_text = briefs.survey(state, {"project": str(files), "target_sha": commit,
                                               "source_plan": str(source) if source is not None else None})
        elif name in ("PLAN", "PLAN_REVIEW", "PLAN_DISPUTE"):
            stem = action_key(state, pending)
            source = self._ensure_source_plan(state)
            files, commit, _ = self._ensure_target(state, pending)
            brief_text = {"PLAN": briefs.plan, "PLAN_REVIEW": briefs.plan_review, "PLAN_DISPUTE": briefs.plan_dispute}[
                name
            ](
                state,
                {
                    "project": str(files),
                    "target_sha": commit,
                    "source_plan": str(source) if source is not None else None,
                },
            )
            inputs["stages"] = copy.deepcopy(state["detection"].get("stages", [])) if state["mode"] == "PLAN" else []
            own = {item["id"] for item in state["planning"]["asked"]}
            inputs["answers"] = [
                {"id": item["id"], "question": item["text"], **item["answer"]}
                for item in state["questions"]
                if item["kind"] == "product" and item["status"] == "resolved" and item["id"] not in own
            ]
            if name != "PLAN":
                inputs.update(requirements=planreview.wanted(state), plan=copy.deepcopy(state["plan"]),
                              plan_version=state["plan_version"],
                              project_id=project_id)
            if state["planning"]["gaps"]:
                inputs["gaps"] = copy.deepcopy(state["planning"]["gaps"])
        elif name == "ASK_OWNER":
            resolved = sum(1 for item in state["questions"] if item["status"] == "resolved")
            stem = f"answers-r{counters['survey_rounds']}-{resolved}"
            inputs.update(self._question_inputs(state))
            inputs["answer_format"] = copy.deepcopy(briefs.ANSWER_FORMAT)
            inputs["wait_state"] = state["wait"]["state"] if state["wait"] is not None else None
        elif name == "SHOW_PLAN":
            inputs["plan_file"] = str(self.store.project_dir(project_id) / "PLAN.md")
            inputs["compact"] = render.compact_plan(state)
            inputs["assumptions"] = list(state["plan"]["assumptions"])
            taken = planning.from_source(state, state["plan"])
            if taken:
                inputs["added_from_source"] = [{"phase": phase, "line": place["line"]} for phase, place in taken.items()]
            inputs["next"] = (
                "Only a plan was requested: nothing is implemented until the owner orders the execution."
                if state["request"]["plan_only"]
                else "The rights the plan needs are asked next; with every right decided the first phase starts."
            )
        elif name == "IMPLEMENT":
            phase_id = str(pending.phase_id)
            record = state["execution"]["phases"][phase_id]
            fix = record["pending_fix"] or {}
            stem = action_key(state, pending)
            worktree = self._worktree(record)
            if partial.noted(worktree) is not None:
                # Its creation was interrupted: a commit of it would delete the files that are missing (F17).
                raise StateError(f"the work tree of phase {phase_id} was not made completely; /gvidanto:resume "
                                 "completes it or names what stands in the way")
            brief_text = briefs.implement(state, phase_id, {"worktree": str(worktree)})
            inputs["worktree"] = str(worktree)
            inputs["kind"] = "fix" if record["stage"] == "FIX" else "implement"
            inputs["findings"] = copy.deepcopy(_to_answer(record))
            inputs["failures"] = copy.deepcopy(fix.get("failures", [])) if fix.get("source") == "verify" else []
            if fix.get("source") == "conflict":
                inputs["conflicts"] = list(fix["files"])
            if fix.get("method"):
                inputs["method"] = fix["method"]
        elif name == "REVIEW":
            phase_id = str(pending.phase_id)
            record = state["execution"]["phases"][phase_id]
            stem = action_key(state, pending)
            snapshot = self._ensure_snapshot(state, phase_id)
            brief_text = briefs.review(
                state,
                phase_id,
                {
                    "snapshot_dir": str(snapshot),
                    "tree": str(snapshot / "tree"),
                    "diff": str(snapshot / "diff.patch"),
                    "checks": str(snapshot / "checks.json"),
                },
            )
            inputs["snapshot_dir"] = str(snapshot)
            for key in ("round", "review_run", "base_sha", "head_sha", "pr"):
                inputs[key] = record[key]
            if record["routing"] is not None:
                inputs["pass"], inputs["passes"] = routing.next_pass(record), routing.passes(record)
                inputs["risk"] = record["routing"]["risk"]
                inputs["review_reason"] = routing.explain(state, record, name=_quoted)
        elif name in ("DISPUTE", "ANALYZE"):
            phase_id = str(pending.phase_id)
            record = state["execution"]["phases"][phase_id]
            stem = action_key(state, pending)
            files = self._expert_files(state, phase_id)
            inputs["project_id"] = project_id
            inputs["snapshot_dir"] = files["snapshot_dir"]
            chosen = routing.expert_policy(state)
            if chosen is not None and chosen["effort"] != "inherit":
                inputs["effort"] = chosen["effort"]
            if name == "DISPUTE":
                brief_text = briefs.dispute(state, phase_id, files)
                open_dispute = record["disputes"]["pending"]
                inputs["dispute"] = open_dispute["n"]
                inputs["agent_id"] = open_dispute["agent"]
                inputs["findings"] = [item["id"] for item in open_dispute["findings"]]
                inputs["head_sha"] = open_dispute["sha"]
            else:
                brief_text = briefs.analyze(state, phase_id, files)
                asked = record["loop"]["analysis"]
                inputs["analysis"] = asked["n"]
                inputs["agent_id"] = asked["agent"]
                inputs["head_sha"] = asked["sha"]
        elif name == "ESCALATE":
            block = block_for(pending.reason)
            wait = state["wait"] or {}
            inputs["evidence"] = self._evidence(state)
            inputs["recommendation"] = wait.get("next_step") or block.recommendation
            inputs["question"] = block.question
            inputs["resume_rechecks"] = bool(counters.get("recheck"))
            inputs["next_actor"] = render.next_actor(state)
            stopped = answerable(state)
            if stopped is not None:
                result = run / "results" / f"{ANSWER_RESULT_NAME}-{len(state['answers']) + 1}.json"
                relative = self._relative(result)
                inputs["result_file"] = str(result)
                inputs["answer_format"] = {"quote": "the owner's own words that give the answer"}
                texts = {**ANSWER_TEXT, **(ANSWER_REVIEW if stopped[0] == "loop" and routing.current_record(state)[
                    "pending_fix"] is None else {})}
                inputs["answer_choices"] = {choice: texts[choice] for choice in STOP_CHOICES[stopped[0]]}
                inputs["answer_args"] = {
                    choice: self._safe(
                        ["answer", choice, "--revision", str(revision), "--result-file", relative, "--json"]
                    )
                    for choice in STOP_CHOICES[stopped[0]]
                }
            ended = ended_rights(state, self.clock())
            if ended and block in self._stops_of_rights():
                result = run / "results" / f"{RENEWAL_RESULT_NAME}-{len(state['grants']) + 1}.json"
                inputs["renew_file"] = str(result)
                (run / "results").mkdir(parents=True, exist_ok=True)
                inputs["renew_args"] = {
                    kind: self._safe(
                        ["renew", kind, "--revision", str(revision), "--result-file", self._relative(result), "--json"]
                    )
                    for kind in ended
                }
        elif name == "NONE" and state["prep"] == "ORDER" and not state["pause_requested"]:
            result = run / "results" / f"{ORDER_RESULT_NAME}.json"
            inputs["result_file"] = str(result)
            inputs["order_format"] = {"quote": "the user's own words that order the execution"}
            inputs["order_args"] = self._safe(
                ["order", "--execute", "--result-file", self._relative(result), "--json"]
            )

        role = actions.spec_for(name).role
        if role is not None and stem is not None and brief_text is not None:
            brief, result = run / "briefs" / f"{stem}.md", run / "results" / f"{stem}.json"
            inputs = {**self._agent_inputs(role, brief, result), **inputs}
            inputs["action_id"] = stem
            inputs["submit_args"] = self._submit_args(name, revision, result)
            if choice is not None:
                if choice["model"] is None:
                    raise StateError("no model of the run's policy can be used for this action; nothing is issued")
                inputs.update(self._model_inputs(choice, state["policy"]["models"]["mode"], name, revision))
            _write_if_changed(brief, brief_text)
        elif name == "ASK_OWNER":
            result = run / "results" / f"{stem}.json"
            inputs["result_file"] = str(result)
            inputs["submit_args"] = self._submit_args(name, revision, result)
        elif name == "SHOW_PLAN":
            inputs["submit_args"] = self._submit_args(name, revision, None)
        if "result_file" in inputs:
            (run / "results").mkdir(parents=True, exist_ok=True)
        self._ensure_records(state)
        inputs.update(extra)
        if self._notice is not None:
            inputs["model_notice"], self._notice = self._notice, None

        action = actions.make_action(
            name, pending.reason, phase_id=pending.phase_id, expected_revision=revision, inputs=inputs
        )
        return Result(
            action,
            actions.actor_of(action),
            actions.role_of(action),
            guide.for_action(action, launcher_hint=guide.launcher_for(self.plugin_root), session=self._session,
                             manager_option=state["policy"] is not None),
            render.status_text(state, now=self.clock(), zone=zones.resolve(state["timezone"])),
            _summary(state, self.clock()),
        )

    def _expert_files(self, state: dict[str, Any], phase_id: str) -> dict[str, str]:
        """What an expert reads: the snapshot of the head (files, diff, recorded checks).

        Before a pull request exists the round is 0, a directory no review uses.
        """
        snapshot = self._ensure_snapshot(state, phase_id)
        return {
            "snapshot_dir": str(snapshot),
            "tree": str(snapshot / "tree"),
            "diff": str(snapshot / "diff.patch"),
            "checks": str(snapshot / "checks.json"),
        }

    def _evidence(self, state: dict[str, Any]) -> list[str]:
        """Recorded facts behind a stop. Nothing here is a retelling."""
        lines = [f"run {state['project_id']}, mode {state['mode']}, preparation stage {state['prep']}"]
        wait = state["wait"]
        if wait is not None:
            lines.append(f"waiting since {wait['since']}: {wait['observation']}")
        current = state["execution"]["current"]
        record = state["execution"]["phases"].get(current) if current is not None else None
        if record is None:
            return lines
        lines.append(f"phase {current}, stage {record['stage']}, branch {record['branch']}")
        if record["pr"] is not None:
            lines.append(f"pull request #{record['pr']}, review round {record['round']}")
            limit = routing.round_limit(state, record)
            if limit is not None:
                lines.append(f"completed review rounds: {routing.completed_rounds(record)} of {limit}")
        if record["head_sha"] is not None:
            lines.append(f"base {record['base_sha']}, head {record['head_sha']}")
        if record["verifications"]:
            last = record["verifications"][-1]
            lines.append(f"last verification: {last['status']} on {last['sha']}")
        if record["reviews"]:
            last = record["reviews"][-1]
            lines.append(f"last review: round {last['round']} on {last['head_sha']}: {last['verdict']}")
            lines.extend(f"not verified by the Reviewer: {_data(item)}" for item in last["unverified"])
        lines.extend(f"work kept on the local branch {name}, which nothing else names" for name in record["updates"]["kept"])
        if record["open_findings"]:
            names = ", ".join(str(item.get("id")) for item in record["open_findings"])
            lines.append(f"open findings: {names}")
        loop = record["loop"]
        if loop["failures"]:
            lines.append(
                f"unsuccessful fix rounds: {loop['unsuccessful']} (limits: {state['loop_limits']['fix_rounds']} before "
                f"an analysis, {state['loop_limits']['after_analysis']} after it)"
            )
            lines.extend(loops.history_lines(loop, label=_data))
        for item in loop["methods"][-3:]:
            lines.append(f"diagnostic method {item['method']} assigned for {_data(item['label'])} on {item['sha']}")
        # What an expert or the Implementer wrote is shown as quoted data, labelled as such (D-067).
        for item in loop["analyses"]:
            lines.append(f"analysis {item['analysis']} by {item['agent']} on {item['head_sha']}, written by the "
                         f"expert {DATA_LABEL}: root cause {_quoted(item['root_cause'])}; recommendation "
                         f"{_quoted(item['recommendation'])}")
        for item in record["disputes"]["results"][-6:]:
            lines.append(
                f"dispute {item['n']} (expert {item['agent']}) on {item['sha']}: {item['finding']} {item['outcome']}; "
                f"the expert's explanation {DATA_LABEL}: {_quoted(item['explanation'])}"
            )
        open_dispute = record["disputes"]["pending"]
        if open_dispute is not None:
            for item in open_dispute["findings"]:
                lines.append(f"disputed by the Implementer: {item['id']}; the Implementer's note {DATA_LABEL}: "
                             f"{_quoted(item['note'])}")
        return lines


__all__ = [
    "ANSWER_TEXT",
    "BLOCKS",
    "Block",
    "Engine",
    "Pending",
    "Result",
    "action_key",
    "answerable",
    "block_for",
    "is_stop",
    "next_action",
    "settle",
    "validate_implementation",
    "validate_request",
]
