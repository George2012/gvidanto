"""The results of one commit on GitHub: what they say, and waiting for them.

:func:`classify` is a pure function from typed facts to one outcome.
:func:`wait` polls GitHub from Python until the outcome is final or a
bound is reached. No model is involved in a poll, the interval grows, and a
rate limit is obeyed for as long as GitHub asks.

Outcomes are kept apart on purpose. "Nothing is configured", "a required
result never came", "still running", "GitHub would not show it" and "it
failed" lead to different next steps, and none of them is ever read as
success.

Every check run of a commit is a result of its own, also when two have one
name: two workflows may both call a job "test". An earlier result is replaced
by a later one only when GitHub proves that the later one is a new attempt of
the same job of the same workflow run (:func:`counting`). The results are
complete only when every workflow run of the commit has finished: a job that
waits for another one has no check run before that one ends.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, Callable, Sequence

from gvidanto.errors import (
    Forbidden,
    GitHubError,
    NotFound,
    RateLimited,
    Unauthorized,
)
from gvidanto.github import (
    CHECK_RUN_GOOD,
    CHECK_RUN_OPEN,
    CheckRun,
    CommitStatus,
    GitHub,
    Job,
    RequiredCheck,
    WorkflowRun,
)
from gvidanto.textutil import quoted_names

if TYPE_CHECKING:
    from gvidanto.triggers import Scope

#: The app that reports the jobs of GitHub Actions.
ACTIONS_APP = "github-actions"

#: No workflow, no result and no required check: the project has no remote CI.
NO_CI = "no_ci"
#: Workflows exist, but none reported for this commit and GitHub requires none.
NOT_REPORTED = "not_reported"
#: Workflows exist, and each of them is proven not to run for this commit (:mod:`gvidanto.triggers`), or
#: everything that was reported was skipped or neutral: no remote result says anything about the change.
NOT_APPLICABLE = "not_applicable"
#: Results of one name disagree, and nothing proves which of them replaces the other.
AMBIGUOUS = "ambiguous"
#: GitHub requires a result that was not reported for this commit.
REQUIRED_MISSING = "required_missing"
PENDING = "pending"
FAILURE = "failure"
SUCCESS = "success"
#: GitHub refused to show the results.
ACCESS_DENIED = "access_denied"
#: No complete answer: network, server error, rate limit beyond the bound, unknown commit.
UNAVAILABLE = "unavailable"

OUTCOMES = (
    NO_CI, NOT_REPORTED, NOT_APPLICABLE, REQUIRED_MISSING, PENDING, AMBIGUOUS, FAILURE, SUCCESS, ACCESS_DENIED,
    UNAVAILABLE,
)
#: Outcomes that more waiting cannot change.
FINAL = (FAILURE, SUCCESS, ACCESS_DENIED, AMBIGUOUS)

#: Seconds between polls; the last value repeats.
INTERVALS = (5.0, 10.0, 20.0, 40.0, 60.0)
#: Longest wait for results that are running or required, in seconds.
LIMIT = 600.0
#: How long "nothing was reported" is watched before it is believed, in seconds.
SETTLE = 15.0


@dataclass(frozen=True)
class Item:
    """One reported result, or one required result that is missing."""

    #: ``check_run``, ``workflow_run``, ``status`` or ``required``.
    kind: str
    name: str
    #: ``success``, ``failure``, ``pending``, ``missing``, or ``unclear`` when it may have been replaced.
    state: str
    #: What GitHub itself said: a conclusion, a status, a state.
    detail: str = ""
    #: Who reported it: the slug of the app, or the login of the creator.
    source: str | None = None
    required: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Results:
    """What the results of one commit say at one moment."""

    outcome: str
    sha: str
    reason: str
    items: tuple[Item, ...] = ()
    polls: int = 0
    waited: float = 0.0
    #: Seconds GitHub asked the caller to stay away, when that ended the wait.
    retry_after: float | None = None

    def names(self, state: str) -> list[str]:
        return [item.name for item in self.items if item.state == state]

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["items"] = [item.to_dict() for item in self.items]
        return data


def _run_state(run: CheckRun) -> tuple[str, str]:
    if run.status != "completed":
        # A status this module has never seen is still "not finished".
        return "pending", run.status if run.status in CHECK_RUN_OPEN else f"unknown status {run.status}"
    if run.conclusion in CHECK_RUN_GOOD:
        return "success", str(run.conclusion)
    # failure, timed_out, cancelled, action_required, stale, startup_failure, and anything new.
    return "failure", str(run.conclusion) if run.conclusion else "completed without a conclusion"


def _status_state(status: CommitStatus) -> tuple[str, str]:
    if status.state == "success":
        return "success", status.state
    if status.state == "pending":
        return "pending", status.state
    return "failure", status.state


def _duplicates(check_runs: Sequence[CheckRun]) -> dict[tuple[int | None, str], list[CheckRun]]:
    """The check runs of one app that share a name with another one."""
    groups: dict[tuple[int | None, str], list[CheckRun]] = {}
    for run in check_runs:
        groups.setdefault((run.app_id, run.name), []).append(run)
    return {key: group for key, group in groups.items() if len(group) > 1}


def counting(
    check_runs: Sequence[CheckRun], workflow_runs: Sequence[WorkflowRun] = (), jobs: Sequence[Job] = ()
) -> tuple[list[CheckRun], frozenset[int]]:
    """The check runs that count, and the ids of those that may have been replaced without a proof.

    A check run is replaced when the jobs GitHub lists show another one as
    the same job of the same workflow run in a later attempt. One name in two
    workflow runs, two jobs of one name in one attempt, and results of other
    apps are results of their own: every one of them counts. A result that
    did not pass, beside a newer one of the same app and name that did, is
    named as unclear when it is not proven to be another check.
    """
    known = {run.id for run in workflow_runs}
    by_id = {job.id: job for job in jobs if job.run_id in known}
    dropped: set[int] = set()
    unclear: set[int] = set()
    for group in _duplicates(check_runs).values():
        proven: dict[int, dict[int, list[CheckRun]]] = {}
        loose: list[list[CheckRun]] = []
        unproven: list[CheckRun] = []
        for run in group:
            job = by_id.get(run.id)
            if job is None or job.name != run.name:
                unproven.append(run)
            else:
                proven.setdefault(job.run_id, {}).setdefault(job.attempt, []).append(run)
        for attempts in proven.values():
            newest = max(attempts)
            if len(attempts[newest]) == max(len(found) for found in attempts.values()):
                # Every job of the name ran again.
                dropped.update(run.id for attempt, found in attempts.items() if attempt != newest for run in found)
            else:
                # Several jobs share the name and only some ran again: which ones is not shown.
                loose.append([run for found in attempts.values() for run in found])
        if unproven:
            loose.append(group)
        for some in loose:
            passed = [run.id for run in some if _run_state(run)[0] == "success" and run.id not in dropped]
            unclear.update(run.id for run in some if _run_state(run)[0] == "failure" and any(other > run.id for other in passed))
    return [run for run in check_runs if run.id not in dropped], frozenset(unclear - dropped)


def not_started(item: Item) -> bool:
    """Whether an item is a workflow that should run for the commit and of which GitHub shows no run."""
    return item.kind == "workflow_run" and item.state == "pending" and item.detail.endswith("not started")


def _workflow_items(runs: Sequence[WorkflowRun], counted: Sequence[CheckRun], expected: Sequence[tuple[str, str]]) -> list[Item]:
    """What the workflow runs say beyond their jobs: not finished, not started, or failed without a failed job."""
    items = []
    failed = {run.suite_id for run in counted if _run_state(run)[0] == "failure"}
    for run in runs:
        if run.status != "completed":
            items.append(Item("workflow_run", run.name or run.path, "pending", run.status, ACTIONS_APP))
        elif run.conclusion not in CHECK_RUN_GOOD and (run.suite_id is None or run.suite_id not in failed):
            detail = run.conclusion or "completed without a conclusion"
            items.append(Item("workflow_run", run.name or run.path, "failure", detail, ACTIONS_APP))
    started = {(run.path, run.event) for run in runs}
    for path, event in expected:
        if (path, event) not in started:
            items.append(Item("workflow_run", path, "pending", f"expected for {event} and not started", ACTIONS_APP))
    return items


def classify(
    sha: str,
    check_runs: Sequence[CheckRun],
    statuses: Sequence[CommitStatus],
    *,
    required: Sequence[RequiredCheck] = (),
    workflows: "bool | Scope" = False,
    workflow_runs: Sequence[WorkflowRun] = (),
    jobs: Sequence[Job] = (),
) -> Results:
    """One outcome for the results of commit ``sha``.

    Every reported result counts, required or not: a failing check is a
    fact the owner should see before a merge. A required check must also be
    present, reported by the app the rule names when it names one. A result
    of another commit is not looked at. ``workflows`` says whether a workflow
    may report for this commit; a :class:`gvidanto.triggers.Scope` also says
    which ones have to and which ones cannot.
    """
    items: list[Item] = []
    by_name: dict[str, list[tuple[int | None, str]]] = {}
    counted, unclear = counting([run for run in check_runs if run.head_sha == sha], workflow_runs, jobs)
    for run in counted:
        state, detail = _run_state(run)
        if run.id in unclear:
            state = "unclear"
        items.append(Item("check_run", run.name, state, detail, run.app_slug))
        by_name.setdefault(run.name, []).append((run.app_id, state))
    items += _workflow_items(workflow_runs, counted, getattr(workflows, "expected", ()))
    for status in statuses:
        state, detail = _status_state(status)
        items.append(Item("status", status.context, state, detail, status.creator))
        # A commit status carries no app: it can satisfy only a rule that names none.
        by_name.setdefault(status.context, []).append((None, state))

    demanded = {(check.context, check.app_id) for check in required}
    marked: list[Item] = []
    for item in items:
        is_required = item.kind != "workflow_run" and any(context == item.name for context, _ in demanded)
        marked.append(Item(item.kind, item.name, item.state, item.detail, item.source, is_required))
    for context, app_id in sorted(demanded, key=lambda pair: (pair[0], pair[1] or 0)):
        found = [state for (app, state) in by_name.get(context, []) if app_id is None or app == app_id]
        if not found:
            wanted = f"from app {app_id}" if app_id is not None else "from any source"
            marked.append(Item("required", context, "missing", f"not reported {wanted}", None, True))

    def result(outcome: str, reason: str) -> Results:
        return Results(outcome=outcome, sha=sha, reason=reason, items=tuple(marked))

    failed = [item.name for item in marked if item.state == "failure"]
    pending = [item.name for item in marked if item.state == "pending"]
    missing = [item.name for item in marked if item.state == "missing"]
    disputed = [item.name for item in marked if item.state == "unclear"]
    if failed:
        cancelled = sorted({item.name for item in marked if item.state == "failure" and item.detail == "cancelled"})
        note = (
            f"; {quoted_names(cancelled)} was cancelled, which a concurrency group does to the earlier of two runs: run "
            "it again on GitHub, or change the group so that it does not cancel a run of the same commit"
        ) if cancelled else ""
        return result(FAILURE, "failed: " + quoted_names(sorted(set(failed))) + note)
    names = sorted(set(disputed))
    contradiction = (
        f"{quoted_names(names, len(names))} failed and passed on this commit, and GitHub does not show that the later "
        "result is a new attempt of the same job"
    ) if names else ""
    absent = sorted({item.name for item in marked if not_started(item)})
    started = f"expected for this commit and not started: {quoted_names(absent)}" if absent else ""
    running = any(item.state == "pending" and not not_started(item) for item in marked)
    if disputed and not running:
        # Nothing that runs can settle it. What else is open is said beside it, never in its place.
        more = "; ".join(part for part in (started, f"required and not reported: {quoted_names(sorted(set(missing)))}"
                                           if missing else "") if part)
        return result(AMBIGUOUS, f"{contradiction}; a new commit, or a merge by the owner, settles it"
                                 + (f"; {more}" if more else ""))
    if pending:
        waiting_for = sorted(set(pending) | set(missing))
        note = f" ({started})" if started else ""
        # A new attempt that runs may prove which result counts, so it is waited for; the doubt is named meanwhile.
        doubt = f"; {contradiction} so far" if disputed else ""
        return result(PENDING, "not finished: " + quoted_names(waiting_for) + note + doubt)
    if missing:
        return result(REQUIRED_MISSING, "required and not reported for this commit: " + quoted_names(sorted(set(missing))))
    if any(item.detail == "success" for item in marked):
        return result(SUCCESS, f"{len(marked)} reported, all good")
    seen = {name for run in workflow_runs for name in (run.name, run.path)}
    silent = [name for name in getattr(workflows, "possible", ()) if name not in seen]
    if marked and silent:
        return result(NOT_REPORTED, f"everything reported was skipped or neutral, and these may still run: {quoted_names(silent)}")
    if marked:
        # Nothing failed, and nothing was checked either: a skipped job is no evidence for the change.
        return result(NOT_APPLICABLE, f"{len(marked)} reported, and every one was skipped or neutral: nothing was checked")
    if workflows:
        names = getattr(workflows, "possible", ())
        which = f"; these may run for it: {quoted_names(names)}" if names else ""
        return result(NOT_REPORTED, "the repository has workflows, but nothing was reported for this commit" + which)
    excluded = getattr(workflows, "excluded", ())
    if excluded:
        return result(NOT_APPLICABLE, "no workflow runs for this commit, by their own triggers: " + quoted_names(excluded))
    return result(NO_CI, "no workflow, no required check and no result: the repository has no remote CI")


def asked_wait(exc: GitHubError) -> float | None:
    """The seconds GitHub asks to stay away after a refused read, or ``None`` when it named no time.

    A rate limit names them directly (``retry_after``) or as the moment the
    limit resets (``reset_at``, seconds since the epoch); any other refusal
    names nothing. The results of a commit, the reads of the merge gate and
    the pull request read after a merge use this one reading.
    """
    wait_for = getattr(exc, "retry_after", None)
    if isinstance(wait_for, (int, float)) and not isinstance(wait_for, bool):
        return float(wait_for)
    reset_at = getattr(exc, "reset_at", None)
    if isinstance(reset_at, (int, float)) and not isinstance(reset_at, bool):
        return max(0.0, float(reset_at) - time.time())
    return None


def read_once(
    github: GitHub, sha: str, *, required: Sequence[RequiredCheck] = (), workflows: "bool | Scope" = False
) -> Results:
    """Read the workflow runs, the check runs and the statuses of ``sha`` once and classify them.

    An error is an outcome of its own. It is never turned into "no results".
    The workflow runs are read first: when a run is finished, every job of it
    is in the check runs read after it. In a repository without workflows
    they are read only when a check run of GitHub Actions shows up.
    """
    try:
        made: list[WorkflowRun] = github.list_workflow_runs(sha) if workflows else []
        runs = github.list_check_runs(sha)
        if not workflows and any(run.app_slug == ACTIONS_APP for run in runs):
            made = github.list_workflow_runs(sha)
            runs = github.list_check_runs(sha)
        suites = {run.suite_id: run.id for run in made if run.suite_id is not None}
        doubtful = {suites[run.suite_id] for group in _duplicates(runs).values() for run in group if run.suite_id in suites}
        jobs = [job for run_id in sorted(doubtful) for job in github.list_jobs(run_id)]
        statuses = github.list_statuses(sha)
    except (Forbidden, Unauthorized) as exc:
        return Results(ACCESS_DENIED, sha, f"GitHub does not show the results: {exc.message}")
    except RateLimited as exc:
        wait_for = asked_wait(exc)
        return Results(UNAVAILABLE, sha, f"rate limited: {exc.message}", retry_after=wait_for if wait_for is not None else 60.0)
    except NotFound as exc:
        return Results(UNAVAILABLE, sha, f"GitHub does not know this commit or hides it: {exc.message}")
    except GitHubError as exc:
        return Results(UNAVAILABLE, sha, f"no complete answer: {exc.message}")
    return classify(sha, runs, statuses, required=required, workflows=workflows, workflow_runs=made, jobs=jobs)


def wait(
    github: GitHub,
    sha: str,
    *,
    required: Sequence[RequiredCheck] = (),
    workflows: "bool | Scope" = False,
    limit: float = LIMIT,
    settle: float = SETTLE,
    intervals: Sequence[float] = INTERVALS,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> Results:
    """Poll until the outcome is final or its bound is reached.

    ``limit`` bounds the wait for results that are running, required or
    unavailable. ``settle`` bounds how long "nothing was reported" is
    watched before it is believed: right after a push GitHub may not have
    created the checks yet. The result of the last poll is returned with the
    number of polls and the seconds waited, so that the caller can store a
    continuation point and come back later.
    """
    if limit < 0 or settle < 0 or not intervals or any(step <= 0 for step in intervals):
        raise ValueError("bounds must not be negative and every interval must be positive")
    started = monotonic()
    polls = 0
    while True:
        found = read_once(github, sha, required=required, workflows=workflows)
        polls += 1
        waited = monotonic() - started
        outcome = found.outcome
        # Only commit statuses, in a repository whose workflows have not
        # reported yet, or a workflow nobody can say whether it runs for this
        # commit: right after a push their check runs may still be missing,
        # so this success is watched like "nothing was reported".
        early = outcome == SUCCESS and workflows and (
            not any(item.kind == "check_run" for item in found.items) or bool(getattr(workflows, "possible", ()))
        )
        bound = settle if outcome in (NO_CI, NOT_REPORTED, NOT_APPLICABLE) or early else limit
        pause = intervals[min(polls - 1, len(intervals) - 1)]
        if found.retry_after is not None:
            # GitHub named the time to stay away; a shorter pause would only repeat the refusal.
            pause = max(pause, found.retry_after)
        final = (outcome in FINAL and not early) or waited >= bound or waited + pause > bound
        if final:
            return Results(
                outcome=outcome,
                sha=sha,
                reason=found.reason,
                items=found.items,
                polls=polls,
                waited=round(waited, 3),
                retry_after=found.retry_after,
            )
        sleep(pause)
