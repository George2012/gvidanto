"""Read-only Git access (P0-AC4, P0-AC8)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import _support  # noqa: F401
from _support import FakeRunner, Reply, git_args, is_git, real_git

from gvidanto import errors
from gvidanto.gitio import Git, is_read_only


class ReadOnlyListTest(unittest.TestCase):
    def test_read_only_commands(self) -> None:
        allowed = [
            ["rev-parse", "HEAD"],
            ["status", "--porcelain=v1"],
            ["ls-remote", "--heads", "origin"],
            ["remote", "get-url", "origin"],
            ["config", "--get", "user.name"],
            ["symbolic-ref", "--short", "HEAD"],
            ["worktree", "list"],
            ["branch", "--show-current"],
            ["show", "HEAD:README.md"],
            ["log", "-1"],
            ["diff", "a..b"],
        ]
        for args in allowed:
            with self.subTest(args=args):
                self.assertTrue(is_read_only(args))

    def test_mutating_commands_are_not_on_the_list(self) -> None:
        refused = [
            [],
            ["push", "origin", "main"],
            ["commit", "-m", "x"],
            ["fetch", "origin"],
            ["pull"],
            ["checkout", "main"],
            ["switch", "main"],
            ["reset", "--hard"],
            ["merge", "x"],
            ["rebase", "x"],
            ["tag", "v1"],
            ["add", "."],
            ["rm", "x"],
            ["clean", "-fd"],
            ["stash"],
            ["gc"],
            ["config", "user.name", "x"],
            ["config", "--unset", "user.name"],
            ["remote", "add", "x", "y"],
            ["remote", "set-url", "origin", "y"],
            ["branch", "-D", "x"],
            ["branch", "new"],
            ["worktree", "add", "../x"],
            ["update-ref", "refs/heads/x", "abc"],
        ]
        for args in refused:
            with self.subTest(args=args):
                self.assertFalse(is_read_only(args))

    def test_read_refuses_a_mutation_without_running_it(self) -> None:
        runner = FakeRunner()
        git = Git("somewhere", runner=runner)
        for args in (["push", "origin", "main"], ["fetch"], ["commit", "-m", "x"]):
            with self.subTest(args=args), self.assertRaises(errors.ReadOnlyViolation):
                git.read(args)
        self.assertEqual(runner.calls, [])


class GitCommandShapeTest(unittest.TestCase):
    def test_directory_and_lock_flags_are_passed_as_arguments(self) -> None:
        runner = FakeRunner().on(is_git, Reply(0, "abc\n", ""))
        Git("C:/work dir/проект", runner=runner).read(["rev-parse", "HEAD"])
        argv = runner.calls[0].argv
        self.assertEqual(argv[0], "git")
        self.assertEqual(argv[1:3], ("-C", "C:/work dir/проект"))
        self.assertIn("--no-optional-locks", argv)
        self.assertEqual(git_args(argv), ["rev-parse", "HEAD"])

    def test_failure_becomes_git_error(self) -> None:
        runner = FakeRunner().on(is_git, Reply(128, "", "fatal: not a git repository\n"))
        with self.assertRaises(errors.GitError) as caught:
            Git("x", runner=runner).read(["rev-parse", "HEAD"])
        self.assertIn("not a git repository", caught.exception.message)

    def test_toplevel_outside_a_repository_is_none(self) -> None:
        runner = FakeRunner().on(is_git, Reply(128, "", "fatal: not a git repository\n"))
        self.assertIsNone(Git("x", runner=runner).toplevel())

    def test_remote_branch_sha_parses_ls_remote(self) -> None:
        output = "1111111111111111111111111111111111111111\trefs/heads/main-old\n" \
                 "2222222222222222222222222222222222222222\trefs/heads/main\n"
        runner = FakeRunner().on(is_git, Reply(0, output, ""))
        self.assertEqual(Git("x", runner=runner).remote_branch_sha("main"), "2" * 40)

    def test_remote_branch_sha_missing_branch(self) -> None:
        runner = FakeRunner().on(is_git, Reply(0, "", ""))
        self.assertIsNone(Git("x", runner=runner).remote_branch_sha("main"))

    def test_remote_branch_sha_failure(self) -> None:
        runner = FakeRunner().on(is_git, Reply(128, "", "fatal: could not read from remote repository\n"))
        with self.assertRaises(errors.GitError):
            Git("x", runner=runner).remote_branch_sha("main")


class RealRepositoryTest(unittest.TestCase):
    """Real Git in a directory whose name has spaces and non-ASCII letters."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="gvidanto test ")
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.remote = base / "remote repo.git"
        self.work = base / "work tree проект"
        self.remote.mkdir()
        self.work.mkdir()
        real_git(self.remote, "init", "--quiet", "--bare", "--initial-branch=main")
        real_git(self.work, "init", "--quiet", "--initial-branch=main")
        (self.work / "README.md").write_text("demo\n", encoding="utf-8")
        real_git(self.work, "add", "README.md")
        real_git(self.work, "commit", "--quiet", "-m", "first")
        real_git(self.work, "remote", "add", "origin", str(self.remote))
        real_git(self.work, "push", "--quiet", "origin", "main")
        self.git = Git(str(self.work))

    def test_reads_the_repository(self) -> None:
        head = real_git(self.work, "rev-parse", "HEAD").strip()
        self.assertTrue(Path(self.git.toplevel()).samefile(self.work))
        self.assertEqual(self.git.head_sha(), head)
        self.assertEqual(self.git.current_branch(), "main")
        self.assertEqual(self.git.remote_branch_sha("main"), head)
        self.assertIsNone(self.git.remote_branch_sha("missing"))
        self.assertTrue(Path(self.git.remote_url("origin")).samefile(self.remote))
        self.assertIsNone(self.git.remote_url("upstream"))
        self.assertEqual(self.git.dirty_paths(), [])

    def test_reports_untracked_and_modified_paths_without_touching_them(self) -> None:
        (self.work / "новый файл.txt").write_text("x\n", encoding="utf-8")
        (self.work / "README.md").write_text("changed\n", encoding="utf-8")
        index = self.work / ".git" / "index"
        before = index.read_bytes()
        self.assertEqual(sorted(self.git.dirty_paths()), ["README.md", "новый файл.txt"])
        self.assertEqual(index.read_bytes(), before)
        self.assertEqual((self.work / "README.md").read_text(encoding="utf-8"), "changed\n")

    def test_subdirectory_resolves_to_the_same_root(self) -> None:
        nested = self.work / "a b" / "c"
        nested.mkdir(parents=True)
        self.assertTrue(Path(Git(str(nested)).toplevel()).samefile(self.work))

    def test_detached_head_has_no_branch(self) -> None:
        real_git(self.work, "checkout", "--quiet", "--detach", "HEAD")
        self.assertIsNone(self.git.current_branch())
        self.assertIsNotNone(self.git.head_sha())


if __name__ == "__main__":
    unittest.main()
