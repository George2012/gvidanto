"""Starting external programs without a shell (P0-AC6, P0-AC8)."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

import _support  # noqa: F401

from gvidanto import errors, proc


class RunTest(unittest.TestCase):
    def test_captures_utf8_output(self) -> None:
        done = proc.run([sys.executable, "-c", "print('héllo ✓ привет')"])
        self.assertTrue(done.ok)
        self.assertEqual(done.stdout.strip(), "héllo ✓ привет")

    def test_non_zero_exit_is_returned_not_raised(self) -> None:
        done = proc.run([sys.executable, "-c", "import sys; sys.stderr.write('bad'); sys.exit(3)"])
        self.assertFalse(done.ok)
        self.assertEqual(done.returncode, 3)
        self.assertEqual(done.stderr, "bad")

    def test_arguments_are_not_interpreted_by_a_shell(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto proc ") as tmp:
            marker = Path(tmp) / "created by shell"
            payload = f'x; echo hacked > "{marker}" && $(touch "{marker}") | `id`'
            done = proc.run([sys.executable, "-c", "import sys; print(sys.argv[1])", payload])
            self.assertEqual(done.stdout.strip(), payload)
            self.assertFalse(marker.exists())

    def test_input_is_passed_on_standard_input(self) -> None:
        done = proc.run([sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"], input="данные")
        self.assertEqual(done.stdout.strip(), "ДАННЫЕ")

    def test_working_directory_with_spaces(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto proc ") as tmp:
            folder = Path(tmp) / "a b" / "в г"
            folder.mkdir(parents=True)
            done = proc.run([sys.executable, "-c", "import os; print(os.getcwd())"], cwd=str(folder))
            self.assertTrue(Path(done.stdout.strip()).samefile(folder))

    def test_missing_program(self) -> None:
        with self.assertRaises(errors.ToolMissing):
            proc.run(["gvidanto-no-such-program-xyz", "--version"])
        with self.assertRaises(errors.ToolMissing):
            proc.run([])

    def test_timeout(self) -> None:
        with self.assertRaises(errors.ToolTimeout):
            proc.run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.5)


class EnvironmentTest(unittest.TestCase):
    def test_base_env_disables_prompts_and_optional_locks(self) -> None:
        env = proc.base_env({"EXTRA": "1"})
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["GIT_OPTIONAL_LOCKS"], "0")
        self.assertEqual(env["GH_PROMPT_DISABLED"], "1")
        self.assertEqual(env["EXTRA"], "1")

    def test_base_env_drops_variables_that_redirect_git(self) -> None:
        inherited = {name: "elsewhere" for name in proc.REPOSITORY_VARIABLES}
        self.assertEqual(len(inherited), 8)
        with unittest.mock.patch.dict(os.environ, {**inherited, "GVIDANTO_TEST_MARKER": "kept"}):
            env = proc.base_env()
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                     "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX"):
            self.assertNotIn(name, env)
        self.assertEqual(env["GVIDANTO_TEST_MARKER"], "kept")

    def test_git_answers_for_the_named_directory_when_the_session_names_another(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto env ") as tmp:
            named = Path(tmp) / "named"
            other = Path(tmp) / "other"
            for repo in (named, other):
                repo.mkdir()
                _support.real_git(repo, "init", "--quiet", "--initial-branch=main")
            _support.real_git(other, "commit", "--quiet", "--allow-empty", "-m", "only here")
            hostile = {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}
            with unittest.mock.patch.dict(os.environ, hostile):
                done = proc.run(["git", "-C", str(named), "rev-list", "--all", "--count"])
        self.assertEqual(done.stdout.strip(), "0")

    def test_without_credentials_removes_tokens_only(self) -> None:
        env = {"GH_TOKEN": "a", "GITHUB_TOKEN": "b", "gh_enterprise_token": "c", "PATH": "/bin", "HOME": "/h"}
        self.assertEqual(proc.without_credentials(env), {"PATH": "/bin", "HOME": "/h"})


class ProgramLookupTest(unittest.TestCase):
    """A file in the project never runs in place of a real tool (R-ENV-3, R-CMD-7)."""

    NAME = "gvidanto-decoy-tool"

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="gvidanto lookup ")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.project = self.tmp / "project dir"
        self.project.mkdir()
        self.tools = self.tmp / "real tools"
        self.tools.mkdir()
        previous = os.getcwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(self.project)

    def _program(self, directory: Path) -> Path:
        if os.name == "nt":
            path = directory / (self.NAME + ".cmd")
            path.write_text("@echo off\r\necho decoy\r\n", encoding="ascii")
        else:
            path = directory / self.NAME
            path.write_text("#!/bin/sh\necho decoy\n", encoding="ascii")
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path

    def test_current_directory_is_never_searched(self) -> None:
        self._program(self.project)
        for path in ("", ".", os.pathsep.join(["", ".", "relative dir"]), str(self.project)):
            with self.subTest(path=path):
                self.assertIsNone(proc.which(self.NAME, path=path))

    def test_decoy_in_the_current_directory_is_not_started(self) -> None:
        self._program(self.project)
        with self.assertRaises(errors.ToolMissing):
            proc.run([self.NAME])

    def test_the_working_directory_of_a_call_is_not_searched_either(self) -> None:
        self._program(self.tools)
        os.chdir(self.tmp)
        found = proc.which(self.NAME, path=str(self.tools))
        self.assertIsNotNone(found)
        self.assertIsNone(proc.which(self.NAME, path=str(self.tools), avoid=(str(self.tools),)))

    def test_absolute_path_entry_is_used(self) -> None:
        program = self._program(self.tools)
        found = proc.which(self.NAME, path=os.pathsep.join([".", str(self.tools)]))
        self.assertIsNotNone(found)
        self.assertTrue(Path(found).samefile(program))

    def test_relative_program_path_is_refused(self) -> None:
        self._program(self.project)
        relative = os.path.join(".", self.NAME + (".cmd" if os.name == "nt" else ""))
        self.assertIsNone(proc.which(relative))
        with self.assertRaises(errors.ToolMissing):
            proc.run([relative])

    def test_search_directories_drops_empty_and_relative_entries(self) -> None:
        raw = os.pathsep.join(["", ".", "bin", str(self.tools), str(self.tools), str(self.project)])
        self.assertEqual(proc.search_directories(raw), [str(self.tools)])

    def test_only_paths_independent_of_the_current_directory_are_absolute(self) -> None:
        if os.name == "nt":
            table = {
                "C:\\tools": True,
                "c:/tools": True,
                "\\\\server\\share\\bin": True,
                "\\tools": False,
                "/usr/bin": False,
                "C:tools": False,
                "tools": False,
                ".": False,
                "": False,
            }
        else:
            table = {"/usr/bin": True, "usr/bin": False, ".": False, "": False}
        for path, expected in table.items():
            with self.subTest(path=path):
                self.assertEqual(proc.is_absolute(path), expected)

    @unittest.skipUnless(os.name == "nt", "drive letters exist on Windows only")
    def test_rooted_entries_without_a_drive_are_not_searched(self) -> None:
        self.assertEqual(proc.search_directories(os.pathsep.join(["\\tools", "C:x", "/usr/bin"])), [])

    def test_a_program_found_only_in_a_skipped_directory_is_explained(self) -> None:
        self._program(self.project)
        path = os.pathsep.join([str(self.project), str(self.tools)])
        self.assertIn("never searched", proc.why_missing(self.NAME, path=path))
        with unittest.mock.patch.dict(os.environ, {"PATH": path}):
            with self.assertRaises(errors.ToolMissing) as caught:
                proc.run([self.NAME])
        self.assertIn("never searched", caught.exception.message)
        self.assertIn("run from another directory", caught.exception.message)

    def test_a_program_that_exists_nowhere_gets_the_plain_message(self) -> None:
        path = os.pathsep.join([str(self.project), str(self.tools)])
        self.assertEqual(proc.why_missing(self.NAME, path=path), f"program not found on PATH: {self.NAME}")
        self.assertIn("absolute path", proc.why_missing(os.path.join("some dir", self.NAME), path=path))

    @unittest.skipUnless(os.name == "nt", "batch files exist on Windows only")
    def test_batch_file_gets_no_argument_the_command_interpreter_would_parse(self) -> None:
        self._program(self.tools)
        os.chdir(self.tmp)
        saved = os.environ.get("PATH", "")
        os.environ["PATH"] = str(self.tools) + os.pathsep + saved
        self.addCleanup(os.environ.__setitem__, "PATH", saved)
        self.assertEqual(proc.run([self.NAME, "--version"]).stdout.strip(), "decoy")
        for argument in ("a&calc", "x|y", "%PATH%", "two words", 'quote"d', "a^b"):
            with self.subTest(argument=argument):
                with self.assertRaises(errors.ToolMissing):
                    proc.run([self.NAME, argument])


class TimeoutTest(unittest.TestCase):
    def test_timeout_stops_helpers_that_keep_the_pipes_open(self) -> None:
        """A helper started by the child dies with it and cannot stretch the wait."""
        with tempfile.TemporaryDirectory(prefix="gvidanto timeout ") as name:
            beat = Path(name) / "heartbeat.txt"
            helper = (
                "import sys, time\n"
                "for _ in range(150):\n"
                "    open(sys.argv[1], 'a').write('x')\n"
                "    time.sleep(0.2)\n"
            )
            code = (
                "import subprocess, sys, time\n"
                "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]])\n"
                "time.sleep(60)\n"
            )
            started = time.monotonic()
            with self.assertRaises(errors.ToolTimeout):
                proc.run([sys.executable, "-c", code, helper, str(beat)], timeout=2.0)
            self.assertLess(time.monotonic() - started, 2.0 + proc.KILL_GRACE + 6.0)
            self.assertTrue(beat.exists(), "the helper never started")
            time.sleep(1.0)
            size = beat.stat().st_size
            time.sleep(1.0)
            self.assertEqual(beat.stat().st_size, size, "the helper process survived the timeout")

    def test_child_does_not_wait_on_standard_input(self) -> None:
        done = proc.run([sys.executable, "-c", "import sys; print(len(sys.stdin.read()))"], timeout=20.0)
        self.assertEqual(done.stdout.strip(), "0")

    def test_missing_working_directory_is_reported_as_such(self) -> None:
        with self.assertRaises(errors.ToolMissing) as caught:
            proc.run([sys.executable, "-c", "pass"], cwd=os.path.join(tempfile.gettempdir(), "gvidanto no such dir"))
        self.assertIn("working directory", caught.exception.message)


if __name__ == "__main__":
    unittest.main()
