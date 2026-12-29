"""A new request never continues an existing run, and never in another mode than the run was started in.

``start`` in a project that has a run only shows it, or refuses a request
that asks for another mode. Every test compares everything a step could
write: the remote's refs, the pull requests, the writes sent to the
simulator, the pushes, and the files of the run and of the project.

The scenarios and their doubles are in ``_engine_support``. A "real" run is
a run whose stored backend is GitHub, with the simulator standing in for it,
as in the other engine tests.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any, Sequence
from unittest import mock

from _support import real_git
from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    Interrupted,
    ModeScenario,
    RIGHTS,
    SIMULATE,
    PLAN_ONLY,
    BOTH,
    EXECUTE,
    plan_payload,
    report_text,
    setUpModule,
    survey_payload,
    write,
)

from gvidanto import outbound, workspace
from gvidanto.branchstore import BranchStore
from gvidanto.engine import Engine
from gvidanto.errors import GvidantoError, ProjectError, StateError

class RealRunTest(ModeScenario):
    """An interrupted real run with its rights, and a new request in every mode."""

    def check(self, *, complete: bool = True) -> None:
        for mode in (SIMULATE, PLAN_ONLY, BOTH):
            with self.subTest(mode=mode):
                self.assert_nothing_happens(mode, refused=True)
        with self.subTest(mode="execute"):
            # A compatible request is not a decision to resume either.
            self.assert_nothing_happens(EXECUTE, refused=False)
        if complete:
            # The explicit decision: the run goes on where it was, and nothing is doubled.
            result = self.note(self.run_engine().resume())
            self.assertEqual(result.action["action"], "REVIEW", result.action)
            self.assertEqual(len(self.pulls()), 1)

    def test_interrupted_before_the_result_is_committed(self) -> None:
        result = self.drive(real=True)
        self.check(complete=False)
        self.assertEqual(self.hand_in(result).action["action"], "REVIEW")

    def test_interrupted_verification(self) -> None:
        self.interrupt_by_save(self.drive(real=True), 2)
        self.check()

    def test_pending_push_not_yet_intended(self) -> None:
        self.interrupt_by_save(self.drive(real=True), 3)
        refs = self.git(self.origin, "for-each-ref", "--format=%(refname)").split()
        self.assertFalse([ref for ref in refs if ref.startswith("refs/heads/gvidanto/demo")], refs)  # no phase branch
        self.check()

    def test_pending_push_intended(self) -> None:
        self.interrupt_at(self.drive(real=True), workspace, "push_commit")
        self.check()

    def test_pending_pull_request_not_yet_intended(self) -> None:
        self.interrupt_by_save(self.drive(real=True), 4)
        self.assertEqual(self.pulls(), [])
        self.check()

    def test_pending_pull_request_intended(self) -> None:
        self.interrupt_at(self.drive(real=True), self.sim_double, "create_pull")
        self.clock.advance(outbound.SETTLE_SECONDS)  # GitHub is through with a request that left (D-184)
        self.check()

    def test_pending_merge(self) -> None:
        result = self.hand_in(self.drive(real=True))
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        with mock.patch.object(self.sim_double, "merge_pull", side_effect=Interrupted("merge")), \
                self.assertRaises(Interrupted):
            self.run_engine().submit("REVIEW", result.action["expected_revision"],
                                     report_text(result.action["inputs"]))
        self.check(complete=False)
        self.assertEqual(self.pulls()[0]["state"], "open")
        self.clock.advance(outbound.SETTLE_SECONDS)
        self.note(self.run_engine().resume())
        self.assertTrue(self.pulls()[0]["merged"])


class SimulatedRunTest(ModeScenario):
    """A simulation is never turned into a real run by a later request."""

    def test_a_real_execution_request_is_refused(self) -> None:
        self.interrupt_by_save(self.drive(real=False), 3)
        for mode in (EXECUTE, PLAN_ONLY, BOTH):
            with self.subTest(mode=mode):
                self.assert_nothing_happens(mode, refused=True)
        self.assert_nothing_happens(SIMULATE, refused=False)
        self.assertEqual(self.note(self.run_engine().resume()).action["action"], "REVIEW")


class PlanOnlyRunTest(ModeScenario):
    """A plan that was only asked for is not carried out by a later request."""

    def planned(self) -> Any:
        result = self.answer(self.submit(self.start(plan_only=True), survey_payload(permissions=RIGHTS)))
        result = self.submit(result, plan_payload(permissions=RIGHTS))
        return self.submit(result, {})

    def test_while_the_plan_is_prepared(self) -> None:
        self.start(plan_only=True)
        self.assert_nothing_happens(SIMULATE, refused=True)
        self.assert_nothing_happens(BOTH, refused=False)

    def test_while_the_plan_waits_for_an_order(self) -> None:
        self.planned()
        self.assert_nothing_happens(SIMULATE, refused=True)
        self.assert_nothing_happens(BOTH, refused=False)

    def test_after_the_order_a_plan_only_request_is_refused(self) -> None:
        self.planned()
        self.run_engine().order_execute('{"quote": "carry it out"}')
        self.assert_nothing_happens(BOTH, refused=True)
        self.assert_nothing_happens(SIMULATE, refused=False)


class BranchRunTest(RealRunTest):
    """The same for a run that is kept on its service branch."""

    store_kind = "branch"

    def interrupt_by_save(self, result: Any, number: int) -> None:
        real = BranchStore.save
        saves = []

        def save(store: Any, state: Any, **options: Any) -> Any:
            saves.append(1)
            if len(saves) == number:
                raise Interrupted("save")
            return real(store, state, **options)

        with mock.patch.object(BranchStore, "save", save), self.assertRaises(Interrupted):
            self.hand_in(result)

    def fresh_clone(self) -> Path:
        clone = self.base / "fresh clone"
        real_git(self.base, "clone", "--quiet", str(self.origin), str(clone))
        real_git(clone, "config", "user.name", "Test")
        real_git(clone, "config", "user.email", "test@example.invalid")
        self.clock.advance(3 * 3600)  # the lease of the session that started the run has ended
        return clone

    def engine_at(self, clone: Path) -> Engine:
        return Engine(clone, clock=self.clock, ids=self.ids, plugin_root=self.run_engine().plugin_root,
                      runner=self.runner, github=self.sim_double)

    def start_in(self, clone: Path, **request: Any) -> Any:
        """``start --store-branch`` as the skill hands it in: the request is a file in the run directory."""
        write(clone / ".gvidanto" / "run" / "inbox" / "request.json", "{}")
        asked = {"text": "Add something else", "store": "branch", **request}
        if asked.get("simulate"):
            return self.engine_at(clone).start(asked, local_remote_push=True)
        # A real request: the origin of the test is a directory, so the GitHub repository is stood in for.
        with mock.patch.object(Engine, "_backend", return_value=("github.com", "example/reports", "rest", True)):
            return self.engine_at(clone).start(asked)

    def assert_only_noted(self, clone: Path, origin: str) -> None:
        """Nothing of the branch is kept here: no marker, no run file, nothing Git would offer to commit."""
        self.assertEqual(self.git(self.origin, "for-each-ref"), origin)
        self.assertEqual(real_git(clone, "status", "--porcelain", "-uall"), "")
        self.assertFalse((clone / ".gvidanto" / "branch-store.json").exists())
        self.assertFalse((clone / ".gvidanto" / "gvidanto.json").exists())
        self.assertFalse((clone / ".gvidanto" / "projects").exists())

    def test_a_fresh_checkout_changes_no_run(self) -> None:
        self.drive(real=True)
        clone = self.fresh_clone()
        origin = self.git(self.origin, "for-each-ref")
        with self.assertRaises(StateError) as caught:
            self.start_in(clone, simulate=True)
        self.assertEqual(caught.exception.code, "RUN_CONFLICT", str(caught.exception))
        self.assert_only_noted(clone, origin)

    def test_the_run_a_conflict_found_can_be_closed_from_that_checkout(self) -> None:
        self.drive(real=True)
        clone = self.fresh_clone()
        with self.assertRaises(StateError):
            self.start_in(clone, plan_only=True)
        self.assertTrue(self.engine_at(clone).archive({"quote": "close it"}))

    def test_with_several_service_branches_the_owner_names_the_one_meant(self) -> None:
        self.drive(real=True)
        self.git(self.origin, "update-ref", "refs/heads/gvidanto/_state/other", "refs/heads/gvidanto/_state/main")
        clone = self.fresh_clone()
        with self.assertRaisesRegex(StateError, "several service branches.*--target BRANCH"):
            self.engine_at(clone).resume()
        origin = self.git(self.origin, "for-each-ref")
        result = self.start_in(clone, target="main")
        self.assertTrue(result.action["inputs"]["resumed_existing"])
        self.assert_only_noted(clone, origin)

    def test_a_branch_whose_run_is_closed_is_not_a_choice(self) -> None:
        """Only an active run can be resumed: the branch a closed run left behind is passed over."""
        self.drive(real=True)
        state = self.git(self.origin, "rev-parse", "refs/heads/gvidanto/_state/main").strip()
        self.run_engine().archive({"quote": "close it"})
        closed = self.git(self.origin, "rev-parse", "refs/heads/gvidanto/_state/main").strip()
        self.git(self.origin, "update-ref", "refs/heads/gvidanto/_state/other", state)
        clone = self.fresh_clone()
        engine = self.engine_at(clone)
        engine._discover_store(read_only=True)
        self.assertEqual(engine.store.branch, "gvidanto/_state/other")  # the one that still holds a run
        self.git(self.origin, "update-ref", "refs/heads/gvidanto/_state/other", closed)
        engine = self.engine_at(clone)
        engine._discover_store(read_only=True)
        self.assertNotIsInstance(engine.store, BranchStore)  # no active run anywhere

    def test_after_the_run_is_closed_a_simulation_writes_nothing_to_the_service_branch(self) -> None:
        self.drive(real=True)
        self.run_engine().archive({"quote": "close it"})
        for mode in (SIMULATE, BOTH):
            with self.subTest(mode=mode):
                before = self.snapshot()
                with self.assertRaisesRegex(StateError, "separate clone"):
                    self.run_engine().start({"text": "Try it in a simulation", **mode})
                after = self.snapshot()
                for key in ("origin", "pulls", "writes", "pushes", "run files", "worktrees", "product", "branches"):
                    self.assertEqual(after[key], before[key], f"start {mode} changed: {key}")

    def test_a_new_run_on_a_remembered_branch_passes_the_same_checks(self) -> None:
        self.drive(real=True)
        self.run_engine().archive({"quote": "close it"})
        before = self.git(self.origin, "for-each-ref")
        self.sim_double.set_repo(full_name="example/reports", private=False)
        with mock.patch.object(Engine, "_backend", return_value=("github.com", "example/reports", "rest", True)):
            with self.assertRaisesRegex(ProjectError, "public"):
                self.run_engine().start({"text": "The next task", "store": "branch"})
        self.assertEqual(self.git(self.origin, "for-each-ref"), before)


if __name__ == "__main__":
    unittest.main()
