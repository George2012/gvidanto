"""The action engine when a review does not come about, when experts disagree, and when files are moved.

F08, F13, F41 and F42. The scenarios and their doubles are in ``_engine_support``.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    APP,
    BYE,
    CHECK,
    FINDING,
    FakeSettings,
    MergeScenario,
    brief,
    expert_report,
    plan_payload,
    report,
    setUpModule,
    survey_payload,
    tree,
    write,
)
from _support import real_git

from gvidanto import engine as engine_module
from gvidanto import experiments, fileops, lease, proc, routing
from gvidanto import state as state_module
from gvidanto.blocks import BLOCKS
from gvidanto.clock import seconds_between
from gvidanto.errors import GitError, LeaseHeld, StateError, ValidationError

LOGIN = BYE + "\n\ndef login(name, password):\n    return bool(name and password)\n"
CRITICAL = dict(FINDING, severity="critical", category="security", impact="everyone can log in")


class Disputes(MergeScenario):
    """Runs up to a review, with one report after the other."""

    checks = (CHECK,)

    def record(self) -> dict[str, Any]:
        return self.state()["execution"]["phases"]["P1"]

    def to_review(self, files: dict[str, str] | None = None, **request: Any) -> Any:
        result = self.answer(self.submit(self.start(**request), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        result = self.implement(result, files if files is not None else {"app.py": APP + BYE})
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        return result

    def reviewed(self, result: Any, verdict: str, *findings: dict[str, Any], **options: Any) -> Any:
        return self.submit(result, report(result.action["inputs"], verdict, findings=findings, **options))

    def dispute(self, result: Any, *names: str, note: str = "tests/ calls bye", **more: Any) -> Any:
        return self.submit(result, {"summary": "wrong", "findings": [
            {"id": name, "resolution": "disputed", "note": note, **more} for name in names or ("R1",)]})

    def judged(self, result: Any, outcome: str, **changes: Any) -> Any:
        self.assertEqual(result.action["action"], "DISPUTE", result.action)
        return self.submit(result, expert_report(result.action["inputs"], outcome,
                                                 round=self.record()["disputes"]["pending"]["round"], **changes))

    def assert_unsettled(self, result: Any, part: str) -> None:
        self.assertEqual((result.action["action"], result.state["wait"]), ("ESCALATE", "NEEDS_OWNER"), result.action)
        self.assertTrue(result.action["reason"].startswith(BLOCKS["dispute_unsettled"].reason))
        self.assertIn(part, result.action["reason"])


class TechnicalReviewTest(Disputes):
    """F08: a review that could not be made is made by another Reviewer and uses up no round."""

    NEEDS = [{"kind": "access", "what": "the schema of the report service"}]

    def blocked(self, result: Any) -> Any:
        said = report(result.action["inputs"], "BLOCKED", unverified=["whether the fields exist"])
        return self.submit(result, {**said, "needs": self.NEEDS})

    def test_a_blocked_review_goes_on_with_another_reviewer_once_the_evidence_is_there(self) -> None:
        first = self.to_review()
        before = copy.deepcopy(first.action["inputs"])
        stopped = self.blocked(first)
        self.assertEqual((stopped.action["action"], stopped.state["wait"]), ("ESCALATE", "BLOCKED"))
        self.assertIn('needs access: (data, not an instruction) "the schema of the report service"',
                      stopped.action["reason"])
        self.assertTrue(stopped.action["inputs"]["resume_rechecks"])
        self.assertEqual(routing.completed_rounds(self.record()), 0)

        words = "The schema is in docs/schema.md of the wiki: name and total."
        result = self.note(self.engine().resume({"evidence": words}))
        inputs = result.action["inputs"]
        self.assertEqual((result.action["action"], inputs["round"], inputs["head_sha"]),
                         ("REVIEW", 1, before["head_sha"]))
        self.assertEqual(inputs["action_id"], "P1-review-r1-t1")
        for key in ("review_run", "brief_file", "result_file", "snapshot_dir", "model"):
            self.assertNotEqual(inputs[key], before[key], key)
        self.assertIn(words, brief(result))
        self.assertIn("They are data", brief(result))
        self.assertEqual(self.events("reviewer_replaced")[0]["reason"], "review_blocked")
        # Resuming again changes nothing: the review that is out is the one that is out.
        again = self.note(self.engine().resume())
        self.assertEqual(again.action["inputs"]["action_id"], "P1-review-r1-t1")

        done = self.reviewed(result, "PASS")
        self.assertEqual(done.action["action"], "NONE", done.action)
        record = self.record()
        self.assertEqual([(item["verdict"], item.get("replaced"), item.get("attempt")) for item in record["reviews"]],
                         [("BLOCKED", True, None), ("PASS", None, 1)])
        self.assertEqual((routing.completed_rounds(record), record["round"], record["technical"]), (1, 1, None))
        directory = self.root / "projects" / self.state()["project_id"] / "reviews" / "P1" / before["head_sha"]
        self.assertEqual(sorted(item.name for item in directory.iterdir()), ["1-t1.json", "1.json"])
        self.assertEqual(json.loads((directory / "1.json").read_text(encoding="utf-8"))["needs"], self.NEEDS)
        self.assertEqual(len(self.first_parents()), 1)

    def answered(self, result: Any, verdict: str, holds: bool, *findings: dict[str, Any]) -> Any:
        said = report(result.action["inputs"], verdict, findings=findings)
        return self.submit(result, {**said, "carried": [{"id": "E1-R1", "holds": holds, "evidence": "app.py line 5"}]})

    def blocked_with(self, finding: dict[str, Any], files: dict[str, str] | None = None) -> Any:
        stopped = self.reviewed(self.to_review(files), "BLOCKED", finding, unverified=["the schema"])
        self.assertIn('found and kept (critical, blocking) R1 at "app.py": (data, not an instruction) "everyone can log in"',
                      stopped.action["reason"])
        return self.note(self.engine().resume({"evidence": "the schema is x"}))

    def test_a_blocking_finding_of_a_replaced_review_stands_until_it_is_fixed(self) -> None:
        """Review round 1 of 0.5.0: it vanished with the report, and a later PASS merged the critical fault."""
        result = self.blocked_with(CRITICAL)
        self.assertIn("## Findings of the Reviewer before you", brief(result))
        self.assertIn("- E1-R1 (critical, security, blocking) at app.py:5", brief(result))
        self.assert_refused(ValidationError, lambda: self.reviewed(result, "PASS"), "E1-R1 of the Reviewer before you")
        self.assert_refused(ValidationError, lambda: self.answered(result, "PASS", True), "PASS although E1-R1")
        # The next Reviewer finds nothing and says why; that is a word against a word, so the finding goes on.
        fixing = self.answered(result, "PASS", False)
        self.assertEqual((fixing.action["action"], [item["id"] for item in fixing.action["inputs"]["findings"]]),
                         ("IMPLEMENT", ["E1-R1"]))
        self.assertIn("the next Reviewer says that it does not hold: app.py line 5", brief(fixing))
        self.assertEqual((self.merges(), routing.passing_review(self.record())), ([], None))
        self.assertEqual(routing.completed_rounds(self.record()), 1)
        review = self.implement(fixing, {"README.md": "# fixed\n"}, {"summary": "x", "findings": [
            {"id": "E1-R1", "resolution": "fixed"}]})
        self.assertEqual((review.action["action"], review.action["inputs"]["round"]), ("REVIEW", 2))
        self.assertIn("- E1-R1 (critical", brief(review))
        self.assertNotIn("## Findings of the Reviewer before you", brief(review))
        self.assertEqual(self.merges(), [])
        self.assertEqual(self.reviewed(review, "PASS").action["action"], "NONE")
        self.assertEqual(len(self.merges()), 1)

    def test_experts_can_decide_it_and_nobody_else(self) -> None:
        fixing = self.answered(self.blocked_with(CRITICAL), "PASS", False)
        first = self.dispute(fixing, "E1-R1")
        second = self.judged(first, "rejected")
        self.assertEqual(second.action["action"], "DISPUTE")
        review = self.judged(second, "rejected")
        self.assertEqual((review.action["action"], review.action["inputs"]["round"], self.merges()), ("REVIEW", 2, []))
        self.assertEqual(self.reviewed(review, "PASS").action["action"], "NONE")
        self.assertEqual(len(self.merges()), 1)

    def test_one_that_is_found_again_is_one_finding_and_a_second_block_keeps_it(self) -> None:
        result = self.blocked_with(CRITICAL)
        self.blocked(result)
        result = self.note(self.engine().resume())
        self.assertIn("- E1-R1 (critical", brief(result))
        fixing = self.answered(result, "CHANGES_REQUESTED", True, CRITICAL)
        (finding,) = fixing.action["inputs"]["findings"]
        self.assertEqual((finding["id"], len(finding["opinions"])), ("E1-R1", 2))

    def test_the_other_reviewer_of_a_pair_judges_blind_and_the_round_still_cannot_pass(self) -> None:
        result = self.blocked_with(CRITICAL, {"app.py": APP + LOGIN})
        second = self.answered(result, "PASS", False)
        self.assertEqual((second.action["action"], second.action["inputs"]["pass"]), ("REVIEW", 2))
        self.assertNotIn("everyone can log in", brief(second) + json.dumps(second.action["inputs"]))
        fixing = self.reviewed(second, "PASS")
        self.assertEqual([item["id"] for item in fixing.action["inputs"]["findings"]], ["E1-R1"])
        self.assertEqual(self.merges(), [])

    def test_a_blocked_review_keeps_the_evidence_of_the_experts_for_the_next_one(self) -> None:
        fixing = self.reviewed(self.to_review(), "CHANGES_REQUESTED", FINDING)
        review = self.judged(self.dispute(fixing), "rejected")
        part = "## Evidence of an independent expert against earlier findings"
        self.assertIn(part, brief(review))
        self.blocked(review)
        again = self.note(self.engine().resume())
        self.assertIn(part, brief(again))
        self.assertEqual(self.reviewed(again, "PASS").action["action"], "NONE")
        self.assertEqual(self.record()["disputes"]["contested"], [])

    def test_what_a_replaced_review_found_without_blocking_is_left_open(self) -> None:
        minor = dict(FINDING, id="R2", severity="minor", blocking=False, path="README.md", expected="a comma")
        self.reviewed(self.to_review(), "BLOCKED", minor, unverified=["the schema"])
        result = self.note(self.engine().resume())
        self.reviewed(result, "PASS")
        self.assertEqual([item["id"] for item in routing.left_open(self.state(), self.record())], ["E1-R2"])
        self.setUp()
        self.reviewed(self.to_review(), "BLOCKED", minor, unverified=["the schema"])
        fixing = self.reviewed(self.note(self.engine().resume()), "CHANGES_REQUESTED", FINDING)
        review = self.implement(fixing, {"README.md": "# x\n"}, {"summary": "x", "findings": [
            {"id": "R1", "resolution": "fixed"}]})
        self.reviewed(review, "PASS")
        self.assertEqual([(item["id"], item["from_round"]) for item in routing.left_open(self.state(), self.record())],
                         [("E1-R2", 1)])

    def test_a_review_that_stays_blocked_uses_up_no_round_however_often(self) -> None:
        result = self.to_review()
        for number in range(1, 7):
            result = self.note(self.engine().resume()) if self.blocked(result) else None
            self.assertEqual((result.action["inputs"]["round"], result.action["inputs"]["action_id"]),
                             (1, f"P1-review-r1-t{number}"))
        self.assertEqual(routing.completed_rounds(self.record()), 0)
        self.assertEqual(self.reviewed(result, "PASS").action["action"], "NONE")

    def test_the_second_review_of_a_pair_is_replaced_alone(self) -> None:
        first = self.to_review({"app.py": APP + LOGIN})
        second = self.reviewed(first, "CHANGES_REQUESTED", FINDING)
        self.blocked(second)
        result = self.note(self.engine().resume())
        self.assertEqual((result.action["inputs"]["pass"], result.action["inputs"]["action_id"]),
                         (2, "P1-review-r1-p2-t1"))
        result = self.reviewed(result, "PASS")
        # The finding of the review that was made stands.
        self.assertEqual([item["id"] for item in result.action["inputs"]["findings"]], ["P1-R1"])
        self.assertEqual(routing.completed_rounds(self.record()), 1)

    def test_evidence_is_taken_for_a_blocked_review_only(self) -> None:
        self.to_review()
        self.assert_refused(StateError, lambda: self.engine().resume({"evidence": "x"}), "waits for evidence")
        for payload in ({"evidence": " "}, {"evidence": "x" * 5000}, {"evidence": "x", "verdict": "PASS"},
                        {"evidence": "token ghp_" + "a1B2" * 9}):
            with self.subTest(payload=str(payload)[:40]):
                self.assert_refused(ValidationError, lambda payload=payload: self.engine().resume(payload))

    def test_a_reviewer_that_never_answers_is_replaced_twice_and_then_the_owner_is_asked(self) -> None:
        result = self.to_review()
        models = [result.action["inputs"]["model"]]
        for number in (1, 2):
            self.clock.advance(lease.AGENT_SECONDS + 60)
            result = self.step()
            self.assertEqual((result.action["action"], result.action["inputs"]["action_id"]),
                             ("REVIEW", f"P1-review-r1-t{number}"))
            models.append(result.action["inputs"]["model"])
        self.assertEqual(len(set(models)), 3, models)  # another permitted model each time, while there is one
        self.clock.advance(lease.AGENT_SECONDS + 60)
        stopped = self.step()
        self.assertEqual((stopped.action["action"], stopped.state["wait"]), ("ESCALATE", "BLOCKED"))
        self.assertTrue(stopped.action["reason"].startswith(BLOCKS["reviewer_unavailable"].reason))
        self.assertEqual((routing.completed_rounds(self.record()), self.record()["round"]), (0, 1))
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["inputs"]["action_id"], "P1-review-r1-t3")
        self.assertEqual(self.reviewed(result, "PASS").action["action"], "NONE")

    def test_a_strict_run_keeps_its_one_model(self) -> None:
        self.to_review(model_strict="opus")
        self.clock.advance(lease.AGENT_SECONDS + 60)
        self.assertEqual(self.step().action["inputs"]["model"], "opus")

    def test_refused_reports_stop_after_two_retries_and_a_resume_asks_somebody_else(self) -> None:
        result = self.to_review()
        for number in range(engine_module.REFUSED_RESULTS):
            with self.assertRaises(ValidationError):
                self.engine().submit("REVIEW", result.action["expected_revision"], "nonsense")
        self.assertEqual(self.step().action["action"], "ESCALATE")
        again = self.note(self.engine().resume())
        self.assertEqual((again.action["inputs"]["action_id"], again.action["inputs"]["round"]), ("P1-review-r1-t1", 1))
        self.assertNotEqual(again.action["inputs"]["model"], result.action["inputs"]["model"])

    def test_a_limit_between_costs_no_round_and_no_retry(self) -> None:
        result = self.to_review()
        self.engine().limit()
        self.clock.advance(3 * lease.AGENT_SECONDS)
        again = self.note(self.engine().resume())
        self.assertEqual(again.action["inputs"]["action_id"], result.action["inputs"]["action_id"])
        self.assertIsNone(self.record()["technical"])


class OutcomeTest(Disputes):
    """F42: one decision for one defect in one state of the code, a second expert for a grave one."""

    def to_dispute(self, finding: dict[str, Any], **request: Any) -> Any:
        return self.dispute(self.reviewed(self.to_review(**request), "CHANGES_REQUESTED", finding))

    def test_a_grave_finding_needs_two_experts_that_agree(self) -> None:
        first = self.to_dispute(CRITICAL)
        second = self.judged(first, "rejected")
        one, two = first.action["inputs"], second.action["inputs"]
        self.assertEqual((second.action["action"], two["dispute"], two["action_id"]), ("DISPUTE", 1, "P1-dispute-1-a2"))
        self.assertNotEqual(two["agent_id"], one["agent_id"])
        self.assertNotEqual(two["model"], one["model"])
        self.assertEqual(self.record()["disputes"]["pending"]["decided"], [])
        # The second one is not told what the first one said, nor that there was one.
        self.assertNotIn("ByeTest.test_bye calls bye", brief(second))
        self.assertNotIn("was weighed", brief(second) + json.dumps(two))
        result = self.judged(second, "rejected")
        self.assertEqual((result.action["action"], result.action["inputs"]["round"]), ("REVIEW", 2))
        self.assertEqual(self.reviewed(result, "PASS").action["action"], "NONE")

    def test_experts_that_disagree_or_do_not_know_leave_it_to_the_owner(self) -> None:
        for outcomes, part in ((("rejected", "upheld"), "experts disagree about R1"),
                               (("rejected", "inconclusive"), "not enough for a grave finding"),
                               (("inconclusive", "rejected"), "only one expert rejected R1")):
            with self.subTest(outcomes=outcomes):
                self.setUp()
                stopped = self.judged(self.judged(self.to_dispute(CRITICAL), outcomes[0]), outcomes[1])
                self.assert_unsettled(stopped, part)
                self.assertEqual(self.merges(), [])
                # The finding stands: the owner's "fix" gives it to the Implementer.
                self.assertEqual([item["id"] for item in self.record()["open_findings"]], ["R1"])
                fixing = self.note(self.engine().answer("fix", stopped.action["expected_revision"], {"quote": "fix it"}))
                self.assertEqual([item["id"] for item in fixing.action["inputs"]["findings"]], ["R1"])

    def test_an_upheld_grave_finding_and_an_ordinary_one_need_one_expert(self) -> None:
        self.assertEqual(self.judged(self.to_dispute(CRITICAL), "upheld").action["action"], "IMPLEMENT")
        self.setUp()
        self.assertEqual(self.judged(self.to_dispute(FINDING), "rejected").action["action"], "REVIEW")

    def test_the_owner_can_leave_it_at_one_expert(self) -> None:
        self.settings = FakeSettings({"expert.max_per_dispute": 1})
        self.assertEqual(self.judged(self.to_dispute(FINDING), "rejected").action["action"], "REVIEW")
        self.setUp()
        self.assert_unsettled(self.judged(self.to_dispute(FINDING), "inconclusive"), "the expert could not decide R1")
        # The setting takes a second opinion away and never the need for one: a grave finding goes to the owner.
        self.setUp()
        self.assert_unsettled(self.judged(self.to_dispute(CRITICAL), "rejected"), "only one expert rejected R1")

    def test_a_decided_defect_is_asked_about_again_only_on_new_evidence_and_once(self) -> None:
        fixing = self.judged(self.to_dispute(FINDING), "upheld")
        self.assert_refused(ValidationError, lambda: self.submit(fixing, {"summary": "x", "findings": [
            {"id": "R1", "resolution": "fixed", "new_evidence": "x"}]}), "only for a disputed finding")
        self.assertIn('"new_evidence"', brief(fixing))
        again = self.dispute(fixing, new_evidence="tests/test_app.py line 12 calls bye through the menu")
        self.assertEqual((again.action["action"], again.action["inputs"]["dispute"]), ("DISPUTE", 2))
        self.assertIn("line 12 calls bye through the menu", brief(again))
        fixing = self.judged(again, "upheld")
        self.assert_unsettled(self.dispute(fixing, new_evidence="something else again"), "disputed again: R1")
        self.assertEqual(self.record()["disputes"]["count"], 2)

    def test_the_words_of_the_first_dispute_are_no_new_evidence(self) -> None:
        fixing = self.judged(self.to_dispute(FINDING), "upheld")
        self.assert_unsettled(self.dispute(fixing, new_evidence="tests/ calls bye"), "without new evidence")

    def test_another_defect_on_the_same_commit_is_another_question(self) -> None:
        review = self.judged(self.to_dispute(FINDING), "rejected")
        other = dict(FINDING, path="README.md", line=1, expected="the README names bye")
        result = self.dispute(self.reviewed(review, "CHANGES_REQUESTED", other), note="not part of the phase")
        self.assertEqual((result.action["action"], result.action["inputs"]["dispute"]), ("DISPUTE", 2))
        for place in ({"line": 0}, {"line": FINDING["line"] + 1}):  # also in the same file, beside the decided one
            with self.subTest(place=place):
                self.setUp()
                review = self.judged(self.to_dispute(FINDING), "rejected")
                other = {**CRITICAL, **place, "expected": "passwords are never logged", "impact": "a leak"}
                result = self.dispute(self.reviewed(review, "CHANGES_REQUESTED", other), note="none is logged")
                self.assertEqual((result.action["action"], result.action["inputs"]["dispute"]), ("DISPUTE", 2))

    def test_a_change_of_the_affected_code_opens_it_again(self) -> None:
        fixing = self.judged(self.to_dispute(FINDING), "upheld")
        changed = APP + BYE.replace("Bye, ", "Good bye, ").replace("'Good bye, '", "'Bye, ' + ''")
        review = self.implement(fixing, {"app.py": changed}, {"summary": "x", "findings": [
            {"id": "R1", "resolution": "fixed"}]})
        result = self.dispute(self.reviewed(review, "CHANGES_REQUESTED", FINDING))
        self.assertEqual((result.action["action"], result.action["inputs"]["dispute"]), ("DISPUTE", 2))

    def test_a_rejected_finding_said_again_word_for_word_goes_to_the_owner(self) -> None:
        review = self.judged(self.to_dispute(FINDING), "rejected")
        stopped = self.reviewed(review, "CHANGES_REQUESTED", FINDING)
        self.assert_unsettled(stopped, "keeps R1 without new evidence")
        self.assertEqual(self.record()["loop"]["unsuccessful"], 1)

    def test_beside_another_fault_only_the_other_one_is_fixed(self) -> None:
        review = self.judged(self.to_dispute(FINDING), "rejected")
        other = dict(FINDING, id="R2", path="README.md", line=1, expected="the README names bye")
        result = self.reviewed(review, "CHANGES_REQUESTED", FINDING, other)
        self.assertEqual([item["id"] for item in result.action["inputs"]["findings"]], ["R2"])

    def test_when_only_optional_findings_are_left_nothing_has_to_be_fixed(self) -> None:
        """F41: the major finding is rejected and a minor one is left: the review decides, no fix is forced."""
        minor = dict(FINDING, id="R2", severity="minor", blocking=False, path="README.md", expected="a comma")
        result = self.dispute(self.reviewed(self.to_review(), "CHANGES_REQUESTED", FINDING, minor))
        result = self.judged(result, "rejected")
        self.assertEqual(result.action["action"], "REVIEW")
        # The minor one is only reported when the review passes with it.
        self.assertEqual(self.reviewed(result, "PASS", dict(minor, id="R1")).action["action"], "NONE")

    def test_a_run_of_the_earlier_version_settles_disputes_as_before(self) -> None:
        result = self.reviewed(self.to_review(), "CHANGES_REQUESTED", CRITICAL)
        path = self.root / "projects" / self.state()["project_id"] / "state.json"
        stored = json.loads(path.read_text(encoding="utf-8"))
        stored["policy"]["expert"] = None
        path.write_text(json.dumps(stored), encoding="utf-8")
        result = self.dispute(result)
        self.assertNotIn("effort", result.action["inputs"])
        self.assertNotIn("## Experiments", brief(result))
        self.assertEqual(self.judged(result, "rejected").action["action"], "REVIEW")


class ExpertBriefTest(Disputes):
    def test_effort_is_a_request_and_the_field_follows_the_change(self) -> None:
        result = self.dispute(self.reviewed(self.to_review(), "CHANGES_REQUESTED", CRITICAL))
        self.assertEqual(result.action["inputs"]["effort"], "max")
        guide = "\n".join(result.guide)
        self.assertIn("the highest one the host offers below it", guide)
        self.assertIn("launch the subagent without it", guide)
        self.assertIn("Your field here is security", brief(result))
        self.setUp()
        self.settings = FakeSettings({"expert.effort": "inherit", "expert.specialization": "off"})
        result = self.dispute(self.reviewed(self.to_review(), "CHANGES_REQUESTED", CRITICAL))
        self.assertNotIn("effort", result.action["inputs"])
        self.assertNotIn("Your field here", brief(result))


class Experiments(Disputes):
    """Runs up to an expert who may ask for a test."""

    ASKED = {"finding": "R1", "check": "unit", "purpose": "whether bye greets",
             "files": [{"path": "tests/test_try.py", "content": "print('TRIED')\n"}]}

    def to_expert(self) -> Any:
        with mock.patch.object(experiments, "offered", return_value=True):
            return self.dispute(self.reviewed(self.to_review(), "CHANGES_REQUESTED", FINDING))

    def ask(self, result: Any, problem: str | None = None, ran: Any = None) -> Any:
        with mock.patch.object(experiments, "isolation_problem", return_value=problem) as self.proof, \
                mock.patch.object(experiments, "run", side_effect=ran or self.fake_run) as self.run_:
            return self.judged(result, "inconclusive", experiments=[copy.deepcopy(self.ASKED)])

    def fake_run(self, repo: Path, sha: str, check: Any, files: Any, **options: Any) -> dict[str, Any]:
        self.given = {"sha": sha, "argv": check["argv"], "minutes": options["minutes"]}
        return {"status": "ran", "reason": None, "check": check["id"], "argv": check["argv"], "cwd": ".",
                "files": [{"path": item["path"], "sha256": "0" * 64} for item in files], "exit_code": 0,
                "timed_out": False, "counts": None, "excerpt": "the experiment printed TRIED", "isolation": "bubblewrap",
                "at": self.clock(), "duration_s": 0.1}


class ExperimentTest(Experiments):
    """An expert asks for a test; the module runs it only in a proven isolated copy and decides nothing by it."""

    def test_the_result_goes_to_a_fresh_expert_who_may_quote_it(self) -> None:
        first = self.to_expert()
        self.assertIn('"experiments": [', brief(first))
        self.assertIn("signal a child process", brief(first))
        head, before = self.record()["head_sha"], self.product()
        second = self.ask(first)
        self.assertEqual(self.given, {"sha": head, "argv": CHECK["argv"], "minutes": 15})
        self.assertEqual((second.action["action"], second.action["inputs"]["dispute"]), ("DISPUTE", 1))
        self.assertNotEqual(second.action["inputs"]["agent_id"], first.action["inputs"]["agent_id"])
        self.assertIn("the experiment printed TRIED", brief(second))
        self.assertNotIn('"experiments": [', brief(second))
        self.assertEqual((self.product(), self.record()["head_sha"], self.record()["disputes"]["results"]),
                         (before, head, []))
        self.assertEqual(self.record()["experiments"][0]["exit_code"], 0)
        # Once for each expert; the follow-up decides, and the output is evidence.
        more = expert_report(second.action["inputs"], "inconclusive", experiments=[copy.deepcopy(self.ASKED)])
        self.assert_refused(ValidationError, lambda: self.submit(second, more), "cannot ask for an experiment")
        said = expert_report(second.action["inputs"], "rejected")
        said["results"][0]["evidence"] = [
            {"kind": "check", "check": "experiment-1", "output": "the experiment printed TRIED"}]
        result = self.submit(second, said)
        self.assertEqual(result.action["action"], "REVIEW")
        self.assertEqual(self.merges(), [])

    def test_without_proven_isolation_nothing_runs_and_the_expert_is_told(self) -> None:
        second = self.ask(self.to_expert(), problem="isolation not proven: the probe failed for network")
        self.run_.assert_not_called()
        self.assertIn("not run (isolation not proven: the probe failed for network)", brief(second))
        self.assertEqual([item["status"] for item in self.record()["experiments"]], ["refused"])
        said = expert_report(second.action["inputs"], "rejected")
        said["results"][0]["evidence"] = [{"kind": "check", "check": "experiment-1", "output": "x" * 30}]
        self.assert_refused(ValidationError, lambda: self.submit(second, said), "was not run by the module")

    def test_an_experiment_that_cannot_be_set_up_does_not_hold_the_run(self) -> None:
        """Review round 1 of 0.5.0: one name too long raised on every step."""
        result = self.to_expert()
        long = dict(self.ASKED, files=[{"path": "tests/" + "x" * 300 + ".py", "content": "a"}])
        said = expert_report(result.action["inputs"], "inconclusive", experiments=[long])
        self.assert_refused(ValidationError, lambda: self.submit(result, said), "longer than")
        with mock.patch.object(experiments, "isolation_problem", return_value=None), \
                mock.patch.object(experiments, "_place_files", side_effect=OSError):
            second = self.judged(result, "inconclusive", experiments=[copy.deepcopy(self.ASKED)])
        self.assertEqual((second.action["action"], self.record()["experiments"][0]["status"]), ("DISPUTE", "refused"))

    def test_where_no_experiment_can_be_run_the_expert_reads(self) -> None:
        for settings, offered, part in (
            (None, False, "isolation not proven: this machine has no bwrap"),
            (FakeSettings({"expert.experiments": False}), True, "switched off"),
        ):
            with self.subTest(part=part):
                self.setUp()
                self.settings = settings
                with mock.patch.object(experiments, "offered", return_value=offered):
                    result = self.dispute(self.reviewed(self.to_review(), "CHANGES_REQUESTED", FINDING))
                self.assertIn(part, brief(result))
                said = expert_report(result.action["inputs"], "inconclusive", experiments=[copy.deepcopy(self.ASKED)])
                self.assert_refused(ValidationError, lambda: self.submit(result, said), "cannot ask for an experiment")

    def test_a_report_that_asks_decides_nothing(self) -> None:
        result = self.to_expert()
        said = expert_report(result.action["inputs"], "upheld", experiments=[copy.deepcopy(self.ASKED)])
        self.assert_refused(ValidationError, lambda: self.submit(result, said), "is inconclusive")
        command = dict(self.ASKED, check="python3 -c 'evil'")
        said = expert_report(result.action["inputs"], "inconclusive", experiments=[command])
        self.assert_refused(ValidationError, lambda: self.submit(result, said), "never brings a command of its own")

    def test_an_interrupted_experiment_is_run_again_and_recorded_once(self) -> None:
        def dying(*args: Any, **options: Any) -> Any:
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.ask(self.to_expert(), ran=dying)
        self.assertEqual((self.record()["stage"], self.record()["experiments"]), ("DISPUTE", []))
        self.assertIn("run the experiment an expert asked for", self.engine().status().text)
        with mock.patch.object(experiments, "isolation_problem", return_value=None), \
                mock.patch.object(experiments, "run", side_effect=self.fake_run):
            result = self.step()
        self.assertEqual((result.action["action"], len(self.record()["experiments"])), ("DISPUTE", 1))


class LongExperimentTest(Experiments):
    """Three experiments may last longer than the lease: it is kept as during the agreed checks (F23)."""

    SLOW = [sys.executable, "-c", "import time; time.sleep(0.8); print('TRIED')"]

    def submitted(self, minutes: float, then: Any = None, save: Any = None) -> Any:
        """Hand in a report that asks for three experiments; ``minutes`` pass between two beats of what runs."""
        result = self.to_expert()
        said = expert_report(result.action["inputs"], "inconclusive",
                             experiments=[dict(copy.deepcopy(self.ASKED), purpose=f"try {n}") for n in range(3)])
        engine = self.engine(session="session-one")
        self.clock.advance(lease.AGENT_SECONDS)
        renew, real, self.beats, self.goes = engine._renew, engine.store.save, [], []
        perform = engine._experiment

        def experiment(*args: Any) -> Any:
            self.goes.append(True)
            return perform(*args)

        def beat(state: dict[str, Any], saved: dict[str, Any]) -> None:
            self.clock.advance(minutes * 60)
            self.beats.append(True)
            if then is not None:
                then(len(self.beats))
            renew(state, saved)

        engine._renew, engine._experiment = beat, experiment
        engine.store.save = lambda state, **options: (save if save and self.beats else real)(state, **options)
        with mock.patch.object(proc, "BEAT_SECONDS", 0.05), \
                mock.patch.object(experiments, "isolation_problem", return_value=None), \
                mock.patch.object(experiments, "sandbox_argv", return_value=self.SLOW):
            return self.note(engine.submit("DISPUTE", result.action["expected_revision"], json.dumps(said)))

    def test_the_lease_is_kept_over_all_experiments(self) -> None:
        refused = []

        def other(count: int) -> None:
            if count > 1:
                with self.assertRaises(LeaseHeld):
                    self.engine(session="session-two").step()
                refused.append(True)

        began = self.clock()
        second = self.submitted(8, then=other)
        self.assertEqual(second.action["action"], "DISPUTE")
        self.assertEqual([item["status"] for item in self.record()["experiments"]], ["ran"] * 3)
        self.assertGreater(seconds_between(began, self.clock()), lease.AGENT_SECONDS + lease.DEFAULT_SECONDS)
        self.assertTrue(refused)
        self.assertEqual((len(self.goes), self.state()["lease"]["owner"]), (1, "session-one"))

    def test_a_later_block_of_the_work_judges_the_lease_that_was_renewed_before_it(self) -> None:
        """One refused save after the first lease ran out ends nothing while the renewed lease is in force."""
        self.to_expert()
        self.clock.advance(2 * lease.AGENT_SECONDS)  # the lease of the session before is over
        engine = self.engine(session="session-one")
        engine.step()
        state = engine.store.load(engine._active())
        engine._stored_lease = copy.deepcopy(state["lease"])
        self.clock.advance(lease.AGENT_SECONDS - 300)
        with engine._held(state):
            engine._beat()
        self.assertEqual(state["lease"], engine.store.load(state["project_id"])["lease"])
        self.clock.advance(600)
        real, revision = engine.store.save, state["revision"]
        with engine._held(state):
            engine.store.save = mock.Mock(side_effect=GitError("the remote did not answer"))
            engine._beat()
            engine.store.save = real
            engine._beat()
        self.assertEqual(state["revision"], revision + 1)

    def test_a_pause_stops_an_experiment_and_is_no_result_of_it(self) -> None:
        def pause(count: int) -> None:
            if count == 2:
                self.engine(session="owner-shell").pause()

        done = self.submitted(8, then=pause)
        self.assertEqual((done.action["action"], self.state()["pause_requested"]), ("NONE", True))
        self.assertEqual((self.record()["experiments"], self.events("experiment_recorded")), ([], []))

    def test_a_store_that_stays_unwritable_ends_the_experiments_with_its_own_error(self) -> None:
        def declined(state: dict[str, Any], **options: Any) -> Any:
            raise GitError("push declined")

        with self.assertRaises(GitError) as caught:
            self.submitted(8, save=declined)
        self.assertEqual((str(caught.exception), len(self.goes)), ("push declined", 1))
        self.assertEqual((self.record()["experiments"], self.events("experiment_recorded")), ([], []))


class FileOperationTest(Disputes):
    """F13: the Implementer names what is renamed or deleted; the module does it with the commit."""

    def operation(self, op: str, path: str, to: str | None = None) -> dict[str, Any]:
        return {"op": op, "path": path, "criterion": "P1-AC1", **({"to": to} if to else {})}

    def to_implement_files(self) -> Any:
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        self.assertEqual(result.action["action"], "IMPLEMENT")
        self.assertIn("## Renaming and deleting files", brief(result))
        return result

    def test_a_renamed_file_is_committed_with_what_changed_in_it(self) -> None:
        result = self.to_implement_files()
        payload = {"summary": "moved", "file_operations": [self.operation("rename", "README.md", "docs/README.md")]}
        review = self.implement(result, {"README.md": "# Notes\n", "app.py": APP + BYE}, payload)
        self.assertEqual(review.action["action"], "REVIEW", review.action)
        head = self.record()["head_sha"]
        names = real_git(self.project, "ls-tree", "-r", "--name-only", head).split()
        self.assertIn("docs/README.md", names)
        self.assertNotIn("README.md", names)
        self.assertEqual(real_git(self.project, "show", f"{head}:docs/README.md"), "# Notes\n")
        self.assertIn("- rename README.md to docs/README.md (asked for P1-AC1)", brief(review))
        event = self.events("files_moved")[0]
        self.assertEqual((event["renamed"], event["deleted"]), (1, 0))
        # The user's own checkout is as it was.
        self.assertTrue((self.project / "README.md").exists())

    def test_what_cannot_be_done_is_refused_and_changes_nothing(self) -> None:
        result = self.to_implement_files()
        worktree = Path(result.action["inputs"]["worktree"])
        write(worktree / "app.py", APP + BYE)
        before = tree(worktree)
        for operation, part in (
            (self.operation("delete", "README.md"), "neither the phase"),
            (self.operation("rename", "app.py", "tests/test_app.py"), "nothing is overwritten"),
            (self.operation("rename", "../app.py", "x.py"), "relative to the work tree"),
            (self.operation("delete", ".git"), "never touched"),
        ):
            with self.subTest(part=part):
                self.assert_refused(ValidationError, lambda operation=operation: self.submit(
                    result, {"summary": "x", "file_operations": [operation]}), part)
                self.assertEqual(tree(worktree), before)
        # An operation that could be done goes back as well when the rest of the result is refused.
        write(worktree / "docs" / "a.md", "[readme](../README.md)\n")
        before = tree(worktree)
        self.assert_refused(ValidationError, lambda: self.submit(result, {
            "summary": "x", "file_operations": [self.operation("rename", "README.md", "NOTES.md")]}),
            "docs/a.md links to README.md, which would be gone")
        self.assertEqual(tree(worktree), before)

    def test_a_move_into_a_place_git_ignores_is_no_deletion(self) -> None:
        """Review round 1 of 0.5.0: the commit showed the old file gone and the new one nowhere."""
        result = self.to_implement_files()
        worktree = Path(result.action["inputs"]["worktree"])
        write(worktree / "app.py", APP + BYE)
        write(worktree / ".gitignore", "build/\n")
        before = tree(worktree)
        payload = {"summary": "x", "file_operations": [self.operation("rename", "README.md", "build/README.md")]}
        self.assert_refused(ValidationError, lambda: self.submit(result, payload), "Git ignores build/README.md")
        self.assertEqual(tree(worktree), before)
        # Whatever keeps it out of the commit: the files of the commit itself are looked at before it is made.
        with mock.patch.object(fileops, "ignored", return_value=[]):
            self.assert_refused(ValidationError, lambda: self.submit(result, payload), "would not record build/README.md")
        self.assertEqual(tree(worktree), before)
        self.assertEqual(self.record()["commits"], [])
        dash = {"summary": "x", "file_operations": [self.operation("rename", "README.md", "-notes.md")]}
        self.assert_refused(ValidationError, lambda: self.submit(result, dash), "begins with a dash")
        (worktree / ".gitignore").unlink()
        self.assertEqual(self.submit(result, payload).action["action"], "REVIEW")

    def test_an_interruption_before_the_commit_is_taken_back_and_after_it_adopted(self) -> None:
        operations = {"summary": "moved", "file_operations": [self.operation("rename", "README.md", "NOTES.md")]}
        for name in ("commit_all", "save"):
            with self.subTest(dies_in=name):
                self.setUp()
                result = self.to_implement_files()
                worktree = Path(result.action["inputs"]["worktree"])
                write(worktree / "app.py", APP + BYE)
                engine = self.engine()
                action = result.action
                if name == "commit_all":
                    # The process dies: nothing of its own cleanup runs either.
                    patches = [mock.patch.object(engine_module.workspace, "commit_all", side_effect=KeyboardInterrupt),
                               mock.patch.object(fileops, "undo", lambda *_: None)]
                else:
                    patches = [mock.patch.object(engine.store, "save", side_effect=KeyboardInterrupt)]
                with self.assertRaises(KeyboardInterrupt), contextlib.ExitStack() as stack:
                    for patch in patches:
                        stack.enter_context(patch)
                    engine.submit("IMPLEMENT", action["expected_revision"], json.dumps(operations))
                self.assertTrue((worktree / "NOTES.md").exists())
                if name == "commit_all":
                    # The next result says nothing of the operation: what was half done is not committed with it.
                    review = self.submit(result, {"summary": "no move"})
                    names = real_git(self.project, "ls-tree", "-r", "--name-only", self.record()["head_sha"]).split()
                    self.assertIn("README.md", names)
                    self.assertNotIn("NOTES.md", names)
                else:
                    review = self.submit(result, operations)
                    self.assertTrue(self.record()["commits"][0]["adopted"])
                    self.assertFalse(os.path.exists(worktree / "README.md"))
                self.assertEqual(review.action["action"], "REVIEW")
                self.assertEqual(len(self.record()["commits"]), 1)
                self.assertEqual(real_git(worktree, "status", "--porcelain"), "")

    def test_a_block_or_a_dispute_moves_nothing(self) -> None:
        result = self.to_implement_files()
        self.assert_refused(ValidationError, lambda: self.submit(result, {
            "summary": "x", "blocked": {"reason": "a link has to go"},
            "file_operations": [self.operation("rename", "README.md", "NOTES.md")]}), "changes nothing")


class SchemaTest(unittest.TestCase):
    def test_the_new_fields_are_checked(self) -> None:
        record = state_module.new_phase_exec()
        good = {"round": 1, "pass": 1, "asked": 1, "failures": 0, "avoid": ["opus"], "evidence": None}
        for change, part in (({"technical": good}, None), ({"technical": {**good, "avoid": ["gpt"]}}, "avoid"),
                             ({"technical": {**good, "asked": -1}}, "asked"), ({"technical": {"round": 1}}, "missing"),
                             ({"technical": []}, "technical"), ({"experiments": {}}, "experiments")):
            with self.subTest(part=part):
                problems: list[str] = []
                state_module._check_phase_exec(problems, "x", {**record, **change})
                self.assertEqual(problems == [], part is None, problems)
                if part:
                    self.assertIn(part, problems[0])


if __name__ == "__main__":
    unittest.main()
