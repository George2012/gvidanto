"""Running the agreed local checks for one commit.

A check is a fact only when the module ran it itself: the command comes
from the list the owner agreed to, it runs in a fresh copy of exactly the
commit under test, and the result is recorded with everything needed to
audit it (R-CHECK-1). What an agent says about its own tests is never
recorded here (R-CHECK-2).

The child process gets an environment without the GitHub credentials of the
session (R-CHECK-3). That removes what an environment can remove; a secret
kept in the keyring of the operating system stays reachable for a program
that asks for it by name.
"""

from __future__ import annotations

import os
import platform
import re
import shlex
import time
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Callable, Iterable, Sequence

from gvidanto import proc, quarantine, workspace
from gvidanto.clock import Clock, utc_now
from gvidanto.errors import (
    GitError,
    NotPermitted,
    ProjectError,
    ToolMissing,
    ToolTimeout,
    UsageError,
    ValidationError,
)
from gvidanto.gitio import Git
from gvidanto.paths import is_inside
from gvidanto.textutil import ending, fingerprint, normalize_output, redact, tail

STATUS_PASS = "PASS"
STATUS_FAIL = "FAIL"
STATUS_ABSENT = "ABSENT"

DEFAULT_CHECK_TIMEOUT = 600
MAX_CHECK_TIMEOUT = 3600
NO_CHECKS_REASON = "no local check was agreed for this phase, so nothing was run"

#: How much of the end of an output, in characters, is looked at. The record keeps far less.
OUTPUT_END = 1024 * 1024

#: How often, and how long apart, the removal of the checkout is retried.
#: A process that was just stopped may hold a file for a moment.
REMOVE_ATTEMPTS = 20
REMOVE_PAUSE = 0.25

_CHECK_KEYS = frozenset({"id", "title", "argv", "cwd", "timeout"})

@dataclass(frozen=True)
class Verification:
    """What the checks of one commit showed."""

    status: str
    sha: str
    checks: list[dict[str, Any]]
    reason: str | None

    @property
    def ok(self) -> bool:
        """True only when checks ran and every one of them exited with 0."""
        return self.status == STATUS_PASS

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "ok": self.ok,
            "sha": self.sha,
            "reason": self.reason,
            "checks": [dict(check) for check in self.checks],
        }


def child_env(config_dir: Path) -> dict[str, str]:
    """Environment of a check: no token, no credential helper, no SSH agent.

    The user's and the system's Git configuration are switched off, because
    that is where a credential helper is named, and the GitHub CLI is
    pointed at an empty directory instead of its stored login.
    """
    return proc.reduced_env(
        {"GH_CONFIG_DIR": str(config_dir), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    )


# -- test counts ----------------------------------------------------------------

_UNITTEST_RAN = re.compile(r"^Ran (\d+) tests? in [0-9.]+s\s*$", re.MULTILINE)
_UNITTEST_RESULT = re.compile(r"^(OK|FAILED|NO TESTS RAN)(?: \(([^)]*)\))?\s*$", re.MULTILINE)
_PYTEST_LINE = re.compile(
    r"^=*\s*(?P<terms>\d+ [a-z]+(?:, \d+ [a-z]+)*|no tests ran)(?: in [0-9.]+s(?: \([0-9:]+\))?)?\s*=*$"
)
_PYTEST_WORDS = frozenset(
    {"passed", "failed", "skipped", "error", "errors", "xfailed", "xpassed", "deselected", "warning", "warnings",
     "rerun"}
)


def _unittest_counts(output: str) -> dict[str, int] | None:
    runs = list(_UNITTEST_RAN.finditer(output))
    if not runs:
        return None
    result = _UNITTEST_RESULT.search(output, runs[-1].end())
    if result is None:
        return None
    details: dict[str, int] = {}
    for item in (result.group(2) or "").split(","):
        name, equals, number = item.strip().partition("=")
        if equals and number.isdigit():
            details[name] = int(number)
    failed = details.get("failures", 0) + details.get("errors", 0) + details.get("unexpected successes", 0)
    skipped = details.get("skipped", 0)
    # An expected failure is neither a pass nor a failure.
    passed = int(runs[-1].group(1)) - failed - skipped - details.get("expected failures", 0)
    return {"passed": max(passed, 0), "failed": failed, "skipped": skipped}


def _pytest_counts(output: str) -> dict[str, int] | None:
    for line in reversed(output.splitlines()):
        match = _PYTEST_LINE.match(line.strip())
        if match is None:
            continue
        found: dict[str, int] = {}
        if match.group("terms") != "no tests ran":
            for term in match.group("terms").split(", "):
                number, _, word = term.partition(" ")
                found[word] = found.get(word, 0) + int(number)
            if not set(found) <= _PYTEST_WORDS or not set(found) & {"passed", "failed", "skipped", "error", "errors"}:
                continue
        return {
            "passed": found.get("passed", 0),
            "failed": found.get("failed", 0) + found.get("error", 0) + found.get("errors", 0),
            "skipped": found.get("skipped", 0),
        }
    return None


def parse_counts(output: str) -> dict[str, int] | None:
    """Passed, failed and skipped tests from a ``unittest`` or ``pytest`` summary.

    ``None`` when the output has no summary this function knows: a count is
    never guessed.
    """
    if not isinstance(output, str):
        return None
    counts = _unittest_counts(output)
    return counts if counts is not None else _pytest_counts(output)


# -- running ------------------------------------------------------------------------


def _relative_directory(value: str) -> bool:
    if not value or "\0" in value or value.startswith(("/", "\\")):
        return False
    if os.path.isabs(value) or PureWindowsPath(value).drive:
        return False
    return ".." not in re.split(r"[\\/]", value)


def _planned(checks: Sequence[Any], agreed: Iterable[Sequence[str]]) -> list[dict[str, Any]]:
    """Normalised checks; raises before anything runs when one is not usable."""
    problems: list[str] = []
    planned: list[dict[str, Any]] = []
    if not isinstance(checks, (list, tuple)):
        raise ValidationError("the checks must be a list", problems=["checks: expected a list"])
    for index, check in enumerate(checks):
        where = f"checks[{index}]"
        if not isinstance(check, dict):
            problems.append(f"{where}: expected an object")
            continue
        unknown = sorted(str(key) for key in set(check) - _CHECK_KEYS)
        if unknown:
            problems.append(f"{where}: unknown key(s) {', '.join(unknown)}")
        identifier, argv = check.get("id"), check.get("argv")
        title, cwd, timeout = check.get("title", ""), check.get("cwd", "."), check.get("timeout", DEFAULT_CHECK_TIMEOUT)
        if not isinstance(identifier, str) or not identifier.strip():
            problems.append(f"{where}.id: expected a non-empty text")
        elif any(item["id"] == identifier for item in planned):
            problems.append(f"{where}.id: {identifier!r} is used twice")
        if (
            not isinstance(argv, (list, tuple)) or not argv
            or not all(isinstance(part, str) for part in argv) or not argv[0].strip()
        ):
            problems.append(f"{where}.argv: expected a non-empty list of texts")
        if not isinstance(title, str):
            problems.append(f"{where}.title: expected a text")
        if not isinstance(cwd, str) or not _relative_directory(cwd):
            problems.append(f"{where}.cwd: expected a relative directory inside the checkout")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= MAX_CHECK_TIMEOUT:
            problems.append(f"{where}.timeout: expected a whole number of seconds from 1 to {MAX_CHECK_TIMEOUT}")
        planned.append({"id": identifier, "title": title, "argv": list(argv or ()), "cwd": cwd, "timeout": timeout})
    if problems:
        raise ValidationError("the checks cannot be run as given", problems=problems)
    permitted = [list(vector) for vector in agreed]
    refused = [check for check in planned if check["argv"] not in permitted]
    if refused:
        shown = "; ".join(f"{check['id']}: {shlex.join(check['argv'])}" for check in refused)
        raise NotPermitted(
            f"the owner has not agreed to run these commands: {redact(shown)}",
            detail={"checks": [check["id"] for check in refused]},
        )
    return planned


def _tools(repo: os.PathLike[str] | str, runner: proc.Runner) -> dict[str, str | None]:
    try:
        git_version: str | None = Git(str(repo), runner=runner).version()
    except (ToolMissing, ToolTimeout, GitError):
        git_version = None
    return {"python": platform.python_version(), "git": git_version, "platform": platform.platform()}


def _run_one(
    check: dict[str, Any],
    checkout: Path,
    sha: str,
    env: dict[str, str],
    tools: dict[str, str | None],
    runner: proc.Runner,
    clock: Clock,
    timer: Callable[[], float],
) -> dict[str, Any]:
    started_at = clock()
    begin = timer()
    exit_code: int | None = None
    timed_out = False
    output_open = False
    error: str | None = None
    output = ""
    directory = checkout / check["cwd"]
    if not directory.is_dir() or not is_inside(directory, checkout):
        error = f"the directory {check['cwd']!r} does not exist inside the commit"
    else:
        try:
            done = runner(check["argv"], cwd=str(directory), env=env, timeout=float(check["timeout"]))
        except ToolTimeout as exc:
            timed_out, error = True, exc.message
        except ToolMissing as exc:
            error = exc.message
        else:
            exit_code = done.returncode
            # The check finished; a process it left in the background was stopped. No time ran out.
            output_open = bool(getattr(done, "output_open", False))
            # An output can be a hundred megabytes. What is recorded is its end, and so is the summary that is
            # counted: only that is masked and read, from the start of a line.
            output = "\n".join(ending(part, OUTPUT_END) for part in (done.stdout, done.stderr) if part)
    return {
        "id": check["id"],
        "title": check["title"],
        "argv": list(check["argv"]),
        "cwd": check["cwd"],
        "sha": sha,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "output_pipe_open": output_open,
        "error": redact(error) if error is not None else None,
        "duration_s": round(timer() - begin, 3),
        "started_at": started_at,
        "tools": dict(tools),
        "counts": parse_counts(output) if exit_code is not None else None,
        "excerpt": tail(redact(output if exit_code is not None else (error or "")), lines=40, limit=4000),
    }


def failure_fingerprint(check: dict[str, Any]) -> str:
    """The identity of a failed check, the same on every head where it fails the same way.

    It is made of the check's id, whether it timed out, and its normalised
    error and output excerpt: test counts, summary and progress lines, commit
    hashes, times, durations and the paths of the temporary copy do not count
    (``textutil.normalize_output``); the failing tests and their messages do.
    """
    return fingerprint(
        "check",
        str(check.get("id")),
        "timeout" if check.get("timed_out") else "exit",
        normalize_output(str(check.get("error") or "")),
        normalize_output(str(check.get("excerpt") or "")),
    )


def failure_label(check: dict[str, Any]) -> str:
    """How a failed check is named in the history: its id and how it ended."""
    if check.get("timed_out"):
        how = "timed out"
    elif check.get("exit_code") is None:
        how = "could not run"
    else:
        how = f"exit code {check.get('exit_code')}"
    return f"check {check.get('id')}: {how}"


def remove(path: Path) -> str | None:
    """Delete the temporary directory; the reason when it cannot be deleted."""
    reason = "unknown error"
    for attempt in range(REMOVE_ATTEMPTS):
        if attempt:
            time.sleep(REMOVE_PAUSE)
        try:
            workspace.remove_tree(path)
        except OSError as exc:
            reason = str(exc)
        else:
            return None
    return reason


def run_checks(
    repo: os.PathLike[str] | str,
    sha: str,
    checks: Sequence[dict[str, Any]],
    *,
    agreed: Iterable[Sequence[str]],
    workdir: Path,
    runner: proc.Runner = proc.run,
    clock: Clock = utc_now,
    timer: Callable[[], float] = time.monotonic,
) -> Verification:
    """Run ``checks`` on exactly ``sha`` and record what happened.

    A command the owner did not agree to stops everything before the first
    command runs. A failing, missing or timed-out check is a recorded
    result, not an exception. The temporary copy is removed in every case.
    """
    if not workspace.is_commit_sha(sha):
        raise UsageError(f"sha must be a full commit SHA, not {sha!r}")
    planned = _planned(checks, agreed)
    if not planned:
        return Verification(STATUS_ABSENT, sha, [], NO_CHECKS_REASON)
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    temporary = quarantine.make("verify-", workdir)
    try:
        checkout = workspace.clean_checkout(repo, sha, temporary / "checkout", keep_git=True, runner=runner)
        config_dir = temporary / "gh-config"
        config_dir.mkdir()
        env = child_env(config_dir)
        tools = _tools(repo, runner)
        records = [_run_one(check, checkout, sha, env, tools, runner, clock, timer) for check in planned]
    except BaseException:
        if remove(temporary) is None:  # the first failure is the one to report
            quarantine.made(temporary)
        raise
    leftover = remove(temporary)
    if leftover is None:
        quarantine.made(temporary)
    if leftover is not None:
        raise ProjectError(f"the temporary checkout {temporary} could not be removed: {leftover}")
    failed = [record["id"] for record in records if record["exit_code"] != 0]
    if failed:
        return Verification(STATUS_FAIL, sha, records, "failed check(s): " + ", ".join(failed))
    return Verification(STATUS_PASS, sha, records, None)
