"""A phase work tree whose creation was interrupted, and other leftovers of an interrupted command (F17)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from _support import ROOT, real_git

from gvidanto import locks, partial, quarantine, workspace
from gvidanto.errors import GitError, ProjectError

PROJECT_ID, PHASE_ID = "demo-1", "P1"
BRANCH = "gvidanto/demo-1/p1"
DEAD = {"pid": 1, "started": "ticks:0", "host": locks.host(), "boot": locks.boot()}


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def rev(repo: Path, name: str) -> str:
    return real_git(repo, "rev-parse", "--verify", name).strip()


def content(top: Path) -> dict[str, bytes]:
    return {path.relative_to(top).as_posix(): path.read_bytes() for path in sorted(top.rglob("*"))
            if path.is_file() and path.name != ".git"}


@unittest.skipUnless(locks.holder(locks.stamp()) == locks.LIVE, "this system does not say when a process started")
class PartialCase(unittest.TestCase):
    """A project with a space and non-ASCII letters in its name, and a bare remote."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="gvidanto partial ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        origin, self.project = self.base / "origin.git", self.base / "reports проект with space"
        origin.mkdir()
        self.project.mkdir()
        real_git(origin, "init", "--quiet", "--bare", "--initial-branch=main")
        real_git(self.project, "init", "--quiet", "--initial-branch=main")
        for name, text in (("README.md", "one\n"), ("src/app.py", "VALUE = 1\n"), ("src/old.py", "OLD = True\n")):
            write(self.project / name, text)
        real_git(self.project, "add", "-A")
        real_git(self.project, "commit", "--quiet", "-m", "first")
        real_git(self.project, "remote", "add", "origin", str(origin))
        real_git(self.project, "push", "--quiet", "origin", "main")
        self.first = rev(self.project, "HEAD")
        self.tree = self.project / ".gvidanto" / "work" / PROJECT_ID / PHASE_ID
        self.note = self.tree.with_name(f".making-{PHASE_ID}.json")
        self.root = self.project / ".gvidanto"

    def prepare(self) -> workspace.PhaseWork:
        return workspace.prepare_phase(self.project, project_id=PROJECT_ID, phase_id=PHASE_ID, target="main")

    def begun(self, **fields: Any) -> None:
        """The note of a process that made the work tree and is gone."""
        self.note.write_text(json.dumps({**DEAD, "branch": BRANCH, "sha": self.first, **fields}), encoding="utf-8")

    def admin(self) -> Path:
        return Path(real_git(self.tree, "rev-parse", "--absolute-git-dir").strip())

    def stopped(self) -> Path:
        """The work tree as a checkout leaves it that ended after one file and before the index."""
        self.prepare()
        admin = self.admin()
        (admin / "index").unlink()
        (admin / "index.lock").write_bytes(b"")
        (admin / "locked").write_text("initializing", encoding="utf-8")
        (self.tree / "src" / "old.py").unlink()
        write(self.tree / "src" / "app.py", "VAL")  # cut off in the middle of a write
        self.begun()
        return admin

    def assert_made(self) -> None:
        self.assertEqual(content(self.tree), {"README.md": b"one\n", "src/app.py": b"VALUE = 1\n",
                                              "src/old.py": b"OLD = True\n"})
        self.assertEqual(real_git(self.tree, "status", "--porcelain"), "")
        self.assertEqual((rev(self.tree, "HEAD"), rev(self.project, "refs/heads/" + BRANCH)), (self.first,) * 2)
        self.assertFalse(self.note.exists())
        self.assertEqual(real_git(self.project, "worktree", "list", "--porcelain").count("worktree "), 2)

    def assert_left_alone(self, *expected: str) -> None:
        before, admin = content(self.tree), sorted(os.listdir(self.admin())) if self.tree.is_dir() else None
        for _ in range(2):
            with self.assertRaises(ProjectError) as caught:
                self.prepare()
            for part in expected:
                self.assertIn(part, caught.exception.message)
        self.assertEqual(content(self.tree), before)
        self.assertEqual(sorted(os.listdir(self.admin())), admin)
        self.assertFalse((self.root / quarantine.QUARANTINE).exists(), "something was moved aside")


class RebuildTest(PartialCase):
    def test_a_complete_creation_leaves_no_note(self) -> None:
        self.prepare()
        self.assert_made()
        self.assertFalse(self.prepare().created)

    def test_a_partial_copy_is_moved_aside_and_made_anew(self) -> None:
        self.stopped()
        self.assertTrue(self.prepare().created)
        self.assert_made()
        lines = (self.root / quarantine.LOG_NAME).read_text(encoding="utf-8").splitlines()
        entry = json.loads(lines[0])
        self.assertEqual((len(lines), entry["code"], entry["moved"]),
                         (1, "partial_worktree", f"work/{PROJECT_ID}/{PHASE_ID}"))
        self.assertEqual(content(self.root / entry["to"]), {"README.md": b"one\n", "src/app.py": b"VAL"})

    def test_every_place_where_it_can_stop(self) -> None:
        def only_the_lock(admin: Path) -> None:
            for name in ("README.md", "src/app.py"):
                (self.tree / name).unlink()

        def no_index_lock(admin: Path) -> None:
            (admin / "index.lock").unlink()

        def an_index_that_names_everything(admin: Path) -> None:
            (admin / "index.lock").unlink()
            real_git(self.tree, "read-tree", "HEAD")

        def no_directory(admin: Path) -> None:
            workspace.remove_tree(self.tree)

        def not_registered(admin: Path) -> None:
            workspace.remove_tree(admin)

        for change in (only_the_lock, no_index_lock, an_index_that_names_everything, no_directory, not_registered):
            with self.subTest(change.__name__):
                change(self.stopped())
                self.assertTrue(self.prepare().created)
                self.assert_made()

    def test_a_copy_with_the_line_ends_of_the_checkout_is_a_copy(self) -> None:
        self.stopped()
        (self.tree / "README.md").write_bytes(b"one\r\n")
        (self.tree / "src" / "app.py").write_bytes(b"VALUE = 1\r")
        self.assertTrue(self.prepare().created)
        self.assert_made()

    def test_an_error_of_git_is_made_good_by_the_next_call_of_the_same_process(self) -> None:
        run = workspace.GitWrite.run

        def full(writer: Any, args: Any, **options: Any) -> Any:
            if args[:2] == ["worktree", "add"]:
                run(writer, args, **options)
                (self.tree / "README.md").unlink()
                raise GitError("No space left on device")
            return run(writer, args, **options)

        with mock.patch.object(workspace.GitWrite, "run", full), self.assertRaises(GitError):
            self.prepare()
        self.assertTrue(self.note.exists())
        self.assertTrue(self.prepare().created)
        self.assert_made()

    @unittest.skipIf(os.name == "nt", "the process group is ended with a POSIX signal")
    def test_a_checkout_that_is_really_killed(self) -> None:
        """Git waits in a content filter in the middle of the checkout; then every process is killed."""
        flag, script = self.base / "slow", self.base / "filter.sh"
        write(script, f'#!/bin/sh\nif [ -e "{flag}" ]; then touch "{flag}.seen"; sleep 60; fi\ncat\n')
        script.chmod(0o755)
        write(self.project / ".gitattributes", "src/app.py filter=slow\n")
        real_git(self.project, "add", ".gitattributes")
        real_git(self.project, "commit", "--quiet", "-m", "filter")
        real_git(self.project, "push", "--quiet", "origin", "main")
        real_git(self.project, "config", "--local", "filter.slow.smudge", f'"{script}"')
        flag.write_text("", encoding="utf-8")
        code = (
            "import sys; sys.path.insert(0, sys.argv[1])\nfrom gvidanto import workspace\n"
            f"workspace.prepare_phase(sys.argv[2], project_id={PROJECT_ID!r}, phase_id={PHASE_ID!r}, target='main')\n"
        )
        child = subprocess.Popen([sys.executable, "-c", code, str(ROOT), str(self.project)], start_new_session=True)
        try:
            deadline = time.monotonic() + 30
            while not Path(f"{flag}.seen").exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            # While it runs, a second manager is told so and touches nothing.
            with self.assertRaises(ProjectError) as caught:
                self.prepare()
            self.assertIn("which is running", caught.exception.message)
            self.kill_all(child)
        finally:
            child.wait()
        flag.unlink()
        self.assertTrue(partial.signs(workspace.Git(str(self.project)), workspace.tree_reader(self.tree),
                                      str(self.project), self.tree))
        self.assertTrue(self.prepare().created)
        self.assertEqual(content(self.tree)["src/app.py"], b"VALUE = 1\n")
        self.assertEqual(real_git(self.tree, "status", "--porcelain"), "")

    @unittest.skipUnless(sys.platform.startswith("linux"), "needs /proc")
    def test_git_that_goes_on_after_the_module_was_killed_is_left_alone(self) -> None:
        write(self.project / ".gitattributes", "*.py filter=slow\n")
        real_git(self.project, "add", ".gitattributes")
        real_git(self.project, "commit", "--quiet", "-m", "filter")
        real_git(self.project, "push", "--quiet", "origin", "main")
        real_git(self.project, "config", "--local", "filter.slow.smudge", "sleep 1; cat")
        code = (
            "import sys; sys.path.insert(0, sys.argv[1])\nfrom gvidanto import workspace\n"
            f"workspace.prepare_phase(sys.argv[2], project_id={PROJECT_ID!r}, phase_id={PHASE_ID!r}, target='main')\n"
        )
        child = subprocess.Popen([sys.executable, "-c", code, str(ROOT), str(self.project)])
        deadline = time.monotonic() + 30
        while not (self.tree / "README.md").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        child.kill()  # only the module: its Git goes on
        child.wait()
        with self.assertRaises(ProjectError) as caught:
            self.prepare()
        self.assertIn("a process still works in it", caught.exception.message)
        self.assertIn(f"Close every shell and program that is open in {self.tree}", caught.exception.message)
        self.assertFalse((self.root / quarantine.QUARANTINE).exists())
        while partial._workers(self.tree) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(self.prepare().created)  # Git finished it: the tree is whole and used as it is
        self.assertEqual(real_git(self.tree, "status", "--porcelain"), "")
        self.assertFalse(self.note.exists())

    @staticmethod
    def kill_all(child: subprocess.Popen[bytes]) -> None:
        # Git runs in a session of its own, so the processes are found by their parents.
        found, todo = [], [child.pid]
        while todo:
            pid = todo.pop()
            found.append(pid)
            for item in Path("/proc").glob("[0-9]*/stat"):
                try:
                    fields = item.read_text().rpartition(")")[2].split()
                except OSError:
                    continue
                if int(fields[1]) == pid:
                    todo.append(int(item.parent.name))
        for pid in found:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


class LeftAloneTest(PartialCase):
    def test_where_processes_cannot_be_seen_a_recent_change_stops_it(self) -> None:
        with mock.patch.object(partial, "_workers", return_value=None):
            admin = self.stopped()
            self.assert_left_alone("changed there within the last 600 s")
            for age, made in ((partial.QUIET_LOCKED_SECONDS - 60, False), (partial.QUIET_LOCKED_SECONDS + 60, True)):
                then = time.time() - age
                for top in (self.tree, admin):
                    for path in [top, *top.rglob("*")]:
                        os.utime(path, (then, then))
                if made:
                    self.assertTrue(self.prepare().created)
                else:
                    self.assert_left_alone("600 s")

    def test_a_tree_without_its_git_file_is_not_whole(self) -> None:
        """Git would answer for the repository around it, whose files are all there."""
        self.prepare()
        self.begun()
        (self.tree / ".git").unlink()
        (self.tree / "src" / "app.py").unlink()
        self.assertTrue(self.prepare().created)
        self.assert_made()
        (self.tree / ".git").unlink()
        with self.assertRaises(ProjectError) as caught:
            self.prepare()
        self.assertIn(".git file is missing", caught.exception.message)

    def test_a_tree_that_cannot_be_moved_is_named_and_logged_once(self) -> None:
        self.stopped()
        before = content(self.tree)
        with mock.patch.object(quarantine, "replace_file", side_effect=PermissionError(13, "in use")):
            for _ in range(3):
                with self.assertRaises(ProjectError) as caught:
                    self.prepare()
                self.assertIn("could not be moved aside (in use)", caught.exception.message)
                self.assertIn("Nothing was changed", caught.exception.message)
        self.assertEqual(content(self.tree), before)
        lines = (self.root / quarantine.LOG_NAME).read_text(encoding="utf-8").splitlines()
        self.assertEqual([(json.loads(line)["done"], json.loads(line)["not_moved"]) for line in lines],
                         [(False, f"work/{PROJECT_ID}/{PHASE_ID}")])
        self.assertEqual(list((self.root / quarantine.QUARANTINE).iterdir()), [])
        self.assertTrue(self.prepare().created)

    def test_an_edited_a_new_and_a_foreign_file_stop_it(self) -> None:
        for name, data in (("src/app.py", b"VALUE = 2\n"), ("notes.txt", b"mine\n"), ("src/new/deep.txt", b""),
                           ("README.md", b"one\nmore\n")):
            with self.subTest(name=name):
                self.stopped()
                (self.tree / name).parent.mkdir(exist_ok=True)
                (self.tree / name).write_bytes(data)
                self.assert_left_alone("files that are not of its commit", name, "Nothing was changed")
                self.assertTrue(self.note.exists())
                workspace.remove_tree(self.tree)
                self.assertTrue(self.prepare().created)

    def test_a_branch_that_moved_stops_it(self) -> None:
        self.stopped()
        self.begun(sha="a" * 40)
        self.assert_left_alone("its branch moved")

    def test_a_running_or_unknown_maker_stops_it(self) -> None:
        for fields, text in ((locks.stamp(), "which is running"), ({"started": None}, "cannot be identified"),
                             ({"host": "0" * 16}, "another machine")):
            with self.subTest(text=text):
                self.stopped()
                self.begun(**fields)
                self.assert_left_alone(text)
                self.begun()
                self.prepare()
                workspace.remove_tree(self.root / quarantine.QUARANTINE)

    def test_a_whole_tree_with_a_note_is_used_and_keeps_what_changed_in_it(self) -> None:
        self.prepare()
        self.begun()
        write(self.tree / "src" / "app.py", "VALUE = 9\n")
        write(self.tree / "new.txt", "mine\n")
        self.assertFalse(self.prepare().created)
        self.assertFalse(self.note.exists())
        self.assertEqual(content(self.tree)["src/app.py"], b"VALUE = 9\n")
        self.assertTrue((self.tree / "new.txt").is_file())

    def test_a_partial_tree_without_a_note_is_named_and_never_replaced(self) -> None:
        self.stopped()
        self.note.unlink()
        self.assert_left_alone("is incomplete", "index.lock", "nothing shows that Gvidanto left it so")

    def test_a_link_in_place_of_the_tree_is_not_followed(self) -> None:
        self.stopped()
        workspace.remove_tree(self.tree)
        outside = self.base / "outside"
        outside.mkdir()
        try:
            os.symlink(outside, self.tree, target_is_directory=True)
        except OSError:
            self.skipTest("symbolic links need a privilege here")
        with self.assertRaises(ProjectError):
            self.prepare()
        self.assertTrue(self.tree.is_symlink())


class RestoreTest(PartialCase):
    def restore(self) -> workspace.PhaseWork:
        return workspace.restore_phase(self.project, project_id=PROJECT_ID, phase_id=PHASE_ID, sha=self.first)

    def test_an_interrupted_restore_goes_on(self) -> None:
        self.stopped()
        self.assertTrue(self.restore().created)
        self.assert_made()

    def test_a_restore_that_stopped_before_the_branch_or_the_tree_goes_on(self) -> None:
        self.tree.parent.mkdir(parents=True)
        self.begun()
        self.assertTrue(self.restore().created)
        self.assert_made()

    def test_a_branch_without_a_note_is_still_not_restored_over(self) -> None:
        self.prepare()
        with self.assertRaises(ProjectError) as caught:
            self.restore()
        self.assertIn("nothing is restored over it", caught.exception.message)


class LeftoverTest(PartialCase):
    def test_a_directory_is_noted_while_it_is_made(self) -> None:
        run = self.root / "run" / "demo"
        run.mkdir(parents=True)
        path = quarantine.make("snapshot-", run)
        note = self.root / quarantine.MAKING / f"{path.name}.json"
        self.assertTrue(path.is_dir() and note.is_file())
        self.assertEqual(list(quarantine.leftovers(self.root)), [])  # this process runs
        value = json.loads(note.read_text(encoding="utf-8"))
        note.write_text(json.dumps({**value, **DEAD}), encoding="utf-8")
        self.assertEqual([item.path for item in quarantine.leftovers(self.root)], [path])
        quarantine.made(path)
        self.assertFalse(note.exists())
        with self.assertRaises(ValueError):
            quarantine.make("other-", run)

    def test_a_note_that_points_elsewhere_is_ignored(self) -> None:
        folder = self.root / quarantine.MAKING
        folder.mkdir(parents=True)
        (self.root / "work" / "snapshot-1").mkdir(parents=True)
        for relative in ("../../src", "/etc", "work/snapshot-1", "run/x/other", "run/../work/snapshot-1", None, 3,
                         "run\\snapshot-1"):
            (folder / "snapshot-1.json").write_text(json.dumps({**DEAD, "path": relative}), encoding="utf-8")
            with self.subTest(path=relative):
                self.assertEqual(list(quarantine.leftovers(self.root)), [])


if __name__ == "__main__":
    unittest.main()
