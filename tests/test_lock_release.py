"""A lock whose file cannot be removed: over in a moment on Windows, or for good (D-188).

``RefusedTest`` makes the system refuse the removal, which any system can
show. That is a simulation. ``ContentionTest`` runs real processes at one
lock on every system, and ``WindowsTest`` lets another process really hold
the file open: only a run on Windows proves anything about Windows.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Iterator
from unittest import mock

from _engine_support import Scenario, setUpModule  # noqa: F401
from _support import ROOT, FakeClock

from gvidanto import cli, config, locks
from gvidanto import store as stores
from gvidanto.errors import StoreConflict

#: Takes and gives back the lock of a store many times; a file made and removed under it shows whether it was alone.
WRITER = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from gvidanto import store
root, alone, done = Path(sys.argv[2]), Path(sys.argv[2]) / "alone", 0
store.LocalStore.lock_patience = 60.0
for _ in range(int(sys.argv[3])):
    with store.LocalStore.guard(root, lambda: "2030-01-01T00:00:00Z"):
        os.close(os.open(alone, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        time.sleep(0.001)
        for _ in range(200):
            try:
                os.unlink(alone)
                break
            except PermissionError:
                time.sleep(0.01)
        done += 1
print(done, flush=True)
"""
#: Opens the lock again and again, as a virus scanner does.
READER = """
import sys, time
end = time.time() + float(sys.argv[2])
while time.time() < end:
    try:
        with open(sys.argv[1], "rb") as handle:
            handle.read()
            time.sleep(0.002)
    except OSError:
        pass
"""
#: Holds the lock open from the moment it appears, for some seconds.
HOLDER = """
import sys, time
print("ready", flush=True)
end = time.time() + 30
while time.time() < end:
    try:
        handle = open(sys.argv[1], "rb")
        break
    except OSError:
        time.sleep(0.0005)
else:
    sys.exit(1)
time.sleep(float(sys.argv[2]))
handle.close()
"""


@contextlib.contextmanager
def refused(path: Path, times: int) -> Iterator[list[int]]:
    """The removal of ``path`` is refused so many times, as Windows refuses it while the file is open."""
    real, seen = os.unlink, [0]

    def unlink(name: Any, *args: Any, **options: Any) -> None:
        if str(name) == str(path) and seen[0] < times:
            seen[0] += 1
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        real(name, *args, **options)

    with mock.patch.object(os, "unlink", unlink):
        yield seen


class Quick(unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        for patch in (mock.patch.object(locks, "RELEASE_TRIES", (0.0, 0.001, 0.001)), mock.patch.dict(locks._kept, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)


class RefusedTest(Quick):
    def lock(self) -> tuple[Path, stores.LocalStore]:
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        root = Path(base.name)
        return root / stores.LOCK_NAME, stores.LocalStore(root, FakeClock("2030-01-01T00:00:00Z"))

    def test_a_refusal_that_is_over_in_a_moment_leaves_nothing(self) -> None:
        path, store = self.lock()
        with refused(path, 1) as seen, store._locked():
            pass
        self.assertEqual((seen[0], path.exists(), locks.kept()), (1, False, []))

    def test_a_lock_that_stays_is_taken_up_again_by_its_process_and_by_nobody_else(self) -> None:
        path, store = self.lock()
        store.lock_patience = 0.0
        with refused(path, 10**6):
            with store._locked():
                pass
            kept = path.read_bytes()
            with store._locked():  # the same process goes on under the same lock
                self.assertEqual(path.read_bytes(), kept)
                with self.assertRaises(StoreConflict):  # and holds it like any other one
                    store._acquire("2030-01-01T00:00:00Z")
            other = subprocess.run([sys.executable, "-c", WRITER.replace("60.0", "0.0"), str(ROOT), str(path.parent), "1"],
                                   capture_output=True, text=True, check=False)
            self.assertIn("another writer holds the lock", other.stderr)
        self.assertEqual((locks.kept(), path.exists()), ([], False))

    def test_a_lock_somebody_else_took_is_never_removed(self) -> None:
        path, _ = self.lock()
        path.write_text(json.dumps({**locks.stamp(), "token": "theirs"}), encoding="utf-8")
        self.assertTrue(locks.release(path, "ours"))
        self.assertTrue(path.exists())
        real, foreign = Path.read_bytes, json.dumps({**locks.stamp(), "token": "theirs"}).encode()
        path.write_text(json.dumps({**locks.stamp(), "token": "ours"}), encoding="utf-8")
        with refused(path, 10**6) as seen:  # taken over between two tries
            def read(name: Path) -> bytes:
                return foreign if name == path and seen[0] else real(name)

            with mock.patch.object(Path, "read_bytes", read):
                self.assertTrue(locks.release(path, "ours"))
            self.assertEqual(seen[0], 1)

    def test_the_error_of_the_work_is_the_one_that_is_raised(self) -> None:
        path, store = self.lock()
        with refused(path, 10**6), self.assertRaisesRegex(ValueError, "the work"), store._locked():
            raise ValueError("the work")

    def test_the_settings(self) -> None:
        home = config.home()
        path = home / config.LOCK_NAME
        for times in (1, 10**6):
            with self.subTest(times), refused(path, times):
                for value in ("on", "off"):  # the second change takes the lock up again
                    with config._locked(home):
                        (home / "probe").write_text(value, encoding="utf-8")
                self.assertEqual(path.exists(), times > 1)
        self.assertEqual((locks.kept(), path.exists()), ([], False))


class PauseTest(Quick, Scenario):
    """The owner's case: the pause was stored, and the command said that nothing was done."""

    def pause(self) -> tuple[int, dict[str, Any], str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["pause", "--repo", str(self.project), "--json"])
        return code, json.loads(out.getvalue()), err.getvalue()

    def test_a_pause_that_was_stored_is_never_called_failed(self) -> None:
        for times, note in ((1, False), (10**6, True)):
            with self.subTest(times):
                self.setUp()
                self.start("Add a dark theme.")
                lock, before = self.root / stores.LOCK_NAME, self.state()["revision"]
                with refused(lock, times):
                    code, answer, said = self.pause()
                    self.assertEqual((code, answer["ok"], self.state()["pause_requested"]), (0, True, True))
                    self.assertEqual(self.state()["revision"], before + 1)
                    self.assertEqual((lock.exists(), "do not repeat it" in said), (note, note))
                    again, _, _ = self.pause()  # harmless when it is repeated all the same
                    self.assertEqual((again, self.state()["revision"]), (0, before + 1))
                self.assertEqual(len(self.events("pause_requested")), 1)

    def test_a_fault_after_the_save_names_the_revision(self) -> None:
        self.start("Add a dark theme.")
        before, real = self.state()["revision"], stores.LocalStore._put

        def put(store: Any, path: Path, text: str) -> None:
            if path.name == "PLAN.md":
                raise PermissionError(13, "in use")
            real(store, path, text)

        with mock.patch.object(stores.LocalStore, "_put", put):
            code, answer, _ = self.pause()
        self.assertEqual((code, answer["error"]["code"], self.state()["revision"]), (1, "FILE_SYSTEM", before + 1))
        self.assertIn(f"saved at revision {before + 1} before that", answer["error"]["message"])
        self.assertNotIn("nothing more was done", answer["error"]["message"])


class ContentionTest(unittest.TestCase):
    def test_two_writers_and_a_scanner_at_one_lock(self) -> None:
        """Real processes on every system; on Windows the scanner makes removals fail."""
        with tempfile.TemporaryDirectory() as base:
            reader = subprocess.Popen([sys.executable, "-c", READER, str(Path(base) / stores.LOCK_NAME), "60"])
            try:
                writers = [subprocess.Popen([sys.executable, "-c", WRITER, str(ROOT), base, "60"], text=True,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
                found = [writer.communicate(timeout=120) for writer in writers]
            finally:
                reader.kill()
                reader.wait()
            self.assertEqual([(out.strip(), err) for out, err in found], [("60", ""), ("60", "")])
            self.assertEqual([name for name in os.listdir(base) if name != "alone"], [])


@unittest.skipUnless(os.name == "nt", "only Windows refuses to remove a file another process has open")
class WindowsTest(Scenario):
    """Another process really holds ``store.lock`` open while the command gives it back."""

    def held(self, seconds: float) -> tuple[subprocess.CompletedProcess[str], bool]:
        self.start("Add a dark theme.")
        lock = self.root / stores.LOCK_NAME
        holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(lock), str(seconds)], stdout=subprocess.PIPE, text=True)
        try:
            assert holder.stdout is not None
            holder.stdout.readline()
            done = subprocess.run([sys.executable, str(ROOT / "scripts" / "gvidanto.py"), "pause", "--repo", str(self.project), "--json"],
                                  capture_output=True, text=True, encoding="utf-8", check=False)
            return done, lock.exists()
        finally:
            holder.stdout.close()
            holder.wait(timeout=60)

    def test_a_file_held_for_a_moment(self) -> None:
        done, left = self.held(0.4)
        self.assertEqual((done.returncode, json.loads(done.stdout)["ok"], left, done.stderr), (0, True, False, ""))
        self.assertTrue(self.state()["pause_requested"])

    def test_a_file_held_for_long_and_the_next_command(self) -> None:
        done, left = self.held(8.0)
        self.assertEqual((done.returncode, json.loads(done.stdout)["ok"], left), (0, True, True))
        self.assertIn("do not repeat it", done.stderr)
        self.assertTrue(self.state()["pause_requested"])
        time.sleep(0.5)
        store = self.engine().store
        store.lock_stale_seconds = 0.1  # the process that left it has ended; where that cannot be proven the age decides
        with store._locked():
            pass
        self.assertFalse((self.root / stores.LOCK_NAME).exists())


if __name__ == "__main__":
    unittest.main()
