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
    APP,
    BYE,
    BYE_TEST,
    FlakyStore,
    Interrupted,
    Scenario,
    plan_payload,
    report,
    setUpModule,
    survey_payload,
    tree,
    write,
)

from gvidanto import workspace
from gvidanto.branchstore import BranchStore
from gvidanto.engine import Engine
from gvidanto.errors import GvidantoError, ProjectError, StateError

RIGHTS = ("push", "pull_request", "merge")
WRITES = ("create_pull", "update_pull", "create_comment", "merge_pull")

#: What a new request can ask for, as ``start`` receives it.
SIMULATE = {"simulate": True}
PLAN_ONLY = {"plan_only": True}
BOTH = {"simulate": True, "plan_only": True}
EXECUTE: dict[str, Any] = {}


class ModeScenario(Scenario):
    """Runs driven to a stage, and everything a new request could have changed."""

    push = True
    store_kind = "local"

    def setUp(self) -> None:
        super().setUp()
        self.sim_double = self.engine().github
        # ``origin`` is a directory on this machine: the check that it is the repository of the run is
        # stood in for, as in the other tests that push for a run against GitHub.
        patcher = mock.patch.object(Engine, "_push_target_problem", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(BranchStore, "_check_push_target", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_engine(self, **options: Any):
        return self.engine(github=self.sim_double, **options)

    def drive(self, *, real: bool, rights: Sequence[str] = RIGHTS) -> Any:
        """A run up to the Implementer's action; ``real`` makes it a run against GitHub."""
        request = {"store": self.store_kind} if self.store_kind == "branch" else {}
        result = self.answer(self.submit(self.start(**request), survey_payload(permissions=rights)))
        result = self.submit(result, plan_payload(permissions=rights))
        result = self.submit(result, {})
        self.assertEqual(result.action["action"], "IMPLEMENT", result.action)
        if real:
            self.make_real()
            result = self.note(self.run_engine().step())
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        write(Path(result.action["inputs"]["worktree"]) / "tests" / "test_bye.py", BYE_TEST)
        return result

    def make_real(self) -> None:
        """The stored run becomes one against a repository on GitHub, rights included."""
        self.sim_double.set_repo(full_name="example/reports")
        store = self.engine().store
        state = store.load(str(store.active_project()))
        state["repo"].update(backend="rest", host="github.com", slug="example/reports")
        for grant in state["grants"]:
            grant["scope"]["repo"] = "example/reports"
        store.save(state, expected_revision=state["revision"])

    def hand_in(self, result: Any, **options: Any) -> Any:
        action = result.action
        return self.run_engine(**options).submit(action["action"], action["expected_revision"], '{"summary": "bye"}')

    # -- interruptions -----------------------------------------------------------

    def interrupt_by_save(self, result: Any, number: int) -> None:
        """Die at the n-th save after the Implementer's result came in."""
        with self.assertRaises(Interrupted):
            self.hand_in(result, store=FlakyStore(self.root, self.clock, fail_on=number))

    def interrupt_at(self, result: Any, target: Any, name: str) -> None:
        """Die where ``name`` of ``target`` would be called."""
        with mock.patch.object(target, name, side_effect=Interrupted(name)), self.assertRaises(Interrupted):
            self.hand_in(result)

    # -- what may not change -------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        return {
            "origin": self.git(self.origin, "for-each-ref"),
            "pulls": self.pulls(),
            "writes": [name for name, _ in self.sim_double.calls if name in WRITES],
            "pushes": [call for call in self.runner.calls if "push" in call],
            "run files": tree(self.root),
            "worktrees": self.worktrees(),
            "product": self.product(),
            "branches": real_git(self.project, "for-each-ref", "refs/heads"),
        }

    def assert_nothing_happens(self, mode: dict[str, Any], *, refused: bool) -> None:
        """``start`` with ``mode`` writes nothing; it refuses, or it only shows the run."""
        before = self.snapshot()
        request = {"text": "Add something else", "store": self.store_kind, **mode}
        push = self.push and request.get("simulate", False)
        error = result = None
        try:
            result = self.run_engine().start(request, local_remote_push=push)
        except GvidantoError as caught:
            error = caught
        after = self.snapshot()
        for key, value in before.items():
            self.assertEqual(after[key], value, f"start {mode} changed: {key}")
        if refused:
            self.assertIsNotNone(error, f"start {mode} was not refused: {result and result.action}")
            self.assertEqual(error.code, "RUN_CONFLICT", str(error))
            for part in ("Nothing was", "/gvidanto:resume", "closed"):
                self.assertIn(part, str(error))
            # Every difference is named where the command line reads it.
            named = " ".join(getattr(error, "problems", []))
            run = self.engine().store.read_only_load(self.engine().store.read_only_index()["active"])
            if mode.get("simulate", False) != (run["repo"]["backend"] == "sim"):
                self.assertIn("simulation:", named)
            if mode.get("plan_only", False) != run["request"]["plan_only"]:
                self.assertIn("plan only:", named)
            self.assertTrue(named, str(error))
            # A branch checkout refuses a simulation even after the run is closed: closing is not offered for one.
            if self.store_kind == "branch" and mode.get("simulate"):
                self.assertIn("separate clone", str(error))
                self.assertIn("does not need to be closed", str(error))
        else:
            self.assertIsNone(error, str(error))
            self.assertEqual(result.action["action"], "NONE", result.action)
            self.assertTrue(result.action["inputs"]["resumed_existing"])
            self.assertIn("/gvidanto:resume", result.text)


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
        """The checkout knows its branch and nothing more: no run file, nothing Git would offer to commit."""
        self.assertEqual(self.git(self.origin, "for-each-ref"), origin)
        self.assertEqual(real_git(clone, "status", "--porcelain", "-uall"), "")
        self.assertTrue((clone / ".gvidanto" / "branch-store.json").is_file())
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

    def test_with_several_service_branches_a_start_that_names_one_lets_resume_find_it(self) -> None:
        self.drive(real=True)
        self.git(self.origin, "update-ref", "refs/heads/gvidanto/_state/other", "refs/heads/gvidanto/_state/main")
        clone = self.fresh_clone()
        with self.assertRaisesRegex(StateError, "several service branches.*--store-branch --target BRANCH followed by"):
            self.engine_at(clone).resume()
        origin = self.git(self.origin, "for-each-ref")
        result = self.start_in(clone, target="main")
        self.assertTrue(result.action["inputs"]["resumed_existing"])
        self.assert_only_noted(clone, origin)
        self.assertIsNotNone(self.engine_at(clone).store.read_only_index()["active"])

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
                with self.assertRaisesRegex(ProjectError, "pushes nothing"):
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
                self.run_engine().start({"text": "The next task"})
        self.assertEqual(self.git(self.origin, "for-each-ref"), before)


def report_text(inputs: dict[str, Any]) -> str:
    import json

    return json.dumps(report(inputs, "PASS"))


if __name__ == "__main__":
    unittest.main()
