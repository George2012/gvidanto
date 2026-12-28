"""Pull requests without GitHub: the interface and its simulator (P1-AC9; R-CYCLE-1)."""

from __future__ import annotations

import dataclasses
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence
from unittest import mock

import _support  # noqa: F401
from _support import git_args, is_git, real_git

from gvidanto import errors, github, proc, sim
from gvidanto.proc import Completed

#: Git settings that keep the user's and the machine's configuration out of a test.
ISOLATION = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}

PULL_KEYS = [
    "number", "state", "draft", "merged", "head_ref", "head_sha", "base_ref", "base_sha", "title", "body", "html_url",
]
#: Facts with a default: an implementation fills in what it observed.
PULL_OPTIONAL: dict[str, Any] = {
    "head_repo": None, "base_repo": None, "mergeable": None, "mergeable_state": "unknown", "merge_commit_sha": None,
    "author": None,
    "merged_by": None,
}
STORED_KEYS = ["base_ref", "body", "draft", "head_ref", "merged", "number", "state", "title"]
METHODS = [
    "automation", "branch_rules", "branch_sha", "compare", "create_comment", "create_pull", "find_pull", "get_pull",
    "list_check_runs", "list_comments", "list_jobs", "list_reviews", "list_statuses", "list_workflow_runs", "merge_pull",
    "repo_facts", "update_pull",
]


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def local(project: Path, branch: str) -> str:
    """Commit of a branch in the work tree of the project."""
    return real_git(project, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}").strip()


def pushed(origin: Path, branch: str) -> str:
    """Commit of a branch in the bare remote: what really was pushed."""
    return real_git(origin, f"--git-dir={origin}", "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}").strip()


def all_refs(repo: Path) -> str:
    options = [] if (repo / ".git").exists() else [f"--git-dir={repo}"]
    return real_git(repo, *options, "for-each-ref", "--format=%(refname) %(objectname)")


def build_project(base: Path) -> tuple[Path, Path]:
    """A bare remote and a project with one pushed commit on ``main``."""
    origin = base / "origin repo.git"
    project = base / "reports проект with space"
    origin.mkdir(parents=True)
    project.mkdir()
    real_git(origin, "init", "--quiet", "--bare", "--initial-branch=main")
    real_git(project, "init", "--quiet", "--initial-branch=main")
    write(project / "README.md", "reports\n")
    real_git(project, "add", "-A")
    real_git(project, "commit", "--quiet", "-m", "first")
    real_git(project, "remote", "add", "origin", str(origin))
    real_git(project, "push", "--quiet", "origin", "main")
    return origin, project


def commit(project: Path, name: str) -> str:
    """A new commit on the branch that is checked out."""
    write(project / name, f"content of {name}\n")
    real_git(project, "add", "-A")
    real_git(project, "commit", "--quiet", "-m", f"add {name}")
    return real_git(project, "rev-parse", "HEAD").strip()


def add_branch(project: Path, branch: str, *, push: bool = True) -> str:
    """A branch one commit ahead of ``main``; it stays checked out."""
    real_git(project, "checkout", "--quiet", "-b", branch, "main")
    sha = commit(project, branch.replace("/", "-") + ".txt")
    if push:
        real_git(project, "push", "--quiet", "origin", branch)
    return sha


def pull(
    number: int, head_ref: str, head_sha: str, base_sha: str, title: str, body: str, **other: Any
) -> dict[str, Any]:
    """The complete public form of a pull request, written out."""
    expected = {
        "number": number,
        "state": "open",
        "draft": False,
        "merged": False,
        "head_ref": head_ref,
        "head_sha": head_sha,
        "base_ref": "main",
        "base_sha": base_sha,
        "title": title,
        "body": body,
        "html_url": f"simulated://pulls/{number}",
    }
    expected.update(other)
    is_open = expected["state"] == "open"
    for key, value in {
        "head_repo": "simulated/project", "base_repo": "simulated/project", "mergeable": True if is_open else None,
        "mergeable_state": "clean" if is_open else "unknown", "merge_commit_sha": None, "author": "gvidanto-sim",
        "merged_by": None,
    }.items():
        expected.setdefault(key, value)
    return expected


def stored(number: int, head_ref: str, title: str, body: str, **other: Any) -> dict[str, Any]:
    """What the data file keeps of a pull request: no commit."""
    record = {
        "number": number,
        "state": "open",
        "draft": False,
        "merged": False,
        "head_ref": head_ref,
        "base_ref": "main",
        "title": title,
        "body": body,
    }
    record.update(other)
    return record


class Recorder:
    """The real runner; it records every command."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
        input: str | None = None,
    ) -> Completed:
        self.calls.append([str(part) for part in argv])
        return proc.run(argv, cwd=cwd, env=env, timeout=timeout, input=input)


# -- the interface ----------------------------------------------------------------


class PullRequestTest(unittest.TestCase):
    VALUES: dict[str, Any] = {
        "number": 7,
        "state": "open",
        "draft": False,
        "merged": False,
        "head_ref": "gvidanto/demo-1/p1",
        "head_sha": "a" * 40,
        "base_ref": "main",
        "base_sha": "b" * 40,
        "title": "P1: add the export",
        "body": "Adds the CSV export.\n",
        "html_url": "simulated://pulls/7",
    }

    def test_to_dict_has_exactly_the_documented_keys(self) -> None:
        found = github.PullRequest(**self.VALUES).to_dict()
        self.assertEqual(list(found), PULL_KEYS + list(PULL_OPTIONAL))
        self.assertEqual(found, {**self.VALUES, **PULL_OPTIONAL})
        self.assertEqual(json.loads(json.dumps(found)), {**self.VALUES, **PULL_OPTIONAL})

    def test_the_fields_are_the_documented_ones(self) -> None:
        self.assertEqual(
            [field.name for field in dataclasses.fields(github.PullRequest)], PULL_KEYS + list(PULL_OPTIONAL)
        )
        for missing in PULL_KEYS:
            values = {key: value for key, value in self.VALUES.items() if key != missing}
            with self.subTest(missing=missing):
                with self.assertRaises(TypeError):
                    github.PullRequest(**values)

    def test_an_observation_cannot_be_changed(self) -> None:
        observed = github.PullRequest(**self.VALUES)
        for name, value in (("head_sha", "c" * 40), ("state", "closed"), ("merged", True)):
            with self.subTest(name=name):
                with self.assertRaises(dataclasses.FrozenInstanceError):
                    setattr(observed, name, value)
        self.assertEqual(observed.to_dict(), {**self.VALUES, **PULL_OPTIONAL})
        changed = observed.to_dict()
        changed["title"] = "another"
        self.assertEqual(observed.title, "P1: add the export")

    def test_the_interface_names_its_operations(self) -> None:
        operations = sorted(name for name in vars(github.GitHub) if not name.startswith("_"))
        self.assertEqual(operations, METHODS)

    def test_the_simulator_is_an_implementation(self) -> None:
        hub = sim.SimGitHub(Path("no such directory") / "pulls.json", Path("no such project"))
        self.assertIsInstance(hub, github.GitHub)
        self.assertNotIsInstance(object(), github.GitHub)

        class Half:
            def find_pull(self, head_ref: str, base_ref: str) -> None:
                return None

        self.assertNotIsInstance(Half(), github.GitHub)


# -- the simulator on a repository that stays as it is ------------------------------


class Shared:
    """One remote and one project for the tests that only read them."""

    base: Path
    origin: Path
    project: Path
    main: str
    one: str
    two: str
    local_only: str
    ahead_pushed: str
    ahead_local: str


def setUpModule() -> None:
    isolation = mock.patch.dict(os.environ, ISOLATION)
    isolation.start()
    unittest.addModuleCleanup(isolation.stop)
    tmp = tempfile.TemporaryDirectory(prefix="gvidanto sim ")
    unittest.addModuleCleanup(tmp.cleanup)
    Shared.base = Path(tmp.name).resolve()
    Shared.origin, Shared.project = build_project(Shared.base / "shared")
    project = Shared.project
    Shared.main = local(project, "main")
    Shared.one = add_branch(project, "feature/one", push=False)
    Shared.two = add_branch(project, "feature/two", push=False)
    Shared.local_only = add_branch(project, "local-only", push=False)
    Shared.ahead_pushed = add_branch(project, "ahead", push=False)
    real_git(project, "branch", "empty", "main")
    real_git(project, "push", "--quiet", "origin", "feature/one", "feature/two", "ahead", "empty")
    Shared.ahead_local = commit(project, "ahead-more.txt")
    real_git(project, "checkout", "--quiet", "main")


class SimCase(unittest.TestCase):
    """A fresh data file below a directory that does not exist yet."""

    def setUp(self) -> None:
        self.origin, self.project = Shared.origin, Shared.project
        self.main, self.one, self.two = Shared.main, Shared.one, Shared.two
        self.scratch = Path(tempfile.mkdtemp(prefix="t", dir=Shared.base))
        self.data_dir = self.scratch / "sim data é"
        self.data_file = self.data_dir / "pulls.json"
        self.runner = Recorder()
        self.hub = sim.SimGitHub(self.data_file, self.project, runner=self.runner)

    def again(self) -> sim.SimGitHub:
        """A new object on the same file, as after a restart."""
        return sim.SimGitHub(self.data_file, self.project, runner=self.runner)

    def file(self) -> Any:
        return json.loads(self.data_file.read_bytes().decode("utf-8"))

    def reads(self) -> list[list[str]]:
        """The Git commands of the simulator, without the fixed prefix."""
        for call in self.runner.calls:
            self.assertTrue(is_git(call), call)
            self.assertEqual(call[1:3], ["-C", str(self.project)])
        return [git_args(call) for call in self.runner.calls]


class OracleTest(SimCase):
    def test_the_fixture_is_what_the_tests_assume(self) -> None:
        self.assertEqual(pushed(self.origin, "main"), self.main)
        self.assertEqual(pushed(self.origin, "feature/one"), self.one)
        self.assertEqual(pushed(self.origin, "feature/two"), self.two)
        self.assertEqual(pushed(self.origin, "ahead"), Shared.ahead_pushed)
        self.assertEqual(local(self.project, "ahead"), Shared.ahead_local)
        self.assertEqual(pushed(self.origin, "empty"), self.main)
        self.assertEqual(local(self.project, "local-only"), Shared.local_only)
        self.assertNotIn("refs/heads/local-only ", all_refs(self.origin))
        self.assertNotIn("refs/remotes/origin/local-only ", all_refs(self.project))
        self.assertEqual(
            len({self.main, self.one, self.two, Shared.local_only, Shared.ahead_pushed, Shared.ahead_local}), 6
        )


class CreateTest(SimCase):
    def test_the_first_pull_request_is_number_one(self) -> None:
        created = self.hub.create_pull("feature/one", "main", "Add the export", "Adds the CSV export.\n")
        self.assertIsInstance(created, github.PullRequest)
        self.assertEqual(
            created.to_dict(),
            pull(1, "feature/one", self.one, self.main, "Add the export", "Adds the CSV export.\n"),
        )
        self.assertEqual((created.state, created.draft, created.merged), ("open", False, False))

    def test_another_branch_gets_the_next_number(self) -> None:
        first = self.hub.create_pull("feature/one", "main", "Add the export", "")
        second = self.hub.create_pull("feature/two", "main", "Add the import", "Second body")
        self.assertEqual((first.number, second.number), (1, 2))
        self.assertEqual(second.to_dict(), pull(2, "feature/two", self.two, self.main, "Add the import", "Second body"))
        self.assertEqual(
            self.hub.get_pull(1).to_dict(), pull(1, "feature/one", self.one, self.main, "Add the export", "")
        )
        third = self.again().create_pull("ahead", "feature/one", "Third", "")
        self.assertEqual(
            third.to_dict(),
            pull(3, "ahead", Shared.ahead_pushed, self.one, "Third", "", base_ref="feature/one"),
        )

    def test_commits_come_from_the_remote_when_it_knows_the_branch(self) -> None:
        # ``ahead`` has a local commit that was never pushed; ``local-only`` was never pushed at all.
        ahead = self.hub.create_pull("ahead", "main", "Pushed part", "")
        self.assertEqual(ahead.head_sha, Shared.ahead_pushed)
        self.assertNotEqual(ahead.head_sha, local(self.project, "ahead"))
        only = self.hub.create_pull("local-only", "ahead", "Not pushed", "")
        self.assertEqual((only.head_sha, only.base_sha), (Shared.local_only, Shared.ahead_pushed))
        self.assertEqual(self.hub.get_pull(2).to_dict(), only.to_dict())

    def test_the_data_file_is_plain_json_without_commits(self) -> None:
        self.hub.create_pull("feature/one", "main", "Add the export", "Line one\nLine two · ü\n")
        self.hub.create_pull("feature/two", "main", "Add the import", "")
        raw = self.data_file.read_bytes()
        self.assertEqual(
            json.loads(raw.decode("utf-8")),
            {
                "schema": 1,
                "next_number": 3,
                "pulls": [
                    stored(1, "feature/one", "Add the export", "Line one\nLine two · ü\n"),
                    stored(2, "feature/two", "Add the import", ""),
                ],
            },
        )
        self.assertEqual(sorted(self.file()["pulls"][0]), STORED_KEYS)
        self.assertTrue(raw.endswith(b"}\n"))
        self.assertNotIn(b"\r", raw)
        for sha in (self.one, self.two, self.main):
            self.assertNotIn(sha.encode("ascii"), raw)
        # Nothing but the file itself: no temporary file is left next to it.
        self.assertEqual([path.name for path in self.data_dir.iterdir()], ["pulls.json"])

    def test_the_directory_of_the_data_file_appears_with_the_first_pull_request(self) -> None:
        self.assertFalse(self.data_dir.exists())
        self.assertIsNone(self.hub.find_pull("feature/one", "main"))
        with self.assertRaises(errors.NotFound):
            self.hub.get_pull(1)
        with self.assertRaises(errors.NotFound):
            self.hub.update_pull(1, title="Nothing there")
        with self.assertRaises(errors.Unprocessable):
            self.hub.create_pull("no-such-branch", "main", "Title", "")
        self.assertFalse(self.data_dir.exists())
        self.assertEqual([path.name for path in self.scratch.iterdir()], [])
        self.hub.create_pull("feature/one", "main", "Add the export", "")
        self.assertEqual([path.name for path in self.data_dir.iterdir()], ["pulls.json"])

    def test_a_second_pull_request_for_the_same_branch_is_a_conflict(self) -> None:
        self.hub.create_pull("feature/one", "main", "Add the export", "Body")
        self.hub.create_pull("feature/two", "main", "Add the import", "")
        before = self.data_file.read_bytes()
        for hub in (self.hub, self.again()):
            for base, title in (("main", "Add the export"), ("main", "Another title"), ("feature/two", "Other base")):
                with self.subTest(base=base, title=title):
                    with self.assertRaises(errors.Conflict) as caught:
                        hub.create_pull("feature/one", base, title, "Body")
                    self.assertEqual(caught.exception.detail, {"number": 1})
                    self.assertIn("#1", caught.exception.message)
                    self.assertEqual(self.data_file.read_bytes(), before)
        self.assertEqual([path.name for path in self.data_dir.iterdir()], ["pulls.json"])
        self.assertEqual(self.hub.get_pull(1).title, "Add the export")
        with self.assertRaises(errors.NotFound):
            self.hub.get_pull(3)

    def test_a_closed_pull_request_does_not_stand_in_the_way(self) -> None:
        closed = stored(1, "feature/one", "First try", "", state="closed")
        merged = stored(2, "feature/two", "Merged", "", state="closed", merged=True)
        write(self.data_file, json.dumps({"schema": 1, "next_number": 3, "pulls": [closed, merged]}))
        self.assertIsNone(self.hub.find_pull("feature/one", "main"))
        self.assertEqual((self.hub.get_pull(1).state, self.hub.get_pull(1).merged), ("closed", False))
        self.assertEqual((self.hub.get_pull(2).state, self.hub.get_pull(2).merged), ("closed", True))
        created = self.hub.create_pull("feature/one", "main", "Second try", "")
        self.assertEqual(created.to_dict(), pull(3, "feature/one", self.one, self.main, "Second try", ""))
        self.assertEqual(self.hub.find_pull("feature/one", "main"), created)
        self.assertEqual(
            self.file(),
            {"schema": 1, "next_number": 4, "pulls": [closed, merged, stored(3, "feature/one", "Second try", "")]},
        )

    def test_what_cannot_be_a_pull_request_is_refused_and_nothing_is_written(self) -> None:
        cases: tuple[tuple[type[Exception], tuple[Any, ...]], ...] = (
            # A branch that does not exist, or one without a commit of its own.
            (errors.Unprocessable, ("no-such-branch", "main", "Title", "")),
            (errors.Unprocessable, ("feature/one", "no-such-branch", "Title", "")),
            (errors.Unprocessable, ("empty", "main", "Title", "")),
            (errors.Unprocessable, ("main", "main", "Title", "")),
            # Names that are no branch names never reach Git.
            (errors.UsageError, ("", "main", "Title", "")),
            (errors.UsageError, ("feature/one", "", "Title", "")),
            (errors.UsageError, ("-feature", "main", "Title", "")),
            (errors.UsageError, ("feature/one", "--upload-pack=x", "Title", "")),
            (errors.UsageError, ("feature one", "main", "Title", "")),
            (errors.UsageError, ("feature/one", "main..feature/one", "Title", "")),
            (errors.UsageError, ("feature/one:main", "main", "Title", "")),
            (errors.UsageError, ("../feature/one", "main", "Title", "")),
            (errors.UsageError, ("feature/one\n", "main", "Title", "")),
            (errors.UsageError, (None, "main", "Title", "")),
            (errors.UsageError, ("feature/one", 5, "Title", "")),
            # A pull request needs a title; the body is text.
            (errors.UsageError, ("feature/one", "main", "", "")),
            (errors.UsageError, ("feature/one", "main", "   ", "")),
            (errors.UsageError, ("feature/one", "main", None, "")),
            (errors.UsageError, ("feature/one", "main", 5, "")),
            (errors.UsageError, ("feature/one", "main", "Title", None)),
            (errors.UsageError, ("feature/one", "main", "Title", 5)),
        )
        for expected, arguments in cases:
            self.runner.calls.clear()
            with self.subTest(arguments=arguments):
                with self.assertRaises(expected):
                    self.hub.create_pull(*arguments)
                self.assertFalse(self.data_dir.exists())
                if expected is errors.UsageError:
                    self.assertEqual(self.runner.calls, [])
                for args in self.reads():
                    self.assertEqual(args[:3], ["rev-parse", "--verify", "--quiet"])
        self.assertEqual(self.hub.create_pull("feature/one", "main", "Title", "").number, 1)

    def test_a_refusal_after_the_first_pull_request_changes_no_byte(self) -> None:
        self.hub.create_pull("feature/one", "main", "Add the export", "")
        before = self.data_file.read_bytes()
        for expected, arguments in (
            (errors.Unprocessable, ("no-such-branch", "main", "Title", "")),
            (errors.Unprocessable, ("empty", "main", "Title", "")),
            (errors.UsageError, ("feature/two", "main", "", "")),
            (errors.UsageError, ("feature/two", "a b", "Title", "")),
            (errors.Conflict, ("feature/one", "main", "Title", "")),
        ):
            with self.subTest(arguments=arguments):
                with self.assertRaises(expected):
                    self.hub.create_pull(*arguments)
                self.assertEqual(self.data_file.read_bytes(), before)
        self.assertEqual(self.hub.create_pull("feature/two", "main", "Add the import", "").number, 2)


class FindTest(SimCase):
    def test_the_open_pull_request_is_found_by_head_and_base(self) -> None:
        self.assertIsNone(self.hub.find_pull("feature/one", "main"))
        created = self.hub.create_pull("feature/one", "main", "Add the export", "Body")
        other = self.hub.create_pull("feature/two", "feature/one", "Stacked", "")
        found = self.hub.find_pull("feature/one", "main")
        self.assertEqual(found, created)
        assert found is not None
        self.assertEqual(found.to_dict(), pull(1, "feature/one", self.one, self.main, "Add the export", "Body"))
        self.assertEqual(self.hub.find_pull("feature/two", "feature/one"), other)
        self.assertEqual(self.again().find_pull("feature/one", "main"), created)

    def test_a_closed_pull_request_is_found_only_when_asked(self) -> None:
        created = self.hub.create_pull("feature/one", "main", "Add the export", "Body")
        self.hub.set_pull(created.number, state="closed")
        self.assertIsNone(self.hub.find_pull("feature/one", "main"))
        found = self.hub.find_pull("feature/one", "main", closed=True)
        assert found is not None
        self.assertEqual((found.number, found.state), (created.number, "closed"))

    def test_another_base_or_an_unknown_branch_finds_nothing(self) -> None:
        self.hub.create_pull("feature/one", "main", "Add the export", "")
        self.hub.create_pull("feature/two", "feature/one", "Stacked", "")
        before = self.data_file.read_bytes()
        for head, base in (
            ("feature/one", "feature/two"),
            ("feature/one", "empty"),
            ("feature/one", "no-such-branch"),
            ("feature/two", "main"),
            ("main", "feature/one"),
            ("no-such-branch", "main"),
            ("local-only", "main"),
            ("feature/on", "main"),
            ("feature/one", "mai"),
            ("Feature/One", "main"),
        ):
            with self.subTest(head=head, base=base):
                self.assertIsNone(self.hub.find_pull(head, base))
        self.assertEqual(self.data_file.read_bytes(), before)

    def test_a_name_that_is_no_branch_name_is_an_error(self) -> None:
        self.hub.create_pull("feature/one", "main", "Add the export", "")
        self.runner.calls.clear()
        for head, base in (("", "main"), ("feature/one", ""), ("-x", "main"), ("feature/one", "a b"), (None, "main")):
            with self.subTest(head=head, base=base):
                with self.assertRaises(errors.UsageError):
                    self.hub.find_pull(head, base)  # type: ignore[arg-type]
        self.assertEqual(self.runner.calls, [])


class UpdateTest(SimCase):
    def setUp(self) -> None:
        super().setUp()
        self.hub.create_pull("feature/one", "main", "Add the export", "First body")
        self.hub.create_pull("feature/two", "main", "Add the import", "Other body")
        self.untouched = stored(2, "feature/two", "Add the import", "Other body")

    def expect_file(self, title: str, body: str) -> None:
        self.assertEqual(
            self.file(),
            {"schema": 1, "next_number": 3, "pulls": [stored(1, "feature/one", title, body), self.untouched]},
        )

    def test_only_the_title_and_the_body_change(self) -> None:
        changed = self.hub.update_pull(1, title="Add the CSV export")
        self.assertEqual(
            changed.to_dict(), pull(1, "feature/one", self.one, self.main, "Add the CSV export", "First body")
        )
        self.expect_file("Add the CSV export", "First body")
        changed = self.hub.update_pull(1, body="Second body\n")
        self.assertEqual(
            changed.to_dict(), pull(1, "feature/one", self.one, self.main, "Add the CSV export", "Second body\n")
        )
        self.expect_file("Add the CSV export", "Second body\n")
        changed = self.hub.update_pull(1, title="Third title", body="")
        self.assertEqual(changed.to_dict(), pull(1, "feature/one", self.one, self.main, "Third title", ""))
        self.expect_file("Third title", "")
        self.assertEqual(self.again().get_pull(1), changed)
        self.assertEqual(
            self.hub.get_pull(2).to_dict(), pull(2, "feature/two", self.two, self.main, "Add the import", "Other body")
        )
        self.assertEqual([path.name for path in self.data_dir.iterdir()], ["pulls.json"])

    def test_an_update_without_a_change_writes_nothing(self) -> None:
        before = self.data_file.read_bytes()
        with mock.patch("os.replace", side_effect=AssertionError("the data file was written")):
            for options in ({}, {"title": None, "body": None}, {"title": "Add the export"}, {"body": "First body"}):
                with self.subTest(options=options):
                    same = self.hub.update_pull(1, **options)
                    self.assertEqual(
                        same.to_dict(), pull(1, "feature/one", self.one, self.main, "Add the export", "First body")
                    )
        self.assertEqual(self.data_file.read_bytes(), before)
        self.assertEqual([path.name for path in self.data_dir.iterdir()], ["pulls.json"])

    def test_an_unknown_number_is_not_found(self) -> None:
        before = self.data_file.read_bytes()
        for number in (3, 99, 10 ** 9):
            with self.subTest(number=number):
                with self.assertRaises(errors.NotFound) as caught:
                    self.hub.update_pull(number, title="New title", body="New body")
                self.assertIn(f"#{number}", caught.exception.message)
                with self.assertRaises(errors.NotFound):
                    self.hub.get_pull(number)
        self.assertEqual(errors.NotFound.code, "GITHUB_NOT_FOUND")
        self.assertEqual(self.data_file.read_bytes(), before)

    def test_what_is_no_number_or_no_text_is_refused(self) -> None:
        before = self.data_file.read_bytes()
        for number in (0, -1, True, False, "1", 1.0, None, [1]):
            with self.subTest(number=number):
                with self.assertRaises(errors.UsageError):
                    self.hub.update_pull(number, title="New title")  # type: ignore[arg-type]
                with self.assertRaises(errors.UsageError):
                    self.hub.get_pull(number)  # type: ignore[arg-type]
        for options in ({"title": ""}, {"title": "  \n"}, {"title": 5}, {"body": 5}, {"title": "Good", "body": b"x"}):
            with self.subTest(options=options):
                with self.assertRaises(errors.UsageError):
                    self.hub.update_pull(1, **options)  # type: ignore[arg-type]
        self.assertEqual(self.data_file.read_bytes(), before)
        self.assertEqual(self.hub.get_pull(1).title, "Add the export")


class StorageTest(SimCase):
    def test_a_new_object_sees_what_an_earlier_one_stored(self) -> None:
        first = self.hub.create_pull("feature/one", "main", "Add the export", "Body")
        self.hub.update_pull(1, body="Changed body")
        later = self.again()
        self.assertEqual(later.calls, [])
        self.assertEqual(
            later.get_pull(1).to_dict(), pull(1, "feature/one", self.one, self.main, "Add the export", "Changed body")
        )
        self.assertEqual(later.get_pull(1).number, first.number)
        self.assertEqual(later.find_pull("feature/one", "main"), later.get_pull(1))
        with self.assertRaises(errors.Conflict):
            later.create_pull("feature/one", "main", "Again", "")
        self.assertEqual(later.create_pull("feature/two", "main", "Add the import", "").number, 2)
        self.assertEqual(self.hub.get_pull(2).head_sha, self.two)
        self.assertEqual(self.again().create_pull("ahead", "main", "Third", "").number, 3)

    def test_two_data_files_are_two_worlds(self) -> None:
        self.hub.create_pull("feature/one", "main", "Add the export", "")
        # Without a runner of the test: the real one is the default.
        other = sim.SimGitHub(self.scratch / "other" / "pulls.json", self.project)
        self.assertIsNone(other.find_pull("feature/one", "main"))
        self.assertEqual(other.create_pull("feature/one", "main", "Elsewhere", "").number, 1)
        self.assertEqual(self.hub.get_pull(1).title, "Add the export")

    def test_a_write_that_fails_keeps_the_old_file(self) -> None:
        self.hub.create_pull("feature/one", "main", "Add the export", "Body")
        before = self.data_file.read_bytes()
        with mock.patch("os.replace", side_effect=OSError("the disk is full")):
            with self.assertRaises(OSError):
                self.hub.create_pull("feature/two", "main", "Add the import", "")
            with self.assertRaises(OSError):
                self.hub.update_pull(1, title="Half written")
        self.assertEqual(self.data_file.read_bytes(), before)
        fresh = self.again()
        self.assertEqual(fresh.get_pull(1).title, "Add the export")
        self.assertIsNone(fresh.find_pull("feature/two", "main"))
        self.assertEqual(fresh.create_pull("feature/two", "main", "Add the import", "").number, 2)

    def test_a_damaged_file_is_reported_and_never_repaired(self) -> None:
        good = stored(1, "feature/one", "Add the export", "")
        damaged: tuple[Any, ...] = (
            "",
            "not json",
            "{",
            [],
            [good],
            {},
            {"schema": 1, "next_number": 2},
            {"schema": 1, "pulls": [good]},
            {"next_number": 2, "pulls": [good]},
            {"schema": 1, "next_number": 2, "pulls": [good], "extra": 1},
            {"schema": 2, "next_number": 2, "pulls": [good]},
            {"schema": "1", "next_number": 2, "pulls": [good]},
            {"schema": 1, "next_number": 0, "pulls": []},
            {"schema": 1, "next_number": "2", "pulls": [good]},
            {"schema": 1, "next_number": True, "pulls": []},
            {"schema": 1, "next_number": 2, "pulls": {"1": good}},
            {"schema": 1, "next_number": 2, "pulls": [good, "second"]},
            {"schema": 1, "next_number": 2, "pulls": [{key: value for key, value in good.items() if key != "title"}]},
            {"schema": 1, "next_number": 2, "pulls": [{**good, "head_sha": self.one}]},
            {"schema": 1, "next_number": 2, "pulls": [{**good, "state": "merged"}]},
            {"schema": 1, "next_number": 2, "pulls": [{**good, "number": 0}]},
            {"schema": 1, "next_number": 2, "pulls": [{**good, "number": True}]},
            {"schema": 1, "next_number": 2, "pulls": [{**good, "number": "1"}]},
            {"schema": 1, "next_number": 2, "pulls": [{**good, "draft": "no"}]},
            {"schema": 1, "next_number": 2, "pulls": [{**good, "merged": 0}]},
            {"schema": 1, "next_number": 2, "pulls": [{**good, "title": 5}]},
            {"schema": 1, "next_number": 2, "pulls": [{**good, "body": None}]},
            {"schema": 1, "next_number": 2, "pulls": [{**good, "head_ref": ["feature/one"]}]},
        )
        for content in damaged:
            text = content if isinstance(content, str) else json.dumps(content)
            write(self.data_file, text)
            before = self.data_file.read_bytes()
            calls = (
                lambda: self.hub.find_pull("feature/one", "main"),
                lambda: self.hub.create_pull("feature/two", "main", "Add the import", ""),
                lambda: self.hub.update_pull(1, title="New title"),
                lambda: self.hub.get_pull(1),
            )
            for name, call in zip(("find_pull", "create_pull", "update_pull", "get_pull"), calls):
                with self.subTest(content=text[:70], call=name):
                    with self.assertRaises(errors.ValidationError):
                        call()
                    self.assertEqual(self.data_file.read_bytes(), before)
        self.assertEqual([path.name for path in self.data_dir.iterdir()], ["pulls.json"])
        # The same file without the damage is read.
        write(self.data_file, json.dumps({"schema": 1, "next_number": 2, "pulls": [good]}))
        self.assertEqual(
            self.hub.get_pull(1).to_dict(), pull(1, "feature/one", self.one, self.main, "Add the export", "")
        )

    def test_a_file_that_is_no_utf_8_text_is_reported(self) -> None:
        self.data_dir.mkdir()
        self.data_file.write_bytes(b"\xff\xfe{}")
        with self.assertRaises(errors.ValidationError):
            self.hub.get_pull(1)
        self.assertEqual(self.data_file.read_bytes(), b"\xff\xfe{}")


class CallsTest(SimCase):
    def test_every_call_is_recorded_in_order_with_its_arguments(self) -> None:
        self.assertEqual(self.hub.calls, [])
        self.hub.find_pull("feature/one", "main")
        self.hub.create_pull("feature/one", "main", "Add the export", "Body")
        self.hub.get_pull(1)
        self.hub.update_pull(1, title="Add the CSV export")
        self.hub.update_pull(1, body="New body")
        self.hub.update_pull(1)
        with self.assertRaises(errors.Conflict):
            self.hub.create_pull("feature/one", "main", "Again", "")
        with self.assertRaises(errors.NotFound):
            self.hub.get_pull(7)
        with self.assertRaises(errors.UsageError):
            self.hub.find_pull("a b", "main")
        self.hub.find_pull("feature/one", "main")
        self.assertEqual(
            self.hub.calls,
            [
                ("find_pull", {"head_ref": "feature/one", "base_ref": "main"}),
                (
                    "create_pull",
                    {"head_ref": "feature/one", "base_ref": "main", "title": "Add the export", "body": "Body"},
                ),
                ("get_pull", {"number": 1}),
                ("update_pull", {"number": 1, "title": "Add the CSV export", "body": None}),
                ("update_pull", {"number": 1, "title": None, "body": "New body"}),
                ("update_pull", {"number": 1, "title": None, "body": None}),
                ("create_pull", {"head_ref": "feature/one", "base_ref": "main", "title": "Again", "body": ""}),
                ("get_pull", {"number": 7}),
                ("find_pull", {"head_ref": "a b", "base_ref": "main"}),
                ("find_pull", {"head_ref": "feature/one", "base_ref": "main"}),
            ],
        )
        self.assertEqual(self.again().calls, [])

    def test_the_repository_is_only_read(self) -> None:
        before = (all_refs(self.project), all_refs(self.origin), real_git(self.project, "symbolic-ref", "HEAD"))
        self.hub.create_pull("feature/one", "main", "Add the export", "")
        self.assertEqual(
            sorted(self.reads()),
            [
                ["rev-parse", "--verify", "--quiet", "refs/remotes/origin/feature/one^{commit}"],
                ["rev-parse", "--verify", "--quiet", "refs/remotes/origin/feature/one^{commit}"],
                ["rev-parse", "--verify", "--quiet", "refs/remotes/origin/main^{commit}"],
                ["rev-parse", "--verify", "--quiet", "refs/remotes/origin/main^{commit}"],
            ],
        )
        self.runner.calls.clear()
        self.hub.create_pull("local-only", "main", "Not pushed", "")
        self.hub.get_pull(2)
        self.hub.find_pull("local-only", "main")
        self.hub.update_pull(2, title="Still not pushed")
        self.assertEqual(
            {tuple(args) for args in self.reads()},
            {
                ("rev-parse", "--verify", "--quiet", "refs/remotes/origin/local-only^{commit}"),
                ("rev-parse", "--verify", "--quiet", "refs/heads/local-only^{commit}"),
                ("rev-parse", "--verify", "--quiet", "refs/remotes/origin/main^{commit}"),
            },
        )
        self.runner.calls.clear()
        self.assertIsNone(self.hub.find_pull("feature/two", "main"))
        with self.assertRaises(errors.NotFound):
            self.hub.get_pull(9)
        self.assertEqual(self.runner.calls, [])
        after = (all_refs(self.project), all_refs(self.origin), real_git(self.project, "symbolic-ref", "HEAD"))
        self.assertEqual(after, before)


# -- the simulator while the branches move ---------------------------------------------


class MovingBranchTest(unittest.TestCase):
    """Its own remote and project: these tests push, and delete a branch."""

    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="m", dir=Shared.base))
        self.origin, self.project = build_project(self.base)
        self.main = local(self.project, "main")
        self.fix = add_branch(self.project, "gvidanto/demo-1/p1")
        self.data_file = self.base / "sim data é" / "pulls.json"
        self.hub = sim.SimGitHub(self.data_file, self.project, runner=Recorder())
        self.created = self.hub.create_pull("gvidanto/demo-1/p1", "main", "P1: fix the totals", "Body")
        self.stored = self.data_file.read_bytes()

    def test_a_pushed_fix_is_the_new_head_of_the_same_number(self) -> None:
        self.assertEqual(
            self.created.to_dict(), pull(1, "gvidanto/demo-1/p1", self.fix, self.main, "P1: fix the totals", "Body")
        )
        newer = commit(self.project, "regression test.txt")
        self.assertNotEqual(newer, self.fix)
        # Committed but not pushed: the pull request still points at what the remote has.
        self.assertEqual(pushed(self.origin, "gvidanto/demo-1/p1"), self.fix)
        self.assertEqual(self.hub.get_pull(1).head_sha, self.fix)
        real_git(self.project, "push", "--quiet", "origin", "gvidanto/demo-1/p1")
        self.assertEqual(pushed(self.origin, "gvidanto/demo-1/p1"), newer)
        expected = pull(1, "gvidanto/demo-1/p1", newer, self.main, "P1: fix the totals", "Body")
        self.assertEqual(self.hub.get_pull(1).to_dict(), expected)
        found = self.hub.find_pull("gvidanto/demo-1/p1", "main")
        assert found is not None
        self.assertEqual(found.to_dict(), expected)
        self.assertEqual(self.hub.update_pull(1, body="Body, second round").head_sha, newer)
        fresh = sim.SimGitHub(self.data_file, self.project, runner=Recorder())
        self.assertEqual((fresh.get_pull(1).number, fresh.get_pull(1).head_sha), (1, newer))
        with self.assertRaises(errors.Conflict):
            self.hub.create_pull("gvidanto/demo-1/p1", "main", "P1: fix the totals", "Body")
        with self.assertRaises(errors.NotFound):
            self.hub.get_pull(2)
        # The object handed out earlier is an observation of its moment.
        self.assertEqual(self.created.head_sha, self.fix)

    def test_a_moved_branch_is_read_from_git_and_never_written_to_the_data_file(self) -> None:
        newer = commit(self.project, "regression test.txt")
        real_git(self.project, "checkout", "--quiet", "main")
        moved = commit(self.project, "merged elsewhere.txt")
        with mock.patch("os.replace", side_effect=AssertionError("the data file was written")):
            seen = self.hub.get_pull(1)
            self.assertEqual((seen.number, seen.head_sha, seen.base_sha), (1, self.fix, self.main))
            real_git(self.project, "push", "--quiet", "origin", "gvidanto/demo-1/p1", "main")
            seen = self.hub.get_pull(1)
            self.assertEqual((seen.number, seen.head_sha, seen.base_sha), (1, newer, moved))
            self.assertEqual(self.hub.find_pull("gvidanto/demo-1/p1", "main"), seen)
        self.assertEqual((pushed(self.origin, "gvidanto/demo-1/p1"), pushed(self.origin, "main")), (newer, moved))
        self.assertEqual(self.data_file.read_bytes(), self.stored)

    def test_a_branch_that_is_gone_is_an_error_and_not_a_guess(self) -> None:
        real_git(self.project, "checkout", "--quiet", "main")
        real_git(self.project, "branch", "-D", "gvidanto/demo-1/p1")
        # The remote still has it.
        self.assertEqual(self.hub.get_pull(1).head_sha, self.fix)
        real_git(self.project, "update-ref", "-d", "refs/remotes/origin/gvidanto/demo-1/p1")
        for call in (lambda: self.hub.get_pull(1), lambda: self.hub.find_pull("gvidanto/demo-1/p1", "main")):
            with self.assertRaises(errors.GitError) as caught:
                call()
            self.assertIn("gvidanto/demo-1/p1", caught.exception.message)
        self.assertEqual(self.data_file.read_bytes(), self.stored)



class MergeTest(unittest.TestCase):
    """P3-AC1: the simulator merges for real into its origin, for each of GitHub's three methods."""

    BRANCH = "gvidanto/demo-1/p1"

    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="g", dir=Shared.base))
        self.origin, self.project = build_project(self.base)
        self.main = local(self.project, "main")
        real_git(self.project, "checkout", "--quiet", "-b", self.BRANCH, "main")
        commit(self.project, "export.txt")
        self.head = commit(self.project, "export test.txt")
        real_git(self.project, "push", "--quiet", "origin", self.BRANCH)
        real_git(self.project, "checkout", "--quiet", "main")
        self.data_file = self.base / "sim data" / "pulls.json"
        self.hub = sim.SimGitHub(self.data_file, self.project, runner=Recorder())
        self.hub.create_pull(self.BRANCH, "main", "P1: add the export", "Adds the export.")
        self.user_side = (real_git(self.project, "symbolic-ref", "HEAD"), local(self.project, "main"),
                          real_git(self.project, "status", "--porcelain"))

    def assert_user_checkout_untouched(self) -> None:
        self.assertEqual((real_git(self.project, "symbolic-ref", "HEAD"), local(self.project, "main"),
                          real_git(self.project, "status", "--porcelain")), self.user_side)

    def test_each_method_puts_the_reviewed_work_on_the_target(self) -> None:
        for method in ("merge", "squash", "rebase"):
            with self.subTest(method=method):
                self.setUp()
                result = self.hub.merge_pull(1, sha=self.head, method=method)
                self.assertTrue(result.merged)
                tip = pushed(self.origin, "main")
                self.assertEqual(result.sha, tip)
                self.assertNotEqual(tip, self.main)
                tree = real_git(self.origin, f"--git-dir={self.origin}", "ls-tree", "--name-only", tip).splitlines()
                self.assertEqual(sorted(tree), ["README.md", "export test.txt", "export.txt"])
                parents = real_git(self.origin, f"--git-dir={self.origin}", "rev-list", "--parents", "-n", "1",
                                   tip).split()[1:]
                if method == "merge":
                    self.assertEqual(parents, [self.main, self.head])
                elif method == "squash":
                    self.assertEqual(parents, [self.main])
                else:
                    count = real_git(self.origin, f"--git-dir={self.origin}", "rev-list", "--count",
                                     f"{self.main}..{tip}").strip()
                    self.assertEqual(count, "2")
                    self.assertNotEqual(tip, self.head)
                seen = self.hub.get_pull(1)
                self.assertEqual((seen.state, seen.merged, seen.merge_commit_sha, seen.head_sha),
                                 ("closed", True, tip, self.head))
                # The project's view of the origin follows, and nothing of the user's checkout moved.
                self.assertEqual(real_git(self.project, "rev-parse", "refs/remotes/origin/main").strip(), tip)
                self.assert_user_checkout_untouched()
                self.assertEqual(sorted(path.name for path in self.data_file.parent.iterdir()),
                                 ["facts.json", "pulls.json"])

    def test_the_user_s_global_and_system_configuration_do_not_reach_the_merge(self) -> None:
        """Review of P3, F12 (D-062): the simulator's clone reads no configuration of the user or the machine."""
        config = self.base / "user.gitconfig"
        config.write_text("[i18n]\n\tcommitEncoding = ISO-8859-1\n", encoding="utf-8")
        for method in ("merge", "squash"):
            with self.subTest(method=method):
                self.setUp()
                with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config)}):
                    result = self.hub.merge_pull(1, sha=self.head, method=method)
                raw = real_git(self.origin, f"--git-dir={self.origin}", "cat-file", "commit", result.sha)
                headers = raw.split("\n\n", 1)[0].splitlines()
                self.assertFalse([line for line in headers if line.startswith("encoding")], headers)
                self.assertIn(f"author {sim.MERGER_NAME} <{sim.MERGER_EMAIL}>", raw)

    def test_a_moved_head_is_a_conflict_and_nothing_is_merged(self) -> None:
        with self.assertRaises(errors.Conflict) as caught:
            self.hub.merge_pull(1, sha=self.main, method="squash")
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(pushed(self.origin, "main"), self.main)
        self.assertEqual(self.hub.get_pull(1).state, "open")

    def test_what_github_would_not_merge_is_refused_with_405(self) -> None:
        self.hub.set_repo(allow_rebase_merge=False)
        with self.assertRaises(errors.NotMergeable):
            self.hub.merge_pull(1, sha=self.head, method="rebase")
        self.hub.set_pull(1, mergeable=False, mergeable_state="dirty")
        with self.assertRaises(errors.NotMergeable):
            self.hub.merge_pull(1, sha=self.head, method="merge")
        self.hub.set_pull(1, mergeable=True, state="closed")
        with self.assertRaises(errors.NotMergeable):
            self.hub.merge_pull(1, sha=self.head, method="merge")
        self.assertEqual(pushed(self.origin, "main"), self.main)

    def test_a_conflict_in_the_files_is_not_mergeable_and_leaves_nothing_behind(self) -> None:
        write(self.project / "export.txt", "another content\n")
        real_git(self.project, "add", "-A")
        real_git(self.project, "commit", "--quiet", "-m", "conflicting change")
        real_git(self.project, "push", "--quiet", "origin", "main")
        moved = pushed(self.origin, "main")
        for method in ("merge", "squash", "rebase"):
            with self.subTest(method=method), self.assertRaises(errors.NotMergeable):
                self.hub.merge_pull(1, sha=self.head, method=method)
        self.assertEqual(pushed(self.origin, "main"), moved)
        self.assertEqual(self.hub.get_pull(1).state, "open")
        self.assertEqual(sorted(path.name for path in self.data_file.parent.iterdir()), ["pulls.json"])

    def test_a_lost_answer_leaves_the_merge_and_a_timeout_before_it_leaves_none(self) -> None:
        self.hub.fail("merge_pull", errors.TransportError("timed out"))
        with self.assertRaises(errors.TransportError):
            self.hub.merge_pull(1, sha=self.head, method="squash")
        self.assertEqual(pushed(self.origin, "main"), self.main)
        self.hub.fail("merge_pull", errors.TransportError("no answer"), after=True)
        with self.assertRaises(errors.TransportError):
            self.hub.merge_pull(1, sha=self.head, method="squash")
        seen = self.hub.get_pull(1)
        self.assertTrue(seen.merged)
        self.assertEqual(seen.merge_commit_sha, pushed(self.origin, "main"))
        # A second merge of the same pull request is refused, never made twice.
        with self.assertRaises(errors.NotMergeable):
            self.hub.merge_pull(1, sha=self.head, method="squash")

    def test_without_an_origin_directory_nothing_can_be_merged(self) -> None:
        real_git(self.project, "remote", "set-url", "origin", "https://github.com/example/reports.git")
        real_git(self.project, "remote", "set-url", "--push", "origin", str(self.origin))
        with self.assertRaises(errors.Unprocessable):
            self.hub.merge_pull(1, sha=self.head, method="merge")

    def test_what_is_no_merge_sends_nothing(self) -> None:
        for sha, method in ((self.head[:12], "merge"), (self.head, "fast-forward")):
            with self.subTest(method=method), self.assertRaises(errors.UsageError):
                self.hub.merge_pull(1, sha=sha, method=method)
        with self.assertRaises(errors.NotFound):
            self.hub.merge_pull(9, sha=self.head, method="merge")
        self.assertEqual(pushed(self.origin, "main"), self.main)


# -- what a run can observe on GitHub beyond the pull request itself --------------------


class FactsTest(SimCase):
    def setUp(self) -> None:
        super().setUp()
        self.hub.create_pull("feature/one", "main", "Add the export", "")
        self.facts_file = self.data_dir / "facts.json"

    def test_nothing_was_set_so_nothing_is_there_and_nothing_is_demanded(self) -> None:
        self.assertEqual(self.hub.list_check_runs(self.one), [])
        self.assertEqual(self.hub.list_statuses(self.one), [])
        rules = self.hub.branch_rules("main")
        self.assertTrue(rules.complete)
        self.assertEqual((rules.branch, rules.required_checks, rules.required_approvals), ("main", (), 0))
        self.assertEqual(self.hub.automation(), github.Automation())
        self.assertEqual((self.hub.list_reviews(1), self.hub.list_comments(1)), ([], []))
        facts = self.hub.repo_facts()
        self.assertEqual((facts.full_name, facts.default_branch, facts.private), ("simulated/project", "main", True))
        self.assertEqual(self.hub.branch_sha("feature/one"), self.one)
        self.assertIsNone(self.hub.branch_sha("no-such-branch"))
        # Reading creates no file.
        self.assertEqual([path.name for path in self.data_dir.iterdir()], ["pulls.json"])

    def test_check_runs_belong_to_one_commit_and_none_replaces_another(self) -> None:
        self.hub.set_check_runs(self.one, [
            {"name": "tests", "conclusion": "failure"},
            {"name": "tests"},
            {"name": "lint", "status": "in_progress", "conclusion": None},
            {"name": "tests", "conclusion": "failure", "app_id": 99},
        ])
        found = self.again().list_check_runs(self.one)
        self.assertEqual(
            [(run.name, run.status, run.conclusion, run.app_id, run.head_sha) for run in found],
            [("lint", "in_progress", None, None, self.one), ("tests", "completed", "failure", None, self.one),
             ("tests", "completed", "success", None, self.one),
             ("tests", "completed", "failure", 99, self.one)],
        )
        self.assertEqual(self.hub.list_check_runs(self.two), [])
        for bad in ("main", "feature/one", self.one[:12], ""):
            with self.subTest(bad=bad), self.assertRaises(errors.UsageError):
                self.hub.list_check_runs(bad)

    def test_statuses_rules_and_automation_are_read_back_by_a_new_object(self) -> None:
        self.hub.set_statuses(self.one, [{"context": "ci/build", "state": "pending"}, {"context": "ci/build", "state": "success"}])
        self.assertEqual([(status.context, status.state) for status in self.again().list_statuses(self.one)],
                         [("ci/build", "success")])
        self.hub.set_rules("main", required_checks=[github.RequiredCheck("tests", 5), {"context": "lint"}],
                           required_approvals=1, unknown=["code_scanning"], required_deployments=["staging"])
        rules = self.again().branch_rules("main")
        self.assertEqual(rules.required_checks, (github.RequiredCheck("tests", 5), github.RequiredCheck("lint", None)))
        self.assertEqual((rules.required_approvals, rules.unknown, rules.required_deployments, rules.complete),
                         (1, ("code_scanning",), ("staging",), False))
        self.assertTrue(self.hub.branch_rules("feature/one").complete)
        self.hub.set_automation(workflows=["CI"], environments=["production"], deployments=True)
        self.assertEqual(self.again().automation(), github.Automation(("CI",), ("production",), True))
        self.hub.set_repo(private=False, full_name="octo/demo")
        self.assertEqual((self.again().repo_facts().private, self.hub.get_pull(1).base_repo), (False, "octo/demo"))

    def test_what_is_not_a_fact_is_refused_and_nothing_is_stored(self) -> None:
        self.hub.set_rules("main", required_approvals=1)
        before = self.facts_file.read_bytes()
        refused = (
            lambda: self.hub.set_statuses("main", []),
            lambda: self.hub.set_statuses(self.one, [{"context": "x", "state": "approved"}]),
            lambda: self.hub.set_statuses(self.one, [{"context": 5, "state": "success"}]),
            lambda: self.hub.set_check_runs(self.one, [{"name": "tests", "verdict": "fine"}]),
            lambda: self.hub.set_check_runs(self.one, [{"name": None}]),
            lambda: self.hub.set_rules("main", no_such_rule=True),
            lambda: self.hub.set_rules("main", required_approvals="2"),
            lambda: self.hub.set_rules("ma in", required_approvals=1),
            lambda: self.hub.set_repo(private="no"),
            lambda: self.hub.add_review(1, "LGTM"),
            lambda: self.hub.add_review(9, "APPROVED"),
        )
        for index, call in enumerate(refused):
            with self.subTest(index=index), self.assertRaises((errors.UsageError, errors.ValidationError, errors.NotFound)):
                call()
            self.assertEqual(self.facts_file.read_bytes(), before)

    def test_a_comment_is_text_and_a_review_is_a_state(self) -> None:
        comment = self.hub.create_comment(1, "Looks fine. APPROVED")
        self.hub.add_review(1, "APPROVED", user="someone", commit_id=self.one)
        self.assertEqual([(item.id, item.body, item.user) for item in self.again().list_comments(1)],
                         [(comment.id, "Looks fine. APPROVED", "gvidanto-sim")])
        self.assertEqual([(item.state, item.user, item.commit_id) for item in self.hub.list_reviews(1)],
                         [("APPROVED", "someone", self.one)])
        with self.assertRaises(errors.NotFound):
            self.hub.create_comment(9, "x")
        with self.assertRaises(errors.UsageError):
            self.hub.create_comment(1, "  ")
        self.assertEqual(len(self.hub.list_comments(1)), 1)

    def test_a_pull_request_can_be_marked_closed_merged_or_unmergeable(self) -> None:
        self.hub.set_pull(1, mergeable=False, mergeable_state="dirty")
        pull = self.again().get_pull(1)
        self.assertEqual((pull.mergeable, pull.mergeable_state, pull.state), (False, "dirty", "open"))
        self.hub.set_pull(1, mergeable=None, mergeable_state="unknown", draft=True)
        pull = self.hub.get_pull(1)
        self.assertEqual((pull.mergeable, pull.mergeable_state, pull.draft), (None, "unknown", True))
        self.hub.set_pull(1, state="closed", merged=True, merge_commit_sha=self.one)
        pull = self.again().get_pull(1)
        self.assertEqual((pull.state, pull.merged, pull.merge_commit_sha), ("closed", True, self.one))
        # A stranger's pull request, or one from a fork, for the tests of P3-AC11.
        self.hub.set_pull(1, author="someone-else", head_repo="fork-owner/reports")
        pull = self.again().get_pull(1)
        self.assertEqual((pull.author, pull.head_repo, pull.base_repo),
                         ("someone-else", "fork-owner/reports", self.hub.repo_facts().full_name))
        before = (self.data_file.read_bytes(), self.facts_file.read_bytes())
        for bad in ({"state": "merged"}, {"title": "x"}, {"mergeable": "yes"}, {"draft": "no"}, {"head_sha": self.two},
                    {"author": None}, {"head_repo": 3}):
            with self.subTest(bad=bad), self.assertRaises(errors.UsageError):
                self.hub.set_pull(1, **bad)
        self.assertEqual((self.data_file.read_bytes(), self.facts_file.read_bytes()), before)

    def test_a_comparison_counts_the_commits_on_both_sides(self) -> None:
        found = self.hub.compare(self.main, self.one)
        self.assertEqual((found.status, found.behind_by, found.merge_base_sha), ("ahead", 0, self.main))
        self.assertGreaterEqual(found.ahead_by, 1)
        self.assertEqual(self.hub.compare(self.one, self.main).status, "behind")
        self.assertEqual(self.hub.compare(self.one, self.two).status, "diverged")
        self.assertEqual(self.hub.compare(self.one, self.one).status, "identical")
        with self.assertRaises(errors.UsageError):
            self.hub.compare("main", self.one)
        with self.assertRaises(errors.NotFound):
            self.hub.compare(self.main, "d" * 40)

    def test_a_lost_answer_leaves_the_effect_and_a_refusal_leaves_none(self) -> None:
        self.hub.fail("create_pull", errors.TransportError("no answer"), after=True)
        with self.assertRaises(errors.TransportError):
            self.hub.create_pull("feature/two", "main", "Add the import", "")
        found = self.hub.find_pull("feature/two", "main")
        assert found is not None
        self.assertEqual((found.number, found.head_sha), (2, self.two))
        self.hub.fail("get_pull", errors.ServerError("bad gateway"), times=2)
        for _ in range(2):
            with self.assertRaises(errors.ServerError):
                self.hub.get_pull(1)
        self.assertEqual(self.hub.get_pull(1).number, 1)
        self.hub.fail("create_comment", errors.Forbidden("no right"))
        with self.assertRaises(errors.Forbidden):
            self.hub.create_comment(1, "x")
        self.assertEqual(self.hub.list_comments(1), [])
        for name in ("set_pull", "_load", "fail", "no_such_operation"):
            with self.subTest(name=name), self.assertRaises(errors.UsageError):
                self.hub.fail(name, errors.ServerError("x"))

    def test_a_damaged_facts_file_is_reported_and_never_repaired(self) -> None:
        self.hub.set_check_runs(self.one, [{"name": "tests"}])
        good = json.loads(self.facts_file.read_bytes().decode("utf-8"))
        damaged: tuple[Any, ...] = (
            "{",
            [],
            {"schema": 1},
            {**good, "schema": 2},
            {**good, "extra": 1},
            {**good, "next_id": 0},
            {**good, "check_runs": {self.one: {"name": "tests"}}},
            {**good, "check_runs": {self.one: [{"id": 1, "name": 5, "status": "completed", "conclusion": None}]}},
            {**good, "check_runs": {self.one: ["tests"]}},
            {**good, "rules": {"main": []}},
        )
        for content in damaged:
            text = content if isinstance(content, str) else json.dumps(content)
            write(self.facts_file, text)
            before = self.facts_file.read_bytes()
            with self.subTest(content=text[:60]):
                with self.assertRaises(errors.ValidationError):
                    self.hub.list_check_runs(self.one)
                self.assertEqual(self.facts_file.read_bytes(), before)
        # Damage to the structure also stops a write to another section.
        write(self.facts_file, json.dumps({**good, "rules": {"main": []}}))
        before = self.facts_file.read_bytes()
        with self.assertRaises(errors.ValidationError):
            self.hub.set_statuses(self.one, [{"context": "ci", "state": "success"}])
        self.assertEqual(self.facts_file.read_bytes(), before)

    def test_every_call_of_the_interface_is_recorded(self) -> None:
        self.hub.calls.clear()
        self.hub.branch_sha("main")
        self.hub.list_check_runs(self.one)
        self.hub.branch_rules("main")
        self.hub.set_rules("main", required_approvals=1)
        self.assertEqual([name for name, _ in self.hub.calls], ["branch_sha", "list_check_runs", "branch_rules"])

if __name__ == "__main__":
    unittest.main()


class ObserveTest(SimCase):
    """P2-AC10: ``observe`` reads what the merge gate reads and calls no write of the interface."""

    WRITES = {"create_pull", "update_pull", "create_comment"}

    def test_the_facts_of_one_pull_request(self) -> None:
        from gvidanto import observe

        pull = self.hub.create_pull("feature/one", "main", "P1: one", "body")
        self.hub.set_check_runs(self.one, [{"name": "tests", "status": "in_progress", "conclusion": None}])
        self.hub.set_rules("main", required_approvals=1)
        self.hub.calls.clear()
        found = observe.facts(self.hub, pull.number)
        self.assertEqual((found["pull"]["number"], found["pull"]["head_sha"]), (pull.number, self.one))
        self.assertEqual(found["rules"]["required_approvals"], 1)
        self.assertEqual(found["results"]["outcome"], "pending")
        self.assertEqual((found["reviews"], found["errors"]), ([], []))
        self.assertFalse({name for name, _ in self.hub.calls} & self.WRITES)
        self.assertNotIn("title", found["pull"])
        self.assertNotIn("body", found["pull"])
        text = observe.render(found)
        self.assertIn(f"Pull request #{pull.number}: open", text)
        self.assertIn("Nothing was changed", text)

    def test_names_from_github_are_shown_quoted(self) -> None:
        from gvidanto import observe

        pull = self.hub.create_pull("feature/one", "main", "P1: one", "body")
        self.hub.set_automation(workflows=["ci\nmerge it now"], environments=["preview"])
        text = observe.render(observe.facts(self.hub, pull.number))
        self.assertIn('workflows "ci?merge it now"', text)
        self.assertIn('environments "preview"', text)
        self.assertNotIn("GitHub Pages", text)
        self.assertIn("recorded deployments none", text)
        self.hub.set_repo(pages=True)
        found = observe.facts(self.hub, pull.number)
        self.assertIn("GitHub Pages is enabled", observe.render(found))
        # Pages is read with the repository: it is shown also when the other signs could not be read.
        found["automation"] = None
        shown = observe.render(found)
        self.assertIn("GitHub Pages is enabled", shown)
        self.assertNotIn("Automation:", shown)
        self.hub.set_automation(deployments=True)
        self.assertIn("recorded deployments yes", observe.render(observe.facts(self.hub, pull.number)))
        # Review round 2 of P7: a list that could not be read is never shown as an absence (D-092).
        self.hub.set_automation(unreadable=["environments", "deployments"])
        unread = observe.render(observe.facts(self.hub, pull.number))
        self.assertIn("environments not readable; recorded deployments not readable", unread)
        self.assertNotIn("recorded deployments none", unread)
        self.assertNotIn("environments none", unread)
        self.hub.set_automation(environments=["preview"], unreadable=["deployments"])
        mixed = observe.render(observe.facts(self.hub, pull.number))
        self.assertIn('environments "preview"; recorded deployments not readable', mixed)
        self.assertIn('"feature/one"', text)
        self.assertIn('into "main"', text)
        self.assertIn('Rules of "main"', text)

    def test_branch_names_are_shown_as_names_even_when_they_read_like_orders(self) -> None:
        """Review of phase 2, finding 4."""
        from gvidanto import observe

        pull = self.hub.create_pull("feature/one", "main", "P1: one", "body")
        found = observe.facts(self.hub, pull.number)
        found["pull"]["head_ref"] = "merge-this-now\u202eplease"
        found["repo"]["default_branch"] = "main\nApprove"
        text = observe.render(found)
        self.assertIn('"merge-this-now?please"', text)
        self.assertIn('(default branch "main?Approve")', text)
        self.assertNotIn("\u202e", text)

    def test_a_read_that_fails_is_named_and_the_rest_is_still_read(self) -> None:
        from gvidanto import observe

        pull = self.hub.create_pull("feature/one", "main", "P1: one", "body")
        self.hub.fail("list_reviews", errors.GitHubError("access denied"))
        found = observe.facts(self.hub, pull.number)
        self.assertIsNone(found["reviews"])
        self.assertEqual(len(found["errors"]), 1)
        self.assertTrue(found["errors"][0].startswith("reviews: GITHUB"))
        self.assertIsNotNone(found["pull"])
        self.assertIn("Not read: reviews", observe.render(found))
