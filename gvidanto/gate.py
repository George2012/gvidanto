"""The merge gate: the one decision whether a pull request may be merged.

``observe`` reads everything fresh from GitHub. ``decide`` is a pure
function from two sets of typed facts, what the run expects and what
GitHub shows now, to a decision with every reason for a refusal.

The inputs are facts with a type: a commit, a state, a number, a flag. No
text that a person or a program wrote is an input, so a title, a body, a
comment or an agent's answer that says "APPROVED" cannot change the result.
Nothing here can be overridden by a flag: a condition that is forbidden,
unknown or unreadable is a refusal.

This module decides. It does not merge.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping

from gvidanto import ciwait
from gvidanto.errors import GitHubError
from gvidanto.github import Automation, BranchRules, GitHub, PullRequest, RepoFacts, Review
from gvidanto.grants import Permit
from gvidanto.textutil import quoted_names
from gvidanto.triggers import Scope

# -- reasons for a refusal ------------------------------------------------------
LEASE = "lease"
PAUSED = "paused"
ENDPOINT_UNAVAILABLE = "endpoint_unavailable"
PR_MISSING = "pr_missing"
PR_CLOSED = "pr_closed"
PR_MERGED = "pr_merged"
PR_DRAFT = "pr_draft"
PR_IDENTITY = "pr_identity"
HEAD_MOVED = "head_moved"
BASE_MOVED = "base_moved"
CONFLICT = "conflict"
MERGEABILITY_UNKNOWN = "mergeability_unknown"
BEHIND = "behind"
GITHUB_BLOCKED = "github_blocked"
NO_PASS = "no_pass"
REVIEW_STALE = "review_stale"
BLOCKING_FINDING = "blocking_finding"
LOCAL_CHECKS_MISSING = "local_checks_missing"
LOCAL_CHECKS_STALE = "local_checks_stale"
LOCAL_CHECKS_FAILED = "local_checks_failed"
NO_CHECKS = "no_checks"
CI_STALE = "ci_stale"
CI_NOT_REPORTED = "ci_not_reported"
CI_REQUIRED_MISSING = "ci_required_missing"
CI_AMBIGUOUS = "ci_ambiguous"
CI_PENDING = "ci_pending"
CI_FAILURE = "ci_failure"
CI_DENIED = "ci_denied"
UNKNOWN_RULE = "unknown_rule"
RULES_UNREADABLE = "rules_unreadable"
UNVERIFIABLE_RULE = "unverifiable_rule"
APPROVAL_REQUIRED = "approval_required"
CHANGES_REQUESTED = "changes_requested"
MERGE_QUEUE = "merge_queue"
RESTRICTED = "restricted"
DEPLOY_UNAPPROVED = "deploy_unapproved"
PAID_CI_UNAPPROVED = "paid_ci_unapproved"
RIGHT_MISSING = "right_missing"
RIGHT_EXPIRED = "right_expired"
RIGHT_OUT_OF_SCOPE = "right_out_of_scope"

#: Refusals that may go away without anybody deciding anything: read again later.
TRANSIENT = frozenset({ENDPOINT_UNAVAILABLE, MERGEABILITY_UNKNOWN, CI_PENDING})
#: Refusals that end when somebody outside the run acts on GitHub.
EXTERNAL = frozenset({APPROVAL_REQUIRED, CHANGES_REQUESTED, CI_REQUIRED_MISSING})
#: Refusals about the owner's right to merge: not given, ended, or given for something else.
RIGHTS = frozenset({RIGHT_MISSING, RIGHT_EXPIRED, RIGHT_OUT_OF_SCOPE})


@dataclass(frozen=True)
class ReviewFact:
    """The stored report of the independent review that is offered as the pass."""

    verdict: str
    pr: int
    head: str
    base: str
    round: int
    #: Findings that must be fixed before a merge and are not resolved.
    blocking: int = 0


@dataclass(frozen=True)
class VerificationFact:
    """The stored record of the agreed local checks."""

    sha: str
    passed: bool


@dataclass(frozen=True)
class Expected:
    """What the run holds to be true before it asks for a merge."""

    project_id: str
    repo: str
    target: str
    phase_id: str
    pr_number: int
    head_ref: str
    review: ReviewFact | None
    verification: VerificationFact | None
    #: The owner agreed to a set of local checks for this project.
    local_checks_agreed: bool
    lease_held: bool
    paused: bool
    #: The answer for every right, already compared with scope and time (``gvidanto/grants.py``).
    permits: Mapping[str, Permit]
    #: No local command checked the code of this change: only a remote result that succeeded does (F06).
    remote_needed: bool = False
    #: Who opened the pull request, as the run recorded it when it opened it; ``None`` when not recorded.
    author: str | None = None


@dataclass(frozen=True)
class Observed:
    """What GitHub shows at the moment of the decision. ``None`` means "no answer"."""

    pull: PullRequest | None = None
    rules: BranchRules | None = None
    results: ciwait.Results | None = None
    reviews: tuple[Review, ...] | None = None
    automation: Automation | None = None
    repo: RepoFacts | None = None
    #: One line for every read that got no complete answer.
    errors: tuple[str, ...] = ()
    #: The commit the target branch points at. A pull request names a base commit of its own, which
    #: GitHub does not always move with the branch.
    tip: str | None = None
    #: Workflows GitHub does not list and that the merge may start: their files are in the tree of the head.
    unlisted: tuple[str, ...] = ()
    #: The longest time, in seconds, GitHub named for staying away when it refused one of these reads.
    #: The results of the head commit carry their own.
    retry_after: float | None = None


@dataclass(frozen=True)
class Refusal:
    code: str
    text: str
    #: The right a refusal for a missing, ended or misplaced right is about (``merge``, ``deploy``,
    #: ``paid``). The codes for "ended" and "given for something else" are shared by the three.
    right: str | None = field(default=None, compare=False)

    @property
    def transient(self) -> bool:
        return self.code in TRANSIENT

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "text": self.text, "transient": self.transient}


@dataclass(frozen=True)
class Decision:
    """The answer of the gate with every reason against a merge."""

    allowed: bool
    refusals: tuple[Refusal, ...] = ()
    #: The commit the answer is about; a merge request must name exactly this one.
    head: str | None = None
    base: str | None = None
    #: Facts that shaped the answer, for the record.
    notes: tuple[str, ...] = field(default_factory=tuple)

    def codes(self) -> list[str]:
        return [refusal.code for refusal in self.refusals]

    @property
    def retry(self) -> bool:
        """Every reason is one that reading again later may remove."""
        return bool(self.refusals) and all(refusal.transient for refusal in self.refusals)

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "head": self.head,
            "base": self.base,
            "refusals": [refusal.to_dict() for refusal in self.refusals],
            "notes": list(self.notes),
        }


def approvals(reviews: tuple[Review, ...], head: str) -> tuple[list[str], list[str]]:
    """Who approves this commit and who asks for changes, by the latest word of each person.

    An approval of an earlier commit is not an approval of this one. A
    comment changes nothing. A review without an author counts for nobody.
    """
    latest: dict[str, Review] = {}
    for review in sorted(reviews, key=lambda item: item.id):
        if review.user and review.state in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[review.user] = review
    approved = sorted(user for user, review in latest.items() if review.state == "APPROVED" and review.commit_id == head)
    against = sorted(user for user, review in latest.items() if review.state == "CHANGES_REQUESTED")
    return approved, against


def _right(refusals: list[Refusal], permits: Mapping[str, Permit], kind: str, missing_code: str, what: str) -> None:
    found = permits.get(kind)
    if found is not None and found.ok:
        return
    reason = found.reason if found is not None else "undecided"
    if reason == "expired":
        code = RIGHT_EXPIRED
    elif reason.startswith("other_"):
        code = RIGHT_OUT_OF_SCOPE
    else:
        code = missing_code
    text = found.text if found is not None else kind + ": the owner has not decided about it"
    refusals.append(Refusal(code, f"{what}: {text}", right=kind))


#: Remote outcomes that have a reason of their own, or are not final: whether something proves the code comes later.
_UNDECIDED = (
    ciwait.PENDING, ciwait.FAILURE, ciwait.REQUIRED_MISSING, ciwait.ACCESS_DENIED, ciwait.UNAVAILABLE, ciwait.NOT_REPORTED,
    ciwait.AMBIGUOUS,
)


def _proven(results: ciwait.Results) -> bool:
    """Whether something ran on this commit and succeeded: a check that was skipped or a bare status proves nothing."""
    return any(
        item.kind == "check_run" and item.detail == "success" and (item.required or item.source == "github-actions")
        for item in results.items
    )


def decide(expected: Expected, observed: Observed) -> Decision:
    """Whether the pull request may be merged now. Every reason against it is listed."""
    refusals: list[Refusal] = []
    notes: list[str] = []

    def refuse(code: str, text: str) -> None:
        refusals.append(Refusal(code, text))

    if not expected.lease_held:
        refuse(LEASE, "this manager does not hold the lock of the run")
    if expected.paused:
        refuse(PAUSED, "a pause was requested")
    for line in observed.errors:
        refuse(ENDPOINT_UNAVAILABLE, line)
    pull = observed.pull
    if not observed.errors:
        # A fact nobody read is not a fact in favour of a merge.
        unread = [
            name
            for name, value in (
                ("the rules of the branch", observed.rules),
                ("the tip of the target branch", observed.tip),
                ("the reviews", observed.reviews),
                ("the signs of automation", observed.automation),
                ("the repository", observed.repo),
                ("the remote results", observed.results if pull is not None else True),
            )
            if value is None
        ]
        for name in unread:
            refuse(ENDPOINT_UNAVAILABLE, f"{name} were not read" if name.endswith("s") or name.startswith("the rules") else f"{name} was not read")

    head = base = None
    if pull is None:
        if not observed.errors:
            refuse(PR_MISSING, f"pull request #{expected.pr_number} was not found")
    else:
        head, base = pull.head_sha, pull.base_sha
        same_repo = (pull.base_repo or "").lower() == expected.repo.lower()
        own_head = (pull.head_repo or "").lower() == expected.repo.lower()
        if (
            pull.number != expected.pr_number
            or pull.head_ref != expected.head_ref
            or pull.base_ref != expected.target
            or not same_repo
            or not own_head
            or (expected.author is not None and pull.author != expected.author)
        ):
            refuse(PR_IDENTITY, "repository, branches, number or author of the pull request are not the ones of this phase")
        if pull.merged:
            refuse(PR_MERGED, "the pull request is already merged")
        elif pull.state != "open":
            refuse(PR_CLOSED, "the pull request is closed")
        if pull.draft:
            refuse(PR_DRAFT, "the pull request is a draft")
        if pull.state == "open":
            if pull.mergeable is False or pull.mergeable_state == "dirty":
                refuse(CONFLICT, "GitHub reports a conflict with the base branch")
            elif pull.mergeable is None:
                # Not computed yet. "True" alone would not be a permission either.
                refuse(MERGEABILITY_UNKNOWN, "GitHub has not said yet whether the branches can be merged")
            if pull.mergeable_state == "behind":
                refuse(BEHIND, "the branch is behind its base and GitHub requires it to be up to date")
            elif pull.mergeable_state == "blocked":
                refuse(GITHUB_BLOCKED, "GitHub reports that a rule of the branch is not satisfied")

    review = expected.review
    if review is None or review.verdict != "PASS":
        refuse(NO_PASS, "there is no passing independent review of this pull request")
    else:
        if review.pr != expected.pr_number:
            refuse(REVIEW_STALE, "the review belongs to another pull request")
        if pull is not None and review.head != pull.head_sha:
            refuse(HEAD_MOVED, f"the head is {pull.head_sha[:12]}, the review passed {review.head[:12]}")
        if observed.tip is not None and review.base != observed.tip:
            refuse(BASE_MOVED, f"the target branch is at {observed.tip[:12]}, the review compared with {review.base[:12]}")
        elif pull is not None and review.base != pull.base_sha:
            refuse(BASE_MOVED, f"the pull request names the base {pull.base_sha[:12]}, the review compared with "
                               f"{review.base[:12]}")
        if review.blocking > 0:
            refuse(BLOCKING_FINDING, f"{review.blocking} blocking finding(s) are not resolved")

    verification = expected.verification
    local_ok = False
    if expected.local_checks_agreed:
        if verification is None:
            refuse(LOCAL_CHECKS_MISSING, "the agreed local checks have no record")
        elif pull is not None and verification.sha != pull.head_sha:
            refuse(LOCAL_CHECKS_STALE, "the agreed local checks ran on another commit")
        elif not verification.passed:
            refuse(LOCAL_CHECKS_FAILED, "the agreed local checks failed")
        else:
            local_ok = True

    results = observed.results
    if results is not None:
        outcome = results.outcome
        if pull is not None and results.sha != pull.head_sha:
            refuse(CI_STALE, "the remote results belong to another commit")
        elif outcome == ciwait.SUCCESS:
            notes.append(f"remote results: {results.reason}")
        elif outcome in (ciwait.NO_CI, ciwait.NOT_APPLICABLE):
            why = "no remote CI" if outcome == ciwait.NO_CI else results.reason
            if local_ok:
                notes.append(f"{why}; the agreed local checks passed on this commit")
            elif not expected.local_checks_agreed:
                refuse(NO_CHECKS, f"there is no agreed set of local checks, and {why}" if outcome != ciwait.NO_CI
                       else "there is no remote CI and no agreed set of local checks")
        elif outcome == ciwait.NOT_REPORTED:
            if observed.automation is None:
                pass  # nobody knows whether workflows exist; the unread fact is already a refusal
            else:
                refuse(CI_NOT_REPORTED, results.reason)
        elif outcome == ciwait.REQUIRED_MISSING:
            refuse(CI_REQUIRED_MISSING, results.reason)
        elif outcome == ciwait.AMBIGUOUS:
            refuse(CI_AMBIGUOUS, results.reason)
        elif outcome == ciwait.PENDING:
            refuse(CI_PENDING, results.reason)
        elif outcome == ciwait.FAILURE:
            refuse(CI_FAILURE, results.reason)
        elif outcome == ciwait.ACCESS_DENIED:
            refuse(CI_DENIED, results.reason)
        else:
            refuse(ENDPOINT_UNAVAILABLE, f"remote results: {results.reason}")

    if expected.remote_needed and results is not None and outcome not in _UNDECIDED and not _proven(results):
        refuse(NO_CHECKS, "no local command checked the code of this change, and no check run of a workflow or of a "
                          "required check succeeded on it")

    rules = observed.rules
    if rules is not None:
        for kind in rules.unknown:
            refuse(UNKNOWN_RULE, f"the branch has a rule this version does not understand: {kind}")
        for line in rules.unreadable:
            refuse(RULES_UNREADABLE, line)
        for line in rules.unavailable:
            notes.append(f"{line}; GitHub enforces none (D-089)")
        if rules.merge_queue:
            refuse(MERGE_QUEUE, "the branch uses a merge queue, which this version does not support")
        if rules.restricted_updates:
            refuse(RESTRICTED, "a rule restricts who may update the branch")
        for flag, name in (
            (rules.code_owner_review, "a review by a code owner"),
            (rules.last_push_approval, "an approval of the last push by somebody else"),
            (rules.conversation_resolution, "every conversation resolved"),
            (rules.required_signatures, "signed commits"),
            (bool(rules.required_deployments), "a deployment to " + quoted_names(rules.required_deployments)),
        ):
            if flag:
                refuse(UNVERIFIABLE_RULE, f"the branch requires {name}, which this version cannot verify by reading")
        if observed.reviews is not None and pull is not None:
            approved, against = approvals(observed.reviews, pull.head_sha)
            if against:
                refuse(CHANGES_REQUESTED, "changes were requested on GitHub by " + quoted_names(against))
            if rules.required_approvals > len(approved):
                refuse(
                    APPROVAL_REQUIRED,
                    f"the branch requires {rules.required_approvals} approval(s) of this commit on GitHub, "
                    f"{len(approved)} found",
                )
        if rules.linear_history:
            notes.append("the branch requires a linear history: only squash or rebase can be used")

    _right(refusals, expected.permits, "merge", RIGHT_MISSING, "merging")
    automation, repo = observed.automation, observed.repo
    if automation is not None:
        signs = []
        if automation.environments:
            signs.append("environments: " + quoted_names(automation.environments))
        if automation.deployments:
            signs.append("deployments were recorded")
        if repo is not None and repo.pages:
            signs.append("GitHub Pages is enabled")
        unread = " and ".join(automation.unreadable)
        if unread:
            signs.append(f"{unread} could not be read, so they may exist")
        if signs:
            before = len(refusals)
            _right(refusals, expected.permits, "deploy", DEPLOY_UNAPPROVED,
                   f"a merge may start a deployment ({'; '.join(signs)})")
            if unread and len(refusals) == before:
                notes.append(f"{unread} could not be read; the owner allowed merges that may start a deployment")
        if (
            (automation.workflows or observed.unlisted) and automation.actions_enabled is not False
            and repo is not None and repo.private is not False
        ):
            _right(refusals, expected.permits, "paid", PAID_CI_UNAPPROVED, "a merge starts workflows of a private repository")

    return Decision(allowed=not refusals, refusals=tuple(refusals), head=head, base=base, notes=tuple(notes))


def observe(
    github: GitHub,
    expected: Expected,
    *,
    results: Callable[..., ciwait.Results] = ciwait.read_once,
    scope: Callable[[Automation, PullRequest], Scope] | None = None,
) -> Observed:
    """Read everything the decision needs, now. A read that fails becomes a line in ``errors``.

    ``results`` reads the remote results of the head commit; the default
    reads once and never sleeps. Pass :func:`gvidanto.ciwait.wait` to wait.
    ``scope`` says which workflows can report for that commit; without it
    every active workflow may.

    The tip of the target branch is read as a fact of its own. When the head
    or the tip is already not the reviewed one, nothing is waited for. After
    a wait every other fact is read again: what was true before it is no
    ground for a decision after it.
    """
    outcome: ciwait.Results | None = None
    while True:
        observed = _observe_once(github, expected, results=results, scope=scope, known=outcome)
        if outcome is not None or observed.results is None or observed.results.polls <= 1:
            return observed
        outcome = observed.results


def _observe_once(
    github: GitHub, expected: Expected, *, results: Callable[..., ciwait.Results],
    scope: Callable[[Automation, PullRequest], Scope] | None, known: ciwait.Results | None,
) -> Observed:
    """One read of every fact; ``known`` is the outcome of a wait that just ended, which is not repeated."""
    errors: list[str] = []
    found: dict[str, Any] = {}
    named: list[float] = []

    def read(name: str, call: Callable[[], Any]) -> Any:
        try:
            found[name] = call()
        except GitHubError as exc:
            errors.append(f"{name}: {exc.message}")
            found[name] = None
            wait_for = ciwait.asked_wait(exc)
            if wait_for is not None and wait_for > 0:
                named.append(wait_for)
        return found[name]

    pull = read("pull", lambda: github.get_pull(expected.pr_number))
    tip = read("target", lambda: github.branch_sha(expected.target))
    if tip is None and not errors:
        errors.append("target: the target branch was not found")
    rules = read("rules", lambda: github.branch_rules(expected.target))
    automation = read("automation", github.automation)
    read("repo", github.repo_facts)
    reviews = read("reviews", lambda: tuple(github.list_reviews(expected.pr_number)))
    outcome = known
    if pull is not None and known is None:
        workflows: Any = True
        if automation is not None:
            workflows = scope(automation, pull) if scope is not None else bool(automation.workflows)
        review = expected.review
        moved = review is not None and (review.head != pull.head_sha or (tip is not None and review.base != tip))
        outcome = (ciwait.read_once if moved else results)(
            github,
            pull.head_sha,
            required=rules.required_checks if rules is not None else (),
            workflows=workflows,
        )
    return Observed(
        pull=pull,
        rules=rules,
        results=outcome,
        reviews=reviews,
        automation=automation,
        repo=found["repo"],
        tip=tip,
        errors=tuple(errors),
        retry_after=max(named) if named else None,
    )


def check(
    github: GitHub,
    expected: Expected,
    *,
    results: Callable[..., ciwait.Results] = ciwait.read_once,
    scope: Callable[[Automation, PullRequest], Scope] | None = None,
) -> tuple[Decision, Observed]:
    """Read fresh facts and decide."""
    observed = observe(github, expected, results=results, scope=scope)
    return decide(expected, observed), observed


def record(decision: Decision, observed: Observed) -> dict[str, Any]:
    """The decision and the facts behind it as plain data for the journal."""
    return {
        "decision": decision.to_dict(),
        # The title and the body are text somebody wrote; the record keeps facts.
        "pull": {key: value for key, value in observed.pull.to_dict().items() if key not in ("title", "body")}
        if observed.pull is not None
        else None,
        "tip": observed.tip,
        "rules": observed.rules.to_dict() if observed.rules is not None else None,
        "results": observed.results.to_dict() if observed.results is not None else None,
        "reviews": [asdict(review) for review in observed.reviews] if observed.reviews is not None else None,
        "automation": observed.automation.to_dict() if observed.automation is not None else None,
        # GitHub Pages is a sign of a deployment that is read with the repository, not with the lists.
        "pages": observed.repo.pages if observed.repo is not None else None,
        "errors": list(observed.errors),
    }
