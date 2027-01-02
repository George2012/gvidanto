"""A command that fails or is refused deletes nothing another session wrote.

Two sessions share one checkout. The second one runs at a named point inside
the first one's command, so the interleaving is the same on every run: no
threads and no waiting.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any, Callable
from unittest import mock

from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    STATE_REFS,
    StorageScenario,
    setUpModule,
)

from gvidanto import branchstore, writing
from gvidanto.branchstore import CLAIM_NAME, MARKER_NAME, BranchStore
from gvidanto.engine import Engine
from gvidanto.errors import GvidantoError, StateError, StoreConflict
from gvidanto.store import LocalStore

COMMANDS: dict[str, Callable[[Engine], Any]] = {
    "resume": lambda engine: engine.resume(),
    "pause": lambda engine: engine.pause(),
    "archive": lambda engine: engine.archive({"quote": "close it"}),
}


def contents(checkout: Path) -> dict[str, bytes]:
    """Every file under the run directory except the exchange of the request, with its bytes."""
    top = checkout / ".gvidanto"
    return {
        path.relative_to(top).as_posix(): path.read_bytes()
        for path in sorted(top.rglob("*"))
        if path.is_file() and not path.relative_to(top).as_posix().startswith("run/inbox/")
    }


class ConcurrentScenario(StorageScenario):
    def closed_run_on_the_branch(self) -> None:
        self.drive(real=True)
        self.close()

    def engine_that_meets(self, checkout: Path, moment: str, other: Callable[[], None]) -> Engine:
        """An engine whose first Git call holding ``moment`` lets ``other`` run first."""
        engine = self.engine_in(checkout)
        inner, pending = engine.runner, [other]

        def runner(argv: Any, *args: Any, **kwargs: Any) -> Any:
            if pending and moment in list(argv):
                pending.pop()()
            return inner(argv, *args, **kwargs)

        engine.runner = runner
        return engine

    def local_start(self, checkout: Path, kept: dict[str, bytes]) -> Callable[[], None]:
        def start() -> None:
            self.start_in(checkout, store="local", simulate=True)
            kept.update(contents(checkout))

        return start

    def assert_the_other_run_is_whole(self, checkout: Path, kept: dict[str, bytes]) -> None:
        self.assertTrue(kept, "the other session never ran")
        now = contents(checkout)
        for name, data in kept.items():
            self.assertIn(name, now)
            self.assertEqual(now[name], data, f"{name} changed")
        self.assertIn("gvidanto.json", kept)
        self.assertTrue([name for name in kept if name.endswith("/state.json")])
        self.assertTrue(self.engine_in(checkout).resume().action)


class ConcurrentLocalStartTest(ConcurrentScenario):
    def test_a_slow_first_copy_keeps_the_local_start_out_until_the_marker_is_written(self) -> None:
        self.closed_run_on_the_branch()
        self.clock.step = 0
        before = self.remote()
        replace = branchstore.replace_file
        for delay in (59, 60, 61, 120):
            with self.subTest(seconds=delay):
                checkout = self.clone(f"slow copy {delay}")
                root = checkout / ".gvidanto"
                engine = self.engine_in(checkout)
                attempted = False

                def claim(src: Path, dst: Path) -> None:
                    nonlocal attempted
                    if dst == root / CLAIM_NAME and not attempted:
                        # Git took this long. The copy already checked for foreign files.
                        self.clock.advance(delay)
                        attempted = True
                        self.assertFalse((root / MARKER_NAME).exists())
                        with self.assertRaises(StoreConflict):
                            self.start_in(checkout, store="local", simulate=True)
                    replace(src, dst)

                with mock.patch.object(branchstore, "replace_file", claim), self.assertRaises(GvidantoError) as caught:
                    engine.resume()
                self.assertEqual(caught.exception.code, "NO_ACTIVE_RUN")
                self.assertTrue(attempted)
                self.assertEqual(self.remote(), before)
                self.assertFalse(list((root / "projects").glob("*/state.json")))

    def test_a_local_start_while_a_command_looks_for_the_branch(self) -> None:
        self.closed_run_on_the_branch()
        for name, command in COMMANDS.items():
            with self.subTest(command=name):
                checkout = self.clone(f"two sessions {name}")
                kept: dict[str, bytes] = {}
                before = self.remote()
                engine = self.engine_that_meets(checkout, "--heads", self.local_start(checkout, kept))
                with self.assertRaises(StoreConflict):
                    command(engine)
                self.assertEqual(self.remote(), before)
                self.assert_the_other_run_is_whole(checkout, kept)

    def test_a_local_start_while_a_branch_start_fails(self) -> None:
        self.closed_run_on_the_branch()
        checkout = self.clone("branch start")
        kept: dict[str, bytes] = {}
        before = self.remote()
        first = self.engine_that_meets(checkout, "ls-remote", self.local_start(checkout, kept))
        with self.assertRaises(GvidantoError):
            self.start_in(checkout, engine=first, store="branch", plan_only=True)
        self.assertEqual(self.remote(), before)
        self.assert_the_other_run_is_whole(checkout, kept)

    def test_a_local_start_that_began_before_the_copy_appeared_writes_nothing_into_it(self) -> None:
        self.closed_run_on_the_branch()
        for name, command in COMMANDS.items():
            with self.subTest(command=name):
                checkout = self.clone(f"late local {name}")
                late = self.engine_in(checkout)  # chose the local store: there is no marker yet
                refusal: list[GvidantoError] = []

                def start_late() -> None:
                    try:
                        self.start_in(checkout, engine=late, store="local", simulate=True)
                    except GvidantoError as error:
                        refusal.append(error)

                before = self.remote()
                real_active = Engine._active

                def active(engine: Engine) -> str:
                    try:
                        return real_active(engine)  # copies the branch here
                    finally:
                        if engine is not late and not refusal:
                            start_late()

                with mock.patch.object(Engine, "_active", active), self.assertRaises(GvidantoError):
                    command(self.engine_in(checkout))
                self.assertEqual([type(error) for error in refusal], [StoreConflict])
                self.assertEqual(self.remote(), before)


class SharedCopyTest(ConcurrentScenario):
    def test_a_copy_another_session_has_used_stays(self) -> None:
        self.closed_run_on_the_branch()
        checkout = self.clone("shared")
        seen: list[dict[str, bytes]] = []
        real_active = Engine._active
        first = self.engine_in(checkout)

        def active(engine: Engine) -> str:
            try:
                return real_active(engine)
            finally:
                if engine is first and not seen:
                    other = self.engine_in(checkout)
                    self.assertIsInstance(other.store, BranchStore)
                    other.store.read_index()  # the other session now works with this copy
                    seen.append(contents(checkout))

        with mock.patch.object(Engine, "_active", active), self.assertRaises(GvidantoError) as caught:
            first.resume()
        self.assertEqual(caught.exception.code, "NO_ACTIVE_RUN")
        self.assertIn("another session", str(caught.exception))
        now = contents(checkout)
        for name, data in seen[0].items():
            self.assertEqual(now.get(name), data, name)

    def test_a_copy_nobody_else_used_is_removed(self) -> None:
        self.closed_run_on_the_branch()
        checkout = self.clone("alone")
        with self.assertRaises(GvidantoError):
            self.engine_in(checkout).resume()
        self.assertEqual(contents(checkout), {})

    def test_a_busy_lock_keeps_the_copy_and_says_so(self) -> None:
        self.closed_run_on_the_branch()
        checkout = self.clone("busy")
        real_active = Engine._active
        held: list[str] = []

        def active(engine: Engine) -> str:
            try:
                return real_active(engine)
            finally:
                if not held:
                    other = LocalStore(checkout / ".gvidanto", self.clock)
                    held.append(other._acquire(self.clock()))

        with mock.patch.object(Engine, "_active", active), self.assertRaises(GvidantoError) as caught:
            self.engine_in(checkout).resume()
        self.assertEqual(caught.exception.code, "NO_ACTIVE_RUN")
        self.assertIn("another session", str(caught.exception))
        self.assertIn(MARKER_NAME, contents(checkout))


class FilesThatWereThereTest(ConcurrentScenario):
    """A checkout without a copy that holds project files: they are not the command's to remove."""

    OWN = "projects/own-1/state.json"

    def refused_with_the_file_kept(self, name: str, command: Callable[[Path], Any], error: type) -> None:
        checkout = self.clone(name)
        own = checkout / ".gvidanto" / self.OWN
        own.parent.mkdir(parents=True)
        own.write_bytes(b"{\"mine\": true}\n")
        before = self.remote()
        with self.assertRaises(error):
            command(checkout)
        self.assertEqual(own.read_bytes(), b"{\"mine\": true}\n")
        self.assertNotIn(MARKER_NAME, contents(checkout))
        self.assertEqual(self.remote(), before)

    def test_refused_operations_leave_them(self) -> None:
        self.drive(real=True)
        self.clock.advance(3 * 3600)
        for name, command in COMMANDS.items():
            with self.subTest(command=name):
                self.refused_with_the_file_kept(
                    f"own {name}", lambda checkout: command(self.engine_in(checkout)), StoreConflict
                )

        def start(checkout: Path) -> None:
            self.start_in(checkout, store="branch", plan_only=True)

        with self.subTest(command="start, run active"):
            self.refused_with_the_file_kept("own start", start, GvidantoError)
        self.close()
        with self.subTest(command="start, run closed"):
            self.refused_with_the_file_kept("own start closed", start, StoreConflict)


class SameIdentifierTest(ConcurrentScenario):
    store_kind = "local"

    def test_a_failed_start_keeps_the_exchange_area_of_the_run_that_won(self) -> None:
        checkout = self.clone("same identifier")
        kept: dict[str, bytes] = {}
        real_create = LocalStore.create
        calls: list[int] = []

        def create(store: LocalStore, state: dict[str, Any], **kwargs: Any) -> Any:
            if not calls:
                calls.append(1)
                self.start_in(checkout, store="local", simulate=True, project="same-run")
                kept.update(contents(checkout))
            return real_create(store, state, **kwargs)

        with mock.patch.object(LocalStore, "create", create), self.assertRaises(GvidantoError):
            self.start_in(checkout, store="local", simulate=True, project="same-run")
        self.assertTrue([name for name in kept if name.startswith("run/")], sorted(kept))
        self.assert_the_other_run_is_whole(checkout, kept)


class InterruptedCopyTest(ConcurrentScenario):
    """A copy of the branch that stops partway never keeps the checkout from the run."""

    def setUp(self) -> None:
        super().setUp()
        self.drive(real=True)
        self.clock.advance(3 * 3600)

    def test_a_write_that_fails_leaves_a_checkout_that_works(self) -> None:
        for number, (name, command) in enumerate(COMMANDS.items()):
            for fault in (PermissionError, KeyboardInterrupt):
                if name == "archive" and number and fault is KeyboardInterrupt:
                    continue  # the run is closed by now
                with self.subTest(command=name, fault=fault.__name__):
                    checkout = self.clone(f"fails {name} {fault.__name__}")
                    real = branchstore.replace_file

                    def failing(source: Any, target: Any) -> None:
                        if Path(target).name == "state.json":
                            raise fault("interrupted")
                        real(source, target)

                    with mock.patch.object(branchstore, "replace_file", failing), self.assertRaises(fault):
                        command(self.engine_in(checkout))
                    self.assertEqual([path for path in contents(checkout) if path.endswith(".tmp")], [])
                    if name != "archive":
                        self.clock.advance(3 * 3600)
                        command(self.engine_in(checkout))

    def test_a_killed_process_leaves_a_copy_that_the_next_command_completes(self) -> None:
        for last in ("gvidanto.json", "state.json"):
            with self.subTest(killed_after=last):
                checkout = self.clone(f"killed after {last}")
                real = branchstore._write_bytes

                def killed(path: Path, data: bytes) -> None:
                    real(path, data)
                    if path.name == last:
                        (path.parent / f"{path.name}.1.tmp").write_bytes(data[:1])
                        raise KeyboardInterrupt

                # A killed process runs no cleanup.
                with mock.patch.object(branchstore, "_write_bytes", killed), \
                        mock.patch.object(BranchStore, "forget", return_value=None), \
                        self.assertRaises(KeyboardInterrupt):
                    self.engine_in(checkout).resume()
                self.clock.advance(3 * 3600)
                self.assertTrue(self.engine_in(checkout).resume().action)
                self.assertIsInstance(self.engine_in(checkout).store, BranchStore)


    def test_a_deleted_branch_is_not_pushed_again_after_an_interrupted_copy(self) -> None:
        checkout = self.clone("deleted branch")
        real = branchstore._write_bytes

        def killed(path: Path, data: bytes) -> None:
            real(path, data)
            if path.name == "state.json":
                raise KeyboardInterrupt

        with mock.patch.object(branchstore, "_write_bytes", killed), \
                mock.patch.object(BranchStore, "forget", return_value=None), \
                self.assertRaises(KeyboardInterrupt):
            self.engine_in(checkout).resume()
        self.git(self.origin, "update-ref", "-d", STATE_REFS + "main")
        self.clock.advance(3 * 3600)
        before, kept = self.remote(), contents(checkout)
        with self.assertRaisesRegex(GvidantoError, "gone from the remote"):
            self.engine_in(checkout).resume()
        self.assertEqual(self.remote(), before)
        kept.pop(CLAIM_NAME)  # a second command took up the copy (D-116)
        self.assertEqual(contents(checkout), kept)

    def test_a_temporary_file_that_cannot_be_removed_does_not_keep_the_run_out(self) -> None:
        checkout = self.clone("held temporary")
        real_replace, real_remove, held = branchstore.replace_file, writing._unlink, []

        def replace(source: Any, target: Any) -> None:
            if Path(target).name == "state.json":
                raise PermissionError("in use")
            real_replace(source, target)

        def remove(path: Path) -> None:
            if path.name.startswith("state.json.") and path.name.endswith(".tmp"):
                held.append(path)
                raise PermissionError("still in use")
            real_remove(path)

        with mock.patch.object(branchstore, "replace_file", replace), \
                mock.patch.object(writing, "_unlink", remove), \
                self.assertRaisesRegex(PermissionError, "^in use"):
            self.engine_in(checkout).resume()
        self.assertTrue(held and held[0].exists())  # it was tried, and the file is still there
        self.clock.advance(3 * 3600)
        self.assertTrue(self.engine_in(checkout).resume().action)


class RecoveryTest(ConcurrentScenario):
    def test_the_branch_run_is_taken_up_after_the_files_are_moved_away(self) -> None:
        self.drive(real=True)
        self.clock.advance(3 * 3600)
        checkout = self.clone("recovers")
        own = checkout / ".gvidanto" / "projects" / "own-1" / "state.json"
        own.parent.mkdir(parents=True)
        own.write_bytes(b"{}\n")
        with self.assertRaises(StoreConflict):
            self.engine_in(checkout).resume()
        own.unlink()
        self.assertTrue(self.engine_in(checkout).resume().action)
        self.assertIn(MARKER_NAME, contents(checkout))


if __name__ == "__main__":
    unittest.main()
