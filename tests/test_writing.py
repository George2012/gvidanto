"""The one writer of the module (D-185): a file is whole or it is the old one, and nothing half-made stays."""

from __future__ import annotations

import ast
import errno
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from _support import ROOT

from gvidanto import history, locks, textutil, writing
from gvidanto.branchstore import _TEMPORARY

OLD, NEW = b"old\n" * 50, b"new content\n" * 400


class WriterCase(unittest.TestCase):
    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory(prefix="gvidanto writing ü ")
        self.addCleanup(holder.cleanup)
        self.top = Path(holder.name)
        self.target = self.top / "kept.json"

    def names(self) -> list[str]:
        return sorted(item.name for item in self.top.iterdir())

    @staticmethod
    def short(most: int, room: int | None = None, ends: Any = OSError(errno.ENOSPC, "No space left on device")) -> Any:
        """An ``os.write`` that takes at most ``most`` bytes, and ``room`` bytes in all."""
        real, taken = os.write, [0]

        def write(handle: int, data: Any) -> int:
            part = bytes(data)[:most]
            if room is not None:
                part = part[:room - taken[0]]
                if not part:
                    if isinstance(ends, int):
                        return ends
                    raise ends
            taken[0] += len(part)
            return real(handle, part)

        return mock.patch.object(os, "write", write)


class ReplaceTest(WriterCase):
    def test_short_writes_give_the_whole_file(self) -> None:
        with self.short(7):
            writing.replace(self.target, NEW)
            self.assertTrue(writing.create(self.top / "lock", NEW))
            writing.fill(self.top / "filled", NEW)
        for name in ("kept.json", "lock", "filled"):
            self.assertEqual((self.top / name).read_bytes(), NEW, name)
        self.assertEqual(self.names(), ["filled", "kept.json", "lock"])

    def test_whatever_fails_leaves_the_old_file_and_nothing_beside_it(self) -> None:
        self.target.write_bytes(OLD)
        full = OSError(errno.ENOSPC, "No space left on device")
        faults = {
            "part of it": self.short(100, 1000), "nothing at all": self.short(100, 0),
            "takes no byte and says nothing": self.short(100, 1000, ends=0),
            "fsync": mock.patch.object(os, "fsync", side_effect=full),
            "rename": mock.patch.object(textutil.os, "replace", side_effect=full),
            "cancelled": mock.patch.object(os, "fsync", side_effect=KeyboardInterrupt),
        }
        for name, fault in faults.items():
            with self.subTest(fault=name), fault, self.assertRaises((OSError, KeyboardInterrupt)):
                writing.replace(self.target, NEW)
            self.assertEqual((self.names(), self.target.read_bytes()), (["kept.json"], OLD), name)

    def test_a_file_that_is_shorter_than_what_was_written_is_not_used(self) -> None:
        """A file system that takes every byte and keeps fewer."""
        self.target.write_bytes(OLD)
        real = os.fsync

        def loses(handle: int) -> None:
            real(handle)
            os.ftruncate(handle, 5)

        with mock.patch.object(os, "fsync", loses), self.assertRaises(OSError) as caught:
            writing.replace(self.target, NEW)
        self.assertEqual(caught.exception.errno, errno.EIO)
        self.assertEqual((self.names(), self.target.read_bytes()), (["kept.json"], OLD))

    def test_half_of_a_lock_is_not_left_under_its_name(self) -> None:
        with self.short(20, 20), self.assertRaises(OSError):
            writing.create(self.target, NEW)
        self.assertEqual(self.names(), [])
        self.target.write_bytes(OLD)
        self.assertFalse(writing.create(self.target, NEW))
        self.assertEqual(self.target.read_bytes(), OLD)

    def test_a_removal_that_is_refused_for_a_moment_is_tried_again(self) -> None:
        self.target.write_bytes(OLD)
        real, refusals = writing._unlink, [PermissionError(13, "in use")] * 2

        def held(path: Path) -> None:
            if refusals:
                raise refusals.pop()
            real(path)

        with self.short(20, 20), mock.patch.object(writing, "_unlink", held), self.assertRaises(OSError) as caught:
            writing.replace(self.target, NEW)
        self.assertEqual(caught.exception.errno, errno.ENOSPC)  # the first failure is the one reported
        self.assertEqual((self.names(), self.target.read_bytes()), (["kept.json"], OLD))

    @unittest.skipIf(os.name == "nt", "file modes are of POSIX")
    def test_a_private_file_is_private_from_the_beginning(self) -> None:
        seen: list[int] = []
        real = textutil.replace_file
        writing.replace(self.target, NEW, mode=0o600, move=lambda a, b: (seen.append(a.stat().st_mode & 0o777), real(a, b))[1])
        self.assertEqual((seen, self.target.stat().st_mode & 0o777), ([0o600], 0o600))


class AppendTest(WriterCase):
    def test_a_line_that_was_cut_off_neither_glues_nor_goes(self) -> None:
        writing.append(self.target, b'{"a": 1}\n', undo=False)
        with self.short(4, 4), self.assertRaises(OSError):
            writing.append(self.target, b'{"b": 2}\n', undo=False)
        with self.short(3):
            writing.append(self.target, b'{"c": 3}\n', undo=False)
        self.assertEqual(self.target.read_bytes(), b'{"a": 1}\n{"b"\n{"c": 3}\n')

    def test_with_undo_the_file_is_what_it_was(self) -> None:
        self.target.write_bytes(b"one\ntorn")
        with self.short(4, 6), self.assertRaises(OSError):
            writing.append(self.target, b"\ntwo\nthree\n", undo=True)
        self.assertEqual(self.target.read_bytes(), b"one\ntorn")


class LeftoverTest(WriterCase):
    """What a killed process left goes with the next write of that file, and only when all of it is proven."""

    def killed(self, *, age: float = 3600.0) -> Path:
        """A real process that is killed between the temporary file and the rename."""
        code = (
            "import os, sys; sys.path.insert(0, sys.argv[1])\n"
            "from pathlib import Path\n"
            "from gvidanto import writing\n"
            "writing.replace(Path(sys.argv[2]), b'half', move=lambda a, b: os._exit(9))\n"
        )
        done = subprocess.run([sys.executable, "-c", code, str(ROOT), str(self.target)], timeout=60)
        self.assertEqual(done.returncode, 9)
        [path] = [item for item in self.top.iterdir() if item.name.endswith(".tmp") and item.stat().st_mtime > time.time() - 600]
        self.age(path, age)
        return path

    @staticmethod
    def age(path: Path, seconds: float) -> None:
        os.utime(path, (time.time() - seconds, time.time() - seconds))

    def test_the_next_write_of_the_file_removes_it(self) -> None:
        self.target.write_bytes(OLD)
        path = self.killed()
        if locks.stamp()["started"] is None:
            self.skipTest("this system does not say when a process started")
        self.assertEqual(self.target.read_bytes(), OLD)
        self.assertEqual(list(writing.left(self.top)), [path])
        writing.replace(self.top / "another.json", NEW)
        self.assertTrue(path.exists())
        writing.replace(self.target, NEW)
        self.assertEqual(self.names(), ["another.json", "kept.json"])

    def test_what_is_not_proven_stays(self) -> None:
        dead = self.killed(age=3600.0)
        name = dead.name
        match = writing._OURS.match(name)
        assert match is not None
        dead.unlink()
        own = writing._name(self.target).name
        stay = {
            "of a running process": own,
            "of another machine or before a restart": name.replace(match["machine"], "0" * 8 if match["machine"] != "0" * 8 else "1" * 8),
            "of an earlier version": f"kept.json.{match['pid']}.tmp",
            "of somebody else": "kept.json.tmp",
        }
        for path in stay.values():
            (self.top / path).write_bytes(b"x")
            self.age(self.top / path, 10 * 24 * 3600.0)
        young = self.killed(age=5.0)
        writing.replace(self.target, NEW)
        for why, path in {**stay, "too young": young.name}.items():
            self.assertTrue((self.top / path).exists(), why)
        (self.top / own).unlink()
        folder = self.top / name
        folder.mkdir()
        self.age(folder, 3600.0)
        writing.replace(self.target, NEW)
        self.assertTrue(folder.is_dir())

    def test_the_readers_of_the_store_pass_the_new_names_over(self) -> None:
        name = writing._name(self.target).name
        self.assertRegex(name, _TEMPORARY)
        self.assertEqual(history._UNFINISHED.sub("", name), "kept.json")
        self.assertEqual(history._UNFINISHED.sub("", "kept.json.123.tmp"), "kept.json")


class SourceTest(unittest.TestCase):
    """No write goes past the writer."""

    #: Module and function, with the reason why it is no write of a file of the user or of a run.
    ALLOWED = {
        ("writing", "write_all"): "the loop itself",
        ("writing", "_into"): "opens the file the loop writes",
        ("writing", "append"): "opens the file the loop writes",
        ("cli", "_main"): "the null device in place of a full standard output",
        ("proc", "_guard"): "the record of refused network programs in tests; proc cannot import the writer",
        ("textutil", "replace_file"): "the rename of a file that is whole",
        ("engine", "_put_in_place"): "the rename of a directory that is whole",
    }

    def test_every_write_is_in_the_writer(self) -> None:
        found = set()
        for path in sorted((ROOT / "gvidanto").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for function in ast.walk(tree):
                if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for call in ast.walk(function):
                        if isinstance(call, ast.Call) and self.writes(call):
                            found.add((path.stem, function.name))
        self.assertEqual(found, set(self.ALLOWED))

    @staticmethod
    def writes(call: ast.Call) -> bool:
        text = ast.unparse(call.func)
        rest = " ".join(ast.unparse(item) for item in [*call.args, *(key.value for key in call.keywords)])
        if text in ("os.write", "os.replace", "os.pwrite", "os.writev", "os.fdopen", "tempfile.mkstemp",
                    "tempfile.NamedTemporaryFile", "shutil.copyfile", "shutil.copy", "shutil.copy2"):
            return True
        if text == "os.open":
            return re.search(r"O_WRONLY|O_RDWR|O_CREAT|O_APPEND", rest) is not None
        if text.endswith((".write_text", ".write_bytes")):
            return True
        return (text == "open" or text.endswith(".open")) and re.search(r"'[rb]*[wax+][bt+]*'", rest) is not None


if __name__ == "__main__":
    unittest.main()
