"""GitHub without GitHub: the simulator behind the offline run.

It keeps what a pull request *is* (number, branches, title, body, state) in
one JSON file and takes what a pull request *points at* from the Git
repository at the moment of each call. A fix that is pushed to the same
branch therefore shows up as a new head commit of the same number, as it
does on GitHub. Nothing here contacts a network.

Everything else a run can observe on GitHub (check runs, commit statuses,
branch rules, reviews, comments, signs of automation) lives in a second
file, ``facts.json``, next to the first. A test or a demo writes those
facts with the ``set_*`` and ``add_*`` helpers; the interface only reads
them. ``fail`` makes one call fail, before or after its effect, to play a
lost response.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

from gvidanto import ciwait, ghapi, proc, workspace, writing
from gvidanto.errors import (
    Conflict,
    GitError,
    NotFound,
    NotMergeable,
    Unprocessable,
    UsageError,
    ValidationError,
)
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
from gvidanto.gitio import Git, is_branch_name
from gvidanto.textutil import read_json, write_json_atomic

SCHEMA = 1
#: The operations that change something on GitHub.
WRITES = ("create_pull", "update_pull", "create_comment", "merge_pull")
#: The remote whose tracking refs stand for "what was pushed".
REMOTE = "origin"

_FILE_KEYS = {"schema", "next_number", "pulls"}
FACTS_SCHEMA = 1
FACTS_NAME = "facts.json"
_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
#: Sections of the facts file and the type of each.
_FACT_TYPES: dict[str, type] = {
    "schema": int,
    "next_id": int,
    "repo": dict,
    "pulls": dict,
    "comments": dict,
    "reviews": dict,
    "check_runs": dict,
    "statuses": dict,
    "rules": dict,
    "automation": dict,
    "workflow_runs": dict,
    "jobs": dict,
}
#: Sections a facts file of an earlier version does not have; they are empty then.
_LATER_FACTS = ("workflow_runs", "jobs")
#: What a test may set on a pull request beyond its stored record.
_PULL_EXTRAS = {
    "mergeable": (bool, type(None)),
    "mergeable_state": (str,),
    "merge_commit_sha": (str, type(None)),
    # The head a merged pull request keeps, whatever its branch points at later.
    "merged_head": (str, type(None)),
    # Who opened the pull request, and the repository of its head: a fork or a stranger for tests.
    "author": (str,),
    "merged_by": (str, type(None)),
    "head_repo": (str,),
    # The base commit the pull request names, when GitHub has not moved it with the branch.
    "base_sha": (str,),
}
#: Who the simulator's own merges are made by.
MERGER_NAME = "GitHub Simulator"
MERGER_EMAIL = "simulator@example.invalid"

_RECORD_TYPES = {
    "number": int,
    "state": str,
    "draft": bool,
    "merged": bool,
    "head_ref": str,
    "base_ref": str,
    "title": str,
    "body": str,
}


def _fits(annotation: str, value: Any) -> bool:
    """Whether ``value`` has the type a field of a fact is declared with."""
    options = [part.strip() for part in annotation.split("|")]
    if value is None:
        return "None" in options
    for option in options:
        if option == "bool" and isinstance(value, bool):
            return True
        if option == "int" and isinstance(value, int) and not isinstance(value, bool):
            return True
        if option == "str" and isinstance(value, str):
            return True
        if option.startswith("tuple[str") and isinstance(value, tuple) and all(isinstance(item, str) for item in value):
            return True
        if option.startswith("tuple[RequiredCheck") and isinstance(value, tuple):
            return True
        if option.startswith("dict[") and isinstance(value, dict):
            return all(isinstance(key, str) and isinstance(item, bool) for key, item in value.items())
    return False


class SimGitHub:
    """An implementation of :class:`gvidanto.github.GitHub` on local files."""

    def __init__(self, data_file: Path, repo: Path, runner: proc.Runner = proc.run) -> None:
        self.data_file = Path(data_file)
        self.repo = Path(repo)
        self._runner = runner
        self._git = Git(str(repo), runner=runner)
        self.facts_file = self.data_file.with_name(FACTS_NAME)
        #: One line for every request of any process that writes, once :meth:`count_requests` made the file.
        self.requests_file = self.data_file.with_name("requests.log")
        #: Every call in order, with its arguments, for assertions.
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._faults: list[dict[str, Any]] = []

    # -- storage ---------------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        """The stored pull requests. A damaged file is reported, never repaired."""
        if not self.data_file.exists():
            return {"schema": SCHEMA, "next_number": 1, "pulls": []}
        try:
            data = read_json(self.data_file)
        except (OSError, ValueError) as exc:
            raise ValidationError(f"the simulator file cannot be read: {self.data_file}: {exc}") from exc
        problems: list[str] = []
        if not isinstance(data, dict) or set(data) != _FILE_KEYS:
            problems.append("expected an object with the keys next_number, pulls and schema")
        else:
            if data["schema"] != SCHEMA:
                problems.append(f"schema: expected {SCHEMA}")
            number = data["next_number"]
            if isinstance(number, bool) or not isinstance(number, int) or number < 1:
                problems.append("next_number: expected a positive whole number")
            if not isinstance(data["pulls"], list):
                problems.append("pulls: expected a list")
            else:
                for index, record in enumerate(data["pulls"]):
                    if not self._is_record(record):
                        problems.append(f"pulls[{index}]: not a stored pull request")
        if problems:
            raise ValidationError(f"the simulator file is damaged: {self.data_file}", problems=problems)
        return data

    @staticmethod
    def _is_record(record: Any) -> bool:
        if not isinstance(record, dict) or set(record) != set(_RECORD_TYPES):
            return False
        for key, expected in _RECORD_TYPES.items():
            value = record[key]
            if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
                return False
        return record["state"] in ("open", "closed") and record["number"] >= 1

    def _record(self, data: dict[str, Any], number: int) -> dict[str, Any]:
        if isinstance(number, bool) or not isinstance(number, int) or number < 1:
            raise UsageError(f"not a pull request number: {number!r}")
        for record in data["pulls"]:
            if record["number"] == number:
                return record
        raise NotFound(f"the simulator has no pull request #{number}")

    # -- Git facts ---------------------------------------------------------------

    def _sha(self, ref: str) -> str | None:
        """Commit of a branch: what was pushed when there is a remote."""
        for full in (f"refs/remotes/{REMOTE}/{ref}", f"refs/heads/{ref}"):
            done = self._git.read_raw(["rev-parse", "--verify", "--quiet", full + "^{commit}"])
            if done.ok and done.stdout.strip():
                return done.stdout.strip()
        return None

    def _view(self, record: dict[str, Any]) -> PullRequest:
        shas = {}
        for key in ("head_ref", "base_ref"):
            shas[key] = self._sha(record[key])
            if shas[key] is None:
                raise GitError(f"branch {record[key]!r} of pull request #{record['number']} does not exist")
        facts = self._facts()
        extras = facts["pulls"].get(str(record["number"]), {})
        is_open = record["state"] == "open"
        if record["merged"] and extras.get("merged_head"):
            shas["head_ref"] = extras["merged_head"]
        return PullRequest(
            number=record["number"],
            state=record["state"],
            draft=record["draft"],
            merged=record["merged"],
            head_ref=record["head_ref"],
            head_sha=str(shas["head_ref"]),
            base_ref=record["base_ref"],
            base_sha=str(extras.get("base_sha", shas["base_ref"])),
            title=record["title"],
            body=record["body"],
            html_url=f"simulated://pulls/{record['number']}",
            head_repo=extras.get("head_repo", facts["repo"]["full_name"]),
            base_repo=facts["repo"]["full_name"],
            mergeable=extras.get("mergeable", True if is_open else None),
            mergeable_state=extras.get(
                "mergeable_state", self._merge_state(record, str(shas["head_ref"]), facts) if is_open else "unknown"
            ),
            merge_commit_sha=extras.get("merge_commit_sha"),
            author=extras.get("author", "gvidanto-sim"),
            merged_by=extras.get("merged_by") if record["merged"] else None,
        )

    def _merge_state(self, record: dict[str, Any], head_sha: str, facts: dict[str, Any]) -> str:
        """What GitHub reports for an open pull request: ``blocked`` while a rule of its base is not met.

        GitHub names that state itself, beside the rule and the facts the gate
        reads on its own. Only what the simulator can judge from its own
        facts is read here: the required approvals of the head commit (with a
        request for changes while approvals are required) and the required
        checks. A test that sets ``mergeable_state`` decides it itself.
        """
        rules = self._rules(record["base_ref"], facts["rules"].get(record["base_ref"], {}))
        if rules.required_approvals > 0:
            latest: dict[str, Review] = {}
            reviews = [self._made(Review, item, "reviews") for item in facts["reviews"].get(str(record["number"]), [])]
            for review in sorted(reviews, key=lambda item: item.id):
                if review.user and review.state in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                    latest[review.user] = review
            approved = sum(1 for review in latest.values() if review.state == "APPROVED" and review.commit_id == head_sha)
            if approved < rules.required_approvals or any(item.state == "CHANGES_REQUESTED" for item in latest.values()):
                return "blocked"
        if rules.required_checks:
            made = self._workflow_runs(head_sha)
            jobs = [job for run in made for job in self._jobs(run.id)]
            runs = ciwait.counting(self._check_runs(head_sha), made, jobs)[0]
            statuses = self._statuses(head_sha)
            for check in rules.required_checks:
                by_run = any(
                    run.name == check.context and (check.app_id is None or run.app_id == check.app_id)
                    and run.status == "completed" and run.conclusion in ("success", "neutral", "skipped")
                    for run in runs
                )
                by_status = check.app_id is None and any(
                    status.context == check.context and status.state == "success" for status in statuses
                )
                if not (by_run or by_status):
                    return "blocked"
        return "clean"

    @staticmethod
    def _require_refs(head_ref: str, base_ref: str) -> None:
        for what, name in (("head", head_ref), ("base", base_ref)):
            if not is_branch_name(name):
                raise UsageError(f"not a valid {what} branch name: {name!r}")

    # -- the interface -------------------------------------------------------------

    def find_pull(self, head_ref: str, base_ref: str, *, closed: bool = False) -> PullRequest | None:
        self._enter("find_pull", {"head_ref": head_ref, "base_ref": base_ref, **({"closed": True} if closed else {})})
        self._require_refs(head_ref, base_ref)
        matching = [item for item in self._load()["pulls"] if item["head_ref"] == head_ref and item["base_ref"] == base_ref]
        for record in matching:
            if record["state"] == "open":
                return self._view(record)
        shut = [item for item in matching if item["state"] != "open"] if closed else []
        return self._view(max(shut, key=lambda item: item["number"])) if shut else None

    def create_pull(self, head_ref: str, base_ref: str, title: str, body: str) -> PullRequest:
        self._enter("create_pull", {"head_ref": head_ref, "base_ref": base_ref, "title": title, "body": body})
        self._require_refs(head_ref, base_ref)
        if not isinstance(title, str) or not title.strip():
            raise UsageError("a pull request needs a title")
        if not isinstance(body, str):
            raise UsageError("the body of a pull request must be text")
        data = self._load()
        for record in data["pulls"]:
            if record["state"] == "open" and record["head_ref"] == head_ref:
                raise Conflict(
                    f"branch {head_ref} already has the open pull request #{record['number']}",
                    detail={"number": record["number"]},
                )
        head, base = self._sha(head_ref), self._sha(base_ref)
        if head is None or base is None:
            missing = head_ref if head is None else base_ref
            raise Unprocessable(f"branch {missing!r} does not exist, so no pull request can be opened")
        if head == base:
            raise Unprocessable(f"there is no commit between {base_ref} and {head_ref}")
        record = {
            "number": data["next_number"],
            "state": "open",
            "draft": False,
            "merged": False,
            "head_ref": head_ref,
            "base_ref": base_ref,
            "title": title,
            "body": body,
        }
        data["pulls"].append(record)
        data["next_number"] += 1
        write_json_atomic(self.data_file, data)
        self._leave("create_pull")
        return self._view(record)

    def update_pull(self, number: int, *, title: str | None = None, body: str | None = None) -> PullRequest:
        self._enter("update_pull", {"number": number, "title": title, "body": body})
        if title is not None and (not isinstance(title, str) or not title.strip()):
            raise UsageError("a pull request needs a title")
        if body is not None and not isinstance(body, str):
            raise UsageError("the body of a pull request must be text")
        data = self._load()
        record = self._record(data, number)
        before = json.dumps(record, sort_keys=True)
        if title is not None:
            record["title"] = title
        if body is not None:
            record["body"] = body
        if json.dumps(record, sort_keys=True) != before:
            write_json_atomic(self.data_file, data)
        self._leave("update_pull")
        return self._view(record)

    def get_pull(self, number: int) -> PullRequest:
        self._enter("get_pull", {"number": number})
        return self._view(self._record(self._load(), number))

    def list_reviews(self, number: int) -> list[Review]:
        self._enter("list_reviews", {"number": number})
        self._record(self._load(), number)
        return [self._made(Review, item, "reviews") for item in self._facts()["reviews"].get(str(number), [])]

    def list_comments(self, number: int) -> list[Comment]:
        self._enter("list_comments", {"number": number})
        self._record(self._load(), number)
        return [self._made(Comment, item, "comments") for item in self._facts()["comments"].get(str(number), [])]

    def create_comment(self, number: int, body: str) -> Comment:
        self._enter("create_comment", {"number": number, "body": body})
        if not isinstance(body, str) or not body.strip():
            raise UsageError("a comment needs text")
        comment = self.add_comment(number, body, user="gvidanto-sim")
        self._leave("create_comment")
        return comment

    def merge_pull(self, number: int, *, sha: str, method: str) -> MergeResult:
        """Merge for real into the simulated origin, the way GitHub would, and close the pull request."""
        self._enter("merge_pull", {"number": number, "sha": sha, "method": method})
        self._require_sha(sha)
        if method not in MERGE_METHODS:
            raise UsageError(f"not a merge method: {method!r}")
        data = self._load()
        record = self._record(data, number)
        if record["state"] != "open" or record["merged"]:
            raise NotMergeable("Pull Request is not mergeable", status=405)
        head = self._sha(record["head_ref"])
        if head != sha:
            raise Conflict("Head branch was modified. Review and try the merge again.", status=409)
        repo = self._made(RepoFacts, self._facts()["repo"], "repo")
        if method not in repo.allowed_merge_methods():
            raise NotMergeable(f"{method} merges are not allowed on this repository", status=405)
        rules = self._rules(record["base_ref"], self._facts()["rules"].get(record["base_ref"], {}))
        if (rules.merge_methods is not None and method not in rules.merge_methods) or (
            rules.linear_history and method == "merge"
        ):
            raise NotMergeable(f"Repository rule violations found: {method} merges are not allowed", status=405)
        extras = dict(self._facts()["pulls"].get(str(number), {}))
        if extras.get("mergeable") is False:
            raise NotMergeable("Pull Request is not mergeable", status=405)
        made = self._merge_on_origin(record, sha, method)
        record["merged"] = True
        record["state"] = "closed"
        write_json_atomic(self.data_file, data)
        extras.update({"merge_commit_sha": made, "merged_head": sha})
        self._change("pulls", str(number), extras)
        self._leave("merge_pull")
        return MergeResult(sha=made, merged=True, message="Pull Request successfully merged")

    def _origin(self) -> str:
        """The simulated origin: a repository in a directory on this machine."""
        url = self._git.remote_url(REMOTE)
        if url is None or "://" in url or ghapi.is_scp_like(url) or re.match(r"[A-Za-z0-9+.-]+::", url):
            raise Unprocessable("the simulator merges only into an origin that is a directory on this machine")
        path = url if os.path.isabs(url) else os.path.join(str(self.repo), url)
        if not os.path.isdir(path):
            raise Unprocessable("the simulator merges only into an origin that is a directory on this machine")
        return os.path.abspath(path)

    def _merge_on_origin(self, record: dict[str, Any], head: str, method: str) -> str:
        """Merge ``head`` into the base branch of the origin in a sandbox clone; the new tip of the base."""
        origin = self._origin()
        base_ref = record["base_ref"]
        self.data_file.parent.mkdir(parents=True, exist_ok=True)
        scratch = Path(tempfile.mkdtemp(prefix="merge-", dir=self.data_file.parent))
        box = scratch / "origin"
        # The clone reads no Git configuration of the user or the machine (D-062):
        # what it makes depends only on the origin and the settings set below.
        env = workspace.checkout_env()
        env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        try:
            workspace.GitWrite(self.repo, self._runner, env=env).run(
                ["clone", "--quiet", "--no-checkout", "--no-hardlinks", origin, str(box)]
            )
            workspace.mark_simulator_clone(box)
            write = workspace.GitWrite(box, self._runner, env=env)
            for key, value in (("user.name", MERGER_NAME), ("user.email", MERGER_EMAIL),
                               ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
                write.run(["config", "--local", key, value])
            reader = Git(str(box), runner=self._runner, env=env)
            base = reader.read_raw(["rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{base_ref}^{{commit}}"])
            base_sha = base.stdout.strip()
            if not base.ok or not _SHA.match(base_sha):
                raise Unprocessable(f"branch {base_ref!r} does not exist on the simulated origin")
            if not reader.read_raw(["cat-file", "-e", f"{head}^{{commit}}"]).ok:
                raise Unprocessable("the head of the pull request was never pushed to the simulated origin")
            title = f"{record['title']} (#{record['number']})"
            try:
                if method == "rebase":
                    write.run(["checkout", "--quiet", "--detach", head])
                    write.run(["rebase", "--quiet", "--force-rebase", base_sha])
                else:
                    write.run(["checkout", "--quiet", "--detach", base_sha])
                    if method == "merge":
                        write.run(["merge", "--quiet", "--no-ff", "--no-commit", head])
                        message = f"Merge pull request #{record['number']} from {record['head_ref']}\n\n{record['title']}\n"
                    else:
                        write.run(["merge", "--quiet", "--squash", head])
                        message = f"{title}\n\n{record['body']}".rstrip() + "\n"
                    write.run(["commit", "--quiet", "-F", "-"], input=message)
            except GitError as error:
                raise NotMergeable(f"Pull Request is not mergeable: {error.message}", status=405) from None
            made = reader.read(["rev-parse", "--verify", "HEAD^{commit}"]).strip()
            try:
                write.run(["push", "--quiet", "--no-follow-tags", "origin", f"{made}:refs/heads/{base_ref}"])
            except GitError:
                raise Conflict("Base branch was modified. Review and try the merge again.", status=409) from None
        finally:
            workspace.remove_tree(scratch)
        # What was pushed is what the simulator reads: the tracking ref of the project follows the origin.
        workspace.fetch_target(self.repo, base_ref, REMOTE, runner=self._runner)
        return made

    def repo_facts(self) -> RepoFacts:
        self._enter("repo_facts", {})
        repo = self._made(RepoFacts, self._facts()["repo"], "repo")
        if not repo.merge_settings_readable:
            # As GitHub does for a caller who may not change the settings: the fields are left out.
            repo = replace(repo, allow_merge_commit=False, allow_squash_merge=False, allow_rebase_merge=False)
        return repo

    def branch_sha(self, branch: str) -> str | None:
        self._enter("branch_sha", {"branch": branch})
        if not is_branch_name(branch):
            raise UsageError(f"not a valid branch name: {branch!r}")
        return self._sha(branch)

    def compare(self, base: str, head: str) -> Comparison:
        self._enter("compare", {"base": base, "head": head})
        for value in (base, head):
            self._require_sha(value)
        try:  # GitHub has the whole history; the clone this reads may be shallow
            merge_base = workspace.merge_base(self.repo, base, head, branches=(self._facts()["repo"]["default_branch"],),
                                              runner=self._runner)
        except GitError:
            raise NotFound("the simulator does not know one of the two commits") from None
        counts = self._git.read_raw(["rev-list", "--left-right", "--count", f"{base}...{head}"])
        parts = counts.stdout.split()
        if not counts.ok or len(parts) != 2 or not all(part.isdigit() for part in parts):
            raise NotFound("the simulator does not know one of the two commits")
        behind, ahead = int(parts[0]), int(parts[1])
        status = "identical" if not ahead and not behind else "ahead" if not behind else "behind" if not ahead else "diverged"
        return Comparison(
            status=status,
            ahead_by=ahead,
            behind_by=behind,
            merge_base_sha=merge_base,
        )

    def branch_rules(self, branch: str) -> BranchRules:
        self._enter("branch_rules", {"branch": branch})
        if not is_branch_name(branch):
            raise UsageError(f"not a valid branch name: {branch!r}")
        return self._rules(branch, self._facts()["rules"].get(branch, {}))

    def _rules(self, branch: str, fields: dict[str, Any]) -> BranchRules:
        stored = dict(fields)
        checks = stored.pop("required_checks", [])
        if not isinstance(checks, list):
            raise ValidationError(f"the simulator file is damaged: {self.facts_file}", problems=["rules: required_checks"])
        for key in ("required_deployments", "unknown", "unreadable", "merge_methods"):
            if key in stored:
                stored[key] = tuple(stored[key]) if isinstance(stored[key], list) else stored[key]
        stored["required_checks"] = tuple(self._made(RequiredCheck, item, "rules") for item in checks)
        return self._made(BranchRules, {"branch": branch, **stored}, "rules")

    def automation(self) -> Automation:
        self._enter("automation", {})
        stored = dict(self._facts()["automation"])
        for key in ("workflows", "environments", "unreadable", "workflow_paths", "disabled_paths"):
            if isinstance(stored.get(key), list):
                stored[key] = tuple(stored[key])
        return self._made(Automation, stored, "automation")

    def list_check_runs(self, sha: str) -> list[CheckRun]:
        self._enter("list_check_runs", {"sha": sha})
        self._require_sha(sha)
        return self._check_runs(sha)

    def _check_runs(self, sha: str) -> list[CheckRun]:
        runs = [
            self._made(CheckRun, {**item, "head_sha": sha} if isinstance(item, dict) else item, "check_runs")
            for item in self._facts()["check_runs"].get(sha, [])
        ]
        return sorted(runs, key=lambda run: (run.name, run.id))

    def list_workflow_runs(self, sha: str) -> list[WorkflowRun]:
        self._enter("list_workflow_runs", {"sha": sha})
        self._require_sha(sha)
        return self._workflow_runs(sha)

    def _workflow_runs(self, sha: str) -> list[WorkflowRun]:
        runs = [self._made(WorkflowRun, item, "workflow_runs") for item in self._facts()["workflow_runs"].get(sha, [])]
        return sorted(runs, key=lambda run: run.id)

    def list_jobs(self, run_id: int) -> list[Job]:
        self._enter("list_jobs", {"run_id": run_id})
        return self._jobs(run_id)

    def _jobs(self, run_id: int) -> list[Job]:
        return [self._made(Job, item, "jobs") for item in self._facts()["jobs"].get(str(run_id), [])]

    def list_statuses(self, sha: str) -> list[CommitStatus]:
        self._enter("list_statuses", {"sha": sha})
        self._require_sha(sha)
        return self._statuses(sha)

    def _statuses(self, sha: str) -> list[CommitStatus]:
        statuses = {}
        for item in self._facts()["statuses"].get(sha, []):
            status = self._made(CommitStatus, item, "statuses")
            statuses[status.context] = status
        return [statuses[context] for context in sorted(statuses)]

    def count_requests(self) -> None:
        """From now on count the requests of every process that uses these files."""
        self.requests_file.parent.mkdir(parents=True, exist_ok=True)
        writing.create(self.requests_file, b"")

    def requests(self, operation: str) -> int:
        """How many requests of one kind reached the simulator, from every process, refused ones included."""
        try:
            lines = self.requests_file.read_text(encoding="ascii").split("\n")
        except FileNotFoundError:
            return 0
        return lines.count(operation)

    # -- faults: one call that fails ------------------------------------------------

    def fail(self, operation: str, error: BaseException, *, after: bool = False, times: int = 1) -> None:
        """Make the next ``times`` calls of ``operation`` raise ``error``.

        With ``after`` the call first has its whole effect and then raises:
        the answer of GitHub was lost on the way back.
        """
        if not hasattr(self, operation) or operation.startswith(("_", "set_", "add_", "fail")):
            raise UsageError(f"the simulator has no operation {operation!r}")
        self._faults.append({"operation": operation, "error": error, "after": after, "left": times})

    def _fault(self, operation: str, after: bool) -> None:
        for fault in self._faults:
            if fault["operation"] == operation and fault["after"] is after and fault["left"] > 0:
                fault["left"] -= 1
                raise fault["error"]

    def _enter(self, operation: str, arguments: dict[str, Any]) -> None:
        self.calls.append((operation, arguments))
        if operation in WRITES and self.requests_file.exists():
            # Counted when it arrives, whatever becomes of it: a request and its effect are two things.
            writing.append(self.requests_file, f"{operation}\n".encode("ascii"), undo=False)
        self._fault(operation, after=False)

    def _leave(self, operation: str) -> None:
        self._fault(operation, after=True)

    # -- the facts file -------------------------------------------------------------

    @staticmethod
    def _require_sha(value: Any) -> None:
        if not isinstance(value, str) or not _SHA.match(value):
            raise UsageError("a full commit SHA is required")

    def _facts(self) -> dict[str, Any]:
        """The stored facts. A damaged file is reported, never repaired."""
        if not self.facts_file.exists():
            return {
                "schema": FACTS_SCHEMA,
                "next_id": 1,
                "repo": {
                    "full_name": "simulated/project", "default_branch": "main", "private": True,
                    "allow_merge_commit": True, "allow_squash_merge": True, "allow_rebase_merge": True,
                },
                "pulls": {},
                "comments": {},
                "reviews": {},
                "check_runs": {},
                "statuses": {},
                "rules": {},
                "automation": {},
                "workflow_runs": {},
                "jobs": {},
            }
        try:
            data = read_json(self.facts_file)
        except (OSError, ValueError) as exc:
            raise ValidationError(f"the simulator file cannot be read: {self.facts_file}: {exc}") from exc
        problems: list[str] = []
        if isinstance(data, dict):
            data = {**{key: {} for key in _LATER_FACTS}, **data}
        if not isinstance(data, dict) or set(data) != set(_FACT_TYPES):
            problems.append("expected an object with the keys " + ", ".join(sorted(_FACT_TYPES)))
        else:
            for key, expected in _FACT_TYPES.items():
                if not isinstance(data[key], expected) or isinstance(data[key], bool):
                    problems.append(f"{key}: expected {expected.__name__}")
            if not problems and data["schema"] != FACTS_SCHEMA:
                problems.append(f"schema: expected {FACTS_SCHEMA}")
            if not problems and data["next_id"] < 1:
                problems.append("next_id: expected a positive whole number")
            if not problems:
                for key in ("comments", "reviews", "check_runs", "statuses", *_LATER_FACTS):
                    if not all(isinstance(items, list) for items in data[key].values()):
                        problems.append(f"{key}: expected lists")
                for key in ("pulls", "rules"):
                    if not all(isinstance(item, dict) for item in data[key].values()):
                        problems.append(f"{key}: expected objects")
        if problems:
            raise ValidationError(f"the simulator file is damaged: {self.facts_file}", problems=problems)
        return data

    def _made(self, kind: Any, item: Any, section: str) -> Any:
        """A typed fact from a stored object; anything odd is a damaged file."""
        problem = None
        if not isinstance(item, dict):
            problem = "expected an object"
        else:
            try:
                made = kind(**item)
            except TypeError as exc:
                problem = str(exc)
            else:
                odd = [name for name, wanted in kind.__annotations__.items() if not _fits(wanted, getattr(made, name))]
                if odd:
                    problem = "wrong type of " + ", ".join(odd)
                elif kind is Review and made.state not in REVIEW_STATES:
                    problem = "unknown review state"
                elif kind is CommitStatus and made.state not in STATUS_STATES:
                    problem = "unknown status state"
                else:
                    return made
        raise ValidationError(f"the simulator file is damaged: {self.facts_file}", problems=[f"{section}: {problem}"])

    def _change(self, section: str, key: str | None, value: Any) -> dict[str, Any]:
        facts = self._facts()
        if key is None:
            facts[section] = value
        else:
            facts[section][key] = value
        write_json_atomic(self.facts_file, facts)
        return facts

    # -- what a test or a demo puts on "GitHub" -------------------------------------------

    def set_repo(self, **fields: Any) -> None:
        """Name, default branch, visibility and merge settings of the simulated repository.

        ``merge_settings_readable=False`` hides the merge settings from
        :meth:`repo_facts`, as GitHub does for a caller who may not change
        them; a merge is still judged by the settings themselves.
        """
        repo = {**self._facts()["repo"], **fields}
        self._made(RepoFacts, repo, "repo")
        self._change("repo", None, repo)

    def set_pull(self, number: int, **changes: Any) -> None:
        """Close, merge or mark a pull request, or set GitHub's opinion about merging it."""
        data = self._load()
        record = self._record(data, number)
        extras = dict(self._facts()["pulls"].get(str(number), {}))
        for key, value in changes.items():
            if key in ("state", "draft", "merged"):
                record[key] = value
            elif key in _PULL_EXTRAS and isinstance(value, _PULL_EXTRAS[key]):
                extras[key] = value
            else:
                raise UsageError(f"the simulator cannot set {key!r} to {value!r}")
        if not self._is_record(record):
            raise UsageError("that is not a state a pull request can have")
        write_json_atomic(self.data_file, data)
        self._change("pulls", str(number), extras)

    def set_check_runs(self, sha: str, runs: list[dict[str, Any]]) -> None:
        """The check runs of one commit. Ids are given out when a run has none."""
        self._require_sha(sha)
        facts = self._facts()
        stored = []
        for run in runs:
            item = {"status": "completed", "conclusion": "success", **run}
            if "id" not in item:
                item["id"] = facts["next_id"]
                facts["next_id"] += 1
            self._made(CheckRun, {**item, "head_sha": sha}, "check_runs")
            stored.append(item)
        facts["check_runs"][sha] = stored
        write_json_atomic(self.facts_file, facts)

    def set_workflow_runs(self, sha: str, runs: list[dict[str, Any]], jobs: list[dict[str, Any]] | None = None) -> None:
        """The workflow runs of one commit, and the jobs of all their attempts.

        A job's ``id`` is the id of its check run, as on GitHub.
        """
        self._require_sha(sha)
        for item in runs:
            self._made(WorkflowRun, item, "workflow_runs")
        kept: dict[str, list[dict[str, Any]]] = {str(item["id"]): [] for item in runs}
        for item in jobs or []:
            made = self._made(Job, item, "jobs")
            if str(made.run_id) not in kept:
                raise UsageError(f"a job names the workflow run {made.run_id}, which is not among the given ones")
            kept[str(made.run_id)].append(dict(item))
        facts = self._facts()
        facts["workflow_runs"][sha] = [dict(item) for item in runs]
        facts["jobs"].update(kept)
        write_json_atomic(self.facts_file, facts)

    def set_statuses(self, sha: str, statuses: list[dict[str, Any]]) -> None:
        self._require_sha(sha)
        for item in statuses:
            self._made(CommitStatus, item, "statuses")
        self._change("statuses", sha, list(statuses))

    def set_rules(self, branch: str, **fields: Any) -> None:
        """What "GitHub" demands before a merge into ``branch``."""
        if not is_branch_name(branch):
            raise UsageError(f"not a valid branch name: {branch!r}")
        stored = dict(fields)
        stored["required_checks"] = [
            item.to_dict() if isinstance(item, RequiredCheck) else item for item in stored.get("required_checks", [])
        ]
        for key in ("required_deployments", "unknown", "unreadable", "merge_methods"):
            if stored.get(key) is not None:
                stored[key] = list(stored[key])
        self._rules(branch, stored)  # a rule set that cannot be read back is refused before it is stored
        self._change("rules", branch, stored)

    def set_automation(self, *, workflows: list[str] | None = None, environments: list[str] | None = None,
                       deployments: bool = False, unreadable: list[str] | None = None,
                       workflow_paths: list[str] | None = None, disabled_paths: list[str] | None = None,
                       actions_enabled: bool | None = None) -> None:
        stored = {"workflows": list(workflows or []), "environments": list(environments or []), "deployments": deployments,
                  "unreadable": list(unreadable or []), "workflow_paths": list(workflow_paths or []),
                  "disabled_paths": list(disabled_paths or []), "actions_enabled": actions_enabled}
        self._made(Automation, {**stored, "workflows": tuple(stored["workflows"]),
                                "environments": tuple(stored["environments"]),
                                "unreadable": tuple(stored["unreadable"]),
                                "workflow_paths": tuple(stored["workflow_paths"]),
                                "disabled_paths": tuple(stored["disabled_paths"])}, "automation")
        self._change("automation", None, stored)

    def add_review(self, number: int, state: str, *, user: str | None = None, commit_id: str | None = None) -> Review:
        self._record(self._load(), number)
        facts = self._facts()
        item = {"id": facts["next_id"], "state": state, "user": user, "commit_id": commit_id, "submitted_at": None}
        review = self._made(Review, item, "reviews")
        facts["next_id"] += 1
        facts["reviews"].setdefault(str(number), []).append(item)
        write_json_atomic(self.facts_file, facts)
        return review

    def add_comment(self, number: int, body: str, *, user: str | None = None) -> Comment:
        self._record(self._load(), number)
        facts = self._facts()
        item = {"id": facts["next_id"], "body": body, "user": user, "created_at": None}
        comment = self._made(Comment, item, "comments")
        facts["next_id"] += 1
        facts["comments"].setdefault(str(number), []).append(item)
        write_json_atomic(self.facts_file, facts)
        return comment
