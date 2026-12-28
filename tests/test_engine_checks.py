"""Remote results at the merge gate and after the merge: workflows that do and do not apply (F01, F14, F15)."""

from __future__ import annotations

import dataclasses
import unittest
import unittest.mock
from typing import Any

import _support  # noqa: F401
from _engine_support import (  # noqa: F401 - setUpModule makes the shared sandbox
    APP, BYE, BYE_TEST, MergeScenario, plan_payload, report, setUpModule, survey_payload, write,
)
from _support import real_git

from gvidanto import engine as engine_module
from gvidanto import report as run_report
from gvidanto.blocks import BLOCKS
from gvidanto.errors import NotContinued, StateError
from gvidanto.gitio import Git

LINT = ".github/workflows/lint.yml"
ON_PULLS = "name: Lint\non: pull_request\njobs:\n  lint:\n    runs-on: ubuntu-latest\n"
CI, RELEASE = ".github/workflows/ci.yml", ".github/workflows/release.yml"
ON_TAGS = "name: Release\non:\n  push:\n    tags: ['v*']\njobs:\n  publish:\n    runs-on: ubuntu-latest\n"
ON_MAIN = "name: CI\non:\n  push:\n    branches: [main]\n  pull_request:\njobs:\n  test:\n    runs-on: ubuntu-latest\n"


def run(number: int, event: str, path: str = CI, **changes: Any) -> dict[str, Any]:
    return {"id": number, "workflow_id": 5, "path": path, "event": event, "status": "completed",
            "conclusion": "success", "name": "CI", "suite_id": number, **changes}


class WorkflowScenario(MergeScenario):
    def workflows(self, files: dict[str, str]) -> None:
        self.push_to_target(files)
        self.sim().set_repo(private=False)  # paid minutes are the subject of another test
        self.names = [text.split("\n", 1)[0].removeprefix("name: ") for text in files.values()]
        self.paths = list(files)

    def hold(self, more: Any = None) -> Any:
        def change(sim: Any, head: str) -> None:
            sim.set_repo(private=False)
            sim.set_automation(workflows=self.names, workflow_paths=self.paths)
            if more is not None:
                more(sim, head)
        return change


class ScopeAtTheGateTest(WorkflowScenario):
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
        self.assertTrue(result.action["reason"].startswith(BLOCKS["target_unconfirmed"].reason), result.action["reason"])
        self.assertEqual(list(result.action["inputs"]["answer_args"]), ["accept-unconfirmed"])


class ReviewedDefectsTest(WorkflowScenario):
    """The defects an independent review of this part found, each reproduced before it was fixed."""

    def add_ci(self, listed: dict[str, str] | None = None, **automation: Any) -> Any:
        """Phase P1 adds a workflow of its own; GitHub's list has only the ones of the target. To the gate."""
        if listed:
            self.push_to_target(listed)
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        self.sim().set_repo(private=False)
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST, CI: ON_MAIN})
        self.head = result.action["inputs"]["head_sha"]
        self.sim().set_automation(**automation)
        return result

    def reviewed(self, result: Any) -> Any:
        while result.action["action"] == "REVIEW":
            result = self.submit(result, report(result.action["inputs"]))
        return result

    def test_a_workflow_the_change_adds_is_waited_for_although_github_does_not_list_it(self) -> None:
        for listed, automation in (({}, {}), ({LINT: ON_PULLS}, {"workflows": ["Lint"], "workflow_paths": [LINT]})):
            with self.subTest(listed=list(listed)):
                self.setUp()
                result = self.add_ci(listed, **automation)
                lint = [run(70, "pull_request", LINT)] if listed else []
                if listed:
                    self.sim().set_check_runs(self.head, [{"name": "lint", "app_slug": "github-actions", "suite_id": 70}])
                    self.sim().set_workflow_runs(self.head, lint)
                result = self.reviewed(result)
                self.assertEqual((self.state()["wait"]["state"], self.merges()), ("WAIT_CHECKS", []), result.action)
                self.assertIn(CI, result.action["reason"])
                self.sim().set_workflow_runs(self.head, [*lint, run(71, "pull_request")])
                self.sim().set_check_runs(self.head, [{"name": "test", "app_slug": "github-actions", "suite_id": 71}])
                self.note(self.engine().resume())
                self.assertTrue(self.pulls()[0]["merged"])
                # The same holds for the merge commit: its tree has the workflow, and a push to main starts it.
                self.assertIn(CI, self.state()["wait"]["observation"])
                self.doCleanups()

    def test_a_workflow_that_is_switched_off_is_not_waited_for(self) -> None:
        result = self.reviewed(self.add_ci(disabled_paths=[CI]))
        self.assertEqual(result.action["reason"], engine_module.DONE_REASON)

    def test_the_workflows_github_runs_for_itself_do_not_hold_a_merge(self) -> None:
        self.push_to_target({RELEASE: ON_TAGS})
        self.names = ["Dependabot Updates", "pages-build-deployment", "Release"]
        self.paths = ["dynamic/dependabot/dependabot-updates", "dynamic/pages/pages-build-deployment", RELEASE]
        self.to_gate(self.hold())
        self.assertTrue(self.pulls()[0]["merged"], self.state()["wait"])

    def test_a_listed_workflow_whose_file_is_gone_everywhere_does_not_hold_a_merge(self) -> None:
        self.names, self.paths = ["Old"], [".github/workflows/old.yml"]
        self.to_gate(self.hold())
        self.assertTrue(self.pulls()[0]["merged"], self.state()["wait"])

    def test_the_default_branch_decides_about_pull_request_target(self) -> None:
        """The run aims at main and the default branch is another one: its file starts a run for the pull request."""
        other = self.base / "default"
        real_git(self.base, "clone", "--quiet", str(self.origin), str(other))
        real_git(other, "checkout", "--quiet", "-b", "trunk")
        write(other / CI, "name: CI\non: pull_request_target\njobs: {}\n")
        real_git(other, "add", "-A")
        real_git(other, "-c", "user.name=Someone", "-c", "user.email=someone@example.invalid", "commit", "--quiet",
                 "-m", "ci")
        real_git(other, "push", "--quiet", "origin", "trunk")
        self.names, self.paths = ["CI"], [CI]

        def hold(sim: Any, head: str) -> None:
            self.hold()(sim, head)
            sim.set_repo(default_branch="trunk")
            real_git(self.project, "fetch", "--quiet", "origin", "+refs/heads/trunk:refs/remotes/origin/trunk")

        result = self.to_gate(hold)
        self.assertEqual(self.state()["wait"]["state"], "WAIT_CHECKS", result.action)
        self.assertIn("expected for this commit and not started", result.action["reason"])

    # -- the checks of the target that never come ------------------------------------

    def merged_without_a_run(self, **request: Any) -> Any:
        """Merged; the workflow of the target never starts for the merge commit (``[skip ci]``, Actions off)."""
        self.workflows({CI: ON_MAIN})

        def green(sim: Any, head: str) -> None:
            sim.set_check_runs(head, [{"name": "test", "app_slug": "github-actions", "suite_id": 70}])
            sim.set_workflow_runs(head, [run(70, "pull_request")])

        result = self.to_gate(self.hold(green), **request)
        self.assertEqual((self.state()["wait"]["state"], self.record()["stage"]), ("WAIT_CHECKS", "POST_MERGE"))
        self.clock.advance(25 * 3600)
        return self.note(self.engine().resume()) if result else result

    def accept(self, result: Any) -> Any:
        self.assertEqual(list(result.action["inputs"]["answer_args"]), ["accept-unconfirmed"])
        args = result.action["inputs"]["answer_args"]["accept-unconfirmed"]
        return self.note(self.engine().answer("accept-unconfirmed", int(args[args.index("--revision") + 1]),
                                              {"quote": "I looked at main myself, go on."}))

    def test_checks_of_the_target_that_never_come_end_with_the_owners_answer(self) -> None:
        result = self.merged_without_a_run()
        stop = BLOCKS["target_unconfirmed"].reason
        self.assertTrue(result.action["reason"].startswith(stop), result.action["reason"])
        self.assertEqual(engine_module.answerable(self.state()), ("target_unconfirmed", "P1"))
        # A resume reads again and shows the same stop: no new day of waiting begins, and nothing is accepted.
        result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(stop), result.action["reason"])
        self.assertNotEqual(self.record()["stage"], "DONE")
        self.assert_refused(NotContinued, lambda: self.engine(session="wake-up-session").continue_run())
        for choice in ("fix", "stop-phase"):
            self.assert_refused(StateError, lambda: self.engine().answer(  # noqa: B023
                choice, self.state()["revision"], {"quote": "yes"}), "this stop takes accept-unconfirmed")
        result = self.accept(result)
        self.assertEqual(result.action["reason"], engine_module.DONE_REASON)
        (done,) = self.events("phase_done")
        self.assertEqual(done["target_checks"], "not_confirmed")
        self.assertEqual(self.events("post_merge_checked")[-1]["target_checks"]["outcome"], "not_confirmed")
        self.assertIn("target checks not confirmed", self.record()["post_merge"]["reason"])
        project = self.store().project_dir(self.state()["project_id"])
        self.assertIn("Target checks not confirmed", (project / "STATUS.md").read_text(encoding="utf-8"))
        (view,) = run_report.build(self.engine().run_records(), now=self.clock(), version="0")["runs"]
        self.assertFalse(view["phases"][0]["verified_merge"])

    def test_a_check_that_failed_is_never_accepted(self) -> None:
        result = self.merged_without_a_run()
        merge_sha = self.record()["merge"]["merge_sha"]
        self.sim().set_check_runs(merge_sha, [{"name": "test", "conclusion": "failure"}])
        result = self.accept(result)
        self.assertTrue(result.action["reason"].startswith(BLOCKS["target_checks_failed"].reason), result.action)
        self.assertNotIn("answer_args", result.action["inputs"])
        self.assertEqual(self.record()["stage"], "POST_MERGE")

    def test_a_result_that_came_meanwhile_counts_as_what_it_is(self) -> None:
        result = self.merged_without_a_run()
        self.sim().set_workflow_runs(self.record()["merge"]["merge_sha"], [run(80, "push")])
        self.sim().set_check_runs(self.record()["merge"]["merge_sha"], [{"name": "test"}])
        result = self.accept(result)
        self.assertEqual(result.action["reason"], engine_module.DONE_REASON)
        self.assertEqual(self.events("post_merge_checked")[-1]["target_checks"]["outcome"], "success")
        self.assertNotIn("target_checks", self.events("phase_done")[0])

    def test_a_run_that_requires_the_checks_of_the_target_is_told_what_to_do_and_offered_nothing(self) -> None:
        result = self.merged_without_a_run(target_checks="required")
        self.assertTrue(result.action["reason"].startswith(BLOCKS["wait_expired"].reason), result.action["reason"])
        self.assertIn("never goes on without one", result.action["inputs"]["recommendation"])
        self.assertNotIn("answer_args", result.action["inputs"])
        self.assert_refused(StateError, lambda: self.engine().answer(
            "accept-unconfirmed", self.state()["revision"], {"quote": "yes"}))


class PaidWorkflowOfTheChangeTest(MergeScenario):
    """F03: a workflow the change adds starts at the push, and on a private repository it may cost money."""

    def to_code(self, permissions: Any = None, text: str | None = None) -> Any:
        asked = permissions or self.rights
        result = self.start(text) if text is not None else self.start()
        result = self.answer(self.submit(result, survey_payload(permissions=asked)))
        return self.submit(self.submit(result, plan_payload(permissions=asked)), {})

    def publish(self, files: dict[str, str], **options: Any) -> Any:
        return self.implement(self.to_code(**options), {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST, **files})

    def assert_nothing_sent(self, result: Any, *parts: str) -> None:
        self.assertTrue(result.action["reason"].startswith(BLOCKS["paid_push"].reason), result.action["reason"])
        for part in parts:
            self.assertIn(part, result.action["reason"])
        self.assertEqual((self.state()["operations"], self.pulls()), ([], []))
        self.assertEqual([name for name in self.branches(self.origin) if name.startswith("gvidanto/")], [])

    def test_the_first_workflow_added_to_a_private_repository_needs_the_right_before_anything_is_sent(self) -> None:
        result = self.publish({CI: ON_MAIN})
        self.assert_nothing_sent(result, "the owner has not decided about it", f'"{CI}"')
        for part in ("close this run and start a new run that is given the right", "leaves the workflow file out"):
            self.assertIn(part, " ".join(result.action["inputs"]["recommendation"].split()))
        self.assertNotIn("renew_args", result.action["inputs"])

    def test_with_the_right_the_same_change_is_published(self) -> None:
        self.assertEqual(self.publish({CI: ON_MAIN}, permissions=(*self.rights, "paid")).action["action"], "REVIEW")

    def test_a_public_repository_and_a_workflow_that_starts_elsewhere_need_no_right(self) -> None:
        self.sim().set_repo(private=False)
        self.assertEqual(self.publish({CI: ON_MAIN}).action["action"], "REVIEW")
        self.doCleanups()
        self.setUp()
        self.assertEqual(self.publish({RELEASE: ON_TAGS}).action["action"], "REVIEW")

    def test_triggers_that_are_not_understood_and_a_tree_that_cannot_be_read_may_start_something(self) -> None:
        self.assert_nothing_sent(self.publish({CI: "name: CI\non: {push: {tags: ['v*']}}\n"}), f'"{CI}"')
        self.doCleanups()
        self.setUp()
        real = Git.read_raw

        def unread(git: Git, args: Any, **options: Any) -> Any:
            done = real(git, args, **options)
            return dataclasses.replace(done, returncode=128, stdout="") if args[0] == "ls-tree" else done

        with unittest.mock.patch.object(Git, "read_raw", unread):
            result = self.publish({})
        self.assert_nothing_sent(result, '".github/workflows"')

    def test_a_workflow_that_only_the_merge_starts_needs_the_right_at_the_gate(self) -> None:
        on_push_to_main = "name: CI\non:\n  push:\n    branches: [main]\njobs: {}\n"
        result = self.publish({CI: on_push_to_main})
        self.assertEqual(result.action["action"], "REVIEW", result.action["reason"])
        while result.action["action"] == "REVIEW":
            result = self.submit(result, report(result.action["inputs"]))
        self.assertIn("paid_ci_unapproved", result.action["reason"])
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))

    def test_the_right_is_asked_before_the_first_phase_when_the_task_speaks_of_workflow_files(self) -> None:
        text = "Add a farewell and a workflow file .github/workflows/ci.yml that runs the tests"
        for private, asked in ((True, True), (False, False)):
            with self.subTest(private=private):
                self.setUp()
                self.sim().set_repo(private=private)
                self.submit(self.start(text), survey_payload(permissions=self.rights))
                self.assertEqual("G-paid" in [item["id"] for item in self.state()["questions"]], asked)
                self.doCleanups()
        # Only the plan says it: the right is asked once the plan was shown, before anything is implemented.
        self.setUp()
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        plan = plan_payload(permissions=self.rights)
        plan["phases"][0]["title"] = "Say goodbye, checked by GitHub Actions"
        result = self.submit(self.submit(result, plan), {})
        self.assertEqual(result.action["action"], "ASK_OWNER", result.action)
        self.assertEqual([item["permission"] for item in result.action["inputs"]["questions"]], ["paid"])


if __name__ == "__main__":
    unittest.main()
