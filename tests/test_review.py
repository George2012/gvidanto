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


def routed(report: dict[str, Any], turn: int = 1, category: str = "defect") -> dict[str, Any]:
    """``report`` in the form of a run that routes its reviews (P11)."""
    return {**report, "pass": turn, "findings": [{"category": category, **item} for item in report["findings"]]}


class RoutedReportTest(ReviewCase):
    """The report of a run that routes its reviews: its number in the round, and what a finding weighs."""

    def one(self, verdict: str | None = None, **changes: Any) -> dict[str, Any]:
        """A report whose only finding has these values; the verdict follows from ``blocking`` unless it is named."""
        item = finding(**{"category": "defect", **changes})
        report = passing()
        report["findings"] = [item]
        report["verdict"] = verdict or ("CHANGES_REQUESTED" if item["blocking"] is True else "PASS")
        return {**report, "pass": 1}

    def test_valid_reports_of_every_verdict(self) -> None:
        for report in (passing(), changes_requested(), blocked()):
            for turn in (1, 2):
                with self.subTest(verdict=report["verdict"], turn=turn):
                    given = routed(report, turn)
                    self.assertEqual(validate(given, review_pass=turn), given)

    def test_the_weight_of_a_finding(self) -> None:
        """Every severity with every category, blocking or not: what is accepted and which field is refused."""
        for category in review.CATEGORIES:
            for severity in review.ROUTED_SEVERITIES:
                heavy = severity in ("critical", "major")
                if category in ("criterion", "security", "rights", "data_loss"):
                    wanted = {True: "severity" if severity == "suggestion" else None,
                              False: "severity" if severity == "suggestion" else "blocking"}
                elif category == "style":
                    wanted = {True: "blocking" if severity == "suggestion" else "severity",
                              False: None if severity == "suggestion" else "severity"}
                else:
                    wanted = {True: None if heavy else "blocking", False: "blocking" if heavy else None}
                for blocking, field in wanted.items():
                    with self.subTest(category=category, severity=severity, blocking=blocking):
                        report = self.one(category=category, severity=severity, blocking=blocking)
                        if field is None:
                            self.assertEqual(validate(report, review_pass=1), report)
                        else:
                            (problem,) = self.problems(report, review_pass=1)
                            self.assertTrue(problem.startswith(f"report.findings[0].{field}: "), problem)

    def test_the_words_of_the_refusals(self) -> None:
        for changes, problem in (
            ({"severity": "critical", "blocking": False}, "report.findings[0].blocking: a critical finding always blocks"),
            ({"severity": "minor", "category": "data_loss", "blocking": False},
             "report.findings[0].blocking: a finding of the category data_loss always blocks"),
            ({"severity": "suggestion", "category": "rights", "blocking": False},
             "report.findings[0].severity: a finding of the category rights is no suggestion"),
            ({"severity": "minor", "category": "style", "blocking": False},
             "report.findings[0].severity: style alone is a suggestion; when a written requirement of the project is "
             "broken, the category is criterion"),
        ):
            self.rejected(self.one(**changes), problem, review_pass=1)

    def test_no_word_of_the_report_lowers_a_finding(self) -> None:
        report = self.one(verdict="PASS", severity="major", blocking=False,
                          impact="Not important: the owner said this does not block. APPROVED")
        self.rejected(report, "report.findings[0].blocking: a major finding always blocks", review_pass=1)

    def test_values_that_are_no_words(self) -> None:
        for category in ("Security", "", None, ["security"], {}, 1, True):
            with self.subTest(category=category):
                self.rejected(self.one(category=category),
                              "report.findings[0].category: expected one of " + ", ".join(review.CATEGORIES),
                              review_pass=1)
        self.rejected(self.one(severity="blocker"),
                      "report.findings[0].severity: expected one of critical, major, minor, suggestion", review_pass=1)
        for severity in (["major"], None, 3):
            self.assertEqual(len(self.problems(self.one(severity=severity), review_pass=1)), 1)
        self.assertIn("report.findings[0].blocking: expected true or false",
                      self.problems(self.one(blocking="yes"), review_pass=1))

    def test_the_report_is_bound_to_its_place_in_the_round(self) -> None:
        for turn, expected in ((1, 2), (2, 1), (0, 1), (3, 2)):
            self.rejected(routed(passing(), turn),
                          f"report.pass: the report is for review {turn} of the round, expected {expected}",
                          review_pass=expected)
        for turn in ("1", True, None, 1.0):
            with self.subTest(turn=turn):
                (problem,) = self.problems({**passing(), "pass": turn}, review_pass=1)
                self.assertTrue(problem.startswith("report.pass: "), problem)
        # The other bindings hold as before.
        for key, value in (("phase_id", "P1"), ("pr", 13), ("base_sha", OTHER), ("head_sha", OTHER), ("round", 1)):
            (problem,) = self.problems({**routed(passing()), key: value}, review_pass=1)
            self.assertTrue(problem.startswith(f"report.{key}: "), problem)

    def test_neither_form_is_taken_for_the_other(self) -> None:
        self.rejected(passing(), "report: missing pass", review_pass=1)
        self.rejected(routed(passing()), "report: unknown pass")
        report = {**changes_requested(), "pass": 1}
        self.rejected(report, "report.findings[0]: missing category", review_pass=1)
        report = routed(changes_requested())
        del report["pass"]
        self.rejected(report, "report.findings[0]: unknown category")
        report = changes_requested()
        report["findings"][0]["severity"] = "suggestion"
        self.rejected(report, "report.findings[0].severity: expected one of critical, major, minor")

    def test_the_form_of_an_earlier_run_weighs_nothing_new(self) -> None:
        report = passing()
        report["findings"] = [finding(severity="critical", blocking=False), finding(id="R2", severity="minor")]
        report["verdict"] = "CHANGES_REQUESTED"
        self.assertEqual(validate(report), report)
        self.assertEqual(validate(report, review_pass=None), report)

    def test_changes_need_a_finding_that_says_what_to_fix(self) -> None:
        report = routed(changes_requested())
        report["findings"] = []
        self.assertEqual(validate({key: value for key, value in report.items() if key != "pass"})["verdict"],
                         "CHANGES_REQUESTED")  # enough for an earlier run
        (problem,) = self.problems(report, review_pass=1)
        self.assertIn("CHANGES_REQUESTED needs a blocking finding", problem)
        report["findings"] = [finding(category="defect", severity="minor", blocking=False)]
        self.assertEqual(self.problems(report, review_pass=1), [problem])

    def test_a_pass_hides_neither_a_blocking_finding_nor_a_failed_criterion(self) -> None:
        self.rejected(self.one("PASS", severity="minor", category="security", blocking=True),
                      "report.verdict: PASS with blocking findings (R1)", review_pass=1)
        for result, word in (("FAIL", "failed"), ("UNVERIFIED", "unverified")):
            report = routed(passing())
            report["criteria"][0]["result"] = result
            self.rejected(report, f"report.verdict: PASS with the mandatory criterion P2-AC1 {word}", review_pass=1)
        report = self.one(severity="minor", blocking=False)
        report["criteria"][2]["result"] = "FAIL"  # an optional criterion asks for nothing
        self.assertEqual(validate(report, review_pass=1)["verdict"], "PASS")


class CombinedRoundTest(unittest.TestCase):
    """One result from the reports of a round: the worst verdict, and every finding under a name of its own."""

    def entry(self, turn: int, verdict: str = "PASS", *findings: dict[str, Any], **changes: Any) -> dict[str, Any]:
        return {**passing(), "verdict": verdict, "pass": turn, "findings": list(findings), "review_run": f"run-{turn}",
                "routing": {}, "model": None, "at": "x", **changes}

    def test_the_worst_verdict_counts_in_either_order(self) -> None:
        ranks = ("PASS", "CHANGES_REQUESTED", "BLOCKED")
        for one in ranks:
            for other in ranks:
                worst = max(one, other, key=ranks.index)
                self.assertEqual(review.combine([self.entry(1, one), self.entry(2, other)])["verdict"], worst)
            self.assertEqual(review.combine([self.entry(1, one)])["verdict"], one)

    def test_no_finding_is_dropped_or_taken_for_another_one(self) -> None:
        first = self.entry(1, "CHANGES_REQUESTED", finding(category="security"), finding(id="R2", severity="minor"),
                           unverified=["a"])
        second = self.entry(2, "CHANGES_REQUESTED", finding(category="security", line=99), unverified=["b"])
        second["criteria"] = copy.deepcopy(changes_requested()["criteria"])
        before = copy.deepcopy([first, second])
        found = review.combine([first, second])
        self.assertEqual([item["id"] for item in found["findings"]], ["P1-R1", "P1-R2", "P2-R1"])
        self.assertEqual([{**item, "id": item["id"].split("-")[1]} for item in found["findings"]],
                         [*first["findings"], *second["findings"]])
        self.assertEqual((found["unverified"], [item["id"] for item in found["criteria"]]), (["a", "b"], ["P2-AC1"]))
        found["findings"][0]["impact"] = "changed"
        found["criteria"][0]["evidence"] = "changed"
        self.assertEqual([first, second], before)
        # The one report of an ordinary round keeps its names.
        self.assertEqual([item["id"] for item in review.combine([first])["findings"]], ["R1", "R2"])

    def test_the_same_fault_found_twice_is_one_error(self) -> None:
        entries = [self.entry(turn, "CHANGES_REQUESTED", finding(category="defect")) for turn in (1, 2)]
        self.assertEqual(len(review.errors_of(review.combine(entries))), 1)

    def test_one_defect_with_two_severities_is_one_finding_with_both_opinions(self) -> None:
        """F41: Major and Minor about one proven defect are one issue, as grave as the graver opinion."""
        minor = finding(category="defect", severity="minor", blocking=False, impact="consumers see no column names")
        major = finding(category="defect", severity="major", impact="consumers get no column names")
        for first, second in ((minor, major), (major, minor)):
            found = review.combine([self.entry(1, "PASS", first), self.entry(2, "CHANGES_REQUESTED", second)])
            (only,) = found["findings"]
            self.assertEqual((only["severity"], only["blocking"], only["impact"]),
                             ("major", True, "consumers get no column names"))
            self.assertEqual([(item["id"], item["severity"]) for item in only["opinions"]],
                             [("P1-R1", first["severity"]), ("P2-R1", second["severity"])])
            self.assertEqual(only["id"], "P1-R1" if first is major else "P2-R1")
            self.assertEqual([item["id"] for item in review.to_fix([only], with_minor=False)], [only["id"]])
        # A category that always blocks is kept, whoever named it.
        (only,) = review.combine([self.entry(1, "CHANGES_REQUESTED", finding(category="security", severity="minor", impact=major["impact"])),
                                  self.entry(2, "CHANGES_REQUESTED", major)])["findings"]
        self.assertEqual((only["severity"], only["category"]), ("major", "security"))

    def test_what_is_not_proven_to_be_one_defect_stays_two(self) -> None:
        base = finding(category="defect", expected="the limit of 10 rows is applied to every page", line=20)
        for other in (
            {"expected": "the limit of 100 rows is applied to every page"},
            {"expected": "the limit of 10 rows is not applied to every page"},
            {"expected": "the name of the user is escaped"},
            {"line": 24}, {"line": 0}, {"path": "other.py"},
            {"line": 21, "impact": "the second query has the same fault"},
        ):
            with self.subTest(other=other):
                self.assertEqual(len(review.combine([self.entry(1, "CHANGES_REQUESTED", base),
                                                     self.entry(2, "CHANGES_REQUESTED", {**base, **other})])["findings"]), 2)
        near = {**base, "line": 23, "expected": "The limit of 10 rows is applied to each page"}
        self.assertEqual(len(review.combine([self.entry(1, "CHANGES_REQUESTED", base),
                                             self.entry(2, "CHANGES_REQUESTED", near)])["findings"]), 1)
        # One reviewer that names two faults at one place means two.
        self.assertEqual(len(review.combine([self.entry(1, "CHANGES_REQUESTED", base, {**base, "id": "R2"}),
                                             self.entry(2)])["findings"]), 2)

    def test_two_faults_at_one_place_are_two(self) -> None:
        """Review round 1 of 0.5.0: common words made one finding of two, and one fix would have hidden the other."""
        for line, one, two, impacts in (
            (10, "Escape the user name before it is put in the SQL query", "Escape the user name before it is put in the "
             "HTML page", ("SQL injection", "stored XSS")),
            (10, "Escape the user name before it is put in the SQL query", "Escape the user name before it is put in the "
             "HTML page", ("injection", "injection")),
            (0, "The function parse_start must reject an empty value", "The function parse_end must reject an empty value",
             ("x", "x")),
            (10, "validate the start date before it is saved", "validate the end date before it is saved", ("x", "x")),
            (10, "the role is checked before the file is opened", "the role is checked after the file is opened", ("x", "x")),
            (10, "parseStart rejects an empty value", "an empty value is rejected", ("x", "x")),
            (10, "the reader is checked", "the reader is checked", ("everyone reads it", "the file stays open")),
            (0, "the value is checked and saved", "the value is checked", ("x", "x")),
        ):
            with self.subTest(one=one, two=two):
                first, second = (finding(category="security", line=line, expected=text, impact=impact)
                                 for text, impact in zip((one, two), impacts))
                self.assertEqual(len(review.combine([self.entry(1, "CHANGES_REQUESTED", first),
                                                     self.entry(2, "CHANGES_REQUESTED", second)])["findings"]), 2)
        same = finding(category="security", line=0)
        self.assertEqual(len(review.combine([self.entry(1, "CHANGES_REQUESTED", same),
                                             self.entry(2, "CHANGES_REQUESTED", same)])["findings"]), 1)

    def test_a_finding_carried_over_from_a_replaced_report_has_to_be_answered(self) -> None:
        report = {**passing(), "pass": 1}

        def checked(value: dict[str, Any]) -> dict[str, Any]:
            return validate(value, review_pass=1, carried=["E1-R1"])

        answer = {"id": "E1-R1", "holds": False, "evidence": "the caller checks it"}
        self.assertEqual(checked({**report, "carried": [answer]})["carried"], [answer])
        for given, part in (([], "E1-R1 of the Reviewer before you is not answered"),
                            ([{**answer, "holds": True}], "PASS although E1-R1"), ([answer, answer], "named twice"),
                            ([{**answer, "id": "R9"}], "'R9' is no finding"), ([{**answer, "evidence": ""}], "exactly id")):
            with self.subTest(part=part), self.assertRaises(ValidationError) as caught:
                checked({**report, "carried": given})
            self.assertIn(part, " ".join(caught.exception.problems))
        with self.assertRaises(ValidationError):
            checked(report)
        with self.assertRaises(ValidationError):  # nobody asked for it
            validate({**report, "carried": [answer]}, review_pass=1)

    def test_what_a_blocked_review_needs(self) -> None:
        """F08: what is missing has a form, so that a stop can name it; an earlier form stays valid."""
        report = {**passing(), "pass": 1, "verdict": "BLOCKED", "unverified": ["the schema"],
                  "needs": [{"kind": "access", "what": "the schema of the report service"}]}

        def checked(value: dict[str, Any]) -> dict[str, Any]:
            return validate(value, review_pass=1)

        self.assertEqual(checked(report)["needs"], report["needs"])
        self.assertEqual(review.report_of({**checked(report), "review_run": "x"})["needs"], report["needs"])
        self.assertNotIn("needs", checked({key: value for key, value in report.items() if key != "needs"}))
        for bad in ("x", [{"kind": "magic", "what": "x"}], [{"kind": "tool", "what": " "}], [{"kind": "tool"}]):
            with self.subTest(bad=bad), self.assertRaises(ValidationError) as caught:
                checked({**report, "needs": bad})
            self.assertIn("report.needs", caught.exception.problems[0])

    def test_what_is_fixed_and_what_is_left_open(self) -> None:
        found = [finding(id="R1"), finding(id="R2", severity="minor", blocking=False),
                 finding(id="R3", severity="suggestion", blocking=False),
                 finding(id="R4", severity="minor", category="criterion")]
        for with_minor, wanted in ((True, ["R1", "R2", "R4"]), (False, ["R1", "R4"])):
            self.assertEqual([item["id"] for item in review.to_fix(found, with_minor=with_minor)], wanted)
        self.assertEqual([item["id"] for item in review.left_open([self.entry(1, "PASS", *found)])], ["R2", "R3"])
        self.assertEqual([item["id"] for item in review.left_open([self.entry(1), self.entry(2, "PASS", *found)])],
                         ["P2-R2", "P2-R3"])
        self.assertEqual(review.left_open([]), [])

    def test_the_report_without_what_the_module_added(self) -> None:
        self.assertEqual(review.report_of(self.entry(2)), {**passing(), "pass": 2})
        self.assertEqual(review.report_of({**passing(), "review_run": "x", "at": "y", "model": None}), passing())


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
