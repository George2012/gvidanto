"""Who holds a lock: a running process, an ended one, a used-again number, another machine (F18)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from _support import ROOT, FakeClock

from gvidanto import config, locks, store
from gvidanto.errors import StoreConflict

T0 = "2030-01-01T00:00:00Z"
LATER = "2030-01-01T06:00:00Z"
STAMP = "import json, sys; sys.path.insert(0, sys.argv[1]); from gvidanto import locks; print(json.dumps(locks.stamp()), flush=True)"
#: Whether this system says when a process started; without it every lock is judged by its age.
PROVABLE = locks.holder(locks.stamp()) == locks.LIVE


class Child:
    """Another process with a stamp of its own, kept running until it is ended."""

    def __init__(self) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-c", STAMP + "; sys.stdin.read()", str(ROOT)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, text=True,
        )
        assert self.process.stdout is not None
        self.stamp = json.loads(self.process.stdout.readline())

    def end(self) -> None:
        self.process.kill()
        self.process.communicate()


@unittest.skipUnless(PROVABLE, "this system does not say when a process started")
class HolderTest(unittest.TestCase):
    def test_a_running_process_is_live_and_an_ended_one_is_dead(self) -> None:
        child = Child()
        self.addCleanup(child.end)
        self.assertEqual(set(child.stamp), set(locks.KEYS))
        self.assertEqual(locks.holder(child.stamp), locks.LIVE)
        child.end()
        self.assertEqual(locks.holder(child.stamp), locks.DEAD)

    def test_a_number_that_is_used_again_does_not_keep_a_lock(self) -> None:
        mine = locks.stamp()
        self.assertEqual(locks.holder(mine), locks.LIVE)
        self.assertEqual(locks.holder({**mine, "started": "ticks:1"}), locks.DEAD)

    def test_another_machine_and_a_restart_prove_nothing(self) -> None:
        child = Child()
        child.end()
        self.assertEqual(locks.holder({**child.stamp, "host": "0" * 16}), locks.REMOTE)
        self.assertEqual(locks.holder({**child.stamp, "boot": "0" * 16}), locks.UNKNOWN)

    def test_an_earlier_or_damaged_lock_is_unknown(self) -> None:
        mine = locks.stamp()
        for fields in ({}, {"pid": os.getpid()}, {**mine, "started": None}, {**mine, "pid": True},
                       {**mine, "pid": "1"}, {**mine, "pid": -1}, {**mine, "pid": 2**40}, {**mine, "host": None}):
            with self.subTest(fields=fields):
                self.assertEqual(locks.holder(fields), locks.UNKNOWN)
        for data in (None, b"", b"[1]", b"\xff", b"{"):
            self.assertEqual(locks.fields_of(data), {})

    def test_the_age_decides_only_what_is_not_proven(self) -> None:
        mine = locks.stamp()
        year = 365 * 86400.0
        self.assertFalse(locks.left_behind(mine, year, 60))
        self.assertTrue(locks.left_behind({**mine, "started": "ticks:1"}, 0, 60))
        self.assertEqual([locks.left_behind({}, age, 60) for age in (60, 61)], [False, True])
        remote = {**mine, "host": "0" * 16}
        self.assertEqual([locks.left_behind(remote, age, 60) for age in (61, locks.REMOTE_STALE_SECONDS,
                                                                         locks.REMOTE_STALE_SECONDS + 1)],
                         [False, False, True])

    def test_a_lock_names_no_computer(self) -> None:
        import platform

        text = json.dumps(locks.stamp())
        if len(platform.node()) > 3:
            self.assertNotIn(platform.node(), text)


@unittest.skipUnless(PROVABLE, "this system does not say when a process started")
class StoreLockTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="gvidanto-locks-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.lock = self.root / store.LOCK_NAME

    def hold(self, stamp: dict[str, object], created: str = T0) -> bytes:
        data = json.dumps({**stamp, "created_at": created, "token": "x", "stale_seconds": 60}).encode("utf-8")
        self.lock.write_bytes(data)
        return data

    def test_the_lock_of_an_ended_process_is_replaced_at_once(self) -> None:
        child = Child()
        child.end()
        self.hold(child.stamp)
        with store.LocalStore.guard(self.root, FakeClock(T0)):
            self.assertEqual(json.loads(self.lock.read_text())["pid"], os.getpid())
        self.assertFalse(self.lock.exists())

    def test_a_lock_taken_since_the_look_is_never_out_of_its_place(self) -> None:
        """B judges the dead lock, A takes it over, and C comes while B looks again: only A may hold it."""
        child = Child()
        child.end()
        self.hold(child.stamp)
        one, two, three = (store.LocalStore(self.root, FakeClock(T0)) for _ in range(3))
        create, rename, held = store._create_exclusive, os.rename, []

        def late(path: Path, data: bytes) -> bool:
            if path.name == store.LOCK_GUARD_NAME and not held:
                held.append("A")
                one._acquire(T0)
            return create(path, data)

        def renamed(source: Path, target: Path) -> None:
            rename(source, target)
            if held == ["A"] and Path(source) == self.lock and child.stamp["pid"] != json.loads(
                    Path(target).read_bytes())["pid"]:
                three._acquire(T0)
                held.append("C")

        with mock.patch.object(store, "_create_exclusive", late), mock.patch.object(locks.os, "rename", renamed), \
                self.assertRaises(StoreConflict):
            two._acquire(T0)
        self.assertEqual(held, ["A"])
        self.assertEqual(json.loads(self.lock.read_text())["pid"], os.getpid())
        self.assertEqual([item.name for item in self.root.iterdir()], [store.LOCK_NAME])

    def test_many_writers_that_die_never_hold_a_lock_together(self) -> None:
        """Eight processes for a few seconds; every second holder leaves the lock of an ended process behind."""
        child = Child()
        child.end()
        dead = json.dumps({**child.stamp, "created_at": T0, "token": "x", "stale_seconds": 60})
        code = (
            "import contextlib, os, sys, time; sys.path.insert(0, sys.argv[1])\n"
            "from pathlib import Path\nfrom gvidanto import config, store\nfrom gvidanto.errors import GvidantoError\n"
            "root, kind, dead, me = Path(sys.argv[2]), sys.argv[3], sys.argv[4].encode(), os.getpid()\n"
            "name = store.LOCK_NAME if kind == 'store' else config.LOCK_NAME\n"
            "made = over = 0; end = time.time() + 3\n"
            "while time.time() < end:\n"
            "    holding = store.LocalStore.guard(root, lambda: '2030-01-01T00:00:00Z') if kind == 'store' "
            "else config._locked(root)\n"
            "    try:\n"
            "        with holding:\n"
            "            made += 1\n"
            "            try: os.close(os.open(root / 'inside', os.O_CREAT | os.O_EXCL)); mine = True\n"
            "            except FileExistsError: over += 1; mine = False\n"
            "            time.sleep(0.001)\n"
            "            if mine: os.unlink(root / 'inside')\n"
            "            if mine and made % 2: (root / f'{me}').write_bytes(dead); os.replace(root / f'{me}', root / name)\n"
            "    except GvidantoError: time.sleep(0.0005)\n"
            "print(made, over)\n"
        )
        for kind in ("store", "settings"):
            with self.subTest(kind=kind):
                top = self.root / kind
                top.mkdir()
                running = [subprocess.Popen([sys.executable, "-c", code, str(ROOT), str(top), kind, dead],
                                            stdout=subprocess.PIPE, text=True) for _ in range(8)]
                counts = [tuple(int(item) for item in process.communicate()[0].split()) for process in running]
                self.assertTrue(all(process.returncode == 0 for process in running))
                self.assertGreater(sum(made for made, _ in counts), 8)
                self.assertEqual(sum(over for _, over in counts), 0, counts)

    def test_the_lock_of_a_running_process_is_never_taken_however_old(self) -> None:
        child = Child()
        self.addCleanup(child.end)
        data = self.hold(child.stamp)
        with self.assertRaises(StoreConflict) as caught:
            with store.LocalStore.guard(self.root, FakeClock(LATER)):
                self.fail("the lock was taken")
        self.assertIn("which is running", caught.exception.message)
        self.assertEqual(self.lock.read_bytes(), data)

    def test_a_lock_of_another_machine_waits_for_its_longer_bound(self) -> None:
        data = self.hold({**locks.stamp(), "host": "0" * 16, "started": "ticks:1"})
        with self.assertRaises(StoreConflict) as caught:
            with store.LocalStore.guard(self.root, FakeClock("2030-01-01T00:20:00Z")):
                self.fail("the lock was taken")
        self.assertIn("another machine", caught.exception.message)
        self.assertEqual(self.lock.read_bytes(), data)
        with store.LocalStore.guard(self.root, FakeClock("2030-01-01T00:25:01Z")):
            pass

    def test_the_lock_of_the_settings_follows_the_same_rule(self) -> None:
        path = self.root / config.LOCK_NAME
        child = Child()
        path.write_text(json.dumps({**child.stamp, "token": "x"}), encoding="utf-8")
        os.utime(path, (946684800, 946684800))
        with mock.patch.object(config, "LOCK_WAIT_SECONDS", 0.1), self.assertRaises(config.ConfigError) as caught:
            with config._locked(self.root):
                self.fail("the lock was taken")
        self.assertIn("which is running", caught.exception.message)
        child.end()
        os.utime(path)
        with config._locked(self.root):
            self.assertEqual(json.loads(path.read_text())["pid"], os.getpid())


if __name__ == "__main__":
    unittest.main()
