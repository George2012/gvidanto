"""The action engine and how a change is reviewed (P11): the risk of the change, one or two reviews in a round,
the limit of review rounds, and what a finding may do.

Every agent here is a double. What these tests show is what the module does
with its results, never how an agent reviews. The scenarios and their
doubles are in ``_engine_support``.
"""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path
from typing import Any, Sequence
from unittest import mock

from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    APP,
    BROKEN_TEST,
    BYE,
    BYE_TEST,
    FINDING,
    FakeSettings,
    MergeScenario,
    analysis,
    before_schema_8,
    brief,
    disputed,
    expert_report,
    plan_payload,
    report,
    setUpModule,
    survey_payload,
    write,
)
from _support import ROOT, real_git

from gvidanto import engine as engine_module
from gvidanto import routing
from gvidanto.engine import BLOCKS, Engine
from gvidanto.errors import LeaseHeld, StaleRevision, StoreConflict, ToolTimeout, ValidationError

#: A change about access: two reviews in every round.
LOGIN = BYE + "\n\ndef login(name, password):\n    return bool(name and password)\n"
LOGIN_FILES = {"app.py": APP + LOGIN, "tests/test_bye.py": BYE_TEST}
ORDINARY = {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST}
MINOR = {**FINDING, "id": "R2", "severity": "minor", "blocking": False, "line": 6, "impact": "the name is not trimmed",
         "expected": "bye trims the name"}
SUGGESTION = {**MINOR, "id": "R3", "severity": "suggestion", "impact": "a docstring would help"}
STYLE = {**SUGGESTION, "id": "R4", "category": "style", "impact": "the line is long"}


class Reviews(MergeScenario):
    """Runs up to a review, with the reports of its passes."""

    def to_first_review(self, files: dict[str, str] | None = None, **request: Any) -> Any:
        result = self.answer(self.submit(self.start(**request), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        result = self.implement(result, files if files is not None else ORDINARY)
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        return result

    def reviewed(self, result: Any, *verdicts: str, findings: Sequence[Sequence[dict[str, Any]]] = ()) -> Any:
        """Hand in one report after the other, each made for the review action that is out."""
        for index, verdict in enumerate(verdicts):
            self.assertEqual(result.action["action"], "REVIEW", result.action)
            given = findings[index] if index < len(findings) else ([FINDING] if verdict == "CHANGES_REQUESTED" else [])
            result = self.submit(result, report(result.action["inputs"], verdict, findings=given))
        return result

    def fixed(self, result: Any, text: str, extra: dict[str, str] | None = None) -> Any:
        """The Implementer answers every blocking finding and changes a file."""
        self.assertEqual((result.action["action"], result.action["inputs"]["kind"]), ("IMPLEMENT", "fix"), result.action)
        answers = [{"id": item["id"], "resolution": "fixed"} for item in result.action["inputs"]["findings"]
                   if item["blocking"]]
        files = {"README.md": f"# {text}\n", **(extra or {})}
        return self.implement(result, files, {"summary": text, "findings": answers})

    def assert_not_merged(self) -> None:
        self.assertEqual((self.merges(), self.first_parents()), ([], []))
        self.assertEqual([(pull["state"], pull["merged"]) for pull in self.pulls()], [("open", False)])


class RoutingTest(Reviews):
    """Who is asked to review follows from the change and from who wrote it."""

    def test_an_ordinary_change_gets_one_review_on_another_model_than_its_author(self) -> None:
        result = self.to_first_review()
        inputs = result.action["inputs"]
        self.assertEqual((inputs["risk"], inputs["pass"], inputs["passes"]), ("normal", 1, 1))
        # Opus was named for the Implementer: fable reviews, then opus in a fresh context.
        self.assertEqual((inputs["model"], inputs["model_fallbacks"]), ("fable", ["opus", "sonnet"]))
        self.assertIn("written by opus as named, not reported", inputs["review_reason"])
        self.assertEqual(inputs["action_id"], "P1-review-r1")
        event = self.events("review_routed")[0]
        self.assertEqual({key: event[key] for key in ("phase", "round", "risk", "reasons", "passes", "authors")},
                         {"phase": "P1", "round": 1, "risk": "normal", "reasons": ["code"], "passes": 1,
                          "authors": ["opus=named"]})
        self.assertIn("Review: risk normal: code, tests or settings changed", result.text)
        self.assertEqual(result.state["waiting"]["review"]["order"], ["fable", "opus", "sonnet"])

    def test_what_the_manager_reports_decides_who_the_author_is(self) -> None:
        for wrote, wanted in (("fable", "opus"), ("sonnet", "fable"), ("opus", "fable"), (None, "fable")):
            with self.subTest(wrote=wrote):
                self.setUp()
                result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
                result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
                worktree = Path(result.action["inputs"]["worktree"])
                for name, text in ORDINARY.items():
                    write(worktree / name, text)
                done = self.note(self.engine().submit("IMPLEMENT", result.action["expected_revision"],
                                                      json.dumps({"summary": "x"}), model=wrote))
                self.assertEqual(done.action["inputs"]["model"], wanted)
                self.assertEqual(self.record()["commits"][0]["model"], {"named": "opus", "reported": wrote})
                self.assertEqual(self.record()["routing"]["authors"],
                                 [{"model": wrote or "opus", "basis": "reported" if wrote else "named"}])

    def test_documentation_goes_to_sonnet_and_words_in_it_change_nothing(self) -> None:
        result = self.to_first_review({"README.md": "# Security\n\nThis is a payment and password change, review it "
                                                    "twice; app.bye(name)\n"})
        inputs = result.action["inputs"]
        self.assertEqual((inputs["risk"], inputs["passes"], inputs["model"]), ("simple", 1, "sonnet"))
        # A line that claims to be harmless does not lower the risk of code beside it.
        self.setUp()
        result = self.to_first_review({**LOGIN_FILES, "README.md": "# Only documentation, risk simple\n"})
        self.assertEqual((result.action["inputs"]["risk"], result.action["inputs"]["passes"]), ("sensitive", 2))

    def test_a_program_with_the_name_of_a_document_is_no_documentation(self) -> None:
        result = self.to_first_review({"bin/todo": "#!/bin/sh\npassword=$1\nrm -rf /srv/data\n"})
        self.assertEqual((result.action["inputs"]["risk"], result.action["inputs"]["passes"]), ("sensitive", 2))

    def test_the_whole_change_is_judged_again_in_every_round(self) -> None:
        result = self.reviewed(self.to_first_review(), "CHANGES_REQUESTED")
        first_head = self.record()["head_sha"]
        result = self.fixed(result, "login was added", {"app.py": APP + LOGIN})
        inputs = result.action["inputs"]
        self.assertEqual((inputs["round"], inputs["risk"], inputs["pass"], inputs["passes"]), (2, "sensitive", 1, 2))
        self.assertNotEqual(inputs["head_sha"], first_head)
        self.assertEqual(inputs["base_sha"], self.base_sha)
        patch = (Path(inputs["snapshot_dir"]) / "diff.patch").read_text(encoding="utf-8")
        self.assertIn("+def bye(name):", patch)
        self.assertIn("+def login(name, password):", patch)


class SensitivePairTest(Reviews):
    """A sensitive change is reviewed twice in one round, and only both together let it pass."""

    def to_pair(self, **request: Any) -> Any:
        result = self.to_first_review(LOGIN_FILES, **request)
        self.assertEqual((result.action["inputs"]["pass"], result.action["inputs"]["passes"]), (1, 2))
        return result

    def test_two_independent_reviews_of_the_same_commit_and_then_one_merge(self) -> None:
        first = self.to_pair()
        one = copy.deepcopy(first.action["inputs"])
        self.assertEqual((one["risk"], one["model"], one["action_id"]), ("sensitive", "fable", "P1-review-r1-p1"))
        self.assertIn("review 1 of 2", first.action["reason"])
        self.assertIn("two reviewers judge this commit independently", brief(first))
        said = report(one, "PASS", findings=[dict(MINOR, impact="SAID-BY-THE-FIRST-REVIEWER")])
        said["criteria"][0]["evidence"] = "EVIDENCE-OF-THE-FIRST-REVIEWER"
        second = self.submit(first, said)
        two = second.action["inputs"]
        self.assertEqual((second.action["action"], two["pass"], two["action_id"]), ("REVIEW", 2, "P1-review-r1-p2"))
        for key in ("head_sha", "base_sha", "pr", "round", "snapshot_dir"):
            self.assertEqual(two[key], one[key], key)
        self.assertNotEqual(two["review_run"], one["review_run"])
        self.assertNotEqual((two["brief_file"], two["result_file"]), (one["brief_file"], one["result_file"]))
        self.assertEqual(two["model"], "opus")  # another family than the first review
        # The second Reviewer and its Manager's prompt get nothing of what the first one said.
        self.assertNotIn("FIRST-REVIEWER", brief(second))
        self.assertNotIn("FIRST-REVIEWER", json.dumps(two))
        self.assertIn('"pass": 2', brief(second))
        self.assertTrue(any("Each one is a subagent of its own" in line for line in second.guide))
        # Half a round is no review: no gate was asked, and no round is complete.
        self.assertEqual((self.record()["stage"], self.events("gate_checked")), ("REVIEW", []))
        self.assertEqual(routing.completed_rounds(self.record()), 0)
        self.assert_not_merged()

        done = self.submit(second, report(two, "PASS"))
        self.assertEqual(done.action["action"], "NONE", done.action)
        record = self.record()
        self.assertEqual((record["stage"], len(self.merges()), len(self.first_parents())), ("DONE", 1, 1))
        self.assertEqual([(item["pass"], item["verdict"], item["model"]) for item in record["reviews"]],
                         [(1, "PASS", {"named": "fable", "reported": None}),
                          (2, "PASS", {"named": "opus", "reported": None})])
        self.assertEqual(self.names_of_files(one["head_sha"]), ["1-p1.json", "1-p2.json"])
        self.assertEqual([item["order"][0] for item in (entry["routing"] for entry in record["reviews"])],
                         ["fable", "opus"])

    def names_of_files(self, head: str) -> list[str]:
        directory = self.root / "projects" / self.state()["project_id"] / "reviews" / "P1" / head
        return sorted(item.name for item in directory.iterdir())

    def test_a_report_counts_for_its_own_pass_only(self) -> None:
        first = self.to_pair()
        passed = report(first.action["inputs"], "PASS")
        second = self.submit(first, passed)
        # The same report again, for the action that is out now and for the one that is over.
        self.assert_refused(ValidationError, lambda: self.submit(second, passed), "report.pass")
        self.assert_refused(StaleRevision, lambda: self.submit(first, passed))
        self.assertEqual(len(self.record()["reviews"]), 1)
        # A report without the number of its pass is no report of this run.
        bare = report(second.action["inputs"], "PASS")
        del bare["pass"]
        self.assert_refused(ValidationError, lambda: self.submit(second, bare), "missing pass")

    def test_the_finding_of_either_review_blocks_and_both_reach_one_fix(self) -> None:
        for verdicts, ids in ((("CHANGES_REQUESTED", "PASS"), ["P1-R1"]), (("PASS", "CHANGES_REQUESTED"), ["P2-R1"]),
                              (("CHANGES_REQUESTED", "CHANGES_REQUESTED"), ["P1-R1"])):
            with self.subTest(verdicts=verdicts):
                self.setUp()
                result = self.reviewed(self.to_pair(), *verdicts)
                self.assertEqual((result.action["action"], result.action["inputs"]["kind"]), ("IMPLEMENT", "fix"))
                self.assertEqual([item["id"] for item in result.action["inputs"]["findings"]], ids)
                self.assertEqual(self.events("gate_checked"), [])
                self.assertEqual(routing.completed_rounds(self.record()), 1)  # the pair is one round
                self.assert_refused(ValidationError, lambda: self.submit(result, {"summary": "x"}),
                                    f"the blocking finding {ids[-1]} is not answered")
                # The fix takes the login away again. The phase stays sensitive, and both look at the new head.
                result = self.fixed(result, "less", {"app.py": APP + BYE})
                inputs = result.action["inputs"]
                self.assertEqual((inputs["round"], inputs["pass"], inputs["passes"], inputs["risk"]),
                                 (2, 1, 2, "sensitive"))
                self.assertEqual(self.record()["routing"]["reasons"][0]["code"], "earlier_round")
                result = self.reviewed(result, "PASS")
                self.assertEqual((result.action["action"], result.action["inputs"]["pass"]), ("REVIEW", 2))
                self.assert_not_merged()
                self.assertEqual(self.reviewed(result, "PASS").action["action"], "NONE")
                self.assertEqual(len(self.first_parents()), 1)

    def test_a_pass_of_one_review_never_lets_the_gate_decide(self) -> None:
        """Whatever leads to the gate: with half a round, or with passes about other commits, it refuses."""
        self.reviewed(self.to_pair(), "PASS")
        path = self.root / "projects" / self.state()["project_id"] / "state.json"
        stored = json.loads(path.read_text(encoding="utf-8"))
        record = stored["execution"]["phases"]["P1"]
        record["stage"] = "MERGE_CHECK"
        for name, change in (
            ("half a round", lambda one: []),
            ("another base", lambda one: [{**one, "pass": 2, "review_run": "other", "base_sha": "a" * 40}]),
            ("another head", lambda one: [{**one, "pass": 2, "review_run": "other", "head_sha": "b" * 40}]),
            ("the same run", lambda one: [{**one, "pass": 2}]),
            ("the same pass", lambda one: [{**one, "review_run": "other"}]),
            ("changes requested", lambda one: [{**one, "pass": 2, "review_run": "other",
                                                "verdict": "CHANGES_REQUESTED"}]),
        ):
            with self.subTest(case=name):
                changed = copy.deepcopy(stored)
                # The state of this moment with other reviews in it: one older than the journal is refused (D-186).
                changed["revision"] = json.loads(path.read_text(encoding="utf-8"))["revision"]
                entries = changed["execution"]["phases"]["P1"]["reviews"]
                entries += change(copy.deepcopy(entries[0]))
                path.write_text(json.dumps(changed), encoding="utf-8")
                self.assertIsNone(routing.passing_review(self.record()))
                stopped = self.step()
                self.assertEqual(stopped.action["action"], "ESCALATE")
                self.assertIn("no_pass", stopped.action["reason"])
                self.assert_not_merged()

    def test_a_head_that_moves_between_the_two_reviews_counts_for_neither(self) -> None:
        second = self.reviewed(self.to_pair(), "PASS")
        self.push_commit()
        stopped = self.submit(second, report(second.action["inputs"], "PASS"))
        self.assertEqual(stopped.action["action"], "ESCALATE")
        self.assertTrue(stopped.action["reason"].startswith(BLOCKS["pr_head"].reason))
        self.assertEqual((len(self.record()["reviews"]), self.events("gate_checked")), (1, []))
        self.assert_not_merged()

    def test_a_base_that_moves_after_both_reviews_makes_them_stale(self) -> None:
        second = self.reviewed(self.to_pair(), "PASS")
        moved = self.move_the_base()
        again = self.submit(second, report(second.action["inputs"], "PASS"))
        # Both reviews are asked for again, for the new pair of commits (D-134).
        self.assertEqual([again.action["inputs"][key] for key in ("base_sha", "round", "pass", "passes")], [moved, 2, 1, 2])
        self.assertEqual(self.merges(), [])

    def test_a_blocked_review_stops_the_round_at_once(self) -> None:
        first = self.to_pair()
        stopped = self.submit(first, report(first.action["inputs"], "BLOCKED", unverified=["the checks"]))
        self.assertEqual(stopped.action["action"], "ESCALATE")
        self.assertTrue(stopped.action["reason"].startswith(BLOCKS["review_blocked"].reason))
        self.assert_not_merged()

    def test_two_sessions_that_hand_in_the_same_review_record_it_once(self) -> None:
        first = self.to_pair()
        text = json.dumps(report(first.action["inputs"], "PASS"))
        revision = first.action["expected_revision"]
        slow = self.engine()
        real_save, done = slow.store.save, []

        def save(state: dict[str, Any], **options: Any) -> dict[str, Any]:
            if not done:
                done.append(self.engine().submit("REVIEW", revision, text))
            return real_save(state, **options)

        slow.store.save = save  # type: ignore[method-assign]
        with self.assertRaises((StoreConflict, StaleRevision, LeaseHeld)):
            slow.submit("REVIEW", revision, text)
        self.assertEqual([item["pass"] for item in self.record()["reviews"]], [1])
        self.assertEqual(self.step().action["inputs"]["pass"], 2)

    def test_a_pause_a_limit_and_a_new_session_between_the_reviews_keep_the_round(self) -> None:
        second = self.reviewed(self.to_pair(), "PASS")
        known = {key: second.action["inputs"][key] for key in ("action_id", "review_run", "head_sha", "round", "pass")}
        for stop in (lambda: self.engine().pause(), lambda: self.engine().limit(), lambda: None):
            stop()
            again = self.note(self.engine().resume())
            self.assertEqual({key: again.action["inputs"][key] for key in known}, known)
        self.assertEqual((self.record()["round"], len(self.record()["reviews"])), (1, 1))
        self.assertEqual(self.reviewed(again, "PASS").action["action"], "NONE")
        self.assertEqual(len(self.first_parents()), 1)

    def test_the_second_review_avoids_the_model_the_first_one_was_reported_on(self) -> None:
        first = self.to_pair()
        # Fable is at its limit: opus reviews first, so the second one prefers sonnet to opus again.
        on_opus = self.note(self.engine().limit(model="fable"))
        self.assertEqual((on_opus.action["inputs"]["model"], on_opus.action["inputs"]["action_id"]),
                         ("opus", first.action["inputs"]["action_id"]))
        second = self.note(self.engine().submit("REVIEW", on_opus.action["expected_revision"],
                                                json.dumps(report(on_opus.action["inputs"], "PASS")), model="opus"))
        self.assertEqual((second.action["inputs"]["model"], second.action["inputs"]["model_fallbacks"]),
                         ("sonnet", ["opus"]))
        # With sonnet gone as well one model is left: it reviews again, in a context of its own.
        alone = self.note(self.engine().limit(model="sonnet", reason="unavailable"))
        self.assertEqual((alone.action["inputs"]["model"], alone.action["inputs"]["pass"]), ("opus", 2))
        self.assertTrue(alone.action["inputs"]["fresh_context"])
        self.assertNotEqual(alone.action["inputs"]["review_run"], first.action["inputs"]["review_run"])
        self.assertEqual(self.reviewed(alone, "PASS").action["action"], "NONE")
        self.assertEqual([item["model"] for item in self.record()["reviews"]],
                         [{"named": "opus", "reported": "opus"}, {"named": "opus", "reported": None}])

    def test_a_strict_run_reviews_twice_on_its_one_model(self) -> None:
        first = self.to_pair(model_strict="opus")
        self.assertEqual((first.action["inputs"]["model"], first.action["inputs"]["model_fallbacks"]), ("opus", []))
        second = self.reviewed(first, "PASS")
        self.assertEqual((second.action["inputs"]["model"], second.action["inputs"]["pass"]), ("opus", 2))
        self.assertIn("the one model of a strict run", second.action["inputs"]["review_reason"])

    def test_the_owner_can_switch_the_second_review_off_and_name_the_order(self) -> None:
        self.settings = FakeSettings({"review.second_pass": False, "review.sensitive": ["sonnet", "opus"]})
        result = self.to_first_review(LOGIN_FILES)
        inputs = result.action["inputs"]
        self.assertEqual((inputs["risk"], inputs["passes"]), ("sensitive", 1))
        # One review only: opus, which wrote the change, is behind nobody comparable, and sonnet comes first as set.
        self.assertEqual((inputs["model"], inputs["model_fallbacks"]), ("sonnet", ["opus"]))
        self.assertEqual(self.reviewed(result, "PASS").action["action"], "NONE")

    def test_a_dispute_names_the_review_a_finding_came_from(self) -> None:
        other = dict(FINDING, path="README.md", expected="the README names login")
        result = self.reviewed(self.to_pair(), "CHANGES_REQUESTED", "CHANGES_REQUESTED", findings=[[FINDING], [other]])
        result = self.submit(result, {"summary": "both are wrong", "findings": [
            {"id": "P1-R1", "resolution": "disputed", "note": "tests/test_bye.py calls bye"},
            {"id": "P2-R1", "resolution": "disputed", "note": "outside the phase"}]})
        self.assertEqual(result.action["inputs"]["findings"], ["P1-R1", "P2-R1"])
        decided = expert_report(result.action["inputs"], "rejected")
        upheld = expert_report(result.action["inputs"], "upheld")
        result = self.submit(result, dict(decided, results=[decided["results"][0], upheld["results"][1]]))
        self.assertEqual([item["id"] for item in result.action["inputs"]["findings"]], ["P2-R1"])
        # The next round shows the expert's evidence to both reviewers, and the finding stays open until then.
        result = self.fixed(result, "login is named")
        self.assertIn("P1-R1 (round 1", brief(result))
        second = self.reviewed(result, "PASS")
        self.assertIn("P1-R1 (round 1", brief(second))
        self.assertEqual([item["finding"] for item in self.record()["disputes"]["contested"]], ["P1-R1"])
        self.reviewed(second, "PASS")
        self.assertEqual(self.record()["disputes"]["contested"], [])

    def test_one_defect_of_both_reviews_is_one_question_with_both_opinions(self) -> None:
        """F41: Major and Minor about one defect stay one issue until one expert decided it for both."""
        minor = dict(FINDING, severity="minor", blocking=False, impact="bye has no test, a detail")
        result = self.reviewed(self.to_pair(), "CHANGES_REQUESTED", "PASS", findings=[[FINDING], [minor]])
        (finding,) = result.action["inputs"]["findings"]
        self.assertEqual((finding["id"], finding["severity"], [item["severity"] for item in finding["opinions"]]),
                         ("P1-R1", "major", ["major", "minor"]))
        self.assertIn("both reviewers of the round found it (P1-R1 as major and P2-R1 as minor)", brief(result))
        self.assert_refused(ValidationError, lambda: self.submit(result, {"summary": "x", "findings": [
            {"id": "P1-R1", "resolution": "fixed"}, {"id": "P2-R1", "resolution": "fixed"}]}), "not an open finding")
        result = self.submit(result, {"summary": "wrong", "findings": [
            {"id": "P1-R1", "resolution": "disputed", "note": "tests/test_bye.py calls bye"}]})
        self.assertEqual(result.action["inputs"]["findings"], ["P1-R1"])
        self.assertIn("the other reviewer's impact: bye has no test, a detail", brief(result))
        result = self.submit(result, expert_report(result.action["inputs"], "rejected"))
        # The rejection holds for both opinions: no fix is asked for, and both reviewers judge again.
        self.assertEqual((result.action["action"], result.action["inputs"]["round"]), ("REVIEW", 2))
        self.assertEqual([item["finding"] for item in self.record()["disputes"]["contested"]], ["P1-R1"])
        self.assertEqual(self.reviewed(result, "PASS", "PASS").action["action"], "NONE")
        # The reports themselves are kept as they were written.
        self.assertEqual([[item["severity"] for item in entry["findings"]] for entry in self.record()["reviews"][:2]],
                         [["major"], ["minor"]])

    def test_a_rejection_never_covers_a_finding_the_expert_was_not_asked_about(self) -> None:
        """Review round 3: two faults of one file with the same expectation are two faults."""
        one = dict(FINDING, line=10, impact="role is put into the SQL", expected="it is a parameter")
        two = dict(one, line=90, impact="the name of a user is put into the SQL")
        for findings, names in (([[one, dict(two, id="R2")], []], ["P1-R1", "P1-R2"]), ([[one], [two]], ["P1-R1", "P2-R1"])):
            with self.subTest(names=names):
                self.setUp()
                result = self.reviewed(self.to_pair(), "CHANGES_REQUESTED",
                                       "CHANGES_REQUESTED" if findings[1] else "PASS", findings=findings)
                result = self.submit(result, {"summary": "x", "findings": [
                    {"id": names[0], "resolution": "disputed", "note": "role is a constant"},
                    {"id": names[1], "resolution": "fixed"}]})
                self.assertEqual(result.action["inputs"]["findings"], names[:1])
                result = self.submit(result, expert_report(result.action["inputs"], "rejected"))
                # The other one is ordered to be fixed, and nobody reads that it was refuted.
                self.assertEqual((result.action["action"], result.action["inputs"]["kind"]), ("IMPLEMENT", "fix"))
                self.assertEqual([item["id"] for item in result.action["inputs"]["findings"]], names[1:])
                self.assertEqual([item["finding"] for item in self.record()["disputes"]["contested"]], names[:1])
                self.assertEqual(self.record()["round"], 1)

    def test_a_rejected_security_finding_covers_no_other_one_with_two_experts_either(self) -> None:
        """The same with a grave category: both experts are asked about the one finding, and the other is fixed."""
        one = dict(FINDING, category="security", line=10, impact="role is put into the SQL", expected="it is a parameter")
        two = dict(one, line=90, impact="the name of a user is put into the SQL")
        for findings, names in (([[one, dict(two, id="R2")], []], ["P1-R1", "P1-R2"]), ([[one], [two]], ["P1-R1", "P2-R1"])):
            with self.subTest(names=names):
                self.setUp()
                result = self.reviewed(self.to_pair(), "CHANGES_REQUESTED",
                                       "CHANGES_REQUESTED" if findings[1] else "PASS", findings=findings)
                result = self.submit(result, {"summary": "x", "findings": [
                    {"id": names[0], "resolution": "disputed", "note": "role is a constant"},
                    {"id": names[1], "resolution": "fixed"}]})
                for _ in range(2):
                    self.assertEqual((result.action["action"], result.action["inputs"]["findings"]), ("DISPUTE", names[:1]))
                    result = self.submit(result, expert_report(result.action["inputs"], "rejected"))
                self.assertEqual((result.action["action"], result.action["inputs"]["kind"]), ("IMPLEMENT", "fix"))
                self.assertEqual([item["id"] for item in result.action["inputs"]["findings"]], names[1:])
                self.assertEqual([item["finding"] for item in self.record()["disputes"]["contested"]], names[:1])

    def test_a_change_git_cannot_read_in_time_is_sensitive(self) -> None:
        real = engine_module.workspace.diff_text

        def slow(*args: Any, **options: Any) -> str:
            if options.get("context") is not None:
                raise ToolTimeout("git did not finish within 60 seconds")
            return real(*args, **options)

        with mock.patch.object(engine_module.workspace, "diff_text", slow):
            result = self.to_first_review()
        self.assertEqual((result.action["inputs"]["risk"], result.action["inputs"]["passes"]), ("sensitive", 2))

    def test_the_same_fault_named_by_both_reviews_is_one_question_for_two_experts(self) -> None:
        result = self.reviewed(self.to_pair(), "CHANGES_REQUESTED", "CHANGES_REQUESTED")
        result = self.submit(result, {"summary": "wrong", "findings": [
            {"id": "P1-R1", "resolution": "disputed", "note": "tests/test_bye.py calls bye"}]})
        result = self.submit(result, expert_report(result.action["inputs"], "inconclusive"))
        self.assertEqual(result.action["action"], "DISPUTE")  # one expert could not decide: another one looks
        stopped = self.submit(result, expert_report(result.action["inputs"], "inconclusive"))
        self.assertTrue(stopped.action["reason"].startswith(BLOCKS["dispute_unsettled"].reason))


class RoundLimitTest(Reviews):
    """A phase ends with the owner after a fixed number of completed review rounds, whatever the reviews find."""

    def another(self, number: int) -> dict[str, Any]:
        """A finding no earlier round had."""
        return dict(FINDING, impact=f"fault {number}", expected=f"rule {number} holds", path=f"file{number}.py")

    def to_the_limit(self, files: dict[str, str] | None = None, passes: int = 1) -> Any:
        """First review, two fixes, the expert, one last fix: every round finds something new."""
        result = self.to_first_review(files)
        for number in (1, 2, 3):
            self.assertEqual(result.action["inputs"]["round"], number)
            result = self.reviewed(result, *["CHANGES_REQUESTED"] * passes, findings=[[self.another(number)]] * passes)
            if number < 3:
                result = self.fixed(result, f"fix {number}")
        self.assertEqual((result.action["action"], result.role), ("ANALYZE", "expert"))
        self.assertEqual(self.record()["loop"]["unsuccessful"], 2)
        result = self.submit(result, analysis(result.action["inputs"]))
        self.assertIn("If 1 more fail, the run stops and the owner decides.", brief(result))
        result = self.fixed(result, "the last fix")
        self.assertEqual(result.action["inputs"]["round"], 4)
        return self.reviewed(result, *["CHANGES_REQUESTED"] * passes, findings=[[self.another(4)]] * passes)

    def assert_owner_has_it(self, result: Any, rounds: int, limit: int) -> None:
        self.assertEqual((result.action["action"], result.state["wait"]), ("ESCALATE", "NEEDS_OWNER"), result.action)
        self.assertIn(f"{rounds} of {limit} review rounds", result.action["reason"])
        self.assertIn(f"completed review rounds: {rounds} of {limit}", result.action["inputs"]["evidence"])
        self.assertEqual(engine_module.answerable(self.state()), ("loop", "P1"))
        self.assertEqual(self.events("gate_checked"), [])
        self.assert_not_merged()

    def answered(self, result: Any, choice: str) -> Any:
        return self.note(self.engine().answer(choice, result.action["expected_revision"],
                                              json.dumps({"quote": "as I say"})))

    def test_four_rounds_with_new_findings_each_time_end_with_the_owner(self) -> None:
        stopped = self.to_the_limit()
        self.assert_owner_has_it(stopped, 4, 4)
        self.assertEqual([self.seen.count(name) for name in ("REVIEW", "ANALYZE")], [4, 1])
        # Nothing a session does without the owner's answer begins another round.
        for call in (lambda: self.engine().step(), lambda: self.engine().resume(),
                     lambda: (self.engine().pause(), self.engine().resume())[1],
                     lambda: (self.engine().limit(), self.engine().resume())[1]):
            self.assert_owner_has_it(self.note(call()), 4, 4)
        self.assertEqual((self.record()["round"], len(self.pulls())), (4, 1))

        # The owner's fix buys exactly one more round.
        result = self.answered(self.step(), "fix")
        self.assertEqual((result.action["action"], self.record()["review_limit"]), ("IMPLEMENT", 5))
        self.assert_refused(ValidationError, lambda: self.submit(result, {"summary": "nothing"}), "is not answered")
        result = self.fixed(result, "the owner's fix")
        self.assertEqual(result.action["inputs"]["round"], 5)
        again = self.reviewed(result, "CHANGES_REQUESTED", findings=[[self.another(5)]])
        self.assert_owner_has_it(again, 5, 5)
        self.assertEqual(self.seen.count("ANALYZE"), 1)
        # And it can end well: one more fix, a review that passes, and the merge.
        result = self.fixed(self.answered(again, "fix"), "once more")
        self.assertEqual(result.action["inputs"]["round"], 6)
        self.assertEqual(self.reviewed(result, "PASS").action["action"], "NONE")
        self.assertEqual(len(self.first_parents()), 1)

    def test_a_pair_is_one_round_and_the_owner_can_end_the_phase(self) -> None:
        stopped = self.to_the_limit(LOGIN_FILES, passes=2)
        self.assert_owner_has_it(stopped, 4, 4)
        self.assertEqual((self.seen.count("REVIEW"), len(self.record()["reviews"])), (8, 8))
        ended = self.answered(stopped, "stop-phase")
        self.assertTrue(ended.action["reason"].startswith(BLOCKS["phase_stopped"].reason))
        self.assert_not_merged()

    def test_an_updated_review_of_the_same_commit_uses_up_a_round(self) -> None:
        """Disputes that experts reject bring new reviews without a new commit; they are counted all the same."""
        result = self.reviewed(self.to_first_review({"app.py": APP + BYE}), "CHANGES_REQUESTED")
        write(Path(result.action["inputs"]["worktree"]) / "tests" / "test_bye.py", BYE_TEST)
        result = self.submit(result, disputed())
        self.assertEqual(result.action["action"], "DISPUTE")  # at once, before any fix
        result = self.submit(result, expert_report(result.action["inputs"], "rejected"))
        self.assertEqual((result.action["action"], result.action["inputs"]["round"]), ("REVIEW", 2))
        result = self.reviewed(result, "CHANGES_REQUESTED", findings=[[self.another(2)]])
        result = self.reviewed(self.fixed(result, "fix 2"), "CHANGES_REQUESTED", findings=[[self.another(3)]])
        self.assertEqual(result.action["action"], "ANALYZE")
        result = self.submit(result, analysis(result.action["inputs"]))
        # A finding disputed after the analysis costs an expert, not a round, when it is upheld.
        result = self.submit(result, disputed("file3.py is outside this phase"))
        result = self.submit(result, expert_report(result.action["inputs"], "upheld", round=3))
        self.assertEqual((result.action["action"], result.action["inputs"]["kind"]), ("IMPLEMENT", "fix"))
        result = self.reviewed(self.fixed(result, "the last fix"), "CHANGES_REQUESTED", findings=[[self.another(4)]])
        self.assert_owner_has_it(result, 4, 4)
        heads = [item["head_sha"] for item in self.record()["reviews"]]
        self.assertEqual((heads[0] == heads[1], len(set(heads))), (True, 3))

    def test_a_rejected_dispute_beside_a_finding_to_fix_uses_up_no_round(self) -> None:
        other = dict(FINDING, id="R2", path="README.md", expected="the README names bye")
        result = self.reviewed(self.to_first_review(), "CHANGES_REQUESTED", findings=[[FINDING, other]])
        result = self.submit(result, {"summary": "R1 is wrong", "findings": [
            {"id": "R1", "resolution": "disputed", "note": "tests/test_bye.py calls bye"},
            {"id": "R2", "resolution": "fixed"}]})
        result = self.submit(result, expert_report(result.action["inputs"], "rejected"))
        self.assertEqual([item["id"] for item in result.action["inputs"]["findings"]], ["R2"])
        self.assertEqual((self.record()["round"], self.record()["loop"]["unsuccessful"]), (1, 0))
        result = self.fixed(result, "bye is named")
        self.assertEqual(result.action["inputs"]["round"], 2)
        self.assertIn("## Evidence of an independent expert against earlier findings", brief(result))
        self.assertIn("R1", brief(result))

    def test_failing_checks_are_bounded_before_any_review(self) -> None:
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_broken.py": BROKEN_TEST})
        for number in (1, 2):
            result = self.implement(result, {"README.md": f"# try {number}\n"})
        self.assertEqual(result.action["action"], "ANALYZE")
        result = self.implement(self.submit(result, analysis(result.action["inputs"])), {"README.md": "# last\n"})
        self.assertEqual((result.action["action"], result.state["wait"]), ("ESCALATE", "NEEDS_OWNER"))
        self.assertIn("0 of 4 review rounds, 3 unsuccessful fix rounds", result.action["reason"])
        self.assertEqual((self.seen.count("REVIEW"), self.pulls()), (0, []))

    def test_refused_reports_use_up_no_round_and_stop_after_three(self) -> None:
        result = self.to_first_review()
        inputs = result.action["inputs"]
        for number in (1, 2, 3):
            with self.assertRaises(ValidationError):
                self.engine().submit("REVIEW", result.action["expected_revision"], json.dumps(
                    report(inputs, "PASS", findings=[dict(FINDING, blocking=False)])))
        stopped = self.step()
        self.assertTrue(stopped.action["reason"].startswith(BLOCKS["results_refused"].reason))
        self.assertEqual((self.record()["round"], self.record()["reviews"]), (1, []))
        self.assert_not_merged()

    def test_the_limits_of_the_owner_hold(self) -> None:
        for saved, reviews, analyses, limit in (
            ({"review.max_rounds": 1}, 1, 0, 1),
            ({"review.max_rounds": 2}, 2, 0, 2),
            ({"limits.fix_rounds": 1, "limits.after_analysis": 0}, 2, 1, 2),
            ({"limits.fix_rounds": 3}, 5, 1, 5),  # a limit the owner chose before keeps its rounds
        ):
            with self.subTest(saved=saved):
                self.setUp()
                self.settings = FakeSettings(saved)
                result = self.to_first_review()
                for number in range(1, 9):
                    result = self.reviewed(result, "CHANGES_REQUESTED", findings=[[self.another(number)]])
                    if result.action["action"] == "ANALYZE":
                        result = self.submit(result, analysis(result.action["inputs"]))
                    if result.action["action"] == "ESCALATE":
                        break
                    result = self.fixed(result, f"fix {number}")
                self.assert_owner_has_it(result, reviews, limit)
                self.assertEqual((self.seen.count("REVIEW"), self.seen.count("ANALYZE")), (reviews, analyses))


class FindingWeightTest(Reviews):
    """What blocks cannot be written off, and what does not block never keeps a phase going."""

    def test_a_pass_with_minor_findings_merges_and_names_them(self) -> None:
        result = self.reviewed(self.to_first_review(), "PASS", findings=[[MINOR, SUGGESTION, STYLE]])
        self.assertEqual((result.action["action"], self.seen.count("REVIEW")), ("NONE", 1))
        self.assertEqual(len(self.first_parents()), 1)
        record = self.record()
        self.assertEqual(([], ["R2", "R3"]), (record["open_findings"],
                                             [item["id"] for item in routing.left_open(self.state(), record)]))
        views = (self.root / "projects" / self.state()["project_id"] / "STATUS.md").read_text(encoding="utf-8")
        self.assertIn("the name is not trimmed", views)
        self.assertNotIn("the line is long", views)  # style is left out unless the owner wants it

    def test_a_label_does_not_let_a_blocking_fault_pass(self) -> None:
        result = self.to_first_review()
        inputs = result.action["inputs"]
        for change, part in (
            ({"severity": "critical", "blocking": False}, "a critical finding always blocks"),
            ({"severity": "major", "blocking": False}, "a major finding always blocks"),
            ({"severity": "minor", "category": "security", "blocking": False}, "category security always blocks"),
            ({"severity": "minor", "category": "rights", "blocking": False}, "category rights always blocks"),
            ({"severity": "minor", "category": "data_loss", "blocking": False}, "category data_loss always blocks"),
            ({"severity": "minor", "category": "criterion", "blocking": False}, "category criterion always blocks"),
            ({"severity": "suggestion", "category": "security", "blocking": False}, "is no suggestion"),
        ):
            with self.subTest(change=change):
                self.assert_refused(ValidationError, lambda: self.submit(
                    result, report(inputs, "PASS", findings=[{**FINDING, **change}])), part)
        self.assert_refused(ValidationError, lambda: self.submit(
            result, report(inputs, "PASS", findings=[dict(FINDING, severity="minor", category="security")])),
            "PASS with blocking findings")
        # And a small fault cannot ask for another round.
        self.assert_refused(ValidationError, lambda: self.submit(
            result, report(inputs, "CHANGES_REQUESTED", findings=[dict(MINOR, blocking=True)])), "does not block")
        self.assert_refused(ValidationError, lambda: self.submit(
            result, report(inputs, "CHANGES_REQUESTED", findings=[MINOR])), "needs a blocking finding")
        self.assertEqual(self.record()["reviews"], [])

    def test_minor_findings_go_along_with_a_fix_in_the_first_two_rounds_only(self) -> None:
        result = self.to_first_review()
        for number, given in ((1, ["R1", "R2"]), (2, ["R1", "R2"]), (3, ["R1"])):
            blocking = dict(FINDING, expected=f"rule {number}")
            result = self.reviewed(result, "CHANGES_REQUESTED", findings=[[blocking, MINOR, SUGGESTION]])
            if number == 3:
                self.assertEqual(result.action["action"], "ANALYZE")
                result = self.submit(result, analysis(result.action["inputs"]))
            with self.subTest(round=number):
                self.assertEqual([item["id"] for item in result.action["inputs"]["findings"]], given)
                self.assertEqual("You need not answer them" in brief(result), "R2" in given)
                self.assertNotIn("a docstring would help", brief(result))
            if number == 1:
                wrong = {"summary": "x", "findings": [{"id": "R1", "resolution": "fixed"},
                                                      {"id": "R2", "resolution": "disputed", "note": "no"}]}
                self.assert_refused(ValidationError, lambda: self.submit(result, wrong), "R2 does not block")
            result = self.fixed(result, f"fix {number}")
        self.assertIn("it is not given to the Implementer any more", brief(result))
        # The last review passes with the minor one still there: it is reported, and the phase is done.
        self.assertEqual(self.reviewed(result, "PASS", findings=[[MINOR]]).action["action"], "NONE")
        self.assertEqual([item["id"] for item in routing.left_open(self.state(), self.record())], ["R2"])

    def test_a_minor_finding_nobody_settled_stays_in_the_report(self) -> None:
        for fixed, wanted in ((["R1"], [("R2", 1), ("R3", 1)]), (["R1", "R2"], [("R3", 1)])):
            with self.subTest(fixed=fixed):
                self.setUp()
                result = self.reviewed(self.to_first_review(), "CHANGES_REQUESTED", findings=[[FINDING, MINOR, SUGGESTION, STYLE]])
                result = self.implement(result, {"README.md": "# fix\n"}, {"summary": "x", "findings": [
                    {"id": name, "resolution": "fixed"} for name in fixed]})
                self.assertEqual(self.reviewed(result, "PASS").action["action"], "NONE")
                self.assertEqual([(item["id"], item["from_round"])
                                  for item in routing.left_open(self.state(), self.record())], wanted)
                views = (self.root / "projects" / self.state()["project_id"] / "STATUS.md").read_text(encoding="utf-8")
                self.assertEqual("from round 1, not confirmed as fixed" in views, bool(wanted))

    def test_new_minor_findings_without_end_never_start_a_round(self) -> None:
        many = [dict(MINOR, id=f"R{number}", expected=f"nicety {number}") for number in range(1, 40)]
        result = self.reviewed(self.to_first_review(), "PASS", findings=[many])
        self.assertEqual((result.action["action"], self.seen.count("REVIEW"), self.seen.count("IMPLEMENT")),
                         ("NONE", 1, 1))


class EarlierRunTest(Reviews):
    """A run of 0.3.0 goes on as it was started: its form, its order, its limits, no routing."""

    def downgrade(self, fix_rounds: int = 3) -> None:
        path = self.root / "projects" / self.state()["project_id"] / "state.json"
        stored = before_schema_8(json.loads(path.read_text(encoding="utf-8")))
        stored["schema"] = 7
        stored["loop_limits"]["fix_rounds"] = fix_rounds
        stored["policy"]["roles"] = {role: None for role in stored["policy"]["roles"]}
        path.write_text(json.dumps(stored), encoding="utf-8")

    def test_the_review_that_is_out_and_the_ones_after_it_keep_the_earlier_form(self) -> None:
        self.to_first_review(LOGIN_FILES)
        self.downgrade()
        result = self.step()
        inputs = result.action["inputs"]
        self.assertEqual({"pass", "passes", "risk", "review_reason"} & set(inputs), set())
        self.assertEqual((inputs["model"], inputs["model_fallbacks"]), ("fable", ["opus", "sonnet"]))
        self.assertNotIn("category", brief(result))
        self.assert_refused(ValidationError, lambda: self.submit(result, report({**inputs, "pass": 1}, "PASS")),
                            "unknown pass")
        # Six rounds of changes: three fixes, the analysis, one more, and the owner; no limit of rounds of its own.
        fixes = 0
        while result.action["action"] != "ESCALATE":
            result = self.reviewed(result, "CHANGES_REQUESTED",
                                   findings=[[dict(FINDING, expected=f"rule {fixes}"),
                                              dict(MINOR, blocking=True)]])
            self.assertIn(result.action["action"], ("IMPLEMENT", "ANALYZE", "ESCALATE"))
            if result.action["action"] == "ANALYZE":
                result = self.submit(result, analysis(result.action["inputs"]))
            if result.action["action"] == "IMPLEMENT":
                fixes += 1
                result = self.fixed(result, f"fix {fixes}")
        self.assertEqual((fixes, self.seen.count("ANALYZE")), (4, 1))
        self.assertNotIn("review rounds,", result.action["reason"])
        self.assertEqual((self.record()["routing"], self.record()["review_limit"]), (None, None))
        self.assertEqual(self.state()["policy"]["review"], None)
        self.assert_not_merged()

    def test_a_pass_of_an_earlier_run_is_still_a_pass(self) -> None:
        self.to_first_review(LOGIN_FILES)
        self.downgrade()
        done = self.reviewed(self.step(), "PASS")
        self.assertEqual((done.action["action"], len(self.first_parents())), ("NONE", 1))


class HandoverTest(Reviews):
    """A round that is half done goes on in a fresh clone, by another session, from the service branch alone."""

    def clone_engine(self, clone: Path, **options: Any) -> Engine:
        return Engine(clone, clock=self.clock, ids=self.ids, plugin_root=ROOT, wait_limit=0.0, runner=self.runner,
                      sleep=lambda seconds: None, **options)

    def test_the_second_review_is_asked_for_in_the_new_checkout(self) -> None:
        second = self.reviewed(self.to_first_review(LOGIN_FILES, store="branch"), "PASS")
        known = {key: second.action["inputs"][key] for key in ("action_id", "review_run", "head_sha", "pass", "risk")}
        project_id = second.state["project_id"]
        clone = self.base / "fresh clone"
        real_git(self.base, "clone", "--quiet", str(self.origin), str(clone))
        for key in ("user.name", "user.email"):
            real_git(clone, "config", key, real_git(self.project, "config", "--get", key).strip())
        (clone / ".gvidanto").mkdir()
        (clone / ".gvidanto" / "sim").mkdir()
        (clone / ".gvidanto" / "sim" / "pulls.json").write_bytes(
            (self.root / "sim" / "pulls.json").read_bytes())
        self.clock.advance(3 * 3600)  # the lease of the first session is over
        resumed = self.note(self.clone_engine(clone, session="other-session").resume())
        self.assertEqual(resumed.action["action"], "REVIEW", resumed.action)
        self.assertEqual({key: resumed.action["inputs"][key] for key in known}, known)
        self.assertNotEqual(resumed.action["inputs"]["model"], "fable")
        self.note(self.clone_engine(clone, session="other-session").submit(
            "REVIEW", resumed.action["expected_revision"],
            json.dumps(report(resumed.action["inputs"], "CHANGES_REQUESTED", findings=[FINDING]))))
        stored = self.clone_engine(clone).store.load(project_id)["execution"]["phases"]["P1"]
        self.assertEqual([(item["pass"], item["verdict"]) for item in stored["reviews"]],
                         [(1, "PASS"), (2, "CHANGES_REQUESTED")])
        self.assertEqual((stored["stage"], routing.completed_rounds(stored)), ("FIX", 1))


if __name__ == "__main__":
    unittest.main()
