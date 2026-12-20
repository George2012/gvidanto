"""Starting external programs without a shell (P0-AC6, P0-AC8)."""

from __future__ import annotations

import sys
import tempfile
import unittest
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

    def test_without_credentials_removes_tokens_only(self) -> None:
        env = {"GH_TOKEN": "a", "GITHUB_TOKEN": "b", "gh_enterprise_token": "c", "PATH": "/bin", "HOME": "/h"}
        self.assertEqual(proc.without_credentials(env), {"PATH": "/bin", "HOME": "/h"})


if __name__ == "__main__":
    unittest.main()
