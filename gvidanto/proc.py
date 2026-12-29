"""Running external programs without a shell.

Every external call in Gvidanto goes through :func:`run` (or a test double
with the same signature). Arguments are passed as a vector, so no value is
ever interpreted by a shell.
"""

from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
import threading
import time
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Protocol, Sequence

from gvidanto.errors import NetworkOff, ToolMissing, ToolTimeout
from gvidanto.textutil import redact

DEFAULT_TIMEOUT = 60.0

#: Seconds allowed for stopping a process tree after a timeout.
KILL_GRACE = 5.0

#: Seconds a cancelled process tree gets to end by itself before it is killed: a nested run of
#: Gvidanto, or a test runner, then ends the processes it started.
CANCEL_GRACE = 1.5

#: Seconds the output is still read after a command ended while a process it left in the background
#: keeps the pipe open. The command is finished then: this is no part of its time.
DRAIN_SECONDS = 2.0

#: How often a running command is looked at, in seconds. Its end is seen at once: the output ends with it.
WAIT_STEP = 0.1

#: Arguments that the Windows command interpreter reads literally.
_BATCH_SAFE = re.compile(r"^[A-Za-z0-9_./:=@+,\\-]*$")

#: Variables that could carry a GitHub write credential into a child process.
CREDENTIAL_VARIABLES = (
    "GH_TOKEN",
    "GITHUB_TOKEN",
    "GH_ENTERPRISE_TOKEN",
    "GITHUB_ENTERPRISE_TOKEN",
)

# Variables that point Git at another repository than the directory a command
# is run in. A session started from a Git hook or an alias has them set.
REPOSITORY_VARIABLES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
)


#: Set to ``1`` in the environment, it switches the network guard on (P4-AC7): no program that would
#: reach a network is started, and Git may use local paths only. ``acceptance`` sets it for its children.
OFFLINE_VARIABLE = "GVIDANTO_OFFLINE"
#: With the guard on, every refused attempt is appended to the file this variable names, one line each.
NETWORK_LOG_VARIABLE = "GVIDANTO_NETWORK_LOG"

#: Programs that exist to reach another machine.
NETWORK_PROGRAMS = frozenset({"gh", "curl", "wget", "ssh", "scp", "sftp", "ftp", "telnet", "nc", "ncat"})
#: Commands of Git that talk to a remote.
GIT_REMOTE_COMMANDS = frozenset({"fetch", "pull", "push", "clone", "ls-remote", "archive", "submodule"})
#: Options of Git before the command that take a value of their own.
_GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--exec-path"})
#: An argument that names a remote address.
REMOTE_ADDRESS = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|[A-Za-z0-9._-]+@[^/:\\]+:)", re.IGNORECASE)
#: Commands of Git that reach a remote they name, by its name or by an address (review round 1 of P4, F6).
GIT_NAMED_REMOTE_COMMANDS = frozenset({"fetch", "pull", "push", "ls-remote"})
#: Options of ``git remote add`` that take a value as the next argument.
_REMOTE_ADD_VALUE_OPTIONS = frozenset({"-t", "-m", "--track", "--master"})
#: Seconds allowed for reading the address of a named remote while the guard is on.
_REMOTE_LOOKUP_TIMEOUT = 15.0
_PROGRAM_SUFFIXES = (".exe", ".cmd", ".bat", ".com")


def _could_name_remote(part: str) -> bool:
    """Whether an argument could be the name of a remote. Git accepts far more than a pattern could
    list (``up/stream``, ``_up``, ``my@remote``, ``up+stream``, ``üp``; review round 5 of P4, F1), so
    every argument that is not an option is a candidate, and :func:`named_remote_attempt` looks up only
    the candidates Git knows as remotes.
    """
    return bool(part) and not part.startswith("-")


def offline() -> bool:
    """Whether the network guard is on for this process."""
    return os.environ.get(OFFLINE_VARIABLE) == "1"


def network_attempt(argv: Sequence[str]) -> str | None:
    """What in ``argv`` would reach a network, or ``None``.

    The GitHub CLI may only say its version. A command of Git that talks to
    a remote may name only a local path, and so may ``git remote add -f``,
    which fetches from the address it adds. A remote that is named (``origin``)
    is looked up by :func:`named_remote_attempt` while the guard is on, and
    Git is limited to local paths besides (``GIT_ALLOW_PROTOCOL=file``).
    """
    parts = [str(part) for part in argv]
    if not parts:
        return None
    program = os.path.basename(parts[0]).lower()
    for suffix in _PROGRAM_SUFFIXES:
        program = program.removesuffix(suffix)
    if program == "gh":
        return None if parts[1:] in (["--version"], ["version"]) else "the GitHub CLI"
    if program in NETWORK_PROGRAMS:
        return f"the network program {program}"
    if program != "git":
        return None
    _, command, rest = _git_split(parts)
    if command in GIT_REMOTE_COMMANDS:
        for part in rest:
            value = part.partition("=")[2] if part.startswith("--") else part
            if REMOTE_ADDRESS.match(value) and not value.lower().startswith("file://"):
                return f"git {command} with the remote address {redact(value)}"
    if command == "remote":
        url = _remote_add_fetch(rest)
        if url is not None and REMOTE_ADDRESS.match(url) and not url.lower().startswith("file://"):
            return f"git remote add --fetch with the remote address {redact(url)}"
    return None


def _remote_add_fetch(rest: Sequence[str]) -> str | None:
    """The address ``git remote add -f <name> <url>`` fetches from at once, or ``None`` (review round 4 of P4,
    F3). Options before the subcommand are skipped; ``-f`` may stand in a cluster of short options
    (``-ft main``), ``--no-fetch`` after it takes it back, and ``-t``/``-m`` take the next argument.
    """
    index = 0
    while index < len(rest) and rest[index].startswith("-"):
        index += 1
    if index >= len(rest) or rest[index] != "add":
        return None
    fetch = False
    positional: list[str] = []
    args = list(rest[index + 1:])
    position = 0
    while position < len(args):
        part = args[position]
        position += 1
        if part == "--":
            positional += args[position:]
            break
        if part in ("--fetch", "--no-fetch"):
            fetch = part == "--fetch"
        elif part in _REMOTE_ADD_VALUE_OPTIONS:
            position += 1
        elif part.startswith("--"):
            continue
        elif part.startswith("-") and len(part) > 1:
            for letter_index, letter in enumerate(part[1:], start=1):
                if letter == "f":
                    fetch = True
                elif letter in "tm":
                    if letter_index == len(part) - 1:
                        position += 1  # the value is the next argument
                    break
        else:
            positional.append(part)
    return positional[1] if fetch and len(positional) >= 2 else None


def _git_split(parts: Sequence[str]) -> tuple[list[str], str, list[str]]:
    """``git`` and its options before the command, the command, and what follows it."""
    rest = list(parts[1:])
    index = 0
    while index < len(rest) and rest[index].startswith("-"):
        index += 2 if rest[index] in _GIT_VALUE_OPTIONS else 1
    command = rest[index] if index < len(rest) else ""
    return [parts[0], *rest[:index]], command, rest[index + 1:]


def _named_remotes(command: str, rest: Sequence[str]) -> list[str]:
    """The names of remotes a Git command may reach: its positional names, ``--repo=``, else ``origin``.

    These are candidates only: :func:`named_remote_attempt` looks up those
    that Git knows as remotes, so a refspec or a branch is never looked up.
    The value of an option given as a separate argument (``--depth 1``) is
    taken for a name too, and then ``origin`` is not added; D-079 lists this
    among the forms left to ``GIT_ALLOW_PROTOCOL=file``.
    """
    names: list[str] = []
    positional = 0
    for part in rest:
        if part.startswith("--repo="):
            value = part.partition("=")[2]
            if _could_name_remote(value):
                names.append(value)
            continue
        if part.startswith("-"):
            continue
        positional += 1
        if _could_name_remote(part):
            names.append(part)
    # What Git reaches without a name, unless the branch names another remote. ``push --all`` pushes
    # every branch, not to every remote; ``fetch --all`` and ``pull --all`` are read as every remote.
    every = command in ("fetch", "pull") and "--all" in rest
    if not positional and not every and command in ("fetch", "pull", "push", "ls-remote"):
        names.append("origin")
    return list(dict.fromkeys(names))


def _remote_subcommand(rest: Sequence[str]) -> tuple[bool, list[str]]:
    """What ``git remote ...`` reaches: (every remote, for ``update``; the remotes that ``show``, ``prune``
    and ``set-head --auto`` contact). Options before the subcommand (``-v``) are skipped (review round 3
    of P4, F2). ``show -n``, ``set-head`` without ``--auto`` and the other subcommands stay local.
    """
    index = 0
    while index < len(rest) and rest[index].startswith("-"):
        index += 1
    if index >= len(rest):
        return False, []
    sub, args = rest[index], list(rest[index + 1:])
    if sub == "update":
        return True, []
    positional = [part for part in args if not part.startswith("-") and _could_name_remote(part)]
    if sub == "show" and "-n" not in args:
        return False, positional
    if sub == "prune" and "-n" not in args and "--dry-run" not in args:
        return False, positional
    if sub == "set-head" and ("-a" in args or "--auto" in args):
        return False, positional[:1]
    return False, []


def _archive_remotes(rest: Sequence[str]) -> list[str]:
    """The remotes ``git archive --remote=<name>`` (or ``--remote <name>``) reads from (review round 4 of P4)."""
    names: list[str] = []
    for index, part in enumerate(rest):
        if part.startswith("--remote="):
            value = part.partition("=")[2]
        elif part == "--remote" and index + 1 < len(rest):
            value = rest[index + 1]
        else:
            continue
        if _could_name_remote(value):
            names.append(value)
    return names


def named_remote_attempt(argv: Sequence[str], *, cwd: str | None = None,
                         env: Mapping[str, str] | None = None) -> str | None:
    """What a Git command reaches through a NAMED remote whose address is not a local path, or ``None``.

    The guard does not leave this to Git alone (``GIT_ALLOW_PROTOCOL``): Git
    would refuse the transport, but the attempt would not be recorded, and a
    scenario that swallows the failure would pass. The address is read with
    ``git remote get-url`` in the same repository and with the same options
    before the command, so ``insteadOf`` rewrites count: the push address for
    ``push``, the fetch address for the others (``fetch``, ``pull`` and
    ``ls-remote`` never use the push address). ``ls-remote`` without a name
    reaches ``origin``; ``remote update`` (also after ``-v``), ``fetch --all``
    and ``pull --all`` are checked against every remote of the repository;
    ``remote show``, ``remote prune`` and ``remote set-head --auto`` against
    the remotes they name, ``archive --remote`` against the remote it
    names. An argument is a name when ``git remote`` lists it or a key
    ``remote.<name>.url`` or ``remote.<name>.pushurl`` of the configuration
    names it (also outside a repository), whatever its spelling
    (``up/stream``, ``_up``, ``my@remote``, ``üp``) and whichever
    configuration defines it (the repository's, the user's, the system's or
    ``-c``), or when a file of the old forms (``remotes/<name>``,
    ``branches/<name>`` in the Git directory) defines it. A remote that
    ``remote get-url`` does not know is read from the configuration, every
    ``url`` and, for ``push``, every ``pushurl``, each passed through
    ``ls-remote --get-url`` so that ``insteadOf`` applies (``pushInsteadOf``
    does not); so are the addresses of the old files. Other arguments are
    not looked up. A group named on the
    command line, a path that ``insteadOf`` rewrites into an address, a
    ``host:path`` address without a user and the other forms D-079 lists are
    left to ``GIT_ALLOW_PROTOCOL=file``.
    """
    parts = [str(part) for part in argv]
    if not parts:
        return None
    program = os.path.basename(parts[0]).lower()
    for suffix in _PROGRAM_SUFFIXES:
        program = program.removesuffix(suffix)
    if program != "git":
        return None
    prefix, command, rest = _git_split(parts)
    update = False
    remote_names: list[str] | None = None
    if command == "remote":
        update, remote_names = _remote_subcommand(rest)
        if not update and not remote_names:
            return None
    elif command == "archive":
        # ``archive --remote=<name>`` reads from a remote; without ``--remote`` it is local.
        remote_names = _archive_remotes(rest)
        if not remote_names:
            return None
    elif command not in GIT_NAMED_REMOTE_COMMANDS or (command == "ls-remote" and "--get-url" in rest):
        return None
    git = which(parts[0], avoid=(cwd,))
    if git is None:
        return None
    if _is_batch_file(git) and not all(_BATCH_SAFE.match(part) for part in parts[1:]):
        # The command interpreter would read such an argument as syntax in a lookup too (review round 2
        # of P5, F1); ``run`` refuses the command right after the guard, so nothing is looked up.
        return None
    lookup_env = _guarded_env(dict(env) if env is not None else base_env())

    def lookup(*args: str) -> list[str] | None:
        """The lines Git prints for a lookup, ``[]`` when it answers with an error, ``None`` when it
        cannot be asked. A line keeps its spaces: Git accepts a remote name that starts with one."""
        if _is_batch_file(git) and not all(_BATCH_SAFE.match(arg) for arg in args):
            return None
        try:
            done = subprocess.run(
                [git, *prefix[1:], *args], cwd=cwd, env=lookup_env, stdin=subprocess.DEVNULL,
                capture_output=True, timeout=_REMOTE_LOOKUP_TIMEOUT, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if done.returncode != 0:
            return []
        # Split on line feeds only: ``splitlines`` would also split a name at U+2028 or U+0085, which Git
        # accepts in a name (review round 4 of P5, note 3).
        text = done.stdout.decode("utf-8", errors="replace")
        return [line.rstrip("\r") for line in text.split("\n") if line.strip()]

    if remote_names:
        names = list(remote_names)
    else:
        names = [] if update else _named_remotes(command, rest)
    # Every remote Git knows from any configuration, the repository's, the user's, the system's and
    # ``-c``. Only an argument named here, or by a file of the old forms, is looked up (review round 2
    # of P5, note 4): a refspec, a branch or a path costs no lookup and is never rewritten into a remote.
    listed = lookup("remote")
    # ``git remote`` needs a repository, but ``ls-remote`` and ``archive --remote`` run outside one with
    # the remotes of ``-c`` and of the user's and the system's configuration (review round 3 of P5, F1):
    # the names of the configuration are read as well, from its keys ``remote.<name>.url`` and
    # ``remote.<name>.pushurl`` (a name may hold dots).
    keys = lookup("config", "--name-only", "--list")
    if listed is None or keys is None:
        return f"git {command} through remotes whose names could not be read"
    existing = list(dict.fromkeys([*listed, *_configured_remotes(keys)]))
    if update or (command in ("fetch", "pull") and "--all" in rest):
        # ``remote update`` and ``--all`` reach remotes by group or by configuration (review round 2 of
        # P4, N1): every remote of the repository is checked, which covers whatever they select.
        names += existing
        if update:
            command = "remote update"
    common_dir: list[Path] = []
    for name in dict.fromkeys(names):
        unread = f"git {command} through the remote {redact(name)}, whose address could not be read"
        if name in existing:
            urls = lookup("remote", "get-url", "--all", *(["--push"] if command == "push" else []), name)
            if urls is None:
                return unread
            raw: list[str] = []
            if not urls:
                # ``remote get-url`` knows only the remotes of the repository's own configuration
                # (review round 2 of P5, F2). For one from ``-c`` or the user's or the system's
                # configuration every address is read; for ``push`` the push addresses as well.
                for key in ("url", "pushurl") if command == "push" else ("url",):
                    found = lookup("config", "--get-all", f"remote.{name}.{key}")
                    if found is None:
                        return unread
                    raw += found
        else:
            # Remotes of the old forms, the files ``remotes/<name>`` and ``branches/<name>`` in the Git
            # directory (review round 1 of P5, F1), which ``git remote`` does not list.
            if not common_dir:
                # Git before 2.31 prints the unknown option back instead of a path (review round 3 of
                # P5, note 3); only an absolute path is taken.
                found = lookup("rev-parse", "--path-format=absolute", "--git-common-dir")
                common_dir.append(Path(found[0]) if found and Path(found[0]).is_absolute() else Path())
            raw = _legacy_remote_urls(common_dir[0], name) if common_dir[0].parts else []
            urls = []
        for value in raw:
            # ``ls-remote --get-url`` applies ``insteadOf`` to an address as Git would.
            # ``--`` keeps a value that starts with ``-`` from being read as an option (review round 4 of P5,
            # note 5).
            resolved = lookup("ls-remote", "--get-url", "--", value)
            if resolved is None:
                return unread
            urls += resolved or [value]
        for url in (url.strip() for url in urls):
            if REMOTE_ADDRESS.match(url) and not url.lower().startswith("file://"):
                return f"git {command} through the remote {redact(name)} at {redact(url)}"
    return None


def _configured_remotes(keys: Sequence[str]) -> list[str]:
    """The remote names that keys of ``git config --name-only --list`` give an address to."""
    names: list[str] = []
    for key in keys:
        section, _, rest = key.partition(".")
        name, _, variable = rest.rpartition(".")
        if section.lower() == "remote" and name and variable.lower() in ("url", "pushurl"):
            names.append(name)
    return names


def _legacy_remote_urls(common_dir: Path, name: str) -> list[str]:
    """The addresses a remote of the old forms names: the URL of ``branches/<name>`` (without its
    ``#branch``) and every ``URL:`` line of ``remotes/<name>``. A name that would leave those folders
    names none."""
    if name.startswith(("/", "\\")) or ".." in re.split(r"[\\/]", name) or ":" in name:
        return []
    urls: list[str] = []
    for folder in ("remotes", "branches"):
        try:
            text = (common_dir / folder / name).read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue
        for line in text.splitlines():
            line = line.strip()
            if folder == "branches" and line:
                urls.append(line.partition("#")[0].strip())
                break
            if folder == "remotes" and line.lower().startswith("url:"):
                urls.append(line[4:].strip())
    return [url for url in urls if url]


def _guard(args: Sequence[str], cwd: str | None = None, env: Mapping[str, str] | None = None) -> None:
    """Refuse and record a program that would reach a network while the guard is on."""
    if not offline():
        return
    what = network_attempt(args) or named_remote_attempt(args, cwd=cwd, env=env)
    if what is None:
        return
    shown = " ".join(redact(part) for part in [os.path.basename(args[0]), *args[1:4]])
    log = os.environ.get(NETWORK_LOG_VARIABLE)
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(f"{shown}\n")
    raise NetworkOff(f"the network is switched off ({OFFLINE_VARIABLE}=1): {what} was not started ({shown})")


def _guarded_env(env: dict[str, str]) -> dict[str, str]:
    """The environment of a child while the guard is on: it stays on there, and Git uses local paths only.

    A log the caller named for the child is kept: an acceptance run inside
    the tests records its children's attempts in its own log, not in the log
    of the run that started the tests.
    """
    if offline():
        env["GIT_ALLOW_PROTOCOL"] = "file"
        env[OFFLINE_VARIABLE] = "1"
        log = os.environ.get(NETWORK_LOG_VARIABLE)
        if log and not env.get(NETWORK_LOG_VARIABLE):
            env[NETWORK_LOG_VARIABLE] = log
    return env


@dataclass(frozen=True)
class Completed:
    """Result of one external call."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    #: The command ended, and a process it left in the background kept its output open.
    output_open: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0


@dataclass(frozen=True)
class CompletedBytes:
    """Result of one external call whose standard output is kept byte for byte."""

    argv: tuple[str, ...]
    returncode: int
    stdout: bytes
    stderr: str
    #: The command ended, and a process it left in the background kept its output open.
    output_open: bool = False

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
    read-only commands from touching the index. Variables that would make
    Git work on another repository than the one a command names are left out.
    """
    env = {key: value for key, value in os.environ.items() if key.upper() not in REPOSITORY_VARIABLES}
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


#: Variables that would hand a child process a credential, a program that asks
#: for one, Git configuration from outside or another repository than the
#: directory it runs in.
UNREVIEWED_STRIPPED = frozenset({
    "GIT_ASKPASS",
    "SSH_ASKPASS",
    "SSH_AUTH_SOCK",
    "GIT_SSH",
    "GIT_SSH_COMMAND",
    "GIT_CONFIG",
    "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_SYSTEM",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
})
UNREVIEWED_STRIPPED_PREFIXES = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
# A token may be stored under any name (GH_PAT, NPM_TOKEN, ...): a variable whose
# NAME says that it holds a secret is not handed on either.
SECRET_NAME = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|API_?KEY|PRIVATE_?KEY|(?:^|_)PAT$")


def reduced_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment for code that nobody has reviewed yet: a check, or a Git hook.

    No token, no SSH agent, no program that asks for a password, no Git
    configuration injected through the environment and no variable whose
    name says that it holds a secret. This narrows what such code is handed.
    It is not a sandbox: a program still reads what the user's account reads.
    """
    env = without_credentials(base_env())
    for key in list(env):
        upper = key.upper()
        if upper in UNREVIEWED_STRIPPED or upper.startswith(UNREVIEWED_STRIPPED_PREFIXES) or SECRET_NAME.search(upper):
            del env[key]
    env["GCM_INTERACTIVE"] = "never"
    if extra:
        env.update(extra)
    return env


def _same_directory(first: str, second: str) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:
        return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


def search_directories(path: str | None = None, *, avoid: Sequence[str | None] = ()) -> list[str]:
    """Directories in which programs are looked up.

    Only absolute entries of ``PATH`` count. An empty or relative entry
    means "the current directory", and the current directory is the user's
    project: a file named ``gh.cmd`` or ``git.bat`` in a repository must
    never run in place of the real tool. For the same reason an entry that
    *is* the current directory, or one of ``avoid``, is skipped.
    """
    return _split_path(path, avoid)[0]


def is_absolute(path: str) -> bool:
    """Whether a path names one place whatever the current directory is.

    On Windows a rooted path without a drive (``\\tools``) and a drive
    without a root (``C:tools``) depend on the current drive or directory,
    and ``os.path.isabs`` judges them differently from one Python version
    to the next. Both are treated as relative here.
    """
    if os.name == "nt":
        drive, rest = os.path.splitdrive(path)
        return bool(drive) and (rest.startswith(("\\", "/")) or drive.startswith(("\\\\", "//")))
    return os.path.isabs(path)


def _split_path(path: str | None, avoid: Sequence[str | None]) -> tuple[list[str], list[str]]:
    """Entries of ``PATH`` that are searched, and existing ones that are not."""
    raw = os.environ.get("PATH", os.defpath) if path is None else path
    skipped = [os.getcwd(), *[item for item in avoid if item]]
    used: list[str] = []
    unused: list[str] = []
    for entry in raw.split(os.pathsep):
        entry = entry.strip().strip('"')
        if not entry:
            continue
        if not is_absolute(entry) or any(_same_directory(entry, other) for other in skipped):
            if entry not in unused:
                unused.append(entry)
            continue
        if entry not in used:
            used.append(entry)
    return used, unused


def _candidate_names(name: str) -> list[str]:
    if os.name != "nt":
        return [name]
    extensions = [ext for ext in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(os.pathsep) if ext]
    if any(name.lower().endswith(ext.lower()) for ext in extensions):
        return [name]
    return [name + ext for ext in extensions]


def _is_program(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def which(name: str, *, path: str | None = None, avoid: Sequence[str | None] = ()) -> str | None:
    """Full path of a program, or ``None`` when it is not found.

    ``shutil.which`` is not used: on Windows it looks into the current
    directory first, whatever ``PATH`` says. See :func:`search_directories`.
    A name that contains a directory is accepted only as an absolute path.
    """
    if os.path.dirname(name):
        return name if is_absolute(name) and _is_program(name) else None
    return _find_in(name, search_directories(path, avoid=avoid))


def _find_in(name: str, directories: Sequence[str]) -> str | None:
    for directory in directories:
        for candidate in _candidate_names(name):
            full = os.path.join(directory, candidate)
            if _is_program(full):
                return full
    return None


def why_missing(name: str, *, path: str | None = None, avoid: Sequence[str | None] = ()) -> str:
    """Say why a program was not found, in words a user can act on.

    The lookup skips the current directory on purpose. When the program
    exists only there (or in another skipped entry), saying just "not found"
    would send the user looking for an installation problem.
    """
    if os.path.dirname(name):
        return f"program not found: {name} (a program with a directory must be an absolute path)"
    unused = _split_path(path, avoid)[1]
    if _find_in(name, [entry for entry in unused if os.path.isdir(entry)]):
        return (
            f"program not found on PATH: {name} (it exists only in the current directory, the project "
            "directory or a relative PATH entry, which are never searched; run from another directory)"
        )
    return f"program not found on PATH: {name}"


def _is_batch_file(path: str) -> bool:
    return os.name == "nt" and path.lower().endswith((".bat", ".cmd"))


class Cancelled(KeyboardInterrupt):
    """The module was asked to stop by a signal. Raised in the main thread by :func:`cancellable`."""

    def __init__(self, number: int) -> None:
        super().__init__(f"signal {number}")
        self.number = number


#: The signals that end a command of the module: Ctrl+C, a stopped session, a closed terminal, a shutdown.
_CANCEL_SIGNALS = tuple(
    getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK") if hasattr(signal, name)
)


class _Signals:
    """What the handlers of :func:`cancellable` know. Only the main thread, which runs them, changes it."""

    #: How deep the main thread is inside :func:`_undisturbed`, and the signal that arrived there.
    holding = 0
    waiting: int | None = None
    #: The command was cancelled: it is being cleaned up, and no further signal cuts that short.
    cancelled = False


def _on_signal(number: int, _frame: Any) -> None:
    if _Signals.cancelled:
        return
    if _Signals.holding:
        _Signals.waiting = number
        return
    _Signals.cancelled = True
    raise Cancelled(number)


def _ours(number: int) -> bool:
    """Whether nobody else decided what this signal does: it ends the process, or raises ``KeyboardInterrupt``."""
    return signal.getsignal(number) in (signal.SIG_DFL, signal.default_int_handler)


@contextlib.contextmanager
def _handling(numbers: Sequence[int]) -> Iterator[None]:
    before: dict[int, Any] = {}
    for number in numbers:
        try:
            if _ours(number):
                before[number] = signal.signal(number, _on_signal)
        except (OSError, ValueError):
            continue
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


@contextlib.contextmanager
def cancellable() -> Iterator[None]:
    """Turn a signal that ends this process into :class:`Cancelled` while the body runs.

    Without it the process would end at once and leave the program it
    started, which runs in a session of its own, behind. The first signal
    counts; the ones after it are taken and dropped until the body ended, so
    that a second Ctrl+C does not cut off the clean-up of the first. A signal
    the caller ignores (``nohup``) stays ignored. Only the main thread can
    set a handler; anywhere else nothing changes.
    """
    if threading.current_thread() is not threading.main_thread() or signal.getsignal(signal.SIGTERM) is _on_signal:
        yield
        return
    _Signals.cancelled, _Signals.waiting = False, None
    with _handling(_CANCEL_SIGNALS):
        try:
            yield
        finally:
            _Signals.cancelled, _Signals.waiting = False, None


@contextlib.contextmanager
def _undisturbed() -> Iterator[None]:
    """Let the body end before a signal is acted on: it is raised as :class:`Cancelled` right after it.

    For what must not be cut in two: starting a program and knowing it, and
    stopping one. Inside :func:`cancellable` its handlers do the holding; a
    Ctrl+C of a caller without it is held the same way.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    if signal.getsignal(signal.SIGTERM) is not _on_signal and not _Signals.holding:
        _Signals.cancelled, _Signals.waiting = False, None
    with _handling((signal.SIGINT,)):
        _Signals.holding += 1
        try:
            yield
        except BaseException as error:
            failed: BaseException | None = error
        else:
            failed = None
        finally:
            _Signals.holding -= 1
    number = _Signals.waiting
    if number is not None and not _Signals.holding:
        # Raised also when the body failed: a program that could not be started is no reason to go on.
        _Signals.waiting = None
        _Signals.cancelled = signal.getsignal(signal.SIGTERM) is _on_signal
        raise Cancelled(number) from failed
    if failed is not None:
        raise failed


@dataclass(frozen=True)
class _Seen:
    """One process as the system lists it. Its number may be given away later; with its start time it is one process."""

    parent: int
    group: int
    session: int
    started: str


def _stat(pid: int | str) -> _Seen:
    """A process of ``/proc``; ``OSError`` or ``ValueError`` when it is gone or cannot be read."""
    with open(f"/proc/{pid}/stat", "rb") as handle:
        # The name of the program stands in parentheses and may hold spaces and parentheses.
        fields = handle.read().rpartition(b")")[2].split()
    if len(fields) < 20:
        raise ValueError("a line of an unexpected form")
    return _Seen(int(fields[1]), int(fields[2]), int(fields[3]), fields[19].decode("ascii"))


def _listed(only: int | None = None) -> dict[int, _Seen]:
    """Every process, or ``only`` one, on a POSIX system; empty when that cannot be read."""
    found: dict[int, _Seen] = {}
    if os.path.isdir("/proc/self"):
        for name in os.listdir("/proc") if only is None else [str(only)]:
            if name.isdigit():
                try:
                    found[int(name)] = _stat(name)
                except (OSError, ValueError):
                    continue
        return found
    if not os.path.isfile("/bin/ps"):
        return found
    try:
        listing = subprocess.run(
            ["/bin/ps", *(["-A"] if only is None else ["-p", str(only)]), "-o", "pid=,ppid=,pgid=,lstart="],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=KILL_GRACE, check=False,
        ).stdout.decode("ascii", "replace")
    except (OSError, subprocess.SubprocessError):
        return found
    for line in listing.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and all(part.isdigit() for part in parts[:3]):
            found[int(parts[0])] = _Seen(int(parts[1]), int(parts[2]), 0, parts[3].strip())
    return found


class _Family:
    """The processes proven to come from a command: seen below it while it ran, or in its group or session.

    That a process holds the output of the command is no proof: a pipe can
    be handed to a program that was there before, and a service of the user
    must never be stopped for it.
    """

    def __init__(self, child: "subprocess.Popen[bytes]") -> None:
        self.child = child
        self.known: dict[int, _Seen] = {}
        self._next = 0.0

    def look(self, *, now: bool = False) -> None:
        """Add what descends from the command at this moment.

        Called while the command is waited for; the look is never more than a
        twentieth of the time. Its own number is not taken for it once its
        exit code was read.
        """
        if os.name == "nt" or not now and time.monotonic() < self._next:
            return
        begun = time.monotonic()
        listed = _listed()
        own = self.child.pid if self.child.returncode is None else None
        level = {pid for pid, seen in self.known.items() if pid in listed and listed[pid].started == seen.started}
        if own is not None:
            level.add(own)
            level |= {pid for pid, seen in listed.items() if own in (seen.group, seen.session)}
            self.known.update({pid: listed[pid] for pid in level if pid != own and pid in listed})
        while level:
            level = {pid for pid, seen in listed.items() if seen.parent in level and pid not in self.known and pid != own}
            self.known.update({pid: listed[pid] for pid in level})
        ended = time.monotonic()
        self._next = ended + max(WAIT_STEP, 20 * (ended - begun))

    def alive(self) -> list[int]:
        return [pid for pid, seen in self.known.items() if _is_still(pid, seen)]

    def signal(self, number: int) -> None:
        """Send ``number`` to the group of the command, while that is certainly its own, and to every known process."""
        if self.child.returncode is None:
            try:
                os.killpg(self.child.pid, number)
            except (OSError, AttributeError):
                pass
        for pid, seen in list(self.known.items()):
            _signal_one(pid, seen, number)


def _is_still(pid: int, seen: _Seen) -> bool:
    found = _listed(pid).get(pid)
    return found is not None and found.started == seen.started


def _signal_one(pid: int, seen: _Seen, number: int) -> None:
    """Send a signal to exactly the process that was seen, never to a later one with its number."""
    handle = None
    if hasattr(os, "pidfd_open"):  # Linux: what the handle names cannot change between the look and the signal
        try:
            handle = os.pidfd_open(pid)
        except ProcessLookupError:
            return  # it is gone
        except OSError:
            pass  # an older kernel, or a sandbox that does not offer it: the start time is compared alone
    try:
        if _is_still(pid, seen):
            if handle is not None:
                signal.pidfd_send_signal(handle, number)
            else:
                os.kill(pid, number)
    except OSError:
        pass
    finally:
        if handle is not None:
            os.close(handle)


def _has_ended(child: "subprocess.Popen[bytes]") -> bool:
    """Whether a child ended, without taking its exit code where the system can say it that way.

    Until the code is taken its process number, and with it the group it
    leads, belongs to nobody else.
    """
    if child.returncode is None and hasattr(os, "waitid"):
        try:
            return os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is not None
        except OSError:
            pass
    return child.poll() is not None


def _stop_leftover(family: _Family) -> None:
    """Stop what a command that ended left behind, as far as it is proven to be its own. Nothing on Windows.

    There a process whose parent ended is not found below it any more.
    Anybody else who holds the output goes on.
    """
    if os.name != "nt":
        family.look(now=True)
        family.signal(signal.SIGKILL)


def _kill_tree(family: _Family, *, grace: float = 0.0) -> None:
    """Stop a child together with the processes it started, and nothing else.

    Killing only the child is not enough: a helper it started (a remote
    helper of Git, the runtime behind a launcher script) keeps the output
    pipes open, and would go on working after the module gave up. The child
    leads a session of its own; its group, its session and every process
    seen below it are stopped. ``grace`` lets them end by themselves first.
    """
    child = family.child
    if os.name == "nt":
        taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
        if os.path.isfile(taskkill):
            try:
                subprocess.run(
                    [taskkill, "/T", "/F", "/PID", str(child.pid)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=KILL_GRACE,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
    else:
        # Read before anything is stopped: a process whose parent ended is no longer found below it.
        family.look(now=True)
        if grace > 0:
            family.signal(signal.SIGTERM)
            until = time.monotonic() + grace
            while time.monotonic() < until and (not _has_ended(child) or family.alive()):
                time.sleep(0.02)
            family.look(now=True)
        family.signal(signal.SIGKILL)
    try:
        child.kill()
    except OSError:
        pass


@dataclass
class _Heartbeat:
    beat: Callable[[], None]
    last: float


#: What the program running now has to call from time to time (:func:`heartbeat`).
_HEARTBEAT: ContextVar[_Heartbeat | None] = ContextVar("gvidanto-heartbeat", default=None)
#: Seconds between two calls of it.
BEAT_SECONDS = 15.0


@contextlib.contextmanager
def heartbeat(beat: Callable[[], None]) -> Iterator[None]:
    """Call ``beat`` about every ``BEAT_SECONDS`` while programs run inside the block, from the thread that waits.

    Between two programs it is called when the next one starts. Programs
    that ``beat`` starts itself give no beat. When it raises, the running
    program is stopped with everything it started and the error is the
    caller's.
    """
    token = _HEARTBEAT.set(_Heartbeat(beat, time.monotonic()))
    try:
        yield
    finally:
        _HEARTBEAT.reset(token)


def _give_beat() -> None:
    current = _HEARTBEAT.get()
    if current is None or time.monotonic() - current.last < BEAT_SECONDS:
        return
    token = _HEARTBEAT.set(None)
    try:
        current.beat()
    finally:
        _HEARTBEAT.reset(token)
        current.last = time.monotonic()


def keep_alive() -> None:
    """The beat for work of the module itself that starts no program for long, such as reading many files."""
    _give_beat()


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
    :class:`ToolTimeout` when it does not finish in time; on a timeout the
    whole process tree is stopped, and so it is when the module itself is
    cancelled (Ctrl+C, or a signal inside :func:`cancellable`). A non-zero
    exit code is returned, not raised: the caller decides what it means.

    A command that ended while a process it left in the background keeps its
    output open did not run out of time: its exit code and what it printed
    are returned with ``output_open``. The process is stopped when it is
    proven to be the command's own (:class:`_Family`), and left alone when not.
    """
    data = input.replace("\n", os.linesep).encode("utf-8") if input is not None else None
    code, stdout, stderr, left = _run(argv, cwd, env, timeout, data)
    return Completed(tuple(str(part) for part in argv), code, _as_text(stdout), _as_text(stderr), left)


def run_bytes(
    argv: Sequence[str],
    *,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float | None = DEFAULT_TIMEOUT,
    input: bytes | None = None,
) -> CompletedBytes:
    """The same as :func:`run`, with input and output as bytes.

    Text mode rewrites line ends on the way in and out, which would change
    the content of a file that passes through. Error output is still text.
    """
    code, stdout, stderr, left = _run(argv, cwd, env, timeout, input)
    return CompletedBytes(
        tuple(str(part) for part in argv), code, stdout, stderr.decode("utf-8", errors="replace"), left
    )


def _as_text(data: bytes) -> str:
    """Output as text: UTF-8, with every line end as a line feed."""
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def _collect(stream: Any, chunks: list[bytes]) -> None:
    """Read a pipe to its end, in a thread of its own."""
    try:
        while True:
            data = os.read(stream.fileno(), 65536)
            if not data:
                return
            chunks.append(data)
    except (OSError, ValueError):
        return


def _feed(stream: Any, data: bytes) -> None:
    """Write the input of a command and close it, in a thread of its own."""
    try:
        stream.write(data)
    except (OSError, ValueError):
        pass  # the command ended, or closed its input, before it read everything
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


def _run(
    argv: Sequence[str],
    cwd: str | None,
    env: Mapping[str, str] | None,
    timeout: float | None,
    input: bytes | None,
) -> tuple[int, bytes, bytes, bool]:
    args = [str(part) for part in argv]
    if not args:
        raise ToolMissing("empty command")
    _guard(args, cwd, env)
    if cwd is not None and not os.path.isdir(cwd):
        raise ToolMissing(f"working directory does not exist: {cwd}")
    resolved = which(args[0], avoid=(cwd,))
    if resolved is None:
        raise ToolMissing(why_missing(args[0], avoid=(cwd,)))
    if _is_batch_file(resolved) and not all(_BATCH_SAFE.match(arg) for arg in args[1:]):
        # A batch file is run by the command interpreter, which would read
        # special characters in an argument as syntax.
        raise ToolMissing(f"refusing to pass these arguments to a batch file: {args[0]}")
    args[0] = resolved
    options: dict[str, Any] = {}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    _give_beat()
    child_env = dict(env) if env is not None else base_env()
    # The output is read as UTF-8: a Python child is asked to write it, also in an environment its caller
    # built on a console without UTF-8 mode (review round 1 of P4, F3). A caller's own choice is kept.
    child_env.setdefault("PYTHONIOENCODING", "utf-8")
    chunks: tuple[list[bytes], list[bytes]] = ([], [])
    readers: list[threading.Thread] = []
    child: "subprocess.Popen[bytes] | None" = None
    family: _Family | None = None
    try:
        with _undisturbed():  # a signal between the start and the assignment would leave the program unknown
            child = _start(args, str(argv[0]), cwd, _guarded_env(child_env), input is not None, options)
            family = _Family(child)
        readers += [threading.Thread(target=_collect, args=(stream, kept), daemon=True)
                    for stream, kept in zip((child.stdout, child.stderr), chunks)]
        for reader in readers:
            reader.start()
        if input is not None:
            threading.Thread(target=_feed, args=(child.stdin, input), daemon=True).start()
        ended = _wait(family, readers, timeout)
    except BaseException:
        if child is not None and family is not None:
            # Cancelled, or something failed here: nothing this call started goes on without it.
            with _undisturbed():
                _kill_tree(family, grace=CANCEL_GRACE)
                _reap(child, readers)
        raise
    with _undisturbed():
        if ended is None:
            _kill_tree(family)
        elif ended:
            _stop_leftover(family)
        _reap(child, readers)
    if ended is None:
        raise ToolTimeout(f"{argv[0]} did not finish within {timeout} seconds")
    return child.returncode, _joined(chunks[0]), _joined(chunks[1]), ended


def _joined(chunks: list[bytes]) -> bytes:
    """The pieces as one; they are given up at once, as an output may be large."""
    data = b"".join(chunks)
    chunks.clear()
    return data


def _start(
    args: list[str], name: str, cwd: str | None, env: dict[str, str], fed: bool, options: dict[str, Any]
) -> "subprocess.Popen[bytes]":
    try:
        return subprocess.Popen(
            args,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE if fed else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            **options,
        )
    except FileNotFoundError as exc:
        raise ToolMissing(f"program not found: {name}") from exc
    except NotADirectoryError as exc:
        raise ToolMissing(f"working directory does not exist: {cwd}") from exc
    except OSError as exc:
        raise ToolMissing(f"{name} cannot be started: {exc.strerror or exc}") from exc


def _wait(family: _Family, readers: Sequence[threading.Thread], timeout: float | None) -> bool | None:
    """Wait for the end of a command: ``False``; ``True`` when its output stayed open; ``None`` when its time is up.

    The one loop every command is waited for in. The time is that of the
    command itself: once it ended, only its output is still read, for
    :data:`DRAIN_SECONDS`. What the command started is noted meanwhile, from
    the first step on: one that is over at once costs no look.
    """
    child = family.child
    started = time.monotonic()
    ended_at: float | None = None
    while True:
        now = time.monotonic()
        if ended_at is None and _has_ended(child):
            ended_at = now
        reading = next((reader for reader in readers if reader.is_alive()), None)
        if ended_at is not None:
            if reading is None:
                return False
            if now - ended_at >= DRAIN_SECONDS:
                return True
        elif timeout is not None and now - started >= timeout:
            return None
        left = WAIT_STEP if timeout is None or ended_at is not None else min(WAIT_STEP, started + timeout - now)
        if reading is not None:
            reading.join(max(left, 0.001))
        else:
            # The output is closed, and the command is about to end or works on without it.
            try:
                child.wait(max(left, 0.001))
            except subprocess.TimeoutExpired:
                pass
        if ended_at is None and time.monotonic() - now >= left:
            family.look()
            began = time.monotonic()
            _give_beat()
            # A slow beat is not the program's: one that ended meanwhile must not count as out of time.
            started += time.monotonic() - began


def _reap(child: "subprocess.Popen[bytes]", readers: Sequence[threading.Thread]) -> None:
    """Take the exit code of a command that ended or was stopped, and close what was read."""
    try:
        child.wait(KILL_GRACE)
    except (subprocess.TimeoutExpired, OSError):
        pass
    for stream, reader in zip((child.stdout, child.stderr), readers):
        reader.join(WAIT_STEP)
        if stream is not None and not reader.is_alive():
            stream.close()  # a thread that still reads keeps its pipe; both end with the process that holds it
