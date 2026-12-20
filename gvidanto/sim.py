"""Pull requests without GitHub: the simulator behind the offline run.

It keeps what a pull request *is* (number, branches, title, body, state) in
one JSON file and takes what a pull request *points at* from the Git
repository at the moment of each call. A fix that is pushed to the same
branch therefore shows up as a new head commit of the same number, as it
does on GitHub. Nothing here contacts a network.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from gvidanto import proc
from gvidanto.errors import Conflict, GitError, NotFound, Unprocessable, UsageError, ValidationError
from gvidanto.github import PullRequest
from gvidanto.gitio import Git, is_branch_name
from gvidanto.textutil import read_json, write_json_atomic

SCHEMA = 1
#: The remote whose tracking refs stand for "what was pushed".
REMOTE = "origin"

_FILE_KEYS = {"schema", "next_number", "pulls"}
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


class SimGitHub:
    """An implementation of :class:`gvidanto.github.GitHub` on local files."""

    def __init__(self, data_file: Path, repo: Path, runner: proc.Runner = proc.run) -> None:
        self.data_file = Path(data_file)
        self.repo = Path(repo)
        self._git = Git(str(repo), runner=runner)
        #: Every call in order, with its arguments, for assertions.
        self.calls: list[tuple[str, dict[str, Any]]] = []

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
        return PullRequest(
            number=record["number"],
            state=record["state"],
            draft=record["draft"],
            merged=record["merged"],
            head_ref=record["head_ref"],
            head_sha=str(shas["head_ref"]),
            base_ref=record["base_ref"],
            base_sha=str(shas["base_ref"]),
            title=record["title"],
            body=record["body"],
            html_url=f"simulated://pulls/{record['number']}",
        )

    @staticmethod
    def _require_refs(head_ref: str, base_ref: str) -> None:
        for what, name in (("head", head_ref), ("base", base_ref)):
            if not is_branch_name(name):
                raise UsageError(f"not a valid {what} branch name: {name!r}")

    # -- the interface -------------------------------------------------------------

    def find_pull(self, head_ref: str, base_ref: str) -> PullRequest | None:
        self.calls.append(("find_pull", {"head_ref": head_ref, "base_ref": base_ref}))
        self._require_refs(head_ref, base_ref)
        for record in self._load()["pulls"]:
            if record["state"] == "open" and record["head_ref"] == head_ref and record["base_ref"] == base_ref:
                return self._view(record)
        return None

    def create_pull(self, head_ref: str, base_ref: str, title: str, body: str) -> PullRequest:
        self.calls.append(
            ("create_pull", {"head_ref": head_ref, "base_ref": base_ref, "title": title, "body": body})
        )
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
        return self._view(record)

    def update_pull(self, number: int, *, title: str | None = None, body: str | None = None) -> PullRequest:
        self.calls.append(("update_pull", {"number": number, "title": title, "body": body}))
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
        return self._view(record)

    def get_pull(self, number: int) -> PullRequest:
        self.calls.append(("get_pull", {"number": number}))
        return self._view(self._record(self._load(), number))
