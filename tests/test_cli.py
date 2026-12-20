"""The launcher works from any directory, path and console encoding (P0-AC3, P0-AC8)."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import _support  # noqa: F401
from _support import ROOT, real_git, run_launcher

from gvidanto import __version__, cli

PACKAGE_PARTS = (".claude-plugin", "gvidanto", "scripts", "skills")


def copy_package(destination: Path) -> Path:
    """Copy only what an installation contains, without caches."""
    for part in PACKAGE_PARTS:
        shutil.copytree(ROOT / part, destination / part, ignore=shutil.ignore_patterns("__pycache__"))
    return destination


class LauncherTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="gvidanto cli ")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_version_from_an_unrelated_directory(self) -> None:
        done = run_launcher("version", cwd=self.tmp)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.decode("utf-8").strip(), f"gvidanto {__version__}")

    def test_version_flag(self) -> None:
        done = run_launcher("--version", cwd=self.tmp)
        self.assertEqual(done.returncode, 0)
        self.assertIn(__version__, done.stdout.decode("utf-8"))

    def test_actions_as_json(self) -> None:
        done = run_launcher("actions", "--json", cwd=self.tmp)
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual(data["fields"], ["action", "reason", "phase_id", "expected_revision", "inputs"])
        names = [item["action"] for item in data["actions"]]
        self.assertIn("MERGE_CHECK", names)
        self.assertEqual(len(names), len(set(names)))

    def test_no_command_and_unknown_command_are_usage_errors(self) -> None:
        self.assertEqual(run_launcher(cwd=self.tmp).returncode, cli.EXIT_USAGE)
        done = run_launcher("frobnicate", cwd=self.tmp)
        self.assertEqual(done.returncode, cli.EXIT_USAGE)
        self.assertIn(b"gvidanto:", done.stderr)
        self.assertEqual(run_launcher("doctor", "--no-such-flag", cwd=self.tmp).returncode, cli.EXIT_USAGE)

    def test_installed_copy_in_a_path_with_spaces_and_unicode(self) -> None:
        """The module is found relative to the launcher, not the current directory."""
        install = copy_package(self.tmp / "plug in каталог")
        project = self.tmp / "some project"
        project.mkdir()
        done = run_launcher(
            "doctor", "--offline", "--json", "--repo", str(project),
            cwd=self.tmp, launcher=install / "scripts" / "gvidanto.py",
        )
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        data = json.loads(done.stdout.decode("utf-8"))
        manifest = next(item for item in data["capabilities"] if item["id"] == "plugin.manifest")
        self.assertEqual(manifest["status"], "PASS")
        self.assertTrue(Path(manifest["data"]["root"]).samefile(install))
        self.assertEqual(data["mutations"], 0)

    def test_running_writes_nothing_into_the_installation(self) -> None:
        install = copy_package(self.tmp / "installed")
        before = sorted(str(p.relative_to(install)) for p in install.rglob("*"))
        for arguments in (["version"], ["actions"], ["doctor", "--offline", "--repo", str(self.tmp)]):
            run_launcher(*arguments, cwd=self.tmp, launcher=install / "scripts" / "gvidanto.py")
        after = sorted(str(p.relative_to(install)) for p in install.rglob("*"))
        self.assertEqual(after, before)

    def test_current_directory_named_like_the_package_does_not_shadow_it(self) -> None:
        trap = self.tmp / "trap"
        (trap / "gvidanto").mkdir(parents=True)
        (trap / "gvidanto" / "__init__.py").write_text("raise RuntimeError('wrong package')\n", encoding="utf-8")
        (trap / "gvidanto.py").write_text("raise RuntimeError('wrong module')\n", encoding="utf-8")
        done = run_launcher("version", cwd=trap)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.decode("utf-8").strip(), f"gvidanto {__version__}")

    def test_output_is_utf8_even_with_a_legacy_console_encoding(self) -> None:
        project = self.tmp / "проект ü"
        project.mkdir()
        real_git(project, "init", "--quiet", "--initial-branch=main")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "ascii"
        env.pop("PYTHONUTF8", None)
        done = run_launcher("doctor", "--offline", "--repo", str(project), cwd=self.tmp, env=env)
        text = done.stdout.decode("utf-8")
        self.assertIn("проект ü", text)
        self.assertIn("·", text)

    def test_doctor_in_a_real_repository_without_remote_reports_a_blocker(self) -> None:
        project = self.tmp / "local only"
        project.mkdir()
        real_git(project, "init", "--quiet", "--initial-branch=main")
        (project / "a.txt").write_text("x\n", encoding="utf-8")
        real_git(project, "add", "a.txt")
        real_git(project, "commit", "--quiet", "-m", "first")
        done = run_launcher("doctor", "--offline", "--json", "--repo", str(project), cwd=self.tmp)
        self.assertEqual(done.returncode, cli.EXIT_BLOCKED)
        data = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual(data["blocking"], ["project.remote"])
        self.assertTrue(Path(data["project"]["root"]).samefile(project))

    def test_doctor_does_not_default_to_the_plugin_directory(self) -> None:
        """Without --repo the project is the current directory, never the plugin."""
        outside = self.tmp / "not a repo"
        outside.mkdir()
        done = run_launcher("doctor", "--offline", "--json", cwd=outside)
        data = json.loads(done.stdout.decode("utf-8"))
        project = next(item for item in data["capabilities"] if item["id"] == "project.repo")
        if project["status"] == "PASS":
            # The temporary directory may itself lie inside some repository.
            self.assertFalse(Path(data["project"]["root"]).samefile(ROOT))
        else:
            self.assertEqual(project["status"], "NOT_RUN")
            self.assertIsNone(data["project"])


class InProcessTest(unittest.TestCase):
    def test_main_returns_usage_code_without_raising(self) -> None:
        self.assertEqual(cli.main(["doctor", "--bogus"]), cli.EXIT_USAGE)

    def test_parser_lists_the_commands(self) -> None:
        text = cli.build_parser().format_help()
        for name in ("doctor", "actions", "version"):
            self.assertIn(name, text)


if __name__ == "__main__":
    unittest.main()
