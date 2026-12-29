"""The tests of the engine in a clone that lacks part of the history, as a cloud session makes one (D-138).

Every clone is made by real Git from a ``file:`` address on this machine,
because Git ignores ``--depth`` for a plain path.
"""

from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import _support  # noqa: F401
from _support import real_git

from _engine_support import (
    APP, BYE, BYE_TEST, Interrupted, MergeScenario, plan_payload, report, setUpModule, survey_payload, two_phase_plan,
    write,
)

from gvidanto import gitupdate, workspace
from gvidanto import lease as leases
from gvidanto.errors import GitError, ValidationError

SOMEBODY = ("-c", "user.name=S", "-c", "user.email=s@example.invalid")
STATE = "gvidanto/_state/main"


class Shallow(MergeScenario):
    """The project is a clone of an origin with a longer history."""

    push = True

    def clone(self, name: str, *args: str) -> Path:
        made = self.base / "box" / name
        real_git(self.base, "clone", "--quiet", *args, self.origin.as_uri(), str(made))
        for key, value in (("user.name", "D"), ("user.email", "d@example.invalid"), ("core.autocrlf", "false")):
            real_git(made, "config", key, value)
        real_git(made, "remote", "set-url", "origin", str(self.origin))  # the simulator needs a path
        return made

    def use(self, *args: str) -> None:
        self.setUp()
        for number in range(3):
            self.push_to_target({"history.txt": f"{number}\n"})
        self.go_to(self.clone("work", *args))
        self.base_sha = self.sha("HEAD")

    def go_to(self, project: Path) -> None:
        self.project, self.root = project, project / ".gvidanto"

    def target_moves(self) -> None:
        for number in range(3):
            self.push_to_target({"other.py": f"VALUE = {number}\n"})

    def refetch(self, *depth: str, branch: str = "main") -> None:
        real_git(self.project, "fetch", "--quiet", *depth, self.origin.as_uri(),
                 f"+refs/heads/{branch}:refs/remotes/origin/{branch}")

    def to_work(self, plan: dict[str, Any] | None = None, **request: Any) -> Any:
        result = self.answer(self.submit(self.start(**request), survey_payload(permissions=self.rights)))
        return self.submit(self.submit(result, plan or plan_payload(permissions=self.rights)), {})


class WholeRunTest(Shallow):
    KINDS = {"full": (), "depth 1": ("--depth", "1"), "one branch": ("--depth", "1", "--single-branch", "--branch", "main")}

    def test_a_start_reads_a_target_that_was_fetched_after_the_clone(self) -> None:
        """The defect of 0.4.0: ``checkout --detach`` in the clean copy said that the commit is not a tree."""
        for kind, args in self.KINDS.items():
            for how in ((), ("--depth", "1"), None):
                with self.subTest(kind, fetched=how):
                    self.use(*args)
                    self.target_moves()
                    if how is not None:
                        self.refetch(*how)
                    result = self.start()
                    self.assertEqual(result.action["action"], "SURVEY", result.action)
                    (copy,) = {path.parent for path in self.root.rglob("other.py")}
                    self.assertEqual((copy / "other.py").read_text(encoding="utf-8"), "VALUE = 2\n")

    def test_two_phases_with_a_death_after_each_merge_request_send_each_merge_once(self) -> None:
        for kind, args in self.KINDS.items():
            for store in ({}, {"store": "branch"}):
                with self.subTest(kind, **store):
                    self.use(*args)
                    self.target_moves()
                    self.refetch()
                    result, sent = self.to_work(two_phase_plan(self.rights), **store), []
                    files: dict[str, dict[str, str]] = {
                        "P1": {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST}, "P2": {"README.md": "# Example\n\nBye.\n"}}
                    for phase in ("P1", "P2"):
                        self.assertEqual((result.action["action"], result.action["phase_id"]), ("IMPLEMENT", phase))
                        result = self.implement(result, files[phase])
                        engine = self.engine()
                        real = engine.github.merge_pull

                        def dying(*items: Any, **options: Any) -> Any:
                            sent.append(options["sha"])
                            real(*items, **options)
                            raise Interrupted()  # it arrived, and nobody wrote it down

                        engine.github.merge_pull = dying
                        with self.assertRaises(Interrupted):
                            engine.submit("REVIEW", result.action["expected_revision"],
                                          json.dumps(report(result.action["inputs"], phase_id=phase)))
                        result = self.note(self.engine().resume())
                    self.assertEqual(result.action["action"], "NONE", result.action)
                    record = self.state()["execution"]["phases"]
                    self.assertEqual([record[name]["stage"] for name in ("P1", "P2")], ["DONE", "DONE"])
                    self.assertEqual(sent, [record["P1"]["head_sha"], record["P2"]["head_sha"]])
                    self.assertEqual([item["attempts"] for item in self.merges()], [1, 1])

    def test_a_target_that_moved_is_followed_after_a_fetch_that_cut_the_history(self) -> None:
        """The two sides looked unrelated to Git: ``refusing to merge unrelated histories``."""
        for kind in ("full", "depth 1"):
            with self.subTest(kind):
                self.use(*self.KINDS[kind])
                result = self.implement(self.to_work(), {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
                self.target_moves()
                self.refetch("--depth", "1")
                result = self.submit(result, report(result.action["inputs"]))
                self.assertEqual((result.action["action"], result.action["inputs"].get("round")), ("REVIEW", 2), result.action)
                self.submit(result, report(result.action["inputs"]))
                self.assertEqual(self.record()["stage"], "DONE")

    def test_another_session_goes_on_in_a_shallow_clone(self) -> None:
        """The base lies behind the boundary: it was called missing work, or a bad object."""
        for args in (("--depth", "1"), ("--depth", "1", "--no-single-branch"), ()):
            for reviewing in (False, True):
                with self.subTest(args, reviewing=reviewing):
                    self.use(*args)
                    result = self.to_work(store="branch")
                    if reviewing:
                        self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
                    self.target_moves()
                    pulls, second = self.root / "sim", self.clone("second", *args)
                    if pulls.exists():
                        shutil.copytree(pulls, second / ".gvidanto" / "sim")
                    self.go_to(second)
                    self.clock.advance(leases.AGENT_SECONDS + 1)
                    result = self.note(self.engine().resume(target="main"))
                    if not reviewing:
                        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
                    for _ in range(2):  # the second round is about the moved target
                        self.assertEqual(result.action["action"], "REVIEW", result.action)
                        result = self.submit(result, report(result.action["inputs"]))
                    self.assertEqual((self.record()["stage"], [item["merged"] for item in self.pulls()]), ("DONE", [True]))


class CleanCopyTest(Shallow):
    def test_a_commit_older_than_the_clone_is_fetched_for_its_copy(self) -> None:
        for protocol in ("2", "0"):  # the older protocol refuses a commit no branch points at: then more is fetched
            for args in ((), ("--depth", "1")):
                with self.subTest(protocol=protocol, args=args):
                    self.use(*args)
                    real_git(self.project, "config", "protocol.version", protocol)
                    old = self.sha("refs/heads/main~3", self.origin)
                    copy = workspace.clean_checkout(self.project, old, self.base / "copy", keep_git=False)
                    self.assertTrue((copy / "app.py").is_file())
                    self.assertFalse((copy / "history.txt").exists())

    def test_a_full_clone_asks_the_remote_for_nothing(self) -> None:
        self.use()
        fetched = len(self.runner.git_calls("fetch"))
        with self.assertRaises(GitError):
            workspace.clean_checkout(self.project, "a" * 39 + "b", self.base / "copy", keep_git=False, runner=self.runner)
        self.assertEqual(len(self.runner.git_calls("fetch")), fetched)

    def test_a_phase_branch_is_found_again_after_a_fetch_that_cut_the_history(self) -> None:
        self.use("--depth", "1")
        options = {"project_id": "demo-1", "phase_id": "P1", "target": "main"}
        first = workspace.prepare_phase(self.project, **options)
        self.target_moves()
        self.refetch("--depth", "1")
        again = workspace.prepare_phase(self.project, **options)
        self.assertEqual((again.created, again.base_sha), (False, first.base_sha))


class ServiceBranchTest(Shallow):
    """A boundary of a shallow clone is no rewritten branch, and a rewritten branch is none of a boundary."""

    def peer(self, *, rewrite: bool = False, gone: bool = False) -> None:
        """Another session saves three more times, on what is there or on something else."""
        other = self.base / "peer"
        real_git(self.base, "clone", "--quiet", "--branch", STATE, str(self.origin), str(other))
        if rewrite:
            real_git(other, *SOMEBODY, "commit", "--quiet", "--amend", "-m", "something else")
        for number in range(3):
            real_git(other, *SOMEBODY, "commit", "--quiet", "--allow-empty", "-m", f"more {number}")
        real_git(other, "push", "--quiet", "--force", "origin", f"HEAD:{STATE}")
        if gone:
            real_git(self.origin, "update-ref", "-d", f"refs/heads/{STATE}")

    def test_a_fetch_with_a_depth_is_not_taken_for_a_rewritten_branch(self) -> None:
        for args in ((), ("--depth", "1")):
            for depth in ((), ("--depth", "1"), None):
                with self.subTest(args, fetched=depth):
                    self.use(*args)
                    self.start(store="branch")
                    self.peer()
                    if depth is not None:
                        self.refetch(*depth, branch=STATE)
                    self.assertEqual(self.step().action["action"], "SURVEY")
                    self.assertEqual(self.note(self.engine().resume()).action["action"], "SURVEY")

    def test_a_branch_that_was_rewritten_or_deleted_is_refused_from_every_clone(self) -> None:
        for args in ((), ("--depth", "1")):
            for depth in ((), ("--depth", "1"), None):
                with self.subTest(args, fetched=depth):
                    self.use(*args)
                    self.start(store="branch")
                    self.peer(rewrite=True)
                    if depth is not None:
                        self.refetch(*depth, branch=STATE)
                    for _ in range(2):  # also when the clone has the whole branch by now
                        with self.assertRaises(ValidationError) as caught:
                            self.engine().step()
                        self.assertIn("was rewritten", str(caught.exception))
            with self.subTest(args, gone=True):
                self.use(*args)
                self.start(store="branch")
                self.peer(gone=True)
                with self.assertRaises(ValidationError) as caught:
                    self.engine().step()
                self.assertIn("is gone from the remote", str(caught.exception))

    def test_a_history_that_cannot_be_fetched_is_not_judged(self) -> None:
        self.use("--depth", "1")
        self.start(store="branch")
        self.peer()
        self.refetch("--depth", "1", branch=STATE)
        real = workspace.GitWrite.run

        def offline(git: Any, args: Any, **options: Any) -> Any:
            if args[0] == "fetch":
                raise GitError("could not read from the remote repository")
            return real(git, args, **options)

        with mock.patch.object(workspace.GitWrite, "run", offline), self.assertRaises(GitError) as caught:
            self.engine().step()
        self.assertNotIn("rewritten", str(caught.exception))
        self.assertEqual(self.step().action["action"], "SURVEY")


class OutsideCommitTest(Shallow):
    def test_a_commit_from_outside_behind_a_boundary_is_no_rewritten_branch(self) -> None:
        self.use("--depth", "1")
        self.implement(self.to_work(), {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        branch, other = self.record()["branch"], self.base / "colleague"
        real_git(self.base, "clone", "--quiet", "--branch", branch, str(self.origin), str(other))
        for number in range(2):
            write(other / "app.py", APP + BYE + f"# {number}\n")
            real_git(other, *SOMEBODY, "commit", "--quiet", "-am", "outside")
        real_git(other, "push", "--quiet")
        self.refetch("--depth", "1", branch=branch)
        self.assertTrue(gitupdate.is_shallow(self.project))
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        self.assertEqual(result.action["inputs"]["head_sha"], real_git(other, "rev-parse", "HEAD").strip())


if __name__ == "__main__":
    unittest.main()
