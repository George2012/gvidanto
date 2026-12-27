"""A new task is kept only where its own request says (D-115).

A checkout that ran, resumed, closed or was refused a run of a service branch
must never send a later task there unasked. Every refusal and every local
start is compared with what the remote held before: the refs, the files and
text of the service branches, the pushes and the writes sent to GitHub.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from _support import real_git
from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    WRITES,
    ModeScenario,
    report_text,
    setUpModule,
    tree,
    write,
)

from gvidanto.branchstore import MARKER_NAME, BranchStore
from gvidanto.cli import build_parser
from gvidanto.engine import Engine
from gvidanto.errors import GvidantoError, StateError

NEW_TASK = "UNRELATED-TASK-TEXT: list the overdue reports"
STATE_REFS = "refs/heads/gvidanto/_state/"
GITHUB = ("github.com", "example/reports", "rest", True)

#: The new task as the command line hands it in: without ``--store`` it asks for the local store.
REQUESTS = {
    "regular, local named": {"store": "local"},
    "regular, store left out": {},
    "plan only, local named": {"store": "local", "plan_only": True},
    "plan only, store left out": {"plan_only": True},
    "simulation, local named": {"store": "local", "simulate": True},
    "simulation, store left out": {"simulate": True},
}


class StorageScenario(ModeScenario):
    store_kind = "branch"

    # -- what the remote holds ------------------------------------------------

    def remote(self) -> dict[str, Any]:
        """Everything a task could have reached outside the checkout."""
        refs = self.git(self.origin, "for-each-ref", "--format=%(refname) %(objectname)")
        branches = [line.split()[0] for line in refs.splitlines() if line.startswith(STATE_REFS)]
        return {
            "refs": refs,
            "files": [self.git(self.origin, "ls-tree", "-r", ref) for ref in branches],
            "text": "".join(self.git(self.origin, "log", "-p", ref) for ref in branches),
            "pushes": [call for call in self.runner.calls if "push" in call],
            "writes": [name for name, _ in self.sim_double.calls if name in WRITES],
            "pulls": self.pulls(),
        }

    # -- checkouts -------------------------------------------------------------

    def clone(self, name: str) -> Path:
        path = self.base / name
        real_git(self.base, "clone", "--quiet", str(self.origin), str(path))
        real_git(path, "config", "user.name", "Test")
        real_git(path, "config", "user.email", "test@example.invalid")
        return path

    def engine_in(self, checkout: Path) -> Engine:
        return Engine(checkout, clock=self.clock, ids=self.ids, plugin_root=self.run_engine().plugin_root,
                      runner=self.runner, github=self.sim_double)

    def start_in(self, checkout: Path, **request: Any) -> Any:
        """``start`` as the skill hands it in, the request file included."""
        write(checkout / ".gvidanto" / "run" / "inbox" / "request.json", "{}")
        asked = {"text": NEW_TASK, **request}
        if asked.get("simulate"):
            return self.engine_in(checkout).start(asked, local_remote_push=asked.get("store") == "branch")
        # The origin of the test is a directory: the GitHub repository is stood in for.
        with mock.patch.object(Engine, "_backend", return_value=GITHUB):
            return self.engine_in(checkout).start(asked)

    def refused_after_conflict(self, name: str) -> Path:
        """A fresh clone that asked for another mode on the branch and was refused."""
        checkout = self.clone(name)
        with self.assertRaises(StateError) as caught:
            self.start_in(checkout, store="branch", plan_only=True)
        self.assertEqual(caught.exception.code, "RUN_CONFLICT", str(caught.exception))
        return checkout

    def close(self) -> None:
        self.run_engine().archive({"quote": "close it"})

    # -- the rule ---------------------------------------------------------------

    def assert_stays_here(self, checkout: Path, **request: Any) -> str:
        """A task that did not ask for the branch reaches nothing outside; says what became of it."""
        before = self.remote()
        try:
            result = self.start_in(checkout, **request)
        except GvidantoError as error:
            outcome = "refused"
            for part in ("nothing was started or written", "separate clone"):
                self.assertIn(part, str(error))
        else:
            outcome = "local"
            self.assertNotIn("resumed_existing", result.action["inputs"])
            self.assertNotIsInstance(self.engine_in(checkout).store, BranchStore)
        after = self.remote()
        for key, value in before.items():
            self.assertEqual(after[key], value, f"{request} changed: {key}")
        self.assertNotIn(NEW_TASK, after["text"])
        return outcome


class FreshCloneTest(StorageScenario):
    def test_the_reported_case(self) -> None:
        """Refused in a fresh clone, the run closed elsewhere, then an unrelated local plan-only task."""
        self.drive(real=True)
        checkout = self.refused_after_conflict("second machine")
        self.clock.advance(3 * 3600)
        self.close()
        self.assertEqual(self.assert_stays_here(checkout, plan_only=True, store="local"), "local")
        self.assertIn(NEW_TASK, (checkout / ".gvidanto" / "gvidanto.json").parent.joinpath(
            "projects", self.engine_in(checkout).store.read_only_index()["active"], "state.json"
        ).read_text(encoding="utf-8"))

    def test_a_refused_start_leaves_the_storage_of_the_checkout_alone(self) -> None:
        self.drive(real=True)
        for mode in ({"plan_only": True}, {"simulate": True}):
            with self.subTest(mode=mode):
                checkout = self.clone(f"clone {sorted(mode)}")
                before = self.remote()
                with self.assertRaises(GvidantoError):
                    self.start_in(checkout, store="branch", **mode)
                self.assertFalse((checkout / ".gvidanto" / MARKER_NAME).exists())
                files = [name for name in tree(checkout / ".gvidanto") if not name.endswith("/")]
                self.assertEqual(files, ["run/inbox/request.json"])  # no marker, no copy of the branch
                self.assertEqual(real_git(checkout, "status", "--porcelain", "-uall"), "")
                self.assertEqual(self.remote(), before)

    def test_every_local_request_after_a_refusal(self) -> None:
        self.drive(real=True)
        refused = {name: self.refused_after_conflict(f"clone {number}") for number, name in enumerate(REQUESTS)}
        self.close()
        for name, request in REQUESTS.items():
            with self.subTest(request=name):
                self.assertEqual(self.assert_stays_here(refused[name], **request), "local")

    def test_every_local_request_in_a_clone_that_never_saw_the_run(self) -> None:
        self.drive(real=True)
        self.close()
        for number, (name, request) in enumerate(REQUESTS.items()):
            with self.subTest(request=name):
                self.assertEqual(self.assert_stays_here(self.clone(f"new {number}"), **request), "local")


class CheckoutWithACopyTest(StorageScenario):
    """The checkout that ran on the branch: a local task is refused there, never uploaded."""

    def every_request_is_refused(self) -> None:
        for name, request in REQUESTS.items():
            with self.subTest(request=name):
                self.assertEqual(self.assert_stays_here(self.project, **request), "refused")

    def test_while_the_run_is_active_a_local_start_only_reads(self) -> None:
        self.drive(real=True)
        before = self.remote()
        for name, request in REQUESTS.items():
            with self.subTest(request=name):
                try:
                    self.start_in(self.project, **request)
                except StateError as error:
                    self.assertEqual(error.code, "RUN_CONFLICT", str(error))
                self.assertEqual(self.remote(), before)

    def test_after_the_run_is_closed(self) -> None:
        self.drive(real=True)
        self.close()
        self.every_request_is_refused()

    def test_after_the_run_is_finished_and_then_closed(self) -> None:
        result = self.hand_in(self.drive(real=False))
        result = self.run_engine().submit("REVIEW", result.action["expected_revision"],
                                          report_text(result.action["inputs"]))
        self.assertTrue(self.pulls()[0]["merged"], result.action)
        with self.subTest(stage="finished, not closed"):
            before = self.remote()
            self.assertEqual(self.start_in(self.project, store="branch", simulate=True).action["action"], "NONE")
            self.assertEqual(self.remote(), before)
        self.close()
        self.every_request_is_refused()

    def test_a_clone_that_resumed_the_run_holds_a_copy_too(self) -> None:
        self.drive(real=True)
        checkout = self.clone("resumed")
        self.clock.advance(3 * 3600)
        self.engine_in(checkout).pause()
        self.engine_in(checkout).archive({"quote": "close it"})
        for name, request in REQUESTS.items():
            with self.subTest(request=name):
                self.assertEqual(self.assert_stays_here(checkout, **request), "refused")

    def test_asking_for_the_branch_keeps_the_task_there(self) -> None:
        self.drive(real=True)
        self.close()
        result = self.start_in(self.project, store="branch", plan_only=True)
        self.assertEqual(result.action["action"], "SURVEY", result.action)
        self.assertIn(NEW_TASK, self.remote()["text"])

    def test_another_target_branch_is_not_written_to_the_kept_one(self) -> None:
        self.drive(real=True)
        self.close()
        real_git(self.project, "push", "--quiet", "origin", "main:release")
        real_git(self.project, "fetch", "--quiet", "origin")
        before = self.remote()
        with self.assertRaisesRegex(StateError, "not of gvidanto/_state/release"):
            self.start_in(self.project, store="branch", target="release")
        self.assertEqual(self.remote(), before)


class AuthorisedAndRecoveryTest(StorageScenario):
    def test_a_fresh_clone_stores_on_the_branch_only_when_asked(self) -> None:
        checkout = self.clone("asks")
        result = self.start_in(checkout, store="branch", plan_only=True)
        self.assertEqual(result.action["action"], "SURVEY", result.action)
        self.assertIn(NEW_TASK, self.remote()["text"])

    def test_resume_takes_up_the_branch_run_after_a_refusal(self) -> None:
        self.drive(real=True)
        checkout = self.refused_after_conflict("takes over")
        self.clock.advance(3 * 3600)
        engine = self.engine_in(checkout)
        engine._discover_store()
        self.assertIsInstance(engine.store, BranchStore)
        self.assertIsNotNone(engine.store.read_only_index()["active"])

    def test_the_run_can_be_closed_from_the_clone_that_was_refused(self) -> None:
        self.drive(real=True)
        checkout = self.refused_after_conflict("closes")
        self.assertTrue(self.engine_in(checkout).archive({"quote": "close it"}))
        self.assertIsNone(self.run_engine().store.read_only_index()["active"])

    def test_with_two_active_branches_the_owner_names_one(self) -> None:
        self.drive(real=True)
        self.git(self.origin, "update-ref", STATE_REFS + "other", STATE_REFS + "main")
        checkout = self.clone("two")
        before = self.remote()
        with self.assertRaisesRegex(StateError, "repeat this command with --target BRANCH"):
            self.engine_in(checkout).status()
        self.assertTrue(self.engine_in(checkout).status("other").action)
        self.assertEqual(self.remote(), before)
        self.assertFalse((checkout / ".gvidanto").exists())
        with self.assertRaisesRegex(StateError, "no service branch gvidanto/_state/absent"):
            self.engine_in(checkout).status("absent")
        engine = self.engine_in(checkout)
        engine._discover_store(target="other")
        self.assertEqual(engine.store.branch, "gvidanto/_state/other")

    def test_a_start_that_stored_nothing_leaves_no_copy_behind(self) -> None:
        self.drive(real=True)
        self.close()
        checkout = self.clone("fails")
        before = self.remote()
        with mock.patch.object(BranchStore, "create", side_effect=StateError("the write failed")), \
                self.assertRaises(StateError):
            self.start_in(checkout, store="branch", plan_only=True)
        self.assertEqual(self.remote(), before)
        self.assertEqual(self.assert_stays_here(checkout, plan_only=True), "local")

    def test_with_two_active_branches_report_takes_the_branch_and_continue_says_what_to_do(self) -> None:
        self.drive(real=True)
        self.git(self.origin, "update-ref", STATE_REFS + "other", STATE_REFS + "main")
        checkout = self.clone("two reports")
        with self.assertRaisesRegex(StateError, "repeat this command with --target BRANCH"):
            self.engine_in(checkout).run_records()
        self.assertTrue(self.engine_in(checkout).run_records(target="other"))
        with self.assertRaises(GvidantoError) as caught:
            self.engine_in(checkout).continue_run()
        self.assertNotIn("repeat this command", str(caught.exception))
        self.assertIn("/gvidanto:resume", str(caught.exception))
        self.assertFalse((checkout / ".gvidanto").exists())
        self.assertEqual(build_parser().parse_args(["report", "--repo", ".", "--target", "main"]).target, "main")


class RefusedCommandTest(StorageScenario):
    """A command that is refused leaves no copy that would decide where later tasks may go."""

    COMMANDS = {
        "resume": lambda engine: engine.resume(),
        "pause": lambda engine: engine.pause(),
        "archive": lambda engine: engine.archive({"quote": "close it"}),
    }

    def assert_left_alone(self, checkout: Path, command: Any, code: str) -> None:
        before = self.remote()
        with self.assertRaises(GvidantoError) as caught:
            command(self.engine_in(checkout))
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertEqual(self.remote(), before)
        files = tree(checkout / ".gvidanto") if (checkout / ".gvidanto").exists() else []
        # Nothing of the store; run/ holds only what this session wrote about itself.
        self.assertEqual([name for name in files if not name.endswith("/") and not name.startswith("run/")], [])

    def test_refused_where_the_run_is_closed(self) -> None:
        self.drive(real=True)
        self.close()
        for name, command in self.COMMANDS.items():
            with self.subTest(command=name):
                checkout = self.clone(f"closed {name}")
                self.assert_left_alone(checkout, command, "NO_ACTIVE_RUN")
                self.assertEqual(self.assert_stays_here(checkout, plan_only=True), "local")

    def test_resume_refused_while_another_manager_holds_the_run(self) -> None:
        self.drive(real=True)
        checkout = self.clone("held")
        self.assert_left_alone(checkout, self.COMMANDS["resume"], "LEASE_HELD")
        self.clock.advance(3 * 3600)
        self.close()
        self.assertEqual(self.assert_stays_here(checkout, plan_only=True), "local")


if __name__ == "__main__":
    unittest.main()
