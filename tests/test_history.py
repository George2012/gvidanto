"""Tests for the history of the runs (``.gvidanto/HISTORY.md``, ``.gvidanto/history/``, ``gvidanto history``).

The folders are exports: made from the records inside the change of the
store they belong to, never read back, and never the only place of a fact.
The tests take one apart, edit it, cut it off in the middle, race two
writers for it, age it by a second around its last day, and look at what may
reach a service branch.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import re
import multiprocessing
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _support  # noqa: F401
from _engine_support import before_schema_9
from _support import FakeClock, real_git
from gvidanto import cli, history, state as state_module
from gvidanto.branchstore import BranchStore
from gvidanto.clock import shifted
from gvidanto.errors import NoActiveRun, StoreConflict, ValidationError
from gvidanto.state import new_state, set_wait
from gvidanto.store import LocalStore

T0 = "2030-01-31T23:59:50Z"
DAY = 86400
TOKEN = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


def run(project_id: str = "reports", now: str = T0, **changes) -> dict:
    values = {
        "request_text": "Add the export", "mode": "GOAL", "target": "main", "backend": "sim", "language": "en",
        "detection": {"mode": "GOAL", "stages": [], "evidence": [], "ambiguous_order": False}, **changes,
    }
    return new_state(project_id=project_id, now=now, **values)


def finish(store: LocalStore, project_id: str = "reports", now: str | None = None) -> dict:
    """Bring a stored run to its end, as the engine does with its last save."""
    state = store.load(project_id)
    state["plan"] = {"goal": "x", "phases": [], "coverage": []}
    state["prep"] = "DONE"
    set_wait(state, "DONE", now=now or state["updated_at"], observation="every phase is done", next_step="nothing")
    return store.save(state, expected_revision=state["revision"])


def files(base: Path) -> dict[str, bytes]:
    return {item.relative_to(base).as_posix(): item.read_bytes() for item in sorted(base.rglob("*")) if item.is_file()}


class HistoryCase(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="gvidanto history é ")
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.project = self.tmp / "project"
        self.project.mkdir()
        self.root = self.project / ".gvidanto"
        self.clock = FakeClock(T0, step=0.0)
        self.store = LocalStore(self.root, self.clock)

    def folder(self, project_id: str = "reports", day: str = "2030-01-31") -> Path:
        return self.root / "history" / f"{day}_{project_id}"

    def value(self, project_id: str = "reports", day: str = "2030-01-31") -> dict:
        found = history.read_report((self.folder(project_id, day) / "report.json").read_bytes())
        self.assertIsNotNone(found, "report.json is not as the module wrote it")
        return found


class ExportTest(HistoryCase):
    def test_a_run_gets_its_folder_at_its_start_and_keeps_its_name(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        self.assertEqual([item.name for item in (self.root / "history").iterdir()], ["2030-01-31_reports"])
        self.clock.advance(40 * DAY)  # the day it was started, whatever the day is now
        finish(self.store)
        self.assertEqual([item.name for item in (self.root / "history").iterdir()], ["2030-01-31_reports"])
        value = self.value()
        self.assertEqual((value["date"], value["run"], value["completed_at"]),
                         ("2030-01-31", "reports", shifted(T0, 40 * DAY)))
        for name in ("SUMMARY.md", "REPORT.md", "report.json", "events.jsonl", "diagnostics/run.json"):
            self.assertTrue((self.folder() / name).is_file(), name)
        index = (self.root / "HISTORY.md").read_text(encoding="utf-8")
        self.assertIn("| 2030-01-31 | [reports](history/2030-01-31_reports/SUMMARY.md) |", index)

    def test_the_journal_there_is_a_copy_that_names_its_source(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        state = finish(self.store)
        journal = (self.root / "projects" / "reports" / "events.jsonl").read_bytes()
        self.assertEqual((self.folder() / "events.jsonl").read_bytes(), journal)
        value = self.value()
        self.assertEqual(value["journal"], {"revision": state["revision"], "bytes": len(journal),
                                            "sha256": history.sha256_bytes(journal), "masked_lines": 0})
        # It is never read back: what somebody writes into the copy changes no record.
        (self.folder() / "events.jsonl").write_text("{}\n", encoding="utf-8")
        self.assertEqual(len(self.store.events("reports")), journal.count(b"\n"))

    def test_the_same_records_and_time_give_the_same_bytes(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        data = (self.root / "projects" / "reports" / "state.json").read_bytes()
        journal = (self.root / "projects" / "reports" / "events.jsonl").read_bytes()
        first = history.files_of(data, journal, status="active", now=T0)
        self.assertEqual(first, history.files_of(data, journal, status="active", now=T0))

    def test_the_summary_speaks_the_language_of_the_run_and_falls_back_to_english(self) -> None:
        for number, (language, word) in enumerate((("ru", "Итог"), ("de-AT", "Ergebnis"), ("pt-BR", "Resultado"),
                                                   ("eo", "Outcome"), (None, "Outcome"))):
            with self.subTest(language=language):
                state = run(f"run-{number}", language=language)
                data = json.dumps(state).encode()
                _, made, _ = history.files_of(data, b"", status="active", now=T0)
                self.assertIn(f"- {word}: in_progress", made["SUMMARY.md"].decode("utf-8"))
        keys = {frozenset(words) for words in history._WORDS.values()}
        self.assertEqual(len(keys), 1)  # no language lacks a word

    def test_costs_are_not_known_and_nothing_is_estimated(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        self.assertIsNone(self.value()["story"]["costs"])
        self.assertIn("- Costs: not known", (self.folder() / "SUMMARY.md").read_text(encoding="utf-8"))

    def test_a_named_time_zone_is_used_and_the_day_can_differ(self) -> None:
        from gvidanto import zones

        if zones.resolve("Asia/Tokyo") is zones.UTC:
            self.skipTest("this computer has no time zone data")
        self.store.create(run(timezone="Asia/Tokyo"), events=[{"event": "run_started"}])
        self.assertIn("2030-02-01 08:59 UTC+09:00", (self.folder() / "SUMMARY.md").read_text(encoding="utf-8"))
        self.assertTrue(self.folder().is_dir())  # the folder keeps the UTC day

    def test_the_reviews_the_experts_and_the_checks_have_files_and_no_secret(self) -> None:
        state = run()
        record = state_module.new_phase_exec()
        finding = {"id": "R1", "severity": "major", "category": "defect", "blocking": True, "path": "a.py", "line": 1,
                   "impact": f"it logs {TOKEN} \u202e<img src=x>", "reproduce": "run it", "expected": "it does not"}
        record["reviews"] = [{
            "phase_id": "P1", "pr": 3, "base_sha": "1" * 40, "head_sha": "2" * 40, "round": 1, "pass": 1,
            "verdict": "CHANGES_REQUESTED", "criteria": [], "findings": [finding], "unverified": [], "summary": "s",
        }]
        decided = {"n": 1, "round": 1, "sha": "2" * 40, "agent": "a", "finding": "R1", "outcome": "upheld",
                   "explanation": TOKEN, "evidence": "e", "fingerprint": "f"}
        record["disputes"]["results"] = [decided, {**decided, "agent": "b", "outcome": "rejected"}]
        record["reviews"].insert(0, {**record["reviews"][0], "verdict": "BLOCKED", "findings": [], "replaced": True})
        record["experiments"] = [
            {"n": 1, "dispute": 1, "finding": "R1", "purpose": "try it", "status": "ran", "exit_code": 1,
             "argv": ["python", "/home/somebody/x"], "cwd": ".", "excerpt": "at /home/somebody/x", "sha": "2" * 40},
            {"n": 2, "dispute": 1, "finding": "R1", "purpose": "again", "status": "refused", "reason": "no isolation"},
        ]
        record["loop"]["analyses"] = [{"analysis": 1, "agent": "c", "head_sha": "2" * 40, "root_cause": "x"}]
        record["verifications"] = [{"sha": "2" * 40, "status": "FAIL", "at": T0, "reason": None, "checks": [
            {"id": "C1", "title": "tests", "argv": ["python", "/home/somebody/x"], "cwd": ".", "exit_code": 1,
             "timed_out": False, "counts": None}]}]
        state["execution"]["phases"] = {"P1": record}
        checked = {"version": 1, "at": T0, "coverage": [], "verdict": "GAPS", "results": [],
                   "gaps": [{"id": "G1", "requirement": "export", "problem": TOKEN}]}
        state["planning"]["reviews"] = [{**checked, "by": "reviewer"}, {**checked, "by": "expert"}]
        state["planning"]["versions"] = [{"version": 1, "at": T0, "reason": "first", "actor": "planner"}]
        for detail, shown in (("standard", False), ("full", True)):
            with self.subTest(detail=detail):
                state["history"]["detail"] = detail
                with mock.patch.object(history, "validate_state", side_effect=lambda value: value), \
                        mock.patch("gvidanto.report.validate_state", side_effect=lambda value: value):
                    _, made, value = history.files_of(json.dumps(state).encode(), b"", status="active", now=T0)
                self.assertLessEqual({"reviews/P1-r1.json", "experts/P1-dispute-1-R1.json",
                                      "experts/P1-dispute-1-R1-2.json", "experts/P1-analysis-1.json",
                                      "experts/P1-experiment-1.json", "experts/P1-experiment-2.json",
                                      "reviews/P1-r1-replaced-1.json", "diagnostics/P1-checks.json",
                                      "reviews/plan-v1-check-1.json", "experts/plan-v1-check-2.json",
                                      "diagnostics/plan-versions.json"}, set(made))
                self.assertEqual(json.loads(made["reviews/P1-r1.json"])["verdict"], "CHANGES_REQUESTED")
                self.assertEqual(json.loads(made["reviews/P1-r1-replaced-1.json"])["replaced"], True)
                self.assertEqual((value["story"]["experiments"], value["story"]["replaced_reviews"],
                                  value["story"]["second_opinions"]), ({"ran": 1, "refused": 1}, 1, 1))
                self.assertIn("experiments: 1 run, 1 not run", made["REPORT.md"].decode("utf-8"))
                everything = b"".join(made.values())
                self.assertNotIn(TOKEN.encode(), everything)
                self.assertEqual(b"/home/somebody" in everything, shown)  # a command may name a place on the computer
                self.assertEqual(value["story"]["disputes_decided"], {"rejected": 1, "upheld": 1})
                self.assertNotIn(b"<img", made["REPORT.md"])
                self.assertNotIn("\u202e".encode(), made["REPORT.md"])

    def test_a_link_of_others_is_none_in_the_files_and_the_one_to_the_pull_request_stays(self) -> None:
        link = "see [the docs](http://evil.example) ![p](http://evil.example/p.png)"
        state = run(backend="rest", host="github.com", slug="example/reports")
        record = state_module.new_phase_exec()
        record.update(pr=3, stage="REVIEW", branch="gvidanto/reports/p1")
        state["plan"] = {"goal": link, "coverage": [], "phases": [{
            "id": "P1", "title": link, "result": link, "boundaries": link, "checks": [],
            "criteria": [{"id": "P1-AC1", "text": link, "origin": "added", "mandatory": True}]}]}
        state["execution"].update(phases={"P1": record}, current="P1")
        with mock.patch.object(history, "validate_state", side_effect=lambda value: value), \
                mock.patch("gvidanto.report.validate_state", side_effect=lambda value: value):
            _, made, _ = history.files_of(json.dumps(state).encode(), b"", status="archived", now=T0)
        own = "[#3](https://github.com/example/reports/pull/3)"
        for name in ("SUMMARY.md", "REPORT.md"):
            with self.subTest(name):
                text = made[name].decode("utf-8")
                self.assertIn(own, text)
                rest = text.replace(own, "")
                self.assertIsNone(re.search(r"(?<!\\)(?:\\\\)*\](?=[(:])", rest), name)
                self.assertNotIn("![", rest)
        self.assertIn("see [the docs\\](http://evil.example)", made["SUMMARY.md"].decode("utf-8"))

    def test_the_standard_detail_names_no_place_of_the_computer(self) -> None:
        places = (("/home/some body/project", "<project>"), ("/home/some body", "<home>"))
        said = {
            "bwrap: Can't bind mount /oldroot/home/x/.gvidanto on /newroot/work: Permission denied":
                "bwrap: Can't bind mount <path> on <path>: Permission denied",
            "no file '/srv/with space/a.txt'": "no file <path>",
            r"cannot open C:\Users\Some\a.txt, D:/x/y": "cannot open <path> <path>",
            r"share \\server\part\a": "share <path>", "see file:///srv/a/b now": "see <path> now",
            "in /home/some body/project/.gvidanto/run": "in <project>/.gvidanto/run",
            "in /home/some body/other": "in <home>/other", "in /home/some bodyguard/x": "in <path> bodyguard/x",
            # No place on a computer.
            "continue with /gvidanto:resume": "continue with /gvidanto:resume",
            "https://github.com/example/reports/pull/3 and/or a/b": "https://github.com/example/reports/pull/3 and/or a/b",
            ".gvidanto/projects/x and src/app.py": ".gvidanto/projects/x and src/app.py",
        }
        for text, expected in said.items():
            with self.subTest(text=text):
                self.assertEqual(history._placeless({"reason": text}, places), {"reason": expected})
        # What a person or an agent wrote keeps what is no place of this computer.
        finding = {"impact": "GET /api/users/all fails in /home/some body/project/a.py"}
        self.assertEqual(history._placeless(finding, places), {"impact": "GET /api/users/all fails in <project>/a.py"})
        state = run()
        record = state_module.new_phase_exec()
        record["verifications"] = [{"sha": "2" * 40, "status": "FAIL", "at": T0, "reason": "no /srv/a/b", "checks": []}]
        record["loop"]["failures"] = [{"source": "verify", "errors": [{"label": "cannot read /srv/a/b"}]}]
        record["experiments"] = [{"n": 1, "status": "refused", "reason": "no /srv/a/b"}]
        state["execution"]["phases"] = {"P1": record}
        journal = json.dumps({"event": "blocked", "observation": "not at /srv/a/b"}).encode() + b"\n"
        for detail, shown in (("standard", False), ("full", True)):
            state["history"]["detail"] = detail
            with mock.patch.object(history, "validate_state", side_effect=lambda value: value), \
                    mock.patch("gvidanto.report.validate_state", side_effect=lambda value: value):
                _, made, _ = history.files_of(json.dumps(state).encode(), journal, status="active", now=T0, places=places)
            for name in ("diagnostics/P1-checks.json", "experts/P1-experiment-1.json", "events.jsonl"):
                with self.subTest(detail=detail, name=name):
                    self.assertEqual(b"/srv/a/b" in made[name], shown)

    def test_a_run_never_names_its_own_project_directory(self) -> None:
        self.store.create(run(request_text=f"Work in {self.project}"), events=[
            {"event": "run_started", "reason": f"found {self.project}/a"}])
        for name, data in files(self.root / "history").items():
            self.assertNotIn(str(self.project).encode(), data, name)

    def test_the_copy_of_the_journal_passes_the_redaction_of_this_version(self) -> None:
        """An entry an earlier version let through is masked in the copy; the line says so, the record is not changed."""
        good = json.dumps({"event": "run_started", "seq": 1})
        hidden = json.dumps({"event": "x", "seq": 2, "note": "\x1b[33m" + TOKEN[:9] + "\x1b[0m" + TOKEN[9:]})
        journal = f"{good}\n{hidden}\nbroken {TOKEN}\n".encode()
        _, made, value = history.files_of(json.dumps(run()).encode(), journal, status="active", now=T0)
        copied = made["events.jsonl"].decode("utf-8").split("\n")
        self.assertEqual((copied[0], copied[2], len(copied)), (good, "broken [redacted]", 4))
        self.assertNotIn(TOKEN[9:], made["events.jsonl"].decode("utf-8"))
        self.assertEqual(value["journal"]["masked_lines"], 2)
        self.assertEqual(value["journal"]["sha256"], history.sha256_bytes(journal))
        self.assertEqual(value["files"]["events.jsonl"], history.sha256_bytes(made["events.jsonl"]))

    def test_a_history_that_cannot_be_written_stops_no_run(self) -> None:
        with mock.patch.object(history.LocalArea, "write", side_effect=OSError("disk full")):
            self.store.create(run(), events=[{"event": "run_started"}])
            state = finish(self.store)
        self.assertEqual(self.store.load("reports")["revision"], state["revision"])
        self.store.archive("reports")  # the next change of the kind makes it again
        self.assertEqual(self.value()["journal"]["revision"], state["revision"])

    @unittest.skipIf(os.name == "nt", "a link needs a privilege on Windows")
    def test_nothing_is_written_or_removed_through_a_link(self) -> None:
        outside = self.tmp / "outside"
        outside.mkdir()
        self.root.mkdir()
        (self.root / "history").symlink_to(outside, target_is_directory=True)
        self.store.create(run(), events=[{"event": "run_started"}])
        finish(self.store)
        self.assertEqual(list(outside.iterdir()), [])


    @unittest.skipIf(os.name == "nt", "a link needs a privilege on Windows")
    def test_one_linked_folder_is_passed_over_alone_and_named(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.root / "history" / "notes").symlink_to(outside, target_is_directory=True)
        (self.folder() / "reviews").symlink_to(outside, target_is_directory=True)  # a link inside a run's own folder
        self.store.archive("reports")
        self.store.create(run("second"), events=[{"event": "run_started"}])
        self.store.archive("second")
        self.assertEqual(self.value()["status"], "archived")
        self.assertEqual(self.value("second")["status"], "archived")
        self.assertIn("because a link stands there or in it, or a file could not be written: `notes`",
                      (self.root / "HISTORY.md").read_text(encoding="utf-8"))
        # A folder that is itself a link where a run would write: that run is named, the others go on.
        (self.root / "history" / "2030-01-31_third").symlink_to(outside, target_is_directory=True)
        self.store.create(run("third"), events=[{"event": "run_started"}])
        self.store.archive("third")
        self.store.create(run("fourth"), events=[{"event": "run_started"}])
        self.assertIn("`2030-01-31_third`", (self.root / "HISTORY.md").read_text(encoding="utf-8"))
        self.assertEqual(self.value("fourth")["run"], "fourth")
        self.assertEqual(list(outside.iterdir()), [])


class CutOffTest(HistoryCase):
    """An export that died in the middle is the module's own, and is finished like one."""

    def cut(self, at: str | int, leave: bool = False):
        """Writing dies at the file named ``at``, or after ``at`` files; ``leave`` keeps its unfinished file."""
        real, seen = history.LocalArea.write, []

        def write(area, name, data):
            seen.append(name)
            if name.endswith(str(at)) if isinstance(at, str) else len(seen) > at:
                if leave:
                    Path(area.root, f"{name}.99999.tmp").write_bytes(data[:10])
                raise KeyboardInterrupt
            real(area, name, data)

        return mock.patch.object(history.LocalArea, "write", write)

    def pause(self) -> None:
        state = self.store.load("reports")
        set_wait(state, "PAUSED", now=self.clock.now, observation="x", next_step="y")
        self.store.save(state, expected_revision=state["revision"])

    def test_no_copy_of_an_edit_is_made_of_a_half_written_export_and_nothing_of_it_outlives_its_days(self) -> None:
        for at in (*range(1, 7), "report.json"):
            for leave in (False, True):
                with self.subTest(at=at, leave=leave):
                    self.setUp()
                    self.store.create(run(), events=[{"event": "run_started"}])
                    self.clock.advance(60)
                    with self.cut(at, leave), self.assertRaises(KeyboardInterrupt):
                        self.pause()
                    self.clock.advance(60)
                    finish(self.store)
                    self.store.archive("reports")
                    names = files(self.root / "history")
                    self.assertFalse([name for name in names if ".manual-" in name or name.endswith(".tmp")
                                      or name.endswith(history.INTENT)], sorted(names))
                    self.assertEqual(self.value()["status"], "archived")
                    self.clock.advance(91 * DAY)
                    self.store.create(run("second", self.clock.now), events=[{"event": "run_started"}])
                    self.assertFalse(self.folder().exists())

    def test_two_cuts_in_a_row_are_still_known(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        for at in (3, 4):
            self.clock.advance(60)
            with self.cut(at), self.assertRaises(KeyboardInterrupt):
                state = self.store.load("reports")
                set_wait(state, "PAUSED" if at == 3 else "BLOCKED", now=self.clock.now, observation="x", next_step="y")
                self.store.save(state, expected_revision=state["revision"])
        finish(self.store)
        self.assertFalse([name for name in files(self.root) if ".manual-" in name])

    def test_an_edit_made_after_the_cut_is_kept(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        self.clock.advance(60)
        with self.cut("report.json"), self.assertRaises(KeyboardInterrupt):
            self.pause()
        (self.folder() / "SUMMARY.md").write_text("mine", encoding="utf-8")
        finish(self.store)
        kept = [data for name, data in files(self.root).items() if ".manual-" in name]
        self.assertEqual(kept, [b"mine"])

    def test_an_export_from_before_the_run_was_closed_is_completed(self) -> None:
        """The run was closed and the export was not: its folder still says active, and would never expire."""
        self.store.create(run(), events=[{"event": "run_started"}])
        finish(self.store)
        with mock.patch.object(LocalStore, "_keep_history", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.store.archive("reports")
        self.assertEqual(self.value()["status"], "active")
        self.store.create(run("second"), events=[{"event": "run_started"}])
        self.assertEqual(self.value()["status"], "archived")
        self.store.archive("second")
        # And when its days are over by then, it goes at once.
        self.setUp()
        self.store.create(run(), events=[{"event": "run_started"}])
        finish(self.store)
        with mock.patch.object(LocalStore, "_keep_history", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.store.archive("reports")
        self.clock.advance(200 * DAY)
        self.store.create(run("second", self.clock.now), events=[{"event": "run_started"}])
        self.assertFalse(self.folder().exists())

    def test_runs_that_get_no_folder_do_not_use_up_the_place_of_the_others(self) -> None:
        with mock.patch.object(LocalStore, "_keep_history"):
            self.store.create(run("old-open"), events=[{"event": "run_started"}])
            self.store.archive("old-open")
            for number in range(history.CATCH_UP + 2):
                self.store.create(run(f"r{number}"), events=[{"event": "run_started"}])
                finish(self.store, f"r{number}")
                self.store.archive(f"r{number}")
        self.clock.advance(100 * DAY)
        self.store.create(run("new", self.clock.now), events=[{"event": "run_started"}])
        self.assertEqual(self.value("old-open")["run"], "old-open")


class OtherPeoplesFilesTest(HistoryCase):
    def test_an_edited_file_is_kept_beside_the_new_one_and_a_strange_one_stays(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        (self.folder() / "SUMMARY.md").write_text("my own words\n", encoding="utf-8")
        (self.folder() / "notes.txt").write_text("mine\n", encoding="utf-8")
        (self.root / "HISTORY.md").write_text("my index\n", encoding="utf-8")
        self.clock.advance(60)
        finish(self.store)
        kept = {name: data for name, data in files(self.root).items() if ".manual-" in name}
        self.assertEqual(sorted(kept.values()), [b"my index\n", b"my own words\n"])
        self.assertEqual((self.folder() / "notes.txt").read_text(encoding="utf-8"), "mine\n")
        self.assertIn("Outcome", (self.folder() / "SUMMARY.md").read_text(encoding="utf-8"))
        self.clock.advance(60)
        self.store.archive("reports")  # an unedited file leaves no copy
        self.assertEqual(len([name for name in files(self.root) if ".manual-" in name]), 2)

    def test_an_edited_report_is_neither_trusted_nor_removed(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        finish(self.store)
        self.store.archive("reports")
        path = self.folder() / "report.json"
        value = json.loads(path.read_text(encoding="utf-8"))
        value["completed_at"] = "2000-01-01T00:00:00Z"
        path.write_text(json.dumps(value), encoding="utf-8")
        self.assertIsNone(history.read_report(path.read_bytes()))
        self.clock.advance(400 * DAY)
        self.store.create(run("second", self.clock.now), events=[{"event": "run_started"}])
        self.assertTrue(path.is_file())
        self.assertIn("not read: its report.json was changed or is missing",
                      (self.root / "HISTORY.md").read_text(encoding="utf-8"))

    def test_a_folder_of_somebody_else_is_never_touched(self) -> None:
        for name in ("2001-01-01_theirs", "notes", "2001-01-01_x y"):
            (self.root / "history" / name).mkdir(parents=True)
            (self.root / "history" / name / "SUMMARY.md").write_text("theirs", encoding="utf-8")
        self.store.create(run(), events=[{"event": "run_started"}])
        finish(self.store)
        self.store.archive("reports")
        self.assertEqual(sum(1 for data in files(self.root).values() if data == b"theirs"), 3)


class RetentionTest(HistoryCase):
    def aged(self, seconds: float, *, finished: bool = True, archived: bool = True) -> bool:
        """Whether the folder of a run is still there when a new run starts ``seconds`` after its end."""
        self.store.create(run(), events=[{"event": "run_started"}])
        if finished:
            finish(self.store)
        if archived:
            self.store.archive("reports")
            self.clock.now = shifted(T0, seconds)
            self.store.create(run("second", self.clock.now), events=[{"event": "run_started"}])
        else:
            self.clock.now = shifted(T0, seconds)
            state = self.store.load("reports")
            set_wait(state, "PAUSED", now=self.clock.now, observation="x", next_step="y")
            self.store.save(state, expected_revision=state["revision"])
        return (self.folder() / "report.json").is_file()

    def test_the_last_day_to_the_second(self) -> None:
        for extra, kept in ((-1, True), (0, True), (1, False)):
            with self.subTest(seconds=extra):
                self.setUp()
                self.assertEqual(self.aged(90 * DAY + extra), kept)
                self.assertEqual("reports" in (self.root / "HISTORY.md").read_text(encoding="utf-8"), kept)
                # The records themselves are the owner's: they stay, and the run can still be reported.
                self.assertEqual(self.store.load("reports")["prep"], "DONE")
                self.assertFalse(self.folder().is_dir() and not kept)

    def test_a_clock_that_went_back_removes_nothing(self) -> None:
        self.assertTrue(self.aged(-400 * DAY))

    def test_an_unfinished_run_is_kept_for_ever_and_so_is_the_active_one(self) -> None:
        self.assertTrue(self.aged(5000 * DAY, finished=False))
        self.setUp()
        self.assertTrue(self.aged(5000 * DAY, archived=False))

    def test_the_days_are_those_of_the_run_that_writes(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        finish(self.store)
        self.store.archive("reports")
        self.clock.advance(8 * DAY)
        self.store.create(run("second", self.clock.now, history={"retention_days": 7}), events=[{"event": "run_started"}])
        self.assertFalse(self.folder().exists())

    def test_what_somebody_put_or_changed_in_an_old_folder_stays(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        finish(self.store)
        self.store.archive("reports")
        (self.folder() / "notes.txt").write_text("mine", encoding="utf-8")
        (self.folder() / "SUMMARY.md").write_text("edited", encoding="utf-8")
        self.clock.advance(91 * DAY)
        self.store.create(run("second", self.clock.now), events=[{"event": "run_started"}])
        self.assertEqual(sorted(files(self.folder())), ["SUMMARY.md", "notes.txt"])

    def test_a_removal_that_was_cut_off_goes_on_and_an_old_run_is_not_made_again(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        finish(self.store)
        self.store.archive("reports")
        self.clock.advance(91 * DAY)
        real, calls = history.LocalArea.remove, []

        def cut(area, name):
            calls.append(name)
            if len(calls) == 3:
                raise OSError("stopped")
            real(area, name)

        with mock.patch.object(history.LocalArea, "remove", cut):
            self.store.create(run("second", self.clock.now), events=[{"event": "run_started"}])
        self.assertTrue((self.folder() / "report.json").is_file())  # the list of what is left goes last
        self.store.archive("second")
        self.assertFalse(self.folder().exists())
        self.store.create(run("third", self.clock.now), events=[{"event": "run_started"}])
        self.assertFalse(self.folder().exists())


class MigrationTest(HistoryCase):
    """A run of version 0.4.0 has no folder. It gets one from its records, whatever interrupts it."""

    def earlier(self) -> None:
        with mock.patch.object(LocalStore, "_keep_history"):
            self.store.create(run(), events=[{"event": "run_started"}])
            finish(self.store)
            self.store.archive("reports")
        path = self.root / "projects" / "reports" / "state.json"
        state = json.loads(path.read_text(encoding="utf-8"))
        state = {**before_schema_9(state), "schema": 8}
        path.write_text(json.dumps(state), encoding="utf-8")
        self.assertFalse((self.root / "history").exists())

    def test_the_next_run_brings_the_earlier_ones_along(self) -> None:
        self.earlier()
        records = files(self.root / "projects")
        self.clock.advance(60)
        self.store.create(run("second", self.clock.now), events=[{"event": "run_started"}])
        self.assertEqual(self.value()["run"], "reports")
        after = files(self.root / "projects")
        self.assertEqual({name: after[name] for name in records}, records)  # the records are only read

    def test_it_can_be_cut_off_at_every_file(self) -> None:
        self.earlier()
        records = files(self.root / "projects" / "reports")
        real = history.LocalArea.write
        for limit in range(0, 14, 2):
            left = [limit]

            def cut(area, name, data):
                if left[0] == 0:
                    raise OSError("stopped")
                left[0] -= 1
                real(area, name, data)

            with mock.patch.object(history.LocalArea, "write", cut):
                name = f"cut-{limit}"
                self.store.create(run(name, self.clock.now), events=[{"event": "run_started"}])
                self.store.archive(name)
        self.store.create(run("last", self.clock.now), events=[{"event": "run_started"}])
        self.assertEqual(self.value()["run"], "reports")
        self.assertEqual(files(self.root / "projects" / "reports"), records)

    def test_a_damaged_run_does_not_keep_the_others_from_theirs(self) -> None:
        self.earlier()
        with mock.patch.object(LocalStore, "_keep_history"):
            self.store.create(run("broken"), events=[{"event": "run_started"}])
            self.store.archive("broken")
        (self.root / "projects" / "broken" / "state.json").write_text("{", encoding="utf-8")
        self.store.create(run("second"), events=[{"event": "run_started"}])
        self.assertEqual(sorted(item.name for item in (self.root / "history").iterdir()),
                         ["2030-01-31_reports", "2030-01-31_second"])


def _write_many(root: str, name: str, count: int) -> None:
    """One of two processes that change the store at the same time."""
    store = LocalStore(Path(root))
    for number in range(count):
        while True:
            try:
                state = store.load("reports")
                set_wait(state, ("PAUSED", "BLOCKED")[number % 2], now="2030-02-01T00:00:00Z", observation=name,
                         next_step="x")
                store.save(state, expected_revision=state["revision"], events=[{"event": "phase_done", "by": name}])
                break
            except StoreConflict:
                continue


class ConcurrencyTest(HistoryCase):
    def test_two_writers_leave_one_whole_history(self) -> None:
        self.store.create(run(), events=[{"event": "run_started"}])
        context = multiprocessing.get_context("spawn")
        workers = [context.Process(target=_write_many, args=(str(self.root), name, 6)) for name in ("a", "b")]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(60)
        self.assertEqual([worker.exitcode for worker in workers], [0, 0])
        state = self.store.load("reports")
        self.assertEqual(state["revision"], 12)
        value = self.value()
        self.assertEqual(value["journal"]["revision"], 12)
        for name, digest in value["files"].items():
            self.assertEqual(history.sha256_bytes((self.folder() / name).read_bytes()), digest, name)
        self.assertTrue(history._index_is_ours((self.root / "HISTORY.md").read_bytes()))
        self.assertFalse([name for name in files(self.root) if ".manual-" in name or name.endswith(".tmp")])


class BranchTest(HistoryCase):
    """On a service branch: only with the consent for this run, in the same commit as the records."""

    def setUp(self) -> None:
        super().setUp()
        self.origin = self.tmp / "origin.git"
        real_git(self.tmp, "init", "-q", "--bare", str(self.origin))
        self.first = self.checkout("first")

    def checkout(self, name: str) -> BranchStore:
        project = self.tmp / name
        project.mkdir()
        real_git(project, "init", "-q")
        for key, value in (("user.name", "Example"), ("user.email", "example@example.invalid")):
            real_git(project, "config", key, value)
        real_git(project, "remote", "add", "origin", str(self.origin))
        return BranchStore(project / ".gvidanto", project, target="main", clock=self.clock)

    def on_branch(self) -> list[str]:
        listing = real_git(self.origin, "ls-tree", "-r", "--name-only", self.first.branch)
        return [name for name in listing.splitlines() if name == "HISTORY.md" or name.startswith("history/")]

    def commits(self) -> int:
        return int(real_git(self.origin, "rev-list", "--count", self.first.branch).strip())

    def test_with_the_consent_it_is_in_the_commit_of_the_records(self) -> None:
        self.first.create(run(history={"upload": "consent"}), events=[{"event": "run_started"}])
        self.assertEqual(self.commits(), 1)
        found = self.on_branch()
        self.assertIn("HISTORY.md", found)
        self.assertIn("history/2030-01-31_reports/report.json", found)
        self.assertTrue((self.first.root / "history" / "2030-01-31_reports" / "SUMMARY.md").is_file())
        # A second checkout goes on: its history replaces the first one's in place, without a copy of an edit.
        second = self.checkout("second")
        self.clock.advance(60)
        finish(second)
        self.assertFalse([name for name in self.on_branch() if ".manual-" in name])
        data = real_git(self.origin, "show", self.first.branch + ":history/2030-01-31_reports/report.json")
        value = history.read_report(data.encode("utf-8"))
        self.assertEqual((value["journal"]["revision"], value["report"]["outcome"]), (1, "unverified"))

    def test_without_the_consent_nothing_of_it_leaves_the_checkout(self) -> None:
        self.first.create(run(), events=[{"event": "run_started"}])
        finish(self.first)
        self.first.archive("reports")
        self.assertEqual(self.on_branch(), [])
        self.assertTrue((self.first.root / "history" / "2030-01-31_reports" / "report.json").is_file())
        # A later run with the consent takes only itself to the branch.
        self.first.create(run("second", history={"upload": "consent"}), events=[{"event": "run_started"}])
        self.assertFalse([name for name in self.on_branch() if "reports" in name])
        self.assertNotIn("reports", real_git(self.origin, "show", self.first.branch + ":HISTORY.md"))

    def test_the_days_are_applied_by_a_new_commit_and_no_history_of_git_is_rewritten(self) -> None:
        self.first.create(run(history={"upload": "consent"}), events=[{"event": "run_started"}])
        finish(self.first)
        self.first.archive("reports")
        before = real_git(self.origin, "rev-parse", self.first.branch).strip()
        self.clock.advance(91 * DAY)
        self.first.create(run("second", self.clock.now, history={"upload": "consent"}), events=[{"event": "run_started"}])
        self.assertFalse([name for name in self.on_branch() if "reports" in name])
        real_git(self.origin, "merge-base", "--is-ancestor", before, self.first.branch)
        self.assertIn("2030-01-31_reports", real_git(self.origin, "ls-tree", "-r", "--name-only", before))

    def test_a_writer_that_was_not_first_leaves_no_history_of_a_change_that_did_not_happen(self) -> None:
        self.first.create(run(history={"upload": "consent"}), events=[{"event": "run_started"}])
        second = self.checkout("second")
        stale = second.load("reports")
        finish(self.first)
        with self.assertRaises(StoreConflict):
            second.save(stale, expected_revision=0, events=[{"event": "phase_done"}])
        self.assertFalse((second.root / "history").exists())

    def test_a_history_that_fails_is_taken_out_of_the_change_and_the_records_are_saved(self) -> None:
        with mock.patch.object(history, "apply", side_effect=ValueError("no")):
            self.first.create(run(history={"upload": "consent"}), events=[{"event": "run_started"}])
        self.assertEqual(self.on_branch(), [])
        self.assertEqual(self.first.load("reports")["revision"], 0)


class CommandTest(HistoryCase):
    def setUp(self) -> None:
        super().setUp()
        real_git(self.project, "init", "-q")

    def cli(self, *args: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["history", "--repo", str(self.project), *args])
        return code, out.getvalue() + err.getvalue()

    def many(self, count: int) -> None:
        for number in range(count):
            self.clock.advance(DAY)
            self.store.create(run(f"run-{number:02d}", self.clock.now), events=[{"event": "run_started"}])
            self.store.archive(f"run-{number:02d}")

    def test_it_lists_the_newest_ten_and_writes_nothing(self) -> None:
        self.many(12)
        before = files(self.project)
        code, text = self.cli()
        self.assertEqual(code, cli.EXIT_OK)
        self.assertEqual([line.split(" | ")[1] for line in text.splitlines() if "| run-" in line],
                         [f"run-{number:02d}" for number in range(11, 1, -1)])
        found = json.loads(self.cli("--last", "3", "--json")[1])
        self.assertEqual([row["run"] for row in found["runs"]], ["run-11", "run-10", "run-09"])
        self.assertEqual(found["runs"][0]["folder"], ".gvidanto/history/2030-02-12_run-11")
        code, text = self.cli("--run", "run-03")
        self.assertEqual(code, cli.EXIT_OK)
        self.assertIn("## Run run-03 (archived)", text)
        self.assertIn("Costs: not known.", text)
        self.assertEqual(files(self.project), before)

    def test_a_run_without_a_folder_is_listed_from_its_records(self) -> None:
        self.many(1)
        import shutil

        shutil.rmtree(self.root / "history")
        self.assertIn("| none here |", self.cli()[1])
        self.assertFalse((self.root / "history").exists())

    def test_wrong_options_and_an_unknown_run_are_refused(self) -> None:
        self.many(1)
        for args in (("--last", "0"), ("--last", "101"), ("--last", "x"), ("--run", "../x"), ("--run", "A B"),
                     ("--last", "2", "--run", "run-00")):
            with self.subTest(args=args):
                self.assertEqual(self.cli(*args)[0], cli.EXIT_USAGE)
        code, text = self.cli("--run", "nobody", "--json")
        self.assertEqual((code, json.loads(text)["error"]["code"]), (cli.EXIT_BLOCKED, NoActiveRun("x").code))

    def test_a_project_without_a_run_stays_empty(self) -> None:
        code, text = self.cli()
        self.assertEqual((code, text), (cli.EXIT_OK, "There is no Gvidanto run in this project yet.\n"))
        self.assertFalse(self.root.exists())


class StateTest(unittest.TestCase):
    def test_the_decision_is_part_of_the_state_and_a_run_of_schema_8_uploads_nothing(self) -> None:
        state = run(history={"upload": "consent", "retention_days": 30, "detail": "full"})
        self.assertEqual(state["history"], {"upload": "consent", "records_public": False, "retention_days": 30,
                                            "detail": "full"})
        for key, bad in (("upload", True), ("upload", None), ("records_public", None), ("retention_days", 0), ("retention_days", 3651),
                         ("retention_days", True), ("detail", "all")):
            with self.subTest(key=key, value=bad):
                broken = copy.deepcopy(state)
                broken["history"][key] = bad
                with self.assertRaises(ValidationError):
                    state_module.validate_state(broken)
        old = copy.deepcopy(state)
        old = {**before_schema_9(old), "schema": 8}
        self.assertEqual(state_module.upgrade(old)["history"], state_module.HISTORY_DEFAULTS)
        self.assertEqual((state_module.HISTORY_DEFAULTS["upload"], state_module.HISTORY_DEFAULTS["records_public"]),
                         ("no", False))


if __name__ == "__main__":
    unittest.main()
