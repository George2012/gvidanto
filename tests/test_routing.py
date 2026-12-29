"""Who reviews a change and what a review round is (P11): the pure rules of ``gvidanto.routing``.

A model is only what the module names for an agent; no test here says
anything about which model an agent really ran on.
"""

from __future__ import annotations

import copy
import itertools
import unittest
from typing import Any

import _support  # noqa: F401

from gvidanto import config, models, risk, routing
from gvidanto.state import new_phase_exec, new_state, validate_state

T0 = "2030-01-01T00:00:00Z"
T1 = "2030-01-01T00:30:00Z"
T5H = "2030-01-01T05:00:00Z"
BASE, HEAD, OTHER = "b" * 40, "a" * 40, "c" * 40


def policy(**settings: Any) -> dict[str, Any]:
    """The snapshot a start takes for these settings of the owner; ``__`` stands for the dot of a key."""
    chosen = {key.replace("__", "."): value for key, value in settings.items()}
    values, origins = copy.deepcopy(config.DEFAULTS), {key: "default" for key in config.KEYS}
    if "models.strict" in chosen:
        chosen["models.mode"] = "strict"
    elif "models.priority" in chosen:
        chosen["models.mode"] = "custom"
    config._apply(values, origins, chosen, "user")
    config._derive(values, origins)
    return config.Resolved(values, origins).policy()


def commit(named: str | None = None, reported: str | None = None, kind: str = "implement") -> dict[str, Any]:
    return {"sha": HEAD, "kind": kind, "summary": "x", "at": T0, "model": {"named": named, "reported": reported}}


def found(level: str) -> dict[str, Any]:
    code = {"simple": "documentation", "normal": "code", "complex": "build", "sensitive": "security_path"}[level]
    return {"risk": level, "reasons": [{"code": code, "files": ["src/a.py"], "count": 1}], "files": 1, "lines": 3}


def review(turn: int | None = 1, number: int = 1, verdict: str = "PASS", **changes: Any) -> dict[str, Any]:
    entry = {
        "phase_id": "P1", "pr": 7, "base_sha": BASE, "head_sha": HEAD, "round": number, "verdict": verdict,
        "criteria": [], "findings": [], "unverified": [], "review_run": f"run-{number}-{turn}", "at": T0,
        "model": {"named": "fable", "reported": None},
    }
    if turn is not None:
        entry["pass"] = turn
    return {**entry, **changes}


def finding(identifier: str = "R1", **changes: Any) -> dict[str, Any]:
    return {"id": identifier, "severity": "minor", "category": "defect", "blocking": False, "path": "src/a.py",
            "line": 3, "impact": "i", "reproduce": "r", "expected": "e", **changes}


def a_run(chosen: dict[str, Any], level: str | None = None, *, commits: Any = (), number: int = 1,
          reviews: Any = ()) -> tuple[dict[str, Any], dict[str, Any]]:
    """A run whose phase P1 is reviewed in round ``number``; ``(state, record)``."""
    state = new_state(project_id="demo-1", request_text="Add it", mode="GOAL", detection={}, target="main", now=T0,
                      policy=chosen)
    state["prep"] = "EXEC"
    state["plan"] = {"goal": "g", "phases": [{"id": "P1", "title": "t", "criteria": []}]}
    record = new_phase_exec()
    record.update(stage="REVIEW", base_sha=BASE, head_sha=HEAD, pr=7, round=number, review_run="run-now",
                  commits=list(commits), reviews=list(reviews))
    state["execution"] = {"current": "P1", "phases": {"P1": record}}
    if level is not None:
        record["routing"] = routing.plan_round(state, record, found(level))
    return validate_state(state), record


def order_of(chosen: dict[str, Any], level: str, *authors: Any, **options: Any) -> list[str]:
    """The Reviewer's order for a change; an author is a named alias or a whole commit, the first one first."""
    commits = [item if isinstance(item, dict) else commit(item) for item in authors]
    state, record = a_run(chosen, level, commits=commits, **options)
    return routing.reviewer_order(state, record)


F, O, S, H = "fable", "opus", "sonnet", "haiku"


class AuthorsTest(unittest.TestCase):
    def test_the_last_author_comes_first_and_each_counts_once(self) -> None:
        def names(*commits: dict[str, Any]) -> list[tuple[str, str]]:
            return [(item["model"], item["basis"]) for item in routing.authors({"commits": list(commits)})]

        self.assertEqual(names(), [])
        self.assertEqual(names(commit(O)), [(O, "named")])
        self.assertEqual(names(commit(O), commit(F)), [(F, "named"), (O, "named")])
        self.assertEqual(names(commit(O), commit(F), commit(O)), [(O, "named"), (F, "named")])
        # What was reported counts and not what the module asked for.
        self.assertEqual(names(commit(O, F)), [(F, "reported")])
        self.assertEqual(names(commit(O, F), commit(F)), [(F, "named")])
        self.assertEqual(names(commit(None, S), commit(O)), [(O, "named"), (S, "reported")])
        # A commit nothing is known about, and one of an earlier version without the record, add nothing.
        self.assertEqual(names(commit(), {"sha": HEAD, "kind": "implement"}, {"sha": HEAD, "model": None}), [])


class SelectionMatrixTest(unittest.TestCase):
    """Every risk with every author, for the settings that decide the order."""

    AUTHORS: dict[str, tuple[Any, ...]] = {
        "nobody": (), F: (F,), O: (O,), S: (S,), H: (H,), "opus then fable": (O, F), "fable then opus": (F, O),
        "sonnet then opus": (S, O), "opus then sonnet": (O, S), "named opus, reported fable": (commit(O, F),),
        "named fable, reported opus": (commit(F, O),),
    }
    FABLE_FIRST, OPUS_FIRST = [F, O, S], [O, F, S]
    #: Whom the built-in order asks for a normal or a complex change, by its authors.
    BY_AUTHOR = {
        F: OPUS_FIRST, O: FABLE_FIRST, S: FABLE_FIRST, H: FABLE_FIRST, "opus then fable": OPUS_FIRST,
        "fable then opus": FABLE_FIRST, "sonnet then opus": FABLE_FIRST, "opus then sonnet": FABLE_FIRST,
        "named opus, reported fable": OPUS_FIRST, "named fable, reported opus": FABLE_FIRST,
    }

    def matrix(self, chosen: dict[str, Any], expected: Any) -> None:
        for level, (name, authors) in itertools.product(risk.RISKS, self.AUTHORS.items()):
            with self.subTest(risk=level, authors=name):
                self.assertEqual(order_of(chosen, level, *authors), expected(level, name))

    def test_the_built_in_order(self) -> None:
        def expected(level: str, name: str) -> list[str]:
            if level == "simple":
                return [S, O, F]  # a small model is enough for prose, whoever wrote it
            if level == "sensitive":
                return self.FABLE_FIRST  # the second review is the one that takes another family
            return self.BY_AUTHOR.get(name, self.OPUS_FIRST if level == "normal" else self.FABLE_FIRST)

        self.matrix(policy(), expected)

    def test_a_sensitive_change_with_one_review_prefers_another_author(self) -> None:
        def expected(level: str, name: str) -> list[str]:
            if level == "simple":
                return [S, O, F]
            return self.BY_AUTHOR.get(name, self.OPUS_FIRST if level == "normal" else self.FABLE_FIRST)

        self.matrix(policy(review__second_pass=False), expected)

    def test_without_the_preference_for_another_model(self) -> None:
        chosen = policy(review__prefer_different=False)
        self.matrix(chosen, lambda level, name: list(models.TIER_DEFAULTS[level]))

    def test_orders_of_the_owner_the_author_does_not_change(self) -> None:
        for settings, order in (
            ({"models__strict": O}, [O]),
            ({"models__strict": F, "roles__reviewer": [O], "review__normal": [S]}, [F]),
            ({"roles__reviewer": [S, O, F]}, [S, O, F]),
            ({"roles__reviewer": [O], "review__normal": [F]}, [O]),
            ({"models__priority": [O, S, F, H]}, [O, S, F, H]),
            ({"review__routing": "fixed"}, [F, O, S]),
            ({"review__routing": "fixed", "models__priority": [H, S]}, [H, S]),
        ):
            with self.subTest(settings=settings):
                self.matrix(policy(**settings), lambda level, name, order=order: order)

    def test_a_list_of_the_owner_for_one_risk(self) -> None:
        """The owner's own order stays theirs: only fable and opus change places, and only for the author."""
        chosen = policy(review__normal=[S, F, O], review__complex=[O, F])
        for authors, normal, complex_ in (((), [S, F, O], [O, F]), ((O,), [S, F, O], [F, O]),
                                          ((F,), [S, O, F], [O, F]), ((S,), [S, F, O], [O, F]),
                                          ((F, O), [S, F, O], [F, O]), ((O, F), [S, O, F], [O, F])):
            with self.subTest(authors=authors):
                self.assertEqual(order_of(chosen, "normal", *authors), normal)
                self.assertEqual(order_of(chosen, "complex", *authors), complex_)
        self.assertEqual(order_of(policy(review__normal=[S]), "normal", S), [S])
        self.assertEqual(order_of(policy(review__normal=[H, O]), "normal", O), [H, O])

    def test_a_weaker_model_is_never_moved_ahead_to_get_another_one(self) -> None:
        for level, authors in itertools.product(("normal", "complex"), self.AUTHORS.values()):
            self.assertEqual(order_of(policy(), level, *authors)[-1], S)

    def test_the_model_that_is_named_with_some_passed_over(self) -> None:
        """What is passed over (a limit, not offered, only on paid credits) is left out; the order stays."""
        reasons = {"limit": ("limit", T5H), "unavailable": ("unavailable", None), "paid": ("paid", None)}
        cases = (
            # risk, author, passed over -> the model and what comes after it
            ("normal", O, (F,), [O, S]),  # a fresh opus before a sonnet, although opus wrote it
            ("normal", F, (O,), [F, S]),
            ("normal", O, (F, O), [S]),
            ("normal", None, (O,), [F, S]),
            ("complex", F, (O,), [F, S]),
            ("complex", O, (F,), [O, S]),
            ("simple", None, (S,), [O, F]),
            ("simple", S, (), [S, O, F]),
            ("sensitive", O, (F,), [O, S]),
            ("sensitive", O, (F, S), [O]),
            ("sensitive", O, (F, O, S), []),
        )
        for level, author, over, usable in cases:
            for name, (reason, until) in reasons.items():
                with self.subTest(risk=level, author=author, over=over, reason=name):
                    chosen = policy()
                    chosen["recovery"].update(intervals=None, reset_margin_minutes=0)  # exactly at the reset
                    order = order_of(chosen, level, *([author] if author else []))
                    recovery = models.new_recovery()
                    recovery["skipped"] = {item: {"reason": reason, "at": T0, "until": until, "tries": 0, "resets": 0, "began": None, "regular": None, "waited": 0}
                                           for item in over}
                    self.assertEqual(models.eligible(chosen, recovery, "reviewer", T1, order=order), usable)
                    choice = models.choose(chosen, recovery, "reviewer", T1, order=order)
                    self.assertEqual((choice["model"], choice["fallbacks"]),
                                     (usable[0] if usable else None, usable[1:]))
                    self.assertEqual(choice["preferred"], order[0])
                    # At the recorded reset the preferred one returns; what is not offered or paid does not.
                    later = models.eligible(chosen, recovery, "reviewer", T5H, order=order)
                    self.assertEqual(later, order if reason == "limit" else usable)

    def test_strict_and_haiku(self) -> None:
        strict, recovery = policy(models__strict=O), models.new_recovery()
        strict["recovery"]["reset_margin_minutes"] = 0
        recovery["skipped"] = {O: {"reason": "limit", "at": T0, "until": T5H, "tries": 0, "resets": 0, "began": None, "regular": None, "waited": 0}}
        order = order_of(strict, "sensitive", O)
        self.assertEqual(models.choose(strict, recovery, "reviewer", T1, order=order),
                         {"model": None, "fallbacks": [], "preferred": O, "reason": "none_eligible"})
        self.assertEqual(models.choose(strict, recovery, "reviewer", T5H, order=order)["model"], O)
        for level, authors in itertools.product(risk.RISKS, self.AUTHORS.values()):
            self.assertNotIn(H, order_of(policy(), level, *authors))
        self.assertEqual(order_of(policy(review__simple=[H, S]), "simple", O), [H, S])

    def test_the_other_roles_and_a_change_without_a_round_use_the_order_of_the_role(self) -> None:
        state, _ = a_run(policy(), "normal", commits=[commit(O)])
        self.assertEqual({role: routing.order_for(state, role) for role in models.ROLES}, {
            "manager": [O, S, F], "planner": [F, O, S], "implementer": [O, F, S], "expert": [F, O, S],
            "reviewer": [F, O, S],
        })
        state["execution"]["current"] = None
        self.assertEqual(routing.order_for(state, "reviewer"), [F, O, S])
        for level in (None, "simple"):
            state, record = a_run(policy(), level)
            self.assertEqual(routing.reviewer_order(state, None), [F, O, S])
            self.assertEqual(routing.reviewer_order(state, record), [F, O, S] if level is None else [S, O, F])

    def test_an_earlier_run_reviews_as_it_was_started(self) -> None:
        for roles, order in (({}, [F, O, S]), ({"reviewer": [S]}, [S])):
            chosen = models.default_policy()
            chosen["roles"] = {**{role: None for role in models.ROLES}, **roles}
            chosen["review"] = None
            state, record = a_run(chosen, commits=[commit(F)])
            self.assertIsNone(routing.review_policy(state))
            self.assertEqual(routing.reviewer_order(state, record), order)
            self.assertIsNone(routing.round_limit(state, record))
            self.assertEqual(routing.explain(state, record), "")
            self.assertEqual((routing.passes(record), routing.next_pass(record)), (1, 1))
        state["policy"] = None
        self.assertIsNone(routing.review_policy(state))


class SecondReviewTest(unittest.TestCase):
    def second(self, chosen: dict[str, Any], used: dict[str, Any] | None, *authors: str) -> list[str]:
        return order_of(chosen, "sensitive", *authors, reviews=[review(1, model=used)])

    def test_it_prefers_another_family_than_the_first_review_ran_on(self) -> None:
        for named, reported, order in ((F, None, [O, S, F]), (O, None, [F, S, O]), (S, None, [F, O, S]),
                                       (F, O, [F, S, O]), (None, F, [O, S, F]), (None, None, [F, O, S]),
                                       (F, H, [F, O, S])):
            with self.subTest(named=named, reported=reported):
                self.assertEqual(self.second(policy(), {"named": named, "reported": reported}, O), order)
        self.assertEqual(self.second(policy(), None), [F, O, S])
        # Also in an order of the owner: only the place of the family that was asked already changes.
        self.assertEqual(self.second(policy(review__sensitive=[O, F]), {"named": O, "reported": None}), [F, O])
        self.assertEqual(self.second(policy(roles__reviewer=[S, O]), {"named": S, "reported": None}), [O, S])
        self.assertEqual(self.second(policy(models__priority=[F, H]), {"named": F, "reported": None}), [H, F])
        self.assertEqual(self.second(policy(review__routing="fixed"), {"named": F, "reported": None}), [O, S, F])

    def test_with_one_model_left_the_same_one_is_asked_again(self) -> None:
        used = {"named": O, "reported": None}
        self.assertEqual(self.second(policy(models__strict=O), used), [O])
        self.assertEqual(self.second(policy(roles__reviewer=[O]), used), [O])
        chosen = policy()
        recovery = models.new_recovery()
        recovery["skipped"] = {name: {"reason": "limit", "at": T0, "until": T5H, "tries": 0, "resets": 0, "began": None, "regular": None, "waited": 0} for name in (F, S)}
        choice = models.choose(chosen, recovery, "reviewer", T1, order=self.second(chosen, used))
        self.assertEqual((choice["model"], choice["fallbacks"]), (O, []))

    def test_without_the_preference_it_keeps_the_order(self) -> None:
        chosen = policy(review__prefer_different=False)
        self.assertEqual(self.second(chosen, {"named": F, "reported": None}), [F, O, S])


class PlanOfARoundTest(unittest.TestCase):
    def test_how_many_reviews_a_round_needs(self) -> None:
        for settings, level in itertools.product(
            ({}, {"review__second_pass": False}, {"models__strict": O}, {"roles__reviewer": [O]},
             {"review__routing": "fixed"}), risk.RISKS,
        ):
            with self.subTest(settings=settings, risk=level):
                _, record = a_run(policy(**settings), level)
                wanted = 2 if level == "sensitive" and settings != {"review__second_pass": False} else 1
                self.assertEqual((record["routing"]["passes"], routing.passes(record)), (wanted, wanted))

    def test_the_record_says_what_is_reviewed_why_and_who_wrote_it(self) -> None:
        _, record = a_run(policy(), "complex", commits=[commit(O), commit(O, S, "fix")], number=2)
        self.assertEqual(record["routing"], {
            "round": 2, "base_sha": BASE, "head_sha": HEAD, "risk": "complex",
            "reasons": [{"code": "build", "files": ["src/a.py"], "count": 1}], "files": 1, "lines": 3, "passes": 1,
            "authors": [{"model": S, "basis": "reported"}, {"model": O, "basis": "named"}],
        })

    def test_a_phase_that_was_sensitive_stays_sensitive(self) -> None:
        state, record = a_run(policy(), "sensitive")
        for number, level in enumerate(("simple", "normal", "complex"), start=2):
            record["round"] = number
            plan = record["routing"] = routing.plan_round(state, record, found(level))
            self.assertEqual((plan["risk"], plan["passes"]), ("sensitive", 2))
            self.assertEqual(plan["reasons"], [{"code": "earlier_round", "files": [], "count": 0},
                                               *found(level)["reasons"]])
        again = routing.plan_round(state, record, found("sensitive"))
        self.assertEqual([item["code"] for item in again["reasons"]], ["security_path"])
        # Any other risk is read anew in every round.
        for before, after in (("complex", "simple"), ("simple", "complex"), ("normal", "sensitive")):
            state, record = a_run(policy(), before)
            self.assertEqual(routing.plan_round(state, record, found(after))["risk"], after)


class RoundTest(unittest.TestCase):
    """When a round is complete, and when it is a pass the gate may use."""

    def pair(self, *reviews: dict[str, Any], number: int = 1) -> dict[str, Any]:
        return a_run(policy(), "sensitive", number=number, reviews=reviews)[1]

    def test_the_review_that_is_due(self) -> None:
        self.assertEqual(routing.next_pass(self.pair()), 1)
        self.assertEqual(routing.next_pass(self.pair(review(1))), 2)
        self.assertEqual(routing.next_pass(self.pair(review(1), review(2))), 2)
        self.assertEqual(routing.next_pass(self.pair(review(1), review(2), number=2)), 1)  # an earlier round is over
        _, single = a_run(policy(), "normal", reviews=[review(1)])
        self.assertEqual(routing.next_pass(single), 1)

    def test_two_passes_on_the_same_commits_are_a_pass(self) -> None:
        record = self.pair(review(1), review(2, findings=[finding()]))
        self.assertEqual(routing.passing_review(record), {
            "pr": 7, "head_sha": HEAD, "base_sha": BASE, "round": 1, "verdict": "PASS", "blocking": 0})
        # A blocking finding under the verdict PASS is counted, for the gate to refuse.
        record = self.pair(review(1), review(2, findings=[finding(blocking=True)]))
        self.assertEqual(routing.passing_review(record)["blocking"], 1)

    def test_nothing_else_is_a_pass(self) -> None:
        cases = {
            "no review": (),
            "the second one is missing": (review(1),),
            "the first one is missing": (review(2),),
            "the first requested changes": (review(1, verdict="CHANGES_REQUESTED"), review(2)),
            "the second requested changes": (review(1), review(2, verdict="CHANGES_REQUESTED")),
            "the second could not decide": (review(1), review(2, verdict="BLOCKED")),
            "both requested changes": (review(1, verdict="CHANGES_REQUESTED"), review(2, verdict="CHANGES_REQUESTED")),
            "another head": (review(1), review(2, head_sha=OTHER)),
            "both of an older head": (review(1, head_sha=OTHER), review(2, head_sha=OTHER)),
            "another base": (review(1, base_sha=OTHER), review(2)),
            "both of an older base": (review(1, base_sha=OTHER), review(2, base_sha=OTHER)),
            "another pull request": (review(1), review(2, pr=8)),
            "one agent twice": (review(1, review_run="same"), review(2, review_run="same")),
            "the first twice": (review(1, review_run="a"), review(1, review_run="b")),
            "the wrong order": (review(2), review(1)),
            "without its number": (review(1), review(None)),
            "three reports": (review(1), review(2), review(3)),
            "a pass of an earlier round": (review(1, number=1), review(2, number=2)),
        }
        for name, reviews in cases.items():
            with self.subTest(case=name):
                self.assertIsNone(routing.passing_review(self.pair(*reviews)))
        # A new round after a pass: the old approval is worth nothing, on whatever commit.
        self.assertIsNone(routing.passing_review(self.pair(review(1), review(2), number=2)))
        # A round that needs one report is not passed by a pair, nor by one that asks for changes.
        for reviews in ((review(1), review(2)), (review(1, verdict="CHANGES_REQUESTED"),), ()):
            self.assertIsNone(routing.passing_review(a_run(policy(), "normal", reviews=reviews)[1]))
        # The plan of the round has to be about the commits that were reviewed.
        for key, value in (("head_sha", OTHER), ("base_sha", OTHER), ("round", 2)):
            record = self.pair(review(1), review(2))
            record["routing"][key] = value
            self.assertIsNone(routing.passing_review(record), key)

    def test_one_review_of_an_earlier_version_is_a_pass_as_before(self) -> None:
        chosen = {**models.default_policy(), "review": None}
        _, record = a_run(chosen, reviews=[review(None, model=None)])
        self.assertEqual(routing.passing_review(record)["verdict"], "PASS")
        _, record = a_run(chosen, reviews=[review(None, verdict="CHANGES_REQUESTED")])
        self.assertIsNone(routing.passing_review(record))

    def test_completed_rounds(self) -> None:
        self.assertEqual(routing.completed_rounds(new_phase_exec()), 0)
        for reviews, number, done in (
            ((), 1, 0),
            ((review(1),), 1, 0),  # half a round is none
            ((review(1), review(2)), 1, 1),
            ((review(1), review(2)), 2, 1),
            ((review(1), review(2), review(1, 2)), 2, 1),
            ((review(1), review(2), review(1, 2), review(2, 2)), 2, 2),  # the same head again is a round of its own
            ((review(1, 1), review(1, 2), review(1, 3)), 4, 3),
        ):
            with self.subTest(number=number, reports=len(reviews)):
                self.assertEqual(routing.completed_rounds(self.pair(*reviews, number=number)), done)

    def test_the_limit_of_rounds_and_the_one_the_owner_grants(self) -> None:
        for settings, most in (({}, 4), ({"review__max_rounds": 2}, 2), ({"limits__fix_rounds": 5}, 7),
                               ({"limits__fix_rounds": 5, "review__max_rounds": 3}, 3)):
            state, record = a_run(policy(**settings), "normal")
            self.assertEqual(routing.round_limit(state, record), most)
        for number, granted, used_up in ((3, None, False), (4, None, True), (4, 5, False), (5, 5, True), (4, 2, True)):
            with self.subTest(round=number, granted=granted):
                state, record = a_run(policy(), "normal", number=number,
                                      reviews=[review(1, n) for n in range(1, number + 1)])
                record["review_limit"] = granted
                self.assertEqual(routing.rounds_used_up(state, record), used_up)
                self.assertEqual(routing.round_limit(state, record), max(4, granted or 0))
        state, record = a_run({**models.default_policy(), "review": None}, number=20,
                              reviews=[review(None, n) for n in range(1, 21)])
        self.assertFalse(routing.rounds_used_up(state, record))


class LeftOpenTest(unittest.TestCase):
    FOUND = [finding("R1"), finding("R2", severity="suggestion"),
             finding("R3", severity="suggestion", category="style"),
             finding("R4", severity="major", blocking=True)]

    def left(self, chosen: dict[str, Any], *reviews: dict[str, Any], level: str = "normal", given: Any = ()) -> list[str]:
        state, record = a_run(chosen, level, reviews=reviews)
        record["open_findings"] = [finding(name) for name in given]
        return [item["id"] for item in routing.left_open(state, record)]

    def test_what_nobody_has_to_fix(self) -> None:
        entry = review(1, findings=self.FOUND)
        for settings, wanted in (
            ({}, ["R1", "R2"]), ({"review__style": "report"}, ["R1", "R2", "R3"]),
            ({"review__suggestions": "ignore"}, ["R1"]),
            ({"review__suggestions": "ignore", "review__style": "report"}, ["R1", "R3"]),
        ):
            with self.subTest(settings=settings):
                self.assertEqual(self.left(policy(**settings), entry), wanted)
        # What the Implementer was given is open and not left open.
        self.assertEqual(self.left(policy(), entry, given=("R4", "R1")), ["R2"])

    def test_both_reviews_of_a_round_and_only_a_complete_one(self) -> None:
        first, second = review(1, findings=self.FOUND), review(2, findings=[finding("R1", line=99)])
        self.assertEqual(self.left(policy(), first, second, level="sensitive"), ["P1-R1", "P1-R2", "P2-R1"])
        self.assertEqual(self.left(policy(), first, second, level="sensitive", given=("P1-R1",)), ["P1-R2", "P2-R1"])
        self.assertEqual(self.left(policy(), first, level="sensitive"), [])
        self.assertEqual(self.left(policy()), [])
        # A run of an earlier version leaves nothing open in this sense.
        self.assertEqual(routing.left_open(*a_run({**models.default_policy(), "review": None},
                                                  reviews=[review(None, findings=self.FOUND)])), [])


class ExplainTest(unittest.TestCase):
    def explained(self, chosen: dict[str, Any], level: str, *commits: dict[str, Any], **options: Any) -> str:
        state, record = a_run(chosen, level, commits=commits, **options)
        return routing.explain(state, record, name=lambda path: f"<{path}>")

    def test_it_names_the_risk_the_order_its_source_and_what_is_assumed(self) -> None:
        self.assertEqual(
            self.explained(policy(), "normal", commit(O)),
            "risk normal: code, tests or settings changed (<src/a.py>). Order fable > opus > sonnet, from the built-in "
            "order for this risk; written by opus as named, not reported.")
        self.assertIn("written by fable as reported.", self.explained(policy(), "normal", commit(O, F)))
        text = self.explained(policy(), "sensitive", commit(O), reviews=[review(1)])
        self.assertIn("Review 2 of 2 in this round: two independent reviews of the same commit, and both have to pass. "
                      "Order opus > sonnet > fable", text)
        self.assertNotIn("written by", self.explained(policy(review__prefer_different=False), "normal", commit(O)))
        for settings, part in (
            ({"review__normal": [O]}, "from your order for this risk"),
            ({"roles__reviewer": [O]}, "from your list for the Reviewer, which the risk does not reorder"),
            ({"models__priority": [O]}, "from your order of the run, which the risk does not reorder"),
            ({"models__strict": O}, "from the one model of a strict run"),
            ({"review__routing": "fixed"}, "because the routing is fixed"),
        ):
            with self.subTest(settings=settings):
                self.assertIn(part, self.explained(policy(**settings), "normal"))

    def test_the_reasons_in_words(self) -> None:
        reasons = [{"code": "security_path", "files": ["a", "b", "c"], "count": 8},
                   {"code": "earlier_round", "files": [], "count": 0}]
        self.assertEqual(routing.reason_text(reasons),
                         "the path names access, secrets or security (a, b, c and 5 more); an earlier round of this "
                         "phase was sensitive")
        for code in risk.REASONS:
            self.assertTrue(routing.reason_text([{"code": code, "files": [], "count": 0}]))


if __name__ == "__main__":
    unittest.main()
