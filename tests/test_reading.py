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
from typing import Any, Iterator
from unittest import mock

import _support  # noqa: F401
import _plan_forms as forms

from gvidanto import intake, plan as planning, planflow, reading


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


def question(text: str, request: str = "Carry out the plan", *, file: bool = True) -> dict[str, Any]:
    """The question about a plan file and its request, or about a request alone, with what the state keeps of the reading."""
    found, source = planflow.read_plan(request, text) if file else planflow.read_plan(text, None)
    stored = planflow.with_reading(found, source, file=file)
    state = {"request": {"text": request if file else text}, "detection": stored, "questions": [], "planning": {"asked": []},
             "counters": {"survey_rounds": 0}, "mode": stored["mode"], "plan": None}
    planflow.ask_stages(state)
    asked, = state["questions"]
    return {**asked, "reading": stored["reading"]}


class RecommendedTest(unittest.TestCase):
    """What is recommended, and that nothing is as long as only the owner can know."""

    PLAN = ("# Garden", "", "## Phase 1: Soil", "", "Done when:", "- beds are dug", "", "## Phase 2: Planting", "", "Done when:",
            "- seeds are in", "", "## Risks", "", "Rain.", "")

    def test_right_only_when_nothing_else_stands_in_the_text(self) -> None:
        self.assertEqual(question("\n".join(self.PLAN))["recommended"], "right")
        peers = ("Harvest", "- Harvest", "**Harvest**", "## Harvest", "### Harvest", "# Harvest", "After that comes the harvest.", "`Harvest`",
                 "| Harvest | x |", "> Harvest", "<!-- Harvest -->", "    Harvest", "3. Harvest", "Harvest: cut the crop", "**Goal:** harvest.")
        for peer in peers:
            for place in range(2, len(self.PLAN) + 1):
                text = "\n".join([*self.PLAN[:place], "", peer, "", *self.PLAN[place:]])
                with self.subTest(peer=peer, place=place):
                    asked = question(text)
                    self.assertIn("harvest", asked["text"].casefold())
                    if asked["recommended"] != "right":
                        continue
                    if place > 12:  # below "Risks", which the owner reads as well
                        self.assertNotRegex(peer, r"^#")
                    else:  # one more criterion of a list of criteria, shown as one
                        self.assertRegex(asked["text"], r'(?m)^  criterion \(line \d+\): .*[Hh]arvest')

    def test_a_usual_section_that_may_name_work_is_a_doubt(self) -> None:
        plan = "## Phase 1: Soil\n\nDone when:\n- a\n\n## Phase 2: Planting\n\nDone when:\n- b\n\n"
        for section, left in (("Next steps\n\n- Harvest the crop and sell it", True), ("Next steps\n\nHarvest the crop.", True),
                              ("Risks\n\n- Harvest late", True), ("Notes\n\nWater is dear.", False)):
            with self.subTest(section):
                self.assertEqual(bool(reading.read(f"{plan}## {section}\n", file=True).others()), left)

    def test_the_labels_are_looked_up_once_for_a_plan_of_many_phases(self) -> None:
        text = "".join(f"## Phase {number}: Name\n\nDone when: c {number}\n\n" for number in range(1, 401))
        made = reading.read(text, file=True)
        with mock.patch.object(reading.Reading, "labels", autospec=True, side_effect=reading.Reading.labels) as looked:
            made.twice()
        self.assertEqual(looked.call_count, 1)

    def test_a_usual_section_that_says_when_is_a_doubt(self) -> None:
        two = "## Phase 1: Soil\n\nDone when: a\n\n## Phase 2: Planting\n\nDone when: b\n\n"
        for more in ("## Notes\n\nHarvest is finished when it is in.\n", "## Notes\n\nPhase 3: Harvest\n", "### Notes\n\nRain.\n",
                     "## Notes\n\n### Harvest\n\nCut.\n"):
            with self.subTest(more=more):
                self.assertNotEqual(question(two + more)["recommended"], "right")

    def test_a_second_label_marks_the_name_above_it(self) -> None:
        first, last = "## Phase 1: Soil\n\nAcceptance criteria:\n- a\n\n", "## Phase 2: Planting\n\nAcceptance criteria:\n- b\n"
        for name in ("Harvest", "Harvest:", "- Harvest", "4) Harvest", "**Harvest**", "### Harvest"):
            text = f"{first}{name}\n\nAcceptance criteria:\n- c\n\n{last}"
            with self.subTest(name=name):
                asked = question(text)
                self.assertEqual((asked["recommended"], asked["reading"]["split"]), ("split", [6]))
        asked = question(f"# Garden\n\nHarvest\n\nAcceptance criteria:\n- c\n\n{first}{last}")
        self.assertEqual((asked["recommended"], asked["reading"]["split"]), ("split", [3]))
        self.assertIsNone(question(f"{first}Exit criteria:\n- c\n\n{last}")["recommended"])

    def test_a_line_with_bold_in_it_is_never_cut_and_nothing_is_recommended_beside_a_cut_one(self) -> None:
        many = "We talk about soil and beds and tools here. " * 30
        for middle, cut in (("**Harvest** Cut the crop. ", False), ("The harvest is there. ", True)):
            asked = question(f"## Phase 1: Soil\n\nDone when: a\n\n{many}{middle}{many}\n\n## Phase 2: Planting\n\nDone when: b\n")
            self.assertEqual(("arvest" in asked["text"], "left out here" in asked["text"], asked["recommended"]), (not cut, cut, None))
        split = "- Phase 1: Soil. Done when: a\n- Harvest. Done when: c\n"
        for order, advice in (("Carry out the plan", "split"), (f"Carry out the plan. {many}{many}", None)):  # the request as well
            self.assertEqual(question(split, order)["recommended"], advice)

    def test_split_names_a_whole_series_or_is_not_offered(self) -> None:
        series = question("# Roadmap\n\n## Now\n- login\n\n## Next\n- payments\n\n## Later\n- mobile app\n")
        self.assertEqual((series["reading"]["split"], series["recommended"]), ([3, 6, 9], None))
        self.assertEqual(question("# Plan\n\n## Overview\n\nx\n\n## Soil\n\ny\n\n## Beds\n\nz\n\n## Risks\n\nw\n")["reading"]["split"], [7, 11])
        for text in ("- Dig\n- Notes\n- Sow\n", "## Dig\n\nx\n\n## Notes\n\ny\n\n## Sow\n\nz\n"):
            self.assertEqual(question(text)["reading"]["split"], [])

    def test_no_title_stands_there_twice(self) -> None:
        for head in ("## {n}. {t}", "## {p} Phase {n}: {t}", "## {t} phase", "## Phase {n} – {t}", "### {n}) {t}", "- [ ] Phase {n}: {t}"):
            text = "\n\n".join(head.format(n=n, t=title, p=picture) + f"\n\nDone when: c{n}" for n, title, picture in (
                (1, "Discovery", "🚀"), (2, "Design", "🎨"), (3, "Launch", "✅")))
            with self.subTest(head=head):
                asked = question(text)
                self.assertNotIn("other line", asked["text"])
                self.assertNotIn("  text, ", asked["text"])
                self.assertEqual(asked["recommended"], "right")

    def test_a_request_is_split_only_with_a_criterion(self) -> None:
        self.assertEqual(question("- P1: login fails\n- P2: typo in the footer\n", file=False)["recommended"], "text")
        self.assertIn(question("- P1: login. Done when: it works\n- P2: typo. Done when: it is gone\n", file=False)["recommended"], ("split", "right"))

    def test_of_a_plan_file_and_its_request_every_word_is_shown(self) -> None:
        chance = random.Random(34)
        names = ("Soil", "Planting", "Harvest", "Market day", "Récolte", "الحصاد", "收获")
        orders = ("Carry out the plan", "Carry out docs/plan.md:", "Do it, and after it:", "", "First read this. Then begin.")
        stages = ("Phase {n}: {t}", "- **Phase {n}** {t}", "{n}. {t}", "## Stage {n} - {t}", "| {n} | {t} |", "- {t}", "المرحلة {n}: {t}", "第{n}阶段：{t}",
                  "- [ ] [P{n}: {t}](https://example.com/{n})", "> Milestone {n}: {t}", "{t}")
        ends = ("", ". Done when: it is in", "\n\nAcceptance criteria:\n- it is counted", " — finished when dry", "\n\nWork.")
        numbered = 0
        for _ in range(1500):
            file, more = ("\n".join(chance.choice(stages).format(n=n, t=chance.choice(names)) + chance.choice(ends)
                                    for n in range(1, chance.randint(1, 5))) for _ in range(2))
            request = f"{chance.choice(orders)}\n\n{more}".strip() or "Go"
            with self.subTest(file=file, request=request):
                asked = question(file or "x", request)
                head, _, tail = asked["text"].partition("Phases that stand only in the request are not part of the plan")
                if not tail:
                    self.assertFalse(any(map(reading.numbered, request.split("\n"))))
                    tail = asked["text"]
                else:
                    numbered += 1
                    self.assertNotEqual(asked["recommended"], "right")
                self.assertEqual(silent(request, head), [])
                self.assertEqual(silent(file, tail), [])
                self.assertEqual(asked["reading"]["source"], file or "x")
        self.assertGreater(numbered, 1000)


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
        self.assertLessEqual(sizes[len(sizes) // 2], 13)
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
