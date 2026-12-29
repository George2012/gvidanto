"""Which workflows can report on a commit, read from their files (F14)."""

from __future__ import annotations

import unittest
from typing import Any

import _support  # noqa: F401

from gvidanto import triggers
from gvidanto.triggers import MAYBE, NO, YES

HEAD, BASE, TIP = "a" * 40, "b" * 40, "c" * 40
BRANCH = "gvidanto/demo-1/p1"
JOBS = "\njobs:\n  build:\n    runs-on: ubuntu-latest\n    steps:\n      - run: make\n"


class ReadTest(unittest.TestCase):
    def test_the_plain_ways_to_write_the_triggers(self) -> None:
        cases = {
            "on: push": {"push": {}},
            "on: [push, pull_request]": {"push": {}, "pull_request": {}},
            "\"on\": push # why": {"push": {}},
            "'on':\n  - push\n  - release": {"push": {}, "release": {}},
            "on:\n- push": {"push": {}},
            "on:\n  push:\n  pull_request:": {"push": {}, "pull_request": {}},
            "on:\n  push:\n    tags:\n      - 'v*'": {"push": {"tags": ["v*"]}},
            "on:\n  push:\n    tags: ['v*', \"release-*\"]\n    branches: main": {
                "push": {"tags": ["v*", "release-*"], "branches": ["main"]}},
            "on:\n  push:\n    branches:\n    - main\n\n    # a note\n    - release/1.0": {
                "push": {"branches": ["main", "release/1.0"]}},
            "on:\n  workflow_dispatch: {}\n  push: null\n  pull_request: {}": {
                "workflow_dispatch": {}, "push": {}, "pull_request": {}},
            "on:\n  workflow_dispatch:\n    inputs:\n      v:\n        description: Don't say \"no\n  push:\n    tags: v1": {
                "workflow_dispatch": {}, "push": {"tags": ["v1"]}},
            "env:\n  WHY: it's fine # really\non: push": {"push": {}},
            "on:\n  schedule:\n    - cron: '0 3 * * *'\n  workflow_dispatch:\n    inputs:\n      why:\n        required: true": {
                "schedule": {}, "workflow_dispatch": {}},
        }
        for text, events in cases.items():
            for shape in ("name: CI\n" + text + JOBS, "\ufeff---\n# head\n" + text.replace("\n", "\r\n") + JOBS):
                with self.subTest(text=text):
                    self.assertEqual(triggers.read(shape), events)
        self.assertEqual(triggers.read("name: Let's go\non: release\n"), {"release": {}})

    def test_what_is_not_understood_in_full_proves_nothing(self) -> None:
        cases = (
            "", "name: CI" + JOBS, "on: {push: {tags: ['v*']}}", "on: *events", "on: &events push", "on: !x push",
            "on:\n  <<: *base\n  push:", "on:\n\tpush:", "on: push\non: release", "on: |\n  push", "on:",
            "on: [push,\n  pull_request]", "on:\n  push:\n  push:", "{on: push}",
            "on: 'pu''sh'", "on: \"push\\n\"", "on:\n  push:\n release:", "? on\n: push",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertIsNone(triggers.read(text))
        self.assertIsNone(triggers.read("on: push\n" + "#" * triggers.MAX_FILE))
        # Some readers of YAML take these for the end of a line, so a comment could hide an event.
        for odd in ("\r", "\x85", "\u2028", "\u2029", "\x0b", "\x0c"):
            with self.subTest(odd=odd):
                self.assertIsNone(triggers.read(f"on:\n  push:\n    tags: ['v*'] # c{odd}  pull_request:\n"))

    def test_a_filter_without_a_value_is_unclear(self) -> None:
        for nothing in ("null", "Null", "NULL", "~", "[null]", "\n      - null", "[main, ~]"):
            with self.subTest(nothing=nothing):
                self.assertEqual(triggers.read(f"on:\n  push:\n    branches: {nothing}\n"), {"push": None})
        self.assertEqual(triggers.read("on:\n  push:\n    branches: 'null'\n"), {"push": {"branches": ["null"]}})

    def test_one_unclear_event_leaves_the_others_known(self) -> None:
        found = triggers.read("on:\n  push:\n    tags: *all\n  pull_request:\n" + JOBS)
        self.assertEqual(found, {"push": None, "pull_request": {}})
        self.assertEqual(triggers.read("on:\n  push: {tags: ['v*']}\n  release:\n"), {"push": None, "release": {}})


class VerdictTest(unittest.TestCase):
    def test_each_event_and_filter(self) -> None:
        cases = [
            ("push", {}, YES), ("push", {"tags": ["v*"]}, NO), ("push", {"tags-ignore": ["v*"]}, NO),
            ("push", {"branches": ["main"]}, NO), ("push", {"branches": ["main"], "tags": ["v*"]}, NO),
            ("push", {"branches": ["**"]}, YES), ("push", {"branches": ["*"]}, NO),
            ("push", {"branches": ["gvidanto/**"]}, YES), ("push", {"branches": ["**", "!gvidanto/**"]}, NO), ("push", {"branches": ["!gvidanto/**", "**"]}, YES),
            ("push", {"branches": ["release-[0-9]"]}, MAYBE),
            ("pull_request", {"branches": ["**/main"]}, MAYBE), ("pull_request", {"branches": ["**main"]}, YES),
            ("pull_request", {"branches-ignore": ["**/main"]}, MAYBE), ("pull_request", {"branches": ["a/**/main"]}, MAYBE), ("push", {"branches-ignore": ["gvidanto/**"]}, NO),
            ("push", {"branches-ignore": ["main"]}, YES), ("push", {"paths": ["src/**"]}, MAYBE),
            ("push", {"branches": ["main"], "paths": ["src/**"]}, NO), ("push", {"something": ["x"]}, MAYBE),
            ("push", None, MAYBE), ("pull_request", {}, YES), ("pull_request", {"branches": ["main"]}, YES),
            ("pull_request", {"branches": ["next"]}, NO), ("pull_request", {"types": ["closed"]}, NO),
            ("pull_request", {"types": ["opened", "synchronize", "labeled"]}, YES),
            ("pull_request", {"types": ["opened"]}, MAYBE), ("pull_request", {"types": ["unknown"]}, MAYBE),
            ("schedule", {}, NO), ("workflow_dispatch", {}, NO), ("release", {}, NO),
            ("workflow_run", {}, MAYBE), ("merge_group", {}, MAYBE), ("invented", {}, MAYBE),
        ]
        for event, filters, answer in cases:
            with self.subTest(event=event, filters=filters):
                self.assertEqual(triggers.verdict(event, filters, branch=BRANCH, target="main"), answer)
        self.assertEqual(triggers.verdict("push", {"branches": ["a"], "branches-ignore": ["b"]}, branch=BRANCH,
                                          target="main"), MAYBE)
        # After the merge there is no pull request: only the push to the target counts.
        self.assertEqual(triggers.verdict("pull_request", {}, branch="main", target=None), NO)


class PatternTest(unittest.TestCase):
    """The last pattern that fits decides; one that may fit makes unclear only what it could change."""

    #: Patterns by what they say about "main": in, unclear, or nothing; with "!" they take it out.
    IN, UNCLEAR, NOTHING = ("main", "**", "m*"), ("**/main", "mai[n]", "main?"), ("next", "x/**", "ma")

    def test_every_combination_of_up_to_three_patterns(self) -> None:
        import itertools

        kinds = [(sign, says) for sign in ("", "!") for says in (YES, MAYBE, NO)]
        samples = {YES: self.IN, MAYBE: self.UNCLEAR, NO: self.NOTHING}
        for length in (1, 2, 3):
            for combination in itertools.product(kinds, repeat=length):
                # Every way the unclear patterns may turn out, decided by GitHub's rule for clear ones.
                outcomes = set()
                for world in itertools.product((True, False), repeat=length):
                    taken = False
                    for (sign, says), fits in zip(combination, world):
                        if says == YES or (says == MAYBE and fits):
                            taken = not sign
                    outcomes.add(taken)
                wanted = MAYBE if len(outcomes) == 2 or all(sign for sign, _ in combination) else YES if outcomes == {True} else NO
                patterns = [sign + samples[says][at] for at, (sign, says) in enumerate(combination)]
                for event, branch, target in (("push", "main", None), ("pull_request", "x", "main")):
                    with self.subTest(event=event, patterns=patterns):
                        found = triggers.verdict(event, {"branches": patterns}, branch=branch, target=target)
                        self.assertEqual(found, wanted)
                with self.subTest(ignored=patterns):
                    left = MAYBE if any(item[0] == "!" for item in patterns) else {YES: NO, NO: YES}.get(wanted, MAYBE)
                    found = triggers.verdict("push", {"branches-ignore": patterns}, branch="main", target=None)
                    self.assertEqual(found, left)
                with self.subTest(with_paths=patterns):
                    found = triggers.verdict("push", {"branches": patterns, "paths": ["src/**"], "tags": ["v*"]},
                                             branch="main", target=None)
                    self.assertEqual(found, NO if wanted == NO else MAYBE)

    def test_the_reported_ones(self) -> None:
        for patterns in (["**/release", "main"], ["main", "**/release"], ["v[0-9]", "main"]):
            with self.subTest(patterns=patterns):
                self.assertEqual(triggers.verdict("pull_request", {"branches": patterns}, branch="x", target="main"), YES)


class CostTest(unittest.TestCase):
    """What may run once the file is on the target is another question than what reports on a commit."""

    def test_only_what_a_person_sets_off_by_hand_never_follows_a_merge(self) -> None:
        by_hand = ("workflow_dispatch", "workflow_call", "issue_comment", "label", "milestone", "discussion",
                   "discussion_comment", "watch", "fork", "gollum", "public", "member", "branch_protection_rule")
        later = ("push", "pull_request", "pull_request_target", "pull_request_review", "pull_request_review_comment",
                 "schedule", "workflow_run", "release", "deployment", "deployment_status", "create", "delete", "issues",
                 "registry_package", "page_build", "status", "check_run", "check_suite", "merge_group",
                 "repository_dispatch", "invented_later")
        for event in by_hand:
            self.assertFalse(triggers.may_run_after_merge(f"on: {event}\n"), event)
        for event in later:
            self.assertTrue(triggers.may_run_after_merge(f"on: {event}\n"), event)
            self.assertTrue(triggers.may_run_after_merge(f"on: [workflow_dispatch, {event}]\n"), event)
        for text in ("on:\n  push:\n    tags: ['v*']\n", "on:\n  pull_request:\n    types: [closed]\n", "on: *x\n", None):
            self.assertTrue(triggers.may_run_after_merge(text), text)
        self.assertFalse(triggers.may_run_after_merge(""))


class ScopeTest(unittest.TestCase):
    PATH = ".github/workflows/ci.yml"

    def scope(self, head: str | None, base: str | None, *, path: str = PATH, default: Any = BASE,
              there: str | None = "") -> triggers.Scope:
        files = {HEAD: head, BASE: base, TIP: there}
        return triggers.scope([("CI", path)], lambda commit, _: files[commit], head=HEAD, base=BASE, branch=BRANCH,
                              target="main", default=lambda: default)

    def test_expected_possible_and_excluded(self) -> None:
        tags = "on:\n  push:\n    tags: ['v*']\n"
        both = "on: [push, pull_request]\n"
        self.assertEqual(self.scope(tags, tags), triggers.Scope(excluded=("CI",)))
        self.assertFalse(self.scope(tags, tags))
        self.assertEqual(self.scope(both, both).expected, ((self.PATH, "pull_request"), (self.PATH, "push")))
        for head, base in (
            (None, tags), (tags, None), ("on: *x\n", tags),
            (tags, both),  # the change took the check away from itself
            ("", both),    # it removed the file
            ("on:\n  push:\n    paths: [src/**]\n", tags),
        ):
            with self.subTest(head=head, base=base):
                found = self.scope(head, base)
                self.assertEqual((found.expected, found.possible, found.excluded), ((), ("CI",), ()))
        # A new workflow file runs from the head at once.
        self.assertEqual(self.scope("on: push\n", "").expected, ((self.PATH, "push"),))

    def test_pull_request_target_follows_the_file_of_the_default_branch(self) -> None:
        """Since December 2025 GitHub takes it from there, whatever branch the pull request aims at."""
        target, tags = "on: pull_request_target\n", "on:\n  push:\n    tags: ['v*']\n"
        self.assertEqual(self.scope("", target).expected, ((self.PATH, "pull_request_target"),))
        self.assertEqual(self.scope("", "", default=TIP, there=target).expected, ((self.PATH, "pull_request_target"),))
        self.assertEqual(self.scope(tags, tags, default=TIP, there=target).expected,
                         ((self.PATH, "pull_request_target"),))
        # The file of the target and the one of the change have no say in it.
        self.assertEqual(self.scope(target, target, default=TIP, there=tags).excluded, ("CI",))
        # A default branch that cannot be read may hold it.
        self.assertEqual(self.scope(tags, tags, default=None).possible, ("CI",))
        self.assertEqual(self.scope(tags, tags, default=TIP, there=None).possible, ("CI",))

    def test_a_file_that_is_on_no_branch_that_counts_cannot_run(self) -> None:
        self.assertEqual(self.scope("", "").excluded, ("CI",))
        self.assertEqual(self.scope("", "", default=TIP, there="").excluded, ("CI",))
        self.assertEqual(self.scope("", "", default=TIP, there="on: push\n").excluded, ("CI",))
        self.assertEqual(self.scope("", "", default=TIP, there="on: workflow_run\n").possible, ("CI",))

    def test_the_two_workflows_of_github_that_never_run_for_a_pull_request(self) -> None:
        for path in ("dynamic/dependabot/dependabot-updates", "dynamic/pages/pages-build-deployment"):
            with self.subTest(path=path):
                self.assertEqual(self.scope(None, None, path=path).excluded, ("CI",))
                after = triggers.scope([("CI", path)], lambda commit, _: "", head=HEAD, branch="main")
                self.assertEqual(after.possible, ("CI",))

    def test_a_workflow_github_defines_itself_is_possible(self) -> None:
        for path in ("dynamic/github-code-scanning/codeql", "dynamic/dependabot/dependabot-updates/x", "", ".github/workflows/../x.yml", ".github/workflows/a b.yml"):
            with self.subTest(path=path):
                self.assertEqual(self.scope("on: release\n", "on: release\n", path=path).possible, ("CI",))


if __name__ == "__main__":
    unittest.main()
