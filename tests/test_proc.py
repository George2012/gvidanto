"""Starting external programs without a shell (P0-AC6, P0-AC8)."""

from __future__ import annotations

import os
import stat
import sys
import subprocess
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path
from typing import Any

import _support  # noqa: F401

from gvidanto import errors, proc


class RunTest(unittest.TestCase):
    def test_captures_utf8_output(self) -> None:
        done = proc.run([sys.executable, "-c", "print('héllo ✓ привет')"])
        self.assertTrue(done.ok)
        self.assertEqual(done.stdout.strip(), "héllo ✓ привет")

    def test_non_zero_exit_is_returned_not_raised(self) -> None:
        done = proc.run([sys.executable, "-c", "import sys; sys.stderr.write('bad'); sys.exit(3)"])
        self.assertFalse(done.ok)
        self.assertEqual(done.returncode, 3)
        self.assertEqual(done.stderr, "bad")

    def test_arguments_are_not_interpreted_by_a_shell(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto proc ") as tmp:
            marker = Path(tmp) / "created by shell"
            payload = f'x; echo hacked > "{marker}" && $(touch "{marker}") | `id`'
            done = proc.run([sys.executable, "-c", "import sys; print(sys.argv[1])", payload])
            self.assertEqual(done.stdout.strip(), payload)
            self.assertFalse(marker.exists())

    def test_input_is_passed_on_standard_input(self) -> None:
        done = proc.run([sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"], input="данные")
        self.assertEqual(done.stdout.strip(), "ДАННЫЕ")

    def test_working_directory_with_spaces(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto proc ") as tmp:
            folder = Path(tmp) / "a b" / "в г"
            folder.mkdir(parents=True)
            done = proc.run([sys.executable, "-c", "import os; print(os.getcwd())"], cwd=str(folder))
            self.assertTrue(Path(done.stdout.strip()).samefile(folder))

    def test_missing_program(self) -> None:
        with self.assertRaises(errors.ToolMissing):
            proc.run(["gvidanto-no-such-program-xyz", "--version"])
        with self.assertRaises(errors.ToolMissing):
            proc.run([])

    def test_timeout(self) -> None:
        with self.assertRaises(errors.ToolTimeout):
            proc.run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.5)


class NetworkGuardTest(unittest.TestCase):
    """P4-AC7: with the guard on, nothing that would reach a network starts, and the attempt is recorded."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="gvidanto guard ü "))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.log = self.tmp / "network.log"

    def guarded(self) -> "unittest.mock._patch[Any]":
        """The guard on, with no Git configuration of the developer's own (review round 3 of P5, note 4):
        an empty user file and no system file."""
        empty = self.tmp / "empty.gitconfig"
        empty.write_text("", encoding="utf-8")
        home = self.tmp / "home"
        home.mkdir(exist_ok=True)
        # ``GIT_CONFIG_GLOBAL`` needs Git 2.32; an empty home and XDG folder cover older ones (review
        # round 4 of P5, note 6).
        return unittest.mock.patch.dict(
            os.environ, {proc.OFFLINE_VARIABLE: "1", proc.NETWORK_LOG_VARIABLE: str(self.log),
                         "GIT_CONFIG_GLOBAL": str(empty), "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(home),
                         "XDG_CONFIG_HOME": str(home / ".config")}
        )

    def test_what_would_reach_a_network_is_named(self) -> None:
        refused = [
            ["gh", "api", "user"],
            ["GH.EXE", "auth", "status"],
            [os.path.join("somewhere", "gh.cmd"), "pr", "list"],
            ["curl", "https://example.invalid"],
            ["wget.exe", "x"],
            ["ssh", "git@example.invalid"],
            ["git", "-C", "here", "fetch", "https://example.invalid/example/reports.git"],
            ["git", "-c", "core.quotepath=off", "clone", "--quiet", "git@example.invalid:example/reports.git", "c"],
            ["git", "push", "--repo=ssh://example.invalid/example/reports.git"],
            ["git", "ls-remote", "git://example.invalid/reports"],
        ]
        for argv in refused:
            with self.subTest(argv=argv):
                self.assertIsNotNone(proc.network_attempt(argv))
        allowed = [
            ["gh", "--version"],
            ["gh", "version"],
            [sys.executable, "-c", "print('https://example.invalid')"],
            ["git", "remote", "add", "origin", "https://github.com/example/reports.git"],
            ["git", "-C", "here", "fetch", "origin"],
            ["git", "clone", "--no-checkout", "C:/work/origin.git", "copy"],
            ["git", "push", "file:///work/origin.git", "main"],
            ["git", "status"],
            [],
        ]
        for argv in allowed:
            with self.subTest(argv=argv):
                self.assertIsNone(proc.network_attempt(argv))

    def test_a_refused_program_is_not_started_and_the_attempt_is_recorded(self) -> None:
        with self.guarded():
            for argv in (["gh", "api", "user"], ["curl", "https://user:secret@example.invalid/x"]):
                with self.subTest(argv=argv[0]):
                    # Refused before it is looked up: whether it is installed plays no part.
                    with self.assertRaises(errors.NetworkOff) as caught:
                        proc.run(argv)
                    self.assertIsInstance(caught.exception, errors.ToolMissing)
                    self.assertIn(proc.OFFLINE_VARIABLE, caught.exception.message)
            with self.assertRaises(errors.NetworkOff):
                proc.run_bytes(["git", "ls-remote", "https://example.invalid/example/reports.git"])
        lines = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual([line.split()[0] for line in lines], ["gh", "curl", "git"])
        self.assertNotIn("secret", self.log.read_text(encoding="utf-8"))

    def test_without_the_guard_nothing_is_recorded(self) -> None:
        with unittest.mock.patch.dict(os.environ, {proc.NETWORK_LOG_VARIABLE: str(self.log)}):
            os.environ.pop(proc.OFFLINE_VARIABLE, None)
            self.assertFalse(proc.offline())
            done = proc.run([sys.executable, "-c", "import os; print(os.environ.get('GIT_ALLOW_PROTOCOL'))"],
                            env={**os.environ, "GIT_ALLOW_PROTOCOL": "ssh:file"})
        self.assertEqual(done.stdout.strip(), "ssh:file")
        self.assertFalse(self.log.exists())

    def test_children_keep_the_guard_and_git_uses_local_paths_only(self) -> None:
        script = "import os; print(os.environ.get('GIT_ALLOW_PROTOCOL'), os.environ.get('GVIDANTO_OFFLINE'))"
        with self.guarded():
            # Also an environment the caller built itself, that asks for more.
            done = proc.run([sys.executable, "-c", script], env={"SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
                                                                 "GIT_ALLOW_PROTOCOL": "https:file"})
            self.assertEqual(done.stdout.split(), ["file", "1"])
            repo = self.tmp / "repo"
            proc.run(["git", "init", "--quiet", str(repo)])
            proc.run(["git", "-C", str(repo), "remote", "add", "origin", "https://example.invalid/reports.git"])
            # A remote named by Git: its address is read, and the attempt is refused and recorded
            # (review round 1 of P4, F6).
            with self.assertRaises(errors.NetworkOff):
                proc.run(["git", "-C", str(repo), "fetch", "origin"], timeout=30)
            # A group of remotes, which the guard does not resolve (D-079): Git itself refuses the transport
            # before any connection.
            proc.run(["git", "-C", str(repo), "config", "remotes.everything", "origin"])
            updated = proc.run(["git", "-C", str(repo), "fetch", "--multiple", "everything"], timeout=30)
        self.assertFalse(updated.ok)
        self.assertIn("transport 'https' not allowed", updated.stderr)
        lines = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("git -C "), lines)
        self.assertIn("fetch", lines[0])

    def test_a_git_command_through_a_named_remote_is_refused_and_recorded(self) -> None:
        """Review round 1 of P4, F6: the address of a named remote is read; a non-local one is an attempt."""
        repo = self.tmp / "repo"
        local = self.tmp / "local origin.git"
        with self.guarded():
            proc.run(["git", "init", "--quiet", str(repo)])
            proc.run(["git", "init", "--quiet", "--bare", str(local)])
            proc.run(["git", "-C", str(repo), "remote", "add", "origin", "https://user:secret@example.invalid/r.git"])
            proc.run(["git", "-C", str(repo), "remote", "add", "near", str(local)])
            proc.run(["git", "-C", str(repo), "remote", "add", "rewritten", "gh:example/r.git"])
            proc.run(["git", "-C", str(repo), "config", "url.https://example.invalid/.insteadOf", "gh:"])
            proc.run(["git", "-C", str(repo), "remote", "add", "pushes-out", str(local)])
            proc.run(["git", "-C", str(repo), "remote", "set-url", "--push", "pushes-out", "git@example.invalid:r.git"])
            refused = [
                ["git", "-C", str(repo), "fetch", "origin"],
                ["git", "-C", str(repo), "fetch", "--quiet", "--no-tags", "origin", "main"],
                ["git", "-C", str(repo), "fetch"],
                ["git", "-C", str(repo), "ls-remote", "--heads", "origin", "refs/heads/main"],
                ["git", "-C", str(repo), "push", "--repo=origin"],
                ["git", "-C", str(repo), "fetch", "rewritten"],
                ["git", "-C", str(repo), "push", "pushes-out", "HEAD:refs/heads/main"],
            ]
            for argv in refused:
                with self.subTest(argv=argv[3:]):
                    with self.assertRaises(errors.NetworkOff) as caught:
                        proc.run(argv, timeout=30)
                    self.assertIn("through the remote", caught.exception.message)
            proc.run(["git", "init", "--quiet", str(self.tmp / "plain")])
            for argv in (["git", "-C", str(repo), "ls-remote", "--heads", "near"],
                         # Only where a push goes leaves the machine: reading from it does not.
                         ["git", "-C", str(repo), "ls-remote", "--heads", "pushes-out"],
                         ["git", "-C", str(repo), "fetch", "--quiet", "pushes-out"],
                         ["git", "-C", str(repo), "ls-remote", "--get-url", "origin"],
                         ["git", "-C", str(repo), "remote", "get-url", "origin"],
                         ["git", "-C", str(self.tmp / "plain"), "fetch", "origin"]):
                with self.subTest(argv=argv[3:]):
                    proc.run(argv, timeout=30)  # not refused; a missing remote is Git's own error
        lines = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), len(refused))
        self.assertTrue(all(line.startswith("git -C ") for line in lines), lines)
        self.assertNotIn("secret", self.log.read_text(encoding="utf-8"))
        # The guard off: nothing is looked up or recorded.
        os.environ.pop(proc.OFFLINE_VARIABLE, None)
        self.assertIsNone(proc.network_attempt(["git", "-C", str(repo), "fetch", "origin"]))

    def test_ls_remote_without_a_name_remote_update_and_all_are_checked(self) -> None:
        """Review round 2 of P4, N1: ``ls-remote`` alone reaches origin; ``remote update`` and ``--all`` every remote."""
        repo = self.tmp / "repo"
        local = self.tmp / "local origin.git"
        with self.guarded():
            proc.run(["git", "init", "--quiet", str(repo)])
            proc.run(["git", "init", "--quiet", "--bare", str(local)])
            proc.run(["git", "-C", str(repo), "remote", "add", "near", str(local)])
            proc.run(["git", "-C", str(repo), "remote", "add", "origin", "https://user:secret@example.invalid/r.git"])
            refused = [
                ["git", "-C", str(repo), "ls-remote"],
                ["git", "-C", str(repo), "ls-remote", "--heads"],
                ["git", "-C", str(repo), "remote", "update"],
                ["git", "-C", str(repo), "remote", "update", "near"],  # what a default group selects is unknown
                ["git", "-C", str(repo), "remote", "update", "--prune"],
                ["git", "-C", str(repo), "fetch", "--all"],
                ["git", "-C", str(repo), "pull", "--all"],
                ["git", "-C", str(repo), "push", "--all"],  # every branch, to origin
            ]
            for argv in refused:
                with self.subTest(argv=argv[3:]):
                    with self.assertRaises(errors.NetworkOff) as caught:
                        proc.run(argv, timeout=30)
                    self.assertIn("through the remote origin", caught.exception.message)
            self.assertIn("git remote update through", proc.named_remote_attempt(refused[2]) or "")
            # Only local remotes: nothing is refused, and Git does the rest.
            proc.run(["git", "-C", str(repo), "remote", "set-url", "origin", str(local)])
            for argv in (["git", "-C", str(repo), "remote", "update"],
                         ["git", "-C", str(repo), "fetch", "--all"],
                         ["git", "-C", str(repo), "ls-remote"],
                         ["git", "-C", str(repo), "remote", "show"]):
                with self.subTest(argv=argv[3:]):
                    proc.run(argv, timeout=30)
        lines = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), len(refused))
        self.assertNotIn("secret", self.log.read_text(encoding="utf-8"))

    def test_remote_subcommands_that_contact_a_remote_are_checked(self) -> None:
        """Review round 3 of P4, F2: ``remote -v update``, ``remote show``, ``prune`` and ``set-head --auto``."""
        repo = self.tmp / "repo"
        local = self.tmp / "local origin.git"
        with self.guarded():
            proc.run(["git", "init", "--quiet", str(repo)])
            proc.run(["git", "init", "--quiet", "--bare", str(local)])
            proc.run(["git", "-C", str(repo), "remote", "add", "origin", "https://user:secret@example.invalid/r.git"])
            refused = [
                ["git", "-C", str(repo), "remote", "-v", "update"],
                ["git", "-C", str(repo), "remote", "--verbose", "update"],
                ["git", "-C", str(repo), "remote", "show", "origin"],
                ["git", "-C", str(repo), "remote", "prune", "origin"],
                ["git", "-C", str(repo), "remote", "set-head", "origin", "--auto"],
            ]
            for argv in refused:
                with self.subTest(argv=argv[3:]):
                    with self.assertRaises(errors.NetworkOff) as caught:
                        proc.run(argv, timeout=30)
                    self.assertIn("through the remote origin", caught.exception.message)
            # Local forms of ``git remote`` are not refused.
            for argv in (["git", "-C", str(repo), "remote", "-v"],
                         ["git", "-C", str(repo), "remote", "show"],
                         ["git", "-C", str(repo), "remote", "show", "-n", "origin"],
                         ["git", "-C", str(repo), "remote", "get-url", "origin"]):
                with self.subTest(argv=argv[3:]):
                    proc.run(argv, timeout=30)
        lines = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), len(refused))
        self.assertNotIn("secret", self.log.read_text(encoding="utf-8"))

    def test_a_remote_whose_name_has_a_slash_and_remote_add_fetch_are_checked(self) -> None:
        """Review round 4 of P4, F3: Git allows ``up/stream``; ``remote add -f`` fetches from its address at once."""
        repo = self.tmp / "repo"
        local = self.tmp / "local origin.git"
        with self.guarded():
            proc.run(["git", "init", "--quiet", str(repo)])
            proc.run(["git", "init", "--quiet", "--bare", str(local)])
            proc.run(["git", "-C", str(repo), "remote", "add", "up/stream",
                      "https://user:secret@example.invalid/r.git"])
            proc.run(["git", "-C", str(repo), "remote", "add", "near/by", str(local)])
            named = [
                ["git", "-C", str(repo), "fetch", "up/stream"],
                ["git", "-C", str(repo), "pull", "up/stream", "main"],
                ["git", "-C", str(repo), "push", "up/stream", "HEAD:refs/heads/main"],
                ["git", "-C", str(repo), "push", "--repo=up/stream"],
                ["git", "-C", str(repo), "ls-remote", "--heads", "up/stream"],
                ["git", "-C", str(repo), "remote", "show", "up/stream"],
                ["git", "-C", str(repo), "remote", "prune", "up/stream"],
                ["git", "-C", str(repo), "remote", "set-head", "up/stream", "--auto"],
                ["git", "-C", str(repo), "archive", "--remote=up/stream", "HEAD"],
                ["git", "-C", str(repo), "archive", "--remote", "up/stream", "HEAD"],
            ]
            for argv in named:
                with self.subTest(argv=argv[3:]):
                    with self.assertRaises(errors.NetworkOff) as caught:
                        proc.run(argv, timeout=30)
                    self.assertIn("through the remote up/stream", caught.exception.message)
            added = [
                ["git", "-C", str(repo), "remote", "add", "-f", "x", "https://example.invalid/x.git"],
                ["git", "-C", str(repo), "remote", "add", "--fetch", "x", "ssh://example.invalid/x.git"],
                ["git", "-C", str(repo), "remote", "add", "-t", "main", "-f", "x", "git@example.invalid:x.git"],
                ["git", "-C", str(repo), "remote", "add", "-ft", "main", "x", "https://example.invalid/x.git"],
                ["git", "-C", str(repo), "remote", "-v", "add", "-m", "main", "--fetch", "x",
                 "https://user:secret@example.invalid/x.git"],
                ["git", "-C", str(repo), "remote", "add", "-f", "--", "x", "https://example.invalid/x.git"],
            ]
            for argv in added:
                with self.subTest(argv=argv[3:]):
                    with self.assertRaises(errors.NetworkOff) as caught:
                        proc.run(argv, timeout=30)
                    self.assertIn("git remote add --fetch with the remote address", caught.exception.message)
            self.assertNotIn("x", proc.run(["git", "-C", str(repo), "remote"]).stdout.split())  # never started
            # Not refused: a local name with a slash, adding without a fetch, a fetch from a local path,
            # ``--no-fetch`` after ``-f``, and ``-t f`` (a branch named f, not the option).
            for argv in (["git", "-C", str(repo), "fetch", "near/by"],
                         ["git", "-C", str(repo), "remote", "show", "near/by"],
                         ["git", "-C", str(repo), "remote", "add", "plain", "https://example.invalid/p.git"],
                         ["git", "-C", str(repo), "remote", "add", "-f", "close", str(local)],
                         ["git", "-C", str(repo), "remote", "add", "-f", "--no-fetch", "late",
                          "https://example.invalid/l.git"],
                         ["git", "-C", str(repo), "remote", "add", "-t", "f", "branchy",
                          "https://example.invalid/b.git"],
                         ["git", "-C", str(repo), "remote", "show", "-n", "up/stream"],
                         ["git", "-C", str(repo), "archive", "--remote=near/by", "HEAD"],
                         ["git", "-C", str(repo), "archive", "HEAD"]):
                with self.subTest(argv=argv[3:]):
                    proc.run(argv, timeout=30)
        lines = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), len(named) + len(added))
        self.assertNotIn("secret", self.log.read_text(encoding="utf-8"))

    def test_a_remote_whose_name_no_pattern_lists_is_checked(self) -> None:
        """Review round 5 of P4, F1: every name Git accepts is looked up, not only the ones a pattern lists."""
        repo = self.tmp / "repo"
        local = self.tmp / "local origin.git"
        names = ("_up", "my@remote", "up+stream", "üp")
        with self.guarded():
            proc.run(["git", "init", "--quiet", str(repo)])
            proc.run(["git", "init", "--quiet", "--bare", str(local)])
            for index, name in enumerate(names):
                added = proc.run(["git", "-C", str(repo), "remote", "add", name,
                                  f"https://user:secret{index}@example.invalid/r{index}.git"])
                self.assertEqual(added.returncode, 0, (name, added.stderr))
            proc.run(["git", "-C", str(repo), "remote", "add", "_near", str(local)])
            listed = proc.run(["git", "-C", str(repo), "remote"]).stdout.split()
            self.assertEqual(sorted(listed), sorted([*names, "_near"]))
            refused = []
            for name in names:
                refused += [
                    ["git", "-C", str(repo), "fetch", name],
                    ["git", "-C", str(repo), "push", name, "HEAD:refs/heads/main"],
                    ["git", "-C", str(repo), "push", f"--repo={name}"],
                    ["git", "-C", str(repo), "ls-remote", name],
                    ["git", "-C", str(repo), "remote", "show", name],
                    ["git", "-C", str(repo), "archive", f"--remote={name}", "HEAD"],
                ]
            for argv in refused:
                with self.subTest(argv=argv[3:]):
                    with self.assertRaises(errors.NetworkOff) as caught:
                        proc.run(argv, timeout=30)
                    self.assertIn("through the remote ", caught.exception.message)
            # Not refused: a local remote with an unusual name, and arguments that name no remote.
            for argv in (["git", "-C", str(repo), "fetch", "_near"],
                         ["git", "-C", str(repo), "fetch", str(local), "main:refs/heads/copy"],
                         ["git", "-C", str(repo), "remote", "show", "-n", "üp"]):
                with self.subTest(argv=argv[3:]):
                    proc.run(argv, timeout=30)
        text = self.log.read_text(encoding="utf-8")
        self.assertEqual(len(text.splitlines()), len(refused))
        self.assertNotIn("secret", text)

    def test_a_remote_git_lists_nowhere_or_cannot_name_is_checked(self) -> None:
        """Review rounds 1 and 2 of P5, F1 and F2: remotes of the old files, of ``-c`` and of the user's
        configuration, with several addresses or with an ``insteadOf`` alias as their push address."""
        repo = self.tmp / "repo"
        user = self.tmp / "user.gitconfig"
        user.write_text(
            "[remote \"gl\"]\n\turl = .\n\turl = https://user:secret5@example.invalid/g.git\n", encoding="utf-8")
        with self.guarded():
            proc.run(["git", "init", "--quiet", str(repo)])
            (repo / ".git" / "branches").mkdir(exist_ok=True)
            (repo / ".git" / "branches" / "br").write_text(
                "https://user:secret1@example.invalid/b.git#main\n", encoding="utf-8")
            (repo / ".git" / "remotes").mkdir(exist_ok=True)
            (repo / ".git" / "remotes" / "rm").write_text(
                "URL: .\nURL: https://user:secret2@example.invalid/r.git\nPull: refs/heads/main:refs/heads/main\n",
                encoding="utf-8")
            legacy = subprocess.run(["git", "-C", str(repo), "ls-remote", "--get-url", "br"],
                                    capture_output=True, text=True, check=False).stdout.strip()
            common = subprocess.run(["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                    capture_output=True, text=True, check=False).stdout.strip()
            if not os.path.isabs(common):
                legacy = "br"  # Git before 2.31: the guard leaves the old files to GIT_ALLOW_PROTOCOL
            config = ["-c", "remote.ev.url=https://user:secret3@example.invalid/e.git"]
            push_only = ["-c", "remote.pv.url=.", "-c", "remote.pv.pushurl=https://user:secret4@example.invalid/p.git"]
            two = ["-c", "remote.tw.url=.", "-c", "remote.tw.url=https://user:secret6@example.invalid/t.git"]
            alias = ["-c", "url.https://user:secret7@example.invalid/.insteadOf=zz:", "-c", "remote.pa.url=.",
                     "-c", "remote.pa.pushurl=zz:p.git"]
            refused = [
                ["git", "-C", str(repo), *config, "fetch", "ev"],
                ["git", "-C", str(repo), *config, "push", "ev", "HEAD:refs/heads/main"],
                ["git", "-C", str(repo), *push_only, "push", "pv", "HEAD:refs/heads/main"],
                ["git", "-C", str(repo), *two, "push", "tw", "HEAD:refs/heads/main"],
                ["git", "-C", str(repo), *two, "fetch", "tw"],
                ["git", "-C", str(repo), *alias, "push", "pa", "HEAD:refs/heads/main"],
                # Review round 4 of P5, note 3: a name with a character ``splitlines`` would split at.
                ["git", "-C", str(repo), "-c", "remote.a\u2028b.url=https://user:secret8@example.invalid/s.git",
                 "fetch", "a\u2028b"],
            ]
            if legacy != "br":
                refused += [
                    ["git", "-C", str(repo), "fetch", "br"],
                    ["git", "-C", str(repo), "pull", "br", "main"],
                    ["git", "-C", str(repo), "push", "br", "HEAD:refs/heads/main"],
                    ["git", "-C", str(repo), "fetch", "rm"],
                    ["git", "-C", str(repo), "ls-remote", "rm"],
                ]
            with unittest.mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(user)}):
                refused += [["git", "-C", str(repo), "fetch", "gl"], ["git", "-C", str(repo), "push", "gl", "HEAD:x"]]
                for argv in refused:
                    with self.subTest(argv=argv[3:]):
                        with self.assertRaises(errors.NetworkOff) as caught:
                            proc.run(argv, timeout=30)
                        self.assertIn("through the remote ", caught.exception.message)
            # Not refused: the fetch address of the push-only remote is local, and a refspec, a path or
            # ``.`` is no remote and is not looked up.
            for argv in (["git", "-C", str(repo), *push_only, "fetch", "pv"],
                         # Review round 4 of P5, note 5: an address that starts with ``-`` is no option.
                         ["git", "-C", str(repo), "-c", "remote.dash.url=--upload-pack=x", "-c",
                          "remote.origin.url=https://user:secret9@example.invalid/o.git", "fetch", "dash"],
                         ["git", "-C", str(repo), "fetch", ".", "HEAD:main"],
                         ["git", "-C", str(repo), *alias, "fetch", ".", "zz:x"]):
                with self.subTest(argv=argv[3:]):
                    proc.run(argv, timeout=30)
        text = self.log.read_text(encoding="utf-8")
        self.assertEqual(len(text.splitlines()), len(refused))
        self.assertNotIn("secret", text)
        if legacy == "br":
            self.skipTest("this Git does not read remotes from .git/branches and .git/remotes, or the guard "
                          "cannot find them")

    def test_a_configured_remote_is_checked_outside_a_repository(self) -> None:
        """Review round 3 of P5, F1: ``ls-remote`` and ``archive --remote`` need no repository and read the
        remotes of ``-c`` and of the user's configuration; ``git remote`` cannot list them there."""
        outside = self.tmp / "outside"
        outside.mkdir()
        user = self.tmp / "user.gitconfig"
        user.write_text("[remote \"gl\"]\n\turl = ssh://git@example.invalid/g.git\n", encoding="utf-8")
        config = ["-c", "remote.x.url=ssh://git@example.invalid/s.git"]
        refused = [
            ["git", *config, "ls-remote", "x"],
            ["git", *config, "archive", "--remote=x", "HEAD"],
            ["git", *config, "archive", "--remote", "x", "HEAD"],
            ["git", "ls-remote", "gl"],
            ["git", "archive", "--remote=gl", "HEAD"],
        ]
        with self.guarded(), unittest.mock.patch.dict(
            os.environ, {"GIT_CEILING_DIRECTORIES": str(self.tmp), "GIT_CONFIG_GLOBAL": str(user)}
        ):
            for argv in refused:
                with self.subTest(argv=argv[1:]):
                    with self.assertRaises(errors.NetworkOff) as caught:
                        proc.run(argv, cwd=str(outside), timeout=30)
                    self.assertIn("through the remote ", caught.exception.message)
        self.assertEqual(len(self.log.read_text(encoding="utf-8").splitlines()), len(refused))

    @unittest.skipUnless(os.name == "nt", "batch files exist on Windows only")
    def test_a_git_batch_file_gets_no_lookup_with_an_argument_it_would_parse(self) -> None:
        """Review round 2 of P5, F1: the lookups run before ``run`` refuses such an argument."""
        tools = self.tmp / "tools"
        tools.mkdir()
        (tools / "git.cmd").write_text("@echo decoy\r\n", encoding="utf-8")
        work = self.tmp / "work"
        work.mkdir()
        with self.guarded(), unittest.mock.patch.dict(os.environ, {"PATH": str(tools) + os.pathsep + os.environ["PATH"]}):
            for argv in (["git", "fetch", "origin", "HEAD:refs/heads/a&type;nul>marker.txt"],
                         ["git", "-c", "x.y=a&type;nul>marker.txt", "fetch", "origin"]):
                with self.subTest(argv=argv[1:]):
                    with self.assertRaises(errors.ToolMissing):
                        proc.run(argv, cwd=str(work))
        self.assertEqual(sorted(path.name for path in work.iterdir()), [])
        self.assertFalse(self.log.exists() and self.log.read_text(encoding="utf-8").strip())

    def test_a_child_keeps_the_log_its_caller_named_and_otherwise_gets_this_one(self) -> None:
        """An acceptance run inside the tests records its children's attempts in its own log."""
        script = "import os; print(os.environ.get('GVIDANTO_NETWORK_LOG'))"
        own = str(self.tmp / "inner.log")
        with self.guarded():
            named = proc.run([sys.executable, "-c", script], env={**os.environ, proc.NETWORK_LOG_VARIABLE: own})
            # An environment the caller built from a console without UTF-8 mode (review round 1 of P4, F3):
            # the path has a non-ASCII letter, and the child still answers in UTF-8.
            legacy = {key: value for key, value in os.environ.items()
                      if key not in (proc.NETWORK_LOG_VARIABLE, "PYTHONUTF8", "PYTHONIOENCODING")}
            unnamed = proc.run([sys.executable, "-c", script], env=legacy)
        self.assertEqual(named.stdout.strip(), own)
        self.assertEqual(unnamed.stdout.strip(), str(self.log))
        self.assertIn("ü", unnamed.stdout)

    def test_a_python_child_answers_in_utf8_in_an_environment_its_caller_built(self) -> None:
        """Review round 1 of P4, F3: proc reads UTF-8, so a Python child is asked to write it."""
        legacy = {key: value for key, value in os.environ.items() if key not in ("PYTHONUTF8", "PYTHONIOENCODING")}
        done = proc.run([sys.executable, "-c", "print('héllo ✓ привет')"], env=legacy)
        self.assertEqual(done.stdout.strip(), "héllo ✓ привет")
        # A caller's own choice is kept.
        chosen = proc.run([sys.executable, "-c", "import os; print(os.environ['PYTHONIOENCODING'])"],
                          env={**legacy, "PYTHONIOENCODING": "utf-8:surrogateescape"})
        self.assertEqual(chosen.stdout.strip(), "utf-8:surrogateescape")


class EnvironmentTest(unittest.TestCase):
    def test_base_env_disables_prompts_and_optional_locks(self) -> None:
        env = proc.base_env({"EXTRA": "1"})
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["GIT_OPTIONAL_LOCKS"], "0")
        self.assertEqual(env["GH_PROMPT_DISABLED"], "1")
        self.assertEqual(env["EXTRA"], "1")

    def test_base_env_drops_variables_that_redirect_git(self) -> None:
        inherited = {name: "elsewhere" for name in proc.REPOSITORY_VARIABLES}
        self.assertEqual(len(inherited), 8)
        with unittest.mock.patch.dict(os.environ, {**inherited, "GVIDANTO_TEST_MARKER": "kept"}):
            env = proc.base_env()
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                     "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX"):
            self.assertNotIn(name, env)
        self.assertEqual(env["GVIDANTO_TEST_MARKER"], "kept")

    def test_git_answers_for_the_named_directory_when_the_session_names_another(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto env ") as tmp:
            named = Path(tmp) / "named"
            other = Path(tmp) / "other"
            for repo in (named, other):
                repo.mkdir()
                _support.real_git(repo, "init", "--quiet", "--initial-branch=main")
            _support.real_git(other, "commit", "--quiet", "--allow-empty", "-m", "only here")
            hostile = {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}
            with unittest.mock.patch.dict(os.environ, hostile):
                done = proc.run(["git", "-C", str(named), "rev-list", "--all", "--count"])
        self.assertEqual(done.stdout.strip(), "0")

    def test_without_credentials_removes_tokens_only(self) -> None:
        env = {"GH_TOKEN": "a", "GITHUB_TOKEN": "b", "gh_enterprise_token": "c", "PATH": "/bin", "HOME": "/h"}
        self.assertEqual(proc.without_credentials(env), {"PATH": "/bin", "HOME": "/h"})


class ProgramLookupTest(unittest.TestCase):
    """A file in the project never runs in place of a real tool (R-ENV-3, R-CMD-7)."""

    NAME = "gvidanto-decoy-tool"

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="gvidanto lookup ")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.project = self.tmp / "project dir"
        self.project.mkdir()
        self.tools = self.tmp / "real tools"
        self.tools.mkdir()
        previous = os.getcwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(self.project)

    def _program(self, directory: Path) -> Path:
        if os.name == "nt":
            path = directory / (self.NAME + ".cmd")
            path.write_text("@echo off\r\necho decoy\r\n", encoding="ascii")
        else:
            path = directory / self.NAME
            path.write_text("#!/bin/sh\necho decoy\n", encoding="ascii")
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path

    def test_current_directory_is_never_searched(self) -> None:
        self._program(self.project)
        for path in ("", ".", os.pathsep.join(["", ".", "relative dir"]), str(self.project)):
            with self.subTest(path=path):
                self.assertIsNone(proc.which(self.NAME, path=path))

    def test_decoy_in_the_current_directory_is_not_started(self) -> None:
        self._program(self.project)
        with self.assertRaises(errors.ToolMissing):
            proc.run([self.NAME])

    def test_the_working_directory_of_a_call_is_not_searched_either(self) -> None:
        self._program(self.tools)
        os.chdir(self.tmp)
        found = proc.which(self.NAME, path=str(self.tools))
        self.assertIsNotNone(found)
        self.assertIsNone(proc.which(self.NAME, path=str(self.tools), avoid=(str(self.tools),)))

    def test_absolute_path_entry_is_used(self) -> None:
        program = self._program(self.tools)
        found = proc.which(self.NAME, path=os.pathsep.join([".", str(self.tools)]))
        self.assertIsNotNone(found)
        self.assertTrue(Path(found).samefile(program))

    def test_relative_program_path_is_refused(self) -> None:
        self._program(self.project)
        relative = os.path.join(".", self.NAME + (".cmd" if os.name == "nt" else ""))
        self.assertIsNone(proc.which(relative))
        with self.assertRaises(errors.ToolMissing):
            proc.run([relative])

    def test_search_directories_drops_empty_and_relative_entries(self) -> None:
        raw = os.pathsep.join(["", ".", "bin", str(self.tools), str(self.tools), str(self.project)])
        self.assertEqual(proc.search_directories(raw), [str(self.tools)])

    def test_only_paths_independent_of_the_current_directory_are_absolute(self) -> None:
        if os.name == "nt":
            table = {
                "C:\\tools": True,
                "c:/tools": True,
                "\\\\server\\share\\bin": True,
                "\\tools": False,
                "/usr/bin": False,
                "C:tools": False,
                "tools": False,
                ".": False,
                "": False,
            }
        else:
            table = {"/usr/bin": True, "usr/bin": False, ".": False, "": False}
        for path, expected in table.items():
            with self.subTest(path=path):
                self.assertEqual(proc.is_absolute(path), expected)

    @unittest.skipUnless(os.name == "nt", "drive letters exist on Windows only")
    def test_rooted_entries_without_a_drive_are_not_searched(self) -> None:
        self.assertEqual(proc.search_directories(os.pathsep.join(["\\tools", "C:x", "/usr/bin"])), [])

    def test_a_program_found_only_in_a_skipped_directory_is_explained(self) -> None:
        self._program(self.project)
        path = os.pathsep.join([str(self.project), str(self.tools)])
        self.assertIn("never searched", proc.why_missing(self.NAME, path=path))
        with unittest.mock.patch.dict(os.environ, {"PATH": path}):
            with self.assertRaises(errors.ToolMissing) as caught:
                proc.run([self.NAME])
        self.assertIn("never searched", caught.exception.message)
        self.assertIn("run from another directory", caught.exception.message)

    def test_a_program_that_exists_nowhere_gets_the_plain_message(self) -> None:
        path = os.pathsep.join([str(self.project), str(self.tools)])
        self.assertEqual(proc.why_missing(self.NAME, path=path), f"program not found on PATH: {self.NAME}")
        self.assertIn("absolute path", proc.why_missing(os.path.join("some dir", self.NAME), path=path))

    @unittest.skipUnless(os.name == "nt", "batch files exist on Windows only")
    def test_batch_file_gets_no_argument_the_command_interpreter_would_parse(self) -> None:
        self._program(self.tools)
        os.chdir(self.tmp)
        saved = os.environ.get("PATH", "")
        os.environ["PATH"] = str(self.tools) + os.pathsep + saved
        self.addCleanup(os.environ.__setitem__, "PATH", saved)
        self.assertEqual(proc.run([self.NAME, "--version"]).stdout.strip(), "decoy")
        for argument in ("a&calc", "x|y", "%PATH%", "two words", 'quote"d', "a^b"):
            with self.subTest(argument=argument):
                with self.assertRaises(errors.ToolMissing):
                    proc.run([self.NAME, argument])


class HeartbeatTest(unittest.TestCase):
    """A caller that has to act now and then while a program runs, from the thread that waits (F23)."""

    def setUp(self) -> None:
        patch = unittest.mock.patch.object(proc, "BEAT_SECONDS", 0.05)
        patch.start()
        self.addCleanup(patch.stop)

    def test_it_is_called_while_one_program_runs_and_its_output_is_whole(self) -> None:
        beats: list[float] = []
        code = ("import sys, time\ntext = sys.stdin.read()\n"
                "for n in range(6):\n    print(n, 'x' * 70000, flush=True)\n    time.sleep(0.1)\nprint(len(text))")
        with proc.heartbeat(lambda: beats.append(time.monotonic())):
            done = proc.run([sys.executable, "-c", code], input="y" * 200000, timeout=30.0)
        self.assertGreater(len(beats), 3)
        lines = done.stdout.splitlines()
        self.assertEqual((len(lines), lines[-1], done.returncode), (7, "200000", 0))
        count = len(beats)
        proc.run([sys.executable, "-c", "import time; time.sleep(0.2)"], timeout=30.0)
        self.assertEqual(len(beats), count)  # nothing outside the block

    def test_the_time_limit_of_the_program_stays_what_it_was(self) -> None:
        started = time.monotonic()
        with proc.heartbeat(lambda: None), self.assertRaises(errors.ToolTimeout):
            proc.run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.6)
        self.assertLess(time.monotonic() - started, 0.6 + proc.KILL_GRACE)

    def test_programs_of_the_beat_itself_give_none(self) -> None:
        beats: list[int] = []

        def beat() -> None:
            beats.append(1)
            if len(beats) == 1:
                proc.run([sys.executable, "-c", "import time; time.sleep(0.3)"], timeout=30.0)

        with proc.heartbeat(beat):
            proc.run([sys.executable, "-c", "import time; time.sleep(0.1)"], timeout=30.0)
        self.assertLess(len(beats), 4)

    def test_a_beat_that_refuses_stops_the_program_and_what_it_started(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
            mark = Path(name) / "mark"
            helper = "import sys, time\nwhile True:\n    open(sys.argv[1], 'a').write('x')\n    time.sleep(0.05)\n"
            code = ("import subprocess, sys, time\nsubprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]])\n"
                    "time.sleep(60)\n")

            def beat() -> None:
                if mark.exists():
                    raise errors.StoreConflict("the run changed")

            started = time.monotonic()
            with proc.heartbeat(beat), self.assertRaises(errors.StoreConflict):
                proc.run([sys.executable, "-c", code, helper, str(mark)], timeout=60.0)
            self.assertLess(time.monotonic() - started, 30.0)
            time.sleep(0.3)
            size = mark.stat().st_size
            time.sleep(0.4)
            self.assertEqual(mark.stat().st_size, size, "the helper process survived")

    def test_any_error_of_the_beat_stops_the_program(self) -> None:
        """Not only the module's own errors: nothing it started may go on without it."""
        for error in (OSError("disk"), KeyboardInterrupt()):
            with self.subTest(error=type(error).__name__), tempfile.TemporaryDirectory(
                    ignore_cleanup_errors=True) as name:
                mark = Path(name) / "mark"
                code = ("import sys, time\nwhile True:\n    open(sys.argv[1], 'a').write('x')\n"
                        "    time.sleep(0.05)\n")

                def beat() -> None:
                    if mark.exists():
                        raise error

                with proc.heartbeat(beat), self.assertRaises(type(error)):
                    proc.run([sys.executable, "-c", code, str(mark)], timeout=60.0)
                time.sleep(0.3)
                size = mark.stat().st_size
                time.sleep(0.3)
                self.assertEqual(mark.stat().st_size, size, "the program survived")

    def test_a_slow_beat_is_not_the_time_of_the_program(self) -> None:
        with proc.heartbeat(lambda: time.sleep(1.5)):
            done = proc.run([sys.executable, "-c", "import time; time.sleep(0.5); print('ended')"], timeout=1.2)
        self.assertEqual(done.stdout.strip(), "ended")

    def test_many_short_programs_give_a_beat_between_them(self) -> None:
        beats: list[int] = []
        until = time.monotonic() + 4 * proc.BEAT_SECONDS  # by the clock: how many programs that takes differs
        with proc.heartbeat(lambda: beats.append(1)):
            while time.monotonic() < until:
                proc.run([sys.executable, "-c", "pass"], timeout=30.0)
        self.assertTrue(beats)


class TimeoutTest(unittest.TestCase):
    def test_timeout_stops_helpers_that_keep_the_pipes_open(self) -> None:
        """A helper started by the child dies with it and cannot stretch the wait."""
        with tempfile.TemporaryDirectory(prefix="gvidanto timeout ") as name:
            beat = Path(name) / "heartbeat.txt"
            helper = (
                "import sys, time\n"
                "for _ in range(150):\n"
                "    open(sys.argv[1], 'a').write('x')\n"
                "    time.sleep(0.2)\n"
            )
            code = (
                "import subprocess, sys, time\n"
                "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]])\n"
                "time.sleep(60)\n"
            )
            started = time.monotonic()
            with self.assertRaises(errors.ToolTimeout):
                proc.run([sys.executable, "-c", code, helper, str(beat)], timeout=2.0)
            self.assertLess(time.monotonic() - started, 2.0 + proc.KILL_GRACE + 6.0)
            self.assertTrue(beat.exists(), "the helper never started")
            time.sleep(1.0)
            size = beat.stat().st_size
            time.sleep(1.0)
            self.assertEqual(beat.stat().st_size, size, "the helper process survived the timeout")

    #: A process that writes a mark into a file for half a minute, whoever waits for it.
    BEAT = (
        "import sys, time\n"
        "for _ in range(150):\n"
        "    open(sys.argv[1], 'a').write('x')\n"
        "    time.sleep(0.2)\n"
    )

    def silent(self, beat: Path) -> None:
        time.sleep(0.6)
        size = beat.stat().st_size
        time.sleep(0.8)
        self.assertEqual(beat.stat().st_size, size, "a process the module started is still at work")

    def test_a_background_process_that_keeps_the_output_open_is_no_timeout(self) -> None:
        """F27: the command ended with its own exit code; only the pipe stayed open."""
        with tempfile.TemporaryDirectory(prefix="gvidanto pipe ") as name:
            beat = Path(name) / "beat.txt"
            code = (
                "import subprocess, sys\n"
                "print('before', flush=True)\n"
                "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]])\n"
                "import time; time.sleep(0.5)\n"
                "sys.exit(int(sys.argv[3]))\n"
            )
            for number in (0, 3):
                with self.subTest(exit_code=number):
                    started = time.monotonic()
                    done = proc.run([sys.executable, "-c", code, self.BEAT, str(beat), str(number)], timeout=60.0)
                    self.assertLess(time.monotonic() - started, proc.DRAIN_SECONDS + 15.0)
                    self.assertEqual((done.returncode, done.stdout.strip(), done.output_open), (number, "before", True))
                    if os.name != "nt":
                        self.silent(beat)

    def test_a_command_whose_output_closes_with_it_says_nothing_about_a_background_process(self) -> None:
        done = proc.run([sys.executable, "-c", "print('x')"], timeout=20.0)
        self.assertFalse(done.output_open)
        self.assertFalse(proc.run_bytes([sys.executable, "-c", "print('x')"], timeout=20.0).output_open)

    def test_a_command_that_closed_its_output_still_runs_out_of_its_own_time(self) -> None:
        code = "import os, time\nos.close(1); os.close(2)\ntime.sleep(30)\n"
        started = time.monotonic()
        with self.assertRaises(errors.ToolTimeout):
            proc.run([sys.executable, "-c", code], timeout=1.0)
        self.assertLess(time.monotonic() - started, 10.0)

    def test_large_input_and_output_pass_through_whole(self) -> None:
        code = "import sys\ndata = sys.stdin.buffer.read()\nsys.stdout.buffer.write(data)\nsys.stderr.buffer.write(data)\n"
        data = bytes(range(256)) * 8192
        done = proc.run_bytes([sys.executable, "-c", code], input=data, timeout=60.0)
        self.assertEqual((done.stdout, done.returncode), (data, 0))
        text = proc.run([sys.executable, "-c", "print('a\\r\\nb\\u00e9')"], timeout=20.0)
        self.assertEqual(text.stdout, "a\nb\u00e9\n")

    @unittest.skipIf(os.name == "nt", "a signal from outside is a POSIX matter; Windows is in the test procedure")
    def test_cancelling_the_module_ends_the_whole_tree_it_started(self) -> None:
        """F26: SIGTERM and Ctrl+C end the check, its helper and a helper in a session of its own."""
        import signal
        import subprocess

        with tempfile.TemporaryDirectory(prefix="gvidanto cancel ") as name:
            other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
            self.addCleanup(other.wait)
            self.addCleanup(other.kill)
            for number in (signal.SIGTERM, signal.SIGINT):
                with self.subTest(signal=number.name):
                    beat, detached = Path(name) / f"beat-{number}", Path(name) / f"detached-{number}"
                    inner = (
                        "import signal, subprocess, sys, time\n"
                        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"  # it does not end by itself
                        "for path, own in ((sys.argv[2], False), (sys.argv[3], True)):\n"
                        "    subprocess.Popen([sys.executable, '-c', sys.argv[1], path], start_new_session=own)\n"
                        "time.sleep(60)\n"
                    )
                    module = (
                        "import signal, sys\nfrom gvidanto import cli, proc\n"
                        "signal.signal(signal.SIGINT, signal.default_int_handler)\n"  # a background job ignores it
                        "cli._main = lambda argv: proc.run([sys.executable, '-c', *argv], timeout=60).returncode\n"
                        "sys.exit(cli.main(sys.argv[1:]))\n"
                    )
                    outer = subprocess.Popen(
                        [sys.executable, "-c", module, inner, self.BEAT, str(beat), str(detached)],
                        cwd=_support.ROOT, stderr=subprocess.PIPE,
                    )
                    until = time.monotonic() + 20
                    while time.monotonic() < until and not (beat.exists() and detached.exists()):
                        time.sleep(0.05)
                    outer.send_signal(number)
                    said = outer.communicate(timeout=20)[1].decode()
                    self.assertEqual(outer.returncode, 128 + number, said)
                    self.assertIn("cancelled", said)
                    self.silent(beat)
                    self.silent(detached)
                    self.assertIsNone(other.poll(), "a process the module did not start was stopped")

    @unittest.skipIf(os.name == "nt", "a signal from outside is a POSIX matter")
    def test_a_second_signal_does_not_save_the_tree(self) -> None:
        """The first signal asks the tree to end and then kills it; one that comes meanwhile changes nothing."""
        import signal

        stubborn = ("import os, signal, sys, time\n"
                    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                    "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
                    "time.sleep(40)\n")
        module = ("import signal, sys\nfrom gvidanto import cli, proc\n"
                  "signal.signal(signal.SIGINT, signal.default_int_handler)\n"  # a background job ignores it
                  "cli._main = lambda argv: proc.run([sys.executable, '-c', *argv], timeout=60).returncode\n"
                  "sys.exit(cli.main(sys.argv[1:]))\n")
        with tempfile.TemporaryDirectory(prefix="gvidanto twice ") as name:
            for first, second in ((signal.SIGTERM, signal.SIGTERM), (signal.SIGTERM, signal.SIGINT),
                                  (signal.SIGINT, signal.SIGINT)):
                with self.subTest(first=first.name, second=second.name):
                    place = Path(name) / f"{first}-{second}"
                    outer = subprocess.Popen([sys.executable, "-c", module, stubborn, str(place)],
                                             cwd=_support.ROOT, stderr=subprocess.PIPE)
                    until = time.monotonic() + 20
                    while time.monotonic() < until and not (place.exists() and place.read_text()):
                        time.sleep(0.02)
                    outer.send_signal(first)
                    for _ in range(3):
                        time.sleep(0.2)
                        outer.send_signal(second)
                    outer.communicate(timeout=20)
                    self.assertEqual(outer.returncode, 128 + first)
                    with self.assertRaises(OSError):
                        os.kill(int(place.read_text()), 0)

    @unittest.skipIf(os.name == "nt", "a signal from outside is a POSIX matter")
    def test_a_signal_while_a_program_is_started_or_stopped_waits_until_it_is_known_or_gone(self) -> None:
        import signal

        # A test run in the background was started with Ctrl+C ignored, and the module keeps that choice.
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        started: list[Any] = []
        real, stop = subprocess.Popen, proc._kill_tree

        def start(*args: Any, **options: Any) -> Any:
            started.append(real(*args, **options))
            os.kill(os.getpid(), signal.SIGTERM)  # after the program runs, before anybody here knows it
            return started[-1]

        with proc.cancellable(), unittest.mock.patch.object(proc.subprocess, "Popen", start):
            with self.assertRaises(proc.Cancelled):
                proc.run([sys.executable, "-c", "import time; time.sleep(40)"], timeout=60)
        self.assertIsNotNone(started[0].poll())

        def killing(family: Any, **options: Any) -> None:
            started.append(family.child)
            os.kill(os.getpid(), signal.SIGINT)
            stop(family, **options)

        with unittest.mock.patch.object(proc, "_kill_tree", killing), self.assertRaises(KeyboardInterrupt):
            proc.run([sys.executable, "-c", "import time; time.sleep(40)"], timeout=0.5)  # without cancellable
        self.assertIsNotNone(started[1].poll())

    @unittest.skipIf(os.name == "nt", "Windows finds no process whose parent ended")
    def test_a_detached_process_seen_below_the_command_is_stopped(self) -> None:
        """It left the group and the session; it was seen while the command ran, so it is proven to be its own."""
        with tempfile.TemporaryDirectory(prefix="gvidanto detached ") as name:
            beat = Path(name) / "beat"
            code = ("import subprocess, sys, time\n"
                    "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]], start_new_session=True)\n"
                    "time.sleep(1.5)\n")
            done = proc.run([sys.executable, "-c", code, self.BEAT, str(beat)], timeout=30.0)
            self.assertEqual((done.returncode, done.output_open), (0, True))
            self.silent(beat)

    #: A service of somebody else: it takes whatever file handles it is given over a socket, and keeps them.
    SERVICE = (
        "import os, socket, sys\n"
        "s = socket.socket(socket.AF_UNIX); s.bind(sys.argv[1]); s.listen(); kept = []\n"
        "while True:\n"
        "    c, _ = s.accept(); kept.append(socket.recv_fds(c, 9, 3)); c.close()\n"
    )
    #: A command that hands its output to that service and ends, or works on.
    GIVES = (
        "import socket, sys, time\n"
        "c = socket.socket(socket.AF_UNIX)\n"
        "for _ in range(200):\n"
        "    try: c.connect(sys.argv[1]); break\n"
        "    except OSError: time.sleep(0.05)\n"
        "socket.send_fds(c, [b'x'], [1, 2]); print('given', flush=True); time.sleep(float(sys.argv[2]))\n"
    )

    @unittest.skipIf(os.name == "nt", "file handles are given away over a socket on POSIX systems")
    def test_a_service_of_somebody_else_that_was_given_the_output_goes_on(self) -> None:
        """Holding the pipe proves nothing: a terminal server of the user was stopped for it."""
        for later in (False, True):
            for seconds, limit in ((0.5, 30.0), (30.0, 1.5)):
                with self.subTest(started_later=later, runs_out_of_time=limit < seconds), \
                        tempfile.TemporaryDirectory(prefix="gv") as name:
                    place = os.path.join(name, "s")
                    command = [sys.executable, "-c", self.SERVICE, place]
                    kept: list[Any] = []

                    def start(kept: list[Any] = kept, command: list[str] = command) -> None:
                        kept.append(subprocess.Popen(command, start_new_session=True))

                    timer = threading.Timer(0.3 if later else 0.0, start)
                    timer.start()
                    if not later:
                        timer.join()
                    try:
                        if limit < seconds:
                            with self.assertRaises(errors.ToolTimeout):
                                proc.run([sys.executable, "-c", self.GIVES, place, str(seconds)], timeout=limit)
                        else:
                            done = proc.run([sys.executable, "-c", self.GIVES, place, str(seconds)], timeout=limit)
                            self.assertEqual((done.returncode, done.stdout, done.output_open), (0, "given\n", True))
                        self.assertIsNone(kept[0].poll(), "a process the command did not start was stopped")
                    finally:
                        timer.join()
                        kept[0].kill()
                        kept[0].wait()

    @unittest.skipIf(os.name == "nt", "a signal from outside is a POSIX matter")
    def test_a_number_that_was_given_away_again_gets_no_signal(self) -> None:
        import signal

        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        seen = proc._listed(other.pid)[other.pid]
        earlier = proc._Seen(seen.parent, seen.group, seen.session, "an earlier start")
        proc._signal_one(other.pid, earlier, signal.SIGKILL)
        time.sleep(0.2)
        self.assertIsNone(other.poll())
        proc._signal_one(other.pid, seen, signal.SIGKILL)
        self.assertIsNotNone(other.wait(10))

    @unittest.skipUnless(hasattr(os, "pidfd_open"), "handles of processes exist on Linux only")
    def test_without_handles_of_processes_the_start_time_is_compared_alone(self) -> None:
        import signal

        def spawn() -> Any:
            other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            self.addCleanup(other.wait)
            self.addCleanup(other.kill)
            return other, proc._listed(other.pid)[other.pid]

        other, seen = spawn()
        with unittest.mock.patch.object(proc.os, "pidfd_open", side_effect=PermissionError(1, "not offered")):
            proc._signal_one(other.pid, proc._Seen(seen.parent, seen.group, seen.session, "earlier"), signal.SIGKILL)
            time.sleep(0.2)
            self.assertIsNone(other.poll())
            proc._signal_one(other.pid, seen, signal.SIGKILL)
        self.assertIsNotNone(other.wait(10))
        with unittest.mock.patch.object(proc.os, "pidfd_open", side_effect=ProcessLookupError(3, "gone")), \
                unittest.mock.patch.object(proc.os, "kill") as kill:
            proc._signal_one(other.pid, seen, signal.SIGKILL)
        kill.assert_not_called()

    @unittest.skipIf(os.name == "nt", "a signal from outside is a POSIX matter")
    def test_a_signal_held_while_a_start_failed_is_not_lost(self) -> None:
        import signal

        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))

        def missing(*_: Any, **__: Any) -> Any:
            os.kill(os.getpid(), signal.SIGINT)
            raise FileNotFoundError("gone")

        for inside in (True, False):
            with self.subTest(cancellable=inside), self.assertRaises(KeyboardInterrupt) as caught, \
                    unittest.mock.patch.object(proc.subprocess, "Popen", missing):
                if inside:
                    with proc.cancellable():
                        proc.run([sys.executable, "-c", "pass"])
                else:
                    proc.run([sys.executable, "-c", "pass"])
            self.assertIsInstance(caught.exception.__cause__, errors.ToolMissing)

    def test_no_signal_goes_to_the_number_of_a_child_whose_exit_code_was_taken(self) -> None:
        """The number may belong to somebody else by then."""
        child = subprocess.Popen([sys.executable, "-c", "pass"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        child.communicate()
        with unittest.mock.patch.object(proc.os, "killpg", create=True) as group:
            family = proc._Family(child)
            family.signal(9)
        group.assert_not_called()

    @unittest.skipIf(os.name == "nt", "a signal from outside is a POSIX matter")
    def test_a_signal_the_caller_ignores_stays_ignored(self) -> None:
        import signal

        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.SIG_IGN))
        with proc.cancellable():
            os.kill(os.getpid(), signal.SIGINT)
            self.assertEqual(proc.run([sys.executable, "-c", "print(1)"], timeout=20).returncode, 0)
        self.assertIs(signal.getsignal(signal.SIGINT), signal.SIG_IGN)

    def test_the_handlers_of_the_caller_come_back(self) -> None:
        import signal

        before = signal.getsignal(signal.SIGTERM)
        with proc.cancellable():
            if before is signal.SIG_DFL:
                self.assertIsNot(signal.getsignal(signal.SIGTERM), before)
        self.assertIs(signal.getsignal(signal.SIGTERM), before)

    def test_child_does_not_wait_on_standard_input(self) -> None:
        done = proc.run([sys.executable, "-c", "import sys; print(len(sys.stdin.read()))"], timeout=20.0)
        self.assertEqual(done.stdout.strip(), "0")

    def test_missing_working_directory_is_reported_as_such(self) -> None:
        with self.assertRaises(errors.ToolMissing) as caught:
            proc.run([sys.executable, "-c", "pass"], cwd=os.path.join(tempfile.gettempdir(), "gvidanto no such dir"))
        self.assertIn("working directory", caught.exception.message)


if __name__ == "__main__":
    unittest.main()
