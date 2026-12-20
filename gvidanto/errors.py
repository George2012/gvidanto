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
    """A document does not match its schema."""

    code = "INVALID"


class ProjectError(GvidantoError):
    """The target project cannot be used as given."""

    code = "PROJECT"


class ToolMissing(GvidantoError):
    """A required external program is not installed or not on PATH."""

    code = "TOOL_MISSING"


class ToolTimeout(GvidantoError):
    """An external program did not finish in time."""

    code = "TOOL_TIMEOUT"


class GitError(GvidantoError):
    """A Git command failed."""

    code = "GIT"


class ReadOnlyViolation(GvidantoError):
    """A read-only component was asked to change something."""

    code = "READ_ONLY"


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
