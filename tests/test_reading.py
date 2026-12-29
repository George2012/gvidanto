"""The reading of a supplied plan: exact by a closed grammar, or shown whole so that no line of the source is silent.

The checks here do not ask the module what it recognised. ``silent`` goes
over the source line by line and looks for each in the text of the question;
the generator of ``_plan_forms.py`` knows the phases by construction. The
properties also hold when the recognition is taken out or is wrong.
"""

from __future__ import annotations

import json
import random
import re
import unicodedata
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Iterator
from unittest import mock

import _support  # noqa: F401
import _plan_forms as forms

from gvidanto import intake, plan as planning, reading
from gvidanto.exactplan import exact
from gvidanto.stagewords import CRITERIA_WORDS


def bare(text: str) -> str:
    return "".join(sign for sign in unicodedata.normalize("NFC", text).casefold() if sign.isalnum())


LABELS = sorted({bare(word) for word in CRITERIA_WORDS} | {
    f"{word}criteria" for word in ("", "acceptance", "exit", "success", "completion", "entry")}, key=len, reverse=True)


def silent(text: str, shown: str, parts: list[reading.Part]) -> list[str]:
    """The lines of a source that the question neither shows as a title or a criterion nor names or counts by their line."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    named = set[int]()
    for line in shown.split("\n"):
        for pattern in (r"  (?:text, )?line (\d+): .*, up to line (\d+)$", r"  and \d+ more places, lines (\d+) to (\d+)$",
                        r"  (?:text, )?line ((\d+)): "):
            found = re.match(pattern, line)
            if found is not None:
                named.update(range(int(found[1]), int(found[2]) + 1))
    criteria = [bare(said) for part in parts for said, _ in part.criteria]

    def judged(said: str) -> bool:
        return any(not rest or any(rest in item for item in criteria)
                   for rest in (said, *(said[len(label):] for label in LABELS if said.startswith(label))))

    missing = []
    for number, line in enumerate(lines, start=1):
        words = bare(re.sub(r"<[^<>]*>", " ", line))
        if not words or number in named:
            continue
        if "|" in line and number < len(lines) and re.fullmatch(r"[\s:|+=-]*", lines[number]) and lines[number].strip():
            continue  # the head of a table
        cut = {words, re.sub(r"^x?\d{0,3}x?", "", words)}
        fits = any(map(judged, cut))
        for part in parts:
            if part.line == number:
                heads = {bare(part.label + part.title), bare(part.title), bare(part.label)} - {""}
                fits = fits or any(judged(re.sub(r"^\d{0,3}", "", said.replace(head, "", 1))) for said in cut for head in heads if head in said)
        known = {bare(name) for part in parts if part.line == number for name in (part.label + part.title, part.title, part.label)}
        cells = [bare(cell) for cell in line.strip().strip("|").split("|")]
        fits = fits or "|" in line and all(cell in ("", *known, *criteria) or cell.isdigit() for cell in cells)
        if not fits:
            missing.append(f"{number}: {line}")
    return missing


def shown(text: str, found: intake.Detection | None = None) -> reading.Reading | None:
    """The reading the owner is asked about; ``None`` for a goal and for an exact plan."""
    found = found or intake.detect(text, from_plan_flag=True)
    if found.mode != "PLAN" and not found.ambiguous:
        return None
    if found.mode == "PLAN" and not found.ambiguous and not found.peers and reading.is_exact(text, found.stages):
        return None
    return reading.read(text, file=True, found=found, proposed=found.mode != "PLAN")


class ExactTest(unittest.TestCase):
    EXACT = (
        "- Phase 1: Soil. Done when: a\n- Phase 2: Planting. Done when: b\n",
        "# Garden\n\n## Phase 1: Soil\n\nAcceptance criteria:\n\n- a\n\n## Phase 2: Planting\n\n### Acceptance criteria\n\n- [ ] b\n",
        "**Phase 1: Soil**\n**Done when:** a\n\n**Phase 2: Planting**\n\nDone when: b\n",
        "Phase 1: Soil (done when: a)\nPhase 2: Planting (done when: b)\n",
        "| # | Phase | Done when |\n|---|---|---|\n| 1 | Soil | a |\n| 2 | Planting | b |\n",
        "| Done when | Phase |\n|---|---|\n| a | Phase 1: Soil |\n| b | Phase 2: Planting |\n",
        "- المرحلة ١: Soil. تم عندما: a\n- المرحلة ٢: Planting. تم عندما: b\n",
    )

    def test_these_plans_are_exact(self) -> None:
        for text in self.EXACT:
            with self.subTest(text=text):
                self.assertEqual(exact(text), [("Soil", ["a"]), ("Planting", ["b"])])

    def test_one_other_line_anywhere_makes_a_plan_not_exact(self) -> None:
        lines = ("Harvest", "- Harvest", "- Harvest. Finished when c", "Harvest. Done when: c", "- dig the beds", "We work on it.", "## Harvest",
                 "**Harvest**", "> Harvest", "<!-- Harvest -->", "```", "* x", "| Harvest | | |", "| 9 | Harvest | c |", "  - Harvest",
                 "Finished when: c", "1. Harvest", "Harvest:", "\tHarvest", "# Harvest", "Phase 9: Harvest", "- Phase 9: Harvest")
        for text in self.EXACT:
            source = text.split("\n")[:-1]
            for line in lines:
                for place in range(len(source) + 1):
                    if place == 0 and line == "# Harvest" and not text.startswith("#"):
                        continue  # the title line
                    with self.subTest(text=text, line=line, place=place):
                        found = exact("\n".join([*source[:place], line, *source[place:]]))
                        if "Phase 9" in line or "Done when" in line:
                            self.assertIsNone(found)
                        if found is not None:  # an item below a label of criteria is one of them
                            self.assertIn(re.sub(r"^\s*- ", "", line), [item for _, criteria in found for item in criteria])

    def test_no_word_the_grammar_does_not_know_is_passed_over(self) -> None:
        for text in ("- Phase 1: Soil. Finished when a.\n- Phase 2: Planting. Finished when b.\n", "- Phase 1: Soil\n- Phase 3: Planting\n",
                     "- Phase 1: Soil - dig\n- Phase 2: Planting - sow\n", "- Phase 1: Soil. Done when: TBD\n- Phase 2: Planting. Done when: b\n",
                     "- Phase 1: Soil\n- Stage 2: Planting\n", "- Phase 1: Soil\n* Phase 2: Planting\n", "- Phase 1: Soil\n", "",
                     "| # | Phase | Owner | Done when |\n|---|---|---|---|\n| 1 | Soil | Ann | a |\n| 2 | Planting | Bob | b |\n",
                     "| # | Phase | Done when |\n|---|---|---|\n| 1 | Soil | a |\n| 2 | Planting | |\n"):
            self.assertIsNone(exact(text), text)

    def test_an_exact_plan_that_is_recognised_differently_is_not_taken(self) -> None:
        found = intake.detect(self.EXACT[0])
        self.assertTrue(reading.is_exact(self.EXACT[0], found.stages))
        self.assertFalse(reading.is_exact(self.EXACT[0], found.stages[:1]))
        self.assertFalse(reading.is_exact(self.EXACT[0], [found.stages[0], replace(found.stages[1], criteria=["c"])]))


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
            self.assertEqual(silent(text, said, made.parts), [])
            for number in made.marked:  # by its name, never only by a count
                self.assertRegex(said, rf"(?m)^  line {number}: ")
        with mock.patch.object(reading, "_marks", return_value=[]):
            for found in self.wrong(text, chance):
                without = shown(text, found)
                if without is not None:
                    self.assertEqual(silent(text, without.show(), without.parts), [])
                    self.assertEqual(without.marked, {})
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

    def test_a_plan_is_exact_only_when_nothing_else_is_in_it(self) -> None:
        exacts = 0
        for text in self.corpus():
            known = exact(text)
            if known is None:
                continue
            exacts += 1
            words = "".join(bare(title) + "".join(map(bare, criteria)) for title, criteria in known)
            left = [line for line in text.split("\n") if bare(line) and not any(
                bare(item) in bare(line) for title, criteria in known for item in (title, *criteria)) and not any(
                    label in bare(line) for label in LABELS)]
            self.assertLessEqual(len(left), 1, text)  # the title of the document
            self.assertTrue(words)
        self.assertGreater(exacts, 3)

    def test_a_name_that_a_criterion_holds_as_well_is_shown(self) -> None:
        text = "- Phase 1: Soil. Done when: a\n- Phase 2: Planting. Done when: the Harvest is in and counted\n\nHarvest\n\ncounted\n"
        made = shown(text)
        assert made is not None
        for number in (4, 6):
            self.assertRegex(made.show(), rf"(?m)^  (?:text, )?line {number}: ")

    def test_a_long_part_is_cut_with_its_count_and_never_a_marked_line(self) -> None:
        tasks = "".join(f"- task {number}\n" for number in range(300))
        peers = "".join(f"## Trial {number}\n\nDone when: t{number}\n\n" for number in range(40))
        made = shown(f"## Phase 1: A\n\n{tasks}\n{peers}## Phase 2: B\n\nDone when: b\n")
        assert made is not None
        said = made.show()
        self.assertIn("  and 288 more places, lines 15 to 302", said)
        for number in range(40):
            self.assertIn(f'"## Trial {number}"; its criterion "t{number}"', said)
        self.assertLess(said.count("\n"), 75)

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
                        self.assertEqual(silent(text, first.show(), first.parts), [])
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
                        self.assertEqual(silent(text, first.show(), first.parts), [])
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
