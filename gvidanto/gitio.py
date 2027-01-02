"""Git access without a shell.

This module holds the read side. :meth:`Git.read` accepts only commands
that pass :func:`check_read_only`, which looks at the whole argument vector:
the subcommand, every option and the number of positional arguments. A
subcommand alone is not enough, because ``symbolic-ref HEAD <ref>`` moves
``HEAD``, ``log --output=<file>`` writes a file and
``ls-remote --upload-pack=<command>`` runs a program. Options are therefore
allowed one by one, and anything not listed is refused.

Commands run with optional locks disabled, which keeps even ``git status``
from refreshing the index.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping, Sequence

from gvidanto import proc
from gvidanto.errors import GitError, ReadOnlyViolation, ToolMissing, ToolTimeout


@dataclass(frozen=True)
class _Rule:
    """What one read-only command form may contain."""

    #: Options accepted as ``--name``, ``--name=value`` or ``-x``.
    options: frozenset[str]
    #: Largest number of positional arguments, ``None`` for no limit.
    max_positional: int | None = None
    #: Smallest number of positional arguments.
    min_positional: int = 0
    #: Whether ``-<digits>`` (as in ``log -5``) is accepted.
    numeric: bool = False
    #: Whether the first positional argument names a remote or a URL.
    remote_first: bool = False


def _rule(*options: str, **limits: object) -> _Rule:
    return _Rule(frozenset(options), **limits)  # type: ignore[arg-type]


# Output-only diff options. Nothing here writes a file or starts a program:
# ``--output``, ``--ext-diff`` and ``--textconv`` are deliberately absent.
_DIFF_OPTIONS = (
    "--name-only",
    "--name-status",
    "--stat",
    "--numstat",
    "--shortstat",
    "--raw",
    "--patch",
    "-p",
    "--no-patch",
    "-s",
    "--no-color",
    "--no-ext-diff",
    "--no-textconv",
    "--no-renames",
    "--find-renames",
    "-M",
    "--unified",
    "-U",
    "--full-index",
    "--binary",
    "--diff-filter",
    "-z",
)

_LOG_OPTIONS = (
    "--format",
    "--pretty",
    "--oneline",
    "--decorate",
    "--no-decorate",
    "--date",
    "--first-parent",
    "--reverse",
    "--merges",
    "--no-merges",
    "--ancestry-path",
    "--topo-order",
    "--max-count",
    "-n",
)

#: Read-only commands keyed by subcommand.
READ_ONLY_RULES: Mapping[str, _Rule] = {
    "cat-file": _rule("-e", "-t", "-s", "-p", max_positional=2, min_positional=1),
    # One path, answered by the exit code. ``--stdin`` is deliberately absent.
    "check-ignore": _rule("-q", "--quiet", max_positional=1, min_positional=1),
    "diff": _rule(
        *_DIFF_OPTIONS, "--quiet", "--exit-code", "--cached", "--staged", "--merge-base", "--ignore-submodules",
    ),
    "for-each-ref": _rule("--format", "--sort", "--count", "--points-at", "--merged", "--no-merged", "--contains"),
    "log": _rule(*_DIFF_OPTIONS, *_LOG_OPTIONS, "--follow", numeric=True),
    "ls-files": _rule(
        "-z", "--cached", "--others", "--modified", "--deleted", "--stage", "--exclude-standard", "--full-name",
        "--error-unmatch", "--with-tree",
    ),
    "ls-remote": _rule(
        "--heads", "--branches", "--tags", "--refs", "--quiet", "-q", "--exit-code", "--symref", "--get-url",
        min_positional=1, remote_first=True,
    ),
    "ls-tree": _rule("-r", "-t", "-d", "-z", "-l", "--long", "--name-only", "--name-status", "--full-name", "--full-tree"),
    "merge-base": _rule("--is-ancestor", "--all", min_positional=2),
    "rev-list": _rule(
        "--count", "--max-count", "-n", "--first-parent", "--left-right", "--merges", "--no-merges",
        "--ancestry-path", "--reverse", "--topo-order", "--parents", "--max-parents",
        min_positional=1, numeric=True,
    ),
    "rev-parse": _rule(
        "--show-toplevel", "--show-prefix", "--verify", "--quiet", "-q", "--git-dir", "--git-common-dir",
        "--absolute-git-dir", "--is-inside-work-tree", "--is-bare-repository", "--abbrev-ref", "--short",
        "--symbolic-full-name",
    ),
    "show": _rule(*_DIFF_OPTIONS, "--format", "--pretty", "--oneline", "--decorate", "--no-decorate", "--date"),
    "status": _rule(
        "--porcelain", "-z", "--untracked-files", "--branch", "-b", "--short", "-s", "--ignored", "--no-renames",
        "--ahead-behind", "--no-ahead-behind",
    ),
    # Exactly one name: a second positional argument would move the ref.
    "symbolic-ref": _rule("--quiet", "-q", "--short", "--no-recurse", max_positional=1, min_positional=1),
    "version": _rule(max_positional=0),
}

#: ``git <subcommand> <mode>`` forms that are read-only although the
#: subcommand as a whole is not. The rule covers what follows the mode.
READ_ONLY_PAIR_RULES: Mapping[tuple[str, str], _Rule] = {
    ("branch", "--show-current"): _rule(max_positional=0),
    ("config", "--get"): _rule("--local", "--null", "-z", max_positional=1, min_positional=1),
    ("remote", "get-url"): _rule("--push", "--all", max_positional=1, min_positional=1, remote_first=True),
    ("worktree", "list"): _rule("--porcelain", "-z", max_positional=0),
}

#: Kept for callers that only need the names.
READ_ONLY_SUBCOMMANDS = frozenset(READ_ONLY_RULES)
READ_ONLY_PAIRS = frozenset(READ_ONLY_PAIR_RULES)

#: Subcommands whose output may contain a patch. They always run with
#: external diff drivers and text conversion filters switched off, because
#: those are programs named in the local configuration.
_PATCH_SUBCOMMANDS = frozenset({"diff", "log", "show"})

_GLUED_VALUE = re.compile(r"^(-[A-Za-z])\d+%?$")
_DIGITS = re.compile(r"^-\d+$")
_TRANSPORT_HELPER = re.compile(r"^[A-Za-z0-9+.-]+::")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_BRANCH_FORBIDDEN = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")


def _violation(args: Sequence[str], rule: _Rule, rest: Sequence[str]) -> str | None:
    positional: list[str] = []
    options_ended = False
    for arg in rest:
        if not isinstance(arg, str) or _CONTROL.search(arg):
            return "an argument contains a control character"
        if options_ended or not arg.startswith("-") or arg == "-":
            positional.append(arg)
            continue
        if arg in ("--", "--end-of-options"):
            options_ended = True
            continue
        name = arg.split("=", 1)[0]
        if name in rule.options:
            continue
        glued = _GLUED_VALUE.match(arg)
        if glued and glued.group(1) in rule.options:
            continue
        if rule.numeric and _DIGITS.match(arg):
            continue
        return f"option {name} is not on the read-only list for git {args[0]}"
    if len(positional) < rule.min_positional:
        return f"git {args[0]} needs at least {rule.min_positional} argument(s) to be a read"
    if rule.max_positional is not None and len(positional) > rule.max_positional:
        return f"git {args[0]} with {len(positional)} argument(s) is not a read"
    if rule.remote_first and positional and _TRANSPORT_HELPER.match(positional[0]):
        return "a transport helper address can run a program"
    return None


def check_read_only(args: Sequence[str]) -> str | None:
    """Why ``git <args>`` is not a read-only command, or ``None`` when it is."""
    if not args:
        return "empty command"
    if not all(isinstance(arg, str) for arg in args):
        return "arguments must be strings"
    if len(args) >= 2 and (args[0], args[1]) in READ_ONLY_PAIR_RULES:
        return _violation(args, READ_ONLY_PAIR_RULES[(args[0], args[1])], args[2:])
    rule = READ_ONLY_RULES.get(args[0])
    if rule is None:
        return f"git {args[0]} is not on the read-only list"
    return _violation(args, rule, args[1:])


def is_read_only(args: Sequence[str]) -> bool:
    """Whether ``git <args>`` is on the read-only list, options included."""
    return check_read_only(args) is None


def is_branch_name(name: str) -> bool:
    """Whether ``name`` is a well-formed branch name (``git check-ref-format``).

    A value that fails this test is never put into a REST path or handed to
    Git as a ref.
    """
    if not isinstance(name, str) or not name or len(name) > 255:
        return False
    if name.startswith(("-", "/", ".")) or name.endswith(("/", ".", ".lock")):
        return False
    if name == "@" or ".." in name or "//" in name or "@{" in name:
        return False
    if _BRANCH_FORBIDDEN.search(name):
        return False
    return all(part and not part.startswith(".") and not part.endswith(".lock") for part in name.split("/"))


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
        command = list(args)
        if command and command[0] in _PATCH_SUBCOMMANDS:
            command[1:1] = ["--no-ext-diff", "--no-textconv"]
        return [
            self._executable,
            "-C",
            self.directory,
            "--no-optional-locks",
            "-c",
            "core.quotepath=false",
            *command,
        ]

    def read_raw(self, args: Sequence[str]) -> proc.Completed:
        """Run a read-only command and return the raw result."""
        problem = check_read_only(args)
        if problem is not None:
            shown = " ".join(str(arg) for arg in args)
            raise ReadOnlyViolation(f"not a read-only git command: git {shown} ({problem})")
        return self._runner(self._argv(args), env=self._env, timeout=self._timeout)

    def read_bytes(self, args: Sequence[str]) -> bytes:
        """Run a read-only command and return its output byte for byte.

        A non-zero exit is a :class:`GitError`. This is for the content of a
        file: text mode would rewrite its line ends.
        """
        problem = check_read_only(args)
        if problem is not None:
            shown = " ".join(str(arg) for arg in args)
            raise ReadOnlyViolation(f"not a read-only git command: git {shown} ({problem})")
        done = proc.run_bytes(self._argv(args), env=self._env, timeout=self._timeout)
        if not done.ok:
            reason = done.stderr.strip().splitlines()
            raise GitError(f"git {args[0]} failed: " + (reason[0] if reason else f"exit code {done.returncode}"))
        return done.stdout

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

    def push_urls(self, remote: str = "origin") -> list[str]:
        """Every URL a push to ``remote`` goes to, after rewriting; empty when there is none."""
        done = self.read_raw(["remote", "get-url", "--push", "--all", remote])
        return [line.strip() for line in done.stdout.splitlines() if line.strip()] if done.ok else []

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

    def remote_default_branch(self, remote: str = "origin") -> str | None:
        """The branch the remote's ``HEAD`` names, read with ``ls-remote --symref`` (no fetch).

        ``None`` when the remote cannot be reached or names no branch. A clone
        does not always record ``refs/remotes/origin/HEAD``; the remote itself
        still says which branch is its default.
        """
        try:
            done = self.read_raw(["ls-remote", "--symref", remote, "HEAD"])
        except ToolTimeout:
            return None  # a remote that hangs has not answered either
        if not done.ok:
            return None
        prefix = "ref: refs/heads/"
        for line in done.stdout.splitlines():
            head, _, name = line.partition("\t")
            if name.strip() == "HEAD" and head.startswith(prefix):
                branch = head[len(prefix):].strip()
                return branch if is_branch_name(branch) else None
        return None

    def remote_branch_sha(self, branch: str, remote: str = "origin") -> str | None:
        """SHA of a branch on the remote, read with ``ls-remote`` (no fetch)."""
        if not is_branch_name(branch):
            raise GitError(f"not a valid branch name: {branch!r}")
        done = self.read_raw(["ls-remote", "--heads", remote, f"refs/heads/{branch}"])
        if not done.ok:
            reason = (done.stderr or "").strip().splitlines()
            raise GitError("git ls-remote failed: " + (reason[0] if reason else "unknown error"))
        for line in done.stdout.splitlines():
            sha, _, ref = line.partition("\t")
            if ref.strip() == f"refs/heads/{branch}":
                return sha.strip()
        return None
