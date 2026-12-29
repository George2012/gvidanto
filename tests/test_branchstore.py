"""The store on a service branch, against a real remote in a directory (P2-AC2, P2-AC3)."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import _support  # noqa: F401
from _support import FakeClock, real_git

from gvidanto import branchstore, lease, locks, state as state_module
from gvidanto.branchstore import CLAIM_NAME, BranchStore
from gvidanto.errors import (
    GitError,
    LeaseHeld,
    NoActiveRun,
    ProjectError,
    StateError,
    StoreConflict,
    ValidationError,
)
from gvidanto.store import LocalStore

PROJECT = "reports-export"
VIEWS = state_module.VIEW_NAMES
BRANCH = "gvidanto/_state/main"
REF = "refs/heads/" + BRANCH
ONE = "session-0001"
TWO = "session-0002"


def new_state(project_id: str = PROJECT, **repo: str) -> dict:
    """A run that has just started; the request is not ASCII on purpose."""
    detection = {"mode": "GOAL", "stages": [], "evidence": [], "ambiguous_order": False}
    return state_module.new_state(
        project_id=project_id, request_text="Добавить экспорт отчёта", mode="GOAL", detection=detection,
        target="main", now="2030-01-01T00:00:00Z", slug="example/reports", **repo,
    )


def snapshot(base: Path) -> dict[str, bytes | None]:
    """Every directory (``None``) and every file (its bytes) below ``base``."""
    return {
        item.relative_to(base).as_posix(): (item.read_bytes() if item.is_file() else None)
        for item in sorted(base.rglob("*"))
    }


class Remote(unittest.TestCase):
    """A bare repository with a ``main`` branch, and clones of it."""

    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="gvidanto-branchstore-"))
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.remote = self.base / "remote.git"
        self.remote.mkdir()
        real_git(self.remote, "init", "--quiet", "--bare", "--initial-branch=main")
        seed = self.clone("seed", checkout=False)
        (seed / "README.md").write_bytes(b"# Reports\n")
        real_git(seed, "add", "-A")
        real_git(seed, "commit", "--quiet", "-m", "Start")
        real_git(seed, "push", "--quiet", "origin", "HEAD:refs/heads/main")
        self.one = self.clone("one")
        self.two = self.clone("two")
        self.clock = FakeClock()

    def clone(self, name: str, checkout: bool = True) -> Path:
        path = self.base / name
        real_git(self.base, "clone", "--quiet", str(self.remote), str(path))
        for key, value in (("user.name", "Example Person"), ("user.email", "person@example.invalid"),
                           ("commit.gpgsign", "false"), ("core.autocrlf", "true")):
            real_git(path, "config", "--local", key, value)
        return path

    def store(self, project: Path) -> BranchStore:
        return BranchStore(project / ".gvidanto", project, target="main", clock=self.clock)

    def head(self) -> str | None:
        found = real_git(self.remote, "for-each-ref", "--format=%(objectname)", REF).strip()
        return found or None

    def tree(self, commit: str | None = None) -> list[str]:
        return real_git(self.remote, "ls-tree", "-r", "--name-only", commit or REF).split()

    def blob(self, name: str, commit: str | None = None) -> bytes:
        from gvidanto import proc

        return proc.run_bytes(["git", f"--git-dir={self.remote}", "cat-file", "blob", f"{commit or REF}:{name}"]).stdout

    def commits(self) -> list[str]:
        return real_git(self.remote, "rev-list", "--first-parent", REF).split()


class SharedLockTest(Remote):
    def test_the_holder_sets_the_timeout_for_both_kinds_of_writer_and_the_guard(self) -> None:
        branch = self.store(self.one)
        local = LocalStore(branch.root, self.clock)
        branch.root.mkdir()
        self.clock.step = 0
        # A writer nobody can ask, as on a system that does not say when a process started: the age decides.
        unknown = mock.patch.object(locks, "stamp", lambda: {"pid": 1})
        unknown.start()
        self.addCleanup(unknown.stop)
        for holder, other in ((branch, local), (local, branch)):
            with self.subTest(holder=type(holder).__name__):
                token = holder._acquire(self.clock())
                self.clock.advance(holder.lock_stale_seconds)
                for contender in (local, branch):
                    with self.assertRaises(StoreConflict):
                        contender._acquire(self.clock())
                with self.assertRaises(StoreConflict), LocalStore.guard(branch.root, self.clock):
                    self.fail("the guard took a live lock")
                self.clock.advance(1)
                replacement = other._acquire(self.clock())
                holder._release(token)
                with self.assertRaises(StoreConflict):
                    holder._acquire(self.clock())
                other._release(replacement)


class ReadOnlyRunTest(Remote):
    def test_every_record_comes_from_one_commit_and_nothing_changes(self) -> None:
        """The report reads a run as one commit of the branch holds it (P5A)."""
        store = self.store(self.one)
        current = store.create(new_state(), events=[{"event": "started"}])
        current["prep"] = "PLAN"
        store.save(current, expected_revision=0, events=[{"event": "planned"}])
        head = self.head()
        # Git may fetch the commit, as status does: its object store and the remote-tracking reference of the
        # service branch may change. No file outside .git, no branch and no tag changes.
        def outside_git() -> dict:
            return {name: data for name, data in snapshot(self.two).items() if not name.startswith(".git/")}

        refs = real_git(self.two, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads", "refs/tags")
        before = outside_git()
        found = self.store(self.two).read_only_run(PROJECT)
        self.assertEqual(found["source"], {"store": "branch", "branch": BRANCH, "commit": head})
        self.assertTrue(found["consistent"])
        self.assertEqual(sorted(found["files"]), ["events.jsonl", "state.json"])
        self.assertEqual(found["files"]["state.json"], self.blob(f"projects/{PROJECT}/state.json", head))
        self.assertEqual([json.loads(line)["seq"] for line in found["files"]["events.jsonl"].splitlines()], [1, 2])
        self.assertEqual(outside_git(), before)
        self.assertEqual(
            real_git(self.two, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads", "refs/tags"), refs
        )
        self.assertEqual(self.head(), head)
        with self.assertRaises(NoActiveRun):
            self.store(self.two).read_only_run("another-run")


    def test_one_head_for_every_read_and_no_write_while_it_is_pinned(self) -> None:
        store = self.store(self.one)
        current = store.create(new_state())
        first = self.head()
        reader = self.store(self.two)
        with reader.read_only_pinned():
            current["prep"] = "PLAN"
            store.save(current, expected_revision=0, events=[{"event": "planned"}])
            self.assertNotEqual(self.head(), first)
            self.assertEqual(reader.read_only_run(PROJECT)["source"]["commit"], first)
            self.assertEqual(reader.read_only_load(PROJECT)["revision"], 0)
            with self.assertRaises(StateError):
                reader.append_event(PROJECT, {"event": "noted"})
        self.assertEqual(reader.read_only_run(PROJECT)["source"]["commit"], self.head())


class ChangeSetTest(Remote):
    def test_a_new_run_is_one_commit_without_a_parent(self) -> None:
        self.assertIsNone(self.head())
        store = self.store(self.one)
        stored = store.create(new_state())
        self.assertEqual(len(self.commits()), 1)
        self.assertEqual(real_git(self.remote, "rev-list", "--parents", "-n", "1", REF).split(), [self.head()])
        self.assertEqual(sorted(self.tree()),
                         sorted(["gvidanto.json", *[f"projects/{PROJECT}/{name}" for name in ("state.json", *VIEWS)]]))
        self.assertEqual(real_git(self.remote, "log", "-1", "--format=%s", REF).strip(), f"gvidanto: {PROJECT} r0")
        self.assertEqual(json.loads(self.blob(f"projects/{PROJECT}/state.json"))["views"], stored["views"])

    def test_the_directory_and_the_branch_hold_the_same_bytes(self) -> None:
        store = self.store(self.one)
        current = store.create(new_state(), events=[{"event": "started"}])
        current["prep"] = "PLAN"
        store.save(current, expected_revision=0, events=[{"event": "planned", "note": "строка"}])
        root = self.one / ".gvidanto"
        for name in self.tree():
            with self.subTest(name=name):
                data = self.blob(name)
                self.assertEqual((root / name).read_bytes(), data)
                self.assertNotIn(b"\r", data)  # the clone converts line ends; the store does not
        for name in VIEWS:
            data = self.blob(f"projects/{PROJECT}/{name}")
            self.assertEqual(hashlib.sha256(data).hexdigest(), current["views"][name])
        marker = json.loads((root / branchstore.MARKER_NAME).read_text(encoding="utf-8"))
        self.assertEqual(marker, {"schema": 1, "remote": "origin", "branch": BRANCH, "commit": self.head()})

    def test_every_change_set_is_one_commit_on_the_one_before(self) -> None:
        store = self.store(self.one)
        current = store.create(new_state())
        first = self.head()
        current["prep"] = "PLAN"
        store.save(current, expected_revision=0, events=[{"event": "planned"}])
        second = self.head()
        store.append_event(PROJECT, {"event": "noted"})
        third = self.head()
        self.assertEqual(self.commits(), [third, second, first])
        self.assertEqual(real_git(self.remote, "log", "--format=%s", REF).split("\n")[:3],
                         [f"gvidanto: {PROJECT}", f"gvidanto: {PROJECT} r1", f"gvidanto: {PROJECT} r0"])
        self.assertEqual([item["event"] for item in store.events(PROJECT)][-2:], ["planned", "noted"])
        self.assertEqual(store.load(PROJECT)["revision"], 1)

    def test_reviews_and_verifications_are_kept_on_the_branch(self) -> None:
        store = self.store(self.one)
        store.create(new_state())
        head = "a" * 40
        report = {"verdict": "PASS", "round": 1, "head_sha": head, "note": "token ghp_" + "a1B2" * 9}
        path = store.write_review(PROJECT, "p1", head, 1, report)
        self.assertTrue(path.is_file())
        name = f"projects/{PROJECT}/reviews/p1/{head}/1.json"
        self.assertIn(name, self.tree())
        self.assertNotIn(b"ghp_", self.blob(name))
        before = self.head()
        store.write_review(PROJECT, "p1", head, 1, report)  # the same report again changes nothing
        self.assertEqual(self.head(), before)
        with self.assertRaises(StoreConflict):
            store.write_review(PROJECT, "p1", head, 1, {**report, "verdict": "CHANGES_REQUESTED"})
        self.assertEqual(self.head(), before)
        first = store.write_verification(PROJECT, "p1", head, {"sha": head, "passed": True})
        second = store.write_verification(PROJECT, "p1", head, {"sha": head, "passed": False})
        self.assertEqual((first.name, second.name), (f"{head}-1.json", f"{head}-2.json"))
        self.assertIn(f"projects/{PROJECT}/verifications/p1/{head}-2.json", self.tree())

    def test_nothing_of_the_users_checkout_is_touched(self) -> None:
        (self.one / "notes.txt").write_bytes(b"work in progress\n")
        real_git(self.one, "add", "notes.txt")
        before = {name: real_git(self.one, *args) for name, args in {
            "head": ("rev-parse", "HEAD"), "branch": ("symbolic-ref", "HEAD"),
            "index": ("ls-files", "--stage"), "branches": ("for-each-ref", "refs/heads"),
        }.items()}
        store = self.store(self.one)
        current = store.create(new_state())
        current["prep"] = "PLAN"
        store.save(current, expected_revision=0)
        after = {name: real_git(self.one, *args) for name, args in {
            "head": ("rev-parse", "HEAD"), "branch": ("symbolic-ref", "HEAD"),
            "index": ("ls-files", "--stage"), "branches": ("for-each-ref", "refs/heads"),
        }.items()}
        self.assertEqual(after, before)
        self.assertEqual((self.one / "notes.txt").read_bytes(), b"work in progress\n")

    def test_the_service_branch_shares_nothing_with_the_target_and_is_never_merged(self) -> None:
        main = real_git(self.remote, "rev-parse", "refs/heads/main").strip()
        store = self.store(self.one)
        current = store.create(new_state())
        store.save(current, expected_revision=0)
        self.assertEqual(real_git(self.remote, "rev-parse", "refs/heads/main").strip(), main)
        self.assertEqual(real_git(self.remote, "rev-list", "--count", f"{main}..{REF}").strip(), "2")
        self.assertEqual(real_git(self.remote, "rev-list", "--count", f"{REF}..{main}").strip(), "1")
        with self.assertRaises(Exception):
            real_git(self.remote, "merge-base", main, REF)

    def test_a_write_outside_a_change_set_is_refused(self) -> None:
        store = self.store(self.one)
        with self.assertRaises(StateError):
            store._put(store.root / "gvidanto.json", "{}")
        self.assertFalse((store.root / "gvidanto.json").exists())


class TwoCheckoutsTest(Remote):
    def started(self) -> tuple[BranchStore, BranchStore]:
        first, second = self.store(self.one), self.store(self.two)
        first.create(new_state())
        return first, second

    def test_another_checkout_reads_what_the_first_wrote(self) -> None:
        first, second = self.started()
        self.assertEqual(second.active_project(), PROJECT)
        self.assertEqual(second.load(PROJECT), first.load(PROJECT))
        self.assertEqual(snapshot(self.two / ".gvidanto" / "projects"), snapshot(self.one / ".gvidanto" / "projects"))
        with self.assertRaises(StoreConflict):
            second.create(new_state("another-run"))

    def test_a_writer_that_read_an_older_revision_gets_a_conflict_and_reads_again(self) -> None:
        first, second = self.started()
        mine, theirs = first.load(PROJECT), second.load(PROJECT)
        mine["prep"] = "PLAN"
        first.save(mine, expected_revision=0)
        head = self.head()
        theirs["mode"] = "PLAN"
        with self.assertRaises(StoreConflict):
            second.save(theirs, expected_revision=0)
        self.assertEqual((theirs["revision"], self.head()), (0, head))
        again = second.load(PROJECT)
        self.assertEqual((again["revision"], again["prep"]), (1, "PLAN"))
        again["mode"] = "PLAN"
        second.save(again, expected_revision=1)
        self.assertEqual(first.load(PROJECT)["revision"], 2)
        self.assertEqual(len(self.commits()), 3)

    def test_two_pushes_at_once_the_remote_takes_one(self) -> None:
        first, second = self.started()
        mine, theirs = first.load(PROJECT), second.load(PROJECT)
        mine["prep"] = "PLAN"
        theirs["mode"] = "PLAN"
        push = second._push

        def late(commit: str) -> None:
            first.save(mine, expected_revision=0)  # the other writer gets there between the read and the push
            push(commit)

        second._push = late  # type: ignore[method-assign]
        with self.assertRaises(StoreConflict) as caught:
            second.save(theirs, expected_revision=0)
        # The change is made again on the branch as it is now, and there its revision is another one.
        self.assertEqual(caught.exception.detail, {"stored": 1, "expected": 0})
        name = f"projects/{PROJECT}/state.json"
        self.assertEqual((self.two / ".gvidanto" / name).read_bytes(), self.blob(name))  # nothing of the push that lost
        self.assertEqual((theirs["revision"], second.recorded), (0, None))
        second._push = push  # type: ignore[method-assign]
        self.assertEqual(second.load(PROJECT)["prep"], "PLAN")
        self.assertEqual(len(self.commits()), 2)

    def test_an_entry_of_somebody_else_in_between_does_not_break_a_save(self) -> None:
        """D-184: a commit that leaves the revision alone costs a second push and no conflict."""
        first, second = self.started()
        current = second.load(PROJECT)
        current["prep"] = "PLAN"
        push, pushes = second._push, []

        def late(commit: str) -> None:
            if not pushes:
                first.append_event(PROJECT, {"event": "noted"})
            pushes.append(commit)
            push(commit)

        second._push = late  # type: ignore[method-assign]
        second.save(current, expected_revision=0, events=[{"event": "planned"}])
        self.assertEqual((len(pushes), current["revision"], second.recorded), (2, 1, (PROJECT, 1)))
        self.assertEqual([item["event"] for item in first.events(PROJECT)][-2:], ["noted", "planned"])

    def test_a_push_without_an_answer_that_somebody_wrote_on_already_is_found(self) -> None:
        first, second = self.started()
        current = first.load(PROJECT)
        current["prep"] = "PLAN"
        second.load(PROJECT)
        push = first._push

        def silent(commit: str) -> None:
            push(commit)
            second.append_event(PROJECT, {"event": "noted"})
            raise GitError("the connection was closed before the answer")

        first._push = silent  # type: ignore[method-assign]
        first.save(current, expected_revision=0)
        first._push = push  # type: ignore[method-assign]
        self.assertEqual((current["revision"], first.load(PROJECT)["revision"], len(self.commits())), (1, 1, 3))

    def test_a_push_of_which_nothing_can_be_read_says_that_it_is_not_known(self) -> None:
        first, _ = self.started()
        current = first.load(PROJECT)
        push, look, down = first._push, first._remote_head, []

        def silent(commit: str) -> None:
            push(commit)
            down.append(True)
            raise GitError("the connection was closed before the answer")

        def head() -> Any:
            if down:
                raise GitError("the remote does not answer")
            return look()

        first._push, first._remote_head = silent, head  # type: ignore[method-assign]
        with self.assertRaises(GitError) as caught:
            first.save(current, expected_revision=0)
        self.assertIn("not known whether this change was recorded", str(caught.exception))

    def test_two_writers_that_say_the_same_make_two_commits(self) -> None:
        """Else the second push would be "up to date", and both would take the one commit for theirs."""
        first, second = self.started()
        one, two = first.load(PROJECT), second.load(PROJECT)
        push = second._push

        def late(commit: str) -> None:
            first._clock = second._clock = lambda: "2030-01-01T01:00:00Z"
            first.save(one, expected_revision=0)
            push(commit)

        second._clock = lambda: "2030-01-01T01:00:00Z"
        second._push = late  # type: ignore[method-assign]
        with mock.patch.dict(os.environ, {"GIT_AUTHOR_DATE": "1893456000 +0000", "GIT_COMMITTER_DATE": "1893456000 +0000"}):
            with self.assertRaises(StoreConflict):
                second.save(two, expected_revision=0)

    def test_two_managers_start_at_once_and_exactly_one_proceeds(self) -> None:
        first, second = self.started()
        now = "2030-01-01T00:10:00Z"
        mine, theirs = first.load(PROJECT), second.load(PROJECT)
        self.assertEqual((lease.status(mine, ONE, now), lease.status(theirs, TWO, now)), (lease.FREE, lease.FREE))
        lease.acquire(mine, ONE, now)
        lease.acquire(theirs, TWO, now)
        outcomes = []
        for store, value in ((first, mine), (second, theirs)):
            try:
                store.save(value, expected_revision=0)
                outcomes.append("proceeds")
            except StoreConflict:
                outcomes.append("conflict")
        self.assertEqual(outcomes, ["proceeds", "conflict"])
        seen = second.load(PROJECT)
        self.assertEqual((seen["lease"]["owner"], seen["lease"]["generation"]), (ONE, 1))
        with self.assertRaises(LeaseHeld):
            lease.acquire(seen, TWO, now)
        # After the lease ended the second manager takes it, with the next generation.
        later = "2030-01-01T00:30:00Z"
        lease.acquire(seen, TWO, later)
        second.save(seen, expected_revision=1)
        back = first.load(PROJECT)
        with self.assertRaises(LeaseHeld):
            lease.confirm(back, ONE, 1, later)
        self.assertEqual(back["lease"]["generation"], 2)

    def test_a_push_that_landed_without_an_answer_is_found_and_not_repeated(self) -> None:
        first, _ = self.started()
        current = first.load(PROJECT)
        current["prep"] = "PLAN"
        push = first._push

        def silent(commit: str) -> None:
            push(commit)
            raise GitError("the connection was closed before the answer")

        first._push = silent  # type: ignore[method-assign]
        first.save(current, expected_revision=0)
        self.assertEqual((current["revision"], len(self.commits())), (1, 2))
        first._push = push  # type: ignore[method-assign]
        self.assertEqual(first.load(PROJECT)["revision"], 1)

    def test_a_push_the_remote_refuses_for_its_own_reason_is_not_a_conflict(self) -> None:
        first, _ = self.started()
        current = first.load(PROJECT)
        current["prep"] = "PLAN"

        def refused(commit: str) -> None:
            raise GitError("git push failed with exit code 1: GH013: Repository rule violations found")

        first._push = refused  # type: ignore[method-assign]
        before = snapshot(self.one / ".gvidanto")
        with self.assertRaises(GitError) as caught:
            first.save(current, expected_revision=0)
        self.assertNotIsInstance(caught.exception, StoreConflict)
        self.assertEqual(snapshot(self.one / ".gvidanto"), before)
        self.assertEqual((current["revision"], len(self.commits())), (0, 1))

    def test_a_crash_between_the_push_and_the_directory_loses_nothing(self) -> None:
        first, _ = self.started()
        current = first.load(PROJECT)
        current["prep"] = "PLAN"
        first.save(current, expected_revision=0)
        root = self.one / ".gvidanto"
        # As if the process had stopped right after the push of revision 1.
        marker = json.loads((root / branchstore.MARKER_NAME).read_text(encoding="utf-8"))
        marker["commit"] = self.commits()[1]
        (root / branchstore.MARKER_NAME).write_text(json.dumps(marker), encoding="utf-8")
        old = self.blob(f"projects/{PROJECT}/state.json", self.commits()[1])
        (root / "projects" / PROJECT / "state.json").write_bytes(old)
        self.assertEqual(self.store(self.one).load(PROJECT)["revision"], 1)


class HooksTest(Remote):
    def test_no_hook_of_the_checkout_runs_on_the_store_s_push(self) -> None:
        hooks = self.one / ".git" / "hooks"
        marker = self.base / "hook-ran"
        hook = hooks / "pre-push"
        hook.write_text(f"#!/bin/sh\necho ran > '{marker.as_posix()}'\nexit 1\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)
        store = self.store(self.one)
        current = store.create(new_state())
        current["prep"] = "PLAN"
        store.save(current, expected_revision=0)
        self.assertFalse(marker.exists())
        self.assertEqual(len(self.commits()), 2)


class PushTargetTest(Remote):
    """Review of phase 2, finding 1: the store's push is held to the check of every other push (D-053)."""

    def github_run(self) -> dict:
        return new_state(backend="rest", host="github.com")

    def point_pushes_at(self, url: str) -> None:
        # Fetches still come from the directory; only where a push goes is rewritten.
        real_git(self.one, "config", "--local", f"url.{url}.pushInsteadOf", str(self.remote))

    def test_a_github_run_is_not_pushed_where_origin_is_not_its_repository(self) -> None:
        store = self.store(self.one)
        with self.assertRaises(ProjectError) as caught:
            store.create(self.github_run())
        self.assertIn("not pushed", str(caught.exception))
        self.assertIn("not a GitHub repository", str(caught.exception))
        self.assertIsNone(self.head())
        self.assertFalse((self.one / ".gvidanto" / "projects" / PROJECT).exists())

    def test_a_push_url_rewritten_to_another_repository_is_refused(self) -> None:
        self.point_pushes_at("https://github.com/someone/else")
        store = self.store(self.one)
        with self.assertRaises(ProjectError) as caught:
            store.create(self.github_run())
        self.assertIn("github.com/someone/else", str(caught.exception))
        self.assertIn("example/reports", str(caught.exception))
        self.assertIsNone(self.head())

    def test_the_repository_named_by_the_start_is_checked_before_the_state_exists(self) -> None:
        store = BranchStore(self.one / ".gvidanto", self.one, target="main", clock=self.clock,
                            repo=("github.com", "example/reports"))
        with self.assertRaises(ProjectError):
            store.create(new_state())
        self.assertIsNone(self.head())

    def test_a_run_off_github_pushes_to_the_directory_it_was_given(self) -> None:
        store = self.store(self.one)
        store.create(new_state())
        self.assertEqual(len(self.commits()), 1)


class RefusalsTest(Remote):
    def test_a_rewritten_or_deleted_service_branch_is_reported_not_followed(self) -> None:
        store = self.store(self.one)
        current = store.create(new_state())
        first = self.head()
        current["prep"] = "PLAN"
        store.save(current, expected_revision=0)
        real_git(self.remote, "update-ref", REF, first)  # somebody moved the branch back
        with self.assertRaises(ValidationError) as caught:
            store.load(PROJECT)
        self.assertIn("rewritten", str(caught.exception))
        with self.assertRaises(ValidationError):
            store.save(current, expected_revision=1)
        real_git(self.remote, "update-ref", "-d", REF)
        with self.assertRaises(ValidationError) as caught:
            store.load(PROJECT)
        self.assertIn("gone", str(caught.exception))

    def test_a_tree_the_store_did_not_write_is_refused(self) -> None:
        store = self.store(self.one)
        store.create(new_state())
        base = self.head()
        link = real_git(self.remote, "hash-object", "-w", "--stdin", input="../../outside").strip()
        for mode, kind, name in (("120000", "blob", "link"), ("100755", "blob", "run.sh"), ("100644", "blob", ".hidden"),
                                 ("100644", "blob", "nul.json"), ("100644", "blob", "ends-with-a-dot.")):
            with self.subTest(name=name):
                inner = real_git(self.remote, "mktree", input=f"{mode} {kind} {link}\t{name}\n").strip()
                projects = real_git(self.remote, "mktree", input=f"040000 tree {inner}\todd\n").strip()
                root = real_git(self.remote, "mktree", input=f"040000 tree {projects}\tprojects\n").strip()
                commit = real_git(self.remote, "commit-tree", "-p", base, "-m", "odd", root).strip()
                real_git(self.remote, "update-ref", REF, commit)
                with self.assertRaises(ValidationError) as caught:
                    self.store(self.two).load(PROJECT)
                self.assertIn("did not write", str(caught.exception))
                self.assertFalse((self.two / ".gvidanto" / "projects" / "odd").exists())
                real_git(self.remote, "update-ref", REF, base)
                shutil.rmtree(self.two / ".gvidanto", ignore_errors=True)

    def test_a_refused_tree_leaves_none_of_its_files_behind(self) -> None:
        store = self.store(self.one)
        store.create(new_state())
        base = self.head()
        self.store(self.two).load(PROJECT)
        # The claim on a new copy goes when a second store object uses it (D-116); everything else stays.
        def copied() -> dict[str, bytes | None]:
            return {name: data for name, data in snapshot(self.two / ".gvidanto").items() if name != CLAIM_NAME}

        before = copied()
        # Somebody else commits a changed state together with a file the store never writes.
        three = self.clone("three")
        real_git(three, "fetch", "--quiet", "origin", REF)
        real_git(three, "checkout", "--quiet", "-b", "other", "FETCH_HEAD")
        state_file = three / "projects" / PROJECT / "state.json"
        state_file.write_text(state_file.read_text(encoding="utf-8").replace('"revision": 0', '"revision": 0 '),
                              encoding="utf-8")
        (three / "projects" / "zz-odd").mkdir()
        (three / "projects" / "zz-odd" / "run.sh").write_text("echo\n", encoding="utf-8")
        real_git(three, "add", "-A")
        real_git(three, "update-index", "--chmod=+x", "projects/zz-odd/run.sh")
        real_git(three, "commit", "--quiet", "-m", "other")
        real_git(three, "push", "--quiet", "origin", f"HEAD:{REF}")
        with self.assertRaises(ValidationError):
            self.store(self.two).load(PROJECT)
        self.assertEqual(copied(), before)
        # Moved back, the branch is again what the directory holds.
        real_git(self.remote, "update-ref", REF, base)
        self.assertEqual(self.store(self.two).load(PROJECT)["revision"], 0)
        self.assertEqual(copied(), before)

    def test_a_file_beside_the_store_stays_on_the_branch_and_is_not_copied(self) -> None:
        store = self.store(self.one)
        store.create(new_state())
        base = self.head()
        note = real_git(self.remote, "hash-object", "-w", "--stdin", input="by hand\n").strip()
        listing = real_git(self.remote, "ls-tree", base) + f"100644 blob {note}\tREADME.md\n"
        commit = real_git(self.remote, "commit-tree", "-p", base, "-m", "note",
                          real_git(self.remote, "mktree", input=listing).strip()).strip()
        real_git(self.remote, "update-ref", REF, commit)
        current = store.load(PROJECT)
        self.assertFalse((self.one / ".gvidanto" / "README.md").exists())
        current["prep"] = "PLAN"
        store.save(current, expected_revision=0)
        self.assertIn("README.md", self.tree())

    def test_a_checkout_with_a_local_store_is_not_taken_over(self) -> None:
        LocalStore(self.one / ".gvidanto", self.clock).create(new_state())
        before = snapshot(self.one / ".gvidanto")
        for call in (lambda: self.store(self.one).load(PROJECT), lambda: self.store(self.one).create(new_state("other-run"))):
            with self.assertRaises(StoreConflict) as caught:
                call()
            self.assertIn("local store", str(caught.exception))
        self.assertEqual(snapshot(self.one / ".gvidanto"), before)
        self.assertIsNone(self.head())

    def test_a_checkout_follows_one_service_branch(self) -> None:
        self.store(self.one).create(new_state())
        other = BranchStore(self.one / ".gvidanto", self.one, target="release", clock=self.clock)
        with self.assertRaises(StoreConflict):
            other.load(PROJECT)

    def test_reading_for_a_report_creates_nothing(self) -> None:
        first, second = self.store(self.one), self.store(self.two)
        with self.assertRaises(NoActiveRun):
            second.read_only_load(PROJECT)
        created = first.create(new_state())
        self.assertEqual(second.read_only_load(PROJECT), state_module.validate_state(created))
        self.assertFalse((self.two / ".gvidanto").exists())
        with self.assertRaises(NoActiveRun):
            second.read_only_load("another-run")
        with self.assertRaises(ValidationError):
            second.read_only_load("../x")

    def test_the_index_for_a_report_is_read_from_the_branch_and_changes_no_file(self) -> None:
        """Review round 1, F9: ``status`` with a service branch reads only."""
        first, second = self.store(self.one), self.store(self.two)
        self.assertIsNone(second.read_only_index()["active"])
        current = first.create(new_state())
        self.assertEqual(second.read_only_index()["active"], PROJECT)
        self.assertFalse((self.two / ".gvidanto").exists())
        second.load(PROJECT)  # the second checkout follows the branch from now on
        before = snapshot(self.two / ".gvidanto")
        current["prep"] = "PLAN"
        first.save(current, expected_revision=0)
        self.assertEqual(second.read_only_index()["active"], PROJECT)
        self.assertEqual(second.read_only_load(PROJECT)["revision"], 1)
        self.assertEqual(snapshot(self.two / ".gvidanto"), before)  # still revision 0 on disk

    def test_an_unreachable_remote_is_an_error_and_not_an_empty_store(self) -> None:
        store = self.store(self.one)
        store.create(new_state())
        shutil.move(str(self.remote), str(self.base / "moved.git"))
        with self.assertRaises(GitError):
            store.load(PROJECT)
        with self.assertRaises(GitError):
            self.store(self.two).active_project()


if __name__ == "__main__":
    unittest.main()
