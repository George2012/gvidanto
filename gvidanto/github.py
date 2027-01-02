"""What the phase cycle needs from GitHub.

The engine and the merge gate talk to this interface only, so that the same
cycle runs against the offline simulator (``gvidanto/sim.py``) and against
the REST adapter (``gvidanto/ghrest.py``). Every value here is a typed fact
that one of the two implementations observed at the time of the call. Free
text that people or programs wrote on GitHub (a title, a body, a comment) is
carried as text and is never read as a decision.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Protocol, runtime_checkable

#: Values of ``CheckRun.status`` that mean "not finished yet".
CHECK_RUN_OPEN = ("queued", "in_progress", "waiting", "requested", "pending")
#: Values of ``CheckRun.conclusion`` that GitHub itself accepts for a required check.
CHECK_RUN_GOOD = ("success", "neutral", "skipped")
#: Values of ``CommitStatus.state``.
STATUS_STATES = ("error", "failure", "pending", "success")
#: Values of ``Review.state``.
REVIEW_STATES = ("APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED", "PENDING")
#: The ways GitHub merges a pull request, as its REST API names them.
MERGE_METHODS = ("merge", "squash", "rebase")


@dataclass(frozen=True)
class PullRequest:
    """One pull request as observed at the time of the call."""

    number: int
    #: ``open`` or ``closed``, as in the REST API.
    state: str
    draft: bool
    merged: bool
    head_ref: str
    head_sha: str
    base_ref: str
    base_sha: str
    title: str
    body: str
    html_url: str
    #: ``owner/name`` of the repository the head branch lives in; ``None`` when it was deleted.
    head_repo: str | None = None
    base_repo: str | None = None
    #: GitHub's own, lazily computed opinion. ``None`` means "not computed yet", never "yes".
    mergeable: bool | None = None
    #: ``clean``, ``dirty``, ``blocked``, ``behind``, ``unstable``, ``draft``, ``has_hooks`` or ``unknown``.
    mergeable_state: str = "unknown"
    merge_commit_sha: str | None = None
    author: str | None = None
    #: Who merged it, by login; ``None`` when it is not merged or GitHub does not say.
    merged_by: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RepoFacts:
    """The repository itself."""

    full_name: str
    default_branch: str
    private: bool
    archived: bool = False
    #: The rights GitHub reports for the caller. A reported right is not a proven one.
    permissions: dict[str, bool] = field(default_factory=dict)
    #: The merge methods the repository allows. GitHub reports them only to some callers:
    #: a method that was not reported is not allowed.
    allow_merge_commit: bool = False
    allow_squash_merge: bool = False
    allow_rebase_merge: bool = False
    #: Whether GitHub reported the merge settings at all. It leaves them out for callers
    #: who may not change the settings; then nothing is known about them (D-056).
    merge_settings_readable: bool = True
    #: GitHub Pages is enabled: a push or a merge may publish a site, whatever the lists of
    #: environments and deployments say or hide (D-092).
    pages: bool = False

    def allowed_merge_methods(self) -> tuple[str, ...]:
        """The methods of :data:`MERGE_METHODS` the repository allows, in that order."""
        allowed = {"merge": self.allow_merge_commit, "squash": self.allow_squash_merge, "rebase": self.allow_rebase_merge}
        return tuple(method for method in MERGE_METHODS if allowed[method])

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CheckRun:
    """One check run of one commit."""

    id: int
    name: str
    head_sha: str
    status: str
    conclusion: str | None
    #: The GitHub App that reported it. A required check may name the app it accepts.
    app_id: int | None = None
    app_slug: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    #: The check suite it belongs to. A run of a workflow has a suite of its own.
    suite_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class WorkflowRun:
    """One run of one workflow of GitHub Actions for one commit, in its newest attempt."""

    id: int
    workflow_id: int
    #: Where the workflow is defined, without the ref GitHub may add to it.
    path: str
    event: str
    status: str
    conclusion: str | None = None
    attempt: int = 1
    name: str = ""
    suite_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Job:
    """One job of one attempt of a workflow run. Its ``id`` is the id of its check run."""

    id: int
    run_id: int
    name: str
    attempt: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CommitStatus:
    """The latest commit status of one context."""

    context: str
    state: str
    created_at: str | None = None
    creator: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RequiredCheck:
    """A result GitHub demands before a merge. ``app_id`` is ``None`` when any source counts."""

    context: str
    app_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BranchRules:
    """What GitHub demands before a merge into one branch, as far as it could be read.

    ``unreadable`` names every source of rules that did not answer (classic
    protection needs a right the caller may not have). ``unknown`` names
    rule types this module does not understand. Either one means that a
    mandatory condition may exist that nobody verified. ``unavailable``
    names every source GitHub does not offer for this private repository on
    its owner's plan (D-089): GitHub enforces no rule from such a source, so
    it does not make the rules incomplete; it is kept to be shown.
    """

    branch: str
    required_checks: tuple[RequiredCheck, ...] = ()
    #: The branch must be up to date with its base before a merge.
    strict: bool = False
    required_approvals: int = 0
    code_owner_review: bool = False
    last_push_approval: bool = False
    conversation_resolution: bool = False
    merge_queue: bool = False
    required_deployments: tuple[str, ...] = ()
    required_signatures: bool = False
    linear_history: bool = False
    #: The merge methods the rules of the branch allow, or ``None`` when no rule names any.
    merge_methods: tuple[str, ...] | None = None
    #: A rule restricts who may update the branch at all.
    restricted_updates: bool = False
    unknown: tuple[str, ...] = ()
    unreadable: tuple[str, ...] = ()
    unavailable: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        """Every source answered and every rule was understood."""
        return not self.unknown and not self.unreadable

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Review:
    """One submitted review of a pull request."""

    id: int
    state: str
    user: str | None = None
    commit_id: str | None = None
    submitted_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Comment:
    """One comment in the conversation of a pull request."""

    id: int
    body: str
    user: str | None = None
    created_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Comparison:
    """How ``head`` relates to ``base``."""

    #: ``ahead``, ``behind``, ``diverged`` or ``identical``.
    status: str
    ahead_by: int
    behind_by: int
    merge_base_sha: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Automation:
    """Signs that a push or a merge starts something outside the repository.

    These are signs, not proof: a workflow file says what may run, and a
    past deployment says that something deployed before.
    """

    #: Names of the workflows that are active.
    workflows: tuple[str, ...] = ()
    #: Environments that exist in the repository settings.
    environments: tuple[str, ...] = ()
    #: At least one deployment was recorded.
    deployments: bool = False
    #: Which of ``environments`` and ``deployments`` GitHub refused to show (HTTP 403). What cannot
    #: be read may exist: it is treated as a sign, never as an absence (D-092).
    unreadable: tuple[str, ...] = ()
    #: Where each of ``workflows`` is defined, in the same order; empty when that is not known.
    workflow_paths: tuple[str, ...] = ()
    #: Where the workflows are defined that somebody or GitHub switched off: their files start nothing.
    disabled_paths: tuple[str, ...] = ()
    #: Whether GitHub Actions is switched on for the repository; ``None`` when GitHub does not say.
    actions_enabled: bool | None = None

    @property
    def may_deploy(self) -> bool:
        """Whether a push or a merge may start a deployment, as far as these lists can tell.

        :attr:`RepoFacts.pages` is one more sign, read with the repository itself.
        """
        return bool(self.deployments or self.environments or self.unreadable)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MergeResult:
    """GitHub's answer to a merge: the commit the target branch now has."""

    #: The merge commit, the squashed commit or the last rebased commit.
    sha: str
    merged: bool
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@runtime_checkable
class GitHub(Protocol):
    """The operations of one repository that the phase cycle uses.

    A read raises :class:`gvidanto.errors.GitHubError` (or a subclass) when
    GitHub did not give a complete answer. A caller must treat that as
    "unknown", never as "nothing there".
    """

    # -- facts ---------------------------------------------------------------

    def repo_facts(self) -> RepoFacts:
        """The repository: name, default branch, visibility."""
        ...

    def branch_sha(self, branch: str) -> str | None:
        """The commit a branch points at, or ``None`` when the branch does not exist."""
        ...

    def compare(self, base: str, head: str) -> Comparison:
        """How the commit or branch ``head`` relates to ``base``."""
        ...

    def branch_rules(self, branch: str) -> BranchRules:
        """What GitHub demands before a merge into ``branch``."""
        ...

    def automation(self) -> Automation:
        """Workflows, environments and deployments of the repository."""
        ...

    # -- pull requests -------------------------------------------------------

    def find_pull(self, head_ref: str, base_ref: str, *, closed: bool = False) -> PullRequest | None:
        """The open pull request from ``head_ref`` into ``base_ref``, if any.

        With ``closed`` a closed one counts too: the open one first, else the
        newest closed one.
        """
        ...

    def create_pull(self, head_ref: str, base_ref: str, title: str, body: str) -> PullRequest:
        """Open a ready pull request; a second one for the same branch is an error."""
        ...

    def update_pull(self, number: int, *, title: str | None = None, body: str | None = None) -> PullRequest:
        """Change the title or the body; ``None`` keeps a field."""
        ...

    def get_pull(self, number: int) -> PullRequest:
        """The pull request with fresh head and base commits."""
        ...

    def list_reviews(self, number: int) -> list[Review]:
        """Every submitted review, oldest first."""
        ...

    def list_comments(self, number: int) -> list[Comment]:
        """The conversation of the pull request, oldest first."""
        ...

    def create_comment(self, number: int, body: str) -> Comment:
        """Add one comment to the conversation."""
        ...

    def merge_pull(self, number: int, *, sha: str, method: str) -> MergeResult:
        """Merge the pull request, but only while its head is exactly ``sha``.

        ``method`` is one of :data:`MERGE_METHODS`. GitHub refuses with 405
        when the pull request cannot be merged and with 409 when its head is
        no longer ``sha``; neither is ever retried blindly by the caller.
        """
        ...

    # -- results of a commit -------------------------------------------------

    def list_check_runs(self, sha: str) -> list[CheckRun]:
        """Every check run of exactly this commit, those of earlier attempts too.

        Two runs of one name are two results. Which of them replaces another
        one is decided from proof (:mod:`gvidanto.ciwait`), never here.
        """
        ...

    def list_workflow_runs(self, sha: str) -> list[WorkflowRun]:
        """Every run of a workflow for exactly this commit, each in its newest attempt."""
        ...

    def list_jobs(self, run_id: int) -> list[Job]:
        """The jobs of every attempt of one workflow run."""
        ...

    def list_statuses(self, sha: str) -> list[CommitStatus]:
        """The latest commit status of every context of exactly this commit."""
        ...
