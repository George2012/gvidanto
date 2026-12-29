"""GitHub REST access through ``gh api``.

One adapter serves local and cloud sessions. Every request names its HTTP
method, host and repository explicitly, pagination is an explicit loop, and
the HTTP status and the JSON structure are checked. Nothing here uses
GraphQL, ``gh pr`` or ``gh issue``.

This module holds the read side. :class:`GitHubReader` refuses any method
other than ``GET``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence
from urllib.parse import quote, unquote, urlencode, urlsplit

from gvidanto import proc
from gvidanto.errors import (
    Conflict,
    Forbidden,
    GitHubError,
    MalformedResponse,
    NotFound,
    NotMergeable,
    RateLimited,
    ReadOnlyViolation,
    ServerError,
    ToolMissing,
    ToolTimeout,
    TransportError,
    Unauthorized,
    Unprocessable,
    UsageError,
)

DEFAULT_HOST = "github.com"
API_VERSION = "2022-11-28"
PER_PAGE = 100
MAX_PAGES = 20

_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")
_HOST = re.compile(r"^[A-Za-z0-9.-]+(:[0-9]+)?$")
_STATUS_LINE = re.compile(r"^HTTP/\S+\s+(\d{3})\b")
#: Characters that never belong in a REST path: control characters, spaces
#: and the ones that start a query, a fragment or a ``gh`` placeholder.
_UNSAFE_PATH = re.compile(r"[\x00-\x20\x7f?#{}\\]")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
#: GitHub accepts SSH on port 443 under this name; it is not an API host.
SSH_OVER_HTTPS_HOST = "ssh.github.com"

_SCP_LIKE = re.compile(r"^(?:[^@/\s]+@)?([^:/\s]+):(?!//)(.+)$")


def _checked_path(path: str) -> str:
    """A REST path that ``gh api`` sends as written, or a :class:`UsageError`.

    ``gh api`` gives some spellings a meaning of their own: ``graphql``
    selects another API, an absolute URL selects another host, and
    ``{owner}`` / ``{repo}`` are filled in from the current directory. A
    query string belongs in ``query``. ``.`` and ``..`` segments are
    resolved by the server and would point somewhere else.
    """
    target = str(path).lstrip("/")
    if not target or target.startswith("-") or "://" in target or _UNSAFE_PATH.search(target):
        raise UsageError(f"invalid REST path: {path!r}")
    # No path ends in a slash: a proxy in front of GitHub may refuse it (D-092), and an empty
    # segment anywhere is refused with it.
    segments = target.split("/")
    if any(unquote(segment) in ("", ".", "..") for segment in segments):
        raise UsageError(f"invalid REST path: {path!r}")
    if segments[0].lower() == "graphql":
        raise UsageError("GraphQL is not used: only REST paths are accepted")
    return target


def is_scp_like(value: str) -> bool:
    """Whether a remote is written as ``[user@]host:path`` (SSH short form)."""
    if value.startswith(("/", ".", "~")) or "\\" in value:
        return False
    match = _SCP_LIKE.match(value)
    # A single letter before the colon is a Windows drive, not a host.
    return bool(match and "/" in match.group(2) and len(match.group(1)) > 1)


def is_ssh_remote(url: str) -> bool:
    """Whether a remote URL is reached over SSH, where the host may be an alias."""
    value = (url or "").strip()
    return value.lower().startswith("ssh://") or ("://" not in value and is_scp_like(value))


def redact_url(url: str) -> str:
    """Remove credentials from a URL so that it can be shown or stored."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<unparseable url>"
    if parts.scheme and parts.netloc and "@" in parts.netloc:
        host = parts.netloc.rsplit("@", 1)[1]
        return parts._replace(netloc=host).geturl()
    return url


@dataclass(frozen=True)
class RepoRef:
    """A repository on a GitHub host."""

    host: str
    owner: str
    name: str

    def __post_init__(self) -> None:
        if not _HOST.match(self.host):
            raise UsageError(f"invalid GitHub host: {self.host!r}")
        for label, value in (("owner", self.owner), ("repository name", self.name)):
            if not _NAME.match(value) or value in (".", ".."):
                raise UsageError(f"invalid {label}: {value!r}")

    @property
    def slug(self) -> str:
        return f"{self.owner}/{self.name}"

    def api(self, *parts: str) -> str:
        """REST path below this repository, each part safely quoted.

        A part may hold several segments (``refs/heads/x``), but never an
        empty, ``.`` or ``..`` segment: the server would resolve those and
        the request would leave the repository this object is bound to.
        """
        segments: list[str] = []
        for part in parts:
            text = str(part)
            if text == "":
                continue
            for segment in text.split("/"):
                if segment in ("", ".", "..") or _CONTROL.search(segment):
                    raise UsageError(f"invalid REST path part: {text!r}")
                segments.append(quote(segment, safe=""))
        base = f"repos/{self.owner}/{self.name}"
        return f"{base}/{'/'.join(segments)}" if segments else base

    @classmethod
    def parse(cls, text: str, default_host: str = DEFAULT_HOST) -> "RepoRef":
        """Parse ``owner/name`` or a Git remote URL (https, ssh, scp-like)."""
        value = (text or "").strip()
        if not value:
            raise UsageError("empty repository reference")
        host = default_host
        path = value
        if "://" in value:
            try:
                parts = urlsplit(value)
                hostname, port = parts.hostname, parts.port
            except ValueError:
                raise UsageError("the repository URL cannot be parsed (bad host or port)") from None
            if parts.scheme.lower() not in ("https", "http", "ssh", "git"):
                raise UsageError(f"unsupported repository URL scheme: {parts.scheme!r}")
            if not hostname:
                raise UsageError(f"repository URL has no host: {redact_url(value)!r}")
            host = hostname
            if port and parts.scheme.lower() not in ("ssh", "git"):
                host = f"{host}:{port}"
            path = parts.path
        else:
            if value.startswith(("/", ".", "~")) or "\\" in value:
                raise UsageError("a local path is not a GitHub repository reference")
            scp = _SCP_LIKE.match(value)
            # A single letter before the colon is a Windows drive, not a host.
            if scp and "/" in scp.group(2) and len(scp.group(1)) > 1:
                host, path = scp.group(1), scp.group(2)
        segments = [seg for seg in path.strip("/").split("/") if seg]
        if len(segments) != 2:
            raise UsageError(f"expected owner/name, got: {redact_url(value)!r}")
        owner, name = segments
        if name.endswith(".git"):
            name = name[: -len(".git")]
        if host.lower() == SSH_OVER_HTTPS_HOST:
            # GitHub's SSH endpoint on port 443; the API lives on the main host.
            host = DEFAULT_HOST
        return cls(host=host, owner=owner, name=name)

    @classmethod
    def from_remote(cls, url: str, default_host: str = DEFAULT_HOST) -> "RepoRef":
        """Parse the URL of a Git remote.

        Unlike :meth:`parse`, a bare ``owner/name`` is refused: as a remote
        that text is a relative local path, and reading it as a repository
        on the default host would point every request at a stranger.
        """
        value = (url or "").strip()
        if "://" not in value and not is_scp_like(value):
            raise UsageError("the remote is a local path, not a repository URL")
        return cls.parse(value, default_host)


def push_target_problem(urls: Sequence[str], host: str | None, slug: str | None) -> str | None:
    """Why pushes to ``urls`` would not reach ``host``/``slug``; ``None`` when every one of them does.

    ``urls`` are the push URLs of a remote after ``insteadOf`` and
    ``pushInsteadOf`` rewriting (``git remote get-url --push --all``): Git
    pushes to every one of them, with the user's credentials (D-053).
    """
    if not urls:
        return "origin has no push URL"
    for url in urls:
        try:
            ref = RepoRef.from_remote(url)
        except UsageError:
            return "origin pushes to an address that is not a GitHub repository"
        if ref.host.lower() != str(host).lower() or ref.slug.lower() != str(slug).lower():
            return f"origin pushes to {ref.host}/{ref.slug}, the run is for {host}/{slug}"
    return None


@dataclass(frozen=True)
class Response:
    """A successful (2xx) REST response."""

    status: int
    headers: Mapping[str, str]
    data: Any


@dataclass(frozen=True)
class Listing:
    """Items collected over pages.

    ``complete`` is ``False`` when the page limit was reached while more
    items may exist. A caller that needs the full list must then treat the
    result as unknown, never as complete.
    """

    items: list[Any] = field(default_factory=list)
    complete: bool = True
    total_count: int | None = None


def _split_response(stdout: str) -> tuple[int, dict[str, str], str] | None:
    """Split ``gh api --include`` output into status, headers and body."""
    text = stdout.lstrip("\ufeff")
    first_line, _, rest = text.partition("\n")
    match = _STATUS_LINE.match(first_line.strip())
    if not match:
        return None
    status = int(match.group(1))
    headers: dict[str, str] = {}
    lines = rest.split("\n")
    index = 0
    while index < len(lines):
        line = lines[index].rstrip("\r")
        index += 1
        if line == "":
            break
        name, sep, value = line.partition(":")
        if sep:
            headers[name.strip().lower()] = value.strip()
    body = "\n".join(lines[index:])
    return status, headers, body


def _int_header(headers: Mapping[str, str], name: str) -> int | None:
    value = headers.get(name)
    if value is None:
        return None
    try:
        return int(value.strip())
    except ValueError:
        return None


def _first_line(text: str, limit: int = 300) -> str:
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line[:limit]
    return ""


class GhTransport:
    """Sends REST requests with ``gh api``.

    ``runner`` has the signature of :func:`gvidanto.proc.run`; tests pass a
    double. Query parameters are URL-encoded here and a JSON body goes to
    standard input, so no caller value is interpreted by ``gh`` as a flag or
    by a shell as code.
    """

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        *,
        runner: proc.Runner = proc.run,
        executable: str = "gh",
        timeout: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> None:
        if not _HOST.match(host):
            raise UsageError(f"invalid GitHub host: {host!r}")
        self.host = host
        self._runner = runner
        self._executable = executable
        self._timeout = timeout
        self._env = env

    def request(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, Any] | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> Response:
        verb = method.upper()
        if verb not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            raise UsageError(f"unsupported HTTP method: {method!r}")
        target = _checked_path(path)
        if query:
            pairs = [(key, str(value)) for key, value in query.items() if value is not None]
            if pairs:
                target = f"{target}?{urlencode(pairs)}"
        argv = [
            self._executable,
            "api",
            "--hostname",
            self.host,
            "--method",
            verb,
            "--include",
            "-H",
            "Accept: application/vnd.github+json",
            "-H",
            f"X-GitHub-Api-Version: {API_VERSION}",
        ]
        payload: str | None = None
        if body is not None:
            if verb == "GET":
                raise UsageError("a GET request cannot carry a body")
            argv += ["--input", "-"]
            payload = json.dumps(body, ensure_ascii=False)
        argv.append(target)
        try:
            done = self._runner(argv, env=self._env, timeout=self._timeout, input=payload)
        except ToolMissing as exc:
            raise TransportError("GitHub CLI (gh) is not installed or not on PATH", path=target) from exc
        except ToolTimeout as exc:
            raise TransportError(f"no answer from GitHub within {self._timeout:g} seconds", path=target) from exc
        return self._interpret(done, target)

    def _interpret(self, done: proc.Completed, path: str) -> Response:
        parsed = _split_response(done.stdout)
        if parsed is None:
            reason = _first_line(done.stderr) or _first_line(done.stdout) or "no HTTP response"
            raise TransportError(f"request did not reach GitHub: {reason}", path=path)
        status, headers, body = parsed
        data: Any = None
        text = body.strip()
        if text:
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                if 200 <= status < 300:
                    raise MalformedResponse("response body is not valid JSON", status=status, path=path) from exc
                data = None
        if 200 <= status < 300:
            return Response(status=status, headers=headers, data=data)
        message = ""
        if isinstance(data, dict) and isinstance(data.get("message"), str):
            message = data["message"]
        message = message or _first_line(done.stderr) or f"HTTP {status}"
        error = _error_for(status, message, headers, path)
        if isinstance(data, dict) and isinstance(data.get("errors"), list):
            # A 422 says what was wrong only in this list ("A pull request already exists ...").
            error.detail = _error_texts(data["errors"])
        raise error


def _error_texts(errors: list[Any], limit: int = 10) -> list[str]:
    """The entries of GitHub's ``errors`` list as short lines of text."""
    texts: list[str] = []
    for item in errors[:limit]:
        if isinstance(item, str):
            texts.append(item[:300])
        elif isinstance(item, dict):
            parts = [item[key][:200] for key in ("resource", "field", "code", "message") if isinstance(item.get(key), str)]
            if parts:
                texts.append(" ".join(parts))
    return texts


#: GitHub's answer (HTTP 403) when the owner's plan offers no branch rules for a private repository (D-089),
#: in lower case with single spaces.
PLAN_UNAVAILABLE = "upgrade to github pro or make this repository public to enable this feature"


def _error_for(status: int, message: str, headers: Mapping[str, str], path: str) -> GitHubError:
    retry_after = _int_header(headers, "retry-after")
    remaining = _int_header(headers, "x-ratelimit-remaining")
    reset_at = _int_header(headers, "x-ratelimit-reset")
    limited = status == 429 or (
        status == 403 and (retry_after is not None or remaining == 0 or "rate limit" in message.lower())
    )
    if limited:
        return RateLimited(message, status=status, path=path, retry_after=retry_after, reset_at=reset_at)
    if status == 401:
        return Unauthorized(message, status=status, path=path)
    if status == 403:
        return Forbidden(message, status=status, path=path)
    if status == 404:
        return NotFound(message, status=status, path=path)
    if status == 405:
        return NotMergeable(message, status=status, path=path)
    if status == 409:
        return Conflict(message, status=status, path=path)
    if status == 422:
        return Unprocessable(message, status=status, path=path)
    if status >= 500:
        return ServerError(message, status=status, path=path)
    return GitHubError(message, status=status, path=path)


def _expect_object(data: Any, path: str, required: Sequence[str] = ()) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise MalformedResponse("expected a JSON object", path=path)
    missing = [key for key in required if key not in data]
    if missing:
        raise MalformedResponse("response is missing fields: " + ", ".join(missing), path=path)
    return data


class GitHubReader:
    """Read-only view of one repository.

    Only ``GET`` is ever sent. The class is what ``doctor`` uses, so that the
    promise "diagnostics change nothing" is kept by construction.
    """

    def __init__(self, repo: RepoRef, transport: GhTransport) -> None:
        if transport.host != repo.host:
            raise UsageError(f"transport host {transport.host!r} does not match repository host {repo.host!r}")
        self.repo = repo
        self._transport = transport

    def _get(self, path: str, query: Mapping[str, Any] | None = None) -> Response:
        return self._transport.request("GET", path, query=query)

    def request(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, Any] | None = None,
        body: Mapping[str, Any] | None = None,
    ) -> Response:
        """Guard for accidental use as a general client: ``GET`` without a body only."""
        if method.upper() != "GET" or body is not None:
            raise ReadOnlyViolation(f"the reader refuses {method.upper()} {path}")
        return self._get(path, query)

    def paginate(
        self,
        path: str,
        query: Mapping[str, Any] | None = None,
        *,
        items_key: str | None = None,
        per_page: int = PER_PAGE,
        max_pages: int = MAX_PAGES,
    ) -> Listing:
        """Collect a list endpoint page by page.

        ``items_key`` names the array inside an object response, as used by
        endpoints such as check runs (``check_runs``).
        """
        items: list[Any] = []
        total: int | None = None
        page = 1
        while True:
            params = dict(query or {})
            params["per_page"] = per_page
            params["page"] = page
            data = self._get(path, params).data
            if items_key is None:
                batch = data
            else:
                obj = _expect_object(data, path, (items_key,))
                batch = obj[items_key]
                count = obj.get("total_count")
                if isinstance(count, int) and not isinstance(count, bool):
                    total = count
            if not isinstance(batch, list):
                raise MalformedResponse("expected a JSON array", path=path)
            items.extend(batch)
            if len(batch) < per_page:
                return Listing(items=items, complete=True, total_count=total)
            if page >= max_pages:
                return Listing(items=items, complete=False, total_count=total)
            page += 1

    # -- account -----------------------------------------------------------

    def get_user(self) -> dict[str, Any]:
        """The authenticated account. May be unavailable in a cloud session."""
        return _expect_object(self._get("user").data, "user", ("login",))

    # -- repository --------------------------------------------------------

    def get_repo(self) -> dict[str, Any]:
        path = self.repo.api()
        return _expect_object(self._get(path).data, path, ("full_name", "default_branch"))

    def get_branch(self, branch: str) -> dict[str, Any]:
        path = self.repo.api("branches", branch)
        data = _expect_object(self._get(path).data, path, ("name", "commit"))
        commit = data["commit"]
        if not isinstance(commit, dict) or not isinstance(commit.get("sha"), str):
            raise MalformedResponse("branch has no commit SHA", path=path)
        return data

    def get_branch_protection(self, branch: str) -> dict[str, Any]:
        """Classic branch protection. Raises :class:`NotFound` when absent."""
        path = self.repo.api("branches", branch, "protection")
        return _expect_object(self._get(path).data, path)

    def list_branch_rules(self, branch: str) -> Listing:
        """Active ruleset rules that apply to ``branch``."""
        return self.paginate(self.repo.api("rules", "branches", branch))

    def list_matching_refs(self, prefix: str) -> Listing:
        """Refs whose name starts with ``prefix`` (for example ``heads/x/``).

        The request never ends in a slash: a proxy in front of GitHub may
        refuse such a path (HTTP 400). GitHub is asked for the prefix without
        it, and the names that do not start with the whole prefix are dropped
        here.
        """
        listing = self.paginate(self.repo.api("git", "matching-refs", prefix.rstrip("/")))
        if not prefix.endswith("/"):
            return listing
        whole = "refs/" + prefix
        kept = [item for item in listing.items if isinstance(item, dict) and str(item.get("ref", "")).startswith(whole)]
        return replace(listing, items=kept)

    # -- pull requests -----------------------------------------------------

    def list_pulls(self, *, state: str = "open", base: str | None = None, head: str | None = None) -> Listing:
        if state not in ("open", "closed", "all"):
            raise UsageError(f"invalid pull request state: {state!r}")
        return self.paginate(self.repo.api("pulls"), {"state": state, "base": base, "head": head})

    def get_pull(self, number: int) -> dict[str, Any]:
        if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
            raise UsageError(f"invalid pull request number: {number!r}")
        path = self.repo.api("pulls", str(number))
        return _expect_object(self._get(path).data, path, ("number", "state", "head", "base"))

    # -- checks ------------------------------------------------------------

    def list_check_runs(self, ref: str) -> Listing:
        return self.paginate(self.repo.api("commits", ref, "check-runs"), items_key="check_runs")

    def list_all_check_runs(self, ref: str) -> Listing:
        """Every check run of a commit. Without the filter GitHub leaves out what it thinks was replaced."""
        return self.paginate(self.repo.api("commits", ref, "check-runs"), {"filter": "all"}, items_key="check_runs")

    def list_workflow_runs(self, sha: str) -> Listing:
        return self.paginate(self.repo.api("actions", "runs"), {"head_sha": sha}, items_key="workflow_runs")

    def list_run_jobs(self, run_id: int) -> Listing:
        """The jobs of every attempt of a workflow run."""
        return self.paginate(self.repo.api("actions", "runs", str(run_id), "jobs"), {"filter": "all"}, items_key="jobs")

    def get_combined_status(self, ref: str) -> dict[str, Any]:
        path = self.repo.api("commits", ref, "status")
        return _expect_object(self._get(path).data, path, ("state", "statuses"))

    # -- automation and deployment signals ---------------------------------

    def list_workflows(self) -> Listing:
        return self.paginate(self.repo.api("actions", "workflows"), items_key="workflows")

    def get_actions_permissions(self) -> dict[str, Any]:
        """Whether GitHub Actions is switched on. Only callers who may change the settings can read it."""
        path = self.repo.api("actions", "permissions")
        return _expect_object(self._get(path).data, path, ("enabled",))

    def list_deployments(self, *, limit: int = 1) -> Listing:
        return self.paginate(self.repo.api("deployments"), per_page=limit, max_pages=1)

    def list_environments(self) -> Listing:
        return self.paginate(self.repo.api("environments"), items_key="environments")
