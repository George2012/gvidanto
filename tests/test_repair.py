"""Repairs of what interrupted commands left: safe, proven, reversible, logged, and nothing else (doctor --fix)."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from _engine_support import Scenario, setUpModule  # noqa: F401 - unittest runs it
from _support import ROOT, real_git, run_launcher

from gvidanto import cli, config, doctor, fallback, locks, partial, quarantine, repair, transaction
from gvidanto.errors import ProjectError, StateError

DEAD = {"pid": 1, "started": "ticks:0", "host": locks.host(), "boot": locks.boot()}
PROVABLE = locks.holder(locks.stamp()) == locks.LIVE


def tree(top: Path) -> dict[str, bytes | None]:
    return {path.relative_to(top).as_posix(): path.read_bytes() if path.is_file() else None
            for path in sorted(top.rglob("*")) if ".git/" not in path.relative_to(top).as_posix() + "/"}


@unittest.skipUnless(PROVABLE, "this system does not say when a process started")
class RepairCase(unittest.TestCase):
    def setUp(self) -> None:
        self.top = Path(tempfile.mkdtemp(prefix="gvidanto repair ü ")).resolve()
        self.addCleanup(shutil.rmtree, self.top, True)
        self.project = self.top / "project"
        self.project.mkdir()
        real_git(self.project, "init", "--quiet", "--initial-branch=main")
        self.settings = self.top / "settings"
        self.settings.mkdir()
        self.root = self.project / ".gvidanto"
        for name, value in (("GVIDANTO_CONFIG_HOME", str(self.settings)), ("CLAUDE_CONFIG_DIR", str(self.top / "c"))):
            patch = mock.patch.dict(os.environ, {name: value})
            patch.start()
            self.addCleanup(patch.stop)

    def leave_everything(self) -> None:
        """What a run directory and a settings directory look like after several commands were killed."""
        run = self.root / "run" / "demo" / "verify"
        run.mkdir(parents=True)
        self.lock(self.root / "store.lock")
        self.lock(self.root / "store.lock.break")
        self.lock(self.settings / config.LOCK_NAME)
        path = quarantine.make("verify-", run)
        (path / "checkout").mkdir()
        (path / "checkout" / "app.py").write_text("x\n", encoding="utf-8")
        note = self.root / quarantine.MAKING / f"{path.name}.json"
        note.write_text(json.dumps({**json.loads(note.read_text(encoding="utf-8")), **DEAD}), encoding="utf-8")
        self.left = path.relative_to(self.root).as_posix()

    @staticmethod
    def lock(path: Path, **fields: Any) -> None:
        path.write_text(json.dumps({**DEAD, "token": "x", "created_at": "2030-01-01T00:00:00Z", **fields}),
                        encoding="utf-8")

    def scan(self) -> list[repair.Finding]:
        return repair.scan(self.project, settings=self.settings)

    def log(self, root: Path) -> list[dict[str, Any]]:
        path = root / quarantine.LOG_NAME
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


class ScanTest(RepairCase):
    def test_a_clean_project_has_nothing_and_looking_changes_nothing(self) -> None:
        self.assertEqual(self.scan(), [])
        self.assertFalse(self.root.exists())
        self.leave_everything()
        before = tree(self.top)
        found = self.scan()
        self.assertEqual(tree(self.top), before)
        self.assertEqual([(item.code, item.where, item.repair is not None) for item in found], [
            ("dead_lock", ".gvidanto/store.lock.break", True), ("dead_lock", ".gvidanto/store.lock", True),
            ("leftover", ".gvidanto/" + self.left, True), ("exclude_line", ".gvidanto/", True),
            ("dead_lock", "settings directory: config.lock", True),
        ])

    def test_what_is_not_proven_is_named_and_never_repaired(self) -> None:
        self.root.mkdir()
        for fields, count in ((locks.stamp(), 0), ({"started": None}, 1), ({"host": "0" * 16}, 1)):
            self.lock(self.root / "store.lock", **fields)
            with self.subTest(fields=fields):
                found = [item for item in self.scan() if item.code == "dead_lock"]
                self.assertEqual((len(found), [item.repair for item in found]), (count, [None] * count))
                repair.apply(self.scan())
                self.assertTrue((self.root / "store.lock").exists())

    def test_a_run_directory_that_came_with_a_commit_is_not_judged(self) -> None:
        self.leave_everything()
        real_git(self.project, "add", "-f", ".gvidanto")
        self.assertEqual([item.where for item in self.scan()], ["settings directory: config.lock"])

    def test_a_work_tree_that_was_not_made_is_left_to_resume(self) -> None:
        note = self.root / "work" / "demo" / ".making-P1.json"
        note.parent.mkdir(parents=True)
        note.write_text(json.dumps(DEAD), encoding="utf-8")
        found = [item for item in self.scan() if item.code == "partial_worktree"]
        self.assertEqual([(item.where, item.repair) for item in found], [(".gvidanto/work/demo/P1", None)])
        self.assertIn("/gvidanto:resume", found[0].advice)


class ApplyTest(RepairCase):
    def test_every_repair_is_logged_and_can_be_undone(self) -> None:
        self.leave_everything()
        lock = (self.root / "store.lock").read_bytes()
        done = repair.apply(self.scan())
        self.assertEqual([item.done for item in done], [True] * 5, done)
        self.assertEqual(self.scan(), [])
        for gone in ("store.lock", "store.lock.break", self.left):
            self.assertFalse((self.root / gone).exists(), gone)
        entries = self.log(self.root)
        self.assertEqual([item["code"] for item in entries], ["dead_lock", "dead_lock", "leftover", "exclude_line"])
        for item in entries:
            self.assertTrue(item["why"] and item["undo"] and item["at"], item)
        # The way back: every moved thing is whole where the log says.
        moved = {item["moved"]: self.root / item["to"] for item in entries if "to" in item and "moved" in item}
        self.assertEqual(moved["store.lock"].read_bytes(), lock)
        self.assertEqual((moved[self.left] / "checkout" / "app.py").read_bytes(), b"x\n")
        self.assertEqual([item["code"] for item in self.log(self.settings)], ["dead_lock"])
        self.assertIn("/.gvidanto/\n", (self.project / ".git" / "info" / "exclude").read_text(encoding="utf-8"))

    def test_a_lock_that_changed_hands_after_the_look_stays(self) -> None:
        self.root.mkdir()
        self.lock(self.root / "store.lock")
        found = [item for item in self.scan() if item.code == "dead_lock"]
        self.lock(self.root / "store.lock", **locks.stamp())
        after = (self.root / "store.lock").read_bytes()
        done = repair.apply(found)
        self.assertEqual([(item.done, item.text) for item in done], [(False, "the lock changed hands")])
        self.assertEqual((self.root / "store.lock").read_bytes(), after)
        self.assertFalse((self.root / "store.lock.break").exists())
        self.assertEqual(self.log(self.root), [])

    def test_an_interrupted_installation_is_rolled_back(self) -> None:
        fallback.install(self.project, root=ROOT, user_config=self.top / "c")
        before = tree(self.project)

        class Crash(BaseException):
            pass

        def died(path: Path) -> None:
            if path.name == "fallback.json":
                raise Crash()
            path.unlink()

        with mock.patch.object(transaction, "_drop", died), self.assertRaises(Crash):
            fallback.uninstall(self.project, root=ROOT)
        self.assertEqual([item for item in self.scan() if item.code == "installation"], [])  # this process runs
        with mock.patch.object(locks, "holder", return_value=locks.DEAD):
            found = [item for item in self.scan() if item.code == "installation"]
            done = repair.apply(found)
        self.assertEqual([item.text for item in done],
                         ["rolled the interrupted uninstall-fallback back: every file is as it was before it"])
        self.assertEqual(tree(self.project), before)


class DoctorTest(RepairCase):
    def doctor(self, *words: str) -> dict[str, Any]:
        done = run_launcher("doctor", *words, "--repo", str(self.project), "--offline", "--json", cwd=self.top)
        return json.loads(done.stdout)

    @staticmethod
    def status(report: dict[str, Any]) -> dict[str, str]:
        return {item["id"]: item["status"] for item in report["capabilities"] if item["area"] == "state"}

    def test_the_diagnostics_only_name_and_fix_repairs(self) -> None:
        self.leave_everything()
        before = tree(self.top)
        report = self.doctor()
        self.assertEqual(tree(self.top), before)
        self.assertEqual((report["repairs"], report["mutations"]), (None, 0))
        self.assertEqual(self.status(report), {"state.locks": doctor.FAIL, "state.recovery": doctor.FAIL})
        self.assertNotIn("state.locks", report["blocking"])
        report = self.doctor("--fix")
        self.assertEqual((len(report["repairs"]), report["mutations"]), (5, 5))
        self.assertEqual(self.status(report), {"state.locks": doctor.PASS, "state.recovery": doctor.PASS})
        self.assertEqual(self.doctor("--fix")["repairs"], [])

    def test_fix_is_accepted_only_in_the_place_the_skill_does_not_approve(self) -> None:
        self.leave_everything()
        before = tree(self.top)
        for words in (["doctor", "--repo", str(self.project), "--fix"], ["doctor", "--repo", str(self.project), "--fi"],
                      ["doctor", "--offline", "--fix", "--repo", str(self.project)]):
            with self.subTest(words=words):
                self.assertEqual(cli.main(words), cli.EXIT_USAGE)
        self.assertEqual(tree(self.top), before)

    def test_the_installation_in_the_project_is_described(self) -> None:
        def found(*ids: str) -> list[tuple[str, str]]:
            items = {item["id"]: item for item in self.doctor()["capabilities"]}
            return [(items[name]["status"], items[name]["detail"]) for name in ids]

        fallback.install(self.project, root=ROOT, user_config=self.top / "c")
        (copy, whole), (ends, text) = found("plugin.fallback", "plugin.line_endings")
        self.assertEqual((copy, ends), (doctor.PASS, doctor.PASS))
        self.assertIn("every file as it was installed", whole)
        self.assertIn("0 installed text file(s) have CRLF", text)
        readme = self.project / ".claude" / "gvidanto" / "README.md"
        readme.write_bytes(readme.read_bytes().replace(b"\n", b"\r\n"))
        real_git(self.project, "config", "--local", "core.autocrlf", "true")
        (copy, _), (_, text) = found("plugin.fallback", "plugin.line_endings")
        self.assertEqual(copy, doctor.PASS)
        self.assertIn("core.autocrlf is true; 1 installed text file(s) have CRLF", text)
        readme.write_bytes(b"mine\n")
        (self.project / ".claude" / "gvidanto" / "LICENSE").unlink()
        ((copy, whole),) = found("plugin.fallback")
        self.assertEqual(copy, doctor.FAIL)
        self.assertIn("1 file(s) changed and 1 missing: .claude/gvidanto/README.md, .claude/gvidanto/LICENSE", whole)


@unittest.skipUnless(PROVABLE, "this system does not say when a process started")
class StartTest(Scenario):
    def test_a_start_and_a_resume_repair_what_is_proven_and_nothing_else(self) -> None:
        self.start(simulate=True)
        root = self.project / ".gvidanto"
        for name in ("store.lock", "store.lock.break"):
            RepairCase.lock(root / name)
        before = self.state()
        self.engine().resume()
        self.assertFalse((root / "store.lock").exists() or (root / "store.lock.break").exists())
        entries = [json.loads(line) for line in (root / quarantine.LOG_NAME).read_text(encoding="utf-8").splitlines()]
        self.assertEqual([item["moved"] for item in entries], ["store.lock.break", "store.lock"])
        self.assertEqual(self.state()["revision"], before["revision"])  # the run itself did not change
        # The read-only commands repair nothing.
        RepairCase.lock(root / "store.lock")
        self.engine().status()
        self.assertTrue((root / "store.lock").exists())


    def test_a_work_tree_that_was_restored_in_part_is_never_handed_out(self) -> None:
        """A process died while a resume made the work tree again; a commit of it would delete the missing files."""
        issued = self.to_implement()
        worktree = Path(issued.action["inputs"]["worktree"])
        record = self.state()["execution"]["phases"]["P1"]
        files = sorted(path.name for path in worktree.iterdir())
        admin = Path(real_git(worktree, "rev-parse", "--absolute-git-dir").strip())
        (admin / "index").unlink()
        (admin / "index.lock").write_bytes(b"")
        (worktree / "app.py").unlink()
        note = partial.note_path(worktree)
        note.write_text(json.dumps({**DEAD, "branch": record["branch"], "sha": record["base_sha"]}), encoding="utf-8")
        with self.assertRaises(StateError) as caught:
            self.engine().step()
        self.assertIn("was not made completely", caught.exception.message)
        (worktree / "app.py").write_text("mine\n", encoding="utf-8")
        with self.assertRaises(ProjectError) as caught:
            self.engine().resume()
        self.assertIn("app.py", caught.exception.message)
        (worktree / "app.py").unlink()
        result = self.engine().resume()
        self.assertEqual((result.action["action"], result.action["inputs"]["worktree"]), ("IMPLEMENT", str(worktree)))
        self.assertEqual(sorted(path.name for path in worktree.iterdir()), files)
        self.assertEqual(real_git(worktree, "status", "--porcelain"), "")
        self.assertFalse(note.exists())


del Scenario

if __name__ == "__main__":
    unittest.main()
