"""The change of an installation as a whole: failures, crashes at every step, and what counts as the same file (F19, F20)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from _support import ROOT

from gvidanto import fallback, locks, transaction
from gvidanto.transaction import TransactionError

BEFORE = {
    ".claude/gvidanto/a.py": b"one\n", ".claude/gvidanto/b.png": b"\x89\r\n\0", ".claude/gvidanto/old/c.md": b"gone\n",
    ".claude/skills/mine/SKILL.md": b"the user's own\n",
}
AFTER = {
    ".claude/gvidanto/a.py": b"two\n", ".claude/gvidanto/b.png": b"\x89\r\n\0", ".claude/gvidanto/new/d.md": b"fresh\n",
    ".claude/skills/mine/SKILL.md": b"the user's own\n",
}


class Crash(BaseException):
    """The process ends here: nothing of the program runs any more."""


def snapshot(top: Path) -> dict[str, bytes]:
    return {path.relative_to(top).as_posix(): path.read_bytes() for path in sorted(top.rglob("*")) if path.is_file()}


def folders(top: Path) -> set[str]:
    return {path.relative_to(top).as_posix() for path in top.rglob("*") if path.is_dir()}


class TransactionCase(unittest.TestCase):
    def setUp(self) -> None:
        self.top = Path(tempfile.mkdtemp(prefix="gvidanto-transaction-"))
        self.addCleanup(shutil.rmtree, self.top, True)
        self.count = 0

    def project(self, files: dict[str, bytes] = BEFORE) -> Path:
        self.count += 1
        project = self.top / str(self.count)
        project.mkdir()
        for name, data in files.items():
            (project / name).parent.mkdir(parents=True, exist_ok=True)
            (project / name).write_bytes(data)
        return project

    def change(self, project: Path) -> list[str]:
        names = [name for name in sorted({*BEFORE, *AFTER}) if "/gvidanto/" in name]
        return transaction.run(project, "install-fallback", [(name, BEFORE.get(name), AFTER.get(name)) for name in names],
                               unwanted={".claude/gvidanto/old"}, tidy=fallback._remove_empty)

    def stop_at(self, number: int, error: BaseException, call: Any) -> int:
        """Run ``call`` and raise ``error`` at step ``number``; how many steps were seen."""
        seen = 0

        def point(_name: str) -> None:
            nonlocal seen
            seen += 1
            if seen == number:
                raise error

        with mock.patch.object(transaction, "_point", point):
            call()
        return seen

    def recover(self, project: Path) -> str | None:
        # The process that crashed in these tests is this one, so it is said to be gone.
        with mock.patch.object(locks, "holder", return_value=locks.DEAD):
            return transaction.recover(project, allowed=fallback._own_path, tidy=fallback._remove_empty)

    def assert_whole(self, project: Path) -> str:
        """Every file is the one of before or every file is the one after, and nothing else is there."""
        found = snapshot(project)
        self.assertIn(found, (BEFORE, AFTER))
        self.assertEqual(folders(project), {str(parent) for name in found for parent in list(Path(name).parents)[:-1]})
        return "after" if found == AFTER else "before"


class WholeTest(TransactionCase):
    def test_a_change_is_made_and_leaves_nothing_behind(self) -> None:
        project = self.project()
        self.assertEqual(self.change(project), [".claude/gvidanto/old"])
        self.assertEqual(self.assert_whole(project), "after")

    def test_a_crash_at_every_step_ends_before_or_after_the_change(self) -> None:
        steps = self.stop_at(0, Crash(), lambda: self.change(self.project()))
        self.assertGreater(steps, 15)
        seen = set()
        for number in range(1, steps + 1):
            with self.subTest(step=number):
                project = self.project()
                with self.assertRaises(Crash):
                    self.stop_at(number, Crash(), lambda: self.change(project))
                self.recover(project)
                seen.add(self.assert_whole(project))
                self.assertIsNone(self.recover(project))
                if seen == {"before", "after"}:
                    continue
                self.change(project)  # rolled back: the same command can be given again
                self.assertEqual(self.assert_whole(project), "after")
        self.assertEqual(seen, {"before", "after"})

    def test_a_crash_while_an_earlier_crash_is_cleaned_up_is_finished_as_well(self) -> None:
        steps = self.stop_at(0, Crash(), lambda: self.change(self.project()))
        for first in range(3, steps + 1):
            for second in range(1, 60):
                project = self.project()
                with self.assertRaises(Crash):
                    self.stop_at(first, Crash(), lambda: self.change(project))
                try:
                    self.stop_at(second, Crash(), lambda: self.recover(project))
                    break  # the clean-up has fewer steps than that
                except Crash:
                    pass
                with self.subTest(first=first, second=second):
                    self.recover(project)
                    self.assert_whole(project)

    def test_a_failure_at_every_step_is_rolled_back_at_once(self) -> None:
        steps = self.stop_at(0, Crash(), lambda: self.change(self.project()))
        for number in range(1, steps + 1):
            project = self.project()
            with self.subTest(step=number):
                try:
                    self.stop_at(number, OSError(28, "No space left on device"), lambda: self.change(project))
                except (TransactionError, OSError):
                    pass
                if (project / transaction.DIRECTORY).exists():
                    self.recover(project)  # the failure came while clearing up after the change stood
                self.assert_whole(project)

    def test_a_process_that_is_killed_leaves_what_the_next_one_finishes(self) -> None:
        code = (
            "import os, sys; sys.path[:0] = [sys.argv[1], sys.argv[2]]\n"
            "from pathlib import Path\nimport test_transaction as t\nfrom gvidanto import fallback, transaction\n"
            "seen = 0\n"
            "def point(name):\n    global seen\n    seen += 1\n    if seen == int(sys.argv[4]): os._exit(9)\n"
            "transaction._point = point\n"
            "t.TransactionCase.change(None, Path(sys.argv[3]))\n"
        )
        for step in (4, 14, 17):
            with self.subTest(step=step):
                project = self.project()
                done = subprocess.run([sys.executable, "-c", code, str(ROOT), str(ROOT / "tests"), str(project), str(step)])
                self.assertEqual(done.returncode, 9)
                found = transaction.find(project, fallback._own_path)
                if found.holder != locks.DEAD:
                    self.skipTest("this system does not say when a process started")
                transaction.recover(project, allowed=fallback._own_path, tidy=fallback._remove_empty)
                self.assert_whole(project)


class FullDiskTest(TransactionCase):
    """The system takes a part of a write and then no byte more, whatever is written next (D-185)."""

    def filled(self, room: int, call: Any) -> BaseException | None:
        real, left = os.write, [room]

        def write(handle: int, data: Any) -> int:
            part = bytes(data)[:min(16, left[0])]
            if not part:
                raise OSError(28, "No space left on device")
            left[0] -= len(part)
            return real(handle, part)

        with mock.patch.object(os, "write", write):
            try:
                call()
            except (OSError, TransactionError) as error:
                return error
        return None

    def test_a_disk_that_stays_full_from_any_byte_on_never_mixes_two_versions(self) -> None:
        failed = 0
        for room in range(0, 20000, 97):
            project = self.project()
            error = self.filled(room, lambda: self.change(project))
            if error is None:
                break
            failed += 1
            self.assertIn("free some space", str(error)) if isinstance(error, TransactionError) else None
            # The process ended; the next one has room again. Nothing is to be done when all was rolled back at once.
            with mock.patch.object(locks, "holder", return_value=locks.DEAD):
                self.recover(project)
            self.assertEqual(self.assert_whole(project), "before", f"room {room}: {error}")
        self.assertGreater(failed, 10)

    def test_half_of_a_claim_never_keeps_the_next_command_out(self) -> None:
        project = self.interrupted_project()
        error = self.filled(30, lambda: self.recover(project))
        self.assertIsNotNone(error)
        self.recover(project)
        self.assert_whole(project)

    def interrupted_project(self) -> Path:
        project = self.project()
        with mock.patch.object(transaction, "_undo"), self.assertRaises(Crash):
            self.stop_at(14, Crash(), lambda: self.change(project))
        return project


class RefusalTest(TransactionCase):
    def interrupted(self, step: int = 14) -> Path:
        project = self.project()
        with self.assertRaises(Crash):
            self.stop_at(step, Crash(), lambda: self.change(project))
        return project

    def test_a_change_under_way_is_left_alone(self) -> None:
        project = self.interrupted()
        before = snapshot(project)
        if locks.holder(locks.stamp()) == locks.LIVE:
            with self.assertRaises(TransactionError) as caught:
                transaction.recover(project, allowed=fallback._own_path, tidy=fallback._remove_empty)
            self.assertIn("a running process of this machine", caught.exception.message)
        with self.assertRaises(TransactionError):
            self.change(project)
        self.assertEqual(snapshot(project), before)

    def test_a_file_changed_since_the_crash_is_never_overwritten(self) -> None:
        steps = self.stop_at(0, Crash(), lambda: self.change(self.project()))
        applying = [n for n in range(1, steps + 1) if self.state_at(n) == transaction.APPLYING]
        project = self.interrupted(applying[-1])
        (project / ".claude/gvidanto/a.py").write_bytes(b"mine\n")
        before = snapshot(project)
        with self.assertRaises(TransactionError) as caught:
            self.recover(project)
        self.assertEqual(caught.exception.problems, ["changed since: .claude/gvidanto/a.py"])
        self.assertEqual({k: v for k, v in snapshot(project).items() if "transaction" not in k},
                         {k: v for k, v in before.items() if "transaction" not in k})

    def state_at(self, step: int) -> str | None:
        found = transaction.find(self.interrupted(step), fallback._own_path)
        return found.state if found is not None else None

    def test_a_file_edited_while_the_change_is_applied_is_kept_and_the_rest_rolled_back(self) -> None:
        """The edit comes after the files were compared and copied, before its own turn: a replacement and a removal."""
        for edited, before_step in ((".claude/gvidanto/old/c.md", "replace a.py"), (".claude/gvidanto/a.py", "mkdir new")):
            with self.subTest(edited=edited):
                project = self.project()
                steps: list[str] = []

                def point(name: str) -> None:
                    # "a.py" is moved first of all, so its edit is made right before the journal says "applying".
                    steps.append(name)
                    turn = name == before_step if before_step != "mkdir new" else steps.count("replace journal") == 2
                    if turn and (project / edited).read_bytes() != b"mine\n":
                        (project / edited).write_bytes(b"mine\n")

                with mock.patch.object(transaction, "_point", point), self.assertRaises(TransactionError) as caught:
                    self.change(project)
                self.assertEqual(caught.exception.problems, [f"changed: {edited}"])
                self.assertEqual(snapshot(project), {**BEFORE, edited: b"mine\n"})

    def test_a_change_another_process_began_since_the_look_is_not_taken_over(self) -> None:
        project = self.interrupted()
        real, looked = transaction.find, []

        class Stop(BaseException):
            pass

        def find(top: Path, allowed: Any) -> Any:
            found = real(top, allowed)
            if not looked:
                looked.append(True)
                # Meanwhile another process finishes the old change and is in the middle of one of its own.
                self.recover(project)
                with self.assertRaises(Stop), mock.patch.object(transaction, "_undo"):
                    self.stop_at(applying, Stop(), lambda: self.change(project))
                looked.append(snapshot(project))
            return found

        steps = self.stop_at(0, Crash(), lambda: self.change(self.project()))
        applying = next(n for n in range(1, steps + 1) if self.state_at(n) == transaction.APPLYING) + 1
        with mock.patch.object(transaction, "find", find), self.assertRaises(TransactionError) as caught:
            self.recover(project)
        self.assertIn("another command took over", caught.exception.message)
        self.assertEqual(snapshot(project), looked[1])

    def test_a_claim_made_since_the_look_at_an_unclaimed_directory_stays(self) -> None:
        project = self.project()
        base = project / transaction.DIRECTORY
        base.mkdir()
        os.utime(base, (946684800, 946684800))
        real = transaction._create

        def create(path: Path, data: bytes) -> bool:
            if path.name == transaction._CLAIM and not path.exists():
                path.write_bytes(b"theirs")
            return real(path, data)

        with mock.patch.object(transaction, "_create", create), self.assertRaises(TransactionError):
            transaction.recover(project, allowed=fallback._own_path, tidy=fallback._remove_empty)
        self.assertEqual((base / transaction._CLAIM).read_bytes(), b"theirs")
        self.assertEqual(sorted(os.listdir(base)), [transaction._CLAIM])

    def test_a_look_at_a_change_that_begins_or_ends_at_this_moment(self) -> None:
        base_of = lambda project: project / transaction.DIRECTORY  # noqa: E731
        real = os.listdir
        for ends in (False, True):
            with self.subTest(ends=ends):
                project = self.interrupted()
                base = base_of(project)
                journal = (base / transaction.JOURNAL).read_bytes()
                (base / transaction.JOURNAL).unlink()

                def listed(path: Any) -> list[str]:
                    if Path(path) == base and ends:
                        shutil.rmtree(base)
                    elif Path(path) == base:
                        (base / transaction.JOURNAL).write_bytes(journal)
                    return real(path)

                with mock.patch.object(transaction.os, "listdir", listed):
                    found = transaction.find(project, fallback._own_path)
                self.assertEqual(found.action if found is not None else None, None if ends else "install-fallback")

    def test_what_is_kept_is_on_the_disk_before_the_change_begins(self) -> None:
        events: list[str] = []
        real = os.fsync
        with mock.patch.object(transaction.os, "fsync", lambda handle: (events.append("fsync"), real(handle))[1]), \
                mock.patch.object(transaction, "_point", events.append):
            self.change(self.project())
        for number, name in enumerate(events):
            if name.startswith("write "):
                self.assertEqual(events[number + 1], "fsync", name)

    def test_a_journal_that_names_a_foreign_path_is_refused(self) -> None:
        project = self.interrupted()
        journal = project / transaction.DIRECTORY / transaction.JOURNAL
        value = json.loads(journal.read_text(encoding="utf-8"))
        value["items"][0]["name"] = "../outside.txt"
        journal.write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaises(TransactionError):
            self.recover(project)

    def test_a_directory_with_foreign_files_is_left_alone(self) -> None:
        project = self.project()
        (project / transaction.DIRECTORY).mkdir()
        (project / transaction.DIRECTORY / "notes.txt").write_text("mine\n", encoding="utf-8")
        with self.assertRaises(TransactionError) as caught:
            self.recover(project)
        self.assertEqual(caught.exception.problems, [f"{transaction.DIRECTORY}/notes.txt"])


class SameTest(unittest.TestCase):
    def test_line_ends_and_a_mark_mean_nothing_in_known_text_only(self) -> None:
        for name in ("a.py", "b.MD", "c/LICENSE", "d.json"):
            self.assertTrue(transaction.same(name, b"a\nb\n", b"\xef\xbb\xbfa\r\nb\r\n"), name)
            self.assertFalse(transaction.same(name, b"a\nb\n", b"a\nB\n"), name)
            self.assertFalse(transaction.same(name, b"a\nb\n", b"a\rb\n"), name)
        for name in ("icon.png", "data.bin", "noending"):
            self.assertFalse(transaction.same(name, b"a\nb\n", b"a\r\nb\r\n"), name)
        self.assertFalse(transaction.same("a.py", b"a\0\n", b"a\0\r\n"), "a text name does not make binary content text")

    def test_every_installed_file_is_of_a_known_kind(self) -> None:
        exact = [name for name in fallback.planned_files(ROOT) if not transaction.is_text(name)]
        self.assertEqual(exact, [".claude/gvidanto/.claude-plugin/icon.png"])


if __name__ == "__main__":
    unittest.main()
