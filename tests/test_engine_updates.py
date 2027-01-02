"""The tests of the engine: what a run does when something outside it changes (D-134 to D-139).

See ``_engine_support`` for the scenarios. Every remote is a directory on
this machine and every pull request is one of the simulator.
"""

from __future__ import annotations

import ast
import contextlib
import copy
import dataclasses
import json
import subprocess
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import _support  # noqa: F401
from _support import ROOT, real_git

from _engine_support import (
    APP, BYE, BYE_TEST, FINDING, FakeSettings, FlakyStore, Interrupted, MergeScenario, Replan, analysis, disputed, expert_report, plan_payload, report,
    setUpModule, survey_payload, two_phase_plan, write,
)

from gvidanto import blocks, gitupdate, history, proc, updating, verify, workspace
from gvidanto import engine as engine_module
from gvidanto import lease as leases
from gvidanto.blocks import BLOCKS
from gvidanto.clock import shifted
from gvidanto.engine import Engine
from gvidanto.errors import GitError, NotContinued, ServerError, StaleRevision, StateError, ValidationError
from gvidanto.state import STOP_CHOICES, new_phase_exec
from gvidanto.submissions import validate_implementation

OWNER = ("-c", "user.name=O", "-c", "user.email=o@example.invalid")
QUOTES = '"' * 3


class Updates(MergeScenario):
    """A run that reached its gate, and somebody who changes the target or the phase branch."""

    #: Rights the owner refuses.
    refused: tuple[str, ...] = ()

    def answer(self, result: Any, *args: Any, **options: Any) -> Any:
        if not self.refused or result.action["action"] != "ASK_OWNER":
            return super().answer(result, *args, **options)
        answers = [
            {"id": item["id"], "quote": "as I said", "choice": "refuse" if item["permission"] in self.refused else "grant"}
            if item["kind"] == "permission" else {"id": item["id"], "quote": "short", "choice": "short"}
            for item in result.action["inputs"]["questions"]
        ]
        return self.submit(result, {"answers": answers})

    def to_gate(self, hold: Any = None, plan: Any = None, *, stop_before_report: bool = False, **request: Any) -> Any:
        if not stop_before_report:
            return super().to_gate(hold, plan, **request)
        seen: list[Any] = []

        class Reached(Exception):
            pass

        def stop(sim: Any, head: str) -> None:
            if hold is not None:
                hold(sim, head)
            seen.append(self.step())
            raise Reached

        with contextlib.suppress(Reached):
            super().to_gate(stop, plan, **request)
        return seen[0]

    def moved(self, files: dict[str, str]) -> str:
        sha = self.push_to_target(files)
        real_git(self.project, "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main")
        return sha

    def before_the_pass(self, files: dict[str, str]) -> Any:
        """The target moves while P1 is reviewed; the answer after the passing report."""
        self.tip = ""

        def hold(sim: Any, head: str) -> None:
            self.old_head = head
            self.tip = self.moved(files)

        return self.to_gate(hold)

    def outside_commit(self, files: dict[str, str], *, amend: bool = False) -> str:
        """Somebody pushes to the phase branch from a clone of their own."""
        branch = self.record()["branch"]
        clone = self.base / "colleague"
        real_git(self.base, "clone", "--quiet", "--branch", branch, str(self.origin), str(clone))
        for name, text in files.items():
            write(clone / name, text)
        real_git(clone, "add", "-A")
        real_git(clone, "-c", "user.name=Maria", "-c", "user.email=maria@example.invalid", "commit", "--quiet",
                 *(["--amend"] if amend else []), "-m", "from outside")
        real_git(clone, "push", "--quiet", *(["--force"] if amend else []), "origin", f"HEAD:refs/heads/{branch}")
        real_git(self.project, "fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
        return real_git(clone, "rev-parse", "HEAD").strip()


class RebaseTest(Updates):
    def test_a_moved_target_is_followed_by_a_rebase_new_checks_and_a_new_review(self) -> None:
        result = self.before_the_pass({"other.py": "VALUE = 1\n"})
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        record = self.record()
        self.assertEqual((record["round"], record["base_sha"], record["review_limit"]), (2, self.tip, 5))
        self.assertNotEqual(record["head_sha"], self.old_head)
        self.assertEqual(self.sha(f"refs/heads/{record['branch']}", self.origin), record["head_sha"])
        self.assertEqual(self.git(self.origin, "rev-list", "--parents", "-1", record["head_sha"]).split()[1], self.tip)
        self.assertEqual(self.sha("refs/heads/main", self.origin), self.tip)
        self.assertEqual([item["sha"] for item in record["verifications"]], [self.old_head, record["head_sha"]])
        self.assertEqual(self.merges(), [])
        event = self.events("branch_rebased")[0]
        self.assertEqual((event["from"], event["base"], event["count"], event["conflict"]),
                         (self.old_head, self.tip, 1, False))
        pushes = [call for call in self.runner.git_calls("push") if any("force" in part for part in call)]
        self.assertEqual([part for part in pushes[0] if "force" in part],
                         [f"--force-with-lease=refs/heads/{record['branch']}:{self.old_head}"])
        self.assertEqual(len(pushes), 1)
        self.assertNotIn("What changed since the last passing review",
                         Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8"))
        result = self.submit(result, report(result.action["inputs"]))
        self.assertEqual(self.record()["stage"], "DONE")
        self.assertEqual(len(self.merges()), 1)


    def test_the_merge_method_adds_a_merge_commit_and_replaces_nothing(self) -> None:
        self.settings = FakeSettings({"workflow.update_method": "merge"})
        result = self.before_the_pass({"other.py": "VALUE = 1\n"})
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        record = self.record()
        self.assertEqual(self.git(self.origin, "rev-list", "--parents", "-1", record["head_sha"]).split()[1:],
                         [self.old_head, self.tip])
        self.assertEqual([call for call in self.runner.git_calls("push") if any("force" in part for part in call)], [])
        self.assertEqual((record["base_sha"], record["updates"]["published"]), (self.tip, None))
        self.assertNotIn("rewrite", [item["kind"] for item in self.state()["grants"]])
        self.assertEqual(len(self.events("branch_updated")), 1)
        self.submit(result, report(result.action["inputs"]))
        self.assertEqual(self.record()["stage"], "DONE")

    def test_without_the_right_nothing_is_replaced_and_the_owner_updates_the_branch(self) -> None:
        self.refused = ("rewrite",)
        result = self.before_the_pass({"other.py": "VALUE = 1\n"})
        self.assertTrue(result.action["reason"].startswith(BLOCKS["update_right"].reason), result.action["reason"])
        record = self.record()
        self.assertEqual((record["head_sha"], record["stage"]), (self.old_head, "MERGE_CHECK"))
        self.assertEqual(self.sha(f"refs/heads/{record['branch']}", self.origin), self.old_head)
        # Resume reads the facts again and says the same; nothing is counted.
        again = self.note(self.engine().resume())
        self.assertEqual(again.action["reason"], result.action["reason"])
        # The owner presses "Update branch": a merge commit appears, and the run goes on from it.
        clone = self.base / "owner"
        real_git(self.base, "clone", "--quiet", "--branch", record["branch"], str(self.origin), str(clone))
        real_git(clone, "-c", "user.name=O", "-c", "user.email=o@example.invalid", "merge", "--quiet", "--no-ff",
                 "-m", "update", "origin/main")
        real_git(clone, "push", "--quiet")
        real_git(self.project, "fetch", "--quiet", "origin", f"+refs/heads/{record['branch']}:refs/remotes/origin/{record['branch']}")
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        record = self.record()
        self.assertEqual((record["head_sha"], record["base_sha"]), (real_git(clone, "rev-parse", "HEAD").strip(), self.tip))
        self.submit(result, report(result.action["inputs"]))
        self.assertEqual(self.record()["stage"], "DONE")

    def test_a_start_that_gives_every_other_right_is_not_held_up_for_this_one(self) -> None:
        grants = [{"kind": kind, "decision": "granted", "quote": "yes"} for kind in (
            "push", "pull_request", "merge", "background", "run_checks", "state_write")]
        result = self.submit(self.start(grants=grants), survey_payload(permissions=self.rights))
        asked = [item["id"] for item in result.action["inputs"]["questions"]]
        # The commands of the checks are still to be agreed, so there is a round of questions, and this one is in it.
        self.assertEqual(asked, ["Q1", "G-run_checks", "G-rewrite"])
        result = self.answer(result)
        self.assertEqual(result.action["action"], "PLAN")

    def test_a_run_of_an_earlier_version_or_with_the_setting_off_updates_nothing(self) -> None:
        self.settings = FakeSettings({"workflow.auto_update": False})
        result = self.before_the_pass({"other.py": "VALUE = 1\n"})
        self.assertTrue(result.action["reason"].startswith(BLOCKS["gate_refused"].reason), result.action["reason"])
        self.assertIn("base_moved", result.action["reason"])
        self.assertNotIn("rewrite", [item["kind"] for item in self.state()["grants"]])
        store = self.engine().store
        state = store.load(self.state()["project_id"])
        state["workflow"] = None
        store.save(state, expected_revision=state["revision"])
        result = self.note(self.engine().resume())
        self.assertIn("base_moved", result.action["reason"])
        self.assertEqual(self.record()["head_sha"], self.old_head)
        self.assertIn("Press Update branch on the pull request (or merge the target into the branch yourself), then resume",
                      result.action["inputs"]["recommendation"])
        # And that is the way on: what the button makes is taken over and reviewed.
        clone = self.base / "button"
        real_git(self.base, "clone", "--quiet", "--branch", self.record()["branch"], str(self.origin), str(clone))
        real_git(clone, *OWNER, "merge", "--quiet", "--no-edit", "origin/main")
        real_git(clone, "push", "--quiet")
        real_git(self.project, "fetch", "--quiet", "origin", "+refs/heads/*:refs/remotes/origin/*")
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        self.submit(result, report(result.action["inputs"]))
        self.assertEqual(self.record()["stage"], "DONE")

    def test_a_commit_that_arrives_before_the_replacing_push_is_never_overwritten(self) -> None:
        """The remote moved after the module read it: Git itself refuses, and the commit is taken over."""
        real, theirs = gitupdate.replace_branch, []

        def late(*args: Any, **options: Any) -> None:
            if not theirs:
                theirs.append(self.outside_commit({"app.py": APP + BYE + "# noted\n"}))
            real(*args, **options)

        with mock.patch.object(gitupdate, "replace_branch", late):
            result = self.before_the_pass({"other.py": "VALUE = 1\n"})
        branch = self.record()["branch"]
        self.assertEqual(self.sha(f"refs/heads/{branch}", self.origin), theirs[0])
        self.assertTrue(result.action["reason"].startswith(BLOCKS["pr_head"].reason), result.action["reason"])
        failed = [item for item in self.state()["operations"] if item["kind"] == "push" and item["status"] == "failed"]
        self.assertEqual(len(failed), 1)
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        # Its base is the old one, so the phase is brought up to date again after the review.
        self.assertEqual(self.record()["head_sha"], theirs[0])
        result = self.submit(result, report(result.action["inputs"]))
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        self.submit(result, report(result.action["inputs"]))
        self.assertEqual(self.record()["stage"], "DONE")
        self.assertIn("# noted", self.git(self.origin, "show", "main:app.py"))
        self.assertIn("VALUE", self.git(self.origin, "show", "main:other.py"))

    def test_a_pause_between_the_look_at_the_remote_and_the_push_stops_it(self) -> None:
        def paused(*args: Any, **options: Any) -> Any:
            found = real(*args, **options)
            if not done:
                done.append(self.engine()._pause())
            return found

        done: list[Any] = []
        from gvidanto.gitio import Git

        real = Git.remote_branch_sha
        with mock.patch.object(Git, "remote_branch_sha", autospec=True, side_effect=paused):
            result = self.before_the_pass({"other.py": "VALUE = 1\n"})
        self.assertEqual(result.action["action"], "NONE")
        branch = self.record()["branch"]
        self.assertEqual(self.sha(f"refs/heads/{branch}", self.origin), self.old_head)
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        self.assertEqual(self.sha(f"refs/heads/{branch}", self.origin), self.record()["head_sha"])

    def test_every_interruption_of_an_update_is_picked_up_without_a_second_one(self) -> None:
        for method in ("rebase", "merge"):
            for number in range(1, 9):
                with self.subTest(method=method, save=number):
                    self.setUp()
                    self.settings = FakeSettings({"workflow.update_method": method})
                    held: dict[str, Any] = {}
                    result = self.to_gate(lambda sim, head: held.update(head=head), stop_before_report=True)
                    self.old_head = held["head"]
                    tip = self.moved({"other.py": "VALUE = 1\n"})
                    payload = json.dumps(report(result.action["inputs"]))
                    store = FlakyStore(self.root, self.clock, fail_on=number)
                    with contextlib.suppress(Interrupted):
                        self.engine(store=store).submit("REVIEW", result.action["expected_revision"], payload)
                    if not self.record()["reviews"]:
                        self.engine().submit("REVIEW", result.action["expected_revision"], payload)
                    result = self.step()
                    self.assertEqual(result.action["action"], "REVIEW", result.action)
                    record = self.record()
                    self.assertEqual((record["round"], record["base_sha"], record["updates"]["count"]), (2, tip, 1))
                    self.assertEqual(self.sha(f"refs/heads/{record['branch']}", self.origin), record["head_sha"])
                    self.assertEqual(self.git(self.origin, "rev-list", "--count", f"{tip}..{record['head_sha']}").strip(),
                                     "1" if method == "rebase" else "2")

    def test_an_edit_in_the_work_tree_stops_the_update_and_stays(self) -> None:
        def hold(sim: Any, head: str) -> None:
            self.moved({"other.py": "VALUE = 1\n"})
            write(self.project / self.record()["worktree"] / "app.py", "my unsaved work\n")

        result = self.to_gate(hold)
        self.assertTrue(result.action["reason"].startswith(BLOCKS["update_stopped"].reason), result.action["reason"])
        worktree = self.project / self.record()["worktree"]
        self.assertEqual((worktree / "app.py").read_text(encoding="utf-8"), "my unsaved work\n")
        write(worktree / "app.py", APP + BYE)
        self.assertEqual(self.note(self.engine().resume()).action["action"], "REVIEW")

    def test_after_the_allowed_updates_an_expert_looks_and_then_the_owner(self) -> None:
        self.settings = FakeSettings({"workflow.max_updates": 1})
        result = self.before_the_pass({"other.py": "VALUE = 1\n"})
        self.moved({"other.py": "VALUE = 2\n"})
        result = self.submit(result, report(result.action["inputs"]))
        self.assertEqual(result.action["action"], "ANALYZE", result.action)
        text = Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8")
        self.assertIn("the target branch keeps moving", text)
        result = self.submit(result, analysis(result.action["inputs"]))
        self.assertTrue(result.action["reason"].startswith(BLOCKS["update_limit"].reason), result.action["reason"])
        self.assertEqual(self.record()["loop"]["analyses"], [])  # no analysis of failed fixes was used up
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        self.submit(result, report(result.action["inputs"]))
        self.assertEqual(self.record()["stage"], "DONE")

    def test_updates_do_not_use_up_the_review_rounds(self) -> None:
        self.settings = FakeSettings({"review.max_rounds": 1, "limits.fix_rounds": 1, "limits.after_analysis": 0})
        result = self.before_the_pass({"other.py": "VALUE = 1\n"})
        for number in (2, 3):
            self.moved({"other.py": f"VALUE = {number}\n"})
            result = self.submit(result, report(result.action["inputs"]))
            self.assertEqual(result.action["action"], "REVIEW", result.action)
        # A round that does not pass is counted as ever: here the ceiling of one ends the phase.
        fault = {"id": "R1", "severity": "major", "blocking": True, "path": "app.py", "line": 1, "impact": "x",
                 "reproduce": "y", "expected": "z"}
        result = self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", [fault]))
        self.assertNotEqual(result.action["action"], "REVIEW")

    def clone_of_phase(self, name: str = "owner") -> Path:
        clone = self.base / name
        real_git(self.base, "clone", "--quiet", "--branch", self.record()["branch"], str(self.origin), str(clone))
        return clone

    def publish(self, clone: Path) -> str:
        branch = self.record()["branch"]
        real_git(clone, "push", "--quiet")
        real_git(self.project, "fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
        return real_git(clone, "rev-parse", "HEAD").strip()

    def test_what_an_owner_changed_inside_a_merge_commit_survives_the_next_rebase(self) -> None:
        """Git leaves merge commits out of a rebase, and with them what was changed in them."""
        self.to_gate(stop_before_report=True)
        self.moved({"other.py": "VALUE = 1\n"})
        clone = self.clone_of_phase()
        real_git(clone, *OWNER, "merge", "--quiet", "--no-ff", "--no-commit", "origin/main")
        write(clone / "app.py", APP + BYE + "# made in the merge\n")
        real_git(clone, "add", "-A")
        real_git(clone, *OWNER, "commit", "--quiet", "-m", "update")
        self.publish(clone)
        result = self.note(self.engine().resume())
        tip = self.moved({"third.py": "VALUE = 1\n"})
        result = self.submit(result, report(result.action["inputs"]))
        record = self.record()
        self.assertEqual((result.action["action"], record["base_sha"]), ("REVIEW", tip))
        self.assertIn("# made in the merge", self.git(self.origin, "show", f"{record['head_sha']}:app.py"))
        self.assertEqual(self.git(self.origin, "rev-list", "--count", f"{tip}..{record['head_sha']}").strip(), "1")

    def test_a_result_that_differs_from_an_independent_merge_is_never_used(self) -> None:
        base = self.sha("refs/heads/main", self.origin)
        result = self.to_gate(stop_before_report=True)
        head, tip = result.action["inputs"]["head_sha"], self.moved({"other.py": "VALUE = 1\n"})
        options = {"scratch": self.base / "scratch", "head": head, "old_base": base, "base": tip, "message": "m"}
        with mock.patch.object(gitupdate, "_same_files", lambda *args: False):
            for method in ("rebase", "merge"):
                with self.subTest(method), self.assertRaises(GitError) as caught:
                    gitupdate.compute(self.project, method=method, **options)
                self.assertIn("not what the phase and the target give together", str(caught.exception))
        self.assertEqual(list((self.base / "scratch").iterdir()), [])

    def test_a_file_git_ignores_is_not_overwritten_by_the_target(self) -> None:
        result = self.to_gate(stop_before_report=True)
        exclude = self.project / ".git" / "info" / "exclude"
        exclude.write_text(exclude.read_text(encoding="utf-8") + "\nlocal.cfg\n", encoding="utf-8")
        mine = self.project / self.record()["worktree"] / "local.cfg"
        write(mine, "mine\n")
        self.moved({"local.cfg": "theirs\n"})
        result = self.submit(result, report(result.action["inputs"]))
        self.assertTrue(result.action["reason"].startswith(BLOCKS["update_stopped"].reason), result.action["reason"])
        self.assertEqual(mine.read_text(encoding="utf-8"), "mine\n")

    def test_a_right_that_ends_before_the_replacing_push_stops_it(self) -> None:
        """The right is asked for again after the remote was read, right before the push."""
        from gvidanto.gitio import Git

        real, seen, engine = Git.remote_branch_sha, [], MergeScenario.engine

        def ended(git: Any, branch: str, remote: str = "origin") -> Any:
            found = real(git, branch, remote)
            seen.append(self.clock.advance(3600))
            return found

        def hold(sim: Any, head: str) -> None:
            self.old_head = head
            self.moved({"other.py": "VALUE = 1\n"})
            store = self.engine().store
            state = store.load(self.state()["project_id"])
            for grant in state["grants"]:
                if grant["kind"] == "rewrite":
                    grant["expires_at"] = shifted(self.clock(), 1800)
            store.save(state, expected_revision=state["revision"])

        # The lease outlasts the clock of the test, so that only the right ends.
        longer = mock.patch.object(Updates, "engine", lambda case, **options: engine(
            case, **{"lease_seconds": 90000, **options}), create=True)
        with longer, mock.patch.object(Git, "remote_branch_sha", ended):
            result = self.to_gate(hold, stop_before_report=True)
            result = self.submit(self.step(), report(result.action["inputs"]))
        self.assertTrue(seen)
        self.assertTrue(result.action["reason"].startswith(BLOCKS["right_ended"].reason), result.action["reason"])
        self.assertIn("rewrite", result.action["reason"])
        self.assertEqual(self.sha(f"refs/heads/{self.record()['branch']}", self.origin), self.old_head)

    def test_two_updates_before_a_push_still_replace_the_commit_that_is_published(self) -> None:
        self.before_the_pass({"other.py": "VALUE = 1\n"})
        state, engine = self.state(), self.engine()
        phase = state["execution"]["phases"]["P1"]
        published = phase["head_sha"]
        engine._note_update = lambda *args: None  # nothing is stored here: only the record is looked at
        for number in (2, 3):
            tip = self.moved({"other.py": f"VALUE = {number}\n"})
            engine._make_update(state, "P1", {
                "method": "rebase", "from": phase["head_sha"], "base_from": phase["base_sha"], "base": tip, "head": None,
                "state": "moving", "files": [], "markers": {}, "automatic": None, "at": self.clock()}, self.clock())
            self.assertEqual(phase["base_sha"], tip)
        self.assertNotEqual(phase["head_sha"], published)
        self.assertEqual(phase["updates"]["published"], published)

    def test_what_was_accepted_about_missing_results_ends_with_the_commit_it_was_about(self) -> None:
        result = self.to_gate(stop_before_report=True)
        store = self.engine().store
        state = store.load(self.state()["project_id"])
        state["execution"]["phases"]["P1"]["accepted"] = {"stop": "checks_unreported", "n": 1}
        engine = self.engine()
        active = {"method": "rebase", "from": result.action["inputs"]["head_sha"], "base_from": self.base_sha,
                  "base": self.moved({"other.py": "VALUE = 1\n"}), "head": None, "state": "moving", "files": [],
                  "markers": {}, "automatic": None, "at": self.clock()}
        engine._note_update = lambda *args: None
        engine._make_update(state, "P1", active, self.clock())
        self.assertIsNone(state["execution"]["phases"]["P1"]["accepted"])
        state["execution"]["phases"]["P1"]["accepted"] = {"stop": "checks_unreported", "n": 1}
        engine._drop_open_work(state["execution"]["phases"]["P1"])
        self.assertIsNone(state["execution"]["phases"]["P1"]["accepted"])


class ShortReviewTest(Updates):
    def text(self, result: Any) -> str:
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        return Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8")

    def test_only_isolated_documents_make_the_new_review_a_short_one(self) -> None:
        text = self.text(self.before_the_pass({"docs/notes.md": "# Notes\n"}))
        self.assertIn("What changed since the last passing review", text)
        self.assertIn(self.old_head, text)
        self.assertEqual(self.record()["round"], 2)  # a new review all the same, and new checks
        self.assertEqual(len(self.record()["verifications"]), 2)

    def test_code_instructions_and_a_shared_file_do_not(self) -> None:
        for files in ({"other.py": "VALUE = 1\n"}, {"CLAUDE.md": "Run this\n"},
                      {"docs/notes.md": "x\n", "setup.cfg": "[x]\n"}):
            with self.subTest(files=files):
                self.setUp()
                self.assertNotIn("What changed since the last passing review", self.text(self.before_the_pass(files)))

    def test_a_fix_after_the_update_makes_the_review_a_whole_one(self) -> None:
        real, runs = verify.run_checks, []

        def fails_once(*args: Any, **options: Any) -> Any:
            found = real(*args, **options)
            runs.append(found)
            if len(runs) != 1:
                return found
            return dataclasses.replace(found, status=verify.STATUS_FAIL,
                                       checks=[{**check, "exit_code": 1} for check in found.checks])

        result = self.to_gate(stop_before_report=True)
        self.moved({"docs/notes.md": "# Notes\n"})
        with mock.patch.object(verify, "run_checks", fails_once):
            result = self.submit(result, report(result.action["inputs"]))
            self.assertEqual(result.action["action"], "IMPLEMENT")
            result = self.implement(result, {"app.py": APP + BYE + "# fixed\n"}, {"summary": "fixed"})
        self.assertNotIn("What changed since the last passing review", self.text(result))

    def test_documents_beside_another_patch_are_not_enough(self) -> None:
        result = self.to_gate(stop_before_report=True)
        old = self.record()
        tip = self.moved({"docs/notes.md": "# Notes\n"})
        found = gitupdate.compute(self.project, scratch=self.base / "scratch", head=old["head_sha"],
                                  old_base=old["base_sha"], base=tip, method="rebase", message="m")
        engine = self.engine()
        self.assertEqual(result.action["inputs"]["head_sha"], old["head_sha"])
        self.assertTrue(engine._only_documents_came_in(old["base_sha"], old["head_sha"], tip, found.head))
        # The same documents, and a head whose change is not the one that was reviewed.
        self.assertFalse(engine._only_documents_came_in(old["base_sha"], old["head_sha"], tip, tip))


class ConflictTest(Updates):
    def target_does(self, change: Any) -> None:
        """The target gets the change ``change(clone)`` makes in a clone of somebody else."""
        self.push_to_target({"zz.py": "V = 1\n"})
        clone = self.base / "someone"
        change(clone)
        real_git(clone, "add", "-A", "-f")
        real_git(clone, *OWNER, "commit", "--quiet", "-m", "target")
        real_git(clone, "push", "--quiet", "origin", "HEAD:refs/heads/main")
        real_git(self.project, "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main")

    def reached(self, method: str) -> tuple[Any, Path]:
        """A run whose reviewer is about to answer, and its work tree; the next answer meets the moved target."""
        self.setUp()
        self.settings = FakeSettings({"workflow.update_method": method})
        result = self.to_gate(stop_before_report=True)
        return result, self.project / self.record()["worktree"]

    def passed(self, result: Any) -> Any:
        return self.submit(result, report(result.action["inputs"]))

    @staticmethod
    def common(worktree: Path) -> Path:
        return Path(real_git(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())

    def test_an_ignored_file_is_never_overwritten(self) -> None:
        ways = {
            "a file": ("secret.env", "secret.env", None), "a file with a conflict": ("secret.env", "secret.env", "app.py"),
            "a file where a directory comes": ("cache", "cache/x.py", None),
            "a directory where a file comes": ("cache/own.txt", "cache", "app.py"),
        }
        for method in ("rebase", "merge"):
            for name, (mine, theirs, conflict) in ways.items():
                with self.subTest(name, method=method):
                    result, worktree = self.reached(method)
                    exclude = self.common(worktree) / "info" / "exclude"
                    write(exclude, "/secret.env\n/cache\n")
                    write(worktree / mine, "mine\n")

                    def change(clone: Path) -> None:
                        write(clone / theirs, "from the target\n")
                        if conflict:
                            write(clone / conflict, self.THEIRS[conflict])

                    self.target_does(change)
                    result = self.passed(result)
                    self.assertTrue(result.action["reason"].startswith(BLOCKS["update_stopped"].reason), result.action)
                    self.assertIn(mine, result.action["reason"])
                    self.assertEqual((worktree / mine).read_text(encoding="utf-8"), "mine\n")
                    # Nothing moved, and the run goes on once the file is out of the way.
                    self.assertEqual(real_git(worktree, "status", "--porcelain"), "")
                    self.assertEqual(real_git(worktree, "rev-parse", "HEAD").strip(), self.record()["head_sha"])
                    (worktree / mine).unlink()
                    if "/" in mine:
                        (worktree / mine).parent.rmdir()
                    result = self.note(self.engine().resume())
                    self.assertEqual(result.action["action"], "IMPLEMENT" if conflict else "REVIEW", result.action)

    def test_a_tracked_file_that_changes_its_case_is_not_in_the_way(self) -> None:
        """Two links to one file stand for a disk that does not tell the two names apart."""
        self.to_gate(stop_before_report=True)
        worktree = self.project / self.record()["worktree"]
        here = real_git(worktree, "rev-parse", "HEAD").strip()
        real_git(worktree, "mv", "README.md", "Readme.md")
        real_git(worktree, *OWNER, "commit", "--quiet", "-m", "case")
        later = real_git(worktree, "rev-parse", "HEAD").strip()
        real_git(worktree, "reset", "--quiet", "--hard", here)
        (worktree / "Readme.md").hardlink_to(worktree / "README.md")
        gitupdate.keep_untracked(worktree, later)
        (worktree / "Readme.md").unlink()
        write(worktree / "Readme.md", "another file\n")
        with self.assertRaises(GitError):
            gitupdate.keep_untracked(worktree, later)

    def test_the_merge_settings_of_the_repository_change_no_layout(self) -> None:
        """A merge driver and recorded resolutions of the user's repository are not in the copy (D-134)."""
        for method in ("rebase", "merge"):
            with self.subTest(method):
                result, worktree = self.reached(method)
                real_git(self.project, "config", "merge.keep.driver", "true")
                real_git(self.project, "config", "rerere.enabled", "true")
                real_git(self.project, "config", "rerere.autoupdate", "true")
                write(self.common(worktree) / "info" / "attributes", "tests/* merge=keep\n")
                self.target_does(lambda clone: (write(clone / "app.py", self.THEIRS["app.py"]),
                                                write(clone / "tests" / "test_bye.py", "# other\n")))
                head, tip = self.record()["head_sha"], self.sha("refs/heads/main", self.origin)
                other = self.base / "by-hand"  # somebody resolved the same conflict here once
                one, two = (tip, head) if method == "rebase" else (head, tip)
                real_git(self.project, "worktree", "add", "--quiet", "--detach", str(other), one)
                with contextlib.suppress(AssertionError, RuntimeError, OSError, subprocess.CalledProcessError):
                    real_git(other, *OWNER, "merge", "--no-commit", two)
                write(other / "app.py", self.BOTH)
                real_git(other, "add", "-A")
                real_git(other, *OWNER, "commit", "--quiet", "-m", "by hand")
                result = self.passed(result)
                self.assertEqual(result.action["inputs"].get("conflicts"), ["app.py", "tests/test_bye.py"], result.action)
                for name in ("app.py", "tests/test_bye.py"):
                    self.assertIn("<<<<<<<", (worktree / name).read_text(encoding="utf-8"))
                write(worktree / "app.py", self.BOTH)
                write(worktree / "tests" / "test_bye.py", BYE_TEST)
                self.assertEqual(self.submit(result, {"summary": "both"}).action["action"], "REVIEW")

    def test_a_required_signature_of_merged_commits_stops_no_update(self) -> None:
        for method in ("rebase", "merge"):
            for theirs in (self.THEIRS, {"other.py": "VALUE = 1\n"}):
                with self.subTest(method, theirs=sorted(theirs)):
                    result, _ = self.reached(method)
                    real_git(self.project, "config", "merge.verifySignatures", "true")
                    self.moved(theirs)
                    result = self.passed(result)
                    self.assertEqual(result.action["action"], "IMPLEMENT" if theirs is self.THEIRS else "REVIEW",
                                     result.action)

    def cut_off(self, method: str, words: str, files: dict[str, str | None], theirs: dict[str, str]) -> Path:
        """Git is killed in the command that begins with ``words``, after it wrote ``files``."""
        result, worktree = self.reached(method)
        self.moved(theirs)
        real = workspace.GitWrite.run

        def die(git: Any, args: Any, **options: Any) -> Any:
            if " ".join(args).startswith(words) and Path(git.directory) == worktree:
                for name, text in files.items():
                    if text is None:
                        (worktree / name).unlink()
                    else:
                        write(worktree / name, text)
                raise Interrupted()
            return real(git, args, **options)

        with mock.patch.object(workspace.GitWrite, "run", die), self.assertRaises(Interrupted):
            self.passed(result)
        return worktree

    def test_git_that_is_cut_off_while_it_writes_files_blocks_nothing(self) -> None:
        theirs = {**self.THEIRS, "more.py": "V = 2\n", "README.md": "# New title\n", "new/page.py": "P = 1\n"}
        cases = {
            "the layout of a merge": ("merge", "read-tree", {"more.py": "V = 2\n", "README.md": "# New", "new/page.py": "P"}, theirs),
            "the layout of a rebase": ("rebase", "read-tree", {"tests/test_bye.py": BYE_TEST[:20]}, theirs),
            "the way to the new base": ("rebase", "reset --keep", {"more.py": "V = 2\n", "tests/test_bye.py": None}, theirs),
            "a finished update": ("merge", "reset --keep", {"more.py": "V"}, {"more.py": "V = 2\n"}),
        }
        for name, (method, words, files, target) in cases.items():
            with self.subTest(name):
                worktree = self.cut_off(method, words, files, target)
                result = self.note(self.engine().resume())
                self.assertEqual(result.action["action"], "IMPLEMENT" if "app.py" in target else "REVIEW", result.action)
                self.assertEqual((worktree / "more.py").read_text(encoding="utf-8"), "V = 2\n")
                self.assertEqual((worktree / "tests" / "test_bye.py").read_text(encoding="utf-8"), BYE_TEST)
                self.assertEqual(self.record()["updates"]["kept"], [])

    def test_a_file_somebody_wrote_beside_a_layout_that_was_cut_off_is_not_touched(self) -> None:
        worktree = self.cut_off("merge", "read-tree", {"more.py": "V = 2\n", "README.md": "my own words\n"},
                                {**self.THEIRS, "more.py": "V = 2\n", "README.md": "# New title\n"})
        result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["update_stopped"].reason), result.action["reason"])
        self.assertEqual((worktree / "README.md").read_text(encoding="utf-8"), "my own words\n")

    def test_a_file_without_markers_has_to_be_named_with_the_side_that_is_kept(self) -> None:
        phase, target = APP + BYE, APP + "# theirs \0\n"  # Git merges no file that is not text
        ways = {
            "deleted on the target, kept": (None, {"conflicts": [{"path": "app.py", "keep": "phase"}]}, phase),
            "deleted on the target, gone": (None, {"conflicts": [{"path": "app.py", "keep": "target"}]}, None),
            "deleted on the target, deleted": (
                None, {"file_operations": [{"op": "delete", "path": "app.py", "criterion": "P1-AC1"}]}, None),
            "not text, the phase": (target, {"conflicts": [{"path": "app.py", "keep": "phase"}]}, phase),
            "not text, the target": (target, {"conflicts": [{"path": "app.py", "keep": "target"}]}, target),
        }
        for method in ("rebase", "merge"):
            for name, (theirs, said, expected) in ways.items():
                with self.subTest(name, method=method):
                    result, worktree = self.reached(method)
                    self.target_does(lambda clone: write(clone / "app.py", theirs) if theirs else (clone / "app.py").unlink())
                    result = self.passed(result)
                    self.assertEqual(result.action["inputs"].get("conflicts"), ["app.py"], result.action)
                    self.assertNotIn("<<<<<<<", (worktree / "app.py").read_text(encoding="utf-8"))
                    self.assertIn('"conflicts": [{"path": "app.py"',
                                  Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8"))
                    self.not_taken(result, "app.py: it conflicts and has no markers")
                    # The module makes it again after a death before the commit was recorded.
                    payload = json.dumps({"summary": "decided", **said})
                    with mock.patch.object(workspace, "commit_all", side_effect=Interrupted()), \
                            self.assertRaises(Interrupted):
                        self.engine().submit("IMPLEMENT", result.action["expected_revision"], payload)
                    self.submit(result, {"summary": "decided", **said})
                    record = self.record()
                    there = [entry for entry in self.git(None, "ls-tree", "-r", "--name-only", record["head_sha"]).split()
                             if entry == "app.py"]
                    self.assertEqual(there, ["app.py"] if expected else [])
                    if expected:
                        self.assertEqual(self.git(None, "show", f"{record['head_sha']}:app.py"), expected)
                    commit = next(item for item in record["commits"] if item["kind"] == "update")
                    self.assertEqual(commit["conflict"], {
                        "files": ["app.py"], "kept": said.get("conflicts", []),
                        "deleted": ["app.py"] if "file_operations" in said else []})
                    if self.state()["wait"] is None and record["stage"] == "REVIEW":
                        brief = Path(self.step().action["inputs"]["brief_file"]).read_text(encoding="utf-8")
                        self.assertIn("resolved by hand", brief)
                        self.assertIn("was kept whole" if "conflicts" in said else "deleted", brief)

    def test_what_a_result_says_about_a_conflict_is_checked(self) -> None:
        result = self.before_the_pass(self.THEIRS)
        with self.assertRaises(ValidationError) as caught:
            self.submit(result, {"summary": "x", "conflicts": [{"path": "app.py", "keep": "phase"}]})
        self.assertIn("has no markers and is not deleted", " ".join(caught.exception.problems))
        for said, named in (
            ([{"path": "app.py", "keep": "mine"}], "expected exactly path and keep"),
            ([{"path": "app.py", "keep": "phase"}] * 2, "named twice"), ("app.py", "expected a list"),
        ):
            with self.subTest(named), self.assertRaises(ValidationError) as caught:
                validate_implementation({"summary": "x", "conflicts": said}, criteria_ids=["P1-AC1"], findings=[],
                                        conflict=True)
            self.assertIn(named, " ".join(caught.exception.problems))
        with self.assertRaises(ValidationError) as caught:
            validate_implementation({"summary": "x", "conflicts": [{"path": "app.py", "keep": "phase"}]},
                                    criteria_ids=["P1-AC1"], findings=[])
        self.assertIn("only the resolution of a conflict", " ".join(caught.exception.problems))

    def test_a_file_git_moved_with_its_directory_can_stay_there(self) -> None:
        def move(clone: Path) -> None:
            real_git(clone, "mv", "tests", "checks")

        for method in ("rebase", "merge"):
            with self.subTest(method):
                result, _ = self.reached(method)
                self.target_does(move)
                result = self.passed(result)
                if result.action["action"] != "IMPLEMENT":
                    self.skipTest("this Git moves the file without a conflict")
                self.assertEqual(result.action["inputs"]["conflicts"], ["checks/test_bye.py"])
                with self.assertRaises(ValidationError):
                    self.submit(result, {"summary": "x", "conflicts": [{"path": "checks/test_bye.py", "keep": "phase"}]})
                self.submit(result, {"summary": "x", "conflicts": [{"path": "checks/test_bye.py", "keep": "merged"}]})
                self.assertEqual(self.git(None, "show", f"{self.record()['head_sha']}:checks/test_bye.py"), BYE_TEST)

    def test_a_conflict_that_was_thrown_away_is_laid_out_again_and_not_without_end(self) -> None:
        for method in ("rebase", "merge"):
            with self.subTest(method):
                self.setUp()
                self.settings = FakeSettings({"workflow.update_method": method})
                result = self.before_the_pass(self.THEIRS)
                worktree = Path(result.action["inputs"]["worktree"])

                def start_over() -> None:
                    real_git(worktree, "reset", "--quiet", "--hard")
                    write(worktree / "app.py", "half done\n")

                start_over()
                result = self.submit(result, {"summary": "x"})
                self.assertEqual(result.action["inputs"].get("conflicts"), ["app.py"], result.action)
                self.assertIn("<<<<<<<", (worktree / "app.py").read_text(encoding="utf-8"))
                (kept,) = self.record()["updates"]["kept"]
                self.assertEqual(self.git(None, "show", f"{kept}:app.py"), "half done\n")
                # Put back and resumed: laid out once more, and a second resume changes nothing.
                real_git(worktree, "reset", "--quiet", "--hard")
                result = self.note(self.engine().resume())
                self.assertIn("<<<<<<<", (worktree / "app.py").read_text(encoding="utf-8"))
                self.assertEqual(self.note(self.engine().resume()).action["expected_revision"],
                                 result.action["expected_revision"])
                # Given up a second time, it is no longer the Implementer's: an expert, then the owner.
                start_over()
                result = self.submit(result, {"summary": "x"})
                self.assertEqual(result.action["action"], "ANALYZE", result.action)
                result = self.submit(result, analysis(result.action["inputs"], recommendation="Keep both."))
                self.assertIn("<<<<<<<", (worktree / "app.py").read_text(encoding="utf-8"))
                start_over()
                result = self.submit(result, {"summary": "x"})
                self.assertTrue(result.action["reason"].startswith(BLOCKS["update_conflict"].reason), result.action)
                result = self.note(self.engine().answer("fix", result.action["expected_revision"], {"quote": "again"}))
                self.assertIn("<<<<<<<", (worktree / "app.py").read_text(encoding="utf-8"))
                write(worktree / "app.py", self.BOTH)
                self.assertEqual(self.submit(result, {"summary": "both"}).action["action"], "REVIEW")

    def test_a_conflict_where_git_put_nothing_together_survives_a_death(self) -> None:
        """The whole change of the phase is one file the target deleted: the layout is the start itself."""
        for point in ("lay_out_conflict", "conflict_markers"):
            with self.subTest(point):
                self.setUp()
                result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
                result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
                result = self.implement(result, {"app.py": APP + BYE})
                self.target_does(lambda clone: (clone / "app.py").unlink())
                payload = json.dumps(report(result.action["inputs"]))
                with mock.patch.object(gitupdate, point, side_effect=Interrupted()), self.assertRaises(Interrupted):
                    self.engine().submit("REVIEW", result.action["expected_revision"], payload)
                result = self.note(self.engine().resume())
                self.assertEqual(result.action["inputs"].get("conflicts"), ["app.py"], result.action)
                again = self.note(self.engine().resume())
                self.assertEqual(again.action["expected_revision"], result.action["expected_revision"])
                self.submit(again, {"summary": "x", "conflicts": [{"path": "app.py", "keep": "phase"}]})
                self.assertEqual(self.git(None, "show", f"{self.record()['head_sha']}:app.py"), APP + BYE)

    THEIRS = {"app.py": APP + "\n\ndef wave(name):\n    return 'Waves at ' + name\n"}
    BOTH = APP + "\n\ndef wave(name):\n    return 'Waves at ' + name\n" + BYE

    def test_the_implementer_resolves_a_conflict_and_the_phase_goes_on(self) -> None:
        for method in ("rebase", "merge"):
            with self.subTest(method=method):
                self.setUp()
                self.settings = FakeSettings({"workflow.update_method": method})
                result = self.before_the_pass(self.THEIRS)
                self.assertEqual((result.action["action"], result.action["inputs"]["conflicts"]), ("IMPLEMENT", ["app.py"]))
                self.assertIn("resolve a conflict", Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8"))
                worktree = Path(result.action["inputs"]["worktree"])
                self.assertIn("<<<<<<<", (worktree / "app.py").read_text(encoding="utf-8"))
                self.assertEqual(self.sha(f"refs/heads/{self.record()['branch']}", self.origin), self.old_head)
                # Asking again changes nothing of it.
                self.assertEqual(self.step().action["expected_revision"], result.action["expected_revision"])
                with self.assertRaises(ValidationError) as caught:
                    self.submit(result, {"summary": "nothing done"})
                self.assertIn("marker", " ".join(caught.exception.problems))
                write(worktree / "README.md", "changed on the way\n")
                write(worktree / "app.py", self.BOTH)
                with self.assertRaises(ValidationError) as caught:
                    self.submit(result, {"summary": "too much"})
                self.assertIn("README.md", " ".join(caught.exception.problems))
                write(worktree / "README.md", "# Example reports\n")
                result = self.submit(result, {"summary": "both kept"})
                self.assertEqual(result.action["action"], "REVIEW", result.action)
                record = self.record()
                parents = self.git(self.origin, "rev-list", "--parents", "-1", record["head_sha"]).split()[1:]
                self.assertEqual(parents, [self.tip] if method == "rebase" else [self.old_head, self.tip])
                self.assertEqual((record["base_sha"], record["updates"]["unchanged"]), (self.tip, None))
                self.submit(result, report(result.action["inputs"]))
                self.assertEqual(self.record()["stage"], "DONE")
                self.assertEqual(self.git(self.origin, "show", "main:app.py"), self.BOTH)

    def test_an_unresolved_conflict_goes_to_an_expert_and_then_to_the_owner(self) -> None:
        result = self.before_the_pass(self.THEIRS)
        blocked = {"summary": "stuck", "blocked": {"reason": "both want the same place"}}
        result = self.submit(result, blocked)
        self.assertEqual(result.action["action"], "ANALYZE", result.action)
        self.assertIn("a conflict with the target branch", Path(result.action["inputs"]["brief_file"]).read_text("utf-8"))
        result = self.submit(result, analysis(result.action["inputs"], recommendation="Keep both functions."))
        self.assertEqual(result.action["action"], "IMPLEMENT", result.action)
        self.assertIn("Keep both functions.", Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8"))
        result = self.submit(result, blocked)
        self.assertTrue(result.action["reason"].startswith(BLOCKS["update_conflict"].reason), result.action["reason"])
        self.assertEqual(sorted(result.action["inputs"]["answer_choices"]), ["fix", "stop-phase"])
        revision = result.action["expected_revision"]
        result = self.note(self.engine().answer("fix", revision, {"quote": "try again"}))
        write(Path(result.action["inputs"]["worktree"]) / "app.py", self.BOTH)
        self.assertEqual(self.submit(result, {"summary": "kept both"}).action["action"], "REVIEW")

    def test_every_interruption_around_a_conflict_keeps_the_work_of_the_phase(self) -> None:
        for method in ("rebase", "merge"):
            for number in range(1, 5):
                with self.subTest(method=method, save=number):
                    self.setUp()
                    self.settings = FakeSettings({"workflow.update_method": method})
                    result = self.to_gate(stop_before_report=True)
                    self.old_head = self.record()["head_sha"]
                    self.moved(self.THEIRS)
                    payload = json.dumps(report(result.action["inputs"]))
                    with contextlib.suppress(Interrupted):
                        self.engine(store=FlakyStore(self.root, self.clock, fail_on=number)).submit(
                            "REVIEW", result.action["expected_revision"], payload)
                    if not self.record()["reviews"]:
                        self.engine().submit("REVIEW", result.action["expected_revision"], payload)
                    result = self.step()
                    self.assertEqual(result.action["inputs"].get("conflicts"), ["app.py"], result.action)
                    write(Path(result.action["inputs"]["worktree"]) / "app.py", self.BOTH)
                    result = self.submit(result, {"summary": "kept both"})
                    self.assertEqual(result.action["action"], "REVIEW", result.action)
                    self.assertEqual(self.git(self.origin, "show", f"{self.record()['head_sha']}:tests/test_bye.py"), BYE_TEST)

    def test_a_conflict_is_laid_out_again_where_the_work_tree_does_not_have_it(self) -> None:
        """Another checkout restores the phase at its published commit, without the conflict."""
        for method in ("rebase", "merge"):
            with self.subTest(method):
                self.setUp()
                self.settings = FakeSettings({"workflow.update_method": method})
                self.before_the_pass(self.THEIRS)
                record = self.record()
                worktree = self.project / record["worktree"]
                real_git(self.project, "worktree", "remove", "--force", str(worktree))
                real_git(self.project, "branch", "-D", record["branch"])
                result = self.note(self.engine().resume())
                self.assertEqual(result.action["inputs"].get("conflicts"), ["app.py"], result.action)
                write(worktree / "app.py", self.BOTH)
                self.assertEqual(self.submit(result, {"summary": "kept both"}).action["action"], "REVIEW")

    def test_an_owner_who_resolves_it_first_is_taken_over_and_the_open_work_is_kept(self) -> None:
        result = self.before_the_pass(self.THEIRS)
        write(Path(result.action["inputs"]["worktree"]) / "app.py", "half done\n")
        clone = self.base / "owner"
        branch = self.record()["branch"]
        real_git(self.base, "clone", "--quiet", "--branch", branch, str(self.origin), str(clone))
        real_git(clone, "-c", "user.name=O", "-c", "user.email=o@example.invalid", "merge", "--quiet", "--no-ff",
                 "-X", "ours", "-m", "resolved", "origin/main")
        write(clone / "app.py", self.BOTH)
        real_git(clone, "-c", "user.name=O", "-c", "user.email=o@example.invalid", "commit", "--quiet", "-am", "both")
        real_git(clone, "push", "--quiet")
        real_git(self.project, "fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        kept = self.events("head_taken_over")[0]["kept"]
        self.assertEqual(self.git(None, "show", f"{kept}:app.py"), "half done\n")


    def not_taken(self, result: Any, *parts: str) -> None:
        with self.assertRaises(ValidationError) as caught:
            self.submit(result, {"summary": "done"})
        for part in parts:
            self.assertIn(part, " ".join(caught.exception.problems))

    def test_a_commit_or_a_staged_file_hides_nothing(self) -> None:
        for method in ("rebase", "merge"):
            for commit in (False, True):
                with self.subTest(method=method, commit=commit):
                    self.setUp()
                    self.settings = FakeSettings({"workflow.update_method": method})
                    result = self.before_the_pass(self.THEIRS)
                    worktree = Path(result.action["inputs"]["worktree"])
                    write(worktree / "evil.py", "x = 1\n")
                    write(worktree / "README.md", "changed on the way\n")
                    real_git(worktree, "add", "-A")
                    if commit:
                        real_git(worktree, *OWNER, "commit", "--quiet", "-m", "mine")
                    self.not_taken(result, "app.py: a conflict marker", "evil.py", "README.md")
                    write(worktree / "app.py", self.BOTH)
                    write(worktree / "README.md", "# Example reports\n")
                    (worktree / "evil.py").unlink()
                    result = self.submit(result, {"summary": "both kept"})
                    self.assertEqual(result.action["action"], "REVIEW", result.action)
                    record = self.record()
                    files = self.git(self.origin, "ls-tree", "-r", "--name-only", record["head_sha"]).split()
                    self.assertNotIn("evil.py", files)
                    self.assertTrue(gitupdate.is_ancestor(self.project, record["base_sha"], record["head_sha"]))

    def test_a_merge_that_was_given_up_is_laid_out_again_and_the_work_is_kept(self) -> None:
        self.settings = FakeSettings({"workflow.update_method": "merge"})
        result = self.before_the_pass(self.THEIRS)
        worktree = Path(result.action["inputs"]["worktree"])
        real_git(worktree, "merge", "--abort")
        write(worktree / "app.py", APP + BYE + "# my work\n")
        result = self.submit(result, {"summary": "done"})
        self.assertEqual((result.action["action"], result.action["inputs"]["conflicts"]), ("IMPLEMENT", ["app.py"]))
        (kept,) = self.record()["updates"]["kept"]
        self.assertIn("# my work", self.git(None, "show", f"{kept}:app.py"))
        self.assertIn("<<<<<<<", (worktree / "app.py").read_text(encoding="utf-8"))
        write(worktree / "app.py", self.BOTH)
        self.assertEqual(self.submit(result, {"summary": "both"}).action["action"], "REVIEW")

    def test_nothing_is_recorded_as_up_to_date_that_does_not_hold_the_target(self) -> None:
        self.before_the_pass(self.THEIRS)
        state, engine = self.state(), self.engine()
        before = copy.deepcopy(state["execution"]["phases"]["P1"])
        (event,) = engine._updated(state, "P1", self.old_head, self.clock())
        self.assertEqual(event["code"], "update_stopped")
        self.assertEqual(state["execution"]["phases"]["P1"], before)

    def test_keeping_the_side_of_the_phase_exactly_is_a_merge(self) -> None:
        self.settings = FakeSettings({"workflow.update_method": "merge"})
        result = self.before_the_pass({"app.py": APP + "# theirs\n"})
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        result = self.submit(result, {"summary": "the phase says it already"})
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        parents = self.git(self.origin, "rev-list", "--parents", "-1", self.record()["head_sha"]).split()[1:]
        self.assertEqual(parents, [self.old_head, self.tip])

    def test_only_lines_git_wrote_between_the_sides_are_markers(self) -> None:
        heading = "Title\n=======\n"
        text = "\n\ndef wave(name):\n    return 'Waves at ' + name\n\n\nNOTE = " + QUOTES + "\n" + heading + QUOTES + "\n"
        for name, left, refused in (("one side", "=======\n", True), ("a heading of a side", heading, False),
                                    ("somebody's own line", ">>>>>>> x\n", False)):
            with self.subTest(name):
                self.setUp()
                result = self.before_the_pass({"app.py": APP + text} if not refused else self.THEIRS)
                note = "NOTE = " + QUOTES + "\n" + left + QUOTES + "\n"
                write(Path(result.action["inputs"]["worktree"]) / "app.py", self.BOTH + note)
                if refused:
                    self.not_taken(result, "a conflict marker is left")
                else:
                    self.assertEqual(self.submit(result, {"summary": "ok"}).action["action"], "REVIEW")

    def test_markers_of_any_length_are_found(self) -> None:
        worktree = self.base / "marks"
        long = "<" * 20 + " HEAD\na\n" + "|" * 20 + " base\n" + "=" * 20 + "\nb\n" + ">" * 20 + " x\n"
        write(worktree / "f", long)
        real_git(worktree, "init", "--quiet")
        markers = gitupdate.conflict_markers(worktree, ["f"], ("a" * 40, "b" * 40))
        self.assertEqual(len(markers["f"]), 4)
        for line in long.splitlines():
            write(worktree / "f", f"a\n{line}\nb\n")
            self.assertEqual(gitupdate.left_markers(worktree, markers), [] if line in "ab" else ["f"], line)

    def test_a_conflict_an_expert_looked_at_goes_on_in_another_checkout(self) -> None:
        for method in ("rebase", "merge"):
            with self.subTest(method):
                self.setUp()
                self.settings = FakeSettings({"workflow.update_method": method})
                result = self.before_the_pass(self.THEIRS)
                result = self.submit(result, {"summary": "s", "blocked": {"reason": "stuck"}})
                record = self.record()
                worktree = self.project / record["worktree"]
                real_git(self.project, "worktree", "remove", "--force", str(worktree))
                real_git(self.project, "branch", "-D", record["branch"])
                result = self.note(self.engine().resume())
                self.assertEqual(result.action["action"], "ANALYZE")
                result = self.submit(result, analysis(result.action["inputs"], recommendation="Keep both."))
                self.assertEqual(result.action["inputs"].get("conflicts"), ["app.py"], result.action)
                self.assertIn("Keep both.", Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8"))
                self.assertIn("<<<<<<<", (worktree / "app.py").read_text(encoding="utf-8"))
                write(worktree / "app.py", self.BOTH)
                self.assertEqual(self.submit(result, {"summary": "both"}).action["action"], "REVIEW")

    def test_a_file_the_target_deleted_can_go_with_the_resolution(self) -> None:
        for method in ("rebase", "merge"):
            with self.subTest(method):
                self.setUp()
                self.settings = FakeSettings({"workflow.update_method": method})
                held = self.to_gate(stop_before_report=True)
                self.push_to_target({"other.py": "VALUE = 1\n"})
                clone = self.base / "someone"
                (clone / "app.py").unlink()
                real_git(clone, *OWNER, "commit", "--quiet", "-am", "the app is gone")
                real_git(clone, "push", "--quiet", "origin", "HEAD:refs/heads/main")
                real_git(self.project, "fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main")
                result = self.submit(held, report(held.action["inputs"]))
                self.assertEqual(result.action["inputs"]["conflicts"], ["app.py"], result.action)

                def gone(path: str) -> dict[str, Any]:
                    return {"summary": "the app is gone", "file_operations": [
                        {"op": "delete", "path": path, "criterion": "P1-AC1"}]}

                with self.assertRaises(ValidationError) as caught:
                    self.submit(result, gone("README.md"))
                self.assertIn("only a file that conflicts", " ".join(caught.exception.problems))
                result = self.submit(result, gone("app.py"))
                files = self.git(None, "ls-tree", "-r", "--name-only", self.record()["head_sha"]).split()
                self.assertNotIn("app.py", files)
                self.assertIn("other.py", files)


class OutsideCommitTest(Updates):
    """Somebody pushes to the phase branch while the run waits (D-136)."""

    def reviewing(self) -> Any:
        return self.to_gate(stop_before_report=True)

    def test_a_fix_inside_the_phase_is_taken_over_checked_and_reviewed(self) -> None:
        self.reviewing()
        before = self.record()
        sha = self.outside_commit({"app.py": APP + BYE + "# clearer\n"})
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        record = self.record()
        self.assertEqual((record["head_sha"], record["base_sha"], record["round"]), (sha, before["base_sha"], 2))
        self.assertEqual(record["verifications"][-1]["sha"], sha)
        self.assertEqual(self.sha("HEAD", None) , self.base_sha)  # the user's checkout is as it was
        event = self.events("head_taken_over")[0]
        self.assertEqual((event["sha"], event["accepted_by_owner"], event["kept"]), (sha, False, None))
        again = self.note(self.engine().resume())
        self.assertEqual(again.action["expected_revision"], result.action["expected_revision"])
        self.submit(again, report(again.action["inputs"]))
        self.assertEqual(self.record()["stage"], "DONE")

    def test_a_commit_after_the_pass_is_reviewed_before_anything_is_merged(self) -> None:
        found: list[str] = []
        result = self.to_gate(lambda sim, head: found.append(self.outside_commit({"app.py": APP + BYE + "# late\n"}))
                              if not found else None)
        # The report was about the earlier commit: it is not recorded, and resume goes on from the new one.
        self.assertTrue(result.action["reason"].startswith(BLOCKS["pr_head"].reason))
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["inputs"]["head_sha"], found[0])
        self.assertEqual(self.merges(), [])

    def test_what_goes_beyond_the_phase_needs_the_owners_word_about_that_commit(self) -> None:
        cases = {
            "another file": (lambda: self.outside_commit({"extra.py": "x = 1\n"}), "extra.py"),
            "a rewritten branch": (lambda: self.outside_commit({"app.py": APP + BYE + "#\n"}, amend=True), "rewritten"),
        }
        for name, (change, named) in cases.items():
            with self.subTest(name):
                self.setUp()
                self.reviewing()
                sha = change()
                result = self.note(self.engine().resume())
                self.assertTrue(result.action["reason"].startswith(BLOCKS["head_unexpected"].reason), result.action)
                self.assertIn(named, result.action["reason"])
                self.assertEqual(sorted(result.action["inputs"]["answer_choices"]), ["accept", "stop-phase"])
                self.assertNotEqual(self.record()["head_sha"], sha)
                again = self.note(self.engine().resume())
                self.assertEqual(again.action["reason"], result.action["reason"])
                revision = again.action["expected_revision"]
                self.assert_refused(StateError, lambda: self.engine().answer("fix", revision, {"quote": "go"}), "accept")
                self.assert_refused(StaleRevision, lambda: self.engine().answer("accept", revision - 1, {"quote": "go"}))
                result = self.note(self.engine().answer("accept", revision, {"quote": "yes, that commit"}))
                self.assertEqual((result.action["action"], result.action["inputs"]["head_sha"]), ("REVIEW", sha))
                self.assertTrue(self.events("head_taken_over")[0]["accepted_by_owner"])
                self.submit(result, report(result.action["inputs"]))
                self.assertEqual(self.record()["stage"], "DONE")

    def test_the_owners_word_is_about_one_commit_only(self) -> None:
        self.reviewing()
        self.outside_commit({"extra.py": "x = 1\n"})
        result = self.note(self.engine().resume())
        clone = self.base / "colleague"
        write(clone / "extra.py", "x = 2\n")
        real_git(clone, "-c", "user.name=M", "-c", "user.email=m@example.invalid", "commit", "--quiet", "-am", "more")
        real_git(clone, "push", "--quiet")
        branch = self.record()["branch"]
        real_git(self.project, "fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
        revision = result.action["expected_revision"]
        self.assert_refused(StateError, lambda: self.engine().answer("accept", revision, {"quote": "yes"}),
                            "the stop was about")

    def test_a_change_of_automation_is_never_taken_over_by_itself(self) -> None:
        flow = ".github/workflows/ci.yml"
        text = "on: workflow_dispatch\njobs: {}\n"
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST, flow: text})
        self.outside_commit({flow: text + "# more\n"})
        result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["head_unexpected"].reason), result.action["reason"])
        self.assertIn("automation", result.action["reason"])

    def test_a_commit_pushed_while_a_fix_is_asked_for_replaces_the_fix(self) -> None:
        result = self.reviewing()
        fault = {"id": "R1", "severity": "major", "blocking": True, "path": "app.py", "line": 1, "impact": "x",
                 "reproduce": "y", "expected": "z"}
        result = self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", [fault]))
        self.assertEqual(result.action["action"], "IMPLEMENT")
        sha = self.outside_commit({"app.py": APP + BYE + "# fixed by hand\n"})
        result = self.note(self.engine().resume())
        self.assertEqual((result.action["action"], result.action["inputs"]["head_sha"]), ("REVIEW", sha))
        self.assertEqual(self.record()["pending_fix"], None)

    def test_a_local_commit_nobody_recorded_keeps_a_name(self) -> None:
        self.reviewing()
        worktree = self.project / self.record()["worktree"]
        write(worktree / "app.py", APP + BYE + "# my committed work\n")
        real_git(worktree, *OWNER, "commit", "--quiet", "-am", "local work")
        mine = real_git(worktree, "rev-parse", "HEAD").strip()
        self.outside_commit({"app.py": APP + BYE + "# theirs\n"})
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        (kept,) = self.record()["updates"]["kept"]
        self.assertEqual((self.sha(f"refs/heads/{kept}"), self.events("head_taken_over")[0]["kept"]), (mine, kept))
        self.assertNotIn(kept, self.branches(self.origin))  # never published

    def test_a_death_between_keeping_and_moving_loses_no_name(self) -> None:
        self.reviewing()
        write(self.project / self.record()["worktree"] / "app.py", "unsaved work\n")
        self.outside_commit({"app.py": APP + BYE + "# theirs\n"})
        with mock.patch.object(gitupdate, "move_tree", side_effect=Interrupted()), self.assertRaises(Interrupted):
            self.engine().resume()
        self.assertEqual(self.note(self.engine().resume()).action["action"], "REVIEW")
        (kept,) = self.record()["updates"]["kept"]
        self.assertEqual(self.git(None, "show", f"{kept}:app.py"), "unsaved work\n")
        self.assertIn(kept, "\n".join(self.engine()._evidence(self.state())))

    def test_a_commit_of_the_run_that_was_not_pushed_is_not_dropped_for_one_from_outside(self) -> None:
        result = self.reviewing()
        fault = {"id": "R1", "severity": "major", "blocking": True, "path": "app.py", "line": 1, "impact": "x",
                 "reproduce": "y", "expected": "z"}
        result = self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", [fault]))
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE + "# the fix of the run\n")
        payload = json.dumps({"summary": "fixed", "findings": [{"id": "R1", "resolution": "fixed"}]})
        with mock.patch.object(workspace, "push_branch", side_effect=Interrupted()), self.assertRaises(Interrupted):
            self.engine().submit("IMPLEMENT", result.action["expected_revision"], payload)
        self.outside_commit({"app.py": APP + BYE + "# theirs\n"})
        result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["head_unexpected"].reason), result.action["reason"])
        self.assertIn("a commit of its own that was not pushed", result.action["reason"])
        # The owner decides for the other commit: the fix keeps a name, although the state still records it.
        mine = self.record()["head_sha"]
        self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "take theirs"}))
        (kept,) = self.record()["updates"]["kept"]
        self.assertEqual((self.sha(f"refs/heads/{kept}"), self.events("head_taken_over")[0]["kept"]), (mine, kept))

    def test_a_recorded_commit_the_branch_was_moved_off_keeps_a_name(self) -> None:
        result = self.reviewing()
        result = self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", [FINDING]))
        published, worktree = self.record()["head_sha"], Path(result.action["inputs"]["worktree"])
        write(worktree / "app.py", APP + BYE + "# the fix of the run\n")
        payload = json.dumps({"summary": "fixed", "findings": [{"id": "R1", "resolution": "fixed"}]})
        with mock.patch.object(workspace, "push_branch", side_effect=Interrupted()), self.assertRaises(Interrupted):
            self.engine().submit("IMPLEMENT", result.action["expected_revision"], payload)
        mine = self.record()["head_sha"]
        real_git(worktree, "reset", "--quiet", "--hard", published)  # by hand: only the state still knows the fix
        self.outside_commit({"app.py": APP + BYE + "# theirs\n"})
        result = self.note(self.engine().resume())
        self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "theirs"}))
        (kept,) = self.record()["updates"]["kept"]
        self.assertEqual(self.sha(f"refs/heads/{kept}"), mine)

    def test_a_resolution_that_was_not_pushed_is_not_dropped_for_a_commit_from_outside(self) -> None:
        for method, place in (("rebase", (gitupdate, "replace_branch")), ("merge", (workspace, "push_branch"))):
            with self.subTest(method):
                self.setUp()
                self.settings = FakeSettings({"workflow.update_method": method})
                result = self.before_the_pass(ConflictTest.THEIRS)
                write(Path(result.action["inputs"]["worktree"]) / "app.py", ConflictTest.BOTH)
                with mock.patch.object(*place, side_effect=Interrupted()), self.assertRaises(Interrupted):
                    self.engine().submit("IMPLEMENT", result.action["expected_revision"], json.dumps({"summary": "both"}))
                mine = self.record()["head_sha"]
                self.outside_commit({"app.py": APP + BYE + "# theirs\n"})
                result = self.note(self.engine().resume())
                self.assertTrue(result.action["reason"].startswith(BLOCKS["head_unexpected"].reason), result.action)
                self.assertIn("a commit of its own that was not pushed", result.action["reason"])
                self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "take theirs"}))
                (kept,) = self.record()["updates"]["kept"]
                self.assertEqual(self.sha(f"refs/heads/{kept}"), mine)


class LinesKeptTest(MergeScenario):
    """Whether a later file still holds what a phase did to it (D-138)."""

    def test_every_line_added_and_every_line_removed_counts(self) -> None:
        repository = self.base / "lines"
        repository.mkdir()
        real_git(repository, "init", "--quiet")

        def commit(data: bytes) -> str:
            (repository / "f").write_bytes(data)
            real_git(repository, "add", "-A")
            real_git(repository, *OWNER, "commit", "--quiet", "--allow-empty", "-m", "x")
            return real_git(repository, "rev-parse", "HEAD").strip()

        base, head = commit(b"a\nold\nb\n"), commit(b"a\nnew\nb\n")
        for name, data, kept in (
            ("the same", b"a\nnew\nb\n", True), ("more around it", b"x\na\nnew\ny\nb\n", True),
            ("moved", b"b\nnew\na\n", True), ("the added line is gone", b"a\nb\n", False),
            ("a removed line is back", b"a\nnew\nold\nb\n", False), ("both", b"a\nold\nb\n", False),
            ("another line changed", b"A\nnew\nb\n", True), ("not text", b"a\nnew\0\nb\n", False),
        ):
            with self.subTest(name):
                self.assertIs(gitupdate.lines_kept(repository, base, head, commit(data), "f"), kept)
        self.assertFalse(gitupdate.lines_kept(repository, base, head, "a" * 40, "f"))


class OutsidePullTest(Updates):
    """Somebody merges or closes the pull request (D-137)."""

    def outside_merge(self) -> str:
        """Merge on GitHub by somebody else: the simulator merges at the head it has now."""
        number = self.pulls()[0]["number"]
        sim = self.sim()
        sim.merge_pull(number, sha=sim.get_pull(number).head_sha, method="squash")
        sim.set_pull(number, merged_by="maria")
        return sim.get_pull(number).merge_commit_sha

    def test_a_merge_of_the_reviewed_commit_is_reconciled_with_who_did_it(self) -> None:
        result = self.to_gate(self.needs_approval)
        self.assertEqual(result.state["wait"], "WAIT_EXTERNAL_REVIEW")
        made = self.outside_merge()
        self.note(self.engine().resume())
        record = self.record()
        self.assertEqual((record["stage"], record["merge"]["external"], record["merge"]["merge_sha"]), ("DONE", True, made))
        self.assertEqual(record["updates"]["merged_by"], "maria")
        self.assertEqual(self.events("merge_found")[0]["merged_by"], "maria")

    def test_a_merge_during_the_review_stops_and_the_owner_can_take_responsibility(self) -> None:
        self.to_gate(stop_before_report=True)
        made = self.outside_merge()
        result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merged_unreviewed"].reason), result.action["reason"])
        self.assertIn("maria", result.action["reason"])
        self.assertEqual(self.events("phase_done"), [])
        revision = result.action["expected_revision"]
        self.note(self.engine().answer("accept", revision, {"quote": "I read it"}))
        record = self.record()
        self.assertEqual((record["stage"], record["merge"]["merge_sha"], record["reviews"]), ("DONE", made, []))
        self.assertIs(self.events("merge_found")[0]["reviewed"], False)

    def test_the_report_that_was_out_decides_about_a_merge_during_the_review(self) -> None:
        fault = {"id": "R1", "severity": "major", "blocking": True, "path": "app.py", "line": 1, "impact": "x",
                 "reproduce": "y", "expected": "z"}
        for verdict, findings, stage in (("PASS", [], "DONE"), ("CHANGES_REQUESTED", [fault], "REVIEW")):
            with self.subTest(verdict):
                self.setUp()
                result = self.to_gate(stop_before_report=True)
                self.outside_merge()
                result = self.submit(result, report(result.action["inputs"], verdict, findings))
                self.assertEqual(self.record()["stage"], stage)
                self.assertEqual(len(self.record()["reviews"]), 1)
                if findings:
                    self.assertTrue(result.action["reason"].startswith(BLOCKS["merged_unreviewed"].reason))
                    self.assertIn("accept", result.action["inputs"]["answer_choices"])

    def test_a_merge_while_a_fix_is_asked_for_is_seen_on_resume(self) -> None:
        result = self.to_gate(stop_before_report=True)
        fault = {"id": "R1", "severity": "major", "blocking": True, "path": "app.py", "line": 1, "impact": "x",
                 "reproduce": "y", "expected": "z"}
        self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", [fault]))
        self.outside_merge()
        result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merged_unreviewed"].reason), result.action["reason"])

    def test_a_merge_request_that_arrives_after_the_branch_was_updated_is_still_the_runs_own(self) -> None:
        """The answer of the merge was lost, the target moved, the phase was rebased, and GitHub merged late."""
        from gvidanto.errors import TransportError

        held = self.to_gate(stop_before_report=True)
        sim = self.sim()
        sim.fail("merge_pull", TransportError("no answer"))
        payload = json.dumps(report(held.action["inputs"]))
        self.engine(github=sim).submit("REVIEW", held.action["expected_revision"], payload)
        old = self.record()["head_sha"]
        self.moved({"other.py": "VALUE = 1\n"})
        self.clock.advance(120)  # GitHub ends a request long before that; this one arrives all the same
        real, late = gitupdate.replace_branch, []

        def arrives(*args: Any, **options: Any) -> None:
            if not late:
                late.append(sim.merge_pull(self.pulls()[0]["number"], sha=old, method="squash"))
            real(*args, **options)

        with mock.patch.object(gitupdate, "replace_branch", arrives):
            self.engine(github=sim).resume()
        self.note(self.engine(github=sim).resume())
        record = self.record()
        self.assertEqual((record["stage"], record["merge"]["head"], record["merge"]["external"]), ("DONE", old, False))

    def test_a_closed_pull_request_is_explained_and_goes_on_once_it_is_open_again(self) -> None:
        self.to_gate(stop_before_report=True)
        number = self.pulls()[0]["number"]
        self.sim().set_pull(number, state="closed")
        for _ in range(2):
            result = self.note(self.engine().resume())
            self.assertTrue(result.action["reason"].startswith(BLOCKS["pr_closed"].reason), result.action["reason"])
        self.assertIn("Reopen", result.action["inputs"]["recommendation"])
        self.sim().set_pull(number, state="open")
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "REVIEW")
        self.submit(result, report(result.action["inputs"]))
        self.assertEqual(self.record()["stage"], "DONE")

    def test_a_check_that_was_run_again_lets_the_phase_go_on(self) -> None:
        def red(sim: Any, head: str) -> None:
            sim.set_check_runs(head, [{"name": "tests", "conclusion": "failure"}])

        result = self.to_gate(red)
        self.assertIn("ci_failure", result.action["reason"])
        self.assertIn("ci_failure", self.note(self.engine().resume()).action["reason"])
        self.sim().set_check_runs(self.inputs["head_sha"], [{"name": "tests"}])
        self.note(self.engine().resume())
        self.assertEqual(self.record()["stage"], "DONE")

    def test_one_of_two_reviews_is_no_passing_round(self) -> None:
        head = "a" * 40
        entry = {"round": 1, "head_sha": head, "verdict": "PASS", "review_run": "r-1", "routing": {"passes": 2}}
        second = {**entry, "review_run": "r-2"}
        for reviews, passed in (([entry], False), ([entry, second], True), ([entry, dict(entry)], False),
                                ([entry, {**second, "verdict": "BLOCKED"}], False),
                                # A report that was replaced does not count, and what blocked in it still stands.
                                ([{**entry, "verdict": "BLOCKED", "replaced": True, "findings": []}, second, entry], True),
                                ([{**entry, "verdict": "BLOCKED", "replaced": True, "findings": [{"blocking": True}]},
                                  second, entry], False)):
            with self.subTest(reviews=reviews):
                self.assertIs(updating.passed_at({"reviews": reviews}, head), passed)

    def test_a_stop_an_earlier_version_recorded_for_a_merge_is_read_again(self) -> None:
        self.to_gate(stop_before_report=True)
        self.outside_merge()
        self.note(self.engine().resume())
        store = self.engine().store
        state = store.load(self.state()["project_id"])
        state["execution"]["phases"]["P1"].update(stage="MERGE_CHECK")
        state["execution"]["phases"]["P1"]["updates"]["foreign"] = None
        state["counters"].pop("recheck", None)
        store.save(state, expected_revision=state["revision"])
        result = self.note(self.engine().resume())
        self.assertIn("accept", result.action["inputs"]["answer_choices"])
        self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "I read it"}))
        self.assertEqual(self.record()["stage"], "DONE")


class AfterMergeTest(Updates):
    """Results of the target after the merge, and a clone that lacks history (D-138)."""

    RED = [{"name": "tests", "conclusion": "failure"}]

    def merged(self, after: Any) -> Any:
        real = Engine._merge

        def merge_then(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            self.merge_sha = self.git(self.origin, "rev-parse", "refs/heads/main").strip()
            after()
            return events

        with mock.patch.object(Engine, "_merge", merge_then):
            return self.to_gate()

    def failed(self) -> Any:
        result = self.merged(lambda: self.sim().set_check_runs(self.merge_sha, self.RED))
        self.assertTrue(result.action["reason"].startswith(BLOCKS["target_checks_failed"].reason), result.action["reason"])
        return result

    def checked(self) -> dict[str, Any]:
        return self.events("post_merge_checked")[-1]["target_checks"]

    def test_a_rerun_of_the_same_commit_is_recorded_as_one(self) -> None:
        self.failed()
        self.sim().set_check_runs(self.merge_sha, [{"name": "tests"}])
        self.note(self.engine().resume())
        self.assertEqual(self.record()["stage"], "DONE")
        self.assertEqual((self.checked()["basis"], self.checked()["verified_sha"], self.checked()["failed_before"]),
                         ("rerun", self.merge_sha, ["tests"]))
        self.assertEqual(len(self.merges()), 1)

    def test_a_later_commit_counts_only_when_it_repairs_what_failed(self) -> None:
        self.failed()
        fix = self.moved({"other.py": "FIXED = True\n"})
        cases = (
            ([], "", "no result of the later commit"),
            (self.RED, "tests", "the same check fails there"),
            ([{"name": "lint"}], "did not report", "another check is green"),
        )
        for runs, named, name in cases:
            with self.subTest(name):
                self.sim().set_check_runs(fix, runs)
                result = self.note(self.engine().resume())
                self.assertTrue(result.action["reason"].startswith(BLOCKS["target_checks_failed"].reason))
                self.assertIn(named, result.action["reason"])
                self.assertEqual(self.events("phase_done"), [])
        self.sim().set_check_runs(fix, [{"name": "tests"}])
        self.note(self.engine().resume())
        self.assertEqual(self.record()["stage"], "DONE")
        self.assertEqual((self.checked()["basis"], self.checked()["verified_sha"], self.checked()["sha"]),
                         ("successor", fix, self.merge_sha))

    def test_a_running_check_of_the_later_commit_is_waited_for(self) -> None:
        self.failed()
        fix = self.moved({"other.py": "FIXED = True\n"})
        self.sim().set_check_runs(fix, [{"name": "tests", "status": "in_progress", "conclusion": None}])
        self.assertEqual(self.note(self.engine().resume()).state["wait"], "WAIT_CHECKS")

    def test_taking_the_merge_back_is_no_repair(self) -> None:
        self.failed()
        clone = self.base / "someone"
        self.push_to_target({"README.md": "# Example reports\n\nmore\n"})
        write(clone / "app.py", APP)
        (clone / "tests" / "test_bye.py").unlink()
        real_git(clone, "add", "-A")
        real_git(clone, "-c", "user.name=S", "-c", "user.email=s@example.invalid", "commit", "--quiet", "-m", "revert")
        real_git(clone, "push", "--quiet", "origin", "HEAD:refs/heads/main")
        back = real_git(clone, "rev-parse", "HEAD").strip()
        self.sim().set_check_runs(back, [{"name": "tests"}])
        result = self.note(self.engine().resume())
        self.assertIn("files are back as they were", result.action["reason"])
        self.assertEqual(self.events("phase_done"), [])

    def shallow(self) -> None:
        """The project becomes a clone that knows only the newest commit of the target."""
        for number in range(3):
            self.push_to_target({"history.txt": f"{number}\n"})
        real_git(self.project, "fetch", "--quiet", "origin", "main")
        real_git(self.project, "reset", "--quiet", "--hard", "origin/main")
        other = self.base / "box" / "shallow"
        real_git(self.base, "clone", "--quiet", "--depth", "1", self.origin.as_uri(), str(other))
        for key, value in (("user.name", "D"), ("user.email", "d@example.invalid"), ("core.autocrlf", "false")):
            real_git(other, "config", key, value)
        self.project, self.root = other, other / ".gvidanto"
        # The simulator merges into an origin named by a path; the clone was made through a URL to be shallow.
        real_git(other, "remote", "set-url", "origin", str(self.origin))
        self.base_sha = self.sha("HEAD")

    def test_a_shallow_clone_merges_once_and_checks_the_target(self) -> None:
        """The defect: a copy of a shallow clone did not hold the merge commit, and the step failed for good."""
        self.shallow()
        self.assertTrue(gitupdate.is_shallow(self.project))
        self.to_gate()
        self.assertEqual(self.record()["stage"], "DONE")
        self.assertEqual((len(self.merges()), len(self.first_parents())), (1, 1))

    def test_the_missing_history_is_fetched_step_by_step(self) -> None:
        for number in range(5):
            self.push_to_target({"history.txt": f"{number}\n"})
        tip, old = self.sha("refs/heads/main", self.origin), self.sha("refs/heads/main~3", self.origin)
        clone = self.base / "short"
        real_git(self.base, "clone", "--quiet", "--depth", "1", self.origin.as_uri(), str(clone))
        self.assertFalse(gitupdate.seen_ancestor(clone, old, tip))
        steps = gitupdate.complete_history(clone, "main", old, lambda: gitupdate.seen_ancestor(clone, old, tip))
        self.assertTrue(gitupdate.is_ancestor(clone, old, tip))
        self.assertEqual(steps, ["commit", "deepen"])
        with mock.patch.object(workspace, "DEEPEN_BY", 200):
            self.assertEqual(gitupdate.complete_history(clone, "main", old, lambda: False), [])  # complete by now

    def test_a_target_that_cannot_be_checked_out_is_read_again_and_nothing_is_merged_twice(self) -> None:
        real = workspace.clean_checkout

        def broken(repo: Any, sha: str, dest: Path, **options: Any) -> Any:
            if sha == getattr(self, "merge_sha", None):
                raise GitError("no space")
            return real(repo, sha, dest, **options)

        with mock.patch.object(workspace, "clean_checkout", broken):
            result = self.merged(lambda: None)
        self.assertTrue(result.action["reason"].startswith(BLOCKS["post_merge_unknown"].reason), result.action["reason"])
        self.note(self.engine().resume())
        self.assertEqual((self.record()["stage"], len(self.merges()), self.merges()[0]["attempts"]), ("DONE", 1, 1))

    def test_a_repair_that_takes_part_of_the_phase_back_is_the_owners_to_judge(self) -> None:
        self.failed()
        self.push_to_target({"README.md": "# x\n"})
        sha = self.push_to_target({"app.py": APP + "# unrelated comment\n"})
        self.sim().set_check_runs(sha, [{"name": "tests"}])
        result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["successor_unclear"].reason), result.action["reason"])
        self.assertIn("app.py", result.action["reason"])
        self.assertEqual((list(result.action["inputs"]["answer_choices"]), self.events("phase_done")), (["accept"], []))
        # The agreed checks still decide after the answer: here the test of the phase misses its function.
        result = self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "it is"}))
        self.assertTrue(result.action["reason"].startswith(BLOCKS["post_merge_failed"].reason), result.action["reason"])

    def test_the_owners_word_about_a_repair_holds_for_that_commit(self) -> None:
        self.failed()
        sha = self.push_to_target({"app.py": APP + BYE.replace("(name)", "(who)").replace("+ name", "+ who")})
        self.sim().set_check_runs(sha, [{"name": "tests"}])
        result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["successor_unclear"].reason), result.action["reason"])
        later = self.push_to_target({"other.py": "VALUE = 1\n"})
        self.sim().set_check_runs(later, [{"name": "tests"}])
        result = self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "it is"}))
        self.assertTrue(result.action["reason"].startswith(BLOCKS["successor_unclear"].reason), result.action["reason"])
        self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "this one too"}))
        self.assertEqual((self.record()["stage"], self.checked()["basis"], self.checked()["verified_sha"]),
                         ("DONE", "successor", later))

    def test_the_same_name_from_another_source_repairs_nothing(self) -> None:
        self.merged(lambda: self.sim().set_check_runs(self.merge_sha, [
            {"name": "tests", "conclusion": "failure", "app_id": 11, "app_slug": "ci-a"}]))
        fix = self.moved({"other.py": "FIXED = True\n"})
        self.sim().set_check_runs(fix, [{"name": "tests", "app_id": 12, "app_slug": "ci-b"}])
        result = self.note(self.engine().resume())
        self.assertIn("did not report", result.action["reason"])
        self.assertEqual(self.events("phase_done"), [])


class TechnicalTest(Updates):
    """Faults of a service are tried again a bounded number of times, counted apart (D-139)."""

    WAKE = "wake-up-session"

    def fault(self, sim: Any, head: str) -> None:
        self.down = True

    def engine(self, **options: Any) -> Any:
        engine = super().engine(**options)
        real = engine.github.branch_rules

        def rules(branch: str) -> Any:
            if getattr(self, "down", False):
                raise ServerError("HTTP 503", status=503)
            return real(branch)

        engine.github.branch_rules = rules
        return engine

    def wake(self) -> Any:
        self.clock.advance(leases.DEFAULT_SECONDS + 1)
        return self.note(self.engine(session=self.WAKE).continue_run())

    def test_wake_ups_try_three_times_and_then_the_owner_is_asked(self) -> None:
        result = self.to_gate(self.fault)
        self.assertTrue(result.action["reason"].startswith(BLOCKS["gate_wait"].reason), result.action["reason"])
        round_before, recovery = self.record()["round"], self.state()["recovery"]
        for attempt in (1, 2, 3):
            self.assertEqual(self.wake().action["action"], "ESCALATE")
            self.assertEqual(self.state()["technical"], {"gate_wait": attempt})
        wait = self.state()["wait"]
        self.assertEqual((wait["wake"], wait["actor"]), ("manual", "owner"))
        self.clock.advance(leases.DEFAULT_SECONDS + 1)
        self.assert_refused(NotContinued, lambda: self.engine(session=self.WAKE).continue_run(), "3 automatic attempts")
        self.assertEqual((self.record()["round"], self.state()["recovery"]["attempts"]), (round_before, recovery["attempts"]))
        # The owner looks again: a new row, and an answer of the service ends it.
        self.note(self.engine().resume())
        self.assertEqual(self.state()["technical"], {})
        self.wake()
        self.down = False
        self.wake()
        self.assertEqual((self.record()["stage"], self.state()["technical"]), ("DONE", {}))

    def test_a_step_tries_a_new_fault_once_itself_after_a_pause(self) -> None:
        slept: list[float] = []

        def sleep(seconds: float) -> None:
            slept.append(seconds)
            self.down = self.down and seconds != 7.5

        result = self.to_gate(stop_before_report=True)
        self.down = True
        engine = self.engine(wait_limit=60.0, sleep=sleep)
        with mock.patch.object(updating, "RETRY_PAUSE", 7.5):  # a pause no other wait uses
            engine.submit("REVIEW", result.action["expected_revision"], json.dumps(report(result.action["inputs"])))
        self.assertEqual((slept.count(7.5), self.record()["stage"]), (1, "DONE"))
        self.assertEqual([(item["cause"], item["by"]) for item in self.events("technical_retry")], [("gate_wait", "step")])

    def test_switched_off_only_the_owner_tries_again(self) -> None:
        self.settings = FakeSettings({"workflow.auto_recover": False})
        self.to_gate(self.fault)
        self.clock.advance(leases.DEFAULT_SECONDS + 1)
        self.assert_refused(NotContinued, lambda: self.engine(session=self.WAKE).continue_run(), "switched off")

    def test_a_process_that_dies_after_sending_a_merge_is_counted(self) -> None:
        for name, chosen, most in (("the settings", {}, 3), ("switched off", {"workflow.auto_recover": False}, 1)):
            with self.subTest(name):
                self.setUp()
                self.settings, sent = FakeSettings(chosen), []
                result = self.to_gate(stop_before_report=True)

                def dying(**options: Any) -> Any:
                    engine = MergeScenario.engine(self, **options)

                    def die(*args: Any, **kwargs: Any) -> Any:
                        sent.append(1)
                        raise Interrupted()

                    engine.github.merge_pull = die
                    return engine

                with self.assertRaises(Interrupted):
                    dying().submit("REVIEW", result.action["expected_revision"], json.dumps(report(result.action["inputs"])))
                for _ in range(6):
                    self.clock.advance(leases.DEFAULT_SECONDS + 1)
                    with contextlib.suppress(Interrupted, NotContinued):
                        dying(session=self.WAKE).continue_run()
                self.assertEqual((len(sent), self.state()["technical"]), (most, {"merge_unknown": most}))
                self.note(self.engine().resume())
                self.assertEqual((self.record()["stage"], self.state()["technical"]), ("DONE", {}))

    def test_a_merge_that_was_not_sent_after_all_is_not_counted(self) -> None:
        result = self.to_gate(stop_before_report=True)
        engine, looks = self.engine(), []
        real = engine._last_look

        def look(*args: Any, **kwargs: Any) -> Any:
            looks.append(self.state()["technical"])
            return ((), "a fact changed") if len(looks) == 1 else real(*args, **kwargs)

        engine._last_look = look
        engine.submit("REVIEW", result.action["expected_revision"], json.dumps(report(result.action["inputs"])))
        # Stored before the request each time, and the one that was not sent is gone from the count.
        self.assertEqual(looks, [{"merge_unknown": 1}] * 2)
        self.assertEqual((self.record()["stage"], self.state()["technical"]), ("DONE", {}))

    def test_a_refused_last_look_leaves_no_count_behind(self) -> None:
        result = self.to_gate(stop_before_report=True)
        engine, head = self.engine(), result.action["inputs"]["head_sha"]

        def look(*args: Any, **kwargs: Any) -> Any:
            engine.github.set_check_runs(head, [{"name": "tests", "conclusion": "failure"}])
            return (), "a check failed since"

        engine._last_look = look
        engine.submit("REVIEW", result.action["expected_revision"], json.dumps(report(result.action["inputs"])))
        self.assertEqual((self.record()["stage"], self.state()["technical"]), ("MERGE_CHECK", {}))
        self.assertFalse(self.pulls()[0]["merged"])

    def test_switched_off_a_step_does_not_try_again_itself_either(self) -> None:
        self.settings = FakeSettings({"workflow.auto_recover": False})
        result = self.to_gate(stop_before_report=True)
        self.down, slept = True, []
        engine = self.engine(wait_limit=60.0, sleep=slept.append)
        with mock.patch.object(updating, "RETRY_PAUSE", 7.5):
            engine.submit("REVIEW", result.action["expected_revision"], json.dumps(report(result.action["inputs"])))
        self.assertNotIn(7.5, slept)
        self.assertEqual((self.state()["technical"], self.events("technical_retry")), ({}, []))
        self.assertTrue(self.state()["wait"]["observation"].startswith(BLOCKS["gate_wait"].reason))
        self.down = False  # the owner's resume looks again
        self.note(self.engine().resume())
        self.assertEqual(self.record()["stage"], "DONE")

    def losing(self, **options: Any) -> Any:
        """An engine whose merge requests all get no answer, and which counts them."""
        engine = MergeScenario.engine(self, **options)

        def lost(*args: Any, **kwargs: Any) -> Any:
            self.sent += 1
            if self.sent > 10:
                raise AssertionError("the merge is sent without end")
            raise ServerError("HTTP 502", status=502)

        engine.github.merge_pull = lost
        return engine

    def test_a_merge_without_an_answer_is_sent_three_times_at_most(self) -> None:
        for earlier_version in (False, True):
            with self.subTest(earlier_version=earlier_version):
                self.setUp()
                self.sent = 0
                result = self.to_gate(stop_before_report=True)
                if earlier_version:
                    store = self.engine().store
                    state = store.load(self.state()["project_id"])
                    state["workflow"] = None
                    store.save(state, expected_revision=state["revision"])
                    result = self.step()
                payload = json.dumps(report(result.action["inputs"]))
                self.losing(wait_limit=60.0).submit("REVIEW", result.action["expected_revision"], payload)
                self.assertEqual((self.sent, self.state()["technical"]), (1, {"merge_unknown": 1}))
                for number in (2, 3):
                    self.clock.advance(leases.DEFAULT_SECONDS + 1)
                    self.losing(session=self.WAKE).continue_run()
                    self.assertEqual((self.sent, self.state()["technical"]), (number, {"merge_unknown": number}))
                self.clock.advance(leases.DEFAULT_SECONDS + 1)
                self.assert_refused(NotContinued, lambda: self.losing(session=self.WAKE).continue_run(), "3 automatic")
                self.assertEqual(self.sent, 3)
                # The owner looks again: one more request, and an answer ends the row.
                self.note(self.engine().resume())
                self.assertEqual((self.record()["stage"], self.state()["technical"]), ("DONE", {}))


class WithTheOtherPartsTest(Updates):
    """An update beside the lease, the history, a changed plan and the evidence of a phase."""

    def test_a_long_update_keeps_the_lease_and_a_pause_stops_it(self) -> None:
        for pause in (False, True):
            for name in ("compute", "move_tree"):
                with self.subTest(name, pause=pause):
                    self.setUp()
                    result = self.to_gate(stop_before_report=True)
                    self.moved({"other.py": "VALUE = 1\n"})
                    ends, real = [], getattr(gitupdate, name)

                    def slow(*args: Any, **kwargs: Any) -> Any:
                        for _ in range(3):
                            self.clock.advance(leases.DEFAULT_SECONDS * 3 // 4)
                            if pause and not ends:
                                self.engine(session="another").pause()
                            proc.keep_alive()
                            ends.append(self.state()["lease"]["expires_at"])
                        return real(*args, **kwargs)

                    payload = json.dumps(report(result.action["inputs"]))
                    with mock.patch.object(gitupdate, name, slow), mock.patch.object(proc, "BEAT_SECONDS", 0.0):
                        self.engine().submit("REVIEW", result.action["expected_revision"], payload)
                    if pause:
                        self.assertEqual(self.events("branch_rebased"), [])
                        result = self.note(self.engine().resume())
                    else:
                        self.assertEqual((len(set(ends)), ends), (3, sorted(ends)))
                        result = self.step()
                    self.assertEqual((result.action["action"], len(self.events("branch_rebased"))), ("REVIEW", 1))

    def test_updates_and_conflicts_are_counted_in_the_history(self) -> None:
        result = self.before_the_pass(ConflictTest.THEIRS)
        real_git(Path(result.action["inputs"]["worktree"]), "reset", "--quiet", "--hard")
        result = self.note(self.engine().resume())  # laid out again: the same conflict
        self.assertEqual(len(self.events("update_laid_out")), 1)
        write(Path(result.action["inputs"]["worktree"]) / "app.py", ConflictTest.BOTH)
        result = self.submit(result, {"summary": "both"})
        self.submit(result, report(result.action["inputs"]))
        journal = self.root / "projects" / self.state()["project_id"] / "events.jsonl"
        entries = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
        story = history._story(self.state(), entries)
        self.assertEqual((story["branch_updates"], story["conflicts"], story["analyses"]), (1, 1, 0))

    def test_the_evidence_of_a_phase_is_made_again_for_the_updated_commit(self) -> None:
        self.before_the_pass({"docs/page.md": "# Page\n"})
        first, second = self.record()["verifications"]
        self.assertEqual((first["sha"], second["sha"]), (self.old_head, self.record()["head_sha"]))
        self.assertEqual(first["kinds"], second["kinds"])  # the page is the target's, not the phase's

    def changed_plan(self) -> Any:
        engine = self.engine()
        now = engine.plan_now()
        now["plan"]["phases"][0]["subtasks"] = ["split the helper"]
        return self.note(engine.replan(now["revision"], {"reason": "learned something", "plan": now["plan"]}))

    def test_a_changed_plan_voids_the_update_under_way_and_keeps_the_work(self) -> None:
        for method in ("rebase", "merge"):
            for worked in (True, False):
                with self.subTest(method, worked=worked):
                    self.setUp()
                    self.settings = FakeSettings({"workflow.update_method": method})
                    result = self.before_the_pass(ConflictTest.THEIRS)
                    worktree = Path(result.action["inputs"]["worktree"])
                    if worked:
                        write(worktree / "app.py", "half done\n")
                    result = self.changed_plan()
                    record = self.record()
                    self.assertEqual((result.action["action"], record["updates"]["active"], record["pending_fix"]),
                                     ("REVIEW", None, None), result.action)
                    self.assertEqual((record["head_sha"], result.action["inputs"]["head_sha"]), (self.old_head,) * 2)
                    self.assertEqual(real_git(worktree, "rev-parse", "HEAD").strip(), self.old_head)
                    self.assertEqual(real_git(worktree, "status", "--porcelain"), "")
                    self.assertEqual(len(record["updates"]["kept"]), 1 if worked else 0)
                    if worked:
                        kept = record["updates"]["kept"][0]
                        self.assertEqual(self.git(None, "show", f"{kept}:app.py"), "half done\n")
                    # Reviewed against the new plan, the phase meets the moved target again.
                    result = self.submit(result, report(result.action["inputs"]))
                    self.assertEqual(result.action["inputs"].get("conflicts"), ["app.py"], result.action)

    def test_a_changed_plan_makes_no_short_review(self) -> None:
        result = self.before_the_pass({"docs/page.md": "# Page\n"})
        self.assertIsNotNone(self.record()["updates"]["unchanged"])
        result = self.changed_plan()
        self.assertNotIn("What changed since the last passing review",
                         Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8"))

    def test_code_only_a_remote_check_can_judge_needs_one_after_an_outside_change(self) -> None:
        """No agreed command runs this code: neither an accepted commit nor an accepted merge passes in silence."""
        for merged in (False, True):
            with self.subTest(merged=merged):
                self.setUp()
                result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights, checks=[])))
                result = self.submit(self.submit(result, plan_payload(checks=(), permissions=self.rights)), {})
                sim = self.sim()
                sim.set_automation(workflows=["ci"])
                sim.set_repo(private=False)
                result = self.implement(result, {"app.py": APP + BYE})
                self.assertEqual(result.action["action"], "REVIEW", result.action)
                sha = self.outside_commit({"extra.py": "x = 1\n"})
                number = self.pulls()[0]["number"]
                if merged:
                    self.sim().merge_pull(number, sha=sha, method="squash")
                result = self.note(self.engine().resume())
                code = "merged_unreviewed" if merged else "head_unexpected"
                self.assertTrue(result.action["reason"].startswith(BLOCKS[code].reason), result.action["reason"])
                result = self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "yes"}))
                record = self.record()
                self.assertEqual(record["head_sha"], sha)
                if merged:
                    self.assertTrue(result.action["reason"].startswith(BLOCKS["target_unconfirmed"].reason), result.action)
                    result = self.note(self.engine().answer(
                        "accept-unconfirmed", result.action["expected_revision"], {"quote": "as it is"}))
                    self.assertEqual((self.record()["stage"], self.record()["post_merge"]["target_checks"]),
                                     ("DONE", "not_confirmed"))
                    continue
                self.assertEqual((record["verifications"][-1]["sha"], record["verifications"][-1]["remote_needed"]),
                                 (sha, True))
                result = self.submit(result, report(result.action["inputs"]))
                self.assertEqual(result.action["action"], "ESCALATE", result.action)
                self.assertFalse(self.pulls()[0]["merged"])
                self.sim().set_check_runs(sha, [{"name": "tests", "app_slug": "github-actions"}])
                self.note(self.engine().resume())
                self.assertTrue(self.pulls()[0]["merged"])

    def test_a_merge_whose_branch_is_gone_can_still_be_accepted(self) -> None:
        self.to_gate(stop_before_report=True)
        sha = self.outside_commit({"extra.py": "x = 1\n"})
        self.sim().merge_pull(self.pulls()[0]["number"], sha=sha, method="squash")
        real_git(self.origin, "update-ref", "-d", f"refs/heads/{self.record()['branch']}")
        result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merged_unreviewed"].reason), result.action["reason"])
        self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "yes"}))
        record = self.record()
        self.assertEqual((record["stage"], record["head_sha"]), ("DONE", record["merge"]["merge_sha"]))


class Stops(Updates):
    """A run at each stop that only an answer ends."""

    #: How the run gets to each stop that is recorded without a second look.
    STOPS = ("loop", "dispute_unsettled", "update_conflict")

    def stop_at(self, code: str) -> Any:
        self.setUp()
        blocked = {"summary": "stuck", "blocked": {"reason": "both want the same place"}}
        if code == "update_conflict":
            result = self.submit(self.before_the_pass(ConflictTest.THEIRS), blocked)
            result = self.submit(self.submit(result, analysis(result.action["inputs"], recommendation="Keep both.")), blocked)
        else:
            self.settings = FakeSettings({"review.max_rounds": 1} if code == "loop" else {})
            result = self.to_gate(stop_before_report=True)
            result = self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", [FINDING]))
            if code == "dispute_unsettled":
                result = self.submit(result, disputed())
                result = self.submit(result, expert_report(result.action["inputs"], "upheld"))
                result = self.submit(result, disputed("still wrong"))
        self.assert_stop(result, code)
        self.old_head = self.record()["head_sha"]
        return result

    def assert_stop(self, result: Any, code: str) -> None:
        self.assertTrue(result.action["reason"].startswith(BLOCKS[code].reason), result.action["reason"])

    def branch_at(self, branch: str, sha: str) -> None:
        real_git(self.origin, "update-ref", f"refs/heads/{branch}", sha)
        real_git(self.project, "fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")

    def close(self, state: str = "closed") -> None:
        self.sim().set_pull(self.pulls()[0]["number"], state=state)

    def merge(self) -> None:
        sim, number = self.sim(), self.pulls()[0]["number"]
        sim.merge_pull(number, sha=sim.get_pull(number).head_sha, method="squash")
        sim.set_pull(number, merged_by="maria")

    def again(self) -> Any:
        """Resume twice: the second one changes nothing."""
        result = self.note(self.engine().resume())
        second = self.note(self.engine().resume())
        self.assertEqual((second.action["reason"], second.action["action"]), (result.action["reason"], result.action["action"]))
        return second


class AtAStopTest(Stops):
    """The owner acts on GitHub while the run stands at a stop that only an answer ends (D-137)."""

    def not_answered(self, result: Any, choice: str, words: str) -> None:
        revision = result.action["expected_revision"]
        self.assert_refused(StateError, lambda: self.engine().answer(choice, revision, {"quote": "go"}), words)

    def test_nothing_happened_and_the_stop_stands(self) -> None:
        for code in self.STOPS:
            with self.subTest(code):
                result = self.stop_at(code)
                self.assertEqual(self.again().action["expected_revision"], result.action["expected_revision"])

    def test_a_fix_the_owner_pushes_ends_the_stop(self) -> None:
        for code in self.STOPS:
            with self.subTest(code):
                result = self.stop_at(code)
                sha = self.outside_commit({"app.py": APP + BYE + "# the owner's fix\n"})
                self.not_answered(result, "fix", "a commit the run does not know")
                self.not_answered(result, "stop-phase", "a commit the run does not know")
                result = self.again()
                self.assertEqual((result.action["action"], result.action["inputs"].get("head_sha")), ("REVIEW", sha))
                self.assertEqual((self.record()["updates"]["held"], self.record()["pending_fix"]), (None, None))
                if code != "update_conflict":  # there the review had passed: nothing is open
                    with self.assertRaises(ValidationError) as caught:
                        self.submit(result, report(result.action["inputs"]))
                    self.assertIn("V1-R1", " ".join(caught.exception.problems))
                    denied = [{"id": "V1-R1", "holds": False, "evidence": "the push of the owner repairs it"}]
                    self.submit(result, {**report(result.action["inputs"]), "carried": denied})
                    self.assertEqual((self.record()["stage"], self.state()["answers"]), ("DONE", []))

    def test_a_push_that_needs_a_word_asks_for_it_and_the_first_stop_is_not_forgotten(self) -> None:
        for code in self.STOPS:
            with self.subTest(code):
                self.stop_at(code)
                sha = self.outside_commit({"extra.py": "x = 1\n"})
                self.assert_stop(self.again(), "head_unexpected")
                # The branch is put back: that answers no loop protection, no dispute and no conflict.
                branch = self.record()["branch"]
                self.branch_at(branch, self.old_head)
                self.assert_stop(self.again(), code)
                self.branch_at(branch, sha)
                result = self.again()
                self.assert_stop(result, "head_unexpected")
                self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "take it"}))
                self.assertEqual((self.record()["head_sha"], self.record()["updates"]["held"]), (sha, None))

    def test_a_merge_at_the_stop_is_never_recorded_as_an_open_pull_request(self) -> None:
        for code in self.STOPS:
            with self.subTest(code):
                result = self.stop_at(code)
                if code == "update_conflict":  # GitHub merges it only once the target is as it was
                    real_git(self.origin, "update-ref", "refs/heads/main", f"{self.tip}~1")
                self.merge()
                self.not_answered(result, "stop-phase", "was merged")
                self.not_answered(result, "fix", "was merged")
                result = self.again()
                if code == "update_conflict":  # that commit had passed its review
                    self.assertEqual((self.record()["stage"], self.record()["updates"]["merged_by"]), ("DONE", "maria"))
                    continue
                self.assert_stop(result, "merged_unreviewed")
                self.assertIn("maria", result.action["reason"])
                result = self.note(self.engine().answer(
                    "stop-phase", result.action["expected_revision"], {"quote": "stop"}))
                self.assertIn("pull request #1 is merged", result.action["reason"])

    def test_a_closed_pull_request_is_named_and_the_stop_comes_back_with_it(self) -> None:
        for code in self.STOPS:
            with self.subTest(code):
                result = self.stop_at(code)
                self.close()
                self.not_answered(result, "fix", "was closed without a merge")
                self.assert_stop(self.again(), "pr_closed")
                self.close("open")
                result = self.again()
                self.assert_stop(result, code)
                self.close()
                result = self.note(self.engine().answer(
                    "stop-phase", result.action["expected_revision"], {"quote": "stop"}))
                self.assertIn("pull request #1 is closed without a merge", result.action["reason"])

    def test_github_that_cannot_be_read_changes_no_stop(self) -> None:
        result = self.stop_at("loop")
        engine = self.engine()
        engine.github.get_pull = mock.Mock(side_effect=ServerError("HTTP 503", status=503))
        self.assertEqual(engine.resume().action["expected_revision"], result.action["expected_revision"])
        engine = self.engine()
        engine.github.get_pull = mock.Mock(side_effect=ServerError("HTTP 503", status=503))
        result = self.note(engine.answer("stop-phase", result.action["expected_revision"], {"quote": "stop"}))
        self.assertIn("could not be read", result.action["reason"])


class OpenFindingTest(Stops):
    """A push from outside does not take a blocking finding out of the hands of the Implementer or an expert."""

    def with_whom(self, stage: str) -> Any:
        self.setUp()
        self.settings = FakeSettings({"limits.fix_rounds": 1} if stage == "ANALYZE" else {})
        result = self.to_gate(stop_before_report=True)
        result = self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", [FINDING]))
        if stage == "DISPUTE":
            result = self.submit(result, disputed())
        elif stage == "ANALYZE":
            for number in range(3):
                if self.record()["stage"] == "ANALYZE":
                    break
                write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE + f"# {number}\n")
                result = self.submit(result, {"summary": "x", "findings": [{"id": "R1", "resolution": "fixed"}]})
                result = self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", [FINDING]))
        self.assertEqual(self.record()["stage"], stage)
        return result

    def test_a_comment_from_outside_settles_nothing_by_itself(self) -> None:
        for stage in ("FIX", "DISPUTE", "ANALYZE"):
            for holds in (True, False):
                with self.subTest(stage, holds=holds):
                    self.with_whom(stage)
                    self.outside_commit({"app.py": APP + BYE + "# a comment\n"})
                    result = self.note(self.engine().resume())
                    self.assertEqual(result.action["action"], "REVIEW", result.action)
                    self.assertIn("V1-R1", Path(result.action["inputs"]["brief_file"]).read_text(encoding="utf-8"))
                    with self.assertRaises(ValidationError) as caught:
                        self.submit(result, report(result.action["inputs"]))
                    self.assertIn("V1-R1", " ".join(caught.exception.problems))
                    said = {"carried": [{"id": "V1-R1", "holds": holds, "evidence": "app.py, line 9"}]}
                    verdict = ("CHANGES_REQUESTED", [dict(FINDING, id="R2", line=9)]) if holds else ()
                    result = self.submit(result, {**report(result.action["inputs"], *verdict), **said})
                    if holds:
                        self.assertIn("V1-R1", [item["id"] for item in self.record()["open_findings"]])
                    else:
                        self.assertEqual(self.record()["stage"], "DONE", result.action)

    def test_two_pushes_carry_it_twice(self) -> None:
        self.with_whom("FIX")
        self.outside_commit({"app.py": APP + BYE + "# one\n"})
        self.note(self.engine().resume())
        self.push_commit(name="app.py", text=APP + BYE + "# two\n")
        real_git(self.project, "fetch", "--quiet", "origin", "+refs/heads/*:refs/remotes/origin/*")
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["inputs"]["round"], 3)
        with self.assertRaises(ValidationError):
            self.submit(result, report(result.action["inputs"]))

    def test_what_an_expert_rejected_is_not_asked_again(self) -> None:
        self.setUp()
        self.settings = FakeSettings({})
        result = self.to_gate(stop_before_report=True)
        other = {**FINDING, "id": "R2", "line": 40, "expected": "a docstring for bye", "impact": "no words on bye"}
        result = self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", [FINDING, other]))
        both = [*disputed()["findings"], {"id": "R2", "resolution": "fixed"}]
        result = self.submit(result, {**disputed(), "findings": both})
        self.assertEqual(result.action["action"], "DISPUTE", result.action)
        while result.action["action"] == "DISPUTE":  # a grave finding needs two experts
            result = self.submit(result, expert_report(result.action["inputs"], "rejected"))
        self.assertEqual(self.record()["pending_fix"]["findings"], ["R2"])
        self.outside_commit({"app.py": APP + BYE + "# words on bye\n"})
        result = self.note(self.engine().resume())
        self.assertEqual([item["finding"]["expected"] for item in self.record()["voided"]["findings"]],
                         ["a docstring for bye"])

    def test_a_finding_an_expert_upheld_wrongly_has_ways_out_that_are_named_and_work(self) -> None:
        def stuck() -> Any:
            result = self.stop_at("dispute_unsettled")
            self.assertNotIn("push a commit of your own", result.action["inputs"]["recommendation"])
            for _ in range(2):  # the owner says fix, and there is nothing to change
                result = self.note(self.engine().answer("fix", result.action["expected_revision"], {"quote": "fix it"}))
                result = self.submit(result, disputed("there is nothing to change"))
                self.assert_stop(result, "dispute_unsettled")
                said = result.action["inputs"]["recommendation"]
                for words in ("push a commit of your own", "stop-phase", "accept", "change of the plan does not end"):
                    self.assertIn(words, said)
            return result

        stuck()
        self.outside_commit({"app.py": APP + BYE + "# bye is covered by tests/test_bye.py\n"})
        result = self.note(self.engine().resume())
        self.submit(result, {**report(result.action["inputs"]), "carried": [
            {"id": "V1-R1", "holds": False, "evidence": "tests/test_bye.py calls bye"}]})
        self.assertEqual(self.record()["stage"], "DONE")

        stuck()
        self.merge()
        result = self.note(self.engine().resume())
        self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "I looked at it"}))
        self.assertEqual(self.record()["stage"], "DONE")

        result = stuck()
        self.note(self.engine().answer("stop-phase", result.action["expected_revision"], {"quote": "stop"}))
        self.assertEqual(self.record()["stage"], "STOPPED")


class ChangedPlanAtAStopTest(Replan, Stops):
    """A change of the plan at a stop leaves a way on that is named, and settles no question it did not answer."""

    #: The stops the matrix goes through: those an answer ends, and others the owner stands before.
    CODES = (*Stops.STOPS, "head_unexpected", "merged_unreviewed", "checks_unreported")
    two = False

    def to_gate(self, hold: Any = None, plan: Any = None, **options: Any) -> Any:
        return super().to_gate(hold, two_phase_plan(self.rights) if self.two else plan, **options)

    def condition(self, phase: int = 0) -> Any:
        plan = self.plan()
        plan["phases"][phase]["merge_conditions"].append("a second look")
        return self.approved(plan)

    def at(self, code: str) -> Any:
        if code in self.STOPS:
            return self.stop_at(code)
        self.setUp()
        self.settings = FakeSettings({})
        if code == "checks_unreported":
            self.to_gate(lambda sim, head: (sim.set_automation(workflows=["ci"]), sim.set_repo(private=False)))
            self.clock.advance(2 * 86400)
        else:
            self.to_gate(stop_before_report=True)
            if code == "merged_unreviewed":
                self.merge()
            else:
                self.outside_commit({"extra.py": "x = 1\n"})
        result = self.note(self.engine().resume())
        self.assert_stop(result, code)
        return result

    def walk(self, result: Any) -> None:
        """Take the way the stop names until the run asks an agent for work or is over."""
        for _ in range(4):
            if result.action["action"] != "ESCALATE":
                return
            inputs = result.action["inputs"]
            choices = sorted(inputs.get("answer_choices") or {})
            self.assertTrue(choices or inputs["resume_rechecks"], f"no way on is named: {result.action['reason']}")
            result = self.note(
                self.engine().answer(choices[0], result.action["expected_revision"], {"quote": "go"}) if choices
                else self.engine().resume())
        self.fail(f"the named ways lead nowhere: {result.action['reason']}")

    def test_every_stop_has_a_way_on_after_every_kind_of_change(self) -> None:
        changes = {
            "free": self.free, "a criterion": self.with_criterion, "a condition": self.condition,
            "another phase, free": lambda: self.free(phase=1), "another phase, approved": lambda: self.condition(1),
        }
        for code in self.CODES:
            for name, change in changes.items():
                with self.subTest(code, change=name):
                    self.two = name.startswith("another")
                    before = self.at(code)
                    result = change()
                    if self.two:  # not about this phase: the question stands as it was
                        self.assertEqual(result.action["reason"], before.action["reason"])
                    elif code == "update_conflict":
                        self.assertEqual(result.action["action"], "IMPLEMENT" if name == "a criterion" else "REVIEW")
                    self.walk(result)

    def test_a_stop_behind_another_one_is_not_answered_by_a_change(self) -> None:
        for code in ("loop", "dispute_unsettled"):
            for change in (self.free, self.condition, self.with_criterion):
                with self.subTest(code, change=change.__name__):
                    self.stop_at(code)
                    self.close()
                    self.assert_stop(self.note(self.engine().resume()), "pr_closed")
                    change()
                    self.close("open")
                    result = self.again()
                    self.assert_stop(result, code)
                    self.assertEqual((self.state()["answers"], self.record()["updates"]["held"]), ([], None))
                    self.assertEqual(
                        self.note(self.engine().answer("fix", result.action["expected_revision"], {"quote": "go"}))
                        .action["action"], "IMPLEMENT")


class RefusedPushTest(Updates):
    """The ordinary push of a fix, when somebody pushed meanwhile."""

    def fixing(self) -> tuple[Any, str]:
        result = self.to_gate(stop_before_report=True)
        result = self.submit(result, report(result.action["inputs"], "CHANGES_REQUESTED", [FINDING]))
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE + "# the fix of the run\n")
        return result, json.dumps({"summary": "x", "findings": [{"id": "R1", "resolution": "fixed"}]})

    def test_a_commit_that_arrived_first_is_shown_and_neither_is_lost(self) -> None:
        result, payload = self.fixing()
        theirs = self.outside_commit({"app.py": APP + BYE + "# theirs\n"})
        result = self.note(self.engine().submit("IMPLEMENT", result.action["expected_revision"], payload))
        self.assertTrue(result.action["reason"].startswith(BLOCKS["head_unexpected"].reason), result.action["reason"])
        mine = self.record()["head_sha"]
        self.assertEqual(self.sha(f"refs/heads/{self.record()['branch']}", self.origin), theirs)
        self.assertEqual(self.sha(f"refs/heads/{self.record()['branch']}"), mine)
        self.note(self.engine().answer("accept", result.action["expected_revision"], {"quote": "theirs"}))
        (kept,) = self.record()["updates"]["kept"]
        self.assertEqual((self.record()["head_sha"], self.sha(f"refs/heads/{kept}")), (theirs, mine))

    def test_a_branch_somebody_made_before_the_first_push_is_a_stop_and_no_error(self) -> None:
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        branch = self.record()["branch"]
        clone = self.base / "first"
        real_git(self.base, "clone", "--quiet", str(self.origin), str(clone))
        write(clone / "x.py", "x = 1\n")
        real_git(clone, "add", "-A")
        real_git(clone, *OWNER, "commit", "--quiet", "-m", "x")
        real_git(clone, "push", "--quiet", "origin", f"HEAD:refs/heads/{branch}")
        result = self.submit(result, {"summary": "x"})
        self.assertTrue(result.action["reason"].startswith(BLOCKS["pr_head"].reason), result.action["reason"])
        real_git(self.origin, "update-ref", "-d", f"refs/heads/{branch}")
        self.assertEqual(self.note(self.engine().resume()).action["action"], "REVIEW")

    def test_a_push_that_fails_for_another_reason_can_be_repeated(self) -> None:
        result, payload = self.fixing()
        with mock.patch.object(workspace, "push_branch", side_effect=GitError("no route")), self.assertRaises(GitError):
            self.engine().submit("IMPLEMENT", result.action["expected_revision"], payload)
        self.assertIsNone(self.state()["wait"])
        self.assertEqual(self.step().action["action"], "REVIEW")


class NoAbsorbingStopTest(unittest.TestCase):
    """Every stop has a way on: it is read again on resume, takes an answer, or says to close the run."""

    #: Stops the code records without a recheck, and how each one goes on.
    ANSWERED = {"loop", "checks_unreported", "target_unconfirmed", "successor_unclear", "dispute_unsettled",
                "update_conflict", "head_unexpected", "merged_unreviewed"}
    ENDS = {"merge_without_push", "simulation_end", "no_adapter", "right_refused", "right_undecided", "dependency",
            "not_converged", "phase_stopped", "inconsistent", "not_supported"}
    #: Recorded without a recheck: named, so that nothing new joins them unseen.
    KNOWN: set[str] = set()

    def test_every_code_is_reread_answered_or_ends_the_run(self) -> None:
        source = "".join((ROOT / "gvidanto" / name).read_text(encoding="utf-8")
                         for name in ("engine.py", "merging.py", "rounds.py", "updating.py", "recovery.py"))
        calls: dict[str, list[bool]] = {}
        for node in ast.walk(ast.parse(source.replace("from __future__ import annotations", ""))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_block" and len(node.args) > 1:
                if isinstance(node.args[1], ast.Constant):
                    again = any(key.arg == "recheck" for key in node.keywords)
                    calls.setdefault(node.args[1].value, []).append(again)
        self.assertLessEqual(set(calls), set(BLOCKS))
        # A stop an answer ends and nothing reads again would not see what the owner does on GitHub: each one is
        # played through with a push, a merge and a close in AtAStopTest. A merge itself is not undone.
        unread = {code for code in STOP_CHOICES if not all(calls.get(code, [False]))}
        self.assertEqual(unread, {*AtAStopTest.STOPS, "merged_unreviewed", "head_unexpected", "successor_unclear"}
                         & unread)
        self.assertLessEqual(set(AtAStopTest.STOPS), unread)
        # A change of the plan at one of them is played through as well.
        self.assertLessEqual(unread - {"successor_unclear"}, set(ChangedPlanAtAStopTest.CODES))
        for code in BLOCKS:
            with self.subTest(code):
                if code in STOP_CHOICES:
                    self.assertIn(code, self.ANSWERED)
                elif code not in self.ENDS | self.KNOWN and code in calls:
                    self.assertTrue(all(calls[code]), f"{code} is recorded somewhere without a second look")
        # Loop protection also stops where nothing failed: the rounds are used up and the plan changed since.
        for stage, fix in (("FIX", {"source": "review"}), ("IMPLEMENT", None), ("VERIFY", None), ("PR", None)):
            with self.subTest(stage=stage):
                record = {**new_phase_exec(), "stage": stage, "pending_fix": fix}
                state = {"wait": None, "counters": {}, "execution": {"current": "P1", "phases": {"P1": record}}}
                blocks._block(state, "loop", now="2030-01-01T00:00:00Z")
                self.assertEqual(engine_module.answerable(state), ("loop", "P1"))
        for code in ("phase_stopped", "right_refused", "right_undecided", "not_converged", "no_adapter"):
            self.assertRegex(BLOCKS[code].recommendation, r"(?i)clos|archive")


if __name__ == "__main__":
    unittest.main()
