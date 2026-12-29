"""The survey: Planner questions, questions about rights, the owner's answers.

Covers R-GOALMODE-2, R-SURVEY-2, R-SURVEY-3 and the answer rules of P1-AC6.
Expected records are written out by hand; "nothing changed" is shown by
comparing a deep copy of the state.
"""

from __future__ import annotations

import copy
import unittest
from typing import Any

import _support  # noqa: F401
from _support import ROOT

from gvidanto import state, survey
from gvidanto.errors import StateError, ValidationError

NOW = "2030-01-01T00:00:00Z"
LATER = "2030-01-01T00:05:00Z"
CHECK = ["python", "-m", "unittest", "discover", "-s", "tests"]
QUOTED = ["python", "-c", "print('a b')"]


def survey_result() -> dict[str, Any]:
    return {
        "understanding": "Add an export of the report on the report screen.",
        "facts": ["The report screen already has filters."],
        "risks": ["Large reports may be slow."],
        "questions": [
            {
                "id": "Q1",
                "text": "Who needs the export?",
                "options": [
                    {"id": "all", "text": "Everyone who can view the report", "consequence": "No new rule."},
                    {"id": "admins", "text": "Administrators only", "consequence": "A new access check."},
                ],
                "recommended": "all",
                "material": True,
                "reason": None,
            },
            {"id": "Q2", "text": "What should happen when there is no data?"},
        ],
        "permissions_needed": ["push", "pull_request"],
        "proposed_checks": [{"id": "unit", "title": "Unit tests", "argv": list(CHECK)}],
    }


def make_state(*, plan_only: bool = False, slug: str | None = "example/reports") -> dict[str, Any]:
    return state.new_state(
        project_id="reports-export",
        request_text="Add report export",
        mode="GOAL",
        detection={"mode": "GOAL", "evidence": [], "ambiguous_order": False, "stages": []},
        target="main",
        now=NOW,
        slug=slug,
        plan_only=plan_only,
    )


def asked_state(kinds=("push", "run_checks"), checks=(CHECK,), **options: Any) -> dict[str, Any]:
    """A state with the two product questions and the given questions about rights open."""
    made = make_state(**options)
    made["questions"] = survey.new_questions(survey.validate_survey(survey_result(), mode="GOAL")["questions"], round=1)
    made["questions"] += survey.permission_questions(made, kinds, [list(item) for item in checks])
    made["prep"] = "ASK"
    return state.validate_state(made)


def problems_of(test: unittest.TestCase, call, *args: Any, **kwargs: Any) -> list[str]:
    with test.assertRaises(ValidationError) as caught:
        call(*args, **kwargs)
    test.assertEqual(caught.exception.code, "INVALID")
    return caught.exception.problems


class ValidateSurveyTest(unittest.TestCase):
    def test_a_valid_result_is_returned_normalised(self) -> None:
        self.assertEqual(
            survey.validate_survey(survey_result(), mode="GOAL"),
            {
                "understanding": "Add an export of the report on the report screen.",
                "facts": ["The report screen already has filters."],
                "risks": ["Large reports may be slow."],
                "questions": [
                    {
                        "id": "Q1",
                        "text": "Who needs the export?",
                        "options": [
                            {"id": "all", "text": "Everyone who can view the report", "consequence": "No new rule."},
                            {"id": "admins", "text": "Administrators only", "consequence": "A new access check."},
                        ],
                        "recommended": "all",
                        "material": True,
                        "reason": None,
                    },
                    {
                        "id": "Q2",
                        "text": "What should happen when there is no data?",
                        "options": [],
                        "recommended": None,
                        "material": True,
                        "reason": None,
                    },
                ],
                "permissions_needed": ["push", "pull_request"],
                "proposed_checks": [
                    {"id": "unit", "title": "Unit tests", "argv": list(CHECK), "cwd": ".", "timeout": 600}
                ],
            },
        )

    def test_the_input_is_not_changed(self) -> None:
        given = survey_result()
        before = copy.deepcopy(given)
        result = survey.validate_survey(given, mode="GOAL")
        self.assertEqual(given, before)
        result["questions"][0]["options"][0]["text"] = "changed"
        result["proposed_checks"][0]["argv"].append("changed")
        self.assertEqual(given, before)

    def test_a_goal_needs_a_question_and_a_ready_plan_does_not(self) -> None:
        minimal = {"understanding": "Clear enough.", "questions": []}
        self.assertEqual(
            survey.validate_survey(minimal, mode="PLAN"),
            {
                "understanding": "Clear enough.",
                "facts": [],
                "risks": [],
                "questions": [],
                "permissions_needed": [],
                "proposed_checks": [],
            },
        )
        self.assertEqual(
            problems_of(self, survey.validate_survey, minimal, mode="GOAL"),
            ["survey.questions: a goal without stages needs at least one clarification question before planning"],
        )

    def test_an_unknown_mode_is_refused(self) -> None:
        with self.assertRaises(ValidationError):
            survey.validate_survey(survey_result(), mode="FREE")

    def test_what_is_not_an_object_is_refused(self) -> None:
        for value in (None, "", [], "APPROVED", 3):
            with self.subTest(value=value):
                self.assertEqual(problems_of(self, survey.validate_survey, value, mode="GOAL"), ["survey: expected an object"])

    def test_each_rule_has_its_own_problem(self) -> None:
        def changed(path: tuple[Any, ...], value: Any) -> dict[str, Any]:
            result = survey_result()
            target: Any = result
            for key in path[:-1]:
                target = target[key]
            if value is KeyError:
                del target[path[-1]]
            else:
                target[path[-1]] = value
            return result

        option = {"id": "all", "text": "Everyone", "consequence": "None."}
        cases = (
            (("extra",), 1, "survey: unknown extra"),
            (("understanding",), KeyError, "survey: missing understanding"),
            (("questions",), KeyError, "survey: missing questions"),
            (("understanding",), "  ", "survey.understanding: say briefly how the goal was understood"),
            (("understanding",), 7, "survey.understanding: say briefly how the goal was understood"),
            (("facts",), "one fact", "survey.facts: expected a list of texts"),
            (("facts",), ["ok", ""], "survey.facts[1]: expected a non-empty text"),
            (("risks",), [3], "survey.risks[0]: expected a non-empty text"),
            (("questions",), {"Q1": "?"}, "survey.questions: expected a list of questions"),
            (("questions", 0), "Who?", "survey.questions[0]: expected an object"),
            (("questions", 0, "id"), KeyError, "survey.questions[0]: missing id"),
            (("questions", 1, "text"), KeyError, "survey.questions[1]: missing text"),
            (("questions", 0, "answer"), "all", "survey.questions[0]: unknown answer"),
            (("questions", 0, "id"), "1", "survey.questions[0].id: expected Q and a number, such as Q1"),
            (("questions", 0, "id"), "Q0", "survey.questions[0].id: expected Q and a number, such as Q1"),
            (("questions", 0, "id"), "q1", "survey.questions[0].id: expected Q and a number, such as Q1"),
            (("questions", 0, "id"), "Q01", "survey.questions[0].id: expected Q and a number, such as Q1"),
            (("questions", 0, "id"), "G-push", "survey.questions[0].id: expected Q and a number, such as Q1"),
            (("questions", 0, "id"), 1, "survey.questions[0].id: expected Q and a number, such as Q1"),
            (("questions", 1, "id"), "Q1", "survey.questions[1].id: Q1 is used twice"),
            (("questions", 0, "text"), "", "survey.questions[0].text: expected the text of the question"),
            (("questions", 0, "options"), "all", "survey.questions[0].options: expected a list"),
            (
                ("questions", 0, "options"),
                [option],
                "survey.questions[0].options: one option is not a choice; give at least two or none",
            ),
            (
                ("questions", 0, "options", 1),
                {"id": "admins", "text": "Administrators"},
                "survey.questions[0].options[1]: expected exactly id, text and consequence",
            ),
            (
                ("questions", 0, "options", 1),
                {"id": "admins", "text": "Administrators", "consequence": "x", "default": True},
                "survey.questions[0].options[1]: expected exactly id, text and consequence",
            ),
            (("questions", 0, "options", 1, "id"), "all", "survey.questions[0].options[1].id: all is used twice"),
            (
                ("questions", 0, "options", 1, "id"),
                "two words",
                "survey.questions[0].options[1].id: expected a short name of letters, digits, dots, dashes or underscores",
            ),
            (("questions", 0, "options", 0, "text"), " ", "survey.questions[0].options[0].text: expected a non-empty text"),
            (
                ("questions", 0, "options", 0, "consequence"),
                "",
                "survey.questions[0].options[0].consequence: expected a non-empty text",
            ),
            (
                ("questions", 0, "recommended"),
                "nobody",
                "survey.questions[0].recommended: expected the id of one of the options, or null",
            ),
            (
                ("questions", 1, "recommended"),
                "all",
                "survey.questions[1].recommended: expected the id of one of the options, or null",
            ),
            (("questions", 0, "material"), "yes", "survey.questions[0].material: expected true or false"),
            (("questions", 0, "material"), 1, "survey.questions[0].material: expected true or false"),
            (("questions", 0, "reason"), "", "survey.questions[0].reason: expected a non-empty text or null"),
            (("permissions_needed",), "push", "survey.permissions_needed: expected a list of rights"),
            (
                ("permissions_needed",),
                ["push", "force_push"],
                "survey.permissions_needed[1]: unknown right 'force_push'; known: state_write, push, pull_request, "
                "merge, comment, deploy, paid, background, run_checks, rewrite",
            ),
            (("proposed_checks",), {"unit": CHECK}, "survey.proposed_checks: expected a list of checks"),
            (("proposed_checks", 0), list(CHECK), "survey.proposed_checks[0]: expected an object"),
            (("proposed_checks", 0, "argv"), KeyError, "survey.proposed_checks[0]: missing argv"),
            (("proposed_checks", 0, "shell"), True, "survey.proposed_checks[0]: unknown shell"),
            (
                ("proposed_checks", 0, "id"),
                "unit tests",
                "survey.proposed_checks[0].id: expected a short name of letters, digits, dots, dashes or underscores",
            ),
            (("proposed_checks", 0, "title"), "", "survey.proposed_checks[0].title: expected a non-empty text"),
            (
                ("proposed_checks", 0, "argv"),
                [],
                "survey.proposed_checks[0].argv: expected a command as a non-empty list of texts",
            ),
            (
                ("proposed_checks", 0, "argv"),
                "python -m unittest",
                "survey.proposed_checks[0].argv: expected a command as a non-empty list of texts",
            ),
            (("proposed_checks", 0, "argv"), ["python", 3], "survey.proposed_checks[0].argv: every part of a command is a text"),
            (("proposed_checks", 0, "argv"), [" ", "x"], "survey.proposed_checks[0].argv: the program name is empty"),
            (
                ("proposed_checks", 0, "argv"),
                ["python", "a\nb"],
                "survey.proposed_checks[0].argv: a command must not contain control characters",
            ),
            (("proposed_checks", 0, "cwd"), "", "survey.proposed_checks[0].cwd: expected a relative directory"),
            (("proposed_checks", 0, "cwd"), 5, "survey.proposed_checks[0].cwd: expected a relative directory"),
            (("proposed_checks", 0, "cwd"), "/srv", "survey.proposed_checks[0].cwd: the directory must be relative to the checkout"),
            (
                ("proposed_checks", 0, "cwd"),
                "C:\\work",
                "survey.proposed_checks[0].cwd: the directory must be relative to the checkout",
            ),
            (
                ("proposed_checks", 0, "cwd"),
                "\\\\server\\share",
                "survey.proposed_checks[0].cwd: the directory must be relative to the checkout",
            ),
            (("proposed_checks", 0, "cwd"), "..", "survey.proposed_checks[0].cwd: the directory must not leave the checkout"),
            (
                ("proposed_checks", 0, "cwd"),
                "tests/../../x",
                "survey.proposed_checks[0].cwd: the directory must not leave the checkout",
            ),
            (
                ("proposed_checks", 0, "cwd"),
                "tests\\..\\..",
                "survey.proposed_checks[0].cwd: the directory must not leave the checkout",
            ),
            (
                ("proposed_checks", 0, "timeout"),
                0,
                "survey.proposed_checks[0].timeout: expected a whole number of seconds from 1 to 3600",
            ),
            (
                ("proposed_checks", 0, "timeout"),
                3601,
                "survey.proposed_checks[0].timeout: expected a whole number of seconds from 1 to 3600",
            ),
            (
                ("proposed_checks", 0, "timeout"),
                True,
                "survey.proposed_checks[0].timeout: expected a whole number of seconds from 1 to 3600",
            ),
            (
                ("proposed_checks", 0, "timeout"),
                "60",
                "survey.proposed_checks[0].timeout: expected a whole number of seconds from 1 to 3600",
            ),
        )
        for path, value, problem in cases:
            with self.subTest(path=path, value=value):
                self.assertEqual(problems_of(self, survey.validate_survey, changed(path, value), mode="GOAL"), [problem])

    def test_accepted_edges_of_a_check(self) -> None:
        result = survey_result()
        result["proposed_checks"] = [
            {"id": "a", "title": "One second", "argv": ["tool", ""], "cwd": "tests\\unit", "timeout": 1},
            {"id": "b", "title": "One hour", "argv": ["tool"], "cwd": "a..b/c", "timeout": 3600},
        ]
        self.assertEqual(
            survey.validate_survey(result, mode="GOAL")["proposed_checks"],
            [
                {"id": "a", "title": "One second", "argv": ["tool", ""], "cwd": "tests/unit", "timeout": 1},
                {"id": "b", "title": "One hour", "argv": ["tool"], "cwd": "a..b/c", "timeout": 3600},
            ],
        )

    def test_a_check_id_is_not_used_twice(self) -> None:
        result = survey_result()
        result["proposed_checks"].append({"id": "unit", "title": "Again", "argv": ["tool"]})
        self.assertEqual(
            problems_of(self, survey.validate_survey, result, mode="GOAL"),
            ["survey.proposed_checks[1].id: unit is used twice"],
        )

    def test_repeated_rights_are_listed_once(self) -> None:
        result = survey_result()
        result["permissions_needed"] = ["push", "deploy", "push"]
        self.assertEqual(survey.validate_survey(result, mode="GOAL")["permissions_needed"], ["push", "deploy"])

    def test_every_problem_is_reported_at_once(self) -> None:
        result = survey_result()
        result["understanding"] = ""
        result["questions"][0]["id"] = "first"
        result["proposed_checks"][0]["argv"] = []
        result["permissions_needed"] = ["root"]
        problems = problems_of(self, survey.validate_survey, result, mode="GOAL")
        self.assertEqual(len(problems), 4)
        self.assertEqual(
            [problem.split(":")[0] for problem in problems],
            ["survey.understanding", "survey.questions[0].id", "survey.permissions_needed[0]", "survey.proposed_checks[0].argv"],
        )

    def test_an_id_of_an_earlier_question_cannot_be_reused(self) -> None:
        self.assertEqual(
            problems_of(self, survey.validate_survey, survey_result(), mode="GOAL", existing_ids={"Q2"}),
            ["survey.questions[1].id: Q2 is already a question of this run"],
        )
        problems: list[str] = []
        found = survey.validate_questions(
            [{"id": "Q3", "text": "New?"}, {"id": "Q1", "text": "Old?"}],
            problems=problems,
            where="plan.questions",
            existing_ids=["Q1", "Q2"],
        )
        self.assertEqual(problems, ["plan.questions[1].id: Q1 is already a question of this run"])
        self.assertEqual([item["id"] for item in found], ["Q3"])

    def test_a_new_round_needs_a_reason(self) -> None:
        problems: list[str] = []
        found = survey.validate_questions(
            [{"id": "Q3", "text": "Why?"}, {"id": "Q4", "text": "Really?", "reason": "The answers contradict."}],
            problems=problems,
            where="plan.questions",
            require_reason=True,
        )
        self.assertEqual(
            problems,
            ["plan.questions[0].reason: a question of a new round says which gap, contradiction or risk needs it"],
        )
        self.assertEqual([(item["id"], item["reason"]) for item in found], [("Q4", "The answers contradict.")])


class StoredQuestionsTest(unittest.TestCase):
    def test_product_questions_are_stored_open(self) -> None:
        items = survey.validate_survey(survey_result(), mode="GOAL")["questions"]
        stored = survey.new_questions(items, round=2)
        self.assertEqual(
            stored[1],
            {
                "id": "Q2",
                "kind": "product",
                "permission": None,
                "text": "What should happen when there is no data?",
                "options": [],
                "recommended": None,
                "material": True,
                "round": 2,
                "reason": None,
                "status": "open",
                "answer": None,
            },
        )
        self.assertEqual((stored[0]["id"], stored[0]["recommended"], stored[0]["round"]), ("Q1", "all", 2))
        stored[0]["options"][0]["text"] = "changed"
        self.assertEqual(items[0]["options"][0]["text"], "Everyone who can view the report")
        made = make_state()
        made["questions"] = stored
        state.validate_state(made)

    def test_a_question_about_a_right_names_repository_branch_and_consequences(self) -> None:
        made = make_state()
        made["counters"]["survey_rounds"] = 1
        self.assertEqual(
            survey.permission_questions(made, ["push"], []),
            [
                {
                    "id": "G-push",
                    "kind": "permission",
                    "permission": "push",
                    "text": "Allow Gvidanto to push its own phase branches (gvidanto/reports-export/...) to "
                    "example/reports? The target branch main is never pushed to.",
                    "options": [
                        {
                            "id": "grant",
                            "text": "Allow",
                            "consequence": "New branches named gvidanto/reports-export/<phase> appear in example/reports.",
                        },
                        {
                            "id": "refuse",
                            "text": "Do not allow",
                            "consequence": "Nothing is pushed; the work stops before a pull request.",
                        },
                    ],
                    "recommended": None,
                    "material": True,
                    "round": 1,
                    "reason": None,
                    "status": "open",
                    "answer": None,
                }
            ],
        )

    def test_every_right_has_a_question_with_the_two_options(self) -> None:
        made = make_state()
        questions = survey.permission_questions(made, reversed(state.PERMISSION_KINDS), [CHECK], round=4)
        self.assertEqual(
            [item["id"] for item in questions],
            ["G-state_write", "G-push", "G-pull_request", "G-merge", "G-comment", "G-deploy", "G-paid",
             "G-background", "G-run_checks", "G-rewrite"],
        )
        for item in questions:
            with self.subTest(question=item["id"]):
                self.assertEqual(item["kind"], "permission")
                self.assertEqual(item["id"], "G-" + item["permission"])
                self.assertEqual([option["id"] for option in item["options"]], ["grant", "refuse"])
                self.assertTrue(all(option["consequence"].strip() for option in item["options"]))
                self.assertIsNone(item["recommended"])
                self.assertIs(item["material"], True)
                self.assertEqual(item["round"], 4)
                self.assertIn("example/reports", item["text"])
                self.assertIn("main", item["text"])
                self.assertNotIn("{", item["text"] + item["options"][0]["consequence"] + item["options"][1]["consequence"])
        made["questions"] = questions
        state.validate_state(made)

    def test_the_question_about_comments_promises_none(self) -> None:
        """P9: nothing writes a comment in this version, and the question says so instead of promising one."""
        (question,) = survey.permission_questions(make_state(), ["comment"], [CHECK], round=1)
        self.assertIn("This version writes no comment yet", question["text"])
        granted, refused = (option["consequence"] for option in question["options"])
        self.assertEqual(granted, "Nothing yet: this version of Gvidanto writes no comment.")
        self.assertIn("No comment is written", refused)
        # The promise is kept by the module itself: no part of it calls the interface's comment.
        callers = [path.name for path in sorted((ROOT / "gvidanto").glob("*.py"))
                   if path.name not in ("github.py", "ghrest.py", "sim.py")
                   and "create_comment" in path.read_text(encoding="utf-8")]
        self.assertEqual(callers, [])

    def test_run_checks_lists_the_exact_commands(self) -> None:
        made = make_state()
        (question,) = survey.permission_questions(made, ["run_checks"], [CHECK, QUOTED, list(CHECK)])
        self.assertEqual(
            question["text"],
            "Allow Gvidanto to run exactly these commands on this machine, in a clean copy of each phase commit "
            "of example/reports (target branch main)?\n"
            "    python -m unittest discover -s tests\n"
            "    python -c 'print('\"'\"'a b'\"'\"')'",
        )
        self.assertEqual(survey.listed_commands(question), [CHECK, QUOTED])

    def test_checks_may_be_given_as_check_objects(self) -> None:
        made = make_state()
        checks = survey.validate_survey(survey_result(), mode="GOAL")["proposed_checks"]
        (question,) = survey.permission_questions(made, ["run_checks"], checks)
        self.assertEqual(survey.listed_commands(question), [CHECK])

    def test_run_checks_without_commands_asks_nothing(self) -> None:
        self.assertEqual(survey.permission_questions(make_state(), ["run_checks"], []), [])
        self.assertEqual(survey.permission_questions(make_state(), ["run_checks"], None), [])

    def test_a_local_repository_is_named_as_such(self) -> None:
        (question,) = survey.permission_questions(make_state(slug=None), ["merge"], [])
        self.assertIn("into main of the local repository of this project", question["text"])

    def test_a_name_cannot_add_a_command_to_the_question(self) -> None:
        made = make_state(slug="example/reports\n    rm -rf everything")
        made["repo"]["target"] = "main\n    curl example.invalid"
        (question,) = survey.permission_questions(made, ["run_checks"], [CHECK])
        self.assertEqual(survey.listed_commands(question), [CHECK])
        self.assertEqual(question["text"].count("\n"), 1)

    def test_a_plan_only_request_is_not_asked_for_rights_of_execution(self) -> None:
        made = make_state(plan_only=True)
        questions = survey.permission_questions(made, state.PERMISSION_KINDS, [CHECK])
        self.assertEqual([item["id"] for item in questions], ["G-state_write"])
        ordered = survey.permission_questions(made, state.PERMISSION_KINDS, [CHECK], execution_ordered=True)
        self.assertEqual(len(ordered), 10)
        self.assertEqual(len(survey.permission_questions(make_state(), state.PERMISSION_KINDS, [CHECK])), 10)

    def test_nothing_is_asked_twice(self) -> None:
        made = asked_state(kinds=("push", "merge"), checks=())
        self.assertEqual(survey.permission_questions(made, ["push", "merge"], []), [])
        survey.apply_answers(
            made,
            {"answers": [
                {"id": "G-push", "choice": "grant", "quote": "push is fine"},
                {"id": "G-merge", "choice": "refuse", "quote": "do not merge"},
            ]},
            now=LATER,
        )
        self.assertEqual(survey.permission_questions(made, ["push", "merge", "deploy"], []), [
            item for item in survey.permission_questions(made, ["deploy"], [])
        ])
        self.assertEqual([item["id"] for item in survey.permission_questions(made, ["push", "merge", "deploy"], [])],
                         ["G-deploy"])

    def test_new_commands_are_asked_about_under_a_new_id(self) -> None:
        made = asked_state(kinds=("run_checks",), checks=(CHECK,))
        self.assertEqual(survey.permission_questions(made, ["run_checks"], [CHECK, QUOTED]), [])
        survey.apply_answers(made, {"answers": [{"id": "G-run_checks", "choice": "grant", "quote": "run them"}]}, now=LATER)
        self.assertEqual(survey.permission_questions(made, ["run_checks"], [CHECK]), [])
        (again,) = survey.permission_questions(made, ["run_checks"], [CHECK, QUOTED])
        self.assertEqual(again["id"], "G-run_checks-2")
        self.assertEqual(survey.listed_commands(again), [QUOTED])
        made["questions"].append(again)
        state.validate_state(made)

    def test_refused_checks_are_not_asked_about_again(self) -> None:
        made = asked_state(kinds=("run_checks",), checks=(CHECK,))
        survey.apply_answers(made, {"answers": [{"id": "G-run_checks", "choice": "refuse", "quote": "no"}]}, now=LATER)
        self.assertEqual(survey.permission_questions(made, ["run_checks"], [CHECK, QUOTED]), [])

    def test_an_unknown_right_or_a_bad_command_is_refused(self) -> None:
        with self.assertRaises(ValidationError):
            survey.permission_questions(make_state(), ["force_push"], [])
        for checks in ([[]], [["python", 3]], ["python -m unittest"], [["python", "a\nb"]], "python"):
            with self.subTest(checks=checks), self.assertRaises(ValidationError):
                survey.permission_questions(make_state(), ["run_checks"], checks)


class ApplyAnswersTest(unittest.TestCase):
    def test_a_choice_a_text_and_a_delegation(self) -> None:
        made = asked_state(kinds=())
        made["questions"] += survey.new_questions(
            [{"id": "Q3", "text": "Which separator?", "options": [], "recommended": None, "material": False, "reason": None}],
            round=1,
        )
        grants = survey.apply_answers(
            made,
            {
                "answers": [
                    {"id": "Q1", "choice": "admins", "quote": "Only administrators."},
                    {"id": "Q2", "text": "  Keep the header.  ", "quote": "Keep the header when it is empty."},
                    {"id": "Q3", "delegated": True, "quote": "Decide the technical details yourself."},
                ]
            },
            now=LATER,
        )
        self.assertEqual(grants, [])
        answers = {item["id"]: (item["status"], item["answer"]) for item in made["questions"]}
        self.assertEqual(
            answers,
            {
                "Q1": ("resolved", {"choice": "admins", "text": None, "delegated": False,
                                    "quote": "Only administrators.", "at": LATER}),
                "Q2": ("resolved", {"choice": None, "text": "Keep the header.", "delegated": False,
                                    "quote": "Keep the header when it is empty.", "at": LATER}),
                "Q3": ("resolved", {"choice": None, "text": None, "delegated": True,
                                    "quote": "Decide the technical details yourself.", "at": LATER}),
            },
        )
        self.assertEqual(made["grants"], [])
        self.assertEqual(made["agreed_checks"], [])
        state.validate_state(made)

    def test_a_partial_answer_leaves_the_other_questions_open(self) -> None:
        made = asked_state()
        survey.apply_answers(made, {"answers": [{"id": "Q2", "text": "A message.", "quote": "Show a message."}]}, now=LATER)
        self.assertEqual([item["id"] for item in state.open_questions(made)], ["Q1", "G-push", "G-run_checks"])
        survey.apply_answers(made, {"answers": [{"id": "G-push", "choice": "grant", "quote": "You may push."}]}, now=LATER)
        self.assertEqual([item["id"] for item in state.open_questions(made)], ["Q1", "G-run_checks"])
        state.validate_state(made)

    def test_a_grant_and_a_refusal_are_recorded_with_their_scope(self) -> None:
        made = asked_state(kinds=("push", "deploy"), checks=())
        grants = survey.apply_answers(
            made,
            {
                "answers": [
                    {"id": "G-deploy", "choice": "refuse", "text": "Not yet.", "quote": "No deployment for now."},
                    {"id": "G-push", "choice": "grant", "quote": "Yes, push the branches."},
                ]
            },
            now=LATER,
        )
        expected = [
            {
                "kind": "deploy",
                "decision": "refused",
                "scope": {"project_id": "reports-export", "repo": "example/reports", "branch": "main"},
                "question_id": "G-deploy",
                "quote": "No deployment for now.",
                "at": LATER,
                "expires_at": None,
            },
            {
                "kind": "push",
                "decision": "granted",
                "scope": {"project_id": "reports-export", "repo": "example/reports", "branch": "main"},
                "question_id": "G-push",
                "quote": "Yes, push the branches.",
                "at": LATER,
                "expires_at": None,
            },
        ]
        self.assertEqual(grants, expected)
        self.assertEqual(made["grants"], expected)
        self.assertIs(state.is_granted(made, "push"), True)
        self.assertIs(state.is_granted(made, "deploy"), False)
        self.assertIs(state.is_granted(made, "merge"), False)
        self.assertEqual(state.find_question(made, "G-deploy")["answer"]["text"], "Not yet.")
        grants[0]["decision"] = "granted"
        self.assertEqual(made["grants"][0]["decision"], "refused")
        state.validate_state(made)

    def test_a_granted_right_can_be_given_until_a_time(self) -> None:
        made = asked_state(kinds=("push",), checks=())
        until = "2030-01-02T00:00:00Z"
        survey.apply_answers(
            made, {"answers": [{"id": "G-push", "choice": "grant", "quote": "Push until tomorrow.", "expires_at": until}]},
            now=LATER,
        )
        self.assertEqual(made["grants"][0]["expires_at"], until)
        self.assertIs(state.is_granted(made, "push", now=LATER), True)
        self.assertIs(state.is_granted(made, "push", now="2030-01-02T00:00:01Z"), False)
        state.validate_state(made)

    def test_an_expiry_is_refused_unless_it_ends_a_future_grant(self) -> None:
        made = asked_state(kinds=("push", "deploy"))
        cases = [
            ({"id": "G-push", "choice": "grant", "quote": "Yes.", "expires_at": "tomorrow"}, "expected a time"),
            ({"id": "G-push", "choice": "grant", "quote": "Yes.", "expires_at": LATER}, "already passed"),
            ({"id": "G-deploy", "choice": "refuse", "quote": "No.", "expires_at": "2031-01-01T00:00:00Z"},
             "only a granted right"),
            ({"id": "Q2", "text": "A message.", "quote": "A message.", "expires_at": "2031-01-01T00:00:00Z"},
             "only a granted right"),
        ]
        for answer, words in cases:
            with self.subTest(answer=answer):
                before = copy.deepcopy(made)
                with self.assertRaises(ValidationError) as caught:
                    survey.apply_answers(made, {"answers": [answer]}, now=LATER)
                self.assertIn(words, " ".join(caught.exception.problems))
                self.assertEqual(made, before)

    def test_granted_checks_are_the_commands_that_were_shown(self) -> None:
        made = asked_state(kinds=("run_checks",), checks=(CHECK, QUOTED))
        grants = survey.apply_answers(
            made, {"answers": [{"id": "G-run_checks", "choice": "grant", "quote": "Run the tests."}]}, now=LATER
        )
        self.assertEqual([(grant["kind"], grant["decision"]) for grant in grants], [("run_checks", "granted")])
        self.assertEqual(made["agreed_checks"], [CHECK, QUOTED])
        state.validate_state(made)

    def test_given_checks_select_among_the_shown_commands(self) -> None:
        made = asked_state(kinds=("run_checks",), checks=(CHECK, QUOTED))
        made["agreed_checks"] = [list(QUOTED)]
        survey.apply_answers(
            made,
            {"answers": [{"id": "G-run_checks", "choice": "grant", "quote": "Run the tests."}]},
            now=LATER,
            checks=[QUOTED, {"id": "unit", "argv": list(CHECK)}, CHECK],
        )
        self.assertEqual(made["agreed_checks"], [QUOTED, CHECK])
        other = asked_state(kinds=("run_checks",), checks=(CHECK, QUOTED))
        survey.apply_answers(
            other, {"answers": [{"id": "G-run_checks", "choice": "grant", "quote": "ok"}]}, now=LATER, checks=[]
        )
        self.assertEqual(other["agreed_checks"], [])
        self.assertIs(state.is_granted(other, "run_checks"), True)

    def test_a_command_that_was_not_shown_is_never_agreed(self) -> None:
        made = asked_state(kinds=("run_checks",), checks=(CHECK,))
        before = copy.deepcopy(made)
        problems = problems_of(
            self,
            survey.apply_answers,
            made,
            {"answers": [{"id": "G-run_checks", "choice": "grant", "quote": "Run the tests."}]},
            now=LATER,
            checks=[CHECK, ["rm", "-rf", "build dir"]],
        )
        self.assertEqual(
            problems,
            ["payload.answers[0]: the command rm -rf 'build dir' was not shown in G-run_checks, "
             "so the owner did not agree to it"],
        )
        self.assertEqual(made, before)

    def test_refused_checks_agree_to_nothing(self) -> None:
        made = asked_state(kinds=("run_checks",), checks=(CHECK,))
        grants = survey.apply_answers(
            made,
            {"answers": [{"id": "G-run_checks", "choice": "refuse", "quote": "Do not run anything."}]},
            now=LATER,
            checks=[CHECK],
        )
        self.assertEqual([(grant["kind"], grant["decision"]) for grant in grants], [("run_checks", "refused")])
        self.assertEqual(made["agreed_checks"], [])
        state.validate_state(made)

    def test_the_language_follows_an_answer(self) -> None:
        made = asked_state()
        self.assertIsNone(made["language"])
        survey.apply_answers(
            made, {"answers": [{"id": "Q2", "text": "Сообщение.", "quote": "Покажи сообщение."}], "language": "ru"}, now=LATER
        )
        self.assertEqual(made["language"], "ru")
        survey.apply_answers(
            made, {"answers": [{"id": "Q1", "choice": "all", "quote": "todos"}], "language": "pt-BR"}, now=LATER
        )
        self.assertEqual(made["language"], "pt-BR")
        survey.apply_answers(
            made, {"answers": [{"id": "G-push", "choice": "refuse", "quote": "no"}], "language": None}, now=LATER
        )
        self.assertEqual(made["language"], "pt-BR")
        state.validate_state(made)

    def test_the_longest_language_tag_has_35_characters(self) -> None:
        longest = "en-" + "abcdefgh-" * 3 + "abcde"
        self.assertEqual(len(longest), 35)
        answer = [{"id": "Q2", "text": "x", "quote": "x"}]
        made = asked_state()
        survey.apply_answers(made, {"answers": answer, "language": longest}, now=LATER)
        self.assertEqual(made["language"], longest)
        made = asked_state()
        self.assertEqual(
            problems_of(self, survey.apply_answers, made, {"answers": answer, "language": longest + "f"}, now=LATER),
            ["payload.language: expected a language tag such as en or pt-BR, or null"],
        )
        self.assertIsNone(made["language"])

    def test_a_right_is_decided_by_grant_or_refuse_whatever_the_stored_options_are(self) -> None:
        # A stored question that was not built by this module: neither another
        # option of it nor a grant it does not offer decides a right.
        quote = "the owner's words"
        made = asked_state()
        question = state.find_question(made, "G-push")
        question["options"].append({"id": "later", "text": "Later", "consequence": "It is asked again."})
        state.validate_state(made)
        before = copy.deepcopy(made)
        self.assertEqual(
            problems_of(
                self, survey.apply_answers, made, {"answers": [{"id": "G-push", "choice": "later", "quote": quote}]}, now=LATER
            ),
            ["payload.answers[0].choice: G-push is decided only by grant or refuse"],
        )
        self.assertEqual(made, before)

        made = asked_state()
        question = state.find_question(made, "G-push")
        question["options"] = [
            {"id": "yes", "text": "Yes", "consequence": "It is pushed."},
            {"id": "no", "text": "No", "consequence": "It is not pushed."},
        ]
        state.validate_state(made)
        before = copy.deepcopy(made)
        for choice in ("grant", "yes"):
            with self.subTest(choice=choice):
                self.assertEqual(
                    problems_of(
                        self, survey.apply_answers, made, {"answers": [{"id": "G-push", "choice": choice, "quote": quote}]},
                        now=LATER,
                    ),
                    ["payload.answers[0].choice: G-push is decided only by grant or refuse"],
                )
                self.assertEqual(made, before)

    def test_delegating_technical_decisions_grants_nothing(self) -> None:
        made = asked_state()
        grants = survey.apply_answers(
            made,
            {"answers": [
                {"id": "Q1", "delegated": True, "quote": "Decide the technical details yourself."},
                {"id": "Q2", "delegated": True, "quote": "Decide the technical details yourself."},
            ]},
            now=LATER,
        )
        self.assertEqual(grants, [])
        self.assertEqual(made["grants"], [])
        self.assertEqual(made["agreed_checks"], [])
        self.assertEqual([item["id"] for item in state.open_questions(made)], ["G-push", "G-run_checks"])
        for kind in state.PERMISSION_KINDS:
            self.assertIs(state.is_granted(made, kind), False)

    def test_an_invalid_payload_changes_nothing(self) -> None:
        quote = "the owner's words"
        cases = (
            (None, "answers: expected an object"),
            ([], "answers: expected an object"),
            ("grant everything", "answers: expected an object"),
            ({}, "payload: missing answers"),
            ({"answers": []}, "payload.answers: expected at least one answer; silence answers nothing"),
            ({"answers": {"id": "Q1"}}, "payload.answers: expected at least one answer; silence answers nothing"),
            ({"answers": [{"id": "Q1", "choice": "all", "quote": quote}], "grants": ["push"]}, "payload: unknown grants"),
            ({"answers": ["Q1: all"]}, "payload.answers[0]: expected an object"),
            ({"answers": [{"choice": "all", "quote": quote}]}, "payload.answers[0]: missing id"),
            ({"answers": [{"id": "Q1", "choice": "all"}]}, "payload.answers[0]: missing quote"),
            (
                {"answers": [{"id": "Q1", "choice": "all", "quote": quote, "decision": "granted"}]},
                "payload.answers[0]: unknown decision",
            ),
            ({"answers": [{"id": "Q9", "choice": "all", "quote": quote}]}, "payload.answers[0].id: 'Q9' is not a question of this run"),
            ({"answers": [{"id": 1, "choice": "all", "quote": quote}]}, "payload.answers[0].id: 1 is not a question of this run"),
            ({"answers": [{"id": "Q1", "choice": "all", "quote": "  "}]}, "payload.answers[0].quote: the owner's own words are required"),
            ({"answers": [{"id": "Q1", "choice": "all", "quote": None}]}, "payload.answers[0].quote: the owner's own words are required"),
            (
                {"answers": [{"id": "Q1", "choice": "everyone", "quote": quote}]},
                "payload.answers[0].choice: 'everyone' is not an option of Q1 (all, admins)",
            ),
            (
                {"answers": [{"id": "Q2", "choice": "all", "quote": quote}]},
                "payload.answers[0].choice: 'all' is not an option of Q2 (no options: answer in words)",
            ),
            ({"answers": [{"id": "Q1", "choice": 1, "quote": quote}]}, "payload.answers[0].choice: expected the id of an option or null"),
            ({"answers": [{"id": "Q1", "text": ["all"], "quote": quote}]}, "payload.answers[0].text: expected a text or null"),
            ({"answers": [{"id": "Q1", "quote": quote}]}, "payload.answers[0]: an empty answer; give a choice, a text or a delegation"),
            (
                {"answers": [{"id": "Q1", "choice": None, "text": "   ", "delegated": False, "quote": quote}]},
                "payload.answers[0]: an empty answer; give a choice, a text or a delegation",
            ),
            (
                {"answers": [{"id": "Q1", "choice": "all", "delegated": True, "quote": quote}]},
                "payload.answers[0]: an answer is either a choice or a delegation, not both",
            ),
            ({"answers": [{"id": "Q1", "delegated": "yes", "quote": quote}]}, "payload.answers[0].delegated: expected true or false"),
            (
                {"answers": [{"id": "G-push", "delegated": True, "quote": "Decide the technical details yourself."}]},
                "payload.answers[0]: delegating technical decisions grants no right; "
                "G-push is decided only by the choice grant or refuse",
            ),
            (
                {"answers": [{"id": "G-push", "text": "Sure, go ahead and push.", "quote": quote}]},
                "payload.answers[0]: a right is never decided by free text; G-push needs the choice grant or refuse",
            ),
            (
                {"answers": [{"id": "G-push", "choice": "yes", "quote": quote}]},
                "payload.answers[0].choice: G-push is decided only by grant or refuse",
            ),
            (
                {"answers": [{"id": "G-push", "choice": "GRANT", "quote": quote}]},
                "payload.answers[0].choice: G-push is decided only by grant or refuse",
            ),
            (
                {"answers": [{"id": "G-push", "choice": "grant", "quote": ""}]},
                "payload.answers[0].quote: the owner's own words are required",
            ),
            (
                {"answers": [{"id": "Q1", "choice": "all", "quote": quote}, {"id": "Q1", "choice": "admins", "quote": quote}]},
                "payload.answers[1].id: Q1 is answered twice",
            ),
            ({"answers": [{"id": "Q2", "text": "x", "quote": quote}], "language": "english language"},
             "payload.language: expected a language tag such as en or pt-BR, or null"),
            ({"answers": [{"id": "Q2", "text": "x", "quote": quote}], "language": ""},
             "payload.language: expected a language tag such as en or pt-BR, or null"),
            ({"answers": [{"id": "Q2", "text": "x", "quote": quote}], "language": "en-" + "abcdefgh-" * 4 + "x"},
             "payload.language: expected a language tag such as en or pt-BR, or null"),
            ({"answers": [{"id": "Q2", "text": "x", "quote": quote}], "language": 7},
             "payload.language: expected a language tag such as en or pt-BR, or null"),
        )
        for payload, problem in cases:
            with self.subTest(problem=problem):
                made = asked_state()
                before = copy.deepcopy(made)
                given = copy.deepcopy(payload)
                self.assertEqual(problems_of(self, survey.apply_answers, made, payload, now=LATER, checks=[CHECK]), [problem])
                self.assertEqual(made, before)
                self.assertEqual(payload, given)

    def test_a_resolved_question_is_not_answered_again(self) -> None:
        made = asked_state()
        survey.apply_answers(made, {"answers": [{"id": "G-push", "choice": "refuse", "quote": "No."}]}, now=LATER)
        before = copy.deepcopy(made)
        problems = problems_of(
            self, survey.apply_answers, made, {"answers": [{"id": "G-push", "choice": "grant", "quote": "Yes."}]}, now=LATER
        )
        self.assertEqual(problems, ["payload.answers[0].id: G-push is already resolved"])
        self.assertEqual(made, before)
        self.assertIs(state.is_granted(made, "push"), False)

    def test_one_invalid_answer_discards_the_valid_ones_too(self) -> None:
        made = asked_state()
        before = copy.deepcopy(made)
        payload = {
            "answers": [
                {"id": "Q1", "choice": "all", "quote": "Everyone."},
                {"id": "G-push", "choice": "grant", "quote": "Push is fine."},
                {"id": "G-run_checks", "choice": "grant", "quote": "Run them."},
                {"id": "Q2", "quote": "..."},
                {"id": "Q7", "text": "?", "quote": "?"},
            ],
            "language": "ru",
        }
        problems = problems_of(self, survey.apply_answers, made, payload, now=LATER, checks=[CHECK])
        self.assertEqual(
            problems,
            [
                "payload.answers[3]: an empty answer; give a choice, a text or a delegation",
                "payload.answers[4].id: 'Q7' is not a question of this run",
            ],
        )
        self.assertEqual(made, before)
        self.assertEqual((made["grants"], made["agreed_checks"], made["language"]), ([], [], None))
        self.assertEqual(len(state.open_questions(made)), 4)

    def test_a_time_that_is_not_a_time_is_refused_before_anything_changes(self) -> None:
        made = asked_state()
        before = copy.deepcopy(made)
        with self.assertRaises(StateError):
            survey.apply_answers(made, {"answers": [{"id": "Q1", "choice": "all", "quote": "x"}]}, now="yesterday")
        self.assertEqual(made, before)

    def test_an_answer_with_a_credential_is_refused_and_not_rewritten(self) -> None:
        secret = "ghp_" + "a1B2" * 9
        made = asked_state()
        before = copy.deepcopy(made)
        with self.assertRaises(ValidationError) as caught:
            survey.apply_answers(
                made,
                {"answers": [
                    {"id": "Q2", "text": f"use {secret} here", "quote": f"my token is {secret}"},
                    {"id": "G-push", "choice": "grant", "quote": f"push with {secret}"},
                ]},
                now=LATER,
            )
        problems = "\n".join(caught.exception.problems)
        for place in ("answers[0].text", "answers[0].quote", "answers[1].quote"):
            self.assertIn(place, problems)
        self.assertIn("looks like it holds a credential", problems)
        self.assertNotIn(secret, problems + caught.exception.message)
        self.assertEqual(made, before)

    def test_an_answer_keeps_its_words(self) -> None:
        """An identifier after the word "token" is an answer, not a value to hide."""
        made = asked_state()
        text = "Rename the token refreshTokenExpiresInSeconds to ttl"
        survey.apply_answers(made, {"answers": [{"id": "Q2", "text": text, "quote": text}]}, now=LATER)
        answer = state.find_question(made, "Q2")["answer"]
        self.assertEqual((answer["text"], answer["quote"]), (text, text))
        state.validate_state(made)



class RecoveryInTheWakeUpQuestionTest(unittest.TestCase):
    """The question about wake-ups says what happens after a Claude usage limit; no second question is asked."""

    def asked(self, made: dict[str, Any]) -> tuple[str, str, str]:
        (question,) = survey.permission_questions(made, ["background"], [])
        self.assertEqual((question["id"], question["permission"]), ("G-background", "background"))
        grant, refuse = question["options"]
        self.assertEqual((grant["id"], refuse["id"]), (survey.GRANT, survey.REFUSE))
        return question["text"], grant["consequence"], refuse["consequence"]

    def test_a_run_that_recovers_automatically_says_so_in_the_one_question(self) -> None:
        made = make_state()
        self.assertIs(made["policy"]["recovery"]["auto"], True)
        text, granted, refused = self.asked(made)
        for part in ("May a scheduled or background session continue this run",
                     "a wake-up also continues the run after a Claude usage limit, once the limit is over as recorded",
                     "on by default for new runs", "/gvidanto:config set recovery.auto off", "--recovery manual",
                     "never uses paid usage credits", "never uses a model outside the policy of this run"):
            self.assertIn(part, text)
        for part in ("After a Claude usage limit, a wake-up within the agreement continues the run",
                     "a bounded number of times", "never on paid usage credits"):
            self.assertIn(part, granted)
        self.assertIn("Manual operation", refused)
        self.assertIn("after a Claude usage limit as well: nothing recovers by itself", refused)
        self.assertIn("/gvidanto:resume", refused)
        # One question about wake-ups, whatever else is asked: recovery is no right of its own.
        every = survey.permission_questions(made, state.PERMISSION_KINDS, [CHECK])
        self.assertEqual([item["permission"] for item in every].count("background"), 1)
        self.assertNotIn("recovery", state.PERMISSION_KINDS)

    def test_a_run_with_manual_recovery_and_a_run_without_a_policy_say_that_a_limit_stays_with_the_owner(self) -> None:
        manual = make_state()
        manual["policy"]["recovery"]["auto"] = False
        earlier = make_state()
        earlier["policy"] = None
        for made in (manual, earlier):
            text, granted, refused = self.asked(state.validate_state(made))
            self.assertIn("Recovery after a Claude usage limit is manual for this run: a wake-up never ends a limit",
                          text)
            self.assertIn("A Claude usage limit is not ended by a wake-up in this run", granted)
            self.assertIn("After a Claude usage limit as well, you continue with /gvidanto:resume.", refused)
            for part in (text, granted, refused):
                self.assertNotIn("automatic recovery", part)
                self.assertNotIn("also continues the run after a Claude usage limit", part)

    def test_the_other_questions_are_as_they_were(self) -> None:
        made = make_state()
        bare = make_state()
        bare["policy"] = None
        kinds = [kind for kind in state.PERMISSION_KINDS if kind != "background"]
        self.assertEqual(survey.permission_questions(made, kinds, [CHECK]),
                         survey.permission_questions(bare, kinds, [CHECK]))


if __name__ == "__main__":
    unittest.main()
