"""Running external programs without a shell.

Every external call in Gvidanto goes through :func:`run` (or a test double
with the same signature). Arguments are passed as a vector, so no value is
ever interpreted by a shell.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Mapping, Protocol, Sequence

from gvidanto.errors import ToolMissing, ToolTimeout

DEFAULT_TIMEOUT = 60.0

#: Variables that could carry a GitHub write credential into a child process.
CREDENTIAL_VARIABLES = (
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "GH_ENTERPRISE_TOKEN",
    "GITHUB_ENTERPRISE_TOKEN",
)


@dataclass(frozen=True)
class Completed:
    """Result of one external call."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class Runner(Protocol):
    """Signature shared by :func:`run` and its test doubles."""

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
        input: str | None = None,
    ) -> Completed: ...


def base_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment for non-interactive child processes.

    Prompts are disabled so that a missing credential fails fast instead of
    hanging, and Git is told not to take optional locks, which keeps
    read-only commands from touching the index.
    """
    env = dict(os.environ)
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
            "GH_PROMPT_DISABLED": "1",
            "GH_NO_UPDATE_NOTIFIER": "1",
            "NO_COLOR": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        }
    )
    if extra:
        env.update(extra)
    return env


def without_credentials(env: Mapping[str, str]) -> dict[str, str]:
    """Copy of ``env`` without variables that may hold a GitHub token."""
    return {key: value for key, value in env.items() if key.upper() not in CREDENTIAL_VARIABLES}


def which(name: str) -> str | None:
    """Full path of an executable, or ``None`` when it is not on PATH."""
    return shutil.which(name)


def run(
    argv: Sequence[str],
    *,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float | None = DEFAULT_TIMEOUT,
    input: str | None = None,
) -> Completed:
    """Run ``argv`` and capture UTF-8 output. Never uses a shell.

    Raises :class:`ToolMissing` when the program cannot be started and
    :class:`ToolTimeout` when it does not finish in time. A non-zero exit
    code is returned, not raised: the caller decides what it means.
    """
    args = [str(part) for part in argv]
    if not args:
        raise ToolMissing("empty command")
    resolved = shutil.which(args[0])
    if resolved is None and not os.path.isabs(args[0]):
        raise ToolMissing(f"program not found on PATH: {args[0]}")
    if resolved is not None:
        args[0] = resolved
    try:
        done = subprocess.run(
            args,
            cwd=cwd,
            env=dict(env) if env is not None else base_env(),
            input=input,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ToolMissing(f"program not found: {argv[0]}") from exc
    except NotADirectoryError as exc:
        raise ToolMissing(f"working directory does not exist: {cwd}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolTimeout(f"{argv[0]} did not finish within {timeout} seconds") from exc
    return Completed(tuple(str(part) for part in argv), done.returncode, done.stdout or "", done.stderr or "")
