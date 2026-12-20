"""Git access without a shell.

This module holds the read side. :meth:`Git.read` accepts only subcommands
from a fixed read-only list, so a diagnostic cannot change a repository by
mistake. Commands run with optional locks disabled, which keeps even
``git status`` from refreshing the index.
"""

from __future__ import annotations

from typing import Mapping, Sequence

from gvidanto import proc
from gvidanto.errors import GitError, ReadOnlyViolation, ToolMissing

#: Subcommands that never change the repository or the remote.
READ_ONLY_SUBCOMMANDS = frozenset(
    {
        "cat-file",
        "diff",
        "for-each-ref",
        "log",
        "ls-files",
        "ls-remote",
        "ls-tree",
        "merge-base",
        "rev-list",
        "rev-parse",
        "show",
        "status",
        "symbolic-ref",
        "version",
    }
)

#: ``git <subcommand> <first argument>`` pairs that are read-only although
#: the subcommand as a whole is not.
READ_ONLY_PAIRS = frozenset(
    {
        ("config", "--get"),
        ("remote", "get-url"),
        ("worktree", "list"),
        ("branch", "--show-current"),
    }
)


def is_read_only(args: Sequence[str]) -> bool:
    """Whether ``git <args>`` is on the read-only list."""
    if not args:
        return False
    if args[0] in READ_ONLY_SUBCOMMANDS:
        return True
    return len(args) >= 2 and (args[0], args[1]) in READ_ONLY_PAIRS


class Git:
    """Git commands for one directory."""

    def __init__(
        self,
        directory: str,
        *,
        runner: proc.Runner = proc.run,
        executable: str = "git",
        timeout: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.directory = str(directory)
        self._runner = runner
        self._executable = executable
        self._timeout = timeout
        self._env = env

    def _argv(self, args: Sequence[str]) -> list[str]:
        return [
            self._executable,
            "-C",
            self.directory,
            "--no-optional-locks",
            "-c",
            "core.quotepath=false",
            *args,
        ]

    def read_raw(self, args: Sequence[str]) -> proc.Completed:
        """Run a read-only command and return the raw result."""
        if not is_read_only(args):
            raise ReadOnlyViolation("not a read-only git command: git " + " ".join(args))
        return self._runner(self._argv(args), env=self._env, timeout=self._timeout)

    def read(self, args: Sequence[str]) -> str:
        """Run a read-only command; a non-zero exit is a :class:`GitError`."""
        done = self.read_raw(args)
        if not done.ok:
            reason = (done.stderr or done.stdout).strip().splitlines()
            raise GitError("git " + " ".join(args) + " failed: " + (reason[0] if reason else "unknown error"))
        return done.stdout

    # -- convenience -------------------------------------------------------

    def version(self) -> str:
        try:
            done = self._runner([self._executable, "--version"], env=self._env, timeout=self._timeout)
        except ToolMissing:
            raise
        if not done.ok:
            raise GitError("git --version failed")
        return done.stdout.strip()

    def toplevel(self) -> str | None:
        """Root of the work tree, or ``None`` outside a repository."""
        done = self.read_raw(["rev-parse", "--show-toplevel"])
        if not done.ok:
            return None
        return done.stdout.strip() or None

    def head_sha(self) -> str | None:
        done = self.read_raw(["rev-parse", "--verify", "--quiet", "HEAD"])
        return done.stdout.strip() if done.ok and done.stdout.strip() else None

    def current_branch(self) -> str | None:
        done = self.read_raw(["symbolic-ref", "--quiet", "--short", "HEAD"])
        return done.stdout.strip() if done.ok and done.stdout.strip() else None

    def remote_url(self, remote: str = "origin") -> str | None:
        done = self.read_raw(["remote", "get-url", remote])
        return done.stdout.strip() if done.ok and done.stdout.strip() else None

    def dirty_paths(self) -> list[str]:
        """Paths with uncommitted changes or untracked files."""
        out = self.read(["status", "--porcelain=v1", "-z", "--untracked-files=normal"])
        entries = out.split("\0")
        found: list[str] = []
        index = 0
        while index < len(entries):
            entry = entries[index]
            index += 1
            if len(entry) < 4:
                continue
            found.append(entry[3:])
            if entry[0] in "RC":
                index += 1  # a rename or copy is followed by its source path
        return found

    def remote_branch_sha(self, branch: str, remote: str = "origin") -> str | None:
        """SHA of a branch on the remote, read with ``ls-remote`` (no fetch)."""
        done = self.read_raw(["ls-remote", "--heads", remote, f"refs/heads/{branch}"])
        if not done.ok:
            reason = (done.stderr or "").strip().splitlines()
            raise GitError("git ls-remote failed: " + (reason[0] if reason else "unknown error"))
        for line in done.stdout.splitlines():
            sha, _, ref = line.partition("\t")
            if ref.strip() == f"refs/heads/{branch}":
                return sha.strip()
        return None
