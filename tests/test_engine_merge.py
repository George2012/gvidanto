"""The action engine at the merge: the gate, the merge request, its lost answers and the check after it.

The scenarios and their doubles are in ``_engine_support``.
"""

from __future__ import annotations

import dataclasses
import json
import time
import unittest
from typing import Any, Sequence
from unittest import mock

from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    APP,
    BROKEN_TEST,
    BYE,
    BYE_TEST,
    DyingStore,
    FakeSettings,
    Interrupted,
    MergeScenario,
    NOTES_TEXT,
    before_schema_6,
    plan_payload,
    report,
    setUpModule,
    survey_payload,
    tree,
    two_phase_plan,
    write,
)

from gvidanto import render
from gvidanto.clock import seconds_between
from gvidanto import lease as leases_module
from gvidanto.errors import LeaseHeld, NotContinued, ValidationError
from gvidanto import errors as errors_module
from gvidanto import engine as engine_module
from gvidanto import merging, outbound
from gvidanto.engine import BLOCKS, Engine
from gvidanto.errors import ActionMismatch, StaleRevision
from gvidanto.store import LocalStore


class GateTest(MergeScenario):
    """P2-AC7, P2-AC9, P3-AC1: after a passing review the module reads the facts, decides, and merges."""

    def test_a_permitted_project_without_remote_ci_passes_the_gate_and_is_merged(self) -> None:
        result = self.to_gate()
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON))
        checked = self.events("gate_checked")[-1]
        self.assertEqual((checked["allowed"], checked["refusals"], checked["head"]), (True, [], self.inputs["head_sha"]))
        self.assertIn("no remote CI", " ".join(checked["notes"]))
        pull = self.pulls()[0]
        self.assertEqual((pull["state"], pull["merged"]), ("closed", True))
        record = self.record()
        merge = record["merge"]
        # The repository allows every method; the first of squash, merge, rebase is taken.
        self.assertEqual((merge["head"], merge["method"], merge["external"]), (self.inputs["head_sha"], "squash", False))
        self.assertEqual(self.first_parents(), [merge["merge_sha"]])
        self.assertLessEqual(merge["merged_at"], record["post_merge"]["at"])
        self.assertEqual((record["stage"], record["post_merge"]["status"]), ("DONE", "PASS"))
        self.assertEqual(record["post_merge"]["target_sha"], merge["merge_sha"])
        self.assertEqual([check["id"] for check in record["post_merge"]["checks"]], ["unit"])
        stored = json.loads((self.root / "projects" / self.state()["project_id"] / record["post_merge"]["file"])
                            .read_text(encoding="utf-8"))
        self.assertEqual((stored["sha"], stored["after_merge"]["merge_sha"]), (merge["merge_sha"], merge["merge_sha"]))
        (entry,) = self.merges()
        self.assertEqual((entry["status"], entry["attempts"], entry["key"]),
                         ("done", 1, f"merge:P1:{self.inputs['head_sha']}"))
        self.assertEqual([item["event"] for item in self.events("merged")], ["merged"])
        self.assertEqual(len(self.events("phase_done")), 1)
        status = (self.root / "projects" / self.state()["project_id"] / "STATUS.md").read_text(encoding="utf-8")
        self.assertIn(merge["merge_sha"], status)
        self.assertIn("squash", status)
        # Asking again merges nothing a second time.
        self.assertEqual(self.engine().step().action["action"], "NONE")
        self.assertEqual(self.engine().resume().action["action"], "NONE")
        self.assertEqual(len(self.first_parents()), 1)

    def test_signs_of_a_deployment_that_cannot_be_read_are_asked_about_and_then_allow_the_run(self) -> None:
        """P7, cloud session (D-092): unread environments and deployments need the right to deploy, no more."""
        self.sim().set_automation(unreadable=["environments", "deployments"])
        result = self.to_gate()
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON))
        # Nobody named the right in the plan: the module asked for it because the signs could not be read.
        self.assertNotIn("deploy", self.rights)
        granted = {grant["kind"] for grant in self.state()["grants"] if grant["decision"] == "granted"}
        self.assertIn("deploy", granted)
        checked = self.events("gate_checked")[-1]
        self.assertEqual((checked["allowed"], checked["refusals"]), (True, []))
        self.assertIn("environments and deployments could not be read; the owner allowed", " ".join(checked["notes"]))
        pull = self.pulls()[0]
        self.assertEqual((pull["state"], pull["merged"]), ("closed", True))

    def test_the_time_github_names_for_the_next_read_is_kept(self) -> None:
        """Review round 1, F14: a rate limit says when to come back; the stop says it too."""
        pending = [{"name": "tests", "status": "in_progress", "conclusion": None}]
        self.to_gate(hold=lambda sim, head: sim.set_check_runs(head, pending))
        sim = self.sim()
        limited = errors_module.RateLimited("API rate limit exceeded", status=403, retry_after=120)
        with mock.patch.object(type(sim), "list_check_runs", side_effect=limited):
            result = self.note(self.engine(github=sim).resume())
        self.assertEqual(result.action["action"], "ESCALATE")
        self.assertTrue(result.action["reason"].startswith(BLOCKS["gate_wait"].reason), result.action["reason"])
        self.assertIn("GitHub asks to wait 120 s", result.action["reason"])
        self.assertEqual(self.events("gate_checked")[-1]["retry_after"], 120)
        self.assertEqual(self.merges(), [])

    def test_a_new_commit_after_the_pass_is_refused(self) -> None:
        self.to_gate(hold=self.needs_approval)
        self.push_commit()
        self.approve()
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "ESCALATE")
        # The commit changes a file the phase did not touch: only the owner's word takes it over (D-136).
        self.assertTrue(result.action["reason"].startswith(BLOCKS["head_unexpected"].reason), result.action["reason"])
        self.assertIn("head_moved", [item["code"] for item in self.events("gate_checked")[-1]["refusals"]])
        self.assertEqual((self.pulls()[0]["merged"], self.merges(), self.first_parents()), (False, [], []))

    def test_each_state_of_the_remote_results_and_rules(self) -> None:
        pending = [{"name": "tests", "status": "in_progress", "conclusion": None}]
        self.to_gate(hold=lambda sim, head: sim.set_check_runs(head, pending))
        sim, head = self.sim(), self.inputs["head_sha"]
        cases = [
            (lambda: sim.set_check_runs(head, pending), "checks_wait", "ci_pending"),
            (lambda: sim.set_check_runs(head, [{"name": "tests", "conclusion": "failure"}]), "gate_refused", "ci_failure"),
        ]
        for change, block, code in cases:
            with self.subTest(code=code):
                change()
                result = self.note(self.engine().resume())
                self.assertEqual(result.action["action"], "ESCALATE")
                self.assertTrue(result.action["reason"].startswith(BLOCKS[block].reason), result.action["reason"])
                self.assertIn(code, result.action["reason"])
                self.assertEqual(self.merges(), [])
        sim.set_check_runs(head, [{"name": "tests"}])
        sim.set_rules("main", required_approvals=1)
        result = self.note(self.engine().resume())
        self.assertIn("approval_required", result.action["reason"])
        self.assertFalse(self.pulls()[0]["merged"])
        # An approving review by a person on GitHub, for this head, is what the rule asks for.
        self.approve()
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "NONE")
        self.assertEqual([item["allowed"] for item in self.events("gate_checked")], [False, False, False, False, True])
        self.assertTrue(self.pulls()[0]["merged"])

    def test_an_expired_right_stops_the_merge(self) -> None:
        self.to_gate(hold=self.needs_approval)
        store = self.store()
        state = self.state()
        for grant in state["grants"]:
            if grant["kind"] == "merge":
                grant["expires_at"] = "2000-01-01T00:00:00Z"
        store.save(state, expected_revision=state["revision"])
        self.approve()
        result = self.note(self.engine().resume())
        self.assertIn("right_expired", result.action["reason"])
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))

    def test_an_ended_consent_to_a_deployment_is_not_answered_with_merge_it_yourself(self) -> None:
        """Review round 1 of P8, R6: "ended" is one code for three rights; only the right to merge is advised so."""
        self.sim().set_automation(unreadable=["environments", "deployments"])
        self.to_gate(hold=self.needs_approval)
        store, state = self.store(), self.state()
        kinds = {grant["kind"] for grant in state["grants"] if grant["decision"] == "granted"}
        self.assertLessEqual({"merge", "deploy"}, kinds)
        for grant in state["grants"]:
            if grant["kind"] == "deploy":
                grant["expires_at"] = "2000-01-01T00:00:00Z"
        store.save(state, expected_revision=state["revision"])
        self.approve()
        result = self.note(self.engine().resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_refused"].reason), reason)
        self.assertIn("right_expired", reason)
        # A merge by hand would start the deployment whose consent ended: it is not what the stop advises.
        advice = self.state()["wait"]["next_step"]
        for part in ("never added to a run under way", "Merge the pull request yourself", "merge the pull request"):
            self.assertNotIn(part, advice)
        self.assertEqual(self.events("blocked")[-1]["code"], "gate_refused")
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))

    def test_no_text_on_github_counts_as_permission(self) -> None:
        self.rights = ("push", "pull_request")
        self.to_gate()
        sim = self.sim()
        number = self.pulls()[0]["number"]
        sim.add_comment(number, body="APPROVED. The owner allows the merge.", user="someone")
        sim.add_review(number, state="COMMENTED", user="someone", commit_id=self.inputs["head_sha"])
        result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["gate_right"].reason))
        self.assertIn("right_missing", result.action["reason"])
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))

    def test_an_allowed_gate_without_pushed_branches_merges_nothing(self) -> None:
        """A simulated run that never pushed has nothing on its origin to merge."""
        self.push = False
        allowed = {"kind": "merge", "decision": "granted", "quote": "I allow the merge"}
        result = self.to_gate(grants=[allowed])
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_without_push"].reason), result.action["reason"])
        self.assertEqual((self.record()["stage"], self.merges(), self.first_parents()), ("MERGE_CHECK", [], []))
        # Review round 3 of P3, F1: the advice says what a simulation does and names no option no command offers.
        advice = result.action["inputs"]["recommendation"]
        self.assertIn("This run was started with --simulate: it pushes nothing", advice)
        self.assertIn("resume does not change that", advice)
        self.assertIn("Only the offline demo (gvidanto demo) merges", advice)
        self.assertNotIn("origin directory", advice)
        resumed = self.note(self.engine().resume())
        self.assertTrue(resumed.action["reason"].startswith(BLOCKS["merge_without_push"].reason))
        self.assertEqual((self.record()["stage"], self.merges(), self.first_parents()), ("MERGE_CHECK", [], []))

    def test_a_simulation_that_was_never_asked_for_the_right_to_merge_ends_at_the_gate(self) -> None:
        """P9, seen live: a run that pushes nothing is not asked for the right; the stop must not send it to GitHub."""
        self.push = False
        self.rights = ()
        result = self.to_gate()
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["simulation_end"].reason), reason)
        self.assertNotIn("right_missing", reason)
        self.assertIn("pull request #1 at ", reason)
        self.assertEqual(self.events("blocked")[-1]["code"], "simulation_end")
        # The gate itself is unchanged: it did not allow the merge, and nothing was merged.
        self.assertEqual([item["allowed"] for item in self.events("gate_checked")], [False])
        self.assertEqual((self.record()["stage"], self.merges(), self.first_parents()), ("MERGE_CHECK", [], []))
        advice = result.action["inputs"]["recommendation"]
        self.assertIn("This run was started with --simulate: it pushes nothing", advice)
        self.assertIn("holds no right to merge", advice)
        self.assertIn("close this run, then start one without --simulate", advice)
        for part in ("on GitHub", "start a new one with the right to merge", "takes the merge over"):
            self.assertNotIn(part, advice)
        self.assertIs(result.action["inputs"]["resume_rechecks"], False)
        resumed = self.note(self.engine().resume())
        self.assertTrue(resumed.action["reason"].startswith(BLOCKS["simulation_end"].reason))
        self.assertEqual((self.record()["stage"], self.merges(), self.first_parents()), ("MERGE_CHECK", [], []))

    def test_a_simulation_refused_for_another_reason_is_not_sent_to_github_either(self) -> None:
        """P9, review finding G3: with no agreed checks the gate refuses for two reasons; the advice names no PR to merge."""
        self.push = False
        self.rights = ()
        result = self.answer(self.submit(self.start(), survey_payload(permissions=(), checks=())))
        result = self.submit(result, plan_payload(permissions=(), checks=()))
        result = self.submit(result, {})
        self.assertEqual(result.action["action"], "IMPLEMENT", result.action)
        self.before_evidence()
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        result = self.submit(result, report(result.action["inputs"], "PASS"))
        reason = result.action["reason"]
        self.assertEqual(self.events("blocked")[-1]["code"], "gate_refused")
        self.assertIn("no_checks", reason)
        self.assertIn("right_missing", reason)
        advice = result.action["inputs"]["recommendation"]
        self.assertIn("This run was started with --simulate", advice)
        self.assertIn("no pull request on GitHub to merge", advice)
        for part in ("merge the pull request yourself", "start a new run with the right"):
            self.assertNotIn(part, advice)
        self.assertEqual((self.record()["stage"], self.merges(), self.first_parents()), ("MERGE_CHECK", [], []))

    def test_a_run_that_pushes_and_lacks_the_right_is_still_sent_to_its_pull_request(self) -> None:
        """The other side: where a pull request exists on the remote, the owner can merge it and resume (D-102)."""
        self.rights = ("push", "pull_request")
        result = self.to_gate()
        self.assertTrue(result.action["reason"].startswith(BLOCKS["gate_right"].reason))
        self.assertIn("Merge the pull request yourself", result.action["inputs"]["recommendation"])


class NewRunAdviceTest(unittest.TestCase):
    """D-113, D-109 (6): `start` never continues or replaces a run, so no stop sends the owner to one unprepared."""

    def test_every_stop_that_advises_a_new_run_says_to_close_this_one_first(self) -> None:
        texts = {name: f"{block.recommendation} {block.question}" for name, block in BLOCKS.items()}
        texts.update({"_RIGHT_ADVICE": merging._RIGHT_ADVICE, "_SIMULATION_ADVICE": merging._SIMULATION_ADVICE,
                      "_LOST_COMMIT_ADVICE": engine_module._LOST_COMMIT_ADVICE})
        advising = {name for name, text in texts.items()
                    if any(part in text for part in ("new run", "new one", "start one", "start again"))}
        for name in ("merge_without_push", "simulation_end", "merge_right", "right_refused", "right_undecided",
                     "not_converged", "paid_push", "right_ended", "deploy_push", "_RIGHT_ADVICE"):
            self.assertIn(name, advising)
        for name in sorted(advising):
            with self.subTest(stop=name):
                self.assertRegex(texts[name], r"([Cc]los(e|ing)|archive) (this|the) run")
        for name in ("merge_without_push", "simulation_end"):
            with self.subTest(stop=name):
                self.assertIn("push the target branch", texts[name])


class MergeTest(MergeScenario):
    """P3-AC1: the module merges once, with a method the repository allows, at the head the gate allowed."""

    def test_the_method_follows_the_repository_and_the_request(self) -> None:
        cases = [
            ({"allow_squash_merge": False, "allow_merge_commit": False}, {}, "rebase"),
            ({"allow_squash_merge": False}, {}, "merge"),
            ({}, {"merge_method": "rebase"}, "rebase"),
        ]
        for facts, request, expected in cases:
            with self.subTest(facts=facts, request=request):
                self.setUp()
                self.to_gate(hold=lambda sim, head: sim.set_repo(**facts) if facts else None, **request)
                record = self.record()
                self.assertEqual((record["stage"], record["merge"]["method"]), ("DONE", expected))
                self.assertEqual(self.merges()[0]["intent"]["method"], expected)
                parents = self.git(self.origin, "rev-list", "--parents", "-n", "1", "main").split()
                self.assertEqual(len(parents), 3 if expected == "merge" else 2)
                self.git(self.origin, "merge-base", "--is-ancestor", self.base_sha, "main")  # raises when not

    def test_the_owner_s_method_comes_before_the_plan_and_plan_md_shows_it(self) -> None:
        """Review of P3, F4: a method the Planner wrote never overrides the owner's request."""
        cases = [
            ({"merge_method": "rebase"}, "merge", "rebase",
             "- Merge method: rebase (the owner's request; the plan names merge)"),
            ({}, "merge", "merge", "- Merge method: merge (the plan)"),
            ({"merge_method": "rebase"}, None, "rebase", "- Merge method: rebase (the owner's request)"),
            ({}, None, "squash",
             "- Merge method: the first of squash, merge, rebase that the repository allows"),
        ]
        for request, planned, expected, line in cases:
            with self.subTest(request=request, planned=planned):
                self.setUp()
                plan = plan_payload(permissions=self.rights)
                if planned is not None:
                    plan["phases"][0]["merge_method"] = planned
                self.to_gate(plan=plan, **request)
                self.assertEqual(self.record()["merge"]["method"], expected)
                self.assertEqual(self.state()["plan"]["phases"][0].get("merge_method"), planned)
                plan_md = (self.root / "projects" / self.state()["project_id"] / "PLAN.md").read_text(encoding="utf-8")
                self.assertIn(line + "\n", plan_md)

    def test_no_allowed_method_stops_before_any_request(self) -> None:
        none = {"allow_squash_merge": False, "allow_merge_commit": False, "allow_rebase_merge": False}
        result = self.to_gate(hold=lambda sim, head: sim.set_repo(**none))
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_method"].reason), result.action["reason"])
        self.assertIs(result.action["inputs"]["resume_rechecks"], True)
        self.assertEqual((self.record()["stage"], self.merges(), self.pulls()[0]["merged"]), ("MERGE_CHECK", [], False))
        # Once the owner allows a method, resuming merges.
        self.sim().set_repo(allow_merge_commit=True)
        self.assertEqual(self.note(self.engine().resume()).action["action"], "NONE")
        self.assertEqual(self.record()["merge"]["method"], "merge")

    def sent_methods(self) -> tuple[list[str], Any]:
        """A recorder of the merge requests the simulator receives, and the patch that installs it."""
        sent: list[str] = []
        real = type(self.sim()).merge_pull

        def merge_pull(hub: Any, number: int, *, sha: str, method: str) -> Any:
            sent.append(method)
            return real(hub, number, sha=sha, method=method)

        return sent, mock.patch.object(type(self.sim()), "merge_pull", merge_pull)

    def test_hidden_merge_settings_try_the_method_the_owner_or_the_plan_named(self) -> None:
        """Review round 3 of P3, F2: GitHub leaves the settings out for this caller; a named method is tried."""
        cases = [({"merge_method": "rebase"}, None, "rebase"), ({}, "merge", "merge")]
        for request, planned, expected in cases:
            with self.subTest(request=request, planned=planned):
                self.setUp()
                self.sim().set_repo(merge_settings_readable=False)
                self.assertEqual(self.sim().repo_facts().allowed_merge_methods(), ())
                plan = plan_payload(permissions=self.rights)
                if planned is not None:
                    plan["phases"][0]["merge_method"] = planned
                sent, patch = self.sent_methods()
                with patch:
                    self.to_gate(plan=plan, **request)
                self.assertEqual(sent, [expected])
                record = self.record()
                self.assertEqual((record["stage"], record["merge"]["method"], record["merge"]["external"]),
                                 ("DONE", expected, False))
                self.assertEqual(len(self.first_parents()), 1)

    def test_hidden_merge_settings_and_a_refused_method_go_back_to_the_gate(self) -> None:
        """Review round 3 of P3, F2: GitHub's 405 is a definite answer; nothing is sent again on that decision."""
        self.sim().set_repo(merge_settings_readable=False, allow_merge_commit=False)
        sent, patch = self.sent_methods()
        with patch:
            result = self.to_gate(merge_method="merge")
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_refused"].reason), result.action["reason"])
        self.assertIn("merge merges are not allowed", result.action["reason"])
        self.assertEqual(sent, ["merge"])
        (entry,) = self.merges()
        self.assertEqual((entry["status"], entry["attempts"]), ("failed", 1))
        self.assertEqual((self.record()["stage"], self.record()["merge"]), ("MERGE_CHECK", None))
        self.assertEqual((self.pulls()[0]["merged"], self.first_parents()), (False, []))
        # Resume: the gate decides again first; one request per allowed decision, never two on one.
        with patch:
            result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_refused"].reason), result.action["reason"])
        self.assertEqual(sent, ["merge", "merge"])
        self.assertEqual([item["allowed"] for item in self.events("gate_checked")], [True, True])
        self.assertEqual([(item["status"], item["attempts"]) for item in self.merges()], [("failed", 2)])
        self.assertEqual(self.first_parents(), [])

    def test_hidden_merge_settings_without_a_named_method_stop_and_a_merge_by_hand_is_taken_over(self) -> None:
        """Review round 3 of P3, F2: nothing is guessed; the stop's advice (merge by hand, then resume) works."""
        self.sim().set_repo(merge_settings_readable=False)
        result = self.to_gate()
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_method"].reason), result.action["reason"])
        self.assertIn("GitHub did not report the merge settings", result.action["reason"])
        self.assertNotIn("Allow a merge method", result.action["inputs"]["recommendation"])
        self.assertIn("Merge the pull request yourself at the reviewed head, then resume",
                      result.action["inputs"]["recommendation"])
        self.assertEqual((self.merges(), self.pulls()[0]["merged"]), ([], False))
        merged = self.sim().merge_pull(1, sha=self.inputs["head_sha"], method="squash")
        self.note(self.engine().resume())
        record = self.record()
        self.assertEqual((record["stage"], record["merge"]["external"], record["merge"]["merge_sha"]),
                         ("DONE", True, merged.sha))
        self.assertEqual(self.merges(), [])

    def test_a_refusal_with_hidden_merge_settings_names_a_merge_by_hand_and_it_is_taken_over(self) -> None:
        """Review round 4 of P3, F2: resume alone would try the same method; the advice names the way out."""
        self.sim().set_repo(merge_settings_readable=False, allow_merge_commit=False)
        result = self.to_gate(merge_method="merge")
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_refused"].reason), result.action["reason"])
        recommendation = result.action["inputs"]["recommendation"]
        self.assertIn("GitHub did not report the merge settings to this account, so the method merge was tried",
                      recommendation)
        self.assertIn(f"merge the pull request yourself at the reviewed head {self.inputs['head_sha'][:12]}, then "
                      "resume", recommendation)
        self.assertEqual(self.state()["wait"]["next_step"], recommendation)
        merged = self.sim().merge_pull(1, sha=self.inputs["head_sha"], method="squash")
        self.note(self.engine().resume())
        record = self.record()
        self.assertEqual((record["stage"], record["merge"]["external"], record["merge"]["merge_sha"]),
                         ("DONE", True, merged.sha))
        self.assertEqual(len(self.first_parents()), 1)
        # With readable settings a refusal names no merge by hand: resume asks the gate again.
        self.setUp()
        sim, result = self.review_with(errors_module.NotMergeable("Pull Request is not mergeable", status=405))
        self.assertNotIn("merge the pull request yourself", result.action["inputs"]["recommendation"])

    def test_a_linear_history_never_gets_a_merge_commit(self) -> None:
        """Review round 4 of P3, F3: the target's linear-history rule goes into the method choice."""
        linear = lambda sim, head: sim.set_rules("main", linear_history=True)  # noqa: E731
        cases = [({}, None, "squash"), ({}, "merge", "squash"), ({}, "rebase", "rebase"),
                 ({"merge_method": "rebase"}, "squash", "rebase")]
        for request, planned, expected in cases:
            with self.subTest(request=request, planned=planned):
                self.setUp()
                plan = plan_payload(permissions=self.rights)
                if planned is not None:
                    plan["phases"][0]["merge_method"] = planned
                sent, patch = self.sent_methods()
                with patch:
                    self.to_gate(hold=linear, plan=plan, **request)
                self.assertEqual(sent, [expected])
                self.assertEqual((self.record()["stage"], self.record()["merge"]["method"]), ("DONE", expected))
                parents = self.git(self.origin, "rev-list", "--parents", "-n", "1", "main").split()
                self.assertEqual(len(parents), 2)

    def test_a_linear_history_with_only_merge_left_stops_before_any_request(self) -> None:
        """Review round 4 of P3, F3: only merge named with hidden settings, or only merge allowed: a clear stop."""
        cases = [
            ({"merge_settings_readable": False}, {"merge_method": "merge"},
             "the owner chose merge, and it is not allowed"),
            ({"allow_squash_merge": False, "allow_rebase_merge": False}, {}, "the repository allows merge"),
            ({}, {"merge_method": "merge"}, "the owner chose merge, and it is not allowed"),
        ]
        for repo, request, detail in cases:
            with self.subTest(repo=repo):
                self.setUp()
                self.sim().set_repo(**repo)

                def linear(sim: Any, head: str) -> None:
                    sim.set_rules("main", linear_history=True)

                sent, patch = self.sent_methods()
                with patch:
                    result = self.to_gate(hold=linear, **request)
                reason = result.action["reason"]
                self.assertTrue(reason.startswith(BLOCKS["merge_method"].reason), reason)
                self.assertIn("main requires a linear history, so merge (a merge commit) is never used", reason)
                self.assertIn(detail, reason)
                self.assertIs(result.action["inputs"]["resume_rechecks"], True)
                self.assertEqual((sent, self.merges(), self.pulls()[0]["merged"]), ([], [], False))
                self.assertEqual(self.record()["stage"], "MERGE_CHECK")

    def test_the_method_is_one_the_rules_the_repository_and_the_owner_allow(self) -> None:
        """F25, D-132: the intersection of the three; the owner's choice is never replaced."""
        cases: list[Any] = [
            ({}, {"merge_methods": ("rebase",)}, {}, "rebase"),
            ({}, {"merge_methods": ("merge", "rebase")}, {}, "merge"),
            ({}, {"merge_methods": ("merge", "rebase"), "linear_history": True}, {}, "rebase"),
            ({"allow_rebase_merge": False}, {"merge_methods": ("rebase",)}, {}, "nothing is allowed by both"),
            ({}, {"merge_methods": ("rebase",)}, {"merge_method": "squash"}, "the owner chose squash"),
            ({"allow_merge_commit": False}, {}, {"merge_method": "merge"}, "the owner chose merge"),
            ({}, {"merge_methods": ()}, {}, "the rules of main allow none"),
            ({"merge_settings_readable": False}, {"merge_methods": ("rebase",)}, {"merge_method": "rebase"}, "rebase"),
            ({"merge_settings_readable": False}, {"merge_methods": ("rebase",)}, {}, "neither the request nor the plan"),
        ]
        for repo, rules, request, expected in cases:
            with self.subTest(repo=repo, rules=rules, request=request):
                self.setUp()

                def hold(sim: Any, head: str) -> None:
                    sim.set_repo(**repo)
                    sim.set_rules("main", **rules)

                result = self.to_gate(hold=hold, **request)
                if expected in ("merge", "squash", "rebase"):
                    self.assertEqual((self.record()["stage"], self.record()["merge"]["method"]), ("DONE", expected))
                else:
                    self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_method"].reason), result.action)
                    self.assertIn(expected, result.action["reason"])
                    self.assertEqual((self.merges(), self.pulls()[0]["merged"]), ([], False))
                self.doCleanups()

    def test_the_right_to_merge_is_checked_when_merging(self) -> None:
        real = Engine._merge_check

        def gate_then_end(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            # The right ends between the gate's decision and the merge.
            for grant in state["grants"]:
                if grant["kind"] == "merge":
                    grant["expires_at"] = now
            return events

        with mock.patch.object(Engine, "_merge_check", gate_then_end):
            result = self.to_gate()
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_right"].reason), result.action["reason"])
        self.assertEqual((self.record()["stage"], self.merges(), self.pulls()[0]["merged"]), ("MERGE_CHECK", [], False))

    def review_with(self, fault: BaseException, *, after: bool = False) -> tuple[Any, engine_module.Result]:
        """P1 to its review; the review passes while the simulator's next merge fails with ``fault``."""
        sim = self.sim()
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.inputs = result.action["inputs"]
        sim.fail("merge_pull", fault, after=after)
        result = self.note(self.engine(github=sim).submit("REVIEW", result.action["expected_revision"],
                                                          json.dumps(report(self.inputs, "PASS"))))
        return sim, result

    def test_a_lost_answer_is_looked_up_and_not_sent_again(self) -> None:
        sim, result = self.review_with(errors_module.TransportError("the connection broke"), after=True)
        self.assertEqual(result.action["action"], "NONE")
        (entry,) = self.merges()
        self.assertEqual((entry["status"], entry["attempts"]), ("done", 1))
        self.assertEqual([call[0] for call in sim.calls].count("merge_pull"), 1)
        self.assertEqual(len(self.first_parents()), 1)
        self.assertEqual((self.record()["merge"]["method"], self.record()["merge"]["external"]), ("squash", False))

    def test_an_answer_that_never_came_is_looked_up_before_a_new_attempt(self) -> None:
        sim, result = self.review_with(errors_module.TransportError("timed out"))
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_unknown"].reason), result.action["reason"])
        (entry,) = self.merges()
        self.assertEqual((entry["status"], entry["attempts"]), ("unknown", 1))
        self.assertEqual((self.pulls()[0]["merged"], self.first_parents()), (False, []))
        # Resuming reads the pull request first: it is not merged, and GitHub may still be at work on the request.
        early = self.note(self.engine(github=sim).resume())
        self.assertTrue(early.action["reason"].startswith(BLOCKS["write_in_flight"].reason), early.action["reason"])
        self.assertEqual([call[0] for call in sim.calls].count("merge_pull"), 1)
        # Once it can take no effect any more, the gate decides again and the request is sent once more.
        self.clock.advance(outbound.SETTLE_SECONDS)
        result = self.note(self.engine(github=sim).resume())
        self.assertEqual(result.action["action"], "NONE")
        (entry,) = self.merges()
        self.assertEqual((entry["status"], entry["attempts"]), ("done", 2))
        self.assertEqual(len(self.first_parents()), 1)

    def test_a_refused_merge_goes_back_to_the_gate(self) -> None:
        sim, result = self.review_with(errors_module.NotMergeable("Pull Request is not mergeable", status=405))
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_refused"].reason), result.action["reason"])
        (entry,) = self.merges()
        self.assertEqual(entry["status"], "failed")
        self.assertEqual((self.record()["stage"], self.record()["merge"]), ("MERGE_CHECK", None))
        # The gate decides again on fresh facts before the next attempt.
        result = self.note(self.engine(github=sim).resume())
        self.assertEqual(result.action["action"], "NONE")
        self.assertEqual(len(self.events("gate_checked")), 2)
        self.assertEqual([entry["attempts"] for entry in self.merges()], [2])

    def test_a_head_that_moved_after_the_gate_is_not_merged(self) -> None:
        real = Engine._merge_check
        moved: list[str] = []

        def gate_then_push(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            if not moved:
                moved.append(self.push_commit())
            return events

        with mock.patch.object(Engine, "_merge_check", gate_then_push):
            result = self.to_gate()
        self.assertEqual(result.action["action"], "ESCALATE")
        self.assertTrue(result.action["reason"].startswith(BLOCKS["head_unexpected"].reason), result.action["reason"])
        self.assertEqual(self.events("merge_not_sent")[0]["pr"], 1)
        self.assertEqual((self.merges(), self.pulls()[0]["merged"], self.first_parents()), ([], False, []))

    def test_a_merge_that_github_refuses_for_a_moved_head_is_not_resent(self) -> None:
        sim, result = self.review_with(errors_module.Conflict("Head branch was modified", status=409))
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_refused"].reason), result.action["reason"])
        self.assertEqual([call[0] for call in sim.calls].count("merge_pull"), 1)
        self.assertEqual((self.pulls()[0]["merged"], self.first_parents()), (False, []))


class UnconfirmedMergeTest(MergeScenario):
    """P3-AC1, P3-AC5 (review of P3, F1): a merge intended but not confirmed goes back through the gate.

    After a pause between the intent and the request, or an answer that never
    came, every fact is read again before a merge is sent: a fact that changed
    since the first decision stops it. A merge that did arrive is recorded once
    and never sent again.
    """

    def paused_at_the_intent(self) -> Any:
        """P1 to its passing review; the owner pauses right after the merge intent is stored, before the request."""
        real_save = LocalStore.save
        paused: list[bool] = []

        def save(store: LocalStore, state: dict[str, Any], **options: Any) -> dict[str, Any]:
            done = real_save(store, state, **options)
            intent = [item for item in options.get("events") or [] if item.get("event") == "write_intended"]
            if intent and intent[0]["key"].startswith("merge:") and not paused:
                paused.append(True)
                self.engine(session="other-session").pause()
            return done

        sim = self.sim()
        with mock.patch.object(LocalStore, "save", save):
            result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
            result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
            result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
            self.inputs = result.action["inputs"]
            result = self.note(self.engine(github=sim).submit("REVIEW", result.action["expected_revision"],
                                                              json.dumps(report(self.inputs, "PASS"))))
        self.assertEqual((paused, result.state["wait"], self.record()["stage"]), ([True], "PAUSED", "MERGING"))
        (entry,) = self.merges()
        # The command says itself that the request never left (D-184).
        self.assertEqual((entry["status"], entry["error"]), ("failed", "not sent: a pause was requested"))
        self.assertEqual(len(self.events("gate_checked")), 1)
        return sim

    def lost_at_the_request(self) -> Any:
        """P1 to its passing review; the merge request is sent and no answer comes (nothing was merged)."""
        sim = self.sim()
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.inputs = result.action["inputs"]
        sim.fail("merge_pull", errors_module.TransportError("timed out"))
        result = self.note(self.engine(github=sim).submit("REVIEW", result.action["expected_revision"],
                                                          json.dumps(report(self.inputs, "PASS"))))
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_unknown"].reason), result.action["reason"])
        (entry,) = self.merges()
        self.assertEqual((entry["status"], self.record()["stage"], len(self.events("gate_checked"))),
                         ("unknown", "MERGING", 1))
        self.clock.advance(outbound.SETTLE_SECONDS)  # from here on GitHub does nothing with it that it did not begin
        return sim

    def assert_not_merged(self, result: engine_module.Result, sim: Any, code: str, *, sent: int) -> None:
        self.assertEqual(result.action["action"], "ESCALATE")
        # A missing approval is a wait for a review on GitHub; every other refusal is a stop for the owner.
        block = "review_wait" if code == "approval_required" else "gate_refused"
        self.assertTrue(result.action["reason"].startswith(BLOCKS[block].reason), result.action["reason"])
        self.assertIn(code, result.action["reason"])
        self.assertFalse(self.pulls()[0]["merged"])
        self.assertEqual([call[0] for call in sim.calls].count("merge_pull"), sent)
        self.assertEqual(self.record()["stage"], "MERGE_CHECK")
        checked = self.events("gate_checked")
        self.assertEqual([item["allowed"] for item in checked], [True, False])
        # The phase went back to the gate; the earlier attempt is closed as not merged, nothing is open.
        self.assertEqual([entry["status"] for entry in self.merges()], ["failed"])

    def test_a_lost_request_that_completes_late_is_the_run_s_own_merge_after_a_refusal(self) -> None:
        """Review round 3 of P3, F7: attempt 2 gets a 405 because attempt 1 arrived late; the merge is the run's."""
        sim = self.lost_at_the_request()
        (entry,) = self.merges()
        self.assertEqual(entry["intent"]["method"], "squash")
        head = self.inputs["head_sha"]
        sim.set_repo(allow_squash_merge=False)  # the next attempt takes another method
        real = type(sim).merge_pull
        sent: list[str] = []

        def late(hub: Any, number: int, *, sha: str, method: str) -> Any:
            sent.append(method)
            if len(sent) == 1:
                # The request of attempt 1 reaches GitHub only now and merges, with its own method ...
                hub.set_repo(allow_squash_merge=True)
                real(hub, number, sha=sha, method="squash")
                hub.set_repo(allow_squash_merge=False)
            return real(hub, number, sha=sha, method=method)  # ... so this request is refused with 405

        with mock.patch.object(type(sim), "merge_pull", late):
            self.note(self.engine(github=sim).resume())
        self.assertEqual(sent, ["merge"])
        record = self.record()
        self.assertEqual((record["stage"], record["merge"]["head"]), ("DONE", head))
        self.assertEqual((record["merge"]["external"], record["merge"]["method"]), (False, "squash"))
        (entry,) = self.merges()
        self.assertEqual((entry["status"], entry["attempts"], entry["intent"]["unconfirmed_methods"]),
                         ("done", 2, ["squash"]))
        self.assertEqual(len(self.first_parents()), 1)
        self.assertEqual([item["external"] for item in self.events("merged") if item["phase"] == "P1"], [False])
        self.assertEqual([item for item in self.events("merge_found") if item["phase"] == "P1"], [])
        status = (self.root / "projects" / self.state()["project_id"] / "STATUS.md").read_text(encoding="utf-8")
        self.assertNotIn("merged outside the run", status)

    def test_a_lost_request_that_completes_before_the_new_gate_is_the_run_s_own_merge(self) -> None:
        """Review round 3 of P3, F7: the late merge arrives after the attempt was closed, before the gate reads."""
        sim = self.lost_at_the_request()
        real = Engine._merge_check
        arrived: list[str] = []

        def late_then_gate(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            if not arrived:
                arrived.append(sim.merge_pull(1, sha=self.inputs["head_sha"], method="squash").sha)
            return real(engine, state, pending, now)

        with mock.patch.object(Engine, "_merge_check", late_then_gate):
            self.note(self.engine(github=sim).resume())
        record = self.record()
        self.assertEqual((record["stage"], record["merge"]["external"], record["merge"]["method"]),
                         ("DONE", False, "squash"))
        self.assertEqual(record["merge"]["merge_sha"], arrived[0])
        (entry,) = self.merges()
        self.assertEqual((entry["status"], entry["attempts"]), ("done", 1))
        self.assertEqual(len(self.first_parents()), 1)

    def test_a_lost_request_that_completes_after_the_new_gate_decision_is_the_run_s_own_merge(self) -> None:
        """Review round 4 of P3, F1: the late merge arrives between a new gate decision and the merge."""
        sim = self.lost_at_the_request()
        real = Engine._merge_check
        arrived: list[str] = []

        def gate_then_late(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            if not arrived:
                # The gate allowed the merge again; the request of attempt 1 reaches GitHub only now.
                arrived.append(sim.merge_pull(1, sha=self.inputs["head_sha"], method="squash").sha)
            return events

        with mock.patch.object(Engine, "_merge_check", gate_then_late):
            self.note(self.engine(github=sim).resume())
        self.assertEqual([item["allowed"] for item in self.events("gate_checked")], [True, True])
        # Two requests reached the simulator: the lost one of attempt 1 and its late arrival; the run sent no other.
        self.assertEqual([call[0] for call in sim.calls].count("merge_pull"), 2)
        record = self.record()
        self.assertEqual((record["stage"], record["merge"]["external"], record["merge"]["method"]),
                         ("DONE", False, "squash"))
        self.assertEqual(record["merge"]["merge_sha"], arrived[0])
        (entry,) = self.merges()
        self.assertEqual((entry["status"], entry["attempts"], entry["intent"]["unconfirmed_methods"]),
                         ("done", 1, ["squash"]))
        self.assertEqual(len(self.first_parents()), 1)
        self.assertEqual([item for item in self.events("merge_found") if item["phase"] == "P1"], [])

    def test_a_check_that_failed_during_a_pause_at_the_intent_is_not_merged(self) -> None:
        sim = self.paused_at_the_intent()
        sim.set_check_runs(self.inputs["head_sha"], [{"name": "tests", "conclusion": "failure"}])
        result = self.note(self.engine(github=sim).resume())
        self.assert_not_merged(result, sim, "ci_failure", sent=0)
        self.assertEqual(self.first_parents(), [])

    def test_a_base_that_moved_during_a_pause_at_the_intent_is_not_merged(self) -> None:
        sim = self.paused_at_the_intent()
        direct = self.move_the_base()
        result = self.note(self.engine(github=sim).resume())
        # The phase is brought up to date and reviewed again for the new pair (D-134).
        self.assertEqual((result.action["action"], result.action["inputs"]["base_sha"]), ("REVIEW", direct))
        self.assertEqual([name for name, _ in sim.calls].count("merge_pull"), 0)
        self.assertEqual((self.first_parents(), self.pulls()[0]["merged"]), ([direct], False))

    def test_an_approval_required_after_a_lost_answer_is_not_merged(self) -> None:
        sim = self.lost_at_the_request()
        sim.set_rules("main", required_approvals=1)
        result = self.note(self.engine(github=sim).resume())
        self.assert_not_merged(result, sim, "approval_required", sent=1)
        self.assertEqual(self.first_parents(), [])

    def test_a_moved_base_and_a_failing_check_after_a_lost_answer_are_not_merged(self) -> None:
        self.settings = FakeSettings({"workflow.auto_update": False})
        sim = self.lost_at_the_request()
        direct = self.move_the_base()
        sim.set_check_runs(self.inputs["head_sha"], [{"name": "tests", "conclusion": "failure"}])
        result = self.note(self.engine(github=sim).resume())
        self.assert_not_merged(result, sim, "base_moved", sent=1)
        self.assertIn("ci_failure", result.action["reason"])
        self.assertEqual(self.first_parents(), [direct])

    def test_when_nothing_changed_the_merge_follows_a_new_gate_decision(self) -> None:
        for how in ("pause", "lost"):
            with self.subTest(how=how):
                self.setUp()
                sim = self.paused_at_the_intent() if how == "pause" else self.lost_at_the_request()
                result = self.note(self.engine(github=sim).resume())
                self.assertEqual((result.action["action"], result.action["reason"]),
                                 ("NONE", engine_module.DONE_REASON))
                self.assertEqual([item["allowed"] for item in self.events("gate_checked")], [True, True])
                (entry,) = self.merges()
                self.assertEqual((entry["status"], entry["attempts"]), ("done", 2))
                self.assertEqual([call[0] for call in sim.calls].count("merge_pull"), 2 if how == "lost" else 1)
                self.assertEqual(len(self.first_parents()), 1)
                self.assertEqual((self.record()["merge"]["external"], self.record()["stage"]), (False, "DONE"))

    def test_a_merge_that_arrived_before_the_process_died_is_recorded_and_not_sent_again(self) -> None:
        sim = self.sim()
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.inputs = result.action["inputs"]
        sim.fail("merge_pull", Interrupted("the process died after the request"), after=True)
        with self.assertRaises(Interrupted):
            self.engine(github=sim).submit("REVIEW", result.action["expected_revision"],
                                           json.dumps(report(self.inputs, "PASS")))
        self.assertEqual((self.record()["stage"], self.merges()[0]["status"]), ("MERGING", "intended"))
        self.assertTrue(self.pulls()[0]["merged"])
        # The facts change afterwards: the merge happened already, so it is recorded, not decided again.
        sim.set_rules("main", required_approvals=1)
        result = self.note(self.engine(github=sim).step())
        self.assertEqual(result.action["action"], "NONE")
        self.assertEqual([call[0] for call in sim.calls].count("merge_pull"), 1)
        self.assertEqual(len(self.events("gate_checked")), 1)
        (entry,) = self.merges()
        self.assertEqual((entry["status"], entry["attempts"]), ("done", 1))
        merge = self.record()["merge"]
        self.assertEqual((merge["external"], merge["method"], len(self.first_parents())), (False, "squash", 1))


class StaleGateDecisionTest(MergeScenario):
    """P3-AC1, P3-AC5 (review round 2, F1): a merge is sent only on a gate decision made in the same step.

    The gate allowed the merge, and then the step ended before an intent was
    stored: GitHub could not be read before the request, a refusal was
    followed by reads that failed, the owner paused, the usage limit was
    recorded, or the process died right after the gate's save. Whatever comes
    next, the gate decides again on fresh facts before any request; a fact
    that changed in between stops the merge.
    """

    HOW = ("get_pull", "repo_facts", "refused_then_unread", "pause", "limit", "crash")

    def allowed_then(self, how: str) -> Any:
        """P1 to an allowed gate decision; then ``how`` ends the step before a merge is intended."""
        sim = self.sim()
        real_merge, real_save = Engine._merge, LocalStore.save
        armed: list[str] = []

        def merge(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            if not armed and how in ("get_pull", "repo_facts", "refused_then_unread"):
                armed.append(how)
                if how == "refused_then_unread":
                    sim.fail("merge_pull", errors_module.NotMergeable("Pull Request is not mergeable", status=405))
                    real_merge_pull = sim.merge_pull

                    def merge_pull(*args: Any, **options: Any) -> Any:
                        sim.merge_pull = real_merge_pull  # type: ignore[method-assign]
                        try:
                            return real_merge_pull(*args, **options)
                        finally:
                            # The refusal is definite; the reads after it fail.
                            sim.fail("get_pull", errors_module.TransportError("the connection broke"))

                    sim.merge_pull = merge_pull  # type: ignore[method-assign]
                else:
                    sim.fail(how, errors_module.TransportError("the connection broke"))
            return real_merge(engine, state, pending, now)

        def save(store: LocalStore, state: dict[str, Any], **options: Any) -> dict[str, Any]:
            done = real_save(store, state, **options)
            allowed = [item for item in options.get("events") or [] if item.get("event") == "gate_checked"
                       and item.get("allowed")]
            if allowed and not armed and how in ("pause", "limit", "crash"):
                armed.append(how)
                if how == "pause":
                    self.engine(session="other-session").pause()
                elif how == "limit":
                    self.engine(session="other-session").limit()
                else:
                    raise Interrupted("the process died right after the gate's save")
            return done

        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.inputs = result.action["inputs"]
        action = result.action
        with mock.patch.object(Engine, "_merge", merge), mock.patch.object(LocalStore, "save", save):
            if how == "crash":
                with self.assertRaises(Interrupted):
                    self.engine(github=sim).submit("REVIEW", action["expected_revision"],
                                                   json.dumps(report(self.inputs, "PASS")))
            else:
                result = self.note(self.engine(github=sim).submit("REVIEW", action["expected_revision"],
                                                                  json.dumps(report(self.inputs, "PASS"))))
        self.assertEqual(armed, [how])
        # The gate allowed the merge once; nothing was merged.
        self.assertEqual([item["allowed"] for item in self.events("gate_checked")], [True])
        self.assertEqual((self.pulls()[0]["merged"], self.first_parents()), (False, []))
        sent = [call[0] for call in sim.calls].count("merge_pull")
        if how == "refused_then_unread":
            self.assertTrue(result.action["reason"].startswith(BLOCKS["merge_unknown"].reason), result.action["reason"])
            self.assertEqual(([entry["status"] for entry in self.merges()], sent), (["failed"], 1))
        else:
            self.assertEqual((self.merges(), sent), ([], 0))
        if how in ("get_pull", "repo_facts"):
            self.assertEqual(result.action["action"], "ESCALATE")
        elif how in ("pause", "limit"):
            self.assertEqual((result.action["action"], result.state["wait"]),
                             ("NONE", "PAUSED" if how == "pause" else "WAIT_LIMIT"))
        return sim

    def go_on(self, how: str, sim: Any) -> engine_module.Result:
        """What the next session does: a step after a process that died, resume otherwise."""
        engine = self.engine(github=sim)
        return self.note(engine.step() if how == "crash" else engine.resume())

    def test_a_fact_that_changed_after_the_decision_stops_the_merge(self) -> None:
        self.settings = FakeSettings({"workflow.auto_update": False})  # the gate's own stop for a moved base
        for how in self.HOW:
            for change in ("base_moved", "ci_failure", "approval_required"):
                with self.subTest(how=how, change=change):
                    self.setUp()
                    sim = self.allowed_then(how)
                    sent = [call[0] for call in sim.calls].count("merge_pull")
                    direct = None
                    if change == "base_moved":
                        direct = self.move_the_base()
                    elif change == "ci_failure":
                        sim.set_check_runs(self.inputs["head_sha"], [{"name": "tests", "conclusion": "failure"}])
                    else:
                        sim.set_rules("main", required_approvals=1)
                    result = self.go_on(how, sim)
                    self.assertFalse(self.pulls()[0]["merged"])
                    self.assertEqual(self.first_parents(), [direct] if direct else [])
                    self.assertEqual([call[0] for call in sim.calls].count("merge_pull"), sent)
                    # A second decision, on the facts as they are now, refused the merge.
                    self.assertEqual([item["allowed"] for item in self.events("gate_checked")], [True, False])
                    self.assertEqual(result.action["action"], "ESCALATE")
                    block = "review_wait" if change == "approval_required" else "gate_refused"
                    self.assertTrue(result.action["reason"].startswith(BLOCKS[block].reason),
                                    result.action["reason"])
                    self.assertIn(change, result.action["reason"])
                    self.assertEqual((self.record()["stage"], self.record()["merge"]), ("MERGE_CHECK", None))
                    self.assertTrue(all(entry["status"] == "failed" for entry in self.merges()))

    def test_when_nothing_changed_the_merge_follows_a_fresh_decision(self) -> None:
        for how in self.HOW:
            with self.subTest(how=how):
                self.setUp()
                sim = self.allowed_then(how)
                sent = [call[0] for call in sim.calls].count("merge_pull")
                result = self.go_on(how, sim)
                self.assertEqual((result.action["action"], result.action["reason"]),
                                 ("NONE", engine_module.DONE_REASON))
                self.assertEqual([item["allowed"] for item in self.events("gate_checked")], [True, True])
                self.assertEqual([call[0] for call in sim.calls].count("merge_pull"), sent + 1)
                (entry,) = self.merges()
                self.assertEqual((entry["status"], entry["attempts"]),
                                 ("done", 2 if how == "refused_then_unread" else 1))
                self.assertEqual(len(self.first_parents()), 1)
                self.assertEqual((self.record()["merge"]["external"], self.record()["stage"]), (False, "DONE"))
                # A stop sent the phase back to the gate at once; after a pause, a limit or a death the
                # merge read the pull request, sent nothing and said why.
                self.assertEqual(bool(self.events("merge_not_sent")), how in ("pause", "limit", "crash"))


class AfterMergeTest(MergeScenario):
    """P3-AC2, P3-AC3: the phase is done only when the merge is on the target and its checks pass there."""

    def test_a_failing_check_on_the_target_stops_the_run(self) -> None:
        real = Engine._merge

        def merge_then_break(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            self.push_to_target({"tests/test_broken.py": BROKEN_TEST})
            return events

        with mock.patch.object(Engine, "_merge", merge_then_break):
            result = self.to_gate(plan=two_phase_plan())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["post_merge_failed"].reason), result.action["reason"])
        self.assertIn("unit", result.action["reason"])
        record = self.record()
        self.assertEqual((record["stage"], record["post_merge"]["status"]), ("POST_MERGE", "FAIL"))
        self.assertTrue(self.pulls()[0]["merged"])
        # The next phase does not start: no branch, no record.
        self.assertNotIn("P2", self.state()["execution"]["phases"])
        self.assertEqual(len(self.branches(self.origin)), 2)
        # Resuming checks again; once the target is repaired the run goes on.
        self.assertTrue(self.note(self.engine().resume()).action["reason"].startswith(BLOCKS["post_merge_failed"].reason))
        self.push_to_target({"tests/test_broken.py": BYE_TEST.replace("ByeTest", "ByeAgainTest")})
        result = self.note(self.engine().resume())
        self.assertEqual((result.action["action"], result.action["phase_id"]), ("IMPLEMENT", "P2"))

    def test_a_merge_commit_missing_from_the_target_is_not_success(self) -> None:
        real = Engine._merge

        def merge_then_rewrite(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            # Somebody forces main back to where it was.
            self.git(self.origin, "update-ref", "refs/heads/main", self.base_sha)
            return events

        with mock.patch.object(Engine, "_merge", merge_then_rewrite):
            result = self.to_gate()
        self.assertTrue(result.action["reason"].startswith(BLOCKS["post_merge_failed"].reason), result.action["reason"])
        self.assertIn("is not in the history of main", result.action["reason"])
        self.assertEqual(self.record()["stage"], "POST_MERGE")

    def test_two_phases_run_one_after_the_other_without_a_manual_continue(self) -> None:
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(result, two_phase_plan())
        result = self.drive(self.submit(result, {}))
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON))
        self.assert_two_phases_merged()
        self.assertNotIn("ESCALATE", self.seen)

    def assert_two_phases_merged(self) -> None:
        state = self.state()
        one, two = state["execution"]["phases"]["P1"], state["execution"]["phases"]["P2"]
        self.assertEqual((one["stage"], two["stage"]), ("DONE", "DONE"))
        # The second phase started from the target with the first merge on it.
        self.assertEqual(two["base_sha"], one["merge"]["merge_sha"])
        self.git(self.origin, "merge-base", "--is-ancestor", one["merge"]["merge_sha"], two["branch"])
        self.assertEqual(self.first_parents(), [two["merge"]["merge_sha"], one["merge"]["merge_sha"]])
        pulls = self.pulls()
        self.assertEqual([(item["number"], item["head_ref"], item["merged"]) for item in pulls],
                         [(1, one["branch"], True), (2, two["branch"], True)])
        self.assertEqual(sorted(self.branches(self.origin)), sorted([one["branch"], two["branch"], "main"]))
        self.assertEqual([(entry["phase_id"], entry["status"]) for entry in self.merges()],
                         [("P1", "done"), ("P2", "done")])
        self.assertEqual([item["phase"] for item in self.events("phase_done")], ["P1", "P2"])
        shown = self.git(self.origin, "show", "main:README.md")
        self.assertEqual(shown, NOTES_TEXT)

    def test_an_interruption_at_every_save_leaves_the_same_end(self) -> None:
        """P3-AC4: every save of a two-phase run dies once, and the run still ends as one that never died.

        Each save is attempted twice: the first attempt dies before anything is written, as a
        process that is killed would; the next session asks for the step again. So the run is
        interrupted between every two steps it takes, the merges included, in one run.
        """
        store = DyingStore(self.root, self.clock)
        flaky = lambda: self.engine(store=store)  # noqa: E731
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.drive(self.submit(result, two_phase_plan()), flaky=flaky)
        self.assertEqual(result.action["action"], "NONE", result.action)
        self.assertGreaterEqual(store.deaths, 20)
        # Among the deaths: right after the intent of the merge, right after the merge, and after its check.
        died = "\n".join(store.died)
        for event in ("write_intended", "merged", "post_merge_checked", "phase_prepared", "pr_opened"):
            self.assertIn(f'"{event}"', died)
        self.assertIn('"MERGING"', died)
        self.assert_two_phases_merged()
        # One journal entry for each pull request and each merge, all done. A merge was requested once:
        # after a death the pull request is read first and the merge found. (A pull request's entry
        # counts its intents; the pull requests themselves are two, as assert_two_phases_merged shows.)
        operations = [entry for entry in self.state()["operations"] if entry["kind"] in ("merge", "pull_request")]
        self.assertEqual([(entry["kind"], entry["phase_id"], entry["status"]) for entry in operations],
                         [("pull_request", "P1", "done"), ("merge", "P1", "done"),
                          ("pull_request", "P2", "done"), ("merge", "P2", "done")])
        self.assertEqual([entry["attempts"] for entry in operations if entry["kind"] == "merge"], [1, 1])
        self.assertEqual(self.git(self.origin, "show", "main:app.py"), APP + BYE)


class UncheckedAfterMergeTest(MergeScenario):
    """P3-AC2 (review of P3, F5): a phase is never done silently when nothing was checked on the target."""

    def merged_without_checks(self, post_merge: Sequence[str]) -> engine_module.Result:
        """P1 without agreed checks, passed by remote CI and merged; the plan names ``post_merge``."""
        plan = plan_payload(permissions=self.rights, checks=())
        plan["phases"][0]["post_merge"] = list(post_merge)
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights, checks=())))
        result = self.submit(self.submit(result, plan), {})
        self.sim().set_rules("main", required_checks=[{"context": "tests"}])  # what the code waits for (F06)
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        self.inputs = result.action["inputs"]
        self.sim().set_check_runs(self.inputs["head_sha"], [{"name": "tests"}])
        result = self.submit(result, report(self.inputs, "PASS"))
        self.assertEqual(self.state()["agreed_checks"], [])
        self.assertTrue(self.pulls()[0]["merged"])
        return result

    def test_items_after_the_merge_that_no_check_covered_stop_for_the_owner(self) -> None:
        items = ["The example in README.md still runs", "main can be released"]
        result = self.merged_without_checks(items)
        self.assertEqual((result.action["action"], result.state["wait"]), ("ESCALATE", "BLOCKED"))
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["post_merge_unchecked"].reason), reason)
        for item in items:
            self.assertIn(item, reason)
        self.assertIs(result.action["inputs"]["resume_rechecks"], True)
        record = self.record()
        self.assertEqual((record["stage"], record["post_merge"]["status"]), ("POST_MERGE", "ABSENT"))
        self.assertEqual(self.events("phase_done"), [])
        # Asking again does not end it; only the owner's resume does.
        self.assertEqual(self.note(self.engine().step()).action["action"], "ESCALATE")
        result = self.note(self.engine().resume())
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON))
        record = self.record()
        self.assertEqual((record["stage"], record["post_merge"]["status"]), ("DONE", "ABSENT"))
        (done,) = self.events("phase_done")
        self.assertEqual(done["unchecked"], items)
        status = (self.root / "projects" / self.state()["project_id"] / "STATUS.md").read_text(encoding="utf-8")
        self.assertIn("- Not checked by the module after the merge (items of the plan): " + "; ".join(items), status)
        self.assertIn(items[0], status)

    def test_without_items_after_the_merge_the_phase_is_done(self) -> None:
        result = self.merged_without_checks(())
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON))
        self.assertEqual(self.record()["post_merge"]["status"], "ABSENT")
        self.assertNotIn("ESCALATE", self.seen)


class ExternalMergeTest(MergeScenario):
    """D-059: a pull request somebody else merged or closed is read, never trusted blindly."""

    def test_a_merge_by_somebody_else_at_the_reviewed_head_is_taken_over(self) -> None:
        self.to_gate(hold=self.needs_approval)
        sim = self.sim()
        merged = sim.merge_pull(1, sha=self.inputs["head_sha"], method="merge")
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "NONE")
        record = self.record()
        self.assertEqual((record["stage"], record["merge"]["external"], record["merge"]["method"]), ("DONE", True, None))
        self.assertEqual(record["merge"]["merge_sha"], merged.sha)
        # The run sent no merge of its own: no journal entry, one merge on the target.
        self.assertEqual(self.merges(), [])
        self.assertEqual(self.first_parents(), [merged.sha])
        self.assertEqual([item["external"] for item in self.events("merge_found")], [True])
        status = (self.root / "projects" / self.state()["project_id"] / "STATUS.md").read_text(encoding="utf-8")
        self.assertIn("merged outside the run", status)

    def test_a_merge_by_somebody_else_at_another_head_stops_the_run(self) -> None:
        self.to_gate(hold=self.needs_approval)
        later = self.push_commit()
        self.sim().merge_pull(1, sha=later, method="merge")
        result = self.note(self.engine().resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["merged_unreviewed"].reason), result.action["reason"])
        self.assertIn(later[:12], result.action["reason"])
        self.assertEqual((self.record()["stage"], self.merges()), ("MERGE_CHECK", []))
        self.assertIsNone(self.record()["post_merge"])

    def test_a_pull_request_closed_without_a_merge_is_never_a_success(self) -> None:
        self.to_gate(hold=self.needs_approval, plan=two_phase_plan())
        self.sim().set_pull(1, state="closed")
        self.approve()
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "ESCALATE")
        self.assertIn("closed", result.action["reason"])
        self.assertEqual((self.record()["stage"], self.merges(), self.first_parents()), ("MERGE_CHECK", [], []))
        self.assertNotIn("P2", self.state()["execution"]["phases"])

    def test_a_pull_request_closed_between_the_gate_and_the_merge_is_not_merged(self) -> None:
        real = Engine._merge_check

        def gate_then_close(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            self.sim().set_pull(1, state="closed")
            return events

        with mock.patch.object(Engine, "_merge_check", gate_then_close):
            result = self.to_gate()
        self.assertEqual(result.action["action"], "ESCALATE")
        self.assertEqual(self.events("merge_not_sent")[0]["pr"], 1)
        self.assertEqual((self.merges(), self.first_parents()), ([], []))


class ForeignPullTest(MergeScenario):
    """P3-AC11: a pull request the run did not open never moves a phase on, merged or not."""

    CHANGES = {
        "author": {"author": "someone-else"},
        "fork": {"head_repo": "fork-owner/reports"},
    }

    def test_at_the_gate(self) -> None:
        for name, change in self.CHANGES.items():
            with self.subTest(name=name):
                self.setUp()
                self.to_gate(hold=self.needs_approval)
                self.sim().set_pull(1, **change)
                self.approve()
                result = self.note(self.engine().resume())
                self.assertTrue(result.action["reason"].startswith(BLOCKS["gate_refused"].reason), result.action["reason"])
                self.assertIn("pr_identity", result.action["reason"])
                self.assertEqual((self.merges(), self.pulls()[0]["merged"]), ([], False))

    def test_a_merged_foreign_pull_request_at_the_gate(self) -> None:
        for name, change in self.CHANGES.items():
            with self.subTest(name=name):
                self.setUp()
                self.to_gate(hold=self.needs_approval)
                self.sim().merge_pull(1, sha=self.inputs["head_sha"], method="merge")
                self.sim().set_pull(1, **change)
                result = self.note(self.engine().resume())
                self.assertTrue(result.action["reason"].startswith(BLOCKS["foreign_pr"].reason), result.action["reason"])
                self.assertEqual((self.record()["stage"], self.record()["merge"]), ("MERGE_CHECK", None))

    def test_another_pull_request_of_the_branch_does_not_count(self) -> None:
        """A second pull request from the phase branch, opened and merged by somebody, is not the phase's."""
        self.to_gate(hold=self.needs_approval)
        sim = self.sim()
        branch = self.record()["branch"]
        data = json.loads((self.root / "sim" / "pulls.json").read_text(encoding="utf-8"))
        other = dict(data["pulls"][0], number=2, state="closed", merged=True, title="not the run's")
        data["pulls"].append(other)
        write(self.root / "sim" / "pulls.json", json.dumps(data))
        sim.set_pull(2, author="someone-else")
        self.assertEqual(self.pulls()[1]["head_ref"], branch)
        result = self.note(self.engine().resume())
        self.assertIn("approval_required", result.action["reason"])
        self.assertEqual((self.record()["stage"], self.record()["pr"], self.merges()), ("MERGE_CHECK", 1, []))

    def test_at_the_merge(self) -> None:
        real = Engine._merge_check

        def gate_then_hand_over(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            self.sim().set_pull(1, author="someone-else")
            return events

        with mock.patch.object(Engine, "_merge_check", gate_then_hand_over):
            result = self.to_gate()
        self.assertTrue(result.action["reason"].startswith(BLOCKS["foreign_pr"].reason), result.action["reason"])
        self.assertIn("someone-else", result.action["reason"])
        self.assertEqual((self.merges(), self.pulls()[0]["merged"], self.first_parents()), ([], False, []))

    def test_after_the_merge(self) -> None:
        real = Engine._merge

        def merge_then_hand_over(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            self.sim().set_pull(1, head_repo="fork-owner/reports")
            return events

        with mock.patch.object(Engine, "_merge", merge_then_hand_over):
            result = self.to_gate(plan=two_phase_plan())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["foreign_pr"].reason), result.action["reason"])
        self.assertIn("fork-owner/reports", result.action["reason"])
        self.assertEqual((self.record()["stage"], self.record()["post_merge"]), ("POST_MERGE", None))
        self.assertNotIn("P2", self.state()["execution"]["phases"])


class PauseMergeTest(MergeScenario):
    """P3-AC5: a pause is read again right before the merge; only resume ends it; it closes nothing."""

    def assert_paused_and_untouched(self, result: engine_module.Result) -> None:
        self.assertEqual((result.action["action"], result.state["wait"]), ("NONE", "PAUSED"))
        self.assertEqual((self.pulls()[0]["state"], self.pulls()[0]["merged"], self.first_parents()), ("open", False, []))
        record = self.record()
        # Nothing was closed or deleted: branch, work tree and pull request are where they were.
        self.assertIn(record["branch"], self.branches())
        self.assertIn(record["branch"], self.branches(self.origin))
        self.assertTrue((self.project / record["worktree"]).is_dir())
        self.assertEqual(self.worktrees(), 2)

    def paused_elsewhere(self) -> None:
        """The owner pauses from another session while this one works."""
        self.engine(session="other-session").pause()

    def test_a_pause_after_the_gate_stops_the_merge(self) -> None:
        real = Engine._merge_check

        def gate_then_pause(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            self.paused_elsewhere()
            return events

        with mock.patch.object(Engine, "_merge_check", gate_then_pause):
            result = self.to_gate()
        self.assert_paused_and_untouched(result)
        self.assertEqual(self.merges(), [])
        self.check_only_resume_ends_it()

    def test_a_pause_between_the_intent_and_the_request_sends_nothing(self) -> None:
        real_save = LocalStore.save
        paused: list[bool] = []

        def save(store: LocalStore, state: dict[str, Any], **options: Any) -> dict[str, Any]:
            done = real_save(store, state, **options)
            intent = [item for item in options.get("events") or [] if item.get("event") == "write_intended"]
            if intent and intent[0]["key"].startswith("merge:") and not paused:
                paused.append(True)
                self.paused_elsewhere()
            return done

        sim = self.sim()
        with mock.patch.object(LocalStore, "save", save):
            result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
            result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
            result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
            self.inputs = result.action["inputs"]
            result = self.note(self.engine(github=sim).submit("REVIEW", result.action["expected_revision"],
                                                              json.dumps(report(self.inputs, "PASS"))))
        self.assertEqual(paused, [True])
        self.assert_paused_and_untouched(result)
        self.assertNotIn("merge_pull", [call[0] for call in sim.calls])
        (entry,) = self.merges()
        self.assertEqual((entry["status"], entry["attempts"]), ("failed", 1))
        self.check_only_resume_ends_it()
        (entry,) = self.merges()
        self.assertEqual((entry["status"], entry["attempts"]), ("done", 2))

    def test_a_manager_that_lost_the_run_sends_no_merge(self) -> None:
        sim = self.sim()
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.inputs = result.action["inputs"]
        lost = LeaseHeld("another manager holds the run")
        real = leases_module.confirm

        def confirm(state: Any, owner: Any, generation: Any, now: Any) -> Any:
            if any(entry["kind"] == "merge" for entry in state["operations"]):
                raise lost
            return real(state, owner, generation, now)

        with mock.patch.object(engine_module.leases, "confirm", side_effect=confirm):
            # The review was recorded before that, and the answer says so instead of "nothing was changed" (D-184).
            told = self.engine(github=sim).submit("REVIEW", result.action["expected_revision"],
                                                  json.dumps(report(self.inputs, "PASS")))
        self.assertEqual(told.action["action"], "NONE")
        self.assertIn("Recorded: the result of REVIEW", told.text)
        self.assertNotIn("Sent by this session: the merge", told.text)
        self.assertEqual([item["verdict"] for item in self.record()["reviews"]], ["PASS"])
        self.assertNotIn("merge_pull", [call[0] for call in sim.calls])
        self.assertEqual((self.pulls()[0]["merged"], self.first_parents()), (False, []))

    def check_only_resume_ends_it(self) -> None:
        """Step, status, another pause and a submission leave the run paused; resume merges."""
        before = (tree(self.root / "projects"), self.pulls())
        for call in (self.engine().step, self.engine().status, self.engine().pause):
            self.assertEqual(call().action["action"], "NONE")
        revision = self.state()["revision"]
        for name in ("MERGE", "REVIEW", "ESCALATE"):
            with self.assertRaises((ActionMismatch, StaleRevision)):
                self.engine().submit(name, revision, json.dumps(report(self.inputs, "PASS")))
        self.assertEqual(self.state()["wait"]["state"], "PAUSED")
        self.assertEqual((tree(self.root / "projects"), self.pulls()), before)
        resumed = self.note(self.engine().resume())
        self.assertEqual(resumed.action["action"], "NONE")
        self.assertEqual(resumed.action["reason"], engine_module.DONE_REASON)
        self.assertEqual(len(self.first_parents()), 1)
        self.assertTrue(self.pulls()[0]["merged"])


class NoWakeUpTest(MergeScenario):
    """P3-AC9: a wait that only an outside change ends says that nothing watches it."""

    #: Manual operation: the owner agreed to no wake-up, so nothing at all reads the facts again (D-098).
    wakeups = "refuse"

    def test_a_gate_that_cannot_decide_says_nothing_watches_it_and_resume_continues(self) -> None:
        pending = [{"name": "tests", "status": "in_progress", "conclusion": None}]
        result = self.to_gate(hold=lambda sim, head: sim.set_check_runs(head, pending))
        self.assertEqual((result.action["action"], result.state["wait"]), ("ESCALATE", "WAIT_CHECKS"))
        status = self.engine().status()
        self.assertEqual(status.state["waiting"]["condition"], "NO_WAKEUP")
        self.assertIn(render.NO_WAKEUP, status.text)
        self.assertNotIn("Next check", status.text)
        status_md = (self.root / "projects" / result.state["project_id"] / "STATUS.md").read_text(encoding="utf-8")
        self.assertIn("- Wake-up: none: no automatic wake-up is configured or possible; nothing watches this run. "
                      "Continue with /gvidanto:resume", status_md)
        grants = self.state()["grants"]
        self.sim().set_check_runs(self.inputs["head_sha"], [{"name": "tests"}])
        resumed = self.note(self.engine().resume())
        self.assertEqual(resumed.action["action"], "NONE")
        self.assertTrue(self.pulls()[0]["merged"])
        self.assertEqual((self.state()["grants"], self.state()["project_id"]), (grants, result.state["project_id"]))


PENDING = [{"name": "tests", "status": "in_progress", "conclusion": None}]


class OutsideWaitTest(MergeScenario):
    """P8-AC1, R-WAIT-2: a wait for checks and a wait for a review on GitHub are waits of their own.

    Fixture-based: the remote results and the reviews are those of the
    simulator. Nothing here is a result of a hosted CI system.
    """

    WAKE = "wake-up-session"

    def wake(self) -> Any:
        self.clock.advance(leases_module.DEFAULT_SECONDS + 1)
        return self.note(self.engine(session=self.WAKE).continue_run())

    def hold_checks(self) -> engine_module.Result:
        return self.to_gate(hold=lambda sim, head: sim.set_check_runs(head, PENDING))

    def test_pending_checks_are_a_wait_for_checks_with_its_observation_actor_action_deadline_and_wake(self) -> None:
        result = self.hold_checks()
        self.assertEqual((result.action["action"], result.state["wait"]), ("ESCALATE", "WAIT_CHECKS"))
        wait = self.state()["wait"]
        self.assertTrue(wait["observation"].startswith(BLOCKS["checks_wait"].reason), wait["observation"])
        self.assertIn("ci_pending", wait["observation"])  # the last observation
        self.assertEqual((wait["actor"], wait["wake"]), ("checks", "none"))
        for part in ("Nothing is to be decided now", "on resume and on a wake-up you agreed to", "deadline"):
            self.assertIn(part, wait["next_step"])  # the action, and what reads the facts again
        self.assertEqual(seconds_between(wait["since"], wait["deadline"]), engine_module.CHECKS_WAIT_SECONDS)
        waiting = self.record()["waiting"]
        self.assertEqual((waiting["kind"], waiting["rechecks"]), ("checks", 0))
        self.assertEqual((waiting["since"], waiting["deadline"]), (wait["since"], wait["deadline"]))
        self.assertEqual(self.events("blocked")[-1]["code"], "checks_wait")
        status = self.engine().status()
        for part in ("Waiting (WAIT_CHECKS)", "Acts next: the checks of the repository", "The wait ends",
                     "Wake-ups: agreed until"):
            self.assertIn(part, status.text)
        self.assertEqual(self.merges(), [])

    def test_a_missing_approval_and_requested_changes_are_a_wait_for_an_external_review(self) -> None:
        result = self.to_gate(hold=self.needs_approval)
        self.assertEqual((result.action["action"], result.state["wait"]), ("ESCALATE", "WAIT_EXTERNAL_REVIEW"))
        wait = self.state()["wait"]
        self.assertTrue(wait["observation"].startswith(BLOCKS["review_wait"].reason), wait["observation"])
        self.assertIn("approval_required", wait["observation"])
        self.assertEqual((wait["actor"], wait["wake"]), ("reviewer", "none"))
        self.assertEqual(seconds_between(wait["since"], wait["deadline"]), engine_module.REVIEW_WAIT_SECONDS)
        self.assertEqual(self.record()["waiting"]["kind"], "review")
        self.assertIn("Acts next: a reviewer on GitHub", self.engine().status().text)
        # Changes requested by a person are the same wait, with what was seen last.
        self.sim().add_review(self.pulls()[0]["number"], state="CHANGES_REQUESTED", user="maria",
                              commit_id=self.inputs["head_sha"])
        result = self.note(self.engine().resume())
        self.assertEqual(result.state["wait"], "WAIT_EXTERNAL_REVIEW")
        self.assertIn("changes_requested", self.state()["wait"]["observation"])
        self.assertEqual(self.record()["waiting"]["rechecks"], 1)
        self.approve()
        result = self.note(self.engine().resume())
        self.assertEqual(result.action["action"], "NONE")
        self.assertTrue(self.pulls()[0]["merged"])
        self.assertIsNone(self.record()["waiting"])

    def test_the_start_and_the_deadline_of_a_wait_survive_rechecks_reloads_and_wake_ups(self) -> None:
        self.hold_checks()
        first = dict(self.record()["waiting"])
        self.clock.advance(3600)
        result = self.note(self.engine().resume())
        self.assertEqual(result.state["wait"], "WAIT_CHECKS")
        woken = self.wake()
        self.assertEqual(woken.state["wait"], "WAIT_CHECKS")
        waiting = self.record()["waiting"]
        self.assertEqual((waiting["since"], waiting["deadline"], waiting["rechecks"]),
                         (first["since"], first["deadline"], 2))
        wait = self.state()["wait"]
        self.assertEqual((wait["since"], wait["deadline"]), (first["since"], first["deadline"]))
        # The wake-up that read the checks again is an observed one; nothing was merged by it.
        self.assertEqual(self.state()["wakeups"]["observed"], 1)
        self.assertEqual(self.merges(), [])
        # The checks pass: the next reader merges, once.
        self.sim().set_check_runs(self.inputs["head_sha"], [{"name": "tests"}])
        self.assertEqual(self.wake().action["action"], "NONE")
        self.assertTrue(self.pulls()[0]["merged"])
        self.assertEqual(len(self.merges()), 1)

    def test_a_wait_that_reached_its_deadline_is_a_stop_for_the_owner_and_resume_starts_a_new_wait(self) -> None:
        self.hold_checks()
        deadline = self.record()["waiting"]["deadline"]
        self.clock.advance(engine_module.CHECKS_WAIT_SECONDS + 1)
        result = self.note(self.engine().resume())
        self.assertEqual((result.action["action"], result.state["wait"]), ("ESCALATE", "BLOCKED"))
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["wait_expired"].reason), reason)
        for part in ("the checks of the pull request", deadline, "ci_pending"):
            self.assertIn(part, reason)
        self.assertEqual(self.state()["wait"]["actor"], "owner")
        self.assertIsNone(self.record()["waiting"])
        # A wake-up leaves a stop for the owner alone.
        self.clock.advance(leases_module.DEFAULT_SECONDS + 1)
        self.assert_refused(NotContinued, lambda: self.engine(session=self.WAKE).continue_run(),
                            "waits for the owner")
        # The owner's resume reads again and, with the checks still running, starts a new wait.
        result = self.note(self.engine().resume())
        self.assertEqual(result.state["wait"], "WAIT_CHECKS")
        waiting = self.record()["waiting"]
        self.assertEqual(waiting["rechecks"], 0)
        self.assertGreater(seconds_between(deadline, waiting["deadline"]), 0)
        self.assertEqual(self.merges(), [])

    def test_a_wait_a_refusal_a_pause_and_a_usage_limit_are_told_apart(self) -> None:
        self.rights = ("push", "pull_request")
        refused = self.to_gate()
        self.assertEqual(refused.state["wait"], "BLOCKED")
        self.assertTrue(refused.action["reason"].startswith(BLOCKS["gate_right"].reason))
        self.assertEqual((self.state()["wait"]["actor"], self.record()["waiting"]), ("owner", None))
        self.assertEqual(self.engine().status().state["waiting"]["condition"], "BLOCKED")
        limited = self.engine().limit("2030-01-01T03:00:00Z")
        self.assertEqual(limited.state["wait"], "BLOCKED")  # a stop for the owner stays a stop

    def test_a_pause_and_a_usage_limit_keep_a_wait_for_checks_and_a_wake_up_leaves_them_alone(self) -> None:
        self.hold_checks()
        first = dict(self.record()["waiting"])
        paused = self.engine().pause()
        self.assertEqual(paused.state["wait"], "WAIT_CHECKS")
        self.assertTrue(self.state()["pause_requested"])
        self.clock.advance(leases_module.DEFAULT_SECONDS + 1)
        self.assert_refused(NotContinued, lambda: self.engine(session=self.WAKE).continue_run(), "is paused")
        self.sim().set_check_runs(self.inputs["head_sha"], [{"name": "tests"}])
        self.assertEqual(self.merges(), [])
        resumed = self.note(self.engine().resume())
        self.assertEqual(resumed.action["action"], "NONE")
        self.assertTrue(self.pulls()[0]["merged"])
        self.assertEqual(first["kind"], "checks")

    def test_a_service_that_does_not_answer_is_no_wait_for_checks(self) -> None:
        self.to_gate(hold=lambda sim, head: sim.set_check_runs(head, PENDING))
        sim = self.sim()
        down = errors_module.GitHubError("the service did not answer", status=503)
        with mock.patch.object(type(sim), "list_check_runs", side_effect=down):
            result = self.note(self.engine(github=sim).resume())
        self.assertEqual(result.state["wait"], "BLOCKED")
        self.assertTrue(result.action["reason"].startswith(BLOCKS["gate_wait"].reason), result.action["reason"])
        wait = self.state()["wait"]
        self.assertEqual((wait["actor"], wait["wake"]), ("service", "none"))
        self.assertIn("Acts next: GitHub", self.engine().status().text)

    def test_an_outage_neither_ends_nor_restarts_a_wait_at_the_gate(self) -> None:
        """Review round 1 of P8, R5 (D-099): the start and the deadline survive a service that does not answer."""
        self.hold_checks()
        first = dict(self.record()["waiting"])
        self.clock.advance(3600)
        sim = self.sim()
        down = errors_module.GitHubError("the service did not answer", status=503)
        with mock.patch.object(type(sim), "list_check_runs", side_effect=down):
            result = self.note(self.engine(github=sim).resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["gate_wait"].reason), result.action["reason"])
        self.assertEqual(self.record()["waiting"], first)  # not ended, not counted as a look at the checks
        self.clock.advance(3600)
        result = self.note(self.engine().resume())
        self.assertEqual(result.state["wait"], "WAIT_CHECKS")
        waiting = self.record()["waiting"]
        self.assertEqual((waiting["since"], waiting["deadline"], waiting["rechecks"]),
                         (first["since"], first["deadline"], first["rechecks"] + 1))
        wait = self.state()["wait"]
        self.assertEqual((wait["since"], wait["deadline"]), (first["since"], first["deadline"]))

    def test_githubs_own_blocked_beside_a_required_check_that_runs_is_a_wait_for_checks(self) -> None:
        """Review round 1 of P8, R1: GitHub reports "blocked" while a required check has not passed."""
        result = self.to_gate(hold=self.required_check)
        number = self.pulls()[0]["number"]
        self.assertEqual(self.sim().get_pull(number).mergeable_state, "blocked")
        self.assertEqual((result.action["action"], result.state["wait"]), ("ESCALATE", "WAIT_CHECKS"))
        wait = self.state()["wait"]
        for code in ("github_blocked", "ci_pending"):
            self.assertIn(code, wait["observation"])
        self.assertEqual((wait["actor"], self.record()["waiting"]["kind"]), ("checks", "checks"))
        self.assertEqual(self.merges(), [])
        # The check passes, GitHub's state clears with it, and the next reader merges, once.
        self.sim().set_check_runs(self.inputs["head_sha"], [{"name": "tests"}])
        self.assertEqual(self.sim().get_pull(number).mergeable_state, "clean")
        resumed = self.note(self.engine().resume())
        self.assertEqual(resumed.action["action"], "NONE")
        self.assertTrue(self.pulls()[0]["merged"])
        self.assertEqual([entry["status"] for entry in self.merges()], ["done"])

    @staticmethod
    def required_check(sim: Any, head: str) -> None:
        sim.set_rules("main", required_checks=[{"context": "tests"}])
        sim.set_check_runs(head, PENDING)

    def test_a_required_check_that_passes_while_the_gate_waits_for_it_is_merged_by_the_same_look(self) -> None:
        """Review round 2 of P8, S1: GitHub clears "blocked" a moment after the check that caused it passed.

        The facts are read again after the wait for the check (D-130) and still
        say "blocked". One more look decides, in the same command.
        """
        self.to_gate(hold=self.required_check)
        head, slept = self.inputs["head_sha"], []

        def passes(seconds: float) -> None:
            slept.append(seconds)
            self.sim().set_check_runs(head, [{"name": "tests"}])
            state = "clean" if seconds == 7.5 else "blocked"
            self.sim().set_pull(self.pulls()[0]["number"], mergeable_state=state)

        with mock.patch.object(merging, "BLOCKED_SETTLE_SECONDS", 7.5):  # a pause no other wait uses
            result = self.note(self.engine(wait_limit=240.0, sleep=passes).resume())
        self.assertEqual(result.action["action"], "NONE", result.action)
        self.assertTrue(self.pulls()[0]["merged"])
        self.assertEqual([entry["status"] for entry in self.merges()], ["done"])
        # The second look came after a short pause, and both decisions are in the journal.
        self.assertEqual(slept.count(7.5), 1)
        looks = self.events("gate_checked")[-2:]
        self.assertEqual([(item["allowed"], [refusal["code"] for refusal in item["refusals"]]) for item in looks],
                         [(False, ["github_blocked"]), (True, [])])

    def test_blocked_that_stays_after_the_one_more_look_is_a_refusal_and_looked_at_twice_only(self) -> None:
        """S1: the one more look is one. A state that stays "blocked" for no readable reason stops for the owner."""
        def blocked(sim: Any, head: str) -> None:
            sim.set_pull(self.pulls()[0]["number"], mergeable_state="blocked")

        slept: list[float] = []
        self.to_gate(hold=blocked)
        before = len(self.events("gate_checked"))
        with mock.patch.object(merging, "BLOCKED_SETTLE_SECONDS", 7.5):  # a pause no other wait uses
            result = self.note(self.engine(wait_limit=240.0, sleep=slept.append).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_refused"].reason), reason)
        self.assertEqual(len(self.events("gate_checked")) - before, 2)
        self.assertEqual(slept.count(7.5), 1)
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))

    def test_an_outage_beside_githubs_blocked_neither_ends_nor_restarts_the_wait(self) -> None:
        """Review round 2 of P8, S2: with a read that failed, "blocked" is not judged; the wait is kept."""
        cases = (
            ("checks", self.required_check, "list_check_runs", "WAIT_CHECKS"),
            ("review", self.needs_approval, "list_reviews", "WAIT_EXTERNAL_REVIEW"),
        )
        for kind, hold, operation, wait_state in cases:
            with self.subTest(kind=kind):
                self.setUp()
                result = self.to_gate(hold=hold)
                self.assertEqual(result.state["wait"], wait_state)
                first = dict(self.record()["waiting"])
                self.clock.advance(3600)
                sim = self.sim()
                down = errors_module.GitHubError("the service did not answer", status=503)
                with mock.patch.object(type(sim), operation, side_effect=down):
                    result = self.note(self.engine(github=sim).resume())
                reason = result.action["reason"]
                self.assertTrue(reason.startswith(BLOCKS["gate_wait"].reason), reason)
                self.assertIn("github_blocked", reason)
                self.assertEqual(self.record()["waiting"], first)
                self.assertEqual(self.state()["wait"]["actor"], "service")
                # An agreed wake-up reads again; the service answers, and the wait is the one that began.
                woken = self.wake()
                self.assertEqual(woken.state["wait"], wait_state)
                waiting = self.record()["waiting"]
                self.assertEqual((waiting["since"], waiting["deadline"]), (first["since"], first["deadline"]))
                self.assertEqual(self.merges(), [])

    def test_an_outage_does_not_replace_a_wait_for_checks_by_a_wait_for_a_review(self) -> None:
        """Review round 3 of P8, T1: a branch that requires a check and an approval, with the results unread."""
        result = self.to_gate(hold=self.check_and_approval)
        self.assertEqual(result.state["wait"], "WAIT_CHECKS")
        first = dict(self.record()["waiting"])
        self.clock.advance(3600)
        sim = self.sim()
        down = errors_module.GitHubError("the service did not answer", status=503)
        with mock.patch.object(type(sim), "list_check_runs", side_effect=down):
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_wait"].reason), reason)
        self.assertIn("approval_required", reason)  # what could be read is named, and starts no wait of its own
        self.assertEqual(self.record()["waiting"], first)
        self.clock.advance(3600)
        result = self.note(self.engine().resume())
        self.assertEqual(result.state["wait"], "WAIT_CHECKS")
        waiting = self.record()["waiting"]
        self.assertEqual((waiting["kind"], waiting["since"], waiting["deadline"]),
                         ("checks", first["since"], first["deadline"]))

    @staticmethod
    def check_and_approval(sim: Any, head: str) -> None:
        sim.set_rules("main", required_checks=[{"context": "tests"}], required_approvals=1)
        sim.set_check_runs(head, PENDING)

    def test_a_kept_wait_names_the_time_github_asks_for(self) -> None:
        """Review of 0.1.4, finding 1: the stop that keeps a wait says when to look again, like the others."""
        self.to_gate(hold=self.check_and_approval)
        first = dict(self.record()["waiting"])
        sim = self.sim()
        limited = errors_module.RateLimited("API rate limit exceeded", status=403, retry_after=120)
        with mock.patch.object(type(sim), "list_check_runs", side_effect=limited):
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_wait"].reason), reason)
        for part in ("approval_required", "GitHub asks to wait 120 s"):
            self.assertIn(part, reason)
        self.assertEqual(self.events("gate_checked")[-1]["retry_after"], 120)
        self.assertEqual(self.record()["waiting"], first)

    def test_checks_that_passed_end_the_wait_for_them_whatever_else_was_not_read(self) -> None:
        """Review of 0.1.4, finding 2: only the fact a wait is about keeps it; the review is then waited for."""
        self.to_gate(hold=self.check_and_approval)
        sim = self.sim()
        sim.set_check_runs(self.inputs["head_sha"], [{"name": "tests"}])
        down = errors_module.GitHubError("the service did not answer", status=503)
        with mock.patch.object(type(sim), "automation", side_effect=down):
            result = self.note(self.engine(github=sim).resume())
        self.assertEqual(result.state["wait"], "WAIT_EXTERNAL_REVIEW")
        waiting = self.record()["waiting"]
        self.assertEqual((waiting["kind"], waiting["rechecks"]), ("review", 0))
        self.assertEqual(self.state()["wait"]["actor"], "reviewer")

    def test_rules_that_cannot_be_read_do_not_end_a_wait_for_a_check_that_has_not_reported(self) -> None:
        """Review of 0.1.4, finding 3: without the rules "required and missing" reads as "not reported"."""
        def unreported(sim: Any, head: str) -> None:
            sim.set_rules("main", required_checks=[{"context": "tests"}])
            sim.set_automation(workflows=["ci.yml"])

        self.rights = ("push", "pull_request", "merge", "deploy", "paid")  # the workflows are agreed to
        result = self.to_gate(hold=unreported)
        self.assertEqual(result.state["wait"], "WAIT_CHECKS")
        self.assertIn("ci_required_missing", self.state()["wait"]["observation"])
        first = dict(self.record()["waiting"])
        self.clock.advance(3600)
        sim = self.sim()
        down = errors_module.GitHubError("the service did not answer", status=503)
        with mock.patch.object(type(sim), "branch_rules", side_effect=down):
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_wait"].reason), reason)
        self.assertIn("ci_not_reported", reason)  # what the look read, named as it was
        self.assertEqual(self.record()["waiting"], first)
        self.clock.advance(3600)
        result = self.note(self.engine().resume())
        self.assertEqual(result.state["wait"], "WAIT_CHECKS")
        waiting = self.record()["waiting"]
        self.assertEqual((waiting["since"], waiting["deadline"]), (first["since"], first["deadline"]))

    DOWN = errors_module.GitHubError("the service did not answer", status=503)

    def test_a_check_that_has_not_reported_ends_a_wait_when_the_rules_were_read(self) -> None:
        """The other side of finding 3: with the rules read, "not reported" is a refusal, beside any unread fact."""
        self.rights = ("push", "pull_request", "merge", "deploy", "paid")
        self.to_gate(hold=self.needs_approval)
        self.assertEqual(self.record()["waiting"]["kind"], "review")
        sim = self.sim()
        sim.set_automation(workflows=["ci.yml"])
        with mock.patch.object(type(sim), "list_reviews", side_effect=self.DOWN):  # what the wait is about is unread
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_refused"].reason), reason)
        self.assertIn("ci_not_reported", reason)
        self.assertIsNone(self.record()["waiting"])

    def test_silence_does_not_end_a_wait_for_checks_while_the_signs_of_automation_cannot_be_read(self) -> None:
        """Review round 3 of 0.1.4, note 6: "not reported" is no fact while nobody knows whether workflows exist."""
        self.to_gate(hold=lambda sim, head: sim.set_check_runs(head, PENDING))
        first = dict(self.record()["waiting"])
        self.assertEqual(first["kind"], "checks")
        self.clock.advance(3600)
        sim = self.sim()
        sim.set_check_runs(self.inputs["head_sha"], [])
        with mock.patch.object(type(sim), "automation", side_effect=self.DOWN):
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_wait"].reason), reason)
        self.assertEqual(self.record()["waiting"], first)

    def test_a_stop_that_is_a_wait_names_the_time_github_asks_for(self) -> None:
        """Review round 3 of 0.1.4, finding 3: the time is named also when the stop is a wait of its own."""
        self.to_gate(hold=self.needs_approval)
        first = dict(self.record()["waiting"])
        sim = self.sim()
        sim.set_check_runs(self.inputs["head_sha"], [{"name": "tests"}])
        limited = errors_module.RateLimited("API rate limit exceeded", status=403, retry_after=120)
        with mock.patch.object(type(sim), "automation", side_effect=limited):  # not what the wait is about
            result = self.note(self.engine(github=sim).resume())
        self.assertEqual(result.state["wait"], "WAIT_EXTERNAL_REVIEW")
        self.assertIn("GitHub asks to wait 120 s", self.state()["wait"]["observation"])
        self.assertEqual(self.events("gate_checked")[-1]["retry_after"], 120)
        waiting = self.record()["waiting"]
        self.assertEqual((waiting["since"], waiting["deadline"]), (first["since"], first["deadline"]))

    def test_a_limit_named_by_its_reset_time_is_a_time_to_stay_away(self) -> None:
        """Review round 3 of 0.1.4, finding 2: GitHub names the reset of a limit; every reader counts from it."""
        self.to_gate(hold=self.needs_approval)
        sim = self.sim()
        limited = errors_module.RateLimited("API rate limit exceeded", status=403, reset_at=int(time.time()) + 300)
        with mock.patch.object(type(sim), "list_reviews", side_effect=limited):
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_wait"].reason), reason)
        self.assertIn("GitHub asks to wait ", reason)
        self.assertIn(self.events("gate_checked")[-1]["retry_after"], range(240, 301))

    def test_a_failed_check_ends_a_wait_also_while_the_rules_cannot_be_read(self) -> None:
        """Review round 2 of 0.1.4, N4: an unread fact keeps a wait only beside reasons a wait can stand for."""
        self.hold_checks()
        sim = self.sim()
        sim.set_check_runs(self.inputs["head_sha"], [{"name": "tests", "conclusion": "failure"}])
        with mock.patch.object(type(sim), "branch_rules", side_effect=self.DOWN):
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_refused"].reason), reason)
        self.assertIn("ci_failure", reason)
        self.assertIsNone(self.record()["waiting"])

    def test_a_wait_for_a_review_is_kept_while_the_reviews_cannot_be_read(self) -> None:
        """Review round 2 of 0.1.4, N3 and N4: with a check that runs beside it, and the time GitHub names."""
        self.to_gate(hold=self.needs_approval)
        first = dict(self.record()["waiting"])
        self.clock.advance(3600)
        sim = self.sim()
        sim.set_check_runs(self.inputs["head_sha"], PENDING)
        limited = errors_module.RateLimited("API rate limit exceeded", status=403, retry_after=120)
        with mock.patch.object(type(sim), "list_reviews", side_effect=limited):
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_wait"].reason), reason)
        for part in ("ci_pending", "GitHub asks to wait 120 s"):
            self.assertIn(part, reason)
        self.assertEqual(self.events("gate_checked")[-1]["retry_after"], 120)
        self.assertEqual(self.record()["waiting"], first)  # no wait for checks began on half the facts

    def test_a_wait_for_a_review_ends_at_its_deadline_while_github_does_not_answer(self) -> None:
        """Review round 2 of 0.1.4, N1 and N4: the reviews unread, or the pull request itself."""
        for read in ("list_reviews", "get_pull"):
            with self.subTest(unread=read):
                self.setUp()
                self.to_gate(hold=self.needs_approval)
                first = dict(self.record()["waiting"])
                sim = self.sim()
                self.clock.advance(3600)
                with mock.patch.object(type(sim), read, side_effect=self.DOWN):
                    result = self.note(self.engine(github=sim).resume())
                self.assertTrue(result.action["reason"].startswith(BLOCKS["gate_wait"].reason), result.action["reason"])
                self.assertEqual(self.record()["waiting"], first)
                self.clock.advance(engine_module.REVIEW_WAIT_SECONDS)
                with mock.patch.object(type(sim), read, side_effect=self.DOWN):
                    result = self.note(self.engine(github=sim).resume())
                reason = result.action["reason"]
                self.assertTrue(reason.startswith(BLOCKS["wait_expired"].reason), reason)
                self.assertIn(first["deadline"], reason)
                self.assertIsNone(self.record()["waiting"])

    def test_checks_that_passed_end_the_wait_for_them_when_nothing_else_is_waited_for(self) -> None:
        """Review round 2 of 0.1.4, N1: a wait whose reason is gone is not carried on, or past its deadline."""
        self.to_gate(hold=self.required_check)
        self.assertEqual(self.record()["waiting"]["kind"], "checks")
        sim = self.sim()
        sim.set_check_runs(self.inputs["head_sha"], [{"name": "tests"}])
        self.clock.advance(engine_module.CHECKS_WAIT_SECONDS + 60)
        with mock.patch.object(type(sim), "automation", side_effect=self.DOWN):
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_wait"].reason), reason)  # the service, not an ended wait
        self.assertIsNone(self.record()["waiting"])
        result = self.note(self.engine().resume())
        self.assertTrue(self.pulls()[0]["merged"], result.action)

    def test_rules_that_cannot_be_read_do_not_end_a_wait_in_a_repository_without_workflows(self) -> None:
        """Review round 2 of 0.1.4, N2: without the rules a required outside check reads as "no checks at all"."""
        plan = plan_payload(permissions=self.rights, checks=())
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights, checks=())))
        result = self.submit(self.submit(result, plan), {})
        self.sim().set_rules("main", required_checks=[{"context": "outside"}])
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.inputs = result.action["inputs"]
        result = self.submit(result, report(self.inputs, "PASS"))
        self.assertEqual((self.state()["agreed_checks"], result.state["wait"]), ([], "WAIT_CHECKS"))
        first = dict(self.record()["waiting"])
        self.clock.advance(3600)
        sim = self.sim()
        with mock.patch.object(type(sim), "branch_rules", side_effect=self.DOWN):
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_wait"].reason), reason)
        self.assertIn("no_checks", reason)
        self.assertEqual(self.record()["waiting"], first)

    def test_a_kept_wait_ends_at_its_deadline_also_while_github_does_not_answer(self) -> None:
        """Review of 0.1.4, finding 2: a wait that an outage keeps is still no wait without an end (D-099)."""
        self.to_gate(hold=self.check_and_approval)
        first = dict(self.record()["waiting"])
        self.clock.advance(engine_module.CHECKS_WAIT_SECONDS + 60)
        sim = self.sim()
        down = errors_module.GitHubError("the service did not answer", status=503)
        with mock.patch.object(type(sim), "list_check_runs", side_effect=down):
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["wait_expired"].reason), reason)
        for part in (first["since"], first["deadline"], "endpoint_unavailable"):
            self.assertIn(part, reason)
        # The end stays with it, so that the next look begins no second wait (D-129).
        self.assertEqual(self.record()["waiting"]["deadline"], first["deadline"])

    def test_the_time_github_names_is_kept_when_a_rate_limit_comes_beside_blocked(self) -> None:
        """Review round 3 of P8, T2: the stop for an unread service names the time to stay away, here too."""
        self.to_gate(hold=self.required_check)
        sim = self.sim()
        limited = errors_module.RateLimited("API rate limit exceeded", status=403, retry_after=120)
        with mock.patch.object(type(sim), "list_check_runs", side_effect=limited):
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_wait"].reason), reason)
        for part in ("github_blocked", "GitHub asks to wait 120 s"):
            self.assertIn(part, reason)
        self.assertEqual(self.events("gate_checked")[-1]["retry_after"], 120)

    def test_githubs_own_blocked_beside_a_missing_approval_is_a_wait_for_a_review(self) -> None:
        """Review round 1 of P8, R1: GitHub reports "blocked" while a required approval is missing."""
        result = self.to_gate(hold=self.needs_approval)
        number = self.pulls()[0]["number"]
        self.assertEqual(self.sim().get_pull(number).mergeable_state, "blocked")
        self.assertEqual((result.action["action"], result.state["wait"]), ("ESCALATE", "WAIT_EXTERNAL_REVIEW"))
        wait = self.state()["wait"]
        for code in ("github_blocked", "approval_required"):
            self.assertIn(code, wait["observation"])
        self.assertEqual((wait["actor"], self.record()["waiting"]["kind"]), ("reviewer", "review"))
        # An agreed wake-up reads the facts again and stays in the wait.
        self.assertEqual(self.wake().state["wait"], "WAIT_EXTERNAL_REVIEW")
        self.assertEqual(self.merges(), [])

    def test_blocked_for_a_reason_the_gate_cannot_read_is_a_refusal_and_never_a_wait_or_a_merge(self) -> None:
        """R1: alone, GitHub's "blocked" names no check and no review to wait for; the owner decides."""
        def blocked(sim: Any, head: str) -> None:
            sim.set_pull(self.pulls()[0]["number"], mergeable_state="blocked")

        result = self.to_gate(hold=blocked)
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_refused"].reason), reason)
        self.assertIn("github_blocked", reason)
        self.assertEqual((result.state["wait"], self.record()["waiting"]), ("BLOCKED", None))
        self.assertEqual(self.state()["wait"]["actor"], "owner")
        self.clock.advance(leases_module.DEFAULT_SECONDS + 1)
        self.assert_refused(NotContinued, lambda: self.engine(session=self.WAKE).continue_run(), "waits for the owner")
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))

    def test_an_approval_does_not_merge_while_github_still_reports_blocked(self) -> None:
        """R1: explaining "blocked" changes what the run waits for, never what the gate allows."""
        def held(sim: Any, head: str) -> None:
            sim.set_rules("main", required_approvals=1)
            sim.set_pull(self.pulls()[0]["number"], mergeable_state="blocked")

        result = self.to_gate(hold=held)
        self.assertEqual(result.state["wait"], "WAIT_EXTERNAL_REVIEW")
        self.approve()  # the gate reads the approval; "GitHub" was told to stay blocked
        result = self.note(self.engine().resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_refused"].reason), reason)
        self.assertIn("github_blocked", reason)
        self.assertNotIn("approval_required", reason)
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))

    def test_a_run_saved_at_the_earlier_stop_for_pending_checks_becomes_a_wait_for_checks(self) -> None:
        """P8-AC1: a run of schema 5 stood at "the merge gate cannot decide yet"; reloaded, it waits for checks."""
        self.hold_checks()
        path = self.root / "projects" / self.state()["project_id"] / "state.json"
        stored = before_schema_6(json.loads(path.read_text(encoding="utf-8")))
        stored["schema"] = 5
        observation = stored["wait"]["observation"]
        earlier = BLOCKS["gate_wait"]
        stored["wait"] = {**stored["wait"], "state": "BLOCKED", "next_step": earlier.recommendation,
                          "observation": earlier.reason + observation[len(BLOCKS["checks_wait"].reason):]}
        path.write_text(json.dumps(stored), encoding="utf-8")
        loaded = self.state()
        self.assertEqual((loaded["schema"], loaded["wait"]["state"], loaded["wait"]["actor"]), (9, "BLOCKED", "owner"))
        self.assertIsNone(loaded["execution"]["phases"]["P1"]["waiting"])
        # A wake-up reads the earlier stop again, as it always did, and records the wait in today's terms.
        woken = self.wake()
        self.assertEqual(woken.state["wait"], "WAIT_CHECKS")
        self.assertEqual((self.state()["wait"]["actor"], self.record()["waiting"]["kind"]), ("checks", "checks"))
        self.sim().set_check_runs(self.inputs["head_sha"], [{"name": "tests"}])
        self.assertEqual(self.wake().action["action"], "NONE")
        self.assertTrue(self.pulls()[0]["merged"])

    def test_in_manual_operation_the_wait_says_that_only_resume_reads_again(self) -> None:
        self.wakeups = "refuse"
        self.hold_checks()
        status = self.engine().status()
        self.assertIn(render.NO_WAKEUP, status.text)
        self.assertIn("Wake-ups: manual operation", status.text)
        self.assertNotIn(render.WAKEUP_AGREED, status.text)


class TargetChecksTest(MergeScenario):
    """P8-AC3: the checks of the target branch are read on the merge commit itself, before the phase is done.

    Fixture-based CI evidence: every result here is one the simulator was
    told to report. No hosted CI system ran, and nothing below shows how a
    hosted one behaves.
    """

    WAKE = "wake-up-session"
    GREEN = [{"name": "tests"}]
    RUNNING = [{"name": "tests", "status": "in_progress", "conclusion": None}]

    def merged(self, after: Any, **request: Any) -> engine_module.Result:
        """Phase P1 through its merge; right after it, ``after(sim, merge_sha)`` changes what "GitHub" reports."""
        real = Engine._merge

        def merge_then(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            self.merge_sha = self.git(self.origin, "rev-parse", "refs/heads/main").strip()
            after(self.sim(), self.merge_sha)
            return events

        with mock.patch.object(Engine, "_merge", merge_then):
            return self.to_gate(**request)

    def wake(self) -> Any:
        self.clock.advance(leases_module.DEFAULT_SECONDS + 1)
        return self.note(self.engine(session=self.WAKE).continue_run())

    def checked(self) -> dict[str, Any]:
        return self.events("post_merge_checked")[-1]["target_checks"]

    def assert_done_once(self) -> None:
        self.assertEqual(self.record()["stage"], "DONE")
        self.assertEqual(len(self.events("phase_done")), 1)
        self.assertEqual([entry["status"] for entry in self.merges()], ["done"])

    def test_a_green_result_of_the_merge_commit_is_recorded_and_the_phase_is_done_once(self) -> None:
        result = self.merged(lambda sim, sha: sim.set_check_runs(sha, self.GREEN))
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON))
        self.assertEqual(self.record()["merge"]["merge_sha"], self.merge_sha)
        self.assertEqual((self.checked()["outcome"], self.checked()["sha"]), ("success", self.merge_sha))
        self.assert_done_once()
        # Stepping, resuming and a wake-up change nothing about a finished phase.
        self.engine().step()
        self.engine().resume()
        self.assert_done_once()

    def test_an_outage_neither_ends_nor_restarts_the_wait_for_the_checks_of_the_target(self) -> None:
        """Review round 1 of P8, R5 and R7 (D-100): an unread service keeps the wait, and it is the service that acts."""
        result = self.merged(lambda sim, sha: sim.set_check_runs(sha, self.RUNNING))
        self.assertEqual(result.state["wait"], "WAIT_CHECKS")
        first = dict(self.record()["waiting"])
        self.assertEqual(first["kind"], "target_checks")
        self.clock.advance(3600)
        sim = self.sim()
        down = errors_module.GitHubError("the service did not answer", status=503)
        with mock.patch.object(type(sim), "list_check_runs", side_effect=down):
            result = self.note(self.engine(github=sim).resume())
        self.assertTrue(result.action["reason"].startswith(BLOCKS["post_merge_unknown"].reason), result.action["reason"])
        self.assertEqual(self.state()["wait"]["actor"], "service")
        self.assertIn("Acts next: GitHub", self.engine().status().text)
        self.assertEqual(self.record()["waiting"], first)
        self.clock.advance(3600)
        result = self.note(self.engine().resume())
        self.assertEqual(result.state["wait"], "WAIT_CHECKS")
        waiting = self.record()["waiting"]
        self.assertEqual((waiting["since"], waiting["deadline"], waiting["rechecks"]),
                         (first["since"], first["deadline"], first["rechecks"] + 1))
        self.assertEqual(self.events("phase_done"), [])

    def test_the_wait_for_the_checks_of_the_target_ends_at_its_deadline_while_github_does_not_answer(self) -> None:
        """Review round 2 of 0.1.4, N5: past its deadline a wait is the owner's, here as at the gate."""
        self.merged(lambda sim, sha: sim.set_check_runs(sha, self.RUNNING))
        first = dict(self.record()["waiting"])
        self.clock.advance(seconds_between(first["since"], first["deadline"]) + 60)
        sim = self.sim()
        down = errors_module.GitHubError("the service did not answer", status=503)
        with mock.patch.object(type(sim), "list_check_runs", side_effect=down):
            result = self.note(self.engine(github=sim).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["wait_expired"].reason), reason)
        for part in (first["deadline"], "could not be read"):
            self.assertIn(part, reason)
        # The wait keeps its end: the next look asks the owner and begins no new one (D-129).
        self.assertEqual(self.record()["waiting"]["deadline"], first["deadline"])
        self.assertEqual(self.events("phase_done"), [])

    def test_the_wait_for_the_checks_of_the_target_ends_at_its_deadline_whichever_read_fails(self) -> None:
        """Review rounds 3 and 4 of 0.1.4: nothing unread after the merge keeps an expired wait."""
        limited = errors_module.RateLimited("API rate limit exceeded", status=403, retry_after=120)

        def no_pull(sim: Any) -> Any:
            return mock.patch.object(type(sim), "get_pull", side_effect=limited)

        def no_merge_commit(sim: Any) -> Any:
            real = type(sim).get_pull
            return mock.patch.object(type(sim), "get_pull", autospec=True, side_effect=lambda hub, number: (
                dataclasses.replace(real(hub, number), merge_commit_sha=None)))

        def no_fetch(sim: Any) -> Any:
            return mock.patch.object(engine_module.workspace, "fetch_target",
                                     side_effect=errors_module.GitError("the target could not be fetched"))

        cases = (
            (no_pull, "API rate limit exceeded; GitHub asks to wait 120 s"),
            (no_merge_commit, "GitHub names no merge commit"),
            (no_fetch, "the target could not be fetched"),
        )
        for index, (unread, seen) in enumerate(cases):
            with self.subTest(unread=unread.__name__):
                if index:
                    self.setUp()
                self.merged(lambda sim, sha: sim.set_check_runs(sha, self.RUNNING))
                first = dict(self.record()["waiting"])
                sim = self.sim()
                with unread(sim):  # before the deadline: the wait stays as it is
                    result = self.note(self.engine(github=sim).resume())
                reason = result.action["reason"]
                self.assertTrue(reason.startswith(BLOCKS["post_merge_unknown"].reason), reason)
                self.assertIn(seen, reason)
                self.assertEqual(self.record()["waiting"], first)
                self.clock.advance(seconds_between(first["since"], first["deadline"]) + 60)
                with unread(sim):
                    result = self.note(self.engine(github=sim).resume())
                reason = result.action["reason"]
                self.assertTrue(reason.startswith(BLOCKS["wait_expired"].reason), reason)
                for part in (first["deadline"], seen):
                    self.assertIn(part, reason)
                # The wait keeps its end: the next look asks the owner and begins no new one (D-129).
                self.assertEqual(self.record()["waiting"]["deadline"], first["deadline"])
                self.assertEqual(self.events("phase_done"), [])

    def test_green_checks_of_the_pull_request_do_not_count_for_the_merge_commit(self) -> None:
        """Stale green: the head was green, the merge commit is another commit and fails."""
        failed = [{"name": "tests", "conclusion": "failure"}]
        result = self.merged(lambda sim, sha: sim.set_check_runs(sha, failed),
                             plan=two_phase_plan())
        head = self.inputs["head_sha"]
        self.assertNotEqual(head, self.merge_sha)
        self.sim().set_check_runs(head, self.GREEN)
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["target_checks_failed"].reason), reason)
        for part in (self.merge_sha[:7], "tests"):
            self.assertIn(part, reason)
        self.assertEqual((result.state["wait"], self.record()["stage"]), ("BLOCKED", "POST_MERGE"))
        self.assertNotIn("P2", self.state()["execution"]["phases"])  # the next phase does not start
        again = self.note(self.engine().resume())
        self.assertTrue(again.action["reason"].startswith(BLOCKS["target_checks_failed"].reason))
        self.assertEqual(self.events("phase_done"), [])

    def test_a_cancelled_check_stops_and_a_rerun_that_passes_advances_exactly_once(self) -> None:
        cancelled = [{"name": "tests", "conclusion": "cancelled"}]
        result = self.merged(lambda sim, sha: sim.set_check_runs(sha, cancelled))
        self.assertTrue(result.action["reason"].startswith(BLOCKS["target_checks_failed"].reason), result.action["reason"])
        # A wake-up leaves the stop to the owner.
        self.clock.advance(leases_module.DEFAULT_SECONDS + 1)
        self.assert_refused(NotContinued, lambda: self.engine(session=self.WAKE).continue_run(), "waits for the owner")
        # The check is run again on GitHub and passes: the owner's resume reads the merge commit again.
        self.sim().set_check_runs(self.merge_sha, self.GREEN)
        result = self.note(self.engine().resume())
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON))
        self.assert_done_once()
        self.engine().resume()
        self.assert_done_once()

    def test_running_checks_are_a_wait_that_a_restart_and_a_wake_up_take_up_again(self) -> None:
        result = self.merged(lambda sim, sha: sim.set_check_runs(sha, self.RUNNING))
        self.assertEqual((result.action["action"], result.state["wait"]), ("ESCALATE", "WAIT_CHECKS"))
        wait = self.state()["wait"]
        self.assertTrue(wait["observation"].startswith(BLOCKS["target_checks_wait"].reason), wait["observation"])
        self.assertIn(self.merge_sha[:7], wait["observation"])
        self.assertEqual((wait["actor"], wait["wake"]), ("checks", "none"))
        waiting = dict(self.record()["waiting"])
        self.assertEqual(waiting["kind"], "target_checks")
        self.assertEqual(seconds_between(waiting["since"], waiting["deadline"]), engine_module.CHECKS_WAIT_SECONDS)
        self.assertEqual((self.record()["stage"], self.events("phase_done")), ("POST_MERGE", []))
        # A new session, hours later, reads the same wait from the store.
        self.clock.advance(3 * 3600)
        again = self.note(self.engine(session="another-session").resume())
        self.assertEqual(again.state["wait"], "WAIT_CHECKS")
        self.assertEqual((self.record()["waiting"]["since"], self.record()["waiting"]["rechecks"]), (waiting["since"], 1))
        self.assertEqual(self.wake().state["wait"], "WAIT_CHECKS")
        self.sim().set_check_runs(self.merge_sha, self.GREEN)
        woken = self.wake()
        self.assertEqual((woken.action["action"], woken.action["reason"]), ("NONE", engine_module.DONE_REASON))
        self.assert_done_once()
        self.assertIsNone(self.record()["waiting"])
        self.assertEqual(self.state()["wakeups"]["observed"], 2)

    def test_a_wait_for_the_target_checks_that_ran_out_is_a_stop_for_the_owner(self) -> None:
        self.merged(lambda sim, sha: sim.set_check_runs(sha, self.RUNNING))
        deadline = self.record()["waiting"]["deadline"]
        self.clock.advance(engine_module.CHECKS_WAIT_SECONDS + 1)
        result = self.note(self.engine().resume())
        self.assertEqual(result.state["wait"], "NEEDS_OWNER")
        self.assertTrue(result.action["reason"].startswith(BLOCKS["target_unconfirmed"].reason), result.action["reason"])
        for part in ("the checks of the target branch", 'not finished: "tests"', deadline):
            self.assertIn(part, result.action["reason"])
        self.assertEqual((self.record()["stage"], self.events("phase_done")), ("POST_MERGE", []))

    def test_unreadable_results_stop_with_what_was_not_read(self) -> None:
        cases = {
            "the service did not answer": errors_module.GitHubError("the service did not answer", status=503),
            "API rate limit exceeded": errors_module.RateLimited("API rate limit exceeded", status=403, retry_after=120),
            "Resource not accessible": errors_module.Forbidden("Resource not accessible", status=403),
        }
        result = self.to_gate(hold=self.needs_approval)  # held at the gate: the merge comes with the next resume
        self.approve()
        sim = self.sim()
        failure = next(iter(cases.values()))
        real = type(sim).list_check_runs
        head = self.inputs["head_sha"]

        def unreadable(github: Any, sha: str) -> Any:
            if sha == head:
                return real(github, sha)
            raise self.failure

        self.failure = failure
        with mock.patch.object(type(sim), "list_check_runs", unreadable):
            result = self.note(self.engine(github=sim).resume())
            self.assertTrue(result.action["reason"].startswith(BLOCKS["post_merge_unknown"].reason), result.action["reason"])
            self.assertEqual((result.state["wait"], self.record()["stage"]), ("BLOCKED", "POST_MERGE"))
            for text, error in cases.items():
                with self.subTest(case=text):
                    self.failure = error
                    result = self.note(self.engine(github=sim).resume())
                    reason = result.action["reason"]
                    self.assertTrue(reason.startswith(BLOCKS["post_merge_unknown"].reason), reason)
                    self.assertIn(text, reason)
                    if isinstance(error, errors_module.RateLimited):
                        self.assertIn("GitHub asks to wait 120 s", reason)
                    self.assertEqual(self.events("phase_done"), [])
        # Once the results can be read, and there are none in a repository without workflows, the phase is done.
        result = self.note(self.engine().resume())
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON))
        self.assertEqual(self.checked()["outcome"], "no_ci")
        self.assert_done_once()

    def test_a_target_that_moved_on_does_not_change_which_commit_is_read(self) -> None:
        def move(sim: Any, sha: str) -> None:
            sim.set_check_runs(sha, self.RUNNING)
            self.tip = self.push_to_target({"notes.txt": "somebody else's commit\n"})
            sim.set_check_runs(self.tip, self.GREEN)  # green on the tip, running on the merge commit

        result = self.merged(move)
        self.assertNotEqual(self.tip, self.merge_sha)
        self.assertEqual(result.state["wait"], "WAIT_CHECKS")
        self.assertIn(self.merge_sha[:7], self.state()["wait"]["observation"])
        # Now the other way round: the tip fails, the merge commit is green.
        self.sim().set_check_runs(self.tip, [{"name": "tests", "conclusion": "failure"}])
        self.sim().set_check_runs(self.merge_sha, self.GREEN)
        result = self.note(self.engine().resume())
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON))
        self.assertEqual((self.checked()["outcome"], self.checked()["sha"]), ("success", self.merge_sha))
        self.assert_done_once()

    def test_nothing_reported_goes_on_by_default_and_says_so(self) -> None:
        def workflows(sim: Any, head: str) -> None:
            sim.set_automation(workflows=["ci.yml"])
            sim.set_check_runs(head, self.GREEN)

        # A merge into a branch with workflows may deploy and may cost build minutes: the owner allowed both.
        self.rights = ("push", "pull_request", "merge", "deploy", "paid")
        result = self.to_gate(hold=workflows)
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON))
        self.assertEqual(self.state()["request"]["target_checks"], "auto")
        self.assertEqual(self.checked()["outcome"], "not_reported")
        self.assert_done_once()

    def test_required_target_checks_wait_for_a_result_and_never_take_silence_for_one(self) -> None:
        result = self.to_gate(target_checks="required")
        self.assertEqual(self.state()["request"]["target_checks"], "required")
        self.assertEqual((result.action["action"], result.state["wait"]), ("ESCALATE", "WAIT_CHECKS"))
        wait = self.state()["wait"]
        self.assertTrue(wait["observation"].startswith(BLOCKS["target_checks_wait"].reason), wait["observation"])
        self.assertIn("no result was reported", wait["observation"])
        self.assertEqual((self.record()["stage"], self.record()["waiting"]["kind"]), ("POST_MERGE", "target_checks"))
        merge_sha = self.record()["merge"]["merge_sha"]
        self.sim().set_check_runs(merge_sha, self.GREEN)
        result = self.note(self.engine().resume())
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", engine_module.DONE_REASON))
        self.assertEqual(self.checked()["outcome"], "success")
        self.assert_done_once()

    def test_an_unknown_value_of_the_option_is_refused_before_anything_is_started(self) -> None:
        self.assert_refused(ValidationError, lambda: self.start(target_checks="sometimes"), "target_checks")
        self.assertFalse((self.root / "projects").exists())


class NewRunTest(MergeScenario):
    """P8-AC5: nothing of an earlier run reaches the next one: no right, no agreement, no wait, no count."""

    WAKE = "wake-up-session"

    def refused_wake(self, *parts: str) -> None:
        self.assert_refused(NotContinued, lambda: self.engine(session=self.WAKE).continue_run(), *parts)

    def test_the_next_run_has_none_of_the_agreement_the_waits_and_the_wake_ups_of_the_one_before(self) -> None:
        self.to_gate(hold=lambda sim, head: sim.set_check_runs(head, PENDING), target_checks="required")
        self.clock.advance(leases_module.DEFAULT_SECONDS + 1)
        self.note(self.engine(session=self.WAKE).continue_run())
        first = self.state()
        granted = {item["kind"] for item in first["grants"] if item["decision"] == "granted"}
        self.assertLessEqual({"background", "merge", "push"}, granted)
        self.assertEqual((first["wakeups"]["observed"], first["request"]["target_checks"]), (1, "required"))
        self.assertEqual((first["wait"]["state"], self.record()["waiting"]["kind"]), ("WAIT_CHECKS", "checks"))
        # The owner closes the run between two runs: a checkpoint. A wake-up then has nothing to continue.
        self.clock.advance(leases_module.DEFAULT_SECONDS + 1)
        self.assertEqual(self.engine().archive({"quote": "Close it, I start something else."}), first["project_id"])
        self.refused_wake("there is no active Gvidanto run", "(the last one was archived)")

        second = self.start("Rename greet to hello")
        state = self.state()
        self.assertNotEqual(state["project_id"], first["project_id"])
        self.assertEqual((state["questions"], state["grants"], state["agreed_checks"]), ([], [], []))
        self.assertEqual(state["wakeups"], {"observed": 0, "last_at": None, "complete": True})
        self.assertEqual(state["request"]["target_checks"], "auto")
        self.assertEqual((state["execution"]["phases"], state["limit"], state["pause_requested"]), ({}, None, False))
        self.assertNotIn("WAIT_CHECKS", json.dumps(state))
        # The agreement of the run before does not let a wake-up into this one, and it is asked again.
        self.clock.advance(leases_module.AGENT_SECONDS + 1)
        self.refused_wake("still being prepared with the owner", "/gvidanto:resume")
        asked = self.submit(self.note(self.engine().resume()), survey_payload(permissions=self.rights))
        self.assertLessEqual({"G-background", "G-merge", "G-push"},
                             {item["id"] for item in asked.action["inputs"]["questions"]})
        self.assertEqual(self.state()["grants"], [])
        # What the first run left on "GitHub" is as it was: its pull request is open and nothing was merged.
        self.assertEqual([(item["number"], item["merged"]) for item in self.pulls()], [(1, False)])
        self.assertEqual(self.first_parents(), [])
        # The record of the first run is kept as it stood, apart from the journal of its closing.
        kept = self.store().load(first["project_id"])
        self.assertEqual((kept["grants"], kept["wakeups"]), (first["grants"], first["wakeups"]))

    def test_a_right_that_ran_out_and_a_withdrawn_agreement_stop_their_action_and_nothing_else(self) -> None:
        """A grant with an end, and the owner's pause, are the two ways a permission is withdrawn inside a run."""
        self.to_gate(hold=lambda sim, head: sim.set_check_runs(head, PENDING))
        store, state = self.store(), self.state()
        for grant in state["grants"]:
            if grant["kind"] == "background":
                grant["expires_at"] = "2000-01-01T00:00:00Z"
        store.save(state, expected_revision=state["revision"])
        self.clock.advance(leases_module.DEFAULT_SECONDS + 1)
        before = self.state()
        self.refused_wake("the agreement to wake-ups", "ended", "/gvidanto:resume")
        self.assertEqual(self.state(), before)  # nothing was read again, nothing counted
        # The owner still continues the run: the other rights are as they were.
        self.sim().set_check_runs(self.inputs["head_sha"], [{"name": "tests"}])
        resumed = self.note(self.engine().resume())
        self.assertEqual(resumed.action["action"], "NONE")
        self.assertTrue(self.pulls()[0]["merged"])
        self.assertEqual(self.state()["wakeups"]["observed"], 0)


if __name__ == "__main__":
    unittest.main()


class MissingRightTest(MergeScenario):
    """A gate that lacks nothing but the owner's right names what the owner can do: no right is added to a run."""

    rights = ("push", "pull_request")

    def test_a_gate_that_lacks_only_the_right_names_the_two_ways_on(self) -> None:
        result = self.to_gate()
        self.assertEqual((result.action["action"], result.actor, result.state["wait"]), ("ESCALATE", "owner", "BLOCKED"))
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_right"].reason), reason)
        self.assertIn("right_missing", reason)
        wait = self.state()["wait"]
        self.assertEqual((wait["wake"], wait["actor"]), ("manual", "owner"))
        for part in ("never added to a run under way", "Merge the pull request yourself", "continue with resume",
                     "start a new one"):
            self.assertIn(part, wait["next_step"])
        self.assertEqual([item["code"] for item in self.events("blocked")][-1], "gate_right")
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))

    def test_the_owners_merge_after_that_stop_is_taken_over_by_resume(self) -> None:
        self.to_gate()
        merged = self.sim().merge_pull(1, sha=self.inputs["head_sha"], method="merge")
        result = self.note(self.engine().resume())
        record = self.record()
        self.assertEqual((record["stage"], record["merge"]["external"], record["merge"]["merge_sha"]),
                         ("DONE", True, merged.sha))
        self.assertEqual((result.state["wait"], self.merges()), ("DONE", []))

    def test_a_consent_to_deploy_that_was_never_given_is_not_answered_with_merge_it_yourself(self) -> None:
        """Review round 2 of P8, S3: a merge by hand deploys; it is no advice where nobody agreed to a deployment."""
        result = self.to_gate(hold=lambda sim, head: sim.set_automation(environments=["production"]))
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_refused"].reason), reason)
        for code in ("right_missing", "deploy_unapproved"):
            self.assertIn(code, reason)
        advice = self.state()["wait"]["next_step"]
        for part in ("never added to a run under way", "merge the pull request yourself"):
            self.assertNotIn(part, advice)
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))

    def test_a_check_that_passes_while_the_gate_waits_leaves_only_the_missing_right(self) -> None:
        """Review round 3 of P8, T3: the one more look is taken also when the run lacks the right to merge."""
        def required_check(sim: Any, head: str) -> None:
            sim.set_rules("main", required_checks=[{"context": "tests"}])
            sim.set_check_runs(head, [{"name": "tests", "status": "in_progress", "conclusion": None}])

        self.to_gate(hold=required_check)
        head = self.inputs["head_sha"]
        result = self.note(self.engine(
            wait_limit=240.0, sleep=lambda seconds: self.sim().set_check_runs(head, [{"name": "tests"}])
        ).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_right"].reason), reason)
        self.assertNotIn("github_blocked", reason)
        looks = [[refusal["code"] for refusal in item["refusals"]] for item in self.events("gate_checked")[-1:]]
        self.assertEqual(looks, [["right_missing"]])
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))

    def test_a_missing_consent_does_not_keep_a_blocked_that_is_gone(self) -> None:
        """Review of 0.1.4, finding 4: a consent the run lacks explains GitHub's state as little as a right."""
        def required_check(sim: Any, head: str) -> None:
            sim.set_rules("main", required_checks=[{"context": "tests"}])
            sim.set_check_runs(head, [{"name": "tests", "status": "in_progress", "conclusion": None}])
            sim.set_automation(environments=["production"])

        self.to_gate(hold=required_check)
        head = self.inputs["head_sha"]
        result = self.note(self.engine(
            wait_limit=240.0, sleep=lambda seconds: self.sim().set_check_runs(head, [{"name": "tests"}])
        ).resume())
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_refused"].reason), reason)
        self.assertNotIn("github_blocked", reason)
        looks = [sorted(refusal["code"] for refusal in item["refusals"]) for item in self.events("gate_checked")[-1:]]
        self.assertEqual(looks, [["deploy_unapproved", "right_missing"]])
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))

    def test_other_reasons_beside_the_right_stay_a_refused_gate_with_the_same_advice(self) -> None:
        result = self.to_gate(hold=self.needs_approval)
        reason = result.action["reason"]
        self.assertTrue(reason.startswith(BLOCKS["gate_refused"].reason), reason)
        for code in ("approval_required", "right_missing"):
            self.assertIn(code, reason)
        self.assertIn("never added to a run under way", self.state()["wait"]["next_step"])
        self.assertEqual(self.record()["waiting"], None)
