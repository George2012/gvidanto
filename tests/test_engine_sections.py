"""A phase of a supplied plan that no rule reads: it is asked about before the plan, and nobody loses it (F07).

The two plans of the first class are the ones the owner named: a middle phase
in another language, and one whose name is in no list of words.
"""

from __future__ import annotations

import copy
import unittest
from pathlib import Path
from typing import Any

import _support  # noqa: F401
from _engine_support import Scenario, real_git, setUpModule, survey_payload, write  # noqa: F401

from gvidanto import briefs, scripted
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
        self.assertEqual(result.action["action"], "ASK_OWNER", result.action)
        question, = [item for item in result.action["inputs"]["questions"] if item["id"].startswith("M-section")]
        return question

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
                    self.assertEqual(question["recommended"], "phase")
                    result = self.answer(result, {"M-section-1": "phase"})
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
        result = self.answer(self.supplied(plan_text(FIELD), plan_only=False), {"M-section-1": "phase"})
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
                if result.action["action"] == "ASK_OWNER":
                    self.assertIn(STRANGE, str(result.action["inputs"]["questions"]))
                    continue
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
        self.assertIn("number 2", question["text"])
        self.assertEqual(question["recommended"], "text")
        result = self.answer(result, {"M-section-1": "text"})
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
                question, = [item for item in result.action["inputs"]["questions"] if item["id"] == "M-stages"]
                self.assertEqual(question["recommended"], "phases")
                result = self.answer(result, {"M-stages": "phases"})
                self.assertEqual([stage["criteria"] for stage in result.action["inputs"]["stages"]], [["c0"], ["c1"], ["c2"]])
                self.assertIn("Background: We sell.", self.brief(result))

    def test_a_table_about_files_does_not_hide_the_phases(self) -> None:
        body = "\n\nBuild it.\n\n**Acceptance criteria**\n\n- [ ] {} works\n\n"
        result = self.supplied("# Export\n\n## Architecture\n\n| Part | Job |\n|---|---|\n| csv.py | writes |\n\n## Phases\n\n" + "".join(
            f"### Phase {number}: {name}{body.format(name)}" for number, name in enumerate(("Model", "Writer", "Command"), 1)))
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
                    question, = result.action["inputs"]["questions"]
                    self.assertIn(f'"{name}"', question["text"])  # as the owner reads it, and not as "?????"
                    self.assertIn("two dry runs", question["text"])
                    result = self.answer(result, {"M-stages": "phases"})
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
                question, = [item for item in result.action["inputs"]["questions"] if item["id"] == "M-stages"]
                for title in titles:
                    self.assertIn(title, question["text"])
                self.assertEqual(question["recommended"], "phases")
                result = self.answer(result, {"M-stages": "phases"})
                self.assertEqual([stage["title"] for stage in result.action["inputs"]["stages"]], titles)

    def test_a_gap_shows_what_stands_in_it(self) -> None:
        result = self.supplied("## Phase 1: Discovery\n\nLook.\n\nafter that comes the barn rehearsal, with its own sign-off:\n\n"
                               "- two dry runs\n\n## Phase 3: Launch\n\nGo.\n")
        question = self.asked(result)
        for part in ("number 2", "after that comes the barn rehearsal"):
            self.assertIn(part, question["text"])
        self.assertEqual(question["recommended"], "phase")
        result = self.answer(result, {"M-section-1": "phase"})
        self.assertEqual([stage["id"] for stage in result.action["inputs"]["stages"]], ["P1", "P2", "P3"])
        self.assertIn("barn rehearsal", self.brief(result))

    def test_as_text_its_criteria_have_to_be_answered(self) -> None:
        result = self.answer(self.supplied(plan_text(STRANGE, "Phase 2: Launch")), {"M-section-1": "text"})
        stages = result.action["inputs"]["stages"]
        self.assertEqual([stage["title"] for stage in stages], ["Discovery", "Launch"])
        entries = {item["id"]: item for item in self.state()["detection"]["unread"]}
        self.assertEqual([(name, item["text"]) for name, item in entries.items() if item["kind"] == "criteria"], [
            ("U3", f"{STRANGE}: two farms tried it"), ("U4", f"{STRANGE}: the notes are filed")])
        self.assertIn("two farms tried it", self.brief(result))
        plan = self.planned(stages)
        self.assert_refused(ValidationError, lambda: self.submit(result, plan), "is not answered")
        plan["phases"][1]["criteria"].append({"id": "P2-AC2", "text": "two farms tried it", "origin": "source"})
        plan["coverage"] = [{"requirement": "U3: the farms", "phase": "P2", "criteria": ["P2-AC2"]}]
        plan["assumptions"] = ["U4: filing the notes is no work of its own"]
        checked = self.submit(result, plan)
        self.assertEqual(checked.action["action"], "PLAN_REVIEW")
        full = scripted.plan_review(checked.action["inputs"])
        self.assertIn("U4", str(full["gaps"]))  # nothing proves it: the check says so, and the Planner corrects it
        generic = {**full, "verdict": "PASS", "gaps": [], "coverage": [
            row for row in full["coverage"] if row["status"] == "covered"]}
        self.assert_refused(ValidationError, lambda: self.submit(checked, generic), "the requirement U4 is missing")

    def test_prose_raises_no_question_and_has_to_be_named_by_the_check(self) -> None:
        text = ("# Plan\n\n## Background\n\nWe sell plants.\n\n## Phase 1: Discovery\n\nDone when:\n- a\n\n## Harvest week\n\n"
                "Two farms try it out.\n\n## Phase 2: Launch\n\nDone when:\n- c\n\n## Risks\n\n- rain\n")
        result = self.supplied(text)
        self.assertEqual(result.action["action"], "PLAN", result.action)
        self.assertIn("Harvest week: Two farms try it out.", self.brief(result))
        plan = self.planned(result.action["inputs"]["stages"])
        checked = self.submit(result, plan)  # the Planner need not answer it
        self.assertIn("section the module read as text", self.brief(checked))
        full = scripted.plan_review(checked.action["inputs"])
        self.assertEqual([row["requirement"].split(":")[1].strip() for row in full["coverage"] if row["status"] == "none"],
                         ["above the phases", "Background", "Harvest week", "Risks"])
        generic = {**full, "coverage": [row for row in full["coverage"] if row["status"] != "none"]}
        self.assert_refused(ValidationError, lambda: self.submit(checked, generic), "the part of the text in no phase U1 is missing")
        silent = copy.deepcopy(full)
        next(row for row in silent["coverage"] if row["status"] == "none")["note"] = " "
        self.assert_refused(ValidationError, lambda: self.submit(checked, silent), "with a note that says why")
        # The check may say that it is a phase, and the Planner then adds it under its own name only.
        gap = {"id": "G1", "requirement": "U3: Harvest week", "problem": "it is work", "correction": "a phase of its own"}
        rows = [{**row, "status": "gap", "note": None} if row["requirement"].startswith("U3:") else row
                for row in full["coverage"]]
        result = self.submit(checked, {**full, "verdict": "GAPS", "gaps": [gap], "coverage": rows})
        self.assertEqual(result.action["action"], "PLAN")
        more = copy.deepcopy(plan)
        more["phases"].insert(1, {"id": "Harvest", "title": "Harvest week", "result": "r", "boundaries": "b",
                                  "criteria": [{"id": "Harvest-AC1", "text": "two farms tried it"}]})
        other = copy.deepcopy(more)
        other["phases"][1]["title"] = "Party"
        self.assert_refused(ValidationError, lambda: self.submit(result, other), "the supplied plan has no such stage")
        late = copy.deepcopy(more)
        late["phases"].append(late["phases"].pop(1))
        self.assert_refused(ValidationError, lambda: self.submit(result, late), "stands at line 12 of the supplied text")
        self.assertEqual(self.submit(result, more).action["action"], "PLAN_REVIEW")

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
                    question, = [item for item in result.action["inputs"]["questions"] if item["id"].startswith("M-")]
                    self.assertIn("Barn rehearsal", question["text"])
                    self.assertEqual(question["recommended"], "phases")
                    stages = self.answer(result, {"M-stages": "phases"}).action["inputs"]["stages"]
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
                        result = self.supplied(text)
                        self.assertEqual(result.action["action"], "PLAN", result.action)
                        self.assertEqual([(stage["title"], stage["criteria"]) for stage in result.action["inputs"]["stages"]],
                                         [(name, [f"c{n}"]) for n, name in enumerate(names, 1)])
        self.setUp()
        result = self.supplied(f"# Plan\n\n{heads}## Timeline\n\n{short.replace('| Launch', '| Buffer | 1 |{0}| Launch'.format(chr(10)))}")
        question, = result.action["inputs"]["questions"]
        self.assertIn("Buffer", question["text"])
        self.assertEqual(question["recommended"], "text")

    def test_the_paragraph_in_a_gap_becomes_the_phase_it_names(self) -> None:
        result = self.supplied("Phase 1: Model. Store `bookings`.\n\nBarn `rehearsal`: Try it with growers. Done when none is lost.\n\n"
                               "Phase 3: Launch. Publish it.\n")
        question, = result.action["inputs"]["questions"]
        self.assertIn("Barn `rehearsal`: Try it with growers. Done when none is lost.", question["text"])
        stages = self.answer(result, {question["id"]: question["recommended"]}).action["inputs"]["stages"]
        self.assertEqual([stage["line"] for stage in stages], [1, 3, 5])
        self.assertIn("Try it with growers. Done when none is lost.", stages[1]["title"])

    def test_a_wrong_answer_costs_nothing_that_cannot_be_repaired(self) -> None:
        # The owner says "text" about a row that is a phase: the check names it, and the Planner adds it at its place.
        result = self.supplied("# Plan\n\n| Phase | Name | Done when |\n|---|---|---|\n| 1 | Discovery | five talks |\n"
                               "| | Barn rehearsal | two dry runs |\n| 2 | Launch | it is live |\n")
        result = self.answer(result, {"M-stages": "text"})
        stages = result.action["inputs"]["stages"]
        self.assertEqual([stage["title"] for stage in stages], ["Discovery", "Launch"])
        self.assertIn("Barn rehearsal", self.brief(result))
        plan = self.planned(stages)
        entry = next(item for item in self.state()["detection"]["unread"] if "Barn rehearsal" in item["text"])
        plan["assumptions"] = [f"{entry['id']}: the row is a phase of its own"]
        extra = {"id": "Barn", "title": "Barn rehearsal", "result": "r", "boundaries": "b",
                 "criteria": [{"id": "Barn-AC1", "text": "two dry runs"}]}
        plan["phases"].insert(1, extra)
        checked = self.submit(result, plan)
        row, = [item for item in checked.action["inputs"]["requirements"] if item["id"] == entry["id"]]
        self.assertIn("the plan makes the phase Barn of it", row["text"])
        event = self.events("plan_recorded")[-1]
        self.assertEqual(event["from_source"], {"Barn": entry["id"]})

    def test_a_plan_file_that_marks_nothing_has_its_parts_named_by_the_check(self) -> None:
        text = "# Booking tool\n\n## Data model\n\nCreate it.\n\n## Barn rehearsal\n\nRun it with growers.\n\n## Launch\n\nPublish.\n"
        result = self.answer(self.submit(self.supplied(text), survey_payload()))
        self.assertEqual((result.action["action"], self.state()["mode"]), ("PLAN", "GOAL"))
        self.assertIn("in no phase: Barn rehearsal", self.brief(result))
        plan = self.planned([{"id": "P1", "title": "The tool", "criteria": []}])
        plan["phases"][0]["criteria"][0]["origin"] = "added"
        answered = [item for item in self.state()["questions"] if item["status"] == "resolved" and item["kind"] == "product"]
        plan["coverage"] = [{"requirement": f"{item['id']}: yes", "phase": "P1", "criteria": ["P1-AC1"]} for item in answered]
        checked = self.submit(result, plan)
        self.assertEqual(checked.action["action"], "PLAN_REVIEW")
        full = scripted.plan_review(checked.action["inputs"])
        generic = {**full, "verdict": "PASS", "gaps": [], "coverage": [
            row for row in full["coverage"] if "Barn rehearsal" not in row["requirement"]]}
        self.assert_refused(ValidationError, lambda: self.submit(checked, generic), "the part of the text in no phase U")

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
            (table, 0), (full, 0), (bare, 1), (heads, 1),
            (heads.replace("## Discovery", "## Phase 1: Discovery").replace("## Launch", "## Final phase: Launch"), 2),
        ):
            with self.subTest(text=text):
                self.setUp()
                result = self.supplied(text)
                if result.action["action"] == "SURVEY":
                    result = self.submit(result, survey_payload())
                asked = [item for item in result.action["inputs"].get("questions", []) if item["id"].startswith("M-")]
                self.assertEqual(len(asked), asks)
                if asked:
                    result = self.answer(result, {item["id"]: item["options"][0]["id"] for item in asked})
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
        question, = result.action["inputs"]["questions"]
        for part in ("line 5", '"3" without a name', '"c"'):
            self.assertIn(part, question["text"])
        result = self.answer(result, {"M-stages": "phases"})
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
        self.assertIn("12 sections", question["text"])
        result = self.answer(result, {"M-section-1": "phase"})
        self.assertEqual(len(result.action["inputs"]["stages"]), 14)
        self.assertEqual(result.action["inputs"]["stages"][-1]["id"], "P2")

    def test_two_sections_are_answered_one_by_one(self) -> None:
        text = plan_text(FIELD).replace("## Final", "## Materials\n\n- soil\n\n## Final")
        result = self.supplied(text)
        self.assertEqual([item["id"] for item in result.action["inputs"]["questions"]], ["M-section-1", "M-section-2"])
        result = self.answer(result, {"M-section-1": "phase", "M-section-2": "text"})
        self.assertEqual([stage["title"] for stage in result.action["inputs"]["stages"]], ["Discovery", FIELD, "Launch"])
        self.assertIn("Materials: - soil", str(self.state()["detection"]["unread"]))


if __name__ == "__main__":
    unittest.main()
