"""The plan of a run: how it is read, checked by an independent agent, changed, and what its phases have to show."""

from __future__ import annotations

import copy
import json
import unittest
from typing import Any

import _support  # noqa: F401
from _engine_support import (
    APP,
    BYE,
    BYE_TEST,
    CHECK,
    PLAN_FILE,
    FakeSettings,
    Scenario,
    before_schema_9,
    plan_payload,
    real_git,
    report,
    setUpModule,  # noqa: F401
    source_plan_payload,
    survey_payload,
    two_phase_plan,
    write,
)

from gvidanto import planchange, scripted
from gvidanto.errors import ApprovalNeeded, SourceMissing, StaleRevision, StateError, ValidationError
from gvidanto.state import validate_state

SPEC = "# Export\n\nThe report gets an export.\nIt must also work offline.\n"
UNSURE = PLAN_FILE + "\n**Phase 3: Launch**\n\nDone when:\n- the page is online\n"


class PlanScenario(Scenario):
    check_plans = False

    def gaps(self, result: Any, names: tuple[str, ...] = ("G1",)) -> dict[str, Any]:
        found = scripted.plan_review(result.action["inputs"])
        found.update(verdict="GAPS", gaps=[{"id": name, "requirement": f"offline {name}", "problem": "no criterion",
                                            "correction": "add one"} for name in names])
        return found

    def settle_gaps(self, result: Any, **outcomes: str) -> dict[str, Any]:
        inputs = result.action["inputs"]
        return {"project_id": inputs["project_id"], "plan_version": inputs["plan_version"],
                "results": [{"gap": gap, "outcome": outcome, "explanation": "read in the request"}
                            for gap, outcome in outcomes.items()]}

    def commit_plan(self, text: str, name: str = "docs/plan.md") -> None:
        write(self.project / name, text)
        real_git(self.project, "add", name)
        real_git(self.project, "-c", "user.name=A", "-c", "user.email=a@example.invalid", "commit", "--quiet", "-m", "plan")


class CheckTest(PlanScenario):
    """PLANS: an independent agent maps every requirement before the plan is shown."""

    def to_check(self) -> Any:
        result = self.submit(self.to_plan(), plan_payload())
        self.assertEqual((result.action["action"], result.role), ("PLAN_REVIEW", "reviewer"))
        return result

    def test_a_covered_plan_is_shown_and_the_run_starts_without_another_approval(self) -> None:
        result = self.to_check()
        inputs = result.action["inputs"]
        self.assertEqual((inputs["agent"], inputs["fresh_context"], inputs["action_id"]),
                         ("gvidanto:reviewer", True, "plan-check-v1"))
        with open(inputs["brief_file"], encoding="utf-8") as handle:
            brief = handle.read()
        for part in ("You did not write this plan", '"P1-AC1"', "is a claim of its author", "Files of the target branch"):
            self.assertIn(part, brief)
        shown = self.submit(result, scripted.plan_review(inputs))
        self.assertEqual(shown.action["action"], "SHOW_PLAN")
        self.assertEqual(self.submit(shown, {}).action["action"], "IMPLEMENT")
        state = self.state()
        self.assertEqual([(item["version"], item["actor"], item["approval"]) for item in state["planning"]["versions"]],
                         [(1, "planner", None)])
        self.assertEqual(state["planning"]["reviews"][0]["verdict"], "PASS")
        text = (self.root / "projects" / state["project_id"] / "PLAN.md").read_text(encoding="utf-8")
        self.assertIn("## Independent check of the plan", text)
        self.assertIn("## Versions of the plan", text)

    def test_two_corrections_then_the_expert_then_the_owner(self) -> None:
        result = self.to_check()
        for version in (1, 2):
            result = self.submit(result, self.gaps(result))
            self.assertEqual((result.action["action"], result.action["inputs"]["action_id"]),
                             ("PLAN", f"plan-v{version + 1}-r1"))
            with open(result.action["inputs"]["brief_file"], encoding="utf-8") as handle:
                brief = handle.read()
            self.assertIn("## Correct this plan", brief)
            self.assertIn("offline G1", brief)
            result = self.submit(result, plan_payload(assumptions=[f"correction {version}"]))
            self.assertEqual(result.action["action"], "PLAN_REVIEW")
        result = self.submit(result, self.gaps(result, ("G1", "G2")))
        self.assertEqual((result.action["action"], result.role), ("PLAN_DISPUTE", "expert"))
        self.assert_refused(ValidationError, lambda: self.submit(result, self.settle_gaps(result, G1="upheld")),
                            "expected a result for each open gap")
        asked = self.submit(result, self.settle_gaps(result, G1="upheld", G2="rejected"))
        self.assertEqual(asked.action["action"], "ASK_OWNER")
        question, = asked.action["inputs"]["questions"]
        self.assertEqual((question["id"], [item["id"] for item in question["options"]]), ("M-gaps-1", ["correct", "accept"]))
        self.assertIn("offline G1", question["text"])
        self.assertNotIn("offline G2", question["text"])
        words = {"answers": [{"id": "M-gaps-1", "text": "do something", "quote": "do something"}]}
        self.assert_refused(ValidationError, lambda: self.submit(asked, words), "decided by its choice correct or accept")
        shown = self.answer(asked, {"M-gaps-1": "accept"})
        self.assertEqual(shown.action["action"], "SHOW_PLAN")
        state = self.state()
        self.assertEqual([item["actor"] for item in state["planning"]["versions"]], ["planner"] * 3 + ["owner"])
        self.assertIn("accepted by the owner as not covered", state["plan"]["excluded"][-1])
        self.assertEqual(self.submit(shown, {}).action["action"], "IMPLEMENT")

    def test_the_owner_orders_one_more_correction_and_the_expert_may_reject_every_gap(self) -> None:
        result = self.to_check()
        for _ in range(2):
            result = self.submit(self.submit(result, self.gaps(result)), plan_payload())
        result = self.submit(result, self.gaps(result))
        asked = self.submit(result, self.settle_gaps(result, G1="inconclusive"))
        result = self.answer(asked, {"M-gaps-1": "correct"})
        self.assertEqual(result.action["action"], "PLAN")
        result = self.submit(result, plan_payload())
        result = self.submit(result, self.gaps(result))
        self.assertEqual(result.action["action"], "PLAN_DISPUTE")  # no further round without the owner
        self.assertEqual(self.submit(result, self.settle_gaps(result, G1="rejected")).action["action"], "SHOW_PLAN")

    def test_a_correction_may_ask_the_owner_and_comes_back_to_the_plan(self) -> None:
        result = self.to_check()
        result = self.submit(result, self.gaps(result))
        question = {"id": "Q5", "text": "Offline too?", "reason": "the request does not say"}
        asked = self.submit(result, {"questions": [question]})
        self.assertEqual(asked.action["action"], "ASK_OWNER")
        self.assertEqual(self.answer(asked).action["action"], "PLAN")

    def test_a_report_that_does_not_fit_changes_nothing(self) -> None:
        result = self.to_check()
        good = scripted.plan_review(result.action["inputs"])
        for change, part in (
            (lambda found: found.update(plan_version=2), "report.plan_version"),
            (lambda found: found.update(verdict="GAPS"), "GAPS names at least one gap"),
            (lambda found: found["coverage"][0].update(status="gap", phase=None, criteria=[], checks=[]), "PASS does not go"),
            (lambda found: found["coverage"][0].update(criteria=["P1-AC9"]), "is not a criterion"),
            (lambda found: found["coverage"].pop(0), "the answer to Q1 is missing"),
            (lambda found: found.update(extra=1), "expected exactly"),
            (lambda found: found["coverage"][0].update(status="excluded", note=None), "only an answer of the owner excludes"),
        ):
            with self.subTest(part=part):
                odd = copy.deepcopy(good)
                change(odd)
                self.assert_refused(ValidationError, lambda: self.submit(result, odd), part)

    def test_the_check_can_be_switched_off(self) -> None:
        self.settings = FakeSettings({"plan.review": False})
        self.assertEqual(self.submit(self.to_plan(), plan_payload()).action["action"], "SHOW_PLAN")
        self.assertEqual(self.state()["planning"]["reviews"], [])


class ReadingTest(PlanScenario):
    """F07, F12 and the plan modes at a start."""

    def test_the_planner_reads_an_unmarked_specification_before_the_survey(self) -> None:
        self.commit_plan(SPEC, "docs/spec.md")
        result = self.start("Carry out docs/spec.md", plan_file="docs/spec.md")
        self.assertEqual(result.action["action"], "SURVEY")
        with open(result.action["inputs"]["brief_file"], encoding="utf-8") as handle:
            brief = handle.read()
        stored = self.root / "projects" / "demo-1" / "source-plan.md"
        self.assertIn(f"every requirement in it counts, also one no heading or list marks: {stored}", brief)
        self.assertEqual(stored.read_text(encoding="utf-8"), SPEC)
        result = self.answer(self.submit(result, survey_payload()))
        checked = self.submit(result, plan_payload())
        with open(checked.action["inputs"]["brief_file"], encoding="utf-8") as handle:
            self.assertIn(str(stored), handle.read())
        self.engine().archive()
        with self.assertRaises(SourceMissing):
            self.start(plan_file="docs/none.md")

    def test_what_may_be_a_phase_is_asked_before_the_plan(self) -> None:
        self.commit_plan(UNSURE)
        result = self.start("Carry out the plan", plan_file="docs/plan.md")
        self.assertEqual(result.action["action"], "ASK_OWNER")
        question, = result.action["inputs"]["questions"]
        self.assertEqual((question["id"], question["recommended"]), ("M-stages", "phases"))
        self.assertIn('"Phase 3: Launch"', question["text"])
        planned = self.answer(result, {"M-stages": "phases"})
        self.assertEqual(planned.action["action"], "PLAN")
        self.assertEqual([stage["id"] for stage in planned.action["inputs"]["stages"]], ["P1", "P2", "P3"])
        self.assertEqual(planned.action["inputs"]["answers"], [])  # no requirement of the product
        self.assert_refused(ValidationError, lambda: self.submit(planned, source_plan_payload()), "stage P3")

    def test_a_plan_of_many_criteria_can_be_checked(self) -> None:
        text = "".join(f"## Phase {n}: S{n}\nCriteria:\n" + "".join(f"- c{n}.{m}\n" for m in range(15)) for n in range(1, 41))
        self.commit_plan(text)
        result = self.start("Carry out the plan", plan_file="docs/plan.md")
        phases = [{"id": stage["id"], "title": stage["title"], "result": "r", "boundaries": "b", "criteria": [
            {"id": f"{stage['id']}-AC{number}", "text": text, "origin": "source"}
            for number, text in enumerate(stage["criteria"], start=1)]} for stage in result.action["inputs"]["stages"]]
        checked = self.submit(result, {"goal": "g", "phases": phases})
        self.assertEqual(len(checked.action["inputs"]["requirements"]), 640)
        self.assertEqual(self.submit(checked, scripted.plan_review(checked.action["inputs"])).action["action"], "SHOW_PLAN")

    def test_the_steps_of_a_defect_are_no_input_of_a_generated_plan(self) -> None:
        self.commit_plan("When I export, it fails:\n\nStep 1: open the app\nStep 2: click export\nStep 3: see an empty file\n")
        result = self.start("Fix it", plan_file="docs/plan.md", plan_mode="generated")
        detection = self.state()["detection"]
        self.assertEqual((result.action["action"], detection["stages"]), ("SURVEY", []))
        self.assertEqual([item["kind"] for item in detection["unread"]], ["unplaced"])  # named, and no stage

    def test_the_owner_may_say_that_it_is_text(self) -> None:
        self.commit_plan(UNSURE)
        result = self.answer(self.start("Carry out the plan", plan_file="docs/plan.md"), {"M-stages": "text"})
        self.assertEqual([stage["id"] for stage in result.action["inputs"]["stages"]], ["P1", "P2"])
        self.assertIn("the page is online", result.action["inputs"]["stages"][1]["criteria"])

    def test_what_the_module_could_not_read_is_answered_by_the_plan_and_by_its_check(self) -> None:
        self.commit_plan(PLAN_FILE.replace("- greet still works\n", "- greet still works\n\nPerformance:\n- it is fast\n"))
        result = self.start("Carry out the plan", plan_file="docs/plan.md")
        with open(result.action["inputs"]["brief_file"], encoding="utf-8") as handle:
            self.assertIn("U2 (line 12, criteria, stage P1): Performance: it is fast", handle.read())
        self.assert_refused(ValidationError, lambda: self.submit(result, source_plan_payload()), "(U2) is not answered")
        plan = source_plan_payload()
        plan["phases"][0]["criteria"].append({"id": "P1-AC3", "text": "it is fast", "origin": "source"})
        plan["coverage"] = [{"requirement": "U2: speed", "phase": "P1", "criteria": ["P1-AC3"]}]
        invented = copy.deepcopy(plan)
        invented["phases"][0]["criteria"][-1]["text"] = "it is very fast"
        self.assert_refused(ValidationError, lambda: self.submit(result, invented), "has origin source")
        checked = self.submit(result, plan)
        inputs = checked.action["inputs"]
        self.assertEqual([item["id"] for item in inputs["requirements"]], ["P1", "P1-C1", "P1-C2", "P2", "P2-C1", "U2", "U1"])
        whole = scripted.plan_review(inputs)
        for name in ("P1", "P2-C1", "U2"):
            odd = {**whole, "coverage": [row for row in whole["coverage"] if not row["requirement"].startswith(f"{name}:")]}
            self.assert_refused(ValidationError, lambda: self.submit(checked, odd), f"the requirement {name} is missing")
        odd = copy.deepcopy(whole)
        odd["coverage"][1].update(status="excluded", note="the plan says so", phase=None, criteria=[], checks=[])
        self.assert_refused(ValidationError, lambda: self.submit(checked, odd), "only an answer of the owner excludes")
        odd["coverage"][1].update(status="none")
        self.assert_refused(ValidationError, lambda: self.submit(checked, odd), "the status none is for an entry")
        whole["coverage"][5].update(status="none", note="it asks for nothing", phase=None, criteria=[], checks=[])
        self.assertEqual(self.submit(checked, whole).action["action"], "SHOW_PLAN")

    def test_a_stage_that_names_several_may_be_split_word_for_word(self) -> None:
        self.commit_plan(PLAN_FILE.replace("## Phase 2: Publish the notes", "## Phases 2 and 3: Publish the notes, Launch"))
        result = self.answer(self.start("Carry out the plan", plan_file="docs/plan.md"), {"M-stages": "phases"})
        self.assertEqual([stage["id"] for stage in result.action["inputs"]["stages"]], ["P1", "Phases-2-and-3"])
        plan = source_plan_payload()
        plan["phases"][1].update(id="Phases-2-and-3", criteria=[
            {"id": "Phases-2-and-3-AC1", "text": "the notes name the new function", "origin": "source"}])
        plan["phases"].append({"id": "P3", "title": "Launch", "result": "it is online", "boundaries": "none",
                               "criteria": [{"id": "P3-AC1", "text": "it is online"}]})
        other = copy.deepcopy(plan)
        other["phases"][2]["title"] = "Party"
        self.assert_refused(ValidationError, lambda: self.submit(result, other), "stage P3: the supplied plan has no such")
        self.assertEqual(self.submit(result, plan).action["action"], "PLAN_REVIEW")

    def test_a_goal_asks_it_in_its_one_survey(self) -> None:
        text = "Build a site.\n\n| Activity | Output |\n|---|---|\n| Discovery | Notes |\n| Design | Mock |\n| Launch | Page |\n"
        asked = self.submit(self.start(text), survey_payload())
        self.assertEqual([item["id"] for item in asked.action["inputs"]["questions"]][:2], ["Q1", "M-stages"])
        self.answer(asked, {"M-stages": "phases"})
        state = self.state()
        self.assertEqual((state["mode"], [stage["id"] for stage in state["detection"]["stages"]]),
                         ("PLAN", ["Discovery", "Design", "Launch"]))

    def test_fixed_keeps_names_and_generated_takes_the_stages_as_input(self) -> None:
        result = self.start("Carry out the plan", plan_file="docs/plan.md", plan_mode="fixed")
        renamed = source_plan_payload()
        renamed["phases"][1]["title"] = "Something else"
        self.assert_refused(ValidationError, lambda: self.submit(result, renamed), "plan mode fixed keeps it")
        self.assertEqual(self.submit(result, source_plan_payload()).action["action"], "PLAN_REVIEW")
        self.engine().archive()
        result = self.start("Carry out the plan", plan_file="docs/plan.md", plan_mode="generated")
        self.assertEqual((result.action["action"], self.state()["mode"]), ("SURVEY", "GOAL"))
        planned = self.answer(self.submit(result, survey_payload()))
        with open(planned.action["inputs"]["brief_file"], encoding="utf-8") as handle:
            brief = handle.read()
        self.assertIn("The supplied breakdown (input, not binding)", brief)
        self.assertIn("criterion: the notes name the new function", brief)
        self.assertEqual(self.submit(planned, plan_payload()).action["action"], "PLAN_REVIEW")

    def test_fixed_without_stages(self) -> None:
        self.remember()
        with self.assertRaises(ValidationError) as caught:
            self.start("Add a farewell", plan_mode="fixed")
        self.assertIn("this request marks none", caught.exception.message)
        self.assert_untouched()
        # As a saved preference it is about supplied plans only: a plain goal is clarified as always.
        self.settings = FakeSettings({"plan.mode": "fixed"})
        self.assertEqual(self.start("Add a farewell").action["action"], "SURVEY")

    def test_a_run_of_an_earlier_version_is_not_checked_again(self) -> None:
        self.to_plan()
        path = self.root / "projects" / "demo-1" / "state.json"
        stored = json.loads(path.read_text(encoding="utf-8"))
        stored = {**before_schema_9(stored), "schema": 8}
        path.write_text(json.dumps(stored), encoding="utf-8")
        result = self.submit(self.step(), plan_payload(checks=()))
        self.assertEqual(result.action["action"], "SHOW_PLAN")
        # Its phases are verified as they were: without a command the review sees that none ran.
        result = self.implement(self.submit(result, {}), {"app.py": APP + BYE})
        self.assertEqual(result.action["action"], "REVIEW")
        self.assertEqual(self.state()["execution"]["phases"]["P1"]["verifications"][0]["status"], "ABSENT")


class ChangeTest(PlanScenario):
    """F10: a change of a plan has a reason, an impact and, where it needs one, an approval."""

    push = True
    check_plans = True

    def change(self, plan: dict[str, Any], reason: str = "we learned something", **more: Any) -> Any:
        engine = self.engine()
        return self.note(engine.replan(engine.plan_now()["revision"], {"reason": reason, "plan": plan, **more}))

    def plan(self) -> dict[str, Any]:
        return copy.deepcopy(self.engine().plan_now()["plan"])

    def approved(self, plan: dict[str, Any]) -> Any:
        with self.assertRaises(ApprovalNeeded) as caught:
            self.change(plan)
        return self.change(plan, quote="Yes, change it so", approves=caught.exception.detail["approves"])

    def to_work(self) -> Any:
        return self.submit(self.submit(self.to_plan(permissions=("push", "pull_request", "merge")), two_phase_plan()), {})

    def test_technical_changes_need_no_owner(self) -> None:
        self.assertEqual(self.to_work().action["action"], "IMPLEMENT")
        plan = self.plan()
        plan["phases"][0]["subtasks"] = ["split the helper"]
        plan["phases"][1]["checks"][0]["timeout"] = 30
        result = self.change(plan)
        self.assertEqual((result.action["action"], result.action["inputs"]["replanned"]), ("IMPLEMENT", 2))
        entry = self.state()["planning"]["versions"][-1]
        self.assertEqual((entry["version"], entry["actor"], entry["approval"], entry["rechecks"]),
                         (2, "manager", None, ["P1", "P2"]))
        self.assertEqual([item["code"] for item in entry["impact"]], ["subtasks", "check_details"])
        with open(result.action["inputs"]["brief_file"], encoding="utf-8") as handle:
            self.assertIn("split the helper", handle.read())

    def test_a_new_command_is_asked_about_before_it_runs(self) -> None:
        self.to_work()
        plan = self.plan()
        plan["phases"][0]["checks"].append({"id": "more", "title": "More", "argv": ["python", "-V"]})
        asked = self.change(plan)
        self.assertEqual([item["permission"] for item in asked.action["inputs"]["questions"]], ["run_checks"])

    def test_the_owner_decides_about_scope_removal_and_weaker_criteria(self) -> None:
        self.to_work()
        before = self.projects()

        def weaker(plan: dict[str, Any]) -> None:
            plan["phases"][0]["criteria"].append({"id": "P1-AC2", "text": "x", "mandatory": True, "origin": "added"})
            plan["phases"][0]["criteria"][0]["mandatory"] = False

        cases = (
            (lambda plan: plan["phases"].pop(), ["phase_removed"]),
            (weaker, ["criterion_added", "criterion_weaker"]),
            (lambda plan: plan["phases"][0]["criteria"][0].update(text="less"), ["criterion_changed"]),
            (lambda plan: plan["phases"][0].update(result="something else"), ["scope"]),
            (lambda plan: plan["phases"][0]["checks"].clear(), ["check_removed"]),
            (lambda plan: plan["phases"][1]["permissions"].append("paid"), ["permission_added"]),
            (lambda plan: plan["phases"][1]["depends_on"].clear(), ["dependency_removed"]),
            (lambda plan: plan["assumptions"].append("another architecture"), ["assumptions"]),
            (lambda plan: plan["phases"][0]["merge_conditions"].append("also when P1-AC1 is not met"), ["condition_added"]),
            (lambda plan: plan["phases"][0]["criteria"][0].update(origin="source"), ["origin_changed"]),
            (lambda plan: plan["coverage"][0].update(phase="P2", criteria=["P2-AC1"]), ["coverage_changed"]),
        )
        for edit, codes in cases:
            with self.subTest(codes=codes):
                plan = self.plan()
                edit(plan)
                with self.assertRaises(ApprovalNeeded) as caught:
                    self.change(plan)
                self.assertEqual(sorted(item["code"] for item in caught.exception.detail["impact"]), codes)
                self.assertTrue(any("needs the owner" in line for line in caught.exception.problems))
                other = {**plan, "goal": "another goal"}
                with self.assertRaises(ApprovalNeeded):  # an approval is for exactly the change that was shown
                    self.change(other, quote="Yes", approves=caught.exception.detail["approves"])
                self.assertEqual(self.projects(), before)
        plan = self.plan()
        plan["phases"].pop()
        self.approved(plan)
        entry = self.state()["planning"]["versions"][-1]
        self.assertEqual((entry["actor"], entry["approval"]), ("owner", "Yes, change it so"))

    def test_an_approval_is_good_for_one_change_at_one_revision(self) -> None:
        """An approval was good for the changed plan whenever it was handed in, also as another change and again."""
        self.to_work()
        weak = self.plan()
        weak["phases"][0]["criteria"][0]["text"] = "less"
        with self.assertRaises(ApprovalNeeded) as shown:
            self.change(weak)
        approval = {"quote": "Yes, change it so", "approves": shown.exception.detail["approves"]}
        base = self.plan()
        more = copy.deepcopy(base)
        more["phases"][0]["subtasks"] = ["one step first"]
        self.change(more)
        with self.assertRaises(ApprovalNeeded):  # the plan moved on: what was shown is not what would happen
            self.change(weak, **approval)
        self.approved(weak)
        self.approved(base)
        with self.assertRaises(ApprovalNeeded):  # the words of the first time are not used again
            self.change(weak, **approval)
        self.assertEqual(self.plan(), base)

    def test_the_order_is_free_in_a_generated_plan_and_the_owners_in_a_supplied_one(self) -> None:
        plan = two_phase_plan()
        plan["phases"][1]["depends_on"] = []
        swapped = {**plan, "phases": plan["phases"][::-1]}
        full = [{**{"included": [], "excluded": [], "coverage": []}, **item} for item in (plan, swapped)]
        self.submit(self.submit(self.to_plan(permissions=("push", "pull_request", "merge")), plan), {})
        after = self.plan()
        after["phases"].reverse()
        self.assertEqual(self.change(after).action["action"], "IMPLEMENT")
        first = {**self.plan()}
        codes = [item["code"] for item in planchange.compare(first, {**first, "phases": first["phases"][::-1]}, fixed=True)]
        self.assertEqual((codes, len(full)), (["order_changed"], 2))

    def test_a_reviewed_commit_is_checked_and_reviewed_again(self) -> None:
        result = self.implement(self.to_work(), {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.assertEqual((result.action["action"], result.action["inputs"]["round"]), ("REVIEW", 1))
        old, head = result, self.state()["execution"]["phases"]["P1"]["head_sha"]
        plan = self.plan()
        plan["phases"][0]["post_merge"] = ["the example still runs"]
        result = self.change(plan)
        self.assertEqual((result.action["action"], result.action["inputs"]["round"]), ("REVIEW", 2))
        self.assertEqual(self.state()["execution"]["phases"]["P1"]["head_sha"], head)
        self.assertEqual(len(self.pulls()), 1)
        with self.assertRaises(StaleRevision):
            self.submit(old, report(old.action["inputs"]))
        plan = self.plan()
        plan["phases"][0]["criteria"].append({"id": "P1-AC2", "text": "greet is unchanged", "mandatory": True, "origin": "added"})
        result = self.approved(plan)
        self.assertEqual((result.action["action"], result.action["phase_id"]), ("IMPLEMENT", "P1"))
        validate_state(self.state())

    def test_what_no_approval_changes(self) -> None:
        result = self.to_work()
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        plan = self.plan()
        plan["phases"].pop(0)
        plan["phases"][0]["depends_on"] = []
        plan["coverage"] = [{"requirement": "Q1: as answered", "phase": "P2", "criteria": ["P2-AC1"]}]
        with self.assertRaises(ValidationError) as caught:
            self.change(plan, quote="Yes", approves=planchange.digest(plan))
        self.assertIn("phase P1 has work of its own", caught.exception.problems[0])
        while result.action["action"] == "REVIEW":
            result = self.submit(result, report(result.action["inputs"]))
        self.assertEqual((result.action["action"], result.action["phase_id"]), ("IMPLEMENT", "P2"))
        plan = self.plan()
        plan["phases"][0]["title"] = "Rewritten"
        with self.assertRaises(ValidationError) as caught:
            self.change(plan)
        self.assertIn("phase P1 is DONE", caught.exception.problems[0])

    def test_a_change_is_bound_to_its_revision_and_its_moment(self) -> None:
        self.to_work()
        plan = self.plan()
        plan["phases"][0]["subtasks"] = ["x"]
        payload = {"reason": "r", "plan": plan}
        revision = self.engine().plan_now()["revision"]
        self.assert_refused(StaleRevision, lambda: self.engine().replan(revision - 1, payload))
        self.assert_refused(ValidationError, lambda: self.engine().replan(revision, {"plan": plan}), "reason")
        self.assert_refused(ValidationError, lambda: self.engine().replan(revision, {"reason": "r", "plan": self.plan()}),
                            "unchanged")
        self.engine().pause()
        self.assert_refused(StateError, lambda: self.engine().replan(self.state()["revision"], payload), "paused")


class EvidenceTest(PlanScenario):
    """F06: the changed files decide what a phase has to show."""

    push = True
    check_plans = True

    def run_phase(self, result: Any, files: dict[str, str]) -> Any:
        phase = result.action["phase_id"]
        result = self.implement(result, files)
        while result.action["action"] == "REVIEW" and result.action["phase_id"] == phase:
            result = self.submit(result, report(result.action["inputs"], phase_id=phase))
        return result

    def test_code_then_documents_without_a_command_are_both_merged(self) -> None:
        """The case that was refused: the second phase names no command, and the run has agreed ones."""
        plan = two_phase_plan()
        plan["phases"][0]["type"], plan["phases"][1]["type"] = "code", "docs"
        plan["phases"][1]["checks"] = []
        result = self.submit(self.submit(self.to_plan(permissions=("push", "pull_request", "merge")), plan), {})
        result = self.run_phase(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.assertEqual((result.action["action"], result.action["phase_id"]), ("IMPLEMENT", "P2"))
        result = self.run_phase(result, {"README.md": "# Example reports\n\nThe app says bye: [app](app.py).\n"})
        self.assertEqual((result.action["action"], self.state()["prep"]), ("NONE", "DONE"))
        record = self.state()["execution"]["phases"]["P2"]
        checked = record["verifications"][0]
        self.assertEqual((checked["status"], checked["kinds"], checked["remote_needed"]), ("PASS", ["docs"], False))
        self.assertEqual([item["id"] for item in checked["checks"]], ["module-docs"])
        self.assertEqual((record["post_merge"]["status"], record["post_merge"]["checks"][0]["id"]), ("PASS", "module-docs"))

    def test_a_broken_link_goes_back_to_the_implementer(self) -> None:
        plan = plan_payload(checks=())
        plan["phases"][0]["type"] = "docs"
        result = self.implement(self.submit(self.submit(self.to_plan(), plan), {}), {"README.md": "[x](gone.md)\n"})
        self.assertEqual((result.action["action"], result.action["inputs"]["kind"]), ("IMPLEMENT", "fix"))
        failure, = result.action["inputs"]["failures"]
        self.assertIn("README.md: the link gone.md leads to no file", failure["excerpt"])

    def test_code_without_a_command_stops_whatever_the_plan_calls_it(self) -> None:
        plan = plan_payload(checks=())
        plan["phases"][0]["type"] = "docs"
        self.to_plan()
        result = self.submit(self.submit(self.step(), plan), {})
        result = self.implement(result, {"app.py": APP + BYE, "README.md": "# Example\n"})
        self.assertEqual(result.action["action"], "ESCALATE")
        self.assertIn("the phase changes code or settings, and nothing checks them", result.action["reason"])
        self.assertIn('"app.py"', result.action["reason"])
        self.assertEqual(self.pulls(), [])
        self.assertEqual(self.engine().resume().action["action"], "ESCALATE")
        # The way on that the stop names: a check is added, and nothing already done is lost.
        engine = self.engine()
        now = engine.plan_now()
        now["plan"]["phases"][0]["checks"] = [copy.deepcopy(CHECK)]
        result = self.note(engine.replan(now["revision"], {"reason": "the code needs a check", "plan": now["plan"]}))
        self.assertEqual(result.action["action"], "REVIEW")
        self.assertEqual(self.state()["execution"]["phases"]["P1"]["verifications"][-1]["status"], "PASS")

    def test_a_refused_right_to_run_commands_stops_the_code_too(self) -> None:
        self.push = False
        result = self.submit(self.submit(self.answer(self.to_ask(), rights="refuse"), plan_payload()), {})
        result = self.implement(result, {"app.py": APP + BYE})
        self.assertIn("nothing checks them", result.action["reason"])
        self.assertIn("start one that is given it", result.action["inputs"]["recommendation"])

    def test_remote_checks_stand_in_for_a_command_only_when_they_succeed(self) -> None:
        from gvidanto.sim import SimGitHub

        plan = plan_payload(checks=(), permissions=("push", "pull_request", "merge"))
        result = self.submit(self.submit(self.to_plan(permissions=("push", "pull_request", "merge")), plan), {})
        sim = SimGitHub(self.root / "sim" / "pulls.json", self.project, self.runner)
        sim.set_automation(workflows=["ci"])
        sim.set_repo(private=False)
        result = self.implement(result, {"app.py": APP + BYE})
        self.assertEqual(result.action["action"], "REVIEW")
        self.assertIs(self.state()["execution"]["phases"]["P1"]["verifications"][0]["remote_needed"], True)
        inputs = result.action["inputs"]
        result = self.submit(result, report(inputs))
        self.assertEqual(result.action["action"], "ESCALATE")  # the workflow reported nothing
        for runs, statuses in (
            ([{"name": "tests", "conclusion": "skipped", "app_slug": "github-actions"}], []),
            ([{"name": "tests", "conclusion": "neutral", "app_slug": "github-actions"}], []),
            ([], [{"context": "license/cla", "state": "success"}]),
        ):
            sim.set_check_runs(inputs["head_sha"], runs)
            sim.set_statuses(inputs["head_sha"], statuses)
            self.assertEqual(self.note(self.engine().resume()).action["action"], "ESCALATE")
            self.assertFalse(self.pulls()[0]["merged"])
        sim.set_check_runs(inputs["head_sha"], [{"name": "tests", "app_slug": "github-actions"}])
        result = self.note(self.engine().resume())
        self.assertEqual(self.pulls()[0]["merged"], True, result.action)

    def test_a_manifest_among_translations_is_no_translation(self) -> None:
        plan = plan_payload(checks=())
        plan["phases"][0]["type"] = "translation"
        result = self.submit(self.submit(self.to_plan(), plan), {})
        result = self.implement(result, {"packages/i18n/package.json": '{"scripts": {"postinstall": "node x.js"}}\n'})
        self.assertIn("nothing checks them", result.action["reason"])

    def test_a_file_that_breaks_its_reader_goes_back_to_the_implementer(self) -> None:
        plan = plan_payload(checks=())
        plan["phases"][0]["type"] = "translation"
        result = self.submit(self.submit(self.to_plan(), plan), {})
        result = self.implement(result, {"locales/de.json": '{"a":' * 3000 + '"x"' + "}" * 3000})
        self.assertEqual((result.action["action"], result.action["inputs"]["kind"]), ("IMPLEMENT", "fix"))

    def test_a_run_of_an_earlier_version_is_taken_over_in_the_middle_of_its_merge(self) -> None:
        """Schema 8 with a pull request that waits at the gate, then with a merge whose target checks are awaited."""
        from gvidanto.sim import SimGitHub

        def as_schema_8() -> None:
            path = self.root / "projects" / "demo-1" / "state.json"
            stored = json.loads(path.read_text(encoding="utf-8"))
            stored = {**before_schema_9(stored), "schema": 8}
            for item in stored["execution"]["phases"].values():
                for entry in item["verifications"]:
                    entry.pop("kinds", None)
                    entry.pop("remote_needed", None)
            path.write_text(json.dumps(stored), encoding="utf-8")

        sim = SimGitHub(self.root / "sim" / "pulls.json", self.project, self.runner)
        result = self.answer(self.submit(self.start(target_checks="required"),
                                         survey_payload(permissions=("push", "pull_request", "merge"))))
        result = self.submit(self.submit(result, two_phase_plan()), {})
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        head = result.action["inputs"]["head_sha"]
        sim.set_check_runs(head, [{"name": "tests", "status": "in_progress", "conclusion": None}])
        while result.action["action"] == "REVIEW":
            result = self.submit(result, report(result.action["inputs"]))
        self.assertEqual(result.state["wait"], "WAIT_CHECKS")
        as_schema_8()
        sim.set_check_runs(head, [{"name": "tests"}])
        result = self.note(self.engine().resume())
        state = self.state()
        self.assertEqual((state["execution"]["phases"]["P1"]["stage"], result.state["wait"]), ("POST_MERGE", "WAIT_CHECKS"))
        self.assertEqual((state["planning"]["ordered"], state["planning"]["evidence"]), (True, False))
        as_schema_8()
        sim.set_check_runs(state["execution"]["phases"]["P1"]["merge"]["merge_sha"], [{"name": "tests"}])
        result = self.note(self.engine().resume())
        self.assertEqual((result.action["action"], result.action["phase_id"]), ("IMPLEMENT", "P2"))
        self.assertEqual([entry["attempts"] for entry in self.state()["operations"] if entry["kind"] == "merge"], [1])

    def test_a_phase_that_says_code_names_a_command(self) -> None:
        plan = plan_payload(checks=())
        self.to_plan()
        for kind in ("code", "config", "mixed"):
            plan["phases"][0]["type"] = kind
            self.assert_refused(ValidationError, lambda: self.submit(self.step(), plan), "needs at least one command")
        plan["phases"][0]["type"] = "poem"
        self.assert_refused(ValidationError, lambda: self.submit(self.step(), plan), "phases[0].type")


if __name__ == "__main__":
    unittest.main()
