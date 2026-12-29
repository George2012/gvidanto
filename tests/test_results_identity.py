"""Results of one name on one commit, re-runs and delayed jobs (F01, F15), from REST answers to the outcome.

The answers have the shape GitHub documents for these endpoints, reduced to
the fields that matter. They were written for the tests, not recorded: no
hosted run is behind them.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

import _support  # noqa: F401
from _support import FakeRunner, gh_method, gh_path, gh_query, gh_reply, is_gh_api

from gvidanto import ciwait, errors, sim
from gvidanto.ghapi import GhTransport, RepoRef
from gvidanto.ghrest import RestGitHub
from gvidanto.github import CheckRun, Job, RequiredCheck, WorkflowRun
from gvidanto.triggers import Scope

BASE = "repos/octo/demo"
HEAD_SHA, OTHER_SHA = "a" * 40, "c" * 40
ACTIONS = {"id": 15368, "slug": "github-actions"}
OTHER_APP = {"id": 99, "slug": "other-ci"}
CI, NIGHT = ".github/workflows/ci.yml", ".github/workflows/night.yml"


class Server:
    """Answers ``gh api`` reads from a table of paths; an unexpected request fails the test."""

    def __init__(self) -> None:
        self.runner = FakeRunner()
        self.routes: dict[tuple[str, str], Any] = {}
        self.runner.on(is_gh_api, lambda argv: self.routes[(gh_method(argv), gh_path(argv))])

    def add(self, method: str, path: str, reply: Any) -> "Server":
        self.routes[(method, f"{BASE}/{path}")] = reply
        return self

    @property
    def github(self) -> RestGitHub:
        return RestGitHub(RepoRef("github.com", "octo", "demo"), GhTransport("github.com", runner=self.runner))

    def requests(self) -> list[tuple[str, str]]:
        return [(gh_method(call.argv), gh_path(call.argv)) for call in self.runner.calls]


def check(number: int, name: str, suite: int, conclusion: str | None = "success", app: dict[str, Any] = ACTIONS) -> dict[str, Any]:
    return {
        "id": number, "name": name, "head_sha": HEAD_SHA, "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion, "app": app, "check_suite": {"id": suite},
        "started_at": "2030-01-01T00:00:00Z", "completed_at": "2030-01-01T00:01:00Z" if conclusion else None,
    }


def made(number: int, suite: int, *, path: str = CI, event: str = "push", status: str = "completed",
         conclusion: str | None = "success", attempt: int = 1) -> dict[str, Any]:
    return {
        "id": number, "name": path.rsplit("/", 1)[1], "path": path, "workflow_id": 500 if path == CI else 501,
        "head_sha": HEAD_SHA, "event": event, "status": status, "conclusion": conclusion, "run_attempt": attempt,
        "check_suite_id": suite, "run_number": 3,
    }


def job(number: int, run: int, name: str, attempt: int) -> dict[str, Any]:
    return {"id": number, "run_id": run, "name": name, "run_attempt": attempt, "head_sha": HEAD_SHA,
            "status": "completed", "conclusion": "success"}


class Rest(unittest.TestCase):
    def server(self, checks: list[Any], runs: list[Any], jobs: list[Any] = [], statuses: list[Any] = []) -> Server:
        server = Server()
        server.add("GET", f"commits/{HEAD_SHA}/check-runs", gh_reply(200, {"total_count": len(checks), "check_runs": checks}))
        server.add("GET", f"commits/{HEAD_SHA}/status", gh_reply(200, {"state": "success", "statuses": statuses}))
        server.add("GET", "actions/runs", gh_reply(200, {"total_count": len(runs), "workflow_runs": runs}))
        for run in runs:
            mine = [item for item in jobs if item["run_id"] == run["id"]]
            server.add("GET", f"actions/runs/{run['id']}/jobs", gh_reply(200, {"total_count": len(mine), "jobs": mine}))
        return server

    def read(self, *facts: Any, **options: Any) -> ciwait.Results:
        options.setdefault("workflows", True)
        found = ciwait.read_once(self.server(*facts).github, HEAD_SHA, **options)
        self.assertEqual(self.simulated(*facts, **options).outcome, found.outcome, "the simulator tells another story")
        return found

    def simulated(self, checks: list[Any], runs: list[Any], jobs: list[Any] = [], statuses: list[Any] = [],
                  **options: Any) -> ciwait.Results:
        """The same facts through the simulator, as a run without a network reads them."""
        with tempfile.TemporaryDirectory() as directory:
            hub = sim.SimGitHub(Path(directory) / "pulls.json", Path(directory))
            hub.set_check_runs(HEAD_SHA, [
                {"id": item["id"], "name": item["name"], "status": item["status"], "conclusion": item["conclusion"],
                 "app_id": item["app"]["id"], "app_slug": item["app"]["slug"], "suite_id": item["check_suite"]["id"]}
                for item in checks
            ])
            hub.set_workflow_runs(HEAD_SHA, [
                {"id": item["id"], "workflow_id": item["workflow_id"], "path": item["path"], "event": item["event"],
                 "status": item["status"], "conclusion": item["conclusion"], "attempt": item["run_attempt"],
                 "name": item["name"], "suite_id": item["check_suite_id"]}
                for item in runs
            ], [{"id": item["id"], "run_id": item["run_id"], "name": item["name"], "attempt": item["run_attempt"]}
                for item in jobs])
            return ciwait.read_once(hub, HEAD_SHA, **options)


class IdentityTest(Rest):
    def test_two_workflows_with_one_job_name_are_two_results(self) -> None:
        """The later green "tests" of another workflow hid the red one: the defect of F01."""
        found = self.read([check(10, "tests", 1, "failure"), check(12, "tests", 2)],
                          [made(100, 1, conclusion="failure"), made(101, 2, path=NIGHT)],
                          [job(10, 100, "tests", 1), job(12, 101, "tests", 1)])
        self.assertEqual((found.outcome, found.reason), (ciwait.FAILURE, 'failed: "tests"'))

    def test_two_events_of_one_workflow_are_two_results(self) -> None:
        found = self.read([check(10, "tests", 1, "failure"), check(12, "tests", 2)],
                          [made(100, 1, conclusion="failure"), made(101, 2, event="pull_request")],
                          [job(10, 100, "tests", 1), job(12, 101, "tests", 1)])
        self.assertEqual(found.outcome, ciwait.FAILURE)

    def test_a_proven_new_attempt_replaces_the_earlier_one_in_either_direction(self) -> None:
        jobs = [job(10, 100, "tests", 1), job(12, 100, "tests", 2)]
        for first, second, outcome in (("failure", "success", ciwait.SUCCESS), ("success", "failure", ciwait.FAILURE)):
            with self.subTest(second=second):
                found = self.read([check(10, "tests", 1, first), check(12, "tests", 1, second)],
                                  [made(100, 1, attempt=2, conclusion=second)], jobs)
                self.assertEqual(found.outcome, outcome)
                self.assertEqual([item.name for item in found.items if item.kind == "check_run"], ["tests"])

    def test_a_failed_job_beside_a_rerun_of_another_run_still_counts(self) -> None:
        checks = [check(10, "tests", 1, "failure"), check(11, "tests", 2, "failure"), check(12, "tests", 1)]
        runs = [made(100, 1, attempt=2), made(101, 2, path=NIGHT, conclusion="failure")]
        jobs = [job(10, 100, "tests", 1), job(12, 100, "tests", 2), job(11, 101, "tests", 1)]
        self.assertEqual(self.read(checks, runs, jobs).outcome, ciwait.FAILURE)

    def test_what_is_not_proven_to_be_a_rerun_is_ambiguous_and_never_green(self) -> None:
        required = [RequiredCheck("tests", 15368)]
        cases = {
            "the jobs do not name them": ([check(10, "tests", 1, "failure"), check(12, "tests", 1)], [made(100, 1)], []),
            "one job is not named": ([check(10, "tests", 1, "failure"), check(12, "tests", 1)], [made(100, 1)],
                                     [job(12, 100, "tests", 2)]),
            "the name differs": ([check(10, "tests", 1, "failure"), check(12, "tests", 1)], [made(100, 1)],
                                 [job(10, 100, "test", 1), job(12, 100, "tests", 2)]),
            "two jobs of one name and one ran again": (
                [check(10, "tests", 1, "failure"), check(11, "tests", 1), check(12, "tests", 1)], [made(100, 1, attempt=2)],
                [job(10, 100, "tests", 1), job(11, 100, "tests", 1), job(12, 100, "tests", 2)]),
        }
        for name, facts in cases.items():
            with self.subTest(case=name):
                found = self.read(*facts, required=required)
                self.assertEqual(found.outcome, ciwait.AMBIGUOUS)
                self.assertIn("a new commit, or a merge by the owner, settles it", found.reason)

    def test_a_contradiction_is_never_hidden_behind_what_is_open(self) -> None:
        facts = [check(10, "build", 1, "failure", OTHER_APP), check(12, "build", 1, "success", OTHER_APP)]
        scope = Scope(expected=((NIGHT, "push"),))
        found = self.read(facts, [], workflows=scope, required=[RequiredCheck("audit")])
        self.assertEqual(found.outcome, ciwait.AMBIGUOUS)
        for part in ('"build" failed and passed', f'not started: "{NIGHT}"', 'not reported: "audit"'):
            self.assertIn(part, found.reason)
        # Something runs, and it may be the new attempt that settles it: waited for, with the doubt named.
        found = self.read(facts, [made(100, 1, status="in_progress", conclusion=None)])
        self.assertEqual(found.outcome, ciwait.PENDING)
        self.assertIn('"build" failed and passed', found.reason)
        many = [item for number in range(8) for item in (
            check(10 + number, f"job {number}", 1, "failure", OTHER_APP), check(50 + number, f"job {number}", 1, "success", OTHER_APP))]
        reason = self.read(many, []).reason
        self.assertTrue(all(f'"job {number}"' in reason for number in range(8)), reason)

    def test_another_app_never_proves_a_rerun(self) -> None:
        checks = [check(10, "build", 1, "failure", OTHER_APP), check(12, "build", 1, "success", OTHER_APP)]
        self.assertEqual(self.read(checks, []).outcome, ciwait.AMBIGUOUS)
        # The newest one failed: nothing is unclear about that.
        checks = [check(10, "build", 1, "success", OTHER_APP), check(12, "build", 1, "failure", OTHER_APP)]
        self.assertEqual(self.read(checks, []).outcome, ciwait.FAILURE)
        checks = [check(10, "build", 1, "success", OTHER_APP), check(12, "build", 1, "success", OTHER_APP)]
        self.assertEqual(self.read(checks, []).outcome, ciwait.SUCCESS)

    def test_two_jobs_of_one_name_that_all_ran_again_are_replaced(self) -> None:
        checks = [check(10, "tests", 1, "failure"), check(11, "tests", 1), check(12, "tests", 1), check(13, "tests", 1)]
        jobs = [job(10, 100, "tests", 1), job(11, 100, "tests", 1), job(12, 100, "tests", 2), job(13, 100, "tests", 2)]
        self.assertEqual(self.read(checks, [made(100, 1, attempt=2)], jobs).outcome, ciwait.SUCCESS)

    def test_jobs_are_read_only_where_a_name_is_doubled(self) -> None:
        server = self.server([check(10, "tests", 1), check(11, "lint", 1)], [made(100, 1)])
        self.assertEqual(ciwait.read_once(server.github, HEAD_SHA, workflows=True).outcome, ciwait.SUCCESS)
        self.assertEqual([path.rsplit("/", 1)[1] for _, path in server.requests()], ["runs", "check-runs", "status"])
        self.assertEqual(gh_query(server.runner.calls[0].argv)["head_sha"], HEAD_SHA)

    def test_runs_of_actions_are_read_also_when_no_workflow_was_known(self) -> None:
        facts = ([check(10, "tests", 1)], [made(100, 1, status="in_progress", conclusion=None)])
        self.assertEqual(self.read(*facts, workflows=False).outcome, ciwait.PENDING)
        server = self.server([], [])
        self.assertEqual(ciwait.read_once(server.github, HEAD_SHA).outcome, ciwait.NO_CI)
        self.assertFalse([path for _, path in server.requests() if "actions" in path])


class DelayedTest(Rest):
    """F15: a finished build is not the end of its workflow."""

    def test_a_running_workflow_keeps_the_results_open_after_its_first_green_job(self) -> None:
        for status in ("queued", "in_progress", "waiting", "requested", "pending", "something_new"):
            with self.subTest(status=status):
                found = self.read([check(10, "build", 1)], [made(100, 1, status=status, conclusion=None)])
                self.assertEqual((found.outcome, found.reason), (ciwait.PENDING, 'not finished: "ci.yml"'))
        self.assertEqual(self.read([check(10, "build", 1), check(11, "deploy-test", 1)], [made(100, 1)]).outcome,
                         ciwait.SUCCESS)
        found = self.read([check(10, "build", 1), check(11, "deploy-test", 1, "failure")],
                          [made(100, 1, conclusion="failure")])
        self.assertEqual((found.outcome, found.names("failure")), (ciwait.FAILURE, ["deploy-test"]))

    def test_a_workflow_that_failed_without_a_job_is_a_failure(self) -> None:
        for conclusion in ("startup_failure", "cancelled", "action_required", None):
            with self.subTest(conclusion=conclusion):
                found = self.read([check(10, "lint", 2)], [made(100, 1, conclusion=conclusion), made(101, 2, path=NIGHT)])
                self.assertEqual((found.outcome, found.names("failure")), (ciwait.FAILURE, ["ci.yml"]))

    def test_an_expected_workflow_that_has_not_started_is_waited_for(self) -> None:
        scope = Scope(expected=((CI, "push"), (CI, "pull_request")))
        found = self.read([check(10, "build", 1)], [made(100, 1)], workflows=scope)
        self.assertEqual(found.outcome, ciwait.PENDING)
        self.assertIn("expected for this commit and not started", found.reason)
        found = self.read([check(10, "build", 1), check(11, "build", 2)],
                          [made(100, 1), made(101, 2, event="pull_request")],
                          [job(10, 100, "build", 1), job(11, 101, "build", 1)], workflows=scope)
        self.assertEqual(found.outcome, ciwait.SUCCESS)

    def test_excluded_possible_and_no_workflows_are_three_answers(self) -> None:
        found = self.read([], [], workflows=Scope(excluded=("Release",)))
        self.assertEqual(found.outcome, ciwait.NOT_APPLICABLE)
        self.assertIn('"Release"', found.reason)
        found = self.read([], [], workflows=Scope(possible=("Odd",), excluded=("Release",)))
        self.assertEqual(found.outcome, ciwait.NOT_REPORTED)
        self.assertIn('"Odd"', found.reason)
        self.assertEqual(self.read([], [], workflows=Scope()).outcome, ciwait.NO_CI)
        found = self.read([], [], workflows=Scope(excluded=("Release",)), required=[RequiredCheck("tests")])
        self.assertEqual(found.outcome, ciwait.REQUIRED_MISSING)

    def test_skipped_results_beside_a_silent_workflow_say_that_it_did_not_report(self) -> None:
        skipped = [check(10, "lint", 1, "skipped")]
        found = self.read(skipped, [made(100, 1)], workflows=Scope(possible=("night.yml",)))
        self.assertEqual(found.outcome, ciwait.NOT_REPORTED)
        self.assertIn('"night.yml"', found.reason)
        # Its own run appeared: nothing is silent, and nothing was checked.
        for name in ("ci.yml", CI):
            self.assertEqual(self.read(skipped, [made(100, 1)], workflows=Scope(possible=(name,))).outcome,
                             ciwait.NOT_APPLICABLE)

    def test_workflow_runs_that_cannot_be_read_are_never_a_success(self) -> None:
        for status, body, outcome in ((403, {"message": "Resource not accessible"}, ciwait.ACCESS_DENIED),
                                      (502, {"message": "Bad gateway"}, ciwait.UNAVAILABLE)):
            with self.subTest(status=status):
                server = self.server([check(10, "build", 1)], [])
                server.add("GET", "actions/runs", gh_reply(status, body))
                self.assertEqual(ciwait.read_once(server.github, HEAD_SHA, workflows=True).outcome, outcome)

    def test_a_possible_workflow_is_watched_for_a_moment_before_green_is_believed(self) -> None:
        github = self.server([check(10, "build", 1)], [made(100, 1)]).github
        slept: list[float] = []
        found = ciwait.wait(github, HEAD_SHA, workflows=Scope(possible=("Odd",)), sleep=slept.append,
                            monotonic=lambda: sum(slept))
        self.assertEqual((found.outcome, slept), (ciwait.SUCCESS, [5.0, 10.0]))
        slept.clear()
        ciwait.wait(github, HEAD_SHA, workflows=Scope(expected=((CI, "push"),)), sleep=slept.append)
        self.assertEqual(slept, [])


class AdapterTest(unittest.TestCase):
    def test_a_workflow_run_and_a_job_become_typed_facts(self) -> None:
        raw = made(100, 7, attempt=3)
        raw["path"] += "@refs/heads/main"
        server = Server().add("GET", "actions/runs", gh_reply(200, {"total_count": 1, "workflow_runs": [raw]}))
        server.add("GET", "actions/runs/100/jobs", gh_reply(200, {"total_count": 1, "jobs": [job(10, 100, "tests", 2)]}))
        self.assertEqual(server.github.list_workflow_runs(HEAD_SHA), [
            WorkflowRun(id=100, workflow_id=500, path=CI, event="push", status="completed", conclusion="success",
                        attempt=3, name="ci.yml", suite_id=7)])
        self.assertEqual(server.github.list_jobs(100), [Job(id=10, run_id=100, name="tests", attempt=2)])
        self.assertEqual(gh_query(server.runner.calls[1].argv)["filter"], "all")
        self.assertTrue(gh_path(server.runner.calls[1].argv).endswith("actions/runs/100/jobs"))
        for bad in (0, -1, True, "100"):
            with self.subTest(bad=bad), self.assertRaises(errors.UsageError):
                server.github.list_jobs(bad)  # type: ignore[arg-type]

    def test_an_odd_answer_is_never_a_fact(self) -> None:
        for changes in ({"head_sha": OTHER_SHA}, {"run_attempt": None}, {"status": None}, {"id": None}, {"path": ""},
                        {"conclusion": 3}):
            with self.subTest(changes=changes):
                reply = {"total_count": 1, "workflow_runs": [{**made(100, 7), **changes}]}
                server = Server().add("GET", "actions/runs", gh_reply(200, reply))
                with self.assertRaises(errors.MalformedResponse):
                    server.github.list_workflow_runs(HEAD_SHA)
        for changes in ({"run_id": 5}, {"run_attempt": 0}, {"name": ""}, {"id": None}):
            with self.subTest(changes=changes):
                reply = {"total_count": 1, "jobs": [{**job(10, 100, "tests", 1), **changes}]}
                server = Server().add("GET", "actions/runs/100/jobs", gh_reply(200, reply))
                with self.assertRaises(errors.MalformedResponse):
                    server.github.list_jobs(100)


class CountingTest(unittest.TestCase):
    def test_no_identity_at_all_leaves_every_run_counted(self) -> None:
        runs = [CheckRun(1, "a", HEAD_SHA, "completed", "failure"), CheckRun(2, "a", HEAD_SHA, "completed", "success"),
                CheckRun(3, "b", HEAD_SHA, "completed", "failure")]
        self.assertEqual(ciwait.counting(runs), (runs, frozenset({1})))


if __name__ == "__main__":
    unittest.main()
