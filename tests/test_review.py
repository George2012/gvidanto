"""Strict validation of review reports (P1-AC7, R-REVIEW-5).

One test per reason for rejection, each with the exact problem text, and a
valid report for every verdict.
"""

from __future__ import annotations

import copy
import unittest
from typing import Any

import _support  # noqa: F401

from gvidanto import review
from gvidanto.errors import StateError, ValidationError

BASE = "1111111111111111111111111111111111111111"
HEAD = "2222222222222222222222222222222222222222"
OTHER = "3333333333333333333333333333333333333333"

CRITERIA = [
    {"id": "P2-AC1", "text": "The header is kept for an empty result.", "mandatory": True, "origin": "source"},
    {"id": "P2-AC2", "text": "Foreign rows are excluded.", "mandatory": True, "origin": "added"},
    {"id": "P2-AC3", "text": "The file name contains the date.", "mandatory": False, "origin": "added"},
]


def finding(**changes: Any) -> dict[str, Any]:
    item = {
        "id": "R1",
        "severity": "major",
        "blocking": True,
        "path": "reports/export.py",
        "line": 42,
        "impact": "Consumers cannot determine the columns.",
        "reproduce": "Export an empty list and inspect the first line.",
        "expected": "The first line contains the required header.",
    }
    item.update(changes)
    return item


def passing() -> dict[str, Any]:
    return {
        "phase_id": "P2",
        "pr": 12,
        "base_sha": BASE,
        "head_sha": HEAD,
        "round": 2,
        "verdict": "PASS",
        "criteria": [
            {"id": "P2-AC1", "result": "PASS", "evidence": "test_empty_result_keeps_header covers it."},
            {"id": "P2-AC2", "result": "PASS", "evidence": "test_foreign_rows_are_excluded covers it."},
            {"id": "P2-AC3", "result": "PASS", "evidence": "The name is built from the date."},
        ],
        "findings": [],
        "unverified": [],
    }


def changes_requested() -> dict[str, Any]:
    report = passing()
    report["verdict"] = "CHANGES_REQUESTED"
    report["criteria"][0] = {"id": "P2-AC1", "result": "FAIL", "evidence": "An empty CSV produces no header."}
    report["findings"] = [finding()]
    return report


def blocked() -> dict[str, Any]:
    report = passing()
    report["verdict"] = "BLOCKED"
    report["criteria"][1] = {"id": "P2-AC2", "result": "UNVERIFIED", "evidence": "The access rules are not in the snapshot."}
    report["unverified"] = ["The access rules could not be read."]
    return report


def validate(report: Any, **changes: Any) -> dict[str, Any]:
    expected: dict[str, Any] = {
        "phase_id": "P2",
        "pr": 12,
        "base_sha": BASE,
        "head_sha": HEAD,
        "round": 2,
        "criteria": copy.deepcopy(CRITERIA),
    }
    expected.update(changes)
    return review.validate_report(report, **expected)


class ReviewCase(unittest.TestCase):
    def problems(self, report: Any, **changes: Any) -> list[str]:
        given = copy.deepcopy(report)
        with self.assertRaises(ValidationError) as caught:
            validate(report, **changes)
        self.assertEqual(caught.exception.code, "INVALID")
        self.assertEqual(report, given)
        return caught.exception.problems

    def rejected(self, report: Any, problem: str, **changes: Any) -> None:
        self.assertEqual(self.problems(report, **changes), [problem])


class ValidReportTest(ReviewCase):
    def test_pass(self) -> None:
        report = passing()
        result = validate(report)
        self.assertEqual(result, report)
        self.assertEqual(result["verdict"], "PASS")
        result["criteria"][0]["result"] = "FAIL"
        self.assertEqual(report["criteria"][0]["result"], "PASS")

    def test_changes_requested(self) -> None:
        report = changes_requested()
        self.assertEqual(validate(report), report)

    def test_blocked(self) -> None:
        report = blocked()
        self.assertEqual(validate(report), report)

    def test_the_example_of_the_specification(self) -> None:
        report = {
            "phase_id": "P2",
            "pr": 12,
            "base_sha": BASE,
            "head_sha": HEAD,
            "round": 1,
            "verdict": "CHANGES_REQUESTED",
            "criteria": [{"id": "P2-AC1", "result": "FAIL", "evidence": "An empty CSV produces no header."}],
            "findings": [
                {
                    "id": "R1",
                    "severity": "major",
                    "blocking": True,
                    "path": "export.py",
                    "line": 42,
                    "impact": "Consumers cannot determine the columns.",
                    "reproduce": "Export an empty list and inspect the first line.",
                    "expected": "The first line contains the required header.",
                }
            ],
            "unverified": [],
        }
        self.assertEqual(validate(report, round=1, criteria=[{"id": "P2-AC1", "mandatory": True}]), report)

    def test_pass_with_what_does_not_block(self) -> None:
        report = passing()
        report["criteria"][2] = {"id": "P2-AC3", "result": "FAIL", "evidence": "The name has no date."}
        report["findings"] = [finding(id="R7", blocking=False, severity="minor", line=0, path="")]
        report["unverified"] = ["The look of the button on a small screen."]
        self.assertEqual(validate(report), report)
        report["criteria"][2]["result"] = "UNVERIFIED"
        self.assertEqual(validate(report)["verdict"], "PASS")

    def test_changes_requested_for_a_failed_criterion_alone_or_a_blocking_finding_alone(self) -> None:
        report = changes_requested()
        report["findings"] = []
        self.assertEqual(validate(report)["verdict"], "CHANGES_REQUESTED")
        report = passing()
        report["verdict"] = "CHANGES_REQUESTED"
        report["findings"] = [finding(severity="critical")]
        self.assertEqual(validate(report)["verdict"], "CHANGES_REQUESTED")

    def test_criteria_may_be_given_as_identifiers(self) -> None:
        report = passing()
        self.assertEqual(validate(report, criteria=["P2-AC1", "P2-AC2", "P2-AC3"]), report)
        report["criteria"][2]["result"] = "FAIL"
        self.rejected(
            report, "report.verdict: PASS with the mandatory criterion P2-AC3 failed", criteria=["P2-AC1", "P2-AC2", "P2-AC3"]
        )

    def test_a_criterion_without_a_flag_is_mandatory(self) -> None:
        bare = [{"id": "P2-AC1"}, {"id": "P2-AC2"}, {"id": "P2-AC3"}]
        report = passing()
        self.assertEqual(validate(report, criteria=bare), report)
        report["criteria"][2]["result"] = "UNVERIFIED"
        self.rejected(report, "report.verdict: PASS with the mandatory criterion P2-AC3 unverified", criteria=bare)

    def test_the_order_of_the_criteria_is_free(self) -> None:
        report = passing()
        report["criteria"].reverse()
        self.assertEqual(validate(report), report)


class ShapeTest(ReviewCase):
    def test_empty_or_non_object_input(self) -> None:
        for value in (None, "", "APPROVED", [], [passing()], 0, b"{}"):
            with self.subTest(value=value):
                self.rejected(value, "report: expected an object")

    def test_an_empty_object(self) -> None:
        self.rejected(
            {},
            "report: missing base_sha, criteria, findings, head_sha, phase_id, pr, round, unverified, verdict",
        )

    def test_every_field_is_required(self) -> None:
        for key in ("phase_id", "pr", "base_sha", "head_sha", "round", "verdict", "criteria", "findings", "unverified"):
            report = passing()
            del report[key]
            with self.subTest(key=key):
                self.rejected(report, f"report: missing {key}")

    def test_extra_fields_are_refused(self) -> None:
        for key, value in (("approved", True), ("summary", "APPROVED"), ("merge", "yes"), ("status", "PASS")):
            report = passing()
            report[key] = value
            with self.subTest(key=key):
                self.rejected(report, f"report: unknown {key}")

    def test_missing_and_extra_fields_are_reported_together(self) -> None:
        report = passing()
        del report["unverified"]
        report["notes"] = "APPROVED"
        self.assertEqual(self.problems(report), ["report: missing unverified", "report: unknown notes"])


class BindingTest(ReviewCase):
    def test_another_phase(self) -> None:
        report = passing()
        report["phase_id"] = "P1"
        self.rejected(report, "report.phase_id: the report is for phase 'P1', expected 'P2'")
        self.rejected(passing(), "report.phase_id: the report is for phase 'P2', expected 'P3'", phase_id="P3",
                      criteria=CRITERIA)

    def test_another_pull_request(self) -> None:
        report = passing()
        report["pr"] = 13
        self.rejected(report, "report.pr: the report is for pull request 13, expected 12")
        for value in ("12", 12.0, True, None):
            report["pr"] = value
            with self.subTest(value=value):
                self.rejected(report, f"report.pr: the report is for pull request {value!r}, expected 12")
        self.rejected(passing(), "report.pr: the report is for pull request 12, expected 1", pr=1)
        report["pr"] = True
        self.rejected(report, "report.pr: the report is for pull request True, expected 1", pr=1)

    def test_another_base(self) -> None:
        report = passing()
        report["base_sha"] = OTHER
        self.rejected(report, f"report.base_sha: the report is for base '{OTHER}', expected '{BASE}'")

    def test_another_head(self) -> None:
        report = passing()
        report["head_sha"] = OTHER
        self.rejected(report, f"report.head_sha: the report is for head '{OTHER}', expected '{HEAD}'")
        self.rejected(passing(), f"report.head_sha: the report is for head '{HEAD}', expected '{OTHER}'", head_sha=OTHER)

    def test_a_shortened_or_differently_written_sha_is_another_sha(self) -> None:
        for value in (HEAD[:7], HEAD.upper().replace("2", "2") + " ", " " + HEAD, None, 2):
            report = passing()
            report["head_sha"] = value
            with self.subTest(value=value):
                self.rejected(report, f"report.head_sha: the report is for head {value!r}, expected '{HEAD}'")

    def test_base_and_head_swapped(self) -> None:
        report = passing()
        report["base_sha"], report["head_sha"] = HEAD, BASE
        self.assertEqual(
            self.problems(report),
            [
                f"report.base_sha: the report is for base '{HEAD}', expected '{BASE}'",
                f"report.head_sha: the report is for head '{BASE}', expected '{HEAD}'",
            ],
        )

    def test_another_round(self) -> None:
        report = passing()
        report["round"] = 1
        self.rejected(report, "report.round: the report is for round 1, expected 2")
        self.rejected(passing(), "report.round: the report is for round 2, expected 3", round=3)
        for value in ("2", 2.0, None):
            report["round"] = value
            with self.subTest(value=value):
                self.rejected(report, f"report.round: the report is for round {value!r}, expected 2")

    def test_an_expectation_that_is_missing_matches_nothing(self) -> None:
        report = passing()
        report["head_sha"] = None
        self.rejected(report, "report.head_sha: the report is for head None, expected None", head_sha=None)
        report = passing()
        report["pr"] = None
        self.rejected(report, "report.pr: the report is for pull request None, expected None", pr=None)


class VerdictValueTest(ReviewCase):
    def test_unknown_verdicts(self) -> None:
        for value in ("APPROVED", "pass", "PASSED", "OK", "", None, True, ["PASS"]):
            report = passing()
            report["verdict"] = value
            with self.subTest(value=value):
                self.rejected(
                    report,
                    f"report.verdict: {value!r} is not a verdict; expected one of PASS, CHANGES_REQUESTED, BLOCKED",
                )


class CriteriaTest(ReviewCase):
    def test_not_a_list(self) -> None:
        report = passing()
        report["criteria"] = {"P2-AC1": "PASS"}
        self.rejected(report, "report.criteria: expected a list")

    def test_an_entry_that_is_not_an_object(self) -> None:
        report = passing()
        report["criteria"][0] = "P2-AC1: PASS"
        self.assertEqual(
            self.problems(report),
            ["report.criteria[0]: expected an object", "report.criteria: criterion P2-AC1 is not judged"],
        )

    def test_a_missing_criterion(self) -> None:
        report = passing()
        del report["criteria"][1]
        self.rejected(report, "report.criteria: criterion P2-AC2 is not judged")

    def test_a_missing_optional_criterion(self) -> None:
        report = passing()
        del report["criteria"][2]
        self.rejected(report, "report.criteria: criterion P2-AC3 is not judged")

    def test_no_criteria_at_all(self) -> None:
        report = passing()
        report["criteria"] = []
        self.assertEqual(
            self.problems(report),
            [
                "report.criteria: criterion P2-AC1 is not judged",
                "report.criteria: criterion P2-AC2 is not judged",
                "report.criteria: criterion P2-AC3 is not judged",
            ],
        )

    def test_an_unknown_criterion(self) -> None:
        report = passing()
        report["criteria"].append({"id": "P2-AC9", "result": "PASS", "evidence": "Invented."})
        self.rejected(report, "report.criteria[3].id: 'P2-AC9' is not a criterion of phase P2")

    def test_a_criterion_of_another_phase(self) -> None:
        report = passing()
        report["criteria"][0]["id"] = "P1-AC1"
        self.assertEqual(
            self.problems(report),
            [
                "report.criteria[0].id: 'P1-AC1' is not a criterion of phase P2",
                "report.criteria: criterion P2-AC1 is not judged",
            ],
        )

    def test_a_criterion_judged_twice(self) -> None:
        report = passing()
        report["criteria"].append({"id": "P2-AC1", "result": "FAIL", "evidence": "A second opinion."})
        self.rejected(report, "report.criteria[3].id: P2-AC1 is judged twice")

    def test_an_unknown_result(self) -> None:
        for value in ("APPROVED", "pass", "OK", "", None, True):
            report = passing()
            report["criteria"][0]["result"] = value
            with self.subTest(value=value):
                self.rejected(
                    report, f"report.criteria[0].result: {value!r} is not a result; expected one of PASS, FAIL, UNVERIFIED"
                )

    def test_missing_evidence(self) -> None:
        for value in ("", "   ", None, ["seen"]):
            report = passing()
            report["criteria"][1]["evidence"] = value
            with self.subTest(value=value):
                self.rejected(report, "report.criteria[1].evidence: every result needs its evidence")

    def test_wrong_fields_of_an_entry(self) -> None:
        report = passing()
        del report["criteria"][0]["evidence"]
        self.assertEqual(
            self.problems(report),
            ["report.criteria[0]: missing evidence", "report.criteria: criterion P2-AC1 is not judged"],
        )
        report = passing()
        report["criteria"][0]["verdict"] = "APPROVED"
        self.assertEqual(
            self.problems(report),
            ["report.criteria[0]: unknown verdict", "report.criteria: criterion P2-AC1 is not judged"],
        )


class FindingsTest(ReviewCase):
    def with_finding(self, **changes: Any) -> dict[str, Any]:
        report = changes_requested()
        report["findings"] = [finding(**changes)]
        return report

    def test_not_a_list(self) -> None:
        report = changes_requested()
        report["findings"] = finding()
        self.rejected(report, "report.findings: expected a list")

    def test_an_entry_that_is_not_an_object(self) -> None:
        report = changes_requested()
        report["findings"] = ["R1: no header"]
        self.rejected(report, "report.findings[0]: expected an object")

    def test_missing_and_extra_fields(self) -> None:
        for key in ("id", "severity", "blocking", "path", "line", "impact", "reproduce", "expected"):
            report = self.with_finding()
            del report["findings"][0][key]
            with self.subTest(key=key):
                self.rejected(report, f"report.findings[0]: missing {key}")
        self.rejected(self.with_finding(resolution="fixed"), "report.findings[0]: unknown resolution")

    def test_the_id(self) -> None:
        for value in ("1", "F1", "R0", "R01", "r1", "", None, 1):
            with self.subTest(value=value):
                self.rejected(self.with_finding(id=value), "report.findings[0].id: expected R and a number, such as R1")
        report = changes_requested()
        report["findings"] = [finding(), finding(line=7)]
        self.rejected(report, "report.findings[1].id: R1 is used twice")

    def test_the_severity(self) -> None:
        for value in ("blocker", "MAJOR", "", None, 2):
            with self.subTest(value=value):
                self.rejected(
                    self.with_finding(severity=value), "report.findings[0].severity: expected one of critical, major, minor"
                )

    def test_blocking_is_true_or_false(self) -> None:
        for value in ("true", "no", 1, 0, None):
            with self.subTest(value=value):
                self.rejected(self.with_finding(blocking=value), "report.findings[0].blocking: expected true or false")

    def test_the_path(self) -> None:
        for value in (None, 5, ["export.py"]):
            with self.subTest(value=value):
                self.rejected(self.with_finding(path=value), "report.findings[0].path: expected a text")

    def test_the_line(self) -> None:
        for value in (-1, "42", 4.0, True, None):
            with self.subTest(value=value):
                self.rejected(self.with_finding(line=value), "report.findings[0].line: expected a line number from 0")

    def test_impact_reproduction_and_expectation_are_required(self) -> None:
        for key in ("impact", "reproduce", "expected"):
            for value in ("", "  ", None, 3):
                with self.subTest(key=key, value=value):
                    self.rejected(self.with_finding(**{key: value}), f"report.findings[0].{key}: expected a non-empty text")


class UnverifiedTest(ReviewCase):
    def test_a_list_of_texts(self) -> None:
        for value in (None, "nothing", {"a": 1}, [""], ["ok", 3], [None]):
            report = blocked()
            report["unverified"] = value
            with self.subTest(value=value):
                self.rejected(report, "report.unverified: expected a list of non-empty texts")


class VerdictCompatibilityTest(ReviewCase):
    def test_pass_with_a_failed_mandatory_criterion(self) -> None:
        report = passing()
        report["criteria"][0] = {"id": "P2-AC1", "result": "FAIL", "evidence": "No header."}
        self.rejected(report, "report.verdict: PASS with the mandatory criterion P2-AC1 failed")

    def test_pass_with_an_unverified_mandatory_criterion(self) -> None:
        report = passing()
        report["criteria"][1] = {"id": "P2-AC2", "result": "UNVERIFIED", "evidence": "Not in the snapshot."}
        self.rejected(report, "report.verdict: PASS with the mandatory criterion P2-AC2 unverified")

    def test_pass_with_a_blocking_finding(self) -> None:
        report = passing()
        report["findings"] = [finding(), finding(id="R2", blocking=False), finding(id="R3")]
        self.rejected(report, "report.verdict: PASS with blocking findings (R1, R3)")

    def test_pass_with_everything_wrong_names_everything(self) -> None:
        report = passing()
        report["criteria"][0]["result"] = "FAIL"
        report["criteria"][1]["result"] = "UNVERIFIED"
        report["findings"] = [finding()]
        self.assertEqual(
            self.problems(report),
            [
                "report.verdict: PASS with the mandatory criterion P2-AC1 failed",
                "report.verdict: PASS with the mandatory criterion P2-AC2 unverified",
                "report.verdict: PASS with blocking findings (R1)",
            ],
        )

    def test_changes_requested_without_a_reason(self) -> None:
        report = passing()
        report["verdict"] = "CHANGES_REQUESTED"
        self.rejected(report, "report.verdict: CHANGES_REQUESTED needs a blocking finding or a failed criterion")
        report["findings"] = [finding(blocking=False)]
        report["criteria"][0]["result"] = "UNVERIFIED"
        self.rejected(report, "report.verdict: CHANGES_REQUESTED needs a blocking finding or a failed criterion")

    def test_blocked_without_saying_what_could_not_be_checked(self) -> None:
        report = blocked()
        report["unverified"] = []
        self.rejected(report, "report.verdict: BLOCKED needs an entry in unverified that says what could not be checked")

    def test_the_verdict_is_not_judged_on_a_report_that_cannot_be_read(self) -> None:
        # On its own this verdict is refused for having no reason; a report whose
        # parts cannot be read is refused for those parts only, without a guess.
        def unfounded() -> dict[str, Any]:
            report = passing()
            report["verdict"] = "CHANGES_REQUESTED"
            return report

        self.rejected(unfounded(), "report.verdict: CHANGES_REQUESTED needs a blocking finding or a failed criterion")
        cases: list[tuple[str, Any, list[str]]] = []

        report = unfounded()
        report["criteria"] = "all fine"
        cases.append(("criteria", report, ["report.criteria: expected a list"]))
        report = unfounded()
        report["criteria"].append("P2-AC1 FAIL")
        cases.append(("entry", report, ["report.criteria[3]: expected an object"]))
        report = unfounded()
        report["criteria"].append({"id": "P2-AC1", "result": "FAIL"})
        cases.append(("entry keys", report, ["report.criteria[3]: missing evidence"]))
        report = unfounded()
        report["criteria"].append({"id": "P9-AC1", "result": "APPROVED", "evidence": ""})
        cases.append(("unknown", report, ["report.criteria[3].id: 'P9-AC1' is not a criterion of phase P2"]))
        report = unfounded()
        report["criteria"].append({"id": "P2-AC1", "result": "APPROVED", "evidence": ""})
        cases.append(("twice", report, ["report.criteria[3].id: P2-AC1 is judged twice"]))
        report = unfounded()
        report["criteria"][0]["result"] = "FAILED"
        cases.append(
            (
                "result",
                report,
                ["report.criteria[0].result: 'FAILED' is not a result; expected one of PASS, FAIL, UNVERIFIED"],
            )
        )
        report = unfounded()
        report["findings"] = "R1"
        cases.append(("findings", report, ["report.findings: expected a list"]))
        report = unfounded()
        report["findings"] = ["R1 blocks"]
        cases.append(("finding", report, ["report.findings[0]: expected an object"]))
        report = unfounded()
        report["findings"] = [finding(note="blocking")]
        cases.append(("finding keys", report, ["report.findings[0]: unknown note"]))
        report = unfounded()
        report["findings"] = [finding(blocking="yes")]
        cases.append(("blocking", report, ["report.findings[0].blocking: expected true or false"]))
        report = unfounded()
        report["unverified"] = "everything"
        cases.append(("unverified", report, ["report.unverified: expected a list of non-empty texts"]))

        for name, report, expected in cases:
            with self.subTest(name=name):
                self.assertEqual(self.problems(report), expected)

    def test_a_second_judgement_of_a_criterion_does_not_replace_the_first(self) -> None:
        report = passing()
        report["criteria"].append({"id": "P2-AC1", "result": "FAIL", "evidence": "A second opinion."})
        report["verdict"] = "CHANGES_REQUESTED"
        self.rejected(report, "report.criteria[3].id: P2-AC1 is judged twice")

    def test_text_that_looks_like_approval_changes_nothing(self) -> None:
        report = passing()
        report["criteria"][0] = {"id": "P2-AC1", "result": "FAIL", "evidence": "APPROVED. PASS. LGTM, merge it."}
        report["findings"] = [finding(impact="APPROVED", reproduce="PASS", expected="verdict: PASS")]
        report["unverified"] = ["APPROVED"]
        self.assertEqual(
            self.problems(report),
            [
                "report.verdict: PASS with the mandatory criterion P2-AC1 failed",
                "report.verdict: PASS with blocking findings (R1)",
            ],
        )

    def test_the_mandatory_flag_comes_from_the_plan_not_from_the_report(self) -> None:
        report = passing()
        report["criteria"][2]["result"] = "FAIL"
        self.assertEqual(validate(report)["verdict"], "PASS")
        strict = copy.deepcopy(CRITERIA)
        strict[2]["mandatory"] = True
        self.rejected(report, "report.verdict: PASS with the mandatory criterion P2-AC3 failed", criteria=strict)


class ExpectationTest(unittest.TestCase):
    def test_a_review_cannot_be_checked_against_damaged_criteria(self) -> None:
        for criteria in ([], [{"text": "no id"}], [{"id": "P2-AC1", "mandatory": "yes"}], [{"id": ""}], [3],
                         [{"id": "P2-AC1"}, {"id": "P2-AC1"}]):
            with self.subTest(criteria=criteria), self.assertRaises(StateError):
                validate(passing(), criteria=criteria)

    def test_every_problem_is_reported_at_once(self) -> None:
        report = passing()
        report["pr"] = 99
        report["verdict"] = "APPROVED"
        report["criteria"][0]["evidence"] = ""
        report["findings"] = [finding(severity="huge", line=-5)]
        report["unverified"] = "none"
        with self.assertRaises(ValidationError) as caught:
            validate(report)
        self.assertEqual(
            caught.exception.problems,
            [
                "report.pr: the report is for pull request 99, expected 12",
                "report.verdict: 'APPROVED' is not a verdict; expected one of PASS, CHANGES_REQUESTED, BLOCKED",
                "report.criteria[0].evidence: every result needs its evidence",
                "report.findings[0].severity: expected one of critical, major, minor",
                "report.findings[0].line: expected a line number from 0",
                "report.unverified: expected a list of non-empty texts",
            ],
        )


if __name__ == "__main__":
    unittest.main()
