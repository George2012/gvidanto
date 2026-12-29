"""Error types of the control module.

Every error carries a stable machine code so that callers and tests never
have to parse a message.
"""

from __future__ import annotations


class GvidantoError(Exception):
    """Base class for all expected failures."""

    code = "ERROR"

    def __init__(self, message: str, *, detail: object | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"code": self.code, "message": self.message}
        if self.detail is not None:
            data["detail"] = self.detail
        return data


class UsageError(GvidantoError):
    """The command line or an argument is wrong."""

    code = "USAGE"


class ValidationError(GvidantoError):
    """A document does not match its schema.

    ``problems`` lists every problem that was found, so that the author of
    the document can fix all of them in one pass.
    """

    code = "INVALID"

    def __init__(self, message: str, *, problems: list[str] | None = None, detail: object | None = None) -> None:
        super().__init__(message, detail=detail)
        self.problems = list(problems) if problems else []

    def to_dict(self) -> dict[str, object]:
        data = super().to_dict()
        if self.problems:
            data["problems"] = list(self.problems)
        return data


class ProjectError(GvidantoError):
    """The target project cannot be used as given."""

    code = "PROJECT"


class ToolMissing(GvidantoError):
    """A required external program is not installed or not on PATH."""

    code = "TOOL_MISSING"


class ToolTimeout(GvidantoError):
    """An external program did not finish in time."""

    code = "TOOL_TIMEOUT"


class NetworkOff(ToolMissing):
    """A program that would reach a network was not started: the network guard is on (P4-AC7)."""

    code = "NETWORK_OFF"


class GitError(GvidantoError):
    """A Git command failed."""

    code = "GIT"


class ReadOnlyViolation(GvidantoError):
    """A read-only component was asked to change something."""

    code = "READ_ONLY"


class StateError(GvidantoError):
    """The stored run does not allow the requested step."""

    code = "STATE"


class RunConflict(StateError):
    """A new request does not match the run the project already has; ``problems`` names every difference."""

    code = "RUN_CONFLICT"

    def __init__(self, message: str, *, problems: list[str]) -> None:
        super().__init__(message)
        self.problems = list(problems)

    def to_dict(self) -> dict[str, object]:
        data = super().to_dict()
        data["problems"] = list(self.problems)
        return data


class StaleRevision(StateError):
    """A result was computed for an older revision of the state."""

    code = "STALE_REVISION"


class ActionMismatch(StateError):
    """A result answers an action that is not the pending one."""

    code = "ACTION_MISMATCH"


class NoActiveRun(StateError):
    """There is no active run for this project and target branch."""

    code = "NO_ACTIVE_RUN"


class StateBehind(ValidationError):
    """The stored state is older than the journal of its run: an earlier copy was put back."""

    code = "STATE_BEHIND"


class StoreConflict(StateError):
    """Another writer changed the stored state first."""

    code = "STORE_CONFLICT"


class RunUnlisted(StoreConflict):
    """The list of runs names no active run, but the records of one that is not closed are there."""

    code = "RUN_UNLISTED"


class RunClosed(StoreConflict):
    """The run was closed since it was read: nothing more is stored for its next step."""

    code = "RUN_CLOSED"


class WorkStopped(StoreConflict):
    """The run moved while the module worked on it: the work ends, and the run is read again."""


class WorkHalted(Exception):
    """The work of the module cannot go on while a program runs for it; ``error`` says why.

    The run moved (:class:`WorkStopped`), another manager holds it
    (:class:`LeaseHeld`), or the lease ended because the store refused every
    save (the error of the store). It carries that past whatever started the
    program: it is no :class:`GvidantoError` on purpose, so nobody on the way
    records it as a result of the program. The engine raises ``error`` in its
    place.
    """

    def __init__(self, error: BaseException) -> None:
        super().__init__(str(error))
        self.error = error


class LeaseHeld(StateError):
    """Another manager holds the lock of the run and it has not expired."""

    code = "LEASE_HELD"


class NotContinued(StateError):
    """A wake-up found no run it may continue: it did nothing (P4-AC4)."""

    code = "NOT_CONTINUED"


class StateTracked(StateError):
    """The run directory of the checkout is tracked by Git: its files come from a commit, and none is read."""

    code = "STATE_TRACKED"


class SourceMissing(GvidantoError):
    """A document the user referred to cannot be read."""

    code = "SOURCE_MISSING"


class ApprovalNeeded(ValidationError):
    """A change takes effect only with the owner's approval of exactly this change; ``problems`` lists what it does."""

    code = "APPROVAL_NEEDED"


class NotPermitted(GvidantoError):
    """The owner has not permitted this operation for this project."""

    code = "NOT_PERMITTED"


class Unsupported(GvidantoError):
    """This version or this environment cannot do what was asked."""

    code = "UNSUPPORTED"


class GitHubError(GvidantoError):
    """GitHub answered with an error, or could not be reached."""

    code = "GITHUB"

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        path: str | None = None,
        detail: object | None = None,
    ) -> None:
        super().__init__(message, detail=detail)
        self.status = status
        self.path = path

    def to_dict(self) -> dict[str, object]:
        data = super().to_dict()
        data["status"] = self.status
        data["path"] = self.path
        return data


class NotFound(GitHubError):
    """HTTP 404. May also hide a resource the caller is not allowed to see."""

    code = "GITHUB_NOT_FOUND"


class Unauthorized(GitHubError):
    """HTTP 401: no valid credentials."""

    code = "GITHUB_UNAUTHORIZED"


class Forbidden(GitHubError):
    """HTTP 403 that is not a rate limit: the right is missing."""

    code = "GITHUB_FORBIDDEN"


class RateLimited(GitHubError):
    """A primary or secondary rate limit. ``retry_after`` is in seconds."""

    code = "GITHUB_RATE_LIMITED"

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        path: str | None = None,
        retry_after: int | None = None,
        reset_at: int | None = None,
    ) -> None:
        super().__init__(message, status=status, path=path)
        self.retry_after = retry_after
        self.reset_at = reset_at

    def to_dict(self) -> dict[str, object]:
        data = super().to_dict()
        data["retry_after"] = self.retry_after
        data["reset_at"] = self.reset_at
        return data


class Conflict(GitHubError):
    """HTTP 409."""

    code = "GITHUB_CONFLICT"


class NotMergeable(GitHubError):
    """HTTP 405 on a merge: GitHub does not merge the pull request as it is now."""

    code = "GITHUB_NOT_MERGEABLE"


class Unprocessable(GitHubError):
    """HTTP 422."""

    code = "GITHUB_UNPROCESSABLE"


class ServerError(GitHubError):
    """HTTP 5xx."""

    code = "GITHUB_SERVER_ERROR"


class TransportError(GitHubError):
    """No HTTP response at all: network failure, missing tool or timeout."""

    code = "GITHUB_TRANSPORT"


class MalformedResponse(GitHubError):
    """The response is not JSON or does not have the expected structure."""

    code = "GITHUB_MALFORMED"
