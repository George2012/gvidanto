"""The tests of the engine in a clone that lacks part of the history, as a cloud session makes one (D-138).

Every clone is made by real Git from a ``file:`` address on this machine,
because Git ignores ``--depth`` for a plain path.
"""

from __future__ import annotations

import json
import os
import shutil
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import _support  # noqa: F401
from _support import real_git

from _engine_support import (
    APP, BYE, BYE_TEST, FakeSettings, Interrupted, MergeScenario, plan_payload, report, setUpModule, survey_payload, two_phase_plan,
    write,
)

from gvidanto import gitupdate, proc, workspace
from gvidanto import lease as leases
from gvidanto.blocks import BLOCKS
from gvidanto.errors import GitError, ToolTimeout, ValidationError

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

    def test_a_remote_that_is_shallow_itself_shows_no_rewritten_branch(self) -> None:
        self.use()
        self.start(store="branch")
        known = self.sha(f"origin/{STATE}")
        self.peer()
        short = self.base / "short.git"
        real_git(self.base, "clone", "--quiet", "--mirror", "--depth", "1", "--no-single-branch", self.origin.as_uri(), str(short))
        clone = self.base / "cut"
        real_git(self.base, "clone", "--quiet", "--branch", STATE, short.as_uri(), str(clone))
        with self.assertRaises(GitError) as caught:
            workspace.is_ancestor(clone, known, self.sha(f"refs/heads/{STATE}", short), branches=(STATE,))
        self.assertIn("may be shallow itself", str(caught.exception))
        real_git(self.project, "remote", "set-url", "origin", str(short))
        self.refetch("--depth", "1", branch=STATE)
        with self.assertRaises(GitError) as caught:
            self.engine().step()
        self.assertNotIn("rewritten", str(caught.exception))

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


LIMIT = "LIMIT = 10\n"
DEPTHS = {"full": (), **{f"depth {number}": ("--depth", str(number), "--no-single-branch") for number in (1, 2, 3, 50)}}


class CutHistory(Shallow):
    """The same run in a full clone and in clones that were cut off at different places (D-183).

    The oracle is the full clone: a cut one gives the same files, or the run
    stops before it did anything.
    """

    def reviewing(self) -> Any:
        """P1 is published and out for its review, and its records are on the service branch."""
        self.setUp()
        result = self.implement(self.to_work(store="branch"), {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        self.head, self.branch = self.record()["head_sha"], self.record()["branch"]
        self.other = self.base / "colleague"
        real_git(self.base, "clone", "--quiet", str(self.origin), str(self.other))
        return result

    def theirs(self, *args: str, input: str | None = None) -> str:
        return real_git(self.other, *SOMEBODY, *args, input=input)

    def commits(self, files: dict[str, str], message: str = "outside") -> str:
        for name, text in files.items():
            write(self.other / name, text)
        self.theirs("add", "-A")
        self.theirs("commit", "--quiet", "--allow-empty", "-m", message)
        return self.theirs("rev-parse", "HEAD").strip()

    def empty_commits(self, number: int) -> None:
        """Many commits on the branch that is checked out, in one go."""
        branch = self.theirs("symbolic-ref", "HEAD").strip()
        lines = [f"commit {branch}\ncommitter S <s@example.invalid> {1893456000 + n} +0000\ndata 1\nn\n"
                 + (f"from {branch}^0\n" if n == 0 else "") + "\n" for n in range(number)]
        self.theirs("fast-import", "--quiet", "--force", input="".join(lines))

    def second_session(self, *args: str) -> Any:
        """A new checkout goes on with the run."""
        pulls, second = self.root / "sim", self.clone("second", *args)
        shutil.copytree(pulls, second / ".gvidanto" / "sim")
        self.go_to(second)
        self.clock.advance(leases.AGENT_SECONDS + 1)
        return self.note(self.engine().resume(target="main"))

    def reviews(self, result: Any) -> Any:
        """Passing reviews until the run asks for something else."""
        for _ in range(5):
            if result.action["action"] != "REVIEW":
                return result
            result = self.submit(result, report(result.action["inputs"]))
        self.fail("the reviews did not end")

    def files(self) -> str:
        return self.sha("refs/heads/main^{tree}", self.origin)

    def remote(self) -> str:
        """Every branch of the origin but the one of the records."""
        lines = real_git(self.origin, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads").splitlines()
        return "\n".join(line for line in lines if STATE not in line)

    def reverted_line(self, padding: int = 1) -> None:
        """The target took a line and took it back; the phase got it through a merge, and an old side branch hides that.

        In a clone cut off behind the merge of ``side`` the newest common
        commit that shows is the start of the project, where the line was not
        there yet: a merge from there brings it back.
        """
        self.theirs("branch", "side")
        added = self.commits({"app.py": LIMIT + APP}, "I")
        self.theirs("checkout", "--quiet", self.branch)
        self.theirs("merge", "--quiet", "--no-ff", "-m", "main into phase", "main")
        self.assertIn(LIMIT, (self.other / "app.py").read_text(encoding="utf-8"))
        self.theirs("checkout", "--quiet", "main")
        self.theirs("revert", "--no-edit", added)
        self.empty_commits(padding)
        self.theirs("checkout", "--quiet", "side")
        self.commits({"side.txt": "side\n"})
        self.theirs("checkout", "--quiet", "main")
        self.theirs("merge", "--quiet", "--no-ff", "-m", "side into main", "side")
        self.theirs("push", "--quiet", "origin", "main", self.branch)

    def assert_no_limit(self) -> None:
        text = real_git(self.origin, "show", "main:app.py")
        self.assertNotIn(LIMIT, text)
        self.assertIn("def bye", text)

    def cut_reads(self) -> None:
        """The fixture is what it says: this clone shows Git an older common commit than there is."""
        shown = real_git(self.project, "merge-base", "origin/main", f"origin/{self.branch}").strip()
        self.assertEqual(shown, self.base_sha)

    def assert_stopped_unproven(self, result: Any, remote: str) -> None:
        self.assertEqual(result.action["action"], "ESCALATE", result.action)
        self.assertIn("the history in this clone is cut off", result.action["reason"])
        self.assertIn("git fetch --unshallow origin", result.action["reason"])
        self.assertEqual((self.remote(), self.merges()), (remote, []))


class RevertedLineTest(CutHistory):
    """The owner's topology: three of three runs were DONE with the line back."""

    def test_a_line_the_target_took_back_stays_away_at_every_depth(self) -> None:
        for method in ("rebase", "merge"):
            self.settings, trees = FakeSettings({"workflow.update_method": method}), {}
            for kind, args in DEPTHS.items():
                with self.subTest(method, clone=kind):
                    self.reviewing()
                    self.reverted_line(padding=60 if kind == "depth 50" else 1)
                    result = self.reviews(self.second_session(*args))
                    self.assertEqual((result.action["action"], self.record()["stage"]), ("NONE", "DONE"), result.action)
                    self.assert_no_limit()
                    trees[kind] = self.files()
            self.assertEqual(set(trees.values()), {trees["full"]}, trees)

    def test_two_common_commits_need_what_lies_behind_both(self) -> None:
        """Git merges several common commits first. With one of them at the boundary a file put back was lost."""
        source, origin = self.base / "cross", self.base / "cross.git"
        real_git(self.base, "init", "--quiet", "-b", "main", str(source))

        def commit(name: str, day: int = 1, *, gone: str | None = None, **files: str) -> None:
            for file, text in files.items():
                write(source / f"{file}.txt", text)
            if gone is not None:
                (source / f"{gone}.txt").unlink()
            real_git(source, "add", "-A")
            with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": f"2026-01-0{day}T00:00:00Z"}):
                real_git(source, "commit", "--quiet", "--allow-empty", "-m", name)

        def merge(other: str) -> None:
            real_git(source, "merge", "--quiet", "--no-edit", other)

        commit("root", app="app\n", back="keep\n")
        for branch, day, gone, files in (("one", 2, None, {"one": "1\n"}), ("two", 1, "back", {"two": "2\n"})):
            real_git(source, "checkout", "--quiet", "-b", branch, "main")
            commit(branch, day, gone=gone, **files)
        for branch, files in (("phase", {"phase": "p\n"}), ("target", {"back": "keep\n", "side": "s\n"})):
            real_git(source, "checkout", "--quiet", "-b", branch, "one")
            for number in range(3):
                commit(f"{branch} {number}")
            merge("two")
            commit(branch, **files)
        real_git(self.base, "init", "--quiet", "--bare", str(origin))
        real_git(source, "push", "--quiet", str(origin), "phase", "target")
        trees = {}
        for depth in (0, 3, 4, 5, 6, 7):
            place = self.base / f"cross-{depth}"
            real_git(self.base, "clone", "--quiet", "--no-single-branch", "--no-checkout",
                     *(("--depth", str(depth)) if depth else ()), origin.as_uri(), str(place))
            real_git(place, "config", "user.name", "Test")
            real_git(place, "config", "user.email", "test@example.invalid")
            head, base = (real_git(origin, "rev-parse", name).strip() for name in ("phase", "target"))
            old = workspace.merge_base(place, head, base, branches=("target", "phase"))
            made = gitupdate.compute(place, scratch=self.base / "scratch", head=head, old_base=str(old), base=base,
                                     method="merge", message="update", branches=("target", "phase"))
            trees[depth] = real_git(place, "ls-tree", "-r", str(made.head))
        self.assertIn("back.txt", trees[0])
        self.assertEqual(set(trees.values()), {trees[0]})

    def test_the_clones_of_the_fixture_show_the_wrong_common_commit(self) -> None:
        """Without this the test above could pass for a history that hides nothing."""
        for kind, padding in (("depth 3", 1), ("depth 50", 60), ("depth 50", 300)):
            with self.subTest(kind, padding=padding):
                self.reviewing()
                self.reverted_line(padding)
                self.go_to(self.clone("second", *DEPTHS[kind]))
                self.cut_reads()
                tip, head = self.sha("origin/main"), self.sha(f"origin/{self.branch}")
                found = workspace.merge_base(self.project, tip, head, branches=("main", self.branch))
                self.assertEqual(found, real_git(self.origin, "merge-base", "main", self.branch).strip())

    def test_a_fetch_with_a_depth_in_the_same_checkout_changes_nothing_either(self) -> None:
        for method in ("rebase", "merge"):
            with self.subTest(method):
                self.settings = FakeSettings({"workflow.update_method": method})
                self.reviewing()
                self.reverted_line()
                work = self.project / self.record()["worktree"]
                write(work / "note.txt", "not committed\n")
                write(self.project / "mine.txt", "not committed\n")
                for branch in ("main", self.branch):
                    self.refetch("--depth", "3", branch=branch)
                self.assertTrue(gitupdate.is_shallow(self.project))
                result = self.reviews(self.note(self.engine().resume()))
                self.assertEqual(result.action["action"], "NONE", result.action)
                self.assert_no_limit()
                (kept,) = self.record()["updates"]["kept"]
                self.assertEqual(real_git(self.project, "show", f"{kept}:note.txt"), "not committed\n")
                self.assertEqual((self.project / "mine.txt").read_text(encoding="utf-8"), "not committed\n")

    def test_a_partial_clone_gives_the_same_files_or_stops(self) -> None:
        for extra in ((), ("--depth", "3")):
            with self.subTest(extra):
                self.reviewing()
                self.reverted_line()
                real_git(self.origin, "config", "uploadpack.allowFilter", "true")
                before = self.remote()
                result = self.reviews(self.second_session("--filter=blob:none", "--no-single-branch", *extra))
                if not extra or result.action["action"] == "NONE":
                    self.assertEqual(result.action["action"], "NONE", result.action)
                    self.assert_no_limit()
                else:
                    self.assertEqual((result.action["action"], self.remote(), self.merges()), ("ESCALATE", before, []))

    def test_a_copy_of_a_partial_clone_has_every_file(self) -> None:
        """Git checks a commit out without a file it lacks and reports success: a check or a review missed it."""
        self.reviewing()
        real_git(self.origin, "config", "uploadpack.allowFilter", "true")
        self.go_to(self.clone("second", "--filter=blob:none"))
        real_git(self.project, "remote", "set-url", "origin", self.origin.as_uri())  # a fetch leaves files out as well
        base = self.sha("HEAD")
        tip = self.push_to_target({"new.txt": "new\n", "app.py": LIMIT + APP})
        real_git(self.project, "fetch", "--quiet", "origin")
        copy = workspace.clean_checkout(self.project, tip, self.base / "copy", keep_git=False)
        self.assertEqual((copy / "new.txt").read_text(encoding="utf-8"), "new\n")
        gone = self.push_to_target({"newer.txt": "newer\n"})
        real_git(self.project, "fetch", "--quiet", "origin")
        with mock.patch.object(workspace, "fill_files"), self.assertRaises(GitError) as caught:
            workspace.clean_checkout(self.project, gone, self.base / "other", keep_git=False)
        self.assertIn("lacks files of the commit (1, such as 'newer.txt')", str(caught.exception))
        self.assertFalse((self.base / "other").exists())
        self.assertTrue(workspace.is_ancestor(self.project, base, gone))


class UnprovenHistoryTest(CutHistory):
    """What cannot be proven stops the run before a side effect, and the run goes on once it can."""

    def at_the_gate(self) -> tuple[Any, str]:
        self.reviewing()
        self.reverted_line()
        return self.clone("second", *DEPTHS["depth 3"]), self.remote()

    def resume_in(self, second: Path) -> Any:
        shutil.copytree(self.root / "sim", second / ".gvidanto" / "sim")
        self.go_to(second)
        self.clock.advance(leases.AGENT_SECONDS + 1)
        return self.note(self.engine().resume(target="main"))

    def goes_on(self) -> None:
        self.runner.after = None
        result = self.reviews(self.note(self.engine().resume()))
        self.assertEqual(result.action["action"], "NONE", result.action)
        self.assert_no_limit()

    def test_a_remote_that_does_not_give_the_rest(self) -> None:
        second, remote = self.at_the_gate()
        real = workspace.GitWrite.run

        def refusing(git: Any, args: Any, **options: Any) -> Any:
            if any(str(part).startswith(("--unshallow", "--deepen")) for part in args):
                raise GitError("the remote refused")
            return real(git, args, **options)

        with mock.patch.object(workspace.GitWrite, "run", refusing):
            result = self.resume_in(second)
            self.assertIn("the remote refused", result.action["reason"])
            self.assert_stopped_unproven(result, remote)
            again = self.note(self.engine().resume())  # and it says the same again
            self.assert_stopped_unproven(again, remote)
        self.goes_on()

    def test_an_origin_that_is_shallow_itself(self) -> None:
        second, remote = self.at_the_gate()
        short = self.base / "short.git"
        real_git(self.base, "clone", "--quiet", "--mirror", "--depth", "3", "--no-single-branch", self.origin.as_uri(), str(short))
        real_git(second, "remote", "set-url", "origin", str(short))
        result = self.resume_in(second)
        self.assert_stopped_unproven(result, remote)
        self.assertIn("may be shallow itself", result.action["reason"])

    def test_another_process_that_cuts_the_history_off_again(self) -> None:
        """The race: ``git fetch --depth`` of another session right after the history was completed."""
        for always in (False, True):
            with self.subTest(always=always):
                second, remote = self.at_the_gate()
                cuts: list[str] = []

                def cut(args: list[str]) -> None:
                    if any(part.startswith(("--unshallow", "--deepen")) for part in args) and (always or not cuts):
                        cuts.append(args[-1])
                        real_git(second, "fetch", "--quiet", "--depth", "3", self.origin.as_uri(),
                                 "+refs/heads/*:refs/remotes/origin/*")

                self.runner.after = cut
                result = self.resume_in(second)
                self.assertTrue(cuts)
                if always:
                    self.assertLess(len(cuts), 20)
                    self.assert_stopped_unproven(result, remote)
                    self.assertIn("another process keeps cutting it off", result.action["reason"])
                self.goes_on()

    def test_a_cut_between_the_proof_and_the_use_is_noticed(self) -> None:
        """The answer counts only when the boundary is the same after it as before it."""
        self.reviewing()
        self.reverted_line()
        self.go_to(self.clone("second", *DEPTHS["full"]))
        tip, head, seen = self.sha("origin/main"), self.sha(f"origin/{self.branch}"), []

        def ask() -> str | None:
            if not seen:
                real_git(self.project, "fetch", "--quiet", "--depth", "3", self.origin.as_uri(),
                         "+refs/heads/*:refs/remotes/origin/*")
            seen.append(workspace.common_commit(self.project, tip, head))
            return seen[-1]

        found = workspace.settled(self.project, ask, lambda _: True, branches=("main",))
        self.assertEqual(seen[0], self.base_sha)
        self.assertEqual(found, real_git(self.origin, "merge-base", "main", self.branch).strip())

    def test_without_a_remote_the_question_is_not_answered(self) -> None:
        self.reviewing()
        self.reverted_line()
        self.go_to(self.clone("second", *DEPTHS["depth 1"]))
        tip = self.sha("origin/main")
        real_git(self.project, "remote", "remove", "origin")
        with self.assertRaises(GitError) as caught:
            workspace.is_ancestor(self.project, self.base_sha, tip, branches=("main",))
        self.assertIn("there is no remote origin", str(caught.exception))
        self.assertTrue(workspace.is_ancestor(self.project, tip, tip, branches=("main",)))


class RecordedHeadTest(CutHistory):
    """A recorded commit behind the boundary is fetched before anything is called missing: eight of eight were."""

    def test_a_colleagues_commit_on_the_phase_hides_the_recorded_head(self) -> None:
        for kind, args in DEPTHS.items():
            with self.subTest(kind):
                self.reviewing()
                self.theirs("checkout", "--quiet", self.branch)
                sha = self.commits({"app.py": APP + BYE + "# colleague\n"})
                self.theirs("push", "--quiet")
                result = self.second_session(*args)
                self.assertEqual(result.action["action"], "REVIEW", result.action)
                self.assertEqual(result.action["inputs"]["head_sha"], sha)
                self.assertEqual([item["sha"] for item in self.events("work_restored")], [self.head])
                self.reviews(result)
                self.assertEqual(self.record()["stage"], "DONE")

    def test_a_merge_from_outside_with_a_deleted_branch_hides_it_too(self) -> None:
        for method in ("merge", "squash"):
            for kind, args in {**DEPTHS, "one branch": ("--depth", "1")}.items():
                with self.subTest(method, clone=kind):
                    self.reviewing()
                    self.push_to_target({"later.txt": "later\n"})
                    self.refetch()
                    self.sim().merge_pull(1, sha=self.head, method=method)
                    self.push_to_target({"last.txt": "last\n"})
                    real_git(self.origin, "update-ref", "-d", f"refs/heads/{self.branch}")
                    result = self.second_session(*args)
                    self.assertTrue(result.action["reason"].startswith(BLOCKS["merged_unreviewed"].reason), result.action)
                    self.assertEqual([item["sha"] for item in self.events("work_restored")], [self.head])
                    self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "it is mine"}))
                    self.assertEqual(self.record()["stage"], "DONE", self.state()["wait"])

    def test_every_way_to_the_commit_is_tried(self) -> None:
        """A host may refuse a commit by its name; the ref of a pull request outlives the branch."""
        self.reviewing()
        real_git(self.origin, "update-ref", "-d", f"refs/heads/{self.branch}")
        self.theirs("checkout", "--quiet", "-B", "later", self.head)
        later, real = self.commits({"x.txt": "x\n"}), workspace.GitWrite.run
        self.theirs("push", "--quiet", "origin", "HEAD:refs/heads/kept")

        def by_name_refused(git: Any, args: Any, **options: Any) -> Any:
            if args[0] == "fetch" and args[-1] == self.head:
                raise GitError("not our ref")
            return real(git, args, **options)

        for way, ref, sha in (("branch", "refs/heads/there", self.head), ("pull", "refs/pull/7/head", self.head),
                              ("deepen", "refs/heads/there", later), (None, "refs/heads/there", self.base_sha)):
            with self.subTest(way):
                real_git(self.origin, "update-ref", ref, sha)
                clone = self.clone(f"way {way}", "--depth", "1", "--no-single-branch" if way == "deepen" else "--single-branch",
                                   "--branch", "main")
                with mock.patch.object(workspace.GitWrite, "run", by_name_refused):
                    steps = workspace.recover_commit(clone, self.head, branches=("there", "main"), pull=7)
                self.assertEqual(gitupdate.has_file(clone, self.head, "app.py"), way is not None)
                if way is not None:
                    self.assertEqual(steps[-1], way)
                real_git(self.origin, "update-ref", "-d", ref)

    def test_a_commit_that_is_really_gone_is_still_missing(self) -> None:
        for kind, args in DEPTHS.items():
            with self.subTest(kind):
                self.reviewing()
                real_git(self.origin, "update-ref", "-d", f"refs/heads/{self.branch}")
                real_git(self.origin, "reflog", "expire", "--expire=now", "--all")
                real_git(self.origin, "gc", "--quiet", "--prune=now")
                result = self.second_session(*args)
                self.assertTrue(result.action["reason"].startswith(BLOCKS["missing_work"].reason), result.action)
                self.assertIn("is neither in this checkout nor on the remote", result.action["reason"])

    def test_a_fetch_that_takes_too_long_is_no_lost_commit(self) -> None:
        self.reviewing()
        self.theirs("checkout", "--quiet", self.branch)
        self.commits({"app.py": APP + BYE + "# colleague\n"})
        self.theirs("push", "--quiet")
        self.go_to(self.clone("second", *DEPTHS["depth 1"]))

        def slow(argv: Any, *args: Any, **kwargs: Any) -> Any:
            if "fetch" in argv and (every or self.head in argv):
                raise ToolTimeout("git took too long")
            return proc.run(argv, *args, **kwargs)

        every = True
        with self.assertRaises(GitError) as caught:
            workspace.recover_commit(self.project, self.head, branches=(self.branch, "main"), runner=slow)
        self.assertIn("git fetch --unshallow", caught.exception.message)
        every = False  # only the way by its name is slow: another one brings it
        workspace.recover_commit(self.project, self.head, branches=(self.branch, "main"), runner=slow)
        self.assertTrue(real_git(self.project, "cat-file", "-t", self.head).strip() == "commit")

    def test_an_old_history_nobody_has_any_more_does_not_stand_in_the_way(self) -> None:
        """Only the newer side of the question has to be whole: the old one can never be completed."""
        self.reviewing()
        self.go_to(self.clone("second", *DEPTHS["depth 1"]))
        self.theirs("checkout", "--quiet", "--orphan", "again")
        self.commits({"app.py": "# new\n"})
        self.theirs("push", "--quiet", "--force", "origin", f"again:{self.branch}")
        real_git(self.origin, "gc", "--quiet", "--prune=now")
        real_git(self.project, "fetch", "--quiet", "--unshallow", "origin", f"+{self.branch}:refs/remotes/origin/new")
        new = self.sha("origin/new")
        self.assertFalse(workspace.is_ancestor(self.project, self.head, new, branches=(self.branch, "main")))

    def test_a_remote_that_cannot_be_read_is_no_lost_commit(self) -> None:
        self.reviewing()
        state = self.state()
        self.go_to(self.clone("second", "--depth", "1"))
        engine = self.engine()
        real_git(self.project, "remote", "set-url", "origin", str(self.base / "away.git"))
        block = engine._missing_block(state, ["branch x"], self.clock())
        self.assertIn("the remote could not be read", state["wait"]["observation"], block)
        self.assertNotIn("nor on the remote", state["wait"]["observation"])


class RewrittenTest(CutHistory):
    """A boundary is no rewritten phase branch (two of two were called one), and a rewritten branch is none."""

    def test_a_commit_and_a_merge_of_the_target_from_outside_are_taken_over(self) -> None:
        for depth in ((), ("--depth", "1"), ("--depth", "2"), ("--depth", "3")):
            with self.subTest(depth):
                self.reviewing()
                self.push_to_target({"later.txt": "later\n"})
                self.theirs("checkout", "--quiet", self.branch)
                self.commits({"app.py": APP + BYE + "# colleague\n"})
                self.theirs("pull", "--quiet", "--no-rebase", "--no-edit", "origin", "main")
                self.theirs("push", "--quiet", "origin", f"HEAD:{self.branch}")
                for branch in ("main", self.branch):
                    self.refetch(*depth, branch=branch)
                result = self.note(self.engine().resume())
                self.assertEqual(result.action["action"], "REVIEW", result.action)
                self.assertEqual(result.action["inputs"]["head_sha"], self.theirs("rev-parse", "HEAD").strip())
                self.assertEqual(self.record()["base_sha"], self.sha("refs/heads/main", self.origin))

    def test_a_branch_that_was_rewritten_is_shown_to_the_owner(self) -> None:
        for depth in ((), ("--depth", "1"), ("--depth", "2"), ("--depth", "50")):
            with self.subTest(depth):
                self.reviewing()
                self.theirs("checkout", "--quiet", self.branch)
                self.theirs("commit", "--quiet", "--amend", "-m", "something else")
                self.commits({"app.py": APP + BYE + "# colleague\n"})
                self.theirs("push", "--quiet", "--force", "origin", f"HEAD:{self.branch}")
                for branch in ("main", self.branch):
                    self.refetch(*depth, branch=branch)
                result = self.note(self.engine().resume())
                self.assertTrue(result.action["reason"].startswith(BLOCKS["head_unexpected"].reason), result.action)
                self.assertIn("the branch was rewritten", result.action["reason"])


if __name__ == "__main__":
    unittest.main()
