"""A run closed while its action is under way: nothing new is sent, what was sent is recorded (ARCH, D-133)."""

from __future__ import annotations

import json
import unittest
from typing import Any
from unittest import mock

import _support  # noqa: F401
from _engine_support import MergeScenario, plan_payload, setUpModule, survey_payload, two_phase_plan  # noqa: F401
from _support import real_git

from gvidanto import journal
from gvidanto.closing import CLOSED_REASON
from gvidanto.engine import Engine
from gvidanto.errors import GitError, NoActiveRun, RunClosed, ServerError
from gvidanto.store import LocalStore

QUOTE = {"quote": "Close it."}


class ClosedUnderWayTest(MergeScenario):
    def close(self) -> None:
        self.engine(session="another-session").archive(QUOTE)

    def closed_state(self) -> dict[str, Any]:
        (project_id,) = self.store().read_index()["archived"]
        return self.store().load(project_id)

    def closed_events(self, name: str) -> list[dict[str, Any]]:
        (project_id,) = self.store().read_index()["archived"]
        return [item for item in self.store().events(project_id) if item["event"] == name]

    def assert_closed(self, result: Any, *parts: str) -> None:
        self.assertEqual((result.action["action"], result.action["reason"]), ("NONE", CLOSED_REASON))
        for part in parts:
            self.assertIn(part, result.text)
        self.assertRaises(NoActiveRun, self.engine().step)

    def at_save(self, kind: str) -> Any:
        """Close the run right after the intent of a write of ``kind`` was stored."""
        real = LocalStore.save
        test = self

        def save(store: LocalStore, state: dict[str, Any], **options: Any) -> dict[str, Any]:
            done = real(store, state, **options)
            if any(event.get("event") == "write_intended" and event["key"].startswith(kind + ":")
                   for event in options.get("events", ())):
                test.close()
            return done

        return mock.patch.object(LocalStore, "save", save)

    def test_closed_between_the_intent_and_the_request_no_merge_is_sent(self) -> None:
        before = self.git(self.origin, "rev-parse", "main")
        with self.at_save("merge"):
            result = self.to_gate()
        self.assert_closed(result, "did not happen")
        self.assertEqual(self.git(self.origin, "rev-parse", "main"), before)
        self.assertFalse(self.pulls()[0]["merged"])
        entry = self.closed_state()["operations"][-1]
        self.assertEqual((entry["kind"], entry["status"], entry["error"]),
                         ("merge", "failed", "not sent: the run was closed"))

    def test_closed_before_the_push_nothing_is_published(self) -> None:
        self.to_implement_with_rights()
        with self.at_save("push"):
            result = self.implement(self.last, {"app.py": "def greet(name):\n    return 'Hello, ' + name\n\n\nX = 1\n"})
        self.assert_closed(result, "did not happen")
        self.assertEqual([name for name in self.branches(self.origin) if name.startswith("gvidanto/")], [])
        self.assertEqual(self.pulls(), [])

    def to_implement_with_rights(self) -> None:
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        self.last = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        self.assertEqual(self.last.action["action"], "IMPLEMENT")

    def test_closed_while_the_merge_is_answered_its_result_is_recorded_and_no_phase_follows(self) -> None:
        real = Engine._merge
        test = self

        def merge_then_close(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            test.close()
            return events

        with mock.patch.object(Engine, "_merge", merge_then_close):
            result = self.to_gate(plan=two_phase_plan())
        self.assert_closed(result, "was done")
        state = self.closed_state()
        entry = state["operations"][-1]
        tip = self.git(self.origin, "rev-parse", "main").strip()
        self.assertEqual((entry["kind"], entry["status"], entry["result"]["sha"]), ("merge", "done", tip))
        self.assertEqual((state["execution"]["phases"]["P1"]["merge"]["merge_sha"], state["execution"]["current"]),
                         (tip, "P1"))
        self.assertNotIn("P2", state["execution"]["phases"])
        self.assertEqual(len(self.closed_events("merged")), 1)
        (kept,) = self.closed_events("recorded_after_close")
        self.assertEqual(kept["operations"], [{"key": entry["key"], "status": "done"}])
        (folder,) = (self.project / ".gvidanto" / "history").iterdir()
        told = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(told["status"], "archived")
        self.assertIn(tip, json.dumps(told["report"] if "report" in told else told))

    def test_closed_while_an_action_without_a_write_runs_nothing_of_it_is_kept(self) -> None:
        self.to_implement_with_rights()
        real = Engine._verify
        test = self

        def verify_then_close(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            test.close()
            return events

        with mock.patch.object(Engine, "_verify", verify_then_close):
            result = self.implement(self.last, {"app.py": "def greet(name):\n    return 'Hello, ' + name\n\n\nX = 1\n"})
        self.assert_closed(result)
        self.assertEqual(self.closed_state()["operations"], [])
        self.assertEqual(self.closed_events("verified"), [])

    def test_a_write_that_fails_after_the_close_is_looked_up(self) -> None:
        """The request arrived, its answer was lost, and the run was closed meanwhile: GitHub knows."""
        for after, status in ((True, "done"), (False, "unknown")):
            with self.subTest(arrived=after):
                self.setUp()
                self.to_implement_with_rights()
                engine = self.engine()
                real, test = engine.github.create_pull, self

                def create(*args: Any) -> Any:
                    if after:
                        real(*args)
                    test.close()
                    raise ServerError("bad gateway", status=502)

                worktree = self.project / self.record()["worktree"]
                (worktree / "app.py").write_text("X = 1\n", encoding="utf-8")
                with mock.patch.object(engine.github, "create_pull", create), \
                        mock.patch.object(Engine, "_verify", self.passes):
                    result = engine.submit("IMPLEMENT", self.last.action["expected_revision"], {"summary": "done"})
                self.assert_closed(self.note(result), "was done" if after else "not known")
                state = self.closed_state()
                self.assertEqual([entry["status"] for entry in state["operations"]], ["done", status])
                self.assertEqual(state["execution"]["phases"]["P1"]["pr"], 1 if after else None)
                self.doCleanups()

    @staticmethod
    def passes(engine: Engine, state: Any, pending: Any, now: str) -> Any:
        state["execution"]["phases"]["P1"]["stage"] = "PR"
        return []

    def test_closing_a_run_whose_manager_died_looks_its_open_write_up(self) -> None:
        """The process ended after the merge and before the save; the owner closes the run."""
        real = Engine._merge

        class Died(BaseException):
            pass

        def merge_then_die(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            real(engine, state, pending, now)
            raise Died

        with mock.patch.object(Engine, "_merge", merge_then_die), self.assertRaises(Died):
            self.to_gate()
        self.assertEqual(self.state()["operations"][-1]["status"], journal.INTENDED)
        self.close()
        state = self.closed_state()
        self.assertEqual(state["operations"][-1]["status"], journal.DONE)
        self.assertEqual(state["execution"]["phases"]["P1"]["merge"]["merge_sha"],
                         self.git(self.origin, "rev-parse", "main").strip())
        (event,) = self.closed_events("archived")
        self.assertEqual(event["open_operations"], [state["operations"][-1]["key"]])

    def test_a_write_that_cannot_be_looked_up_stays_unknown(self) -> None:
        self.to_gate(self.needs_approval)
        state = self.state()
        journal.intend(state, journal.key_for("merge", "P1", "a" * 40), kind="merge", phase_id="P1",
                       intent={"pr": 1, "sha": "a" * 40, "method": "squash"}, now=self.clock())
        self.store().save(state, expected_revision=state["revision"])
        engine = self.engine()
        engine.github.fail("get_pull", ServerError("bad gateway"))
        engine.archive(QUOTE)
        entry = self.closed_state()["operations"][-1]
        self.assertEqual(entry["status"], journal.UNKNOWN)
        self.assertIn("could not be looked up", entry["error"])

    def test_a_closed_run_takes_no_save_but_the_record_of_what_was_sent(self) -> None:
        self.to_gate(self.needs_approval)
        state = self.state()
        self.close()
        with self.assertRaises(RunClosed):
            self.store().save(state, expected_revision=state["revision"])
        self.store().save(state, expected_revision=state["revision"], closed=True)

    def test_no_request_is_sent_for_a_run_that_was_closed_paused_or_changed_right_before_it(self) -> None:
        """Every write asks again with nothing between the question and the request, whatever was read before."""
        code = "def greet(name):\n    return 'Hello, ' + name\n\n\nX = 1\n"
        real = Engine._before_send
        for write in ("push", "create", "update", "merge"):
            for change in ("closed", "paused"):
                with self.subTest(write=write, change=change):
                    self.setUp()
                    kind = {"create": "pull_request", "update": "pull_request"}.get(write, write)
                    seen: list[str] = []
                    test = self

                    def change_now() -> None:
                        if change == "closed":  # noqa: B023 - used inside the loop only
                            # Only the list of runs changes: no lookup, no save, no new revision.
                            store = test.store()
                            store.archive(store.active_project())
                        else:
                            test.engine(session="another-session").pause()

                    def ask(engine: Engine, state: Any, key: str) -> None:
                        seen.append(key.split(":", 1)[0])
                        if seen.count(kind) == 2 and key.startswith(kind) and change_now is not None:  # noqa: B023
                            change_now()  # noqa: B023
                        real(engine, state, key)

                    calls = self.requests()
                    with calls[1], mock.patch.object(Engine, "_before_send", ask):
                        if write == "merge":
                            self.to_gate()
                        else:
                            self.to_implement_with_rights()
                            if write == "update":
                                # The pull request exists and the journal does not know: its text is written again.
                                record = self.record()
                                self.open_beforehand = record["branch"]
                            self.implement(self.last, {"app.py": code})
                    self.assertGreaterEqual(seen.count(kind), 2, "the write was not guarded a second time")
                    self.assertNotIn(write, calls[0])
                    self.doCleanups()
                    self.open_beforehand = None

    open_beforehand: str | None = None

    def requests(self) -> Any:
        """Which writes reach the remote; with ``open_beforehand`` a pull request is found for the branch."""
        import contextlib

        from gvidanto import workspace
        from gvidanto.sim import SimGitHub

        made: list[str] = []
        test = self

        def noting(name: str, real: Any) -> Any:
            def call(*args: Any, **options: Any) -> Any:
                made.append(name)
                return real(*args, **options)
            return call

        def find(hub: Any, head: str, base: str, *, closed: bool = False) -> Any:
            found = real_find(hub, head, base, closed=closed)
            if found is None and test.open_beforehand == head:
                return real_create(hub, head, base, "Opened before", "")
            return found

        real_find, real_create = SimGitHub.find_pull, SimGitHub.create_pull

        @contextlib.contextmanager
        def patched() -> Any:
            with mock.patch.object(workspace, "push_branch", noting("push", workspace.push_branch)), \
                    mock.patch.object(SimGitHub, "create_pull", noting("create", real_create)), \
                    mock.patch.object(SimGitHub, "update_pull", noting("update", SimGitHub.update_pull)), \
                    mock.patch.object(SimGitHub, "merge_pull", noting("merge", SimGitHub.merge_pull)), \
                    mock.patch.object(SimGitHub, "find_pull", find):
                yield

        return made, patched()


class ClosedOnBranchTest(MergeScenario):
    """The same for a run on a service branch, closed from another clone of the repository."""

    def close(self) -> None:
        clone = self.base / "other clone"
        real_git(self.base, "clone", "--quiet", str(self.origin), str(clone))
        real_git(clone, "config", "user.name", "Someone")
        real_git(clone, "config", "user.email", "someone@example.invalid")
        self.assertTrue(Engine(clone, clock=self.clock, session="another-session").archive(QUOTE))

    def closed(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        store = self.engine().store
        (project_id,) = store.read_index()["archived"]
        return store.load(project_id), store.events(project_id)

    def test_closed_after_the_merge_was_sent_its_result_reaches_the_branch(self) -> None:
        real = Engine._merge
        test = self

        def merge_then_close(engine: Engine, state: Any, pending: Any, now: str) -> Any:
            events = real(engine, state, pending, now)
            test.close()
            return events

        with mock.patch.object(Engine, "_merge", merge_then_close):
            result = self.to_gate(store="branch")
        self.assertEqual(result.action["reason"], CLOSED_REASON)
        state, events = self.closed()
        entry = state["operations"][-1]
        self.assertEqual((entry["kind"], entry["status"], entry["result"]["sha"]),
                         ("merge", "done", self.git(self.origin, "rev-parse", "main").strip()))
        self.assertIn("recorded_after_close", [event["event"] for event in events])

    def test_closed_before_the_merge_was_sent_nothing_is_merged(self) -> None:
        before = self.git(self.origin, "rev-parse", "main")
        real = Engine._before_send
        test = self

        def close_then_look(engine: Engine, state: Any, key: str) -> None:
            if key.startswith("merge:"):
                test.close()
            real(engine, state, key)

        with mock.patch.object(Engine, "_before_send", close_then_look):
            result = self.to_gate(store="branch")
        self.assertEqual(result.action["reason"], CLOSED_REASON)
        self.assertEqual(self.git(self.origin, "rev-parse", "main"), before)
        entry = self.closed()[0]["operations"][-1]
        self.assertEqual((entry["status"], entry["error"]), ("failed", "not sent: the run was closed"))


if __name__ == "__main__":
    unittest.main()
