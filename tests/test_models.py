"""The model policy as pure rules: which model a role is given, and when a passed-over model is tried again."""

from __future__ import annotations

import copy
import unittest

import _support  # noqa: F401

from gvidanto import models
from gvidanto.clock import seconds_between, shifted
from gvidanto.errors import ValidationError

T0 = "2030-01-01T00:00:00Z"
T30 = "2030-01-01T00:30:00Z"
T60 = "2030-01-01T01:00:00Z"
T61 = "2030-01-01T01:01:00Z"
T5H = "2030-01-01T05:00:00Z"
T6H = "2030-01-01T06:00:00Z"


def policy(**changes) -> dict:
    """The built-in policy with what a test changes: ``mode``, ``priority``, ``return_preferred``, roles, recovery."""
    found = models.default_policy()
    # The rule of a run of 0.4.0, unless a test names the waiting times (``WaitingTimesTest``).
    found["recovery"].update(intervals=None, reset_margin_minutes=0)
    for key in ("mode", "priority", "return_preferred"):
        if key in changes:
            found["models"][key] = changes.pop(key)
    for key in ("auto", "max_attempts", "cooldown_minutes", "intervals", "long_interval_minutes", "max_wait_days",
                "reset_margin_minutes"):
        if key in changes:
            found["recovery"][key] = changes.pop(key)
    found["roles"].update(changes)
    return found


def recovery(**skipped) -> dict:
    """An empty runtime record with models passed over: ``name=(reason, at, until, tries)``."""
    found = models.new_recovery()
    for name, (reason, at, until, tries) in skipped.items():
        found["skipped"][name] = {"reason": reason, "at": at, "until": until, "tries": tries, "resets": 0,
                                              "began": 0, "regular": None, "waited": 0}
    return found


class VocabularyTest(unittest.TestCase):
    def test_the_documented_lists(self) -> None:
        self.assertEqual(models.ALIASES, ("fable", "opus", "sonnet", "haiku"))
        self.assertEqual(models.BUILTIN_PRIORITY, ("fable", "opus", "sonnet"))  # haiku only when the owner names it
        self.assertEqual(models.MODES, ("auto", "strict", "custom"))
        self.assertEqual(models.ROLES, ("manager", "planner", "implementer", "reviewer", "expert"))
        self.assertEqual(models.SKIP_REASONS, ("limit", "unavailable", "paid"))
        self.assertEqual(models.LIMIT_SCOPES, ("unknown", "shared", "model"))
        self.assertEqual(models.LIMIT_SOURCES, ("owner", "hook"))
        self.assertEqual(models.RECOVERY_DEFAULTS, {
            "auto": True, "max_attempts": 3, "cooldown_minutes": 60, "intervals": [30, 60, 90, 130],
            "long_interval_minutes": 300, "max_wait_days": 7, "reset_margin_minutes": 2})
        self.assertEqual(models.RECOVERY_BOUNDS, {
            "max_attempts": (1, 10), "cooldown_minutes": (15, 1440), "long_interval_minutes": (15, 1440),
            "max_wait_days": (1, 14), "reset_margin_minutes": (0, 60)})

    def test_the_default_policy_and_the_empty_record_are_valid_and_fresh(self) -> None:
        first, second = models.default_policy(), models.default_policy()
        self.assertEqual(models.policy_problems(first), [])
        self.assertEqual(first["models"], {"mode": "auto", "priority": ["fable", "opus", "sonnet"],
                                           "return_preferred": True})
        self.assertEqual(first["roles"], {
            "manager": ["opus", "sonnet", "fable"], "planner": ["fable", "opus", "sonnet"],
            "implementer": ["opus", "fable", "sonnet"], "reviewer": ["fable", "opus", "sonnet"],
            "expert": ["fable", "opus", "sonnet"],
        })
        self.assertEqual(first["review"], {
            "routing": "adaptive", "prefer_different": True, "second_pass": True, "max_rounds": 4, "minor_rounds": 2,
            "suggestions": "report", "style": "ignore",
            "tiers": {"simple": ["sonnet", "opus", "fable"], "normal": ["opus", "fable", "sonnet"],
                      "complex": ["fable", "opus", "sonnet"], "sensitive": ["fable", "opus", "sonnet"]},
            "basis": {name: "default" for name in ("simple", "normal", "complex", "sensitive")},
        })
        for order in (*models.ROLE_DEFAULTS.values(), *models.TIER_DEFAULTS.values()):
            self.assertEqual(sorted(order), ["fable", "opus", "sonnet"])  # haiku only when the owner names it
        first["roles"]["reviewer"].append("haiku")
        first["review"]["tiers"]["simple"].clear()
        first["review"]["basis"]["simple"] = "owner"
        first["models"]["priority"].append("haiku")
        first["recovery"]["auto"] = False
        self.assertEqual(second, models.default_policy())  # no shared list or object
        record = models.new_recovery()
        self.assertEqual(models.recovery_problems(record), [])
        record["skipped"]["opus"] = {}
        self.assertEqual(models.new_recovery()["skipped"], {})

    def test_parse_models(self) -> None:
        self.assertEqual(models.parse_models("Fable, opus ,SONNET"), ["fable", "opus", "sonnet"])
        self.assertEqual(models.parse_models(["opus", "opus", "haiku"]), ["opus", "haiku"])  # in order, once each
        self.assertEqual(models.parse_models(("sonnet",)), ["sonnet"])
        for bad in ("", " , ", "gpt", "opus,", ["opus", 3], [], None, 7, {"opus": 1}, "opus;sonnet"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError) as caught:
                    models.parse_models(bad, where="request.model_priority")
                self.assertTrue(caught.exception.problems[0].startswith("request.model_priority:"))

    def test_family_of(self) -> None:
        cases = {
            "claude-opus-5-6": "opus", "opus[1m]": "opus", "Claude-Fable-5-2": "fable", "sonnet": "sonnet",
            "claude-haiku-5-5": "haiku", "gpt-9": "other", "default": "other",
        }
        for identifier, family in cases.items():
            self.assertEqual(models.family_of(identifier), family, identifier)
        for nothing in (None, "", "   ", 5, ["opus"]):
            self.assertIsNone(models.family_of(nothing))


class PriorityTest(unittest.TestCase):
    def test_a_role_uses_its_own_list_else_the_order_of_the_run(self) -> None:
        # What the settings store for an order of the owner: a role without a list of its own has none.
        chosen = policy(mode="custom", priority=["opus", "sonnet"], reviewer=["fable", "opus"], implementer=None,
                        manager=None)
        self.assertEqual(models.effective_priority(chosen, "reviewer"), ["fable", "opus"])
        self.assertEqual(models.effective_priority(chosen, "implementer"), ["opus", "sonnet"])
        self.assertEqual(models.effective_priority(chosen, "manager"), ["opus", "sonnet"])

    def test_the_built_in_orders_of_the_roles(self) -> None:
        for role, first in (("manager", "opus"), ("planner", "fable"), ("implementer", "opus"), ("reviewer", "fable"),
                            ("expert", "fable")):
            self.assertEqual(models.choose(policy(), models.new_recovery(), role, T0)["model"], first, role)

    def test_an_order_for_one_action_takes_the_place_of_the_role_s(self) -> None:
        """A review has an order by the risk of its change; what is passed over counts for it all the same."""
        chosen, order = policy(), ["sonnet", "opus", "fable"]
        self.assertEqual(models.choose(chosen, recovery(), "reviewer", T0, order=order),
                         {"model": "sonnet", "fallbacks": ["opus", "fable"], "preferred": "sonnet",
                          "reason": "preferred"})
        record = recovery(sonnet=("limit", T0, T5H, 0), opus=("paid", T0, None, 0))
        self.assertEqual(models.eligible(chosen, record, "reviewer", T30, order=order), ["fable"])
        self.assertEqual(models.choose(chosen, record, "reviewer", T30, order=order),
                         {"model": "fable", "fallbacks": [], "preferred": "sonnet", "reason": "fallback"})
        self.assertEqual(models.eligible(chosen, record, "reviewer", T5H, order=order), ["sonnet", "fable"])
        gone = recovery(sonnet=("limit", T0, T5H, 0))
        self.assertEqual(models.next_eligible_at(chosen, gone, "reviewer", T30, order=["sonnet"]), T5H)
        self.assertEqual(models.retry(chosen, gone, "reviewer", order=["sonnet"]), ("reset", T5H))
        self.assertEqual(models.retry(chosen, recovery(opus=("paid", T0, None, 0)), "reviewer", order=["opus"]),
                         ("paid", None))
        stays = policy(return_preferred=False)
        self.assertEqual(models.eligible(stays, gone, "reviewer", T6H, order=order), ["opus", "fable"])
        self.assertEqual(models.retry(stays, gone, "reviewer", order=order), ("none", None))
        self.assertEqual(order, ["sonnet", "opus", "fable"])

    def test_strict_overrides_every_role_list(self) -> None:
        chosen = policy(mode="strict", priority=["opus"], reviewer=["fable", "sonnet"], manager=["haiku"])
        for role in models.ROLES:
            self.assertEqual(models.effective_priority(chosen, role), ["opus"])
            found = models.choose(chosen, models.new_recovery(), role, T0)
            self.assertEqual(found, {"model": "opus", "fallbacks": [], "preferred": "opus", "reason": "preferred"})

    def test_the_lists_returned_are_copies(self) -> None:
        chosen = policy(reviewer=["opus"])
        models.effective_priority(chosen, "reviewer").append("haiku")
        models.effective_priority(chosen, "planner").append("haiku")
        self.assertEqual(chosen, policy(reviewer=["opus"]))


class ChoiceTest(unittest.TestCase):
    def test_fable_then_opus_then_sonnet(self) -> None:
        chosen = policy()
        self.assertEqual(models.choose(chosen, recovery(), "planner", T0),
                         {"model": "fable", "fallbacks": ["opus", "sonnet"], "preferred": "fable",
                          "reason": "preferred"})
        one = recovery(fable=("limit", T0, T5H, 0))
        self.assertEqual(models.choose(chosen, one, "planner", T30),
                         {"model": "opus", "fallbacks": ["sonnet"], "preferred": "fable", "reason": "fallback"})
        two = recovery(fable=("limit", T0, T5H, 0), opus=("unavailable", T0, None, 0))
        self.assertEqual(models.choose(chosen, two, "planner", T30),
                         {"model": "sonnet", "fallbacks": [], "preferred": "fable", "reason": "fallback"})
        three = recovery(fable=("limit", T0, T5H, 0), opus=("unavailable", T0, None, 0), sonnet=("paid", T0, None, 0))
        self.assertEqual(models.choose(chosen, three, "planner", T30),
                         {"model": None, "fallbacks": [], "preferred": "fable", "reason": "none_eligible"})

    def test_the_preferred_model_returns_when_its_recorded_reset_passed(self) -> None:
        chosen = policy()
        record = recovery(fable=("limit", T0, T5H, 0))
        self.assertEqual(models.eligible(chosen, record, "reviewer", T30), ["opus", "sonnet"])
        self.assertEqual(models.eligible(chosen, record, "reviewer", T5H), ["fable", "opus", "sonnet"])  # at the time
        self.assertEqual(models.choose(chosen, record, "reviewer", T6H)["model"], "fable")
        self.assertEqual(models.next_eligible_at(chosen, record, "reviewer", T30), T5H)

    def test_with_return_preferred_off_no_skip_ends_by_itself(self) -> None:
        chosen = policy(return_preferred=False)
        for skip in (("limit", T0, T5H, 0), ("limit", T0, None, 0)):
            record = recovery(fable=skip)
            self.assertEqual(models.eligible(chosen, record, "planner", "2031-01-01T00:00:00Z"), ["opus", "sonnet"])
            self.assertIsNone(models.next_eligible_at(chosen, record, "planner", T0))

    def test_with_return_preferred_off_a_role_without_any_model_gets_one_back_at_its_reset(self) -> None:
        """Off only stops moving up the order while a lower model is usable; it never makes a role wait for ever."""
        strict = policy(mode="strict", priority=["opus"], return_preferred=False)
        record = recovery(opus=("limit", T0, T5H, 0))
        self.assertEqual(models.eligible(strict, record, "implementer", T30), [])
        self.assertEqual(models.next_eligible_at(strict, record, "implementer", T30), T5H)
        self.assertEqual(models.choose(strict, record, "implementer", T5H)["model"], "opus")
        chosen = policy(return_preferred=False)
        every = recovery(fable=("limit", T0, T6H, 0), opus=("limit", T0, T5H, 0), sonnet=("limit", T0, None, 0))
        self.assertEqual(models.eligible(chosen, every, "planner", T30), [])
        self.assertEqual(models.next_eligible_at(chosen, every, "planner", T30), T60)
        self.assertEqual(models.eligible(chosen, every, "planner", T61), ["sonnet"])
        self.assertEqual(models.eligible(chosen, every, "planner", T6H), ["fable", "opus", "sonnet"])
        # The retries of an unknown reset stay bounded, and what never resets never comes back.
        spent = recovery(fable=("paid", T0, None, 0), opus=("unavailable", T0, None, 0), sonnet=("limit", T0, None, 3))
        self.assertEqual(models.eligible(chosen, spent, "planner", "2031-01-01T00:00:00Z"), [])
        self.assertIsNone(models.next_eligible_at(chosen, spent, "planner", T0))

    def test_with_return_preferred_off_the_role_stays_on_the_fallback_that_remains(self) -> None:
        chosen = policy(return_preferred=False)
        record = recovery(fable=("limit", T0, T5H, 0), opus=("limit", T0, None, 0))
        for now in (T30, T6H, "2031-01-01T00:00:00Z"):
            self.assertEqual(models.eligible(chosen, record, "reviewer", now), ["sonnet"])
            self.assertEqual(models.choose(chosen, record, "reviewer", now),
                             {"model": "sonnet", "fallbacks": [], "preferred": "fable", "reason": "fallback"})
            self.assertIsNone(models.next_eligible_at(chosen, record, "reviewer", now))
        # A role with its own list is judged by that list alone.
        own = policy(return_preferred=False, reviewer=["fable", "opus"])
        self.assertEqual(models.eligible(own, record, "reviewer", T30), [])
        self.assertEqual(models.eligible(own, record, "reviewer", T6H), ["fable", "opus"])
        self.assertEqual(models.eligible(own, record, "implementer", T6H), ["sonnet"])

    def test_reset_over_is_the_recorded_rule_whatever_the_policy_says_about_returning(self) -> None:
        for flag in (True, False):
            chosen = policy(return_preferred=flag)
            self.assertTrue(models.reset_over(chosen, {"reason": "limit", "at": T0, "until": T5H, "tries": 0, "resets": 0, "began": None, "regular": None, "waited": 0}, T5H))
            self.assertFalse(models.reset_over(chosen, {"reason": "limit", "at": T0, "until": T5H, "tries": 0, "resets": 0, "began": None, "regular": None, "waited": 0}, T30))
            self.assertFalse(models.reset_over(chosen, {"reason": "paid", "at": T0, "until": None, "tries": 0, "resets": 0, "began": None, "regular": None, "waited": 0}, T6H))
            self.assertEqual(models.skip_over(chosen, {"reason": "limit", "at": T0, "until": T5H, "tries": 0, "resets": 0, "began": None, "regular": None, "waited": 0}, T5H), flag)

    def test_an_unknown_reset_is_tried_after_the_cooldown_a_bounded_number_of_times(self) -> None:
        chosen = policy(cooldown_minutes=60, max_attempts=2)
        record = recovery(fable=("limit", T0, None, 0))
        self.assertFalse(models.skip_over(chosen, record["skipped"]["fable"], T30))
        self.assertTrue(models.skip_over(chosen, record["skipped"]["fable"], T60))
        self.assertEqual(models.next_eligible_at(chosen, record, "expert", T30), T60)
        tried = recovery(fable=("limit", T60, None, 1))
        self.assertFalse(models.skip_over(chosen, tried["skipped"]["fable"], T61))
        self.assertTrue(models.skip_over(chosen, tried["skipped"]["fable"], "2030-01-01T02:00:00Z"))
        spent = recovery(fable=("limit", T60, None, 2))
        self.assertFalse(models.skip_over(chosen, spent["skipped"]["fable"], "2031-01-01T00:00:00Z"))
        self.assertIsNone(models.next_eligible_at(chosen, spent, "expert", T61))
        # A recorded reset time is not bounded by the tries: it is a fact the owner gave.
        dated = recovery(fable=("limit", T0, T5H, 9))
        self.assertTrue(models.skip_over(chosen, dated["skipped"]["fable"], T5H))

    def test_unavailable_and_paid_models_never_come_back_by_themselves(self) -> None:
        chosen = policy()
        for reason in ("unavailable", "paid"):
            record = recovery(fable=(reason, T0, None, 0))
            self.assertEqual(models.eligible(chosen, record, "implementer", "2040-01-01T00:00:00Z"),
                             ["opus", "sonnet"], reason)
            self.assertIsNone(models.next_eligible_at(chosen, record, "implementer", T0))

    def test_a_strict_policy_waits_and_names_no_fallback(self) -> None:
        chosen = policy(mode="strict", priority=["opus"])
        record = recovery(opus=("limit", T0, T5H, 0))
        self.assertEqual(models.choose(chosen, record, "implementer", T30),
                         {"model": None, "fallbacks": [], "preferred": "opus", "reason": "none_eligible"})
        self.assertEqual(models.next_eligible_at(chosen, record, "implementer", T30), T5H)
        self.assertEqual(models.choose(chosen, record, "implementer", T5H)["model"], "opus")
        # A skip of a model the policy does not use changes nothing.
        other = recovery(fable=("limit", T0, None, 0))
        self.assertEqual(models.choose(chosen, other, "implementer", T0)["model"], "opus")

    def test_a_role_whose_own_list_is_passed_over_waits_while_the_run_order_has_a_model(self) -> None:
        chosen = policy(reviewer=["opus"])
        record = recovery(opus=("limit", T0, T5H, 0))
        self.assertEqual(models.choose(chosen, record, "reviewer", T30)["model"], None)
        self.assertEqual(models.choose(chosen, record, "implementer", T30)["model"], "fable")
        self.assertEqual(models.next_eligible_at(chosen, record, "reviewer", T30), T5H)
        self.assertEqual(models.eligible(chosen, record, "manager", T30), ["sonnet", "fable"])
        self.assertEqual(models.eligible(policy(manager=None), record, "manager", T30), ["fable", "sonnet"])

    def test_the_earliest_known_time_of_several(self) -> None:
        chosen = policy()
        record = recovery(fable=("limit", T0, T6H, 0), opus=("limit", T0, T5H, 0), sonnet=("limit", T0, None, 0))
        self.assertEqual(models.next_eligible_at(chosen, record, "planner", T0), T60)  # the cooldown of sonnet
        record = recovery(fable=("limit", T0, T6H, 0), opus=("limit", T0, T5H, 0), sonnet=("paid", T0, None, 0))
        self.assertEqual(models.next_eligible_at(chosen, record, "planner", T0), T5H)

    def test_nothing_is_changed_by_a_choice(self) -> None:
        chosen, record = policy(reviewer=["opus", "fable"]), recovery(fable=("limit", T0, T5H, 0))
        before = copy.deepcopy((chosen, record))
        for role in models.ROLES:
            models.choose(chosen, record, role, T30)
            models.eligible(chosen, record, role, T30)
            models.next_eligible_at(chosen, record, role, T30)
        self.assertEqual((chosen, record), before)


class WaitingTimesTest(unittest.TestCase):
    """The waiting times of version 0.5.0 as a pure rule (LIMITS, F16)."""

    def setUp(self) -> None:
        self.policy = models.default_policy()

    def test_the_row_of_an_unknown_reset(self) -> None:
        bounds = self.policy["recovery"]
        at, since, found = T0, None, []
        for step in range(6):
            since = models.extended_since(bounds, step=step, since=since, now=at)
            kind, again = models.next_try(bounds, at=at, until=None, step=step, since=since)
            self.assertEqual(kind, "cooldown")
            found.append(again)
            at = again
        self.assertEqual(found, ["2030-01-01T00:30:00Z", "2030-01-01T01:30:00Z", "2030-01-01T03:00:00Z",
                                 "2030-01-01T05:10:00Z", "2030-01-01T10:10:00Z", "2030-01-01T15:10:00Z"])
        # The seven days begin with the regular tries, not with the first record.
        self.assertEqual(since, "2030-01-01T05:10:00Z")
        for at, good in (("2030-01-08T00:10:00Z", True), ("2030-01-08T00:10:01Z", False)):
            self.assertEqual(models.next_try(bounds, at=at, until=None, step=9, since=since) is not None, good)
        # Tries that did not wait (a session that went on by itself) are bounded as well.
        most = models.most_tries(bounds)
        self.assertEqual(most, 4 + 33)
        self.assertIsNotNone(models.next_try(bounds, at=T0, until=None, step=most - 1, since=T0))
        self.assertIsNone(models.next_try(bounds, at=T0, until=None, step=most, since=T0))

    def row(self, until: int | None, *, waits: bool, most: int = 60) -> tuple[int, dict]:
        """How often one model is tried when it is refused again each time it is due: tries, and the last record.

        ``until``: every refusal names a reset that many seconds ahead. ``waits``: the run waits at the limit
        all the time; otherwise it works on with another model.
        """
        skip, now, waited, tries = None, T0, 0, 0
        while True:
            named = None if until is None else shifted(now, until)
            skip = models.new_skip(self.policy, skip, reason="limit", until=named, now=now, over=skip is not None,
                                   waited=waited)
            due = models.skip_try(self.policy, skip)
            if due is None or tries >= most:
                return tries, skip
            tries += 1
            waited += int(seconds_between(now, due[1])) if waits else 0
            now = due[1]

    def test_reset_times_the_manager_reports_are_bounded_by_waiting_and_by_number(self) -> None:
        most = models.most_tries(self.policy["recovery"])
        self.assertEqual(self.row(3600, waits=True)[0], most)
        # Weekly times and later ones: one real try and one repeat at least, then the days count.
        for days in (6, 7, 30):
            self.assertEqual(self.row(days * 86400, waits=True)[0], 2, days)
        self.assertEqual(self.row(3 * 86400, waits=True)[0], 3)

    def test_only_waiting_counts_for_the_days_of_a_model(self) -> None:
        """While the run works on with another model, the days stand still and only the number bounds the row."""
        most = models.most_tries(self.policy["recovery"])
        for until in (None, 3600, 4 * 86400, 30 * 86400):
            tries, last = self.row(until, waits=False)
            self.assertEqual((tries, last["waited"] - last["began"]), (most, 0), until)
        self.assertEqual(self.row(None, waits=True)[0], most)
        # The control: the run waits a day too long for each of the regular tries, and those days count.
        skip, waited = None, 0
        for tries in range(60):
            skip = models.new_skip(self.policy, skip, reason="limit", until=None, now=T0, over=skip is not None,
                                   waited=waited)
            if models.skip_try(self.policy, skip) is None:
                break
            waited += 86400
        self.assertEqual(tries, 4 + 7)

    def test_the_time_the_run_waited(self) -> None:
        record = {**models.new_recovery(), "waited": 100}
        self.assertEqual(models.waited_seconds(record, None, T30), 100)
        self.assertEqual(models.waited_seconds(record, {"at": T0}, T30), 1900)

    def test_a_recorded_reset_waits_for_the_margin_whatever_was_tried_before(self) -> None:
        self.assertEqual(models.next_try(self.policy["recovery"], at=T0, until=T5H, step=99, since=T0),
                         ("reset", "2030-01-01T05:02:00Z"))

    def test_the_earliest_time_is_the_earliest_moment_and_not_the_first_text(self) -> None:
        record = recovery(fable=("limit", T0, "2030-01-10T00:00:00Z", 0), opus=("limit", T0, "2030-1-9T00:00:00Z", 0),
                          sonnet=("paid", T0, None, 0))
        self.assertEqual(models.next_eligible_at(self.policy, record, "planner", T0), "2030-01-09T00:02:00Z")

    def test_records_of_a_model(self) -> None:
        first = models.new_skip(self.policy, None, reason="limit", until=None, now=T0)
        self.assertEqual(first, {"reason": "limit", "at": T0, "until": None, "tries": 0, "resets": 0, "began": 0,
                                 "regular": None, "waited": 0})
        second = models.new_skip(self.policy, first, reason="limit", until=None, now=T30, over=True)
        self.assertEqual((second["tries"], second["at"], second["began"]), (1, T30, 0))
        known = models.new_skip(self.policy, second, reason="limit", until=T5H, now=T60)
        self.assertEqual((known["tries"], known["began"]), (1, 0))  # the Manager's report keeps the row bounded
        owner = models.new_skip(self.policy, second, reason="limit", until=T5H, now=T60, anew=True, waited=60)
        self.assertEqual((owner["tries"], owner["began"]), (0, 60))
        paid = models.new_skip(self.policy, second, reason="paid", until=None, now=T60, over=True)
        self.assertEqual((paid["reason"], paid["until"], paid["regular"]), ("paid", None, None))

    def test_a_success_ends_the_row_of_its_model_only(self) -> None:
        for back in (True, False):
            self.policy["models"]["return_preferred"] = back
            record = models.new_recovery()
            for name in ("fable", "opus"):
                record["skipped"][name] = {"reason": "limit", "at": T0, "until": None, "tries": 2, "resets": 0,
                                              "began": 0, "regular": None, "waited": 0}
            self.assertFalse(models.after_success(self.policy, record, "fable", T30))  # its wait is not over
            self.assertFalse(models.after_success(self.policy, record, "sonnet", T6H))
            self.assertFalse(models.after_success(self.policy, record, None, T6H))
            self.assertTrue(models.after_success(self.policy, record, "fable", T6H))
            self.assertEqual(record["skipped"]["opus"]["tries"], 2)
            if back:
                self.assertNotIn("fable", record["skipped"])
            else:
                self.assertEqual((record["skipped"]["fable"]["tries"], record["skipped"]["fable"]["began"]), (0, None))
                again = models.new_skip(self.policy, record["skipped"]["fable"], reason="limit", until=None, now=T6H,
                                        over=True, waited=7)
                self.assertEqual((again["tries"], again["began"]), (0, 7))
                self.assertEqual(models.eligible(self.policy, record, "planner", T6H), ["sonnet"])


class ProblemsTest(unittest.TestCase):
    def test_a_policy_names_every_part(self) -> None:
        for bad in (None, [], {}, {**models.default_policy(), "billing": {}}):
            self.assertEqual(len(models.policy_problems(bad)), 1, bad)
        broken = models.default_policy()
        broken["models"] = {"mode": "auto"}
        broken["roles"] = {}
        broken["recovery"] = {"auto": True}
        broken["reports"] = []
        found = models.policy_problems(broken)
        self.assertEqual([item.split(":")[0] for item in found],
                         ["policy.models", "policy.roles", "policy.recovery", "policy.reports"])

    def test_the_bounds_of_recovery(self) -> None:
        for key, (low, high) in models.RECOVERY_BOUNDS.items():
            for good in (low, high):
                chosen = models.default_policy()
                chosen["recovery"][key] = good
                self.assertEqual(models.policy_problems(chosen), [], (key, good))
            for bad in (low - 1, high + 1, True, "3", 2.0):
                chosen = models.default_policy()
                chosen["recovery"][key] = bad
                self.assertEqual(len(models.policy_problems(chosen)), 1, (key, bad))

    def test_the_review_part_of_a_policy(self) -> None:
        """Every value is of a closed list; a run of an earlier version has no such part."""
        self.assertEqual(models.policy_problems({**models.default_policy(), "review": None}), [])
        self.assertEqual(models.review_problems(models.default_review()), [])
        for key, (low, high) in models.REVIEW_BOUNDS.items():
            for value, wrong in ((low, 0), (high, 0), (low - 1, 1), (high + 1, 1), (True, 1), ("3", 1), (2.0, 1)):
                found = {**models.default_review(), key: value}
                self.assertEqual(len(models.review_problems(found)), wrong, (key, value))
        for key, value in (("routing", "off"), ("suggestions", "fix"), ("style", True), ("prefer_different", None),
                           ("second_pass", "on"), ("tiers", []), ("basis", {"simple": "default"}),
                           ("tiers", {name: ["opus", "opus"] for name in models.TIER_DEFAULTS}),
                           ("basis", {name: "agent" for name in models.TIER_DEFAULTS})):
            problems = models.review_problems({**models.default_review(), key: value}, "p")
            self.assertEqual(len(problems), 1, (key, value))
            self.assertTrue(problems[0].startswith(f"p.{key}:"), problems)
        for bad in (None, [], {}, {**models.default_review(), "approve": True}):
            self.assertEqual(len(models.review_problems(bad)), 1, bad)

    def test_a_record_names_every_part(self) -> None:
        for bad in (None, [], {}, {**models.new_recovery(), "credits": 1}):
            self.assertEqual(len(models.recovery_problems(bad)), 1, bad)
        full = models.new_recovery()
        full.update(
            skipped={"fable": {"reason": "limit", "at": T0, "until": T5H, "tries": 1, "resets": 0, "began": None, "regular": None, "waited": 0},
                     "haiku": {"reason": "paid", "at": T0, "until": None, "tries": 0, "resets": 0, "began": None, "regular": None, "waited": 0}},
            attempts=2, last_attempt_at=T30, exhausted=True,
            manager={"model": "other", "source": "hook", "session": "session-0001", "at": T0},
            last_models={"planner": "opus", "manager": "fable"},
        )
        self.assertEqual(models.recovery_problems(full), [])
        full["skipped"]["fable"]["tries"] = -1
        full["manager"]["at"] = "now"
        full["last_models"]["planner"] = "gpt"
        self.assertEqual(len(models.recovery_problems(full, "r")), 3)


if __name__ == "__main__":
    unittest.main()
