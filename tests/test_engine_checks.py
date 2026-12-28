"""Remote results at the merge gate and after the merge: workflows that do and do not apply (F01, F14, F15)."""

from __future__ import annotations

import unittest
import unittest.mock
from typing import Any

import _support  # noqa: F401
from _engine_support import MergeScenario, setUpModule  # noqa: F401 - the shared sandbox of the engine tests

from gvidanto import engine as engine_module
from gvidanto.blocks import BLOCKS

CI, RELEASE = ".github/workflows/ci.yml", ".github/workflows/release.yml"
ON_TAGS = "name: Release\non:\n  push:\n    tags: ['v*']\njobs:\n  publish:\n    runs-on: ubuntu-latest\n"
ON_MAIN = "name: CI\non:\n  push:\n    branches: [main]\n  pull_request:\njobs:\n  test:\n    runs-on: ubuntu-latest\n"


def run(number: int, event: str, path: str = CI, **changes: Any) -> dict[str, Any]:
    return {"id": number, "workflow_id": 5, "path": path, "event": event, "status": "completed",
            "conclusion": "success", "name": "CI", "suite_id": number, **changes}


class ScopeAtTheGateTest(MergeScenario):
    def workflows(self, files: dict[str, str]) -> None:
        self.push_to_target(files)
        self.names = [text.split("\n", 1)[0].removeprefix("name: ") for text in files.values()]
        self.paths = list(files)

    def hold(self, more: Any = None) -> Any:
        def change(sim: Any, head: str) -> None:
            sim.set_repo(private=False)
            sim.set_automation(workflows=self.names, workflow_paths=self.paths)
            if more is not None:
                more(sim, head)
        return change

    def test_a_workflow_for_tags_only_does_not_hold_a_merge_with_agreed_local_checks(self) -> None:
        self.workflows({RELEASE: ON_TAGS})
        result = self.to_gate(self.hold())
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON))
        notes = " ".join(self.events("gate_checked")[-1]["notes"])
        self.assertIn('no workflow runs for this commit, by their own triggers: "Release"', notes)
        self.assertEqual(self.events("post_merge_checked")[-1]["target_checks"]["outcome"], "not_applicable")

    def test_a_workflow_whose_triggers_are_not_understood_is_not_set_aside(self) -> None:
        self.workflows({RELEASE: "name: Release\non: {push: {tags: ['v*']}}\n"})
        result = self.to_gate(self.hold())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["gate_refused"].reason), result.action["reason"])
        self.assertIn('ci_not_reported', result.action["reason"])
        self.assertEqual(self.merges(), [])

    def test_a_required_check_nobody_reports_is_missing_also_when_no_workflow_applies(self) -> None:
        self.workflows({RELEASE: ON_TAGS})
        result = self.to_gate(self.hold(lambda sim, head: sim.set_rules("main", required_checks=[{"context": "tests"}])))
        self.assertIn("ci_required_missing", result.action["reason"])
        self.assertEqual(self.state()["wait"]["state"], "WAIT_CHECKS")

    def test_the_run_of_the_pull_request_is_awaited_and_then_the_one_of_the_target(self) -> None:
        self.workflows({CI: ON_MAIN})
        result = self.to_gate(self.hold(lambda sim, head: sim.set_check_runs(head, [{"name": "lint", "app_id": 9}])))
        self.assertEqual(self.state()["wait"]["state"], "WAIT_CHECKS")
        self.assertIn("expected for this commit and not started", result.action["reason"])
        # The build is green and a job that waits for it has no check run yet: the workflow still runs.
        sim, head = self.sim(), self.inputs["head_sha"]
        build = {"name": "build", "app_slug": "github-actions", "app_id": 15368, "suite_id": 70}
        sim.set_check_runs(head, [build])
        sim.set_workflow_runs(head, [run(70, "pull_request", status="in_progress", conclusion=None)])
        result = self.note(self.engine().resume())
        self.assertEqual(self.state()["wait"]["state"], "WAIT_CHECKS")
        self.assertEqual(self.merges(), [])
        sim.set_check_runs(head, [build, {**build, "name": "package"}])
        sim.set_workflow_runs(head, [run(70, "pull_request")])
        result = self.note(self.engine().resume())
        # Merged; a push to main starts the same workflow, so the merge commit has to be reported on.
        self.assertEqual([entry["status"] for entry in self.merges()], ["done"])
        self.assertTrue(result.action["reason"].startswith(BLOCKS["target_checks_wait"].reason), result.action["reason"])
        merge_sha = self.record()["merge"]["merge_sha"]
        self.sim().set_workflow_runs(merge_sha, [run(71, "push")])
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["reason"], engine_module.DONE_REASON)

    def test_two_results_of_one_name_stop_at_the_gate_and_after_the_merge(self) -> None:
        both = [{"name": "tests", "conclusion": "failure"}, {"name": "tests"}]
        self.workflows({RELEASE: ON_TAGS})
        result = self.to_gate(self.hold(lambda sim, head: sim.set_check_runs(head, both)))
        self.assertIn("ci_ambiguous", result.action["reason"])
        self.assertEqual(self.merges(), [])
        real = engine_module.Engine._merge

        def merge_then(engine: Any, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            self.sim().set_check_runs(self.git(self.origin, "rev-parse", "refs/heads/main").strip(), both)
            return events

        self.sim().set_check_runs(self.inputs["head_sha"], both[1:])
        with unittest.mock.patch.object(engine_module.Engine, "_merge", merge_then):
            result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["target_checks_unclear"].reason), result.action["reason"])


if __name__ == "__main__":
    unittest.main()
