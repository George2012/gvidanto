"""The tests of the engine: what a run does when something outside it changes (D-134 to D-139).

See ``_engine_support`` for the scenarios. Every remote is a directory on
this machine and every pull request is one of the simulator.
"""

from __future__ import annotations

import ast
import contextlib
import json
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import _support  # noqa: F401
from _support import ROOT, real_git

from _engine_support import (
    APP, BYE, BYE_TEST, FakeSettings, FlakyStore, Interrupted, MergeScenario, analysis, plan_payload, report,
    setUpModule, survey_payload, write,
)

from gvidanto import gitupdate, updating, workspace
from gvidanto import lease as leases
from gvidanto.blocks import BLOCKS
from gvidanto.engine import Engine
from gvidanto.errors import GitError, NotContinued, ServerError, StaleRevision, StateError, ValidationError
from gvidanto.state import STOP_CHOICES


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


class ConflictTest(Updates):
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
        self.assertIn("no longer holds the change", result.action["reason"])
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
        self.assertFalse(gitupdate.is_ancestor(clone, old, tip))
        steps = gitupdate.complete_history(clone, "main", old, lambda: gitupdate.is_ancestor(clone, old, tip))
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


class NoAbsorbingStopTest(unittest.TestCase):
    """Every stop has a way on: it is read again on resume, takes an answer, or says to close the run."""

    #: Stops the code records without a recheck, and how each one goes on.
    ANSWERED = {"loop", "target_unconfirmed", "dispute_unsettled", "update_conflict", "head_unexpected", "merged_unreviewed"}
    ENDS = {"merge_without_push", "simulation_end", "no_adapter", "right_refused", "right_undecided", "dependency",
            "not_converged", "phase_stopped", "inconsistent", "not_supported"}
    #: Recorded without a recheck: named, so that nothing new joins them unseen.
    KNOWN = {"review_blocked"}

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
        for code in BLOCKS:
            with self.subTest(code):
                if code in STOP_CHOICES:
                    self.assertIn(code, self.ANSWERED)
                elif code not in self.ENDS | self.KNOWN and code in calls:
                    self.assertTrue(all(calls[code]), f"{code} is recorded somewhere without a second look")
        for code in ("phase_stopped", "right_refused", "right_undecided", "not_converged", "no_adapter"):
            self.assertRegex(BLOCKS[code].recommendation, r"(?i)clos|archive")


if __name__ == "__main__":
    unittest.main()
