"""Plan validation and the rights a plan needs.

Covers R-GOALMODE-4, R-PLANMODE-1, R-SURVEY-1 and the plan rules behind
P1-AC4 and P1-AC5. Expected plans and problems are written out by hand.
"""

from __future__ import annotations

import copy
import unittest
from typing import Any

import _support  # noqa: F401

from gvidanto import intake, plan, state, survey
from gvidanto.errors import StateError, ValidationError

NOW = "2030-01-01T00:00:00Z"
LATER = "2030-01-01T00:05:00Z"
UNIT = ["python", "-m", "unittest", "discover", "-s", "tests"]
LINT = ["python", "-m", "compileall", "-q", "reports"]

SOURCE_PLAN = """## Phase 1: CSV generation
Build the generator.

Acceptance criteria:
- The header is kept for an empty result
- Foreign rows are excluded

## Phase 2: Download
Add the button.
"""

SOURCE_STAGES = [
    {
        "id": "P1",
        "label": "Phase 1",
        "title": "CSV generation",
        "criteria": ["The header is kept for an empty result", "Foreign rows are excluded"],
        "line": 1,
        "at": [5, 6],
        "text": SOURCE_PLAN.partition("## Phase 2")[0].partition("\n")[2].strip("\n"),
    },
    {"id": "P2", "label": "Phase 2", "title": "Download", "criteria": [], "line": 8, "text": "Add the button."},
]


def goal_state() -> dict[str, Any]:
    """A GOAL run whose two product questions are answered; Q2 was delegated."""
    made = state.new_state(
        project_id="reports-export",
        request_text="Add report export",
        mode="GOAL",
        detection={"mode": "GOAL", "evidence": [], "ambiguous_order": False, "stages": []},
        target="main",
        now=NOW,
        slug="example/reports",
    )
    options = [
        {"id": "all", "text": "All pages", "consequence": "A larger file."},
        {"id": "page", "text": "The open page", "consequence": "A smaller file."},
    ]
    made["questions"] = survey.new_questions(
        [
            {"id": "Q1", "text": "Which rows?", "options": options, "recommended": "all", "material": True, "reason": None},
            {"id": "Q2", "text": "Which separator?", "options": [], "recommended": None, "material": False, "reason": None},
            {"id": "Q10", "text": "Anything else?", "options": [], "recommended": None, "material": False, "reason": None},
        ],
        round=1,
    )
    survey.apply_answers(
        made,
        {"answers": [
            {"id": "Q1", "choice": "all", "quote": "All pages by filter."},
            {"id": "Q2", "delegated": True, "quote": "Decide the technical details yourself."},
        ]},
        now=LATER,
    )
    made["prep"] = "PLAN"
    return state.validate_state(made)


def plan_state() -> dict[str, Any]:
    """A PLAN run built from a supplied plan with two stages."""
    made = state.new_state(
        project_id="reports-export",
        request_text=SOURCE_PLAN,
        mode="PLAN",
        detection={"mode": "PLAN", "evidence": ["2 stages"], "ambiguous_order": False, "stages": copy.deepcopy(SOURCE_STAGES)},
        target="main",
        now=NOW,
        slug="example/reports",
    )
    return state.validate_state(made)


def goal_plan() -> dict[str, Any]:
    return {
        "goal": "Export the report as CSV.",
        "included": ["CSV generation", "Download from the report screen"],
        "excluded": ["XLSX"],
        "assumptions": ["Q2: the separator is a comma."],
        "phases": [
            {
                "id": "P1",
                "title": "CSV generation",
                "result": "A function that renders the filtered rows as CSV.",
                "boundaries": "No user interface.",
                "depends_on": [],
                "criteria": [
                    {"id": "P1-AC1", "text": "All pages of the filtered rows are exported.", "mandatory": True, "origin": "added"},
                    {"id": "P1-AC2", "text": "The separator is a comma.", "mandatory": False, "origin": "added"},
                ],
                "checks": [{"id": "unit", "title": "Unit tests", "argv": list(UNIT), "cwd": ".", "timeout": 600}],
                "permissions": ["push", "pull_request"],
                "merge_conditions": ["The review passed."],
                "post_merge": [],
            },
            {
                "id": "P2",
                "title": "Download",
                "result": "A download button on the report screen.",
                "boundaries": "No new formats.",
                "depends_on": ["P1"],
                "criteria": [{"id": "P2-AC1", "text": "The downloaded file equals the generated CSV."}],
            },
        ],
        "coverage": [
            {"requirement": "Q1: all pages by filter", "phase": "P1", "criteria": ["P1-AC1"]},
            {"requirement": "Q2: comma as separator", "phase": "P1", "criteria": ["P1-AC2"]},
        ],
    }


def source_plan() -> dict[str, Any]:
    return {
        "goal": "Export the report as CSV.",
        "phases": [
            {
                "id": "P1",
                "title": "CSV generation",
                "result": "The generator.",
                "boundaries": "No user interface.",
                "criteria": [
                    {"id": "P1-AC1", "text": "The header is kept  for an empty result", "mandatory": True, "origin": "source"},
                    {"id": "P1-AC2", "text": "Foreign rows are excluded", "mandatory": True, "origin": "source"},
                    {"id": "P1-AC3", "text": "Unit tests cover both cases.", "mandatory": True, "origin": "added"},
                ],
            },
            {
                "id": "P2",
                "title": "Download",
                "result": "The button.",
                "boundaries": "No new formats.",
                "depends_on": ["P1"],
                "criteria": [{"id": "P2-AC1", "text": "The button downloads the file.", "mandatory": True, "origin": "added"}],
                "permissions": ["deploy"],
            },
        ],
    }


NOT_COVERED_Q1 = (
    "plan.coverage: the answer to Q1 is not covered; start a coverage requirement with Q1, "
    "or an entry of excluded when the answer removed the work"
)
NOT_COVERED_Q2 = (
    "plan.coverage: the answer to Q2 is not covered; start a coverage requirement with Q2, "
    "or an entry of excluded when the answer removed the work"
)


def problems_of(test: unittest.TestCase, obj: Any, made: dict[str, Any]) -> list[str]:
    before = copy.deepcopy(made)
    with test.assertRaises(ValidationError) as caught:
        plan.validate_plan(obj, state=made)
    test.assertEqual(caught.exception.code, "INVALID")
    test.assertEqual(made, before)
    return caught.exception.problems


def changed(base: dict[str, Any], path: tuple[Any, ...], value: Any) -> dict[str, Any]:
    result = copy.deepcopy(base)
    target: Any = result
    for key in path[:-1]:
        target = target[key]
    if value is KeyError:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return result


class GoalPlanTest(unittest.TestCase):
    def test_a_valid_plan_is_returned_normalised(self) -> None:
        made = goal_state()
        given = goal_plan()
        before = copy.deepcopy(given)
        result, questions = plan.validate_plan(given, state=made)
        self.assertEqual(questions, [])
        self.assertEqual(given, before)
        expected = copy.deepcopy(before)
        expected["phases"][1].update(
            {
                "criteria": [
                    {"id": "P2-AC1", "text": "The downloaded file equals the generated CSV.", "mandatory": True, "origin": "added"}
                ],
                "checks": [],
                "permissions": [],
                "merge_conditions": [],
                "post_merge": [],
            }
        )
        self.assertEqual(result, expected)
        self.assertEqual(sorted(result), ["assumptions", "coverage", "excluded", "goal", "included", "phases"])
        made["plan"] = result
        made["plan_version"] = 1
        made["prep"] = "SHOW"
        state.validate_state(made)
        self.assertEqual(state.phase_ids(made), ["P1", "P2"])

    def test_optional_parts_have_defaults(self) -> None:
        made = goal_state()
        made["questions"] = []
        minimal = {
            "goal": "Export.",
            "phases": [{"id": "only", "title": "All of it", "result": "Done.", "boundaries": "None.",
                        "criteria": [{"id": "only-AC1", "text": "It works."}]}],
        }
        result, _ = plan.validate_plan(minimal, state=made)
        self.assertEqual(
            result,
            {
                "goal": "Export.",
                "included": [],
                "excluded": [],
                "assumptions": [],
                "phases": [
                    {
                        "id": "only",
                        "title": "All of it",
                        "result": "Done.",
                        "boundaries": "None.",
                        "depends_on": [],
                        "criteria": [{"id": "only-AC1", "text": "It works.", "mandatory": True, "origin": "added"}],
                        "checks": [],
                        "permissions": [],
                        "merge_conditions": [],
                        "post_merge": [],
                    }
                ],
                "coverage": [],
            },
        )

    def test_a_merge_method_is_kept_only_when_given(self) -> None:
        """P3-AC1: a phase may name how it is merged; without it the repository's allowed methods decide."""
        made = goal_state()
        made["questions"] = []
        given = {
            "goal": "Export.",
            "phases": [{"id": "only", "title": "All of it", "result": "Done.", "boundaries": "None.",
                        "criteria": [{"id": "only-AC1", "text": "It works."}], "merge_method": "rebase"}],
        }
        result, _ = plan.validate_plan(given, state=made)
        self.assertEqual(result["phases"][0]["merge_method"], "rebase")
        del given["phases"][0]["merge_method"]
        result, _ = plan.validate_plan(given, state=made)
        self.assertNotIn("merge_method", result["phases"][0])

    def test_what_is_not_an_object_is_refused(self) -> None:
        for value in (None, "", [], "APPROVED"):
            with self.subTest(value=value):
                self.assertEqual(problems_of(self, value, goal_state()), ["plan: expected an object"])

    def test_each_rule_has_its_own_problem(self) -> None:
        phase_id = (
            "expected a phase identifier of letters, digits, dots, dashes or underscores that can also name a branch"
        )
        cases = (
            (("approved",), True, ["plan: unknown approved"]),
            (("goal",), KeyError, ["plan: missing goal"]),
            (("phases",), KeyError, ["plan: missing phases"]),
            (("goal",), " ", ["plan.goal: expected the goal in one or two sentences"]),
            (("included",), "everything", ["plan.included: expected a list of texts"]),
            (("excluded",), [""], ["plan.excluded[0]: expected a non-empty text"]),
            (("phases",), [], ["plan.phases: a plan needs at least one phase"]),
            (("phases",), {"P1": {}}, ["plan.phases: a plan needs at least one phase"]),
            (("phases", 0), "P1", ["plan.phases[0]: expected an object"]),
            (("phases", 0), 7, ["plan.phases[0]: expected an object"]),
            (("phases", 1, "id"), KeyError, ["plan.phases[1]: missing id"]),
            (("phases", 1, "title"), KeyError, ["plan.phases[1]: missing title"]),
            (("phases", 1, "boundaries"), KeyError, ["plan.phases[1]: missing boundaries"]),
            (("phases", 1, "owner"), "me", ["plan.phases[1]: unknown owner"]),
            (("phases", 1, "id"), "phase two", [f"plan.phases[1].id: {phase_id}"]),
            (("phases", 1, "id"), "con", [f"plan.phases[1].id: {phase_id}"]),
            (("phases", 1, "id"), "a..b", [f"plan.phases[1].id: {phase_id}"]),
            (("phases", 1, "id"), "x.lock", [f"plan.phases[1].id: {phase_id}"]),
            (("phases", 1, "id"), 2, [f"plan.phases[1].id: {phase_id}"]),
            (("phases", 1, "result"), "", ["plan.phases[1].result: expected a non-empty text"]),
            (("phases", 1, "boundaries"), 0, ["plan.phases[1].boundaries: expected a non-empty text"]),
            (("phases", 1, "criteria"), [], ["plan.phases[1].criteria: a phase needs at least one criterion"]),
            (("phases", 1, "criteria"), "works", ["plan.phases[1].criteria: a phase needs at least one criterion"]),
            (("phases", 1, "criteria", 0), "works", ["plan.phases[1].criteria[0]: expected an object"]),
            (("phases", 1, "criteria", 0, "text"), KeyError, ["plan.phases[1].criteria[0]: missing text"]),
            (("phases", 1, "criteria", 0, "status"), "PASS", ["plan.phases[1].criteria[0]: unknown status"]),
            (("phases", 1, "criteria", 0, "text"), " ", ["plan.phases[1].criteria[0].text: expected a verifiable criterion"]),
            (
                ("phases", 1, "criteria", 0, "id"),
                "P1-AC7",
                ["plan.phases[1].criteria[0].id: expected P2-AC and a number, found 'P1-AC7'"],
            ),
            (
                ("phases", 1, "criteria", 0, "id"),
                "P2-AC0",
                ["plan.phases[1].criteria[0].id: expected P2-AC and a number, found 'P2-AC0'"],
            ),
            (
                ("phases", 1, "criteria", 0, "id"),
                "P2-1",
                ["plan.phases[1].criteria[0].id: expected P2-AC and a number, found 'P2-1'"],
            ),
            (
                ("phases", 1, "criteria", 0, "id"),
                "P2-AC1b",
                ["plan.phases[1].criteria[0].id: expected P2-AC and a number, found 'P2-AC1b'"],
            ),
            (("phases", 1, "criteria", 0, "id"), 1, ["plan.phases[1].criteria[0].id: expected a text"]),
            (("phases", 0, "criteria", 1, "id"), "P1-AC1", ["plan.phases[0].criteria[1].id: P1-AC1 is used twice"]),
            (("phases", 0, "criteria", 0, "mandatory"), "yes", ["plan.phases[0].criteria[0].mandatory: expected true or false"]),
            (("phases", 0, "criteria", 0, "origin"), "user", ["plan.phases[0].criteria[0].origin: expected one of source, added"]),
            (
                ("phases", 0, "criteria", 0, "mandatory"),
                False,
                ["plan.phases[0].criteria: a phase needs at least one mandatory criterion"],
            ),
            (("phases", 0, "depends_on"), "P2", ["plan.phases[0].depends_on: expected a list of phase identifiers"]),
            (
                ("phases", 0, "depends_on"),
                ["P2"],
                ["plan.phases[0].depends_on[0]: 'P2' is not an earlier phase; a phase depends only on phases before it"],
            ),
            (
                ("phases", 1, "depends_on"),
                ["P2"],
                ["plan.phases[1].depends_on[0]: 'P2' is not an earlier phase; a phase depends only on phases before it"],
            ),
            (
                ("phases", 1, "depends_on"),
                ["P1", "P7"],
                ["plan.phases[1].depends_on[1]: 'P7' is not an earlier phase; a phase depends only on phases before it"],
            ),
            (
                ("phases", 0, "checks", 0, "argv"),
                [],
                ["plan.phases[0].checks[0].argv: expected a command as a non-empty list of texts"],
            ),
            (
                ("phases", 0, "checks", 0, "argv"),
                "python -m unittest",
                ["plan.phases[0].checks[0].argv: expected a command as a non-empty list of texts"],
            ),
            (("phases", 0, "checks", 0, "cwd"), "../..", ["plan.phases[0].checks[0].cwd: the directory must not leave the checkout"]),
            (
                ("phases", 0, "permissions"),
                ["push", "admin"],
                ["plan.phases[0].permissions[1]: unknown right 'admin'; known: state_write, push, pull_request, merge, "
                 "comment, deploy, paid, background, run_checks, rewrite"],
            ),
            (("phases", 0, "merge_conditions"), [3], ["plan.phases[0].merge_conditions[0]: expected a non-empty text"]),
            (("phases", 0, "post_merge"), "smoke", ["plan.phases[0].post_merge: expected a list of texts"]),
            (("phases", 0, "merge_method"), "fast-forward",
             ["plan.phases[0].merge_method: expected one of merge, squash, rebase"]),
            (("phases", 0, "merge_method"), None, ["plan.phases[0].merge_method: expected one of merge, squash, rebase"]),
            (("coverage",), "all", ["plan.coverage: expected a list", "plan.coverage: the answer to Q1 is not covered; "
                                    "start a coverage requirement with Q1, or an entry of excluded when the answer removed the work",
                                    "plan.coverage: the answer to Q2 is not covered; start a coverage requirement with Q2, "
                                    "or an entry of excluded when the answer removed the work"]),
            (
                ("coverage", 0),
                {"requirement": "Q1: all pages", "phase": "P1"},
                ["plan.coverage[0]: expected exactly requirement, phase and criteria"],
            ),
            (("coverage", 0), "Q1: everything", ["plan.coverage[0]: expected exactly requirement, phase and criteria", NOT_COVERED_Q1]),
            (("coverage", 1), 9, ["plan.coverage[1]: expected exactly requirement, phase and criteria", NOT_COVERED_Q2]),
            (
                ("coverage", 0, "requirement"),
                5,
                ["plan.coverage[0].requirement: expected the requirement that is covered", NOT_COVERED_Q1],
            ),
            (("coverage", 0, "phase"), 1, ["plan.coverage[0].phase: expected the identifier of a phase"]),
            (("coverage", 0, "phase"), "P9", ["plan.coverage[0].phase: 'P9' is not a phase of this plan"]),
            (
                ("coverage", 0, "criteria"),
                [],
                ["plan.coverage[0].criteria: name at least one criterion that proves the requirement"],
            ),
            (("coverage", 0, "criteria"), ["P1-AC9"], ["plan.coverage[0].criteria[0]: P1-AC9 is not a criterion of phase P1"]),
            (("coverage", 0, "criteria"), ["P2-AC1"], ["plan.coverage[0].criteria[0]: P2-AC1 is not a criterion of phase P1"]),
            (("coverage", 0, "criteria"), [1], ["plan.coverage[0].criteria[0]: expected a criterion identifier"]),
        )
        for path, value, problems in cases:
            with self.subTest(path=path, value=value):
                self.assertEqual(problems_of(self, changed(goal_plan(), path, value), goal_state()), problems)

    def test_a_reference_is_judged_against_the_phases_that_could_be_read(self) -> None:
        not_earlier = "is not an earlier phase; a phase depends only on phases before it"
        given = goal_plan()
        del given["phases"][0]["id"]
        given["phases"][1]["depends_on"] = ["P3", 7, "P1", "P2"]
        given["phases"].append(
            {"id": "P3", "title": "Notes", "result": "Release notes.", "boundaries": "No code.",
             "criteria": [{"id": "P3-AC1", "text": "The notes name the new format."}]}
        )
        # P1 may be the phase whose identifier is missing, so only that is reported for it;
        # a later phase, the phase itself and what is not a name are wrong whatever it was.
        self.assertEqual(
            problems_of(self, given, goal_state()),
            [
                "plan.phases[0]: missing id",
                f"plan.phases[1].depends_on[0]: 'P3' {not_earlier}",
                f"plan.phases[1].depends_on[1]: 7 {not_earlier}",
                f"plan.phases[1].depends_on[3]: 'P2' {not_earlier}",
            ],
        )

    def test_phase_ids_differ_by_more_than_case(self) -> None:
        given = goal_plan()
        given["phases"][1]["id"] = "p1"
        given["phases"][1]["depends_on"] = []
        given["phases"][1]["criteria"][0]["id"] = "p1-AC1"
        self.assertEqual(
            problems_of(self, given, goal_state()),
            ["plan.phases[1].id: p1 is used twice (identifiers differ by more than case)"],
        )

    def test_every_answer_of_the_owner_is_covered(self) -> None:
        not_covered = (
            "plan.coverage: the answer to Q1 is not covered; start a coverage requirement with Q1, "
            "or an entry of excluded when the answer removed the work"
        )
        given = goal_plan()
        given["coverage"][0]["requirement"] = "all pages by filter"
        self.assertEqual(problems_of(self, given, goal_state()), [not_covered])
        given["coverage"][0]["requirement"] = "Q10: all pages by filter"
        self.assertEqual(problems_of(self, given, goal_state()), [not_covered])
        given["coverage"][0]["requirement"] = "See Q1: all pages by filter"
        self.assertEqual(problems_of(self, given, goal_state()), [not_covered])
        given["coverage"][0]["requirement"] = "Q1 - all pages by filter"
        self.assertEqual(plan.validate_plan(given, state=goal_state())[1], [])

    def test_an_answer_that_removed_work_is_covered_by_the_exclusion(self) -> None:
        given = goal_plan()
        del given["coverage"][0]
        given["excluded"] = ["Q1: other pages are not exported"]
        result, _ = plan.validate_plan(given, state=goal_state())
        self.assertEqual(result["excluded"], ["Q1: other pages are not exported"])

    def test_open_questions_need_no_coverage(self) -> None:
        made = goal_state()
        self.assertEqual([item["id"] for item in state.open_questions(made)], ["Q10"])
        self.assertEqual(plan.validate_plan(goal_plan(), state=made)[1], [])

    def test_a_delegated_decision_is_listed_as_an_assumption(self) -> None:
        given = goal_plan()
        given["assumptions"] = ["The separator is a comma."]
        self.assertEqual(
            problems_of(self, given, goal_state()),
            ["plan.assumptions: Q2 was delegated; list the decision that was taken as an assumption that starts with Q2"],
        )

    def test_every_problem_is_reported_at_once(self) -> None:
        given = goal_plan()
        given["goal"] = ""
        given["phases"][0]["criteria"][0]["id"] = "AC1"
        given["phases"][1]["depends_on"] = ["P3"]
        given["coverage"] = []
        problems = problems_of(self, given, goal_state())
        self.assertEqual(
            [problem.split(":")[0] for problem in problems],
            ["plan.goal", "plan.phases[0].criteria[0].id", "plan.phases[1].depends_on[0]", "plan.coverage", "plan.coverage"],
        )

    def test_a_goal_plan_may_call_a_criterion_a_source_criterion(self) -> None:
        given = goal_plan()
        given["phases"][0]["criteria"][0]["origin"] = "source"
        result, _ = plan.validate_plan(given, state=goal_state())
        self.assertEqual(result["phases"][0]["criteria"][0]["origin"], "source")


class NewRoundTest(unittest.TestCase):
    def test_questions_replace_the_plan(self) -> None:
        made = goal_state()
        result, questions = plan.validate_plan(
            {
                "goal": 5,
                "phases": "ignored while there are questions",
                "questions": [
                    {"id": "Q3", "text": "Should empty reports be exported?", "reason": "The two answers contradict."}
                ],
            },
            state=made,
        )
        self.assertIsNone(result)
        self.assertEqual(
            questions,
            [
                {
                    "id": "Q3",
                    "text": "Should empty reports be exported?",
                    "options": [],
                    "recommended": None,
                    "material": True,
                    "reason": "The two answers contradict.",
                }
            ],
        )
        made["questions"] += survey.new_questions(questions, round=2)
        state.validate_state(made)

    def test_a_question_without_a_reason_is_refused(self) -> None:
        self.assertEqual(
            problems_of(self, {"questions": [{"id": "Q3", "text": "And now?"}]}, goal_state()),
            ["plan.questions[0].reason: a question of a new round says which gap, contradiction or risk needs it"],
        )

    def test_an_id_of_an_earlier_question_is_refused(self) -> None:
        for identifier in ("Q1", "Q10"):
            with self.subTest(identifier=identifier):
                self.assertEqual(
                    problems_of(
                        self, {"questions": [{"id": identifier, "text": "Again?", "reason": "A new risk."}]}, goal_state()
                    ),
                    [f"plan.questions[0].id: {identifier} is already a question of this run"],
                )

    def test_unknown_fields_are_refused_also_with_questions(self) -> None:
        obj = {"verdict": "APPROVED", "questions": [{"id": "Q3", "text": "And now?", "reason": "A gap."}]}
        self.assertEqual(problems_of(self, obj, goal_state()), ["plan: unknown verdict"])

    def test_questions_that_are_not_a_list_are_refused(self) -> None:
        for value in (None, "Q3?", {"id": "Q3"}):
            with self.subTest(value=value):
                obj = dict(goal_plan(), questions=value)
                self.assertEqual(problems_of(self, obj, goal_state()), ["plan.questions: expected a list of questions"])

    def test_an_empty_list_of_questions_is_a_plan(self) -> None:
        result, questions = plan.validate_plan(dict(goal_plan(), questions=[]), state=goal_state())
        self.assertEqual((result["goal"], questions), ("Export the report as CSV.", []))

    def test_the_limit_of_rounds(self) -> None:
        made = goal_state()
        self.assertEqual(plan.MAX_SURVEY_ROUNDS, 3)
        for rounds, exhausted in ((0, False), (2, False), (3, True), (4, True)):
            made["counters"]["survey_rounds"] = rounds
            with self.subTest(rounds=rounds):
                self.assertIs(plan.rounds_exhausted(made), exhausted)
        self.assertIs(plan.rounds_exhausted(made, limit=5), False)


class SuppliedPlanTest(unittest.TestCase):
    def test_the_recorded_stages_are_what_detection_gives_for_the_source(self) -> None:
        found = intake.detect(SOURCE_PLAN)
        self.assertEqual((found.mode, found.to_dict()["stages"]), ("PLAN", SOURCE_STAGES))

    def test_a_plan_that_keeps_the_stages_is_accepted(self) -> None:
        result, questions = plan.validate_plan(source_plan(), state=plan_state())
        self.assertEqual(questions, [])
        self.assertEqual([phase["id"] for phase in result["phases"]], ["P1", "P2"])
        self.assertEqual(
            [(item["id"], item["origin"]) for item in result["phases"][0]["criteria"]],
            [("P1-AC1", "source"), ("P1-AC2", "source"), ("P1-AC3", "added")],
        )
        self.assertEqual(result["phases"][0]["criteria"][0]["text"], "The header is kept  for an empty result")

    def test_stages_are_not_reordered(self) -> None:
        given = source_plan()
        given["phases"].reverse()
        given["phases"][0]["depends_on"] = []
        self.assertEqual(
            problems_of(self, given, plan_state()),
            ["stage P2: out of order; the supplied plan has P1, P2 and the plan has P2, P1"],
        )

    def test_stages_are_not_merged_or_dropped(self) -> None:
        given = source_plan()
        del given["phases"][1]
        self.assertEqual(
            problems_of(self, given, plan_state()),
            ["stage P2: the supplied plan has this stage and the plan does not; "
             "stages are not dropped, merged or renamed without the owner"],
        )

    def test_a_phase_that_cannot_be_read_does_not_stand_for_its_stage(self) -> None:
        dropped = (
            "the supplied plan has this stage and the plan does not; "
            "stages are not dropped, merged or renamed without the owner"
        )
        phase_id = (
            "expected a phase identifier of letters, digits, dots, dashes or underscores that can also name a branch"
        )
        cases = (
            (("phases", 1), "P2", ["plan.phases[1]: expected an object", f"stage P2: {dropped}"]),
            (("phases", 0), 4, ["plan.phases[0]: expected an object", f"stage P1: {dropped}"]),
            (("phases", 1, "id"), 5, [f"plan.phases[1].id: {phase_id}", f"stage P2: {dropped}"]),
        )
        for path, value, problems in cases:
            with self.subTest(path=path, value=value):
                self.assertEqual(problems_of(self, changed(source_plan(), path, value), plan_state()), problems)

    def test_stages_are_not_split_or_added(self) -> None:
        given = source_plan()
        given["phases"].append(
            {"id": "P3", "title": "Documentation", "result": "A page.", "boundaries": "None.",
             "criteria": [{"id": "P3-AC1", "text": "The page exists."}]}
        )
        self.assertEqual(
            problems_of(self, given, plan_state()),
            ["stage P3: the supplied plan has no such stage; stages are not added, split or renamed without the owner"],
        )

    def test_stages_are_not_renamed(self) -> None:
        given = source_plan()
        given["phases"][1]["id"] = "Download"
        given["phases"][1]["criteria"][0]["id"] = "Download-AC1"
        self.assertEqual(
            problems_of(self, given, plan_state()),
            [
                "stage P2: the supplied plan has this stage and the plan does not; "
                "stages are not dropped, merged or renamed without the owner",
                "stage Download: the supplied plan has no such stage; "
                "stages are not added, split or renamed without the owner",
            ],
        )

    def test_a_source_criterion_is_not_dropped_or_reworded(self) -> None:
        missing = "stage P1: its criterion 'Foreign rows are excluded' is missing or reworded; copy it exactly"
        given = source_plan()
        del given["phases"][0]["criteria"][1]
        self.assertEqual(problems_of(self, given, plan_state()), [missing])
        given = source_plan()
        given["phases"][0]["criteria"][1]["text"] = "Rows of other users are excluded"
        self.assertEqual(
            problems_of(self, given, plan_state()),
            [
                missing,
                "stage P1: criterion 'P1-AC2' has origin source, but the supplied plan has no such criterion "
                "in this stage; mark it added or copy the source text exactly",
            ],
        )

    def test_a_source_criterion_keeps_its_origin(self) -> None:
        given = source_plan()
        given["phases"][0]["criteria"][1]["origin"] = "added"
        self.assertEqual(
            problems_of(self, given, plan_state()),
            ["stage P1: the criterion 'Foreign rows are excluded' comes from the supplied plan and must have origin source"],
        )
        given = source_plan()
        del given["phases"][0]["criteria"][1]["origin"]
        self.assertEqual(len(problems_of(self, given, plan_state())), 1)

    def test_a_source_criterion_stays_in_its_stage(self) -> None:
        given = source_plan()
        moved = given["phases"][0]["criteria"].pop(1)
        moved["id"] = "P2-AC2"
        given["phases"][1]["criteria"].append(moved)
        self.assertEqual(
            problems_of(self, given, plan_state()),
            [
                "stage P1: its criterion 'Foreign rows are excluded' was moved to phase P2; criteria stay in their stage",
                "stage P2: criterion 'P2-AC2' has origin source, but the supplied plan has no such criterion "
                "in this stage; mark it added or copy the source text exactly",
            ],
        )

    def test_an_added_criterion_cannot_pose_as_a_source_criterion(self) -> None:
        given = source_plan()
        given["phases"][1]["criteria"][0]["origin"] = "source"
        self.assertEqual(
            problems_of(self, given, plan_state()),
            ["stage P2: criterion 'P2-AC1' has origin source, but the supplied plan has no such criterion "
             "in this stage; mark it added or copy the source text exactly"],
        )

    def test_a_stage_without_source_criteria_gets_added_ones(self) -> None:
        result, _ = plan.validate_plan(source_plan(), state=plan_state())
        self.assertEqual([(item["id"], item["origin"]) for item in result["phases"][1]["criteria"]], [("P2-AC1", "added")])

    def test_the_stages_come_from_the_state_not_from_the_caller(self) -> None:
        made = plan_state()
        made["detection"]["stages"] = [
            {"id": "M1", "label": "Milestone 1", "title": "", "criteria": []},
            {"id": "M2", "label": "Milestone 2", "title": "", "criteria": ["Ships"]},
        ]
        problems = problems_of(self, source_plan(), made)
        self.assertEqual([problem.split(":")[0] for problem in problems], ["stage M1", "stage M2", "stage P1", "stage P2"])

    def test_a_plan_run_without_recorded_stages_cannot_be_validated(self) -> None:
        for stages in ([], None, [{"id": "P1"}], [{"id": 1, "criteria": []}], ["P1"]):
            made = plan_state()
            made["detection"]["stages"] = stages
            with self.subTest(stages=stages), self.assertRaises(StateError):
                plan.validate_plan(source_plan(), state=made)

    def test_structure_problems_and_stage_problems_come_together(self) -> None:
        given = source_plan()
        given["phases"][0]["title"] = ""
        del given["phases"][1]
        problems = problems_of(self, given, plan_state())
        self.assertEqual([problem.split(":")[0] for problem in problems], ["plan.phases[0].title", "stage P2"])


class PermissionsTest(unittest.TestCase):
    def state_with_plan(self) -> dict[str, Any]:
        made = plan_state()
        result, _ = plan.validate_plan(source_plan(), state=made)
        result["phases"][0]["permissions"] = ["pull_request", "push"]
        result["phases"][0]["checks"] = [{"id": "unit", "title": "Unit", "argv": list(UNIT), "cwd": ".", "timeout": 600}]
        result["phases"][1]["checks"] = [
            {"id": "unit", "title": "Unit", "argv": list(UNIT), "cwd": ".", "timeout": 600},
            {"id": "lint", "title": "Compile", "argv": list(LINT), "cwd": ".", "timeout": 60},
        ]
        made["plan"] = result
        made["plan_version"] = 1
        return state.validate_state(made)

    def grant(self, made: dict[str, Any], kind: str, decision: str) -> None:
        made["grants"].append(
            {
                "kind": kind,
                "decision": decision,
                "scope": {"project_id": made["project_id"], "repo": made["repo"]["slug"], "branch": "main"},
                "question_id": None,
                "quote": "the owner's words",
                "at": LATER,
                "expires_at": None,
            }
        )
        state.validate_state(made)

    def test_no_plan_needs_nothing(self) -> None:
        self.assertEqual(plan.undecided_permissions(plan_state()), [])
        self.assertEqual(plan.check_argvs(None), [])

    def test_rights_of_all_phases_in_a_fixed_order(self) -> None:
        made = self.state_with_plan()
        self.assertEqual(plan.undecided_permissions(made), ["push", "pull_request", "deploy", "run_checks"])

    def test_a_right_of_the_last_phase_is_undecided_before_the_first(self) -> None:
        made = self.state_with_plan()
        self.assertIsNone(state.current_phase(made))
        self.assertEqual(made["plan"]["phases"][-1]["permissions"], ["deploy"])
        self.assertIn("deploy", plan.undecided_permissions(made))

    def test_a_decision_either_way_settles_a_right(self) -> None:
        made = self.state_with_plan()
        self.grant(made, "push", "granted")
        self.grant(made, "deploy", "refused")
        self.assertEqual(plan.undecided_permissions(made), ["pull_request", "run_checks"])

    def test_run_checks_follows_the_agreed_commands(self) -> None:
        made = self.state_with_plan()
        for kind in ("push", "pull_request", "deploy"):
            self.grant(made, kind, "granted")
        self.assertEqual(plan.undecided_permissions(made), ["run_checks"])
        self.grant(made, "run_checks", "granted")
        self.assertEqual(plan.undecided_permissions(made), ["run_checks"])
        made["agreed_checks"] = [list(UNIT)]
        self.assertEqual(plan.undecided_permissions(made), ["run_checks"])
        made["agreed_checks"] = [list(LINT), list(UNIT)]
        self.assertEqual(plan.undecided_permissions(made), [])
        made["plan"]["phases"][1]["checks"][1]["argv"] = ["python", "-m", "compileall", "reports"]
        self.assertEqual(plan.undecided_permissions(made), ["run_checks"])

    def test_refused_checks_are_not_asked_about_again(self) -> None:
        made = self.state_with_plan()
        self.grant(made, "run_checks", "refused")
        self.assertNotIn("run_checks", plan.undecided_permissions(made))
        self.grant(made, "run_checks", "granted")
        self.assertIn("run_checks", plan.undecided_permissions(made))

    def test_run_checks_without_commands_is_nothing_to_decide(self) -> None:
        made = self.state_with_plan()
        for phase in made["plan"]["phases"]:
            phase["checks"] = []
        made["plan"]["phases"][0]["permissions"] = ["run_checks"]
        made["plan"]["phases"][1]["permissions"] = []
        self.assertEqual(plan.undecided_permissions(made), [])

    def test_the_questions_match_what_is_undecided(self) -> None:
        made = self.state_with_plan()
        kinds = plan.undecided_permissions(made)
        questions = survey.permission_questions(made, kinds, plan.check_argvs(made["plan"]))
        self.assertEqual([item["permission"] for item in questions], kinds)
        made["questions"] += questions
        survey.apply_answers(
            made,
            {"answers": [{"id": item["id"], "choice": "grant", "quote": "Yes to all four."} for item in questions]},
            now=LATER,
            checks=plan.check_argvs(made["plan"]),
        )
        self.assertEqual(plan.undecided_permissions(made), [])
        self.assertEqual(made["agreed_checks"], [UNIT, LINT])
        state.validate_state(made)

    def test_every_distinct_command_once_in_plan_order(self) -> None:
        made = self.state_with_plan()
        before = copy.deepcopy(made)
        found = plan.check_argvs(made["plan"])
        self.assertEqual(found, [UNIT, LINT])
        found[0].append("changed")
        self.assertEqual(made, before)


if __name__ == "__main__":
    unittest.main()
