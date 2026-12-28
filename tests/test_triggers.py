"""Which workflows can report on a commit, read from their files (F14)."""

from __future__ import annotations

import unittest

import _support  # noqa: F401

from gvidanto import triggers
from gvidanto.triggers import MAYBE, NO, YES

HEAD, BASE = "a" * 40, "b" * 40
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
            "on:\n  schedule:\n    - cron: '0 3 * * *'\n  workflow_dispatch:\n    inputs:\n      why:\n        required: true": {
                "schedule": {}, "workflow_dispatch": {}},
        }
        for text, events in cases.items():
            for shape in ("name: CI\n" + text + JOBS, "\ufeff---\n# head\n" + text.replace("\n", "\r\n") + JOBS):
                with self.subTest(text=text):
                    self.assertEqual(triggers.read(shape), events)

    def test_what_is_not_understood_in_full_proves_nothing(self) -> None:
        cases = (
            "", "name: CI" + JOBS, "on: {push: {tags: ['v*']}}", "on: *events", "on: &events push", "on: !x push",
            "on:\n  <<: *base\n  push:", "on:\n\tpush:", "on: push\non: release", "on: |\n  push", "on:",
            "on: [push,\n  pull_request]", "on:\n  push: {tags: ['v*']}", "on:\n  push:\n  push:", "{on: push}",
            "on: 'pu''sh'", "on: \"push\\n\"", "on:\n  push:\n release:", "? on\n: push",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertIsNone(triggers.read(text))
        self.assertIsNone(triggers.read("on: push\n" + "#" * triggers.MAX_FILE))

    def test_one_unclear_event_leaves_the_others_known(self) -> None:
        found = triggers.read("on:\n  push:\n    tags: *all\n  pull_request:\n" + JOBS)
        self.assertEqual(found, {"push": None, "pull_request": {}})


class VerdictTest(unittest.TestCase):
    def test_each_event_and_filter(self) -> None:
        cases = [
            ("push", {}, YES), ("push", {"tags": ["v*"]}, NO), ("push", {"tags-ignore": ["v*"]}, NO),
            ("push", {"branches": ["main"]}, NO), ("push", {"branches": ["main"], "tags": ["v*"]}, NO),
            ("push", {"branches": ["**"]}, YES), ("push", {"branches": ["*"]}, NO),
            ("push", {"branches": ["gvidanto/**"]}, YES), ("push", {"branches": ["**", "!gvidanto/**"]}, MAYBE),
            ("push", {"branches": ["release-[0-9]"]}, MAYBE), ("push", {"branches-ignore": ["gvidanto/**"]}, NO),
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
        # After the merge there is no pull request: only the push to the target counts.
        self.assertEqual(triggers.verdict("pull_request", {}, branch="main", target=None), NO)


class ScopeTest(unittest.TestCase):
    PATH = ".github/workflows/ci.yml"

    def scope(self, head: str | None, base: str | None, *, path: str = PATH) -> triggers.Scope:
        files = {HEAD: head, BASE: base}
        return triggers.scope([("CI", path)], lambda commit, _: files[commit], head=HEAD, base=BASE, branch=BRANCH,
                              target="main")

    def test_expected_possible_and_excluded(self) -> None:
        tags = "on:\n  push:\n    tags: ['v*']\n"
        both = "on: [push, pull_request]\n"
        self.assertEqual(self.scope(tags, tags), triggers.Scope(excluded=("CI",)))
        self.assertFalse(self.scope(tags, tags))
        self.assertEqual(self.scope(both, both).expected, ((self.PATH, "pull_request"), (self.PATH, "push")))
        for head, base in (
            (None, tags), (tags, None), ("on: *x\n", tags), ("", ""),
            (tags, both),  # the change took the check away from itself
            ("", both),    # it removed the file
            ("on:\n  push:\n    paths: [src/**]\n", tags),
        ):
            with self.subTest(head=head, base=base):
                found = self.scope(head, base)
                self.assertEqual((found.expected, found.possible, found.excluded), ((), ("CI",), ()))
        # A new workflow file runs from the head at once.
        self.assertEqual(self.scope("on: push\n", "").expected, ((self.PATH, "push"),))

    def test_pull_request_target_follows_the_file_of_the_base(self) -> None:
        target = "on: pull_request_target\n"
        self.assertEqual(self.scope("", target).expected, ((self.PATH, "pull_request_target"),))
        self.assertEqual(self.scope(target, "").expected, ())

    def test_a_workflow_github_defines_itself_is_possible(self) -> None:
        for path in ("dynamic/github-code-scanning/codeql", "", ".github/workflows/../x.yml", ".github/workflows/a b.yml"):
            with self.subTest(path=path):
                self.assertEqual(self.scope("on: release\n", "on: release\n", path=path).possible, ("CI",))


if __name__ == "__main__":
    unittest.main()
