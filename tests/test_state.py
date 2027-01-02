"""Tests for the state schema and its helpers (P1-AC10, P1-AC12, R-SCOPE-1)."""

from __future__ import annotations

from pathlib import Path

import copy
import unittest

import _support  # noqa: F401

from gvidanto import models, state
from gvidanto.errors import StateError, ValidationError

NOW = "2030-01-01T00:00:00Z"
LATER = "2030-01-02T00:00:00Z"
SHA_A = "1" * 40
SHA_B = "2" * 40


def minimal() -> dict:
    """A valid state written out by hand, so that it does not depend on ``new_state``."""
    return {
        "schema": 9, "history": {"upload": "no", "records_public": False, "retention_days": 90, "detail": "standard"},
        "project_id": "reports-export",
        "revision": 0,
        "created_at": NOW,
        "updated_at": NOW,
        "language": None,
        "timezone": None,
        "repo": {"host": None, "slug": None, "target": "main", "backend": "none", "push": False},
        "request": {"text": "Add report export", "plan_source": None, "plan_only": False, "requester": None,
                    "merge_method": None, "target_checks": "auto"},
        "mode": "GOAL",
        "detection": {"mode": "GOAL", "stages": [], "evidence": [], "ambiguous_order": False},
        "prep": "SURVEY",
        "survey": None,
        "questions": [],
        "grants": [],
        "agreed_checks": [],
        "plan": None,
        "plan_version": 0,
        "execution": {"current": None, "phases": {}},
        "wait": None,
        "operations": [],
        "lease": None,
        "pause_requested": False,
        "counters": {"survey_rounds": 0, "actions": 0},
        "views": {},
        "loop_limits": {"same_error": 2, "fix_rounds": 2, "after_analysis": 1},
        "issued": None,
        "limit": None,
        "answers": [],
        "wakeups": {"observed": 0, "last_at": None, "complete": True},
        "policy": {
            "models": {"mode": "auto", "priority": ["fable", "opus", "sonnet"], "return_preferred": True},
            "roles": {"manager": ["opus", "sonnet", "fable"], "planner": ["fable", "opus", "sonnet"],
                      "implementer": ["opus", "fable", "sonnet"], "reviewer": ["fable", "opus", "sonnet"],
                      "expert": ["fable", "opus", "sonnet"]},
            "recovery": {"auto": True, "max_attempts": 3, "cooldown_minutes": 60, "intervals": [30, 60, 90, 130],
                         "long_interval_minutes": 300, "max_wait_days": 7, "reset_margin_minutes": 2},
            "reports": {"detail": "standard", "model_switches": True, "recovery_time": True},
            "review": {
                "routing": "adaptive", "prefer_different": True, "second_pass": True, "max_rounds": 4,
                "minor_rounds": 2, "suggestions": "report", "style": "ignore",
                "tiers": {"simple": ["sonnet", "opus", "fable"], "normal": ["opus", "fable", "sonnet"],
                          "complex": ["fable", "opus", "sonnet"], "sensitive": ["fable", "opus", "sonnet"]},
                "basis": {"simple": "default", "normal": "default", "complex": "default", "sensitive": "default"},
            },
            "expert": {
                "effort": "max", "specialization": "auto", "prefer_different": True, "max_per_dispute": 2,
                "experiments": True, "experiment_minutes": 15,
            },
        },
        "planning": {
            "mode": "auto", "review": True, "evidence": True, "ordered": False, "asked": [], "stage": None,
            "corrections": 0, "gaps": [], "reviews": [], "versions": [],
        },
        "recovery": {"skipped": {}, "attempts": 0, "last_attempt_at": None, "exhausted": False, "manager": None,
                     "last_models": {}, "since": None, "step": 0, "issue": None, "waited": 0},
        "workflow": None,
        "technical": {},
        "views_before": {},
    }


def open_question(identifier: str = "Q1") -> dict:
    return {
        "id": identifier,
        "kind": "product",
        "permission": None,
        "text": "Which rows are exported?",
        "options": [
            {"id": "all", "text": "All rows that match the filters", "consequence": "Larger files"},
            {"id": "page", "text": "Only the open page", "consequence": "Several downloads"},
        ],
        "recommended": "all",
        "material": True,
        "round": 1,
        "reason": None,
        "status": "open",
        "answer": None,
    }


def resolved_question(identifier: str = "Q2") -> dict:
    item = open_question(identifier)
    item["status"] = "resolved"
    item["answer"] = {"choice": "all", "text": None, "delegated": False, "quote": "All pages by filter.", "at": NOW}
    return item


def permission_question(kind: str = "push") -> dict:
    return {
        "id": f"G-{kind}",
        "kind": "permission",
        "permission": kind,
        "text": "May the phase branch be pushed to example/reports?",
        "options": [
            {"id": "grant", "text": "Yes", "consequence": "The branch appears on the server"},
            {"id": "refuse", "text": "No", "consequence": "The work stays local"},
        ],
        "recommended": None,
        "material": True,
        "round": 1,
        "reason": None,
        "status": "open",
        "answer": None,
    }


def grant(kind: str = "push", decision: str = "granted", *, expires_at: str | None = None) -> dict:
    return {
        "kind": kind,
        "decision": decision,
        "scope": {"project_id": "reports-export", "repo": "example/reports", "branch": "main"},
        "question_id": f"G-{kind}",
        "quote": "Yes, push the branch.",
        "at": NOW,
        "expires_at": expires_at,
    }


def phase_record(stage: str = "READY") -> dict:
    return {
        "stage": stage,
        "branch": None,
        "worktree": None,
        "base_sha": None,
        "head_sha": None,
        "pr": None,
        "round": 0,
        "review_run": None,
        "commits": [],
        "verifications": [],
        "reviews": [],
        "open_findings": [],
        "fix_rounds": 0,
        "pending_fix": None,
        "merge": None,
        "post_merge": None,
        "loop": {"unsuccessful": 0, "since_analysis": 0, "failures": [], "streaks": {}, "methods": [],
                 "analysis": None, "analyses": [], "owner_rounds": 0, "owner_since": None},
        "disputes": {"pending": None, "results": [], "contested": [], "count": 0},
        "waiting": None,
        "updates": {"count": 0, "active": None, "published": None, "unchanged": None, "asked": None, "analyses": [],
                    "foreign": None, "merged_by": None, "target_failed": [], "kept": [], "held": None},
        "routing": None,
        "review_limit": None,
        "accepted": None,
        "technical": None,
        "experiments": [],
        "voided": None,
    }


def routing_record(**changes) -> dict:
    """Why a review round is reviewed as it is, with values the validator accepts."""
    return {
        "round": 1, "base_sha": SHA_A, "head_sha": SHA_B, "risk": "sensitive",
        "reasons": [{"code": "security_path", "files": ["src/auth.py"], "count": 1}], "files": 2, "lines": 14,
        "passes": 2, "authors": [{"model": "opus", "basis": "named"}], **changes,
    }


def two_phase_plan() -> dict:
    return {
        "goal": "Export of the report",
        "phases": [
            {"id": "P1", "title": "CSV generation", "criteria": []},
            {"id": "P2", "title": "Download", "criteria": []},
        ],
    }


def rich() -> dict:
    value = minimal()
    value["prep"] = "EXEC"
    value["language"] = "en"
    value["repo"] = {"host": "github.example", "slug": "example/reports", "target": "main", "backend": "sim", "push": True}
    value["request"]["plan_source"] = {"path": "docs/EXPORT_PLAN.md", "sha256": "a" * 64, "commit": None}
    value["survey"] = {"understanding": "Export on the report screen", "facts": [], "risks": [], "rounds": 1}
    value["questions"] = [open_question("Q1"), resolved_question("Q2"), permission_question("push")]
    value["grants"] = [grant("push"), grant("deploy", "refused")]
    value["agreed_checks"] = [["python", "-m", "unittest"]]
    value["plan"] = two_phase_plan()
    value["plan_version"] = 1
    record = phase_record("REVIEW")
    record.update({"branch": "gvidanto/reports-export/p1", "base_sha": SHA_A, "head_sha": SHA_B, "pr": 3, "round": 1})
    value["execution"] = {"current": "P1", "phases": {"P1": record}}
    value["wait"] = {"state": "WAIT_CHECKS", "since": NOW, "observation": "o", "next_step": "n", "wake": "manual",
                     "actor": "checks", "deadline": LATER}
    value["views"] = {"PLAN.md": "0" * 64}
    return value


class Base(unittest.TestCase):
    def problems(self, value) -> list[str]:
        with self.assertRaises(ValidationError) as caught:
            state.validate_state(value)
        self.assertEqual(caught.exception.code, "INVALID")
        self.assertTrue(caught.exception.problems, "a refusal must say what is wrong")
        return caught.exception.problems

    def assert_one_problem(self, value, fragment: str) -> None:
        """Exactly one rule objects, and it names the field."""
        found = self.problems(value)
        self.assertEqual(len(found), 1, found)
        self.assertIn(fragment, found[0])


class ValidFormsTest(Base):
    def test_handwritten_states_are_accepted_and_returned_unchanged(self):
        for value in (minimal(), rich()):
            before = copy.deepcopy(value)
            self.assertIs(state.validate_state(value), value)
            self.assertEqual(value, before)

    def test_every_stage_name_is_accepted(self):
        for prep in ("SURVEY", "ASK", "PLAN"):
            value = minimal()
            value["prep"] = prep
            state.validate_state(value)
        for prep in ("SHOW", "ORDER", "EXEC", "DONE"):
            value = rich()
            value["prep"] = prep
            state.validate_state(value)
        for stage in ("READY", "IMPLEMENT", "VERIFY", "PR", "REVIEW", "FIX", "MERGE_CHECK", "MERGING",
                      "POST_MERGE", "DONE", "STOPPED"):
            value = rich()
            value["execution"]["phases"]["P1"]["stage"] = stage
            if stage in ("MERGING", "POST_MERGE"):
                value["execution"]["phases"]["P1"]["merge"] = {
                    "head": SHA_A, "base": SHA_B, "method": None, "merge_sha": None, "merged_at": None,
                    "external": False,
                    "accepted": None,
                }
            state.validate_state(value)
        for wait in ("NEEDS_OWNER", "WAIT_PERMISSION", "WAIT_CHECKS", "WAIT_EXTERNAL_REVIEW", "WAIT_LIMIT",
                     "PAUSED", "BLOCKED", "DONE"):
            value = rich()
            value["wait"]["state"] = wait
            state.validate_state(value)

    def test_the_constants_are_the_documented_lists(self):
        self.assertEqual(state.SCHEMA, 9)
        self.assertEqual(
            state.PERMISSION_KINDS,
            ("state_write", "push", "pull_request", "merge", "comment", "deploy", "paid", "background", "run_checks",
             "rewrite"),
        )
        self.assertEqual(state.PREP_STAGES, ("SURVEY", "ASK", "PLAN", "COVERAGE", "SHOW", "ORDER", "EXEC", "DONE"))
        self.assertEqual(
            state.PHASE_STAGES,
            ("READY", "IMPLEMENT", "VERIFY", "PR", "REVIEW", "FIX", "DISPUTE", "ANALYZE", "MERGE_CHECK", "MERGING",
             "POST_MERGE", "DONE", "STOPPED"),
        )
        self.assertEqual(
            state.WAIT_STATES,
            ("NEEDS_OWNER", "WAIT_PERMISSION", "WAIT_CHECKS", "WAIT_EXTERNAL_REVIEW", "WAIT_LIMIT", "PAUSED",
             "BLOCKED", "DONE"),
        )
        self.assertEqual(state.WAIT_ACTORS, ("owner", "checks", "reviewer", "service", "none"))
        self.assertEqual(state.VIEW_NAMES, ("PLAN.md", "DECISIONS.md", "STATUS.md"))


class TopLevelTest(Base):
    def test_only_an_object_is_a_state(self):
        for value in (None, [], "state", 5, True):
            with self.subTest(value=value):
                self.assertEqual(self.problems(value), ["expected an object"])

    def test_every_field_is_required(self):
        for key in minimal():
            with self.subTest(key=key):
                value = minimal()
                del value[key]
                self.assert_one_problem(value, f"missing {key}")

    def test_an_unknown_field_is_refused(self):
        value = minimal()
        value["approved"] = True
        self.assert_one_problem(value, "unknown approved")

    def test_a_key_that_is_not_text_is_a_validation_error(self):
        value = minimal()
        value[7] = "x"
        value[("a", "b")] = "y"
        found = self.problems(value)
        self.assertEqual(len(found), 1)
        self.assertIn("unknown", found[0])
        self.assertIn("7", found[0])

    def test_every_field_has_one_type(self):
        wrong = {
            "planning": [],
            "schema": "1",
            "project_id": 5,
            "revision": "0",
            "created_at": 5,
            "updated_at": None,
            "language": 5,
            "timezone": 5,
            "repo": [],
            "request": "text",
            "mode": None,
            "detection": [],
            "prep": 1,
            "survey": [],
            "questions": {},
            "grants": {},
            "agreed_checks": {},
            "plan": [],
            "plan_version": "1",
            "execution": [],
            "wait": "PAUSED",
            "operations": {},
            "lease": [],
            "pause_requested": 0,
            "counters": [],
            "views": [],
            "views_before": [],
            "loop_limits": [],
            "issued": "IMPLEMENT",
            "limit": True,
            "answers": {},
            "wakeups": [],
            "policy": [],
            "recovery": None,
            "workflow": [],
            "technical": [],
            "history": None,
        }
        self.assertEqual(set(wrong), set(minimal()))
        for key, bad in wrong.items():
            with self.subTest(key=key):
                value = minimal()
                value[key] = bad
                found = self.problems(value)
                self.assertEqual(len(found), 1, found)
                self.assertTrue(found[0].startswith(f"{key}: expected "), found[0])

    def test_how_a_run_updates_its_branches_is_checked(self):
        good = dict(state.WORKFLOW_DEFAULTS)
        for change, problem in (
            ({"auto_update": 1}, "workflow.auto_update"), ({"update_method": "squash"}, "workflow.update_method"),
            ({"max_updates": 4}, "workflow.max_updates"), ({"max_recoveries": 0}, "workflow.max_recoveries"),
            ({"more": 1}, "workflow: expected exactly"),
        ):
            with self.subTest(change=change):
                value = minimal()
                value["workflow"] = {**good, **change}
                self.assert_one_problem(value, problem)
        value = minimal()
        value["workflow"], value["technical"] = good, {"gate_wait": 3}
        state.validate_state(copy.deepcopy(value))
        for wrong in ({"other": 1}, {"gate_wait": 0}, {"gate_wait": True}):
            value["technical"] = wrong
            self.assert_one_problem(value, "technical: expected")

    def test_a_run_of_schema_8_gets_no_update_and_no_attempt_by_itself(self):
        old = before_schema_9(copy.deepcopy(minimal()))
        old["schema"] = 8
        old["execution"]["phases"]["P1"] = {"stage": "REVIEW"}
        new = state.upgrade(copy.deepcopy(old))
        self.assertEqual((new["schema"], new["workflow"], new["technical"]), (9, None, {}))
        self.assertEqual(new["execution"]["phases"]["P1"]["updates"], state.new_updates())
        old["technical"] = {}
        self.assertEqual(state.upgrade(copy.deepcopy(old))["schema"], 8)  # what does not fit is not guessed at

    def test_true_and_false_are_not_numbers(self):
        for key in ("schema", "revision", "plan_version"):
            with self.subTest(key=key):
                value = minimal()
                value[key] = True
                self.assert_one_problem(value, f"{key}: expected int")

    def test_a_number_is_not_a_flag(self):
        value = minimal()
        value["pause_requested"] = 1
        self.assert_one_problem(value, "pause_requested: expected bool")

    def test_all_wrong_types_are_reported_together(self):
        value = minimal()
        value["revision"] = "0"
        value["mode"] = 3
        value["views"] = None
        found = self.problems(value)
        self.assertEqual(len(found), 3)
        self.assertEqual({item.split(":")[0] for item in found}, {"revision", "mode", "views"})

    def test_all_broken_rules_are_reported_together(self):
        value = minimal()
        value["mode"] = "FREE"
        value["revision"] = -1
        value["repo"]["backend"] = "ftp"
        found = self.problems(value)
        self.assertEqual(len(found), 3)

    def test_another_schema_is_refused(self):
        for schema in (0, 1, 2, 3, 4, 5, 6, 7, 8, 10):
            with self.subTest(schema=schema):
                value = minimal()
                value["schema"] = schema
                self.assert_one_problem(value, "schema:")

    def test_project_identifier_must_be_well_formed(self):
        for bad in ("", "Reports", "reports export", "../reports", "-reports", "a" * 49, "reports/export", "nul"):
            with self.subTest(bad=bad):
                value = minimal()
                value["project_id"] = bad
                self.assert_one_problem(value, "project_id:")

    def test_revision_is_not_negative(self):
        value = minimal()
        value["revision"] = -1
        self.assert_one_problem(value, "revision:")

    def test_times_have_the_stored_form(self):
        for key in ("created_at", "updated_at"):
            for bad in ("", "yesterday", "2030-01-01", "2030-01-01T00:00:00+00:00", "2030-13-01T00:00:00Z"):
                with self.subTest(key=key, bad=bad):
                    value = minimal()
                    value[key] = bad
                    self.assert_one_problem(value, f"{key}: expected a time")

    def test_mode_and_preparation_stage_are_closed_lists(self):
        value = minimal()
        value["mode"] = "goal"
        self.assert_one_problem(value, "mode:")
        value = minimal()
        value["prep"] = "IMPLEMENT"
        self.assert_one_problem(value, "prep:")

    def test_counters_are_numbers_from_zero(self):
        for bad in (-1, True, "3", 1.5, None):
            with self.subTest(bad=bad):
                value = minimal()
                value["counters"]["survey_rounds"] = bad
                self.assert_one_problem(value, "counters.survey_rounds:")

    def test_views_hold_hashes_of_the_generated_files_only(self):
        value = minimal()
        value["views"] = {"NOTES.md": "0" * 64}
        self.assert_one_problem(value, "views.NOTES.md:")
        value = minimal()
        value["views"] = {"PLAN.md": 5}
        self.assert_one_problem(value, "views.PLAN.md:")


class RepoAndRequestTest(Base):
    def test_repo_fields_are_exact(self):
        value = minimal()
        del value["repo"]["push"]
        self.assert_one_problem(value, "repo: missing push")
        value = minimal()
        value["repo"]["token"] = "x"
        self.assert_one_problem(value, "repo: unknown token")

    def test_repo_values(self):
        cases = (
            ("host", 5, "repo.host:"),
            ("slug", ["example", "reports"], "repo.slug:"),
            ("target", "", "repo.target:"),
            ("target", None, "repo.target:"),
            ("backend", "github", "repo.backend:"),
            ("backend", None, "repo.backend:"),
            ("push", "yes", "repo.push:"),
            ("push", 1, "repo.push:"),
        )
        for key, bad, fragment in cases:
            with self.subTest(key=key, bad=bad):
                value = minimal()
                value["repo"][key] = bad
                self.assert_one_problem(value, fragment)

    def test_every_backend_name_is_accepted(self):
        for backend in ("sim", "rest", "none"):
            value = minimal()
            value["repo"]["backend"] = backend
            state.validate_state(value)

    def test_request_fields_are_exact(self):
        value = minimal()
        del value["request"]["requester"]
        self.assert_one_problem(value, "request: missing requester")
        value = minimal()
        value["request"]["approved"] = True
        self.assert_one_problem(value, "request: unknown approved")

    def test_request_values(self):
        cases = (
            ("text", "", "request.text:"),
            ("text", "   \n", "request.text:"),
            ("text", None, "request.text:"),
            ("plan_only", "no", "request.plan_only:"),
            ("plan_only", 0, "request.plan_only:"),
            ("requester", 7, "request.requester:"),
            ("plan_source", "docs/PLAN.md", "request.plan_source:"),
            ("plan_source", {"path": "docs/PLAN.md"}, "request.plan_source:"),
            ("plan_source", {"path": "a", "sha256": "b", "commit": None, "extra": 1}, "request.plan_source:"),
            ("plan_source", {"path": 5, "sha256": "b", "commit": None}, "request.plan_source.path:"),
            ("plan_source", {"path": "", "sha256": "b", "commit": None}, "request.plan_source.path:"),
            ("plan_source", {"path": "a", "sha256": None, "commit": None}, "request.plan_source.sha256:"),
            ("plan_source", {"path": "a", "sha256": "b", "commit": 5}, "request.plan_source.commit:"),
        )
        for key, bad, fragment in cases:
            with self.subTest(key=key, bad=bad):
                value = minimal()
                value["request"][key] = bad
                self.assert_one_problem(value, fragment)

    def test_a_plan_source_with_or_without_a_commit_is_accepted(self):
        for commit in (None, SHA_A):
            value = minimal()
            value["request"]["plan_source"] = {"path": "docs/PLAN.md", "sha256": "a" * 64, "commit": commit}
            state.validate_state(value)


class QuestionTest(Base):
    def with_question(self, item) -> dict:
        value = minimal()
        value["questions"] = [item]
        return value

    def test_a_question_is_an_object_with_exact_fields(self):
        self.assert_one_problem(self.with_question("Q1"), "questions[0]: expected an object")
        item = open_question()
        del item["material"]
        self.assert_one_problem(self.with_question(item), "questions[0]: missing material")
        item = open_question()
        item["approved"] = True
        self.assert_one_problem(self.with_question(item), "questions[0]: unknown approved")

    def test_question_values(self):
        cases = (
            ("id", "", "questions[0].id:"),
            ("id", 1, "questions[0].id:"),
            ("kind", "technical", "questions[0].kind:"),
            ("permission", "push", "questions[0].permission:"),
            ("text", "  ", "questions[0].text:"),
            ("text", None, "questions[0].text:"),
            ("options", None, "questions[0].options:"),
            ("options", ["all"], "questions[0].options[0]:"),
            ("options", [{"id": "all", "text": "All"}], "questions[0].options[0]:"),
            ("options", [{"id": "a", "text": "A", "consequence": "c", "extra": 1}], "questions[0].options[0]:"),
            ("options", [{"id": 1, "text": "A", "consequence": "c"}], "questions[0].options[0]:"),
            ("options", [{"id": "a", "text": None, "consequence": "c"}], "questions[0].options[0]:"),
            ("options", [{"id": "a", "text": "A", "consequence": ["c"]}], "questions[0].options[0]:"),
            ("recommended", 1, "questions[0].recommended:"),
            ("reason", ["because"], "questions[0].reason:"),
            ("material", "yes", "questions[0].material:"),
            ("material", 1, "questions[0].material:"),
            ("round", -1, "questions[0].round:"),
            ("round", True, "questions[0].round:"),
            ("round", "1", "questions[0].round:"),
            ("status", "answered", "questions[0].status:"),
            ("status", None, "questions[0].status:"),
        )
        for key, bad, fragment in cases:
            with self.subTest(key=key, bad=bad):
                item = open_question()
                item[key] = bad
                self.assert_one_problem(self.with_question(item), fragment)

    def test_the_second_option_is_checked_too(self):
        item = open_question()
        item["options"][1] = {"id": "page"}
        self.assert_one_problem(self.with_question(item), "questions[0].options[1]:")

    def test_a_permission_question_names_a_known_right(self):
        for bad in (None, "admin", "PUSH"):
            with self.subTest(bad=bad):
                item = permission_question()
                item["permission"] = bad
                self.assert_one_problem(self.with_question(item), "questions[0].permission:")

    def test_every_right_can_be_asked(self):
        for kind in state.PERMISSION_KINDS:
            state.validate_state(self.with_question(permission_question(kind)))

    def test_an_open_question_has_no_answer(self):
        item = open_question()
        item["answer"] = resolved_question()["answer"]
        self.assert_one_problem(self.with_question(item), "an open question has no answer")

    def test_a_resolved_question_needs_a_complete_answer(self):
        item = resolved_question()
        item["answer"] = None
        self.assert_one_problem(self.with_question(item), "questions[0].answer:")
        item = resolved_question()
        del item["answer"]["quote"]
        self.assert_one_problem(self.with_question(item), "questions[0].answer:")
        item = resolved_question()
        item["answer"]["approved"] = True
        self.assert_one_problem(self.with_question(item), "questions[0].answer:")

    def test_answer_values(self):
        cases = (
            ("quote", "", "questions[0].answer.quote:"),
            ("quote", "   ", "questions[0].answer.quote:"),
            ("quote", None, "questions[0].answer.quote:"),
            ("delegated", "no", "questions[0].answer.delegated:"),
            ("delegated", 0, "questions[0].answer.delegated:"),
            ("at", "now", "questions[0].answer.at:"),
            ("at", None, "questions[0].answer.at:"),
            ("choice", 1, "questions[0].answer.choice:"),
            ("text", ["free"], "questions[0].answer.text:"),
        )
        for key, bad, fragment in cases:
            with self.subTest(key=key, bad=bad):
                item = resolved_question()
                item["answer"][key] = bad
                self.assert_one_problem(self.with_question(item), fragment)

    def test_a_product_question_may_be_delegated(self):
        item = resolved_question()
        item["answer"] = {"choice": None, "text": None, "delegated": True, "quote": "Decide it yourself.", "at": NOW}
        state.validate_state(self.with_question(item))

    def test_a_right_cannot_be_delegated(self):
        """R-SURVEY-3: delegation grants no additional right."""
        item = permission_question()
        item["status"] = "resolved"
        item["answer"] = {"choice": None, "text": None, "delegated": True, "quote": "Decide it yourself.", "at": NOW}
        self.assert_one_problem(self.with_question(item), "a right cannot be delegated")

    def test_question_identifiers_are_unique(self):
        value = minimal()
        value["questions"] = [open_question("Q1"), resolved_question("Q1")]
        self.assert_one_problem(value, "questions[1].id: 'Q1' is used twice")

    def test_a_problem_names_the_position_of_the_question(self):
        value = minimal()
        bad = open_question("Q3")
        bad["material"] = None
        value["questions"] = [open_question("Q1"), open_question("Q2"), bad]
        self.assert_one_problem(value, "questions[2].material:")


class GrantTest(Base):
    def with_grant(self, item) -> dict:
        value = minimal()
        value["grants"] = [item]
        return value

    def test_a_grant_is_an_object_with_exact_fields(self):
        self.assert_one_problem(self.with_grant("push"), "grants[0]: expected an object")
        item = grant()
        del item["quote"]
        self.assert_one_problem(self.with_grant(item), "grants[0]: missing quote")
        item = grant()
        item["by"] = "the reviewer"
        self.assert_one_problem(self.with_grant(item), "grants[0]: unknown by")

    def test_grant_values(self):
        cases = (
            ("kind", "admin", "grants[0].kind:"),
            ("kind", None, "grants[0].kind:"),
            ("decision", "yes", "grants[0].decision:"),
            ("decision", True, "grants[0].decision:"),
            ("scope", None, "grants[0].scope:"),
            ("scope", {"project_id": "reports-export"}, "grants[0].scope:"),
            ("scope", {"project_id": "reports-export", "repo": None, "branch": "main", "all": True}, "grants[0].scope:"),
            ("scope", {"project_id": "reports-export", "repo": 5, "branch": "main"}, "grants[0].scope.repo:"),
            ("scope", {"project_id": "reports-export", "repo": None, "branch": ""}, "grants[0].scope.branch:"),
            ("scope", {"project_id": "reports-export", "repo": None, "branch": None}, "grants[0].scope.branch:"),
            ("quote", "", "grants[0].quote:"),
            ("quote", "  ", "grants[0].quote:"),
            ("quote", None, "grants[0].quote:"),
            ("at", "today", "grants[0].at:"),
            ("expires_at", "never", "grants[0].expires_at:"),
            ("expires_at", 5, "grants[0].expires_at:"),
            ("question_id", 5, "grants[0].question_id:"),
        )
        for key, bad, fragment in cases:
            with self.subTest(key=key, bad=bad):
                item = grant()
                item[key] = bad
                self.assert_one_problem(self.with_grant(item), fragment)

    def test_a_decision_made_for_another_task_does_not_apply(self):
        """R-SCOPE-1: permissions are not carried into a new task."""
        item = grant()
        item["scope"]["project_id"] = "other-task"
        self.assert_one_problem(self.with_grant(item), "another task")

    def test_a_grant_may_have_no_repository_no_question_and_an_expiry(self):
        item = grant(expires_at=LATER)
        item["scope"]["repo"] = None
        item["question_id"] = None
        state.validate_state(self.with_grant(item))

    def test_a_command_is_a_list_of_texts(self):
        for bad in ("python -m unittest", [], ["python", 3], [["python"]], None):
            with self.subTest(bad=bad):
                value = minimal()
                value["agreed_checks"] = [["python", "-m", "unittest"], bad]
                self.assert_one_problem(value, "agreed_checks[1]:")


class ExecutionTest(Base):
    def with_record(self, record, phase_id: str = "P1", current=None) -> dict:
        value = minimal()
        value["execution"] = {"current": current, "phases": {phase_id: record}}
        return value

    def test_execution_fields_are_exact(self):
        value = minimal()
        value["execution"] = {"current": None}
        self.assert_one_problem(value, "execution: missing phases")
        value = minimal()
        value["execution"]["merged"] = True
        self.assert_one_problem(value, "execution: unknown merged")

    def test_execution_values(self):
        value = minimal()
        value["execution"]["current"] = 1
        self.assert_one_problem(value, "execution.current:")
        value = minimal()
        value["execution"]["phases"] = []
        self.assert_one_problem(value, "execution.phases:")

    def test_the_current_phase_has_a_record(self):
        self.assert_one_problem(self.with_record(phase_record(), current="P2"), "execution.current:")
        state.validate_state(self.with_record(phase_record(), current="P1"))

    def test_a_phase_key_is_a_phase_identifier(self):
        for bad in ("../P1", "P 1", "", "a/b", "NUL", "P1.", "a..b", "x.lock"):
            with self.subTest(bad=bad):
                self.assert_one_problem(self.with_record(phase_record(), bad), "not a phase identifier")

    def test_a_record_is_an_object_with_exact_fields(self):
        self.assert_one_problem(self.with_record("READY"), "execution.phases[P1]: expected an object")
        for key in phase_record():
            with self.subTest(key=key):
                record = phase_record()
                del record[key]
                self.assert_one_problem(self.with_record(record), f"execution.phases[P1]: missing {key}")
        record = phase_record()
        record["approved"] = True
        self.assert_one_problem(self.with_record(record), "execution.phases[P1]: unknown approved")

    def test_record_values(self):
        cases = (
            ("stage", "MERGED", ".stage:"),
            ("stage", None, ".stage:"),
            ("branch", 5, ".branch:"),
            ("worktree", 5, ".worktree:"),
            ("base_sha", 5, ".base_sha:"),
            ("head_sha", 5, ".head_sha:"),
            ("review_run", 5, ".review_run:"),
            ("pr", 0, ".pr:"),
            ("pr", -3, ".pr:"),
            ("pr", "12", ".pr:"),
            ("pr", True, ".pr:"),
            ("round", -1, ".round:"),
            ("round", True, ".round:"),
            ("round", None, ".round:"),
            ("fix_rounds", -1, ".fix_rounds:"),
            ("fix_rounds", "0", ".fix_rounds:"),
            ("commits", None, ".commits:"),
            ("verifications", {}, ".verifications:"),
            ("reviews", "PASS", ".reviews:"),
            ("open_findings", 0, ".open_findings:"),
            ("pending_fix", "review", ".pending_fix:"),
            ("pending_fix", [], ".pending_fix:"),
            ("routing", "simple", ".routing:"),
            ("review_limit", 0, ".review_limit:"),
            ("voided", 1, ".voided:"),
            ("voided", {"round": 1, "findings": []}, ".voided:"),
            ("voided", {"round": -1, "findings": [], "free": 0, "found": 0}, ".voided.round:"),
            ("voided", {"round": 0, "findings": [], "free": 0, "found": -1}, ".voided.found:"),
            ("voided", {"round": 1, "findings": [{"id": "R1"}], "free": 0, "found": 1}, ".voided.findings:"),
            ("voided", {"round": 1, "findings": [{"sha": "a", "about": [], "given": 1, "finding": {"id": "V1-R1"}}],
                        "free": 0, "found": 1}, ".voided.findings:"),
            ("accepted", True, ".accepted:"),
            ("accepted", {"stop": "loop", "n": 1, "head": "a" * 40}, ".accepted:"),
            ("accepted", {"stop": "checks_unreported", "n": 0, "head": "a" * 40}, ".accepted:"),
        )
        for key, bad, fragment in cases:
            with self.subTest(key=key, bad=bad):
                record = phase_record()
                record[key] = bad
                self.assert_one_problem(self.with_record(record), "execution.phases[P1]" + fragment)

    def test_a_record_with_values_is_accepted(self):
        record = phase_record("FIX")
        record.update({"pr": 1, "round": 2, "fix_rounds": 1, "pending_fix": {"source": "review"},
                       "review_run": "run-1", "worktree": "work/p1"})
        state.validate_state(self.with_record(record))


class WaitTest(Base):
    def with_wait(self, **changes) -> dict:
        value = minimal()
        value["wait"] = {"state": "NEEDS_OWNER", "since": NOW, "observation": "o", "next_step": "n", "wake": "manual",
                         "actor": "owner", "deadline": None}
        value["wait"].update(changes)
        return value

    def test_wait_fields_are_exact(self):
        value = self.with_wait()
        del value["wait"]["wake"]
        self.assert_one_problem(value, "wait: missing wake")
        self.assert_one_problem(self.with_wait(approved=True), "wait: unknown approved")

    def test_wait_values(self):
        cases = (
            ("state", "WAITING", "wait.state:"),
            ("state", None, "wait.state:"),
            ("since", "today", "wait.since:"),
            ("since", None, "wait.since:"),
            ("observation", None, "wait.observation:"),
            ("next_step", 5, "wait.next_step:"),
            ("wake", None, "wait.wake:"),
            ("actor", "somebody", "wait.actor:"),
            ("actor", None, "wait.actor:"),
            ("deadline", "soon", "wait.deadline:"),
            ("deadline", 5, "wait.deadline:"),
        )
        for key, bad, fragment in cases:
            with self.subTest(key=key, bad=bad):
                self.assert_one_problem(self.with_wait(**{key: bad}), fragment)


class WakeupsTest(Base):
    """P8-AC2: what the run knows of wake-ups is what it saw, never what was agreed."""

    def with_wakeups(self, **changes) -> dict:
        value = minimal()
        value["wakeups"].update(changes)
        return value

    def test_an_observed_wake_up_has_a_count_and_a_time(self):
        state.validate_state(self.with_wakeups(observed=3, last_at=LATER))
        state.validate_state(self.with_wakeups(observed=1, last_at=LATER, complete=False))

    def test_the_fields_are_exact(self):
        value = self.with_wakeups()
        del value["wakeups"]["complete"]
        self.assert_one_problem(value, "wakeups: missing complete")
        self.assert_one_problem(self.with_wakeups(agreed=True), "wakeups: unknown agreed")
        value = minimal()
        value["wakeups"] = None
        self.assert_one_problem(value, "wakeups:")

    def test_the_values(self):
        cases = (
            ("observed", -1, "wakeups.observed:"),
            ("observed", True, "wakeups.observed:"),
            ("observed", "2", "wakeups.observed:"),
            ("last_at", "yesterday", "wakeups.last_at:"),
            ("complete", None, "wakeups.complete:"),
            ("complete", 1, "wakeups.complete:"),
        )
        for key, bad, fragment in cases:
            with self.subTest(key=key, bad=bad):
                self.assert_one_problem(self.with_wakeups(**{key: bad}), fragment)
        # A count without the time of the last one, or a time without a count, is not a record of what was seen.
        self.assert_one_problem(self.with_wakeups(observed=2), "wakeups.last_at:")
        self.assert_one_problem(self.with_wakeups(last_at=LATER), "wakeups.last_at:")


class PhaseWaitTest(Base):
    """P8-AC1: a phase keeps since when it waits for something outside, and until when."""

    def with_waiting(self, waiting) -> dict:
        value = minimal()
        value["prep"] = "EXEC"
        value["plan"] = two_phase_plan()
        record = phase_record("MERGE_CHECK")
        record["waiting"] = waiting
        value["execution"] = {"current": "P1", "phases": {"P1": record, "P2": phase_record()}}
        return value

    def good(self, **changes) -> dict:
        waiting = {"kind": "checks", "since": NOW, "deadline": LATER, "rechecks": 0}
        waiting.update(changes)
        return waiting

    def test_the_kinds(self):
        for kind in state.PHASE_WAITS:
            state.validate_state(self.with_waiting(self.good(kind=kind)))
        self.assertEqual(state.PHASE_WAITS, ("checks", "review", "target_checks"))

    def test_the_fields_are_exact_and_checked(self):
        missing = self.good()
        del missing["deadline"]
        self.assert_one_problem(self.with_waiting(missing), "waiting: missing deadline")
        self.assert_one_problem(self.with_waiting(self.good(approved=True)), "waiting: unknown approved")
        cases = (
            ("kind", "lunch", ".waiting.kind:"),
            ("since", None, ".waiting.since:"),
            ("deadline", "soon", ".waiting.deadline:"),
            ("deadline", None, ".waiting.deadline:"),
            ("rechecks", -1, ".waiting.rechecks:"),
            ("rechecks", True, ".waiting.rechecks:"),
        )
        for key, bad, fragment in cases:
            with self.subTest(key=key, bad=bad):
                self.assert_one_problem(self.with_waiting(self.good(**{key: bad})), fragment)
        self.assert_one_problem(self.with_waiting("checks"), ".waiting:")
        # Review round 1 of P8, R10: a wait does not end before it began.
        self.assert_one_problem(self.with_waiting(self.good(since=LATER, deadline=NOW)), ".waiting.deadline:")
        state.validate_state(self.with_waiting(self.good(since=NOW, deadline=NOW)))


class PlanTest(Base):
    def test_a_run_cannot_be_past_planning_without_a_plan(self):
        """R-GOALMODE-5: no implementation state can exist before a plan."""
        for prep in ("SHOW", "ORDER", "EXEC", "DONE"):
            with self.subTest(prep=prep):
                value = minimal()
                value["prep"] = prep
                self.assert_one_problem(value, "plan:")

    def test_the_stored_plan_lists_its_phases(self):
        for bad in ({}, {"phases": None}, {"phases": {"P1": {}}}):
            with self.subTest(bad=bad):
                value = minimal()
                value["plan"] = bad
                self.assert_one_problem(value, "plan.phases: expected a list")

    def test_every_phase_of_the_plan_has_an_identifier(self):
        for bad in ("P1", {}, {"id": None}, {"id": "a/b"}, {"id": "../x"}, {"id": "con"}):
            with self.subTest(bad=bad):
                value = minimal()
                value["plan"] = {"phases": [{"id": "P1"}, bad]}
                self.assert_one_problem(value, "plan.phases[1].id:")

    def test_phase_identifiers_differ_by_more_than_case(self):
        """``P1`` and ``p1`` would share one branch and one directory."""
        for second in ("P1", "p1"):
            with self.subTest(second=second):
                value = minimal()
                value["plan"] = {"phases": [{"id": "P1"}, {"id": second}]}
                self.assert_one_problem(value, "plan.phases[1].id:")

    def test_the_helpers_work_on_every_plan_the_validator_accepts(self):
        value = minimal()
        value["plan"] = {"phases": []}
        state.validate_state(value)
        self.assertEqual(state.phase_ids(value), [])
        self.assertIsNone(state.next_phase(value))


class NewStateTest(unittest.TestCase):
    def test_a_new_goal_run(self):
        detection = {"mode": "GOAL", "stages": [], "evidence": [], "ambiguous_order": False}
        value = state.new_state(
            project_id="reports-export",
            request_text="Add report export",
            mode="GOAL",
            detection=detection,
            target="main",
            now=NOW,
        )
        self.assertEqual(value, minimal())

    def test_a_new_plan_run_starts_at_planning_and_keeps_what_it_was_given(self):
        source = {"path": "docs/EXPORT_PLAN.md", "sha256": "b" * 64, "commit": SHA_A}
        value = state.new_state(
            project_id="reports-export",
            request_text="Phase 1: CSV",
            mode="PLAN",
            detection={"mode": "PLAN"},
            target="release/1.x",
            now=NOW,
            host="github.example",
            slug="example/reports",
            backend="sim",
            push=True,
            plan_source=source,
            plan_only=True,
            requester="demo",
            language="ru",
            timezone="Europe/Rome",
        )
        expected = minimal()
        expected.update({"mode": "PLAN", "prep": "PLAN", "language": "ru", "timezone": "Europe/Rome",
                         "detection": {"mode": "PLAN"}})
        expected["repo"] = {"host": "github.example", "slug": "example/reports", "target": "release/1.x",
                            "backend": "sim", "push": True}
        expected["request"] = {"text": "Phase 1: CSV", "plan_source": source, "plan_only": True, "requester": "demo",
                               "merge_method": None, "target_checks": "auto"}
        self.assertEqual(value, expected)

    def test_a_new_run_inherits_nothing(self):
        """P1-AC12: a task of another user starts without decisions or permissions."""
        value = state.new_state(project_id="other-task", request_text="Another task", mode="GOAL",
                                detection={}, target="main", now=LATER)
        for key in ("questions", "grants", "agreed_checks"):
            self.assertEqual(value[key], [], key)
        self.assertIsNone(value["plan"])
        self.assertIsNone(value["survey"])
        self.assertIsNone(value["language"])
        for kind in state.PERMISSION_KINDS:
            self.assertFalse(state.is_granted(value, kind, now=LATER))

    def test_wrong_arguments_are_refused(self):
        cases = (
            {"mode": "FREE"},
            {"project_id": "Bad Id"},
            {"request_text": " "},
            {"target": ""},
            {"backend": "ftp"},
            {"now": "today"},
        )
        for change in cases:
            arguments = {"project_id": "reports-export", "request_text": "Add report export", "mode": "GOAL",
                         "detection": {}, "target": "main", "now": NOW}
            arguments.update(change)
            with self.subTest(change=change), self.assertRaises(ValidationError):
                state.new_state(**arguments)


class QuestionHelpersTest(unittest.TestCase):
    def test_open_questions_keeps_order_and_skips_resolved_ones(self):
        value = rich()
        self.assertEqual([item["id"] for item in state.open_questions(value)], ["Q1", "G-push"])
        self.assertEqual(state.open_questions(minimal()), [])

    def test_find_question(self):
        value = rich()
        self.assertIs(state.find_question(value, "Q2"), value["questions"][1])
        self.assertIsNone(state.find_question(value, "Q9"))
        self.assertIsNone(state.find_question(value, "q2"))


class GrantHelpersTest(unittest.TestCase):
    def test_the_latest_decision_about_a_right_counts(self):
        value = minimal()
        value["grants"] = [grant("push", "granted"), grant("merge", "granted"), grant("push", "refused")]
        self.assertIs(state.grant_for(value, "push"), value["grants"][2])
        self.assertIs(state.grant_for(value, "merge"), value["grants"][1])
        self.assertIsNone(state.grant_for(value, "deploy"))
        self.assertFalse(state.is_granted(value, "push", now=NOW))
        value["grants"].append(grant("push", "granted"))
        self.assertTrue(state.is_granted(value, "push", now=NOW))

    def test_only_an_explicit_grant_is_a_grant(self):
        value = minimal()
        value["grants"] = [grant("push", "granted"), grant("deploy", "refused")]
        self.assertTrue(state.is_granted(value, "push"))
        self.assertFalse(state.is_granted(value, "deploy"))
        for kind in ("state_write", "pull_request", "merge", "comment", "paid", "background", "run_checks"):
            with self.subTest(kind=kind):
                self.assertFalse(state.is_granted(value, kind))

    def test_one_right_implies_no_other(self):
        value = minimal()
        value["grants"] = [grant("merge", "granted")]
        for kind in state.PERMISSION_KINDS:
            with self.subTest(kind=kind):
                self.assertEqual(state.is_granted(value, kind), kind == "merge")

    def test_a_grant_ends_at_its_expiry(self):
        value = minimal()
        value["grants"] = [grant("push", expires_at="2030-06-01T00:00:00Z")]
        self.assertTrue(state.is_granted(value, "push", now="2030-05-31T23:59:59Z"))
        self.assertFalse(state.is_granted(value, "push", now="2030-06-01T00:00:00Z"))
        self.assertFalse(state.is_granted(value, "push", now="2030-06-01T00:00:01Z"))
        self.assertFalse(state.is_granted(value, "push", now="2031-01-01T00:00:00Z"))

    def test_without_the_time_a_limited_grant_cannot_be_relied_on(self):
        value = minimal()
        value["grants"] = [grant("push", expires_at="2999-01-01T00:00:00Z")]
        self.assertFalse(state.is_granted(value, "push"))
        self.assertFalse(state.is_granted(value, "push", now=None))

    def test_an_expiry_is_compared_as_a_moment_not_as_text(self):
        """Another spelling of a time that the validator accepts must not outlive its moment."""
        for expires in ("2030-3-01T00:00:00Z", "2030-03-01t00:00:00z"):
            with self.subTest(expires=expires):
                value = minimal()
                value["grants"] = [grant("push", expires_at=expires)]
                state.validate_state(value)
                self.assertTrue(state.is_granted(value, "push", now="2030-02-28T23:59:59Z"))
                self.assertFalse(state.is_granted(value, "push", now="2030-03-01T00:00:00Z"))
                self.assertFalse(state.is_granted(value, "push", now="2030-03-01T12:00:00Z"))
                self.assertFalse(state.is_granted(value, "push", now="2030-10-01T00:00:00Z"))

    def test_an_unreadable_time_grants_nothing(self):
        value = minimal()
        value["grants"] = [grant("push", expires_at="2999-01-01T00:00:00Z")]
        for now in ("1", "soon", "", 5):
            with self.subTest(now=now):
                self.assertFalse(state.is_granted(value, "push", now=now))


class PhaseHelpersTest(unittest.TestCase):
    def test_phase_ids_follow_the_plan(self):
        self.assertEqual(state.phase_ids(rich()), ["P1", "P2"])
        self.assertEqual(state.phase_ids(minimal()), [])

    def test_phase_plan_returns_the_phase_or_refuses(self):
        value = rich()
        self.assertIs(state.phase_plan(value, "P2"), value["plan"]["phases"][1])
        for unknown in ("P3", "p1", ""):
            with self.subTest(unknown=unknown), self.assertRaises(StateError):
                state.phase_plan(value, unknown)
        with self.assertRaises(StateError):
            state.phase_plan(minimal(), "P1")

    def test_phase_exec_creates_the_record_once(self):
        value = rich()
        existing = value["execution"]["phases"]["P1"]
        self.assertIs(state.phase_exec(value, "P1"), existing)
        created = state.phase_exec(value, "P2")
        self.assertEqual(created, phase_record("READY"))
        self.assertIs(state.phase_exec(value, "P2"), created)
        self.assertEqual(list(value["execution"]["phases"]), ["P1", "P2"])
        state.validate_state(value)

    def test_phase_exec_refuses_a_phase_outside_the_plan(self):
        value = rich()
        before = copy.deepcopy(value)
        with self.assertRaises(StateError):
            state.phase_exec(value, "P9")
        self.assertEqual(value, before)
        value = minimal()
        with self.assertRaises(StateError):
            state.phase_exec(value, "P1")
        self.assertEqual(value, minimal())

    def test_new_records_do_not_share_lists(self):
        first, second = state.new_phase_exec(), state.new_phase_exec()
        first["commits"].append("x")
        self.assertEqual(second["commits"], [])

    def test_current_phase(self):
        self.assertEqual(state.current_phase(rich()), "P1")
        self.assertIsNone(state.current_phase(minimal()))

    def test_next_phase_is_the_first_that_is_not_done(self):
        value = rich()
        self.assertEqual(state.next_phase(value), "P1")
        value["execution"]["phases"]["P1"]["stage"] = "DONE"
        self.assertEqual(state.next_phase(value), "P2")
        value["execution"]["phases"]["P2"] = phase_record("POST_MERGE")
        self.assertEqual(state.next_phase(value), "P2")
        value["execution"]["phases"]["P2"]["stage"] = "DONE"
        self.assertIsNone(state.next_phase(value))
        self.assertIsNone(state.next_phase(minimal()))

    def test_next_phase_follows_plan_order_not_record_order(self):
        value = rich()
        value["execution"]["phases"] = {"P2": phase_record("READY"), "P1": phase_record("READY")}
        value["execution"]["current"] = None
        self.assertEqual(state.next_phase(value), "P1")

    def test_phase_branch(self):
        self.assertEqual(state.phase_branch("reports-export", "P1"), "gvidanto/reports-export/p1")
        self.assertEqual(state.phase_branch("run-1", "M2.b"), "gvidanto/run-1/m2.b")


class WaitHelpersTest(unittest.TestCase):
    def test_set_wait_records_everything(self):
        value = minimal()
        state.set_wait(value, "NEEDS_OWNER", now=NOW, observation="Four questions are open", next_step="Answer them")
        self.assertEqual(
            value["wait"],
            {"state": "NEEDS_OWNER", "since": NOW, "observation": "Four questions are open",
             "next_step": "Answer them", "wake": "manual", "actor": "owner", "deadline": None},
        )
        state.validate_state(value)

    def test_who_acts_next_follows_the_wait_unless_it_is_named(self):
        """P8-AC1: every wait names its next actor; a bounded wait names its deadline."""
        expected = {"WAIT_CHECKS": "checks", "WAIT_EXTERNAL_REVIEW": "reviewer", "DONE": "none"}
        for name in state.WAIT_STATES:
            value = minimal()
            state.set_wait(value, name, now=NOW, observation="o", next_step="n")
            self.assertEqual((value["wait"]["actor"], value["wait"]["deadline"]), (expected.get(name, "owner"), None))
        value = minimal()
        state.set_wait(value, "BLOCKED", now=NOW, observation="o", next_step="n", actor="service", deadline=LATER)
        self.assertEqual((value["wait"]["actor"], value["wait"]["deadline"]), ("service", LATER))
        state.validate_state(value)
        before = copy.deepcopy(value)
        with self.assertRaises(StateError):
            state.set_wait(value, "BLOCKED", now=NOW, observation="o", next_step="n", actor="somebody")
        self.assertEqual(value, before)

    def test_since_is_kept_while_the_same_wait_lasts(self):
        value = minimal()
        state.set_wait(value, "WAIT_CHECKS", now=NOW, observation="first", next_step="look again")
        state.set_wait(value, "WAIT_CHECKS", now=LATER, observation="second", next_step="look again", wake="timer")
        self.assertEqual(value["wait"]["since"], NOW)
        self.assertEqual(value["wait"]["observation"], "second")
        self.assertEqual(value["wait"]["wake"], "timer")

    def test_since_restarts_with_another_wait_state(self):
        value = minimal()
        state.set_wait(value, "WAIT_CHECKS", now=NOW, observation="o", next_step="n")
        state.set_wait(value, "BLOCKED", now=LATER, observation="o", next_step="n")
        self.assertEqual(value["wait"]["since"], LATER)
        self.assertEqual(value["wait"]["state"], "BLOCKED")

    def test_an_unknown_wait_state_is_refused_and_changes_nothing(self):
        value = minimal()
        state.set_wait(value, "PAUSED", now=NOW, observation="o", next_step="n")
        before = copy.deepcopy(value)
        for unknown in ("WAITING", "paused", "", None):
            with self.subTest(unknown=unknown), self.assertRaises(StateError):
                state.set_wait(value, unknown, now=LATER, observation="x", next_step="y")
        self.assertEqual(value, before)

    def test_every_wait_state_can_be_set(self):
        for name in state.WAIT_STATES:
            value = minimal()
            state.set_wait(value, name, now=NOW, observation="o", next_step="n")
            self.assertEqual(value["wait"]["state"], name)
            state.validate_state(value)

    def test_clear_wait(self):
        value = minimal()
        state.set_wait(value, "PAUSED", now=NOW, observation="o", next_step="n")
        state.clear_wait(value)
        self.assertIsNone(value["wait"])


class IdentifierTest(unittest.TestCase):
    def test_project_identifiers(self):
        for good in ("a", "reports-export", "run-20300101t000000z", "0", "a" * 48, "console", "com0", "null"):
            with self.subTest(good=good):
                self.assertTrue(state.is_project_id(good))
        for bad in ("", "A", "Reports", "-a", "a b", "a_b", "a.b", "a/b", "..", "a" * 49, "é", "a\n", None, 5,
                    ["a"], "con", "prn", "aux", "nul", "com1", "com9", "lpt1", "lpt9"):
            with self.subTest(bad=bad):
                self.assertFalse(state.is_project_id(bad))

    def test_phase_identifiers(self):
        for good in ("P1", "p1", "M2", "S3", "1", "P1.a", "phase-2", "A_b", "a" * 32, "CONSOLE", "COM0", "P1.locked"):
            with self.subTest(good=good):
                self.assertTrue(state.is_phase_id(good))
        for bad in ("", ".", "..", ".P1", "-P1", "_P1", "P1.", "P 1", "P/1", "P\\1", "P:1", "a" * 33, "Этап1", "P1\n",
                    None, 1, "a..b", "P1.lock", "P1.LOCK", "NUL", "nul", "Con", "AUX", "PRN", "COM1", "lpt5",
                    "nul.txt", "CON.P1"):
            with self.subTest(bad=bad):
                self.assertFalse(state.is_phase_id(bad))

    def test_make_project_id_uses_the_first_words_and_the_time(self):
        self.assertEqual(
            state.make_project_id("Add CSV export of the report, with tests", NOW),
            "add-csv-export-of-20300101t000000z",
        )
        self.assertEqual(state.make_project_id("Fix: login!", "2031-12-31T23:59:58Z"), "fix-login-20311231t235958z")

    def test_make_project_id_with_text_that_has_no_latin_letters(self):
        for text in ("Добавить экспорт отчёта", "报告导出", "レポートのエクスポート", "", "   ", "!!! ???", "—"):
            with self.subTest(text=text):
                self.assertEqual(state.make_project_id(text, NOW), "run-20300101t000000z")

    def test_make_project_id_keeps_the_latin_part_of_mixed_text(self):
        self.assertEqual(state.make_project_id("Добавить экспорт CSV в отчёт v2", NOW), "csv-v2-20300101t000000z")
        self.assertEqual(state.make_project_id("Añadir exportación", NOW), "a-adir-exportaci-n-20300101t000000z")

    def test_make_project_id_is_always_a_project_identifier(self):
        texts = (
            "x" * 200,
            "a-" * 100,
            "word " * 50,
            "antidisestablishmentarianism supercalifragilistic expialidocious again",
            "İstanbul İhracat",
            "CON",
            "nul",
            "../../etc/passwd",
            "UPPER CASE REQUEST",
            "tab\tseparated\nlines",
        )
        for text in texts:
            with self.subTest(text=text[:20]):
                identifier = state.make_project_id(text, NOW)
                self.assertTrue(state.is_project_id(identifier), identifier)
                self.assertLessEqual(len(identifier), 48)
                self.assertTrue(identifier.endswith("-20300101t000000z"), identifier)

    def test_make_project_id_differs_by_time(self):
        first = state.make_project_id("Add report export", NOW)
        second = state.make_project_id("Add report export", "2030-01-01T00:00:01Z")
        self.assertNotEqual(first, second)


#: The loop limits a run of schema 1 to 3 gets, which stored none: the defaults of that time and not today's.
EARLIER_LIMITS = {"same_error": 2, "fix_rounds": 3, "after_analysis": 1}


def before_schema_9(value: dict) -> dict:
    """``value`` without the fields schema 9 added: updates, technical attempts, experiments, how experts are asked, the plan, the
    history."""
    value.pop("workflow", None)
    value.pop("technical", None)
    value.pop("views_before", None)
    phases = value.get("execution", {}).get("phases", {}) if isinstance(value.get("execution"), dict) else {}
    for item in phases.values():
        item.pop("updates", None)
    value.pop("history", None)
    execution = value.get("execution")
    for item in (execution.get("phases") or {}).values() if isinstance(execution, dict) else ():
        item.pop("accepted", None)
        (item.get("merge") or {}).pop("accepted", None)
        (item.get("post_merge") or {}).pop("target_checks", None)
    value.pop("planning", None)
    if isinstance(value.get("policy"), dict) and isinstance(value["policy"].get("recovery"), dict):
        for key in ("intervals", "long_interval_minutes", "max_wait_days", "reset_margin_minutes"):
            value["policy"]["recovery"].pop(key, None)
    if isinstance(value.get("recovery"), dict):
        value["recovery"].pop("since", None)
        value["recovery"].pop("step", None)
        value["recovery"].pop("issue", None)
        value["recovery"].pop("waited", None)
        for skip in value["recovery"].get("skipped", {}).values():
            for key in ("resets", "began", "regular", "waited"):
                skip.pop(key, None)
    if isinstance(value.get("policy"), dict):
        value["policy"].pop("expert", None)
    phases = value.get("execution", {}).get("phases", {}) if isinstance(value.get("execution"), dict) else {}
    for item in phases.values():
        item.pop("technical", None)
        item.pop("experiments", None)
        item.pop("voided", None)
    return value


def before_schema_8(value: dict) -> dict:
    """``value`` without the fields schemas 8 and 9 added: how reviews are routed, and the rounds the owner granted."""
    before_schema_9(value)
    if isinstance(value.get("policy"), dict):
        value["policy"].pop("review", None)
    phases = value.get("execution", {}).get("phases", {}) if isinstance(value.get("execution"), dict) else {}
    for item in phases.values():
        item.pop("routing", None)
        item.pop("review_limit", None)
    return value


def before_schema_7(value: dict) -> dict:
    """``value`` without the fields schemas 7 and 8 added: the policy, the runtime record, what a limit covers."""
    before_schema_8(value)
    value.pop("policy", None)
    value.pop("recovery", None)
    if isinstance(value.get("limit"), dict):
        for key in ("scope", "source", "session"):
            value["limit"].pop(key, None)
    return value


def before_schema_6(value: dict) -> dict:
    """``value`` without the fields schemas 6 and 7 added: the wake-ups, who acts on a wait and by when, a phase's wait."""
    before_schema_7(value)
    value.pop("wakeups", None)
    if isinstance(value.get("request"), dict):
        value["request"].pop("target_checks", None)
    if isinstance(value.get("wait"), dict):
        value["wait"].pop("actor", None)
        value["wait"].pop("deadline", None)
    phases = value.get("execution", {}).get("phases", {}) if isinstance(value.get("execution"), dict) else {}
    for item in phases.values():
        item.pop("waiting", None)
    return value


def migrated(value: dict) -> dict:
    """``value`` as a run of an earlier schema arrives: its earlier wake-ups were not counted."""
    value = copy.deepcopy(value)
    value["wakeups"] = {"observed": 0, "last_at": None, "complete": False}
    return without_policy(value)


def before_plans(value: dict) -> dict:
    """``value`` as a run of schema 8 arrives: its plan is not checked again, its phases need no other evidence."""
    value = copy.deepcopy(value)
    value["planning"] = {**value["planning"], "review": False, "evidence": False,
                         "ordered": value["prep"] in ("EXEC", "DONE")}
    return value


def without_policy(value: dict) -> dict:
    """``value`` as a run of schema 6 arrives: it has no model policy, and nothing is added to it."""
    value = before_plans(value)
    value["policy"] = None
    value["recovery"] = {"skipped": {}, "attempts": 0, "last_attempt_at": None, "exhausted": False,
                         "manager": None, "last_models": {}, "since": None, "step": 0, "issue": None, "waited": 0}
    return value


def before_schema_5(value: dict) -> dict:
    """``value`` without the fields schemas 5 and 6 added: the answers and the owner's rounds, and those of 6."""
    before_schema_6(value)
    value.pop("answers", None)
    phases = value.get("execution", {}).get("phases", {}) if isinstance(value.get("execution"), dict) else {}
    for item in phases.values():
        if isinstance(item.get("loop"), dict):
            item["loop"].pop("owner_rounds", None)
            item["loop"].pop("owner_since", None)
    return value


def operation(**changes) -> dict:
    value = {
        "key": "pull_request:p1:main", "kind": "pull_request", "phase_id": "p1", "intent": {"head": "a" * 40},
        "status": "intended", "result": None, "error": None, "attempts": 1, "intended_at": NOW, "finished_at": None,
    }
    value.update(changes)
    return value


def lease(**changes) -> dict:
    value = {"owner": "session-0001", "generation": 1, "acquired_at": NOW, "renewed_at": NOW,
             "expires_at": "2030-01-01T00:15:00Z"}
    value.update(changes)
    return value


class OperationsAndLeaseTest(Base):
    def problems(self, value: dict) -> list[str]:
        with self.assertRaises(ValidationError) as caught:
            state.validate_state(value)
        return caught.exception.problems

    def with_operations(self, *items) -> dict:
        value = minimal()
        value["operations"] = list(items)
        return value

    def with_lease(self, item) -> dict:
        value = minimal()
        value["lease"] = item
        return value

    def test_a_journal_and_a_lease_that_are_well_formed_pass(self):
        done = operation(key="push:p1:" + "a" * 40, kind="push", status="done", result={"sha": "a" * 40}, finished_at=NOW)
        lost = operation(key="comment:p1:review-1", kind="comment", status="unknown", error="no answer", attempts=2)
        state.validate_state(self.with_operations(operation(), done, lost))
        state.validate_state(self.with_lease(lease()))
        state.validate_state(self.with_lease(
            {"owner": None, "generation": 3, "acquired_at": None, "renewed_at": None, "expires_at": None}))

    def test_operation_values(self):
        cases = {
            "key": ("", "pull_request", "Pull:p1", "pull_request:" + "x" * 65, "pull_request:p1:a b", 5, None),
            "kind": ("deploy", "", None),
            "status": ("sent", "", None),
            "phase_id": (5, []),
            "intent": (None, [], "text"),
            "result": ([], "text", 5),
            "error": (5, []),
            "attempts": (0, -1, True, "1", None),
            "intended_at": ("", "2030-01-01", None),
            "finished_at": ("", "2030-01-01", 5),
        }
        for key, values in cases.items():
            for bad in values:
                with self.subTest(key=key, bad=bad):
                    found = self.problems(self.with_operations(operation(**{key: bad})))
                    self.assertEqual(len(found), 1, found)
                    self.assertIn(f"operations[0].{key}", found[0])

    def test_an_operation_has_exactly_its_fields_and_a_key_of_its_own(self):
        missing = operation()
        del missing["intent"]
        self.assertIn("missing intent", self.problems(self.with_operations(missing))[0])
        self.assertIn("unknown extra", self.problems(self.with_operations(operation(extra=1)))[0])
        self.assertIn("expected an object", self.problems(self.with_operations("push"))[0])
        self.assertIn("used twice", self.problems(self.with_operations(operation(), operation()))[0])

    def test_an_operation_that_ended_says_how_and_when(self):
        self.assertIn("has a result", self.problems(self.with_operations(operation(status="done", finished_at=NOW)))[0])
        self.assertIn("the time it ended",
                      self.problems(self.with_operations(operation(status="done", result={"number": 1})))[0])
        self.assertIn("the time it ended", self.problems(self.with_operations(operation(status="failed", error="no")))[0])

    def test_lease_values(self):
        cases = {
            "owner": ("", "short", "has space in it", "x" * 65, 5),
            "generation": (0, -1, True, "1", None),
            "acquired_at": ("", None, "2030-01-01"),
            "renewed_at": ("", None, 5),
            "expires_at": ("", None, "soon"),
        }
        for key, values in cases.items():
            for bad in values:
                with self.subTest(key=key, bad=bad):
                    found = self.problems(self.with_lease(lease(**{key: bad})))
                    self.assertEqual(len(found), 1, found)
                    self.assertIn(f"lease.{key}", found[0])
        self.assertIn("missing owner", self.problems(self.with_lease({"generation": 1, "acquired_at": NOW,
                                                                      "renewed_at": NOW, "expires_at": NOW}))[0])
        self.assertIn("unknown pid", self.problems(self.with_lease(lease(pid=1)))[0])

    def test_owner_identifiers(self):
        for good in ("session-0001", "0f8fad5b-d9cb-469f-a165-70867728950e", "manager.20300101T000000Z.ab12"):
            self.assertTrue(state.is_owner_id(good), good)
        for bad in ("", "short", "-leading-dash", "has space", "semi;colon", "a/b/c/d/e/f", None, 12345678):
            self.assertFalse(state.is_owner_id(bad), bad)

    def test_a_state_of_the_first_schema_is_brought_forward(self):
        old = minimal()
        old["schema"] = 1
        before_schema_5(old)
        del old["operations"], old["lease"], old["request"]["merge_method"]
        del old["loop_limits"], old["issued"], old["limit"]
        before = copy.deepcopy(old)
        new = state.upgrade(old)
        self.assertEqual(old, before)  # the value that was read is left as it is
        self.assertEqual((new["schema"], new["operations"], new["lease"]), (9, [], None))
        self.assertEqual(state.validate_state(new), {**migrated(minimal()), "loop_limits": EARLIER_LIMITS})

    def test_a_state_of_the_second_schema_gets_an_empty_merge_record(self):
        """P3: schema 2 had no merge; every phase record gets an empty one."""
        current = minimal()
        current["prep"] = "EXEC"
        current["plan"] = two_phase_plan()
        current["execution"] = {"current": "P1", "phases": {"P1": phase_record("REVIEW"), "P2": phase_record()}}
        old = copy.deepcopy(current)
        old["schema"] = 2
        before_schema_5(old)
        del old["request"]["merge_method"]
        del old["loop_limits"], old["issued"], old["limit"]
        for item in old["execution"]["phases"].values():
            del item["merge"], item["post_merge"], item["loop"], item["disputes"]
        before = copy.deepcopy(old)
        new = state.upgrade(old)
        self.assertEqual(old, before)
        self.assertEqual(state.validate_state(new), {**migrated(current), "loop_limits": EARLIER_LIMITS})
        # A schema-2 state that already has a field of schema 3 is not guessed at.
        odd = copy.deepcopy(before)
        odd["execution"]["phases"]["P1"]["merge"] = None
        self.assertIs(state.upgrade(odd), odd)

    def test_a_run_stopped_at_a_dispute_by_an_earlier_version_can_be_resumed(self):
        """Review round 2 of P3, F5: P2 stopped at every disputed finding with no way on; resume now asks again."""
        current = minimal()
        current["prep"] = "EXEC"
        current["plan"] = two_phase_plan()
        current["execution"] = {"current": "P1", "phases": {"P1": phase_record("FIX"), "P2": phase_record()}}
        observation = "dispute handling is not part of this version: P1: R1"
        current["wait"] = {"state": "BLOCKED", "since": "2030-01-01T00:00:00Z", "observation": observation,
                           "next_step": "The Implementer disputes a review finding. Settle the finding yourself; "
                                        "nothing was committed.", "wake": "manual"}
        old = copy.deepcopy(current)
        old["schema"] = 2
        before_schema_5(old)
        del old["request"]["merge_method"]
        del old["loop_limits"], old["issued"], old["limit"]
        for item in old["execution"]["phases"].values():
            del item["merge"], item["post_merge"], item["loop"], item["disputes"]
        before = copy.deepcopy(old)
        new = state.validate_state(state.upgrade(old))
        self.assertEqual(old, before)
        self.assertEqual(new["counters"]["recheck"], 1)
        self.assertEqual((new["wait"]["state"], new["wait"]["observation"]), ("BLOCKED", observation))
        self.assertEqual(new["wait"]["next_step"], state.EARLIER_DISPUTE_NEXT)
        # Any other stop of an earlier version is kept as it was.
        other = copy.deepcopy(before)
        other["wait"]["observation"] = "loop protection: P1"
        kept = state.upgrade(other)
        self.assertNotIn("recheck", kept["counters"])
        self.assertEqual(kept["wait"], {**other["wait"], "actor": "owner", "deadline": None})

    def test_a_run_stopped_at_the_merge_by_p2_says_that_resume_merges_now(self):
        """Review round 4 of P3, F5: P2's "merging is not part of this version" stop is rewritten on upgrade."""
        current = minimal()
        current["prep"] = "EXEC"
        current["plan"] = two_phase_plan()
        current["execution"] = {"current": "P1", "phases": {"P1": phase_record("MERGE_CHECK"), "P2": phase_record()}}
        detail = ": pull request #1 at 0123456 on 89abcde"
        current["wait"] = {"state": "BLOCKED", "since": "2030-01-01T00:00:00Z",
                           "observation": "the merge gate allows the merge, but merging is not part of this "
                                          "version" + detail,
                           "next_step": "The phase is implemented, verified and reviewed, and the merge gate found no "
                                        "reason against a merge. This version never merges: decide yourself what "
                                        "happens to the phase branch.", "wake": "manual"}
        current["counters"]["recheck"] = 1
        old = copy.deepcopy(current)
        old["schema"] = 2
        before_schema_5(old)
        del old["request"]["merge_method"]
        del old["loop_limits"], old["issued"], old["limit"]
        for item in old["execution"]["phases"].values():
            del item["merge"], item["post_merge"], item["loop"], item["disputes"]
        before = copy.deepcopy(old)
        new = state.validate_state(state.upgrade(old))
        self.assertEqual(old, before)
        for text in (new["wait"]["observation"], new["wait"]["next_step"]):
            self.assertNotIn("not part of this version", text)
            self.assertNotIn("never merges", text)
        self.assertEqual(new["counters"]["recheck"], 1)
        self.assertEqual((new["wait"]["state"], new["wait"]["observation"]),
                         ("BLOCKED", state.EARLIER_MERGE_SEEN + detail))
        self.assertEqual(new["wait"]["next_step"], state.EARLIER_MERGE_NEXT)
        self.assertTrue(new["wait"]["next_step"].startswith("An earlier version stopped here because it did not "
                                                            "merge. This version merges: resume asks the merge gate"))
        # Any other stop of P2 is kept as it was.
        other = copy.deepcopy(before)
        other["wait"]["observation"] = "the merge gate refuses the merge: ci_failure: tests"
        self.assertEqual(state.upgrade(other)["wait"], {**other["wait"], "actor": "owner", "deadline": None})

    def test_a_pause_of_an_earlier_version_keeps_the_result_it_waits_for(self):
        """Review round 3 of P3, F5: P2's ``paused_from`` becomes ``held_from`` and ``held_at``."""
        current = minimal()
        current["revision"] = 8
        current["pause_requested"] = True
        old = copy.deepcopy(current)
        old["schema"] = 2
        before_schema_5(old)
        del old["request"]["merge_method"]
        del old["loop_limits"], old["issued"], old["limit"]
        old["counters"]["paused_from"] = 7
        before = copy.deepcopy(old)
        new = state.validate_state(state.upgrade(old))
        self.assertEqual(old, before)
        self.assertEqual({key: new["counters"].get(key) for key in ("paused_from", "held_from", "held_at")},
                         {"paused_from": None, "held_from": 7, "held_at": 8})
        # Without ``paused_from`` nothing is held.
        plain = copy.deepcopy(before)
        del plain["counters"]["paused_from"]
        self.assertNotIn("held_from", state.validate_state(state.upgrade(plain))["counters"])

    def test_a_state_of_the_third_schema_gets_the_default_loop_limits_and_empty_records(self):
        """P3 part B: schema 3 had no loop protection, disputes, issued action or usage limit."""
        current = minimal()
        current["prep"] = "EXEC"
        current["plan"] = two_phase_plan()
        current["execution"] = {"current": "P1", "phases": {"P1": phase_record("FIX"), "P2": phase_record()}}
        current["execution"]["phases"]["P1"]["fix_rounds"] = 4
        old = copy.deepcopy(current)
        old["schema"] = 3
        before_schema_5(old)
        del old["loop_limits"], old["issued"], old["limit"]
        for item in old["execution"]["phases"].values():
            del item["loop"], item["disputes"]
        before = copy.deepcopy(old)
        new = state.upgrade(old)
        self.assertEqual(old, before)
        self.assertEqual(state.validate_state(new), {**migrated(current), "loop_limits": EARLIER_LIMITS})
        # The counters of loop protection start from nothing: earlier fix rounds are not guessed at.
        self.assertEqual(new["execution"]["phases"]["P1"]["loop"]["unsuccessful"], 0)
        self.assertEqual(new["loop_limits"], EARLIER_LIMITS)
        # A schema-3 state that already has a field of schema 4 is not guessed at.
        for key in ("loop_limits", "issued", "limit"):
            odd = copy.deepcopy(before)
            odd[key] = None
            self.assertIs(state.upgrade(odd), odd)
        odd = copy.deepcopy(before)
        odd["execution"]["phases"]["P2"]["disputes"] = None
        self.assertIs(state.upgrade(odd), odd)

    def test_a_state_of_the_fourth_schema_gets_no_answers_and_no_owner_rounds(self):
        """P4: schema 4 had no answers of the owner; nothing is guessed about them."""
        current = minimal()
        current["prep"] = "EXEC"
        current["plan"] = two_phase_plan()
        current["execution"] = {"current": "P1", "phases": {"P1": phase_record("FIX"), "P2": phase_record()}}
        current["execution"]["phases"]["P1"]["loop"]["unsuccessful"] = 3
        old = copy.deepcopy(current)
        old["schema"] = 4
        before_schema_6(old)
        del old["answers"]
        for item in old["execution"]["phases"].values():
            del item["loop"]["owner_rounds"]
            del item["loop"]["owner_since"]
        before = copy.deepcopy(old)
        new = state.upgrade(old)
        self.assertEqual(old, before)
        self.assertEqual(state.validate_state(new), migrated(current))
        self.assertEqual(new["execution"]["phases"]["P1"]["loop"]["unsuccessful"], 3)
        # A schema-4 state that already carries a field of schema 5 is not guessed at.
        odd = copy.deepcopy(before)
        odd["answers"] = []
        self.assertIs(state.upgrade(odd), odd)
        odd = copy.deepcopy(before)
        odd["execution"]["phases"]["P2"]["loop"]["owner_rounds"] = 0
        self.assertIs(state.upgrade(odd), odd)
        odd = copy.deepcopy(before)
        odd["execution"]["phases"]["P2"]["loop"]["owner_since"] = None
        self.assertIs(state.upgrade(odd), odd)
        # Neither is the field an earlier development build of schema 5 wrote (review round 4 of P4, F1).
        odd = copy.deepcopy(before)
        odd["execution"]["phases"]["P2"]["loop"]["owner_extends"] = {"fix_rounds": 0, "after_analysis": 0}
        self.assertIs(state.upgrade(odd), odd)
        # A schema-5 state of that build is refused, not upgraded: schema 5 was never released.
        development = copy.deepcopy(current)
        for item in development["execution"]["phases"].values():
            del item["loop"]["owner_since"]
            item["loop"]["owner_extends"] = {"fix_rounds": 0, "after_analysis": 0}
        self.assertIs(state.upgrade(development), development)
        with self.assertRaises(ValidationError) as caught:
            state.validate_state(development)
        self.assertTrue(any("owner_since" in problem or "owner_extends" in problem
                            for problem in caught.exception.problems), caught.exception.problems)

    def test_answers_of_the_owner_are_checked(self):
        """P4-AC9: an answer is a numbered record of a phase, a stop, a choice and the owner's words."""
        value = minimal()
        value["prep"] = "EXEC"
        value["plan"] = two_phase_plan()
        value["execution"] = {"current": "P1", "phases": {"P1": phase_record("FIX"), "P2": phase_record()}}
        good = {"n": 1, "phase": "P1", "stop": "loop", "choice": "fix", "quote": "One more round, please.",
                "observation": "o", "revision": 7, "at": NOW}
        value["answers"] = [good]
        state.validate_state(value)
        value["answers"] = [good, {**good, "n": 2, "choice": "stop-phase", "stop": "dispute_unsettled"}]
        state.validate_state(value)
        broken = {
            "n": ({**good, "n": 2}, "answers[0].n"),
            "phase": ({**good, "phase": "P9"}, "answers[0].phase"),
            "stop": ({**good, "stop": "merge_refused"}, "answers[0].stop"),
            "choice": ({**good, "choice": "approve"}, "answers[0].choice"),
            "quote": ({**good, "quote": "  "}, "answers[0].quote"),
            "revision": ({**good, "revision": True}, "answers[0].revision"),
            "at": ({**good, "at": "today"}, "answers[0].at"),
            "extra": ({**good, "grant": "merge"}, "answers[0]"),
            "kind": ("fix", "answers[0]"),
        }
        for name, (item, expected) in broken.items():
            with self.subTest(name=name):
                wrong = copy.deepcopy(value)
                wrong["answers"] = [item]
                with self.assertRaises(ValidationError) as caught:
                    state.validate_state(wrong)
                self.assertTrue(any(problem.startswith(expected) for problem in caught.exception.problems),
                                caught.exception.problems)
        wrong = copy.deepcopy(value)
        wrong["execution"]["phases"]["P1"]["loop"]["owner_rounds"] = -1
        with self.assertRaises(ValidationError):
            state.validate_state(wrong)
        # Review round 4 of P4, F1: the unsuccessful rounds at the owner's last "fix", exactly when one was granted.
        granted = copy.deepcopy(value)
        granted["execution"]["phases"]["P1"]["loop"].update(unsuccessful=3, owner_rounds=2, owner_since=2)
        state.validate_state(granted)
        for since, rounds in ((None, 2), (0, 0), (4, 2), (-1, 2), (True, 2), (1.0, 2), ("2", 2)):
            with self.subTest(since=since, rounds=rounds):
                wrong = copy.deepcopy(granted)
                wrong["execution"]["phases"]["P1"]["loop"].update(owner_since=since, owner_rounds=rounds)
                with self.assertRaises(ValidationError) as caught:
                    state.validate_state(wrong)
                self.assertTrue(any("owner_since" in problem for problem in caught.exception.problems),
                                caught.exception.problems)
        # The field of an earlier development build is not a field of schema 5.
        wrong = copy.deepcopy(granted)
        wrong["execution"]["phases"]["P1"]["loop"]["owner_extends"] = {"fix_rounds": 2, "after_analysis": 0}
        with self.assertRaises(ValidationError):
            state.validate_state(wrong)

    def test_loop_records_issued_actions_and_limits_are_checked(self):
        """P3 part B: the records of loop protection, disputes and wait states are validated."""
        value = minimal()
        value["prep"] = "EXEC"
        value["plan"] = two_phase_plan()
        value["execution"] = {"current": "P1", "phases": {"P1": phase_record("FIX")}}
        value["issued"] = {"id": "P1-implement-1", "action": "IMPLEMENT", "phase_id": "P1", "at": NOW,
                           "last_at": NOW, "deadline": NOW, "count": 1}
        value["limit"] = {"at": NOW, "until": None, "revision": 0, "scope": "unknown", "source": "owner",
                          "session": None}
        state.validate_state(value)
        cases = [
            ({"loop_limits": {"same_error": 2, "fix_rounds": 3}}, "loop_limits: missing after_analysis"),
            ({"loop_limits": {"same_error": 1, "fix_rounds": 3, "after_analysis": 1}}, "loop_limits.same_error"),
            ({"issued": dict(value["issued"], count=0)}, "issued.count"),
            ({"issued": dict(value["issued"], deadline="soon")}, "issued.deadline"),
            ({"issued": {"id": "x"}}, "issued: missing"),
            ({"limit": dict(value["limit"], until="tomorrow")}, "limit.until"),
            ({"limit": dict(value["limit"], revision=-1)}, "limit.revision"),
        ]
        phase_cases = [
            ({"stage": "DISPUTE"}, "records the open dispute"),
            ({"stage": "ANALYZE"}, "records the requested analysis"),
            ({"loop": dict(phase_record()["loop"], unsuccessful=-1)}, ".loop.unsuccessful"),
            ({"loop": dict(phase_record()["loop"], streaks={"f": {"count": 0}})}, ".loop.streaks"),
            ({"loop": {"unsuccessful": 0}}, ".loop: missing"),
            ({"disputes": dict(phase_record()["disputes"], count="1")}, ".disputes.count"),
            ({"disputes": dict(phase_record()["disputes"], results=None)}, ".disputes.results"),
        ]
        for change, expected in cases + [({"phase": item}, text) for item, text in phase_cases]:
            with self.subTest(change=str(change)[:60]):
                broken = copy.deepcopy(value)
                if "phase" in change:
                    broken["execution"]["phases"]["P1"].update(change["phase"])
                else:
                    broken.update(change)
                with self.assertRaises(ValidationError) as caught:
                    state.validate_state(broken)
                self.assertTrue(any(expected in problem for problem in caught.exception.problems),
                                caught.exception.problems)

    def test_a_merge_record_is_checked(self):
        value = minimal()
        value["prep"] = "EXEC"
        value["plan"] = two_phase_plan()
        merge = {"head": "a" * 40, "base": "b" * 40, "method": "squash", "merge_sha": "c" * 40,
                 "merged_at": NOW, "external": False, "accepted": None}
        checked = {"status": "PASS", "target_sha": "c" * 40, "file": None, "at": NOW, "checks": [], "reason": None, "target_checks": None}
        record = phase_record("DONE")
        record.update(merge=merge, post_merge=checked)
        value["execution"] = {"current": "P1", "phases": {"P1": record}}
        state.validate_state(value)
        cases = [
            ({"merge": dict(merge, method="fast-forward")}, ".merge.method:"),
            ({"merge": dict(merge, external="no")}, ".merge.external:"),
            ({"merge": dict(merge, merged_at="yesterday")}, ".merge.merged_at:"),
            ({"merge": {"head": "a" * 40}}, ".merge: missing"),
            ({"merge": "merged"}, ".merge: expected an object"),
            ({"post_merge": dict(checked, status="OK")}, ".post_merge.status:"),
            ({"post_merge": dict(checked, checks=None)}, ".post_merge.checks:"),
            ({"stage": "POST_MERGE", "merge": None}, "records its merge"),
            ({"stage": "MERGING", "merge": None}, "records its merge"),
        ]
        for change, expected in cases:
            with self.subTest(change=change):
                broken = copy.deepcopy(value)
                broken["execution"]["phases"]["P1"].update(change)
                with self.assertRaises(ValidationError) as caught:
                    state.validate_state(broken)
                self.assertTrue(any(expected in problem for problem in caught.exception.problems),
                                caught.exception.problems)
        wrong = copy.deepcopy(value)
        wrong["request"]["merge_method"] = "octopus"
        with self.assertRaises(ValidationError):
            state.validate_state(wrong)
        for odd in ("sometimes", None, True):
            wrong = copy.deepcopy(value)
            wrong["request"]["target_checks"] = odd
            with self.assertRaises(ValidationError) as caught:
                state.validate_state(wrong)
            self.assertIn("request.target_checks: expected one of auto, required", caught.exception.problems)
        asked = copy.deepcopy(value)
        asked["request"]["target_checks"] = "required"
        self.assertEqual(state.validate_state(asked)["request"]["target_checks"], "required")

    def test_a_state_of_the_fifth_schema_gets_its_waits_named_and_no_counted_wake_up(self):
        """P8-AC1, P8-AC2: schema 5 named neither who acts on a wait nor a deadline, and counted no wake-up."""
        current = minimal()
        current["prep"] = "EXEC"
        current["plan"] = two_phase_plan()
        current["execution"] = {"current": "P1", "phases": {"P1": phase_record("MERGE_CHECK"), "P2": phase_record()}}
        for name, actor in (("BLOCKED", "owner"), ("WAIT_CHECKS", "checks"), ("WAIT_EXTERNAL_REVIEW", "reviewer"),
                            ("WAIT_LIMIT", "owner"), ("PAUSED", "owner"), ("DONE", "none"), (None, None)):
            with self.subTest(wait=name):
                expected = copy.deepcopy(current)
                if name is not None:
                    expected["wait"] = {"state": name, "since": NOW, "observation": "o", "next_step": "n",
                                        "wake": "none", "actor": actor, "deadline": None}
                old = before_schema_6(copy.deepcopy(expected))
                old["schema"] = 5
                before = copy.deepcopy(old)
                new = state.upgrade(old)
                self.assertEqual(old, before)
                self.assertEqual(state.validate_state(new), migrated(expected))
                # P8-AC3: an earlier run never waited for the remote checks of a merge commit, and still does not.
                self.assertEqual(new["request"]["target_checks"], "auto")
                self.assertNotIn("target_checks", old["request"])
                # Brought forward once more, or stored and read again, it stays as it is.
                self.assertIs(state.upgrade(new), new)
        # A schema-5 state that already carries a field of schema 6 is not guessed at.
        plain = before_schema_6(copy.deepcopy(current))
        plain["schema"] = 5
        plain["wait"] = {"state": "BLOCKED", "since": NOW, "observation": "o", "next_step": "n", "wake": "none"}
        for change in (
            lambda odd: odd.update(wakeups={"observed": 0, "last_at": None, "complete": True}),
            lambda odd: odd["wait"].update(actor="owner"),
            lambda odd: odd["wait"].update(deadline=None),
            lambda odd: odd["execution"]["phases"]["P2"].update(waiting=None),
            lambda odd: odd["request"].update(target_checks="auto"),
        ):
            odd = copy.deepcopy(plain)
            change(odd)
            self.assertIs(state.upgrade(odd), odd)
            with self.assertRaises(ValidationError):
                state.validate_state(odd)

    def test_a_state_of_the_sixth_schema_gets_no_policy_and_keeps_none(self):
        """A run started before model policies: nothing is added to it, and its limit is the owner's, scope unknown."""
        current = minimal()
        for limit in (None, {"at": NOW, "until": None, "revision": 3}, {"at": NOW, "until": LATER, "revision": 0}):
            with self.subTest(limit=limit):
                old = before_schema_7(copy.deepcopy(current))
                old["schema"] = 6
                old["limit"] = copy.deepcopy(limit)
                before = copy.deepcopy(old)
                new = state.upgrade(old)
                self.assertEqual(old, before)  # the value that was read is left as it is
                expected = without_policy(current)
                if limit is not None:
                    expected["limit"] = {**limit, "scope": "unknown", "source": "owner", "session": None}
                self.assertEqual(state.validate_state(new), expected)
                self.assertIsNone(new["policy"])
                self.assertEqual(new["recovery"], models.new_recovery())
                # Brought forward once more, or stored and read again, it stays as it is: the policy stays None.
                self.assertIs(state.upgrade(new), new)
                self.assertIsNone(state.validate_state(state.upgrade(copy.deepcopy(new)))["policy"])
        # A schema-6 state that already carries a field of schema 7 is not guessed at.
        plain = before_schema_7(copy.deepcopy(current))
        plain["schema"] = 6
        plain["limit"] = {"at": NOW, "until": None, "revision": 0}
        for change in (
            lambda odd: odd.update(policy=None),
            lambda odd: odd.update(recovery=models.new_recovery()),
            lambda odd: odd["limit"].update(scope="unknown"),
            lambda odd: odd["limit"].update(source="owner"),
            lambda odd: odd["limit"].update(session=None),
        ):
            odd = copy.deepcopy(plain)
            change(odd)
            self.assertIs(state.upgrade(odd), odd)
            with self.assertRaises(ValidationError):
                state.validate_state(odd)

    def seventh(self, *, policy: bool = True) -> tuple[dict, dict]:
        """A run of schema 7 under way, and what it has to become."""
        current = minimal()
        current["prep"] = "EXEC"
        current["plan"] = two_phase_plan()
        record = phase_record("FIX")
        # Settings of 0.3.0 that differ from every default, and more reviews than the new limit would allow.
        record.update({"round": 6, "fix_rounds": 5, "reviews": [{"round": n, "verdict": "CHANGES_REQUESTED"}
                                                               for n in range(1, 7)]})
        current["execution"] = {"current": "P1", "phases": {"P1": record, "P2": phase_record()}}
        current["loop_limits"] = {"same_error": 3, "fix_rounds": 9, "after_analysis": 4}
        current["policy"]["models"] = {"mode": "auto", "priority": ["fable", "opus", "sonnet"],
                                       "return_preferred": False}
        current["policy"]["roles"] = {"manager": None, "planner": None, "implementer": ["sonnet"], "reviewer": None,
                                      "expert": None}
        current["policy"]["review"] = None
        current["policy"]["recovery"].update(intervals=None, reset_margin_minutes=0)  # the rule it was started with
        current = before_plans(current) if policy else without_policy(current)
        old = before_schema_8(copy.deepcopy(current))
        old["schema"] = 7
        return old, current

    def test_a_state_of_the_seventh_schema_keeps_how_it_reviews(self):
        """P11: a run under way gets no routing, no limit of review rounds and none of the new defaults."""
        for policy in (True, False):
            with self.subTest(policy=policy):
                old, expected = self.seventh(policy=policy)
                before = copy.deepcopy(old)
                new = state.upgrade(old)
                self.assertEqual(old, before)  # the value that was read is left as it is
                if policy:
                    expected["policy"]["expert"] = None  # schema 9: disputes are settled as before
                self.assertEqual(state.validate_state(new), expected)
                self.assertEqual(new["loop_limits"], {"same_error": 3, "fix_rounds": 9, "after_analysis": 4})
                for record in new["execution"]["phases"].values():
                    self.assertEqual((record["routing"], record["review_limit"]), (None, None))
                self.assertIs(state.upgrade(new), new)
        old, _ = self.seventh()
        new = state.upgrade(old)
        self.assertIsNone(new["policy"]["review"])
        # The roles without a list go on with the order of the run, not with the new orders of the roles.
        self.assertEqual(models.effective_priority(new["policy"], "manager"), ["fable", "opus", "sonnet"])
        self.assertEqual(models.effective_priority(new["policy"], "implementer"), ["sonnet"])

    def test_a_damaged_state_of_the_seventh_schema_is_not_guessed_at(self):
        plain, _ = self.seventh()
        for name, change in (
            ("review", lambda odd: odd["policy"].update(review=None)),
            ("routing", lambda odd: odd["execution"]["phases"]["P2"].update(routing=None)),
            ("review_limit", lambda odd: odd["execution"]["phases"]["P1"].update(review_limit=None)),
            ("phase", lambda odd: odd["execution"]["phases"].update(P2="READY")),
            ("phases", lambda odd: odd["execution"].update(phases=[])),
            ("execution", lambda odd: odd.update(execution=None)),
            ("policy", lambda odd: odd.update(policy="auto")),
        ):
            with self.subTest(damage=name):
                odd = copy.deepcopy(plain)
                change(odd)
                self.assertIs(state.upgrade(odd), odd)
                with self.assertRaises(ValidationError):
                    state.validate_state(odd)
        # What the upgrade does not look at is still refused by the validation behind it.
        odd = copy.deepcopy(plain)
        odd["policy"]["roles"]["reviewer"] = ["gpt"]
        with self.assertRaises(ValidationError) as caught:
            state.validate_state(state.upgrade(odd))
        self.assertEqual(len(caught.exception.problems), 1, caught.exception.problems)
        self.assertIn("policy.roles.reviewer:", caught.exception.problems[0])

    def with_routing(self, plan, **changes) -> dict:
        value = minimal()
        value["prep"] = "EXEC"
        value["plan"] = two_phase_plan()
        record = phase_record("REVIEW")
        record.update({"routing": plan, **changes})
        value["execution"] = {"current": "P1", "phases": {"P1": record}}
        return value

    def test_the_record_of_a_review_round_is_checked(self):
        for good in (
            routing_record(),
            routing_record(risk="simple", passes=1, authors=[], files=0, lines=0),
            routing_record(authors=[{"model": "haiku", "basis": "reported"}, {"model": "fable", "basis": "named"}]),
            routing_record(reasons=[{"code": "unreadable", "files": [], "count": 0}]),
            routing_record(reasons=[{"code": "code", "files": ["a", "b", "c"], "count": 40}]),
        ):
            state.validate_state(self.with_routing(good))
        reason = {"code": "code", "files": ["a"], "count": 1}
        cases = (
            ("text", ":"),
            ([], ":"),
            ({key: item for key, item in routing_record().items() if key != "authors"}, ": missing authors"),
            (routing_record(approved=True), ": unknown approved"),
            (routing_record(risk="harmless"), ".risk:"),
            (routing_record(risk=None), ".risk:"),
            (routing_record(risk=["simple"]), ".risk:"),
            (routing_record(round=0), ".round:"),
            (routing_record(round=True), ".round:"),
            (routing_record(passes=0), ".passes:"),
            (routing_record(passes=3), ".passes:"),
            (routing_record(passes=True), ".passes:"),
            (routing_record(files=-1), ".files:"),
            (routing_record(lines="14"), ".lines:"),
            (routing_record(base_sha=""), ".base_sha:"),
            (routing_record(head_sha=None), ".head_sha:"),
            (routing_record(reasons=[]), ".reasons:"),
            (routing_record(reasons="code"), ".reasons:"),
            (routing_record(reasons=["code"]), ".reasons:"),
            (routing_record(reasons=[{**reason, "code": "the change is harmless"}]), ".reasons:"),
            (routing_record(reasons=[{**reason, "code": ["code"]}]), ".reasons:"),
            (routing_record(reasons=[{**reason, "files": "a"}]), ".reasons:"),
            (routing_record(reasons=[{**reason, "files": [1]}]), ".reasons:"),
            (routing_record(reasons=[{**reason, "files": ["a", "b"]}]), ".reasons:"),  # fewer than are named
            (routing_record(reasons=[{**reason, "count": True}]), ".reasons:"),
            (routing_record(reasons=[{**reason, "note": "x"}]), ".reasons:"),
            (routing_record(authors=None), ".authors:"),
            (routing_record(authors=["opus"]), ".authors:"),
            (routing_record(authors=[{"model": "gpt", "basis": "named"}]), ".authors:"),
            (routing_record(authors=[{"model": "opus", "basis": "verified"}]), ".authors:"),
            (routing_record(authors=[{"model": "opus"}]), ".authors:"),
        )
        for plan, fragment in cases:
            with self.subTest(plan=plan):
                self.assert_one_problem(self.with_routing(plan), "execution.phases[P1].routing" + fragment)

    def test_the_rounds_the_owner_granted_are_a_number_from_one(self):
        for good in (None, 1, 5, 40):
            state.validate_state(self.with_routing(routing_record(), review_limit=good))
        for bad in (0, -1, True, "5", 1.5):
            with self.subTest(bad=bad):
                self.assert_one_problem(self.with_routing(None, review_limit=bad),
                                        "execution.phases[P1].review_limit:")

    def test_every_earlier_schema_arrives_without_a_policy(self):
        old = minimal()
        old["schema"] = 1
        before_schema_5(old)
        del old["operations"], old["lease"], old["request"]["merge_method"]
        del old["loop_limits"], old["issued"], old["limit"]
        new = state.validate_state(state.upgrade(old))
        self.assertEqual((new["schema"], new["policy"], new["recovery"]), (9, None, models.new_recovery()))

    def test_the_package_names_the_schema_of_the_state_and_no_number_of_its_own(self):
        import gvidanto

        self.assertEqual((gvidanto.SCHEMA_VERSION, state.SCHEMA, minimal()["schema"]), (9, 9, 9))
        source = Path(gvidanto.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"SCHEMA_VERSION\s*=")
        with self.assertRaises(AttributeError):
            gvidanto.NO_SUCH_NAME

    def test_a_run_of_the_first_candidate_of_0_5_0_goes_on(self):
        """It has schema 9 as well, but not the field that was added after the owner's retest."""
        stored = minimal()
        del stored["views_before"]
        with self.assertRaises(ValidationError):
            state.validate_state(copy.deepcopy(stored))
        self.assertEqual(state.validate_state(state.upgrade(stored)), {**minimal(), "views_before": {}})
        del stored["views"]
        with self.assertRaises(ValidationError):  # anything else that lacks is damage
            state.validate_state(state.upgrade(stored))

    def test_a_new_run_stores_the_policy_it_was_started_with(self):
        detection = {"mode": "GOAL", "stages": [], "evidence": [], "ambiguous_order": False}
        options = dict(project_id="reports-export", request_text="Add report export", mode="GOAL",
                       detection=detection, target="main", now=NOW)
        value = state.new_state(**options)
        self.assertEqual(value["policy"], models.default_policy())
        self.assertEqual(value["recovery"], models.new_recovery())
        strict = models.default_policy()
        strict["models"].update(mode="strict", priority=["opus"])
        strict["recovery"]["auto"] = False
        value = state.new_state(**options, policy=strict)
        self.assertEqual(value["policy"], strict)
        strict["models"]["priority"].append("haiku")  # the stored snapshot is a copy
        self.assertEqual(value["policy"]["models"]["priority"], ["opus"])
        broken = models.default_policy()
        broken["models"]["priority"] = ["gpt"]
        with self.assertRaises(ValidationError):
            state.new_state(**options, policy=broken)

    def test_the_policy_and_the_runtime_record_are_checked(self):
        def changed(change) -> dict:
            value = minimal()
            change(value)
            return value

        cases = (
            (lambda v: v["policy"]["models"].update(mode="fast"), "policy.models.mode:"),
            (lambda v: v["policy"]["models"].update(priority=[]), "policy.models.priority:"),
            (lambda v: v["policy"]["models"].update(priority=["opus", "opus"]), "policy.models.priority:"),
            (lambda v: v["policy"]["models"].update(priority=["opus"]), "policy.models.priority:"),  # auto has its order
            (lambda v: v["policy"]["models"].update(mode="strict"), "policy.models.priority:"),  # strict names one
            (lambda v: v["policy"]["models"].update(return_preferred=1), "policy.models.return_preferred:"),
            (lambda v: v["policy"]["roles"].update(reviewer=["gpt"]), "policy.roles.reviewer:"),
            (lambda v: v["policy"]["roles"].pop("expert"), "policy.roles:"),
            (lambda v: v["policy"]["recovery"].update(max_attempts=0), "policy.recovery.max_attempts:"),
            (lambda v: v["policy"]["recovery"].update(cooldown_minutes=5), "policy.recovery.cooldown_minutes:"),
            (lambda v: v["policy"]["recovery"].update(auto="on"), "policy.recovery.auto:"),
            (lambda v: v["policy"]["reports"].update(detail="long"), "policy.reports.detail:"),
            (lambda v: v["policy"].update(billing={}), "policy:"),
            (lambda v: v["policy"].pop("review"), "policy:"),
            (lambda v: v["policy"].update(review="adaptive"), "policy.review:"),
            (lambda v: v["policy"]["review"].pop("basis"), "policy.review:"),
            (lambda v: v["policy"]["review"].update(approve=True), "policy.review:"),
            (lambda v: v["policy"]["review"].update(routing="random"), "policy.review.routing:"),
            (lambda v: v["policy"]["review"].update(prefer_different="on"), "policy.review.prefer_different:"),
            (lambda v: v["policy"]["review"].update(second_pass=1), "policy.review.second_pass:"),
            (lambda v: v["policy"]["review"].update(max_rounds=0), "policy.review.max_rounds:"),
            (lambda v: v["policy"]["review"].update(max_rounds=32), "policy.review.max_rounds:"),
            (lambda v: v["policy"]["review"].update(minor_rounds=-1), "policy.review.minor_rounds:"),
            (lambda v: v["policy"]["review"].update(suggestions="fix"), "policy.review.suggestions:"),
            (lambda v: v["policy"]["review"].update(style="block"), "policy.review.style:"),
            (lambda v: v["policy"]["review"]["tiers"].pop("sensitive"), "policy.review.tiers:"),
            (lambda v: v["policy"]["review"]["tiers"].update(sensitive=[]), "policy.review.tiers:"),
            (lambda v: v["policy"]["review"]["tiers"].update(simple=["gpt"]), "policy.review.tiers:"),
            (lambda v: v["policy"]["review"]["basis"].update(simple="agent"), "policy.review.basis:"),
            (lambda v: v["policy"]["review"]["basis"].update(simple=["default"]), "policy.review.basis:"),
            (lambda v: v["recovery"].update(attempts=-1), "recovery.attempts:"),
            (lambda v: v["recovery"].update(exhausted=0), "recovery.exhausted:"),
            (lambda v: v["recovery"].update(last_attempt_at="soon"), "recovery.last_attempt_at:"),
            (lambda v: v["recovery"].update(skipped={"gpt": {}}), "recovery.skipped.gpt:"),
            (lambda v: v["recovery"].update(skipped={"opus": {"reason": "tired", "at": NOW, "until": None,
                                                              "tries": 0, "resets": 0, "began": None, "regular": None, "waited": 0}}), "recovery.skipped.opus.reason:"),
            (lambda v: v["recovery"].update(skipped={"opus": {"reason": "limit", "at": NOW, "until": "x",
                                                              "tries": 0, "resets": 0, "began": None, "regular": None, "waited": 0}}), "recovery.skipped.opus.until:"),
            (lambda v: v["recovery"].update(manager={"model": "gpt", "source": "hook", "session": None, "at": NOW}),
             "recovery.manager.model:"),
            (lambda v: v["recovery"].update(manager={"model": "opus", "source": "guess", "session": None,
                                                     "at": NOW}), "recovery.manager.source:"),
            (lambda v: v["recovery"].update(last_models={"owner": "opus"}), "recovery.last_models:"),
            (lambda v: v["recovery"].pop("skipped"), "recovery:"),
        )
        for change, fragment in cases:
            with self.subTest(fragment=fragment):
                self.assert_one_problem(changed(change), fragment)
        # A run without a policy records nothing about models.
        bare = without_policy(minimal())
        state.validate_state(bare)
        bare["recovery"]["attempts"] = 1
        self.assert_one_problem(bare, "recovery: a run without a model policy")

    def test_what_a_limit_covers_and_who_recorded_it_are_checked(self):
        def limited(**changes) -> dict:
            value = minimal()
            value["limit"] = {"at": NOW, "until": None, "revision": 0, "scope": "unknown", "source": "owner",
                              "session": None, **changes}
            return value

        for scope in ("unknown", "shared", "model"):
            state.validate_state(limited(scope=scope))
        state.validate_state(limited(source="hook", session="session-0001"))
        self.assert_one_problem(limited(scope="some"), "limit.scope:")
        self.assert_one_problem(limited(source="agent"), "limit.source:")
        self.assert_one_problem(limited(session="x"), "limit.session:")
        self.assert_one_problem(limited(source="hook"), "limit.session:")
        value = limited()
        del value["limit"]["scope"]
        self.assert_one_problem(value, "limit: missing scope")
        bare = without_policy(limited(scope="model"))
        self.assert_one_problem(bare, "limit.scope: a run without a model policy")

    def test_a_damaged_wait_of_the_fifth_schema_is_refused_by_the_validation_not_by_a_crash(self):
        """Review round 1 of P8, R4: the state of a wait that is no text reached a lookup that needs one."""
        old = before_schema_6(minimal())
        old["schema"] = 5
        for bad in ([], {}, ["BLOCKED"], {"state": "BLOCKED"}, 5, None):
            with self.subTest(bad=bad):
                damaged = copy.deepcopy(old)
                damaged["wait"] = {"state": bad, "since": NOW, "observation": "o", "next_step": "n", "wake": "none"}
                new = state.upgrade(damaged)  # no TypeError for a value that cannot be a key
                with self.assertRaises(ValidationError):
                    state.validate_state(new)

    def test_a_state_of_a_later_schema_is_named_as_one_before_its_fields_are_compared(self):
        """Review round 1 of P8, R3: an earlier version said only "unknown field" about a later state."""
        later = minimal()
        later["schema"] = state.SCHEMA + 1
        later["a_field_of_the_future"] = {}
        del later["wakeups"]
        with self.assertRaises(ValidationError) as caught:
            state.validate_state(state.upgrade(later))
        self.assertIn("later version", str(caught.exception))
        self.assertEqual(len(caught.exception.problems), 1, caught.exception.problems)
        for part in (f"reads schema {state.SCHEMA}", f"found {state.SCHEMA + 1}", "update the plugin"):
            self.assertIn(part, caught.exception.problems[0])
        # A number that is no schema is still a wrong field, as before.
        odd = minimal()
        odd["schema"] = True
        with self.assertRaises(ValidationError) as caught:
            state.validate_state(odd)
        self.assertNotIn("later version", str(caught.exception))

    def test_nothing_else_is_brought_forward(self):
        current = minimal()
        self.assertIs(state.upgrade(current), current)
        for odd in (None, [], "text", {"schema": 1, "operations": []}, {"schema": 3}, {"schema": 4}, {"schema": 0}):
            self.assertIs(state.upgrade(odd), odd)
        claimed = minimal()
        claimed["schema"] = 1
        with self.assertRaises(ValidationError):
            state.validate_state(state.upgrade(claimed))

    def test_a_new_run_starts_with_an_empty_journal_and_no_lease(self):
        detection = {"mode": "GOAL", "stages": [], "evidence": [], "ambiguous_order": False}
        value = state.new_state(project_id="reports-export", request_text="Add report export", mode="GOAL",
                                detection=detection, target="main", now=NOW)
        self.assertEqual((value["schema"], value["operations"], value["lease"]), (9, [], None))
        self.assertEqual(value["wakeups"], {"observed": 0, "last_at": None, "complete": True})
        self.assertEqual(value["loop_limits"], state.LOOP_DEFAULTS)
        self.assertIsNone(value["issued"])
        self.assertIsNone(value["limit"])


if __name__ == "__main__":
    unittest.main()
