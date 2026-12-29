"""Tests of the handover scenario (P4-AC3, R-GOAL-4, R-ACC-7).

The scenario runs once for the whole module, in a directory whose name holds
a space and non-ASCII letters, and is kept, so that every test can read what
it left behind: both checkouts, the origin and the simulated pull requests.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import _support  # noqa: F401
from _support import real_git

from gvidanto import cli, handover, models, workspace

#: (result, transcript, sandbox directory)
RUN: list[Any] = []


def setUpModule() -> None:  # noqa: N802 - unittest API
    base = Path(tempfile.mkdtemp(prefix="gvidanto handover ü ")).resolve()
    out = io.StringIO()
    # Settings of an owner that would refuse the start if they were read (F21).
    home = base / "settings"
    home.mkdir()
    (home / "config.json").write_text("{ damaged", encoding="utf-8")
    with mock.patch.dict(os.environ, {"GVIDANTO_CONFIG_HOME": str(home)}):
        result = handover.run(base / "sandbox", out=out)
    if [path.name for path in home.iterdir()] != ["config.json"]:
        raise AssertionError("the scenario wrote into the settings of the owner")
    RUN.extend([result, out.getvalue(), base])


def tearDownModule() -> None:  # noqa: N802 - unittest API
    if RUN:
        workspace.remove_tree(RUN[2])


class HandoverTest(unittest.TestCase):
    def setUp(self) -> None:
        self.result, self.text, base = RUN
        self.top = base / "sandbox"

    def test_a_fresh_checkout_and_a_new_session_finish_the_run(self) -> None:
        self.assertTrue(self.result.ok, self.result.problems)
        sessions = [item["session"] for item in self.result.actions]
        self.assertEqual(sessions[0], handover.FIRST_SESSION)
        self.assertEqual(sessions[-1], handover.SECOND_SESSION)
        middle = sessions.index(handover.SECOND_SESSION)
        self.assertEqual(self.result.actions[middle - 1]["action"], "IMPLEMENT")  # session one stopped at the fix
        self.assertEqual(self.result.actions[middle]["action"], "IMPLEMENT")  # session two was asked for it again
        self.assertEqual(self.result.actions[-1]["reason"], "every phase is done")
        # The checkout of session one is gone; session two worked in a fresh clone.
        self.assertFalse((self.top / "first" / "project").exists())
        self.assertTrue(workspace.is_sandbox(self.top / "second" / "project"))

    def test_what_was_carried_over_is_printed(self) -> None:
        self.assertIn("Carried over from the service branch:", self.text)
        self.assertIn("Not carried over:", self.text)
        carried = "\n".join(self.result.carried)
        self.assertIn("phase P1 at stage FIX, pull request #1, review round 1", carried)
        self.assertIn("open findings of the review: P1-R1", self.result.carried)
        self.assertIn("store: service branch gvidanto/_state/main", carried)
        self.assertIn("RESTORE      branch gvidanto/handover/p1", self.text)
        self.assertEqual(self.text.count("PREPARE_PHASE branch gvidanto/handover/p1"), 1)
        self.assertTrue(self.text.rstrip().endswith("Result: OK"))

    def test_nothing_was_done_twice_on_the_origin_or_in_the_simulated_github(self) -> None:
        pulls = [(item["number"], item["head_ref"], item["merged"]) for item in self.result.pulls]
        self.assertEqual(pulls, [(1, "gvidanto/handover/p1", True), (2, "gvidanto/handover/p2", True)])
        origin = self.top / "first" / "origin.git"
        branches = real_git(self.top, f"--git-dir={origin}", "for-each-ref", "--format=%(refname:short)",
                            "refs/heads").split()
        self.assertEqual(sorted(branches), ["gvidanto/_state/main", "gvidanto/handover/p1", "gvidanto/handover/p2",
                                            "main"])
        merges = real_git(self.top, f"--git-dir={origin}", "rev-list", "--first-parent", "--count", "main")
        self.assertEqual(int(merges), 3)  # the first commit and one merge per phase
        self.assertEqual(len(self.result.reconciled), 2)

    def test_how_the_run_reviews_and_both_reports_of_a_pair_travel_on_the_service_branch(self) -> None:
        """P11: the snapshot of the settings, the risk of the round and each report are part of the run, not of a clone."""
        self.assertEqual(self.result.state["policy"]["review"], models.default_review())
        phases = self.result.state["execution"]["phases"]
        rounds = {name: [(item["round"], item["pass"], item["routing"]["passes"]) for item in phases[name]["reviews"]]
                  for name in ("P1", "P2")}
        self.assertEqual(rounds, {"P1": [(1, 1, 2), (1, 2, 2), (2, 1, 2), (2, 2, 2)], "P2": [(1, 1, 2), (1, 2, 2)]})
        self.assertEqual(len({item["review_run"] for name in phases for item in phases[name]["reviews"]}), 6)
        # The second session knew who wrote the first commit, although another session had asked for it.
        self.assertEqual(phases["P1"]["routing"]["authors"], [{"model": "opus", "basis": "named"}])
        origin = self.top / "first" / "origin.git"
        names = real_git(self.top, f"--git-dir={origin}", "ls-tree", "-r", "--name-only", "gvidanto/_state/main").split()
        stored = sorted(name.rsplit("/", 1)[1] for name in names if "/reviews/P2/" in name)
        self.assertEqual(stored, ["1-p1.json", "1-p2.json"])

    def test_a_second_pull_request_or_merge_is_named_as_a_problem(self) -> None:
        for change in ("pull", "merge"):
            with self.subTest(change=change):
                result = copy.deepcopy(self.result)
                result.problems, result.reconciled = [], []
                if change == "pull":
                    result.pulls.append(dict(result.pulls[0], number=3))
                else:
                    entry = next(item for item in result.state["operations"] if item["kind"] == "merge")
                    entry["attempts"] = 2
                handover._check(result, self.top / "first" / "origin.git", {"pr": 1}, handover.proc.run)
                self.assertTrue(result.problems)
                self.assertFalse(result.ok)

    def test_the_command_runs_the_scenario_and_reports_its_result(self) -> None:
        for ok, code in ((True, cli.EXIT_OK), (False, cli.EXIT_BLOCKED)):
            fake = handover.HandoverResult(sandbox=Path("x"), kept=False, problems=[] if ok else ["broken"])
            with self.subTest(ok=ok), mock.patch.object(handover, "run", return_value=fake) as called:
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(cli.main(["demo", "--handover", "--json"]), code)
                self.assertEqual(json.loads(out.getvalue())["ok"], ok)
                self.assertEqual(called.call_args.args, (None,))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["demo", "--handover", "--answers", "B"]), cli.EXIT_USAGE)


if __name__ == "__main__":
    unittest.main()
