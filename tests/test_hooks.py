"""The hooks of the host: what a failed turn and a session start may record, and for whom."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    APP,
    BYE,
    FIXED_RULE,
    FakeSettings,
    Scenario,
    StorageScenario,
    before_schema_7,
    plan_payload,
    setUpModule,
    survey_payload,
    tree,
    write,
)
from _support import LAUNCHER, ROOT

from gvidanto import blocks, cli, hooks, limitnote, models, report, scripted
from gvidanto.clock import seconds_between
from gvidanto.engine import Engine
from gvidanto import lease as leases_module
from gvidanto import recovery as recovery_module
from gvidanto.errors import LeaseHeld, NotContinued, ProjectError, StaleRevision, StateError, StoreConflict, ToolTimeout
from gvidanto.store import LocalStore

ONE = "session-one"
TWO = "session-two"
WAKE = "wake-up-session"
HOUR = 3600
#: What a host might put into the free text of an error. None of it may ever be stored.
DETAILS = "SECRET-DETAIL-7f3a: the request was declined by the safety system; billing address 12 Example Road"


class EventTest(unittest.TestCase):
    def test_only_one_json_object_of_a_bounded_size_is_an_event(self) -> None:
        self.assertEqual(hooks.parse_event(b'{"session_id": "s"}'), {"session_id": "s"})
        for bad in (b"", b"not json", b"[1, 2]", b'"text"', b"7", b"null", b"\xff\xfe", b'{"a": 1} {"b": 2}',
                    b"[" * 100000):
            self.assertIsNone(hooks.parse_event(bad), bad[:20])
        large = json.dumps({"session_id": "s", "error_details": "x" * hooks.MAX_INPUT_BYTES}).encode()
        self.assertIsNone(hooks.parse_event(large))
        self.assertEqual(hooks.MAX_INPUT_BYTES, 64 * 1024)

    def test_the_hooks_file_runs_the_launcher_for_the_two_events_and_nothing_else(self) -> None:
        found = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(found), ["hooks"])
        self.assertEqual(sorted(found["hooks"]), ["SessionStart", "StopFailure"])
        commands = {}
        for event, groups in found["hooks"].items():
            ((group,),) = (groups,)
            self.assertEqual(sorted(group), ["hooks"])  # no matcher: every source of the event
            (entry,) = group["hooks"]
            self.assertEqual(sorted(entry), ["command", "timeout", "type"])
            self.assertEqual(entry["type"], "command")
            self.assertTrue(1 <= entry["timeout"] <= 60)
            commands[event] = entry["command"]
        launcher = 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" hook '
        self.assertEqual(commands, {"StopFailure": launcher + "stop-failure", "SessionStart": launcher + "session-start"})
        self.assertEqual(hooks.EVENTS, {"stop-failure": "StopFailure", "session-start": "SessionStart"})

    def test_the_kinds_of_an_interruption_are_a_closed_list(self) -> None:
        self.assertEqual(recovery_module.INTERRUPTION_KINDS, (
            "rate_limit", "authentication_failed", "oauth_org_not_allowed", "account_on_hold", "billing_error",
            "invalid_request", "model_not_found", "server_error", "max_output_tokens", "cloud_credential_error",
            "unknown",
        ))


class HookScenario(Scenario):
    settings = FakeSettings(FIXED_RULE)

    def fire(self, name: str, session: str = ONE, cwd: Any = None, **event: Any) -> dict[str, Any]:
        """One event as the host sends it; the engine of the hook is the scenario's, with its clock."""
        made: list[tuple[Path, str]] = []

        def engine(project: Any, session: str) -> Any:
            made.append((Path(project), session))
            return self.engine(session=session)

        payload = {"session_id": session, "cwd": str(self.project if cwd is None else cwd),
                   "hook_event_name": hooks.EVENTS[name], "transcript_path": "/nowhere/transcript.jsonl", **event}
        done = hooks.handle(name, json.dumps(payload).encode("utf-8"), engine=engine)
        self.assertEqual(done["hook"], name)
        for project, _ in made:
            self.assertEqual(project, self.project)
        return done

    def started(self, session: str = ONE, **request: Any) -> Any:
        request = {"text": "Add a farewell function", "simulate": True, "project": "demo-1", **request}
        return self.note(self.engine(session=session).start(request))

    def to_implement_as(self, session: str = ONE) -> Any:
        result = self.started(session)
        result = self.note(self.engine(session=session).submit(
            "SURVEY", result.action["expected_revision"], json.dumps(survey_payload())))
        answers = []
        for question in result.action["inputs"]["questions"]:
            choice = "grant" if question["kind"] == "permission" else "short"
            answers.append({"id": question["id"], "choice": choice, "quote": f"I say {choice}"})
        result = self.note(self.engine(session=session).submit(
            "ASK_OWNER", result.action["expected_revision"], json.dumps({"answers": answers})))
        result = self.note(self.engine(session=session).submit(
            "PLAN", result.action["expected_revision"], json.dumps(plan_payload())))
        result = self.note(self.engine(session=session).submit(
            "PLAN_REVIEW", result.action["expected_revision"], json.dumps(scripted.plan_review(result.action["inputs"]))))
        result = self.note(self.engine(session=session).submit("SHOW_PLAN", result.action["expected_revision"], {}))
        self.assertEqual(result.action["action"], "IMPLEMENT", result.action)
        return result

    def stored(self) -> dict[str, bytes]:
        return tree(self.root)

    def holding(self, seconds: float) -> subprocess.Popen:
        """Another process that holds the lock of the store for ``seconds``, as a long save or a push does."""
        code = ("import sys, time\nfrom pathlib import Path\nfrom gvidanto.store import LocalStore\n"
                "from gvidanto.clock import utc_now\nstore = LocalStore(Path(sys.argv[1]))\n"
                "token = store._acquire(utc_now())\nprint('held', flush=True)\ntime.sleep(float(sys.argv[2]))\n"
                "store._release(token)\n")
        child = subprocess.Popen([sys.executable, "-c", code, str(self.root), str(seconds)], cwd=ROOT,
                                 stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.wait)
        self.assertEqual(child.stdout.readline().strip(), "held")
        return child

    def saved_by_the_session(self) -> None:
        store = self.store()
        state = store.load("demo-1")
        state["recovery"]["manager"] = {"model": "sonnet", "source": "reported", "session": ONE, "at": self.clock()}
        store.save(state, expected_revision=state["revision"])

    def taken_by(self, session: str) -> None:
        self.clock.advance(leases_module.AGENT_SECONDS + 5)
        self.note(self.engine(session=session).continue_run() if session == WAKE
                  else self.engine(session=session).resume())

    def and_back(self) -> None:
        """Another manager takes the run and the first one takes it again: the same session, a later lease."""
        self.taken_by(TWO)
        self.taken_by(ONE)

    def seen_first(self, act: Any) -> Any:
        """The engine of a hook of ``ONE`` for which ``act`` happens right after its first read of the run."""
        hooked = self.engine(session=ONE)
        first = hooked._hook_state

        def hook_state() -> Any:
            found = first()
            act()
            return found

        hooked._hook_state = hook_state
        return hooked

    def handled(self, hooked: Any, name: str, **fields: Any) -> dict[str, Any]:
        """What the host is told when ``hooked`` is the engine of the hook ``name``."""
        payload = {"session_id": ONE, "cwd": str(self.project), "hook_event_name": hooks.EVENTS[name], **fields}
        return hooks.handle(name, json.dumps(payload).encode("utf-8"), engine=lambda project, session: hooked)

    def names(self, name: str) -> list[dict[str, Any]]:
        return [{key: value for key, value in item.items() if key not in ("seq", "at", "revision", "v", "event")}
                for item in self.events(name)]


class StopFailureTest(HookScenario):
    """A turn that ended with an API error: a rate limit is a usage limit of unknown scope, nothing else is one."""

    def test_a_rate_limit_of_the_session_that_holds_the_run_is_recorded_once(self) -> None:
        result = self.started()
        done = self.fire("stop-failure", error="rate_limit", error_details=DETAILS)
        self.assertEqual(done, {"hook": "stop-failure", "done": "limit_recorded"})
        state = self.state()
        limit = state["limit"]
        self.assertEqual((limit["scope"], limit["source"], limit["session"], limit["until"]),
                         ("unknown", "hook", ONE, None))
        self.assertEqual(limit["revision"], result.action["expected_revision"])
        self.assertEqual(state["wait"]["state"], "WAIT_LIMIT")
        self.assertIsNone(state["lease"]["owner"])  # the stopped session cannot give the run back itself
        self.assertEqual(self.names("limit_recorded"), [{"until": None, "scope": "unknown", "source": "hook"}])
        self.assertEqual([item["reason"] for item in self.names("lease_released")], ["limit"])
        # The same event again, or any other one of that session, changes nothing: it holds no lease now.
        before = self.stored()
        for error in ("rate_limit", "server_error"):
            self.assertEqual(self.fire("stop-failure", error=error)["done"], "ignored")
        self.assertEqual(self.fire("session-start", model="claude-opus-5-6")["done"], "ignored")
        self.assertEqual(self.stored(), before)
        status = self.engine().status()
        self.assertIn("The limit covers: not known which models; the whole run waits.", status.text)
        self.assertIn("the session that reached it, when it goes on by itself", status.text)

    def test_other_errors_are_noted_by_their_kind_and_are_no_limit(self) -> None:
        """Non-quota errors, a safety refusal included: only the kind is journalled, never a text of the host."""
        self.started()
        before = self.state()
        kinds = ("server_error", "authentication_failed", "billing_error", "oauth_org_not_allowed", "account_on_hold",
                 "invalid_request", "model_not_found", "max_output_tokens", "cloud_credential_error", "unknown")
        for kind in kinds:
            with self.subTest(kind=kind):
                done = self.fire("stop-failure", error=kind, error_details=DETAILS)
                self.assertEqual(done, {"hook": "stop-failure", "done": "interruption_recorded"})
        # What is no word of the list is unknown: a refusal text, a missing field, a number.
        for odd in ("content_filter: the request was declined", DETAILS, None, 429, ["rate_limit"], "RATE_LIMIT", ""):
            self.assertEqual(self.fire("stop-failure", error=odd, error_details=DETAILS)["done"],
                             "interruption_recorded")
        self.assertEqual(self.names("interruption_recorded"),
                         [{"kind": kind, "source": "hook"} for kind in kinds] + [{"kind": "unknown", "source": "hook"}] * 7)
        after = self.state()
        self.assertEqual(after, before)  # no limit, no wait, the lease where it was: the state did not move
        self.assertEqual((after["limit"], after["lease"]["owner"]), (None, ONE))
        self.assertEqual(self.names("limit_recorded"), [])
        for name, data in self.stored().items():
            for secret in (b"SECRET-DETAIL", b"safety system", b"Example Road", b"transcript"):
                self.assertNotIn(secret, data, name)
        # The run goes on as if nothing had been said.
        self.assertEqual(self.note(self.engine(session=ONE).step()).action["action"], "SURVEY")

    def test_a_hook_of_another_session_of_a_stale_one_or_of_another_project_changes_nothing(self) -> None:
        other = self.base / "another project"
        (other / "deep" / "inside").mkdir(parents=True)
        self.assertIsNone(hooks.find_project(str(other)))
        self.started()
        before = self.stored()
        cases: tuple[dict[str, Any], ...] = (
            {"session": TWO},  # an unrelated session of the same project
            {"session": "x"},  # no identifier of a session
            {"session": "has space"},
            {"cwd": other / "deep" / "inside"},  # a project without a run
            {"cwd": self.base / "missing"},
            {"cwd": "relative/path"},
            {"cwd": 5},
            {"hook_event_name": "Stop"},  # another event than the one the command is registered for
        )
        for case in cases:
            for name, extra in (("stop-failure", {"error": "rate_limit"}), ("session-start", {"model": "opus"})):
                with self.subTest(case=case, name=name):
                    self.assertEqual(self.fire(name, **{**extra, **case})["done"], "ignored")
        for data in (b"", b"not json", b"[]", b"{}", b'{"session_id": 5, "cwd": 7}'):
            self.assertEqual(hooks.handle("stop-failure", data)["done"], "ignored")
        self.assertEqual(hooks.handle("stop", b"{}")["reason"], "unknown_event")
        self.assertEqual(self.stored(), before)
        # A session whose lease ended is stale, and one whose lease was taken over even more so.
        self.clock.advance(leases_module.AGENT_SECONDS + 1)
        self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "ignored")
        self.note(self.engine(session=TWO).resume())
        self.assertEqual(self.state()["lease"]["owner"], TWO)
        held = self.stored()
        self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "ignored")
        self.assertEqual(self.fire("session-start", model="opus")["done"], "ignored")
        self.assertEqual(self.stored(), held)  # another Manager's live lease is never touched
        # From inside the project, a phase work tree for example, the run is found.
        self.assertEqual(hooks.find_project(str(self.root)), self.project)
        self.assertEqual(self.fire("stop-failure", session=TWO, cwd=self.root, error="rate_limit")["done"],
                         "limit_recorded")

    def test_a_hook_that_lost_its_lease_between_its_check_and_its_record_ends_nobody_s_lease(self) -> None:
        """The lease is checked on the state the record is saved on, not on an earlier read of it."""
        self.to_implement_as(ONE)
        hooked = self.engine(session=ONE)
        real = hooked._record_limit

        def record(*args: Any, **options: Any) -> bool:
            # Between the hook's first look and its record, the owner records a limit from a terminal
            # and resumes in a second session, which holds the run now.
            self.engine(session="a-terminal").limit()
            self.note(self.engine(session=TWO).resume())
            return real(*args, **options)

        hooked._record_limit = record  # type: ignore[method-assign]
        data = json.dumps({"session_id": ONE, "cwd": str(self.project), "hook_event_name": "StopFailure",
                           "error": "rate_limit"}).encode()
        done = hooks.handle("stop-failure", data, engine=lambda project, session: hooked)
        self.assertEqual(done["done"], "ignored")
        state = self.state()
        self.assertEqual((state["lease"]["owner"], state["limit"]), (TWO, None))
        self.assertEqual([(item["owner"], item["reason"]) for item in self.names("lease_released")], [(ONE, "limit")])
        self.assertEqual([item["source"] for item in self.names("limit_recorded")], ["owner"])
        # A save that slips in after the hook's own read leaves the lease with this session: the limit is
        # recorded on what stands then, and the owner's pause stays.
        self.setUp()
        self.to_implement_as(ONE)
        hooked = self.engine(session=ONE)
        real_save = hooked.store.save
        raced: list[int] = []

        def save(new: dict[str, Any], **options: Any) -> dict[str, Any]:
            if not raced:
                raced.append(1)
                self.engine(session="a-terminal").pause()
            return real_save(new, **options)

        hooked.store.save = save  # type: ignore[method-assign]
        done = hooks.handle("stop-failure", data, engine=lambda project, session: hooked)
        self.assertEqual(done["done"], "limit_recorded")
        state = self.state()
        self.assertEqual((state["lease"]["owner"], state["limit"]["session"], state["pause_requested"]), (None, ONE, True))
        # The note of another error is written only by the session that still holds the run when it is written.
        self.setUp()
        self.to_implement_as(ONE)
        hooked = self.engine(session=ONE)
        real_state = hooked._hook_state

        def checked() -> Any:
            found = real_state()
            self.engine(session="a-terminal").limit()
            self.note(self.engine(session=TWO).resume())
            return found

        hooked._hook_state = checked  # type: ignore[method-assign]
        other = json.dumps({"session_id": ONE, "cwd": str(self.project), "hook_event_name": "StopFailure",
                            "error": "billing_error"}).encode()
        done = hooks.handle("stop-failure", other, engine=lambda project, session: hooked)
        self.assertEqual(done["done"], "ignored")
        self.assertEqual(self.names("interruption_recorded"), [])
        self.assertEqual(self.state()["lease"]["owner"], TWO)

    def test_a_run_in_which_nothing_goes_on_is_not_made_to_wait(self) -> None:
        """A plan-only run whose plan is ready waits for the owner's order, not for a usage limit."""
        self.to_implement_as(ONE)
        path = self.root / "projects" / "demo-1" / "state.json"
        state = json.loads(path.read_text(encoding="utf-8"))
        state["prep"] = "ORDER"
        path.write_text(json.dumps(state), encoding="utf-8")
        before = self.stored()
        self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "ignored")
        self.assertEqual(self.stored(), before)

    def test_an_event_of_a_subagent_or_teammate_never_writes_for_the_manager(self) -> None:
        """A subagent shares the session identifier of its Manager: its failed turn or its start is not the Manager's."""
        self.to_implement_as(ONE)
        before = self.stored()
        marks: list[dict[str, Any]] = [
            {"agent_id": "worker-1", "agent_type": "reviewer"},
            {"agent_id": "worker-1"},
            {"teammate_name": "builder"},
            {"agent_id": 7},
            {"agent_id": ["worker-1"]},
            {"agent_id": {"id": "worker-1"}},
            {"agent_id": False, "agent_type": "gvidanto:implementer"},
        ]
        made: list[Any] = []

        def engine(project: Any, session: str) -> Any:
            made.append(session)
            return self.engine(session=session)

        for mark in marks:
            for name, fields in (("stop-failure", {"error": "rate_limit", "error_details": DETAILS}),
                                 ("stop-failure", {"error": "server_error"}),
                                 ("session-start", {"model": "claude-haiku-5-5", "source": "resume"})):
                with self.subTest(mark=mark, hook=name, fields=sorted(fields)):
                    payload = {"session_id": ONE, "cwd": str(self.project), "hook_event_name": hooks.EVENTS[name],
                               "prompt_id": "0b0e5a52-1111-4222-8333-444455556666", **fields, **mark}
                    done = hooks.handle(name, json.dumps(payload).encode("utf-8"), engine=engine)
                    self.assertEqual(done, {"hook": name, "done": "ignored", "reason": "agent_event"})
        self.assertEqual(made, [])  # refused before anything of the run was read
        self.assertEqual(self.stored(), before)
        state = self.state()
        self.assertEqual((state["limit"], state["lease"]["owner"], state["recovery"]["manager"]), (None, ONE, None))
        self.assertEqual(self.names("interruption_recorded"), [])
        # The same events of the main thread are the Manager's: absent, null and empty marks are no marks,
        # and the name of an agent alone is what the host also gives a main session started with one.
        for mark in ({}, {"agent_id": None}, {"agent_id": ""}, {"agent_type": "gvidanto:manager"}):
            self.assertFalse(hooks.in_agent(mark), mark)
        self.assertEqual(self.fire("session-start", model="claude-opus-5-6", agent_type="lead")["done"], "manager_recorded")
        self.assertEqual(self.fire("stop-failure", error="rate_limit", agent_id=None, agent_type="lead")["done"],
                         "limit_recorded")
        # Through the launcher, as the host calls it: the marked event leaves the run as it is.
        self.setUp()
        self.to_implement_as(ONE)
        before = self.stored()
        for name, fields in (("stop-failure", {"error": "rate_limit"}), ("session-start", {"model": "claude-opus-5-6"})):
            event = {"session_id": ONE, "cwd": str(self.project), "hook_event_name": hooks.EVENTS[name],
                     "agent_id": "worker-1", "agent_type": "reviewer", **fields}
            ran = subprocess.run([sys.executable, str(LAUNCHER), "hook", name, "--json"], input=json.dumps(event),
                                 capture_output=True, text=True, timeout=120)
            self.assertEqual((ran.returncode, json.loads(ran.stdout)),
                             (0, {"hook": name, "done": "ignored", "reason": "agent_event"}))
        self.assertEqual(self.stored(), before)

    def test_a_hook_never_starts_a_run_and_never_ends_a_pause(self) -> None:
        self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "ignored")  # no run directory at all
        self.assertFalse(self.root.exists())
        self.started()
        self.engine(session=ONE).pause()
        self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "limit_recorded")
        state = self.state()
        self.assertEqual((state["pause_requested"], state["limit"]["source"], state["grants"]), (True, "hook", []))
        # The session comes back: the pause is the owner's, so nothing goes on by itself.
        again = self.note(self.engine(session=ONE).step())
        self.assertEqual((again.action["action"], again.state["wait"]), ("NONE", "PAUSED"))
        self.assertEqual(self.names("limit_recovered"), [])
        # An archived run is no run.
        self.engine().archive({"quote": "Close it."})
        self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "ignored")

    def test_a_run_without_a_model_policy_is_left_alone(self) -> None:
        self.started()
        path = self.root / "projects" / "demo-1" / "state.json"
        stored = before_schema_7(json.loads(path.read_text(encoding="utf-8")))
        stored["schema"] = 6
        path.write_text(json.dumps(stored), encoding="utf-8")
        before = self.stored()
        for name, extra in (("stop-failure", {"error": "rate_limit"}), ("stop-failure", {"error": "server_error"}),
                            ("session-start", {"model": "opus"})):
            self.assertEqual(self.fire(name, **extra)["done"], "ignored")
        self.assertEqual(self.stored(), before)

    def test_whatever_fails_inside_the_hook_ends_as_ignored(self) -> None:
        self.started()

        def broken(project: Any, session: str) -> Any:
            raise RuntimeError("the disk is gone")

        data = json.dumps({"session_id": ONE, "cwd": str(self.project), "error": "rate_limit"}).encode()
        self.assertEqual(hooks.handle("stop-failure", data, engine=broken),
                         {"hook": "stop-failure", "done": "ignored", "reason": "error"})


class InterleavedTest(HookScenario):
    """Somebody saves between the read of a hook and its write, or the process ends in the middle."""

    def interleaved(self, *acts: Any) -> str:
        """The answer of the hook when each of ``acts`` happens right before one of its saves."""
        self.setUp()
        self.to_implement_as(ONE)
        hooked, left = self.engine(session=ONE), list(acts)
        real = hooked.store.save

        def save(new: dict[str, Any], **options: Any) -> dict[str, Any]:
            if left:
                left.pop(0)()
            return real(new, **options)

        hooked.store.save = save  # type: ignore[method-assign]
        return hooked.hook_stop_failure("rate_limit")

    def test_a_limit_is_recorded_on_what_was_saved_in_between(self) -> None:
        own, pause = self.saved_by_the_session, lambda: self.engine(session="a-terminal").pause()
        for name, acts in {"own save": [own], "pause": [pause], "several": [own, pause, own, own]}.items():
            with self.subTest(between=name):
                self.assertEqual(self.interleaved(*acts), "limit_recorded")
                state = self.state()
                self.assertEqual((state["limit"]["source"], state["limit"]["session"]), ("hook", ONE))
                self.assertIsNone(state["lease"]["owner"])  # no two hours for a session that stopped
                self.assertEqual(state["pause_requested"], name != "own save")
                self.assertEqual(len(self.names("limit_recorded")), 1)

    def test_a_session_that_lost_the_run_in_between_writes_nothing(self) -> None:
        for session in (WAKE, TWO):
            with self.subTest(taken_by=session):
                self.assertEqual(self.interleaved(lambda: self.taken_by(session)), "ignored")
                state = self.state()
                self.assertEqual((state["lease"]["owner"], state["limit"]), (session, None))
                self.assertEqual(self.names("limit_recorded"), [])
                self.assertFalse(limitnote.any_left(self.root))

        # The same session under a later lease: the event was about the work of the earlier one.
        self.assertEqual(self.interleaved(self.and_back), "ignored")
        self.assertEqual((self.state()["lease"]["owner"], self.state()["limit"]), (ONE, None))

    KINDS = (("stop-failure", {"error": "rate_limit"}), ("stop-failure", {"error": "server_error"}),
             ("session-start", {"model": "claude-opus-5-6"}))

    def test_an_event_counts_for_the_lease_the_hook_first_saw_and_for_no_later_one(self) -> None:
        """Another manager took the run and gave it back right after the first read: the event of the first lease
        ended the third one, or left its note there."""
        lost = {
            "another manager and back": self.and_back,
            "another manager": lambda: self.taken_by(TWO),
            "a limit of the owner": lambda: self.engine(session="a-terminal").limit(None),
            "the end of the lease": lambda: self.clock.advance(leases_module.AGENT_SECONDS + 5),
        }
        for name, fields in self.KINDS:
            for between, act in lost.items():
                if (name, between) == ("session-start", "the end of the lease"):
                    continue  # nothing was saved in between: the family of a model is kept on the state that was read
                with self.subTest(hook=name, fields=fields, between=between):
                    self.setUp()
                    self.to_implement_as(ONE)
                    model = self.state()["recovery"]["manager"]
                    self.assertEqual(self.handled(self.seen_first(act), name, **fields)["done"], "ignored")
                    state = self.state()
                    self.assertEqual(self.names("interruption_recorded") + self.names("manager_model"), [])
                    self.assertEqual([item for item in self.names("limit_recorded") if item["source"] == "hook"], [])
                    self.assertEqual(state["recovery"]["manager"], model)
                    self.assertFalse(limitnote.any_left(self.root))
                    if between == "another manager and back":
                        # The third lease stands, and the run goes on under it.
                        self.assertEqual((state["lease"]["owner"], state["lease"]["generation"], state["limit"],
                                          state["wait"]), (ONE, 3, None, None))

    def test_a_save_that_leaves_the_lease_alone_takes_nothing_from_the_event(self) -> None:
        """What only moved the run after the first read is no loss of the lease: the same generation, tried again."""
        for between, act in {"a save of the session": self.saved_by_the_session,
                             "a pause": lambda: self.engine(session="a-terminal").pause()}.items():
            for fields, done in (({"error": "rate_limit"}, "limit_recorded"),
                                 ({"error": "server_error"}, "interruption_recorded")):
                with self.subTest(between=between, fields=fields):
                    self.setUp()
                    self.to_implement_as(ONE)
                    hooked = self.seen_first(act)
                    self.assertEqual(self.handled(hooked, "stop-failure", **fields)["done"], done)
                    self.assertFalse(hooked._hook_lost)
                    self.assertEqual(len(self.names(done)), 1)
            with self.subTest(between=between, hook="session-start"):
                # Saved on the state that was read or not at all, and no lease was lost: the error it was.
                self.setUp()
                self.to_implement_as(ONE)
                hooked = self.seen_first(act)
                with self.assertRaises(StoreConflict):
                    hooked.hook_session_start("claude-opus-5-6")
                self.assertFalse(hooked._hook_lost)
                self.assertEqual(self.names("manager_model"), [])

    def interrupted(self, act: Any, *, waiting: float = 0.0) -> tuple[str, list[str]]:
        """The answer of the hook to a failed turn that is no limit when ``act`` happens after its last read of the run and
        before its line reaches the journal, and the entries that follow the issued action."""
        self.setUp()
        self.to_implement_as(ONE)
        hooked, left = self.engine(session=ONE), [act]
        append, acquire = hooked.store.append_event, hooked.store._acquire

        def append_event(*args: Any, **options: Any) -> None:
            if left:
                left.pop()()
            append(*args, **options)

        def waited(now: str) -> str:
            self.clock.advance(waiting)  # the time the lock of the store was waited for
            return acquire(now)

        hooked.store.append_event = append_event  # type: ignore[method-assign]
        with mock.patch.object(hooked.store, "_acquire", waited):
            done = hooked.hook_stop_failure("server_error")
        names = [item["event"] for item in self.engine().store.events("demo-1")]
        return done, names[len(names) - names[::-1].index("action_issued"):]

    def test_an_interruption_is_noted_only_under_a_lease_that_stands_when_it_is_written(self) -> None:
        """The hook read the run, and then the owner recorded a limit: the note followed ``lease_released``."""
        lost = {
            "a limit of the owner": lambda: self.engine(session="a-terminal").limit(None),
            "the end of the lease": lambda: self.clock.advance(leases_module.AGENT_SECONDS + 5),
            "another manager": lambda: self.taken_by(TWO),
            "another manager and back": self.and_back,
        }
        for name, act in lost.items():
            with self.subTest(between=name):
                done, after = self.interrupted(act)
                self.assertEqual(done, "ignored")
                self.assertNotIn("interruption_recorded", after)
        # What leaves the lease where it is leaves the note its place, once, behind what was saved in between.
        for name, act in {"nothing": lambda: None, "a pause": lambda: self.engine(session="a-terminal").pause(),
                          "a save of the session": self.saved_by_the_session}.items():
            with self.subTest(between=name):
                done, after = self.interrupted(act)
                self.assertEqual((done, after.count("interruption_recorded"), after[-1]),
                                 ("interruption_recorded", 1, "interruption_recorded"))
                self.assertEqual(self.state()["lease"]["owner"], ONE)

    def test_the_lease_is_judged_at_the_time_inside_the_lock(self) -> None:
        for waiting, done in ((leases_module.AGENT_SECONDS + 5, "ignored"), (60, "interruption_recorded")):
            with self.subTest(waiting=waiting):
                self.assertEqual(self.interrupted(lambda: None, waiting=waiting)[0], done)
                self.assertEqual(len(self.names("interruption_recorded")), int(done != "ignored"))

    def test_the_lock_another_process_holds_is_waited_for(self) -> None:
        for seconds in (0.1, 1.5):
            with self.subTest(held=seconds):
                self.setUp()
                self.to_implement_as(ONE)
                child = self.holding(seconds)
                self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "limit_recorded")
                child.wait()
                state = self.state()
                self.assertEqual((state["limit"]["session"], state["lease"]["owner"]), (ONE, None))
                self.assertFalse(limitnote.any_left(self.root))

    def test_a_lock_held_for_too_long_leaves_a_note_the_next_command_records(self) -> None:
        for name, act in {
            "resume": lambda: self.engine(session=TWO).resume(),
            "step": lambda: self.engine(session=TWO).step(),
        }.items():
            with self.subTest(next=name), mock.patch.object(recovery_module, "HOOK_SECONDS", 0.4):
                self.setUp()
                result = self.to_implement_as(ONE)
                child = self.holding(3)
                began = time.monotonic()
                self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "limit_noted")
                self.assertLess(time.monotonic() - began, 2.5)
                before = tree(self.root / "projects")
                status = self.engine().status()
                self.assertIn("reported a usage limit at", status.text)
                self.assertIn("limit_noted_at", status.state)
                self.assertEqual(tree(self.root / "projects"), before)
                child.wait()
                done = self.note(act())
                self.assertEqual([item["source"] for item in self.names("limit_recorded")], ["hook"])
                self.assertFalse(limitnote.any_left(self.root))
                if name == "resume":
                    self.assertEqual(done.action["inputs"]["action_id"], result.action["inputs"]["action_id"])
                else:
                    self.assertEqual((done.action["action"], self.state()["limit"]["session"]), ("NONE", ONE))

    def test_a_note_has_no_authority_of_its_own(self) -> None:
        def noted() -> None:
            self.setUp()
            self.to_implement_as(ONE)
            state = self.state()
            limitnote.write(self.root, project="demo-1", session=ONE, generation=state["lease"]["generation"],
                            at=self.clock())
            self.assertIsNotNone(limitnote.standing(self.root, self.state(), self.clock()))

        # The session itself goes on: its report is over.
        noted()
        self.note(self.engine(session=ONE).step())
        self.assertEqual((limitnote.any_left(self.root), self.state()["limit"]), (False, None))
        # It saved since, and only then somebody else looks.
        noted()
        path = next((self.root / "run").glob("limit-note-*.json"))
        text = path.read_text(encoding="utf-8")
        self.clock.advance(leases_module.DEFAULT_SECONDS)
        store = self.store()
        state = store.load("demo-1")
        leases_module.acquire(state, ONE, self.clock(), seconds=leases_module.AGENT_SECONDS)
        store.save(state, expected_revision=state["revision"])
        path.write_text(text, encoding="utf-8")
        with self.assertRaises(LeaseHeld):
            self.engine(session=TWO).resume()
        self.assertIsNone(self.state()["limit"])
        # Another generation, another run, another session or a damaged file.
        for change in ({"generation": 7}, {"project": "demo-2"}, {"session": TWO}, {"extra": 1}, {"at": "soon"}):
            with self.subTest(change=change):
                noted()
                path = next((self.root / "run").glob("limit-note-*.json"))
                path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **change}), encoding="utf-8")
                with self.assertRaises(LeaseHeld):
                    self.engine(session=TWO).resume()
                self.assertIsNone(self.state()["limit"])

    def noted(self, **changed: Any) -> Path:
        """A run held for an agent by ONE, and the note its hook left when it could not save."""
        self.setUp()
        self.to_implement_as(ONE)
        generation = self.state()["lease"]["generation"]
        limitnote.write(self.root, **{"project": "demo-1", "session": ONE, "generation": generation, "at": self.clock(),
                                      **changed})
        return next((self.root / "run").glob("limit-note-*.json"))

    def test_the_wait_of_a_noted_limit_counts_from_the_note(self) -> None:
        at = json.loads(self.noted().read_text(encoding="utf-8"))["at"]
        self.clock.advance(1800)
        self.engine(session=TWO).step()
        self.assertEqual(self.state()["limit"]["at"], at)
        self.clock.advance(1900)  # the hour of the fixed rule is over since the note, not since the take-up
        self.assertEqual(self.engine(session=TWO).continue_run().action["action"], "IMPLEMENT")
        # The hour passed before anybody came: the first wake-up goes on at once.
        self.noted()
        self.clock.advance(6000)
        self.assertEqual(self.engine(session=TWO).continue_run().action["action"], "IMPLEMENT")

    def test_a_noted_time_is_never_ahead_and_never_before_the_lease(self) -> None:
        self.noted(at="2031-01-01T00:00:00Z")
        self.assertNotIn("2031", self.engine().status().text)
        self.engine(session=TWO).step()
        self.assertLessEqual(self.state()["limit"]["at"], self.clock())
        self.setUp()
        self.to_implement_as(ONE)
        lease = self.state()["lease"]
        self.assertTrue(self.engine(session=TWO)._record_limit(
            None, scope="unknown", source="hook", session=ONE, generation=lease["generation"], project="demo-1",
            at="2029-01-01T00:00:00Z"))
        self.assertEqual(self.state()["limit"]["at"], lease["acquired_at"])

    def test_a_note_that_is_over_goes_with_the_next_command(self) -> None:
        def killed_before_the_removal() -> None:
            self.setUp()
            self.to_implement_as(ONE)
            with mock.patch.object(limitnote, "remove"):
                self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "limit_recorded")

        def lease_ended() -> None:
            self.noted()
            self.clock.advance(leases_module.AGENT_SECONDS * 2)

        for name, made in {
            "the hook was killed after its save": killed_before_the_removal, "the lease ended": lease_ended,
            "another session": lambda: self.noted(session="gone-session"),
            "another run": lambda: self.noted(session="gone-session", project="demo-9"),
        }.items():
            with self.subTest(name):
                made()
                self.assertTrue(limitnote.any_left(self.root))
                before = len(self.names("limit_recorded"))
                self.engine(session=TWO if made in (lease_ended, killed_before_the_removal) else ONE).step()
                self.assertFalse(limitnote.any_left(self.root))
                self.assertEqual(len(self.names("limit_recorded")), before)

    def test_closing_a_run_removes_its_notes_and_no_other(self) -> None:
        self.noted()
        limitnote.write(self.root, project="demo-1", session="gone-session", generation=1, at=self.clock())
        limitnote.write(self.root, project="demo-9", session=TWO, generation=1, at=self.clock())
        self.engine(session=TWO).archive({"quote": "Close it."})
        self.assertEqual([json.loads(path.read_text(encoding="utf-8"))["project"]
                          for path in (self.root / "run").glob("limit-note-*.json")], ["demo-9"])

    def test_a_damaged_note_breaks_no_command_and_goes(self) -> None:
        for name, raw in {
            "nested": b"[" * 200_000, "huge": b" " * 3_000_000 + b"{}", "not UTF-8": b"\xff\xfe", "empty": b"",
            "a long number": b"9" * 4000, "another shape": b'{"at": 1}',
        }.items():
            with self.subTest(name):
                self.noted().write_bytes(raw)
                self.assertEqual(self.engine(session=TWO).status().action["action"], "IMPLEMENT")
                with self.assertRaises(LeaseHeld):
                    self.engine(session=TWO).resume()
                self.assertFalse(limitnote.any_left(self.root))
                self.assertIsNone(self.state()["limit"])

    def test_what_is_no_plain_file_of_the_module_stays_and_is_not_read(self) -> None:
        def directory(path: Path) -> None:
            path.mkdir()

        def link(path: Path) -> None:
            target = self.root / "elsewhere.json"
            target.write_text(json.dumps({"project": "demo-1", "session": ONE, "at": self.clock(),
                                          "generation": self.state()["lease"]["generation"]}), encoding="utf-8")
            try:
                path.symlink_to(target)
            except OSError:
                self.skipTest("no links here")

        for make in (directory, link):
            with self.subTest(make.__name__):
                path = self.noted()
                path.unlink()
                make(path)
                self.assertNotIn("reported a usage limit", self.engine(session=TWO).status().text)
                with self.assertRaises(LeaseHeld):
                    self.engine(session=TWO).resume()
                self.assertEqual(self.engine(session=ONE).step().action["action"], "IMPLEMENT")
                self.engine(session=ONE).archive({"quote": "Close it."})
                self.assertTrue(path.exists())
        path = self.noted()
        other = path.with_name("limit-note-mine.json")
        path.rename(other)
        self.engine(session=ONE).step()
        self.assertTrue(other.exists())

    def test_the_record_itself_checks_the_run(self) -> None:
        """The run is closed and the next one started after the hook read it and before the record reads it."""
        self.setUp()
        self.to_implement_as(ONE)
        hooked = self.engine(session=ONE)
        real = hooked._record_limit

        def record(*given: Any, **options: Any) -> bool:
            self.engine(session=ONE).archive({"quote": "Close it."})
            self.note(self.engine(session=ONE).start({"text": "List the reports", "simulate": True, "project": "demo-2"}))
            return real(*given, **options)

        with mock.patch.object(hooked, "_record_limit", record):
            self.assertEqual(hooked.hook_stop_failure("rate_limit"), "ignored")
        self.assertEqual([self.store().load(name)["limit"] for name in ("demo-1", "demo-2")], [None, None])

    def test_the_event_is_about_one_run_and_not_the_next_one_of_the_session(self) -> None:
        """The session closes the run and starts another: the generation is 1 again, and nothing is limited."""
        def next_run() -> None:
            self.engine(session=ONE).archive({"quote": "Close it."})
            self.note(self.engine(session=ONE).start({"text": "List the reports", "simulate": True, "project": "demo-2"}))

        self.assertEqual(self.interleaved(next_run), "ignored")
        self.assertEqual({name: self.store().load(name)["limit"] for name in ("demo-1", "demo-2")},
                         {"demo-1": None, "demo-2": None})
        self.assertEqual(self.store().load("demo-2")["lease"]["generation"], 1)

    def test_when_nothing_can_be_written_the_answer_says_so_and_the_command_ends_well(self) -> None:
        self.to_implement_as(ONE)
        engine = self.engine(session=ONE)
        with mock.patch.object(recovery_module, "HOOK_SECONDS", 0.2), \
                mock.patch.object(limitnote, "write_text_atomic", side_effect=PermissionError("full")), \
                mock.patch.object(engine.store, "save", side_effect=PermissionError("full")):
            self.assertEqual(engine.hook_stop_failure("rate_limit"), "limit_not_recorded")

    def ends_at(self, number: int, call: Any) -> bool:
        """Run ``call`` in a process of its own that ends before its ``number``-th write; whether it got there."""
        pid = os.fork()
        if pid == 0:
            count = [0]

            def ending(real: Any) -> Any:
                def write_(*args: Any, **options: Any) -> Any:
                    count[0] += 1
                    if count[0] == number:
                        os._exit(7)
                    return real(*args, **options)
                return write_

            for name in ("_put", "_put_new", "_add"):
                setattr(LocalStore, name, ending(getattr(LocalStore, name)))
            try:
                call()
            finally:
                os._exit(0)
        return os.waitpid(pid, 0)[1] >> 8 == 7

    @unittest.skipUnless(hasattr(os, "fork"), "a process that ends in the middle of a save is made with fork")
    def test_a_hook_that_ends_in_the_middle_leaves_the_limit_or_the_lease_and_never_half_of_it(self) -> None:
        seen = set()
        for number in range(1, 30):
            self.setUp()
            result = self.to_implement_as(ONE)
            if not self.ends_at(number, lambda: self.engine(session=ONE).hook_stop_failure("rate_limit")):
                break
            state = self.state()
            seen.add(state["limit"] is not None)
            with self.subTest(before_write=number):
                self.assertEqual(state["limit"] is None, state["lease"]["owner"] == ONE)
                if state["limit"] is None:
                    # The note was written first: the run is held as before, and the next command knows why.
                    self.assertIn(f"Held by session {ONE} until ", self.engine().status().text)
                    self.assertIn("reported a usage limit at", self.engine().status().text)
                again = self.note(self.engine(session=TWO).resume())
                self.assertEqual(again.action["inputs"]["action_id"], result.action["inputs"]["action_id"])
        self.assertEqual(seen, {True, False})

    @unittest.skipUnless(hasattr(os, "fork"), "a process that ends in the middle of a save is made with fork")
    def test_a_takeover_that_ends_in_the_middle_is_taken_over_once_its_lease_ended(self) -> None:
        held = set()
        for number in range(1, 30):
            self.setUp()
            result = self.to_implement_as(ONE)
            self.clock.advance(leases_module.AGENT_SECONDS + 5)
            if not self.ends_at(number, lambda: self.engine(session=WAKE).continue_run()):
                break
            lease = self.state()["lease"]
            held.add(lease["owner"])
            with self.subTest(before_write=number):
                if lease["owner"] == WAKE:
                    status = self.engine(session=TWO).status()
                    self.assertEqual(status.state["waiting"]["held"], {"by": WAKE, "until": lease["expires_at"]})
                    with self.assertRaises(LeaseHeld) as caught:
                        self.engine(session=TWO).resume()
                    self.assertIn(lease["expires_at"], str(caught.exception))
                    self.clock.advance(seconds_between(self.clock(), lease["expires_at"]))
                again = self.note(self.engine(session=TWO).resume())
                self.assertEqual(again.action["inputs"]["action_id"], result.action["inputs"]["action_id"])
                self.assertGreater(self.state()["lease"]["generation"], 1)
                # The dead one, should it not be dead, is refused.
                with self.assertRaises(LeaseHeld):
                    self.engine(session=WAKE).submit("IMPLEMENT", self.state()["revision"], json.dumps({"summary": "x"}))
        self.assertEqual(held, {ONE, WAKE})


class OwnerFirstTest(HookScenario):
    """A limit recorded while the run waits for its owner hides neither, and nothing promises that a try helps."""

    def asked(self) -> Any:
        result = self.started()
        return self.note(self.engine(session=ONE).submit(
            "SURVEY", result.action["expected_revision"], json.dumps(survey_payload())))

    def answers(self, result: Any) -> str:
        return json.dumps({"answers": [
            {"id": item["id"], "choice": "grant" if item["kind"] == "permission" else "short", "quote": "yes"}
            for item in result.action["inputs"]["questions"]
        ]})

    def test_open_questions_come_before_the_limit(self) -> None:
        for resumed in (False, True):
            with self.subTest(resumed=resumed):
                self.setUp()
                result = self.asked()
                self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "limit_recorded")
                status = self.engine().status()
                waiting = status.state["waiting"]
                self.assertEqual((waiting["condition"], waiting["state"], waiting["limit_recorded"]),
                                 ("NEEDS_OWNER", "NEEDS_OWNER", True))
                self.assertIn("open questions", waiting["owner_need"])
                self.assertIsNone(waiting["recovery"]["next_try_at"])
                self.assertIn("the run waits for the owner: open questions; beside that, the Claude usage limit was "
                              "reached", status.text)
                self.assertIn("A usage limit is recorded as well (the time it resets is unknown)", status.text)
                self.assertNotIn("goes on by itself", status.text)
                run = report.build(self.engine().run_records(1), now=self.clock(), version="0")["runs"][0]
                self.assertEqual(run["outcome"], "needs_owner")
                if resumed:
                    result = self.note(self.engine(session=TWO).resume())
                    self.assertEqual(result.action["action"], "ASK_OWNER")
                # The answers are taken, at once or after the resume.
                done = self.note(self.engine(session=TWO).submit(
                    "ASK_OWNER", result.action["expected_revision"], self.answers(result)))
                self.assertEqual(self.state()["prep"], "PLAN")
                self.assertEqual(done.state["wait"], None if resumed else "WAIT_LIMIT")

    def test_a_stop_for_the_owner_comes_before_the_limit(self) -> None:
        self.to_implement_as(ONE)
        store = self.store()
        state = store.load("demo-1")
        state["execution"]["phases"]["P1"].update(stage="FIX", pending_fix={"source": "review", "findings": []}, pr=1,
                                                   round=1)
        blocks._block(state, "loop", now=self.clock(), detail="the same check fails")
        store.save(state, expected_revision=state["revision"])
        self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "limit_recorded")
        status = self.engine().status()
        recovery = status.state["waiting"]["recovery"]
        self.assertEqual((recovery["next_try_at"], recovery["gives_up_at"], recovery["mode"], recovery["reason"]),
                         (None, None, "manual", "the run waits for a decision of the owner"))
        for part in ("loop protection", "A usage limit is recorded as well", "the owner decides first",
                     "Run /gvidanto:resume, then answer"):
            self.assertIn(part, status.text)
        self.clock.advance(3 * HOUR)
        with self.assertRaises(NotContinued) as caught:
            self.engine(session=WAKE).continue_run()
        self.assertIn("waits for the owner (loop protection)", str(caught.exception))
        with self.assertRaises(StateError) as refused:
            self.engine(session=TWO).answer("fix", self.state()["revision"], {"quote": "Fix it."})
        self.assertIn("resume it first, then answer", str(refused.exception))
        stop = self.note(self.engine(session=TWO).resume())
        self.assertEqual(stop.action["action"], "ESCALATE")
        done = self.note(self.engine(session=TWO).answer("fix", stop.action["expected_revision"], {"quote": "Fix it."}))
        self.assertEqual(done.action["action"], "IMPLEMENT")

    def test_a_wake_up_names_the_owner_before_a_limit_it_could_not_end(self) -> None:
        """Also where recovery is manual: what the owner has to decide is said, not only that the limit waits."""
        self.settings = FakeSettings({**FIXED_RULE, "recovery.auto": False})
        self.to_implement_as(ONE)
        store = self.store()
        state = store.load("demo-1")
        blocks._block(state, "outside_plan", now=self.clock(), detail="x", recheck=True)
        store.save(state, expected_revision=state["revision"])
        self.engine(session="a-terminal").limit()
        with self.assertRaises(NotContinued) as caught:
            self.engine(session=WAKE).continue_run()
        self.assertIn("waits for the owner", str(caught.exception))
        self.assertNotIn("recovery is manual", str(caught.exception))

    def test_a_time_is_no_promise_while_no_wake_up_was_seen(self) -> None:
        self.to_implement_as(ONE)
        self.fire("stop-failure", error="rate_limit")
        status = self.engine().status()
        self.assertEqual(status.state["waiting"]["recovery"]["wakeups_seen"], 0)
        self.assertIn("a scheduled task, if you created one (none was seen in this run yet)", status.text)
        self.clock.advance(HOUR + 60)
        self.note(self.engine(session=WAKE).continue_run())
        self.fire("stop-failure", session=WAKE, error="rate_limit")
        status = self.engine().status()
        self.assertEqual(status.state["waiting"]["recovery"]["wakeups_seen"], 1)
        self.assertIn("a wake-up of the scheduled task you created", status.text)


class ServiceBranchTest(StorageScenario):
    """A run kept on a service branch is read with a fetch and saved with a push.

    Whether a session has anything to do with the run is therefore read from
    the copy in the checkout first, without Git and without changing it. Only
    a rate limit of the session that holds the run there goes on to the
    branch, where the lease is checked again.
    """

    REQUEST = {"text": "Add a farewell function", "simulate": True, "project": "demo-1", "store": "branch"}
    REMOTE = (" ls-remote ", " fetch ", " push ", " pull ", " clone ")

    def manager(self, checkout: Path, session: str) -> Any:
        return Engine(checkout, clock=self.clock, ids=self.ids, plugin_root=self.run_engine().plugin_root,
                      runner=self.runner, github=self.sim_double, session=session)

    def fire(self, name: str, session: str, cwd: Path | None = None, **fields: Any) -> dict[str, Any]:
        payload = {"session_id": session, "cwd": str(cwd or self.project), "hook_event_name": hooks.EVENTS[name],
                   **fields}
        return hooks.handle(name, json.dumps(payload).encode("utf-8"), engine=self.manager)

    def remote_calls(self, since: int) -> list[str]:
        later = [" ".join(str(part) for part in call) for call in self.runner.calls[since:]]
        return [call for call in later if any(word in call for word in self.REMOTE)]

    def assert_untouched(self, name: str, session: str, **fields: Any) -> None:
        before, calls = tree(self.project / ".gvidanto"), len(self.runner.calls)
        with self.subTest(session=session, hook=name, fields=fields):
            self.assertEqual(self.fire(name, session, **fields)["done"], "ignored")
            self.assertEqual(self.remote_calls(calls), [])
            self.assertEqual(tree(self.project / ".gvidanto"), before)

    def test_only_a_rate_limit_of_the_session_that_holds_the_run_reaches_the_branch(self) -> None:
        self.manager(self.project, ONE).start(self.REQUEST, local_remote_push=True)
        self.assertIn("branch-copy-claim", tree(self.project / ".gvidanto"))
        for fields in ({"error": "rate_limit"}, {"error": "server_error"}):
            self.assert_untouched("stop-failure", TWO, **fields)
            self.assert_untouched("stop-failure", ONE, agent_id="worker-1", **fields)
        self.assert_untouched("stop-failure", ONE, error="server_error")  # a note is not worth a push
        for session in (ONE, TWO):
            self.assert_untouched("session-start", session, model="claude-opus-5-6")
        # The Manager's own rate limit is recorded on the branch, and a fresh clone sees it.
        self.assertEqual(self.fire("stop-failure", ONE, error="rate_limit")["done"], "limit_recorded")
        fresh = self.manager(self.clone("fresh"), TWO).status()
        self.assertEqual(fresh.state["wait"], "WAIT_LIMIT")
        # A second copy of the event finds no lease in the copy of the branch and goes no further.
        self.assert_untouched("stop-failure", ONE, error="rate_limit")
        # The session that goes on by itself ends the record, as for a run in a checkout.
        again = self.manager(self.project, ONE).step()
        self.assertEqual((again.action["action"], again.state["wait"]), ("SURVEY", None))

    def test_a_copy_that_is_behind_the_branch_is_not_believed(self) -> None:
        """The copy still names this session; on the branch another one holds the run by now."""
        self.manager(self.project, ONE).start(self.REQUEST, local_remote_push=True)
        other = self.clone("other")
        self.manager(other, "a-terminal").pause()  # the first command that finds the run in the new clone
        self.manager(other, "a-terminal").limit()  # ends the lease of the first session
        self.manager(other, TWO).resume(None)
        calls = len(self.runner.calls)
        self.assertEqual(self.fire("stop-failure", ONE, error="rate_limit")["done"], "ignored")
        self.assertFalse([call for call in self.remote_calls(calls) if " push " in call])
        seen = self.manager(other, TWO).step()
        self.assertEqual((seen.action["action"], seen.state["wait"]), ("SURVEY", None))

    def test_a_push_that_loses_against_a_save_in_between_is_made_again(self) -> None:
        """Another checkout pauses the run between the read of the hook and its push: the branch holds both."""
        self.manager(self.project, ONE).start(self.REQUEST, local_remote_push=True)
        other = self.clone("other")
        hooked, raced = self.manager(self.project, ONE), []
        real = hooked.store._push

        def push(commit: str) -> None:
            if not raced:
                raced.append(True)
                self.manager(other, "a-terminal").pause()
            real(commit)

        hooked.store._push = push
        self.assertEqual(hooked.hook_stop_failure("rate_limit"), "limit_recorded")
        state = self.manager(other, "a-terminal").store.load("demo-1")
        self.assertEqual((state["pause_requested"], state["limit"]["session"], state["lease"]["owner"]), (True, ONE, None))
        # When another session took the run in between, the branch stays as that session left it.
        self.setUp()
        self.manager(self.project, ONE).start(self.REQUEST, local_remote_push=True)
        other = self.clone("other")
        hooked, raced = self.manager(self.project, ONE), []
        real = hooked.store._push

        def overtaken(commit: str) -> None:
            if not raced:
                raced.append(True)
                self.clock.advance(leases_module.AGENT_SECONDS + 5)
                self.manager(other, TWO).resume(None)
            real(commit)

        hooked.store._push = overtaken
        self.assertEqual(hooked.hook_stop_failure("rate_limit"), "ignored")
        state = self.manager(other, TWO).store.load("demo-1")
        self.assertEqual((state["lease"]["owner"], state["limit"]), (TWO, None))

    @unittest.skipUnless(hasattr(os, "fork"), "a process that ends in the middle of a save is made with fork")
    def test_a_hook_that_ends_around_its_push_leaves_one_truth_on_the_branch(self) -> None:
        for arrives in (False, True):
            with self.subTest(arrives=arrives):
                self.setUp()
                self.manager(self.project, ONE).start(self.REQUEST, local_remote_push=True)
                hooked = self.manager(self.project, ONE)
                pid = os.fork()
                if pid == 0:
                    real = hooked.store._push

                    def push(commit: str) -> None:
                        if arrives:
                            real(commit)
                        os._exit(7)

                    hooked.store._push = push
                    try:
                        hooked.hook_stop_failure("rate_limit")
                    finally:
                        os._exit(0)
                self.assertEqual(os.waitpid(pid, 0)[1] >> 8, 7)
                fresh = self.manager(self.clone("fresh"), TWO)
                status = fresh.status()
                self.assertEqual(status.state["waiting"]["limit_recorded"], arrives)
                if not arrives:
                    # Another checkout cannot see the note; the one of the dead hook records it.
                    self.assertIn(f"Held by session {ONE} until ", status.text)
                    self.assertNotIn("reported a usage limit", status.text)
                    with self.assertRaises(LeaseHeld):
                        fresh.resume(None)
                    self.assertEqual(self.manager(self.project, TWO).step().action["action"], "NONE")
                self.assertEqual(fresh.resume(None).action["action"], "SURVEY")

    def test_an_orphan_note_costs_no_call_to_the_remote(self) -> None:
        self.manager(self.project, ONE).start(self.REQUEST, local_remote_push=True)
        root = self.project / ".gvidanto"

        def calls() -> int:
            since = len(self.runner.calls)
            self.manager(self.project, ONE).step()
            return len(self.remote_calls(since))

        usual = calls()
        limitnote.write(root, project="demo-1", session="gone-session", generation=1, at=self.clock())
        self.assertEqual(calls(), usual)
        self.assertFalse(limitnote.any_left(root))

    @unittest.skipUnless(hasattr(os, "fork"), "the second process is made with fork")
    def test_a_save_of_another_process_with_its_fetch_and_push_is_waited_for(self) -> None:
        for _ in range(3):
            self.setUp()
            self.manager(self.project, ONE).start(self.REQUEST, local_remote_push=True)
            other = self.manager(self.project, "a-terminal")
            pid = os.fork()
            if pid == 0:
                try:
                    while True:
                        with contextlib.suppress(StoreConflict):  # the hook saved first: the owner says it again
                            other.pause()
                            break
                finally:
                    os._exit(0)
            lock = self.project / ".gvidanto" / "store.lock"
            ends = time.monotonic() + 30
            while not lock.exists() and time.monotonic() < ends:
                pass
            self.assertEqual(self.fire("stop-failure", ONE, error="rate_limit")["done"], "limit_recorded")
            os.waitpid(pid, 0)
            state = self.manager(self.project, "a-terminal").store.load("demo-1")
            self.assertEqual((state["pause_requested"], state["limit"]["session"], state["lease"]["owner"]),
                             (True, ONE, None))

    def test_a_remote_that_does_not_answer_leaves_the_run_as_it_is_and_no_lock_behind(self) -> None:
        self.manager(self.project, ONE).start(self.REQUEST, local_remote_push=True)
        before = tree(self.project / ".gvidanto" / "projects")

        def limited(project: Path, session: str) -> Any:
            real = self.runner

            def slow(argv: Any, **options: Any) -> Any:
                if any(word in f" {' '.join(map(str, argv))} " for word in self.REMOTE):
                    raise ToolTimeout("no answer")
                return real(argv, **options)

            return Engine(project, clock=self.clock, ids=self.ids, plugin_root=self.run_engine().plugin_root,
                          runner=slow, github=self.sim_double, session=session)

        payload = {"session_id": ONE, "cwd": str(self.project), "hook_event_name": "StopFailure", "error": "rate_limit"}
        done = hooks.handle("stop-failure", json.dumps(payload).encode("utf-8"), engine=limited)
        self.assertEqual(done["done"], "limit_noted")
        self.assertEqual(tree(self.project / ".gvidanto" / "projects"), before)
        self.assertFalse((self.project / ".gvidanto" / "store.lock").exists())
        self.assertEqual(self.manager(self.project, ONE).step().action["action"], "SURVEY")

    def test_the_programs_of_a_hook_share_one_time_limit_below_the_host_s(self) -> None:
        now = [100.0]
        seen: list[Any] = []

        def runner(argv: Any, **options: Any) -> str:
            seen.append(options["timeout"])
            now[0] += 15
            return "ran"

        run = hooks.bounded(runner, 40.0, clock=lambda: now[0])  # type: ignore[arg-type]
        self.assertEqual([run(["git"], timeout=600.0), run(["git"]), run(["git"], timeout=5.0)], ["ran"] * 3)
        self.assertEqual(seen, [40.0, 25.0, 5.0])
        with self.assertRaises(ToolTimeout):
            run(["git"], timeout=600.0)
        declared = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        for name, event in hooks.EVENTS.items():
            self.assertGreaterEqual(declared[event][0]["hooks"][0]["timeout"], hooks.TIME_BUDGET[name] + 5)

    def test_a_hook_takes_nothing_from_a_start_that_is_refused_on_a_service_branch(self) -> None:
        """D-116: the copy a refused start made is removed by that start, whatever hook ran in between."""
        request = {"text": "Add a farewell function", "simulate": True, "project": "demo-1", "store": "branch"}
        engine = self.manager(self.project, ONE)
        seen: list[dict[str, bytes]] = []

        def refused_late(state: Any, now: str) -> Any:
            seen.append(tree(self.project / ".gvidanto"))
            for session in (ONE, TWO):
                self.assertEqual(self.fire("stop-failure", session, error="server_error")["done"], "ignored")
            self.assertEqual(tree(self.project / ".gvidanto"), seen[0])
            raise ProjectError("a refusal late in the start")

        with mock.patch.object(engine, "_take_lease", refused_late), self.assertRaises(ProjectError):
            engine.start(request, local_remote_push=True)
        self.assertIn("branch-store.json", seen[0])  # the start had made its copy when it was refused
        self.assertEqual(tree(self.project / ".gvidanto"), {})  # and removed all of it, hook or no hook
        # So the checkout takes a local task afterwards (D-115).
        started = self.manager(self.project, ONE).start({"text": "A local task", "simulate": True, "project": "demo-2"})
        self.assertEqual(started.action["action"], "SURVEY")


class SessionStartTest(HookScenario):
    def test_the_family_of_the_model_is_kept_once_for_the_session_that_holds_the_run(self) -> None:
        result = self.started()
        self.assertEqual(self.fire("session-start", source="resume", model="claude-opus-5-6[1m]"),
                         {"hook": "session-start", "done": "manager_recorded"})
        manager = self.state()["recovery"]["manager"]
        self.assertEqual((manager["model"], manager["source"], manager["session"]), ("opus", "hook", ONE))
        self.assertEqual(self.names("manager_model"),
                         [{"model": "opus", "source": "hook", "preferred": "opus", "applied": True}])
        before = self.stored()
        self.assertEqual(self.fire("session-start", source="compact", model="claude-opus-5-6")["done"], "unchanged")
        for nothing in (None, "", 5, "the model; rm -rf /", "x" * 200):
            self.assertEqual(self.fire("session-start", model=nothing)["done"], "ignored")
        self.assertEqual(self.stored(), before)
        self.assertIn("The Manager's model: opus, seen by a hook, not verified.", self.engine().status().text)
        # What a hook saw outranks what the Manager says about the same session.
        shown = self.note(self.engine(session=ONE, manager_model="fable").step())
        self.assertEqual(self.state()["recovery"]["manager"]["model"], "opus")
        self.assertEqual(len(self.names("manager_model")), 1)
        # The result that was out when the hook saved is still taken.
        self.note(self.engine(session=ONE).submit("SURVEY", result.action["expected_revision"],
                                                  json.dumps(survey_payload())))
        self.assertEqual(self.state()["prep"], "ASK")
        self.assertEqual(shown.action["action"], "SURVEY")

    def test_a_strict_run_refuses_the_session_a_hook_saw_on_another_model(self) -> None:
        self.started(model_strict="opus")
        self.fire("session-start", model="claude-sonnet-5-6")
        with self.assertRaises(Exception) as caught:
            self.engine(session=ONE).step()
        self.assertIn("this session runs on sonnet", str(caught.exception))
        # Saying something else on the command line does not outrank what the hook saw.
        with self.assertRaises(Exception):
            self.engine(session=ONE, manager_model="opus").step()
        # The remedy the refusal names works: the owner switches with /model, which need not start the session
        # again, and resumes; the model stated then replaces the older observation, also for later commands.
        resumed = self.note(self.engine(session=ONE, manager_model="claude-opus-5-6").resume())
        self.assertEqual(resumed.action["action"], "SURVEY")
        self.assertEqual((self.state()["recovery"]["manager"]["model"], self.state()["recovery"]["manager"]["source"]),
                         ("opus", "reported"))
        self.assertEqual(self.note(self.engine(session=ONE).step()).action["action"], "SURVEY")
        with self.assertRaises(Exception):
            self.engine(session=ONE, manager_model="sonnet").resume()  # a resume on another model is still refused
        # A newer observation counts again.
        self.fire("session-start", model="claude-sonnet-5-6")
        with self.assertRaises(Exception):
            self.engine(session=ONE).step()
        self.fire("session-start", model="claude-opus-5-6")
        self.assertEqual(self.note(self.engine(session=ONE).step()).action["action"], "SURVEY")


class NativeContinuationTest(HookScenario):
    """The session a hook recorded the limit for calls the module again: it is running, so its limit is over."""

    def test_the_limited_session_goes_on_by_itself_and_no_other_one_does(self) -> None:
        result = self.to_implement_as(ONE)
        self.fire("stop-failure", error="rate_limit")
        self.assertEqual(self.state()["wait"]["state"], "WAIT_LIMIT")
        # Another session only sees the limit.
        other = self.note(self.engine(session=TWO).step())
        self.assertEqual((other.action["action"], other.state["wait"]), ("NONE", "WAIT_LIMIT"))
        self.assertEqual(self.names("limit_recovered"), [])
        again = self.note(self.engine(session=ONE).step())
        self.assertEqual((again.action["action"], again.action["inputs"]["action_id"]),
                         ("IMPLEMENT", result.action["inputs"]["action_id"]))
        (event,) = self.names("limit_recovered")
        self.assertEqual((event["path"], event["attempt"], event["scope"], event["source"], event["until_recorded"]),
                         ("native", 1, "unknown", "hook", False))
        state = self.state()
        self.assertEqual((state["limit"], state["lease"]["owner"], state["recovery"]["attempts"]), (None, ONE, 1))
        self.assertEqual(state["wakeups"]["observed"], 0)  # no wake-up was involved
        # The result of the agent that worked through the limit is taken once, for either revision.
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        payload = json.dumps({"summary": "bye was added"})
        done = self.note(self.engine(session=ONE).submit("IMPLEMENT", result.action["expected_revision"], payload))
        self.assertEqual(done.action["action"], "REVIEW")
        for revision in (result.action["expected_revision"], again.action["expected_revision"]):
            self.assert_refused(StaleRevision, lambda: self.engine(session=ONE).submit("IMPLEMENT", revision, payload))
        self.assertEqual(self.state()["recovery"]["attempts"], 0)  # an accepted result starts a new row

    def test_the_result_handed_in_first_is_taken_and_then_the_session_goes_on(self) -> None:
        result = self.to_implement_as(ONE)
        self.fire("stop-failure", error="rate_limit")
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        done = self.note(self.engine(session=ONE).submit(
            "IMPLEMENT", result.action["expected_revision"], json.dumps({"summary": "bye was added"})))
        # The result went in while the run was limited, and the same call ended the limit of this session.
        self.assertEqual(done.action["action"], "REVIEW")
        self.assertEqual([item["path"] for item in self.names("limit_recovered")], ["native"])
        self.assertEqual(len(self.state()["execution"]["phases"]["P1"]["commits"]), 1)

    def test_going_on_by_itself_is_bounded_and_manual_recovery_never_does_it(self) -> None:
        self.to_implement_as(ONE)
        for attempt in (1, 2, 3):
            self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "limit_recorded")
            again = self.note(self.engine(session=ONE).step())
            self.assertEqual((again.action["action"], self.state()["recovery"]["attempts"]), ("IMPLEMENT", attempt))
        self.fire("stop-failure", error="rate_limit")
        stuck = self.note(self.engine(session=ONE).step())
        self.assertEqual((stuck.action["action"], stuck.state["wait"]), ("NONE", "WAIT_LIMIT"))
        self.assertEqual(len(self.names("limit_recovered")), 3)
        self.assertEqual(self.note(self.engine(session=ONE).resume()).action["action"], "IMPLEMENT")
        self.assertEqual(self.state()["recovery"]["attempts"], 0)
        # A run started with manual recovery: the same session stays limited until the owner resumes.
        self.setUp()
        self.started(recovery="manual")
        self.fire("stop-failure", error="rate_limit")
        self.assertEqual(self.note(self.engine(session=ONE).step()).state["wait"], "WAIT_LIMIT")
        self.assertEqual(self.names("limit_recovered"), [])

    def test_a_late_event_of_the_session_that_still_holds_the_run_cannot_be_told_from_a_new_one(self) -> None:
        """The host's event carries no generation and no time: a late copy reads as a limit reached again.

        What the module checks is the run, the lease owner and that the lease is in force, on the state it
        saves on. So a stale event of the session that holds the run again is recorded, costs one of the
        bounded automatic attempts, and repeats no work; a copy that arrives while the run is limited, or
        after another session took the run, changes nothing.
        """
        result = self.to_implement_as(ONE)
        event = {"error": "rate_limit", "error_details": DETAILS}
        self.assertEqual(self.fire("stop-failure", **event)["done"], "limit_recorded")
        generation = self.state()["lease"]["generation"]
        limited = self.stored()
        self.assertEqual(self.fire("stop-failure", **event)["done"], "ignored")  # a copy while limited: no lease
        self.assertEqual(self.stored(), limited)
        again = self.note(self.engine(session=ONE).step())  # the session goes on by itself
        self.assertGreater(self.state()["lease"]["generation"], generation)
        # The same event once more, late: the session holds the run again, so it is taken as a new limit.
        self.assertEqual(self.fire("stop-failure", **event)["done"], "limit_recorded")
        state = self.state()
        self.assertEqual((state["limit"]["source"], state["limit"]["session"], state["lease"]["owner"]),
                         ("hook", ONE, None))
        self.assertEqual(state["recovery"]["attempts"], 1)
        # Its next call ends that record: the second attempt of the three, and the same action as before.
        third = self.note(self.engine(session=ONE).step())
        self.assertEqual((third.action["action"], third.action["inputs"]["action_id"]),
                         ("IMPLEMENT", result.action["inputs"]["action_id"]))
        self.assertEqual([item["attempt"] for item in self.names("limit_recovered")], [1, 2])
        # The agent's result is taken once, whichever revision it was issued for, and nothing was done twice.
        write(Path(result.action["inputs"]["worktree"]) / "app.py", APP + BYE)
        payload = json.dumps({"summary": "bye was added"})
        done = self.note(self.engine(session=ONE).submit("IMPLEMENT", third.action["expected_revision"], payload))
        self.assertEqual(done.action["action"], "REVIEW")
        for revision in (result.action["expected_revision"], again.action["expected_revision"],
                         third.action["expected_revision"]):
            self.assert_refused(StaleRevision, lambda: self.engine(session=ONE).submit("IMPLEMENT", revision, payload))
        self.assertEqual(len(self.state()["execution"]["phases"]["P1"]["commits"]), 1)
        for data in self.stored().values():
            self.assertNotIn(DETAILS.split(":")[0].encode(), data)
        # Once another session holds the run, a late event of the first one changes nothing.
        self.clock.advance(3 * HOUR)
        self.note(self.engine(session=TWO).resume())
        held = self.stored()
        self.assertEqual(self.fire("stop-failure", **event)["done"], "ignored")
        self.assertEqual(self.stored(), held)
        self.assertEqual(self.state()["lease"]["owner"], TWO)

    def test_under_manual_operation_the_limited_session_does_not_go_on_by_itself(self) -> None:
        """The owner refused wake-ups and was told that nothing recovers by itself: that holds for this path too."""
        result = self.started()
        result = self.note(self.engine(session=ONE).submit(
            "SURVEY", result.action["expected_revision"], json.dumps(survey_payload())))
        answers = []
        for question in result.action["inputs"]["questions"]:
            if question["kind"] == "permission":
                choice = "refuse" if question["permission"] == "background" else "grant"
            else:
                choice = "short"
            answers.append({"id": question["id"], "choice": choice, "quote": f"I say {choice}"})
        planning = self.note(self.engine(session=ONE).submit(
            "ASK_OWNER", result.action["expected_revision"], json.dumps({"answers": answers})))
        self.assertEqual(planning.action["action"], "PLAN")
        self.fire("stop-failure", error="rate_limit")
        again = self.note(self.engine(session=ONE).step())
        self.assertEqual((again.action["action"], again.state["wait"]), ("NONE", "WAIT_LIMIT"))
        self.assertEqual(self.names("limit_recovered"), [])
        self.assertIn("It can end by: /gvidanto:resume at any time.", again.text)
        self.assertIn("manual (the owner chose manual operation)", again.text)
        self.assertEqual(self.note(self.engine(session=ONE).resume()).action["action"], "PLAN")

    def test_native_and_scheduled_recovery_at_once_recover_the_limit_once(self) -> None:
        result = self.to_implement_as(ONE)
        self.fire("stop-failure", error="rate_limit")
        self.clock.advance(HOUR + 60)  # the cooldown is over: a wake-up may try as well
        native = self.engine(session=ONE)
        real_save = native.store.save
        woken: list[Any] = []

        def save(state: dict[str, Any], **options: Any) -> dict[str, Any]:
            if not woken:
                woken.append(self.note(self.engine(session=WAKE).continue_run()))
            return real_save(state, **options)

        native.store.save = save  # type: ignore[method-assign]
        with self.assertRaises(LeaseHeld):
            native.step()  # the wake-up saved first and holds the run now
        self.assertEqual([item["path"] for item in self.names("limit_recovered")], ["wake-up"])
        state = self.state()
        self.assertEqual((state["lease"]["owner"], state["recovery"]["attempts"]), (WAKE, 1))
        self.assertEqual(woken[0].action["inputs"]["action_id"], result.action["inputs"]["action_id"])
        # The other order: the session went on first; the wake-up finds the run held and does nothing.
        self.setUp()
        self.to_implement_as(ONE)
        self.fire("stop-failure", error="rate_limit")
        self.clock.advance(HOUR + 60)
        self.note(self.engine(session=ONE).step())
        with self.assertRaises(NotContinued) as caught:
            self.engine(session=WAKE).continue_run()
        self.assertIn("another session holds the run", str(caught.exception))
        self.assertEqual([item["path"] for item in self.names("limit_recovered")], ["native"])


class InterruptedManagerTest(HookScenario):
    """A Manager that stopped in the middle: with a hook the limit is on record, without one the lease ends."""

    def test_with_a_hook_a_wake_up_takes_over_after_the_cooldown(self) -> None:
        result = self.to_implement_as(ONE)
        self.fire("stop-failure", error="rate_limit")
        with self.assertRaises(NotContinued) as caught:
            self.engine(session=WAKE).continue_run()
        self.assertIn("it is tried again from", str(caught.exception))
        self.clock.advance(HOUR + 60)
        woken = self.note(self.engine(session=WAKE).continue_run())
        self.assertEqual((woken.action["action"], woken.action["inputs"]["action_id"]),
                         ("IMPLEMENT", result.action["inputs"]["action_id"]))
        (event,) = self.names("limit_recovered")
        self.assertEqual((event["path"], event["source"]), ("wake-up", "hook"))
        # The first session comes back later: its limit is gone, and the run is held by the wake-up.
        with self.assertRaises(LeaseHeld):
            self.engine(session=ONE).step()

    def test_without_a_hook_the_run_is_continued_after_the_lease_ended_with_the_same_action(self) -> None:
        """A sudden stop with no hook and no limit record at all."""
        result = self.to_implement_as(ONE)
        before = self.state()
        self.assertEqual((before["limit"], before["lease"]["owner"]), (None, ONE))
        with self.assertRaises(NotContinued) as caught:
            self.engine(session=WAKE).continue_run()
        self.assertIn("another session holds the run", str(caught.exception))
        self.clock.advance(leases_module.AGENT_SECONDS + 1)
        woken = self.note(self.engine(session=WAKE).continue_run())
        self.assertEqual((woken.action["action"], woken.action["inputs"]["action_id"]),
                         ("IMPLEMENT", result.action["inputs"]["action_id"]))
        self.assertEqual(woken.action["inputs"]["worktree"], result.action["inputs"]["worktree"])
        state = self.state()
        self.assertEqual((state["issued"]["count"], state["lease"]["owner"], state["operations"]),
                         (2, WAKE, before["operations"]))
        self.assertEqual([(item["action"], item["count"]) for item in self.names("action_reissued")],
                         [("IMPLEMENT", 2)])
        for name in ("limit_recorded", "limit_recovered", "write_intended"):
            self.assertEqual(self.events(name), [], name)

    def test_an_interrupted_subagent_is_issued_again_with_the_model_of_the_moment(self) -> None:
        """The agent never answers: the same action comes again, and its model is chosen from what is on record now."""
        result = self.to_implement_as(ONE)
        self.assertEqual(result.action["inputs"]["model"], "opus")
        # While the agent was out, opus was recorded as unavailable from a terminal.
        self.engine(session="a-terminal").limit(model="opus", reason="unavailable")
        self.clock.advance(leases_module.AGENT_SECONDS + 1)
        again = self.note(self.engine(session=ONE).step())
        self.assertEqual((again.action["inputs"]["action_id"], again.action["inputs"]["model"],
                          again.action["inputs"]["model_fallbacks"]),
                         (result.action["inputs"]["action_id"], "fable", ["sonnet"]))
        self.assertEqual(self.state()["issued"]["count"], 2)
        self.assertEqual(self.state()["recovery"]["last_models"]["implementer"], "fable")
        self.assertEqual(self.names("model_switched"),
                         [{"role": "implementer", "from": "opus", "to": "fable", "reason": "fallback"}])
        self.assertEqual(models.ROLE_DEFAULTS["implementer"], ("opus", "fable", "sonnet"))


class HookCommandTest(HookScenario):
    """``gvidanto hook``: one event from standard input, nothing on standard output, exit code 0 whatever happens."""

    def run_hook(self, name: str, data: bytes, *extra: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run([sys.executable, str(LAUNCHER), "hook", name, *extra], input=data,
                              capture_output=True, check=False, cwd=str(self.base))

    def event(self, **extra: Any) -> bytes:
        return json.dumps({"session_id": ONE, "cwd": str(self.project), **extra}).encode("utf-8")

    def test_the_launcher_records_the_limit_and_says_nothing(self) -> None:
        self.started()
        done = self.run_hook("stop-failure", self.event(hook_event_name="StopFailure", error="rate_limit",
                                                        error_details=DETAILS))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
        limit = self.state()["limit"]
        self.assertEqual((limit["scope"], limit["source"], limit["session"]), ("unknown", "hook", ONE))
        told = self.run_hook("stop-failure", self.event(error="rate_limit"), "--json")
        self.assertEqual(told.returncode, 0)
        self.assertEqual(json.loads(told.stdout), {"hook": "stop-failure", "done": "ignored",
                                                   "reason": "not_this_session"})

    def test_nothing_makes_the_command_fail(self) -> None:
        self.started()
        before = self.stored()
        cases = (
            ("stop-failure", b""), ("stop-failure", b"\x00\xff garbage"), ("session-start", b"[]"),
            ("stop-failure", b"x" * (hooks.MAX_INPUT_BYTES + 10)), ("no-such-event", self.event(error="rate_limit")),
            ("session-start", self.event(model={"id": "opus"})), ("stop-failure", json.dumps({"cwd": "/"}).encode()),
        )
        for name, data in cases:
            with self.subTest(name=name, data=data[:20]):
                done = self.run_hook(name, data)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, b"", b""))
        self.assertEqual(self.stored(), before)

    def test_an_error_inside_the_handler_is_swallowed_by_the_command(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(hooks, "handle", side_effect=RuntimeError("boom")), \
                mock.patch.object(sys, "stdin", io.StringIO("{}")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["hook", "stop-failure", "--json"])
        self.assertEqual((code, out.getvalue(), err.getvalue()), (cli.EXIT_OK, "", ""))


class RecoveryDiagnosticsTest(HookScenario):
    """Diagnostic files are separate from state and never authorize a retry."""

    def setUp(self) -> None:
        super().setUp()
        self.home = self.base / "private settings"
        self.logs = self.home / "recovery"
        self.enterContext(mock.patch.dict(os.environ, {"GVIDANTO_CONFIG_HOME": str(self.home)}))

    def read_log(self, suffix: str) -> dict[str, Any]:
        path, = self.logs.glob(f"*-{suffix}.json")
        raw = path.read_text(encoding="utf-8")
        for forbidden in (ONE, TWO, str(self.project), "demo-1", "SECRET-DETAIL", "transcript", "Example Road"):
            self.assertNotIn(forbidden, raw)
        if os.name != "nt":
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        return json.loads(raw)

    def test_expired_lease_and_ignored_events(self) -> None:
        self.started()
        before = self.stored()
        self.fire("stop-failure", session=TWO, error="rate_limit")
        self.fire("stop-failure", agent_id="agent", error="rate_limit")
        self.assertFalse(self.logs.exists())
        self.clock.advance(leases_module.AGENT_SECONDS + 1)
        self.fire("stop-failure", error="rate_limit", error_details=DETAILS)
        self.fire("session-start", model="opus")
        for name in ("session-start", "stop-failure"):
            log = self.read_log(name + "-ignored")
            self.assertEqual((log["outcome"], log["lease"], log["generation"]), ("ignored", "expired", 1))
            self.assertLess(log["expires"], log["observed_at"])
        self.assertEqual(self.read_log("stop-failure-ignored")["kind"], "rate_limit")
        self.assertEqual(self.stored(), before)

    def test_repeated_event_does_not_hide_the_first_limit_and_native_return(self) -> None:
        from gvidanto import recoverylog

        result = self.to_implement_as()
        recoverylog.command(self.project, "step", result)
        self.fire("stop-failure", error="rate_limit", error_details=DETAILS)
        log = self.read_log("stop-failure-result")
        self.assertEqual(log["run"], self.read_log("step-result")["run"])
        self.assertEqual((log["outcome"], log["lease"]), ("limit_recorded", "held"))
        self.fire("stop-failure", error="rate_limit")
        self.fire("session-start", model="opus")
        self.assertEqual(self.read_log("session-start-ignored")["lease"], "released")
        self.assertEqual(self.read_log("stop-failure-result"), log)
        self.engine(session=ONE).step()
        native = self.read_log("native-result")
        self.assertEqual((native["outcome"], native["limited"]), ("recovered", True))
        self.assertEqual(len(self.names("limit_recovered")), 1)

    def test_a_note_that_was_not_written_is_not_reported_as_recorded(self) -> None:
        self.to_implement_as()
        hooked = self.engine(session=ONE)
        append = hooked.store.append_event

        def append_event(*args: Any, **options: Any) -> None:
            self.engine(session="a-terminal").limit(None)  # after the last read of the hook
            append(*args, **options)

        hooked.store.append_event = append_event  # type: ignore[method-assign]
        payload = {"session_id": ONE, "cwd": str(self.project), "hook_event_name": "StopFailure", "error": "server_error"}
        done = hooks.handle("stop-failure", json.dumps(payload).encode("utf-8"), engine=lambda project, session: hooked)
        self.assertEqual(done["done"], "ignored")
        self.assertEqual(self.names("interruption_recorded"), [])
        self.assertFalse(list(self.logs.glob("*-stop-failure-result.json")))
        log = self.read_log("stop-failure-ignored")
        self.assertEqual((log["outcome"], log["lease"], log["kind"]), ("ignored", "lost", "server_error"))

    def before_the_save(self, act: Any) -> Any:
        """The engine of a hook of ``ONE`` for which ``act`` happens right before its first save."""
        hooked, left = self.engine(session=ONE), [act]
        real = hooked.store.save

        def save(new: dict[str, Any], **options: Any) -> dict[str, Any]:
            if left:
                left.pop()()
            return real(new, **options)

        hooked.store.save = save  # type: ignore[method-assign]
        return hooked

    def test_lost_is_said_of_a_lease_that_went_and_of_nothing_else(self) -> None:
        """A rate limit overtaken by a limit of the owner or by another manager said ``held``."""
        limit, pause = (lambda: self.engine(session="a-terminal").limit(None),
                        lambda: self.engine(session="a-terminal").pause())
        rate, other, start = {"error": "rate_limit"}, {"error": "server_error"}, {"model": "claude-opus-5-6"}
        cases = [
            # the hook, its fields, where, what happens, what the host hears, the file, the lease in it
            ("stop-failure", rate, self.before_the_save, limit, "ignored", "stop-failure-ignored", "lost"),
            ("stop-failure", rate, self.before_the_save, lambda: self.taken_by(TWO), "ignored", "stop-failure-ignored", "lost"),
            ("stop-failure", rate, self.seen_first, self.and_back, "ignored", "stop-failure-ignored", "lost"),
            ("stop-failure", other, self.seen_first, self.and_back, "ignored", "stop-failure-ignored", "lost"),
            ("stop-failure", other, self.seen_first, limit, "ignored", "stop-failure-ignored", "lost"),
            ("session-start", start, self.seen_first, self.and_back, "ignored", "session-start-ignored", "lost"),
            ("session-start", start, self.before_the_save, lambda: self.taken_by(TWO), "ignored", "session-start-ignored", "lost"),
            # The run only moved: the lease is the one the hook saw.
            ("stop-failure", rate, self.before_the_save, pause, "limit_recorded", "stop-failure-result", "held"),
            ("stop-failure", rate, self.seen_first, self.saved_by_the_session, "limit_recorded", "stop-failure-result", "held"),
            ("stop-failure", other, self.seen_first, pause, "interruption_recorded", "stop-failure-result", "held"),
            ("session-start", start, self.seen_first, pause, "ignored", "session-start-error", "held"),
        ]
        for number, (name, fields, where, act, done, file, lease) in enumerate(cases):
            with self.subTest(case=number, hook=name, fields=fields, where=where.__name__, lease=lease):
                self.setUp()
                self.to_implement_as()
                self.assertEqual(self.handled(where(act), name, **fields)["done"], done)
                log = self.read_log(file)
                # The lease in the file is the one the event was about, the first, whatever stands now.
                self.assertEqual((log["lease"], log["generation"], log["outcome"]),
                                 (lease, 1, done if file.endswith("result") else file.rsplit("-", 1)[1]))
                self.assertEqual(len(list(self.logs.glob(f"*-{name}-*.json"))), 1)

    def test_a_note_of_another_error_is_not_waited_for_and_the_file_says_so(self) -> None:
        """The note of an error that is no limit is worth no wait: under a lock somebody else holds it is dropped."""
        self.to_implement_as()
        child = self.holding(1.5)
        done = self.fire("stop-failure", error="server_error")
        child.wait()
        self.assertEqual(done, {"hook": "stop-failure", "done": "ignored", "reason": "error"})
        self.assertEqual(self.names("interruption_recorded"), [])
        log = self.read_log("stop-failure-error")
        self.assertEqual((log["outcome"], log["lease"], log["kind"]), ("error", "held", "server_error"))

    def launcher(self, *words: str) -> int:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return cli.main(list(words))

    def test_a_refused_command_from_a_directory_of_the_checkout_is_named_like_the_others(self) -> None:
        """``continue --repo <a directory inside>`` wrote a file named by the hash of that directory."""
        from gvidanto import recoverylog

        self.started()
        inside = self.project / "docs" / "deep"
        inside.mkdir(parents=True)
        for name in ("continue", "resume"):
            self.assertEqual(self.launcher(name, "--repo", str(inside), "--session", ONE), cli.EXIT_BLOCKED)
        key = recoverylog._key(self.project.resolve())
        self.assertEqual(sorted(item.name for item in self.logs.iterdir()),
                         [f"{key}-continue-refused.json", f"{key}-resume-refused.json"])
        self.assertNotEqual(key, recoverylog._key(inside.resolve()))

    def test_no_saved_setting_is_needed_and_reading_writes_nothing(self) -> None:
        """The privacy page: written after five commands of a run and by the hooks, whatever was saved as a setting."""
        here = ["--repo", str(self.project)]
        for words in (["status", *here], ["config", *here], ["report", *here], ["history", *here],
                      ["resume", *here, "--session", ONE, "--no-such-option"]):
            self.launcher(*words)
        self.assertFalse(self.home.exists())
        self.assertEqual(self.launcher("start", *here, "--session", ONE, "--text", "Add a farewell", "--simulate", "--json"), 0)
        self.assertEqual(sorted(item.name for item in self.home.iterdir()), ["recovery"])  # no settings file came with it
        log = self.read_log("start-result")
        self.assertEqual(set(log), {"at", "version", "event", "run", "revision", "outcome"})
        if os.name != "nt":
            self.assertEqual([item.stat().st_mode & 0o777 for item in (self.home, self.logs)], [0o700, 0o700])
        # What resets the settings or reads them leaves the files, and nothing of the module removes them.
        before = {item.name: item.read_bytes() for item in self.logs.iterdir()}
        for words in (["config", "reset", "--user", *here], ["config", *here], ["status", *here]):
            self.launcher(*words)
        self.launcher("pause", *here)
        self.assertEqual({item.name: item.read_bytes() for item in self.logs.iterdir()}, before)

    def test_a_refused_resume_is_noted_also_where_there_is_no_run(self) -> None:
        plain = self.base / "no run here"
        plain.mkdir()
        self.assertEqual(self.launcher("resume", "--repo", str(plain), "--session", ONE), cli.EXIT_BLOCKED)
        self.assertEqual(self.launcher("step", "--repo", str(plain), "--session", ONE), cli.EXIT_BLOCKED)
        self.launcher("resume", "--repo", str(self.base / "no such directory"), "--session", ONE)
        path, = self.logs.iterdir()
        self.assertTrue(path.name.endswith("-resume-refused.json"))
        self.assertEqual(set(json.loads(path.read_text(encoding="utf-8"))), {"at", "version", "event", "outcome"})
        self.assertNotIn("no run here", path.read_text(encoding="utf-8"))

    def test_the_names_of_the_files_are_a_closed_list_of_fifteen(self) -> None:
        from gvidanto import recoverylog

        result = self.started()
        state, names = self.state(), set()
        with mock.patch.object(recoverylog, "_save", side_effect=lambda project, event, slot, fields: names.add(f"{event}-{slot}")):
            for name in ("start", "step", "submit", "continue", "resume", "status", "pause", "report", "archive"):
                recoverylog.command(self.project, name, result)
                recoverylog.command(self.project, name, error="NOT_CONTINUED")
            for event, outcomes in recoverylog._OUTCOMES.items():
                for outcome in (*outcomes, "ignored", "error", "no such outcome"):
                    recoverylog.observation(self.engine(session=ONE), event, outcome, state, self.clock())
        self.assertEqual(len(names), 15, sorted(names))
        self.assertEqual({name for name in names if name.endswith("-refused")}, {"continue-refused", "resume-refused"})

    def test_nothing_is_written_where_it_may_not_be_and_no_command_fails_for_it(self) -> None:
        here = ["--repo", str(self.project), "--session", ONE]
        blocked = self.base / "a file where the settings would be"
        blocked.write_text("x", encoding="utf-8")
        for home in ("relative/settings", str(blocked), str(self.project / "inside")):
            with self.subTest(home=home), mock.patch.dict(os.environ, {"GVIDANTO_CONFIG_HOME": home}):
                self.assertEqual(self.launcher("resume", *here), cli.EXIT_BLOCKED)  # there is no run: refused as ever
        self.assertFalse(self.home.exists())
        self.assertFalse((self.project / "inside").exists())
        self.assertEqual(blocked.read_text(encoding="utf-8"), "x")

    def test_launcher_distinguishes_refused_wake_and_owner_resume(self) -> None:
        self.started()
        before = self.stored()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["continue", "--repo", str(self.project), "--session", TWO])
            self.assertEqual(code, cli.EXIT_BLOCKED)
            self.assertEqual(self.stored(), before)
            self.assertEqual(self.read_log("continue-refused")["outcome"], "NOT_CONTINUED")
            code = cli.main(["resume", "--repo", str(self.project), "--session", ONE])
            self.assertEqual(code, cli.EXIT_OK)
            self.assertEqual(self.read_log("resume-result")["outcome"], "SURVEY")

    def test_failed_diagnostic_cannot_change_the_hook_or_its_recovery(self) -> None:
        self.started()
        with mock.patch("gvidanto.recoverylog._save", side_effect=OSError(DETAILS)):
            self.assertEqual(self.fire("stop-failure", error="rate_limit")["done"], "limit_recorded")
            self.engine(session=ONE).step()
        self.assertIsNone(self.state()["limit"])
        self.assertFalse(self.logs.exists())

    def test_no_output_inside_the_project_or_through_directory_links(self) -> None:
        from gvidanto import recoverylog

        result = self.started()
        with mock.patch.dict(os.environ, {"GVIDANTO_CONFIG_HOME": str(self.project / "settings")}):
            recoverylog.command(self.project, "start", result)
        self.assertFalse((self.project / "settings").exists())
        self.home.mkdir(exist_ok=True)
        try:
            self.logs.symlink_to(self.project, target_is_directory=True)
        except OSError:
            self.skipTest("no directory symlinks")
        recoverylog.command(self.project, "resume", error="NOT_CONTINUED")
        self.assertFalse(list(self.project.glob("*-resume-*.json")))


if __name__ == "__main__":
    unittest.main()
