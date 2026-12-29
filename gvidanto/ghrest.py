"""The GitHub interface over REST with ``gh api``.

Reads go through :class:`gvidanto.ghapi.GitHubReader`, which sends ``GET``
only. Writes are built in exactly one place, :meth:`RestGitHub._write`,
which accepts a fixed list of request shapes and nothing else. A response
is turned into a typed fact only when it has the expected structure;
anything else is :class:`MalformedResponse`, so that an odd answer is never
read as "nothing there".
"""

from __future__ import annotations

import re
from typing import Any, Mapping

from gvidanto.errors import Conflict, Forbidden, GitHubError, MalformedResponse, NotFound, Unprocessable, UsageError
from gvidanto.ghapi import PLAN_UNAVAILABLE, GhTransport, GitHubReader, Listing, RepoRef, Response
from gvidanto.github import (
    MERGE_METHODS,
    REVIEW_STATES,
    STATUS_STATES,
    Automation,
    BranchRules,
    CheckRun,
    Comment,
    CommitStatus,
    Comparison,
    Job,
    MergeResult,
    PullRequest,
    RepoFacts,
    RequiredCheck,
    Review,
    WorkflowRun,
)
from gvidanto.gitio import is_branch_name

_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
#: Longest text this module sends as a title or a body. GitHub's own limit for a body is 65536 characters.
MAX_TITLE = 256
MAX_BODY = 60000

#: Ruleset rule types that say nothing about a merge into an existing branch.
_RULES_IGNORED = frozenset({"non_fast_forward", "deletion", "creation"})
#: Message GitHub gives for a branch without classic protection.
_NOT_PROTECTED = "branch not protected"


def plan_unavailable(error: GitHubError) -> bool:
    """Whether a refusal says that the plan offers the feature for no private repository (D-089)."""
    return isinstance(error, Forbidden) and PLAN_UNAVAILABLE in " ".join(error.message.lower().split())


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _whole(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _login(value: Any) -> str | None:
    return _text(value.get("login")) if isinstance(value, dict) else None


def _require(condition: bool, what: str, path: str) -> None:
    if not condition:
        raise MalformedResponse(f"unexpected response: {what}", path=path)


def _full(listing: Listing, path: str) -> list[Any]:
    """The items of a listing that is known to be complete."""
    if not listing.complete:
        raise MalformedResponse("the list is longer than this module reads, so it is not known in full", path=path)
    # An entry that came up between two pages moves the others: one is then read twice and another one never.
    numbers = [item["id"] for item in listing.items if isinstance(item, dict) and _whole(item.get("id")) is not None]
    distinct = len(listing.items) - (len(numbers) - len(set(numbers)))
    if distinct < len(listing.items):
        raise MalformedResponse("the list changed while its pages were read", path=path)
    if listing.total_count is not None and listing.total_count > distinct:
        raise MalformedResponse("the list is shorter than the total GitHub reports", path=path)
    return listing.items


def _number(number: Any) -> int:
    if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        raise UsageError(f"not a pull request number: {number!r}")
    return number


def _sha(value: Any) -> str:
    if not isinstance(value, str) or not _SHA.match(value):
        raise UsageError("a full commit SHA is required")
    return value


def _mentions(error: GitHubError, phrase: str) -> bool:
    """Whether GitHub's message or its error list says ``phrase``."""
    texts = [error.message]
    if isinstance(error.detail, list):
        texts += [item for item in error.detail if isinstance(item, str)]
    return any(phrase in text.lower() for text in texts)


class RestGitHub:
    """An implementation of :class:`gvidanto.github.GitHub` for one repository."""

    def __init__(self, repo: RepoRef, transport: GhTransport) -> None:
        self.repo = repo
        self._reader = GitHubReader(repo, transport)
        self._transport = transport

    # -- the only place a write is built ------------------------------------

    def _write(self, method: str, parts: tuple[str, ...], body: Mapping[str, Any]) -> Response:
        """Send one of the writes this version knows. Any other shape is refused."""
        shape = (method, *(("#" if part.isdigit() else part) for part in parts))
        if shape not in (
            ("POST", "pulls"),
            ("PATCH", "pulls", "#"),
            ("POST", "issues", "#", "comments"),
            ("PUT", "pulls", "#", "merge"),
        ):
            raise UsageError(f"this version does not send {method} {'/'.join(parts)}")
        return self._transport.request(method, self.repo.api(*parts), body=dict(body))

    # -- parsing --------------------------------------------------------------

    def _pull(self, data: Any, path: str) -> PullRequest:
        _require(isinstance(data, dict), "a pull request is not an object", path)
        number = _whole(data.get("number"))
        _require(number is not None and number > 0, "pull request without a number", path)
        state = data.get("state")
        _require(state in ("open", "closed"), "pull request with an unknown state", path)
        sides: dict[str, tuple[str, str, str | None]] = {}
        for side in ("head", "base"):
            value = data.get(side)
            _require(isinstance(value, dict), f"pull request without {side}", path)
            ref, sha = _text(value.get("ref")), _text(value.get("sha"))
            _require(bool(ref) and sha is not None and bool(_SHA.match(sha)), f"{side} without a branch or a commit", path)
            repo = value.get("repo")
            sides[side] = (str(ref), str(sha), _text(repo.get("full_name")) if isinstance(repo, dict) else None)
        _require(
            (sides["base"][2] or "").lower() == self.repo.slug.lower(),
            "the pull request belongs to another repository",
            path,
        )
        merged = data.get("merged")
        if not isinstance(merged, bool):
            merged = data.get("merged_at") is not None
        mergeable = data.get("mergeable")
        return PullRequest(
            number=int(number or 0),
            state=str(state),
            draft=data.get("draft") is True,
            merged=merged,
            head_ref=sides["head"][0],
            head_sha=sides["head"][1],
            base_ref=sides["base"][0],
            base_sha=sides["base"][1],
            title=_text(data.get("title")) or "",
            body=_text(data.get("body")) or "",
            html_url=_text(data.get("html_url")) or "",
            head_repo=sides["head"][2],
            base_repo=sides["base"][2],
            mergeable=mergeable if isinstance(mergeable, bool) else None,
            mergeable_state=_text(data.get("mergeable_state")) or "unknown",
            merge_commit_sha=_text(data.get("merge_commit_sha")),
            author=_login(data.get("user")),
            merged_by=_login(data.get("merged_by")),
        )

    @staticmethod
    def _comment(data: Any, path: str) -> Comment:
        _require(isinstance(data, dict) and _whole(data.get("id")) is not None, "a comment without an id", path)
        return Comment(
            id=int(data["id"]),
            body=_text(data.get("body")) or "",
            user=_login(data.get("user")),
            created_at=_text(data.get("created_at")),
        )

    # -- facts ------------------------------------------------------------------

    def repo_facts(self) -> RepoFacts:
        data = self._reader.get_repo()
        path = self.repo.api()
        _require(isinstance(data.get("private"), bool), "repository without visibility", path)
        permissions = data.get("permissions")
        return RepoFacts(
            full_name=str(data["full_name"]),
            default_branch=str(data["default_branch"]),
            private=data["private"],
            archived=data.get("archived") is True,
            permissions={
                key: value for key, value in (permissions if isinstance(permissions, dict) else {}).items()
                if isinstance(key, str) and isinstance(value, bool)
            },
            # GitHub reports the merge methods only to callers who may change the settings.
            allow_merge_commit=data.get("allow_merge_commit") is True,
            allow_squash_merge=data.get("allow_squash_merge") is True,
            allow_rebase_merge=data.get("allow_rebase_merge") is True,
            merge_settings_readable=any(
                isinstance(data.get(key), bool)
                for key in ("allow_merge_commit", "allow_squash_merge", "allow_rebase_merge")
            ),
            pages=data.get("has_pages") is True,
        )

    def branch_sha(self, branch: str) -> str | None:
        if not is_branch_name(branch):
            raise UsageError(f"not a valid branch name: {branch!r}")
        try:
            data = self._reader.get_branch(branch)
        except NotFound:
            return None
        return str(data["commit"]["sha"])

    def compare(self, base: str, head: str) -> Comparison:
        path = self.repo.api("compare", f"{_sha(base)}...{_sha(head)}")
        data = self._reader.request("GET", path).data
        _require(isinstance(data, dict), "a comparison is not an object", path)
        status, ahead, behind = data.get("status"), _whole(data.get("ahead_by")), _whole(data.get("behind_by"))
        _require(status in ("ahead", "behind", "diverged", "identical"), "comparison with an unknown status", path)
        _require(ahead is not None and behind is not None, "comparison without counts", path)
        merge_base = data.get("merge_base_commit")
        return Comparison(
            status=str(status),
            ahead_by=int(ahead or 0),
            behind_by=int(behind or 0),
            merge_base_sha=_text(merge_base.get("sha")) if isinstance(merge_base, dict) else None,
        )

    def branch_rules(self, branch: str) -> BranchRules:
        if not is_branch_name(branch):
            raise UsageError(f"not a valid branch name: {branch!r}")
        facts: dict[str, Any] = {
            "checks": {},
            "strict": False,
            "approvals": 0,
            "code_owner": False,
            "last_push": False,
            "conversations": False,
            "queue": False,
            "deployments": [],
            "signatures": False,
            "linear": False,
            "methods": None,
            "restricted": False,
            "unknown": [],
            "unreadable": [],
            "unavailable": [],
        }
        path = self.repo.api("rules", "branches", branch)
        try:
            listed = _full(self._reader.list_branch_rules(branch), path)
        except Forbidden as exc:
            if not (plan_unavailable(exc) and self._private()):
                raise
            facts["unavailable"].append("rulesets: not offered for this private repository on its owner's plan")
            listed = []
        for rule in listed:
            self._apply_rule(facts, rule, path)

        try:
            data = self._reader.get_branch(branch)
        except NotFound:
            # A branch that does not exist yet has no classic protection; the
            # rulesets above apply to its name all the same.
            data = {"protected": False}
        if data.get("protected") is True:
            self._apply_classic(facts, branch)
        elif data.get("protected") is not False:
            facts["unreadable"].append("the branch does not say whether it is protected")
        return BranchRules(
            branch=branch,
            required_checks=tuple(RequiredCheck(context, app) for (context, app) in sorted(
                facts["checks"], key=lambda item: (item[0], -1 if item[1] is None else item[1])
            )),
            strict=facts["strict"],
            required_approvals=facts["approvals"],
            code_owner_review=facts["code_owner"],
            last_push_approval=facts["last_push"],
            conversation_resolution=facts["conversations"],
            merge_queue=facts["queue"],
            required_deployments=tuple(sorted(set(facts["deployments"]))),
            required_signatures=facts["signatures"],
            linear_history=facts["linear"],
            merge_methods=facts["methods"],
            restricted_updates=facts["restricted"],
            unknown=tuple(sorted(set(facts["unknown"]))),
            unreadable=tuple(facts["unreadable"]),
            unavailable=tuple(facts["unavailable"]),
        )

    def _private(self) -> bool:
        """Whether the repository is private, as GitHub says now; a plan refusal counts only there (D-089)."""
        try:
            return self.repo_facts().private is True
        except GitHubError:
            return False

    @staticmethod
    def _add_check(facts: dict[str, Any], context: Any, app: Any) -> None:
        if isinstance(context, str) and context:
            app_id = _whole(app)
            facts["checks"][(context, app_id if app_id is not None and app_id > 0 else None)] = True

    def _apply_rule(self, facts: dict[str, Any], rule: Any, path: str) -> None:
        _require(isinstance(rule, dict) and isinstance(rule.get("type"), str), "a rule without a type", path)
        kind = rule["type"]
        raw = rule.get("parameters")
        params: dict[str, Any] = raw if isinstance(raw, dict) else {}
        if kind in _RULES_IGNORED:
            return
        if kind == "pull_request":
            count = _whole(params.get("required_approving_review_count"))
            _require(count is not None and count >= 0, "a pull-request rule without a review count", path)
            facts["approvals"] = max(facts["approvals"], int(count or 0))
            facts["code_owner"] |= params.get("require_code_owner_review") is True
            facts["last_push"] |= params.get("require_last_push_approval") is True
            facts["conversations"] |= params.get("required_review_thread_resolution") is True
            named = params.get("allowed_merge_methods")
            if named is not None:
                _require(isinstance(named, list), "a pull-request rule with odd merge methods", path)
                # Every rule that applies has to allow the method.
                before = facts["methods"] if facts["methods"] is not None else MERGE_METHODS
                facts["methods"] = tuple(method for method in before if method in named)
        elif kind == "required_status_checks":
            checks = params.get("required_status_checks")
            _require(isinstance(checks, list), "a status-check rule without checks", path)
            for item in checks:
                _require(isinstance(item, dict) and isinstance(item.get("context"), str), "a required check without a name", path)
                self._add_check(facts, item["context"], item.get("integration_id"))
            facts["strict"] |= params.get("strict_required_status_checks_policy") is True
        elif kind == "merge_queue":
            facts["queue"] = True
        elif kind == "required_deployments":
            names = params.get("required_deployment_environments")
            _require(isinstance(names, list), "a deployment rule without environments", path)
            facts["deployments"] += [name for name in names if isinstance(name, str)]
        elif kind == "required_signatures":
            facts["signatures"] = True
        elif kind == "required_linear_history":
            facts["linear"] = True
        elif kind == "update":
            facts["restricted"] = True
        else:
            facts["unknown"].append(kind)

    def _apply_classic(self, facts: dict[str, Any], branch: str) -> None:
        """Classic branch protection, which only some callers may read."""
        try:
            data = self._reader.get_branch_protection(branch)
        except NotFound as exc:
            if _NOT_PROTECTED in exc.message.lower():
                return  # protected by rulesets only
            facts["unreadable"].append("classic branch protection: GitHub answered 404, which may hide it")
            return
        except Forbidden as exc:
            if plan_unavailable(exc) and self._private():
                facts["unavailable"].append(
                    "classic branch protection: not offered for this private repository on its owner's plan"
                )
            else:
                facts["unreadable"].append("classic branch protection: the right to read it is missing")
            return

        def enabled(key: str) -> bool:
            value = data.get(key)
            return isinstance(value, dict) and value.get("enabled") is True

        checks = data.get("required_status_checks")
        if isinstance(checks, dict):
            facts["strict"] |= checks.get("strict") is True
            named = checks.get("checks")
            if isinstance(named, list) and named:
                for item in named:
                    if isinstance(item, dict):
                        self._add_check(facts, item.get("context"), item.get("app_id"))
            else:
                for context in checks.get("contexts") if isinstance(checks.get("contexts"), list) else []:
                    self._add_check(facts, context, None)
        reviews = data.get("required_pull_request_reviews")
        if isinstance(reviews, dict):
            count = _whole(reviews.get("required_approving_review_count"))
            facts["approvals"] = max(facts["approvals"], count if count is not None and count > 0 else 0)
            facts["code_owner"] |= reviews.get("require_code_owner_reviews") is True
            facts["last_push"] |= reviews.get("require_last_push_approval") is True
        facts["conversations"] |= enabled("required_conversation_resolution")
        facts["signatures"] |= enabled("required_signatures")
        facts["linear"] |= enabled("required_linear_history")
        facts["restricted"] |= enabled("lock_branch") or isinstance(data.get("restrictions"), dict)

    def automation(self) -> Automation:
        workflows = _full(self._reader.list_workflows(), self.repo.api("actions", "workflows"))
        # Some sessions may not read these two lists: a proxy in front of GitHub refuses the path, or
        # the token of an app has no right to them. A refusal (HTTP 403) is recorded as a fact and
        # read as "may exist"; every other failure is still a failure (D-092).
        unreadable: list[str] = []
        environments: list[Any] = []
        deployments: list[Any] = []
        try:
            environments = _full(self._reader.list_environments(), self.repo.api("environments"))
        except Forbidden:
            unreadable.append("environments")
        try:
            deployments = self._reader.list_deployments(limit=1).items
        except Forbidden:
            unreadable.append("deployments")
        active = sorted(
            (str(item.get("name") or item.get("path") or item.get("id")), _text(item.get("path")) or "")
            for item in workflows
            if isinstance(item, dict) and item.get("state") == "active"
        )
        enabled: Any = None
        try:
            enabled = self._reader.get_actions_permissions()["enabled"]
        except (Forbidden, NotFound):
            pass  # most callers may not read it: then nothing is known, and nothing is concluded
        return Automation(
            actions_enabled=enabled if isinstance(enabled, bool) else None,
            workflows=tuple(name for name, _ in active),
            workflow_paths=tuple(path for _, path in active),
            disabled_paths=tuple(sorted(
                item["path"] for item in workflows
                if isinstance(item, dict) and isinstance(item.get("path"), str)
                and str(item.get("state")).startswith("disabled_")
            )),
            environments=tuple(sorted(
                item["name"] for item in environments if isinstance(item, dict) and isinstance(item.get("name"), str)
            )),
            deployments=bool(deployments),
            unreadable=tuple(unreadable),
        )

    # -- pull requests ----------------------------------------------------------

    def find_pull(self, head_ref: str, base_ref: str, *, closed: bool = False) -> PullRequest | None:
        for what, name in (("head", head_ref), ("base", base_ref)):
            if not is_branch_name(name):
                raise UsageError(f"not a valid {what} branch name: {name!r}")
        path = self.repo.api("pulls")
        listing = self._reader.list_pulls(
            state="all" if closed else "open", base=base_ref, head=f"{self.repo.owner}:{head_ref}"
        )
        numbers: list[int] = []
        shut: list[int] = []
        for item in _full(listing, path):
            # The filter of the API is trusted for nothing: every field is compared again.
            pull = self._pull(item, path)
            same_repo = (pull.head_repo or "").lower() == self.repo.slug.lower()
            if pull.head_ref != head_ref or pull.base_ref != base_ref or not same_repo:
                continue
            if pull.state == "open":
                numbers.append(pull.number)
            elif closed:
                shut.append(pull.number)
        if numbers:
            return self.get_pull(min(numbers))
        return self.get_pull(max(shut)) if shut else None

    def create_pull(self, head_ref: str, base_ref: str, title: str, body: str) -> PullRequest:
        for what, name in (("head", head_ref), ("base", base_ref)):
            if not is_branch_name(name):
                raise UsageError(f"not a valid {what} branch name: {name!r}")
        if not isinstance(title, str) or not isinstance(body, str):
            raise UsageError("the title and the body of a pull request are text")
        self._check_text(title, body)
        if not title.strip():
            raise UsageError("a pull request needs a title")
        path = self.repo.api("pulls")
        try:
            done = self._write(
                "POST", ("pulls",), {"title": title, "head": head_ref, "base": base_ref, "body": body, "draft": False}
            )
        except Unprocessable as exc:
            if _mentions(exc, "already exists"):
                raise Conflict(
                    f"branch {head_ref} already has an open pull request", status=exc.status, path=exc.path
                ) from exc
            raise
        return self._pull(done.data, path)

    def update_pull(self, number: int, *, title: str | None = None, body: str | None = None) -> PullRequest:
        number = _number(number)
        self._check_text(title, body)
        if title is not None and not title.strip():
            raise UsageError("a pull request needs a title")
        changes = {key: value for key, value in (("title", title), ("body", body)) if value is not None}
        if not changes:
            return self.get_pull(number)
        done = self._write("PATCH", ("pulls", str(number)), changes)
        return self._pull(done.data, self.repo.api("pulls", str(number)))

    @staticmethod
    def _check_text(title: str | None, body: str | None) -> None:
        if title is not None and (not isinstance(title, str) or len(title) > MAX_TITLE):
            raise UsageError(f"a title is text of at most {MAX_TITLE} characters")
        if body is not None and (not isinstance(body, str) or len(body) > MAX_BODY):
            raise UsageError(f"a body is text of at most {MAX_BODY} characters")

    def get_pull(self, number: int) -> PullRequest:
        number = _number(number)
        return self._pull(self._reader.get_pull(number), self.repo.api("pulls", str(number)))

    def list_reviews(self, number: int) -> list[Review]:
        path = self.repo.api("pulls", str(_number(number)), "reviews")
        reviews: list[Review] = []
        for item in _full(self._reader.paginate(path), path):
            _require(isinstance(item, dict) and _whole(item.get("id")) is not None, "a review without an id", path)
            _require(item.get("state") in REVIEW_STATES, "a review with an unknown state", path)
            reviews.append(
                Review(
                    id=int(item["id"]),
                    state=str(item["state"]),
                    user=_login(item.get("user")),
                    commit_id=_text(item.get("commit_id")),
                    submitted_at=_text(item.get("submitted_at")),
                )
            )
        return reviews

    def list_comments(self, number: int) -> list[Comment]:
        path = self.repo.api("issues", str(_number(number)), "comments")
        return [self._comment(item, path) for item in _full(self._reader.paginate(path), path)]

    def create_comment(self, number: int, body: str) -> Comment:
        number = _number(number)
        if not isinstance(body, str) or not body.strip() or len(body) > MAX_BODY:
            raise UsageError(f"a comment is text of 1 to {MAX_BODY} characters")
        done = self._write("POST", ("issues", str(number), "comments"), {"body": body})
        return self._comment(done.data, self.repo.api("issues", str(number), "comments"))

    def merge_pull(self, number: int, *, sha: str, method: str) -> MergeResult:
        """``PUT pulls/<n>/merge`` with the reviewed head; GitHub refuses when the head moved."""
        number = _number(number)
        sha = _sha(sha)
        if method not in MERGE_METHODS:
            raise UsageError(f"not a merge method: {method!r}; expected one of {', '.join(MERGE_METHODS)}")
        path = self.repo.api("pulls", str(number), "merge")
        done = self._write("PUT", ("pulls", str(number), "merge"), {"sha": sha, "merge_method": method})
        data = done.data
        _require(isinstance(data, dict), "a merge answer is not an object", path)
        merged, made = data.get("merged"), _text(data.get("sha"))
        _require(isinstance(merged, bool), "a merge answer without merged", path)
        _require(not merged or (made is not None and bool(_SHA.match(made))), "a merge without a commit", path)
        return MergeResult(sha=made or "", merged=bool(merged), message=_text(data.get("message")) or "")

    # -- results of a commit ------------------------------------------------------

    def list_check_runs(self, sha: str) -> list[CheckRun]:
        path = self.repo.api("commits", _sha(sha), "check-runs")
        found: dict[int, CheckRun] = {}
        for item in _full(self._reader.list_all_check_runs(sha), path):
            _require(isinstance(item, dict), "a check run is not an object", path)
            run_id, name, status = _whole(item.get("id")), _text(item.get("name")), _text(item.get("status"))
            _require(run_id is not None and bool(name) and bool(status), "a check run without id, name or status", path)
            # A result counts for the commit it was made for, and for no other.
            _require(item.get("head_sha") == sha, "a check run of another commit", path)
            conclusion = item.get("conclusion")
            _require(conclusion is None or isinstance(conclusion, str), "a check run with an odd conclusion", path)
            app = item.get("app") if isinstance(item.get("app"), dict) else {}
            suite = item.get("check_suite") if isinstance(item.get("check_suite"), dict) else {}
            # Two ids are two results, also under one name.
            found[int(run_id or 0)] = CheckRun(
                id=int(run_id or 0),
                name=str(name),
                head_sha=sha,
                status=str(status),
                conclusion=conclusion,
                app_id=_whole(app.get("id")),
                app_slug=_text(app.get("slug")),
                started_at=_text(item.get("started_at")),
                completed_at=_text(item.get("completed_at")),
                suite_id=_whole(suite.get("id")),
            )
        return sorted(found.values(), key=lambda run: (run.name, run.id))

    def list_workflow_runs(self, sha: str) -> list[WorkflowRun]:
        path = self.repo.api("actions", "runs")
        runs: dict[int, WorkflowRun] = {}
        for item in _full(self._reader.list_workflow_runs(_sha(sha)), path):
            _require(isinstance(item, dict), "a workflow run is not an object", path)
            _require(item.get("head_sha") == sha, "a workflow run of another commit", path)
            run_id, workflow, attempt = (_whole(item.get(key)) for key in ("id", "workflow_id", "run_attempt"))
            _require(run_id is not None and workflow is not None and attempt is not None and attempt > 0,
                     "a workflow run without id, workflow or attempt", path)
            where, event, status = (_text(item.get(key)) for key in ("path", "event", "status"))
            _require(bool(where) and bool(event) and bool(status), "a workflow run without path, event or status", path)
            conclusion = item.get("conclusion")
            _require(conclusion is None or isinstance(conclusion, str), "a workflow run with an odd conclusion", path)
            runs[int(run_id or 0)] = WorkflowRun(
                id=int(run_id or 0),
                workflow_id=int(workflow or 0),
                # GitHub may name the ref the definition came from: ".github/workflows/ci.yml@main".
                path=str(where).partition("@")[0],
                event=str(event),
                status=str(status),
                conclusion=conclusion,
                attempt=int(attempt or 0),
                name=_text(item.get("name")) or str(where),
                suite_id=_whole(item.get("check_suite_id")),
            )
        return [runs[key] for key in sorted(runs)]

    def list_jobs(self, run_id: int) -> list[Job]:
        if isinstance(run_id, bool) or not isinstance(run_id, int) or run_id <= 0:
            raise UsageError(f"not the number of a workflow run: {run_id!r}")
        path = self.repo.api("actions", "runs", str(run_id), "jobs")
        jobs: list[Job] = []
        for item in _full(self._reader.list_run_jobs(run_id), path):
            _require(isinstance(item, dict), "a job is not an object", path)
            number, attempt, name = _whole(item.get("id")), _whole(item.get("run_attempt")), _text(item.get("name"))
            _require(number is not None and attempt is not None and attempt > 0 and bool(name),
                     "a job without id, attempt or name", path)
            _require(item.get("run_id") == run_id, "a job of another workflow run", path)
            jobs.append(Job(id=int(number or 0), run_id=run_id, name=str(name), attempt=int(attempt or 0)))
        return sorted(jobs, key=lambda job: job.id)

    def list_statuses(self, sha: str) -> list[CommitStatus]:
        path = self.repo.api("commits", _sha(sha), "status")
        listing = self._reader.paginate(path, items_key="statuses")
        statuses: dict[str, CommitStatus] = {}
        for item in _full(listing, path):
            _require(isinstance(item, dict) and isinstance(item.get("context"), str), "a status without a context", path)
            _require(item.get("state") in STATUS_STATES, "a status with an unknown state", path)
            statuses[item["context"]] = CommitStatus(
                context=item["context"],
                state=str(item["state"]),
                created_at=_text(item.get("created_at")),
                creator=_login(item.get("creator")),
            )
        return [statuses[context] for context in sorted(statuses)]
