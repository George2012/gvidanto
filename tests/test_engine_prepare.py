"""The action engine before the first phase: the next action, the survey, the plan and the start.

The scenarios and their doubles are in ``_engine_support``.
"""

from __future__ import annotations

import copy
import json
import shutil
import unittest
from pathlib import Path
from typing import Any, Callable, Sequence
from unittest import mock

from _support import ROOT, real_git, run_launcher
from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    APP,
    BYE,
    CHECK,
    CRITERION,
    FINDING,
    FlakyStore,
    Guard,
    Interrupted,
    NOTES,
    NOW,
    PLAN_FILE,
    REQUEST,
    SAFE_ARGUMENT,
    Scenario,
    WORDING,
    blank_state,
    brief,
    plan_payload,
    planned_state,
    planner,
    report,
    setUpModule,
    source_plan_payload,
    stored_question,
    survey_payload,
    tree,
    write,
)

from gvidanto import models, render
from gvidanto import lease as leases_module
from gvidanto.clock import seconds_between
from gvidanto import errors as errors_module
from gvidanto.github import Automation, RepoFacts
from gvidanto import engine as engine_module
from gvidanto.engine import (
    BLOCKS,
    Engine,
    block_for,
    next_action,
    settle,
    validate_implementation,
    validate_request,
)
from gvidanto.errors import (
    ActionMismatch,
    NoActiveRun,
    ProjectError,
    RunConflict,
    SourceMissing,
    StaleRevision,
    StateError,
    ValidationError,
)
from gvidanto.state import validate_state
from gvidanto.store import LocalStore


class NextActionTest(unittest.TestCase):
    """``next_action`` is a pure function of the state."""

    def name(self, state: dict[str, Any], **options: Any) -> tuple[str, str | None]:
        before = copy.deepcopy(state)
        pending = next_action(state, **options)
        self.assertEqual(state, before, "next_action changed the state")
        self.assertEqual(next_action(state, **options), pending)
        return pending.name, pending.phase_id

    def test_preparation_follows_the_stage(self) -> None:
        state = blank_state()
        self.assertEqual(self.name(state), ("SURVEY", None))
        state["survey"] = {"understanding": "x"}
        for prep, expected in (("PLAN", "PLAN"), ("SHOW", "SHOW_PLAN"), ("ORDER", "NONE"), ("DONE", "NONE")):
            state["prep"] = prep
            with self.subTest(prep=prep):
                self.assertEqual(self.name(state), (expected, None))
        self.assertEqual(self.name(blank_state("PLAN")), ("PLAN", None))

    def test_an_open_question_comes_before_everything_else(self) -> None:
        for prep in ("SURVEY", "ASK", "PLAN", "SHOW", "ORDER"):
            for material in (True, False):
                state = blank_state()
                state["survey"] = {"understanding": "x"}
                state["prep"] = prep
                state["questions"] = [stored_question("Q1", material=material)]
                with self.subTest(prep=prep, material=material):
                    self.assertEqual(self.name(state), ("ASK_OWNER", None))
        state = planned_state("IMPLEMENT")
        state["questions"] = [stored_question("G-push", "permission")]
        self.assertEqual(self.name(state), ("ASK_OWNER", None))
        self.assertIn("G-push", next_action(state).reason)

    def test_a_goal_is_never_planned_without_its_survey(self) -> None:
        state = blank_state()
        state["prep"] = "PLAN"
        self.assertEqual(self.name(state), ("ESCALATE", None))
        state["prep"] = "ASK"
        self.assertEqual(self.name(state), ("ESCALATE", None))
        self.assertEqual(next_action(state).reason, BLOCKS["inconsistent"].reason)

    def test_execution_follows_the_stage_of_the_phase(self) -> None:
        self.assertEqual(self.name(planned_state()), ("PREPARE_PHASE", "P1"))
        expected = {
            "READY": "PREPARE_PHASE",
            "IMPLEMENT": "IMPLEMENT",
            "FIX": "IMPLEMENT",
            "VERIFY": "VERIFY",
            "PR": "OPEN_PR",
            "REVIEW": "REVIEW",
            "MERGE_CHECK": "MERGE_CHECK",
            "MERGING": "MERGE",
            "POST_MERGE": "POST_MERGE",
        }
        for stage, action in expected.items():
            with self.subTest(stage=stage):
                self.assertEqual(self.name(planned_state(stage)), (action, "P1"))
        self.assertEqual(next_action(planned_state("MERGE_CHECK")).reason, "pull request #7 passed its review: the merge gate decides")
        self.assertEqual(next_action(planned_state("MERGING")).reason,
                         f"the merge gate allows pull request #7 at {'1' * 12}")
        self.assertEqual(next_action(planned_state("POST_MERGE")).reason,
                         "pull request #7 is merged: the target branch is checked")
        done = planned_state("DONE")
        self.assertEqual(self.name(done), ("PREPARE_PHASE", "P2"))

    def test_a_pause_hides_the_action_and_a_block_wins_over_a_question(self) -> None:
        state = planned_state("IMPLEMENT")
        state["pause_requested"] = True
        self.assertEqual(self.name(state), ("NONE", "P1"))
        self.assertEqual(self.name(state, ignore_pause=True), ("IMPLEMENT", "P1"))
        state["pause_requested"] = False
        state["questions"] = [stored_question("Q9")]
        state["wait"] = {
            "state": "BLOCKED", "since": NOW, "observation": "loop protection: 6 fix rounds", "next_step": "x",
            "wake": "manual", "actor": "owner", "deadline": None,
        }
        self.assertEqual(self.name(state), ("ESCALATE", "P1"))
        self.assertEqual(next_action(state).reason, "loop protection: 6 fix rounds")
        self.assertIs(block_for(next_action(state).reason), BLOCKS["loop"])

    def test_settle_names_what_the_run_waits_for(self) -> None:
        state = blank_state()
        state["survey"] = {"understanding": "x"}
        state["prep"] = "ASK"
        state["questions"] = [stored_question("Q1"), stored_question("G-push", "permission")]
        settle(state, NOW)
        self.assertEqual(state["wait"]["state"], "NEEDS_OWNER")
        self.assertEqual(state["wait"]["wake"], "manual")
        state["questions"] = [stored_question("G-push", "permission")]
        settle(state, NOW)
        self.assertEqual(state["wait"]["state"], "WAIT_PERMISSION")
        state["questions"] = []
        state["prep"] = "PLAN"
        settle(state, NOW)
        self.assertIsNone(state["wait"])
        state["pause_requested"] = True
        settle(state, NOW)
        self.assertEqual(state["wait"]["state"], "PAUSED")
        gate_next = planned_state("MERGE_CHECK")
        settle(gate_next, NOW)
        self.assertIsNone(gate_next["wait"])  # the module evaluates the gate itself
        for stage in ("MERGING", "POST_MERGE"):
            merging = planned_state(stage)
            settle(merging, NOW)
            self.assertIsNone(merging["wait"], stage)  # the module merges and checks the target itself
            validate_state(merging)

    def test_a_stop_that_needs_the_owner_is_not_a_question(self) -> None:
        """P3-AC6/AC7: loop protection and an unsettled dispute stop in NEEDS_OWNER, kept by settle and a pause."""
        state = planned_state("FIX")
        state["pending_fix"] = None
        engine_module._block(state, "loop", now=NOW, detail="P1: 4 unsuccessful fix rounds", advice="Do X.")
        self.assertEqual(state["wait"]["state"], "NEEDS_OWNER")
        self.assertTrue(state["wait"]["next_step"].endswith("Do X."))
        self.assertTrue(engine_module.is_stop(state["wait"]))
        self.assertEqual(self.name(state), ("ESCALATE", "P1"))
        settle(state, NOW)
        self.assertEqual(state["wait"]["state"], "NEEDS_OWNER")
        state["pause_requested"] = True
        settle(state, NOW)
        self.assertEqual(state["wait"]["state"], "NEEDS_OWNER")
        # A product question also waits in NEEDS_OWNER, but it is no stop: it is asked.
        asking = blank_state()
        asking["survey"] = {"understanding": "x"}
        asking["prep"] = "ASK"
        asking["questions"] = [stored_question("Q1")]
        settle(asking, NOW)
        self.assertEqual(asking["wait"]["state"], "NEEDS_OWNER")
        self.assertFalse(engine_module.is_stop(asking["wait"]))
        self.assertEqual(self.name(asking), ("ASK_OWNER", None))
        for code in ("loop", "dispute_unsettled"):
            self.assertEqual(BLOCKS[code].wait_state, "NEEDS_OWNER")
        self.assertNotIn("dispute", BLOCKS)

    def test_only_a_stop_that_needs_one_decision_of_the_owner_takes_an_answer(self) -> None:
        """P4-AC9: ``answerable`` names the stop and its phase, or nothing; a stopped phase stays stopped."""
        answerable = engine_module.answerable
        state = planned_state("FIX")
        record = state["execution"]["phases"]["P1"]
        record["pending_fix"] = {"source": "verify", "sha": "a" * 40, "failures": []}
        self.assertIsNone(answerable(state))  # no stop at all
        engine_module._block(state, "loop", now=NOW, detail="P1: 4 unsuccessful fix rounds")
        self.assertEqual(answerable(state), ("loop", "P1"))
        record["stage"] = "DISPUTE"
        self.assertIsNone(answerable(state))  # loop protection stops a phase in FIX only
        engine_module._block(state, "dispute_unsettled", now=NOW, detail="P1: two experts could not decide R1")
        self.assertEqual(answerable(state), ("dispute_unsettled", "P1"))
        record["pending_fix"] = None
        self.assertIsNone(answerable(state))  # nothing to fix: the state was changed outside the module
        record.update(stage="FIX", pending_fix={"source": "review", "round": 1, "findings": ["R1"]})
        for code in ("gate_refused", "review_blocked", "merge_unknown", "missing_work", "phase_stopped"):
            engine_module._block(state, code, now=NOW, detail="P1")
            self.assertIsNone(answerable(state), code)
        asking = blank_state()
        asking["survey"] = {"understanding": "x"}
        asking["prep"] = "ASK"
        asking["questions"] = [stored_question("Q1")]
        settle(asking, NOW)
        self.assertEqual(asking["wait"]["state"], "NEEDS_OWNER")
        self.assertIsNone(answerable(asking))  # a product question is answered as a question
        stopped = planned_state("STOPPED")
        self.assertEqual(self.name(stopped), ("ESCALATE", "P1"))
        self.assertEqual(next_action(stopped).reason, BLOCKS["phase_stopped"].reason)
        settle(stopped, NOW)
        self.assertEqual(stopped["wait"]["state"], "BLOCKED")
        self.assertTrue(engine_module.is_stop(stopped["wait"]))
        self.assertEqual(stopped["prep"], "EXEC")  # a stopped phase is not done: the run does not finish

    def test_a_recorded_limit_issues_nothing_and_a_wait_nothing_watches_says_so(self) -> None:
        state = planned_state("IMPLEMENT")
        state["limit"] = {"at": NOW, "until": None, "revision": 3, "scope": "unknown", "source": "owner",
                          "session": None}
        self.assertEqual(next_action(state).name, "NONE")
        self.assertEqual(next_action(state).reason, engine_module.LIMIT_REASON)
        self.assertEqual(self.name(state, ignore_pause=True), ("IMPLEMENT", "P1"))
        settle(state, NOW)
        self.assertEqual((state["wait"]["state"], state["wait"]["wake"]), ("WAIT_LIMIT", "none"))
        self.assertIn("unknown", state["wait"]["observation"])
        state["limit"]["until"] = "2030-01-01T05:00:00Z"
        settle(state, NOW)
        self.assertIn("resets at 2030-01-01T05:00:00Z as recorded", state["wait"]["observation"])
        validate_state(state)
        for code in ("gate_wait", "costs_unknown", "merge_unknown", "post_merge_unknown"):
            self.assertEqual(BLOCKS[code].wake, "none", code)
        blocked = planned_state("MERGE_CHECK")
        engine_module._block(blocked, "gate_wait", now=NOW, recheck=True)
        self.assertEqual((blocked["wait"]["state"], blocked["wait"]["wake"]), ("BLOCKED", "none"))

    def test_the_identifier_of_an_agent_action_follows_the_work(self) -> None:
        state = planned_state("IMPLEMENT")
        key = engine_module.action_key
        self.assertEqual(key(state, next_action(state)), "P1-implement-0")
        state["execution"]["phases"]["P1"]["disputes"]["count"] = 2
        self.assertEqual(key(state, next_action(state)), "P1-implement-0-d2")
        state["execution"]["phases"]["P1"]["stage"] = "REVIEW"
        self.assertEqual(key(state, next_action(state)), "P1-review-r2")
        self.assertIsNone(key(planned_state("MERGE_CHECK"), next_action(planned_state("MERGE_CHECK"))))

    def test_every_block_is_found_again_from_its_observation(self) -> None:
        for code, block in BLOCKS.items():
            with self.subTest(code=code):
                self.assertIs(block_for(block.reason + ": some detail"), block)
                self.assertTrue(block.recommendation and block.question.endswith("?"))
        self.assertNotIn(block_for("something else"), BLOCKS.values())


class ValidatorTest(unittest.TestCase):
    def test_request_fills_the_optional_fields(self) -> None:
        self.assertEqual(
            validate_request({"text": "Do it"}),
            {
                "text": "Do it", "plan_file": None, "target": None, "project": None, "language": None,
                "plan_only": False, "simulate": False, "grants": [], "store": "local", "store_public": False,
                "store_deploy_unknown": False, "merge_method": None, "target_checks": "auto",
                "loop": {"same_error": 2, "fix_rounds": 2, "after_analysis": 1},
                "model_priority": None, "model_strict": None, "recovery": None, "history_public": False,
                "timezone": None, "plan_mode": None, "explicit": {},
            },
        )

    def test_the_first_answer_says_that_a_time_zone_is_not_known(self) -> None:
        from gvidanto import guide, zones

        self.assertFalse(zones.is_known("No/Such"))
        for name in (None, "UTC", "utc", "local"):
            self.assertTrue(zones.is_known(name), name)
        action = {"action": "NONE", "reason": "x", "phase_id": None, "expected_revision": 0,
                  "inputs": {"timezone_notice": "This computer has no data"}}
        self.assertIn("`inputs.timezone_notice` says, once", guide.for_action(action)[0])

    def test_a_time_zone_is_a_name(self) -> None:
        self.assertEqual(validate_request({"text": "Do it", "timezone": "Europe/Berlin"})["timezone"], "Europe/Berlin")
        for bad in ("../x", "Berlin; rm", 3, ""):
            with self.subTest(value=bad), self.assertRaises(ValidationError) as caught:
                validate_request({"text": "Do it", "timezone": bad})
            self.assertIn("request.timezone", " ".join(caught.exception.problems))

    def test_a_request_names_only_what_the_owner_gave_for_this_run(self) -> None:
        """What a request leaves out comes from the saved settings or the defaults, not from the request."""
        self.assertEqual(validate_request({"text": "Do it", "target_checks": None, "merge_method": None,
                                           "loop": None, "model_priority": None, "model_strict": None,
                                           "recovery": None})["explicit"], {})
        given = validate_request({
            "text": "Do it", "target_checks": "auto", "merge_method": "rebase", "loop": {"fix_rounds": 5},
            "model_priority": " Opus, sonnet,opus ", "recovery": "manual",
        })
        self.assertEqual(given["explicit"], {
            "workflow.target_checks": "auto", "workflow.merge_method": "rebase", "limits.fix_rounds": 5,
            "models.priority": ["opus", "sonnet"], "recovery.auto": False,
        })
        self.assertEqual((given["model_priority"], given["recovery"]), (["opus", "sonnet"], "manual"))
        strict = validate_request({"text": "Do it", "model_strict": "Opus", "recovery": "auto"})
        self.assertEqual(strict["explicit"], {"models.strict": "opus", "recovery.auto": True})
        self.assertEqual(validate_request({"text": "Do it", "model_priority": ["haiku"]})["model_priority"], ["haiku"])
        cases = (
            ({"model_priority": "gpt"}, "request.model_priority"),
            ({"model_priority": ""}, "request.model_priority"),
            ({"model_priority": 3}, "request.model_priority"),
            ({"model_strict": "opus,sonnet"}, "request.model_strict"),
            ({"model_strict": ["opus"]}, "request.model_strict"),
            ({"model_strict": "opus", "model_priority": "sonnet"}, "not both"),
            ({"recovery": "on"}, "request.recovery"),
            ({"recovery": True}, "request.recovery"),
        )
        for extra, fragment in cases:
            with self.subTest(extra=extra), self.assertRaises(ValidationError) as caught:
                validate_request({"text": "Do it", **extra})
            self.assertIn(fragment, " ".join(caught.exception.problems))

    def test_the_loop_limits_of_a_request(self) -> None:
        """P3-AC6: the counters of loop protection come from the request, checked for type and bounds."""
        self.assertEqual(validate_request({"text": "Do it", "loop": {"fix_rounds": 5}})["loop"],
                         {"same_error": 2, "fix_rounds": 5, "after_analysis": 1})
        self.assertEqual(validate_request({"text": "Do it", "loop": None})["loop"]["fix_rounds"], 2)
        cases = (
            ({"fix_rounds": 0}, "request.loop.fix_rounds"),
            ({"same_error": "2"}, "request.loop.same_error"),
            ({"after_analysis": 11}, "request.loop.after_analysis"),
            ({"cap": 1}, "unknown cap"),
            ([3], "request.loop: expected an object"),
        )
        for loop, part in cases:
            with self.subTest(loop=loop), self.assertRaises(ValidationError) as caught:
                validate_request({"text": "Do it", "loop": loop})
            self.assertIn(part, "\n".join(caught.exception.problems))

    def test_request_problems_are_reported_together(self) -> None:
        bad = {
            "text": " ",
            "target": "bad..name",
            "project": "Not A Slug",
            "language": "english please",
            "plan_only": "yes",
            "extra": 1,
            "grants": [
                {"kind": "push", "decision": "granted", "quote": ""},
                {"kind": "fly", "decision": "maybe", "quote": "x"},
                {"kind": "merge", "decision": "granted"},
            ],
        }
        with self.assertRaises(ValidationError) as caught:
            validate_request(bad)
        text = "\n".join(caught.exception.problems)
        for part in ("unknown extra", "request.text", "request.target", "request.project", "request.language",
                     "request.plan_only", "grants[0].quote", "grants[1].kind", "grants[1].decision", "grants[2]"):
            self.assertIn(part, text)
        for value in (None, [], "text"):
            with self.assertRaises(ValidationError):
                validate_request(value)

    def test_the_merge_method_of_a_request(self) -> None:
        for method in ("merge", "squash", "rebase", None):
            self.assertEqual(validate_request({"text": "Do it", "merge_method": method})["merge_method"], method)
        for method in ("fast-forward", "", 3, True):
            with self.subTest(method=method), self.assertRaises(ValidationError) as caught:
                validate_request({"text": "Do it", "merge_method": method})
            self.assertIn("request.merge_method", "\n".join(caught.exception.problems))

    def test_implementation_result(self) -> None:
        findings = [dict(FINDING), dict(FINDING, id="R2", blocking=False)]
        good = {
            "summary": " added bye ",
            "criteria": [{"id": "P1-AC1", "how": "call it"}],
            "findings": [{"id": "R1", "resolution": "fixed", "regression_test": "tests\\test_bye.py"}],
        }
        result = validate_implementation(good, criteria_ids=["P1-AC1"], findings=findings)
        self.assertEqual(result["summary"], "added bye")
        self.assertEqual(result["findings"][0]["regression_test"], "tests/test_bye.py")
        self.assertEqual(result["proposed_checks"], [])

    def test_implementation_result_problems(self) -> None:
        cases = {
            "missing summary": {},
            "unknown extra": {"summary": "x", "extra": 1},
            "result.summary": {"summary": " "},
            "is not a criterion": {"summary": "x", "criteria": [{"id": "P9-AC1", "how": "x"}]},
            "is not an open finding": {"summary": "x", "findings": [{"id": "R7", "resolution": "fixed"}]},
            "expected one of fixed, disputed": {"summary": "x", "findings": [{"id": "R1", "resolution": "done"}]},
            "needs the evidence": {"summary": "x", "findings": [{"id": "R1", "resolution": "disputed"}]},
            "relative to the work tree": {
                "summary": "x", "findings": [{"id": "R1", "resolution": "fixed", "regression_test": "../x.py"}],
            },
            "the blocking finding R1 is not answered": {"summary": "x"},
        }
        for expected, payload in cases.items():
            with self.subTest(expected=expected), self.assertRaises(ValidationError) as caught:
                validate_implementation(payload, criteria_ids=["P1-AC1"], findings=[dict(FINDING)])
            self.assertIn(expected, "\n".join(caught.exception.problems))
        with self.assertRaises(ValidationError):
            validate_implementation(["summary"], criteria_ids=[], findings=[])


class GoalOrderTest(Scenario):
    """P1-AC3: a goal is surveyed, asked and planned before anything is built."""

    push = True

    def test_nothing_is_built_before_the_answers(self) -> None:
        self.remember()
        result = self.start()
        self.assertEqual((result.action["action"], result.actor, result.role), ("SURVEY", "agent", "planner"))
        self.assertEqual(result.state["prep"], "SURVEY")
        self.assertEqual(self.state()["mode"], "GOAL")
        revision = result.action["expected_revision"]
        for name, payload in (("PLAN", plan_payload()), ("IMPLEMENT", {"summary": "done"}), ("SHOW_PLAN", {})):
            with self.subTest(before="survey", action=name):
                call = lambda: self.engine().submit(name, revision, payload)  # noqa: E731
                self.assert_refused(ActionMismatch, call, "the run waits for SURVEY")
        self.assert_untouched()

        result = self.submit(result, survey_payload())
        self.assertEqual((result.action["action"], result.actor), ("ASK_OWNER", "owner"))
        self.assertEqual(
            [item["id"] for item in result.action["inputs"]["questions"]],
            ["Q1", "G-push", "G-pull_request", "G-background", "G-run_checks", "G-rewrite"],
        )
        revision = result.action["expected_revision"]
        for name, payload in (("PLAN", plan_payload()), ("IMPLEMENT", {"summary": "done"})):
            with self.subTest(before="answers", action=name):
                call = lambda: self.engine().submit(name, revision, payload)  # noqa: E731
                self.assert_refused(ActionMismatch, call, "the run waits for ASK_OWNER")
        self.assertIsNone(self.state()["plan"])
        self.assert_untouched()

        result = self.answer(result)
        self.assertEqual((result.action["action"], result.role), ("PLAN", "planner"))
        self.assert_untouched()
        result = self.submit(result, plan_payload())
        self.assertEqual((result.action["action"], result.actor), ("SHOW_PLAN", "manager"))
        self.assert_untouched()
        self.assertEqual(self.seen, ["SURVEY", "ASK_OWNER", "PLAN", "SHOW_PLAN"])

    def test_a_goal_needs_a_question_and_a_plan_needs_every_answer(self) -> None:
        result = self.start()
        self.assert_refused(
            ValidationError, lambda: self.submit(result, survey_payload(questions=())), "at least one clarification"
        )
        result = self.submit(result, survey_payload(questions=(WORDING, NOTES)))
        # The question that is not material stays a question: it is answered too.
        result = self.answer(result, only=["Q1", "G-push", "G-pull_request", "G-background", "G-run_checks", "G-rewrite"])
        self.assertEqual(result.action["action"], "ASK_OWNER")
        self.assertEqual([item["id"] for item in result.action["inputs"]["questions"]], ["Q2"])
        self.assert_refused(
            ActionMismatch,
            lambda: self.engine().submit("PLAN", result.action["expected_revision"], plan_payload()),
        )
        result = self.answer(result, {"Q2": "yes, one line"})
        self.assertEqual(result.action["action"], "PLAN")
        # Every answer has to be visible in the plan.
        self.assert_refused(ValidationError, lambda: self.submit(result, plan_payload()), "the answer to Q2")
        result = self.submit(result, plan_payload(covered=("Q1", "Q2")))
        self.assertEqual(result.action["action"], "SHOW_PLAN")

    def test_the_plan_handler_itself_refuses_without_survey_and_answers(self) -> None:
        """A second lock behind the rule of the next action: the handler looks for itself."""
        pending = engine_module.Pending("PLAN", None, "a reason")
        started = self.start()
        for label, state in (("no survey", self.state()), ("an open question", None)):
            if state is None:
                self.submit(started, survey_payload())
                state = self.state()
                self.assertTrue(any(item["status"] == "open" for item in state["questions"]))
            with self.subTest(case=label):
                before = copy.deepcopy(state)
                with self.assertRaises(ActionMismatch):
                    self.engine()._on_plan(state, pending, plan_payload(), NOW)
                self.assertEqual(state, before)

    def test_new_questions_of_the_planner_and_the_limit_of_rounds(self) -> None:
        result = self.to_plan()
        number = 2
        while True:
            question = {"id": f"Q{number}", "text": "One more thing?", "reason": "the answer left a gap"}
            result = self.submit(result, {"questions": [question]})
            if result.action["action"] != "ASK_OWNER":
                break
            self.assertEqual([item["id"] for item in result.action["inputs"]["questions"]], [f"Q{number}"])
            result = self.answer(result, {f"Q{number}": "as you like"})
            self.assertEqual(result.action["action"], "PLAN")
            number += 1
        self.assertEqual(result.action["action"], "ESCALATE")
        self.assertEqual(result.action["reason"], "clarification did not converge")
        self.assertEqual(result.state["wait"], "BLOCKED")
        self.assertEqual(self.state()["counters"]["survey_rounds"], 3)
        self.assertEqual(number, 4)
        self.assertEqual(self.branches(), ["main"])


class AnswersShapeThePlanTest(Scenario):
    """P1-AC4: the same request with other answers gives another plan."""

    def run_with(self, choice: str) -> dict[str, Any]:
        result = self.answer(self.to_ask(), {"Q1": choice})
        self.assertEqual(result.action["action"], "PLAN")
        self.assertEqual([item["id"] for item in result.action["inputs"]["answers"]], ["Q1"])
        brief = Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8")
        self.assertIn(f"option {choice}", brief)
        self.assertIn(f"Take {choice}", brief)
        result = self.submit(result, planner(result.action["inputs"]))
        self.assertEqual(result.action["action"], "SHOW_PLAN")
        state = self.state()
        self.assertEqual(state["request"]["text"], REQUEST)
        self.engine().archive()
        return state

    def test_two_answer_sets_give_different_criteria(self) -> None:
        short, long = self.run_with("short"), self.run_with("long")
        criteria = [[item["text"] for item in state["plan"]["phases"][0]["criteria"]] for state in (short, long)]
        self.assertEqual(criteria, [[CRITERION["short"]], [CRITERION["long"]]])
        self.assertNotEqual(short["plan"], long["plan"])
        for state, choice in ((short, "short"), (long, "long")):
            answer = state["questions"][0]["answer"]
            self.assertEqual((answer["choice"], answer["quote"]), (choice, f"Take {choice}"))
            self.assertTrue(state["plan"]["coverage"][0]["requirement"].startswith("Q1"))

    def test_a_delegated_decision_must_become_a_visible_assumption(self) -> None:
        result = self.to_ask(permissions=(), checks=())
        answers = [{"id": "Q1", "quote": "you decide", "delegated": True}, {"id": "G-background", "quote": "I resume it myself", "choice": "refuse"}]
        result = self.submit(result, {"answers": answers})
        self.assertEqual(result.action["action"], "PLAN")
        self.assert_refused(ValidationError, lambda: self.submit(result, plan_payload(checks=())), "Q1 was delegated")
        result = self.submit(result, plan_payload(checks=(), assumptions=["Q1: the short text is used"]))
        self.assertEqual(result.action["inputs"]["assumptions"], ["Q1: the short text is used"])


class SecretsTest(Scenario):
    """A secret is never stored, and no text of the work is rewritten to keep one out."""

    token = "ghp_" + "a1B2" * 9

    def test_a_criterion_keeps_its_words(self) -> None:
        """Words such as "token" or "Authorization:" do not make a criterion a secret."""
        result = self.to_plan()
        wording = "Authorization: only admins may call bye, and a token expiration_timestamp is stored"
        payload = plan_payload()
        payload["phases"][0]["criteria"][0]["text"] = wording
        result = self.submit(result, payload)
        self.assertEqual(result.action["action"], "SHOW_PLAN")
        self.assertEqual(self.state()["plan"]["phases"][0]["criteria"][0]["text"], wording)
        plan = (self.root / "projects" / result.state["project_id"] / "PLAN.md").read_text(encoding="utf-8")
        self.assertIn(wording, plan)
        result = self.submit(result, {})
        brief = Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8")
        self.assertIn(wording, brief)

    def test_a_criterion_of_a_supplied_plan_keeps_its_words(self) -> None:
        wording = "Authorization: only admins may call bye"
        write(self.project / "docs" / "plan-auth.md", PLAN_FILE.replace("greet still works", wording))
        real_git(self.project, "add", "-A")
        real_git(self.project, "commit", "--quiet", "-m", "a plan with a criterion about authorization")
        result = self.start("Carry out the plan in docs/plan-auth.md", plan_file="docs/plan-auth.md")
        self.assertEqual((result.action["action"], result.state["mode"]), ("PLAN", "PLAN"))
        payload = source_plan_payload()
        payload["phases"][0]["criteria"][1]["text"] = wording
        result = self.submit(result, payload)
        self.assertEqual(result.action["action"], "SHOW_PLAN")
        self.assertEqual(
            [item["text"] for item in self.state()["plan"]["phases"][0]["criteria"]],
            ["bye returns the farewell text", wording],
        )

    def test_a_plan_with_a_credential_is_refused_not_rewritten(self) -> None:
        result = self.to_plan()
        payload = plan_payload()
        payload["phases"][0]["criteria"][0]["text"] = "bye sends Authorization: Bearer abcDEF0123456789abcDEF"
        error = self.assert_refused(ValidationError, lambda: self.submit(result, payload), "looks like a credential")
        problems = "\n".join(error.problems)  # type: ignore[attr-defined]
        self.assertIn("plan.phases[0].criteria[0].text", problems)
        self.assertNotIn("abcDEF0123456789abcDEF", problems)
        self.assertIsNone(self.state()["plan"])
        # The same plan without the value is taken.
        self.assertEqual(self.submit(result, plan_payload()).action["action"], "SHOW_PLAN")

    def test_a_request_with_a_credential_starts_nothing(self) -> None:
        self.remember()
        request = {"text": f"Add export. Use the token {self.token} for the API", "simulate": True}
        with self.assertRaises(ValidationError) as caught:
            self.engine().start(request)
        shown = caught.exception.message + "\n".join(caught.exception.problems)
        self.assertIn("looks like a credential", shown)
        self.assertIn("request.text", shown)
        self.assertNotIn(self.token, shown)
        self.assertFalse(self.root.exists())
        self.assert_untouched()

    def test_a_plan_file_with_a_credential_starts_nothing(self) -> None:
        write(self.project / "docs" / "plan-secret.md", PLAN_FILE + f"\nDeploy with the token {self.token}.\n")
        self.remember()
        request = {"text": "Carry out the plan", "plan_file": "docs/plan-secret.md", "simulate": True}
        with self.assertRaises(ValidationError) as caught:
            self.engine().start(request)
        shown = caught.exception.message + "\n".join(caught.exception.problems)
        self.assertIn("the plan file holds what looks like a credential", shown)
        self.assertNotIn(self.token, shown)
        self.assertFalse(self.root.exists())

    def test_a_survey_with_a_credential_is_refused_not_rewritten(self) -> None:
        """Neither what the Planner understood nor a command it proposes is stored with a value in it."""
        result = self.start()
        cases = {
            "survey.understanding": lambda payload: payload.update(understanding=f"The upload needs the key {self.token}."),
            "survey.proposed_checks[0].argv[2]": lambda payload: payload["proposed_checks"].insert(
                0, {"id": "api", "title": "the API answers", "argv": ["curl", "-H", "Authorization: Bearer abcDEF0123456789abcDEF"]}
            ),
        }
        for place, change in cases.items():
            with self.subTest(place=place):
                payload = survey_payload()
                payload.setdefault("proposed_checks", [])
                change(payload)
                error = self.assert_refused(ValidationError, lambda: self.submit(result, payload), "looks like a credential")
                problems = "\n".join(error.problems)  # type: ignore[attr-defined]
                self.assertIn(place, problems)
                self.assertNotIn(self.token, problems)
                self.assertNotIn("abcDEF0123456789abcDEF", problems)
                self.assertIsNone(self.state()["survey"])
        for name, data in tree(self.root).items():
            self.assertNotIn(self.token.encode(), data, name)
            self.assertNotIn(b"abcDEF0123456789abcDEF", data, name)
        # The same survey without the value is taken.
        self.assertIn(self.submit(result, survey_payload()).action["action"], ("ASK_OWNER", "PLAN"))

    def test_a_review_report_with_a_credential_is_refused_not_rewritten(self) -> None:
        """The Implementer works from the words of a finding, so they are never changed."""
        result = self.to_review()
        payload = report(result.action["inputs"])
        payload["criteria"][0]["evidence"] = f"Works. I used the token {self.token} to try it."
        error = self.assert_refused(ValidationError, lambda: self.submit(result, payload), "looks like a credential")
        problems = "\n".join(error.problems)  # type: ignore[attr-defined]
        self.assertIn("report.criteria[0].evidence", problems)
        self.assertNotIn(self.token, problems)
        self.assertEqual(self.state()["execution"]["phases"]["P1"]["reviews"], [])
        # The same report without the value is taken.
        self.submit(result, report(result.action["inputs"]))
        self.assertEqual(len(self.state()["execution"]["phases"]["P1"]["reviews"]), 1)


class PlanModeTest(Scenario):
    """P1-AC5: a supplied plan keeps its stages; a late right is asked first."""

    push = True
    grants = [
        {"kind": "push", "decision": "granted", "quote": "You may push the phase branches"},
        {"kind": "pull_request", "decision": "granted", "quote": "Open the pull requests"},
        # Manual operation or wake-ups is decided at the start as well (P8-AC2); here it comes with the request.
        {"kind": "background", "decision": "refused", "quote": "I resume it myself"},
    ]

    def start_plan(self, **request: Any) -> engine_module.Result:
        request.setdefault("grants", self.grants)
        return self.start("Carry out the plan in docs/plan.md", plan_file="docs/plan.md", **request)

    def test_complete_stages_and_rights_need_no_survey_and_one_word_about_the_reading(self) -> None:
        self.remember()
        result = self.start_plan()
        self.assertEqual((result.action["action"], result.state["mode"]), ("PLAN", "PLAN"))
        state = self.state()
        source = state["request"]["plan_source"]
        self.assertEqual(source["path"], "docs/plan.md")
        self.assertEqual(source["commit"], self.base_sha)
        copy_path = self.root / "projects" / state["project_id"] / "source-plan.md"
        self.assertEqual(copy_path.read_text(encoding="utf-8"), PLAN_FILE)
        self.assertEqual([item["id"] for item in result.action["inputs"]["stages"]], ["P1", "P2"])
        brief = Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8")
        for part in (str(copy_path), "criterion (copy exactly): greet still works", "push: granted",
                     "You may push the phase branches"):
            self.assertIn(part, brief)
        self.assert_untouched()

        result = self.submit(result, source_plan_payload())
        self.assertEqual(result.action["action"], "SHOW_PLAN")
        result = self.submit(result, {})
        self.assertEqual((result.action["action"], result.action["phase_id"]), ("IMPLEMENT", "P1"))
        self.assertEqual(self.seen, ["PLAN", "SHOW_PLAN", "IMPLEMENT"])
        plan = self.state()["plan"]
        self.assertEqual([phase["id"] for phase in plan["phases"]], ["P1", "P2"])
        self.assertEqual(
            [[(item["text"], item["origin"]) for item in phase["criteria"]] for phase in plan["phases"]],
            [
                [("bye returns the farewell text", "source"), ("greet still works", "source")],
                [("the notes name the new function", "source")],
            ],
        )
        self.assertEqual([(item["id"], item["answer"]["choice"]) for item in self.state()["questions"]], [("M-reading-1", "right")])

    def test_a_right_of_the_last_phase_is_asked_before_the_first_phase(self) -> None:
        self.remember()
        result = self.submit(self.start_plan(), source_plan_payload(last=["deploy"]))
        result = self.submit(result, {})
        self.assertEqual(result.action["action"], "ASK_OWNER")
        self.assertEqual([item["id"] for item in result.action["inputs"]["questions"]],
                         ["G-deploy", "G-rewrite"])
        self.assertEqual(result.state["wait"], "WAIT_PERMISSION")
        self.assertEqual(self.events("phase_prepared"), [])
        self.assert_untouched()
        # Stepping and resuming carry no answer.
        for call in (self.engine().step, self.engine().resume):
            again = call()
            self.assertEqual(again.action["action"], "ASK_OWNER")
            self.assertEqual(again.action["expected_revision"], result.action["expected_revision"])
        self.assert_untouched()
        result = self.answer(result, rights="refuse")
        self.assertEqual((result.action["action"], result.action["phase_id"]), ("IMPLEMENT", "P1"))
        grants = {item["kind"]: item["decision"] for item in self.state()["grants"]}
        self.assertEqual(
            grants, {"push": "granted", "pull_request": "granted", "background": "refused", "deploy": "refused",
                     "rewrite": "refused"}
        )
        self.assertEqual(self.seen, ["PLAN", "SHOW_PLAN", "ASK_OWNER", "IMPLEMENT"])

    def test_a_changed_stage_is_refused(self) -> None:
        result = self.start_plan()
        dropped = source_plan_payload()
        del dropped["phases"][1]
        self.assert_refused(ValidationError, lambda: self.submit(result, dropped), "stage P2")
        reworded = source_plan_payload()
        reworded["phases"][0]["criteria"][1]["text"] = "greet keeps working"
        self.assert_refused(ValidationError, lambda: self.submit(result, reworded), "missing or reworded")
        self.assertIsNone(self.state()["plan"])

    def test_a_missing_plan_file_creates_nothing(self) -> None:
        self.remember()
        for name in ("docs/absent.md", "../outside.md"):
            with self.subTest(name=name), self.assertRaises(SourceMissing):
                self.engine().start({"text": "Carry it out", "plan_file": name, "simulate": True})
            self.assertFalse(self.root.exists())
        self.assert_untouched()

    def test_a_lost_copy_is_restored_only_from_identical_bytes(self) -> None:
        result = self.start_plan()
        copy_path = self.root / "projects" / result.state["project_id"] / "source-plan.md"
        copy_path.unlink()
        self.assertEqual(self.step().action["action"], "PLAN")
        self.assertEqual(copy_path.read_text(encoding="utf-8"), PLAN_FILE)
        copy_path.unlink()
        write(self.project / "docs" / "plan.md", PLAN_FILE + "\n## Phase 3: More\n")
        with self.assertRaises(SourceMissing):
            self.engine().step()
        self.assertFalse(copy_path.exists())

    def test_a_refused_right_of_every_phase_stops_before_the_first_branch(self) -> None:
        self.remember()
        refused = [dict(self.grants[0], decision="refused", quote="Do not push"), *self.grants[1:]]
        result = self.submit(self.start_plan(grants=refused), source_plan_payload())
        result = self.submit(result, {})
        self.assertEqual(result.action["action"], "ESCALATE")
        self.assertEqual(result.action["reason"], "a right that every phase needs was not granted: push")
        self.assertEqual(result.state["wait"], "BLOCKED")
        self.assert_untouched()


class AskTest(Scenario):
    """P1-AC6: answers are the owner's; nothing else decides anything."""

    def test_partial_answers_leave_exactly_the_rest_open(self) -> None:
        result = self.to_ask(questions=(WORDING, NOTES))
        self.assertEqual(
            [item["id"] for item in result.action["inputs"]["questions"]], ["Q1", "Q2", "G-background", "G-run_checks"]
        )
        self.assertEqual(result.state["wait"], "NEEDS_OWNER")
        first = result.action["inputs"]["result_file"]
        result = self.answer(result, only=["Q2"])
        self.assertEqual(result.action["action"], "ASK_OWNER")
        self.assertEqual(
            [item["id"] for item in result.action["inputs"]["questions"]], ["Q1", "G-background", "G-run_checks"]
        )
        self.assertNotEqual(result.action["inputs"]["result_file"], first)
        state = self.state()
        self.assertEqual([item["status"] for item in state["questions"]], ["open", "resolved", "open", "open"])
        self.assertEqual((state["grants"], state["agreed_checks"]), ([], []))
        result = self.answer(result, only=["Q1"])
        self.assertEqual([item["id"] for item in result.action["inputs"]["questions"]], ["G-background", "G-run_checks"])
        self.assertEqual(result.state["wait"], "WAIT_PERMISSION")
        result = self.answer(result)
        self.assertEqual(result.action["action"], "PLAN")
        self.assertEqual(self.state()["agreed_checks"], [CHECK["argv"]])

    def test_step_resume_and_a_repeated_start_carry_no_answer(self) -> None:
        result = self.to_ask()
        before = tree(self.root)
        calls = {
            "step": lambda: self.engine().step(),
            "resume": lambda: self.engine().resume(),
            "start": lambda: self.engine().start({"text": "Something else entirely", "simulate": True}),
            "start with grants": lambda: self.engine().start(
                {"text": REQUEST, "grants": [{"kind": "run_checks", "decision": "granted", "quote": "run them"}]}
            ),
        }
        for name, call in calls.items():
            with self.subTest(call=name):
                if name == "start with grants":
                    # A real request against a simulated run: refused, so its grants reach nothing (D-113).
                    with self.assertRaises(RunConflict):
                        call()
                    self.assertEqual(tree(self.root), before, f"{name} changed a file")
                    continue
                again = call()
                if name == "start":
                    self.assertEqual(again.action["action"], "NONE")
                    self.assertEqual(
                        again.action["inputs"], {"resumed_existing": True, "run_action": result.action["action"]}
                    )
                else:
                    self.assertEqual(again.action, result.action)
                self.assertEqual(again.to_dict()["state"], result.to_dict()["state"])
                self.assertEqual(tree(self.root), before, f"{name} changed a file")
        state = self.state()
        self.assertEqual((state["grants"], state["agreed_checks"]), ([], []))
        self.assertEqual(state["request"]["text"], REQUEST)

    def test_a_delegated_or_silent_answer_grants_nothing(self) -> None:
        result = self.to_ask()
        payloads = {
            "delegating technical decisions grants no right": [
                {"id": "Q1", "quote": "Take short", "choice": "short"},
                {"id": "G-run_checks", "quote": "decide the technical details yourself", "delegated": True},
            ],
            "never decided by free text": [{"id": "G-run_checks", "quote": "ok", "text": "yes, go on"}],
            "decided only by grant or refuse": [{"id": "G-run_checks", "quote": "ok", "choice": "short"}],
            "silence answers nothing": [],
            "the owner's own words are required": [{"id": "G-run_checks", "choice": "grant", "quote": " "}],
        }
        for expected, answers in payloads.items():
            with self.subTest(expected=expected):
                self.assert_refused(ValidationError, lambda: self.submit(result, {"answers": answers}), expected)
        state = self.state()
        self.assertEqual((state["grants"], state["agreed_checks"]), ([], []))
        self.assertEqual([item["status"] for item in state["questions"]], ["open", "open", "open"])
        # A delegated product question is an answer; the rights stay open.
        result = self.submit(result, {"answers": [{"id": "Q1", "quote": "you decide", "delegated": True}]})
        self.assertEqual([item["id"] for item in result.action["inputs"]["questions"]], ["G-background", "G-run_checks"])
        self.assertEqual(self.state()["grants"], [])

    def test_a_plan_only_run_never_implements_without_an_order(self) -> None:
        self.push = True
        self.remember()
        result = self.submit(self.start(plan_only=True), survey_payload())
        # No right of execution is asked while only a plan is wanted.
        self.assertEqual([item["id"] for item in result.action["inputs"]["questions"]], ["Q1"])
        result = self.submit(self.answer(result), plan_payload())
        self.assertIn("nothing is implemented until the owner orders", result.action["inputs"]["next"])
        result = self.submit(result, {})
        self.assertEqual((result.action["action"], result.actor), ("NONE", "none"))
        self.assertEqual(result.action["reason"], "the plan is ready; execution was not ordered")
        self.assertEqual((result.state["prep"], result.state["wait"]), ("ORDER", "DONE"))
        self.assertEqual(result.action["inputs"]["order_args"][:2], ["order", "--execute"])
        before = tree(self.root)
        for call in (self.engine().step, self.engine().resume, self.engine().step):
            again = self.note(call())
            self.assertEqual(again.action, result.action)
        self.assertEqual(tree(self.root), before)
        self.assert_untouched()
        self.assertEqual(self.seen, ["SURVEY", "ASK_OWNER", "PLAN", "SHOW_PLAN", "NONE", "NONE", "NONE", "NONE"])
        for name in ("SHOW_PLAN", "NONE", "IMPLEMENT"):
            self.assert_refused(
                ActionMismatch, lambda: self.engine().submit(name, result.action["expected_revision"], {})
            )

        for bad in ({}, {"quote": " "}, {"quote": "go", "extra": 1}, ["go"], None):
            self.assert_refused(ValidationError, lambda: self.engine().order_execute(bad), "the owner's own words")
        for bad in ("", "[]", "go ahead"):
            self.assert_refused(ValidationError, lambda: self.engine().order_execute(bad))
        # An order whose save dies is not recorded, and the state that was read stays as it was read.
        flaky = self.engine(store=FlakyStore(self.root, self.clock, fail_on=1))
        loaded, stored = self.spy_on_loads(flaky), self.projects()
        with self.assertRaises(Interrupted):
            flaky.order_execute({"quote": "Now carry out the plan"})
        self.assertEqual(self.projects(), stored)
        self.assertEqual(loaded[0][0], loaded[0][1])
        self.assertEqual(self.engine().step().action, result.action)

        result = self.note(self.engine().order_execute({"quote": "Now carry out the plan"}))
        self.assertEqual(result.action["action"], "ASK_OWNER")
        self.assertEqual(
            [item["id"] for item in result.action["inputs"]["questions"]],
            ["G-push", "G-pull_request", "G-background", "G-run_checks", "G-rewrite"],
        )
        self.assertEqual(self.events("execution_ordered")[0]["quote"], "Now carry out the plan")
        self.assertIs(self.state()["request"]["plan_only"], True)
        self.assert_untouched()
        self.assert_refused(StateError, lambda: self.engine().order_execute({"quote": "again"}), "no plan of this run")
        result = self.answer(result)
        self.assertEqual(result.action["action"], "IMPLEMENT")
        self.assertNotIn("IMPLEMENT", self.seen[:-1])


class PersistenceTest(Scenario):
    """P1-AC10: the run lives in its files and is continued from them."""

    def test_the_views_are_the_rendered_state_at_every_stage(self) -> None:
        stages = [self.start]
        stages.append(lambda: self.submit(self.step(), survey_payload()))
        stages.append(lambda: self.answer(self.step()))
        stages.append(lambda: self.submit(self.step(), plan_payload()))
        stages.append(lambda: self.submit(self.step(), {}))
        stages.append(lambda: self.implement(self.step(), {"app.py": APP + BYE}))
        for advance in stages:
            result = advance()
            state = self.state()
            directory = self.root / "projects" / state["project_id"]
            with self.subTest(action=result.action["action"]):
                views = render.views(state)
                self.assertEqual(sorted(views), ["DECISIONS.md", "PLAN.md", "STATUS.md"])
                for name, text in views.items():
                    self.assertEqual((directory / name).read_bytes(), text.encode("utf-8"), name)
                self.assertEqual([line for line in result.text.splitlines() if not line.startswith("Held by session ")],
                                 render.status_text(state).splitlines())  # who holds it is known only with the time
        self.assertEqual(result.action["action"], "REVIEW")

    def test_a_new_engine_and_store_continue_with_the_same_action(self) -> None:
        for advance in (self.to_ask, lambda: self.answer(self.step()), lambda: self.submit(self.step(), plan_payload())):
            result = advance()
            before = tree(self.root)
            # The same manager, while its lease is in force: a free lease would be
            # taken first when an agent's action is handed out (LeaseTest).
            fresh = Engine(
                self.project, store=LocalStore(self.root, self.clock), runner=Guard(), clock=self.clock,
                plugin_root=ROOT,
            )
            again = fresh.step()
            with self.subTest(action=result.action["action"]):
                self.assertEqual(again.to_dict(), result.to_dict())
                self.assertEqual(tree(self.root), before)

    def test_the_launcher_starts_and_continues_a_run_in_a_child_process(self) -> None:
        request = {"text": REQUEST, "plan_file": None, "target": None, "plan_only": False, "simulate": True,
                   "language": "en"}
        write(self.root / "run" / "inbox" / "request.json", json.dumps(request))
        answers = []
        for arguments in (
            ("start", "--request-json", ".gvidanto/run/inbox/request.json"),
            ("status",),
            ("step",),
        ):
            done = run_launcher(arguments[0], "--repo", str(self.project), *arguments[1:], "--json", cwd=self.base)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(done.stderr, b"")
            answers.append(json.loads(done.stdout.decode("utf-8")))
        started, status, step = answers
        for answer in answers:
            self.assertIs(answer["ok"], True)
            self.assertEqual(answer["action"]["action"], "SURVEY")
            self.assertEqual(answer["action"]["expected_revision"], started["action"]["expected_revision"])
            self.assertEqual(answer["state"]["language"], "en")
        self.assertEqual(step, started)
        self.assertEqual(status["action"]["inputs"], {"read_only": True})
        self.assertTrue(Path(started["action"]["inputs"]["brief_file"]).is_file())
        self.assertEqual(self.state()["request"]["text"], REQUEST)
        self.assertEqual(real_git(self.project, "status", "--porcelain"), "")


class LanguageAndSeparationTest(Scenario):
    """P1-AC12: the language follows the user; a new run inherits nothing."""

    def test_the_language_is_stored_and_follows_an_answer(self) -> None:
        result = self.start(language="ru")
        self.assertEqual((result.state["language"], self.state()["language"]), ("ru", "ru"))
        brief = Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8")
        self.assertIn("in this language: ru", brief)
        result = self.submit(result, survey_payload())
        self.assertEqual(result.state["language"], "ru")
        self.assert_refused(
            ValidationError,
            lambda: self.submit(result, {"answers": [{"id": "Q1", "quote": "a", "choice": "short"}], "language": "x y"}),
            "payload.language",
        )
        result = self.answer(result, only=["Q1"], language="pt-BR")
        self.assertEqual((result.state["language"], self.state()["language"]), ("pt-BR", "pt-BR"))
        result = self.answer(result)
        self.assertEqual(result.state["language"], "pt-BR")
        self.assertIn("in this language: pt-BR", Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8"))

    def test_a_language_switch_after_the_questions_is_recorded_on_resume(self) -> None:
        """The user may change the language at any time, not only while answering."""
        result = self.to_implement()
        self.assertIsNone(result.state["language"])
        for bad in ({"language": "x y"}, {"language": 7}, {"lang": "de"}, {"language": "de", "quote": "x"}, [], "de"):
            with self.subTest(payload=bad):
                self.assert_refused(ValidationError, lambda: self.engine().resume(bad), "language")
        resumed = self.note(self.engine().resume({"language": "de"}))
        self.assertEqual(
            (resumed.action["action"], resumed.state["language"], self.state()["language"]), ("IMPLEMENT", "de", "de")
        )
        self.assertEqual([item["language"] for item in self.events("language_changed")], ["de"])
        brief = Path(resumed.action["inputs"]["brief_file"]).read_text(encoding="utf-8")
        self.assertIn("in this language: de", brief)
        # The same language, no language and a plain resume change nothing.
        before = tree(self.root)
        for payload in ({"language": "de"}, {"language": None}, None):
            self.assertEqual(self.engine().resume(payload).state["language"], "de")
        self.assertEqual(tree(self.root), before)
        # A switch grants nothing and answers nothing.
        self.assertEqual(len(self.events("language_changed")), 1)
        self.assertEqual(self.state()["revision"], resumed.action["expected_revision"])

    def test_a_second_run_inherits_no_question_grant_or_agreed_check(self) -> None:
        result = self.to_plan()
        first = self.state()
        self.assertTrue(first["questions"] and first["grants"] and first["agreed_checks"])
        self.assert_refused(
            StateError, lambda: self.engine().start({"text": "Other work", "simulate": True, "target": "other"}),
            first["project_id"],
        )
        self.assertEqual(self.engine().archive(), first["project_id"])
        with self.assertRaises(NoActiveRun):
            self.engine().step()
        with self.assertRaises(StateError):
            self.engine().start({"text": "Other work", "simulate": True, "project": first["project_id"]})
        second = self.start("Rename greet to hello")
        self.assertEqual(second.action["action"], "SURVEY")
        state = self.state()
        self.assertNotEqual(state["project_id"], first["project_id"])
        self.assertEqual((state["questions"], state["grants"], state["agreed_checks"]), ([], [], []))
        self.assertIsNone(state["language"])
        self.assertIsNone(state["survey"])
        self.assertEqual(state["revision"], 0)
        brief = Path(second.action["inputs"]["brief_file"]).read_text(encoding="utf-8")
        self.assertNotIn("Take short", brief)
        self.assertNotIn("run_checks: granted", brief)
        # The check has to be agreed again, although the first run agreed to it.
        asked = self.submit(second, survey_payload())
        self.assertIn("G-run_checks", [item["id"] for item in asked.action["inputs"]["questions"]])
        self.assertEqual(result.action["action"], "PLAN")


class RejectionTest(Scenario):
    """P1-AC13: a stale, misplaced or invalid result changes nothing."""

    def refusals(self, result: engine_module.Result, valid: Any, wrong: str, invalid: Sequence[Any]) -> None:
        name, revision = result.action["action"], result.action["expected_revision"]
        text = valid if isinstance(valid, str) else json.dumps(valid)
        for stale in (number for number in (revision - 1, revision + 1, revision + 100) if number >= 0):
            with self.subTest(action=name, revision=stale):
                error = self.assert_refused(StaleRevision, lambda: self.engine().submit(name, stale, text))
                self.assertEqual(error.code, "STALE_REVISION")
                self.assertEqual(error.detail, {"expected": stale, "stored": revision})
        with self.subTest(action=name, wrong=wrong):
            error = self.assert_refused(ActionMismatch, lambda: self.engine().submit(wrong, revision, text))
            self.assertEqual(error.detail, {"pending": name, "submitted": wrong})
        for payload in invalid:
            with self.subTest(action=name, payload=payload):
                self.assert_refused(ValidationError, lambda: self.engine().submit(name, revision, payload))
        for bad in ("FROBNICATE", None):
            with self.subTest(action=bad):
                self.assert_refused(ValidationError, lambda: self.engine().submit(bad, revision, text))
        for bad in (True, "3", -1, 1.0, None):
            with self.subTest(revision=bad):
                self.assert_refused(ValidationError, lambda: self.engine().submit(name, bad, text))
        again = self.engine().step()
        self.assertEqual(again.action, result.action)

    def test_a_handler_works_on_a_copy_and_a_failure_leaves_the_loaded_state_alone(self) -> None:
        def handler(state: dict[str, Any], pending: Any, obj: Any, now: str) -> list[dict[str, Any]]:
            state["prep"] = "EXEC"
            state["counters"]["survey_rounds"] += 7
            raise ValidationError("refused after the state was changed")

        result = self.start()
        engine = self.engine()
        loaded = self.spy_on_loads(engine)
        with mock.patch.object(Engine, "_handlers", lambda self: {"SURVEY": handler}):
            self.assert_refused(
                ValidationError, lambda: engine.submit("SURVEY", result.action["expected_revision"], survey_payload())
            )
        # The submission loads the state once; the journal entry of the refusal reads its revision once more.
        self.assertEqual(len(loaded), 2)
        for state, before in loaded:
            self.assertEqual(state, before, "the handler changed the state it was not given a copy of")
        self.assertEqual([item["action"] for item in self.events("result_refused")], ["SURVEY"])

    def test_a_module_action_works_on_a_copy_and_an_interruption_stores_nothing(self) -> None:
        def performer(self: Engine, state: dict[str, Any], pending: Any, now: str) -> list[dict[str, Any]]:
            state["execution"]["current"] = "P1"
            state["prep"] = "DONE"
            raise Interrupted("in the middle of the action")

        self.push = True
        shown = self.to_show()
        engine = self.engine()
        loaded = self.spy_on_loads(engine)
        with mock.patch.object(Engine, "_prepare_phase", performer):
            with self.assertRaises(Interrupted):
                engine.submit("SHOW_PLAN", shown.action["expected_revision"], {})
        for state, before in loaded:
            self.assertEqual(state, before, "a module action changed the state it was not given a copy of")
        # The submission itself was stored; the interrupted action was not.
        stored = self.state()
        self.assertEqual((stored["prep"], stored["execution"]["current"]), ("EXEC", None))
        self.assertEqual(self.branches(), ["main"])
        self.assertEqual(self.step().action["action"], "IMPLEMENT")

    def test_every_stage_refuses_without_writing(self) -> None:
        junk = ["", "not json", "[]", '{"a": 1} trailing', 7, None, ["x"]]
        result = self.start()
        self.refusals(result, survey_payload(), "PLAN", [*junk, {}, {"understanding": "x", "questions": "none"}])
        result = self.submit(result, survey_payload())
        answers = {"answers": [{"id": "Q1", "quote": "short", "choice": "short"}]}
        unknown = {"answers": [{"id": "Q7", "quote": "x", "choice": "short"}]}
        self.refusals(result, answers, "SURVEY", [*junk, {}, unknown, {"answers": answers["answers"], "more": 1}])
        result = self.answer(result)
        no_criteria = plan_payload()
        no_criteria["phases"][0]["criteria"] = []
        self.refusals(result, plan_payload(), "SHOW_PLAN", [*junk, {}, {"goal": "g"}, no_criteria])
        result = self.submit(result, plan_payload())
        self.refusals(result, {}, "PLAN", [*junk, {"approved": True}])

    def test_execution_refuses_without_writing_or_committing(self) -> None:
        result = self.to_implement()
        worktree = Path(result.action["inputs"]["worktree"])
        branch = self.state()["execution"]["phases"]["P1"]["branch"]
        self.assert_refused(ValidationError, lambda: self.submit(result, {"summary": "nothing"}), "changed nothing")
        write(worktree / "app.py", APP + BYE)
        self.refusals(
            result,
            {"summary": "bye was added"},
            "REVIEW",
            ["", "not json", {}, {"summary": ""}, {"summary": "x", "criteria": [{"id": "P7-AC1", "how": "x"}]},
             {"summary": "x", "findings": [{"id": "R1", "resolution": "fixed"}]}],
        )
        self.assertEqual(self.sha(branch), self.base_sha)
        self.assertEqual(real_git(worktree, "status", "--porcelain").strip(), "M app.py")

        result = self.submit(result, {"summary": "bye was added"})
        self.assertEqual(result.action["action"], "REVIEW")
        inputs = result.action["inputs"]
        other = [
            dict(report(inputs), head_sha=self.base_sha),
            dict(report(inputs), base_sha=inputs["head_sha"]),
            dict(report(inputs), pr=inputs["pr"] + 1),
            dict(report(inputs), round=2),
            dict(report(inputs), phase_id="P2"),
            dict(report(inputs), verdict="APPROVED"),
            dict(report(inputs), criteria=[]),
            dict(report(inputs, "PASS", findings=[FINDING])),
            dict(report(inputs), summary="fine"),
        ]
        self.refusals(result, report(inputs), "IMPLEMENT", ["", "{}", *other])
        record = self.state()["execution"]["phases"]["P1"]
        self.assertEqual((record["stage"], record["reviews"]), ("REVIEW", []))
        self.assertFalse((self.root / "projects" / result.state["project_id"] / "reviews").exists())


class BackendTest(Scenario):
    """Without the simulator the plan is made and nothing is executed."""

    def drive_to_the_stop(self) -> engine_module.Result:
        result = self.note(self.engine().start({"text": REQUEST}))
        result = self.submit(result, survey_payload())
        result = self.submit(self.answer(result), plan_payload())
        self.assertEqual(result.action["action"], "SHOW_PLAN")
        self.remember()
        result = self.submit(result, {})
        self.assertEqual(result.action["action"], "ESCALATE")
        self.assertEqual(
            result.action["reason"],
            "the project has no GitHub repository as its origin; use --simulate or the demo",
        )
        self.assertEqual(result.state["wait"], "BLOCKED")
        self.assert_untouched()
        self.assertFalse((self.root / "sim").exists())
        self.assertFalse(self.runner.git_calls("fetch") or self.runner.git_calls("push"))
        return result

    def test_a_github_remote_without_simulation_works_against_github(self) -> None:
        """The run uses the REST implementation; it asks for the rights of a push and a pull request."""
        self.github_origin()
        result = self.note(self.engine().start({"text": REQUEST}))
        repo = self.state()["repo"]
        self.assertEqual(
            (repo["backend"], repo["push"], repo["host"], repo["slug"]), ("rest", True, "github.com", "example/reports")
        )
        hub = self.engine()._hub(self.state())
        self.assertIsInstance(hub, engine_module.ghrest.RestGitHub)
        self.assertEqual(hub.repo.slug, "example/reports")
        # Before the rights are asked the repository is read: may a push start workflows that cost money?
        public = (RepoFacts("example/reports", "main", private=False), Automation(workflows=("tests",)))
        with mock.patch.object(engine_module.ghrest.RestGitHub, "repo_facts", return_value=public[0]), \
                mock.patch.object(engine_module.ghrest.RestGitHub, "automation", return_value=public[1]):
            result = self.submit(result, survey_payload())
        asked = [item["id"] for item in self.state()["questions"]]
        self.assertEqual(asked, ["Q1", "G-push", "G-pull_request", "G-background", "G-run_checks", "G-rewrite"])
        self.assertFalse(self.runner.git_calls("push"))

    def test_a_private_repository_with_workflows_asks_for_paid_actions(self) -> None:
        """Review round 1, F2: workflows of a private repository use paid minutes."""
        self.github_origin()
        cases = (
            (RepoFacts("example/reports", "main", private=True), Automation(workflows=("tests",)), True),
            (RepoFacts("example/reports", "main", private=True), Automation(), False),
            (errors_module.ServerError("bad gateway"), Automation(), True),  # unknown: asked
        )
        for facts, automation, paid in cases:
            with self.subTest(facts=facts, automation=automation):
                shutil.rmtree(self.root, ignore_errors=True)
                result = self.note(self.engine().start({"text": REQUEST}))
                read = {"side_effect": facts} if isinstance(facts, BaseException) else {"return_value": facts}
                with mock.patch.object(engine_module.ghrest.RestGitHub, "repo_facts", **read), \
                        mock.patch.object(engine_module.ghrest.RestGitHub, "automation", return_value=automation):
                    self.submit(result, survey_payload())
                asked = [item["id"] for item in self.state()["questions"]]
                self.assertEqual("G-paid" in asked, paid)
                self.assertEqual("G-deploy" in asked, isinstance(facts, BaseException))

    def test_signs_of_deployments_ask_for_the_right_to_deploy(self) -> None:
        """Review round 2, F5."""
        self.github_origin()
        facts = RepoFacts("example/reports", "main", private=False)
        with_pages = RepoFacts("example/reports", "main", private=False, pages=True)
        cases = ((facts, Automation(deployments=True), True), (facts, Automation(environments=("preview",)), True),
                 (facts, Automation(unreadable=("environments",)), True),
                 # GitHub Pages alone is a sign (review of P7A, round 3); without any sign nothing is asked.
                 (with_pages, Automation(), True), (facts, Automation(), False))
        for seen, automation, wanted in cases:
            with self.subTest(automation=automation, pages=seen.pages):
                shutil.rmtree(self.root, ignore_errors=True)
                result = self.note(self.engine().start({"text": REQUEST}))
                with mock.patch.object(engine_module.ghrest.RestGitHub, "repo_facts", return_value=seen), \
                        mock.patch.object(engine_module.ghrest.RestGitHub, "automation", return_value=automation):
                    self.submit(result, survey_payload())
                asked = [item["id"] for item in self.state()["questions"]]
                self.assertIs("G-deploy" in asked, wanted)
                self.assertNotIn("G-paid", asked)

    def test_no_remote_without_simulation_stops_before_the_first_phase(self) -> None:
        real_git(self.project, "remote", "remove", "origin")
        self.drive_to_the_stop()
        repo = self.state()["repo"]
        self.assertEqual((repo["backend"], repo["push"], repo["slug"]), ("none", False, None))
        self.assertEqual([item["id"] for item in self.state()["questions"]], ["Q1", "G-run_checks"])

    def test_a_simulation_pushes_only_to_a_directory_on_this_machine(self) -> None:
        self.remember()
        with self.assertRaises(ProjectError):
            self.engine().start({"text": REQUEST}, local_remote_push=True)
        real_git(self.project, "remote", "set-url", "origin", "https://github.com/example/reports.git")
        for request in ({"text": REQUEST, "simulate": True}, {"text": REQUEST}):
            with self.subTest(request=request), self.assertRaises(ProjectError):
                self.engine().start(request, local_remote_push=True)
        self.assertFalse(self.root.exists())
        result = self.start()
        repo = self.state()["repo"]
        self.assertEqual((repo["backend"], repo["push"], repo["slug"]), ("sim", False, "example/reports"))
        self.assertEqual(result.action["action"], "SURVEY")


class StartTest(Scenario):
    def test_an_unknown_time_zone_is_said_once_at_the_start(self) -> None:
        inputs = self.start(timezone="No/Such").action["inputs"]
        self.assertIn("has no data for the time zone No/Such", inputs["timezone_notice"])
        self.assertNotIn("timezone_notice", self.engine().step().action["inputs"])

    def test_what_start_records(self) -> None:
        self.remember()
        result = self.start(project="farewell-1", language="en")
        state = self.state()
        issued = state["issued"]
        self.assertEqual(result.state, {
            "project_id": "farewell-1", "revision": 0, "mode": "GOAL", "prep": "SURVEY", "wait": None, "language": "en",
            "waiting": {
                "condition": "WORKING", "state": None, "since": None, "observation": None,
                "next_step": "the Planner reads the task and the repository and prepares the questions",
                "next_actor": "agent", "acts_next": "agent: planner", "standing": None,
                "wake_up": "the result of the issued action, submitted by the Manager", "issued": issued,
                "held": {"by": state["lease"]["owner"], "until": state["lease"]["expires_at"]},
                "limit_recorded": False, "owner_need": None,
                "limit_until": None, "continue_with": "/gvidanto:resume",
                "models": {"mode": "auto", "priority": ["fable", "opus", "sonnet"],
                           "roles": {role: list(order) for role, order in models.ROLE_DEFAULTS.items()},
                           "skipped": {}, "manager": None},
                "review": None,
                # No agreement to wake-ups is recorded yet: nothing recovers by itself.
                "recovery": {"mode": "manual", "reason": "no agreement to wake-ups is recorded", "attempts": 0,
                             "max_attempts": None, "exhausted": False, "next_try_at": None,
                             "gives_up_at": None, "wakeups_seen": 0},
                "limit_scope": None,
            },
        })
        self.assertEqual(state["policy"], models.default_policy())
        self.assertEqual(state["recovery"], {
            **models.new_recovery(), "last_models": {"planner": "fable"},
            # Which agent the first action went to: with which model, when and at which revision.
            "issue": {"id": "survey-r1", "count": 1, "model": "fable", "at": state["issued"]["at"], "revision": 0},
        })
        self.assertEqual(self.events("policy_recorded"),
                         [{**self.events("policy_recorded")[0], "mode": "auto", "recovery": "auto", "origins": {}}])
        self.assertEqual((result.action["inputs"]["model"], result.action["inputs"]["model_fallbacks"]),
                         ("fable", ["opus", "sonnet"]))
        self.assertEqual((issued["id"], issued["action"], issued["phase_id"], issued["count"]),
                         ("survey-r1", "SURVEY", None, 1))
        self.assertEqual(seconds_between(issued["at"], issued["deadline"]), leases_module.AGENT_SECONDS)
        self.assertEqual(result.action["inputs"]["action_id"], "survey-r1")
        self.assertEqual(state["repo"], {"host": None, "slug": None, "target": "main", "backend": "sim", "push": False})
        self.assertEqual(state["request"], {"text": REQUEST, "plan_source": None, "plan_only": False, "requester": None,
                                            "merge_method": None, "target_checks": "auto"})
        self.assertEqual(self.events("run_started")[0]["backend"], "sim")
        # Nothing outside .gvidanto/ changed, and Git does not see the directory.
        self.assert_untouched()
        self.assertEqual(sorted(path.name for path in self.root.iterdir()),
                         ["HISTORY.md", "gvidanto.json", "history", "making", "projects", "run"])
        self.assertEqual(list((self.root / "making").iterdir()), [])  # a note only while a directory is made
        inputs = result.action["inputs"]
        self.assertEqual(inputs["agent"], "gvidanto:planner")
        self.assertEqual(inputs["agent_fallback"], "gvidanto-planner")
        self.assertIs(inputs["fresh_context"], True)
        self.assertEqual(
            inputs["prompt"],
            f"Read the brief at {inputs['brief_file']} and follow it. Reply with the JSON object it describes "
            "and nothing else.",
        )
        self.assertEqual(Path(inputs["brief_file"]), self.root / "run" / "farewell-1" / "briefs" / "survey-r1.md")
        self.assertEqual(
            inputs["submit_args"],
            ["submit", "--action", "SURVEY", "--revision", "0", "--result-file",
             ".gvidanto/run/farewell-1/results/survey-r1.json", "--json"],
        )
        self.assertEqual(Path(inputs["result_file"]), self.project / inputs["submit_args"][6])
        self.assertTrue(Path(inputs["result_file"]).parent.is_dir())

    def test_the_target_branch(self) -> None:
        real_git(self.project, "branch", "release/1.x")
        real_git(self.project, "checkout", "--quiet", "-b", "feature")
        # P7, cloud session: a clone that records no origin/HEAD asks the remote for its default
        # branch. The branch that is checked out is somebody's work, not the target.
        real_git(self.project, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        self.assertNotIn("refs/remotes/origin/HEAD", real_git(self.project, "for-each-ref", "--format=%(refname)"))
        self.assertEqual(self.start().action["action"], "SURVEY")
        self.assertEqual(self.state()["repo"]["target"], "main")
        self.engine().archive()
        real_git(self.project, "remote", "set-head", "origin", "main")
        self.start("Second request")
        self.assertEqual(self.state()["repo"]["target"], "main")
        self.engine().archive()
        # The recorded origin/HEAD wins over the remote's answer.
        real_git(self.project, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/release/1.x")
        self.start("Recorded head")
        self.assertEqual(self.state()["repo"]["target"], "release/1.x")
        self.engine().archive()
        self.start("Third request", target="release/1.x")
        self.assertEqual(self.state()["repo"]["target"], "release/1.x")
        self.engine().archive()
        with self.assertRaises(ProjectError) as caught:
            self.engine().start({"text": "Fourth request", "simulate": True, "target": "absent"})
        self.assertIn("git fetch origin absent", str(caught.exception))
        self.assertIn("--target", str(caught.exception))
        self.assertIsNone(self.store().active_project())
        # A remote that does not answer is not guessed for: the checked-out branch is never taken instead.
        real_git(self.project, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        real_git(self.project, "remote", "set-url", "origin", str(self.base / "no such origin.git"))
        with self.assertRaises(ProjectError) as caught:
            self.engine().start({"text": "Fifth request", "simulate": True})
        self.assertIn("default branch of origin could not be read", str(caught.exception))
        self.assertIn("--target", str(caught.exception))
        self.assertIsNone(self.store().active_project())
        self.start("Fifth request", target="feature")
        self.assertEqual(self.state()["repo"]["target"], "feature")
        self.engine().archive()
        # Without any remote there is nobody to ask: the branch that is checked out is the target.
        real_git(self.project, "remote", "remove", "origin")
        self.start("Sixth request")
        self.assertEqual(self.state()["repo"]["target"], "feature")

    def test_a_default_branch_that_was_not_fetched_is_named_not_replaced(self) -> None:
        """P7 (D-092): the remote's default is the target even when this clone has no commit of it."""
        real_git(self.project, "checkout", "--quiet", "-b", "feature")
        real_git(self.project, "branch", "--quiet", "-D", "main")
        real_git(self.project, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        real_git(self.project, "update-ref", "-d", "refs/remotes/origin/main")
        with self.assertRaises(ProjectError) as caught:
            self.engine().start({"text": REQUEST, "simulate": True})
        text = str(caught.exception)
        self.assertIn("the target branch 'main' has no commit in this repository", text)
        self.assertIn("git fetch origin main", text)
        self.assertIsNone(self.store().active_project())

    def test_the_advice_for_a_target_that_was_not_fetched_works_in_a_clone_of_one_branch(self) -> None:
        """Review of P7A, round 2: a plain fetch writes no tracking ref where the clone follows one branch."""
        real_git(self.project, "checkout", "--quiet", "-b", "feature")
        real_git(self.project, "branch", "--quiet", "-D", "main")
        real_git(self.project, "remote", "set-branches", "origin", "feature")
        real_git(self.project, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")  # as git clone --single-branch
        real_git(self.project, "update-ref", "-d", "refs/remotes/origin/main")
        with self.assertRaises(ProjectError) as caught:
            self.engine().start({"text": REQUEST, "simulate": True})
        advice = "git remote set-branches --add origin main"
        self.assertIn(advice, str(caught.exception))
        # The plain fetch alone leaves the clone as it was, and the start says the same again.
        real_git(self.project, "fetch", "--quiet", "origin", "main")
        with self.assertRaises(ProjectError) as caught:
            self.engine().start({"text": REQUEST, "simulate": True})
        self.assertIn(advice, str(caught.exception))
        self.assertIsNone(self.store().active_project())
        # Followed as written, the advice makes the target known here.
        real_git(self.project, "remote", "set-branches", "--add", "origin", "main")
        real_git(self.project, "fetch", "--quiet", "origin", "main")
        self.start(REQUEST)
        self.assertEqual(self.state()["repo"]["target"], "main")

    def test_refusals_create_nothing(self) -> None:
        self.remember()
        plain = self.base / "no repository"
        plain.mkdir()
        cases: list[tuple[type[BaseException], Callable[[], Any]]] = [
            (ValidationError, lambda: self.engine().start({"text": REQUEST, "surprise": True})),
            (ValidationError, lambda: self.engine().start({"text": ""})),
            (ValidationError, lambda: self.engine().start({"text": REQUEST, "target": "a..b"})),
            (ValidationError, lambda: self.engine().start(
                {"text": REQUEST, "grants": [{"kind": "push", "decision": "granted", "quote": ""}]})),
            (ProjectError, lambda: Engine(plain, runner=self.runner, plugin_root=ROOT).start({"text": REQUEST})),
            (ProjectError, lambda: Engine(self.base / "absent", runner=self.runner, plugin_root=ROOT).start(
                {"text": REQUEST})),
            (ProjectError, lambda: Engine(self.project / "tests", runner=self.runner, plugin_root=ROOT).start(
                {"text": REQUEST})),
            (ProjectError, lambda: Engine(self.project, runner=self.runner, plugin_root=self.base).start(
                {"text": REQUEST, "simulate": True})),
        ]
        for error, call in cases:
            with self.subTest(error=error.__name__), self.assertRaises(error):
                call()
        self.assertFalse(self.root.exists())
        self.assertEqual(list(plain.iterdir()), [])
        self.assertFalse((self.project / "tests" / ".gvidanto").exists())
        self.assert_untouched()
        # The plugin's own directory is a project only on request.
        own = Engine(self.project, runner=self.runner, clock=self.clock, plugin_root=self.base)
        self.assertEqual(own.start({"text": REQUEST, "simulate": True}, allow_self=True).action["action"], "SURVEY")

    def test_no_command_runs_without_a_run(self) -> None:
        for call in (self.engine().step, self.engine().pause, self.engine().resume, self.engine().archive,
                     lambda: self.engine().submit("SURVEY", 0, {}), lambda: self.engine().order_execute({"quote": "go"})):
            with self.assertRaises(NoActiveRun):
                call()
        self.assertFalse(self.root.exists())


class StatusTest(Scenario):
    """``status`` reads. It creates and changes nothing, at any stage."""

    def look(self, expected: str) -> None:
        before = tree(self.base)
        step = self.engine().step()
        self.assertEqual(tree(self.base), before, "step changed a file")
        result = self.engine().status()
        self.assertEqual(tree(self.base), before, "status changed a file")
        self.assertEqual(result.action["action"], expected)
        self.assertEqual(
            (result.action["action"], result.action["reason"], result.action["phase_id"],
             result.action["expected_revision"]),
            (step.action["action"], step.action["reason"], step.action["phase_id"], step.action["expected_revision"]),
        )
        self.assertIs(result.action["inputs"]["read_only"], True)
        self.assertNotIn("submit_args", result.action["inputs"])
        self.assertEqual((result.text, result.state), (step.text, step.state))
        self.assertIn("Start nothing", " ".join(result.guide))

    def test_without_a_run_nothing_is_created(self) -> None:
        before = tree(self.base)
        result = self.engine().status()
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", "there is no Gvidanto run in this project"))
        self.assertEqual(result.state["project_id"], None)
        self.assertIn("There is no Gvidanto run", result.text)
        self.assertEqual(tree(self.base), before)
        self.assertFalse(self.root.exists())

    def test_every_stage(self) -> None:
        result = self.start(plan_only=True)
        self.look("SURVEY")
        result = self.submit(result, survey_payload())
        self.look("ASK_OWNER")
        self.assertEqual([item["id"] for item in self.engine().status().action["inputs"]["questions"]], ["Q1"])
        result = self.answer(result)
        self.look("PLAN")
        result = self.submit(result, plan_payload())
        self.look("SHOW_PLAN")
        result = self.submit(result, {})
        self.look("NONE")
        result = self.answer(self.note(self.engine().order_execute({"quote": "carry it out"})))
        self.look("IMPLEMENT")
        result = self.implement(result, {"app.py": APP + BYE})
        self.look("REVIEW")
        result = self.submit(result, report(result.action["inputs"], "PASS"))
        self.look("ESCALATE")
        self.engine().pause()
        self.look("NONE")


class CommandLineSafetyTest(Scenario):
    """Nothing the user typed becomes part of a command."""

    push = True
    hostile = (
        'Add a farewell function; $(touch ZEBRAMARKER) `id` "quoted" && rm -rf / | --repo /elsewhere '
        "https://example.invalid/x git@example.invalid:x ssh://example.invalid/x\n--action IMPLEMENT ZEBRAMARKER"
    )

    def check(self, result: engine_module.Result) -> None:
        inputs = result.action["inputs"]
        for key in ("submit_args", "order_args"):
            for arg in inputs.get(key, []):
                self.assertRegex(arg, SAFE_ARGUMENT)
                self.assertNotIn("ZEBRAMARKER", arg)
        for line in result.guide:
            self.assertNotIn("ZEBRAMARKER", line)
            self.assertNotIn("example.invalid", line)
        self.assertNotIn("ZEBRAMARKER", result.state["project_id"])

    def test_a_hostile_request_reaches_no_command_line(self) -> None:
        result = self.start(self.hostile, project=None)
        self.check(result)
        self.assertTrue(result.state["project_id"].startswith("add-a-farewell-function-2030"))
        self.assertEqual(self.state()["request"]["text"], self.hostile)
        brief = Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8")
        self.assertIn("$(touch ZEBRAMARKER) `id`", brief)
        hostile_answer = {"id": "Q1", "quote": "short; $(touch ZEBRAMARKER) https://example.invalid", "choice": "short"}
        result = self.submit(result, survey_payload())
        self.check(result)
        rights = [
            {"id": item["id"], "choice": "grant", "quote": "yes ZEBRAMARKER"}
            for item in result.action["inputs"]["questions"] if item["kind"] == "permission"
        ]
        result = self.submit(result, {"answers": [hostile_answer, *rights]})
        self.check(result)
        hostile_plan = plan_payload()
        hostile_plan["phases"][0]["title"] = "Add bye; $(touch ZEBRAMARKER) `id` --amend -m ZEBRAMARKER"
        result = self.submit(result, hostile_plan)
        self.check(result)
        result = self.submit(result, {})
        self.check(result)
        result = self.implement(result, {"app.py": APP + BYE})
        self.check(result)
        branch = self.state()["execution"]["phases"]["P1"]["branch"]
        self.assertEqual(
            real_git(self.project, "log", "-1", "--format=%s", branch).strip(),
            "P1: Add bye; $(touch ZEBRAMARKER) `id` --amend -m ZEBRAMARKER",
        )
        result = self.submit(result, report(result.action["inputs"], "PASS"))
        self.check(result)
        self.assertEqual(result.action["action"], "ESCALATE")
        for call in self.runner.calls:
            for arg in call:
                self.assertNotIn("ZEBRAMARKER", arg)
        self.assertFalse((self.project / "ZEBRAMARKER").exists())
        self.assertFalse(list(self.base.rglob("ZEBRAMARKER")))

    def test_an_argument_with_an_unexpected_character_is_never_issued(self) -> None:
        for bad in (["submit", "--action", "PLAN; rm"], ["order", "$(x)"], ["a b"], ["--result-file", "..\\x"]):
            with self.subTest(args=bad), self.assertRaises(StateError):
                Engine._safe(bad)
        self.assertEqual(Engine._safe(["submit", "--revision", "7", ".gvidanto/run/a-1/results/P1.x_y-r1.json"])[0], "submit")


def read_directory(result: Any) -> Path:
    """The directory a Planner brief names for the files of the project."""
    for line in brief(result).splitlines():
        if line.startswith("- Files of the target branch"):
            return Path(line.split(": ", 1)[1])
    raise AssertionError("the brief names no directory with the files of the target branch")


class TargetReadTest(Scenario):
    """The Planner reads the target branch as fetched, whatever the checkout holds (P8-AC7)."""

    push = True

    def target_events(self) -> list[tuple[str, str]]:
        return [(item["action"], item["sha"]) for item in self.events("target_read")]

    def test_a_checkout_behind_its_remote_is_not_what_the_planner_reads(self) -> None:
        pushed = self.push_to_target({"NEWS.txt": "pushed after the clone\n"})
        head, status = self.sha("HEAD"), real_git(self.project, "status", "--porcelain")
        result = self.start()
        self.assertEqual(result.action["action"], "SURVEY")
        directory = read_directory(result)
        self.assertNotEqual(directory.resolve(), self.project.resolve())
        self.assertEqual((directory / "NEWS.txt").read_text(encoding="utf-8"), "pushed after the clone\n")
        self.assertEqual((directory / "app.py").read_text(encoding="utf-8"), APP)
        self.assertFalse((directory / ".git").exists())
        self.assertIn(pushed, brief(result))
        self.assertNotIn(str(self.project) + "\n", brief(result))
        self.assertEqual(self.target_events(), [("survey-r1", pushed)])
        # The checkout of the owner is as it was: only the tracking ref moved.
        self.assertFalse((self.project / "NEWS.txt").exists())
        self.assertEqual((self.sha("HEAD"), real_git(self.project, "status", "--porcelain")), (head, status))
        self.assertEqual(self.sha("refs/remotes/origin/main"), pushed)

    def test_a_checkout_on_another_branch_is_not_what_the_planner_reads(self) -> None:
        real_git(self.project, "checkout", "--quiet", "-b", "scratch")
        write(self.project / "scratch.txt", "work of the owner\n")
        write(self.project / "app.py", "raise SystemExit('half done')\n")
        real_git(self.project, "add", "-A")
        real_git(self.project, "-c", "user.name=Owner", "-c", "user.email=owner@example.invalid",
                 "commit", "--quiet", "-m", "scratch")
        write(self.project / "untracked.txt", "a note\n")
        result = self.start(target="main")
        directory = read_directory(result)
        self.assertEqual((directory / "app.py").read_text(encoding="utf-8"), APP)
        self.assertFalse((directory / "scratch.txt").exists())
        self.assertFalse((directory / "untracked.txt").exists())
        self.assertEqual(self.target_events(), [("survey-r1", self.base_sha)])
        self.assertEqual(real_git(self.project, "rev-parse", "--abbrev-ref", "HEAD").strip(), "scratch")

    def test_the_same_action_reads_the_same_files_and_the_next_one_reads_again(self) -> None:
        result = self.start()
        first, text = read_directory(result), brief(result)
        pushed = self.push_to_target({"NEWS.txt": "pushed during the survey\n"})
        again = self.step()
        self.assertEqual((read_directory(again), brief(again)), (first, text))
        self.assertFalse((first / "NEWS.txt").exists())
        self.assertEqual(self.target_events(), [("survey-r1", self.base_sha)])
        result = self.answer(self.submit(again, survey_payload()))
        self.assertEqual(result.action["action"], "PLAN")
        second = read_directory(result)
        self.assertNotEqual(second, first)
        self.assertEqual((second / "NEWS.txt").read_text(encoding="utf-8"), "pushed during the survey\n")
        self.assertEqual(self.target_events(), [("survey-r1", self.base_sha), ("plan-v1-r1", pushed)])
        # What an earlier action read is not kept beside what this one reads.
        self.assertFalse(first.exists())

    def test_a_start_is_refused_when_the_target_cannot_be_fetched(self) -> None:
        gone = self.base / "box" / "gone"
        gone.mkdir()
        real_git(self.project, "remote", "set-url", "origin", str(gone))
        refs = real_git(self.project, "for-each-ref")
        with self.assertRaises(ProjectError) as caught:
            self.start()
        self.assertIn("nothing was started", str(caught.exception))
        self.assertIn("main", str(caught.exception))
        self.assertIsNone(self.store().active_project())
        self.assertFalse((self.root / "projects").exists())
        self.assertFalse((self.root / "run").exists())
        self.assertEqual(real_git(self.project, "for-each-ref"), refs)
        self.assertEqual(real_git(self.project, "status", "--porcelain"), "")

    def test_a_target_that_cannot_be_fetched_later_stops_the_run_until_it_can(self) -> None:
        result = self.submit(self.start(), survey_payload())
        away = self.base / "box" / "away.git"
        self.origin.rename(away)
        result = self.answer(result)
        self.assertEqual(result.action["action"], "ESCALATE")
        wait = self.state()["wait"]
        self.assertEqual(wait["state"], "BLOCKED")
        self.assertIn("the target branch could not be read as fetched", wait["observation"])
        self.assertEqual([item["code"] for item in self.events("blocked")], ["target_unread"])
        self.assertEqual(self.target_events(), [("survey-r1", self.base_sha)])
        # The stop is shown again and again, and nothing is planned from other files.
        self.assertEqual(self.step().action["action"], "ESCALATE")
        away.rename(self.origin)
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "PLAN")
        self.assertEqual((read_directory(result) / "app.py").read_text(encoding="utf-8"), APP)
        self.assertEqual(self.target_events(), [("survey-r1", self.base_sha), ("plan-v1-r1", self.base_sha)])
        self.assertIsNone(self.state()["wait"])


class LocalTargetReadTest(Scenario):
    """Without a remote that is fetched, the Planner still reads the target branch and not the checkout."""

    def test_a_local_target_is_read_from_its_commit(self) -> None:
        real_git(self.project, "checkout", "--quiet", "-b", "scratch")
        write(self.project / "app.py", "raise SystemExit('half done')\n")
        real_git(self.project, "add", "-A")
        real_git(self.project, "-c", "user.name=Owner", "-c", "user.email=owner@example.invalid",
                 "commit", "--quiet", "-m", "scratch")
        fetches = len(self.runner.git_calls("fetch"))
        result = self.start(target="main")
        directory = read_directory(result)
        self.assertEqual((directory / "app.py").read_text(encoding="utf-8"), APP)
        self.assertEqual([item["sha"] for item in self.events("target_read")], [self.base_sha])
        self.assertEqual(len(self.runner.git_calls("fetch")), fetches)


if __name__ == "__main__":
    unittest.main()
