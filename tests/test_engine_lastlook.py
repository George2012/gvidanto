"""The last look before a merge, and rights that end while the run works (F02, F03)."""

from __future__ import annotations

import contextlib
import unittest
from typing import Any
from unittest import mock

import _support  # noqa: F401
from _engine_support import (  # noqa: F401 - setUpModule makes the shared sandbox
    APP, BYE, BYE_TEST, FakeSettings, MergeScenario, plan_payload, setUpModule, survey_payload,
)

from gvidanto import journal
from gvidanto.blocks import BLOCKS
from gvidanto.clock import shifted
from gvidanto.engine import Engine
from gvidanto.errors import StaleRevision, StateError, ValidationError
from gvidanto.store import LocalStore


DAY = 24 * 3600


class LongLeaseScenario(MergeScenario):
    """The clock jumps by a day inside one command: the lease has to last that long, so that only the right ends."""

    def engine(self, **options: Any) -> Engine:
        return super().engine(**{"lease_seconds": 30 * DAY, **options})


class LastLookTest(LongLeaseScenario):
    """What changes between the gate's decision and the request stops the request."""

    def changed_after_the_intent(self, change: Any, hold: Any = None, **request: Any) -> Any:
        """Phase P1 to its merge; ``change`` happens when the intent of the first merge was stored."""
        real, test, seen = LocalStore.save, self, []

        def save(store: LocalStore, state: dict[str, Any], **options: Any) -> dict[str, Any]:
            done = real(store, state, **options)
            if not seen and any(event.get("event") == "write_intended" and event["key"].startswith("merge:")
                                for event in options.get("events", ())):
                seen.append(True)
                change(test.sim(), test.inputs["head_sha"])
            return done

        with mock.patch.object(LocalStore, "save", save):
            result = self.to_gate(hold, **request)
        self.assertTrue(seen, "no merge was intended, so the test proves nothing")
        return result

    def assert_nothing_merged(self, result: Any, *parts: str) -> None:
        self.assertEqual(result.action["action"], "ESCALATE", result.action)
        for part in parts:
            self.assertIn(part, result.action["reason"])
        self.assertFalse(self.pulls()[0]["merged"])
        (entry,) = self.merges()
        self.assertEqual(entry["status"], journal.FAILED)
        self.assertIn("not sent", entry["error"])
        self.assertEqual(self.record()["merge"], None)

    def test_each_fact_that_changed_stops_the_request(self) -> None:
        number = 1
        cases: dict[str, Any] = {
            "ci_failure": lambda sim, head: sim.set_check_runs(head, [{"name": "optional", "conclusion": "failure"}]),
            "ci_pending": lambda sim, head: sim.set_check_runs(head, [{"name": "late", "status": "queued", "conclusion": None}]),
            "ci_required_missing": lambda sim, head: sim.set_rules("main", required_checks=[{"context": "tests"}]),
            "base_moved": lambda sim, head: self.move_the_base(),
            "head_moved": lambda sim, head: self.push_commit(),
            "approval_required": self.needs_approval,
            "changes_requested": lambda sim, head: sim.add_review(number, "CHANGES_REQUESTED", user="maria", commit_id=head),
            "merge_queue": lambda sim, head: sim.set_rules("main", merge_queue=True),
            "unknown_rule": lambda sim, head: sim.set_rules("main", unknown=["new_rule"]),
            "pr_draft": lambda sim, head: sim.set_pull(number, draft=True),
            "pr_closed": lambda sim, head: sim.set_pull(number, state="closed"),
            "conflict": lambda sim, head: sim.set_pull(number, mergeable=False),
            "pr_identity": lambda sim, head: sim.set_pull(number, author="stranger"),
            "deploy_unapproved": lambda sim, head: sim.set_automation(environments=["production"]),
            "merge method could be chosen": lambda sim, head: sim.set_repo(
                allow_squash_merge=False, allow_merge_commit=False, allow_rebase_merge=False),
        }
        #: What the run says when it goes on from the change itself (D-136, D-137).
        said = {"head_moved": "files the phase did not touch", "pr_closed": "closed without a merge"}
        self.settings = FakeSettings({"workflow.auto_update": False})  # the gate's own stop for a moved base
        for code, change in cases.items():
            with self.subTest(code=code):
                self.setUp()
                self.assert_nothing_merged(self.changed_after_the_intent(change), said.get(code, code))
                (event,) = self.events("merge_not_sent")
                self.assertIn("a fact changed since the gate decided" if "method" not in code else "merge method",
                              event["reason"])
                self.doCleanups()

    def test_a_base_that_moved_before_the_request_is_followed_and_reviewed_again(self) -> None:
        result = self.changed_after_the_intent(lambda sim, head: self.move_the_base())
        self.assertEqual((result.action["action"], self.record()["round"]), ("REVIEW", 2), result.action)
        self.assertFalse(self.pulls()[0]["merged"])
        self.assertEqual(self.merges()[0]["status"], journal.FAILED)

    def test_a_method_that_stopped_being_allowed_gives_way_to_another_one_only_through_the_gate(self) -> None:
        result = self.changed_after_the_intent(lambda sim, head: sim.set_repo(allow_squash_merge=False))
        self.assertEqual(result.action["action"], "NONE", result.action)
        self.assertEqual((self.record()["merge"]["method"], self.merges()[0]["attempts"]), ("merge", 2))
        self.assertEqual(len(self.events("gate_checked")), 2)

    def test_a_right_that_ends_before_the_request_stops_it(self) -> None:
        with ending("merge"):
            result = self.changed_after_the_intent(lambda sim, head: self.clock.advance(DAY))
        self.assert_nothing_merged(result, "right_expired")


@contextlib.contextmanager
def ending(*kinds: str, after: int = 6 * 3600) -> Any:
    """The rights ``kinds`` are given with an end, ``after`` seconds after the owner's answer."""
    real = Engine._on_answers

    def answers(engine: Engine, state: dict[str, Any], pending: Any, obj: Any, now: str) -> Any:
        events = real(engine, state, pending, obj, now)
        for grant in state["grants"]:
            if grant["kind"] in kinds and grant["decision"] == "granted":
                grant["expires_at"] = shifted(now, after)
        return events

    with mock.patch.object(Engine, "_on_answers", answers):
        yield


class EndingRightsTest(LongLeaseScenario):
    """F03: a right counts at the moment of the write, not at the moment the work began."""

    CODE = {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST}

    def to_code(self, permissions: Any = None) -> Any:
        asked = permissions or self.rights
        result = self.answer(self.submit(self.start(), survey_payload(permissions=asked)))
        return self.submit(self.submit(result, plan_payload(permissions=asked)), {})

    def assert_ended(self, result: Any, kind: str, stop: str = "right_ended") -> None:
        self.assertTrue(result.action["reason"].startswith(BLOCKS[stop].reason), result.action["reason"])
        self.assertEqual(list(result.action["inputs"]["renew_args"]), [kind])

    def renew(self, result: Any, kind: str, **payload: Any) -> Any:
        args = result.action["inputs"]["renew_args"][kind]
        self.assertEqual(args[:2], ["renew", kind])
        return self.note(self.engine().renew(kind, int(args[args.index("--revision") + 1]),
                                             {"quote": "Yes, go on with it, without an end.",
                                              "expires_at": "none", **payload}))

    def test_rights_that_end_during_the_checks_stop_the_push(self) -> None:
        real, test = Engine._verify, self

        def slow(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            test.clock.advance(DAY)
            return real(engine, state, pending, now)

        with ending("push"), mock.patch.object(Engine, "_verify", slow):
            result = self.implement(self.to_code(), self.CODE)
        self.assert_ended(result, "push")
        self.assertEqual([name for name in self.branches(self.origin) if name.startswith("gvidanto/")], [])
        self.assertEqual(self.state()["operations"], [])

    def test_a_right_that_ends_while_the_intent_is_stored_stops_the_write(self) -> None:
        """Each write asks for itself: the push is not made, or it is and no pull request follows."""
        for kind, key, statuses in (("push", "push:", ["failed"]), ("pull_request", "pull_request:", ["done", "failed"])):
            with self.subTest(kind=kind):
                self.setUp()
                real, test = Engine._before_send, self

                def late(engine: Engine, state: Any, at: str) -> None:
                    real(engine, state, at)
                    if at.startswith(key):
                        test.clock.advance(DAY)

                with ending(kind), mock.patch.object(Engine, "_before_send", late):
                    result = self.implement(self.to_code(), self.CODE)
                self.assert_ended(result, kind)
                self.assertEqual([entry["status"] for entry in self.state()["operations"]], statuses)
                self.assertEqual(self.pulls(), [])
                # The owner gives it again: the same step goes on, and nothing is made twice.
                result = self.renew(result, kind)
                self.assertEqual(result.action["action"], "REVIEW", result.action)
                self.assertEqual(len(self.pulls()), 1)
                self.assertEqual({entry["status"] for entry in self.state()["operations"]}, {"done"})
                self.doCleanups()

    def test_the_rights_to_deploy_and_to_paid_checks_end_like_every_other(self) -> None:
        signs = {"deploy": {"environments": ["production"]}, "paid": {"workflows": ["CI"]}}
        for kind, found in signs.items():
            with self.subTest(kind=kind):
                self.setUp()
                self.sim().set_automation(**found)
                real, test = Engine._last_look, self

                def slow(engine: Engine, *args: Any) -> Any:
                    looked = real(engine, *args)
                    test.clock.advance(DAY)
                    return looked

                def green(sim: Any, head: str) -> None:
                    sim.set_check_runs(head, [{"name": "tests"}])

                with ending(kind), mock.patch.object(Engine, "_last_look", slow):
                    result = self.to_gate(green)
                self.assert_ended(result, kind, "merge_right")
                self.assertFalse(self.pulls()[0]["merged"])
                self.assertEqual(self.merges()[0]["status"], "failed")
                result = self.renew(result, kind)
                self.assertTrue(self.pulls()[0]["merged"], result.action)
                self.doCleanups()

    def test_a_right_that_ends_while_the_gate_waits_for_checks_stops_the_merge(self) -> None:
        def green(seconds: float) -> None:
            self.clock.advance(DAY)
            self.sim().set_check_runs(self.inputs["head_sha"], [{"name": "tests"}])

        def running(sim: Any, head: str) -> None:
            sim.set_check_runs(head, [{"name": "tests", "status": "in_progress", "conclusion": None}])

        with ending("merge"):
            self.to_gate(running)
        result = self.note(self.engine(wait_limit=240.0, sleep=green).resume())
        self.assertIn("right_expired", result.action["reason"])
        self.assertEqual((self.pulls()[0]["merged"], self.merges()), (False, []))
        # Given again, the gate reads every fact anew: a base that moved meanwhile is not covered by it.
        moved = self.move_the_base()
        result = self.renew(result, "merge")
        self.assertEqual((result.action["action"], result.action["inputs"]["base_sha"]), ("REVIEW", moved))
        self.assertFalse(self.pulls()[0]["merged"])

    def test_a_new_end_is_read_as_people_write_it_and_stored_in_one_spelling(self) -> None:
        with ending("merge"):
            self.to_gate(self.needs_approval)
        self.clock.advance(DAY)
        result = self.note(self.engine().resume())
        for written, stored in (("2100-1-5T7:03Z", "2100-01-05T07:03:00Z"), ("2100-01-05 07:03 UTC", "2100-01-05T07:03:00Z"),
                                ("2100-01-05T01:03:00+02:00", "2100-01-04T23:03:00Z"), ("none", None)):
            with self.subTest(written):
                store = self.engine().store
                before = store.load(self.state()["project_id"])
                self.engine().renew("merge", before["revision"], {"quote": "go on", "expires_at": written})
                self.assertEqual(self.state()["grants"][-1]["expires_at"], stored)
                put_back = {**before, "revision": self.state()["revision"]}
                store.save(put_back, expected_revision=put_back["revision"])
        revision = self.state()["revision"]
        for written in ("2100-01-05T07:03:00", "2100-13-05T07:03:00Z", 7):  # no zone, no such month, no text
            with self.subTest(written):
                self.assert_refused(ValidationError, lambda: self.engine().renew(
                    "merge", revision, {"quote": "go on", "expires_at": written}))

    def test_a_renewal_is_kept_with_its_words_its_scope_and_its_end(self) -> None:
        with ending("merge"):
            self.to_gate(self.needs_approval)
        self.clock.advance(DAY)
        self.approve()
        result = self.note(self.engine().resume())
        self.assert_ended(result, "merge", "gate_right")
        before = self.state()["grants"]
        end = shifted(self.clock.now, 3600)
        result = self.renew(result, "merge", expires_at=end)
        self.assertEqual(result.action["action"], "NONE", result.action)
        grants = self.state()["grants"]
        self.assertEqual(grants[:-1], before)
        self.assertEqual(result.action["inputs"]["renewed_until"], end)
        old = next(item for item in before if item["kind"] == "merge")
        self.assertEqual({key: grants[-1][key] for key in ("kind", "decision", "scope", "quote", "expires_at")},
                         {"kind": "merge", "decision": "granted", "scope": old["scope"],
                          "quote": "Yes, go on with it, without an end.", "expires_at": end})
        (event,) = self.events("right_renewed")
        self.assertEqual((event["kind"], event["ended"], event["expires_at"]), ("merge", old["expires_at"], end))

    def test_what_is_no_renewal_is_refused_and_changes_nothing(self) -> None:
        with ending("merge"):
            result = self.to_gate(self.needs_approval)
        words, revision = {"quote": "yes", "expires_at": "none"}, self.state()["revision"]
        engine = self.engine
        self.assert_refused(StateError, lambda: engine().renew("merge", revision, words), "only a right that was given")
        self.clock.advance(DAY)
        cases: list[tuple[type[BaseException], Any]] = [
            (StateError, lambda: engine().renew("push", revision, words)),   # in force
            (StateError, lambda: engine().renew("paid", revision, words)),   # never asked about
            (StaleRevision, lambda: engine().renew("merge", revision - 1, words)),
            (ValidationError, lambda: engine().renew("release", revision, words)),
            (ValidationError, lambda: engine().renew("merge", "7", words)),
            (ValidationError, lambda: engine().renew("merge", revision, {})),
            (ValidationError, lambda: engine().renew("merge", revision, {"quote": " ", "expires_at": "none"})),
            (ValidationError, lambda: engine().renew("merge", revision, {"quote": "yes"})),  # until when?
            (ValidationError, lambda: engine().renew("merge", revision, {"quote": "yes", "expires_at": None})),
            (ValidationError, lambda: engine().renew("merge", revision, {**words, "scope": "all"})),
            (ValidationError, lambda: engine().renew("merge", revision, {**words, "expires_at": "2000-01-01T00:00:00Z"})),
            (ValidationError, lambda: engine().renew("merge", revision, {**words, "expires_at": "tomorrow"})),
        ]
        for error, call in cases:
            self.assert_refused(error, call)
        self.engine().pause()
        self.assert_refused(StateError, lambda: engine().renew("merge", self.state()["revision"], words), "is paused")
        self.assertEqual(result.action["action"], "ESCALATE")

    def test_a_refused_right_is_not_made_a_given_one(self) -> None:
        self.to_gate(self.needs_approval)
        state = self.state()
        for grant in state["grants"]:
            if grant["kind"] == "merge":
                grant["decision"] = "refused"
        self.store().save(state, expected_revision=state["revision"])
        self.clock.advance(DAY)
        self.assert_refused(StateError, lambda: self.engine().renew("merge", state["revision"], {"quote": "yes", "expires_at": "none"}),
                            "the owner refused it", "needs a new run")
        self.approve()
        result = self.note(self.engine().resume())
        self.assertNotIn("renew_args", result.action["inputs"])


if __name__ == "__main__":
    unittest.main()
