"""The results of one commit on GitHub: what they say, and waiting for them.

:func:`classify` is a pure function from typed facts to one outcome.
:func:`wait` polls GitHub from Python until the outcome is final or a
bound is reached. No model is involved in a poll, the interval grows, and a
rate limit is obeyed for as long as GitHub asks.

Outcomes are kept apart on purpose. "Nothing is configured", "a required
result never came", "still running", "GitHub would not show it" and "it
failed" lead to different next steps, and none of them is ever read as
success.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, Sequence

from gvidanto.errors import (
    Forbidden,
    GitHubError,
    NotFound,
    RateLimited,
    Unauthorized,
)
from gvidanto.github import CHECK_RUN_GOOD, CHECK_RUN_OPEN, CheckRun, CommitStatus, GitHub, RequiredCheck
from gvidanto.textutil import quoted_names

#: No workflow, no result and no required check: the project has no remote CI.
NO_CI = "no_ci"
#: Workflows exist, but none reported for this commit and GitHub requires none.
NOT_REPORTED = "not_reported"
#: GitHub requires a result that was not reported for this commit.
REQUIRED_MISSING = "required_missing"
PENDING = "pending"
FAILURE = "failure"
SUCCESS = "success"
#: GitHub refused to show the results.
ACCESS_DENIED = "access_denied"
#: No complete answer: network, server error, rate limit beyond the bound, unknown commit.
UNAVAILABLE = "unavailable"

OUTCOMES = (NO_CI, NOT_REPORTED, REQUIRED_MISSING, PENDING, FAILURE, SUCCESS, ACCESS_DENIED, UNAVAILABLE)
#: Outcomes that more waiting cannot change.
FINAL = (FAILURE, SUCCESS, ACCESS_DENIED)

#: Seconds between polls; the last value repeats.
INTERVALS = (5.0, 10.0, 20.0, 40.0, 60.0)
#: Longest wait for results that are running or required, in seconds.
LIMIT = 600.0
#: How long "nothing was reported" is watched before it is believed, in seconds.
SETTLE = 15.0


@dataclass(frozen=True)
class Item:
    """One reported result, or one required result that is missing."""

    #: ``check_run``, ``status`` or ``required``.
    kind: str
    name: str
    #: ``success``, ``failure``, ``pending`` or ``missing``.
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


def classify(
    sha: str,
    check_runs: Sequence[CheckRun],
    statuses: Sequence[CommitStatus],
    *,
    required: Sequence[RequiredCheck] = (),
    workflows: bool = False,
) -> Results:
    """One outcome for the results of commit ``sha``.

    Every reported result counts, required or not: a failing check is a
    fact the owner should see before a merge. A required check must also be
    present, reported by the app the rule names when it names one. A result
    of another commit is not looked at.
    """
    items: list[Item] = []
    by_name: dict[str, list[tuple[int | None, str]]] = {}
    for run in check_runs:
        if run.head_sha != sha:
            continue
        state, detail = _run_state(run)
        items.append(Item("check_run", run.name, state, detail, run.app_slug))
        by_name.setdefault(run.name, []).append((run.app_id, state))
    for status in statuses:
        state, detail = _status_state(status)
        items.append(Item("status", status.context, state, detail, status.creator))
        # A commit status carries no app: it can satisfy only a rule that names none.
        by_name.setdefault(status.context, []).append((None, state))

    demanded = {(check.context, check.app_id) for check in required}
    marked: list[Item] = []
    for item in items:
        is_required = any(context == item.name for context, _ in demanded)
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
    if failed:
        return result(FAILURE, "failed: " + quoted_names(sorted(set(failed))))
    if pending:
        waiting_for = sorted(set(pending) | set(missing))
        return result(PENDING, "not finished: " + quoted_names(waiting_for))
    if missing:
        return result(REQUIRED_MISSING, "required and not reported for this commit: " + quoted_names(sorted(set(missing))))
    if marked:
        return result(SUCCESS, f"{len(marked)} reported, all good")
    if workflows:
        return result(NOT_REPORTED, "the repository has workflows, but nothing was reported for this commit")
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
    github: GitHub, sha: str, *, required: Sequence[RequiredCheck] = (), workflows: bool = False
) -> Results:
    """Read check runs and statuses of ``sha`` once and classify them.

    An error is an outcome of its own. It is never turned into "no results".
    """
    try:
        runs = github.list_check_runs(sha)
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
    return classify(sha, runs, statuses, required=required, workflows=workflows)


def wait(
    github: GitHub,
    sha: str,
    *,
    required: Sequence[RequiredCheck] = (),
    workflows: bool = False,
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
        # reported yet: right after a push their check runs may still be
        # missing, so this success is watched like "nothing was reported".
        early = outcome == SUCCESS and workflows and not any(item.kind == "check_run" for item in found.items)
        bound = settle if outcome in (NO_CI, NOT_REPORTED) or early else limit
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
