"""Git writes for the work of one phase.

This is the only module that runs a Git command which changes a repository.
Every such command goes through :class:`GitWrite`, which accepts a command
only when its whole argument vector matches one entry of
:data:`ALLOWED_FORMS`: the subcommand, each option, the number of positional
arguments and the shape of each one. Nothing is refused by a deny-list, so
an option that is not named here (``--force``, ``--amend``, ``--mirror``) is
refused without being known.

A form also says *where* it may run. Staging and committing happen only in
a phase work tree, and the forms that rewrite ``HEAD`` or the configuration
happen only in a sandbox this module created itself (a marker file inside
its ``.git`` directory says so). The user's own work tree, index and
current branch are never touched.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, TypeVar

from gvidanto import partial, proc, writing
from gvidanto.errors import GitError, ProjectError, ReadOnlyViolation, ToolMissing, ToolTimeout, UsageError
from gvidanto.gitio import Git, is_branch_name
from gvidanto.paths import same_path
from gvidanto.state import is_phase_id, is_project_id, phase_branch
from gvidanto.textutil import redact, tail, write_text_atomic

#: Directory of the run inside the user's project, and the work trees in it.
RUN_DIRECTORY = ".gvidanto"
WORK_DIRECTORY = "work"
#: Line added to ``<git-common-dir>/info/exclude`` (local, never committed).
EXCLUDE_LINE = "/" + RUN_DIRECTORY + "/"
#: Every branch this module creates or pushes for a user starts with this.
BRANCH_PREFIX = "gvidanto/"
#: The branch that keeps the memory of the runs for one target branch. The
#: underscore keeps it apart from every phase branch: no project identifier
#: starts with one.
STORE_BRANCH_PREFIX = BRANCH_PREFIX + "_state/"
#: File inside ``.git`` that marks a repository created by this module.
SANDBOX_MARKER = "gvidanto-sandbox"
#: File inside ``.git`` that marks the simulator's clone of its origin, where it merges.
SIMULATOR_MARKER = "gvidanto-simulated-github"

#: File inside ``.git`` that marks the clone in which a phase branch is brought up to date (``gitupdate``).
UPDATE_MARKER = "gvidanto-update"
#: How many more commits of the target a shallow clone asks for before it asks for all of them.
DEEPEN_BY = 200
#: How often a shallow history is completed for one question before the run stops (:func:`settled`): more of the
#: branches once, then all of it. Another process can cut the history off again at any time.
HISTORY_ROUNDS = 4
_INCOMPLETE = (
    "the history in this clone is cut off (a shallow clone), and the missing part is needed and could not be had: "
    "{reason}. Nothing was decided from a part of the history. Run git fetch --unshallow origin, or use a full clone, "
    "and make sure that nothing runs git fetch --depth here meanwhile; then resume"
)

#: Seconds for a command that stays on this machine.
LOCAL_TIMEOUT = 120.0
#: Seconds for a command that talks to a remote or copies a repository.
REMOTE_TIMEOUT = 600.0

_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_REMOTE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_PHASE_PART = re.compile(r"[a-z0-9][a-z0-9._-]{0,31}\Z")
_TRANSPORT_HELPER = re.compile(r"^[A-Za-z0-9+.-]+::")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
#: A commit message may have tabs and line breaks, nothing else of that kind.
_MESSAGE_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

_Check = Callable[[str], "str | None"]
_T = TypeVar("_T")

# Where a form may run.
_ANYWHERE = "anywhere"
_PHASE_TREE = "phase work tree"
#: Like the phase work tree, and not in a sandbox either.
_PHASE_ONLY = "phase work tree, never a sandbox"
_EMPTY = "empty directory"


def is_commit_sha(value: object) -> bool:
    """Whether ``value`` is a full commit name (40 or 64 hexadecimal digits).

    The name of zeros is none: Git reads it as "no commit", and a push of it
    deletes the branch.
    """
    return isinstance(value, str) and bool(_SHA.match(value)) and set(value) != {"0"}


def _is_project_id(value: object) -> bool:
    # ``$`` in the shared patterns also matches before a final line break.
    return is_project_id(value) and not _CONTROL.search(str(value))


def _is_phase_id(value: object) -> bool:
    return is_phase_id(value) and not _CONTROL.search(str(value))


def is_phase_branch(name: object) -> bool:
    """Whether ``name`` is ``gvidanto/<project-id>/<phase-id in lower case>``."""
    if not isinstance(name, str) or not is_branch_name(name):
        return False
    parts = name.split("/")
    return (
        len(parts) == 3
        and parts[0] + "/" == BRANCH_PREFIX
        and _is_project_id(parts[1])
        and bool(_PHASE_PART.match(parts[2]))
    )


# -- checks of single arguments ---------------------------------------------


def _remote_name(value: str) -> str | None:
    if not _REMOTE_NAME.match(value) or ".." in value:
        return "a remote must be given by its configured name, not by a URL or a path"
    return None


def _branch(value: str) -> str | None:
    # A leading plus is legal in a ref name, but as an argument it forces a refspec.
    if not is_branch_name(value) or value.startswith("+"):
        return "not a branch name that can be used as an argument"
    return None


def _phase_branch_name(value: str) -> str | None:
    return None if is_phase_branch(value) else "not a phase branch (gvidanto/<project-id>/<phase-id>)"


def _commit(value: str) -> str | None:
    return None if is_commit_sha(value) else "a commit must be given by its full SHA"


def store_branch(target: str) -> str:
    """The service branch for the runs that aim at ``target``."""
    if not isinstance(target, str) or not is_branch_name(target) or not is_branch_name(STORE_BRANCH_PREFIX + target):
        raise UsageError(f"not a branch name: {target!r}")
    return STORE_BRANCH_PREFIX + target


def is_store_branch(name: object) -> bool:
    return (
        isinstance(name, str)
        and name.startswith(STORE_BRANCH_PREFIX)
        and is_branch_name(name)
        and is_branch_name(name[len(STORE_BRANCH_PREFIX):])
    )


def _store_refspec(value: str) -> str | None:
    """One commit, given by its full SHA, to the service branch. Never forced."""
    source, colon, destination = value.partition(":")
    prefix = "refs/heads/"
    name = destination[len(prefix):] if destination.startswith(prefix) else ""
    if not colon or not is_commit_sha(source) or not is_store_branch(name):
        return "only <full sha>:refs/heads/gvidanto/_state/<target> can be pushed to the service branch"
    return None


_STORE_MESSAGE = re.compile(r"gvidanto: [a-z0-9][a-z0-9 ._-]{0,99}(?:\n\nwriter: [0-9a-f]{16})?\Z")


def _store_message(value: str) -> str | None:
    # Written by the store from identifiers and numbers: no text of a person or an agent.
    return None if _STORE_MESSAGE.match(value) else "not a message of the service-branch store"


def _refspec_branch(value: str) -> str | None:
    """Branch of the one accepted refspec ``refs/heads/<b>:refs/heads/<b>``."""
    source, colon, destination = value.partition(":")
    prefix = "refs/heads/"
    if not colon or source != destination or not source.startswith(prefix):
        return None
    name = source[len(prefix):]
    return name if is_branch_name(name) else None


def _phase_refspec(value: str) -> str | None:
    """A phase branch pushed from itself, or from one commit given by its full SHA."""
    source, colon, destination = value.partition(":")
    prefix = "refs/heads/"
    name = destination[len(prefix):] if destination.startswith(prefix) else ""
    if not colon or not is_phase_branch(name) or not (source == destination or is_commit_sha(source)):
        return "only refs/heads/<b>:refs/heads/<b> or <full sha>:refs/heads/<b> of a phase branch can be pushed"
    return None


def _same_branch_refspec(value: str) -> str | None:
    if _refspec_branch(value) is None:
        return "only the refspec refs/heads/<b>:refs/heads/<b> can be pushed"
    return None


def _commit_refspec(value: str) -> str | None:
    """One commit, given by its full SHA, to one branch. Never forced."""
    source, colon, destination = value.partition(":")
    prefix = "refs/heads/"
    name = destination[len(prefix):] if destination.startswith(prefix) else ""
    if not colon or not is_commit_sha(source) or not is_branch_name(name) or name.startswith("+"):
        return "only <full sha>:refs/heads/<branch> can be pushed from a sandbox"
    return None


def _phase_commit_refspec(value: str) -> str | None:
    """One commit, given by its full SHA, to one phase branch."""
    source, colon, destination = value.partition(":")
    prefix = "refs/heads/"
    name = destination[len(prefix):] if destination.startswith(prefix) else ""
    if not colon or not is_commit_sha(source) or not is_phase_branch(name):
        return "only <full sha>:refs/heads/<phase branch> can replace a phase branch"
    return None


def _phase_lease(value: str) -> str | None:
    """The exact commit a phase branch must still be at: ``refs/heads/<b>:<full sha>``."""
    name, colon, commit = value.partition(":")
    prefix = "refs/heads/"
    if not colon or not name.startswith(prefix) or not is_phase_branch(name[len(prefix):]) or not is_commit_sha(commit):
        return "a lease names one phase branch and the full SHA it must still be at"
    return None


def _lease_fits_refspec(args: Sequence[str]) -> str | None:
    """The branch that is replaced is the one the lease is about, and the commit is another one."""
    lease = next((arg.partition("=")[2] for arg in args if arg.startswith("--force-with-lease=")), "")
    leased, _, old = lease.partition(":")
    new, _, destination = args[-1].partition(":")
    if leased != destination or old == new:
        return "the lease and the refspec must name the same branch and two different commits"
    return None


def _sandbox_directory(value: str) -> str | None:
    return _local_path(value) or (None if is_sandbox(value) else "only a sandbox created by the module can be read this way")


def _local_path(value: str) -> str | None:
    if "://" in value or _TRANSPORT_HELPER.match(value) or not os.path.isabs(value):
        return "a repository must be given as an absolute local path"
    return None


def _phase_tree_parts(path: str) -> tuple[str, str] | None:
    """Project and phase identifiers of a phase work tree path, or ``None``."""
    parts = Path(path).parts
    if len(parts) < 5 or ".." in parts or parts[-4] != RUN_DIRECTORY or parts[-3] != WORK_DIRECTORY:
        return None
    if not _is_project_id(parts[-2]) or not _is_phase_id(parts[-1]):
        return None
    return parts[-2], parts[-1]


def _phase_tree_path(value: str) -> str | None:
    if _local_path(value) is not None or _phase_tree_parts(value) is None:
        return "a work tree is created only at <project>/.gvidanto/work/<project-id>/<phase-id>"
    return None


def _message(value: str) -> str | None:
    if not value.strip():
        return "a commit message must not be empty"
    if value.startswith("-"):
        return "a commit message must not start with a dash"
    if _MESSAGE_CONTROL.search(value):
        return "a commit message contains a control character"
    return None


def _plain_value(value: str) -> str | None:
    return None if value.strip() else "the value must not be empty"


def _exactly(*expected: str) -> _Check:
    def check(value: str) -> str | None:
        return None if value in expected else "expected " + " or ".join(expected)

    return check


def _tree_holds_its_branch(positional: Sequence[str]) -> str | None:
    parts = _phase_tree_parts(positional[0])
    if parts is None or phase_branch(parts[0], parts[1]) != positional[1]:
        return "the work tree of a phase holds the branch of that phase only"
    return None


def _tree_is_gone(positional: Sequence[str]) -> str | None:
    if os.path.lexists(positional[0]):
        return "a work tree that exists is never removed"
    return None


# -- the allowlist -----------------------------------------------------------


@dataclass(frozen=True)
class _Form:
    """One allowed command form. What is not named here is refused."""

    name: str
    #: Leading words that select the form, e.g. ``("worktree", "add")``.
    words: tuple[str, ...]
    #: Options without a value, each accepted at most once.
    flags: frozenset[str] = frozenset()
    #: Options that must be present.
    required: frozenset[str] = frozenset()
    #: Options whose value is the next argument (``-m <message>``).
    valued: Mapping[str, _Check] = field(default_factory=dict)
    #: Options written as ``--name=<value>``.
    assigned: Mapping[str, _Check] = field(default_factory=dict)
    #: One check per positional argument; the count is exact.
    positional: tuple[_Check, ...] = ()
    #: A rule that looks at all positional arguments together.
    relation: Callable[[Sequence[str]], "str | None"] | None = None
    #: A rule that looks at everything after the words of the form, options included.
    whole: Callable[[Sequence[str]], "str | None"] | None = None
    place: str = _ANYWHERE
    #: Accepted only inside a sandbox created by this module.
    sandbox_only: bool = False
    #: Accepted only inside the clone in which the simulator merges, the way GitHub would.
    simulator_only: bool = False
    #: Accepted only inside the clone in which a phase branch is brought up to date.
    update_only: bool = False
    #: The first positional argument names a remote.
    remote: bool = False
    timeout: float = LOCAL_TIMEOUT


def _flags(*names: str) -> frozenset[str]:
    return frozenset(names)


ALLOWED_FORMS: tuple[_Form, ...] = (
    _Form(
        "fetch", ("fetch",),
        flags=_flags("--quiet", "--no-tags", "--no-recurse-submodules"),
        required=_flags("--no-tags", "--no-recurse-submodules"),
        positional=(_remote_name, _branch), remote=True, timeout=REMOTE_TIMEOUT,
    ),
    # Create only: without ``-f`` Git refuses a name that exists.
    _Form(
        "branch", ("branch",),
        flags=_flags("--no-track"), required=_flags("--no-track"),
        positional=(_phase_branch_name, _commit),
    ),
    _Form(
        "worktree add", ("worktree", "add"),
        flags=_flags("--quiet"),
        positional=(_phase_tree_path, _phase_branch_name), relation=_tree_holds_its_branch,
    ),
    # Ends the registration of a phase work tree that was moved away (``gvidanto.partial``): Git keeps one that
    # was interrupted locked, which takes both options. It never deletes a file: the directory must be gone.
    _Form(
        "worktree remove", ("worktree", "remove"),
        flags=_flags("--force", "-f"), required=_flags("--force", "-f"),
        positional=(_phase_tree_path,), relation=_tree_is_gone,
    ),
    _Form("add", ("add",), flags=_flags("-A"), required=_flags("-A"), place=_PHASE_TREE),
    _Form(
        "commit", ("commit",),
        # The message comes on standard input: no text that somebody wrote is an argument.
        flags=_flags("--quiet"), required=_flags("-F"), valued={"-F": _exactly("-")},
        place=_PHASE_TREE,
    ),
    _Form(
        "push", ("push",),
        flags=_flags("--quiet", "--no-follow-tags"), required=_flags("--no-follow-tags"),
        positional=(_remote_name, _phase_refspec), remote=True, timeout=REMOTE_TIMEOUT,
    ),
    # The one push that replaces a published branch (D-135): the phase branch of
    # a run, from exactly the commit the module read there to exactly one other
    # commit. Git refuses it when the branch is at any other commit by then.
    _Form(
        "push (updated phase branch)", ("push",),
        flags=_flags("--quiet", "--no-follow-tags"), required=_flags("--no-follow-tags", "--force-with-lease"),
        assigned={"--force-with-lease": _phase_lease}, positional=(_remote_name, _phase_commit_refspec),
        whole=_lease_fits_refspec, remote=True, timeout=REMOTE_TIMEOUT,
    ),
    # Moves a phase work tree to another commit. Git refuses it when it would
    # overwrite a change that is not committed.
    _Form(
        "reset --keep", ("reset", "--keep"),
        flags=_flags("--quiet"), positional=(_commit,), place=_PHASE_ONLY,
    ),
    # Lay out a conflict in a phase work tree: the merge is begun without touching a file, and the files Git
    # put together in the throw-away clone take the place of the unchanged ones.
    _Form(
        "merge (phase)", ("merge",),
        flags=_flags("--quiet", "--no-ff", "--no-commit", "--no-verify-signatures"),
        required=_flags("--no-ff", "--no-commit", "--no-verify-signatures", "--strategy"),
        assigned={"--strategy": _exactly("ours")}, positional=(_commit,), place=_PHASE_ONLY,
    ),
    _Form(
        "read-tree", ("read-tree",),
        flags=_flags("-m", "-u"), required=_flags("-m", "-u"), positional=(_commit, _commit), place=_PHASE_ONLY,
    ),
    # Gives files of a conflict the state one side has; their names come on standard input.
    _Form(
        "checkout (one side)", ("checkout",),
        flags=_flags("--quiet", "--pathspec-file-nul"), required=_flags("--pathspec-file-nul", "--pathspec-from-file"),
        assigned={"--pathspec-from-file": _exactly("-")}, positional=(_commit,), place=_PHASE_ONLY,
    ),
    # A clean update is made in a throw-away clone, and its result is read from there.
    _Form(
        "merge (update)", ("merge",),
        flags=_flags("--quiet", "--no-ff", "--no-commit", "--no-verify-signatures", "--squash"),
        required=_flags("--no-commit", "--no-verify-signatures"),
        positional=(_commit,), sandbox_only=True, update_only=True,
    ),
    _Form(
        "rebase (update)", ("rebase",),
        flags=_flags("--quiet"), required=_flags("--onto"), valued={"--onto": _commit}, positional=(_commit,),
        sandbox_only=True, update_only=True,
    ),
    _Form(
        "fetch (from a sandbox)", ("fetch",),
        flags=_flags("--quiet", "--no-tags", "--no-recurse-submodules"),
        required=_flags("--no-tags", "--no-recurse-submodules"), positional=(_sandbox_directory, _commit),
    ),
    # A clone of a shallow repository holds only what its branches reach.
    _Form(
        "fetch (into a sandbox)", ("fetch",),
        flags=_flags("--quiet", "--no-tags", "--no-recurse-submodules", "--update-shallow"),
        required=_flags("--no-tags", "--no-recurse-submodules", "--update-shallow"),
        positional=(_remote_name, _commit), sandbox_only=True, remote=True, timeout=REMOTE_TIMEOUT,
    ),
    # The history a shallow clone left out: one commit, more of a branch, or all of it.
    _Form(
        "fetch (one commit)", ("fetch",),
        flags=_flags("--quiet", "--no-tags", "--no-recurse-submodules"),
        required=_flags("--no-tags", "--no-recurse-submodules"), positional=(_remote_name, _commit),
        remote=True, timeout=REMOTE_TIMEOUT,
    ),
    _Form(
        "fetch (deepen)", ("fetch",),
        flags=_flags("--quiet", "--no-tags", "--no-recurse-submodules"),
        required=_flags("--no-tags", "--no-recurse-submodules", "--deepen"),
        assigned={"--deepen": _exactly(str(DEEPEN_BY))}, positional=(_remote_name, _branch),
        remote=True, timeout=REMOTE_TIMEOUT,
    ),
    _Form(
        "fetch (unshallow)", ("fetch",),
        flags=_flags("--quiet", "--no-tags", "--no-recurse-submodules", "--unshallow"),
        required=_flags("--no-tags", "--no-recurse-submodules", "--unshallow"), positional=(_remote_name, _branch),
        remote=True, timeout=REMOTE_TIMEOUT,
    ),
    # The service-branch store. It builds its commits from objects: no work
    # tree, no index and no checked-out branch is touched.
    _Form(
        "hash-object", ("hash-object",),
        flags=_flags("-w", "--no-filters", "--stdin"), required=_flags("-w", "--no-filters", "--stdin"),
    ),
    _Form("mktree", ("mktree",), flags=_flags("-z"), required=_flags("-z")),
    _Form(
        "commit-tree", ("commit-tree",),
        required=_flags("-m"), valued={"-p": _commit, "-m": _store_message}, positional=(_commit,),
    ),
    _Form(
        "push (service branch)", ("push",),
        flags=_flags("--quiet", "--no-follow-tags"), required=_flags("--no-follow-tags"),
        positional=(_remote_name, _store_refspec), remote=True, timeout=REMOTE_TIMEOUT,
    ),
    _Form(
        "clone", ("clone",),
        flags=_flags("--quiet", "--no-checkout", "--no-hardlinks"),
        required=_flags("--no-checkout", "--no-hardlinks"),
        positional=(_local_path, _local_path), timeout=REMOTE_TIMEOUT,
    ),
    _Form(
        "checkout --detach", ("checkout",),
        flags=_flags("--quiet", "--detach"), required=_flags("--detach"),
        positional=(_commit,), sandbox_only=True,
    ),
    _Form(
        "config --local user.name", ("config", "--local"),
        positional=(_exactly("user.name"), _plain_value), sandbox_only=True,
    ),
    _Form(
        "config --local user.email", ("config", "--local"),
        positional=(_exactly("user.email"), _plain_value), sandbox_only=True,
    ),
    # Keeps a sandbox independent of signing and line-ending settings.
    _Form(
        "config --local <switch> false", ("config", "--local"),
        positional=(_exactly("commit.gpgsign", "core.autocrlf"), _exactly("false")), sandbox_only=True,
    ),
    _Form(
        "init", ("init",),
        flags=_flags("--quiet", "--bare"), required=_flags("--initial-branch"),
        # ``--template=`` with nothing after it: no template directory, so no hook is copied in.
        assigned={"--initial-branch": _branch, "--template": _exactly("")}, place=_EMPTY,
    ),
    _Form(
        "remote add", ("remote", "add"),
        positional=(_remote_name, _local_path), sandbox_only=True,
    ),
    _Form(
        "push (sandbox)", ("push",),
        flags=_flags("--quiet", "--no-follow-tags"), required=_flags("--no-follow-tags"),
        positional=(_remote_name, _same_branch_refspec), sandbox_only=True, remote=True, timeout=REMOTE_TIMEOUT,
    ),
    # The simulator plays GitHub's merge: in its own clone of the simulated
    # origin, never in a project and never in an ordinary sandbox.
    _Form(
        "merge (simulator)", ("merge",),
        flags=_flags("--quiet", "--no-ff", "--no-commit", "--squash"),
        positional=(_commit,), sandbox_only=True, simulator_only=True,
    ),
    _Form(
        "rebase (simulator)", ("rebase",),
        flags=_flags("--quiet", "--force-rebase"), required=_flags("--force-rebase"),
        positional=(_commit,), sandbox_only=True, simulator_only=True,
    ),
    _Form(
        "push (simulator)", ("push",),
        flags=_flags("--quiet", "--no-follow-tags"), required=_flags("--no-follow-tags"),
        positional=(_remote_name, _commit_refspec), sandbox_only=True, simulator_only=True, remote=True,
        timeout=REMOTE_TIMEOUT,
    ),
)


def _parse(form: _Form, rest: Sequence[str]) -> tuple[list[str], str | None]:
    """Positional arguments of ``rest`` and why it does not fit ``form``."""
    seen: set[str] = set()
    positional: list[str] = []
    index = 0
    while index < len(rest):
        arg = name = rest[index]
        index += 1
        problem = None
        if arg in form.valued:
            if index >= len(rest):
                return positional, f"option {arg} needs a value"
            problem = form.valued[arg](rest[index])
            index += 1
        elif _CONTROL.search(arg):
            return positional, "an argument contains a control character"
        elif not arg.startswith("-"):
            positional.append(arg)
            continue
        elif arg not in form.flags:
            name, equals, value = arg.partition("=")
            if not equals or name not in form.assigned:
                return positional, f"option {name} is not on the write list for git {form.name}"
            problem = form.assigned[name](value)
        if problem is not None:
            return positional, f"{name}: {problem}"
        if name in seen:
            return positional, f"option {name} is given twice"
        seen.add(name)
    missing = sorted(form.required - seen)
    if missing:
        return positional, f"git {form.name} must be run with {' '.join(missing)}"
    if len(positional) != len(form.positional):
        return positional, f"git {form.name} takes exactly {len(form.positional)} argument(s), not {len(positional)}"
    for value, check in zip(positional, form.positional):
        problem = check(value)
        if problem is not None:
            return positional, problem
    if form.relation is not None:
        problem = form.relation(positional)
        if problem is not None:
            return positional, problem
    return positional, form.whole(rest) if form.whole is not None else None


def _resolve(
    args: Sequence[str], *, sandbox: bool, simulator: bool = False, update: bool = False
) -> tuple[_Form | None, list[str], str | None]:
    """The form ``args`` matches with its positional arguments, or the reason."""
    if not args:
        return None, [], "empty command"
    if not all(isinstance(arg, str) for arg in args):
        return None, [], "arguments must be strings"
    if args[0].startswith("-"):
        return None, [], "options before the subcommand are not allowed"
    candidates = [form for form in ALLOWED_FORMS if tuple(args[: len(form.words)]) == form.words]
    if not candidates:
        return None, [], f"git {args[0]} is not on the write list"
    reasons: list[str] = []
    for form in candidates:
        if form.sandbox_only and not sandbox:
            reasons.append(f"git {form.name} is allowed only inside a sandbox created by the module")
            continue
        if form.simulator_only and not simulator:
            reasons.append(f"git {form.name} is allowed only in the clone where the simulator merges")
            continue
        if form.update_only and not update:
            reasons.append(f"git {form.name} is allowed only in the clone where a phase branch is updated")
            continue
        if form.place == _PHASE_ONLY and sandbox:
            reasons.append(f"git {form.name} is not allowed inside a sandbox")
            continue
        positional, problem = _parse(form, args[len(form.words):])
        if problem is None:
            return form, positional, None
        reasons.insert(0, problem)
    return None, [], reasons[0]


def check_write(
    args: Sequence[str], *, sandbox: bool = False, simulator: bool = False, update: bool = False
) -> str | None:
    """Why ``git <args>`` is not an allowed write, or ``None`` when it is.

    The whole vector is checked. ``sandbox`` adds the forms that are allowed
    only inside a repository this module created; ``simulator`` those of the
    clone in which the simulator merges, ``update`` those of the clone in
    which a phase branch is brought up to date.
    """
    return _resolve(args, sandbox=sandbox, simulator=simulator and sandbox, update=update and sandbox)[2]


def is_simulator_clone(directory: os.PathLike[str] | str) -> bool:
    """Whether ``directory`` is the simulator's sandbox clone of its origin."""
    return is_sandbox(directory) and os.path.isfile(os.path.join(str(directory), ".git", SIMULATOR_MARKER))


def is_update_clone(directory: os.PathLike[str] | str) -> bool:
    """Whether ``directory`` is the sandbox clone in which a phase branch is brought up to date."""
    return is_sandbox(directory) and os.path.isfile(os.path.join(str(directory), ".git", UPDATE_MARKER))


def is_sandbox(directory: os.PathLike[str] | str) -> bool:
    """Whether ``directory`` is the top of a repository this module created."""
    return os.path.isfile(os.path.join(str(directory), ".git", SANDBOX_MARKER))


def is_phase_tree(directory: os.PathLike[str] | str) -> bool:
    """Whether ``directory`` is a linked work tree at a phase work tree path.

    The ``.git`` file matters: in a plain directory below the project, Git
    would act on the user's own work tree and index.
    """
    path = os.path.abspath(str(directory))
    return _phase_tree_parts(path) is not None and os.path.isfile(os.path.join(path, ".git"))


def _place_violation(form: _Form, directory: str, sandbox: bool) -> str | None:
    if form.place in (_PHASE_TREE, _PHASE_ONLY) and not sandbox and not is_phase_tree(directory):
        return f"git {form.name} runs only inside a phase work tree (.gvidanto/work/<project-id>/<phase-id>)"
    if form.place == _EMPTY and not (os.path.isdir(directory) and not os.listdir(directory)):
        return f"git {form.name} runs only in an empty directory"
    return None


class GitWrite:
    """The one door for Git commands that change something."""

    def __init__(
        self,
        directory: os.PathLike[str] | str,
        runner: proc.Runner = proc.run,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.directory = str(directory)
        self._runner = runner
        self._env = env

    def _argv(self, args: Sequence[str]) -> list[str]:
        return ["git", "-C", self.directory, "--no-optional-locks", "-c", "core.quotepath=false", *args]

    def _require_configured_remote(self, name: str) -> None:
        """A name that is not configured would be read by Git as a path."""
        reader = Git(self.directory, runner=self._runner, env=self._env)
        for key in (f"remote.{name}.url", f"remote.{name}.pushurl"):
            done = reader.read_raw(["config", "--get", key])
            address = done.stdout.strip() if done.ok else ""
            if key.endswith(".url") and not address:
                raise ReadOnlyViolation(f"{name!r} is not a configured remote of this repository")
            if _TRANSPORT_HELPER.match(address):
                raise ReadOnlyViolation(f"remote {name!r} uses a transport helper, which can run a program")

    def _allowed(self, args: Sequence[str]) -> _Form:
        """The form of an allowed write. Anything else raises and nothing is run."""
        sandbox = is_sandbox(self.directory)
        form, positional, problem = _resolve(
            args, sandbox=sandbox, simulator=is_simulator_clone(self.directory),
            update=is_update_clone(self.directory),
        )
        if form is not None:
            problem = _place_violation(form, self.directory, sandbox)
        if form is None or problem is not None:
            shown = redact(" ".join(str(arg) for arg in args))[:200]
            raise ReadOnlyViolation(f"not an allowed git write: git {shown} ({problem})")
        if form.remote:
            self._require_configured_remote(positional[0])
        return form

    def run(
        self, args: Sequence[str], *, timeout: float | None = None, input: str | None = None
    ) -> proc.Completed:
        """Run an allowed write. Anything else raises and nothing is run."""
        form = self._allowed(args)
        extra: dict[str, Any] = {} if input is None else {"input": input}
        done = self._runner(
            self._argv(args), env=self._env, timeout=form.timeout if timeout is None else timeout, **extra
        )
        if not done.ok:
            excerpt = tail(redact((done.stderr or done.stdout).strip()), lines=20, limit=2000)
            raise GitError(
                f"git {form.name} failed with exit code {done.returncode}: {excerpt or 'no output'}",
                detail={"exit_code": done.returncode},
            )
        return done

    def hash_object(self, data: bytes) -> str:
        """Keep ``data`` as an object, byte for byte, and return its name.

        The content goes in as bytes: as text, its line ends would be
        rewritten on the way, and no filter of the repository is applied.
        """
        args = ["hash-object", "-w", "--no-filters", "--stdin"]
        form = self._allowed(args)
        done = proc.run_bytes(self._argv(args), env=self._env, timeout=form.timeout, input=data)
        name = done.stdout.decode("ascii", errors="replace").strip()
        if not done.ok or not is_commit_sha(name):
            excerpt = tail(redact(done.stderr.strip()), lines=20, limit=2000)
            raise GitError(
                f"git {form.name} failed with exit code {done.returncode}: {excerpt or 'no output'}",
                detail={"exit_code": done.returncode},
            )
        return name


# -- reading helpers ----------------------------------------------------------


def _reader(directory: os.PathLike[str] | str, runner: proc.Runner) -> Git:
    return Git(str(directory), runner=runner)


def tree_reader(worktree: os.PathLike[str] | str, runner: proc.Runner = proc.run) -> Git:
    """Read-only Git commands for the work tree of a phase.

    ``git status`` runs the content filters of the user's configuration on
    the files it compares, and in a phase work tree those are files the
    Implementer wrote a moment ago. So the reads there get what a commit
    there gets: the environment of :func:`hook_env`, without the credentials
    of the session.
    """
    return Git(str(worktree), runner=runner, env=hook_env())


def _commit_of(git: Git, ref: str) -> str | None:
    done = git.read_raw(["rev-parse", "--verify", "--quiet", ref + "^{commit}"])
    found = done.stdout.strip()
    return found if done.ok and is_commit_sha(found) else None


def _require_sha(value: object, what: str) -> str:
    if not is_commit_sha(value):
        raise UsageError(f"{what} must be a full commit SHA, not {value!r}")
    return str(value)


def head_sha(directory: os.PathLike[str] | str, *, runner: proc.Runner = proc.run) -> str:
    """Commit that is checked out in ``directory``."""
    found = _reader(directory, runner).head_sha()
    if not is_commit_sha(found):
        raise GitError(f"no commit is checked out in {directory}")
    return str(found)


#: A repository can ask Git to leave its submodules out of a comparison (``ignore`` in ``.gitmodules``).
#: What a change holds is never up to the change.
_SUBMODULES = "--ignore-submodules=none"


def changed_paths(
    repo: os.PathLike[str] | str, base: str, head: str, *, runner: proc.Runner = proc.run
) -> list[str]:
    """Paths that differ between two commits; a rename counts as both names."""
    base, head = _require_sha(base, "base"), _require_sha(head, "head")
    out = _reader(repo, runner).read(["diff", "--name-only", "-z", "--no-renames", _SUBMODULES, base, head, "--"])
    return [path for path in out.split("\0") if path]


#: More lines than a file has: a patch with this much context shows every changed file as a whole.
WHOLE_FILES = 10_000_000


def diff_text(
    repo: os.PathLike[str] | str, base: str, head: str, *, runner: proc.Runner = proc.run, context: int | None = None
) -> str:
    """The patch from ``base`` to ``head``, without external diff programs.

    ``context`` is how many unchanged lines are shown around a change; Git's own number without it.

    Its line ends are the ones of the files: read as text, a carriage return
    inside a line would become a line break and the counts of a hunk would
    no longer fit.
    """
    base, head = _require_sha(base, "base"), _require_sha(head, "head")
    args = ["diff", "--patch", "--no-color", "--full-index", "--no-renames", _SUBMODULES, base, head, "--"]
    if context is not None:
        args.insert(1, f"--unified={context}")
    return _reader(repo, runner).read_bytes(args).decode("utf-8", errors="replace")


def raw_changes(repo: os.PathLike[str] | str, base: str, head: str, *, runner: proc.Runner = proc.run) -> str:
    """The changed files from ``base`` to ``head`` with their modes and status, each ended by a NUL.

    In the order of :func:`diff_text`; a rename is one removed and one added file there and here.
    """
    base, head = _require_sha(base, "base"), _require_sha(head, "head")
    return _reader(repo, runner).read(["diff", "--raw", "-z", "--full-index", "--no-renames", _SUBMODULES, base, head, "--"])


# -- the run directory and the phase work tree --------------------------------


#: The run directory as a pathspec in any letter case: on a file system that
#: ignores case, a tracked ``.GVIDANTO/`` is checked out into ``.gvidanto/``.
TRACKED_PATHSPEC = ":(icase)" + RUN_DIRECTORY


def run_directory_present(project: os.PathLike[str] | str) -> bool:
    """Whether the project holds an entry named like the run directory, in any letter case."""
    wanted = RUN_DIRECTORY.casefold()
    try:
        with os.scandir(str(project)) as entries:
            return any(entry.name.casefold() == wanted for entry in entries)
    except OSError:
        return os.path.lexists(os.path.join(str(project), RUN_DIRECTORY))


@dataclass(frozen=True)
class TrackedRun:
    """What Git answered about the run directory: the tracked paths, or why it could not answer."""

    paths: tuple[str, ...]
    #: The first line of Git's error when it could not list the tracked paths, else ``None``.
    error: str | None = None


def _git_failure(done: proc.Completed) -> str:
    reason = (done.stderr or done.stdout).strip().splitlines()
    return redact(reason[0]) if reason else f"exit code {done.returncode}"


def tracked_run(project: os.PathLike[str] | str, *, runner: proc.Runner = proc.run) -> TrackedRun:
    """Paths of the run directory that Git tracks in ``project`` (in the index or in the tree of ``HEAD``).

    The run directory is the module's own and is never committed. When the
    checked-out tree brings files there (for example the head of a pull
    request that a wake-up opened), their content is the author's, not a
    record of the module, so no command may read it (review round 1 of P4,
    F1). When Git cannot answer (a damaged index, no repository, no Git),
    :attr:`TrackedRun.error` says why; the caller fails closed when a run
    directory is there (review round 2 of P4, F2). The index alone is asked
    only when ``HEAD`` names no commit yet.
    """
    git = _reader(project, runner)
    try:
        done = git.read_raw(["ls-files", "-z", "--cached", "--with-tree=HEAD", "--", TRACKED_PATHSPEC])
        if not done.ok:
            head = git.read_raw(["rev-parse", "--verify", "--quiet", "HEAD^{commit}"])
            if head.ok:
                # HEAD is a commit, so the failure is not a missing tree: Git could not answer.
                return TrackedRun((), _git_failure(done))
            # No commit yet: there is no tree of HEAD, only the index.
            done = git.read_raw(["ls-files", "-z", "--cached", "--", TRACKED_PATHSPEC])
    except (GitError, ToolMissing, ToolTimeout) as error:
        return TrackedRun((), redact(error.message))
    if not done.ok:
        return TrackedRun((), _git_failure(done))
    return TrackedRun(tuple(sorted({path for path in done.stdout.split("\0") if path})))


def tracked_run_paths(project: os.PathLike[str] | str, *, runner: proc.Runner = proc.run) -> list[str]:
    """The tracked paths of :func:`tracked_run`; an empty list where Git cannot answer."""
    return list(tracked_run(project, runner=runner).paths)


def ensure_excluded(project: os.PathLike[str] | str, *, runner: proc.Runner = proc.run) -> bool:
    """Keep ``.gvidanto/`` out of ``git status``; ``True`` when a line was added.

    The line goes into the repository's own exclude file, which is local
    and never committed, so the project's ``.gitignore`` stays as it is.
    """
    git = _reader(project, runner)
    # The trailing slash asks about a directory even before it exists.
    probe = git.read_raw(["check-ignore", "-q", RUN_DIRECTORY + "/"])
    if probe.returncode == 0:
        return False
    if probe.returncode != 1:
        reason = (probe.stderr or probe.stdout).strip().splitlines()
        raise GitError("git check-ignore failed: " + (redact(reason[0]) if reason else "unknown error"))
    common = git.read(["rev-parse", "--git-common-dir"]).strip()
    exclude = Path(str(project)) / common / "info" / "exclude"
    old = exclude.read_bytes() if exclude.is_file() else b""
    separator = b"" if not old or old.endswith(b"\n") else b"\n"
    writing.replace(exclude, old + separator + EXCLUDE_LINE.encode("utf-8") + b"\n")
    return True


def worktree_path(project: os.PathLike[str] | str, project_id: str, phase_id: str) -> Path:
    """Where the work tree of a phase lives inside the project."""
    if not _is_project_id(project_id):
        raise UsageError(f"not a project identifier: {project_id!r}")
    if not _is_phase_id(phase_id):
        raise UsageError(f"not a phase identifier: {phase_id!r}")
    return Path(os.path.abspath(str(project))) / RUN_DIRECTORY / WORK_DIRECTORY / project_id / phase_id


@dataclass(frozen=True)
class PhaseWork:
    """The branch and the work tree of one phase."""

    branch: str
    worktree: Path
    #: Commit of the target branch the phase branch started from.
    base_sha: str
    #: Whether this call created the branch or the work tree.
    created: bool


_ABSENT = object()


def _registered_branch(git: Git, path: Path) -> Any:
    """Branch of the work tree registered at ``path``; ``_ABSENT`` when none is."""
    found: Any = _ABSENT
    current: str | None = None
    for line in git.read(["worktree", "list", "--porcelain"]).splitlines():
        if line.startswith("worktree "):
            current = line[len("worktree "):]
            if same_path(current, path):
                found = None
        elif line.startswith("branch refs/heads/") and current is not None and same_path(current, path):
            found = line[len("branch refs/heads/"):]
    return found


def fetch_target(
    project: os.PathLike[str] | str, target: str, remote: str = "origin", *, runner: proc.Runner = proc.run
) -> str:
    """Fetch ``target`` from ``remote`` into the user's checkout and return the commit it points at.

    Only the tracking ref moves: no work tree, index or local branch is
    touched. The fetch carries the user's credentials, so the hooks folder is
    switched off for it (:func:`no_hook_env`).
    """
    if not isinstance(target, str) or _branch(target) is not None:
        raise UsageError(f"not a valid target branch name: {target!r}")
    root = os.path.abspath(str(project))
    git = _reader(root, runner)
    tracking = f"refs/remotes/{remote}/{target}"
    GitWrite(root, runner, env=no_hook_env()).run(
        ["fetch", "--quiet", "--no-tags", "--no-recurse-submodules", remote, target]
    )
    fetched = _commit_of(git, "FETCH_HEAD")
    tracked = _commit_of(git, tracking)
    if fetched is None or tracked != fetched:
        # A narrowed fetch configuration leaves the tracking ref behind.
        raise GitError(
            f"git fetch {remote} {target} did not bring {tracking} up to date; a clone that follows a single "
            f"branch needs git remote set-branches --add {remote} {target}"
        )
    return fetched


def _fresh_target(project: str, git: Git, target: str, remote: str, fetch: bool, runner: proc.Runner) -> str:
    """Commit a new phase branch starts from."""
    tracking = f"refs/remotes/{remote}/{target}"
    if git.remote_url(remote) is not None and fetch:
        return fetch_target(project, target, remote, runner=runner)
    found = _commit_of(git, tracking) or _commit_of(git, f"refs/heads/{target}")
    if found is None:
        raise GitError(f"target branch {target!r} was not found")
    return found


def target_commit(
    project: os.PathLike[str] | str, target: str, remote: str = "origin", *, fetch: bool,
    runner: proc.Runner = proc.run,
) -> str:
    """The commit of ``target`` a new phase would start from.

    With ``fetch`` and a remote it is fetched first, so it is the branch as
    the remote has it now; otherwise it is the branch as this repository
    has it. The checkout plays no part: neither the branch that is checked
    out nor the files of the work tree are looked at.
    """
    root = os.path.abspath(str(project))
    return _fresh_target(root, _reader(root, runner), target, remote, fetch, runner)


# -- a history a shallow clone left out (D-138) ----------------------------------------------


def _boundary(project: os.PathLike[str] | str, runner: proc.Runner) -> tuple[int, int, frozenset[str]] | None:
    """The commits at which a shallow clone was cut off, with what shows that the list was written again; or ``None``."""
    common = Git(str(project), runner=runner).read(["rev-parse", "--git-common-dir"]).strip()
    try:
        with open(Path(str(project)) / common / "shallow", encoding="ascii", errors="replace") as handle:
            facts, cut = os.fstat(handle.fileno()), frozenset(handle.read().split())
    except FileNotFoundError:
        return None
    return (facts.st_ino, facts.st_mtime_ns, cut) if cut else None


def is_shallow(project: os.PathLike[str] | str, *, runner: proc.Runner = proc.run) -> bool:
    return _boundary(project, runner) is not None


def cut_off(
    project: os.PathLike[str] | str, commits: Sequence[str], *, behind: str | None = None, runner: proc.Runner = proc.run
) -> bool:
    """Whether part of the history of ``commits`` is hidden by a boundary of a shallow clone.

    Git shows a commit at such a boundary as one without parents, so every
    answer about what lies behind it is a guess. With ``behind``, a commit
    known to be in the history of all of them, only a boundary on a way that
    does not lead through it counts: what is hidden behind a common commit
    cannot give a newer one.
    """
    found = _boundary(project, runner)
    if found is None:
        return False
    git = Git(str(project), runner=runner, timeout=LOCAL_TIMEOUT)
    roots = git.read(["rev-list", "--max-parents=0", *commits, *([f"^{behind}"] if behind is not None else [])])
    return not found[2].isdisjoint(roots.split())


def settled(
    project: os.PathLike[str] | str, ask: Callable[[], _T], proven: Callable[[_T], bool], *, branches: Sequence[str],
    remote: str = "origin", runner: proc.Runner = proc.run, steps: list[str] | None = None,
) -> _T:
    """The answer of ``ask`` to a question about the history, once ``proven`` says that no boundary could change it.

    This is the one place where an answer is taken from the history of a
    clone that may be shallow (D-183). An answer that is not proven is
    dropped, the history is completed from the remote (more of ``branches``
    first, then all of it) and the question is asked again. An answer also
    counts only when the boundary is the same after it as before it: another
    process can cut the history off at any time. After a few rounds without a
    proven answer this raises, before anything was done with one. Only
    objects and tracking refs are added; ``steps`` collects what was fetched.
    """
    reason = "the remote gave no more of it (it may be shallow itself), or another process keeps cutting it off"
    failed: GitError | None = None
    write = GitWrite(project, runner, env=no_hook_env())
    fetch = ("fetch", "--quiet", "--no-tags", "--no-recurse-submodules")
    for number in range(HISTORY_ROUNDS + 1):
        before = _boundary(project, runner)
        try:
            answer = ask()
            if proven(answer) and _boundary(project, runner) == before:
                return answer
        except GitError as error:
            if before is None and _boundary(project, runner) is None:
                raise  # the history is whole: it is no boundary that stands in the way
            reason = error.message
        if number == HISTORY_ROUNDS or _boundary(project, runner) is None:
            continue
        if not branches or Git(str(project), runner=runner).remote_url(remote) is None:
            reason = f"there is no remote {remote} to fetch it from"
            break
        # More of the branches first: that is often enough, and all of a long history is much to fetch.
        done, failed = False, None
        for branch in dict.fromkeys(branches):
            if done and number > 0:
                break  # one branch brings the whole history of the repository
            try:
                write.run([*fetch, f"--deepen={DEEPEN_BY}" if number == 0 else "--unshallow", remote, branch])
            except GitError as error:
                failed = error  # the branch may be gone, or another process just writes the boundary
                continue
            except ToolTimeout as error:
                raise GitError(_INCOMPLETE.format(reason=error.message)) from None
            done = True
            if steps is not None:
                steps.append("deepen" if number == 0 else "unshallow")
        if done:
            failed = None
    raise GitError(_INCOMPLETE.format(reason=failed.message if failed is not None else reason))


def common_commit(
    project: os.PathLike[str] | str, one: str, other: str, *, runner: proc.Runner = proc.run
) -> str | None:
    """The newest commit both have as far as the clone shows it: no answer yet, see :func:`merge_base`."""
    git = _reader(project, runner)
    done = git.read_raw(["merge-base", one, other])
    found = done.stdout.strip()
    if done.returncode == 0 and is_commit_sha(found):
        return found
    if done.returncode == 1:
        return None
    raise GitError(f"the commits {one[:12]} and {other[:12]} could not be compared: {_git_failure(done)}")


def several_common(
    project: os.PathLike[str] | str, one: str, other: str, *, runner: proc.Runner = proc.run
) -> bool:
    """Whether the clone shows more than one common commit none of which is older than another (a criss-cross)."""
    return len(_reader(project, runner).read_raw(["merge-base", "--all", one, other]).stdout.split()) > 1


def merge_base(
    project: os.PathLike[str] | str, one: str, other: str, *, branches: Sequence[str] = (), remote: str = "origin",
    runner: proc.Runner = proc.run,
) -> str | None:
    """The newest commit both have, ``None`` when they have none; raises when the history does not prove it."""
    return settled(
        project, lambda: common_commit(project, one, other, runner=runner),
        lambda found: not cut_off(project, (one, other), behind=found, runner=runner),
        branches=branches, remote=remote, runner=runner,
    )


def seen_ancestor(project: os.PathLike[str] | str, older: str, newer: str, *, runner: proc.Runner = proc.run) -> bool:
    """Whether the clone shows ``older`` in the history of ``newer``. ``True`` is certain; ``False`` proves nothing."""
    return _reader(project, runner).read_raw(["merge-base", "--is-ancestor", older, newer]).ok


def ancestry(
    project: os.PathLike[str] | str, older: str, newer: str, *, branches: Sequence[str] = (), remote: str = "origin",
    runner: proc.Runner = proc.run,
) -> tuple[bool, list[str]]:
    """Whether ``older`` is in the history of ``newer``, and what was fetched to know it.

    A way that is there is there. That there is none is said only once the
    history proves it; when that cannot be had, this raises.
    """
    steps: list[str] = []
    if seen_ancestor(project, older, newer, runner=runner):
        return True, steps
    git = _reader(project, runner)
    if _commit_of(git, older) is None and is_shallow(project, runner=runner):
        steps += recover_commit(project, older, branches=branches, remote=remote, runner=runner)

    def common() -> str | None:
        return common_commit(project, older, newer, runner=runner) if _commit_of(git, older) is not None else None

    def proven(found: str | None) -> bool:
        # Only the newer side has to be whole. A commit that is nowhere in this clone is in no history that is, and
        # what the older one hides behind itself or behind ``found`` cannot lead to it.
        return not cut_off(project, (newer,), behind=found, runner=runner)

    return settled(project, common, proven, branches=branches, remote=remote, runner=runner, steps=steps) == older, steps


def is_ancestor(
    project: os.PathLike[str] | str, older: str, newer: str, *, branches: Sequence[str] = (), remote: str = "origin",
    runner: proc.Runner = proc.run,
) -> bool:
    """Whether ``older`` is in the history of ``newer``, proven (:func:`ancestry`)."""
    return ancestry(project, older, newer, branches=branches, remote=remote, runner=runner)[0]


def recover_commit(
    project: os.PathLike[str] | str, sha: str, *, branches: Sequence[str], pull: int | None = None, remote: str = "origin",
    runner: proc.Runner = proc.run,
) -> list[str]:
    """Look for a recorded commit on the remote in every way there is, before anybody calls it lost; the steps made.

    By its name, which some hosts refuse; by the branches it may be on; by
    the pull request, whose ref outlives a deleted branch; and in a shallow
    clone by completing the history of the branches, because the commit may
    lie behind the boundary. Whether it is there now, the caller reads.
    """
    git, steps, late = _reader(project, runner), [], None
    if _commit_of(git, sha) is not None or git.remote_url(remote) is None:
        return []
    fetch = ("fetch", "--quiet", "--no-tags", "--no-recurse-submodules")
    write = GitWrite(project, runner, env=no_hook_env())
    names = list(dict.fromkeys(branches))
    plans = [("commit", [*fetch, remote, sha]), *(("branch", [*fetch, remote, name]) for name in names)]
    if pull is not None:
        plans.append(("pull", [*fetch, remote, f"refs/pull/{int(pull)}/head"]))
    more = [("deepen", [*fetch, f"--deepen={DEEPEN_BY}", remote, name]) for name in names]
    more += [("unshallow", [*fetch, "--unshallow", remote, name]) for name in names]
    for number, (name, args) in enumerate([*plans, *more]):
        if number >= len(plans) and not is_shallow(project, runner=runner):
            break
        try:
            write.run(args)
        except GitError:
            continue  # refused, or gone: the next way is tried
        except ToolTimeout as error:
            late = error.message  # another way may bring less
            continue
        steps.append(name)
        if _commit_of(git, sha) is not None:
            return steps
    if late is not None:
        raise GitError(_INCOMPLETE.format(reason=late))  # nobody looked to the end: it is not lost
    return steps


def complete_history(
    project: os.PathLike[str] | str, target: str | None, commit: str, enough: Callable[[], bool], *, remote: str = "origin",
    runner: proc.Runner = proc.run,
) -> list[str]:
    """Bring in what a shallow clone lacks until ``enough`` says so; the steps that were made.

    The commit itself first, then more of the branch ``target``, then all of
    it. Only objects and tracking refs are added: no branch and no file of
    the user changes. Nothing happens in a clone that is not shallow. Without
    a branch only the commit is asked for, which some hosts refuse.
    """
    steps: list[str] = []
    fetch = ("fetch", "--quiet", "--no-tags", "--no-recurse-submodules")
    write = GitWrite(project, runner, env=no_hook_env())
    plans = (
        ("commit", [*fetch, remote, commit]),
        ("deepen", [*fetch, f"--deepen={DEEPEN_BY}", remote, target]),
        ("unshallow", [*fetch, "--unshallow", remote, target]),
    )
    failed: GitError | None = None
    for name, args in plans if target is not None else plans[:1]:
        if enough() or not is_shallow(project, runner=runner):
            return steps
        try:
            write.run(args)
        except GitError as error:
            failed = error  # a host may refuse one of the ways: the next one is tried
            continue
        steps.append(name)
    if failed is not None and not enough():
        raise failed
    return steps


def _fork_point(git: Git, branch: str, target: str, remote: str, runner: proc.Runner) -> str:
    """Where an existing phase branch left the target branch."""
    head = _commit_of(git, f"refs/heads/{branch}")
    for ref in (f"refs/remotes/{remote}/{target}", f"refs/heads/{target}"):
        tip = _commit_of(git, ref)
        if tip is None or head is None:
            continue
        fork = merge_base(git.directory, head, tip, branches=(target,), remote=remote, runner=runner)
        if fork is not None:
            return fork
        break
    raise GitError(f"branch {branch} has no common commit with the target branch {target!r}")


#: The tree without files, by the length of a name (SHA-1 and SHA-256).
_EMPTY_TREES = {
    40: "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
    64: "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321",
}


def fill_files(project: os.PathLike[str] | str, commits: Sequence[str], *, runner: proc.Runner = proc.run) -> None:
    """Let a partial clone (``git clone --filter``) fetch the files of ``commits`` it left out; nothing in any other.

    A copy of such a clone does not know where to fetch from, and Git checks
    a commit out there without the files it lacks, and without an error. A
    read that needs every file of the commit makes Git fetch them together.
    """
    git = Git(str(project), runner=runner, timeout=REMOTE_TIMEOUT, env=no_hook_env())
    if not any(git.read_raw(["config", "--get", key]).ok for key in ("extensions.partialclone", "remote.origin.promisor")):
        return
    for commit in dict.fromkeys(commits):
        if _commit_of(git, commit) is not None:
            git.read(["diff", "--numstat", "--no-renames", _EMPTY_TREES[len(commit)], commit, "--"])


def prepare_phase(
    project: os.PathLike[str] | str,
    *,
    project_id: str,
    phase_id: str,
    target: str,
    remote: str = "origin",
    fetch: bool = True,
    runner: proc.Runner = proc.run,
) -> PhaseWork:
    """Create or find the single branch and work tree of a phase.

    A new branch starts at the freshly fetched target branch of the remote,
    or at the local target branch when there is no remote. A second call
    finds what the first one made and creates nothing, so it needs no
    network. The user's work tree, index and current branch are not used.
    The hooks folder is switched off while the branch and the work tree are
    made (:func:`no_hook_env`): a checkout hook of the repository would run
    with the credentials of the session.
    """
    path = worktree_path(project, project_id, phase_id)
    branch = phase_branch(project_id, phase_id)
    if not is_phase_branch(branch):
        raise UsageError(f"these identifiers do not give a valid branch name: {branch!r}")
    if not isinstance(target, str) or _branch(target) is not None:
        raise UsageError(f"not a valid target branch name: {target!r}")
    if not isinstance(remote, str) or _remote_name(remote) is not None:
        raise UsageError(f"not a remote name: {remote!r}")
    root = os.path.abspath(str(project))
    git = _reader(root, runner)
    top = git.toplevel()
    if top is None or not same_path(top, root):
        raise ProjectError(f"not the top directory of a Git work tree: {root}")

    partial.settle(root, path, branch, runner)
    registered = _registered_branch(git, path)
    exists = _commit_of(git, f"refs/heads/{branch}") is not None
    if registered is not _ABSENT:
        if registered != branch or not exists:
            raise ProjectError(f"the work tree at {path} is not on the phase branch {branch}")
        if not path.is_dir():
            raise ProjectError(f"the work tree at {path} is registered but missing; run `git worktree prune`")
        partial.refuse_partial(root, path, runner)
        return PhaseWork(branch, path, _fork_point(git, branch, target, remote, runner), False)
    if os.path.lexists(path) and (not path.is_dir() or any(path.iterdir())):
        raise ProjectError(f"{path} exists and is not the work tree of this phase")

    write = GitWrite(root, runner, env=no_hook_env())
    if exists:
        base = _fork_point(git, branch, target, remote, runner)
        ensure_excluded(root, runner=runner)
    else:
        base = _fresh_target(root, git, target, remote, fetch, runner)
        ensure_excluded(root, runner=runner)
        write.run(["branch", "--no-track", branch, base])
    _add_worktree(write, path, branch, str(_commit_of(git, f"refs/heads/{branch}")))
    return PhaseWork(branch, path, base, True)


def _add_worktree(write: GitWrite, path: Path, branch: str, sha: str) -> None:
    """Make the work tree, with a note beside it until it is whole (:mod:`gvidanto.partial`)."""
    partial.begin(path, branch, sha)
    try:
        write.run(["worktree", "add", "--quiet", str(path), branch])
    except BaseException:
        partial.failed(path)
        raise
    partial.end(path)


def restore_phase(
    project: os.PathLike[str] | str,
    *,
    project_id: str,
    phase_id: str,
    sha: str,
    target: str | None = None,
    pull: int | None = None,
    remote: str = "origin",
    runner: proc.Runner = proc.run,
) -> PhaseWork:
    """Recreate the branch and the work tree of a phase at ``sha`` in a checkout that has neither.

    This is how a run goes on in another checkout (a handover, P4-AC3): the
    recorded commit comes from the remote, where the phase branch was pushed
    (:func:`recover_commit` looks there in every way), and nothing is guessed. A branch or a work tree that exists is never
    replaced; a commit that is neither here nor on the remote is refused.
    The hooks folder is switched off, as in :func:`prepare_phase`.
    """
    sha = _require_sha(sha, "sha")
    path = worktree_path(project, project_id, phase_id)
    branch = phase_branch(project_id, phase_id)
    if not is_phase_branch(branch):
        raise UsageError(f"these identifiers do not give a valid branch name: {branch!r}")
    if not isinstance(remote, str) or _remote_name(remote) is not None:
        raise UsageError(f"not a remote name: {remote!r}")
    root = os.path.abspath(str(project))
    git = _reader(root, runner)
    top = git.toplevel()
    if top is None or not same_path(top, root):
        raise ProjectError(f"not the top directory of a Git work tree: {root}")
    noted = partial.noted(path)
    if noted is not None and partial.settle(root, path, branch, runner) is None:
        return PhaseWork(branch, path, sha, False)  # it was whole after all
    begun = noted is not None and noted.get("sha") == sha
    if (
        (_commit_of(git, f"refs/heads/{branch}") is not None and not begun)
        or _registered_branch(git, path) is not _ABSENT
    ):
        raise ProjectError(f"the branch {branch} or its work tree exists in this checkout; nothing is restored over it")
    if os.path.lexists(path) and (not path.is_dir() or any(path.iterdir())):
        raise ProjectError(f"{path} exists and is not the work tree of this phase")
    recover_commit(root, sha, branches=[name for name in (branch, target) if name is not None], pull=pull, remote=remote,
                   runner=runner)
    if _commit_of(git, sha) is None:
        raise GitError(f"the recorded commit {sha[:12]} of {branch} is neither in this checkout nor on {remote}")
    ensure_excluded(root, runner=runner)
    write = GitWrite(root, runner, env=no_hook_env())
    partial.begin(path, branch, sha)
    if _commit_of(git, f"refs/heads/{branch}") is None:
        write.run(["branch", "--no-track", branch, sha])
    _add_worktree(write, path, branch, sha)
    return PhaseWork(branch, path, sha, True)


def fresh_checkout(
    origin: os.PathLike[str] | str,
    dest: os.PathLike[str] | str,
    *,
    target: str = "main",
    author_name: str = "Demo Author",
    author_email: str = "demo@example.invalid",
    runner: proc.Runner = proc.run,
) -> Path:
    """A new clone of a sandbox ``origin`` in the new directory ``dest``, at the tip of ``target``.

    It stands for "another environment" in the offline scenarios: nothing of
    an earlier checkout is copied, only what the origin holds.
    """
    if not isinstance(target, str) or _branch(target) is not None:
        raise UsageError(f"not a valid target branch name: {target!r}")
    source = os.path.abspath(str(origin))
    top = Path(os.path.abspath(str(dest)))
    if os.path.lexists(top):
        raise ProjectError(f"the directory for a fresh checkout already exists: {top}")
    top.parent.mkdir(parents=True, exist_ok=True)
    env = checkout_env()
    try:
        GitWrite(source, runner, env=env).run(["clone", "--quiet", "--no-checkout", "--no-hardlinks", source, str(top)])
        _mark_sandbox(top)
        write = GitWrite(top, runner, env=env)
        settings = (
            ("user.name", author_name), ("user.email", author_email),
            ("commit.gpgsign", "false"), ("core.autocrlf", "false"),
        )
        for key, value in settings:
            write.run(["config", "--local", key, value])
        tip = _commit_of(_reader(top, runner), f"refs/remotes/origin/{target}")
        if tip is None:
            raise GitError(f"the origin has no branch {target!r}")
        write.run(["checkout", "--quiet", "--detach", tip])
    except BaseException:
        remove_tree(top)
        raise
    return top


def hook_env() -> dict[str, str]:
    """Environment of a Git command that may run a hook of a phase work tree.

    A hook can be a file the Implementer wrote a moment ago: nobody has
    reviewed it. It gets what a check gets (:func:`proc.reduced_env`), no
    login of the GitHub CLI and no credential helper. The user's Git
    configuration stays in force, because the identity, the signing and the
    line-ending settings of a commit come from it.
    """
    return proc.reduced_env(
        {
            "GH_CONFIG_DIR": os.devnull,
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "credential.helper",
            "GIT_CONFIG_VALUE_0": "",
        }
    )


def checkout_env() -> dict[str, str]:
    """Environment of the Git commands that build a clean checkout.

    The commit that is checked out has not been reviewed, and a hook is no
    part of a clean copy. With a hook path from the user's own configuration,
    Git would run a file of that commit. So the hooks folder is switched off
    here, and what Git still starts from the configuration (a filter, a hook
    defined in the configuration itself) gets the environment of
    :func:`hook_env`.
    """
    env = hook_env()
    env.update({"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_1": "core.hooksPath", "GIT_CONFIG_VALUE_1": os.devnull})
    return env


def commit_all(
    worktree: os.PathLike[str] | str, message: str, *, merging: bool = False, runner: proc.Runner = proc.run,
    accept: Callable[[set[str]], None] | None = None,
) -> str | None:
    """Commit every change of a phase work tree; ``None`` when there is none.

    ``merging`` says that a merge is under way there: its commit is made also
    when the files are those of one side, because it records both.
    ``accept`` is given the files the commit would hold, right before it is
    made, and raises when they are not the ones that were meant.

    The hooks and the signing settings of the repository apply as its owner
    configured them; a refusal surfaces as :class:`GitError`. A hook runs in
    the environment of :func:`hook_env`, without the credentials of the
    session. The message is handed over on standard input.
    """
    if not is_phase_tree(worktree):
        raise ReadOnlyViolation(f"commits are made only inside a phase work tree, not in {worktree}")
    problem = _message(message) if isinstance(message, str) else "a commit message must be text"
    if problem is not None:
        raise UsageError(problem)
    git = tree_reader(worktree, runner)
    if not merging and not git.dirty_paths():
        return None
    missing = []
    for key in ("user.name", "user.email"):
        done = git.read_raw(["config", "--get", key])
        if not (done.ok and done.stdout.strip()):
            missing.append(key)
    if missing:
        raise ProjectError(
            "no Git identity is configured for commits (" + ", ".join(missing) + " missing). Set it in the "
            'project with `git config user.name "Your Name"` and `git config user.email you@example.invalid`.'
        )
    write = GitWrite(worktree, runner, env=hook_env())
    write.run(["add", "-A"])
    if accept is not None:
        listed = git.read_raw(["ls-files", "-z", "--cached"])
        if not listed.ok:
            raise GitError("the files of the next commit could not be listed")
        accept({name for name in listed.stdout.split("\0") if name})
    staged = git.read_raw(["diff", "--cached", "--quiet"])
    if staged.returncode == 0 and not merging:
        return None
    if staged.returncode not in (0, 1):
        raise GitError("git diff --cached failed: " + redact((staged.stderr or staged.stdout).strip()[:500]))
    write.run(["commit", "--quiet", "-F", "-"], input=message)
    return head_sha(worktree, runner=runner)


def push_branch(
    worktree: os.PathLike[str] | str,
    branch: str,
    remote: str = "origin",
    *,
    sha: str | None = None,
    runner: proc.Runner = proc.run,
) -> None:
    """Push one phase branch, never forced, and nothing else.

    With ``sha`` exactly that commit becomes the remote branch, whatever the
    local branch points at by now. A hook runs in the environment of
    :func:`hook_env`; in this version a push goes to a directory only.
    """
    if not is_phase_branch(branch):
        raise ReadOnlyViolation(f"only a phase branch is pushed, not {branch!r}")
    if not isinstance(remote, str) or _remote_name(remote) is not None:
        raise UsageError(f"not a remote name: {remote!r}")
    if sha is not None and not is_commit_sha(sha):
        raise UsageError("a commit to push must be given by its full SHA")
    source = sha if sha is not None else f"refs/heads/{branch}"
    refspec = f"{source}:refs/heads/{branch}"
    GitWrite(worktree, runner, env=hook_env()).run(["push", "--quiet", "--no-follow-tags", remote, refspec])


# -- clean copies and sandboxes -------------------------------------------------


def no_hook_env() -> dict[str, str]:
    """The environment of a Git command that runs with the session's own environment: the hooks folder is off.

    It is used in the user's checkout for the commands that talk to the
    remote and for those that make the branch and the work tree of a phase.
    ``core.hooksPath`` governs the hooks of the hooks folder only. What the
    user's configuration names itself still runs, with this environment: a
    content filter, a file-system monitor (``core.fsmonitor``), and from Git
    2.54 a hook defined in the configuration (``hook.<name>.command``).
    ``docs/PRIVACY.md`` says so.

    The user's own ``GIT_CONFIG_*`` entries stay, and ``core.hooksPath`` is
    added after them, so it wins. Configuration handed down through
    ``GIT_CONFIG_PARAMETERS`` (from ``git -c`` of a parent process) is left
    out: it could name a hook path after ours.
    """
    env = proc.base_env()
    env.pop("GIT_CONFIG_PARAMETERS", None)
    count = env.get("GIT_CONFIG_COUNT", "0")
    number = int(count) if count.isascii() and count.isdigit() and len(count) < 4 else 0
    if number == 0:
        for key in [key for key in env if key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))]:
            del env[key]
    env.update({
        "GIT_CONFIG_COUNT": str(number + 1),
        f"GIT_CONFIG_KEY_{number}": "core.hooksPath",
        f"GIT_CONFIG_VALUE_{number}": os.devnull,
    })
    return env


def push_commit(
    project: os.PathLike[str] | str,
    branch: str,
    *,
    sha: str,
    remote: str = "origin",
    runner: proc.Runner = proc.run,
) -> None:
    """Push one verified commit of a phase branch to a real remote, from the user's checkout.

    This push carries the user's credentials, so it runs where the user
    works, never in the work tree of a phase, with the hooks folder switched
    off: a hook path of the configuration could name a file the Implementer wrote.
    Git accepts it only as a fast-forward; nothing is forced.
    """
    sha = _require_sha(sha, "sha")
    if not is_phase_branch(branch):
        raise UsageError(f"not a phase branch: {branch!r}")
    GitWrite(project, runner, env=no_hook_env()).run(
        ["push", "--quiet", "--no-follow-tags", remote, f"{sha}:refs/heads/{branch}"]
    )


def remove_tree(path: os.PathLike[str] | str) -> None:
    """Delete a directory this module created, read-only files included.

    Git marks its object files read-only, which stops a plain removal on
    Windows.
    """

    def retry(function: Callable[[str], Any], target: str, _error: object) -> None:
        if not os.path.islink(target):
            os.chmod(target, stat.S_IRWXU)
        function(target)

    if not os.path.lexists(path):
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)


def _mark_sandbox(top: Path) -> None:
    write_text_atomic(top / ".git" / SANDBOX_MARKER, "This repository was created by Gvidanto and may be deleted.\n")


def mark_simulator_clone(top: Path) -> None:
    """Mark a fresh clone of the simulated origin as the place where the simulator merges."""
    _mark_sandbox(top)
    write_text_atomic(top / ".git" / SIMULATOR_MARKER,
                      "The simulator of GitHub merges pull requests here; it is deleted after each merge.\n")


def clean_checkout(
    repo: os.PathLike[str] | str,
    sha: str,
    dest: Path,
    *,
    keep_git: bool,
    runner: proc.Runner = proc.run,
) -> Path:
    """A fresh copy of exactly ``sha`` in the new directory ``dest``.

    Nothing of the source work tree is copied: uncommitted changes cannot
    reach a check or a review. The source repository is only read, except that
    a shallow one fetches ``sha`` when it does not have it.
    """
    sha = _require_sha(sha, "sha")
    source = os.path.abspath(str(repo))
    target = Path(os.path.abspath(str(dest)))
    if os.path.lexists(target):
        raise ProjectError(f"the directory for a clean checkout already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    mine = _reader(source, runner)
    if _commit_of(mine, sha) is None and mine.remote_url("origin") is not None and is_shallow(source, runner=runner):
        # A shallow clone gets the commit it never had: the only case in which the source gains an object.
        done = mine.read_raw(["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"])
        branch = done.stdout.strip().partition("/")[2] if done.ok else ""
        complete_history(source, branch or None, sha, lambda: _commit_of(mine, sha) is not None, runner=runner)
    fill_files(source, [sha], runner=runner)
    try:
        env = checkout_env()
        GitWrite(source, runner, env=env).run(
            ["clone", "--quiet", "--no-checkout", "--no-hardlinks", source, str(target)]
        )
        _mark_sandbox(target)
        if _commit_of(_reader(target, runner), sha) is None and _commit_of(_reader(source, runner), sha) is not None:
            # A shallow repository is cloned as its branches show it: a commit that only a tracking ref
            # reaches (the target after a merge) is not in the copy, although the source has it (D-138).
            GitWrite(target, runner, env=env).run([
                "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--update-shallow", "origin", sha,
            ])
        GitWrite(target, runner, env=env).run(["checkout", "--quiet", "--detach", sha])
        if head_sha(target, runner=runner) != sha:
            raise GitError(f"the clean checkout is not at {sha}")
        # Git leaves out a file it cannot read and reports success: a check, a review or a merge would miss it.
        absent = [name for name in _reader(target, runner).read(["ls-files", "-z", "--deleted"]).split("\0") if name]
        if absent:
            raise GitError(f"the copy of {sha[:12]} lacks files of the commit ({len(absent)}, such as {absent[0]!r}): this "
                           "clone does not hold them (a partial clone). Use a clone made without --filter")
        if not keep_git:
            remove_tree(target / ".git")
    except BaseException:
        remove_tree(target)
        raise
    return target


@dataclass(frozen=True)
class Sandbox:
    """A throw-away project with its own remote, both on this machine."""

    #: Bare repository that plays the remote; reached through its path.
    origin: Path
    #: Work tree with one commit on ``target``, already pushed.
    project: Path
    target: str
    base_sha: str


def create_sandbox(
    base: os.PathLike[str] | str,
    files: Mapping[str, str],
    *,
    target: str = "main",
    message: str = "Initial commit",
    author_name: str = "Demo Author",
    author_email: str = "demo@example.invalid",
    runner: proc.Runner = proc.run,
) -> Sandbox:
    """Build a fictional project for the offline demo and for tests.

    ``base`` must be new or empty. The remote is a bare repository given as
    a local path, so no command leaves the machine.
    """
    top = Path(os.path.abspath(str(base)))
    if os.path.lexists(top) and (not top.is_dir() or any(top.iterdir())):
        raise ProjectError(f"a sandbox needs a new or empty directory, not {top}")
    if not isinstance(target, str) or _branch(target) is not None:
        raise UsageError(f"not a valid target branch name: {target!r}")
    if not files:
        raise UsageError("a sandbox needs at least one file for its first commit")
    for name in files:
        parts = Path(name).parts
        if not parts or Path(name).is_absolute() or ".." in parts or parts[0] in (".git", RUN_DIRECTORY):
            raise UsageError(f"not a file path inside the sandbox project: {name!r}")
    origin, project = top / "origin.git", top / "project"
    origin.mkdir(parents=True)
    project.mkdir()
    # A hook is no part of a sandbox. None is copied in from a template directory (``--template=``):
    # the origin would run such a hook when it is pushed to, whatever the pushing side switches off.
    # The runner of the demo also leaves the user's configuration out of these commands.
    env = no_hook_env()
    GitWrite(origin, runner, env=env).run(["init", "--quiet", "--bare", "--template=", f"--initial-branch={target}"])
    write = GitWrite(project, runner, env=env)
    write.run(["init", "--quiet", "--template=", f"--initial-branch={target}"])
    _mark_sandbox(project)
    settings = (
        ("user.name", author_name), ("user.email", author_email),
        ("commit.gpgsign", "false"), ("core.autocrlf", "false"),
    )
    for key, value in settings:
        write.run(["config", "--local", key, value])
    write.run(["remote", "add", "origin", str(origin)])
    for name, text in files.items():
        write_text_atomic(project / name, text)
    write.run(["add", "-A"])
    write.run(["commit", "--quiet", "-F", "-"], input=message)
    write.run(["push", "--quiet", "--no-follow-tags", "origin", f"refs/heads/{target}:refs/heads/{target}"])
    return Sandbox(origin, project, target, head_sha(project, runner=runner))
