"""The action engine and records that were damaged, lost or put back: the journal, the list of runs, the state, a view.

Nothing is repaired by itself, no protection is counted anew because of
damage, and every refusal says what to do. The scenarios and their doubles
are in ``_engine_support``.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

from _support import ROOT, real_git
from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    FINDING,
    NOW,
    Scenario,
    report as review_report,
    setUpModule,
    write,
)

from gvidanto import cli, doctor, report, workspace
from gvidanto.errors import GvidantoError, StoreConflict
from gvidanto.store import LocalStore

STATE_BRANCH = "gvidanto/_state/main"
#: Runs in a process of its own, which ends (exit code 9) at the named point of a save or a closing.
KILLED = """
import os, sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from gvidanto import store
from gvidanto.store import LocalStore
point, root, run = sys.argv[2], Path(sys.argv[3]), sys.argv[4]
kept = LocalStore(root)
real_put, real_add = LocalStore._put, LocalStore._add
def put(self, path, text):
    if point in ("before-index", "create") and path.name == "gvidanto.json":
        os._exit(9)
    real_put(self, path, text)
    if point == "after-state" and path.name == "state.json":
        os._exit(9)
def add(self, path, data):
    if point == "half-entry":
        with open(path, "ab") as handle:
            handle.write(data[:len(data) // 2])
            handle.flush()
        os._exit(9)
    real_add(self, path, data)
LocalStore._put, LocalStore._add = put, add
if point == "before-index":
    kept.append_event(run, {"event": "archived", "quote": "close it"})
    kept.archive(run)
elif point == "create":
    import json
    value = json.loads((root / "projects" / run / "state.json").read_text("utf-8").replace(run, "late"))
    value["revision"] = 0
    kept.create(value, events=[{"event": "run_started"}])
elif point == "half-entry":
    kept.append_event(run, {"event": "result_refused", "id": "x", "n": 1})
else:
    value = kept.load(run)
    if len(sys.argv) > 5:
        value["language"] = sys.argv[5]
    kept.save(value, expected_revision=value["revision"], events=[{"event": "observed"}])
"""


class Damage(Scenario):
    push = True

    def begin(self, **request: Any) -> Any:
        return self.start(**request)

    def killed(self, point: str, *more: str, run: str | None = None) -> None:
        active = run or json.loads((self.root / "gvidanto.json").read_bytes())["active"]
        done = subprocess.run([sys.executable, "-c", KILLED, str(ROOT), point, str(self.root), active, *more],
                              timeout=60, capture_output=True, text=True)
        self.assertEqual(done.returncode, 9, done.stderr)

    def folder(self) -> Path:
        return self.root / "projects" / "demo-1"

    def journal(self) -> Path:
        return self.folder() / "events.jsonl"

    def doctor(self, *, fix: bool = False) -> Any:
        found = doctor.Doctor(env={**os.environ}, plugin_root=ROOT).run(
            str(self.project), offline=True, fix=fix)
        return next((item for item in found.capabilities if item.id == "state.records"), None)

    def refusal(self, call: Any) -> GvidantoError:
        with self.assertRaises(GvidantoError) as caught:
            call()
        return caught.exception

    def command(self, *args: str) -> tuple[int, dict[str, Any]]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([args[0], "--repo", str(self.project), *args[1:], "--json"])
        return code, json.loads(out.getvalue() or err.getvalue())

    def on_the_branch(self, name: str, change: Any) -> None:
        """Somebody commits another content of a file of the service branch."""
        clone = self.base / f"by hand {len(list(self.base.iterdir()))}"
        real_git(self.base, "clone", "--quiet", "--branch", STATE_BRANCH, str(self.origin), str(clone))
        for key, value in (("user.name", "Test"), ("user.email", "test@example.invalid"), ("core.autocrlf", "false")):
            real_git(clone, "config", key, value)
        path = clone / name
        data = change(path.read_bytes())
        path.write_bytes(data) if data is not None else path.unlink()
        real_git(clone, "add", "--all")
        real_git(clone, "commit", "--quiet", "-m", "by hand")
        real_git(clone, "push", "--quiet", "origin", STATE_BRANCH)


class DamagedJournalTest(Damage):
    """A. The stop after three refused results does not depend on a journal that is whole."""

    def refuse(self, result: Any) -> str:
        before = self.state()["revision"]
        error = self.refusal(lambda: self.engine().submit(result.action["action"], result.action["expected_revision"], "{}"))
        stopped = "the run is stopped for the owner" in str(error)
        self.assertEqual(self.state()["revision"] > before, stopped, str(error))
        return "stopped" if stopped else "refused"

    def reviewing(self) -> Any:
        result = self.to_review()
        self.assertEqual(result.action["action"], "REVIEW")
        return result

    def test_a_journal_that_was_cut_off_counts_the_refused_reviews(self) -> None:
        result = self.reviewing()
        path = self.journal()
        whole = path.read_bytes()
        for name, damage in (
            ("half of an entry", whole + b'{"event": "resul'),
            ("half of the last line", whole[:-(len(whole.splitlines()[-1]) // 2)]),
            ("a line of zeros", whole + b"\0" * 40),
            ("a line that is no JSON", whole + b"not an entry\n"),
        ):
            with self.subTest(damage=name):
                path.write_bytes(damage)
                state = (self.folder() / "state.json").read_bytes()
                said = [self.refuse(result) for _ in range(3)]
                self.assertEqual(said, ["refused", "refused", "stopped"])
                self.assertEqual(self.state()["wait"]["state"], "BLOCKED")
                now = path.read_bytes()
                self.assertTrue(now.startswith(damage), "the damage is kept as it is")
                rest = now[len(damage):].lstrip(b"\n").splitlines()
                self.assertTrue(all(json.loads(line)["event"] for line in rest))
                # Later results are not taken: the run is stopped.
                for _ in range(2):
                    self.refusal(lambda: self.engine().submit("REVIEW", result.action["expected_revision"], "{}"))
                self.assertEqual(self.state()["wait"]["state"], "BLOCKED")
                (self.folder() / "state.json").write_bytes(state)
                path.write_bytes(whole)

    def test_damage_between_two_refusals_does_not_start_the_count_again(self) -> None:
        result = self.reviewing()
        self.assertEqual([self.refuse(result), self.refuse(result)], ["refused", "refused"])
        whole = self.journal().read_bytes()
        lines = whole.splitlines(keepends=True)
        self.journal().write_bytes(b"".join([*lines[:-2], b"#" * 20 + b"\n", lines[-1]]))  # the first refusal is lost
        self.assertEqual(self.refuse(result), "stopped")

    def test_a_refusal_that_finds_the_store_busy_is_never_lost_without_a_word(self) -> None:
        """Four invalid results, none of them counted, and no word of it: the run would ask for a result without end."""
        result = self.to_review()

        def hand_in(engine: Any) -> GvidantoError:
            return self.refusal(lambda: engine.submit("REVIEW", result.action["expected_revision"], "{}"))

        for _ in range(4):
            engine = self.engine()
            engine.store.append_event = mock.Mock(side_effect=StoreConflict("another writer holds the lock"))
            error = hand_in(engine)
            self.assertEqual(error.code, "STORE_CONFLICT")
            self.assertIn("nothing was counted. Hand the same result in again", str(error))
        self.assertEqual(self.events("result_refused"), [])
        for count in (1, 2, 3):
            self.assertEqual(hand_in(self.engine()).code, "INVALID")
            self.assertEqual(len(self.events("result_refused")), count)
        self.assertEqual(self.state()["wait"]["state"], "BLOCKED")

    def test_a_process_that_ended_in_an_entry(self) -> None:
        result = self.reviewing()
        self.killed("half-entry")
        self.assertFalse(self.journal().read_bytes().endswith(b"\n"))
        self.assertEqual([self.refuse(result) for _ in range(3)], ["refused", "refused", "stopped"])

    def test_the_damage_is_named_by_status_and_doctor_and_stops_neither(self) -> None:
        self.reviewing()
        with self.journal().open("ab") as handle:
            handle.write(b"not an entry\n" + b'{"at": "20')
        before = self.journal().read_bytes()
        shown = self.engine().status()
        self.assertIn("The journal of this run is damaged: 1 line(s) cannot be read", shown.text)
        self.assertIn("the last line was cut off", shown.text)
        self.assertEqual(len(shown.state["records"]), 1)
        found = self.doctor()
        self.assertEqual(found.status, doctor.FAIL)
        self.assertIn("events.jsonl: 1 line(s) cannot be read", found.detail)
        self.assertIn("kept as it is", found.detail)
        self.assertEqual(self.journal().read_bytes(), before)

    def test_on_a_service_branch(self) -> None:
        result = self.begin(store="branch")
        self.on_the_branch("projects/demo-1/events.jsonl", lambda data: data + b'{"action": "SURV')
        self.assertIn("The journal of this run is damaged: the last line was cut off", self.engine().status().text)
        revision = result.action["expected_revision"]
        said = [str(self.refusal(lambda: self.engine().submit("SURVEY", revision, "{}"))) for _ in range(3)]
        self.assertEqual(["is stopped for the owner" in text for text in said], [False, False, True])
        kept = self.git(self.origin, "show", f"{STATE_BRANCH}:projects/demo-1/events.jsonl")
        self.assertIn('{"action": "SURV\n{', kept)


class LostListTest(Damage):
    """B. A run whose entry in the list of runs is gone is never hidden by another one."""

    def second(self) -> Any:
        return self.engine().start({"text": "Add something else", "simulate": True, "project": "second"},
                                   local_remote_push=True)

    def assert_refused_everywhere(self) -> None:
        for name, call in {
            "start": self.second, "status": lambda: self.engine().status(), "resume": lambda: self.engine().resume(),
            "step": lambda: self.engine().step(), "pause": lambda: self.engine().pause(),
            "continue": lambda: self.engine().continue_run(), "archive": lambda: self.engine().archive(),
            "report": lambda: self.engine().run_records(1),
        }.items():
            with self.subTest(command=name):
                text = str(self.refusal(call))
                for part in ("'demo-1'", "doctor --fix", "Nothing was"):
                    self.assertIn(part, text)
        self.assertFalse((self.root / "projects" / "second").exists())

    def test_a_missing_list_with_an_open_pull_request(self) -> None:
        result = self.to_review()
        state = (self.folder() / "state.json").read_bytes()
        (self.root / "gvidanto.json").unlink()
        self.assert_refused_everywhere()
        self.assertIn("pull request #1 not merged by it", str(self.refusal(self.second)))
        found = self.doctor()
        self.assertEqual(found.status, doctor.FAIL)
        self.assertIn("the list of runs is missing", found.detail)
        self.assertFalse((self.root / "gvidanto.json").exists(), "doctor alone changes nothing")
        self.assertEqual(self.doctor(fix=True).status, doctor.PASS)
        self.assertEqual(json.loads((self.root / "gvidanto.json").read_bytes()),
                         {"schema": 1, "target": "main", "active": "demo-1", "archived": []})
        self.assertEqual((self.folder() / "state.json").read_bytes(), state)
        self.assertIn("run_index", (self.root / "repairs.jsonl").read_text(encoding="utf-8"))
        again = self.submit(result, review_report(result.action["inputs"], "PASS"))
        self.assertNotEqual(again.action["action"], "REVIEW")

    def test_a_list_that_is_lost_after_a_start_looked_at_it(self) -> None:
        """The last look is under the lock that writes the new run."""
        self.to_review()
        fresh = json.loads((self.folder() / "state.json").read_text(encoding="utf-8").replace("demo-1", "second"))
        fresh["revision"] = 0
        (self.root / "gvidanto.json").unlink()
        with self.assertRaises(GvidantoError) as caught:
            LocalStore(self.root, self.clock).create(fresh)
        self.assertEqual(caught.exception.code, "RUN_UNLISTED")
        self.assertFalse((self.root / "projects" / "second").exists())
        self.assertFalse((self.root / "gvidanto.json").exists())

    def test_an_active_run_whose_directory_is_gone(self) -> None:
        self.to_review()
        workspace.remove_tree(self.folder())
        listed = (self.root / "gvidanto.json").read_bytes()
        for name in ("status", "resume", "step", "pause", "continue_run"):
            with self.subTest(command=name):
                error = self.refusal(getattr(self.engine(), name))
                self.assertEqual(error.code, "NO_ACTIVE_RUN")
                for part in (".gvidanto/projects/demo-1", "nothing was changed", "archive"):
                    self.assertIn(part, str(error))
        self.assertEqual((self.root / "gvidanto.json").read_bytes(), listed)
        self.assertFalse(self.folder().exists())
        self.engine().archive()
        self.assertEqual(self.second().action["action"], "SURVEY")

    def test_an_older_list_that_knows_no_open_run(self) -> None:
        self.start(project="earlier")
        self.engine().archive({"quote": "close it"})
        older = (self.root / "gvidanto.json").read_bytes()
        self._runs = 0
        self.to_review()
        (self.root / "gvidanto.json").write_bytes(older)
        self.assert_refused_everywhere()
        self.doctor(fix=True)
        self.assertEqual(json.loads((self.root / "gvidanto.json").read_bytes()),
                         {"schema": 1, "target": "main", "active": "demo-1", "archived": ["earlier"]})
        aside = list((self.root / "quarantine").glob("run_index-*/gvidanto.json"))
        self.assertEqual([path.read_bytes() for path in aside], [older])

    def test_an_older_list_never_makes_a_closed_run_active_again(self) -> None:
        self.start(project="earlier")
        older = (self.root / "gvidanto.json").read_bytes()
        self.engine().archive({"quote": "close it"})
        (self.root / "gvidanto.json").write_bytes(older)
        for call in (self.engine().resume, self.engine().step, self.engine().continue_run):
            self.assertIn("records that you closed it", str(self.refusal(call)))
        self.assertIn("records that you closed it", self.engine().status().text)
        self.doctor(fix=True)
        self.assertEqual(json.loads((self.root / "gvidanto.json").read_bytes())["archived"], ["earlier"])
        self.assertIsNone(json.loads((self.root / "gvidanto.json").read_bytes())["active"])

    def test_a_closing_that_was_cut_off_is_repeated_or_repaired(self) -> None:
        for way in ("archive", "doctor"):
            with self.subTest(way=way):
                name = f"cut-{way}"
                self.start(project=name)
                self.killed("before-index")
                self.assertEqual(json.loads((self.root / "gvidanto.json").read_bytes())["active"], name)
                self.assertIn("Close it again", str(self.refusal(self.engine().step)))
                if way == "archive":
                    self.assertEqual(self.engine().archive({"quote": "close it"}), name)
                else:
                    self.doctor(fix=True)
                index = json.loads((self.root / "gvidanto.json").read_bytes())
                self.assertEqual((index["active"], index["archived"][-1]), (None, name))

    def test_a_start_that_ended_before_the_list_was_written(self) -> None:
        self.start()
        self.engine().archive({"quote": "close it"})
        self.killed("create", run="demo-1")
        self.assertIsNone(json.loads((self.root / "gvidanto.json").read_bytes())["active"])
        self.assertEqual(self.engine().status().action["action"], "NONE")  # nobody was ever shown that run
        self.assertEqual(self.second().state["project_id"], "second")

    def test_a_run_that_was_saved_once_is_no_start_that_was_cut_off(self) -> None:
        self.start()
        self.engine().pause()
        self.assertGreater(self.state()["revision"], 0)
        (self.folder() / "starting.json").write_text(json.dumps({"project": "demo-1"}), encoding="utf-8")
        (self.root / "gvidanto.json").unlink()
        before = self.projects()
        self.assert_refused_everywhere()
        self.assertEqual(self.projects(), before)

    def test_two_open_runs_are_named_and_never_decided(self) -> None:
        self.start()
        (self.root / "gvidanto.json").unlink()
        with mock.patch.object(LocalStore, "refuse_unlisted", lambda *_, **__: None, create=True), \
                mock.patch.object(LocalStore, "unlisted", lambda *_, **__: (), create=True):
            self.second()  # what an earlier version did
        index = (self.root / "gvidanto.json").read_bytes()
        self.assertIn("The list of runs does not know 'demo-1'", self.engine().status().text)
        found = self.doctor(fix=True)
        self.assertEqual(found.status, doctor.FAIL)
        self.assertIn("more than one run is open", found.detail)
        self.assertEqual((self.root / "gvidanto.json").read_bytes(), index)
        self.engine().archive({"quote": "close it"})
        self.assert_refused_everywhere_but_the_second()

    def assert_refused_everywhere_but_the_second(self) -> None:
        text = str(self.refusal(lambda: self.engine().start({"text": "A third", "simulate": True, "project": "third"},
                                                            local_remote_push=True)))
        self.assertIn("'demo-1'", text)
        self.doctor(fix=True)
        self.assertEqual(self.engine().status().state["project_id"], "demo-1")

    def test_a_list_is_not_made_from_records_that_prove_nothing(self) -> None:
        self.start()
        self.engine().pause()
        whole, state = self.journal().read_bytes(), (self.folder() / "state.json").read_bytes()
        (self.root / "gvidanto.json").unlink()
        for name, change in {
            "journal damaged": lambda: self.journal().write_bytes(whole + b"######\n"),
            "journal missing": lambda: self.journal().unlink(),
            "state damaged": lambda: (self.folder() / "state.json").write_bytes(state[:40]),
        }.items():
            with self.subTest(damage=name):
                change()
                self.assertEqual(self.refusal(self.second).code, "RUN_UNLISTED")
                found = self.doctor(fix=True)
                self.assertEqual(found.status, doctor.FAIL)
                self.assertIn("cannot be proven", found.detail)
                self.assertFalse((self.root / "gvidanto.json").exists())
                self.journal().write_bytes(whole)
                (self.folder() / "state.json").write_bytes(state)
        with self.journal().open("ab") as handle:
            handle.write(b'{"at": "2030')  # a command that got no further closed nothing
        self.assertEqual(self.doctor(fix=True).detail.count("the list of runs"), 0)
        self.assertEqual(json.loads((self.root / "gvidanto.json").read_bytes())["active"], "demo-1")

    def test_an_older_list_on_a_service_branch(self) -> None:
        self.begin(store="branch")
        self.on_the_branch("gvidanto.json", lambda data: json.dumps(
            {"schema": 1, "target": None, "active": None, "archived": []}).encode())
        for name, call in {
            "status": self.engine().status, "resume": self.engine().resume, "continue": self.engine().continue_run,
            "start": lambda: self.engine().start({"text": "Add something else", "simulate": True, "project": "second",
                                                  "store": "branch"}, local_remote_push=True),
        }.items():
            with self.subTest(command=name):
                text = str(self.refusal(call))
                self.assertIn("'demo-1'", text)
                self.assertIn(STATE_BRANCH, text)
        self.assertNotIn("projects/second", self.git(self.origin, "ls-tree", "-r", "--name-only", STATE_BRANCH))


class OlderStateTest(Damage):
    """C. An older copy of the state is not gone on from: what it lacks was accepted already."""

    def restored(self) -> tuple[int, int]:
        asked = self.start()
        older = (self.folder() / "state.json").read_bytes()
        self._runs = 0
        with mock.patch.object(self, "start", lambda **_: asked):
            self.to_review()
        now = self.state()["revision"]
        (self.folder() / "state.json").write_bytes(older)
        return json.loads(older)["revision"], now

    def test_every_command_refuses_and_changes_nothing(self) -> None:
        old, now = self.restored()
        before = self.projects()
        for name, call in {
            "status": self.engine().status, "step": self.engine().step, "resume": self.engine().resume,
            "pause": self.engine().pause, "continue": self.engine().continue_run,
            "submit": lambda: self.engine().submit("SURVEY", old, "{}"),
        }.items():
            with self.subTest(command=name):
                error = self.refusal(call)
                self.assertIn(f"is at revision {old}, but the journal of the run records revision {now}", str(error))
        self.assertEqual(self.projects(), before)
        found = self.doctor()
        self.assertEqual(found.status, doctor.FAIL)
        self.assertIn(f"the last revision its journal records is {now}", found.detail)
        said = report.build(self.engine().run_records(1), now=NOW, version="0.5.0")["runs"][0]["observations"]
        self.assertIn(("state_behind", now), [(item["code"], item["count"]) for item in said])

    def test_the_owner_can_still_close_such_a_run(self) -> None:
        self.restored()
        state = (self.folder() / "state.json").read_bytes()
        self.assertEqual(self.engine().archive({"quote": "close it"}), "demo-1")
        self.assertEqual((self.folder() / "state.json").read_bytes(), state)
        self.assertEqual(json.loads(self.journal().read_bytes().splitlines()[-1])["state"], "unusable")
        self.assertEqual(self.start(project="next").state["project_id"], "next")

    def test_a_journal_that_names_no_revision_is_not_judged(self) -> None:
        self.restored()
        lines = [json.loads(line) for line in self.journal().read_bytes().splitlines()]
        self.journal().write_bytes(b"".join(json.dumps(
            {key: value for key, value in line.items() if key not in ("v", "seq", "revision")}).encode() + b"\n"
            for line in lines))
        self.assertEqual(self.engine().step().action["action"], "SURVEY")

    def test_on_a_service_branch(self) -> None:
        self.begin(store="branch")
        older = self.git(self.origin, "show", f"{STATE_BRANCH}:projects/demo-1/state.json")
        self.engine().pause()
        self.on_the_branch("projects/demo-1/state.json", lambda data: older.encode("utf-8"))
        for call in (self.engine().status, self.engine().resume, self.engine().archive):
            self.assertIn("an older copy of the state was put back", str(self.refusal(call)))


class StaleReviewFileTest(Damage):
    """D. A review file never says something else than the state."""

    def test_a_file_of_a_verdict_that_no_longer_stands_is_replaced_and_kept(self) -> None:
        result = self.to_review()
        inputs = result.action["inputs"]
        head = self.state()["execution"]["phases"]["P1"]["head_sha"]
        path = self.folder() / "reviews" / "P1" / head / "1.json"
        write(path, json.dumps({**review_report(inputs, "PASS"), "verdict": "PASS"}))
        stale = path.read_bytes()
        after = self.submit(result, review_report(inputs, "CHANGES_REQUESTED", [FINDING]))
        self.assertEqual(after.action["action"], "IMPLEMENT")  # the state decides, whatever the file says
        self.assertEqual(json.loads(path.read_bytes())["verdict"], "CHANGES_REQUESTED")
        kept = [item for item in path.parent.iterdir() if item != path]
        self.assertEqual([item.read_bytes() for item in kept], [stale])
        noted = self.events("review_file_replaced")
        self.assertEqual([(item["phase"], item["round"]) for item in noted], [("P1", 1)])
        found = report.build(self.engine().run_records(1), now=NOW, version="0.5.0")["runs"][0]
        self.assertEqual(found["review"]["stored_reports"], 1)
        self.step()
        self.assertEqual(len(self.events("review_file_replaced")), 1)


class CutOffViewTest(Damage):
    """E. A view that a save did not get to is not called an edit of the owner."""

    def copies(self) -> list[str]:
        return sorted(item.name for item in self.folder().iterdir() if ".manual-" in item.name)

    def save(self, language: str) -> None:
        state = self.state()
        state["language"] = language
        self.store().save(state, expected_revision=state["revision"], events=[{"event": "observed"}])

    def test_saves_that_ended_after_the_state(self) -> None:
        self.start()
        self.engine().pause()
        for language in ("fr", "de"):  # twice in a row: the views are then two saves behind
            self.killed("after-state", language)
        self.engine().resume()
        self.assertEqual((self.events("manual_edit_preserved"), self.events("view_preserved"), self.copies()), ([], [], []))
        self.assertEqual(len(self.events("journal_gap")), 1)

    def test_an_edit_is_still_an_edit(self) -> None:
        self.start()
        self.save("fr")
        (self.folder() / "PLAN.md").write_text("mine\n", encoding="utf-8")
        self.killed("after-state", "de")
        self.save("es")
        copies = self.copies()
        self.assertEqual(len(copies), 1)
        self.assertEqual((self.folder() / copies[0]).read_text(encoding="utf-8"), "mine\n")

    def test_what_cannot_be_told_apart_is_said_to_be_unknown(self) -> None:
        self.start()
        self.killed("after-state", "fr")
        path = self.folder() / "state.json"
        stored = json.loads(path.read_bytes())
        stored["views_before"] = {}  # a run whose last save did not record what it found
        path.write_text(json.dumps(stored), encoding="utf-8")
        (self.folder() / "PLAN.md").write_text("mine, or an old view\n", encoding="utf-8")
        self.save("de")
        self.assertEqual(self.events("manual_edit_preserved"), [])
        self.assertIn("PLAN.md", [item["file"] for item in self.events("view_preserved")])


class UnreadableRecordsTest(Damage):
    """F. A list or a state that cannot be read: the file, that nothing changed, and what to do."""

    COMMANDS = (("status",), ("step",), ("pause",), ("resume",), ("continue",))
    BROKEN = {"empty": b"", "cut off": b'{"schema": 9, "proj', "not JSON": b"\xff\xfe", "another shape": b"[]",
              "wrong fields": b'{"schema": 9}'}

    def test_every_command_says_what_to_do(self) -> None:
        self.start()
        for name in ("gvidanto.json", "projects/demo-1/state.json"):
            path = self.root / name
            whole = path.read_bytes()
            for kind, data in self.BROKEN.items():
                path.write_bytes(data)
                for command in self.COMMANDS:
                    with self.subTest(file=name, kind=kind, command=command[0]):
                        code, found = self.command(*command)
                        text = found["error"]["message"]
                        self.assertEqual(code, 1)
                        for part in (f".gvidanto/{name}", "nothing was changed", "doctor"):
                            self.assertIn(part, text)
                        self.assertEqual(path.read_bytes(), data)
                self.assertEqual(self.doctor().status, doctor.FAIL)
            path.write_bytes(whole)
        self.assertEqual(self.command("status")[0], 0)

    def test_a_state_of_a_later_version_is_not_called_damaged(self) -> None:
        self.start()
        path = self.folder() / "state.json"
        path.write_text(json.dumps({**json.loads(path.read_bytes()), "schema": 99, "new": 1}), encoding="utf-8")
        text = str(self.refusal(self.engine().status))
        self.assertIn("later version", text)
        self.assertNotIn("archive", text)
        self.refusal(self.engine().archive)  # nor closed as if it were damaged
        self.assertEqual(json.loads((self.root / "gvidanto.json").read_bytes())["active"], "demo-1")

    def test_a_damaged_list_is_made_again_and_kept(self) -> None:
        self.start()
        path = self.root / "gvidanto.json"
        path.write_bytes(b'{"schema": 1, "tar')
        self.assertIn("made the list of runs again", self.repaired())
        self.assertEqual(self.engine().status().state["project_id"], "demo-1")
        aside = list((self.root / "quarantine").glob("run_index-*/gvidanto.json"))
        self.assertEqual([item.read_bytes() for item in aside], [b'{"schema": 1, "tar'])

    def repaired(self) -> str:
        found = doctor.Doctor(env={**os.environ}, plugin_root=ROOT).run(
            str(self.project), offline=True, fix=True)
        return "; ".join(item.text for item in found.repairs or [])

    def test_a_run_with_a_damaged_state_can_be_closed(self) -> None:
        self.start()
        path = self.folder() / "state.json"
        path.write_bytes(b"{")
        self.assertEqual(self.engine().archive({"quote": "close it"}), "demo-1")
        self.assertEqual(path.read_bytes(), b"{")
        self.assertIsNone(self.doctor(fix=True).data.get("findings"))
        self.assertEqual(self.start(project="next").state["project_id"], "next")


if __name__ == "__main__":
    unittest.main()
