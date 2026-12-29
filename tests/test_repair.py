"""Repairs of what interrupted commands left: safe, proven, reversible, logged, and nothing else (doctor --fix)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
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
        self.assertEqual([(item.done, item.text) for item in done], [(False, "it changed hands")])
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


class LogTest(RepairCase):
    """The log of the repairs on a disk that is full (D-185)."""

    def entry(self, code: str, limit: int | None = None) -> None:
        real, left = os.write, [limit]

        def write(handle: int, data: Any) -> int:
            if left[0] == 0:
                raise OSError(28, "No space left on device")
            part = bytes(data)[:limit] if left[0] is None else bytes(data)[:left[0]]
            left[0] = None if left[0] is None else 0
            return real(handle, part)

        with mock.patch.object(os, "write", write):
            quarantine.log(self.root, {"code": code})

    def test_a_torn_line_neither_swallows_the_next_one_nor_goes(self) -> None:
        self.root.mkdir()
        self.entry("first")
        with self.assertRaises(OSError):
            self.entry("cut off", limit=21)
        self.entry("third")
        lines = (self.root / quarantine.LOG_NAME).read_bytes().split(b"\n")
        self.assertEqual([len(lines), len(lines[1]), lines[3]], [4, 21, b""])
        self.assertEqual([json.loads(lines[number])["code"] for number in (0, 2)], ["first", "third"])

    def test_a_disk_that_takes_little_at_a_time_gets_the_whole_line(self) -> None:
        self.root.mkdir()
        real = os.write
        with mock.patch.object(os, "write", lambda handle, data: real(handle, bytes(data)[:5])):
            quarantine.log(self.root, {"code": "whole"})
        self.assertEqual([item["code"] for item in self.log(self.root)], ["whole"])

    def test_a_move_that_could_not_be_logged_is_done_and_explained_beside_it(self) -> None:
        self.root.mkdir()
        path = self.root / "thing"
        path.write_bytes(b"x")
        with mock.patch.object(quarantine, "log", side_effect=OSError(28, "full")):
            target = quarantine.put_aside(self.root, path, "leftover", "for the test")
        self.assertEqual(json.loads((target.parent / quarantine.ABOUT).read_bytes())["moved"], "thing")
        self.assertFalse(path.exists())

    def test_the_guard_of_a_lock_is_whole_or_not_there(self) -> None:
        self.root.mkdir()
        self.lock(self.root / "store.lock")
        real, taken = os.write, []

        def write(handle: int, data: Any) -> int:
            if taken:
                raise OSError(28, "No space left on device")
            taken.append(1)
            return real(handle, bytes(data)[:10])

        found = [item for item in self.scan() if item.code == "dead_lock"]
        with mock.patch.object(os, "write", write):
            [done] = repair.apply(found)
        self.assertEqual((done.done, done.text), (False, "No space left on device"))
        self.assertEqual(sorted(item.name for item in self.root.iterdir()), ["store.lock"])


class CutOffTest(RepairCase):
    """Temporary files and starts that were cut off: named by the diagnostics, moved aside by a start or resume."""

    def left_by_a_killed_process(self, place: Path) -> Path:
        code = ("import os, sys; sys.path.insert(0, sys.argv[1])\nfrom pathlib import Path\nfrom gvidanto import writing\n"
                "writing.replace(Path(sys.argv[2]), b'half', move=lambda a, b: os._exit(9))\n")
        self.assertEqual(subprocess.run([sys.executable, "-c", code, str(ROOT), str(place)], timeout=60).returncode, 9)
        [path] = place.parent.glob(f"{place.name}.*.tmp")
        os.utime(path, (946684800, 946684800))
        return path

    def test_a_write_that_was_cut_off_is_moved_aside(self) -> None:
        run = self.root / "projects" / "demo" / "state.json"
        other = self.root / "work" / "demo" / "P1" / "app.py"
        paths = [self.left_by_a_killed_process(place) for place in (run, self.settings / "config.json")]
        kept = self.left_by_a_killed_process(other)  # in a work tree nothing is looked for
        found = [item for item in self.scan() if item.code == "cut_off_write"]
        self.assertEqual([(item.where, item.proven) for item in found], [
            (f".gvidanto/projects/demo/{paths[0].name}", True), (f"settings directory: {paths[1].name}", True)])
        done = [item for item in repair.automatic(self.project, settings=self.settings) if item.code == "cut_off_write"]
        self.assertEqual([item.done for item in done], [True, True])
        self.assertEqual([path.exists() for path in (*paths, kept)], [False, False, True])
        self.assertEqual(len(list(self.root.glob("quarantine/cut_off_write-*/state.json.*.tmp"))), 1)

    def test_a_start_that_was_cut_off_is_moved_aside_and_a_run_never(self) -> None:
        def run(name: str, files: dict[str, Any]) -> None:
            (self.root / "projects" / name).mkdir(parents=True)
            for file, value in files.items():
                (self.root / "projects" / name / file).write_text(json.dumps(value), encoding="utf-8")

        def note(name: str) -> dict[str, Any]:
            return {"starting.json": {"project": name}}

        run("cut-off", {**note("cut-off"), "state.json": {"revision": 0}})
        run("begun", note("begun"))
        run("empty", {})
        run("active", {**note("active"), "state.json": {"revision": 0}})
        run("closed", {**note("closed"), "state.json": {"revision": 0}})
        run("at-work", {**note("at-work"), "state.json": {"revision": 1}})  # the list of the runs lost it
        run("no-note", {"state.json": {"revision": 0}})
        run("copied", {**note("another"), "state.json": {"revision": 0}})
        run("damaged", {**note("damaged"), "state.json": ["not a state"]})
        index = {"schema": 1, "target": "main", "active": "active", "archived": ["closed"]}
        (self.root / "gvidanto.json").write_text(json.dumps(index), encoding="utf-8")

        def names() -> list[str]:
            return sorted(item.name for item in (self.root / "projects").iterdir())

        everything = names()
        found = [item.where for item in self.scan() if item.code == "unfinished_start"]
        self.assertEqual(found, [f".gvidanto/projects/{name}" for name in ("begun", "cut-off", "empty")])
        for stop in ({"store.lock": json.dumps(locks.stamp())}, {"gvidanto.json": "{"}, {"branch-store.json": "{}"}):
            with self.subTest(stop=stop):  # a start at work, a damaged list, the copy of a branch: nothing is judged
                [(name, text)] = stop.items()
                before = (self.root / name).read_bytes() if (self.root / name).exists() else None
                (self.root / name).write_text(text, encoding="utf-8")
                self.assertEqual([item for item in self.scan() if item.code == "unfinished_start"], [])
                (self.root / name).unlink()
                if before is not None:
                    (self.root / name).write_bytes(before)
        self.assertEqual(names(), everything)
        repair.automatic(self.project, settings=None)
        self.assertEqual(names(), sorted(set(everything) - {"begun", "cut-off", "empty"}))
        self.assertEqual(len(list(self.root.glob("quarantine/unfinished_start-*/cut-off/state.json"))), 1)


class ProvenTest(RepairCase):
    """A start or resume repairs only what a process that is known to be gone left; age is for the owner's word."""

    def cut_off(self, claim: dict[str, Any] | None) -> dict[str, bytes | None]:
        """An installation that ended in the middle; the project as it is then."""
        class Crash(BaseException):
            pass

        fallback.install(self.project, root=ROOT, user_config=self.top / "c")
        with mock.patch.object(transaction, "_drop", side_effect=Crash()), self.assertRaises(Crash):
            fallback.uninstall(self.project, root=ROOT)
        base = self.project / transaction.DIRECTORY
        if claim is None:
            (base / "claim.json").unlink()
        else:
            (base / "claim.json").write_text(json.dumps(claim), encoding="utf-8")
        os.utime(base, (946684800, 946684800))
        return tree(self.project)

    def test_age_alone_repairs_nothing_by_itself(self) -> None:
        for claim in ({**locks.stamp(), "host": "0" * 16}, {"pid": 1}, None):
            with self.subTest(claim=claim):
                before = self.cut_off(claim)
                self.assertEqual(repair.automatic(self.project, settings=None), [])
                self.assertEqual(tree(self.project), before)
                (found,) = [item for item in self.scan() if item.code == "installation"]
                self.assertEqual((found.proven, found.repair is not None), (False, True))
                self.assertIn("only its age speaks for it", found.detail)
                self.assertIn("under .claude/", found.advice)
                self.assertEqual([item.done for item in repair.apply([found])], [True])  # doctor --fix
                self.assertFalse((self.project / transaction.DIRECTORY).exists())
                shutil.rmtree(self.project / ".claude")

    def test_a_directory_that_came_with_a_commit_is_not_repaired_by_itself(self) -> None:
        self.cut_off(DEAD)
        real_git(self.project, "add", "-f", transaction.DIRECTORY)
        before = tree(self.project)
        self.assertEqual(repair.automatic(self.project, settings=None), [])
        self.assertEqual(tree(self.project), before)
        real_git(self.project, "rm", "-r", "-q", "--cached", transaction.DIRECTORY)
        self.assertEqual([item.done for item in repair.automatic(self.project, settings=None)], [True])

    def test_an_old_directory_of_another_machine_waits_for_the_owner(self) -> None:
        self.leave_everything()
        note = next((self.root / quarantine.MAKING).iterdir())
        note.write_text(json.dumps({**json.loads(note.read_text(encoding="utf-8")), "host": "0" * 16}), encoding="utf-8")
        os.utime(note, (946684800, 946684800))
        repair.automatic(self.project, settings=None)
        self.assertTrue((self.root / self.left).is_dir())
        repair.apply(self.scan())
        self.assertFalse((self.root / self.left).exists())

    def test_a_live_guard_that_took_the_place_of_a_dead_one_is_put_back(self) -> None:
        self.root.mkdir()
        guard = self.root / "store.lock.break"
        self.lock(guard)
        found = [item for item in self.scan() if item.code == "dead_lock"]
        live = json.dumps(locks.stamp()).encode("utf-8")
        real = quarantine.replace_file

        def replaced(source: Path, target: Path) -> None:
            if Path(source) == guard:
                guard.write_bytes(live)
            real(source, target)

        with mock.patch.object(quarantine, "replace_file", replaced):
            self.assertEqual([item.done for item in repair.apply(found)], [False])
        self.assertEqual(guard.read_bytes(), live)
        self.assertEqual(self.log(self.root), [])

    def test_removing_a_lock_that_was_judged_never_removes_another_one(self) -> None:
        path = self.top / "a.lock"
        path.write_bytes(b"theirs")
        self.assertFalse(locks.remove_if(path, b"judged"))
        self.assertEqual(path.read_bytes(), b"theirs")
        with mock.patch.object(locks.os, "link", side_effect=OSError(1, "no hard links")):
            self.assertFalse(locks.remove_if(path, b"judged"))
        self.assertEqual(path.read_bytes(), b"theirs")
        self.assertTrue(locks.remove_if(path, b"theirs"))
        self.assertFalse(locks.remove_if(path, b"theirs"))
        self.assertEqual(sorted(item.name for item in self.top.iterdir() if "lock" in item.name), [])


class DoctorTest(RepairCase):
    def test_the_settings_are_looked_at_without_a_project(self) -> None:
        self.lock(self.settings / config.LOCK_NAME)
        shutil.rmtree(self.project / ".git")
        self.assertEqual(self.status(self.doctor()), {"state.locks": doctor.FAIL, "state.recovery": doctor.NOT_RUN,
                                                        "state.records": doctor.NOT_RUN})
        self.assertEqual([item["done"] for item in self.doctor("--fix")["repairs"]], [True])
        self.assertEqual(self.status(self.doctor())["state.locks"], doctor.PASS)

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
        self.assertEqual(self.status(report), {"state.locks": doctor.FAIL, "state.recovery": doctor.FAIL,
                                               "state.records": doctor.PASS})
        self.assertNotIn("state.locks", report["blocking"])
        report = self.doctor("--fix")
        self.assertEqual((len(report["repairs"]), report["mutations"]), (5, 5))
        self.assertEqual(self.status(report), {"state.locks": doctor.PASS, "state.recovery": doctor.PASS,
                                               "state.records": doctor.PASS})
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


    def test_the_note_of_a_directory_that_could_not_be_removed_stays(self) -> None:
        from gvidanto import workspace

        with mock.patch.object(workspace, "clean_checkout", side_effect=ProjectError("full")), \
                mock.patch.object(workspace, "remove_tree", side_effect=PermissionError(13, "in use")), \
                self.assertRaises((ProjectError, PermissionError)):
            self.start()
        notes = list((self.project / ".gvidanto" / quarantine.MAKING).iterdir())
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].name.startswith("reading-"))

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
