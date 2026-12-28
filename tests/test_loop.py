"""Tests for loop protection, error fingerprints and the expert's reports (P3-AC6, P3-AC7, R-WAIT-9, R-REVIEW-3)."""

from __future__ import annotations

import copy
import unittest

import _support  # noqa: F401
from gvidanto import expert, models, review, state, verify
from gvidanto import loop as loops
from gvidanto.errors import ValidationError
from gvidanto.textutil import normalize_output

NOW = "2030-01-01T08:00:00Z"
SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40
SHA_D = "d" * 40
LIMITS = {"same_error": 2, "fix_rounds": 3, "after_analysis": 1}


def failed_check(excerpt: str, **changes) -> dict:
    check = {"id": "unit", "title": "Unit tests", "argv": ["python", "-m", "unittest"], "exit_code": 1,
             "timed_out": False, "error": None, "excerpt": excerpt}
    check.update(changes)
    return check


def finding(**changes) -> dict:
    item = {"id": "R1", "severity": "major", "blocking": True, "path": "app.py", "line": 5,
            "impact": "bye is untested", "reproduce": "read tests/", "expected": "a test that calls bye"}
    item.update(changes)
    return item


class NormalizeTest(unittest.TestCase):
    def test_what_changes_between_two_runs_is_removed(self):
        first = (
            'Traceback:\n  File "C:\\Temp\\verify-ab12\\checkout\\tests\\test_b.py", line 6, in test_b\n'
            "AssertionError: 1 != 2\nRan 3 tests in 0.004s\ncommit 1a2b3c4d5e6f at 2030-01-01T08:00:00Z, 0x7ffde4"
        )
        second = (
            'Traceback:\n  File "/tmp/verify-zz99/checkout/tests/test_b.py", line 9, in test_b\n'
            "AssertionError: 1 != 2\nRan 3 tests in 1.250s\ncommit 9f8e7d6c5b4a at 2031-06-30T23:59:59Z, 0x1000"
        )
        self.assertEqual(normalize_output(first), normalize_output(second))
        self.assertIn("assertionerror: 1 != 2", normalize_output(first))
        self.assertNotIn("1a2b3c4d5e6f", normalize_output(first))
        self.assertNotIn("verify-ab12", normalize_output(first))

    def test_a_temporary_name_that_looks_like_a_hash_or_a_time_is_still_a_directory(self):
        """Found in the verification of review round 4 of P4: ``tempfile`` can name the copy ``verify-a1b2c3d4``
        (all hexadecimal); the path was then split at ``<sha>`` and the same error got another fingerprint."""
        line = 'File "C:\\Temp\\box é 7tov_a0b\\run\\verify\\{name}\\checkout\\tests\\test_b.py", line 6'
        names = ("verify-qlv6o74t", "verify-a1b2c3d4", "verify-12345678", "2030-01-01T08:00:00Z", "0x7ffde4")
        normalized = {normalize_output(line.format(name=name)) for name in names}
        self.assertEqual(len(normalized), 1, normalized)
        self.assertIn('<dir>/test_b.py", line <n>', normalized.pop())

    def test_a_different_message_stays_different(self):
        self.assertNotEqual(normalize_output("AssertionError: 1 != 2"), normalize_output("AssertionError: 1 != 3"))
        self.assertNotEqual(normalize_output("KeyError: 'name'"), normalize_output("KeyError: 'mail'"))


class FingerprintTest(unittest.TestCase):
    def test_the_same_failed_check_on_another_head_has_the_same_fingerprint(self):
        one = failed_check("FAIL: test_b\nAssertionError: 1 != 2\nRan 3 tests in 0.004s (commit 1a2b3c4d)")
        two = failed_check("FAIL: test_b\nAssertionError: 1 != 2\nRan 3 tests in 0.019s (commit 5e6f7a8b)")
        self.assertEqual(verify.failure_fingerprint(one), verify.failure_fingerprint(two))
        self.assertEqual(len(verify.failure_fingerprint(one)), 16)

    def test_a_new_test_does_not_change_the_fingerprint_of_the_same_failure(self):
        """Review of P3, F3: the regression test a fix adds changes the counts, not the error."""
        one = failed_check(
            ".F.\n======\nFAIL: test_b (tests.test_b.BTest.test_b)\nAssertionError: 1 != 2\n------\n"
            "Ran 3 tests in 0.004s\n\nFAILED (failures=1)"
        )
        two = failed_check(
            ".F..s\n======\nFAIL: test_b (tests.test_b.BTest.test_b)\nAssertionError: 1 != 2\n------\n"
            "Ran 5 tests in 0.006s\n\nFAILED (failures=1, skipped=1)"
        )
        self.assertEqual(verify.failure_fingerprint(one), verify.failure_fingerprint(two))
        pytest_one = failed_check("tests/test_b.py .F.  [100%]\nFAILED tests/test_b.py::test_b - assert 1 == 2\n"
                                  "==== 1 failed, 2 passed in 0.10s ====")
        pytest_two = failed_check("tests/test_b.py .F..s  [100%]\nFAILED tests/test_b.py::test_b - assert 1 == 2\n"
                                  "==== 1 failed, 3 passed, 1 skipped in 0.12s ====")
        self.assertEqual(verify.failure_fingerprint(pytest_one), verify.failure_fingerprint(pytest_two))
        # Another failing test, or another assertion, is still another error.
        other_test = failed_check(two["excerpt"].replace("FAIL: test_b (tests.test_b.BTest.test_b)",
                                                         "FAIL: test_c (tests.test_b.BTest.test_c)"))
        other_assertion = failed_check(two["excerpt"].replace("1 != 2", "1 != 3"))
        for other in (other_test, other_assertion):
            self.assertNotEqual(verify.failure_fingerprint(one), verify.failure_fingerprint(other))

    def test_another_check_another_error_or_a_timeout_is_another_fingerprint(self):
        base = failed_check("AssertionError: 1 != 2")
        others = (
            failed_check("AssertionError: 1 != 2", id="lint"),
            failed_check("AssertionError: 5 != 2"),
            failed_check("AssertionError: 1 != 2", timed_out=True, exit_code=None),
        )
        for other in others:
            with self.subTest(other=other["id"]):
                self.assertNotEqual(verify.failure_fingerprint(base), verify.failure_fingerprint(other))

    def test_labels_name_the_check_and_how_it_ended(self):
        self.assertEqual(verify.failure_label(failed_check("x")), "check unit: exit code 1")
        self.assertEqual(verify.failure_label(failed_check("x", timed_out=True)), "check unit: timed out")
        self.assertEqual(verify.failure_label(failed_check("x", exit_code=None)), "check unit: could not run")

    def test_a_finding_keeps_its_fingerprint_across_rounds_and_lines(self):
        first = finding()
        second = finding(id="R3", line=40, severity="critical", impact="worded differently")
        self.assertEqual(review.finding_fingerprint(first), review.finding_fingerprint(second))
        self.assertNotEqual(review.finding_fingerprint(first), review.finding_fingerprint(finding(path="other.py")))
        self.assertNotEqual(
            review.finding_fingerprint(first), review.finding_fingerprint(finding(expected="bye returns a string"))
        )

    def test_the_errors_of_a_report_are_blocking_findings_and_failed_criteria(self):
        report = {
            "findings": [finding(), finding(id="R2", blocking=False, path="docs.md")],
            "criteria": [{"id": "C1", "result": "FAIL", "evidence": "x"}, {"id": "C2", "result": "PASS",
                                                                            "evidence": "y"}],
        }
        errors = review.errors_of(report)
        self.assertEqual([item["label"][:16] for item in errors], ["finding R1 (app.", "criterion C1 fai"])
        self.assertEqual(errors[0]["fingerprint"], review.finding_fingerprint(finding()))
        self.assertEqual(errors[1]["fingerprint"], review.criterion_fingerprint("C1"))


def fresh() -> dict:
    return state.new_loop()


def error(fingerprint: str = "f1", label: str = "check unit: exit code 1") -> dict:
    return {"fingerprint": fingerprint, "label": label}


class LoopTest(unittest.TestCase):
    def failure(self, loop, sha, errors=None, *, fix=True, source="verify", same_error=2):
        """Record one failure (named so that it does not hide ``TestCase.fail``)."""
        return loops.record_failure(loop, source=source, sha=sha, errors=errors or [error()], fix=fix,
                                    same_error=same_error, now=NOW)

    def test_the_first_implementation_failing_is_not_an_unsuccessful_fix_round(self):
        loop = fresh()
        entry, assigned = self.failure(loop, SHA_A, fix=False)
        self.assertFalse(entry["counted"])
        self.assertEqual(loop["unsuccessful"], 0)
        self.assertIsNone(assigned)
        self.assertEqual(loops.outcome(loop, LIMITS), loops.OUTCOME_FIX)

    def test_the_same_error_on_a_new_head_assigns_another_method(self):
        loop = fresh()
        self.failure(loop, SHA_A, fix=False)
        entry, assigned = self.failure(loop, SHA_B)
        self.assertTrue(entry["counted"])
        self.assertEqual(assigned["method"], "reproduce")
        self.assertEqual(assigned["count"], 2)
        _, again = self.failure(loop, SHA_C)
        self.assertEqual(again["method"], "bisect")  # each repetition gets the next method
        self.assertEqual([item["method"] for item in loop["methods"]], ["reproduce", "bisect"])

    def test_a_different_error_resets_the_repetition_count(self):
        loop = fresh()
        self.failure(loop, SHA_A, fix=False)
        _, assigned = self.failure(loop, SHA_B, [error("f2", "check lint: exit code 1")])
        self.assertIsNone(assigned)
        self.assertEqual(loop["streaks"], {"f2": {"count": 1, "label": "check lint: exit code 1", "sha": SHA_B}})
        _, assigned = self.failure(loop, SHA_C, [error("f1")])
        self.assertIsNone(assigned)  # f1 came back after a gap: its count starts again
        self.assertEqual(loop["streaks"]["f1"]["count"], 1)

    def test_a_repeat_on_the_same_head_is_not_progress_and_not_counted(self):
        loop = fresh()
        self.failure(loop, SHA_A, fix=False)
        self.failure(loop, SHA_B)
        entry, assigned = self.failure(loop, SHA_B, source="review")
        self.assertFalse(entry["counted"])
        self.assertIsNone(assigned)
        self.assertEqual(loop["unsuccessful"], 1)
        self.assertEqual(loop["streaks"]["f1"]["count"], 2)

    def test_a_larger_same_error_limit_waits_longer(self):
        loop = fresh()
        self.failure(loop, SHA_A, fix=False, same_error=3)
        _, first = self.failure(loop, SHA_B, same_error=3)
        _, second = self.failure(loop, SHA_C, same_error=3)
        self.assertIsNone(first)
        self.assertEqual(second["method"], "reproduce")

    def test_an_upheld_dispute_counts_but_is_no_new_head(self):
        loop = fresh()
        self.failure(loop, SHA_A, fix=False, source="review")
        entry, assigned = self.failure(loop, SHA_A, source="dispute", fix=False)
        self.assertTrue(entry["counted"])
        self.assertIsNone(assigned)
        self.assertEqual(loop["unsuccessful"], 1)

    def test_an_upheld_dispute_is_not_counted_where_the_review_rounds_are_limited(self):
        """P11: nothing was fixed and nothing reviewed again; the failure is still recorded."""
        loop = fresh()
        self.failure(loop, SHA_A, fix=False, source="review")
        entry, assigned = loops.record_failure(loop, source="dispute", sha=SHA_A, errors=[error()], fix=False,
                                               same_error=2, now=NOW, dispute_counts=False)
        self.assertEqual((entry["counted"], assigned, loop["unsuccessful"]), (False, None, 0))
        self.assertEqual([item["source"] for item in loop["failures"]], ["review", "dispute"])
        # Only a dispute is exempt: a fix that failed counts whatever the caller says about disputes.
        entry, _ = loops.record_failure(loop, source="review", sha=SHA_B, errors=[error()], fix=True, same_error=2,
                                        now=NOW, dispute_counts=False)
        self.assertEqual((entry["counted"], loop["unsuccessful"]), (True, 1))

    def test_fix_rounds_lead_to_an_analysis_then_after_analysis_to_the_owner(self):
        loop = fresh()
        self.failure(loop, SHA_A, fix=False)
        for sha in (SHA_B, SHA_C):
            self.failure(loop, sha)
            self.assertEqual(loops.outcome(loop, LIMITS), loops.OUTCOME_FIX)
        self.failure(loop, SHA_D)
        self.assertEqual(loop["unsuccessful"], 3)
        self.assertEqual(loops.outcome(loop, LIMITS), loops.OUTCOME_ANALYZE)
        loop["analyses"].append({"analysis": 1})
        loop["since_analysis"] = 0
        self.assertEqual(loops.outcome(loop, LIMITS), loops.OUTCOME_FIX)
        self.failure(loop, "e" * 40)
        self.assertEqual(loop["since_analysis"], 1)
        self.assertEqual(loops.outcome(loop, LIMITS), loops.OUTCOME_STOP)
        self.assertEqual(loops.outcome(loop, dict(LIMITS, after_analysis=2)), loops.OUTCOME_FIX)

    def grant(self, loop):
        """What the owner's answer "fix" records (``Engine.answer``)."""
        loop["owner_rounds"] += 1
        loop["owner_since"] = loop["unsuccessful"]

    def test_by_default_the_expert_comes_after_two_unsuccessful_fixes(self):
        """P11: first review, two fixes, the expert, one last fix, then the owner."""
        loop, seen = state.new_loop(), []
        for number in range(1, 5):
            loops.record_failure(loop, source="review", sha=str(number) * 40, fix=number > 1, same_error=2, now=NOW,
                                 round=number, errors=[{"fingerprint": f"{number:016d}", "label": f"error {number}"}])
            seen.append(loops.outcome(loop, state.LOOP_DEFAULTS))
            if seen[-1] == loops.OUTCOME_ANALYZE:
                loop["analyses"].append({"n": 1})
                loop["since_analysis"] = 0
        self.assertEqual(seen, [loops.OUTCOME_FIX, loops.OUTCOME_FIX, loops.OUTCOME_ANALYZE, loops.OUTCOME_STOP])

    def test_a_round_the_owner_granted_is_one_round_and_the_stop_comes_back(self):
        """P4-AC9: the owner's answer "fix" grants one round; when it fails, the run stops again."""
        loop = fresh()
        loop["analyses"].append({"analysis": 1})
        self.failure(loop, SHA_A, fix=False)
        self.failure(loop, SHA_B)
        self.assertEqual(loops.outcome(loop, LIMITS), loops.OUTCOME_STOP)
        self.grant(loop)
        self.assertTrue(loops.owner_round(loop))
        self.assertFalse(loops.owner_failed(loop))
        self.failure(loop, SHA_C)
        self.assertEqual(loops.outcome(loop, LIMITS), loops.OUTCOME_STOP)
        self.assertEqual(loops.outcome(loop, dict(LIMITS, after_analysis=9)), loops.OUTCOME_STOP)
        self.assertEqual((loop["unsuccessful"], loop["since_analysis"]), (2, 2))
        self.assertTrue(loops.owner_failed(loop))
        self.assertFalse(loops.owner_round(loop))
        # A second answer grants one more round, counted from the failures at that answer.
        self.grant(loop)
        self.assertTrue(loops.owner_round(loop))
        self.failure(loop, SHA_D)
        self.assertEqual(loops.outcome(loop, LIMITS), loops.OUTCOME_STOP)

    def test_a_round_the_owner_granted_stops_whatever_the_limits_say(self):
        """Review round 4 of P4, F1: an unsettled dispute stops before any limit is reached; the owner's round
        is still exactly one round: neither another fix nor an analysis follows its failure."""
        loop = fresh()
        self.failure(loop, SHA_A, fix=False)  # the first implementation, not a fix round
        self.assertEqual(loop["unsuccessful"], 0)
        self.grant(loop)  # the owner's fix after a dispute stop, before any analysis
        self.failure(loop, SHA_B)
        self.assertEqual(loop["unsuccessful"], 1)
        self.assertEqual(loops.outcome(loop, LIMITS), loops.OUTCOME_STOP)
        # Without the owner's answer the same failure leaves rounds before an analysis.
        plain = fresh()
        self.failure(plain, SHA_A, fix=False)
        self.failure(plain, SHA_B)
        self.assertEqual(loops.outcome(plain, LIMITS), loops.OUTCOME_FIX)
        # Near the limit, the owner's failed round stops instead of asking for an analysis.
        near = fresh()
        for sha in (SHA_A, SHA_B):
            self.failure(near, sha)
        self.grant(near)
        self.failure(near, SHA_C)
        self.assertEqual(loops.outcome(near, LIMITS), loops.OUTCOME_STOP)
        # A failure that is not a new round (the same head reviewed again) is not the round failing.
        again = fresh()
        self.failure(again, SHA_A, fix=False)
        self.grant(again)
        self.failure(again, SHA_A, source="review")
        self.assertFalse(loops.owner_failed(again))

    def test_more_failures_never_lead_away_from_a_stop(self):
        """Review of P3, F7: whatever the limits and the failures, the loop ends with the owner, never a pass.

        Every outcome is a fix, an analysis or a stop; the counter never goes
        down; and once the run must stop, more failures (of any source) keep
        it stopped.
        """
        sources = ("verify", "review", "dispute")
        for fix_rounds in (1, 2, 3):
            for after_analysis in (0, 1, 2):
                limits = dict(LIMITS, fix_rounds=fix_rounds, after_analysis=after_analysis)
                with self.subTest(limits=limits):
                    loop = fresh()
                    self.failure(loop, SHA_A, fix=False)
                    seen, stopped_at, unsuccessful = [], None, 0
                    for index in range(12):
                        sha = f"{index + 1:040x}"
                        self.failure(loop, sha, source=sources[index % 3])
                        decision = loops.outcome(loop, limits)
                        self.assertIn(decision, (loops.OUTCOME_FIX, loops.OUTCOME_ANALYZE, loops.OUTCOME_STOP))
                        self.assertGreaterEqual(loop["unsuccessful"], unsuccessful)
                        unsuccessful = loop["unsuccessful"]
                        if stopped_at is not None:
                            self.assertEqual(decision, loops.OUTCOME_STOP, seen)
                        seen.append(decision)
                        if decision == loops.OUTCOME_ANALYZE:
                            # What the engine records with the expert's analysis, and what follows it.
                            loop["analyses"].append({"analysis": 1})
                            loop["since_analysis"] = 0
                            decision = loops.outcome(loop, limits)
                            self.assertEqual(decision, loops.OUTCOME_STOP if after_analysis == 0
                                             else loops.OUTCOME_FIX)
                        if decision == loops.OUTCOME_STOP and stopped_at is None:
                            stopped_at = index
                    self.assertEqual(seen.count(loops.OUTCOME_ANALYZE), 1, seen)
                    self.assertEqual(seen.index(loops.OUTCOME_ANALYZE), fix_rounds - 1, seen)
                    self.assertEqual(stopped_at, fix_rounds - 1 + after_analysis, seen)

    def test_a_review_that_keeps_changes_after_a_rejection_is_counted(self):
        """Review of P3, F2: the same head failing again after an expert rejected a finding is a lost round."""
        loop = fresh()
        self.failure(loop, SHA_A, fix=False, source="review")
        entry, _ = loops.record_failure(loop, source="review", sha=SHA_A, errors=[error("f2")], fix=False,
                                        same_error=2, now=NOW, after_rejection=True)
        self.assertTrue(entry["counted"])
        self.assertEqual(loop["unsuccessful"], 1)
        # Without a rejection before it, an updated review of the same head is still not counted again.
        entry, _ = self.failure(loop, SHA_A, [error("f2")], fix=False, source="review")
        self.assertFalse(entry["counted"])
        self.assertEqual(loop["unsuccessful"], 1)

    def test_the_history_names_commits_and_fingerprints(self):
        loop = fresh()
        self.failure(loop, SHA_A, fix=False)
        self.failure(loop, SHA_B)
        lines = loops.history_lines(loop)
        self.assertEqual(lines[0], f"failure 1 (verify, not counted as a fix round) on {SHA_A}: "
                                   "check unit: exit code 1 [fingerprint f1]")
        self.assertIn(f"unsuccessful fix round) on {SHA_B}", lines[1])

    def test_an_unknown_source_is_refused(self):
        with self.assertRaises(ValueError):
            self.failure(fresh(), SHA_A, source="owner")


class LimitsTest(unittest.TestCase):
    def test_defaults_and_overrides(self):
        self.assertEqual(state.loop_limits(), {"same_error": 2, "fix_rounds": 2, "after_analysis": 1})
        self.assertEqual(state.loop_limits({"fix_rounds": 5}), {"same_error": 2, "fix_rounds": 5, "after_analysis": 1})
        self.assertEqual(state.loop_limits({"after_analysis": 0})["after_analysis"], 0)
        # The first review, the fixes and the one after the analysis are the review rounds a run has by default.
        limits = state.loop_limits()
        self.assertEqual(1 + limits["fix_rounds"] + limits["after_analysis"], models.REVIEW_DEFAULTS["max_rounds"])

    def test_bad_limits_are_refused_with_every_problem(self):
        cases = (
            ({"same_error": 1}, "same_error"),
            ({"fix_rounds": 0}, "fix_rounds"),
            ({"fix_rounds": 21}, "fix_rounds"),
            ({"after_analysis": -1}, "after_analysis"),
            ({"after_analysis": True}, "after_analysis"),
            ({"fix_rounds": "3"}, "fix_rounds"),
            ({"rounds": 3}, "unknown rounds"),
            ([], "expected an object"),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                with self.assertRaises(ValidationError) as caught:
                    state.loop_limits(value)
                self.assertTrue(any(expected in problem for problem in caught.exception.problems),
                                caught.exception.problems)


# -- the expert's reports -----------------------------------------------------------

BINDING = {"project_id": "reports-export", "phase_id": "P1", "pr": 7, "head_sha": SHA_B, "round": 1, "dispute": 1}
OTHERS = {"Reviewer": ["review-0001"], "Implementer": ["P1-implement-1"]}
CHECKS = {"unit": "FAIL: test_bye\nAssertionError: 'bye' != 'Bye'\nRan 3 tests in 0.01s"}


def dispute_report(**changes) -> dict:
    report = dict(BINDING, agent="expert-0002", results=[
        {"finding": "R1", "outcome": "rejected", "explanation": "bye is tested in test_bye.",
         "evidence": [{"kind": "example", "where": "tests/test_app.py:9", "input": "bye()",
                       "expected": "no test calls bye", "actual": "test_bye calls bye"}]},
    ])
    report.update(changes)
    return report


def validate(report: dict, findings=("R1",)) -> dict:
    return expert.validate_dispute(report, binding=BINDING, findings=list(findings), agent="expert-0002",
                                   others=OTHERS, checks=CHECKS)


class DisputeReportTest(unittest.TestCase):
    def problems(self, report: dict, findings=("R1",)) -> list[str]:
        with self.assertRaises(ValidationError) as caught:
            validate(report, findings)
        return caught.exception.problems

    def test_a_rejection_with_an_example_or_a_recorded_check_is_accepted(self):
        self.assertEqual(validate(dispute_report())["results"][0]["outcome"], "rejected")
        check = dispute_report(results=[{"finding": "R1", "outcome": "rejected", "explanation": "the check shows it",
                                         "evidence": [{"kind": "check", "check": "unit",
                                                       "output": "AssertionError: 'bye' != 'Bye'"}]}])
        self.assertEqual(validate(check)["results"][0]["evidence"][0]["check"], "unit")

    def test_upheld_and_inconclusive_need_no_evidence(self):
        for outcome in ("upheld", "inconclusive"):
            with self.subTest(outcome=outcome):
                report = dispute_report(results=[{"finding": "R1", "outcome": outcome, "explanation": "because",
                                                  "evidence": []}])
                self.assertEqual(validate(report)["results"][0]["outcome"], outcome)

    def test_a_rejection_without_concrete_evidence_is_refused(self):
        bare = dispute_report(results=[{"finding": "R1", "outcome": "rejected", "explanation": "I disagree",
                                        "evidence": []}])
        self.assertTrue(any("needs concrete evidence" in line for line in self.problems(bare)))
        same = dispute_report()
        same["results"][0]["evidence"][0]["actual"] = "no test calls bye"
        self.assertTrue(any("shows nothing" in line for line in self.problems(same)))

    def test_a_check_the_module_did_not_run_or_output_it_did_not_print_is_not_evidence(self):
        invented = dispute_report(results=[{"finding": "R1", "outcome": "rejected", "explanation": "ran it",
                                            "evidence": [{"kind": "check", "check": "pytest", "output": "1 passed"}]}])
        self.assertTrue(any("was not run by the module" in line for line in self.problems(invented)))
        quoted = dispute_report(results=[{"finding": "R1", "outcome": "rejected", "explanation": "ran it",
                                          "evidence": [{"kind": "check", "check": "unit", "output": "OK"}]}])
        self.assertTrue(any("not in the recorded output" in line for line in self.problems(quoted)))

    def test_a_quote_of_a_check_is_a_whole_line_or_long_enough(self):
        """Review round 2 of P3, F3: one character of a recorded output is not evidence."""
        def rejected_with(output: str) -> dict:
            return dispute_report(results=[{"finding": "R1", "outcome": "rejected", "explanation": "the check shows it",
                                            "evidence": [{"kind": "check", "check": "unit", "output": output}]}])

        for short in ("a", "F", "bye", "Ran 3", " 'bye' != "):
            with self.subTest(output=short):
                found = self.problems(rejected_with(short))
                self.assertTrue(any("must be a whole line" in line for line in found), found)
        # A whole line, however short, and a long enough part of the output are quotes.
        for good in ("FAIL: test_bye", "  FAIL:   test_bye ", "AssertionError: 'bye' != 'Bye'", "'bye' != 'Bye'\nRan 3",
                     "test_bye\nAssertionError"):
            with self.subTest(output=good):
                self.assertEqual(validate(rejected_with(good))["results"][0]["evidence"][0]["check"], "unit")

    def test_the_reviewer_or_the_implementer_cannot_settle_their_own_dispute(self):
        for agent, role in (("review-0001", "Reviewer"), ("P1-implement-1", "Implementer")):
            with self.subTest(role=role):
                found = self.problems(dispute_report(agent=agent))
                self.assertTrue(any(f"is the {role} of this phase" in line for line in found), found)
        found = self.problems(dispute_report(agent="expert-9999"))
        self.assertTrue(any("this action was given to 'expert-0002'" in line for line in found))

    def test_a_report_for_another_head_round_or_dispute_is_refused(self):
        for key, value in (("head_sha", SHA_A), ("round", 2), ("dispute", 2), ("pr", 8), ("phase_id", "P2"),
                           ("project_id", "other"), ("round", "1")):
            with self.subTest(key=key, value=value):
                found = self.problems(dispute_report(**{key: value}))
                self.assertTrue(any(line.startswith(f"report.{key}:") for line in found), found)

    def test_every_disputed_finding_needs_exactly_one_result(self):
        found = self.problems(dispute_report(), findings=("R1", "R2"))
        self.assertTrue(any("R2 has no result" in line for line in found))
        twice = dispute_report()
        twice["results"].append(copy.deepcopy(twice["results"][0]))
        self.assertTrue(any("judged twice" in line for line in self.problems(twice)))
        other = dispute_report()
        other["results"][0]["finding"] = "R9"
        self.assertTrue(any("not a finding of this dispute" in line for line in self.problems(other)))

    def test_the_fields_are_exact(self):
        extra = dispute_report(verdict="PASS")
        self.assertTrue(any("unknown verdict" in line for line in self.problems(extra)))
        missing = dispute_report()
        del missing["agent"]
        self.assertTrue(any("missing agent" in line for line in self.problems(missing)))
        outcome = dispute_report()
        outcome["results"][0]["outcome"] = "dropped"
        self.assertTrue(any("expected one of upheld, rejected, inconclusive" in line
                            for line in self.problems(outcome)))


ANALYSIS_BINDING = {"project_id": "reports-export", "phase_id": "P1", "head_sha": SHA_C, "analysis": 1}


def analysis_report(**changes) -> dict:
    report = dict(ANALYSIS_BINDING, agent="expert-0003", root_cause="The fixture reuses a closed file.",
                  evidence=["tests/test_app.py:12 opens it once", "fingerprint f1 on three heads"],
                  recommendation="Open the file per test.")
    report.update(changes)
    return report


class AnalysisReportTest(unittest.TestCase):
    def check(self, report: dict) -> dict:
        return expert.validate_analysis(report, binding=ANALYSIS_BINDING, agent="expert-0003", others=OTHERS)

    def problems(self, report: dict) -> list[str]:
        with self.assertRaises(ValidationError) as caught:
            self.check(report)
        return caught.exception.problems

    def test_a_bound_report_is_accepted(self):
        self.assertEqual(self.check(analysis_report())["recommendation"], "Open the file per test.")

    def test_an_analysis_needs_a_cause_evidence_and_a_recommendation(self):
        for change, expected in (({"root_cause": " "}, "report.root_cause"), ({"evidence": []}, "report.evidence"),
                                 ({"evidence": ["", "x"]}, "report.evidence"),
                                 ({"recommendation": None}, "report.recommendation")):
            with self.subTest(change=change):
                self.assertTrue(any(line.startswith(expected) for line in self.problems(analysis_report(**change))))

    def test_an_analysis_of_another_head_or_by_the_reviewer_is_refused(self):
        self.assertTrue(any(line.startswith("report.head_sha") for line in
                            self.problems(analysis_report(head_sha=SHA_B))))
        self.assertTrue(any("is the Reviewer of this phase" in line for line in
                            self.problems(analysis_report(agent="review-0001"))))


if __name__ == "__main__":
    unittest.main()
