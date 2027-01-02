"""When a decided defect may be asked about again (F42): the defect, the code and the evidence decide, not the words."""

from __future__ import annotations

import unittest
from typing import Any

import _support  # noqa: F401 - puts the repository on the path

from gvidanto import defects, review

CODE = b"\n".join(b"line %d" % number for number in range(1, 41)) + b"\n"


def finding(**changes: Any) -> dict[str, Any]:
    return {"id": "R1", "severity": "major", "category": "defect", "blocking": True, "path": "src/app.py", "line": 20,
            "impact": "wrong", "reproduce": "call it", "expected": "it returns the total", **changes}


def decision(item: dict[str, Any], outcome: str = "rejected", **changes: Any) -> dict[str, Any]:
    return {"n": 1, "agent": "expert-1", "finding": item["id"], "fingerprint": review.finding_fingerprint(item),
            "outcome": outcome, "path": item["path"], "line": item["line"], "code": defects.code_of(CODE, item["line"]),
            "also": [], "expected": item["expected"], "impact": item["impact"], "evidence_keys": [defects.evidence_key("the old note")], **changes}


class DecisionTest(unittest.TestCase):
    def on(self, item: dict[str, Any], code: bytes | None = CODE, results: Any = None) -> int:
        given = [decision(finding())] if results is None else results
        return len(defects.decisions_on(item, defects.code_of(code, item["line"]), given))

    def test_the_same_defect_in_the_same_code_is_found_whatever_its_words(self) -> None:
        self.assertEqual(self.on(finding()), 1)
        self.assertEqual(self.on(finding(id="R9", line=22, expected="other words")), 1)
        self.assertEqual(self.on(finding(path="SRC\\app.py", expected="other words")), 1)

    def test_another_defect_is_another_question(self) -> None:
        self.assertEqual(self.on(finding(line=30, expected="other words")), 0)
        self.assertEqual(self.on(finding(path="src/other.py", expected="other words")), 0)
        # Beside it, or about the file as a whole, but another fault: the place alone decides nothing.
        self.assertEqual(self.on(finding(line=21, expected="the name is escaped", impact="an injection")), 0)
        self.assertEqual(self.on(finding(line=0, expected="the name is escaped")), 0)
        self.assertEqual(self.on(finding(line=0)), 1)  # the same words: its own identity

    def test_only_a_change_of_the_affected_code_opens_it_again(self) -> None:
        lines = CODE.splitlines(keepends=True)
        far = b"".join([b"new\n", *lines[:35], b"changed\n", *lines[36:]])
        # The code around the finding is the same, wherever it stands now.
        self.assertEqual(self.on(finding(line=21), far), 1)
        near = b"".join([*lines[:20], b"changed\n", *lines[21:]])
        self.assertEqual(self.on(finding(), near), 0)
        self.assertEqual(self.on(finding(), None), 0)

    def test_both_identities_of_a_merged_finding_are_known(self) -> None:
        other = finding(id="P2-R1", expected="the total is returned", line=20)
        both = finding(opinions=[{"id": "P1-R1", "expected": "it returns the total"}, other])
        marks = defects.fingerprints(both)
        self.assertEqual(len(marks), 2)
        # A review that names it with the words of the second opinion and another line means the same defect.
        moved = finding(expected="the total is returned", line=33)
        code = {"file": defects.code_of(CODE, 0)["file"], "near": None}
        known = decision(both, also=marks[1:], code=code)
        self.assertEqual(len(defects.decisions_on(moved, code, [known])), 1)

    def test_new_evidence_is_named_new_and_bounded_by_the_experts(self) -> None:
        earlier = [decision(finding())]
        self.assertFalse(defects.may_reopen(earlier, None, 2))
        self.assertFalse(defects.may_reopen(earlier, "the old note", 2))
        self.assertTrue(defects.may_reopen(earlier, "the caller passes None", 2))
        self.assertFalse(defects.may_reopen(earlier, "the caller passes None", 1))
        two = [*earlier, decision(finding(), agent="expert-2")]
        self.assertFalse(defects.may_reopen(two, "the caller passes None", 2))

    def test_what_is_grave(self) -> None:
        self.assertTrue(defects.grave(finding(severity="critical")))
        for name in defects.GRAVE_CATEGORIES:
            self.assertTrue(defects.grave(finding(severity="minor", category=name)))
        self.assertFalse(defects.grave(finding()))
        self.assertFalse(defects.grave(finding(category="criterion")))

    def test_a_finding_said_again_word_for_word(self) -> None:
        item = finding()
        contested = [{"fingerprint": review.finding_fingerprint(item), "claim": defects.evidence_key("call it\nwrong")}]
        self.assertTrue(defects.kept_without_evidence(dict(item, id="R7"), contested))
        self.assertFalse(defects.kept_without_evidence(dict(item, reproduce="call it with None"), contested))
        self.assertFalse(defects.kept_without_evidence(item, [{"fingerprint": contested[0]["fingerprint"]}]))


if __name__ == "__main__":
    unittest.main()
