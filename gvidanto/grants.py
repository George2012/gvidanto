"""Whether a right the owner decided covers one concrete action.

A decision is recorded with the project, the repository and the branch it
was made for, and it may carry an end. :func:`permit` compares all of that
with the action at hand. A decision made for another project, repository or
branch is void here: a right does not travel with a copied file, a fork or a
renamed branch. Nothing in this module reads text from GitHub; the only
source of a right is what the owner answered (``gvidanto/survey.py``).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from gvidanto.clock import parse_time
from gvidanto.state import PERMISSION_KINDS, grant_for

GRANTED = "granted"
UNDECIDED = "undecided"
REFUSED = "refused"
EXPIRED = "expired"
OTHER_PROJECT = "other_project"
OTHER_REPOSITORY = "other_repository"
OTHER_BRANCH = "other_branch"

REASONS = (GRANTED, UNDECIDED, REFUSED, EXPIRED, OTHER_PROJECT, OTHER_REPOSITORY, OTHER_BRANCH)

_TEXT = {
    GRANTED: "the owner allowed it for this project, repository and branch",
    UNDECIDED: "the owner has not decided about it",
    REFUSED: "the owner refused it",
    EXPIRED: "the owner allowed it until a time that has passed",
    OTHER_PROJECT: "the owner allowed it for another project",
    OTHER_REPOSITORY: "the owner allowed it for another repository",
    OTHER_BRANCH: "the owner allowed it for another branch",
}


@dataclass(frozen=True)
class Permit:
    """The answer for one right and one action."""

    kind: str
    ok: bool
    reason: str
    text: str
    expires_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _same_repo(left: Any, right: Any) -> bool:
    # GitHub compares owner and name without regard to case.
    return isinstance(left, str) and isinstance(right, str) and left.lower() == right.lower()


def permit(state: dict[str, Any], kind: str, *, repo: str | None, branch: str, now: str) -> Permit:
    """Whether the latest decision about ``kind`` covers this repository and branch now.

    ``repo`` is the repository the action would really touch, as observed,
    not as remembered. ``None`` stands for a run without a remote
    repository, and matches only a decision that was made for none.
    """
    if kind not in PERMISSION_KINDS:
        raise ValueError(f"unknown right: {kind!r}")

    def answer(reason: str, expires: str | None = None) -> Permit:
        return Permit(kind=kind, ok=reason == GRANTED, reason=reason, text=f"{kind}: {_TEXT[reason]}", expires_at=expires)

    grant = grant_for(state, kind)
    if grant is None:
        return answer(UNDECIDED)
    if grant["decision"] != "granted":
        return answer(REFUSED)
    scope = grant["scope"]
    if scope["project_id"] != state["project_id"]:
        return answer(OTHER_PROJECT)
    if not (scope["repo"] is None and repo is None) and not _same_repo(scope["repo"], repo):
        return answer(OTHER_REPOSITORY)
    if scope["branch"] != branch:
        return answer(OTHER_BRANCH)
    expires = grant["expires_at"]
    if expires is not None:
        try:
            # Compared as moments: two spellings of a time do not sort as text.
            alive = parse_time(now) < parse_time(expires)
        except (TypeError, ValueError):
            alive = False
        if not alive:
            return answer(EXPIRED, expires)
    return answer(GRANTED, expires)


def permits(state: dict[str, Any], *, repo: str | None, branch: str, now: str) -> dict[str, Permit]:
    """The answer for every right this version knows."""
    return {kind: permit(state, kind, repo=repo, branch=branch, now=now) for kind in PERMISSION_KINDS}
