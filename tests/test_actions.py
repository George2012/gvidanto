"""The closed action schema (P0-AC5)."""

from __future__ import annotations

import re
import unittest

import _support  # noqa: F401  (puts the repository root on sys.path)
from _support import ROOT

from gvidanto import actions
from gvidanto.errors import ValidationError


def _valid() -> dict:
    return {
        "action": "REVIEW",
        "reason": "The pull request is ready.",
        "phase_id": "P1",
        "expected_revision": 7,
        "inputs": {"pr": 12},
    }


class ActionRegistryTest(unittest.TestCase):
    def test_every_action_has_exactly_one_known_actor(self) -> None:
        for name, spec in actions.ACTIONS.items():
            with self.subTest(action=name):
                self.assertIn(spec.actor, actions.ACTORS)
                self.assertTrue(spec.summary.strip())

    def test_only_agent_actions_name_a_role(self) -> None:
        for name, spec in actions.ACTIONS.items():
            with self.subTest(action=name):
                if spec.actor == actions.ACTOR_AGENT:
                    self.assertIn(spec.role, actions.ROLES)
                else:
                    self.assertIsNone(spec.role)

    def test_names_are_unique_and_upper_case(self) -> None:
        names = [item["action"] for item in actions.describe()]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertRegex(name, r"^[A-Z_]+$")

    def test_code_matches_the_specification_table(self) -> None:
        """docs/SPEC.md section 5 and the code must list the same actions."""
        text = (ROOT / "docs" / "SPEC.md").read_text(encoding="utf-8")
        section = text.split("## 5. Control module contract", 1)[1].split("\n## ", 1)[0]
        documented: dict[str, str] = {}
        for match in re.finditer(r"^\| `([A-Z_]+)` \| ([^|]+) \|", section, flags=re.MULTILINE):
            documented[match.group(1)] = match.group(2).strip()
        self.assertEqual(set(documented), set(actions.ACTIONS))
        for name, actor_text in documented.items():
            spec = actions.ACTIONS[name]
            with self.subTest(action=name):
                if spec.actor == actions.ACTOR_AGENT:
                    self.assertEqual(actor_text, f"agent: {spec.role}")
                elif spec.actor == actions.ACTOR_NONE:
                    self.assertEqual(actor_text, "-")
                else:
                    self.assertEqual(actor_text, spec.actor)


class ActionValidationTest(unittest.TestCase):
    def test_valid_action_is_returned(self) -> None:
        obj = _valid()
        self.assertIs(actions.validate_action(obj), obj)
        self.assertEqual(actions.actor_of(obj), actions.ACTOR_AGENT)
        self.assertEqual(actions.role_of(obj), actions.ROLE_REVIEWER)

    def test_make_action_builds_all_fields(self) -> None:
        obj = actions.make_action("ASK_OWNER", "Two questions are open.", phase_id=None, expected_revision=0)
        self.assertEqual(tuple(obj), actions.ACTION_FIELDS)
        self.assertEqual(obj["inputs"], {})
        self.assertIsNone(obj["phase_id"])
        self.assertEqual(actions.actor_of(obj), actions.ACTOR_OWNER)
        self.assertIsNone(actions.role_of(obj))

    def test_rejects_non_objects(self) -> None:
        for value in (None, [], "MERGE", 3):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                actions.validate_action(value)

    def test_rejects_missing_fields(self) -> None:
        for name in actions.ACTION_FIELDS:
            obj = _valid()
            del obj[name]
            with self.subTest(missing=name), self.assertRaises(ValidationError):
                actions.validate_action(obj)

    def test_rejects_extra_fields(self) -> None:
        """An override cannot be smuggled in as an additional field."""
        for extra in ("force", "override", "skip_checks", "approved"):
            obj = _valid()
            obj[extra] = True
            with self.subTest(extra=extra), self.assertRaises(ValidationError) as caught:
                actions.validate_action(obj)
            self.assertIn(extra, caught.exception.message)

    def test_rejects_unknown_action(self) -> None:
        for name in ("FORCE_MERGE", "merge", "", "APPROVE"):
            obj = _valid()
            obj["action"] = name
            with self.subTest(action=name), self.assertRaises(ValidationError):
                actions.validate_action(obj)

    def test_rejects_wrong_types(self) -> None:
        cases = {
            "action": [1, None, ["MERGE"]],
            "reason": ["", "   ", None, 5],
            "phase_id": ["", "  ", 3, ["P1"]],
            "expected_revision": [-1, 1.5, "7", None, True],
            "inputs": [None, [], "x", 1],
        }
        for name, values in cases.items():
            for value in values:
                obj = _valid()
                obj[name] = value
                with self.subTest(field=name, value=value), self.assertRaises(ValidationError):
                    actions.validate_action(obj)

    def test_rejects_non_string_input_keys(self) -> None:
        obj = _valid()
        obj["inputs"] = {1: "x"}
        with self.assertRaises(ValidationError):
            actions.validate_action(obj)

    def test_spec_for_unknown_action(self) -> None:
        with self.assertRaises(ValidationError):
            actions.spec_for("NOPE")


if __name__ == "__main__":
    unittest.main()
