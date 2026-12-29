"""A change of the plan while a phase is reviewed: which reviews still count, and what no change takes away."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import _support  # noqa: F401
from _engine_support import (
    APP,
    BYE,
    BYE_TEST,
    FakeSettings,
    MergeScenario,
    plan_payload,
    setUpModule,  # noqa: F401
    survey_payload,
    two_phase_plan,
    write,
)

from _engine_support import report as plain_report
from gvidanto import planflow
from gvidanto.blocks import BLOCKS
from gvidanto.errors import ApprovalNeeded, ValidationError
from gvidanto.state import validate_state

FAULT = {"id": "R1", "severity": "major", "blocking": True, "path": "app.py", "line": 1, "impact": "wrong greeting",
         "reproduce": "call bye", "expected": "bye greets by name"}


def report(inputs: dict[str, Any], *args: Any, carried: Any = None, **options: Any) -> dict[str, Any]:
    found = plain_report(inputs, *args, **options)
    return found if carried is None else {**found, "carried": carried}


class Replan(MergeScenario):
    push = True

    def plan(self) -> dict[str, Any]:
        return copy.deepcopy(self.engine().plan_now()["plan"])

    def change(self, plan: dict[str, Any], **more: Any) -> Any:
        engine = self.engine()
        result = self.note(engine.replan(engine.plan_now()["revision"], {"reason": "learned", "plan": plan, **more}))
        validate_state(self.state())
        return result

    def approved(self, plan: dict[str, Any]) -> Any:
        with self.assertRaises(ApprovalNeeded) as caught:
            self.change(plan)
        self.asked = caught.exception.problems
        return self.change(plan, quote="Yes", approves=caught.exception.detail["approves"])

    def free(self, text: str = "split the helper", phase: int = 0) -> Any:
        plan = self.plan()
        plan["phases"][phase]["subtasks"] = [text]
        return self.change(plan)

    def with_criterion(self) -> Any:
        plan = self.plan()
        plan["phases"][0]["criteria"].append(
            {"id": "P1-AC2", "text": "bye takes a language", "mandatory": True, "origin": "added"})
        return self.approved(plan)

    def outside_merge(self) -> None:
        number = self.pulls()[0]["number"]
        sim = self.sim()
        sim.merge_pull(number, sha=sim.get_pull(number).head_sha, method="squash")
        sim.set_pull(number, merged_by="maria")

    def reviewing(self, **files: str) -> Any:
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        return self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST, **files})

    def more_work(self, result: Any) -> Any:
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE + "\n# with a language\n")
        return self.submit(result, {"summary": "the language"})

    def stopped(self, result: Any, code: str) -> None:
        self.assertEqual(result.action["action"], "ESCALATE", result.action)
        self.assertTrue(result.action["reason"].startswith(BLOCKS[code].reason), result.action["reason"])


class OldReviewTest(Replan):
    """A review measured the plan of its time: a merge counts only with one of the plan as it is now."""

    def test_a_merge_of_the_old_commit_is_seen_on_resume_and_before_the_push(self) -> None:
        for resumes in (True, False):
            with self.subTest(resumes=resumes):
                self.setUp()
                self.to_gate(self.needs_approval)
                result = self.with_criterion()
                self.assertEqual(result.action["action"], "IMPLEMENT")
                head = self.record()["head_sha"]
                self.outside_merge()
                pushes = len([item for item in self.state()["operations"] if item["kind"] == "push"])
                result = self.note(self.engine().resume()) if resumes else self.more_work(result)
                self.stopped(result, "merged_unreviewed")
                self.assertIn("before the plan of the phase changed", result.action["reason"])
                self.assertIn(head[:12], result.action["reason"])
                self.assertEqual(len([item for item in self.state()["operations"] if item["kind"] == "push"]), pushes)
                self.assertEqual(sorted(result.action["inputs"]["answer_choices"]), ["accept", "stop-phase"])

    def test_the_same_commit_needs_a_review_of_the_new_plan(self) -> None:
        def condition() -> Any:
            plan = self.plan()
            plan["phases"][0]["merge_conditions"].append("a second look at bye")
            return self.approved(plan)

        for change in (condition, self.free):
            with self.subTest(change=change):
                self.setUp()
                self.to_gate(self.needs_approval)
                result = change()
                self.assertEqual((result.action["action"], result.action["inputs"]["round"]), ("REVIEW", 2))
                self.outside_merge()
                self.stopped(self.note(self.engine().resume()), "merged_unreviewed")

    def test_the_review_of_the_new_plan_counts(self) -> None:
        self.to_gate(self.needs_approval)
        result = self.free()
        self.outside_merge()
        result = self.submit(result, report(result.action["inputs"]))
        self.assertEqual(self.record()["stage"], "DONE", result.action)

    def test_a_commit_from_outside_does_not_take_the_new_work_away(self) -> None:
        self.to_gate(self.needs_approval)
        self.with_criterion()
        self.push_commit(name="app.py")
        result = self.note(self.engine().resume())
        self.assertEqual((result.action["action"], self.record()["stage"]), ("IMPLEMENT", "IMPLEMENT"))
        self.assertEqual(self.record()["commits"][-1]["kind"], "owner")


class CarriedFindingsTest(Replan):
    """No change of the plan drops a blocking finding nobody fixed or decided."""

    settings = FakeSettings({})

    def blocked(self, **finding: Any) -> Any:
        result = self.reviewing()
        return self.submit(result, report(result.action["inputs"], "BLOCKED", [{**FAULT, **finding}],
                                          unverified=["the log could not be read"]))

    def test_a_finding_of_a_blocked_report_is_asked_about_in_the_next_round(self) -> None:
        self.stopped(self.blocked(), "review_blocked")
        result = self.free()
        self.stopped(result, "review_blocked")  # what the Reviewer needs is still for the owner
        result = self.note(self.engine().resume({"evidence": "the log is in docs"}))
        self.assertEqual((result.action["action"], result.action["inputs"]["round"]), ("REVIEW", 2))
        brief = Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8")
        self.assertIn("V1-R1", brief)
        self.assertIn("the log is in docs", brief)
        with self.assertRaises(ValidationError) as caught:
            self.submit(result, report(result.action["inputs"]))
        self.assertIn("V1-R1", caught.exception.problems[0])
        # The commit is the same: what the new Reviewer says against it does not remove it.
        result = self.submit(result, report(result.action["inputs"], carried=[
            {"id": "V1-R1", "holds": False, "evidence": "it does greet by name"}]))
        self.assertEqual((result.action["action"], self.record()["stage"]), ("IMPLEMENT", "FIX"))
        self.assertEqual([item["id"] for item in self.record()["open_findings"]], ["V1-R1"])

    def test_a_second_change_carries_it_as_well(self) -> None:
        self.blocked()
        self.free()
        self.free("another")
        self.assertEqual([item["finding"]["id"] for item in self.record()["voided"]["findings"]], ["V1-R1"])
        self.note(self.engine().resume())
        self.free("and one in the round itself")
        self.assertEqual([item["finding"]["id"] for item in self.record()["voided"]["findings"]], ["V1-R1"])
        self.assertEqual(self.record()["voided"]["round"], 2)

    def test_the_first_of_two_reviews(self) -> None:
        result = self.reviewing(**{"auth/password.py": "def login(token, password):\n    return True\n"})
        self.assertEqual(self.record()["routing"]["passes"], 2)
        result = self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", [FAULT]))
        self.assertEqual((result.action["action"], len(self.record()["reviews"])), ("REVIEW", 1))
        result = self.free()
        answer = [{"id": "V1-R1", "holds": True, "evidence": "it still says hello"}]
        result = self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", carried=answer))
        # The second one judges blind.
        brief = Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8")
        self.assertNotIn("answer each in `carried`", brief)
        result = self.submit(result, report(result.action["inputs"]))
        self.assertEqual((result.action["action"], self.record()["stage"]), ("IMPLEMENT", "FIX"))

    def test_new_work_may_fix_it_and_the_next_review_says_so(self) -> None:
        self.blocked()
        result = self.with_criterion()
        self.assertEqual(result.action["action"], "IMPLEMENT")
        self.assertIn("V1-R1", Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8"))
        result = self.more_work(result)
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        result = self.submit(result, report(result.action["inputs"], criteria=("P1-AC1", "P1-AC2"), carried=[
            {"id": "V1-R1", "holds": False, "evidence": "app.py greets by name now"}]))
        self.assertEqual(self.record()["stage"], "DONE", result.action)

    def test_work_that_was_not_told_of_it_does_not_settle_it(self) -> None:
        """A commit from outside, or one for a failed check, may have nothing to do with the finding."""
        self.blocked()
        self.push_commit(name="app.py", text=APP + BYE + "# clearer\n")
        result = self.note(self.engine().resume({"evidence": "the log is in docs"}))
        self.assertEqual((result.action["action"], result.action["inputs"]["round"]), ("REVIEW", 2))
        self.assertIn("V1-R1", Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8"))
        with self.assertRaises(ValidationError):
            self.submit(result, report(result.action["inputs"]))
        denied = [{"id": "V1-R1", "holds": False, "evidence": "it greets by name"}]
        result = self.submit(result, report(result.action["inputs"], carried=denied))
        self.assertEqual(result.action["action"], "IMPLEMENT", result.action)
        self.assertIn("does not hold", Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8"))
        self.assertEqual(self.pulls()[0]["merged"], False)
        # What the first review said about the plan is not void by it.
        self.assertEqual((self.record()["voided"]["round"], self.record()["voided"]["found"]), (0, 1))

    def test_a_finding_already_brought_goes_on_with_a_commit_from_outside(self) -> None:
        self.blocked()
        self.free()
        self.assertEqual(self.note(self.engine().resume({"evidence": "in docs"})).action["inputs"]["round"], 2)
        self.push_commit(name="app.py", text=APP + BYE + "# clearer\n")
        result = self.note(self.engine().resume())
        self.assertEqual((result.action["action"], result.action["inputs"]["round"]), ("REVIEW", 3))
        with self.assertRaises(ValidationError) as caught:
            self.submit(result, report(result.action["inputs"]))
        self.assertIn("V1-R1", " ".join(caught.exception.problems))

    def test_a_fix_of_a_failed_check_is_told_of_it_and_may_settle_it(self) -> None:
        self.blocked()
        plan = self.plan()
        plan["phases"][0]["checks"].append({**plan["phases"][0]["checks"][0], "id": "P1-T9", "title": "language", "argv": [
            "python3", "-c", "import sys; sys.exit('with a language' not in open('app.py').read())"]})
        self.change(plan)
        result = self.note(self.engine().resume({"evidence": "the log is in docs"}))
        if result.action["action"] == "ASK_OWNER":
            result = self.answer(result)
        self.assertEqual(result.action["action"], "IMPLEMENT")
        self.assertIn("V1-R1", Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8"))
        result = self.more_work(result)
        self.assertEqual(self.record()["commits"][-1]["told"], ["V1-R1"])
        self.submit(result, report(result.action["inputs"], carried=[
            {"id": "V1-R1", "holds": False, "evidence": "it greets by name now"}]))
        self.assertEqual(self.record()["stage"], "DONE")

    def test_it_falls_only_with_the_criterion_it_is_about_and_the_owner_sees_it(self) -> None:
        for about, falls in (("P1-AC2 fails", True), ("P1-AC1 and P1-AC2 fail", False), ("something fails", False)):
            with self.subTest(about):
                self.setUp()
                payload = plan_payload(permissions=self.rights)
                payload["phases"][0]["criteria"].append(
                    {"id": "P1-AC2", "text": "bye takes a language", "mandatory": True, "origin": "added"})
                result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
                result = self.implement(self.submit(self.submit(result, payload), {}),
                                        {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
                self.submit(result, report(result.action["inputs"], "BLOCKED", [
                    {**FAULT, "category": "criterion", "impact": about}], unverified=["x"], criteria=("P1-AC1", "P1-AC2")))
                plan = self.plan()
                plan["phases"][0]["criteria"].pop()
                self.approved(plan)
                self.assertEqual(any("falls with it" in line for line in self.asked), falls, self.asked)
                self.assertEqual(len(self.record()["voided"]["findings"]), 0 if falls else 1)


class CeilingTest(Replan):
    """The limit of review rounds and a change of the plan."""

    settings = FakeSettings({"review.max_rounds": 1})

    def test_a_free_change_gets_one_round_past_the_limit_and_then_the_owner_decides(self) -> None:
        self.assertEqual(planflow.FREE_ROUNDS, 1)
        self.to_gate(self.needs_approval)
        result = self.free()
        self.assertEqual((result.action["action"], result.action["inputs"]["round"]), ("REVIEW", 2))
        self.submit(result, report(result.action["inputs"]))
        result = self.free("another")
        self.stopped(result, "loop")
        self.assertIn("no review round is left", result.action["reason"])
        self.assertEqual(sorted(result.action["inputs"]["answer_choices"]), ["fix", "stop-phase"])
        self.assertIn("one more review round", result.action["inputs"]["answer_choices"]["fix"])
        self.stopped(self.free("a third"), "loop")  # no way past the owner
        result = self.note(self.engine().answer("fix", self.state()["revision"], {"quote": "one more"}))
        self.assertEqual((result.action["action"], result.action["inputs"]["round"]), ("REVIEW", 3))
        result = self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", [
            {**FAULT, "category": "defect"}]))
        self.stopped(result, "loop")  # exactly one round
        self.assertIsNotNone(self.record()["pending_fix"])

    def test_the_phase_can_be_stopped_there_and_an_approved_change_gets_its_round(self) -> None:
        for approved in (False, True):
            with self.subTest(approved=approved):
                self.setUp()
                self.to_gate(self.needs_approval)
                result = self.free()
                self.submit(result, report(result.action["inputs"]))
                self.stopped(self.free("another"), "loop")
                if approved:
                    self.assertEqual(self.more_work(self.with_criterion()).action["action"], "REVIEW")
                else:
                    self.note(self.engine().answer("stop-phase", self.state()["revision"], {"quote": "stop"}))
                    self.assertEqual(self.record()["stage"], "STOPPED")


class OwnerStopTest(Replan):
    """A stop for the owner is not ended by a change nobody approved."""

    def test_items_to_check_after_the_merge_wait_for_the_owner(self) -> None:
        plan = two_phase_plan(self.rights)
        plan["phases"][0].update(post_merge=["look at the page"], checks=[])
        plan["phases"][1]["checks"] = []
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights, checks=[])))
        result = self.submit(self.submit(result, plan), {})
        ran = [{"name": "tests", "app_slug": "github-actions"}]
        sim = self.sim()
        sim.set_automation(workflows=["ci"])
        sim.set_repo(private=False)
        result = self.implement(result, {"app.py": APP + BYE})
        self.sim().set_check_runs(self.record()["head_sha"], ran)
        result = self.submit(result, report(result.action["inputs"]))
        self.stopped(result, "post_merge_unchecked")
        self.stopped(self.free("x", phase=1), "post_merge_unchecked")
        self.assertEqual(self.record()["stage"], "POST_MERGE")

    def test_a_wait_that_ended_and_a_closed_pull_request(self) -> None:
        self.reviewing()
        self.sim().set_pull(self.pulls()[0]["number"], state="closed")
        self.stopped(self.note(self.engine().resume()), "pr_closed")
        self.stopped(self.free(), "pr_closed")
        self.setUp()
        self.to_gate(self.needs_approval)
        self.clock.advance(15 * 86400)
        self.stopped(self.note(self.engine().resume()), "wait_expired")
        self.stopped(self.free(), "wait_expired")
        self.assertEqual(self.note(self.engine().resume()).action["action"], "REVIEW")

    def test_a_missing_command_is_answered_by_the_change_itself(self) -> None:
        plan = plan_payload(permissions=self.rights)
        checks, plan["phases"][0]["checks"] = plan["phases"][0]["checks"], []
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.implement(self.submit(self.submit(result, plan), {}), {"app.py": APP + BYE})
        self.stopped(result, "code_unchecked")
        plan = self.plan()
        plan["phases"][0]["checks"] = checks
        self.assertNotEqual(self.change(plan).action["action"], "ESCALATE")
