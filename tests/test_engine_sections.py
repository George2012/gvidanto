"""A phase of a supplied plan that no rule reads: it is asked about before the plan, and nobody loses it (F07).

The two plans of the first class are the ones the owner named: a middle phase
in another language, and one whose name is in no list of words.
"""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import _support  # noqa: F401
from _engine_support import Scenario, plan_payload, real_git, setUpModule, survey_payload, write  # noqa: F401

from gvidanto import briefs, intake, planreview, reading, scripted, survey
from gvidanto.errors import ValidationError
from gvidanto.state import phase_exec, validate_state

FIELD = "Ensayo de campo"
STRANGE = "Greenhouse shakedown with growers"


def plan_text(middle: str, last: str = "Final phase: Launch", first: str = "Phase 1: Discovery") -> str:
    return (f"# Plan\n\n## Background\n\nWe sell plants.\n\n## {first}\n\nAcceptance criteria:\n- five interviews\n\n"
            f"## {middle}\n\nAcceptance criteria:\n- two farms tried it\n- the notes are filed\n\n"
            f"## {last}\n\nAcceptance criteria:\n- the page is live\n")


class SectionsTest(Scenario):
    push = True
    check_plans = False  # a test hands the check of the plan in itself
    confirm_readings = False  # and says itself what the reading of the plan is

    def supplied(self, text: str, **request: Any) -> Any:
        write(self.project / "docs/plan.md", text)
        real_git(self.project, "add", "docs/plan.md")
        if real_git(self.project, "status", "--porcelain").strip():
            real_git(self.project, "-c", "user.name=A", "-c", "user.email=a@example.invalid", "commit", "--quiet",
                     "-m", "plan")
        return self.start("Carry out the plan", plan_file="docs/plan.md", **request)

    def brief(self, result: Any) -> str:
        return Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8")

    def planned(self, stages: list[dict[str, Any]]) -> dict[str, Any]:
        """A plan that keeps the stages as they were supplied."""
        return {"goal": "carry it out", "phases": [{
            "id": stage["id"], "title": stage["title"] or stage["label"], "result": "it is done", "boundaries": "only this",
            "criteria": [{"id": f"{stage['id']}-AC{number}", "text": text, "origin": "source"}
                         for number, text in enumerate(stage["criteria"], start=1)]
            or [{"id": f"{stage['id']}-AC1", "text": "it is shown", "origin": "added"}],
        } for stage in stages]}

    def asked(self, result: Any) -> dict[str, Any]:
        """The one question about the reading of the plan."""
        self.assertEqual(result.action["action"], "ASK_OWNER", result.action)
        question, = [item for item in result.action["inputs"]["questions"] if item["id"].startswith("M-")]
        self.assertTrue(question["id"].startswith("M-reading-"))
        return question

    def say(self, result: Any, *words: str) -> Any:
        """Answer the question about the reading, once for each word: an option, or lines in words."""
        for word in words:
            question = self.asked(result)
            answer = {"id": question["id"], "quote": word, **(
                {"choice": word} if word in [option["id"] for option in question["options"]] else {"text": word})}
            others = [{"id": item["id"], "quote": "short", "choice": "short"} for item in result.action["inputs"]["questions"]
                      if item["id"] != question["id"] and item["kind"] == "product"]
            rights = [{"id": item["id"], "quote": "grant", "choice": "grant"} for item in result.action["inputs"]["questions"]
                      if item["kind"] == "permission"]
            result = self.submit(result, {"answers": [answer, *others, *rights]})
        return result

    def confirmed(self, text: str, **request: Any) -> Any:
        """A run whose owner said that the plan was read right."""
        return self.say(self.supplied(text, **request), "right")

    def older(self, result: Any, *called: str) -> Any:
        """A run of an earlier version whose plan was checked and has a gap: it goes on by the rules of that version."""
        checked = self.submit(result, self.with_phases(result))
        full = scripted.plan_review(checked.action["inputs"])
        gap = {"id": "G1", "requirement": "the text", "problem": "a phase is missing", "correction": "add it"}
        self.assertEqual(self.submit(checked, {**full, "verdict": "GAPS", "gaps": [gap]}).action["action"], "PLAN")
        return self.forget(*called)

    def forget(self, *called: str) -> Any:
        """The state without the reading its owner confirmed, and with what they called text in its place."""
        path = self.root / "projects" / self.state()["project_id"] / "state.json"
        stored = json.loads(path.read_text(encoding="utf-8"))
        text = (self.project / "docs/plan.md").read_text(encoding="utf-8")
        read = intake.detect(text, from_plan_flag=True).to_dict()
        for key in ("ambiguous", "alternative", "alternative_unread", "recommended", "peers"):
            read.pop(key, None)
        stored["detection"] = {**read, "stages": stored["detection"]["stages"]}
        stored["detection"]["called_text"] = list(called)
        path.write_text(json.dumps(stored), encoding="utf-8")
        return self.step()

    def test_a_heading_beside_the_phases_nobody_knows_is_named_first_and_nothing_is_recommended(self) -> None:
        """"## Harvest" says nothing about being done, so only the owner can tell whether it is a phase."""
        soil, planting = "## Phase 1: Soil\n\nDig.\n\n", "## Phase 2: Planting\n\nSow.\n\n"
        for text, line in ((f"{soil}## Harvest\n\nCut.\n\n{planting}", 5), (f"{soil}{planting}## Harvest\n\nCut.\n", 9)):
            with self.subTest(line=line):
                self.setUp()
                question = self.asked(self.supplied(text))
                self.assertIsNone(question["recommended"])
                self.assertIn(f"Maybe phases of their own, read as text now:\n  line {line}: \"## Harvest\"", question["text"])
                self.assertIn("split", [option["id"] for option in question["options"]])
        self.setUp()  # the usual sections of a plan are no doubt
        question = self.asked(self.supplied(f"{soil}{planting}## Risks\n\nRain.\n\n## Notes\n\nWater is dear.\n"))
        self.assertIsNone(question["recommended"])  # "Dig." and "Sow." are left
        self.assertIn("2 other lines are read as text; only you know whether one of them is a phase.", question["text"])

    def test_the_middle_phase_is_asked_about_and_keeps_its_place_and_criteria(self) -> None:
        cases = ((FIELD, "Final phase: Launch", "P2"), (STRANGE, "Phase 3: Launch", "P3"), (STRANGE, "Phase 2: Launch", "P2"))
        for mode in ("auto", "fixed"):
            for middle, last, last_id in cases:
                with self.subTest(middle=middle, last=last, mode=mode):
                    self.setUp()
                    result = self.supplied(plan_text(middle, last), plan_mode=mode)
                    question = self.asked(result)
                    for part in ("line 12", middle, "two farms tried it", "the notes are filed"):
                        self.assertIn(part, question["text"])
                    self.assertEqual(question["recommended"], "split")
                    result = self.say(result, "split", "right")
                    stages = result.action["inputs"]["stages"]
                    self.assertEqual([stage["title"] for stage in stages], ["Discovery", middle, "Launch"])
                    self.assertEqual([stages[0]["id"], stages[2]["id"]], ["P1", last_id])
                    self.assertEqual(stages[1]["criteria"], ["two farms tried it", "the notes are filed"])
                    validate_state(self.state())

                    # A Planner that leaves it out, moves it or rewords it is refused.
                    whole = self.planned(stages)
                    short, moved, said = copy.deepcopy(whole), copy.deepcopy(whole), copy.deepcopy(whole)
                    short["phases"].pop(1)
                    moved["phases"].reverse()
                    said["phases"][1]["criteria"][0]["text"] = "some farms tried it"
                    for bad, why in ((short, "the plan does not"), (moved, "out of order"), (said, "missing or reworded")):
                        self.assert_refused(ValidationError, lambda bad=bad: self.submit(result, bad), why)
                    checked = self.submit(result, whole)
                    self.assertEqual(checked.action["action"], "PLAN_REVIEW")

                    # A good word for the plan as a whole is no check of it.
                    full = scripted.plan_review(checked.action["inputs"])
                    self.assertEqual(full["verdict"], "PASS")
                    name = stages[1]["id"]
                    for left_out in (name, f"{name}-C2"):
                        generic = {**full, "coverage": [row for row in full["coverage"]
                                                        if not row["requirement"].startswith(f"{left_out}:")]}
                        self.assert_refused(ValidationError, lambda generic=generic: self.submit(checked, generic),
                                            f"the requirement {left_out} is missing")
                    shown = self.submit(checked, full)
                    self.assertEqual(shown.action["action"], "SHOW_PLAN")
                    self.assertEqual([phase["title"] for phase in self.state()["plan"]["phases"]],
                                     ["Discovery", middle, "Launch"])

    def test_its_criteria_reach_the_implementer_in_its_turn(self) -> None:
        self.push = False
        result = self.say(self.supplied(plan_text(FIELD), plan_only=False), "split", "right")
        plan = self.planned(result.action["inputs"]["stages"])
        result = self.submit(result, plan)
        result = self.submit(result, scripted.plan_review(result.action["inputs"]))
        result = self.submit(result, {})
        while result.action["action"] == "ASK_OWNER":
            result = self.answer(result)
        self.assertEqual((result.action["action"], result.action["phase_id"]), ("IMPLEMENT", "P1"), result.action)
        state = self.state()
        self.assertEqual([phase["id"] for phase in state["plan"]["phases"]], ["P1", "Ensayo-de-campo", "P2"])
        # The brief of the second phase, made from the same state the first one was.
        phase_exec(state, "Ensayo-de-campo").update(stage="IMPLEMENT", branch="b")
        text = briefs.implement(state, "Ensayo-de-campo", {"worktree": "w"})
        self.assertLess(text.index("two farms tried it"), text.index("the notes are filed"))
        self.assertIn(FIELD, text)

    #: The third phase has no marker: the lines of the owner's report, and the same plan in other forms and languages.
    PEERS = {
        "the lines of the report": ("- Phase 1: Soil. Done when: a\n- Phase 2: Planting. Done when: b\n- Harvest. Done when: c\n", "Harvest"),
        "dash": ("- Phase 1: Soil - Done when: a\n- Phase 2: Planting - Done when: b\n- Harvest - Done when: c\n", "Harvest"),
        "bracket": ("1. Phase 1: Soil (done when: a)\n2. Phase 2: Planting (done when: b)\n3. Harvest (done when: c)\n", "Harvest"),
        "bold": ("- **Phase 1: Soil.** Done when: a\n- **Phase 2: Planting.** Done when: b\n- **Harvest.** Done when: c\n", "Harvest"),
        "next line": ("- Phase 1: Soil\n  Done when: a\n- Phase 2: Planting\n  Done when: b\n- Harvest\n  Done when: c\n", "Harvest"),
        "plain": ("Phase 1: Soil\nDone when: a\nPhase 2: Planting\nDone when: b\nHarvest\nDone when: c\n", "Harvest"),
        "headings": ("## Phase 1: Soil\n\nDone when: a\n\n## Phase 2: Planting\n\nDone when: b\n\n## Harvest\n\nDone when: c\n", "Harvest"),
        "French": ("- Phase 1 : Soil. Terminé quand : a\n- Phase 2 : Planting. Terminé quand : b\n- Récolte. Terminé quand : c\n", "Récolte"),
        "Arabic": ("- المرحلة ١: Soil. تم عندما: a\n- المرحلة ٢: Planting. تم عندما: b\n- الحصاد. تم عندما: c\n", "الحصاد"),
        "Hebrew": ("- שלב 1: Soil. הושלם כאשר: a\n- שלב 2: Planting. הושלם כאשר: b\n- קציר. הושלם כאשר: c\n", "קציר"),
    }

    def phases(self, *wanted: tuple[str, str, tuple[str, ...]]) -> dict[str, Any]:
        return self.planned([{"id": name, "title": title, "criteria": list(criteria)} for name, title, criteria in wanted])

    def answered_all(self, plan: dict[str, Any]) -> dict[str, Any]:
        """The plan with an answer to every entry and every question of the Planner."""
        last = plan["phases"][-1]
        plan["coverage"] = [{"requirement": f"{item['id']}: it is there", "phase": last["id"], "criteria": [last["criteria"][0]["id"]]}
                            for item in [*self.state()["detection"].get("unread", []), *self.state()["questions"]]
                            if item["id"].startswith(("U", "Q"))]
        return plan

    def test_a_phase_without_its_marker_is_asked_about_and_only_the_right_plan_passes(self) -> None:
        for form, (text, title) in self.PEERS.items():
            for start in ("file", "request"):
                with self.subTest(form=form, start=start):
                    self.setUp()
                    result = self.supplied(text) if start == "file" else self.start(text)
                    question = self.asked(result)
                    self.assertIn(title, question["text"].partition("Phase 1 (")[0])  # it comes first
                    self.assertIn('its criterion "c"', question["text"])
                    self.assertEqual(question["recommended"], "split")
                    result = self.say(result, "split")
                    question = self.asked(result)
                    self.assertEqual((question["id"], question["recommended"]), ("M-reading-2", "right"))
                    self.assertNotIn("Maybe", question["text"])
                    result = self.say(result, "right")
                    stages = result.action["inputs"]["stages"]
                    self.assertEqual([(stage["title"], stage["criteria"]) for stage in stages],
                                     [("Soil", ["a"]), ("Planting", ["b"]), (title, ["c"])])
                    wrong = self.phases(("P1", "Soil", ("a",)), ("P2", "Planting", ("b", "c")))
                    self.assert_refused(ValidationError, lambda: self.submit(result, wrong), "the plan does not")
                    self.only_the_reading_passes(result)
                    checked = self.submit(result, self.planned(stages))
                    self.assertEqual(checked.action["action"], "PLAN_REVIEW")
                    full = scripted.plan_review(checked.action["inputs"])
                    name = stages[2]["id"]
                    generic = {**full, "coverage": [row for row in full["coverage"] if not row["requirement"].startswith(f"{name}")]}
                    self.assert_refused(ValidationError, lambda: self.submit(checked, generic), f"the requirement {name} is missing")
                    self.assertEqual(self.submit(checked, full).action["action"], "SHOW_PLAN")
                    self.assertEqual([phase["title"] for phase in self.state()["plan"]["phases"]], ["Soil", "Planting", title])

    def only_the_reading_passes(self, result: Any) -> None:
        """Every plan that differs from the confirmed reading in one thing is refused."""
        stages = result.action["inputs"]["stages"]
        right = self.answered_all(self.planned(stages))
        for place, stage in enumerate(stages):
            for change in ("left out", "renamed", "to the next", "in both", "moved", "extra"):
                plan = copy.deepcopy(right)
                phase, other = plan["phases"][place], plan["phases"][(place + 1) % len(stages)]
                if change == "left out":
                    plan["phases"].pop(place)
                elif change == "renamed":
                    phase["title"] = "Party"
                elif change in ("to the next", "in both"):
                    if not stage["criteria"] or stage["criteria"][0] in stages[(place + 1) % len(stages)]["criteria"]:
                        continue
                    other["criteria"].append({**phase["criteria"][0], "id": f"{other['id']}-AC9"})
                    phase["criteria"][0].update(phase["criteria"][0] if change == "in both" else {"text": "it is fine", "origin": "added"})
                elif change == "moved":
                    plan["phases"].append(plan["phases"].pop(place))
                    if place == len(stages) - 1:
                        continue
                else:
                    plan["phases"].insert(place, {**copy.deepcopy(phase), "id": "X", "title": "Extra",
                                                  "criteria": [{"id": "X-AC1", "text": "it is there"}]})
                self.assert_refused(ValidationError, lambda plan=plan: self.submit(result, plan), "stage ")

    #: Forms no list of words covers, from the check after the retest: the third phase, and a word that does not mean it.
    UNKNOWN = {
        "another verb": "- Phase {n}: {t}. Finished when {c}.\n", "until": "- Phase {n}: {t}. Work until {c}.\n",
        "no criterion": "- Phase {n}: {t}. We go on with it.\n", "bold sentence": "- **Phase {n}: {t}.** Work until {c}.\n",
        "bold, tasks": "**Phase {n}: {t}**\n\n- dig\n- rake\n\nAcceptance criteria:\n- {c}\n\n",
        "bold, own list": "**Phase {n}: {t}**\n\n- work\n- Done when: {c}\n\n",
        "bold, text": "**Phase {n}: {t}:** we work. Done when: {c}\n\n",
        "heading, no colon": "## Phase {n}: {t}\n\nWe work.\n\nDone when {c}.\n\n",
        "heading, no when": "## Phase {n}: {t}\n\nReap it all.\n\n",
        "long": "- Phase {n}: {t} of all the vegetables in the north field, the south field and behind the old barn. Finished when {c}.\n",
        "italic": "*Phase {n}: {t}*\n\nDone when: {c}\n\n", "en dash": "– Phase {n}: {t}. Finished when {c}\n",
    }

    def test_a_form_no_rule_knows_is_shown_and_can_be_made_a_phase(self) -> None:
        for form, line in self.UNKNOWN.items():
            for at in range(3):
                with self.subTest(form=form, at=at):
                    self.setUp()
                    titles, texts = ("Soil", "Planting", "Harvest"), ("beds are dug", "seeds are in", "crop is counted")
                    lines = [(line if place != at else line.replace("Phase {n}: ", "")).format(n=place + 1, t=title, c=text)
                             for place, (title, text) in enumerate(zip(titles, texts))]
                    result = self.supplied("".join(lines))
                    question = self.asked(result)
                    number = "".join(lines[:at]).count("\n") + 1
                    self.assertRegex(question["text"], rf"(?m)^  (?:text, )?line {number}: .*{titles[at]}")
                    if titles[at] not in question["text"].partition("Phase 1 (")[2] or question["recommended"] == "split":
                        self.assertEqual(question["recommended"], "split")
                    result = self.say(result, f"phase: {number}", "right")
                    stages = result.action["inputs"]["stages"]
                    self.assertEqual([stage["title"][:len(title)] for stage, title in zip(stages, titles)], list(titles))
                    self.assertEqual(len(stages), 3)
                    for stage, own in zip(stages, texts):  # none has a criterion of another one
                        self.assertFalse([item for item in stage["criteria"] for other in texts if other != own and other in item])
                    self.only_the_reading_passes(result)
                    short = self.answered_all(self.planned(stages))
                    for phase, title in zip(short["phases"], titles):
                        if "." in phase["title"]:
                            phase["title"] = title if form != "long" else phase["title"]
                    self.assertEqual(self.submit(result, short).action["action"], "PLAN_REVIEW")

    def test_a_yes_to_a_question_in_words_changes_nothing(self) -> None:
        text = ("## Phase 1: Soil\n\nDone when: a1\n\n## Phase 2: Planting\n\n- Sow. Done when: b1\n- Harvest. Done when: c1\n"
                "- Water. Done when: d1\n")
        one = ("P1", "Soil", ("a1",))
        for words, plan in (
            ("Should we keep Harvest in Planting and only call it done when picked?", (("P2", "Planting", ("b1", "d1")), ("X", "Harvest", ("c1",)))),
            ("Do you want the button that starts Water to be blue?", (("P2", "Planting", ("b1", "c1")), ("X", "Water", ("d1",)))),
            ("Is the work done when the tests pass?", (("P2", "Planting", ("b1", "c1")), ("X", "done", ("d1",)))),
            ("Is Harvest a phase of its own?", (("P2", "Planting", ("b1",)), ("X", "Harvest", ("c1", "d1")))),
        ):
            with self.subTest(words=words):
                self.setUp()
                result = self.say(self.supplied(text), "right")
                self.assert_refused(ValidationError, lambda: self.submit(result, {"questions": [
                    {"id": "Q1", "text": words, "reason": "r", "phase_line": "8"}]}), "expected the number of a line")
                result = self.answer(self.submit(result, {"questions": [{"id": "Q1", "text": words, "reason": "r", "options": [
                    {"id": "yes", "text": "Yes", "consequence": "a"}, {"id": "no", "text": "No", "consequence": "b"}]}]}), {"Q1": "yes"})
                self.assert_refused(ValidationError, lambda: self.submit(result, self.answered_all(self.phases(one, *plan))),
                                    "the reading of the supplied plan has no such phase")
                # By its line it becomes one, with its own criterion and no other.
                result = self.say(self.submit(result, {"questions": [{"id": "Q2", "text": words, "reason": "r", "phase_line": 8}]}), "right")
                self.assertEqual([(stage["title"], stage["criteria"]) for stage in result.action["inputs"]["stages"]],
                                 [("Soil", ["a1"]), ("Planting", ["b1", "d1"]), ("Harvest", ["c1"])])
                self.only_the_reading_passes(result)

    def test_only_the_owner_confirms_and_only_in_the_closed_form(self) -> None:
        text = self.PEERS["the lines of the report"][0]
        result = self.supplied(text)
        for answer, why in (
            ({"delegated": True}, "not left to the Manager"), ({"text": "yes, that is fine"}, "is not understood"),
            ({"text": "phase: Harvest"}, "is not understood"), ({"text": "phase: 3 and the rest"}, "is not understood"),
            ({"text": "phase: 9"}, "says nothing"), ({"text": "phase: 1"}, "is the title of a phase already"),
            ({"text": "phase: 3; text: 3"}, "one line twice"),
            ({"choice": "phases"}, "is not an option"), ({"choice": "right", "text": "phase: 3"}, "not both"),
        ):
            with self.subTest(answer=answer):
                self.assert_refused(ValidationError, lambda: self.submit(result, {"answers": [
                    {"id": "M-reading-1", "quote": "q", **answer}]}), why)
        self.assertEqual(self.step().action["action"], "ASK_OWNER")  # without an answer the run waits
        result = self.say(result, "Phase: 3.", "text: 2", "phase: 2; text: 3")
        self.assertIn('line 2): "Planting"', self.asked(result)["text"])
        self.assertIn('criterion (line 3): "c"', self.asked(result)["text"])  # as text it is a criterion of the phase before, and shown
        result = self.say(result, "right")
        self.assertEqual([(stage["title"], stage["criteria"]) for stage in result.action["inputs"]["stages"]],
                         [("Soil", ["a"]), ("Planting", ["b", "c"])])
        self.assertIn("Harvest", str(self.state()["detection"]["unread"]))
        validate_state(self.state())

    def test_the_plainest_plan_is_shown_too_and_right_is_recommended(self) -> None:
        for text in ("# Garden\n\n- Phase 1: Soil. Done when: a\n- Phase 2: Planting. Done when: b\n",
                     "## Phase 1: Soil\n\nAcceptance criteria:\n- a\n\n## Phase 2: Planting\n\nAcceptance criteria:\n- b\n",
                     "| # | Phase | Done when |\n|---|---|---|\n| 1 | Soil | a |\n| 2 | Planting | b |\n"):
            with self.subTest(text=text):
                self.setUp()
                question = self.asked(result := self.supplied(text))
                self.assertEqual((question["recommended"], [option["id"] for option in question["options"]]), ("right", ["right", "text"]))
                result = self.say(result, "right")
                self.assertEqual(self.state()["detection"]["reading"]["confirmed"], "owner")
                self.assertEqual([(stage["title"], stage["criteria"]) for stage in result.action["inputs"]["stages"]],
                                 [("Soil", ["a"]), ("Planting", ["b"])])
                self.only_the_reading_passes(result)

    def test_a_line_that_may_hold_more_is_flagged_and_nothing_is_recommended(self) -> None:
        inline = "- Phase 1: Soil. Done when: a\n- Phase 2: Planting. Done when: {}\n"
        table = "| Phase | Name | Done when |\n|---|---|---|\n| 1 | Soil | a |\n| 2 | Planting | {} |\n"
        cases = [(form, said) for form in (inline, table) for said in (
            "b. Phase 3: Harvest. Done when: c", "b; Phase 3: Harvest; done when: c", "b. Harvest. Finished when c", "b<br>Phase 3: Harvest: c",
            "b - Phase 3: Harvest", "b (before Phase 1)")]
        cases += [(inline, f"b{sign}- Harvest. Done when: c") for sign in ("\u2028", "\u2029", "\x85", "\x0b", "\x0c")]
        for form, said in cases:
            with self.subTest(form=form[:8], said=said):
                self.setUp()
                question = self.asked(self.supplied(form.format(said)))
                if said[1] in "\u2028\u2029\x85\x0b\x0c":  # it ends a line in an editor, and so it does here
                    self.assertEqual(question["recommended"], "split")
                    self.assertIn('line 3: "- Harvest. Done when: c"', question["text"])
                    continue
                self.assertIsNone(question["recommended"])
                self.assertIn(f'"{said}" <- may hold more than one', question["text"])
                self.assertIn("give each a line of its own in the plan, close this run and start again", question["text"])
        self.setUp()
        question = self.asked(self.supplied("- Phase 1: Soil. Phase 3: Harvest\n- Phase 2: Planting. Done when: b\n"))
        self.assertIsNone(question["recommended"])

    def test_a_peer_behind_many_tasks_is_marked_and_its_criterion_says_where_it_stands(self) -> None:
        tasks = "".join(f"- dig bed {number}\n" for number in range(1, 14))
        text = f"## Phase 1: Soil\n\nDone when: a\n\n## Phase 2: Planting\n\n{tasks}\nDone when: b\n\n**Harvest**\n\n- cut\n\nDone when: c\n"
        question = self.asked(result := self.supplied(text))
        self.assertEqual(question["recommended"], "split")
        self.assertIn('line 23: "**Harvest**" (now in phase 2)', question["text"])
        self.assertIn('criterion (line 27): Done when: "c"  <- stands below "**Harvest**", line 23', question["text"])
        result = self.say(result, "split", "right")
        self.assertEqual([(stage["title"], stage["criteria"]) for stage in result.action["inputs"]["stages"]],
                         [("Soil", ["a"]), ("Planting", ["b"]), ("Harvest", ["c"])])
        self.only_the_reading_passes(result)

    def test_no_phases_is_an_answer_and_ends_the_question(self) -> None:
        wizard = "The wizard has\n- Step 1: name\n- Step 2: address\n- Step 3: pay\nAdd a progress bar."
        for words in (["text"], ["text: 2, 3, 4"], ["text: 2", "text: 3, 4"]):
            for start in ("request", "file"):
                with self.subTest(words=words, start=start):
                    self.setUp()
                    result = self.say(self.start(wizard) if start == "request" else self.supplied(wizard), *words)
                    self.assertEqual((result.action["action"], self.state()["mode"]), ("SURVEY", "GOAL"))
                    result = self.submit(result, survey_payload())
                    self.assertFalse([item for item in result.action["inputs"]["questions"] if item["id"].startswith("M-")])
                    result = self.answer(result)
                    self.assertEqual(result.action["action"], "PLAN")
                    if start == "file":  # it is the specification: the check of the plan answers every line of it
                        self.assertIn("(3) - Step 2: address", str(self.state()["detection"]["unread"]))
                    validate_state(self.state())

    def test_a_plan_file_is_always_shown_and_a_request_when_it_numbers_stages(self) -> None:
        plans = {"- Soil. Finished when beds are dug.\n- Planting. Finished when seeds are in.\n": "split",
                 "# Garden\n\n## Soil\n\nDone when beds are dug.\n\n## Planting\n\nDone when seeds are in.\n": "split",
                 "# Booking tool\n\nWe want bookings. They are kept for a year.\n": "text"}
        for text, advice in plans.items():
            with self.subTest(text=text):
                self.setUp()
                question = self.asked(result := self.submit(self.supplied(text), survey_payload()))
                self.assertEqual(question["recommended"], advice)
                self.assertIn("No phase was recognised", question["text"])
                if advice == "split":
                    result = self.say(result, "split", "right")
                    self.assertEqual(result.action["action"], "PLAN")
                    self.assertEqual([stage["title"].split(".")[0] for stage in result.action["inputs"]["stages"]], ["Soil", "Planting"])
                    self.only_the_reading_passes(result)
        for line in ("- [Phase {n}: {t}](https://example.com/{n}). Done when: {c}", "- M{n}: {t}. Done when: {c}", "- **P{n}** {t}. Done when: {c}",
                     "{n}. (Phase {n}) {t}. Done when: {c}", "- <b>Phase {n}: {t}</b>. Done when: {c}", "- [ ] Phase {n}: {t}. Done when: {c}",
                     "> Phase {n}: {t}. Done when: {c}", "- المرحلة {n}: {t}. Done when: {c}"):
            text = "Carry out this plan:\n\n" + "\n".join(line.format(n=n, t=title, c=said) for n, title, said in (
                (1, "Soil", "beds are dug"), (2, "Planting", "seeds are in"), (3, "Harvest", "crop is counted"))) + "\n"
            with self.subTest(line=line):
                self.setUp()
                result = self.start(text)
                result = self.submit(result, survey_payload()) if result.action["action"] == "SURVEY" else result
                question = self.asked(result)
                for name in ("Soil", "Planting", "Harvest"):
                    self.assertIn(name, question["text"])
                self.assertIn("text", [option["id"] for option in question["options"]])
        for text in ("Add a dark mode.", "I wish:\n1. dark mode\n2. faster search\n3. export to CSV\n", "Please do:\n- [ ] dark mode\n- [ ] faster search\n",
                     "Fix the bug.\n\nSteps to reproduce:\nStep 1: open the page\nStep 2: click save\nStep 3: nothing happens\n",
                     "Fix it.\n1. Open the page\n2. Click save\nExpected: saved\n", "In phase 2 of the rollout we saw errors. Fix the login.",
                     "# Feature\n\n## Goal\nx\n\n## Requirements\n- a\n- b\n\n## Acceptance criteria\n- c\n",
                     "The build has 3 stages: lint, test, deploy. Make lint faster."):
            with self.subTest(text=text):
                self.setUp()
                result = self.submit(self.start(text), survey_payload())
                self.assertFalse([item for item in result.action["inputs"]["questions"] if item["id"].startswith("M-")])
        # Parts that each have a criterion of their own may be phases, wherever their number stands and also without one.
        for text in ("- Soil (phase 1). Done when: a\n- Planting (phase 2). Done when: b\n",
                     "1. Dark mode. Done when: contrast passes\n2. Export. Done when: file opens\n", "- Soil. Hotovo: a\n- Planting. Hotovo: b\n"):
            with self.subTest(text=text):
                self.setUp()
                self.asked(self.submit(self.start(text), survey_payload()))

    #: Requests that are no plans. Three number their lines like stages ("Chapter 1", "P1", "Sprint 12"), so the module asks.
    ORDINARY = (
        "Add a dark mode", "Fix the login bug: it fails on Safari.\n\nSteps to reproduce:\n1. open\n2. click\n3. see error",
        "Wish list:\n- dark mode\n- export to CSV\n- faster search",
        "Build a todo app.\n\nDone when:\n- items can be added\n- items can be deleted",
        "The app crashes on an M1 Mac.\nIt works on an M2 Mac.", "Phase 2 of the rollout is late. Please add a banner.",
        "Upgrade step 2 of the wizard and step 3 of the wizard.\nStep 3 should also validate the e-mail.",
        "In the wizard, step 1 asks for the name.\nStep 2 asks for the address.\nMake both optional.",
        "Write a page about the moon phases:\n- new moon\n- first quarter\n- full moon",
        "Translate the page about World War 1.\nAnd the one about World War 2.", "Chapter 1 needs a new intro.\nChapter 2 has typos.",
        "The game has a bug: level 1 is too easy.\nLevel 2 crashes.", "Support week 1 and week 2 in the calendar.\nWeek 1 starts on Monday.",
        "Unit tests for part 1.\nAlso part 2.", "Show three-phase power: phase 1 in red.\nPhase 2 in blue.",
        "Add an API endpoint GET /v1/items\nand POST /v2/items", "Refactor:\n1. api.py\n2. db.py\n3. ui.py",
        "Clinical trial app: list phase 1 trials.\nFilter phase 2 trials.",
        "Make the PDF A4.\nThe margins P1 to P4 are wrong.\nP2 is upside down.",
        "Fix these bugs:\n- P1: login fails\n- P2: typo in the footer",
        "Sprint 12 left us two bugs in the login form.\nSprint 13 must not start before they are fixed.",
    )

    def test_an_ordinary_request_is_no_plan(self) -> None:
        for place, text in enumerate(self.ORDINARY):
            with self.subTest(text=text):
                self.setUp()
                result = self.submit(self.start(text), survey_payload())
                found = [item["recommended"] for item in result.action["inputs"]["questions"] if item["id"].startswith("M-")]
                self.assertEqual(found, [None] if any(name in text for name in ("- P1:", "Sprint 13", "Chapter 2")) else [])

    #: A plan of three stages pasted as the request: label, small labels, and whether the module knows the word for "done".
    PASTED = (("Phase {}", "Tasks", "Done when", True), ("Release {}", "Tasks", "Done when", True), ("Sürüm {}", "Görevler", "Bitti sayılır", False),
              ("Toleo {}", "Kazi", "Imekamilika", False), ("გამოშვება {}", "ამოცანები", "მზადაა", False), ("வெளியீடு {}", "பணிகள்", "முடிந்தது", False),
              ("第{}弾", "作業", "完了", False), ("إطلاقة {}", "مهام", "انتهى", False),
              # the examples of the independent review of c3fbbda
              ("Week {}", "Tasks", "Done when", True), ("Giai đoạn {}", "Việc", "Xong", False), ("단계 {}", "작업", "끝", False),
              ("{}단계", "작업", "끝", False), ("Φάση {}", "Εργασίες", "Τέλος", False), ("{}. Aşama", "İşler", "Bitti", False),
              ("Aşama {}", "İşler", "Bitti", False))
    STAGES = (("Soil", "Dig the beds", "beds are dug"), ("Planting", "Sow the seeds", "seeds are in"), ("Harvest", "Cut the crop", "crop is counted"))

    def pasted(self, label: str, tasks: str, done: str) -> Any:
        """The question about the pasted plan, asked before anything is planned."""
        text = "\n".join(f"## {label.format(number)}: {name}\n\n{tasks}:\n- {task}\n\n{done}:\n- {criterion}\n"
                         for number, (name, task, criterion) in enumerate(self.STAGES, start=1))
        result = self.start(text)
        result = self.submit(result, survey_payload()) if result.action["action"] == "SURVEY" else result
        question = self.asked(result)
        for word in (word for stage in self.STAGES for word in stage):
            self.assertIn(word, question["text"])
        self.assertNotEqual(question["recommended"], "text")
        return result

    def test_a_pasted_plan_is_asked_about_whatever_its_stages_are_called(self) -> None:
        """"Release 1" to "Release 3" with a plan of the first stage alone went to the check of the plan; "Phase" was asked about."""
        for label, tasks, done, known in self.PASTED:
            with self.subTest(label):
                self.setUp()
                result = self.pasted(label, tasks, done)
                options = [option["id"] for option in self.asked(result)["options"]]
                result = self.say(result, *(["right"] if "right" in options else ["split", "right"]))
                stages = result.action["inputs"]["stages"]
                self.assertEqual([stage["title"].split(": ")[-1] for stage in stages], ["Soil", "Planting", "Harvest"])
                self.assertEqual([stage["criteria"] for stage in stages], [[criterion] if known else [] for _, _, criterion in self.STAGES])
                answers = [item["id"] for item in self.state()["questions"] if not item["id"].startswith("M-")]
                right = {**self.planned(stages), "coverage": [
                    {"requirement": f"{name}: as answered", "phase": stages[0]["id"], "criteria": [f"{stages[0]['id']}-AC1"]} for name in answers]}
                for keep in ([0], [0, 1], [0, 2], [1, 2], [1, 0, 2]):
                    wrong = {**right, "phases": [right["phases"][place] for place in keep]}
                    self.assert_refused(ValidationError, lambda: self.submit(result, wrong), "stage")
                if known:
                    moved = json.loads(json.dumps(right))
                    moved["phases"][0]["criteria"], moved["phases"][1]["criteria"] = (
                        [{**item, "id": f"{phase['id']}-AC1"} for item in other["criteria"]]
                        for phase, other in ((moved["phases"][0], moved["phases"][1]), (moved["phases"][1], moved["phases"][0])))
                    self.assert_refused(ValidationError, lambda: self.submit(result, moved), "criterion")
                self.assertEqual(self.submit(result, right).action["action"], "PLAN_REVIEW")

    def test_a_goal_with_several_parts_is_answered_part_by_part(self) -> None:
        """No rule can say that a text holds no plan: the check of the plan has to say where each line of it went."""
        result = self.answer(self.submit(self.start("First we dig the beds.\nThen we sow.\nAt last we cut the crop.\n"), survey_payload()))
        self.assertEqual(result.action["action"], "PLAN")
        entry, = self.state()["detection"]["unread"]
        self.assertEqual((entry["parts"], entry["place"]), (3, "request"))
        self.assertIn("At last we cut the crop", self.brief(result))
        result = self.submit(result, plan_payload())
        report = scripted.plan_review(result.action["inputs"])
        self.assertIn(entry["id"], json.dumps(report))
        for row in report["coverage"]:
            row["note"] = "all good"
        self.assert_refused(ValidationError, lambda: self.submit(result, report), "not named: (1), (2), (3)")

    def test_an_unlisted_label_in_the_other_plan_modes(self) -> None:
        """``generated`` asks nothing, so the check of the plan answers every line; ``fixed`` takes the plan and asks."""
        text = "".join(f"## Release {number}\n\n- {task}\n\n" for number, (_, task, _) in enumerate(self.STAGES, start=1))
        result = self.submit(self.start(text, plan_mode="generated"), survey_payload())
        self.assertFalse([item for item in result.action["inputs"]["questions"] if item["id"].startswith("M-")])
        self.assertEqual([item["parts"] for item in self.state()["detection"]["unread"]], [6])
        self.setUp()
        self.asked(self.submit(self.start(text, plan_mode="fixed"), survey_payload()))

    def test_a_run_that_was_not_asked_by_an_earlier_version_is_asked_before_its_plan(self) -> None:
        text = "".join(f"## Release {number}\n\n- {task}\n\n" for number, (_, task, _) in enumerate(self.STAGES, start=1))
        with mock.patch.object(reading, "speaks_of_stages", return_value=False):
            self.answer(self.submit(self.start(text), survey_payload()))
        self.assertIsNone(self.state()["detection"]["reading"])
        self.assertIn("## Release 3", self.asked(self.step())["text"])

    def beside(self, request: str, text: str, advice: Any = None) -> Any:
        """The question about a plan file whose request says more than to carry it out: every line of both stands in it."""
        write(self.project / "docs/plan.md", text)
        result = self.start(request, plan_file="docs/plan.md")
        result = self.submit(result, survey_payload()) if result.action["action"] == "SURVEY" else result
        question = self.asked(result)
        head, _, tail = question["text"].partition("Phases that stand only in the request are not part of the plan")
        for line in filter(None, map(str.strip, request.splitlines())):
            self.assertIn(line.replace('"', "'"), head.partition("Your request also says:")[2])
        for line in filter(None, map(str.strip, text.splitlines())):
            self.assertIn(line.split(": ")[-1].strip("# -"), tail)
        self.assertEqual(question["recommended"], advice)
        self.assertEqual(self.state()["detection"]["reading"]["source"], text)
        return result

    #: A plan file no rule reads, and the request that names two of its three phases.
    GARDEN = "# Garden\n\n## Soil\n\n- beds are dug\n\n## Harvest\n\n- the crop is weighed when it is dry\n\n## Planting\n\n- seeds are in\n"
    STAGED = "Carry out docs/plan.md:\n\nPhase 1: Soil\nPhase 2: Planting\n"

    def test_the_plan_file_is_the_source_also_when_only_the_request_numbers_stages(self) -> None:
        for text in (self.GARDEN, "- dig beds\n- harvest and weigh\n- sow\n", "Soil\n\nHarvest: cut the crop.\n\nPlanting\n",
                     "# Spec\n\nThe harvest must be weighed before planting starts.\n"):
            with self.subTest(text=text):
                self.setUp()
                self.beside(self.STAGED, text)
        self.setUp()
        result = self.say(self.beside(self.STAGED, self.GARDEN), "split", "right")
        self.assertEqual([stage["title"] for stage in result.action["inputs"]["stages"]], ["Soil", "Harvest", "Planting"])
        plan = self.planned(result.action["inputs"]["stages"])
        plan["phases"].pop(1)
        self.assert_refused(ValidationError, lambda: self.submit(result, plan), "stage Harvest")

    def test_what_the_request_adds_is_shown_and_the_check_of_the_plan_answers_it(self) -> None:
        two = "## Phase 1: Soil\n\nDone when: a\n\n## Phase 2: Planting\n\nDone when: b\n"
        more = "Carry out docs/plan.md, and after it:\n\nPhase 3: Harvest. Done when: c\nPhase 4: Market. Done when: d\n"
        for answer in ("right", "text"):
            with self.subTest(answer=answer):
                self.setUp()
                result = self.say(self.beside(more, two), answer)
                result = self.submit(result, survey_payload(permissions=())) if result.action["action"] == "SURVEY" else result
                result = self.answer(result) if result.action["action"] == "ASK_OWNER" else result
                self.assertIn("Phase 4: Market. Done when: d", self.brief(result))
                said, = [item for item in self.state()["detection"]["unread"] if item.get("place") == "request"]
                self.assertIn("(2) Phase 3: Harvest. Done when: c; (3) Phase 4: Market. Done when: d", said["text"])
                plan = self.planned(result.action["inputs"].get("stages") or [{"id": "P1", "title": "All", "criteria": []}])
                plan["coverage"] = [{"requirement": f"{item['id']}: yes", "phase": "P1", "criteria": [plan["phases"][0]["criteria"][0]["id"]]}
                                    for item in self.state()["questions"] if item["status"] == "resolved" and item["kind"] == "product"]
                checked = self.submit(result, plan)
                self.assertEqual(checked.action["action"], "PLAN_REVIEW")
                full = scripted.plan_review(checked.action["inputs"])
                silent = {**full, "coverage": [row for row in full["coverage"] if not row["requirement"].startswith(said["id"])]}
                self.assert_refused(ValidationError, lambda: self.submit(checked, silent), f"text outside the phases {said['id']}")

    def test_an_order_that_names_only_phases_of_the_file_is_no_doubt(self) -> None:
        two = "## Phase 1: Soil\n\nDone when: a\n\n## Phase 2: Planting\n\nDone when: b\n"
        for order, advice in (("Start with phase 1 and phase 2", "right"), ("Carry out phase 3 as well", None),
                              ("Start with phase 1: Harvest", None), ("Carry out the plan.\n- Harvest", None)):
            with self.subTest(order=order):
                self.setUp()
                self.beside(order, two, advice)

    def test_a_criterion_of_the_confirmed_plan_stays_mandatory(self) -> None:
        result = self.confirmed("## Phase 1: Soil\n\nDone when: a\n\n## Phase 2: Planting\n\nDone when: b\n")
        plan = self.planned(result.action["inputs"]["stages"])
        weak = copy.deepcopy(plan)
        weak["phases"][0]["criteria"][0]["mandatory"] = False
        weak["phases"][0]["criteria"].append({"id": "P1-AC2", "text": "the file exists", "origin": "added"})
        self.assert_refused(ValidationError, lambda: self.submit(result, weak), "'P1-AC1' comes from the supplied plan and is mandatory")
        plan["phases"][0]["criteria"].append({"id": "P1-AC2", "text": "it is neat", "origin": "added", "mandatory": False})
        self.assertEqual(self.submit(result, plan).action["action"], "PLAN_REVIEW")

    def as_before(self, result: Any, *, mode: str = "PLAN", **stored: Any) -> Any:
        """The run as the state of an earlier version has it, which knew no reading: its detection and nothing else."""
        path = self.root / "projects" / self.state()["project_id"] / "state.json"
        state = json.loads(path.read_text(encoding="utf-8"))
        text = (self.project / "docs/plan.md").read_text(encoding="utf-8")
        state.update(detection=intake.detect(text, from_plan_flag=True).to_dict(), questions=[], mode=mode, prep="PLAN", wait=None)
        state["planning"]["asked"] = []
        state.update(stored)
        path.write_text(json.dumps(state), encoding="utf-8")
        return self.step()

    def test_a_run_of_an_earlier_version_is_shown_its_reading_before_its_plan(self) -> None:
        text = self.PEERS["the lines of the report"][0]
        result = self.as_before(self.supplied(text))
        self.assertEqual(self.asked(result)["recommended"], "split")
        self.assertEqual(self.step().action, result.action)
        result = self.say(result, "split", "right")
        self.assertEqual([stage["title"] for stage in result.action["inputs"]["stages"]], ["Soil", "Planting", "Harvest"])
        self.only_the_reading_passes(result)
        # A question of that version about single places gives way to it.
        self.setUp()
        old = survey.new_questions([{"id": "M-stages", "text": "Are they phases?", "options": [
            {"id": "phases", "text": "Yes", "consequence": "a"}, {"id": "text", "text": "No", "consequence": "b"}],
            "recommended": "phases", "material": True, "reason": "r"}], round=0)
        result = self.supplied(text)
        planning = {**self.state()["planning"], "asked": [{"id": "M-stages", "about": "stages"}]}
        self.asked(self.as_before(result, questions=old, prep="ASK", planning=planning))
        self.assertEqual([item["id"] for item in self.state()["questions"]], ["M-reading-1"])

    def test_a_run_of_an_earlier_version_with_a_plan_goes_on_as_it_is(self) -> None:
        result = self.say(self.supplied(self.PEERS["the lines of the report"][0]), "right")
        plan = self.answered_all(self.planned(result.action["inputs"]["stages"]))
        self.assertEqual(self.submit(result, plan).action["action"], "PLAN_REVIEW")
        self.assertEqual(self.forget().action["action"], "PLAN_REVIEW")
        self.assertNotIn("reading", self.state()["detection"])

    def test_a_milestone_and_a_group_of_rows_are_shown_and_no_phases(self) -> None:
        for text, name, advice in (
            ("# Milestone 2: Payments\n\n## Phase 1: Soil\n\nDone when: a\n\n## Phase 2: Planting\n\nDone when: b\n", "# Milestone 2: Payments", None),
            ("| Phase | Name | Done when |\n|---|---|---|\n| **Spring** | | |\n| 1 | Soil | a |\n| 2 | Planting | b |\n", "| **Spring** | | |", None),
        ):
            with self.subTest(name=name):
                self.setUp()
                question = self.asked(result := self.supplied(text))
                self.assertIn(name, question["text"].partition("Outside the phases:")[2])
                self.assertEqual(question["recommended"], advice)
                result = self.say(result, "right")
                self.assertEqual([(stage["title"], stage["criteria"]) for stage in result.action["inputs"]["stages"]],
                                 [("Soil", ["a"]), ("Planting", ["b"])])
        self.setUp()  # a row that looks like a phase is made text
        result = self.say(self.supplied("| Phase | Done when |\n|---|---|\n| Spring | |\n| Soil | a |\n| Planting | b |\n"), "text: 3", "right")
        self.assertEqual([stage["title"] for stage in result.action["inputs"]["stages"]], ["Soil", "Planting"])

    #: One plan in every form: the middle part is on another level, below its own parent, underlined, bold, plain,
    #: or beside a table or a list. ``#`` stands for what the part holds.
    FORMS = {
        "one level down": "## Phase 1: Discovery\n\nLook.\n\n### {}\n\n#\n\n## Phase 2: Launch\n\nGo.\n",
        "one level up": "## Phase 1: Discovery\n\nLook.\n\n# {}\n\n#\n\n## Phase 2: Launch\n\nGo.\n",
        "a parent of its own": "## Spring\n\n### Phase 1: Discovery\n\nLook.\n\n## Summer\n\n### {}\n\n#\n\n## Autumn\n\n"
                               "### Phase 2: Launch\n\nGo.\n",
        "===": "Plan\n====\n\nPhase 1: Discovery\n===\n\nLook.\n\n{}\n===\n\n#\n\nPhase 2: Launch\n===\n\nGo.\n",
        "bold": "**Phase 1: Discovery**\n\nLook.\n\n**{}**\n\n#\n\n**Phase 2: Launch**\n\nGo.\n",
        "plain": "Phase 1: Discovery\nLook.\n\n{}\n\n#\n\nPhase 2: Launch\nGo.\n",
        "beside a table": "| Phase | Goal |\n|---|---|\n| 1 | Discovery |\n| 2 | Launch |\n\n## {}\n\n#\n",
        "beside a list": "- Phase 1: Discovery\n- Phase 2: Launch\n\n## {}\n\n#\n",
    }

    def test_no_form_of_the_middle_part_passes_a_generic_check(self) -> None:
        for form, text in self.FORMS.items():
            with self.subTest(form=form):
                self.setUp()
                result = self.supplied(text.replace("\n#\n", "\nRun the whole day once.\n").format(STRANGE))
                self.assertIn(STRANGE, self.asked(result)["text"])
                result = self.say(result, "right")  # the owner says that it is text
                self.assertIn(STRANGE, self.brief(result))
                checked = self.submit(result, self.planned(result.action["inputs"]["stages"]))
                full = scripted.plan_review(checked.action["inputs"])
                generic = {**full, "coverage": [row for row in full["coverage"] if STRANGE not in row["requirement"]]}
                self.assertLess(len(generic["coverage"]), len(full["coverage"]))
                self.assert_refused(ValidationError, lambda: self.submit(checked, generic), "is missing; start its row")

    def test_a_missing_number_is_asked_about_in_every_form(self) -> None:
        for form, text in self.FORMS.items():
            with self.subTest(form=form):
                self.setUp()
                text = text.replace("Phase 2", "Phase 3").replace("| 2 |", "| 3 |")
                result = self.supplied(text.replace("\n#\n", "\nRun the whole day once.\n").format(STRANGE))
                self.assertEqual(result.action["action"], "ASK_OWNER")
                self.assertIn(STRANGE, str(result.action["inputs"]["questions"]))
        self.setUp()
        result = self.supplied("## Phase 1: A\nDone when:\n- a\n## Phase 3: C\nDone when:\n- c\n")
        question = self.asked(result)
        self.assertIn("number 2 is missing", question["text"])
        self.assertIsNone(question["recommended"])
        result = self.say(result, "right")
        checked = self.submit(result, self.planned(result.action["inputs"]["stages"]))
        full = scripted.plan_review(checked.action["inputs"])
        self.assertIn("only what belongs to the first", str(full["coverage"]))

    def test_a_plan_file_with_numbered_sections_or_one_marked_phase_is_asked_about(self) -> None:
        body = "\n\nDone when:\n- c{}\n\n"
        for heads in (("1. Seed inventory", "2. Barn rehearsal", "3. Opening day"),
                      ("Look around", FIELD, "Final phase: Launch")):
            with self.subTest(heads=heads):
                self.setUp()
                text = "# Plan\n\n## Background\n\nWe sell.\n\n" + "".join(
                    f"## {head}{body.format(number)}" for number, head in enumerate(heads))
                result = self.submit(self.supplied(text), survey_payload())
                self.assertEqual(self.asked(result)["recommended"], "right")  # the title and "Background" are no doubt
                result = self.say(result, "right")
                self.assertEqual([stage["criteria"] for stage in result.action["inputs"]["stages"]], [["c0"], ["c1"], ["c2"]])
                self.assertIn("(2) ## Background; (3) We sell.", self.brief(result))

    def test_a_table_about_files_does_not_hide_the_phases(self) -> None:
        body = "\n\nBuild it.\n\n**Acceptance criteria**\n\n- [ ] {} works\n\n"
        result = self.supplied("# Export\n\n## Architecture\n\n| Part | Job |\n|---|---|\n| csv.py | writes |\n\n## Phases\n\n" + "".join(
            f"### Phase {number}: {name}{body.format(name)}" for number, name in enumerate(("Model", "Writer", "Command"), 1)))
        result = self.say(result, "right")
        self.assertEqual(result.action["action"], "PLAN", result.action)
        self.assertEqual([(stage["title"], stage["criteria"]) for stage in result.action["inputs"]["stages"]],
                         [(name, [f"{name} works"]) for name in ("Model", "Writer", "Command")])

    def test_a_row_without_its_number_is_asked_about_in_every_script(self) -> None:
        for head, name in (("Phase | Name | Done when", "Barn rehearsal"), ("Этап | Название | Готово, когда", "Полевые испытания"),
                           ("阶段 | 名称 | 验收标准", "田间试验")):
            for cell in ("", "–", "?"):
                with self.subTest(head=head, cell=cell):
                    self.setUp()
                    result = self.supplied(f"| {head} |\n|---|---|---|\n| 1 | A | five talks |\n| {cell} | {name} | two dry runs |\n"
                                           "| 2 | C | live |\n")
                    question = self.asked(result)
                    self.assertIn(name, question["text"])  # as the owner reads it, and not as "?????"
                    self.assertIn('its criterion "two dry runs"', question["text"])
                    result = self.say(result, "split", "right")
                    self.assertEqual([stage["title"] for stage in result.action["inputs"]["stages"]], ["A", name, "C"])
                    self.assertEqual([stage["criteria"] for stage in result.action["inputs"]["stages"]],
                                     [["five talks"], ["two dry runs"], ["live"]])

    def test_a_plan_file_in_a_form_no_rule_reads_is_asked_about_once(self) -> None:
        for text, titles in (
            ("h1. Plan\n\nh2. Phase 1: Discovery\n* talk\n\nh2. Barn rehearsal\n* dry runs\n\nh2. Phase 2: Launch\n* live\n",
             ["Discovery", "Barn rehearsal", "Launch"]),
            ("```\n## Phase 1: Discovery\n\nLook.\n\n## Phase 2: Launch\n\nGo.\n```\n", ["Discovery", "Launch"]),
            ("## Week 1: Discovery\n\n- talk\n\n## Barn rehearsal\n\n- dry runs\n\n## Week 2: Launch\n\n- live\n",
             ["Week 1: Discovery", "Barn rehearsal", "Week 2: Launch"]),
        ):
            with self.subTest(text=text):
                self.setUp()
                result = self.submit(self.supplied(text), survey_payload())
                question = self.asked(result)
                for title in titles:
                    self.assertIn(title, question["text"])
                self.assertIsNone(question["recommended"])
                result = self.say(result, "right")
                self.assertEqual([stage["title"] for stage in result.action["inputs"]["stages"]], titles)

    def test_a_gap_shows_what_stands_in_it(self) -> None:
        result = self.supplied("## Phase 1: Discovery\n\nLook.\n\nafter that comes the barn rehearsal, with its own sign-off:\n\n"
                               "- two dry runs\n\n## Phase 3: Launch\n\nGo.\n")
        question = self.asked(result)
        for part in ("number 2", "after that comes the barn rehearsal"):
            self.assertIn(part, question["text"])
        self.assertEqual(question["recommended"], "split")
        result = self.say(result, "split", "right")
        self.assertEqual([stage["line"] for stage in result.action["inputs"]["stages"]], [1, 5, 9])
        self.assertIn("barn rehearsal", self.brief(result))

    def test_as_text_its_criteria_have_to_be_answered(self) -> None:
        result = self.say(self.supplied(plan_text(STRANGE, "Phase 2: Launch")), "right")
        stages = result.action["inputs"]["stages"]
        self.assertEqual([stage["title"] for stage in stages], ["Discovery", "Launch"])
        entries = {item["id"]: item for item in self.state()["detection"]["unread"]}
        farms, notes = (name for name, item in entries.items() if item["kind"] == "criteria")
        self.assertEqual([entries[farms]["text"], entries[notes]["text"]], [
            f"{STRANGE}: two farms tried it", f"{STRANGE}: the notes are filed"])
        self.assertIn("two farms tried it", self.brief(result))
        plan = self.planned(stages)
        self.assert_refused(ValidationError, lambda: self.submit(result, plan), "is not answered")
        plan["phases"][1]["criteria"].append({"id": "P2-AC2", "text": "two farms tried it", "origin": "source"})
        plan["coverage"] = [{"requirement": f"{farms}: the farms", "phase": "P2", "criteria": ["P2-AC2"]}]
        plan["assumptions"] = [f"{notes}: filing the notes is no work of its own"]
        checked = self.submit(result, plan)
        self.assertEqual(checked.action["action"], "PLAN_REVIEW")
        full = scripted.plan_review(checked.action["inputs"])
        self.assertIn(notes, str(full["gaps"]))  # nothing proves it: the check says so, and the Planner corrects it
        generic = {**full, "verdict": "PASS", "gaps": [], "coverage": [
            row for row in full["coverage"] if row["status"] == "covered"]}
        self.assert_refused(ValidationError, lambda: self.submit(checked, generic), f"the requirement {notes} is missing")

    def test_prose_is_named_by_the_check_and_only_the_owner_makes_a_phase_of_it(self) -> None:
        text = ("# Plan\n\n## Background\n\nWe sell plants.\n\n## Phase 1: Discovery\n\nDone when:\n- a\n\n## Harvest week\n\n"
                "Two farms try it out.\n\n## Phase 2: Launch\n\nDone when:\n- c\n\n## Risks\n\n- rain\n")
        result = self.say(self.supplied(text), "right")
        self.assertEqual(result.action["action"], "PLAN", result.action)
        self.assertIn("(4) ## Harvest week; (5) Two farms try it out.; (6) ## Risks", self.brief(result))
        plan = self.planned(result.action["inputs"]["stages"])
        checked = self.submit(result, plan)  # the Planner need not answer it
        self.assertIn("section the module read as text", self.brief(checked))
        full = scripted.plan_review(checked.action["inputs"])
        row, = [row for row in full["coverage"] if row["status"] == "none"]
        self.assertTrue(row["requirement"].startswith("U1: outside the phases the plan says: (1) # Plan; (2) ## Background"))
        generic = {**full, "coverage": [row for row in full["coverage"] if row["status"] != "none"]}
        self.assert_refused(ValidationError, lambda: self.submit(checked, generic), "the text outside the phases U1 is missing")
        silent = copy.deepcopy(full)
        next(row for row in silent["coverage"] if row["status"] == "none")["note"] = " "
        self.assert_refused(ValidationError, lambda: self.submit(checked, silent), "with a note that says why")
        # The check may say that it is a phase. The Planner adds none by itself: it names the line and the owner decides.
        gap = {"id": "G1", "requirement": "U1: Harvest week", "problem": "it is work", "correction": "a phase of its own"}
        rows = [{**row, "status": "gap", "note": None} if row["requirement"].startswith("U1:") else row
                for row in full["coverage"]]
        result = self.submit(checked, {**full, "verdict": "GAPS", "gaps": [gap], "coverage": rows})
        self.assertEqual(result.action["action"], "PLAN")
        more = copy.deepcopy(plan)
        more["phases"].insert(1, {"id": "Harvest", "title": "Harvest week", "result": "r", "boundaries": "b",
                                  "criteria": [{"id": "Harvest-AC1", "text": "two farms tried it"}]})
        self.assert_refused(ValidationError, lambda: self.submit(result, more), "return a question with phase_line")
        self.assertIn('"phase_line"', self.brief(result))
        question = {"id": "Q1", "text": "Is it a phase?", "reason": "it is work", "phase_line": 12}
        for bad, why in ((13, "says nothing"), (7, "is the title of a phase already"), (0, "expected the number"), ("12", "expected the number")):
            self.assert_refused(ValidationError, lambda bad=bad: self.submit(result, {"questions": [{**question, "phase_line": bad}]}), why)
        for choice in ("keep", "right"):
            with self.subTest(choice=choice):
                again = self.submit(result, {"questions": [question]})
                shown = self.asked(again)["text"]
                self.assertIn("The Planner thinks that a phase begins at line 12", shown)
                self.assertIn('Phase 2 (line 12): "Harvest week"', shown)
                result = self.say(again, choice)
                self.assertEqual([stage["title"] for stage in result.action["inputs"]["stages"]],
                                 ["Discovery", "Launch"] if choice == "keep" else ["Discovery", "Harvest week", "Launch"])
        plan = self.planned(result.action["inputs"]["stages"])
        self.assert_refused(ValidationError, lambda: self.submit(result, {**plan, "phases": [plan["phases"][0], plan["phases"][2]]}),
                            "the plan does not")
        self.assertEqual(self.submit(result, plan).action["action"], "PLAN_REVIEW")

    #: Tables and lists of phases that a number, a state or bold words stand beside, with every name in its own place.
    NAMED = {
        "name before phase": "| Name | Phase | Acceptance |\n|---|---|---|\n| Discovery | 1 | c0 |\n| Barn rehearsal | {} | c1 |\n"
                             "| Launch | 3 | c2 |\n",
        "state between": "| Name | Status | Phase | Acceptance |\n|---|---|---|---|\n| Discovery | open | 1 | c0 |\n"
                         "| Barn rehearsal | open | {} | c1 |\n| Launch | open | 3 | c2 |\n",
        "task before phase": "| Task | Phase | Done when |\n|---|---|---|\n| Discovery | Phase 1 | c0 |\n| Barn rehearsal | {} | c1 |\n"
                             "| Launch | Phase 3 | c2 |\n",
        "number and task": "| # | Task | Done when |\n|---|---|---|\n| 1 | Discovery | c0 |\n| {} | Barn rehearsal | c1 |\n"
                           "| 3 | Launch | c2 |\n",
        "order and name": "| Order | Name | Done when |\n|---|---|---|\n| 1 | Discovery | c0 |\n| {} | Barn rehearsal | c1 |\n"
                          "| 3 | Launch | c2 |\n",
        "bold numbers": "**1. Discovery**\n\nDone when:\n- c0\n\n**2. Barn rehearsal**\n\nDone when:\n- c1\n\n**3. Launch**\n\n"
                        "Done when:\n- c2\n",
        "numbered bold items": "1. **Discovery**\n   - Done when: c0\n2. **Barn rehearsal**\n   - Done when: c1\n3. **Launch**\n"
                               "   - Done when: c2\n",
        "below Phases": "## Phases\n\n### Discovery\n\nDone when:\n- c0\n\n### Barn rehearsal\n\nDone when:\n- c1\n\n### Launch\n\n"
                        "Done when:\n- c2\n",
    }

    def test_every_name_of_a_plan_file_is_asked_about_once(self) -> None:
        for form, text in self.NAMED.items():
            for cell in ("", "2") if "{}" in text else ("",):
                with self.subTest(form=form, cell=cell):
                    self.setUp()
                    result = self.submit(self.supplied("# Plan\n\n" + text.format(cell)), survey_payload())
                    question = self.asked(result)
                    self.assertIn("Barn rehearsal", question["text"])
                    self.assertIn(question["recommended"], ("right", None))
                    stages = self.say(result, "right").action["inputs"]["stages"]
                    self.assertEqual([stage["title"] for stage in stages], ["Discovery", "Barn rehearsal", "Launch"])
                    self.assertEqual([stage["criteria"] for stage in stages], [["c0"], ["c1"], ["c2"]])

    def test_a_table_of_times_doubles_no_phase(self) -> None:
        for names in (("Discovery (Week 1)", "Barn rehearsal (Week 2)", "Launch (Week 3)"),
                      ("Discovery - Week 1", "Barn rehearsal - Week 2", "Launch - Week 3"),
                      ("Discovery and interviews", "Barn rehearsal with growers", "Launch to the public")):
            heads = "".join(f"## Phase {n}: {name}\n\nDone when:\n- c{n}\n\n" for n, name in enumerate(names, 1))
            short = "| Phase | Duration |\n|---|---|\n| Discovery | 1 |\n| Barn rehearsal | 2 |\n| Launch | 1 |\n\n"
            weeks = "| Week | Phase |\n|---|---|\n| 1 | Discovery |\n| 2 | Barn rehearsal |\n| 3 | Launch |\n\n"
            for table in (short, weeks):
                for text in (f"# Plan\n\n{heads}## Timeline\n\n{table}", f"# Plan\n\n## Overview\n\n{table}{heads}"):
                    with self.subTest(text=text):
                        self.setUp()
                        self.assertEqual(self.asked(result := self.supplied(text))["recommended"], "right")
                        result = self.say(result, "right")
                        self.assertEqual([(stage["title"], stage["criteria"]) for stage in result.action["inputs"]["stages"]],
                                         [(name, [f"c{n}"]) for n, name in enumerate(names, 1)])
        self.setUp()
        result = self.supplied(f"# Plan\n\n{heads}## Timeline\n\n{short.replace('| Launch', '| Buffer | 1 |{0}| Launch'.format(chr(10)))}")
        question = self.asked(result)
        self.assertIn("Buffer", question["text"])
        self.assertEqual(question["recommended"], "right")  # it stands below "Timeline"

    def test_the_paragraph_in_a_gap_becomes_the_phase_it_names(self) -> None:
        result = self.supplied("Phase 1: Model. Store `bookings`.\n\nBarn `rehearsal`: Try it with growers. Done when none is lost.\n\n"
                               "Phase 3: Launch. Publish it.\n")
        question, = result.action["inputs"]["questions"]
        for part in ("Barn `rehearsal`: Try it with growers", "none is lost."):
            self.assertIn(part, question["text"])
        stages = self.say(result, "split", "right").action["inputs"]["stages"]
        self.assertEqual([stage["line"] for stage in stages], [1, 3, 5])
        self.assertIn("Try it with growers", stages[1]["title"])
        self.assertEqual(stages[1]["criteria"], ["none is lost."])  # and it is no criterion of the phase before
        self.assertEqual(stages[0]["criteria"], [])

    LOOSE = ("# Plan\n\n## Non-goals\n\n- Billing module\n\n| Phase | Name | Done when |\n|---|---|---|\n| 1 | Discovery | five talks |\n"
             "| | Barn rehearsal | two dry runs |\n| 2 | Launch | it is live |\n\n## Risks\n\n- Data loss\n- Late frost\n")

    def with_phases(self, result: Any, *more: tuple[int, str]) -> dict[str, Any]:
        """The plan of the stages with phases of these titles put in before the given places."""
        plan = self.planned(result.action["inputs"]["stages"])
        hard = [item for item in self.state()["detection"]["unread"] if item["kind"] == "criteria"]
        plan["assumptions"] = [f"{item['id']}: it is looked at" for item in hard]
        for number, (place, title) in enumerate(more):
            plan["phases"].insert(place, {"id": f"X{number}", "title": title, "result": "r", "boundaries": "b",
                                          "criteria": [{"id": f"X{number}-AC1", "text": "it works"}]})
        return plan

    def test_in_a_run_of_an_earlier_version_a_phase_of_the_source_is_added_whole_and_at_its_place(self) -> None:
        result = self.older(self.say(self.supplied(self.LOOSE), "right"), "Barn rehearsal", "")
        for bad, why in (
            ((1, "Barn rehearsal"), "the owner called it text"), ((0, "Billing module"), "leaves it out of the work"),
            ((2, "loss"), "no such stage"), ((0, "in no phase"), "no such stage"), ((0, "Plan"), "no such stage"),
            ((0, "Data loss"), "stands at line 15 of"),
        ):
            with self.subTest(title=bad[1]):
                self.assert_refused(ValidationError, lambda bad=bad: self.submit(result, self.with_phases(result, bad)), why)
        checked = self.submit(result, self.with_phases(result, (2, "Data loss"), (3, "Late frost")))
        row, = [item for item in checked.action["inputs"]["requirements"] if item["text"].startswith("Risks")]
        self.assertIn("the plan makes the phases X0, X1 of it", row["text"])
        self.assertEqual(self.events("plan_recorded")[-1]["from_source"]["X1"], {"entry": row["id"], "line": 16})
        full = scripted.plan_review(checked.action["inputs"])
        for item in full["coverage"]:
            if item["status"] == "gap":
                item.update(status="none", note="the owner said that it is text")
        shown = self.submit(checked, {**full, "verdict": "PASS", "gaps": []})
        self.assertEqual(shown.action["inputs"]["added_from_source"], [{"phase": "X0", "line": 15}, {"phase": "X1", "line": 16}])
        self.assertIn("Added from the supplied text (line 15)", shown.action["inputs"]["compact"])
        self.assertIn("Added from line 16 of the supplied text", Path(shown.action["inputs"]["plan_file"]).read_text("utf-8"))

    def test_in_a_run_of_an_earlier_version_only_a_yes_of_the_owner_makes_a_phase_of_it(self) -> None:
        for title, place in (("Barn rehearsal", 1), ("Billing module", 0), ("Seed count", 1)):  # the last one is only in a sentence
            for choice in ("yes", "no"):
                with self.subTest(title=title, choice=choice):
                    self.setUp()
                    text = self.LOOSE.replace("| Phase", "First comes the Seed count, on one day.\n\n| Phase", 1)
                    result = self.older(self.say(self.supplied(text), "right"), "Barn rehearsal")
                    result = self.answer(self.submit(result, {"questions": [{
                        "id": "Q1", "text": f"Is {title} a phase after all?", "reason": "the text names it", "options": [
                            {"id": "yes", "text": "Yes", "consequence": "a phase"},
                            {"id": "no", "text": "No", "consequence": "none"}]}]}), {"Q1": choice})
                    plan = self.with_phases(result, (place, title))
                    plan["coverage"] = [{"requirement": "Q1: answered", "phase": "X0", "criteria": ["X0-AC1"]}]
                    if choice == "yes":
                        self.assertEqual(self.submit(result, plan).action["action"], "PLAN_REVIEW")
                    else:
                        self.assert_refused(ValidationError, lambda: self.submit(result, plan), "stage X0")

    def test_text_outside_every_phase_is_answered_part_by_part(self) -> None:
        table = "| Phase | Done when |\n|---|---|\n| Phase {}: {} | c{} |\n\n"
        result = self.confirmed("# Plan\n\nGrowers wait for it.\n\n```\nmake barn\n```\n\n" + table.format(1, "Discovery", 1)
                               + "Then a barn rehearsal takes place.\n\n" + table.format(2, "Launch", 2) + "> Ana signs it off.\n")
        self.assertEqual(result.action["action"], "PLAN", result.action)
        checked = self.submit(result, self.planned(result.action["inputs"]["stages"]))
        rows = [item for item in checked.action["inputs"]["requirements"] if item.get("kind") == "outside"]
        self.assertEqual([item["text"] for item in rows], [
            "outside the phases the plan says: (1) # Plan; (2) Growers wait for it.; (3) make barn; (4) Then a barn rehearsal takes "
            "place.; (5) > Ana signs it off."])
        for row in rows:
            self.assertIn(row["text"], self.brief(result))
        full = scripted.plan_review(checked.action["inputs"])
        name = rows[0]["id"]
        place = next(number for number, item in enumerate(full["coverage"]) if item["requirement"].startswith(f"{name}:"))
        without = {**full, "coverage": [item for number, item in enumerate(full["coverage"]) if number != place]}
        self.assert_refused(ValidationError, lambda: self.submit(checked, without), f"text outside the phases {name} is missing")
        # One row for each part, or one row with a range: the notes count together.
        row = full["coverage"].pop(place)
        split = [{**row, "note": note} for note in ("(1) none: the reason", "(2) none: a command")]
        odd = {**full, "coverage": [*full["coverage"], *split]}
        self.assert_refused(ValidationError, lambda: self.submit(checked, odd), "not named: (3), (4), (5)")
        self.assertEqual(planreview._left_open("(1) x; (2)", 3), [3])
        for note in ("(1)…(3)", "1—3", "(1) through (3)", "1 bis 3", "(1) à (3)", "1..3", "1-3", "1 to 3"):
            self.assertEqual(planreview._left_open(f"{note}: none", 3), [], note)
        whole = {**full, "coverage": [*full["coverage"], *split, {**row, "note": "3 to 5: none, who signs"}]}
        self.assertEqual(self.submit(checked, whole).action["action"], "SHOW_PLAN")

    QUIET = ("## Phase 1: Discovery\n\n**Barn rehearsal:** we try it with growers.\n\n```\nmake barn\n```\n\nAcceptance criteria:\n"
             "- five interviews\n\n## Phase 2: Launch\n\nLook at it once.\n\nAcceptance criteria:\n- it is live\n")

    def test_the_text_of_a_phase_reaches_everybody_and_each_part_is_answered(self) -> None:
        self.push = False
        result = self.confirmed(self.QUIET, plan_only=False)
        self.assertEqual(result.action["action"], "PLAN", result.action)  # no question about it
        self.assertIn("**Barn rehearsal:** we try it with growers.", self.brief(result))
        checked = self.submit(result, self.planned(result.action["inputs"]["stages"]))
        rows = {item["id"]: item for item in checked.action["inputs"]["requirements"]}
        row, other = [item for item in rows.values() if item.get("kind") == "besides"]
        self.assertEqual((other["parts"], other["text"]), (1, "besides its title and criteria, phase P2 says: (1) Look at it once."))
        self.assertEqual((row["parts"], row["text"]), (2, "besides its title and criteria, phase P1 says: (1) **Barn rehearsal:** "
                                                          "we try it with growers.; (2) make barn"))
        self.assertIn("make barn", self.brief(checked))
        full = scripted.plan_review(checked.action["inputs"])
        place = next(number for number, item in enumerate(full["coverage"]) if item["requirement"].startswith(f"{row['id']}:"))
        without = {**full, "coverage": [item for number, item in enumerate(full["coverage"]) if number != place]}
        self.assert_refused(ValidationError, lambda: self.submit(checked, without), f"the text of a phase {row['id']} is missing")
        for note, left in ((None, "(1), (2)"), ("all of it is covered", "(1), (2)"), ("(2) none: how to run it; P1-AC1", "(1)")):
            odd = copy.deepcopy(full)
            odd["coverage"][place].update(status="covered", phase="P1", criteria=["P1-AC1"], note=note)
            self.assert_refused(ValidationError, lambda: self.submit(checked, odd), f"not named: {left}")
        full["coverage"][place]["note"] = "(1) P1-AC1; 2: none, it says how to run it"
        result = self.submit(self.submit(checked, full), {})
        while result.action["action"] == "ASK_OWNER":
            result = self.answer(result)
        self.assertEqual((result.action["action"], result.action["phase_id"]), ("IMPLEMENT", "P1"))
        for part in ("**Barn rehearsal:** we try it with growers.", "make barn"):
            self.assertIn(part, self.brief(result))

    def test_a_very_long_phase_says_what_is_left_out(self) -> None:
        lines = "".join(f"Line {number} of the text says a little about the barn.\n\n" for number in range(1200))
        result = self.confirmed(f"## Phase 1: A\n\n{lines}Done when:\n- a\n\n## Phase 2: B\n\nDone when:\n- b\n")
        text = result.action["inputs"]["stages"][0]["text"]
        self.assertLess(len(text), 21_000)
        shown = text.count("\n") + 1  # the text begins at line 3, and its last line says what is left out
        self.assertEqual(text.rpartition("\n")[2], f"[{2403 - shown} more lines of this phase, from line {shown + 2} to line "
                                                   "2404 of the supplied document, are not shown here]")
        entries = [item for item in self.state()["detection"]["unread"] if item["kind"] == "besides"]
        self.assertEqual([item["parts"] for item in entries], [60] * 20)  # every line of it is answered
        self.assertIn("(60) Line 1199 of the text", entries[-1]["text"])

    def test_steps_that_count_anew_under_each_task_are_parts_of_the_tasks(self) -> None:
        steps = "".join(f"- [ ] **Step {n}: {what}**\n\n" for n, what in enumerate(("Write the failing test", "Run it", "Commit"), 1))
        for word, advice in (("Task {}: ", "phases"), ("{}. ", "phases"), ("", "text")):
            for body in (steps, steps.replace("- [ ] **Step", "#### Step").replace("**", "")):
                with self.subTest(word=word, body=body[:12]):
                    self.setUp()
                    text = "# Plan\n\n**Goal:** a store\n\n" + "".join(
                        f"### {word.format(number)}{name}\n\n{body}" for number, name in enumerate(("Store", "Barn rehearsal", "Page"), 1))
                    result = self.submit(self.supplied(text), survey_payload())
                    question = self.asked(result)
                    self.assertEqual(question["recommended"], None if advice == "phases" else advice)
                    stages = self.say(result, "right").action["inputs"]["stages"]
                    self.assertEqual(len(stages), 3)
                    self.assertIn("Barn rehearsal", stages[1]["title"])
                    self.assertIn("Write the failing test", stages[1]["text"])

    def test_two_values_that_are_masked_stay_two_criteria(self) -> None:
        text = ("## Phase 1: Login\n\nAcceptance criteria:\n- Entered with password: same12345\n- Entered with password: other12345\n\n"
                "## Phase 2: Launch\n\nAcceptance criteria:\n- it is live\n")
        result = self.supplied(text)
        self.assertIn('"Entered with password: [redacted 2]"', self.asked(result)["text"])
        self.assertIn("is not stored in the run or put into a brief", result.action["inputs"]["masked_notice"])
        result = self.say(result, "right")
        self.assertEqual(result.action["inputs"]["stages"][0]["criteria"],
                         ["Entered with password: [redacted 1]", "Entered with password: [redacted 2]"])
        self.assertIn("[redacted 2]", self.brief(result))
        self.assertNotIn("other12345", self.brief(result))

    def test_a_plan_file_that_marks_nothing_has_its_parts_named_by_the_check(self) -> None:
        text = "# Booking tool\n\n## Data model\n\nCreate it.\n\n## Barn rehearsal\n\nRun it with growers.\n\n## Launch\n\nPublish.\n"
        result = self.submit(self.supplied(text), survey_payload())
        self.assertIsNone(self.asked(result)["recommended"])  # three headings of one form: only the owner knows
        result = self.say(result, "text")
        self.assertEqual((result.action["action"], self.state()["mode"]), ("PLAN", "GOAL"))
        self.assertIn("(4) ## Barn rehearsal; (5) Run it with growers.", self.brief(result))
        plan = self.planned([{"id": "P1", "title": "The tool", "criteria": []}])
        plan["phases"][0]["criteria"][0]["origin"] = "added"
        answered = [item for item in self.state()["questions"] if item["status"] == "resolved" and item["kind"] == "product"]
        plan["coverage"] = [{"requirement": f"{item['id']}: yes", "phase": "P1", "criteria": ["P1-AC1"]} for item in answered]
        checked = self.submit(result, plan)
        self.assertEqual(checked.action["action"], "PLAN_REVIEW")
        full = scripted.plan_review(checked.action["inputs"])
        generic = {**full, "verdict": "PASS", "gaps": [], "coverage": [
            row for row in full["coverage"] if "Barn rehearsal" not in row["requirement"]]}
        self.assert_refused(ValidationError, lambda: self.submit(checked, generic), "text outside the phases U")

    def test_a_generated_plan_gets_it_as_input_without_a_question(self) -> None:
        result = self.supplied(plan_text(FIELD), plan_mode="generated")
        self.assertEqual((result.action["action"], self.state()["mode"]), ("SURVEY", "GOAL"))
        self.assertEqual([stage["title"] for stage in self.state()["detection"]["stages"]], ["Discovery", FIELD, "Launch"])
        result = self.answer(self.submit(result, survey_payload()))
        self.assertIn("criterion: two farms tried it", self.brief(result))

    def test_the_four_stages_in_every_form(self) -> None:
        names = ["Discovery", "Design", "User testing", "Launch"]
        table = "| Stage | Result |\n|---|---|\n" + "".join(f"| {name} | r{n} |\n" for n, name in enumerate(names))
        full = "| Stage | Done when |\n|---|---|\n" + "".join(f"| {name} | c{n} |\n" for n, name in enumerate(names))
        bare = "".join(f"## {name}\nText {n}.\n" for n, name in enumerate(names))
        heads = "".join(f"## {name}\nDone when:\n- c{n}\n" for n, name in enumerate(names))
        for text, asks in (
            (table, [None, "right"]), (full, ["right"]), (bare, [None, "right"]), (heads, ["right"]),
            (heads.replace("## Discovery", "## Phase 1: Discovery").replace("## Launch", "## Final phase: Launch"), ["split", "right"]),
        ):
            with self.subTest(text=text):
                self.setUp()
                result = self.supplied(text)
                if result.action["action"] == "SURVEY":
                    result = self.submit(result, survey_payload())
                self.assertEqual(self.asked(result)["recommended"], asks[0])
                result = self.say(result, *filter(None, asks))
                stages = result.action["inputs"]["stages"]
                self.assertEqual([stage["title"] for stage in stages], names)
                if "c0" in text:
                    self.assertEqual([stage["criteria"] for stage in stages], [["c0"], ["c1"], ["c2"], ["c3"]])
                else:
                    self.assertIn("0", stages[0]["text"])  # what the source says instead reaches the Planner
                    self.assertIn(stages[3]["text"], self.brief(result))

    def test_a_table_with_missing_cells(self) -> None:
        result = self.supplied("| # | Phase | Done when |\n|---|---|---|\n| 1 | Discovery | a |\n| 2 | Trial | |\n"
                               "| 3 | | c |\n| 4 | Launch | d |\n")
        question = self.asked(result)
        for part in ("line 5", "| 3 | | c |", 'its criterion "c"'):
            self.assertIn(part, question["text"])
        result = self.say(result, "split", "right")
        self.assertEqual([stage["id"] for stage in result.action["inputs"]["stages"]], ["P1", "P2", "P3", "P4"])
        self.assertIn("the row '2' says nothing for 'Done when'", self.brief(result))
        plan = self.planned(result.action["inputs"]["stages"])
        checked = self.submit(result, plan)
        review = scripted.plan_review(checked.action["inputs"])
        generic = {**review, "coverage": [row for row in review["coverage"] if row["status"] != "none"]}
        self.assert_refused(ValidationError, lambda: self.submit(checked, generic), "the missing cell")

    def test_many_sections_share_one_question(self) -> None:
        text = "## Phase 1: A\n- a\n" + "".join(f"## Trial {n}\n- t{n}\n" for n in range(12)) + "## Phase 2: B\n- b\n"
        question = self.asked(result := self.supplied(text))
        for number in range(12):
            self.assertIn(f"## Trial {number}", question["text"])
        self.assertEqual((question["recommended"], [option["id"] for option in question["options"]]), (None, ["right", "text"]))
        result = self.say(result, "phase: " + ", ".join(str(3 + 2 * number) for number in range(12)), "right")
        self.assertEqual(len(result.action["inputs"]["stages"]), 14)
        self.assertEqual(result.action["inputs"]["stages"][-1]["id"], "P2")

    def test_two_sections_are_answered_one_by_one(self) -> None:
        text = plan_text(FIELD).replace("## Final", "## Materials\n\n- soil\n\n## Final")
        result = self.supplied(text)
        self.asked(result)
        result = self.say(result, "phase: 12", "right")
        self.assertEqual([stage["title"] for stage in result.action["inputs"]["stages"]], ["Discovery", FIELD, "Launch"])
        self.assertIn("(4) ## Materials; (5) - soil", str(self.state()["detection"]["unread"]))


if __name__ == "__main__":
    unittest.main()
