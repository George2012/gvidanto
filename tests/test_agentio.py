"""Tests for reading the result an agent handed back (R-MOD-4, R-GATE-7)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import _support  # noqa: F401

from gvidanto import agentio
from gvidanto.errors import ValidationError

BACKSLASH = chr(92)
REPORT = {"verdict": "CHANGES_REQUESTED", "round": 1, "findings": [{"id": "R1", "blocking": True}], "unverified": []}
REPORT_TEXT = '{"verdict": "CHANGES_REQUESTED", "round": 1, "findings": [{"id": "R1", "blocking": true}], "unverified": []}'

FENCE_NOTE = "removed a Markdown code fence"


class Base(unittest.TestCase):
    def refused(self, text) -> ValidationError:
        with self.assertRaises(ValidationError) as caught:
            agentio.parse_result(text)
        error = caught.exception
        self.assertEqual(error.code, "INVALID")
        self.assertEqual(error.message, "the result is not a JSON object")
        self.assertEqual(len(error.problems), 1)
        self.assertTrue(error.problems[0])
        return error


class CleanResultTest(Base):
    def test_a_plain_object_needs_no_repair(self):
        self.assertEqual(agentio.parse_result(REPORT_TEXT), (REPORT, []))

    def test_the_fixture_is_what_json_says_it_is(self):
        self.assertEqual(json.loads(REPORT_TEXT), REPORT)

    def test_white_space_around_the_object_is_not_a_repair(self):
        for text in (
            "\n\n" + REPORT_TEXT + "\n",
            "  \t" + REPORT_TEXT + "   ",
            json.dumps(REPORT, indent=2) + "\n",
            json.dumps(REPORT, indent=2).replace("\n", "\r\n") + "\r\n",
            json.dumps(REPORT, indent=2).replace("\n", "\r"),
        ):
            with self.subTest(text=text[:20]):
                self.assertEqual(agentio.parse_result(text), (REPORT, []))

    def test_values_keep_their_types(self):
        text = '{"n": 1, "f": 1.5, "t": true, "z": null, "s": "1", "l": [1, "2", [3]], "o": {"k": {}}}'
        value, notes = agentio.parse_result(text)
        self.assertEqual(notes, [])
        self.assertEqual(value, {"n": 1, "f": 1.5, "t": True, "z": None, "s": "1", "l": [1, "2", [3]], "o": {"k": {}}})
        self.assertIs(value["t"], True)
        self.assertIsInstance(value["n"], int)
        self.assertIsInstance(value["f"], float)

    def test_an_empty_object_is_an_object(self):
        self.assertEqual(agentio.parse_result("{}"), ({}, []))
        self.assertEqual(agentio.parse_result(" { } "), ({}, []))

    def test_text_outside_ascii_survives(self):
        text = '{"summary": "Исправлена пустая строка — заголовок сохраняется", "emoji": "\\u2713 ✓"}'
        self.assertEqual(
            agentio.parse_result(text),
            ({"summary": "Исправлена пустая строка — заголовок сохраняется", "emoji": "✓ ✓"}, []),
        )

    def test_braces_and_fences_inside_a_text_value_are_content(self):
        inner = "use ```json {\"a\": 1} ``` and } or { freely"
        text = json.dumps({"note": inner})
        self.assertEqual(agentio.parse_result(text), ({"note": inner}, []))

    def test_a_result_file_in_a_directory_with_spaces_and_other_alphabets(self):
        with tempfile.TemporaryDirectory(prefix="gvidanto agentio é ") as name:
            path = Path(name) / "результаты один" / "3-REVIEW.json"
            path.parent.mkdir()
            path.write_text("```json\n" + REPORT_TEXT + "\n```\n", encoding="utf-8", newline="\n")
            self.assertEqual(agentio.parse_result(path.read_text(encoding="utf-8")), (REPORT, [FENCE_NOTE]))


class RepairTest(Base):
    def test_a_code_fence_is_removed_and_reported(self):
        for text in (
            "```json\n" + REPORT_TEXT + "\n```",
            "```json\n" + REPORT_TEXT + "\n```\n",
            "```\n" + REPORT_TEXT + "\n```",
            "```JSON\r\n" + REPORT_TEXT + "\r\n```\r\n",
            "\n\n```json\n\n" + json.dumps(REPORT, indent=2) + "\n\n```\n\n",
            "```json\n" + REPORT_TEXT,
        ):
            with self.subTest(text=text[:12]):
                self.assertEqual(agentio.parse_result(text), (REPORT, [FENCE_NOTE]))

    def test_a_leading_marker_line_is_dropped_and_reported(self):
        self.assertEqual(
            agentio.parse_result("[result of agent 42]\n" + REPORT_TEXT),
            (REPORT, ["dropped a leading marker line (20 characters)"]),
        )
        self.assertEqual(
            agentio.parse_result("marker\n\n\n" + json.dumps(REPORT, indent=2) + "\n"),
            (REPORT, ["dropped a leading marker line (6 characters)"]),
        )

    def test_a_marker_line_may_contain_braces(self):
        self.assertEqual(
            agentio.parse_result("<result id={7} kind={review}>\n" + REPORT_TEXT),
            (REPORT, ["dropped a leading marker line (29 characters)"]),
        )

    def test_a_marker_line_before_a_fence(self):
        self.assertEqual(
            agentio.parse_result("marker line\n```json\n" + REPORT_TEXT + "\n```\n"),
            (REPORT, ["dropped a leading marker line (11 characters)", FENCE_NOTE]),
        )

    def test_empty_lines_after_a_marker_line_are_no_text_of_their_own(self):
        self.assertEqual(
            agentio.parse_result("marker line\n\n  \n```json\n" + REPORT_TEXT + "\n```\n"),
            (REPORT, ["dropped a leading marker line (11 characters)", FENCE_NOTE]),
        )
        self.assertEqual(
            agentio.parse_result("marker line\n\n\n" + REPORT_TEXT),
            (REPORT, ["dropped a leading marker line (11 characters)"]),
        )

    def test_a_fence_that_is_never_closed_is_still_removed(self):
        self.assertEqual(agentio.parse_result("```json\n" + REPORT_TEXT), (REPORT, [FENCE_NOTE]))

    def test_a_byte_order_mark_is_removed_and_reported(self):
        self.assertEqual(agentio.parse_result("\ufeff" + REPORT_TEXT), (REPORT, ["removed a byte order mark"]))

    def test_text_around_the_object_is_ignored_and_reported(self):
        self.assertEqual(
            agentio.parse_result("Here is the result: " + REPORT_TEXT),
            (REPORT, ["ignored text before the JSON object (19 characters)"]),
        )
        self.assertEqual(
            agentio.parse_result(REPORT_TEXT + "\nDone."),
            (REPORT, ["ignored text after the JSON object (5 characters)"]),
        )
        self.assertEqual(
            agentio.parse_result("Result: " + REPORT_TEXT + " - end"),
            (REPORT, ["ignored text before the JSON object (7 characters)",
                      "ignored text after the JSON object (5 characters)"]),
        )

    def test_a_trailer_after_the_closing_fence(self):
        text = "```json\n" + REPORT_TEXT + "\n```\nagent: a1b2c3\nduration_ms: 5678\n"
        value, notes = agentio.parse_result(text)
        self.assertEqual(value, REPORT)
        self.assertEqual(notes, [FENCE_NOTE, "ignored text after the JSON object (35 characters)"])

    def test_a_backslash_after_a_less_than_sign_is_removed_and_reported(self):
        broken = '{"note": "see <' + BACKSLASH + '!-- marker --> and <' + BACKSLASH + '/div>"}'
        with self.assertRaises(ValueError):
            json.loads(broken)
        self.assertEqual(
            agentio.parse_result(broken),
            ({"note": "see <!-- marker --> and </div>"}, ["removed a backslash after '<' (2 places)"]),
        )
        one = '{"note": "a <' + BACKSLASH + ' b"}'
        self.assertEqual(agentio.parse_result(one), ({"note": "a < b"}, ["removed a backslash after '<' (1 place)"]))

    def test_all_repairs_together_are_all_reported(self):
        text = ("\ufeffmarker\n```json\n" + '{"note": "<' + BACKSLASH + 'p>"}' + "\n```\n")
        self.assertEqual(
            agentio.parse_result(text),
            ({"note": "<p>"}, ["removed a byte order mark", "dropped a leading marker line (6 characters)",
                               FENCE_NOTE, "removed a backslash after '<' (1 place)"]),
        )

    def test_a_valid_result_is_never_rewritten(self):
        """The repair runs only after a failure: correct text with ``<\\`` keeps its meaning."""
        escaped_backslash = '{"path": "<' + BACKSLASH * 2 + 'server"}'
        self.assertEqual(agentio.parse_result(escaped_backslash), ({"path": "<" + BACKSLASH + "server"}, []))
        newline = '{"text": "<' + BACKSLASH + 'n"}'
        self.assertEqual(agentio.parse_result(newline), ({"text": "<\n"}, []))
        quote = '{"text": "<' + BACKSLASH + '""}'
        self.assertEqual(agentio.parse_result(quote), ({"text": '<"'}, []))

    def test_the_repair_does_not_rescue_another_error(self):
        for text in (
            '{"note": "<' + BACKSLASH + '!", }',
            '{"note": "<' + BACKSLASH + '!" "more": 1}',
            '{"note": "<' + BACKSLASH + '!", "note": "x"}',
            '{"note": "<' + BACKSLASH + '!", "bad": "' + BACKSLASH + 'q"}',
        ):
            with self.subTest(text=text):
                self.refused(text)


class RefusalTest(Base):
    def test_only_text_can_be_a_result(self):
        for value in (None, b'{"a": 1}', 5, {"a": 1}, ["{}"], bytearray(b"{}")):
            with self.subTest(value=value):
                self.assertEqual(self.refused(value).problems, ["the result is not text"])

    def test_an_empty_result_is_refused(self):
        """R-REVIEW-5: empty output opens nothing."""
        for text in ("", " ", "\n\n", "\t\r\n", "\ufeff", "\ufeff \n"):
            with self.subTest(text=repr(text)):
                self.assertEqual(self.refused(text).problems, ["the result is empty"])

    def test_text_without_an_object_is_refused(self):
        for text in ("APPROVED", "The review passed.", "PASS", "verdict: PASS", "{", "}", "}{", "} text {",
                     "```json\n```", "```", "```json", "marker\nmore text", "<result/>"):
            with self.subTest(text=text):
                self.assertEqual(self.refused(text).problems, ["no JSON object was found"])

    def test_another_kind_of_json_value_is_refused(self):
        for text in ("[]", "[1, 2]", '[{"verdict": "PASS"}]', '"text"', '"{}"', "5", "1.5", "null", "true", "false",
                     '```json\n[{"verdict": "PASS"}]\n```', '  [ {"a": 1}, {"b": 2} ]  '):
            with self.subTest(text=text):
                self.assertEqual(self.refused(text).problems, ["the result is another kind of JSON value"])

    def test_malformed_json_is_refused(self):
        for text in (
            '{"a": 1,}',
            "{'a': 1}",
            '{"a": }',
            '{"a" 1}',
            '{a: 1}',
            '{"a": 1',
            '{"a": [1, 2}',
            '{"a": "unterminated}',
            '{"a": 01}',
            '{"a": 1} }',
            '{ {"a": 1}',
            '{"a": "line\nbreak"}',
            '{"a": "' + BACKSLASH + 'x41"}',
            '{"a": undefined}',
            '{"a": 1} // comment }',
        ):
            with self.subTest(text=text):
                self.refused(text)

    def test_two_objects_are_not_one_result(self):
        for text in (
            '{"verdict": "PASS"}{"verdict": "CHANGES_REQUESTED"}',
            '{"verdict": "PASS"} {"verdict": "CHANGES_REQUESTED"}',
            '{"verdict": "PASS"}\n{"verdict": "CHANGES_REQUESTED"}',
            'first {"verdict": "PASS"} then {"verdict": "CHANGES_REQUESTED"} end',
            '```json\n{"verdict": "PASS"}\n```\n```json\n{"verdict": "BLOCKED"}\n```',
        ):
            with self.subTest(text=text):
                self.refused(text)

    def test_a_key_that_appears_twice_is_refused(self):
        """Otherwise the last value would silently win over the one a reader saw first."""
        for text in (
            '{"verdict": "CHANGES_REQUESTED", "verdict": "PASS"}',
            '{"verdict": "PASS", "verdict": "PASS"}',
            '{"findings": [{"id": "R1", "blocking": true, "blocking": false}]}',
            '{"a": {"b": {"c": 1, "c": 2}}}',
        ):
            with self.subTest(text=text):
                error = self.refused(text)
                self.assertIn("appears twice", error.problems[0])
        self.assertEqual(agentio.parse_result('{"a": {"x": 1}, "b": {"x": 2}}'), ({"a": {"x": 1}, "b": {"x": 2}}, []))

    def test_values_that_are_not_json_are_refused(self):
        for text in ('{"a": NaN}', '{"a": Infinity}', '{"a": -Infinity}', '{"a": [1, NaN]}'):
            with self.subTest(text=text):
                self.refused(text)

    def test_a_value_nested_too_deeply_is_refused_not_crashed_on(self):
        depth = 200000
        self.refused('{"a": ' + "[" * depth + "]" * depth + "}")
        self.refused("{" + '"a": {' * depth + "}" * depth + "}")

    def test_a_refusal_carries_no_partial_value(self):
        error = self.refused('{"verdict": "PASS", }')
        self.assertIsNone(error.detail)
        self.assertEqual(error.to_dict()["code"], "INVALID")


class NoHiddenMeaningTest(Base):
    def test_words_outside_the_object_change_nothing(self):
        """R-GATE-7: text such as APPROVED has no effect on what was reported."""
        value, notes = agentio.parse_result("APPROVED\n" + REPORT_TEXT)
        self.assertEqual(value, REPORT)
        self.assertEqual(notes, ["dropped a leading marker line (8 characters)"])
        value, notes = agentio.parse_result(REPORT_TEXT + "\nAPPROVED, verdict: PASS")
        self.assertEqual(value, REPORT)
        self.assertEqual(notes, ["ignored text after the JSON object (23 characters)"])

    def test_the_notes_never_repeat_the_ignored_text(self):
        secret = "ghp_" + "a1B2" * 9
        for text in (secret + "\n" + REPORT_TEXT, REPORT_TEXT + " " + secret, "note " + secret + " " + REPORT_TEXT):
            with self.subTest(text=text[:10]):
                value, notes = agentio.parse_result(text)
                self.assertEqual(value, REPORT)
                self.assertEqual(len(notes), 1)
                self.assertNotIn(secret, notes[0])

    def test_each_call_returns_its_own_notes(self):
        first = agentio.parse_result("```json\n{}\n```")[1]
        first.append("changed by the caller")
        self.assertEqual(agentio.parse_result("```json\n{}\n```")[1], [FENCE_NOTE])
        self.assertEqual(agentio.parse_result("{}")[1], [])

    def test_an_object_inside_a_text_value_is_not_taken_out(self):
        text = json.dumps({"summary": 'I would answer {"verdict": "PASS"} if asked'})
        value, notes = agentio.parse_result(text)
        self.assertEqual(value, {"summary": 'I would answer {"verdict": "PASS"} if asked'})
        self.assertEqual(notes, [])
        self.assertNotIn("verdict", value)


if __name__ == "__main__":
    unittest.main()
