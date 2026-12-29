"""The action engine and records that are not whole: a journal cut off after the state, the copy of a supplied plan.

The scenarios and their doubles are in ``_engine_support``.
"""

from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from _support import ROOT, real_git
from _engine_support import (  # noqa: F401  (setUpModule is called by unittest)
    FINDING,
    NOW,
    PLAN_FILE,
    Interrupted,
    Scenario,
    report as review_report,
    setUpModule,
    source_plan_payload,
    write,
)

from gvidanto import branchstore, history, report, store
from gvidanto.engine import Engine
from gvidanto.errors import GvidantoError, SourceMissing
from gvidanto.store import LocalStore


class CutOffJournalTest(Scenario):
    """The state is written first and the journal last: what a command killed between the two leaves is named."""

    push = True

    def built(self) -> dict[str, Any]:
        return report.build(self.engine().run_records(1), now=NOW, version="0.5.0")

    def cut_off_review(self) -> tuple[Any, dict[str, Any], int]:
        result = self.to_review()
        payload = review_report(result.action["inputs"], "CHANGES_REQUESTED", [FINDING])
        before = self.state()["revision"]
        with mock.patch.object(LocalStore, "_add", side_effect=Interrupted()), self.assertRaises(Interrupted):
            self.submit(result, payload)
        return result, payload, before

    def test_a_review_whose_journal_entries_were_never_written_is_named_and_not_taken_twice(self) -> None:
        result, payload, before = self.cut_off_review()
        stored = self.state()
        self.assertEqual((stored["revision"], len(stored["execution"]["phases"]["P1"]["reviews"])), (before + 1, 1))
        found = self.built()
        self.assertEqual(found["runs"][0]["journal"]["unrecorded"],
                         {"saves": 1, "between": [[before, before + 1]]})
        self.assertIsNone(found["runs"][0]["agents"]["accepted"])  # not known, and never the number that was seen
        self.assertFalse(found["runs"][0]["journal"]["from_start"])
        text = f"1 save(s) of the run left no entry in the journal: after revision {before} up to {before + 1}."
        self.assertIn(text, report.render(found))
        self.assertIn("1 gap(s), 1 save(s) without an entry", report.render(found))
        shared = report.share(found)["runs"][0]["journal"]
        self.assertEqual((shared["gaps"], shared["unrecorded_saves"], shared["unrecorded_between"]),
                         (1, 1, [[before, before + 1]]))
        shown = history.detail(self.engine().run_records(1)[0], now=NOW)
        self.assertIn(text, history.detail_text(shown))

        with self.assertRaises(GvidantoError):
            self.engine().submit("REVIEW", result.action["expected_revision"], json.dumps(payload))
        resumed = self.engine().resume()
        self.assertEqual(resumed.action["action"], "IMPLEMENT")
        self.assertEqual(len(self.state()["execution"]["phases"]["P1"]["reviews"]), 1)
        self.engine().pause()  # the next command that saves
        noted = self.events("journal_gap")
        self.assertEqual([(item["after"], item["up_to"], item["saves"]) for item in noted], [(before, before + 1, 1)])
        self.assertEqual(self.events("review_recorded"), [])  # nothing is made up afterwards
        self.engine().resume()
        self.assertEqual(len(self.events("journal_gap")), 1)
        again = self.built()
        self.assertEqual(again["runs"][0]["journal"]["unrecorded"], {"saves": 1, "between": [[before, before + 1]]})
        self.assertIn(text, report.render(again))
        folder = next((self.root / "history").glob("*_*"))
        self.assertEqual(json.loads((folder / "report.json").read_bytes())["report"]["journal"]["unrecorded"]["saves"], 1)
        self.assertIn(text, (folder / "REPORT.md").read_text(encoding="utf-8"))
        self.assertIn(f"Saves without an entry in the journal: 1 (r{before} - r{before + 1})",
                      (folder / "SUMMARY.md").read_text(encoding="utf-8"))

    def test_an_entry_added_on_its_own_does_not_hide_the_gap(self) -> None:
        _, _, before = self.cut_off_review()
        self.store().append_event(self.state()["project_id"], {"event": "observed"})
        self.assertEqual(self.built()["runs"][0]["journal"]["unrecorded"],
                         {"saves": 1, "between": [[before, before + 1]]})
        self.assertEqual(len(self.events("journal_gap")), 1)

    def test_a_run_without_an_interruption_has_no_gap(self) -> None:
        self.to_review()
        view = self.built()["runs"][0]
        self.assertEqual(view["journal"]["unrecorded"], {"saves": 0, "between": []})
        self.assertNotIn("left no entry", report.render(self.built()))

    def test_a_save_without_an_event_of_its_own_still_leaves_an_entry(self) -> None:
        self.start()
        state = self.state()
        self.store().save(state, expected_revision=state["revision"])
        self.assertEqual([item["revision"] for item in self.events("state_saved")], [state["revision"]])
        self.assertEqual(self.built()["runs"][0]["journal"]["unrecorded"]["saves"], 0)

    def test_a_disk_that_takes_half_of_the_entries_keeps_none_of_them(self) -> None:
        self.start()
        state, path = self.state(), self.store().project_dir(self.state()["project_id"]) / "events.jsonl"
        before, real, calls = path.read_bytes(), os.write, []

        def half(handle: int, data: Any) -> int:
            if b'"event"' not in bytes(data) and not calls:
                return real(handle, data)
            calls.append(1)
            if len(calls) > 1:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(handle, bytes(data)[:20])

        with mock.patch.object(store.os, "write", side_effect=half), self.assertRaises(OSError):
            self.store().save(state, expected_revision=state["revision"], events=[{"event": "observed"}])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.built()["runs"][0]["journal"]["unrecorded"]["saves"], 1)

    def test_a_process_that_ends_between_the_two_files(self) -> None:
        """The same with a real process: its lock stays behind, and the next writer takes the run over."""
        self.start()
        project_id, revision = self.state()["project_id"], self.state()["revision"]
        code = (
            "import os, sys; sys.path.insert(0, sys.argv[1])\n"
            "from pathlib import Path\n"
            "from gvidanto.store import LocalStore\n"
            "LocalStore._add = lambda *_: os._exit(9)\n"
            "s = LocalStore(Path(sys.argv[2])); v = s.load(sys.argv[3])\n"
            "s.save(v, expected_revision=v['revision'], events=[{'event': 'observed'}])\n"
        )
        done = subprocess.run([sys.executable, "-c", code, str(ROOT), str(self.root), project_id], timeout=60)
        self.assertEqual(done.returncode, 9)
        self.assertEqual(self.built()["runs"][0]["journal"]["unrecorded"],
                         {"saves": 1, "between": [[revision, revision + 1]]})
        self.store().append_event(project_id, {"event": "observed"})
        self.assertEqual([item["saves"] for item in self.events("journal_gap")], [1])


    def test_a_journal_without_numbers_and_revisions_is_not_judged(self) -> None:
        self.start()
        path = self.store().project_dir(self.state()["project_id"]) / "events.jsonl"
        lines = [json.loads(line) for line in path.read_bytes().splitlines()]
        path.write_bytes(b"".join(json.dumps(
            {key: value for key, value in line.items() if key not in ("seq", "revision", "v")}).encode() + b"\n"
            for line in lines))
        state = self.state()
        state = self.store().save(state, expected_revision=state["revision"], events=[{"event": "observed"}])
        self.store().save(state, expected_revision=state["revision"], events=[{"event": "observed"}])
        self.assertEqual(self.events("journal_gap"), [])


class CutOffBranchTest(Scenario):
    """On a service branch the state and its entries are one commit; the copy in the checkout is made after it."""

    push = True

    def test_a_copy_that_was_cut_off_is_the_branch_again(self) -> None:
        self.start(store="branch")
        kept = self.engine().store
        project_id = self.state()["project_id"]
        state = kept.load(project_id)
        real, written = branchstore._write_bytes, []

        def dies(path: Path, data: bytes) -> None:
            if written:
                raise Interrupted()
            written.append(path)
            real(path, data)

        with mock.patch.object(branchstore, "_write_bytes", side_effect=dies), self.assertRaises(Interrupted):
            kept.save(state, expected_revision=state["revision"], events=[{"event": "observed"}])
        found = report.build(self.engine().run_records(1), now=NOW, version="0.5.0")["runs"][0]
        self.assertEqual((found["revision"], found["journal"]["unrecorded"]["saves"]), (state["revision"] + 1, 0))
        self.step()
        self.assertEqual(len(self.events("observed")), 1)
        self.assertEqual(self.events("journal_gap"), [])


class SuppliedPlanOnABranchTest(Scenario):
    """The copy of a supplied plan belongs to the records of the run: it goes where they go."""

    push = True
    grants = [
        {"kind": "push", "decision": "granted", "quote": "You may push the phase branches"},
        {"kind": "pull_request", "decision": "granted", "quote": "Open the pull requests"},
        {"kind": "background", "decision": "refused", "quote": "I resume it myself"},
    ]

    def begin(self) -> Any:
        return self.start("Carry out the plan in docs/plan.md", plan_file="docs/plan.md", store="branch",
                          grants=self.grants)

    def test_the_copy_is_on_the_branch_and_a_fresh_clone_needs_no_plan_file(self) -> None:
        result = self.begin()
        name = f"projects/{result.state['project_id']}/source-plan.md"
        self.assertEqual(self.git(self.origin, "show", f"gvidanto/_state/main:{name}"), PLAN_FILE)
        for change in ("gone", "changed"):
            with self.subTest(change=change):
                clone = self.base / f"clone {change}"
                real_git(self.base, "clone", "--quiet", str(self.origin), str(clone))
                for key in ("user.name", "user.email"):
                    real_git(clone, "config", key, real_git(self.project, "config", "--get", key).strip())
                if change == "gone":
                    (clone / "docs" / "plan.md").unlink()
                else:
                    write(clone / "docs" / "plan.md", PLAN_FILE + "\n## Phase 3: More\n")
                self.clock.advance(3 * 3600)
                engine = Engine(clone, runner=self.runner, clock=self.clock, ids=self.ids, plugin_root=ROOT,
                                wait_limit=0.0, sleep=lambda seconds: None, session=f"session-{change}")
                again = engine.resume()
                self.assertEqual(again.action["action"], "PLAN")
                self.assertEqual((clone / ".gvidanto" / name).read_text(encoding="utf-8"), PLAN_FILE)

    def test_a_plan_file_that_changed_in_the_same_checkout_stops_nothing(self) -> None:
        result = self.begin()
        write(self.project / "docs" / "plan.md", PLAN_FILE + "\n## Phase 3: More\n")
        self.assertEqual(self.submit(result, source_plan_payload()).action["action"], "SHOW_PLAN")

    def test_the_value_of_a_password_is_masked_in_the_copy_and_said_once(self) -> None:
        value = "hunter" + "22x"
        plan = self.project / "docs" / "plan.md"
        text = PLAN_FILE.replace("## Phase", f'The test account has password = "{value}".\n\n## Phase', 1)
        write(plan, text)
        self.confirm_readings = False  # the first answer of the module says it, whatever it asks for
        result = self.start(f"Carry out the plan in docs/plan.md, api_key: {value}", plan_file="docs/plan.md",
                            store="branch", grants=self.grants)
        self.assertIn("In the request and the copy of the plan file a value", result.action["inputs"]["masked_notice"])
        name = f"projects/{result.state['project_id']}/source-plan.md"
        self.assertIn('password = "[redacted]"', self.git(self.origin, "show", f"gvidanto/_state/main:{name}"))
        for path in sorted(item for item in self.root.rglob("*") if item.is_file() and "run/tree" not in item.as_posix()):
            if path.name != "plan.md":  # the clean copy of the project is the project's own file
                self.assertNotIn(value.encode(), path.read_bytes(), path)
        self.assertNotIn("masked_notice", self.step().action["inputs"])
        copy = self.root / name
        copy.unlink()
        self.engine()._ensure_source_plan(self.state())
        self.assertNotIn(value, copy.read_text(encoding="utf-8"))

    def test_a_run_of_an_earlier_version_gets_its_copy_from_the_identical_file_or_says_what_is_missing(self) -> None:
        create = LocalStore.create

        def without(kept: Any, state: Any, *, events: Any = (), plan_text: Any = None) -> Any:
            return create(kept, state, events=events)

        plan = self.project / "docs" / "plan.md"
        engine = self.engine()
        with mock.patch.object(LocalStore, "create", without), mock.patch.object(
            Engine, "_ensure_source_plan", side_effect=Interrupted()
        ):
            asked = engine.start({"text": "Carry out the plan in docs/plan.md", "plan_file": "docs/plan.md", "store": "branch",
                                  "simulate": True, "grants": self.grants}, local_remote_push=True)
            with self.assertRaises(Interrupted):
                self.answer(asked, {"M-reading-1": "right"})
        write(plan, PLAN_FILE + "\n## Phase 3: More\n")
        with self.assertRaises(SourceMissing) as caught:
            self.step()
        self.assertIn("put docs/plan.md back as it was", str(caught.exception))
        write(plan, PLAN_FILE)
        self.assertEqual(self.step().action["action"], "PLAN")
        name = f"projects/{self.state()['project_id']}/source-plan.md"
        self.assertEqual(self.git(self.origin, "show", f"gvidanto/_state/main:{name}"), PLAN_FILE)


if __name__ == "__main__":
    unittest.main()
