"""Two sessions of one run as two processes: a lease that ends under one of them while the other takes over.

Every race here has two real processes (``os.fork``) that meet at named
places, so each interleaving is the same on every run. The clock is a file
both read. A request to GitHub is counted when it is made, apart from what
it does: "one merge" and "one request to merge" are two statements.
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import shutil
import signal
import time
import traceback
import unittest
from pathlib import Path
from typing import Any, Callable
from unittest import mock

from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    APP,
    BYE,
    BYE_TEST,
    ROOT,
    Interrupted,
    MergeScenario,
    plan_payload,
    real_git,
    report,
    setUpModule,
    survey_payload,
    write,
)

from gvidanto import workspace
from gvidanto.clock import shifted
from gvidanto.engine import Engine
from gvidanto.errors import GitError, GvidantoError, LeaseHeld, StoreConflict, TransportError
from gvidanto.sim import SimGitHub

ONE, TWO, THREE = "session-one", "session-two", "session-three"
LOGIN = {"app.py": APP + BYE + "\n\ndef login(name, password):\n    return bool(name and password)\n",
         "tests/test_bye.py": BYE_TEST}
#: How long a process waits for the other one before the test fails.
PATIENCE = 60.0
WRITES = ("create_pull", "update_pull", "merge_pull")


class FileClock:
    """One time for all processes of a race; it moves only when somebody moves it."""

    def __init__(self, path: Path, start: str) -> None:
        self.path = path
        self.at(start)

    def __call__(self) -> str:
        return self.path.read_text(encoding="ascii")

    def at(self, now: str) -> None:
        temporary = self.path.with_name(f"{self.path.name}.{os.getpid()}")
        temporary.write_text(now, encoding="ascii")
        os.replace(temporary, self.path)

    def advance(self, seconds: float) -> None:
        self.at(shifted(self(), seconds))


class Meeting:
    """Named places where the processes of a race wait for each other."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir()

    def reach(self, place: str) -> None:
        (self.directory / place).touch()

    def reached(self, place: str) -> bool:
        return (self.directory / place).exists()

    def wait(self, *places: str) -> None:
        """Until one of ``places`` was reached."""
        until = time.monotonic() + PATIENCE
        while not any(self.reached(place) for place in places):
            if time.monotonic() > until:
                raise AssertionError(f"nobody reached {' or '.join(places)}")
            time.sleep(0.005)


class Counted:
    """The simulator, with every request that writes noted in a file before it is made."""

    def __init__(self, inner: SimGitHub, log: Path, before: Callable[[str], None] | None = None,
                 after: Callable[[str], None] | None = None) -> None:
        self._inner, self._log, self._before, self._after = inner, log, before, after

    def __getattr__(self, name: str) -> Any:
        found = getattr(self._inner, name)
        if name not in WRITES:
            return found

        def request(*args: Any, **options: Any) -> Any:
            if self._before is not None:
                self._before(name)
            with open(self._log, "a", encoding="utf-8") as handle:
                handle.write(f"{os.getpid()} {name}\n")
            done = found(*args, **options)
            if self._after is not None:
                self._after(name)
            return done

        return request


class Child:
    """A process of the test that runs ``work`` and says how it ended."""

    def __init__(self, meeting: Meeting, name: str, work: Callable[[], Any]) -> None:
        self.meeting, self.name = meeting, name
        self.answer_file = meeting.directory / f"{name}.json"
        self.pid = os.fork()
        if self.pid:
            return
        code = 0
        try:
            os.setpgid(0, 0)
            answer: dict[str, Any] = {}
            try:
                result = work()
                answer = {"ok": True, "action": result.action, "text": result.text}
            except GvidantoError as error:
                answer = {"ok": False, "code": error.code, "text": error.message}
            except BaseException:  # noqa: BLE001 - told to the test, which fails on it
                answer = {"ok": False, "code": "CRASH", "text": traceback.format_exc()}
            self.answer_file.write_text(json.dumps(answer), encoding="utf-8")
            meeting.reach(f"{name}-done")
        except BaseException:  # noqa: BLE001
            traceback.print_exc()
            code = 1
        finally:
            os._exit(code)

    def join(self) -> dict[str, Any]:
        self.meeting.wait(f"{self.name}-done")
        self.reap()
        answer = json.loads(self.answer_file.read_text(encoding="utf-8"))
        if answer.get("code") == "CRASH":
            raise AssertionError(answer["text"])
        return answer

    def reap(self) -> None:
        with contextlib.suppress(ChildProcessError):
            os.waitpid(self.pid, 0)

    def kill(self) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self.pid, signal.SIGKILL)
        self.reap()


@unittest.skipUnless(hasattr(os, "fork"), "the two processes of a race are made with fork")
class Races(MergeScenario):
    """One prepared run, copied back to where it was before every race."""

    store_kind = "local"
    session = ONE

    def setUp(self) -> None:
        super().setUp()
        self.clock = FileClock(self.base / "clock", "2030-01-01T00:00:00Z")
        self.log = self.base / "requests"
        getattr(SimGitHub(self.base / "github" / "pulls.json", self.project), "count_requests", lambda: None)()
        self._races = 0
        self._children: list[Child] = []
        self.addCleanup(lambda: [child.kill() for child in self._children])

    # -- the sessions ---------------------------------------------------------------

    def github(self, project: Path, **hooks: Any) -> Counted:
        """One GitHub for every checkout."""
        return Counted(SimGitHub(self.base / "github" / "pulls.json", project, self.runner), self.log, **hooks)

    def engine(self, **options: Any) -> Engine:
        project = options.pop("project", self.project)
        hooks = {name: options.pop(name) for name in ("before", "after") if name in options}
        options.setdefault("session", self.session)
        options.setdefault("github", self.github(project, **hooks))
        options.setdefault("runner", self.runner)
        options.setdefault("wait_limit", 0.0)
        options.setdefault("sleep", lambda seconds: None)
        return Engine(project, clock=self.clock, ids=self.ids, plugin_root=ROOT, **options)

    def start(self, *args: Any, **request: Any) -> Any:
        if self.store_kind == "branch":
            request["store"] = "branch"
        return super().start(*args, **request)

    def store(self) -> Any:
        return self.engine().store

    def second_checkout(self) -> Path:
        """Another clone of the repository, as another machine has it."""
        clone = self.base / "second"
        real_git(self.base, "clone", "--quiet", str(self.origin), str(clone))
        for key in ("user.name", "user.email"):
            real_git(clone, "config", key, "Test" if key == "user.name" else "test@example.invalid")
        return clone

    # -- a race ---------------------------------------------------------------------

    def keep(self) -> None:
        """Remember the files as they are: every race begins with them."""
        self.kept = self.base.with_name(self.base.name + " kept")
        shutil.copytree(self.base, self.kept, symlinks=True)
        self.addCleanup(shutil.rmtree, self.kept, True)

    def again(self) -> Meeting:
        for path in self.base.iterdir():
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        shutil.copytree(self.kept, self.base, symlinks=True, dirs_exist_ok=True)
        self._races += 1
        return Meeting(self.base / "meeting")

    def child(self, meeting: Meeting, name: str, work: Callable[[], Any]) -> Child:
        made = Child(meeting, name, work)
        self._children.append(made)
        return made

    def requests(self, name: str) -> int:
        if not self.log.exists():
            return 0
        return sum(1 for line in self.log.read_text(encoding="utf-8").splitlines() if line.endswith(f" {name}"))

    def assert_told(self, answer: dict[str, Any], *parts: str) -> None:
        for part in parts:
            self.assertIn(part, answer["text"])
        for lie in ("nothing was changed", "nothing was saved", "nothing was recorded"):
            self.assertNotIn(lie, answer["text"])

    def let_the_lease_end(self) -> None:
        self.clock.at(shifted(self.state()["lease"]["expires_at"], 1))


class MergeRaceTest(Races):
    """The lease ends while the request to merge is on its way: one request, one merge, and a true answer."""

    def prepare(self) -> Any:
        """The run right before the passing review that leads through the gate to the merge."""
        result = self.answer(self.submit(super().start(**self.where()), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        result = self.implement(result, {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST})
        self.assertEqual(result.action["action"], "REVIEW", result.action)
        self.inputs, self.revision = result.action["inputs"], result.action["expected_revision"]
        return result

    def where(self) -> dict[str, Any]:
        return {"store": "branch"} if self.store_kind == "branch" else {}

    def hand_in(self, **options: Any) -> Any:
        return self.engine(**options).submit("REVIEW", self.revision, json.dumps(report(self.inputs, "PASS")))

    def assert_one_merge(self) -> None:
        self.assertEqual((self.requests("merge_pull"), len(self.first_parents())), (1, 1), "requests, merges")
        counted = getattr(SimGitHub(self.base / "github" / "pulls.json", self.project), "requests", self.requests)
        self.assertEqual(counted("merge_pull"), 1)  # the simulator counts them as well, over all processes

    def test_eight_takeovers_during_the_request(self) -> None:
        self.prepare()
        self.keep()
        for number in range(8):
            asleep, twice = bool(number & 1), number % 4 == 3  # before the request left, or after it took effect
            with self.subTest(number=number, asleep=asleep, twice=twice):
                meeting = self.again()

                def stop(name: str) -> None:
                    if name == "merge_pull":
                        meeting.reach("sending")
                        meeting.wait("taken-over")

                first = self.child(meeting, "first", lambda: self.hand_in(**{"before" if asleep else "after": stop}))
                meeting.wait("sending", "first-done")
                self.let_the_lease_end()
                second = self.child(meeting, "second", lambda: self.engine(session=TWO).resume())
                seen = second.join()
                if twice:
                    self.clock.advance(3600)
                    self.child(meeting, "third", lambda: self.engine(session=TWO).resume()).join()
                meeting.reach("taken-over")
                lost = first.join()
                self.assertTrue(seen["ok"], seen)
                if asleep:
                    self.assertIn("a request of another command may still be on its way", seen["text"])
                # The one that lost the run says what it sent, what GitHub answered and who holds the run.
                self.assertTrue(lost["ok"], lost)
                self.assert_told(lost, "the merge of pull request #1", "merged it as", TWO)
                self.assertEqual(lost["action"]["action"], "NONE")
                self.assert_one_merge()
                self.clock.advance(7200)
                done = self.engine(session=TWO).resume()
                self.assertEqual(done.action["action"], "NONE", done.action)
                self.assert_one_merge()
                state = self.state()
                self.assertEqual(state["lease"]["owner"], TWO)
                self.assertEqual({item["owner"] for item in self.events("lease_taken")[1:]}, {TWO})
                merge = self.record()["merge"]
                self.assertEqual((self.record()["stage"], merge["external"], merge["merge_sha"]),
                                 ("DONE", False, self.first_parents()[0]))
                self.assertEqual([item["verdict"] for item in self.record()["reviews"]], ["PASS"])

    def test_a_session_that_died_before_the_request_left_is_followed_by_one_request(self) -> None:
        """Its process is gone: nothing can be sent any more once the time of a request has passed as well."""
        self.prepare()
        self.keep()
        meeting = self.again()

        def die(name: str) -> None:
            if name == "merge_pull":
                meeting.reach("sending")
                time.sleep(PATIENCE)

        first = self.child(meeting, "first", lambda: self.hand_in(before=die))
        meeting.wait("sending", "first-done")
        first.kill()
        until = self.merges()[0]["intent"]["until"]
        self.clock.at(until)
        early = self.engine(session=TWO).resume()
        self.assertEqual((early.action["action"], self.requests("merge_pull")), ("ESCALATE", 0))
        self.assertIn("may be on its way until", early.text)
        self.clock.advance(3600)
        done = self.engine(session=TWO).resume()
        self.assertEqual(done.action["action"], "NONE", done.action)
        self.assert_one_merge()

    def test_a_process_that_only_sleeps_is_never_taken_for_a_dead_one(self) -> None:
        self.prepare()
        self.keep()
        meeting = self.again()

        def stop(name: str) -> None:
            if name == "merge_pull":
                meeting.reach("sending")
                meeting.wait("go")

        first = self.child(meeting, "first", lambda: self.hand_in(before=stop))
        meeting.wait("sending", "first-done")
        os.killpg(first.pid, signal.SIGSTOP)
        self.clock.advance(30 * 24 * 3600)
        for _ in range(3):
            held = self.engine(session=TWO).resume()
            self.assertEqual((held.action["action"], self.requests("merge_pull")), ("ESCALATE", 0))
            self.assertIn(f"process {first.pid} of this machine", held.text)
            self.clock.advance(24 * 3600)
        meeting.reach("go")
        os.killpg(first.pid, signal.SIGCONT)
        self.assert_told(first.join(), "the merge of pull request #1")
        self.assertEqual(self.engine(session=TWO).resume().action["action"], "NONE")
        self.assert_one_merge()

    def test_the_lease_lasts_for_the_request_or_nothing_is_sent(self) -> None:
        """The reads before the request took nearly the whole lease: it is saved again, longer, before the request."""
        self.prepare()
        engine = self.engine()
        real, left = engine._last_look, []

        def look(*args: Any) -> Any:
            done = real(*args)
            self.clock.at(shifted(self.state()["lease"]["expires_at"], -5))
            return done

        engine._last_look = look
        hub = engine._github
        hub._before = lambda name: left.append(
            (self.clock(), self.state()["lease"]["expires_at"])) if name == "merge_pull" else None
        engine.submit("REVIEW", self.revision, json.dumps(report(self.inputs, "PASS")))
        ((now, ends),) = left
        self.assertGreaterEqual(ends, shifted(now, 90))
        self.assert_one_merge()

    def test_a_lost_answer_waits_until_the_request_can_take_no_effect(self) -> None:
        self.prepare()

        def lost(name: str) -> None:
            if name == "merge_pull":
                raise TransportError("no answer")

        # The request never reached GitHub, and nobody can tell.
        engine = self.engine()
        engine._github._before = None
        real = engine._github._inner.merge_pull
        calls = []

        def merge_pull(*args: Any, **options: Any) -> Any:
            calls.append(args)
            if len(calls) == 1:
                raise TransportError("no answer")
            return real(*args, **options)

        engine._github._inner.merge_pull = merge_pull
        first = engine.submit("REVIEW", self.revision, json.dumps(report(self.inputs, "PASS")))
        self.assertEqual((first.action["action"], self.requests("merge_pull")), ("ESCALATE", 1))
        soon = self.engine().resume()
        self.assertEqual((soon.action["action"], self.requests("merge_pull")), ("ESCALATE", 1))
        self.assertIn("may be on its way until", soon.text)
        self.clock.advance(300)
        self.assertEqual(self.engine().resume().action["action"], "NONE")
        self.assertEqual((self.requests("merge_pull"), len(self.first_parents())), (2, 1))


class MergeRaceOnABranchTest(MergeRaceTest):
    """The same with the records on a service branch, and the second session in a clone of its own."""

    store_kind = "branch"

    def test_eight_takeovers_from_another_checkout(self) -> None:
        """Nothing here can ask the other process: only its answer, or the owner after a look, ends the wait."""
        self.prepare()
        clone = self.second_checkout()
        self.keep()
        for number in range(8):
            asleep = bool(number & 1)
            with self.subTest(number=number, asleep=asleep):
                meeting = self.again()

                def stop(name: str) -> None:
                    if name == "merge_pull":
                        meeting.reach("sending")
                        meeting.wait("taken-over")

                first = self.child(meeting, "first", lambda: self.hand_in(**{"before" if asleep else "after": stop}))
                meeting.wait("sending", "first-done")
                self.let_the_lease_end()
                there = lambda: self.engine(project=clone, session=TWO)  # noqa: E731
                seen = self.child(meeting, "second", lambda: there().resume()).join()
                self.assertTrue(seen["ok"], seen)
                meeting.reach("taken-over")
                lost = first.join()
                self.assertTrue(lost["ok"], lost)
                self.assert_told(lost, "the merge of pull request #1", TWO)
                self.assert_one_merge()
                real_git(clone, "fetch", "--quiet", "origin")
                self.assertEqual(there().resume().action["action"], "NONE")
                self.assert_one_merge()
                self.assertEqual(there().store.load("demo-1")["lease"]["owner"], TWO)


    def test_a_request_of_a_machine_that_is_gone_is_the_owner_s_to_judge(self) -> None:
        self.prepare()
        clone = self.second_checkout()
        meeting = Meeting(self.base / "meeting")

        def die(name: str) -> None:
            if name == "merge_pull":
                meeting.reach("sending")
                time.sleep(PATIENCE)

        first = self.child(meeting, "first", lambda: self.hand_in(before=die))
        meeting.wait("sending", "first-done")
        first.kill()
        self.let_the_lease_end()
        there = lambda **more: self.engine(project=clone, session=TWO, **more)  # noqa: E731
        self.assertEqual(there().resume().action["action"], "ESCALATE")
        self.clock.advance(2 * 24 * 3600)
        # A wake-up looks and sends nothing, however late it is.
        woken = there().continue_run()
        self.assertEqual((woken.action["action"], self.requests("merge_pull")), ("ESCALATE", 0))
        self.assertIn("resume once more", woken.text)
        # The owner was told what the next resume means, and gives it.
        self.assertEqual(there().resume().action["action"], "NONE")
        self.assert_one_merge()


class PublishRaceTest(Races):
    """The same for the push of a phase branch and for its pull request."""

    def prepare(self) -> None:
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        self.assertEqual(result.action["action"], "IMPLEMENT", result.action)
        for name, text in {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST}.items():
            write(Path(result.action["inputs"]["worktree"]) / name, text)
        self.revision = result.action["expected_revision"]

    def pushed(self, before: Callable[[str], None] | None = None, after: Callable[[str], None] | None = None) -> Any:
        """The push of a phase branch, counted when it leaves like a request to GitHub."""
        real = workspace.push_branch

        def push(*args: Any, **options: Any) -> None:
            if before is not None:
                before("push")
            with open(self.log, "a", encoding="utf-8") as handle:
                handle.write(f"{os.getpid()} push\n")
            real(*args, **options)
            if after is not None:
                after("push")

        return mock.patch.object(workspace, "push_branch", push)

    def test_eight_takeovers_during_a_push_or_the_opening_of_a_pull_request(self) -> None:
        self.prepare()
        self.keep()
        for number in range(8):
            kind, asleep = ("push", "create_pull")[number & 1], bool(number & 2)
            with self.subTest(number=number, kind=kind, asleep=asleep):
                meeting = self.again()

                def stop(name: str) -> None:
                    if name == kind:
                        meeting.reach("sending")
                        meeting.wait("taken-over")

                hooks = {"before" if asleep else "after": stop}

                def first() -> Any:
                    with self.pushed(**hooks):
                        return self.engine(**hooks).submit("IMPLEMENT", self.revision, '{"summary": "bye"}')

                def second() -> Any:
                    with self.pushed():
                        return self.engine(session=TWO).resume()

                one = self.child(meeting, "first", first)
                meeting.wait("sending", "first-done")
                self.let_the_lease_end()
                seen = self.child(meeting, "second", second).join()
                self.assertTrue(seen["ok"], seen)
                self.assertEqual(seen["action"]["action"], "ESCALATE" if asleep else "REVIEW", seen)
                meeting.reach("taken-over")
                lost = one.join()
                self.assertTrue(lost["ok"], lost)
                self.assert_told(lost, "Recorded: the result of IMPLEMENT", TWO,
                                 "the remote took it" if kind == "push" else "GitHub opened #1")
                if asleep:
                    self.clock.advance(120)
                    with self.pushed():
                        self.assertEqual(self.engine(session=TWO).resume().action["action"], "REVIEW")
                self.assertEqual((self.requests("push"), self.requests("create_pull")), (1, 1))
                pulls = json.loads((self.base / "github" / "pulls.json").read_text(encoding="utf-8"))["pulls"]
                self.assertEqual((len(pulls), self.record()["pr"], self.state()["lease"]["owner"]), (1, 1, TWO))


class PublishRaceOnABranchTest(PublishRaceTest):
    store_kind = "branch"


class AbandonedAttemptTest(Races):
    """A command begins a write and ends before or while it sends it; the run goes on in another container."""

    store_kind = "branch"

    def prepare(self, *, reviewed: bool) -> None:
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        self.assertEqual(result.action["action"], "IMPLEMENT", result.action)
        for name, text in {"app.py": APP + BYE, "tests/test_bye.py": BYE_TEST}.items():
            write(Path(result.action["inputs"]["worktree"]) / name, text)
        self.payload: Any = {"summary": "bye"}
        if reviewed:
            result = self.submit(result, self.payload)
            self.payload = report(result.action["inputs"], "PASS")
        self.out = result.action
        self.clone = self.second_checkout()

    def hand_in(self, engine: Engine) -> Any:
        return engine.submit(self.out["action"], self.out["expected_revision"], json.dumps(self.payload))

    def there(self) -> Engine:
        """A session in a container that has nothing of the first checkout."""
        return self.engine(project=self.clone, session=TWO)

    def last(self) -> tuple[str, str, int]:
        entry = self.state()["operations"][-1]
        return entry["kind"], entry["status"], entry["attempts"]

    def assert_merged_once(self) -> None:
        self.assertEqual((self.requests("merge_pull"), len(self.first_parents())), (1, 1))

    @staticmethod
    def fails(*args: Any, **options: Any) -> Any:
        raise TransportError("GitHub did not answer")

    def test_the_last_look_before_a_merge_fails(self) -> None:
        self.prepare(reviewed=True)
        engine = self.engine()
        engine._last_look = self.fails
        with self.assertRaises(TransportError):
            self.hand_in(engine)
        self.assertEqual((self.last(), self.state()["technical"]), (("merge", "failed", 1), {}))
        self.assertIn("not sent", self.state()["operations"][-1]["error"])
        self.let_the_lease_end()
        self.assertEqual(self.there().continue_run().action["action"], "NONE")  # a wake-up, no owner
        self.assert_merged_once()

    def test_a_session_that_lost_the_run_leaves_the_attempt_to_the_other_one(self) -> None:
        self.prepare(reviewed=True)
        engine, seen = self.engine(), {}

        def look(*args: Any) -> Any:
            self.let_the_lease_end()
            with contextlib.suppress(GvidantoError):
                self.there().resume()
            seen.update(copy.deepcopy(self.state()))
            raise TransportError("GitHub did not answer")

        engine._last_look = look
        with contextlib.suppress(GvidantoError):
            self.hand_in(engine)
        self.assertEqual(seen["lease"]["owner"], TWO)
        self.assertEqual(self.state(), seen)

    def test_a_pause_between_the_intent_of_a_merge_and_its_request(self) -> None:
        self.prepare(reviewed=True)
        engine = self.engine()
        real = engine._last_look

        def look(*args: Any) -> Any:
            done = real(*args)
            self.engine(session="a-terminal").pause()
            return done

        engine._last_look = look
        self.hand_in(engine)
        self.assertEqual((self.last(), self.state()["pause_requested"]), (("merge", "failed", 1), True))
        self.assertEqual(self.requests("merge_pull"), 0)
        self.let_the_lease_end()
        self.assertEqual(self.there().resume().action["action"], "NONE")
        self.assert_merged_once()

    def test_the_look_for_a_pull_request_fails(self) -> None:
        self.prepare(reviewed=False)
        engine = self.engine()
        engine._github._inner.find_pull = self.fails
        with self.assertRaises(TransportError):
            self.hand_in(engine)
        self.assertEqual(self.last(), ("pull_request", "failed", 1))
        self.let_the_lease_end()
        real_git(self.clone, "fetch", "--quiet", "origin")
        self.assertEqual(self.there().continue_run().action["action"], "REVIEW")
        self.assertEqual(self.requests("create_pull"), 1)

    def test_a_push_and_a_pull_request_that_got_no_answer(self) -> None:
        for kind in ("push", "pull_request"):
            with self.subTest(kind=kind):
                self.setUp()
                self.prepare(reviewed=False)
                engine = self.engine()
                broken = mock.patch.object(workspace, "push_branch", side_effect=GitError("could not resolve host"))
                if kind == "pull_request":
                    broken = mock.patch.object(engine._github._inner, "create_pull", side_effect=self.fails)
                with broken, self.assertRaises(GvidantoError):
                    self.hand_in(engine)
                self.assertEqual(self.last(), (kind, "unknown", 1))
                if kind == "push":
                    # The commit is in the first container only, which pushes it again at once.
                    self.assertEqual(self.engine().step().action["action"], "REVIEW")
                else:
                    self.let_the_lease_end()
                    self.assertEqual(self.there().continue_run().action["action"], "REVIEW")
                self.assertEqual(len(json.loads((self.base / "github" / "pulls.json").read_text())["pulls"]), 1)

    def test_a_container_that_is_gone_while_it_opens_the_pull_request(self) -> None:
        """Nothing says what it did. After its time the request is made again: GitHub holds one for a branch."""
        self.prepare(reviewed=False)
        meeting = Meeting(self.base / "meeting")

        def die(name: str) -> None:
            meeting.reach("sending")
            time.sleep(PATIENCE)

        first = self.child(meeting, "first", lambda: self.hand_in(self.engine(before=die)))
        meeting.wait("sending", "first-done")
        first.kill()
        self.assertEqual(self.last(), ("pull_request", "intended", 1))
        self.let_the_lease_end()
        real_git(self.clone, "fetch", "--quiet", "origin")
        early = self.there().resume()
        self.assertIn("may be on its way until", early.text)
        self.assertEqual(self.requests("create_pull"), 0)
        self.clock.advance(1800)
        self.assertEqual(self.there().continue_run().action["action"], "REVIEW")
        self.assertEqual(self.requests("create_pull"), 1)

    def test_an_attempt_that_cannot_be_closed_stays_an_open_intent(self) -> None:
        self.prepare(reviewed=True)
        engine = self.engine()

        def look(*args: Any) -> Any:
            engine.store.save = mock.Mock(side_effect=GitError("the remote does not answer"))
            raise TransportError("GitHub did not answer")

        engine._last_look = look
        with self.assertRaises(TransportError):
            self.hand_in(engine)
        self.assertEqual(self.last(), ("merge", "intended", 1))
        # This checkout still knows that nothing was sent; another one asks the owner.
        self.assertEqual(self.engine().resume().action["action"], "NONE")
        self.assert_merged_once()

    def test_a_request_the_lease_does_not_outlast_does_not_leave(self) -> None:
        """The time runs out between the last read of the run and the request itself."""
        self.prepare(reviewed=True)
        engine = self.engine()
        real, late = engine._ended_right, []

        def ended(state: dict[str, Any], kinds: Any) -> Any:
            if not late and "merge" in tuple(kinds):
                late.append(self.requests("merge_pull"))
                self.clock.at(shifted(state["lease"]["expires_at"], -30))
            return real(state, kinds)

        engine._ended_right = ended
        self.assertEqual(self.hand_in(engine).action["action"], "NONE")
        self.assertEqual(late, [0])
        merge = self.state()["operations"][-1]
        self.assertEqual((merge["kind"], merge["status"], merge["attempts"]), ("merge", "done", 2))
        self.assert_merged_once()

    def test_the_module_acts_only_with_its_lease_on_record(self) -> None:
        """A session goes on with an action of the module after the holder died: the takeover is saved before it."""
        self.prepare(reviewed=False)
        dying = self.engine()
        dying._perform = mock.Mock(side_effect=Interrupted("the process ended"))
        with self.assertRaises(Interrupted):
            self.hand_in(dying)
        self.assertEqual((self.record()["stage"], self.state()["lease"]["owner"]), ("VERIFY", ONE))
        self.let_the_lease_end()
        engine, seen = self.engine(session=TWO), []
        real = engine._perform

        def perform(state: dict[str, Any], pending: Any) -> None:
            stored = self.state()["lease"]
            seen.append((stored["owner"], stored["expires_at"] >= shifted(self.clock(), 450)))
            real(state, pending)

        engine._perform = perform
        self.assertEqual(engine.step().action["action"], "REVIEW")
        self.assertEqual(set(seen), {(TWO, True)}, seen)


class LateReviewTest(Races):
    """The result of a Reviewer comes back after the lease of its session ended, while another one takes over."""

    def prepare(self) -> None:
        self.session = ONE
        result = self.answer(self.submit(self.start(), survey_payload(permissions=self.rights)))
        result = self.submit(self.submit(result, plan_payload(permissions=self.rights)), {})
        result = self.implement(result, LOGIN)
        self.assertEqual(result.action["inputs"]["passes"], 2)
        result = self.submit(result, report(result.action["inputs"], "PASS"))
        self.assertEqual((result.action["action"], result.action["inputs"]["pass"]), ("REVIEW", 2))
        self.out = result.action
        self.place = self.second_checkout() if self.store_kind == "branch" else self.project
        self.let_the_lease_end()

    def late(self, engine: Engine, verdict: str = "PASS", text: str | None = None) -> Any:
        return engine.submit("REVIEW", self.out["expected_revision"],
                             text if text is not None else json.dumps(report(self.out["inputs"], verdict)))

    def other(self, session: str = TWO) -> Engine:
        return self.engine(project=self.place, session=session)

    def second_reviews(self) -> list[str]:
        self.assertEqual((self.record()["reviews"][0]["pass"], self.record()["reviews"][0]["verdict"]), (1, "PASS"))
        return [item["verdict"] for item in self.record()["reviews"][1:]]

    def journal(self) -> list[dict[str, Any]]:
        return list(self.store().events("demo-1"))

    def test_eight_takeovers_that_read_the_run_before_the_result_was_saved(self) -> None:
        self.prepare()
        self.keep()
        for number in range(8):
            with self.subTest(number=number):
                meeting = self.again()

                def first() -> Any:
                    engine = self.engine()
                    save, push = engine.store.save, getattr(engine.store, "_push", None)
                    review = engine.store.write_review
                    saved: list[bool] = []

                    def saving(*args: Any, **options: Any) -> Any:
                        done = save(*args, **options)
                        saved.append(True)
                        return done

                    def meet() -> None:
                        if saved and not meeting.reached("first-saved"):
                            meeting.reach("first-saved")
                            meeting.wait("second-done")

                    def pushing(commit: str) -> None:
                        meet()  # between the look at the branch and the push
                        push(commit)

                    def reviewing(*args: Any, **options: Any) -> Any:
                        if push is None:
                            meet()
                        return review(*args, **options)

                    engine.store.save, engine.store.write_review = saving, reviewing
                    if push is not None:
                        engine.store._push = pushing
                    meeting.wait("second-read")
                    return self.late(engine)

                def second() -> Any:
                    engine = self.other()
                    free = engine._lease_free

                    def read(state: Any, now: str) -> bool:
                        done = free(state, now)
                        if not meeting.reached("second-read"):
                            meeting.reach("second-read")
                            meeting.wait("first-saved", "first-done")
                        return done

                    engine._lease_free = read
                    return engine.resume()

                one = self.child(meeting, "first", first)
                two = self.child(meeting, "second", second)
                won, lost = one.join(), two.join()
                self.assertTrue(won["ok"], won)
                self.assertFalse(lost["ok"] and lost["action"]["action"] == "REVIEW", lost)
                self.assertEqual(self.second_reviews(), ["PASS"])
                state = self.state()
                self.assertEqual((state["lease"]["owner"], state["lease"]["generation"]), (ONE, 2))
                # The one that did not get the run left no trace in its records.
                self.assertEqual([item["event"] for item in self.journal() if item["event"] in (
                    "work_restored", "work_not_restored", "resumed")], [])
                self.assertEqual(sum(1 for item in self.journal() if item["event"] == "result_accepted"
                                     and item["action"] == "REVIEW"), 2)

    def test_eight_late_results_after_the_takeover_write_nothing(self) -> None:
        """The late session looked at the lease before the takeover and writes after it: a refusal, or the result."""
        self.prepare()
        self.keep()
        for number in range(8):
            valid = bool(number & 1)
            with self.subTest(number=number, valid=valid):
                meeting = self.again()

                def first() -> Any:
                    engine = self.engine()
                    events, save = engine.store.events, engine.store.save

                    def meet() -> None:
                        if not meeting.reached("first-looked"):
                            meeting.reach("first-looked")
                            meeting.wait("second-done")

                    def reading(*args: Any) -> Any:
                        found = events(*args)
                        meet()
                        return found

                    def saving(*args: Any, **options: Any) -> Any:
                        meet()
                        return save(*args, **options)

                    engine.store.events, engine.store.save = reading, saving
                    return self.late(engine, text=None if valid else "{}")

                one = self.child(meeting, "first", first)
                meeting.wait("first-looked", "first-done")
                two = self.child(meeting, "second", lambda: self.other().resume()).join()
                self.assertTrue(two["ok"], two)
                self.assertEqual(two["action"]["action"], "REVIEW")
                late = one.join()
                self.assertFalse(late["ok"])
                self.assertEqual(self.second_reviews(), [])
                journal = self.journal()
                taken = max(index for index, item in enumerate(journal) if item["event"] == "lease_taken")
                self.assertEqual([item["event"] for item in journal[taken + 1:] if item["event"] == "result_refused"], [])
                # The holder's result is taken as it was handed out.
                done = self.other().submit("REVIEW", two["action"]["expected_revision"],
                                           json.dumps(report(two["action"]["inputs"], "PASS")))
                self.assertEqual(self.second_reviews(), ["PASS"])
                self.assertEqual((done.state["project_id"], self.state()["lease"]["owner"]), ("demo-1", TWO))
                self.assertEqual(self.requests("merge_pull"), 1)

    def test_eight_results_at_once_leave_one(self) -> None:
        """Nobody waits for anybody: three sessions hand in at the same moment."""
        self.prepare()
        self.keep()
        for number in range(8):
            with self.subTest(number=number):
                meeting = self.again()

                def hand_in(session: str) -> Callable[[], Any]:
                    def work() -> Any:
                        engine = self.engine(session=session)
                        meeting.wait("go")
                        return self.late(engine)
                    return work

                children = [self.child(meeting, session, hand_in(session)) for session in (ONE, TWO, THREE)]
                meeting.reach("go")
                answers = [child.join() for child in children]
                self.assertEqual(self.second_reviews(), ["PASS"])
                self.assertEqual(sum(answer["ok"] for answer in answers), 1, answers)
                self.assertEqual((self.requests("merge_pull"), len(self.first_parents())), (1, 1))

    def test_a_record_of_checks_is_not_left_by_a_session_that_lost_the_run(self) -> None:
        self.prepare()
        engine = self.engine()
        state = engine.store.load("demo-1")
        self.other().resume()
        head = self.record()["head_sha"]
        before = self.journal()
        for write_it in (
            lambda: engine.store.write_verification("demo-1", "P1", head, {"sha": head}, held=engine._fence(state)),
            lambda: engine.store.append_event("demo-1", {"event": "noted"}, held=engine._fence(state)),
            lambda: engine.store.write_source_plan("demo-1", "x", held=engine._fence(state)),
            lambda: engine.store.write_review("demo-1", "P1", head, 7, {}, held=engine._fence(state)),
        ):
            with self.assertRaises((LeaseHeld, StoreConflict)) as caught:
                write_it()
            self.assertIn("nothing was written", str(caught.exception))
        self.assertEqual(self.journal(), before)


class LateReviewOnABranchTest(LateReviewTest):
    store_kind = "branch"


if __name__ == "__main__":
    unittest.main()
