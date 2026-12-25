"""The journal of external writes and the lease of a run (P2-AC3, P2-AC4)."""

from __future__ import annotations

import copy
import unittest

import _support  # noqa: F401

from gvidanto import journal, lease, state
from gvidanto.errors import LeaseHeld, StateError

T0 = "2030-01-01T00:00:00Z"
T1 = "2030-01-01T00:05:00Z"
T2 = "2030-01-01T00:15:00Z"
T3 = "2030-01-01T00:30:00Z"
ONE = "session-0001"
TWO = "session-0002"
HEAD = "a" * 40


def fresh() -> dict:
    detection = {"mode": "GOAL", "stages": [], "evidence": [], "ambiguous_order": False}
    return state.new_state(project_id="reports-export", request_text="Add report export", mode="GOAL",
                           detection=detection, target="main", now=T0)


class JournalTest(unittest.TestCase):
    def setUp(self) -> None:
        self.state = fresh()
        self.key = journal.key_for("pull_request", "p1", "main")

    def intend(self, now: str = T0, **intent) -> dict:
        return journal.intend(self.state, self.key, kind="pull_request", phase_id="p1",
                              intent=intent or {"head": HEAD}, now=now)

    def test_the_key_is_the_same_on_every_attempt(self) -> None:
        self.assertEqual(self.key, "pull_request:p1:main")
        self.assertEqual(journal.key_for("pull_request", "p1", "main"), self.key)
        self.assertEqual(journal.key_for("push", "p1", HEAD), f"push:p1:{HEAD}")
        self.assertNotEqual(journal.key_for("comment", "p1", "review-1"), journal.key_for("comment", "p1", "review-2"))
        self.assertEqual(journal.key_for("merge", "p1", HEAD), f"merge:p1:{HEAD}")
        for kind, parts in (("deploy", ("p1",)), ("push", ()), ("push", ("a b",)), ("push", ("../x",)), ("push", ("",))):
            with self.subTest(kind=kind, parts=parts), self.assertRaises(ValueError):
                journal.key_for(kind, *parts)

    def test_the_intent_comes_first_and_the_state_stays_valid(self) -> None:
        entry = self.intend()
        self.assertEqual((entry["status"], entry["attempts"], entry["result"], entry["finished_at"]),
                         ("intended", 1, None, None))
        self.assertEqual(journal.open_operations(self.state), [entry])
        state.validate_state(self.state)
        with self.assertRaises(ValueError):
            journal.intend(self.state, "push:p1:x", kind="pull_request", phase_id="p1", intent={}, now=T0)

    def test_the_result_closes_the_entry(self) -> None:
        self.intend()
        entry = journal.complete(self.state, self.key, result={"number": 7, "head": HEAD}, now=T1)
        self.assertEqual((entry["status"], entry["result"], entry["finished_at"]), ("done", {"number": 7, "head": HEAD}, T1))
        self.assertEqual(journal.open_operations(self.state), [])
        state.validate_state(self.state)

    def test_a_done_entry_is_returned_as_it_is_and_nothing_is_sent_again(self) -> None:
        self.intend()
        journal.complete(self.state, self.key, result={"number": 7}, now=T1)
        before = copy.deepcopy(self.state)
        again = self.intend(now=T3, head="b" * 40)
        self.assertEqual((again["status"], again["result"], again["attempts"]), ("done", {"number": 7}, 1))
        self.assertEqual(self.state, before)

    def test_a_refused_write_may_be_tried_again_and_the_attempts_are_counted(self) -> None:
        self.intend()
        entry = journal.fail(self.state, self.key, error="Validation Failed", now=T1)
        self.assertEqual((entry["status"], entry["error"], entry["finished_at"]), ("failed", "Validation Failed", T1))
        self.assertEqual(journal.open_operations(self.state), [])
        state.validate_state(self.state)
        entry = self.intend(now=T2, head="b" * 40)
        self.assertEqual((entry["status"], entry["attempts"], entry["intent"], entry["error"], entry["intended_at"]),
                         ("intended", 2, {"head": "b" * 40}, None, T2))
        self.assertEqual(len(self.state["operations"]), 1)
        state.validate_state(self.state)

    def test_a_lost_answer_stays_open_until_it_is_looked_up(self) -> None:
        self.intend()
        entry = journal.lose(self.state, self.key, error="no answer within 60 seconds")
        self.assertEqual((entry["status"], entry["finished_at"]), ("unknown", None))
        self.assertEqual([item["key"] for item in journal.open_operations(self.state)], [self.key])
        state.validate_state(self.state)
        # What was found on the other side closes it, without a second write.
        journal.complete(self.state, self.key, result={"number": 7, "found": True}, now=T2)
        self.assertEqual(journal.open_operations(self.state), [])
        self.assertEqual(journal.find(self.state, self.key)["attempts"], 1)

    def test_a_result_without_an_intent_is_refused(self) -> None:
        for call in (
            lambda: journal.complete(self.state, self.key, result={}, now=T0),
            lambda: journal.fail(self.state, self.key, error="x", now=T0),
            lambda: journal.lose(self.state, self.key, error="x"),
        ):
            with self.assertRaises(StateError):
                call()
        self.assertEqual(self.state["operations"], [])
        self.assertIsNone(journal.find(self.state, self.key))

    def test_the_intent_and_the_result_are_copies(self) -> None:
        intent = {"head": HEAD}
        entry = journal.intend(self.state, self.key, kind="pull_request", phase_id="p1", intent=intent, now=T0)
        intent["head"] = "changed"
        self.assertEqual(entry["intent"], {"head": HEAD})
        result = {"number": 7}
        journal.complete(self.state, self.key, result=result, now=T1)
        result["number"] = 8
        self.assertEqual(journal.find(self.state, self.key)["result"], {"number": 7})


class LeaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.state = fresh()

    def test_the_first_manager_gets_generation_one(self) -> None:
        self.assertEqual((lease.holder(self.state, T0), lease.status(self.state, ONE, T0), lease.generation(self.state)),
                         (None, lease.FREE, 0))
        taken = lease.acquire(self.state, ONE, T0)
        self.assertEqual(taken, {"owner": ONE, "generation": 1, "acquired_at": T0, "renewed_at": T0, "expires_at": T2})
        self.assertEqual((lease.holder(self.state, T1), lease.status(self.state, ONE, T1), lease.status(self.state, TWO, T1)),
                         (ONE, lease.MINE, lease.OTHER))
        state.validate_state(self.state)

    def test_another_manager_is_refused_while_the_lease_is_in_force(self) -> None:
        lease.acquire(self.state, ONE, T0)
        before = copy.deepcopy(self.state)
        with self.assertRaises(LeaseHeld) as caught:
            lease.acquire(self.state, TWO, T1)
        self.assertEqual(self.state, before)
        self.assertEqual(caught.exception.code, "LEASE_HELD")
        self.assertEqual(caught.exception.detail, {"owner": ONE, "generation": 1, "expires_at": T2})

    def test_a_renewal_keeps_the_generation_and_moves_the_end(self) -> None:
        lease.acquire(self.state, ONE, T0)
        renewed = lease.acquire(self.state, ONE, T1)
        self.assertEqual((renewed["generation"], renewed["acquired_at"], renewed["renewed_at"], renewed["expires_at"]),
                         (1, T0, T1, "2030-01-01T00:20:00Z"))
        state.validate_state(self.state)

    def test_a_lease_ends_by_itself_and_the_next_holder_gets_a_higher_generation(self) -> None:
        lease.acquire(self.state, ONE, T0)
        self.assertEqual(lease.holder(self.state, "2030-01-01T00:14:59Z"), ONE)
        self.assertIsNone(lease.holder(self.state, T2))  # the end itself is already outside the lease
        taken = lease.acquire(self.state, TWO, T2)
        self.assertEqual((taken["owner"], taken["generation"], taken["acquired_at"]), (TWO, 2, T2))
        # The first manager comes back: it finds another holder, and its own lease is over.
        with self.assertRaises(LeaseHeld):
            lease.acquire(self.state, ONE, T2)
        with self.assertRaises(LeaseHeld) as caught:
            lease.confirm(self.state, ONE, 1, T2)
        self.assertEqual(caught.exception.detail["generation"], 2)
        self.assertEqual(caught.exception.detail["held_generation"], 1)

    def test_a_manager_that_lost_its_lease_and_took_it_again_holds_a_new_generation(self) -> None:
        lease.acquire(self.state, ONE, T0)
        again = lease.acquire(self.state, ONE, T3)  # its lease ended in between
        self.assertEqual(again["generation"], 2)
        lease.confirm(self.state, ONE, 2, T3)
        with self.assertRaises(LeaseHeld):
            lease.confirm(self.state, ONE, 1, T3)

    def test_a_release_frees_the_run_and_keeps_the_generation(self) -> None:
        lease.acquire(self.state, ONE, T0)
        self.assertFalse(lease.release(self.state, TWO, T1))
        self.assertEqual(lease.holder(self.state, T1), ONE)
        self.assertTrue(lease.release(self.state, ONE, T1))
        self.assertEqual((lease.holder(self.state, T1), lease.generation(self.state)), (None, 1))
        state.validate_state(self.state)
        self.assertFalse(lease.release(self.state, ONE, T1))
        self.assertEqual(lease.acquire(self.state, TWO, T1)["generation"], 2)

    def test_ending_a_lease_names_whose_it_was_and_fences_its_holder_out(self) -> None:
        self.assertIsNone(lease.end(self.state, T0))  # nobody holds it
        lease.acquire(self.state, ONE, T0)
        self.assertEqual(lease.end(self.state, T1), ONE)
        self.assertEqual((lease.holder(self.state, T1), lease.generation(self.state)), (None, 1))
        state.validate_state(self.state)
        self.assertIsNone(lease.end(self.state, T1))
        # The next manager gets a higher generation, and a write of the earlier holder is refused.
        self.assertEqual(lease.acquire(self.state, TWO, T1)["generation"], 2)
        with self.assertRaises(LeaseHeld):
            lease.confirm(self.state, ONE, 1, T1)
        # A lease that ran out by itself is not ended a second time.
        self.assertIsNone(lease.end(self.state, "2030-01-01T02:00:00Z"))
        self.assertEqual(self.state["lease"]["owner"], TWO)

    def test_confirm_checks_the_holder_the_generation_and_the_time(self) -> None:
        with self.assertRaises(LeaseHeld):
            lease.confirm(self.state, ONE, 1, T0)  # nobody holds it
        lease.acquire(self.state, ONE, T0)
        lease.confirm(self.state, ONE, 1, T1)
        for owner, generation, now in ((TWO, 1, T1), (ONE, 2, T1), (ONE, 1, T2)):
            with self.subTest(owner=owner, generation=generation, now=now), self.assertRaises(LeaseHeld):
                lease.confirm(self.state, owner, generation, now)

    def test_the_length_of_a_lease_and_the_name_of_a_manager_are_checked(self) -> None:
        self.assertEqual(lease.acquire(self.state, ONE, T0, seconds=60)["expires_at"], "2030-01-01T00:01:00Z")
        for seconds in (0, -5):
            with self.assertRaises(ValueError):
                lease.acquire(self.state, ONE, T0, seconds=seconds)
        for owner in ("", "short", "has space in it", "../../etc/passwd"):
            with self.subTest(owner=owner), self.assertRaises(ValueError):
                lease.acquire(fresh(), owner, T0)

    def test_a_time_that_cannot_be_read_is_not_in_favour_of_a_holder(self) -> None:
        lease.acquire(self.state, ONE, T0)
        self.assertIsNone(lease.holder(self.state, "not a time"))
        self.state["lease"]["expires_at"] = "soon"
        self.assertIsNone(lease.holder(self.state, T1))


if __name__ == "__main__":
    unittest.main()
