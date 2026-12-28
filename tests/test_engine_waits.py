"""When a run tries a usage limit again, and how it keeps its lease while the module works for long.

Every limit, reset and wake-up here is made by the test with a clock of its
own: no usage limit was reached, and no schedule started a session.
"""

from __future__ import annotations

import json
import sys
import time
import unittest
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable
from unittest import mock

from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    APP,
    BYE,
    BYE_TEST,
    FIXED_RULE,
    FakeSettings,
    MergeScenario,
    Scenario,
    plan_payload,
    report,
    setUpModule,
    survey_payload,
    write,
)

from gvidanto import grants, models, proc, render
from gvidanto import lease as leases_module
from gvidanto.clock import format_time, parse_time, shifted
from gvidanto.errors import LeaseHeld, NotContinued, StoreConflict
from gvidanto.state import is_granted

MINUTE, HOUR, DAY = 60, 3600, 86400
WAKE = "wake-up-session"
LOGIN = {"app.py": APP + BYE + "\n\ndef login(name, password):\n    return bool(name and password)\n",
         "tests/test_bye.py": BYE_TEST}


class StillClock:
    """A clock that moves only when a test moves it, so that a test can stand on an exact second."""

    def __init__(self, start: str = "2030-01-01T00:00:00Z") -> None:
        self.now = parse_time(start)

    def __call__(self) -> str:
        return format_time(self.now)

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)

    def at(self, moment: str, seconds: float = 0) -> None:
        self.now = parse_time(moment) + timedelta(seconds=seconds)


class Waits(MergeScenario):
    """Runs with the built-in waiting times, on a clock that stands still."""

    push = False
    settings: Any = None

    def setUp(self) -> None:
        super().setUp()
        self.clock = StillClock()

    def wake(self, session: str = WAKE) -> Any:
        return self.note(self.engine(session=session).continue_run())

    def not_yet(self, *parts: str, session: str = WAKE) -> None:
        self.assert_refused(NotContinued, lambda: self.engine(session=session).continue_run(), *parts)

    def recovery(self) -> dict[str, Any]:
        return self.state()["recovery"]

    def agreed_for(self, days: int) -> None:
        """The owner's agreement to wake-ups lasts ``days``, longer than its default."""
        store = self.store()
        state = store.load("demo-1")
        for item in state["grants"]:
            if item["kind"] == "background":
                item["expires_at"] = shifted(self.clock(), days * DAY)
        store.save(state, expected_revision=state["revision"])

    def next_try(self) -> str:
        found = self.engine().status().state["waiting"]["recovery"]["next_try_at"]
        self.assertIsNotNone(found)
        return found

    def implemented(self, result: Any, session: str = WAKE, model: str | None = None, text: str = BYE) -> Any:
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + text)
        return self.note(self.engine(session=session).submit(
            "IMPLEMENT", result.action["expected_revision"], json.dumps({"summary": "bye"}), model=model))


class UnknownResetTest(Waits):
    def test_the_intervals_then_every_five_hours_for_seven_days_then_the_owner(self) -> None:
        self.to_implement()
        self.agreed_for(30)
        began = self.clock()
        limited = self.note(self.engine().limit())
        self.assertIn("created from 2030-01-01 00:30 UTC (a waiting time and no reset time; a wake-up before it does "
                      "nothing), and after further waiting times until 2030-01-08 00:00 UTC", limited.text)
        self.assertEqual(limited.state["waiting"]["recovery"]["gives_up_at"], "2030-01-08T00:00:00Z")
        waited, tries = [], 0
        while self.state()["wait"]["state"] == "WAIT_LIMIT":
            before, again = self.clock(), self.next_try()
            waited.append(round((parse_time(again) - parse_time(before)).total_seconds() / MINUTE))
            self.clock.at(again, -1)
            self.not_yet("no reset time is known, and it is tried again from " + again, "a waiting time, not a reset")
            self.clock.advance(1)
            self.assertEqual(self.wake().action["action"], "IMPLEMENT")
            tries += 1
            self.assertEqual((self.recovery()["step"], self.recovery()["since"]), (tries, began))
            self.note(self.engine(session=WAKE).limit())  # no result came: the limit is still there
            self.assertLess(tries, 60)
        self.assertEqual(waited[:4], [30, 60, 90, 130])
        self.assertEqual(set(waited[4:]), {300})
        self.assertEqual(tries, models.most_tries(models.default_policy()["recovery"]))
        self.assertLessEqual(parse_time(self.clock()) - parse_time(began), timedelta(days=7))
        self.assertGreater(parse_time(self.clock()) - parse_time(began), timedelta(days=7, hours=-5))
        state = self.state()
        self.assertEqual((state["wait"]["state"], state["wait"]["actor"], state["recovery"]["exhausted"]),
                         ("NEEDS_OWNER", "owner", True))
        self.assertEqual(len(self.events("recovery_exhausted")), 1)
        status = self.engine().status()
        self.assertIn("only the owner continues now", status.text)
        self.assertIn(render.NO_WAKEUP, status.text)
        self.assertIn("The usage limit resets: unknown", status.text)
        self.assertIsNone(status.state["waiting"]["recovery"]["next_try_at"])
        self.assertEqual(status.state["waiting"]["condition"], "WAIT_LIMIT")
        self.clock.advance(DAY)
        self.not_yet("automatic recovery is used up for this wait", "only the owner continues")
        # The owner goes on, and a later limit starts from the first interval.
        self.assertEqual(self.note(self.engine().resume()).action["action"], "IMPLEMENT")
        self.assertEqual({key: self.recovery()[key] for key in ("step", "since", "exhausted", "attempts")},
                         {"step": 0, "since": None, "exhausted": False, "attempts": 0})

    def test_four_unknown_resets_with_a_success_after_each_all_wait_the_first_interval(self) -> None:
        """F16: one model, four separate events; before 0.5.0 the third one was the last ever tried."""
        result = self.to_implement()
        self.agreed_for(30)
        action = "IMPLEMENT"
        for event in range(4):
            with self.subTest(event=event):
                role = result.action["role"] if "role" in result.action else None
                self.assertIsNone(role)
                self.note(self.engine().limit(model="opus"))
                skip = self.recovery()["skipped"]["opus"]
                self.assertEqual((skip["tries"], skip["since"]), (0, self.clock()))
                self.clock.advance(30 * MINUTE - 1)
                self.assertNotEqual(self.step().action["inputs"]["model"], "opus")
                self.clock.advance(1)
                back = self.step()
                self.assertEqual((back.action["action"], back.action["inputs"]["model"]), (action, "opus"))
                review = self.implement(back, {"app.py": APP + BYE + f"# {event}\n"}, self.answers(back))
                self.assertEqual(review.action["action"], "REVIEW")
                self.assertNotIn("opus", self.recovery()["skipped"])
                self.assertEqual(self.events("model_recovered")[-1]["model"], "opus")
                if event == 3:
                    break
                self.clock.advance(MINUTE)
                result = self.submit(review, report(review.action["inputs"], "CHANGES_REQUESTED",
                                                    findings=[self.finding(event)]))
                while result.action["action"] != "IMPLEMENT":
                    self.fail(result.action)
        self.assertEqual([item["tries"] for item in self.events("model_skipped")], [0, 0, 0, 0])

    settings = FakeSettings({"limits.fix_rounds": 9, "review.max_rounds": 9})

    @staticmethod
    def finding(number: int) -> dict[str, Any]:
        return {"id": "R1", "severity": "major", "category": "defect", "blocking": True, "path": "app.py",
                "line": number + 1, "impact": f"case {number} is wrong", "reproduce": f"call it with {number}",
                "expected": f"case {number} works"}

    @staticmethod
    def answers(result: Any) -> dict[str, Any]:
        found = [{"id": item["id"], "resolution": "fixed"} for item in result.action["inputs"]["findings"]]
        return {"summary": "bye", "findings": found} if found else {"summary": "bye"}

    def test_a_result_of_another_model_leaves_the_row_of_the_limited_one(self) -> None:
        """The control of F16: only its own success ends the row of a model."""
        self.to_implement()
        self.agreed_for(30)
        for tries, minutes in enumerate((30, 60, 90)):
            self.note(self.engine().limit(model="opus"))
            self.assertEqual(self.recovery()["skipped"]["opus"]["tries"], tries)
            self.clock.advance(minutes * MINUTE)
            self.assertEqual(self.step().action["inputs"]["model"], "opus")
        self.note(self.engine().limit(model="opus"))
        result = self.implement(self.step(), {"app.py": APP + BYE})  # fable wrote it
        self.assertEqual(result.action["action"], "REVIEW")
        self.assertEqual(self.recovery()["skipped"]["opus"]["tries"], 3)
        self.assertEqual(self.events("model_recovered"), [])

    def test_a_shared_limit_starts_a_new_row_after_any_accepted_result(self) -> None:
        self.to_implement()
        self.agreed_for(30)
        for minutes in (30, 60):
            self.note(self.engine().limit(shared=True))
            self.clock.at(self.next_try(), -1)
            self.not_yet("no reset time is known")
            self.clock.advance(1)
            woken = self.wake()
        self.assertEqual((self.recovery()["step"], self.recovery()["attempts"]), (2, 2))
        self.implemented(woken, model="sonnet")
        self.assertEqual((self.recovery()["step"], self.recovery()["attempts"], self.recovery()["since"]), (0, 0, None))
        self.note(self.engine(session=WAKE).limit(shared=True))
        self.assertEqual(self.next_try(), shifted(self.clock(), 30 * MINUTE))

    def test_a_result_that_was_out_does_not_end_the_wait(self) -> None:
        """The result was made before the limit: the wait goes on, as the first of a new row."""
        result = self.to_implement()
        self.note(self.engine().limit())
        self.clock.advance(10 * MINUTE)
        done = self.implement(result, {"app.py": APP + BYE})
        self.assertEqual((done.action["action"], self.state()["wait"]["state"]), ("NONE", "WAIT_LIMIT"))
        self.not_yet("no reset time is known")
        self.clock.advance(20 * MINUTE)
        self.assertEqual(self.wake().action["action"], "REVIEW")

    def test_the_owner_can_choose_the_waiting_times(self) -> None:
        self.settings = FakeSettings({"recovery.intervals": [15], "recovery.long_interval_minutes": 1440,
                                      "recovery.max_wait_days": 1})
        self.to_implement()
        self.note(self.engine().limit())
        self.assertEqual(self.next_try(), "2030-01-01T00:15:00Z")
        self.clock.advance(15 * MINUTE)
        self.wake()
        self.note(self.engine(session=WAKE).limit())
        self.assertEqual(self.state()["wait"]["state"], "NEEDS_OWNER")  # the next one would be past the day

    def test_settings_saved_for_an_earlier_version_keep_the_one_waiting_time(self) -> None:
        self.settings = FakeSettings({**FIXED_RULE, "recovery.cooldown_minutes": 45})
        self.to_implement()
        self.note(self.engine().limit())
        self.assertIsNone(self.state()["policy"]["recovery"]["intervals"])
        self.assertEqual(self.next_try(), "2030-01-01T00:45:00Z")


class KnownResetTest(Waits):
    def test_four_known_resets_are_each_tried_two_minutes_after_the_time(self) -> None:
        self.to_implement()
        self.agreed_for(30)
        for event in range(4):
            until = shifted(self.clock(), 5 * HOUR)
            limited = self.note(self.engine().limit(until))
            self.assertIn("once the recorded time has passed by 2 minutes", limited.text)
            self.clock.at(until)
            self.not_yet("2 minutes after the reset time, as recorded")
            self.clock.advance(2 * MINUTE - 1)
            self.not_yet("2 minutes after the reset time, as recorded")
            self.clock.advance(1)
            self.assertEqual(self.wake().action["action"], "IMPLEMENT")
            self.assertEqual((self.recovery()["step"], self.recovery()["since"]), (0, None), event)
        self.assertEqual(self.events("recovery_exhausted"), [])

    def test_the_time_shown_is_the_recorded_reset_and_not_the_next_try(self) -> None:
        self.settings = FakeSettings({"models.strict": "opus"})
        self.to_implement()
        limited = self.note(self.engine().limit("2030-01-01T05:00:00Z", model="opus"))
        self.assertEqual(self.state()["limit"]["until"], "2030-01-01T05:00:00Z")
        self.assertIn("The usage limit resets: 2030-01-01 05:00 UTC (as recorded)", limited.text)
        self.assertEqual(self.next_try(), "2030-01-01T05:02:00Z")

    def test_a_reset_time_is_stored_as_utc_however_it_was_written(self) -> None:
        for given in ("2030-1-2T1:30+02:00", "2030-01-01T23:30:00Z", "2030-01-01 18:30 -05:00", "2030-01-01T23:30:00.5Z"):
            with self.subTest(given=given):
                self.setUp()
                self.to_implement()
                self.note(self.engine().limit(given))
                self.assertEqual(self.state()["limit"]["until"], "2030-01-01T23:30:00Z")
                self.engine().limit(given)
                self.assertEqual(len(self.events("limit_recorded")), 1)  # the same record, however it is spelled


class ExactSecondTest(Waits):
    """F43: whether something may be tried, and whether a record of it is news, change at the same second."""

    def test_a_wake_up_and_the_same_record_again(self) -> None:
        for offset, due in ((-1, False), (0, True), (1, True)):
            with self.subTest(offset=offset):
                self.setUp()
                self.to_implement()
                self.note(self.engine().limit())
                self.clock.at("2030-01-01T00:30:00Z", offset)
                recorded = len(self.events("limit_recorded"))
                if due:
                    # Still limited, said at the moment it could be tried: the next interval counts from now.
                    self.note(self.engine().limit())
                    self.assertEqual(self.next_try(), shifted(self.clock(), 60 * MINUTE))
                else:
                    self.engine().limit()
                    self.assertEqual(self.next_try(), "2030-01-01T00:30:00Z")
                self.assertEqual(len(self.events("limit_recorded")) - recorded, int(due))
                self.setUp()
                self.to_implement()
                self.note(self.engine().limit())
                self.clock.at("2030-01-01T00:30:00Z", offset)
                self.assertEqual(self.wake().action["action"], "IMPLEMENT") if due else self.not_yet("tried again from")

    def test_a_model_that_comes_back_and_the_same_record_again(self) -> None:
        for offset, due in ((-1, False), (0, True), (1, True)):
            with self.subTest(offset=offset):
                self.setUp()
                self.to_implement()
                self.note(self.engine().limit(model="opus"))
                self.clock.at("2030-01-01T00:30:00Z", offset)
                self.assertEqual(self.step().action["inputs"]["model"], "opus" if due else "fable")
                self.note(self.engine().limit(model="opus"))
                self.assertEqual(len(self.events("model_skipped")), 2 if due else 1)
                self.assertEqual(self.recovery()["skipped"]["opus"]["tries"], int(due))

    def test_the_session_that_goes_on_by_itself_waits_for_a_model_to_the_same_second(self) -> None:
        for offset, due in ((-1, False), (0, True), (1, True)):
            with self.subTest(offset=offset):
                self.setUp()
                self.settings = FakeSettings({"roles.implementer": ["opus"]})
                self.to_implement()
                self.clock.advance(leases_module.AGENT_SECONDS)
                self.note(self.engine(session=WAKE).step())
                self.engine().limit(model="opus")
                again = self.next_try()
                store = self.store()
                state = store.load("demo-1")
                state["limit"].update(source="hook", session=WAKE, scope="unknown")
                store.save(state, expected_revision=state["revision"])
                self.clock.at(again, offset)
                result = self.note(self.engine(session=WAKE).step())
                self.assertEqual(result.action["action"], "IMPLEMENT" if due else "NONE")
                self.assertEqual(len(self.events("limit_recovered")), int(due))

    def test_an_action_that_is_overdue_and_a_lease_that_ended(self) -> None:
        for offset, over in ((-1, False), (0, True), (1, True)):
            with self.subTest(offset=offset):
                self.setUp()
                self.to_implement()
                issued = self.state()["issued"]
                self.clock.at(issued["deadline"], offset)
                self.assertEqual("the run is idle" in self.engine().status().text, over)
                self.step()
                self.step()  # and only once
                self.assertEqual(self.state()["issued"]["count"], 1 + over)
                self.setUp()
                self.to_implement()
                self.clock.at(self.state()["lease"]["expires_at"], offset)
                if over:
                    self.wake()
                else:
                    self.not_yet("another session holds the run")

    def test_a_right_ends_at_its_second_everywhere(self) -> None:
        self.to_implement()
        state = self.state()
        for item in state["grants"]:
            item["expires_at"] = "2030-01-02T00:00:00Z"
        for now, alive in (("2030-01-01T23:59:59Z", True), ("2030-01-02T00:00:00Z", False),
                           ("2030-01-02T00:00:01Z", False)):
            self.assertEqual(is_granted(state, "background", now=now), alive)
            self.assertEqual(grants.permit(state, "background", repo=None, branch="main", now=now).ok, alive)
            self.assertEqual("the agreement to wake-ups ended" in str(render.manual_recovery(state, now)), not alive)


class PendingPassTest(Waits):
    push = True

    def test_the_second_review_of_a_round_goes_on_exactly_once(self) -> None:
        """Pass 2 is out when the limit comes: two wake-ups, one issue again, one accepted result."""
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        result = self.submit(self.implement(result, LOGIN), report(self.pass_inputs(1), "PASS"))
        self.assertEqual((result.action["action"], result.action["inputs"]["pass"]), ("REVIEW", 2))
        out = result.action
        self.note(self.engine().limit())
        self.clock.at(self.next_try())
        first = self.engine(session="wake-up-one")
        real, raced = first.store.save, []

        def save(*args: Any, **options: Any) -> Any:
            if not raced:
                raced.append(True)
                self.note(self.engine(session="wake-up-two").continue_run())
            return real(*args, **options)

        first.store.save = save  # type: ignore[method-assign]
        with self.assertRaises(NotContinued):
            first.continue_run()
        self.assertEqual((len(self.events("limit_recovered")), len(self.events("continued"))), (1, 1))
        self.assertEqual(self.state()["lease"]["owner"], "wake-up-two")
        self.not_yet("another session holds the run", session="wake-up-three")
        again = self.note(self.engine(session="wake-up-two").step())
        self.assertEqual((again.action["inputs"]["action_id"], again.action["inputs"]["pass"]),
                         (out["inputs"]["action_id"], 2))
        text = json.dumps(report(again.action["inputs"], "PASS"))
        done = self.note(self.engine(session="wake-up-two").submit("REVIEW", again.action["expected_revision"], text))
        self.assertNotEqual(done.action["action"], "REVIEW")
        self.assertEqual([item["pass"] for item in self.record()["reviews"]], [1, 2])
        self.assertEqual(len(self.pulls()), 1)
        with self.assertRaises(Exception):
            self.engine(session="wake-up-two").submit("REVIEW", again.action["expected_revision"], text)
        self.assertEqual(len(self.record()["reviews"]), 2)

    def pass_inputs(self, number: int) -> dict[str, Any]:
        inputs = self.step().action["inputs"]
        self.assertEqual((inputs["pass"], inputs["passes"]), (number, 2))
        return inputs


#: A check that runs for more than a second.
SLOW = {"id": "slow", "title": "A long check",
        "argv": [sys.executable, "-c", "import time; time.sleep(1.5); print('Ran 1 test')"]}


class LongWorkTest(MergeScenario):
    """F23: the lease is kept while the module runs checks that last longer than it."""

    push = False
    settings = FakeSettings(FIXED_RULE)

    def setUp(self) -> None:
        super().setUp()
        self.clock = StillClock()
        beat = mock.patch.object(proc, "BEAT_SECONDS", 0.05)
        beat.start()
        self.addCleanup(beat.stop)

    def beating(self, minutes: float, then: Callable[[dict[str, Any]], None] | None = None,
                before: Callable[[], None] | None = None, **options: Any) -> Any:
        """An engine for which ``minutes`` pass between two beats of what it runs."""
        engine = self.engine(**options)
        renew, first = engine._renew, [before]

        def beat(state: dict[str, Any], saved: dict[str, Any]) -> None:
            self.clock.advance(minutes * MINUTE)
            act = first.pop() if first else None
            if act is not None:
                act()
            renew(state, saved)
            if then is not None:
                then(state)

        engine._renew = beat  # type: ignore[method-assign]
        return engine

    def prepared(self, **request: Any) -> Any:
        result = self.answer(self.submit(self.start(**request), survey_payload(checks=[SLOW])))
        result = self.submit(self.submit(result, plan_payload(checks=[SLOW])), {})
        self.assertEqual(result.action["action"], "IMPLEMENT", result.action)
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        return result

    def test_one_check_longer_than_the_lease_keeps_it_and_nobody_gets_in(self) -> None:
        result = self.prepared()
        began, refused, ends = self.clock.now, [], []
        self.clock.advance(leases_module.AGENT_SECONDS)  # the lease of the manager before is over

        def watched(state: dict[str, Any]) -> None:
            ends.append(self.state()["lease"]["expires_at"])
            with self.assertRaises(LeaseHeld):
                self.engine(session="session-two").step()
            refused.append(True)

        engine = self.beating(8, watched, session="session-one")
        done = self.note(engine.submit("IMPLEMENT", result.action["expected_revision"], json.dumps({"summary": "x"})))
        self.assertEqual(done.action["action"], "REVIEW", done.action)
        self.assertGreater(self.clock.now - began, timedelta(seconds=leases_module.AGENT_SECONDS + 900))
        self.assertGreater(len(set(ends)), 2)
        self.assertEqual(ends, sorted(ends))
        self.assertTrue(refused)
        state = self.state()
        self.assertEqual((state["lease"]["owner"], len(self.events("verified"))), ("session-one", 1))
        self.assertEqual(len({item["generation"] for item in self.events("lease_taken")
                              if item["owner"] == "session-one"}), 1)
        self.assertGreater(state["lease"]["expires_at"], self.clock())  # counted from the end of the work

    def stopped_by(self, act: Callable[[], None]) -> tuple[Any, float]:
        result = self.prepared()
        engine = self.beating(10, before=act, session="session-one")
        self.clock.advance(leases_module.AGENT_SECONDS)
        begun = time.monotonic()
        try:
            found: Any = engine.submit("IMPLEMENT", result.action["expected_revision"], json.dumps({"summary": "x"}))
        except (LeaseHeld, StoreConflict) as error:
            found = error
        return found, time.monotonic() - begun

    def test_a_pause_during_a_check_stops_it_and_stays(self) -> None:
        found, _ = self.stopped_by(lambda: self.engine(session="owner-shell").pause() and None)
        self.assertEqual((found.action["action"], self.state()["pause_requested"]), ("NONE", True))
        self.assertEqual((self.events("verified"), self.record()["stage"]), ([], "VERIFY"))
        # The check is made again after the pause, on the same commit.
        done = self.note(self.engine(session="session-one").resume())
        self.assertEqual((done.action["action"], len(self.events("verified"))), ("REVIEW", 1))

    def test_a_manager_that_lost_the_run_during_a_check_saves_nothing(self) -> None:
        def taken() -> None:
            self.clock.advance(leases_module.AGENT_SECONDS)
            self.note(self.engine(session="session-two").step())

        found, _ = self.stopped_by(taken)
        self.assertIsInstance(found, LeaseHeld)
        state = self.state()
        self.assertEqual(state["lease"]["owner"], "session-two")
        self.assertEqual(len(self.events("verified")), 1)  # the one of the manager that holds the run

    def test_a_stale_generation_is_refused_also_at_the_right_revision(self) -> None:
        self.to_implement()
        store = self.store()
        stale = store.load("demo-1")
        fresh = store.load("demo-1")
        fresh["lease"]["generation"] += 1
        fresh["lease"]["owner"] = "session-two"
        store.save(fresh, expected_revision=fresh["revision"])
        stale["revision"] = fresh["revision"]
        before = self.projects()
        with self.assertRaises(StoreConflict) as caught:
            store.save(stale, expected_revision=fresh["revision"])
        self.assertIn("another manager took the run", str(caught.exception))
        self.assertEqual(self.projects(), before)

    def test_the_result_of_an_agent_stays_acceptable_when_its_check_was_interrupted(self) -> None:
        """A blocked Implementer: the module looks at the base itself, and the process dies in the middle."""
        with self.assertRaises(KeyboardInterrupt):
            self.blocked(dies=True)
        self.assertEqual(self.state()["execution"]["phases"]["P1"]["stage"], "FIX")
        done = self.blocked_again()
        self.assertEqual(done.action["action"], "ESCALATE", done.action)

    def blocked(self, *, dies: bool) -> Any:
        failing = {**SLOW, "argv": [sys.executable, "-c", "import time; time.sleep(1.0); raise SystemExit(1)"]}
        result = self.answer(self.submit(self.start(), survey_payload(checks=[failing])))
        result = self.submit(self.submit(result, plan_payload(checks=[failing])), {})
        result = self.implement(result, {"app.py": APP + BYE})
        self.assertEqual(result.action["inputs"]["kind"], "fix")
        self.out = result.action["expected_revision"]
        self.clock.advance(leases_module.AGENT_SECONDS - 400)
        count: list[int] = []

        def later(state: dict[str, Any]) -> None:
            count.append(state["revision"])
            if dies and len(count) > 2:
                raise KeyboardInterrupt

        return self.beating(8, later).submit("IMPLEMENT", self.out, self.PAYLOAD)

    PAYLOAD = json.dumps({"summary": "x", "blocked": {"reason": "the check fails already", "needs": None}})

    def blocked_again(self) -> Any:
        self.assertGreater(self.state()["revision"], self.out)  # the lease was saved in between
        return self.note(self.engine().submit("IMPLEMENT", self.out, self.PAYLOAD))


class LongWorkOnABranchTest(LongWorkTest):
    """The same on a service branch, where every save is a commit: the lease is saved at its half, not more often."""

    push = True

    def prepared(self, **request: Any) -> Any:
        return super().prepared(store="branch", **request)

    def store(self) -> Any:
        return self.engine().store

    def test_a_stale_generation_is_refused_also_at_the_right_revision(self) -> None:
        self.skipTest("the comparison is the one of the local store")

    def test_the_result_of_an_agent_stays_acceptable_when_its_check_was_interrupted(self) -> None:
        self.skipTest("the comparison is the one of the local store")

    def test_a_short_check_saves_no_extra_commit(self) -> None:
        result = self.prepared()
        before = int(self.git(self.origin, "rev-list", "--count", "gvidanto/_state/main"))
        saves = []
        engine = self.engine()
        engine._renew = (lambda real: lambda state, saved: saves.append(state["revision"]) or real(state, saved))(
            engine._renew)
        done = engine.submit("IMPLEMENT", result.action["expected_revision"], json.dumps({"summary": "x"}))
        self.assertEqual(done.action["action"], "REVIEW")
        self.assertTrue(saves)
        after = int(self.git(self.origin, "rev-list", "--count", "gvidanto/_state/main"))
        with self.subTest("no commit was made for the lease alone"):
            kinds = self.git(self.origin, "log", "--format=%s", "-n", str(after - before), "gvidanto/_state/main")
            self.assertEqual(len(kinds.splitlines()), after - before)
        self.assertEqual(len(set(saves)), 1)


if __name__ == "__main__":
    unittest.main()
