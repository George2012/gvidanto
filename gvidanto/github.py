"""What the phase cycle needs from GitHub.

The engine talks to this interface only, so that the same cycle runs against
the offline simulator (``gvidanto/sim.py``) and, later, against the REST
adapter. The interface holds pull requests and nothing else in this version.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Protocol, runtime_checkable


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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@runtime_checkable
class GitHub(Protocol):
    """Pull-request operations of one repository."""

    def find_pull(self, head_ref: str, base_ref: str) -> PullRequest | None:
        """The open pull request from ``head_ref`` into ``base_ref``, if any."""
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
