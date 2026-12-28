"""Shared helpers for the test suite.

Importing this module puts the repository root on ``sys.path``, so the suite
also works when it is started from another directory.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gvidanto import zones  # noqa: E402
from gvidanto.proc import Completed  # noqa: E402

# Times are shown in the zone of the computer: the suite expects the same texts wherever it runs. A child
# process reads the variable; Windows does not, so no test compares a time a child process showed.
zones.local = lambda: zones.UTC
os.environ["TZ"] = "UTC0"

# The suite never reads or writes the preferences of whoever runs it: every test, and every
# process a test starts, uses an empty private directory unless the test names another one.
if "GVIDANTO_CONFIG_HOME" not in os.environ:
    import atexit
    import shutil
    import tempfile

    _CONFIG_HOME = tempfile.mkdtemp(prefix="gvidanto-test-config-")
    os.environ["GVIDANTO_CONFIG_HOME"] = _CONFIG_HOME
    atexit.register(shutil.rmtree, _CONFIG_HOME, True)

LAUNCHER = ROOT / "scripts" / "gvidanto.py"
GIT_PREFIX_LENGTH = 6  # git -C <dir> --no-optional-locks -c core.quotepath=false


@dataclass(frozen=True)
class Call:
    argv: tuple[str, ...]
    cwd: str | None
    input: str | None
    env: Mapping[str, str] | None = None

    @property
    def program(self) -> str:
        return os.path.basename(self.argv[0]).lower().removesuffix(".exe")


@dataclass(frozen=True)
class Reply:
    returncode: int = 0
    stdout: str = ""
    stderr: str = ""


class FakeRunner:
    """Stand-in for ``gvidanto.proc.run`` that records every call."""

    def __init__(self) -> None:
        self.calls: list[Call] = []
        self._rules: list[tuple[Callable[[Sequence[str]], bool], Any]] = []

    def on(self, match: Callable[[Sequence[str]], bool], reply: Any) -> "FakeRunner":
        self._rules.append((match, reply))
        return self

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
        input: str | None = None,
    ) -> Completed:
        args = tuple(str(part) for part in argv)
        self.calls.append(Call(args, cwd, input, dict(env) if env is not None else None))
        for match, reply in self._rules:
            if match(args):
                result = reply(args) if callable(reply) else reply
                if isinstance(result, BaseException):
                    raise result
                return Completed(args, result.returncode, result.stdout, result.stderr)
        raise AssertionError(f"unexpected command: {list(args)}")

    def calls_to(self, program: str) -> list[Call]:
        return [call for call in self.calls if call.program == program]


def gh_reply(status: int, body: Any = None, headers: Mapping[str, str] | None = None, reason: str = "") -> Reply:
    """Output of ``gh api --include`` for the given HTTP response."""
    lines = [f"HTTP/2.0 {status} {reason or 'X'}"]
    all_headers = {"Content-Type": "application/json; charset=utf-8"}
    all_headers.update(headers or {})
    lines += [f"{name}: {value}\r" for name, value in all_headers.items()]
    lines.append("\r")
    text = "" if body is None else json.dumps(body)
    ok = 200 <= status < 300
    message = body.get("message", "") if isinstance(body, dict) else ""
    stderr = "" if ok else f"gh: {message or 'error'} (HTTP {status})\n"
    return Reply(0 if ok else 1, "\n".join(lines) + "\n" + text + "\n", stderr)


def gh_path(argv: Sequence[str]) -> str:
    """REST path of a ``gh api`` call, without the query string."""
    return argv[-1].split("?", 1)[0]


def gh_query(argv: Sequence[str]) -> dict[str, str]:
    from urllib.parse import parse_qsl

    _, _, query = argv[-1].partition("?")
    return dict(parse_qsl(query))


def gh_method(argv: Sequence[str]) -> str:
    return argv[argv.index("--method") + 1]


def is_gh_api(argv: Sequence[str]) -> bool:
    return os.path.basename(argv[0]).lower().removesuffix(".exe") == "gh" and len(argv) > 1 and argv[1] == "api"


def is_git(argv: Sequence[str]) -> bool:
    return os.path.basename(argv[0]).lower().removesuffix(".exe") == "git"


def git_args(argv: Sequence[str]) -> list[str]:
    """Arguments of a ``Git`` call after the fixed prefix."""
    if len(argv) >= GIT_PREFIX_LENGTH and argv[1] == "-C":
        return list(argv[GIT_PREFIX_LENGTH:])
    return list(argv[1:])


def route_gh(routes: Mapping[str, Any]) -> Callable[[Sequence[str]], Any]:
    """Reply function that picks the answer by REST path."""

    def reply(argv: Sequence[str]) -> Any:
        path = gh_path(argv)
        if path not in routes:
            return gh_reply(404, {"message": "Not Found"})
        answer = routes[path]
        return answer(argv) if callable(answer) else answer

    return reply


def real_git(directory: os.PathLike[str] | str, *args: str, input: str | None = None) -> str:
    """Run real Git in a test repository, isolated from the user's identity.

    ``input`` goes in as bytes, so that no line end is rewritten on the way.
    """
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "Test Author",
            "GIT_AUTHOR_EMAIL": "author@example.invalid",
            "GIT_COMMITTER_NAME": "Test Author",
            "GIT_COMMITTER_EMAIL": "author@example.invalid",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    place = Path(directory)
    # A bare repository is named with --git-dir: with safe.bareRepository=explicit,
    # which some environments set, Git refuses to find one from the directory.
    bare = (place / "HEAD").is_file() and (place / "objects").is_dir() and not (place / ".git").exists()
    where = [f"--git-dir={place}"] if bare else ["-C", str(place)]
    argv = ["git", *where, "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args]
    if input is not None:
        raw = subprocess.run(argv, input=input.encode("utf-8"), capture_output=True, env=env, check=False)
        if raw.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed: {raw.stderr.decode('utf-8', errors='replace')}")
        return raw.stdout.decode("utf-8")
    done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", env=env, check=False)
    if done.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {done.stderr}")
    return done.stdout


def run_launcher(*args: str, cwd: os.PathLike[str] | str | None = None, env: Mapping[str, str] | None = None,
                 launcher: os.PathLike[str] | str = LAUNCHER) -> subprocess.CompletedProcess[bytes]:
    """Start the real launcher in a child interpreter and return raw bytes."""
    return subprocess.run(
        [sys.executable, str(launcher), *args],
        cwd=str(cwd) if cwd is not None else None,
        env=dict(env) if env is not None else None,
        capture_output=True,
        check=False,
    )


class FakeClock:
    """A clock for tests: every call returns the next second."""

    def __init__(self, start: str = "2030-01-01T00:00:00Z", step: float = 1.0) -> None:
        from gvidanto import clock

        self._clock = clock
        self.now = start
        self.step = step

    def __call__(self) -> str:
        current = self.now
        self.now = self._clock.shifted(current, self.step)
        return current

    def advance(self, seconds: float) -> None:
        self.now = self._clock.shifted(self.now, seconds)
