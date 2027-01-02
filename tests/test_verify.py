"""Agreed local checks of one commit (P1-AC8; R-CHECK-1, R-CHECK-2, R-CHECK-3)."""

from __future__ import annotations

import json
import os
import platform
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from unittest import mock

import _support  # noqa: F401
from _support import FakeClock, real_git

from gvidanto import clock, errors, proc, verify
from gvidanto.proc import Completed

TOKEN = "ghp_" + "a" * 36
MASK = "[redacted]"
NO_CHECKS = "no local check was agreed for this phase, so nothing was run"

#: Stands for "the first commit" where ``None`` is a value under test.
DEFAULT = object()

#: Git settings that keep the user's and the machine's configuration out of a test.
ISOLATION = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}

#: What the module adds for every non-interactive child (``proc.base_env``).
NON_INTERACTIVE = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
    "GH_PROMPT_DISABLED": "1",
    "GH_NO_UPDATE_NOTIFIER": "1",
    "NO_COLOR": "1",
    "PYTHONIOENCODING": "utf-8",
    "PYTHONUTF8": "1",
}

#: Parent variables that must never reach a check, with made-up values.
CREDENTIALS = {
    "GH_TOKEN": "fake-value-01",
    "GITHUB_TOKEN": "fake-value-02",
    "GH_ENTERPRISE_TOKEN": "fake-value-03",
    "GITHUB_ENTERPRISE_TOKEN": "fake-value-04",
    "GIT_ASKPASS": "fake-value-05",
    "SSH_ASKPASS": "fake-value-06",
    "SSH_AUTH_SOCK": "fake-value-07",
    "GIT_CONFIG": "fake-value-08",
    "GIT_CONFIG_COUNT": "2",
    "GIT_CONFIG_KEY_0": "credential.helper",
    "GIT_CONFIG_VALUE_0": "fake-value-09",
    "GIT_CONFIG_KEY_12": "core.askPass",
    "GIT_CONFIG_VALUE_12": "fake-value-10",
    "GIT_CONFIG_PARAMETERS": "'credential.helper=fake-value-11'",
    "GIT_CONFIG_SYSTEM": "fake-value-12",
    "GIT_DIR": "fake-value-13",
    "GIT_WORK_TREE": "fake-value-14",
    "GIT_INDEX_FILE": "fake-value-15",
    "GIT_COMMON_DIR": "fake-value-16",
    "GIT_OBJECT_DIRECTORY": "fake-value-17",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES": "fake-value-18",
    "GIT_NAMESPACE": "fake-value-19",
    "GIT_SSH": "fake-value-30",
    "GIT_SSH_COMMAND": "fake-value-31",
    "GH_PAT": "fake-value-32",
    "GITHUB_PAT": "fake-value-33",
    "PAT": "fake-value-34",
    "NPM_TOKEN": "fake-value-35",
    "EXAMPLE_API_KEY": "fake-value-36",
    "EXAMPLE_APIKEY": "fake-value-37",
    "EXAMPLE_CLIENT_SECRET": "fake-value-38",
    "EXAMPLE_PASSWORD": "fake-value-39",
    "EXAMPLE_PASSWD": "fake-value-40",
    "EXAMPLE_CREDENTIALS": "fake-value-41",
    "EXAMPLE_PRIVATE_KEY": "fake-value-42",
}

#: Parent variables whose value is replaced for a check.
REPLACED = {
    "GH_CONFIG_DIR": "fake-value-20",
    "GIT_CONFIG_GLOBAL": "fake-value-21",
    "GIT_CONFIG_NOSYSTEM": "0",
    "GCM_INTERACTIVE": "always",
}

#: Parent variables that have nothing to do with credentials and stay.
ORDINARY = {
    "GVIDANTO_TEST_MARKER": "kept as it is",
    "LANG": "C.UTF-8",
    "EXAMPLE_PATH": "kept: a path is not a PAT",
    "EXAMPLE_PATTERN": "kept: neither is a pattern",
    "EXAMPLE_KEYBOARD": "kept: a key alone says nothing",
}

RECORD_KEYS = {
    "id", "title", "argv", "cwd", "sha", "exit_code", "timed_out", "output_pipe_open", "error", "duration_s",
    "started_at", "tools", "counts", "excerpt",
}

SAMPLE_TESTS = '''import unittest


class SampleTest(unittest.TestCase):
    def test_sum(self):
        self.assertEqual(1 + 1, 2)

    def test_text(self):
        self.assertEqual("report".upper(), "REPORT")

    @unittest.skip("needs the printer")
    def test_printer(self):
        self.fail("never runs")
'''

MORE_TESTS = '''import unittest


class MoreTest(unittest.TestCase):
    def test_wrong_total(self):
        self.assertEqual(2 + 2, 5)

    def test_broken_helper(self):
        raise RuntimeError("the helper is broken")
'''

PRINT_DATA = "import sys; sys.stdout.write(open('data.txt', encoding='utf-8').read())"
PRINT_VALUE = "import sys; sys.stdout.write(open('value.txt', encoding='utf-8').read())"
LIST_FILES = "import os; print(sorted(os.listdir('.')))"
TOUCH = "import sys; open(sys.argv[1], 'w').close()"
EXIT_3 = "import sys; print('before the failure'); sys.stderr.write('problem on stderr'); sys.exit(3)"
SLEEP = "import time; time.sleep(60)"
REPORT = """import json, os, sys
config = os.environ.get('GH_CONFIG_DIR', '')
seen = {
    'env': dict(os.environ),
    'cwd': os.getcwd(),
    'config_is_empty_directory': os.path.isdir(config) and os.listdir(config) == [],
}
with open(sys.argv[1], 'w', encoding='utf-8') as handle:
    json.dump(seen, handle)
"""


def python(code: str, *args: str) -> list[str]:
    """A check command: this interpreter with a small program."""
    return [sys.executable, "-c", code, *args]


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def rev(repo: Path, name: str) -> str:
    return real_git(repo, "rev-parse", "--verify", name).strip()


def tree_bytes(top: Path) -> dict[str, bytes]:
    """Every file below ``top`` except the repository data."""
    found: dict[str, bytes] = {}
    for path in sorted(top.rglob("*")):
        relative = path.relative_to(top)
        if path.is_file() and relative.parts[0] != ".git":
            found[relative.as_posix()] = path.read_bytes()
    return found


def project_state(repo: Path) -> dict[str, Any]:
    """Everything of a work tree that a check must leave alone."""
    return {
        "head": real_git(repo, "rev-parse", "HEAD"),
        "branch": real_git(repo, "symbolic-ref", "HEAD"),
        "refs": real_git(repo, "for-each-ref", "--format=%(refname) %(objectname)"),
        "worktrees": real_git(repo, "worktree", "list", "--porcelain"),
        "status": real_git(repo, "--no-optional-locks", "status", "--porcelain=v1", "-z", "--untracked-files=all"),
        "index": (repo / ".git" / "index").read_bytes(),
        "config": (repo / ".git" / "config").read_bytes(),
        "files": tree_bytes(repo),
    }


class Recorder:
    """The real runner; it records every call.

    The module's own Git calls arrive without an environment. They get the
    one this object saw when it was made, so that a test may fill the
    parent environment with hostile values afterwards.
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._own = proc.base_env()

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
        input: str | None = None,
    ) -> Completed:
        self.calls.append(
            {
                "argv": [str(part) for part in argv],
                "cwd": cwd,
                "env": None if env is None else dict(env),
                "timeout": timeout,
            }
        )
        return proc.run(argv, cwd=cwd, env=self._own if env is None else env, timeout=timeout, input=input)

    def runs_of(self, argv: Sequence[str]) -> list[dict[str, Any]]:
        return [call for call in self.calls if call["argv"] == list(argv)]


class Stopping(Recorder):
    """A runner that breaks off, as an interrupt would, when a given command starts."""

    def __init__(self, argv: Sequence[str]) -> None:
        super().__init__()
        self._argv = list(argv)

    def __call__(self, argv: Sequence[str], **options: Any) -> Completed:
        if [str(part) for part in argv] == self._argv:
            self.calls.append({"argv": self._argv, "cwd": options.get("cwd"), "env": None, "timeout": None})
            raise RuntimeError("stopped by the test")
        return super().__call__(argv, **options)


class StepTimer:
    """A monotonic timer for tests: every reading is ``step`` seconds after the one before."""

    def __init__(self, step: float = 0.5) -> None:
        self.now = 1000.0
        self.step = step

    def __call__(self) -> float:
        current = self.now
        self.now += self.step
        return current


def readings(*values: float) -> Callable[[], float]:
    """A timer that gives exactly these readings."""
    return iter(values).__next__


# -- counts ---------------------------------------------------------------------


class ParseCountsTest(unittest.TestCase):
    UNITTEST = (
        ("Ran 5 tests in 0.003s\n\nOK\n", {"passed": 5, "failed": 0, "skipped": 0}),
        ("Ran 1 test in 0.000s\n\nOK\n", {"passed": 1, "failed": 0, "skipped": 0}),
        ("Ran 5 tests in 0.003s\n\nOK (skipped=2)\n", {"passed": 3, "failed": 0, "skipped": 2}),
        (
            "Ran 5 tests in 0.010s\n\nFAILED (failures=1, errors=2, skipped=1)\n",
            {"passed": 1, "failed": 3, "skipped": 1},
        ),
        ("Ran 3 tests in 0.010s\n\nFAILED (errors=1)\n", {"passed": 2, "failed": 1, "skipped": 0}),
        ("Ran 3 tests in 0.010s\n\nFAILED (failures=3)\n", {"passed": 0, "failed": 3, "skipped": 0}),
        ("Ran 12 tests in 21.504s\n\nOK (skipped=12)\n", {"passed": 0, "failed": 0, "skipped": 12}),
        # An expected failure is neither a pass nor a failure; an unexpected success is a failure.
        ("Ran 4 tests in 0.100s\n\nOK (skipped=1, expected failures=1)\n", {"passed": 2, "failed": 0, "skipped": 1}),
        ("Ran 4 tests in 0.100s\n\nFAILED (unexpected successes=1)\n", {"passed": 3, "failed": 1, "skipped": 0}),
        ("Ran 0 tests in 0.000s\n\nNO TESTS RAN\n", {"passed": 0, "failed": 0, "skipped": 0}),
        # The summary of a real run comes after the test output and the separators.
        (
            "..s.F\n" + "=" * 70 + "\nFAIL: test_total (tests.test_report.ReportTest.test_total)\n" + "-" * 70
            + "\nTraceback (most recent call last):\nAssertionError: 4 != 5\n\n" + "-" * 70
            + "\nRan 5 tests in 0.004s\n\nFAILED (failures=1, skipped=1)\n",
            {"passed": 3, "failed": 1, "skipped": 1},
        ),
        ("Ran 3 tests in 0.100s\r\n\r\nOK\r\n", {"passed": 3, "failed": 0, "skipped": 0}),
    )

    PYTEST = (
        ("3 passed", {"passed": 3, "failed": 0, "skipped": 0}),
        ("3 passed, 1 failed, 2 skipped in 0.1s", {"passed": 3, "failed": 1, "skipped": 2}),
        ("1 failed", {"passed": 0, "failed": 1, "skipped": 0}),
        ("2 skipped in 0.10s", {"passed": 0, "failed": 0, "skipped": 2}),
        ("===== 1 failed, 3 passed, 2 skipped in 0.12s =====", {"passed": 3, "failed": 1, "skipped": 2}),
        ("============ 5 passed in 62.00s (0:01:02) ============", {"passed": 5, "failed": 0, "skipped": 0}),
        ("== 2 passed, 1 error in 0.50s ==", {"passed": 2, "failed": 1, "skipped": 0}),
        ("1 failed, 1 passed, 2 errors in 0.10s", {"passed": 1, "failed": 3, "skipped": 0}),
        ("1 passed, 3 warnings in 0.20s", {"passed": 1, "failed": 0, "skipped": 0}),
        ("5 passed, 2 deselected in 0.20s", {"passed": 5, "failed": 0, "skipped": 0}),
        ("1 passed, 1 xfailed, 1 xpassed in 0.10s", {"passed": 1, "failed": 0, "skipped": 0}),
        (
            "collected 4 items\n\ntests/test_report.py ..s.   [100%]\n\n===== 3 passed, 1 skipped in 0.03s =====\n",
            {"passed": 3, "failed": 0, "skipped": 1},
        ),
    )

    NO_SUMMARY = (
        "",
        "\n\n",
        "all good\n",
        "OK\n",
        "FAILED (failures=1)\n",
        "Ran 5 tests in 0.003s\n",
        "Ran five tests in 0.003s\n\nOK\n",
        "ran 5 tests in 0.003s\n\nok\n",
        "3 apples\n",
        "3 passed, 2 apples\n",
        "all 12 checks passed\n",
        "passed 3\n",
        "3 passed.\n",
        "3 passed in 1.5s and more\n",
        "the build has 3 passed stages\n",
        "4 deselected in 0.01s\n",
        "2 warnings in 0.01s\n",
        "passed\n",
        "exit code 0\n",
    )

    def test_unittest_summaries(self) -> None:
        for output, expected in self.UNITTEST:
            with self.subTest(output=output[-60:]):
                self.assertEqual(verify.parse_counts(output), expected)

    def test_pytest_summaries(self) -> None:
        for output, expected in self.PYTEST:
            with self.subTest(output=output[-60:]):
                self.assertEqual(verify.parse_counts(output), expected)

    def test_output_without_a_summary_gives_no_counts(self) -> None:
        for output in self.NO_SUMMARY:
            with self.subTest(output=output):
                self.assertIsNone(verify.parse_counts(output))

    def test_something_that_is_no_text_gives_no_counts(self) -> None:
        for output in (None, b"3 passed", 3, ["3 passed"]):
            with self.subTest(output=output):
                self.assertIsNone(verify.parse_counts(output))  # type: ignore[arg-type]

    def test_counts_have_exactly_three_whole_numbers(self) -> None:
        for output, _expected in self.UNITTEST + self.PYTEST:
            counts = verify.parse_counts(output)
            assert counts is not None
            with self.subTest(output=output[-60:]):
                self.assertEqual(sorted(counts), ["failed", "passed", "skipped"])
                for value in counts.values():
                    self.assertIs(type(value), int)
                    self.assertGreaterEqual(value, 0)


# -- environment ------------------------------------------------------------------


class ChildEnvTest(unittest.TestCase):
    def test_the_whole_environment_of_a_check(self) -> None:
        config_dir = Path("some dir") / "gh-config"
        parent = {"PATH": os.environ.get("PATH", ""), **CREDENTIALS, **REPLACED, **ORDINARY}
        with mock.patch.dict(os.environ, parent, clear=True):
            found = verify.child_env(config_dir)
        expected = {
            "PATH": parent["PATH"],
            **ORDINARY,
            **NON_INTERACTIVE,
            "GH_CONFIG_DIR": str(config_dir),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GCM_INTERACTIVE": "never",
        }
        self.assertEqual(found, expected)

    def test_no_credential_variable_survives(self) -> None:
        with mock.patch.dict(os.environ, {**CREDENTIALS, **REPLACED, **ORDINARY}):
            found = verify.child_env(Path("gh-config"))
        names = {name.upper() for name in found}
        for name in CREDENTIALS:
            with self.subTest(name=name):
                self.assertNotIn(name, names)
        for value in list(CREDENTIALS.values()) + [REPLACED["GH_CONFIG_DIR"], REPLACED["GIT_CONFIG_GLOBAL"]]:
            if value.startswith("fake-value-"):
                with self.subTest(value=value):
                    self.assertEqual([name for name, text in found.items() if value in text], [])
        self.assertEqual(found["GVIDANTO_TEST_MARKER"], "kept as it is")

    def test_the_spelling_of_a_name_does_not_matter(self) -> None:
        # Windows reads variable names without regard to case.
        with mock.patch.dict(os.environ, {"gh_token": "fake-value-01", "Git_AskPass": "fake-value-05"}):
            found = verify.child_env(Path("gh-config"))
        self.assertEqual({"GH_TOKEN", "GIT_ASKPASS"} & {name.upper() for name in found}, set())

    def test_the_parent_environment_is_not_changed(self) -> None:
        with mock.patch.dict(os.environ, {**CREDENTIALS, **REPLACED}):
            before = dict(os.environ)
            verify.child_env(Path("gh-config"))
            self.assertEqual(dict(os.environ), before)


# -- running ------------------------------------------------------------------------


class Shared:
    """The project of this module: three commits and a dirty work tree. The checks only ever read it."""

    base: Path
    project: Path
    first: str
    second: str
    third: str
    git_version: str


def setUpModule() -> None:
    isolation = mock.patch.dict(os.environ, ISOLATION)
    isolation.start()
    unittest.addModuleCleanup(isolation.stop)
    tmp = tempfile.TemporaryDirectory(prefix="gvidanto vf ")
    unittest.addModuleCleanup(tmp.cleanup)
    Shared.base = Path(tmp.name).resolve()
    project = Shared.project = Shared.base / "reports проект with space"
    project.mkdir()
    real_git(project, "init", "--quiet", "--initial-branch=main")
    write(project / "data.txt", "one · первый\n")
    write(project / "src" / "value.txt", "inner one\n")
    write(project / "tests" / "test_sample.py", SAMPLE_TESTS)
    real_git(project, "add", "-A")
    real_git(project, "commit", "--quiet", "-m", "first")
    Shared.first = rev(project, "HEAD")
    write(project / "data.txt", "two · второй\n")
    write(project / "only second.txt", "second\n")
    write(project / "tests" / "test_more.py", MORE_TESTS)
    real_git(project, "add", "-A")
    real_git(project, "commit", "--quiet", "-m", "second")
    Shared.second = rev(project, "HEAD")
    write(project / "data.txt", "three\n")
    real_git(project, "add", "-A")
    real_git(project, "commit", "--quiet", "-m", "third")
    Shared.third = rev(project, "HEAD")
    # Newer than every commit: changed files, a staged file and files Git does not know.
    write(project / "data.txt", "not committed\n")
    write(project / "src" / "value.txt", "inner, not committed\n")
    write(project / "staged.txt", "staged only\n")
    real_git(project, "add", "staged.txt")
    write(project / "untracked dir" / "note.txt", "unknown to Git\n")
    Shared.git_version = real_git(Shared.base, "--version").strip()


class VerifyCase(unittest.TestCase):
    """Every test gets its own work directory, runner and clock; the project is shared."""

    def setUp(self) -> None:
        self.base, self.project = Shared.base, Shared.project
        self.first, self.second, self.third = Shared.first, Shared.second, Shared.third
        self.git_version = Shared.git_version
        self.scratch = Path(tempfile.mkdtemp(prefix="t", dir=self.base))
        self.workdir = self.scratch / "work dir é"
        self.outside = self.scratch / "outside"
        self.outside.mkdir()
        self.runner = Recorder()
        self.clock = FakeClock()

    def run_checks(
        self,
        checks: Any,
        *,
        sha: Any = DEFAULT,
        agreed: Any = None,
        timer: Callable[[], float] | None = None,
    ) -> verify.Verification:
        return verify.run_checks(
            self.project,
            self.first if sha is DEFAULT else sha,
            checks,
            agreed=[check["argv"] for check in checks] if agreed is None else agreed,
            workdir=self.workdir,
            runner=self.runner,
            clock=self.clock,
            timer=StepTimer() if timer is None else timer,
        )

    def assert_nothing_ran(self) -> None:
        self.assertEqual(self.runner.calls, [])
        self.assertFalse(self.workdir.exists())

    def assert_nothing_left(self) -> None:
        self.assertTrue(self.workdir.is_dir())
        self.assertEqual(sorted(str(path) for path in self.workdir.rglob("*")), [])


class ExactCommitTest(VerifyCase):
    def checks(self) -> list[dict[str, Any]]:
        return [
            {"id": "data", "argv": python(PRINT_DATA)},
            {"id": "files", "argv": python(LIST_FILES)},
            {"id": "head", "argv": ["git", "rev-parse", "HEAD"]},
            {"id": "status", "argv": ["git", "status", "--porcelain", "--untracked-files=all"]},
        ]

    def test_a_check_sees_exactly_the_given_commit(self) -> None:
        expected = {
            self.first: ["one · первый", "['.git', 'data.txt', 'src', 'tests']"],
            self.second: ["two · второй", "['.git', 'data.txt', 'only second.txt', 'src', 'tests']"],
        }
        for sha, (data, files) in expected.items():
            with self.subTest(data=data):
                result = self.run_checks(self.checks(), sha=sha)
                self.assertEqual(
                    [record["excerpt"] for record in result.checks],
                    [data, files, sha, ""],
                )
                self.assertEqual([record["exit_code"] for record in result.checks], [0, 0, 0, 0])
                self.assertEqual([record["sha"] for record in result.checks], [sha] * 4)
                self.assertEqual((result.status, result.sha, result.ok), ("PASS", sha, True))
        # The oracle itself: the project is at a third commit, and its work tree holds none of the three.
        self.assertEqual(rev(self.project, "HEAD"), self.third)
        self.assertEqual(real_git(self.project, "show", "HEAD:data.txt"), "three\n")
        self.assertEqual((self.project / "data.txt").read_bytes(), b"not committed\n")

    def test_the_project_is_only_read(self) -> None:
        before = project_state(self.project)
        self.assertEqual(before["files"]["data.txt"], b"not committed\n")
        self.assertIn("untracked dir/note.txt", before["files"])
        result = self.run_checks([*self.checks(), {"id": "fails", "argv": python(EXIT_3)}], sha=self.second)
        self.assertEqual([record["exit_code"] for record in result.checks], [0, 0, 0, 0, 3])
        self.assertEqual(project_state(self.project), before)

    def test_a_check_runs_inside_the_work_directory_and_not_in_the_project(self) -> None:
        report = self.outside / "seen.json"
        result = self.run_checks([{"id": "where", "argv": python(REPORT, str(report))}])
        self.assertTrue(result.ok)
        cwd = Path(json.loads(report.read_text(encoding="utf-8"))["cwd"])
        self.assertEqual(cwd.name, "checkout")
        self.assertTrue(cwd.parent.name.startswith("verify-"), cwd.parent.name)
        self.assertEqual(os.path.normcase(cwd.parent.parent), os.path.normcase(self.workdir))
        self.assertNotEqual(os.path.normcase(cwd), os.path.normcase(self.project))
        self.assertFalse(cwd.parent.exists())

    def test_a_directory_of_the_commit_can_be_the_place_of_a_check(self) -> None:
        argv = python(PRINT_VALUE)
        places = ["src", "./src", "src/"]
        result = self.run_checks([{"id": f"value {cwd}", "argv": argv, "cwd": cwd} for cwd in places])
        self.assertEqual([record["cwd"] for record in result.checks], places)
        self.assertEqual([record["excerpt"] for record in result.checks], ["inner one"] * 3)
        used = [Path(call["cwd"]) for call in self.runner.runs_of(argv)]
        self.assertEqual([(place.name, place.parent.name) for place in used], [("src", "checkout")] * 3)


class RecordTest(VerifyCase):
    def test_the_record_of_a_check_is_complete(self) -> None:
        argv = python(PRINT_VALUE)
        result = self.run_checks([{"id": "value", "title": "Read the value", "argv": argv, "cwd": "src"}])
        record = {
            "id": "value",
            "title": "Read the value",
            "argv": argv,
            "cwd": "src",
            "sha": self.first,
            "exit_code": 0,
            "timed_out": False,
            "output_pipe_open": False,
            "error": None,
            "duration_s": 0.5,
            "started_at": "2030-01-01T00:00:00Z",
            "tools": {"python": sys.version.split()[0], "git": self.git_version, "platform": platform.platform()},
            "counts": None,
            "excerpt": "inner one",
        }
        self.assertEqual(set(record), RECORD_KEYS)
        self.assertEqual(result.checks, [record])
        self.assertEqual(
            result.to_dict(),
            {"status": "PASS", "ok": True, "sha": self.first, "reason": None, "checks": [record]},
        )
        self.assertTrue(self.git_version.startswith("git version "), self.git_version)
        json.dumps(result.to_dict())  # the record can be stored as it is

    def test_the_real_runner_clock_and_timer_are_the_defaults(self) -> None:
        argv = python(PRINT_DATA)
        result = verify.run_checks(
            self.project, self.first, [{"id": "data", "argv": argv}], agreed=[argv], workdir=self.workdir
        )
        (record,) = result.checks
        self.assertEqual((result.status, record["exit_code"], record["excerpt"]), ("PASS", 0, "one · первый"))
        self.assertTrue(clock.is_time(record["started_at"]), record["started_at"])
        self.assertIsInstance(record["duration_s"], float)
        self.assertGreaterEqual(record["duration_s"], 0.0)
        self.assert_nothing_left()

    def test_every_check_has_its_own_start_and_duration(self) -> None:
        checks = [
            {"id": "first", "argv": python("print('a')")},
            {"id": "second", "argv": python("print('b')")},
            {"id": "third", "argv": python("print('c')")},
        ]
        result = self.run_checks(checks, timer=readings(10.0, 10.5, 20.0, 23.25, 30.0, 30.0))
        self.assertEqual([record["id"] for record in result.checks], ["first", "second", "third"])
        self.assertEqual(
            [record["started_at"] for record in result.checks],
            ["2030-01-01T00:00:00Z", "2030-01-01T00:00:01Z", "2030-01-01T00:00:02Z"],
        )
        self.assertEqual([record["duration_s"] for record in result.checks], [0.5, 3.25, 0.0])
        self.assertEqual([record["excerpt"] for record in result.checks], ["a", "b", "c"])
        self.assertEqual([record["title"] for record in result.checks], ["", "", ""])
        self.assertEqual([record["cwd"] for record in result.checks], [".", ".", "."])

    def test_the_runner_gets_the_agreed_vector_and_the_time_limit(self) -> None:
        plain, limited, longest = python("print(1)"), python("print(2)"), python("print(3)")
        checks = [
            {"id": "plain", "argv": plain},
            {"id": "limited", "argv": limited, "timeout": 7},
            {"id": "longest", "argv": tuple(longest), "timeout": 3600},
        ]
        result = self.run_checks(checks, agreed=[tuple(plain), limited, longest])
        self.assertTrue(result.ok)
        self.assertEqual([record["argv"] for record in result.checks], [plain, limited, longest])
        for argv, timeout in ((plain, 600.0), (limited, 7.0), (longest, 3600.0)):
            with self.subTest(timeout=timeout):
                (call,) = self.runner.runs_of(argv)
                self.assertEqual(call["timeout"], timeout)

    def test_counts_come_from_a_real_test_run(self) -> None:
        argv = [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
        expected = {
            self.first: (0, {"passed": 2, "failed": 0, "skipped": 1}, "PASS", None),
            self.second: (1, {"passed": 2, "failed": 2, "skipped": 1}, "FAIL", "failed check(s): tests"),
        }
        for sha, (exit_code, counts, status, reason) in expected.items():
            with self.subTest(status=status):
                result = self.run_checks([{"id": "tests", "argv": argv}], sha=sha)
                (record,) = result.checks
                self.assertEqual((record["exit_code"], record["counts"]), (exit_code, counts))
                self.assertEqual((result.status, result.ok, result.reason), (status, status == "PASS", reason))
        self.assertIn("FAILED (failures=1, errors=1, skipped=1)", record["excerpt"])

    def test_the_excerpt_is_the_end_of_the_output_without_secrets(self) -> None:
        code = (
            "import sys\n"
            "token = 'ghp_' + 'a' * 36\n"
            "for number in range(1, 61):\n"
            "    print('line %d' % number + (' ' + token if number == 50 else ''))\n"
        )
        result = self.run_checks([{"id": "long", "argv": python(code)}])
        lines = [f"line {number}" for number in range(21, 61)]
        lines[29] = "line 50 " + MASK
        self.assertEqual(len(lines), 40)
        self.assertEqual(result.checks[0]["excerpt"], "\n".join(lines))
        self.assertNotIn(TOKEN, json.dumps(result.to_dict()))

    def test_the_excerpt_keeps_lines_has_a_size_limit_and_covers_both_streams(self) -> None:
        both = (
            "import sys\n"
            "token = 'ghp_' + 'a' * 36\n"
            "print('stdout says', token)\n"
            "sys.stderr.write('stderr says ' + token)\n"
            "sys.exit(2)\n"
        )
        result = self.run_checks(
            [
                {"id": "spaces", "argv": python("print('  indented  text'); print('last')")},
                {"id": "wide", "argv": python("print('y' * 3000 + 'x' * 5000)")},
                {"id": "both", "argv": python(both)},
            ]
        )
        spaces, wide, streams = result.checks
        self.assertEqual(spaces["excerpt"], "  indented  text\nlast")
        self.assertEqual(wide["excerpt"], "x" * 4000)
        self.assertEqual(streams["exit_code"], 2)
        self.assertIn("stdout says " + MASK, streams["excerpt"])
        self.assertIn("stderr says " + MASK, streams["excerpt"])
        self.assertNotIn(TOKEN, json.dumps(result.to_dict()))


class StatusTest(VerifyCase):
    def test_pass_needs_every_check_to_exit_with_zero(self) -> None:
        good, other = python("print('good')"), python("print('other')")
        result = self.run_checks([{"id": "good", "argv": good}, {"id": "other", "argv": other}])
        self.assertEqual((result.status, result.ok, result.reason), ("PASS", True, None))
        self.assertEqual([record["exit_code"] for record in result.checks], [0, 0])

    def test_one_failing_check_fails_the_commit(self) -> None:
        good, bad, other = python("print('good')"), python(EXIT_3), python("print('other')")
        for order in (("bad", "good", "other"), ("good", "other", "bad")):
            vectors = {"good": good, "bad": bad, "other": other}
            with self.subTest(order=order):
                result = self.run_checks([{"id": name, "argv": vectors[name]} for name in order])
                self.assertEqual((result.status, result.ok), ("FAIL", False))
                self.assertEqual(result.reason, "failed check(s): bad")
                self.assertEqual(
                    {record["id"]: record["exit_code"] for record in result.checks},
                    {"good": 0, "bad": 3, "other": 0},
                )
                self.assertEqual(result.to_dict()["ok"], False)
        record = next(record for record in result.checks if record["id"] == "bad")
        self.assertEqual((record["timed_out"], record["error"]), (False, None))
        self.assertIn("before the failure", record["excerpt"])
        self.assertIn("problem on stderr", record["excerpt"])

    def test_every_failing_check_is_named(self) -> None:
        result = self.run_checks(
            [
                {"id": "one", "argv": python("import sys; sys.exit(1)")},
                {"id": "two", "argv": python("print('fine')")},
                {"id": "three", "argv": python("import sys; sys.exit(4)")},
            ]
        )
        self.assertEqual((result.status, result.reason), ("FAIL", "failed check(s): one, three"))

    def test_no_checks_is_absent_with_a_reason_and_runs_nothing(self) -> None:
        for agreed in ([], [python("print(1)")]):
            with self.subTest(agreed=len(agreed)):
                result = self.run_checks([], agreed=agreed)
                self.assertEqual(
                    result.to_dict(),
                    {"status": "ABSENT", "ok": False, "sha": self.first, "reason": NO_CHECKS, "checks": []},
                )
                self.assertFalse(result.ok)
                self.assert_nothing_ran()

    def test_a_program_that_does_not_exist_is_a_recorded_failure(self) -> None:
        missing = ["gvidanto-test-no-such-program", "--version"]
        after = python("print('still runs')")
        result = self.run_checks([{"id": "missing", "argv": missing}, {"id": "after", "argv": after}])
        self.assertEqual((result.status, result.ok, result.reason), ("FAIL", False, "failed check(s): missing"))
        record = result.checks[0]
        self.assertEqual((record["exit_code"], record["timed_out"], record["counts"]), (None, False, None))
        self.assertIn("gvidanto-test-no-such-program", record["error"])
        self.assertEqual(record["excerpt"], record["error"])
        self.assertEqual(result.checks[1]["exit_code"], 0)
        self.assert_nothing_left()

    def test_a_directory_that_is_not_in_the_commit_is_a_recorded_failure(self) -> None:
        argv = python(TOUCH, str(self.outside / "marker.txt"))
        # "untracked dir" exists in the work tree of the project, "only second.txt" in a later commit.
        places = ["untracked dir", "missing", "data.txt", "src/deeper"]
        result = self.run_checks([{"id": f"in {cwd}", "argv": argv, "cwd": cwd} for cwd in places])
        self.assertEqual((result.status, result.ok), ("FAIL", False))
        self.assertEqual(
            result.reason, "failed check(s): in untracked dir, in missing, in data.txt, in src/deeper"
        )
        for cwd, record in zip(places, result.checks):
            with self.subTest(cwd=cwd):
                self.assertEqual((record["exit_code"], record["timed_out"], record["counts"]), (None, False, None))
                self.assertIn(cwd, record["error"])
                self.assertEqual(record["excerpt"], record["error"])
        self.assertEqual(self.runner.runs_of(argv), [])
        self.assertFalse((self.outside / "marker.txt").exists())
        self.assert_nothing_left()


class PermissionTest(VerifyCase):
    """A command the owner did not agree to stops everything before the first command."""

    def setUp(self) -> None:
        super().setUp()
        self.marker = self.outside / "marker.txt"
        self.allowed = python(TOUCH, str(self.marker))

    def refused(self, checks: list[dict[str, Any]], agreed: list[Any], names: list[str]) -> errors.NotPermitted:
        with self.assertRaises(errors.NotPermitted) as caught:
            self.run_checks(checks, agreed=agreed)
        self.assertEqual(caught.exception.detail, {"checks": names})
        self.assert_nothing_ran()
        self.assertFalse(self.marker.exists())
        return caught.exception

    def test_a_command_that_differs_from_the_agreed_one_is_refused(self) -> None:
        program, flag, code, path = self.allowed
        variants = (
            [*self.allowed, "extra"],
            [program, flag, code],
            [program, flag, path, code],
            [program, "-I", flag, code, path],
            [program, flag.upper(), code, path],
            [program, flag, code + " ", path],
            [program, flag, code, path + " "],
            ["python-of-somebody-else", flag, code, path],
            [" ".join(self.allowed)],
            [program],
        )
        for argv in variants:
            with self.subTest(argv=argv[:2] + argv[3:]):
                self.refused([{"id": "sneaky", "argv": argv}], [self.allowed], ["sneaky"])

    def test_nothing_is_agreed(self) -> None:
        self.refused([{"id": "only", "argv": self.allowed}], [], ["only"])

    def test_an_agreed_command_as_one_text_does_not_agree_to_its_parts(self) -> None:
        self.refused([{"id": "only", "argv": self.allowed}], [[" ".join(self.allowed)]], ["only"])
        self.refused([{"id": "only", "argv": self.allowed}], [self.allowed[:1], self.allowed[1:]], ["only"])

    def test_agreed_checks_do_not_run_either_when_another_one_is_refused(self) -> None:
        other = python("print('not agreed')")
        for checks in (
            [{"id": "agreed", "argv": self.allowed}, {"id": "sneaky", "argv": other}],
            [{"id": "sneaky", "argv": other}, {"id": "agreed", "argv": self.allowed}],
        ):
            with self.subTest(first=checks[0]["id"]):
                self.refused(checks, [self.allowed], ["sneaky"])
        self.refused(
            [{"id": "a", "argv": other}, {"id": "agreed", "argv": self.allowed}, {"id": "b", "argv": [*other, "x"]}],
            [self.allowed],
            ["a", "b"],
        )

    def test_the_refusal_names_the_command_without_a_secret(self) -> None:
        leaky = ["deploy-tool", "--password", TOKEN]
        problem = self.refused([{"id": "leaky", "argv": leaky}], [self.allowed], ["leaky"])
        self.assertIn("leaky", problem.message)
        self.assertIn("deploy-tool", problem.message)
        self.assertNotIn(TOKEN, problem.message)

    def test_the_agreed_command_runs(self) -> None:
        result = self.run_checks([{"id": "agreed", "argv": self.allowed}], agreed=[python("print(1)"), self.allowed])
        self.assertTrue(result.ok)
        self.assertTrue(self.marker.exists())
        self.assertEqual(len(self.runner.runs_of(self.allowed)), 1)


class RefusedInputTest(VerifyCase):
    """What cannot be run as given is refused whole, before a checkout exists."""

    def setUp(self) -> None:
        super().setUp()
        self.marker = self.outside / "marker.txt"
        self.argv = python(TOUCH, str(self.marker))

    def invalid(self, checks: Any, where: str) -> None:
        with self.assertRaises(errors.ValidationError) as caught:
            self.run_checks(checks, agreed=[self.argv])
        self.assertTrue(any(where in problem for problem in caught.exception.problems), caught.exception.problems)
        self.assert_nothing_ran()
        self.assertFalse(self.marker.exists())

    def test_a_directory_that_leaves_the_checkout_is_refused(self) -> None:
        elsewhere = str(self.outside)
        for cwd in (
            "..",
            "../",
            "../outside",
            "src/..",
            "src/../..",
            "src/../../outside",
            "src\\..\\..",
            "..\\outside",
            "./..",
            elsewhere,
            elsewhere.replace("\\", "/"),
            "/",
            "/tmp",
            "\\",
            "\\outside",
            "\\\\server\\share",
            "//server/share",
            "C:\\",
            "C:\\outside",
            "C:/outside",
            "C:outside",
            "C:",
            "",
            "src\0",
            5,
            None,
            ["src"],
        ):
            with self.subTest(cwd=cwd):
                self.invalid([{"id": "placed", "argv": self.argv, "cwd": cwd}], "checks[0].cwd")

    def test_only_a_full_commit_sha_is_accepted(self) -> None:
        for sha in (
            "HEAD",
            "main",
            "refs/heads/main",
            self.first[:7],
            self.first[:39],
            self.first + "0",
            self.first.upper(),
            self.first + "\n",
            " " + self.first,
            self.first + "^",
            self.first + "~1",
            "-" + self.first[1:],
            "g" * 40,
            "",
            None,
            int(self.first[:8], 16),
            self.first.encode("ascii"),
        ):
            for checks in ([{"id": "touch", "argv": self.argv}], []):
                with self.subTest(sha=sha, checks=len(checks)):
                    with self.assertRaises(errors.UsageError):
                        self.run_checks(checks, sha=sha)
                    self.assert_nothing_ran()
        self.assertFalse(self.marker.exists())

    def test_a_commit_that_does_not_exist_leaves_nothing_behind(self) -> None:
        for sha in ("0" * 39 + "1", "1" * 64):
            with self.subTest(length=len(sha)):
                with self.assertRaises(errors.GitError):
                    self.run_checks([{"id": "touch", "argv": self.argv}], sha=sha)
                self.assertEqual(self.runner.runs_of(self.argv), [])
                self.assert_nothing_left()
        self.assertFalse(self.marker.exists())

    def test_malformed_checks_are_refused(self) -> None:
        good = {"id": "good", "argv": self.argv}
        cases: tuple[tuple[Any, str], ...] = (
            ({"good": good}, "checks"),
            ("touch", "checks"),
            (None, "checks"),
            ([self.argv], "checks[0]"),
            ([good, "second"], "checks[1]"),
            ([{**good, "shell": True}], "checks[0]"),
            ([{**good, "env": {"GH_TOKEN": "x"}}], "checks[0]"),
            ([{"argv": self.argv}], "checks[0].id"),
            ([{"id": "", "argv": self.argv}], "checks[0].id"),
            ([{"id": "  ", "argv": self.argv}], "checks[0].id"),
            ([{"id": 5, "argv": self.argv}], "checks[0].id"),
            ([good, dict(good)], "checks[1].id"),
            ([{"id": "none"}], "checks[0].argv"),
            ([{"id": "empty", "argv": []}], "checks[0].argv"),
            ([{"id": "text", "argv": " ".join(self.argv)}], "checks[0].argv"),
            ([{"id": "number", "argv": [*self.argv, 5]}], "checks[0].argv"),
            ([{"id": "blank", "argv": ["  ", "x"]}], "checks[0].argv"),
            ([{**good, "title": 5}], "checks[0].title"),
            ([{**good, "timeout": 0}], "checks[0].timeout"),
            ([{**good, "timeout": -1}], "checks[0].timeout"),
            ([{**good, "timeout": 3601}], "checks[0].timeout"),
            ([{**good, "timeout": True}], "checks[0].timeout"),
            ([{**good, "timeout": 1.5}], "checks[0].timeout"),
            ([{**good, "timeout": "5"}], "checks[0].timeout"),
            ([{**good, "timeout": None}], "checks[0].timeout"),
            ([good, {"id": "late", "argv": self.argv, "timeout": 0}], "checks[1].timeout"),
        )
        for checks, where in cases:
            with self.subTest(where=where, checks=repr(checks)[:60]):
                self.invalid(checks, where)

    def test_every_problem_is_reported_at_once(self) -> None:
        checks = [{"id": "", "argv": [], "cwd": "..", "timeout": 0, "title": 5, "extra": 1}]
        with self.assertRaises(errors.ValidationError) as caught:
            self.run_checks(checks, agreed=[])
        joined = "\n".join(caught.exception.problems)
        for where in ("[0].id", "[0].argv", "[0].cwd", "[0].timeout", "[0].title", "extra"):
            with self.subTest(where=where):
                self.assertIn(where, joined)
        self.assert_nothing_ran()


class EnvironmentTest(VerifyCase):
    """R-CHECK-3: a check runs without the GitHub credentials of the session."""

    def test_a_real_child_sees_no_credential(self) -> None:
        report = self.outside / "seen.json"
        hostile = {**CREDENTIALS, **REPLACED, **ORDINARY}
        with mock.patch.dict(os.environ, hostile):
            result = self.run_checks([{"id": "environment", "argv": python(REPORT, str(report))}])
        self.assertTrue(result.ok, result.to_dict())
        seen = json.loads(report.read_text(encoding="utf-8"))
        env = {name.upper(): value for name, value in seen["env"].items()}
        for name in CREDENTIALS:
            with self.subTest(name=name):
                self.assertNotIn(name, env)
        self.assertEqual([name for name in env if name.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))], [])
        for value in sorted(set(CREDENTIALS.values()) | set(REPLACED.values())):
            if value.startswith("fake-value-"):
                with self.subTest(value=value):
                    self.assertEqual([name for name, text in env.items() if value in text], [])
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(env["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(env["GCM_INTERACTIVE"], "never")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["GH_PROMPT_DISABLED"], "1")
        self.assertEqual(env["GVIDANTO_TEST_MARKER"], "kept as it is")
        # The GitHub CLI is pointed at an empty directory of the run, which is gone afterwards.
        config = Path(env["GH_CONFIG_DIR"])
        self.assertTrue(seen["config_is_empty_directory"])
        self.assertEqual(os.path.normcase(config.parent.parent), os.path.normcase(self.workdir))
        self.assertNotEqual(os.path.normcase(config.parent), os.path.normcase(Path(seen["cwd"])))
        self.assertFalse(config.exists())
        self.assert_nothing_left()

    def test_the_environment_of_the_parent_is_left_as_it_was(self) -> None:
        with mock.patch.dict(os.environ, {**CREDENTIALS, **REPLACED}):
            before = dict(os.environ)
            self.run_checks([{"id": "quick", "argv": python("print(1)")}])
            self.assertEqual(dict(os.environ), before)

    def test_git_in_a_check_finds_no_credential_helper_of_the_user(self) -> None:
        config = self.outside / "user gitconfig"
        write(config, "[credential]\n\thelper = store\n[user]\n\tname = Leaky Name\n")
        checks = [
            {"id": "helper", "argv": ["git", "config", "--get", "credential.helper"]},
            {"id": "name", "argv": ["git", "config", "--get", "user.name"]},
            {"id": "global", "argv": ["git", "config", "--global", "--list"]},
        ]
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config), "GIT_CONFIG_NOSYSTEM": "0"}):
            # The oracle: without the module this configuration is in force.
            plain = proc.run(["git", "-C", str(self.project), "config", "--get", "credential.helper"])
            self.assertEqual(plain.stdout.strip(), "store")
            result = self.run_checks(checks)
        self.assertEqual([record["excerpt"] for record in result.checks], ["", "", ""])
        self.assertEqual([record["exit_code"] for record in result.checks][:2], [1, 1])


class CleanupTest(VerifyCase):
    """The temporary checkout never outlives the run."""

    def test_nothing_is_left_after_a_success(self) -> None:
        argv = python(TOUCH, "made by the check.txt")
        self.assertTrue(self.run_checks([{"id": "writes", "argv": argv}]).ok)
        self.assert_nothing_left()

    def test_nothing_is_left_after_a_failing_check(self) -> None:
        result = self.run_checks([{"id": "bad", "argv": python(EXIT_3)}])
        self.assertEqual(result.status, "FAIL")
        self.assert_nothing_left()

    def test_of_a_huge_output_only_the_end_is_masked_counted_and_kept(self) -> None:
        from gvidanto import proc as runner

        token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
        big = "a line of a log\n" * 300_000 + f"key {token[:9]}\x1b[0m{token[9:]}\nRan 7 tests in 1.0s\n\nOK\n"
        looked: list[int] = []
        real = verify.redact

        def masked(text: str) -> str:
            looked.append(len(text))
            return real(text)

        argv = python("pass")

        def run(command: Any, **options: Any) -> Any:
            if list(command) == argv:
                return runner.Completed(tuple(command), 0, big, "")
            return runner.run(command, **options)

        with mock.patch.object(verify, "redact", masked):
            result = verify.run_checks(self.project, self.first, [{"id": "log", "argv": argv}], agreed=[argv],
                                       workdir=self.workdir, runner=run)
        record = result.checks[0]
        self.assertEqual(record["counts"], {"passed": 7, "failed": 0, "skipped": 0})
        self.assertLessEqual(max(looked), verify.OUTPUT_END)
        self.assertIn("key [redacted]", record["excerpt"])

    def test_a_check_that_leaves_a_background_process_finished_and_is_recorded_so(self) -> None:
        """F27: its result is its exit code; the open output is a remark and no timeout."""
        code = ("import subprocess, sys\n"
                "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\nprint('done')\n")
        result = self.run_checks([{"id": "server", "argv": python(code), "timeout": 40}])
        record = result.checks[0]
        self.assertEqual((result.status, record["exit_code"], record["timed_out"], record["output_pipe_open"],
                          record["error"]), ("PASS", 0, False, True, None))
        self.assert_nothing_left()

    def test_nothing_is_left_after_a_timeout(self) -> None:
        slow, after = python(SLEEP), python("print('after the timeout')")
        result = self.run_checks(
            [{"id": "slow", "argv": slow, "timeout": 1}, {"id": "after", "argv": after}],
            timer=readings(5.0, 6.5, 7.0, 7.25),
        )
        self.assertEqual((result.status, result.ok, result.reason), ("FAIL", False, "failed check(s): slow"))
        record = result.checks[0]
        self.assertEqual((record["exit_code"], record["timed_out"], record["counts"]), (None, True, None))
        self.assertEqual(record["duration_s"], 1.5)
        self.assertIsInstance(record["error"], str)
        self.assertTrue(record["error"])
        self.assertEqual(record["excerpt"], record["error"])
        self.assertEqual(self.runner.runs_of(slow)[0]["timeout"], 1.0)
        self.assertEqual((result.checks[1]["exit_code"], result.checks[1]["excerpt"]), (0, "after the timeout"))
        self.assert_nothing_left()

    def test_nothing_is_left_when_the_run_is_broken_off(self) -> None:
        argv = python("print('never starts')")
        self.runner = Stopping(argv)
        with self.assertRaises(RuntimeError):
            self.run_checks([{"id": "before", "argv": python("print('before')")}, {"id": "stopped", "argv": argv}])
        self.assertEqual(len(self.runner.runs_of(argv)), 1)
        self.assert_nothing_left()

    def test_files_a_check_made_read_only_are_removed_too(self) -> None:
        code = "import os, stat; open('locked.txt', 'w').close(); os.chmod('locked.txt', stat.S_IREAD)"
        self.assertTrue(self.run_checks([{"id": "locks", "argv": python(code)}]).ok)
        self.assert_nothing_left()

    def test_an_existing_work_directory_keeps_what_it_held(self) -> None:
        write(self.workdir / "kept.txt", "kept\n")
        self.assertTrue(self.run_checks([{"id": "quick", "argv": python("print(1)")}]).ok)
        self.assertEqual(tree_bytes(self.workdir), {"kept.txt": b"kept\n"})
        self.assertEqual([path.name for path in self.workdir.iterdir()], ["kept.txt"])


if __name__ == "__main__":
    unittest.main()
