"""A full disk and a process that is killed, met by real commands in processes of their own (D-185)."""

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

from _support import ROOT, real_git

#: Runs the launcher with a limit on the size of a file, which a disk that is full resembles most: the system
#: takes the part that fits and refuses the rest. Or kills it after the n-th rename, or in the middle of a write
#: to the journal of the run.
RUNNER = r"""
import os, runpy, signal, sys
mode, number, launcher = sys.argv[1], int(sys.argv[2]), sys.argv[3]
sys.argv = [launcher, *sys.argv[4:]]
sys.path.insert(0, os.path.dirname(os.path.dirname(launcher)))
real_replace, real_write, seen = os.replace, os.write, [0]
if mode == "limit":
    import resource
    resource.setrlimit(resource.RLIMIT_FSIZE, (number, number))
elif mode == "short":
    os.write = lambda handle, data: real_write(handle, bytes(data)[:number])
elif mode == "journal":
    def write(handle, data):
        if b'"run_started"' in bytes(data):
            real_write(handle, bytes(data)[:number])
            os.kill(os.getpid(), signal.SIGKILL)
        return real_write(handle, data)
    os.write = write
else:
    def replace(source, target, **options):
        seen[0] += 1
        real_replace(source, target, **options)
        if seen[0] == number:
            os.kill(os.getpid(), signal.SIGKILL)
    os.replace = replace
runpy.run_path(launcher, run_name="__main__")
"""


@unittest.skipIf(os.name == "nt", "a limit on the size of a file and SIGKILL are POSIX matters")
class DiskCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="gvidanto disk ü ")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.runner = self.tmp / "runner.py"
        self.runner.write_text(RUNNER, encoding="utf-8")
        self.home = self.tmp / "settings"
        self.project = self.repository("project")

    def repository(self, name: str) -> Path:
        project = self.tmp / name
        project.mkdir()
        real_git(project, "init", "--quiet", "--initial-branch=main")
        (project / "app.py").write_text("x = 1\n", encoding="utf-8")
        real_git(project, "add", "-A")
        real_git(project, "-c", "user.name=A", "-c", "user.email=a@example.com", "commit", "--quiet", "-m", "one")
        return project

    def call(self, *arguments: str, mode: str = "limit", number: int = 1 << 40) -> tuple[int, dict[str, Any], str]:
        done = subprocess.run(
            [sys.executable, "-W", "ignore", str(self.runner), mode, str(number), str(ROOT / "scripts" / "gvidanto.py"),
             *arguments, "--json"], cwd=self.tmp, capture_output=True, timeout=120,
            env={**os.environ, "GVIDANTO_CONFIG_HOME": str(self.home), "PYTHONDONTWRITEBYTECODE": "1"})
        out = done.stdout.decode("utf-8")
        return done.returncode, json.loads(out) if out.strip() else {}, done.stderr.decode("utf-8")

    def ends_with_tmp(self, top: Path) -> list[str]:
        return [str(path.relative_to(top)) for path in top.rglob("*.tmp")]


class SettingsTest(DiskCase):
    def set(self, key: str, value: str, **options: Any) -> tuple[int, dict[str, Any], str]:
        return self.call("config", "set", key, value, "--repo", str(self.project), **options)

    def test_a_disk_that_takes_a_part_keeps_the_old_settings(self) -> None:
        self.assertEqual(self.set("workflow.merge_method", "squash")[0], 0)
        self.assertEqual(self.set("limits.fix_rounds", "3")[0], 0)
        [path] = list(self.home.glob("*.json"))
        before = path.read_bytes()
        refused = 0
        for room in (0, 1, 50, 150, 170, 180, 190, len(before)):
            with self.subTest(room=room):
                code, found, _ = self.set("workflow.auto_update", "off", number=room)
                self.assertEqual((code, found["ok"]), (1, False))
                self.assertEqual(found["error"]["code"], "CONFIG_REFUSED")
                self.assertIn("nothing was changed", found["error"]["message"])
                self.assertIn("free some space", found["error"]["message"])
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(sorted(item.name for item in self.home.iterdir()), [path.name])
                refused += 1
        self.assertEqual(refused, 8)
        self.assertEqual(self.set("workflow.auto_update", "off")[0], 0)
        self.assertIs(json.loads(path.read_bytes())["settings"]["workflow.auto_update"], False)

    def test_a_disk_that_takes_little_at_a_time_gets_everything(self) -> None:
        self.assertEqual(self.set("workflow.merge_method", "squash", mode="short", number=9)[0], 0)
        self.assertEqual(self.set("workflow.auto_update", "off", mode="short", number=9)[0], 0)
        self.assertEqual(json.loads((self.home / "config.json").read_bytes())["settings"],
                         {"workflow.auto_update": False, "workflow.merge_method": "squash"})
        self.assertEqual(sorted(item.name for item in self.home.iterdir()), ["config.json"])


class StartTest(DiskCase):
    """A start that did not store its run never keeps the name of the run."""

    def start(self, project: Path, name: str = "garden", **options: Any) -> tuple[int, dict[str, Any], str]:
        return self.call("start", "--repo", str(project), "--text", "Make a small garden planner", "--simulate",
                         "--project", name, **options)

    def assert_goes_on(self, project: Path, why: str) -> None:
        """The same start works, or shows the run that was stored after all."""
        code, found, said = self.start(project)
        self.assertEqual((code, found.get("ok")), (0, True), f"{why}: {found} {said}")
        code, found, _ = self.call("status", "--repo", str(project))
        self.assertEqual((code, found["state"]["project_id"]), (0, "garden"), why)
        self.assertEqual(json.loads((project / ".gvidanto" / "gvidanto.json").read_bytes())["active"], "garden")
        state = project / ".gvidanto" / "projects" / "garden"
        self.assertTrue((state / "state.json").is_file())
        self.assertIn('"run_started"', (state / "events.jsonl").read_text(encoding="utf-8"))

    def test_a_start_that_met_a_full_disk_can_be_made_again(self) -> None:
        failed = 0
        for room in (0, 60, 300, 700, 1200, 2500, 5000, 9000):
            with self.subTest(room=room):
                project = self.repository(f"room {room}")
                code, found, _ = self.start(project, number=room)
                if code == 0:
                    continue
                failed += 1
                self.assertFalse(found["ok"])
                left = project / ".gvidanto" / "projects" / "garden"
                self.assertFalse(left.exists(), sorted(left.rglob("*")))
                self.assertEqual(self.ends_with_tmp(project), [])
                self.assert_goes_on(project, f"room {room}")
        self.assertGreater(failed, 4)

    def test_a_start_that_was_killed_can_be_made_again(self) -> None:
        unfinished = 0
        for number in range(0, 40):
            mode = "after" if number else "journal"
            with self.subTest(mode=mode, number=number):
                project = self.repository(f"{mode} {number}")
                if self.start(project, mode=mode, number=number or 50)[0] == 0:
                    break  # the command ended before the number was reached
                top = project / ".gvidanto"
                cut = (top / "projects" / "garden").exists() and not (top / "gvidanto.json").exists()
                before = {path.name: path.read_bytes() for path in (top / "projects" / "garden").glob("*")} if cut else {}
                self.assert_goes_on(project, f"killed: {mode} {number}")
                kept = list((top / "quarantine").glob("unfinished_start-*/garden"))
                self.assertEqual(len(kept), int(cut))
                if cut:  # moved aside whole, and logged
                    unfinished += 1
                    self.assertEqual({path.name: path.read_bytes() for path in kept[0].glob("*")}, before)
                    self.assertIn('"code": "unfinished_start"', (top / "repairs.jsonl").read_text(encoding="utf-8"))
        self.assertGreater(unfinished, 3)

    def test_a_killed_start_does_not_stand_in_the_way_of_another_name(self) -> None:
        self.assertNotEqual(self.start(self.project, mode="journal", number=50)[0], 0)
        self.assertTrue((self.project / ".gvidanto" / "projects" / "garden").exists())
        code, found, said = self.start(self.project, "orchard")
        self.assertEqual((code, found["ok"]), (0, True), said)


if __name__ == "__main__":
    unittest.main()
