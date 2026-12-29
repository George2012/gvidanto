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
from gvidanto import merging
from gvidanto import report as run_report
from gvidanto.blocks import BLOCKS
from gvidanto.engine import Engine
from gvidanto.errors import NotContinued, ServerError, StateError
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
        self.assertTrue(result.action["reason"].startswith(BLOCKS["checks_unreported"].reason), result.action["reason"])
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
        # The records follow what was seen, not that an answer exists.
        project = self.store().project_dir(self.state()["project_id"])
        self.assertNotIn("not confirmed", (project / "STATUS.md").read_text(encoding="utf-8"))
        (view,) = run_report.build(self.engine().run_records(), now=self.clock(), version="0")["runs"]
        self.assertTrue(view["phases"][0]["verified_merge"])

    def test_the_answer_counts_for_one_look_and_dies_with_every_later_stop(self) -> None:
        result = self.merged_without_a_run()
        merge_sha = self.record()["merge"]["merge_sha"]
        self.sim().set_workflow_runs(merge_sha, [run(80, "push", conclusion="failure")])
        result = self.accept(result)
        self.assertTrue(result.action["reason"].startswith(BLOCKS["target_checks_failed"].reason), result.action)
        self.assertIsNone(self.record()["accepted"])
        # The owner runs the check again; a plain resume while it runs must not find the old answer.
        self.sim().set_workflow_runs(merge_sha, [run(80, "push", status="in_progress", conclusion=None)])
        result = self.note(self.engine().resume())
        self.assertEqual(self.record()["stage"], "POST_MERGE", result.action)
        self.assertEqual(self.events("phase_done"), [])

    def test_an_answer_about_other_facts_or_after_an_outage_is_asked_for_again(self) -> None:
        stop = BLOCKS["target_unconfirmed"].reason
        result = self.merged_without_a_run()
        merge_sha = self.record()["merge"]["merge_sha"]
        self.sim().set_workflow_runs(merge_sha, [run(80, "push", status="in_progress", conclusion=None)])
        result = self.accept(result)  # it was given for a run that had not started
        self.assertTrue(result.action["reason"].startswith(stop), result.action["reason"])
        engine = self.engine()
        engine.github.fail("get_pull", ServerError("bad gateway"))
        args = result.action["inputs"]["answer_args"]["accept-unconfirmed"]
        result = self.note(engine.answer("accept-unconfirmed", int(args[args.index("--revision") + 1]), {"quote": "yes"}))
        self.assertIn("bad gateway", result.action["reason"])
        result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(stop), result.action["reason"])
        self.assertEqual(self.record()["stage"], "POST_MERGE")

    def test_a_contradiction_on_the_merge_commit_is_part_of_what_the_owner_answers(self) -> None:
        result = self.merged_without_a_run()
        both = [{"name": "tests", "conclusion": "failure"}, {"name": "tests"}]
        self.sim().set_check_runs(self.record()["merge"]["merge_sha"], both)
        result = self.accept(result)  # given before the contradiction was there
        self.assertTrue(result.action["reason"].startswith(BLOCKS["target_unconfirmed"].reason), result.action["reason"])
        self.assertIn('"tests" failed and passed', result.action["reason"])
        self.assertEqual(self.record()["stage"], "POST_MERGE")
        self.accept(result)
        self.assertIn('"tests" failed and passed', self.events("post_merge_checked")[-1]["target_checks"]["reason"])

    def test_a_run_that_requires_the_checks_of_the_target_is_told_what_to_do_and_offered_nothing(self) -> None:
        result = self.merged_without_a_run(target_checks="required")
        self.assertTrue(result.action["reason"].startswith(BLOCKS["wait_expired"].reason), result.action["reason"])
        self.assertIn("never goes on without one", result.action["inputs"]["recommendation"])
        self.assertNotIn("answer_args", result.action["inputs"])
        self.assert_refused(StateError, lambda: self.engine().answer(
            "accept-unconfirmed", self.state()["revision"], {"quote": "yes"}))


class NoRunsAtAllTest(WorkflowScenario):
    """Workflow files on the target, and GitHub runs none of them: a fork, or Actions switched off."""

    def silent(self, hold: Any = None, listed: bool = False, **request: Any) -> Any:
        self.workflows({CI: ON_MAIN})

        def nothing(sim: Any, head: str) -> None:
            sim.set_automation(**({"workflows": ["CI"], "workflow_paths": [CI]} if listed else {}))
            if hold is not None:
                hold(sim, head)

        return self.to_gate(nothing, **request)

    def assert_offered(self, result: Any) -> None:
        self.assertTrue(result.action["reason"].startswith(BLOCKS["checks_unreported"].reason), result.action["reason"])
        self.assertEqual(list(result.action["inputs"]["answer_args"]), ["accept-unreported"])
        self.assertIn("merge the pull request yourself at the reviewed head", result.action["inputs"]["recommendation"])

    def accept(self, result: Any, engine: Any = None) -> Any:
        args = result.action["inputs"]["answer_args"]["accept-unreported"]
        return self.note((engine or self.engine()).answer(
            "accept-unreported", int(args[args.index("--revision") + 1]), {"quote": "There is no CI here, merge it."}))

    def test_silence_is_never_accepted_for_code_that_only_a_remote_result_could_check(self) -> None:
        """F06 beside F14: the module read the documents of the phase, and no command ran on its code."""
        with unittest.mock.patch.object(merging, "awaits_remote", return_value=True):
            result = self.silent()
            self.assertIn("ci_not_reported", result.action["reason"])
            self.assertNotIn("answer_args", result.action["inputs"])
        self.assertEqual(self.merges(), [])

    def test_a_file_github_never_listed_is_not_waited_for_and_the_owner_decides_once(self) -> None:
        result = self.silent()
        self.assert_offered(result)
        self.assert_offered(self.note(self.engine().resume()))
        self.assertEqual(self.merges(), [])
        self.assert_refused(NotContinued, lambda: self.engine(session="wake-up-session").continue_run())
        result = self.accept(self.note(self.engine().step()))
        self.assertTrue(self.pulls()[0]["merged"], result.action)
        self.assertEqual(result.action["reason"], engine_module.DONE_REASON)
        self.assertEqual((self.record()["merge"]["accepted"], self.record()["accepted"]), (1, None))
        self.assertEqual(self.events("gate_checked")[-1]["accepted"], 1)
        project = self.store().project_dir(self.state()["project_id"])
        self.assertIn("Merged without a remote result", (project / "STATUS.md").read_text(encoding="utf-8"))

    def test_the_answer_counts_for_one_look_only(self) -> None:
        head = lambda: self.inputs["head_sha"]  # noqa: E731
        result = self.silent()
        self.sim().set_check_runs(head(), [{"name": "test", "conclusion": "failure"}])
        result = self.accept(result)
        self.assertIn("ci_failure", result.action["reason"])
        self.sim().set_check_runs(head(), [])
        result = self.note(self.engine().resume())
        self.assert_offered(result)
        self.assertEqual((self.merges(), self.pulls()[0]["merged"]), ([], False))
        # What fails between the answered look and the request stops the request as well.
        real = Engine._last_look

        def fails(engine: Engine, *args: Any) -> Any:
            self.sim().set_check_runs(head(), [{"name": "test", "conclusion": "failure"}])
            return real(engine, *args)

        with unittest.mock.patch.object(Engine, "_last_look", fails):
            result = self.accept(result)
        self.assertFalse(self.pulls()[0]["merged"])
        self.sim().set_check_runs(head(), [])
        self.assert_offered(self.note(self.engine().resume()))

    def test_a_listed_workflow_that_never_starts_is_offered_after_the_wait_and_no_second_wait_begins(self) -> None:
        self.silent(listed=True)
        self.assertEqual(self.state()["wait"]["state"], "WAIT_CHECKS")
        self.clock.advance(25 * 3600)
        result = self.note(self.engine().resume())
        self.assert_offered(result)
        self.assert_offered(self.note(self.engine().resume()))
        self.accept(self.note(self.engine().step()))
        self.assertTrue(self.pulls()[0]["merged"])

    def test_nothing_is_offered_where_a_result_is_asked_for_or_something_runs(self) -> None:
        required = lambda sim, head: sim.set_rules("main", required_checks=[{"context": "test"}])  # noqa: E731
        running = lambda sim, head: sim.set_check_runs(  # noqa: E731
            head, [{"name": "other", "status": "in_progress", "conclusion": None}])
        cases: list[Any] = [(required, {}), (running, {}), (None, {"target_checks": "required"})]
        for hold, request in cases:
            with self.subTest(hold=hold, request=request):
                self.setUp()
                result = self.silent(hold, **request)
                self.assertNotIn("answer_args", result.action["inputs"])
                self.clock.advance(25 * 3600)
                result = self.note(self.engine().resume())
                self.assertNotIn("answer_args", result.action["inputs"])
                self.assertIn("merge the pull request yourself at the reviewed head",
                              result.action["inputs"]["recommendation"])
                self.assertEqual(self.merges(), [])
                self.doCleanups()

    def test_a_contradiction_is_named_and_never_set_aside_as_silence(self) -> None:
        both = [{"name": "tests", "conclusion": "failure"}, {"name": "tests"}]
        result = self.silent(lambda sim, head: sim.set_check_runs(head, both), listed=True)
        for _ in range(2):
            self.assertIn("ci_ambiguous", result.action["reason"])
            for part in ('"tests" failed and passed', f'not started: "{CI}"'):
                self.assertIn(part, result.action["reason"])
            self.assertNotIn("answer_args", result.action["inputs"])
            self.clock.advance(25 * 3600)
            result = self.note(self.engine().resume())
        # An answer given before the contradiction showed up does not cover it.
        self.sim().set_check_runs(self.inputs["head_sha"], [])
        result = self.note(self.engine().resume())
        if self.state()["wait"]["state"] == "WAIT_CHECKS":
            self.clock.advance(25 * 3600)
            result = self.note(self.engine().resume())
        self.assert_offered(result)
        self.sim().set_check_runs(self.inputs["head_sha"], both)
        result = self.accept(result)
        self.assertIn("ci_ambiguous", result.action["reason"])
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))

    def test_an_outage_at_the_deadline_begins_no_second_wait(self) -> None:
        self.silent(listed=True)
        self.clock.advance(25 * 3600)
        engine = self.engine()
        engine.github.fail("list_check_runs", ServerError("bad gateway"))
        result = self.note(engine.resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["wait_expired"].reason), result.action["reason"])
        self.assert_offered(self.note(self.engine().resume()))

    def test_a_result_that_came_before_the_request_takes_the_place_of_the_answer(self) -> None:
        result, real = self.silent(), Engine._last_look

        def green(engine: Engine, *args: Any) -> Any:
            self.sim().set_check_runs(self.inputs["head_sha"], [{"name": "test"}])
            return real(engine, *args)

        with unittest.mock.patch.object(Engine, "_last_look", green):
            self.accept(result)
        self.assertTrue(self.pulls()[0]["merged"])
        self.assertIsNone(self.record()["merge"]["accepted"])

    def test_the_answer_names_the_reviewed_head(self) -> None:
        result = self.silent()

        class Died(BaseException):
            pass

        with unittest.mock.patch.object(Engine, "_step", side_effect=Died), self.assertRaises(Died):
            self.accept(result)
        self.assertEqual(self.record()["accepted"],
                         {"stop": "checks_unreported", "n": 1, "head": self.inputs["head_sha"]})
        state = self.state()
        state["execution"]["phases"]["P1"]["accepted"]["head"] = "a" * 40
        self.store().save(state, expected_revision=state["revision"])
        self.assert_offered(self.note(self.engine().step()))
        self.assertEqual(self.merges(), [])

    def test_a_merge_by_hand_at_the_reviewed_head_is_taken_over(self) -> None:
        self.silent()
        self.sim().merge_pull(1, sha=self.inputs["head_sha"], method="squash")
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["reason"], engine_module.DONE_REASON)
        self.assertTrue(self.record()["merge"]["external"])

    def test_actions_that_github_says_are_switched_off_run_nothing_and_cost_nothing(self) -> None:
        self.push_to_target({CI: ON_MAIN})
        self.sim().set_automation(workflows=["CI"], workflow_paths=[CI], actions_enabled=False)
        result = self.to_gate()  # a private repository, without the right for paid resources
        self.assertEqual(result.action["reason"], engine_module.DONE_REASON)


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

        started = self.to_code()
        with unittest.mock.patch.object(Git, "read_raw", unread):
            result = self.implement(started, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.assert_nothing_sent(result, '".github/workflows"')

    def test_a_workflow_that_only_the_merge_or_what_follows_starts_needs_the_right_at_the_gate(self) -> None:
        cases = {
            "push to the target": "on:\n  push:\n    branches: [main]\n",
            "closing the pull request": "on:\n  pull_request:\n    types: [closed]\n",
            "schedule": "on:\n  schedule:\n    - cron: '*/5 * * * *'\n",
            "tags": ON_TAGS, "by hand": "on: workflow_dispatch\n",
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                self.setUp()
                result = self.publish({CI: text})
                self.assertEqual(result.action["action"], "REVIEW", result.action["reason"])
                while result.action["action"] == "REVIEW":
                    result = self.submit(result, report(result.action["inputs"]))
                self.assertEqual("paid_ci_unapproved" in result.action["reason"], name != "by hand", result.action)
                self.assertEqual(self.pulls()[0]["merged"], name == "by hand")
                self.doCleanups()

    def test_workflow_files_that_are_on_the_target_already_are_asked_about_early(self) -> None:
        for files, listing, asked in (
            ({CI: ON_MAIN}, {}, True), ({CI: "on: workflow_dispatch\n"}, {}, False),
            ({CI: ON_MAIN}, {"disabled_paths": [CI]}, False), ({CI: ON_MAIN}, {"actions_enabled": False}, False),
        ):
            with self.subTest(files=files, listing=listing):
                self.setUp()
                self.push_to_target(files)
                self.sim().set_automation(**listing)
                self.submit(self.start(), survey_payload(permissions=self.rights))
                self.assertEqual("G-paid" in [item["id"] for item in self.state()["questions"]], asked)
                self.doCleanups()

    def test_the_right_is_asked_before_the_first_phase_when_the_task_speaks_of_workflow_files(self) -> None:
        text = "Add a farewell and a workflow file .github/workflows/ci.yml that runs the tests"
        for private, asked in ((True, True), (False, False)):
            with self.subTest(private=private):
                self.setUp()
                self.sim().set_repo(private=private)
                self.submit(self.start(text), survey_payload(permissions=self.rights))
                self.assertEqual("G-paid" in [item["id"] for item in self.state()["questions"]], asked)
                self.doCleanups()
        for words in ("Run the tests in CI", "Set up continuous integration", "Add a CI/CD pipeline", "Add a build pipeline",
                      "Write the pipeline for deployment"):
            with self.subTest(words=words):
                self.setUp()
                self.submit(self.start(words), survey_payload(permissions=self.rights))
                self.assertIn("G-paid", [item["id"] for item in self.state()["questions"]])
                self.doCleanups()
        for words in ("Add the data pipeline for reports", "Ci sono errori: ripara il saluto"):
            with self.subTest(words=words):
                self.setUp()
                self.submit(self.start(words), survey_payload(permissions=self.rights))
                self.assertNotIn("G-paid", [item["id"] for item in self.state()["questions"]])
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
