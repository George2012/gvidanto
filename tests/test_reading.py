"""The reading of a supplied plan: shown whole, so that no line of the source is silent, and corrected by lines.

The checks here do not ask the module what it recognised. ``silent`` goes
over the source word by word and looks for each in the text of the question;
the generator of ``_plan_forms.py`` knows the phases by construction. The
properties also hold when the recognition is taken out or is wrong.
"""

from __future__ import annotations

import json
import random
import re
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Iterator
from unittest import mock

import _support  # noqa: F401
import _plan_forms as forms

from gvidanto import intake, plan as planning, reading


def silent(text: str, question: str) -> list[str]:
    """The lines of a source with a word that the question does not have. It knows no form and no exception."""
    words = set(re.findall(r"[^\W_]+", question.casefold()))
    lines = re.split("\r\n|[\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]", text)
    return [f"{number}: {line}" for number, line in enumerate(lines, start=1)
            if not words.issuperset(re.findall(r"[^\W_]+", line.casefold()))]


def shown(text: str, found: intake.Detection | None = None) -> reading.Reading | None:
    """The reading of a text with phases, as they are recognised or as ``found`` says; ``None`` where there are none."""
    found = found or intake.detect(text, from_plan_flag=True)
    if found.mode != "PLAN" and not found.ambiguous:
        return None
    return reading.read(text, file=True, found=found, proposed=found.mode != "PLAN")


class NothingSilentTest(unittest.TestCase):
    def corpus(self) -> list[str]:
        with open(Path(__file__).with_name("plan_corpus.json"), encoding="utf-8") as handle:
            return [entry["text"] for entry in json.load(handle)]

    def wrong(self, text: str, chance: random.Random) -> Iterator[intake.Detection]:
        """What a worse recogniser would say: no hint at all, a phase lost, a phase taken for text of the one before it."""
        found = intake.detect(text, from_plan_flag=True)
        if found.mode != "PLAN":
            return
        found = replace(found, ambiguous=[], alternative=[], alternative_unread=[], peers=[])
        yield found
        if len(found.stages) > 1:
            place = chance.randrange(1, len(found.stages))
            before, stage = found.stages[place - 1], found.stages[place]
            merged = replace(before, criteria=[*before.criteria, *stage.criteria], at=(*before.at, *stage.at),
                             lines=(*before.lines, *stage.lines))
            yield replace(found, stages=[*found.stages[:place - 1], merged, *found.stages[place + 1:]])
            yield replace(found, stages=[*found.stages[:place], *found.stages[place + 1:]])

    def nothing_silent(self, text: str, chance: random.Random) -> int:
        made = shown(text)
        if made is not None:
            said = made.show()
            self.assertEqual(silent(text, said), [])
            for number in made.marked:  # by its name, never only by a count
                self.assertRegex(said, rf"(?m)^  line {number}: ")
        with mock.patch.object(reading, "_marks", return_value=[]):
            for found in self.wrong(text, chance):
                without = shown(text, found)
                if without is not None:
                    self.assertEqual(silent(text, without.show()), [])
        return made is not None

    def test_every_line_of_the_corpus_and_of_random_plans_is_shown(self) -> None:
        chance, texts = random.Random(31), self.corpus()
        asked = 0
        for text in texts:
            with self.subTest(text=text):
                asked += self.nothing_silent(text, chance)
        self.assertGreater(asked, 500)
        lines = [line for text in texts for line in text.replace("\r", "").split("\n")]
        for _ in range(1000):
            body = [[chance.choice(lines) for _ in range(chance.randint(1, 20))] for _ in range(2)]
            text = "\n".join(["## Phase 1: Alpha", *body[0], "## Phase 2: Beta", *body[1]])
            with self.subTest(text=text):
                self.nothing_silent(text, chance)

    def test_a_name_that_a_criterion_holds_as_well_is_shown(self) -> None:
        text = "- Phase 1: Soil. Done when: a\n- Phase 2: Planting. Done when: the Harvest is in and counted\n\nHarvest\n\ncounted\n"
        made = shown(text)
        assert made is not None
        for number in (4, 6):
            self.assertRegex(made.show(), rf"(?m)^  (?:text, )?line {number}: ")

    def test_nothing_is_folded_and_a_long_list_shares_a_line(self) -> None:
        tasks = "".join(f"- task {number}\n" for number in range(40))
        for peer in ("- Harvest", "- **Harvest**", "- Harvest. Finished when it is in", "Harvest", "### Harvest", "> Harvest", "`Harvest`",
                     "- <Harvest>", "<!-- Harvest -->", "  - Harvest", "| Harvest | x |", "\u2028Harvest", "* Harvest"):
            for place in (0, 7, 20, 40):
                lines = tasks.split("\n")
                text = "\n".join(["## Phase 1: A", "", *lines[:place], peer, *lines[place:], "Done when: a", "", "## Phase 2: B", "", "Done when: b"])
                with self.subTest(peer=peer, place=place):
                    made = shown(text)
                    assert made is not None
                    said = made.show()
                    self.assertEqual(silent(text, said), [])
                    self.assertIn("Harvest", said)
                    self.assertLess(said.count("\n"), 45)

    def test_a_peer_at_every_place_of_a_plan_with_many_tasks_is_in_the_question(self) -> None:
        chance, tried = random.Random(33), 0
        peers = ("## Harvest\n\nFinished when it is in.", "**Harvest**", "**Harvest.** Finished when it is in.", "Harvest", "- Harvest",
                 "- Harvest. Done when: it is in", "3. Harvest", "  - Harvest", "> Harvest", "<h2>Harvest</h2>", "| Harvest | it is in |",
                 "After that comes the Harvest.", "- <Harvest>")
        for form, indent in (("## Phase {}: {}", ""), ("**Phase {}: {}**", ""), ("- Phase {}: {}", "  "), ("Phase {}: {}", "")) * 2:
            lines = ["# Plan", "", "We do it in steps.", ""]
            for number, name in enumerate(chance.sample(("Audit", "Theme", "Launch", "Import", "Export"), 3), start=1):
                lines += [form.format(number, name), ""]
                lines += [f"{indent}- {chance.choice(('dig', 'test', 'write'))} part {place}" for place in range(chance.randint(15, 20))]
                lines += ["", f"{indent}Done when: it works", ""]
            for place in range(len(lines) + 1):
                text = "\n".join([*lines[:place], "", peers[place % len(peers)], "", *lines[place:]])
                tried += 1
                with self.subTest(form=form, place=place):
                    made = shown(text)
                    assert made is not None
                    said = made.show()
                    self.assertIn("Harvest", said)
                    self.assertEqual(silent(text, said), [])
        self.assertGreater(tried, 450)

    def test_only_the_middle_of_a_very_long_line_is_left_out_and_counted(self) -> None:
        for middle, whole in (("word " * 700, False), ("word " * 350 + "Phase 3: Harvest " + "word " * 350, True),
                              ("word " * 350 + "Harvest, finished when it is in " + "word " * 350, True)):
            made = shown(f"## Phase 1: A\n\nIt begins {middle}and ends\n\nDone when: a\n\n## Phase 2: B\n\nDone when: b\n")
            assert made is not None
            said = made.show()
            self.assertEqual("characters are left out here" in said, not whole)
            self.assertEqual("Harvest" in middle, "Harvest" in said)
            self.assertTrue("It begins" in said and "and ends" in said)

    def test_a_name_that_says_when_is_marked_below_a_phase_that_has_its_criterion(self) -> None:
        body = "## Phase 1: Soil\n\nDone when: a\n\n## Phase 2: Planting\n\n- sow\n- water\n\nDone when: b\n\n"
        for peer in ("**Harvest**\n\nFinished when it is in.", "**Harvest.** Finished when it is in.", "Harvest. Finished when it is in.",
                     "Harvest\n\nDone when: it is in", "### Harvest\n\nFinished when it is in.", "## Harvest\n\nFinished when it is in.",
                     "Harvest: finished when it is in.", "- Harvest. Done when: it is in", "3. Harvest. Finished when it is in.",
                     "<h2>Harvest</h2>\n\nFinished when it is in."):
            with self.subTest(peer=peer):
                made = shown(body + peer + "\n")
                assert made is not None
                self.assertEqual((sorted(made.marked), made.offered()), ([12], [12]))
        tasks = "## Phase 1: API\n\n- Endpoint. Done when: it returns 200\n- Docs. Done when: they list it\n\n## Phase 2: B\n\nDone when: b\n"
        for text in (tasks, body + "We sow by hand. That is all.\n", body.replace("Done when: b", "We are done when the rows are full."),
                     "Phase 1: Draft\nWrite the draft, done when Ann has read it.\n\nPhase 2: Print\nDone when: b\n"):
            with self.subTest(text=text):
                made = shown(text)
                assert made is not None
                self.assertEqual(made.marked, {})

    def test_a_criterion_says_what_stands_above_it_and_what_may_hold_more(self) -> None:
        made = shown("## Phase 1: A\n\nDone when: a\n\n**Harvest**\n\n- cut\n\nDone when: c\n\n## Phase 2: B\n\nDone when: b; Phase 3: X. Done when: x\n")
        assert made is not None
        said = made.show()
        self.assertIn('criterion (line 9): Done when: "c"  <- stands below "**Harvest**", line 5', said)
        self.assertIn('"b; Phase 3: X. Done when: x" <- may hold more than one', said)
        self.assertEqual(sorted(made.marked), [5])
        self.assertTrue(made.doubtful())

    def test_a_list_below_a_paragraph_of_its_own_is_shown_and_not_marked(self) -> None:
        made = shown("Build a tracker.\n\n- Phase 1: Model. Done when: a\n- Phase 2: Screen. Done when: b\n\nRules:\n- No services\n- Tests\n")
        assert made is not None
        self.assertEqual(made.marked, {})
        for line in ("line 1: \"Build a tracker.\"", "line 7: \"- No services\"", "line 8: \"- Tests\""):
            self.assertIn(line, made.show())

    def test_an_ordinary_plan_has_a_short_question(self) -> None:
        sizes = sorted(made.show().count("\n") + 1 for text in self.corpus() if (made := shown(text)) is not None)
        self.assertLessEqual(sizes[len(sizes) // 2], 12)
        self.assertLessEqual(sizes[-1], 60)


class ReachableTest(unittest.TestCase):
    """By answers in the closed form every plan becomes the one its author wrote."""

    #: What stands in the phases beside a title and a known label of a criterion, for each phase.
    BODIES = {
        "nothing": "", "a sentence": "We work on it for a week.", "tasks": "- dig\n- rake", "another verb": "Finished when {c}.",
        "tasks and a criterion": "- dig\n\nDone when: {c}", "a criterion and tasks": "Done when: {c}\n- dig\n- rake",
        "a list": "Acceptance criteria:\n- {c}\n- and more", "a goal": "**Goal:** grow.\n\n**Done when:** {c}",
    }
    MARKS = {"##": "## {}", "bold": "**{}**", "plain": "{}", "-": "- {}", "1.": "{n}. {}", "en dash": "– {}", "a)": "{a}) {}", "italic": "*{}*"}
    TITLES = ("Soil", "Planting of all the vegetables in the north field, the south field and behind the barn", "Harvest", "Market")
    SAID = ("beds are dug", "seeds are in", "crop is counted", "stall is open")

    def written(self, mark: str, body: str, bare_ones: tuple[int, ...]) -> tuple[str, list[int]]:
        lines: list[str] = []
        places = []
        for number, (title, said) in enumerate(zip(self.TITLES, self.SAID)):
            name = title if number in bare_ones else f"Phase {number + 1}: {title}"
            places.append(len(lines) + 1)
            lines.append(self.MARKS[mark].format(name, n=number + 1, a="abcd"[number]))
            below = self.BODIES[body].format(c=said)
            nested = mark in ("-", "1.", "en dash", "a)")
            lines += [("   " + line if nested and line else line) for line in below.split("\n")] if below else []
            lines += [] if nested else [""]
        return "\n".join(lines) + "\n", places

    def test_by_the_marks_or_by_lines(self) -> None:
        tried = 0
        for mark in self.MARKS:
            for body in self.BODIES:
                for bare_ones in ((0,), (1,), (3,), (1, 2), (2, 3), (0, 3)):
                    with self.subTest(mark=mark, body=body, bare=bare_ones):
                        text, places = self.written(mark, body, bare_ones)
                        first = shown(text)
                        assert first is not None
                        tried += 1
                        self.assertEqual(silent(text, first.show()), [])
                        have = [part.line for part in first.parts]
                        first.correct([line for line in places if line not in have], [line for line in have if line not in places], text)
                        self.assertEqual([part.line for part in first.parts], places)
                        for part, title, said in zip(first.parts, self.TITLES, self.SAID):
                            self.assertTrue(planning._names_it(title.casefold(), part.title), part.title)
                            criteria = [item for item, _ in part.criteria]
                            self.assertEqual([item for item in criteria for other in self.SAID if other != said and other in item], [])
                            if "Done when: {c}" in self.BODIES[body] or body in ("a list", "a goal"):
                                self.assertEqual(criteria, [said, "and more"] if body == "a list" else [said])  # and no task among them
                            else:
                                self.assertEqual(criteria, [])
                        self.assertEqual(silent(text, first.show()), [])
                        self.assertEqual({entry["kind"] for entry in first.entries()} - {"besides"}, set())
        self.assertEqual(tried, 384)

    def test_the_marks_alone_are_enough_in_every_form_and_language(self) -> None:
        for language in forms.LANGUAGES:
            bad = []
            for case in forms.cases(language):
                text = forms.written(case)
                made = shown(text)
                if made is None:
                    bad.append((case, "not asked"))
                    continue
                made.correct(list(made.marked), [], text)
                if [(part.title, [item for item, _ in part.criteria]) for part in made.parts] != case.expected:
                    bad.append((case, made.show()))
            with self.subTest(language=language):
                self.assertEqual(bad[:3], [], len(bad))

    def test_an_answer_in_words(self) -> None:
        for text, phases, texts in (("phase: 7", [7], []), ("phase: 7, 12; text: 9", [7, 12], [9]), ("Text: 3 and 4", [], [3, 4]),
                                    ("phases: lines 7 12.\ntext: 9", [7, 12], [9]), ("phase: ٧", [7], [])):
            self.assertEqual(reading.parse(text), (phases, texts), text)
        for text in ("", "7", "phase", "phase: Harvest", "phase: 7 is one", "yes", "phase: 7; text: 7", "right", "phase: 7 or 8"):
            with self.subTest(text=text), self.assertRaises(reading.Correction):
                reading.parse(text)


if __name__ == "__main__":
    unittest.main()
