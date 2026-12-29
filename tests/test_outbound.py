"""When a write that was begun is over, and that every write beside the state is fenced (D-184)."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import _support  # noqa: F401
from _support import ROOT

from gvidanto import journal, lease, locks, outbound
from gvidanto.errors import LeaseHeld, StoreConflict
from gvidanto.textutil import read_json, write_json_atomic

T0, T1 = "2030-01-01T00:00:00Z", "2030-01-01T00:15:00Z"
QUIET, LATE = "2030-01-01T00:16:00Z", "2031-01-01T00:00:00Z"


class StillOutTest(unittest.TestCase):
    def setUp(self) -> None:
        box = tempfile.TemporaryDirectory(prefix="gvidanto-out-")
        self.addCleanup(box.cleanup)
        self.place = Path(box.name)
        self.token = outbound.begin(self.place, [])
        self.addCleanup(outbound.leave, [self.token])

    def entry(self, status: str = journal.INTENDED, kind: str = "merge", **intent: Any) -> dict[str, Any]:
        return {"kind": kind, "status": status, "intended_at": T0, "intent": {"sender": self.token, "until": T1, **intent}}

    def note(self, **changes: Any) -> None:
        path = self.place / f"{self.token}.json"
        write_json_atomic(path, {**read_json(path), **changes})

    def ask(self, now: str, **entry: Any) -> outbound.Out | None:
        return outbound.still_out(self.place, self.entry(**entry), now)

    def ended_process(self) -> dict[str, Any]:
        done = subprocess.run([sys.executable, "-c", "import json; from gvidanto import locks; print(json.dumps(locks.stamp()))"],
                              cwd=ROOT, capture_output=True, text=True, check=True)
        return json.loads(done.stdout)

    def test_what_is_closed_is_not_out(self) -> None:
        for status in (journal.DONE, journal.FAILED):
            self.assertIsNone(self.ask(T0, status=status))
        self.assertIsNone(outbound.still_out(self.place, None, T0))

    def test_an_attempt_of_this_command_is_out_until_it_leaves(self) -> None:
        self.assertIsNone(self.ask(LATE).until)
        outbound.leave([self.token])
        self.assertIsNone(self.ask(T0))

    def test_a_request_github_refused_is_over_at_once(self) -> None:
        outbound.sending(self.place, self.token)
        outbound.ended(self.place, self.token, T0)
        outbound.leave([self.token])
        self.assertIsNotNone(self.ask(T0))
        outbound.refused(self.place, self.token)
        self.assertIsNone(self.ask(T0))

    def test_an_unknown_answer_is_out_for_a_minute_after_its_program(self) -> None:
        self.assertEqual(self.ask("2030-01-01T00:15:59Z", status=journal.UNKNOWN).until, QUIET)
        self.assertIsNone(self.ask(QUIET, status=journal.UNKNOWN))

    def test_a_process_that_ended(self) -> None:
        outbound.leave([self.token])
        self.note(**self.ended_process())
        self.assertIsNone(self.ask(T0))  # it never sent
        self.note(sent=True)
        self.assertEqual(self.ask(T1).until, QUIET)
        self.assertIsNone(self.ask(QUIET))
        self.note(ended="2030-01-01T00:01:00Z")
        self.assertEqual(self.ask("2030-01-01T00:01:30Z").until, "2030-01-01T00:02:00Z")
        self.assertIsNone(self.ask("2030-01-01T00:01:30Z", kind="push"))  # the same commit on the same branch

    @unittest.skipUnless(hasattr(os, "getppid") and os.name != "nt", "asks for the parent process")
    def test_a_process_that_runs_is_never_over(self) -> None:
        outbound.leave([self.token])
        self.note(pid=os.getppid(), started=locks._started(os.getppid()))
        found = self.ask(LATE)
        self.assertIn(f"process {os.getppid()} of this machine", found.why)
        self.assertEqual((found.until, found.ask), (None, False))

    def test_a_process_nobody_can_ask_is_the_owner_s_question_after_its_time(self) -> None:
        outbound.leave([self.token])
        for change in ({"host": "0" * 16}, None):
            with self.subTest(change=change):
                if change is None:
                    (self.place / f"{self.token}.json").unlink()  # another checkout
                else:
                    self.note(**change)
                self.assertEqual((self.ask(T1).until, self.ask(T1).ask), (QUIET, False))
                self.assertTrue(self.ask(LATE).ask)
                self.assertTrue(self.ask(LATE, kind="push", replaces="1" * 40).ask)
                self.assertEqual(self.ask(T1, kind="push").until, QUIET)
                self.assertIsNone(self.ask(QUIET, kind="push"))
                self.assertIsNone(self.ask(QUIET, kind="pull_request"))
                self.assertIsNone(self.ask(LATE, released=True))
                self.assertIsNotNone(self.ask(T1, released=True))  # the word of the owner shortens no time

    def test_an_intent_of_an_earlier_version(self) -> None:
        entry = {"kind": "merge", "status": journal.INTENDED, "intended_at": T0, "intent": {"pr": 1}}
        self.assertEqual(outbound.still_out(self.place, entry, T0).until, QUIET)
        self.assertTrue(outbound.still_out(self.place, entry, LATE).ask)

    def test_nothing_is_sent_when_the_note_cannot_be_written(self) -> None:
        with mock.patch.object(outbound, "write_json_atomic", side_effect=OSError(28, "full")):
            with self.assertRaises(OSError):
                outbound.sending(self.place, self.token)
        outbound.sending(self.place, self.token)
        with mock.patch.object(outbound, "write_json_atomic", side_effect=OSError(28, "full")):
            outbound.ended(self.place, self.token, T1)
        # Without the note of its end, this very process is judged by the time of the request like a dead one.
        outbound.leave([self.token])
        self.assertEqual(self.ask(T1).until, QUIET)
        self.assertIsNone(self.ask(QUIET))


class FenceTest(unittest.TestCase):
    def state(self, revision: int = 5, generation: int = 2, owner: str | None = "session-one") -> dict[str, Any]:
        return {"revision": revision, "lease": {"owner": owner, "generation": generation, "expires_at": T1}}

    def test_only_the_run_that_was_read(self) -> None:
        held = lease.fence(self.state(), "session-one")
        lease.pass_fence(self.state(), held, T0)
        lease.pass_fence(self.state(), held, LATE)  # it ended, and nobody took it
        for stored, error in ((self.state(6), StoreConflict), (self.state(6, 3, "session-two"), LeaseHeld),
                              (self.state(6, 3, None), LeaseHeld), (self.state(owner="session-two"), LeaseHeld)):
            with self.assertRaises(error):
                lease.pass_fence(stored, held, T0)

    def test_every_write_beside_the_state_names_its_fence(self) -> None:
        """One exception: the owner's order to close a run, which no lease stops."""
        names, bare = {"append_event", "write_review", "write_verification", "write_source_plan"}, []
        for path in sorted((ROOT / "gvidanto").glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in names
                        and isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "store"
                        and "held" not in {item.arg for item in node.keywords}):
                    bare.append((path.name, node.func.attr))
        self.assertEqual(bare, [("engine.py", "append_event")])

    def test_every_request_that_writes_is_framed(self) -> None:
        """``merge_pull``, ``create_pull`` and the pushes stand inside ``with self._request(...)``."""
        names, found = {"merge_pull", "create_pull", "push_commit", "push_branch", "replace_branch"}, []
        for path in sorted((ROOT / "gvidanto").glob("*.py")):
            if path.name in ("sim.py", "ghrest.py", "github.py"):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            framed = {inner for node in ast.walk(tree) if isinstance(node, ast.With) and "_request" in ast.dump(node.items[0])
                      for inner in ast.walk(node)}
            found += [(node.func.attr, node in framed) for node in ast.walk(tree)
                      if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in names]
        self.assertEqual(sorted(found), sorted((name, True) for name in names))


if __name__ == "__main__":
    unittest.main()
