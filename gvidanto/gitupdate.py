"""The Git side of an update of a phase branch, and of a history a shallow clone left out.

A phase branch is brought up to date with its target in a throw-away clone.
Only when that worked is the phase work tree moved to the result, with a
command that Git refuses when it would overwrite a change nobody committed.
So an interruption leaves either the work as it was or the finished result.
When the two sides conflict, the conflict is laid out in the phase work
tree for the Implementer; no work of the phase is lost by that, because
its commits are recorded and, once published, on the remote.

A published branch is replaced by one command only: the phase branch of the
run itself, from exactly the commit that was read there, to exactly the new
one (``--force-with-lease`` with the full SHA). The target branch and the
service branch cannot be named in it.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from gvidanto import proc, workspace
from gvidanto.errors import GitError, ProjectError, ReadOnlyViolation, UsageError
from gvidanto.gitio import Git
from gvidanto.state import phase_branch

#: Ways to bring a phase branch up to date.
METHODS = ("rebase", "merge")

_FETCH = ("fetch", "--quiet", "--no-tags", "--no-recurse-submodules")


@dataclass(frozen=True)
class Update:
    """What bringing a branch up to date came to: its new head, or the reason there is none."""

    head: str | None
    #: ``conflict`` or ``empty`` (the target holds the whole change already) when there is no head.
    problem: str | None = None


def _identity(project: str, runner: proc.Runner) -> dict[str, str]:
    """The identity the commits of the phase are made with, handed to Git in the clone that lacks its settings."""
    git = Git(project, runner=runner, env=workspace.hook_env())
    found = {}
    for key, names in (("user.name", ("GIT_COMMITTER_NAME", "GIT_AUTHOR_NAME")),
                       ("user.email", ("GIT_COMMITTER_EMAIL", "GIT_AUTHOR_EMAIL"))):
        done = git.read_raw(["config", "--get", key])
        value = done.stdout.strip() if done.ok else ""
        if not value:
            raise ProjectError(f"no Git identity is configured for commits ({key} is missing)")
        found.update({name: value for name in names})
    return found


def _is_ancestor(git: Git, older: str, newer: str) -> bool:
    return git.read_raw(["merge-base", "--is-ancestor", older, newer]).ok


def merge_base(project: os.PathLike[str] | str, one: str, other: str, *, runner: proc.Runner = proc.run) -> str | None:
    """The newest commit both have, or ``None``."""
    done = Git(str(project), runner=runner).read_raw(["merge-base", one, other])
    found = done.stdout.strip()
    return found if done.ok and workspace.is_commit_sha(found) else None


def is_ancestor(project: os.PathLike[str] | str, older: str, newer: str, *, runner: proc.Runner = proc.run) -> bool:
    return _is_ancestor(Git(str(project), runner=runner), older, newer)


def compute(
    project: os.PathLike[str] | str, *, scratch: Path, head: str, old_base: str, base: str, method: str, message: str,
    runner: proc.Runner = proc.run,
) -> Update:
    """Bring ``head`` up to date with ``base`` in a throw-away clone; the project only gains the new commits.

    ``rebase`` puts the commits after ``old_base`` on top of ``base``;
    ``merge`` makes a merge commit. No hook runs and no credential is handed
    down. The clone is removed in every case.
    """
    if method not in METHODS:
        raise UsageError(f"not a way to update a branch: {method!r}")
    source = os.path.abspath(str(project))
    scratch.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix="update-", dir=scratch))
    try:
        box = workspace.clean_checkout(source, head, temporary / "clone", keep_git=True, runner=runner)
        with open(box / ".git" / workspace.UPDATE_MARKER, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("Gvidanto brings a phase branch up to date here; this clone may be deleted.\n")
        env = {**workspace.checkout_env(), **_identity(source, runner)}
        if method == "rebase":
            for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL"):
                env.pop(key, None)  # a rebased commit keeps its author
        git, write = Git(str(box), runner=runner, env=env), workspace.GitWrite(box, runner, env=env)
        for commit in (base, old_base):
            if not git.read_raw(["cat-file", "-e", f"{commit}^{{commit}}"]).ok:
                write.run([*_FETCH, "--update-shallow", "origin", commit])
        try:
            if method == "rebase":
                write.run(["rebase", "--quiet", "--onto", base, old_base])
            else:
                write.run(["merge", "--quiet", "--no-ff", "--no-commit", base])
                write.run(["commit", "--quiet", "-F", "-"], input=message)
        except GitError:
            if _unmerged(git):
                return Update(None, "conflict")
            raise
        made = workspace.head_sha(box, runner=runner)
        if not _is_ancestor(git, base, made):
            raise GitError("the updated branch does not contain the target branch")
        if made == base or git.read_raw(["diff", "--quiet", base, made]).returncode == 0:
            return Update(None, "empty")
        workspace.GitWrite(source, runner, env=workspace.no_hook_env()).run([*_FETCH, str(box), made])
        return Update(made)
    finally:
        workspace.remove_tree(temporary)


def conflicted(worktree: os.PathLike[str] | str, *, runner: proc.Runner = proc.run) -> list[str]:
    """The files of the work tree both sides changed in ways Git could not put together."""
    return _unmerged(workspace.tree_reader(worktree, runner))


def _unmerged(git: Git) -> list[str]:
    out = git.read(["diff", "--name-only", "-z", "--diff-filter=U"])
    return sorted({path for path in out.split("\0") if path})


def move_tree(worktree: os.PathLike[str] | str, commit: str, *, runner: proc.Runner = proc.run) -> None:
    """Move the branch and the files of a phase work tree to ``commit``; Git refuses to overwrite a local change."""
    workspace.GitWrite(worktree, runner, env=workspace.checkout_env()).run(["reset", "--keep", "--quiet", commit])
    if workspace.head_sha(worktree, runner=runner) != commit:
        raise GitError(f"the phase work tree is not at {commit[:12]}")


def merge_started(worktree: os.PathLike[str] | str, *, runner: proc.Runner = proc.run) -> str | None:
    """The commit a merge in the work tree brings in, while that merge has no commit yet."""
    done = workspace.tree_reader(worktree, runner).read_raw(["rev-parse", "--verify", "--quiet", "MERGE_HEAD"])
    found = done.stdout.strip()
    return found if done.ok and workspace.is_commit_sha(found) else None


def staged(worktree: os.PathLike[str] | str, *, runner: proc.Runner = proc.run) -> bool:
    """Whether the index of the work tree differs from its commit: a merge writes it last."""
    return workspace.tree_reader(worktree, runner).read_raw(["diff", "--cached", "--quiet"]).returncode == 1


def lay_out_conflict(
    worktree: os.PathLike[str] | str, *, method: str, head: str, base: str, runner: proc.Runner = proc.run
) -> list[str]:
    """Put the two sides together in the phase work tree, uncommitted; the files that conflict.

    With ``merge`` the target is merged into the branch. With ``rebase`` the
    whole change of the phase is put on top of the target as one change: a
    conflict is resolved once and not once for every commit. An empty list
    means that nothing conflicts that way.
    """
    write = workspace.GitWrite(worktree, runner, env=workspace.checkout_env())
    try:
        if method == "merge":
            write.run(["merge", "--quiet", "--no-ff", "--no-commit", base])
        else:
            write.run(["merge", "--quiet", "--squash", "--no-commit", head])
    except GitError:
        found = _unmerged(workspace.tree_reader(worktree, runner))
        if not found:
            raise
        return found
    return []


def outside_conflict(worktree: os.PathLike[str] | str, files: list[str], *, runner: proc.Runner = proc.run) -> list[str]:
    """Files changed since the conflict was laid out that are not among ``files``."""
    git = workspace.tree_reader(worktree, runner)
    changed = {path for path in git.read(["diff", "--name-only", "-z"]).split("\0") if path}
    changed |= {path for path in git.read(["ls-files", "-z", "--others", "--exclude-standard"]).split("\0") if path}
    return sorted(changed - set(files))


def left_markers(worktree: os.PathLike[str] | str, files: list[str]) -> list[str]:
    """The conflicted files that still hold a conflict marker."""
    found = []
    for name in files:
        path = Path(worktree) / name
        if path.is_symlink() or not path.is_file():
            continue
        lines = path.read_bytes().splitlines()
        if any(line.startswith((b"<<<<<<< ", b">>>>>>> ")) for line in lines):
            found.append(name)
    return found


def fetch_branch(project: os.PathLike[str] | str, branch: str, *, remote: str = "origin",
                 runner: proc.Runner = proc.run) -> None:
    """Bring what the remote has of ``branch`` into the object store; no local branch moves."""
    workspace.GitWrite(project, runner, env=workspace.no_hook_env()).run([*_FETCH, remote, branch])


def replace_branch(
    project: os.PathLike[str] | str, *, project_id: str, phase_id: str, branch: str, old: str, new: str,
    credentials: bool, remote: str = "origin", runner: proc.Runner = proc.run,
) -> None:
    """Replace the published branch of this phase: from exactly ``old`` to exactly ``new``, or not at all.

    ``credentials`` says whether the push goes to a host with the session's
    credentials (from the user's checkout, hooks off) or to a directory.
    """
    if branch != phase_branch(project_id, phase_id) or not workspace.is_phase_branch(branch):
        raise ReadOnlyViolation(f"only the branch of the phase itself is replaced, not {branch!r}")
    ref = f"refs/heads/{branch}"
    env: Mapping[str, str] = workspace.no_hook_env() if credentials else workspace.checkout_env()
    workspace.GitWrite(project, runner, env=env).run([
        "push", "--quiet", "--no-follow-tags", f"--force-with-lease={ref}:{old}", remote, f"{new}:{ref}",
    ])


# -- a history a shallow clone left out (D-138) ----------------------------------------------


def is_shallow(project: os.PathLike[str] | str, *, runner: proc.Runner = proc.run) -> bool:
    common = Git(str(project), runner=runner).read(["rev-parse", "--git-common-dir"]).strip()
    path = Path(str(project)) / common / "shallow"
    return path.is_file() and path.stat().st_size > 0


def complete_history(
    project: os.PathLike[str] | str, target: str, commit: str, enough: Callable[[], bool], *, remote: str = "origin",
    runner: proc.Runner = proc.run,
) -> list[str]:
    """Bring in what a shallow clone lacks until ``enough`` says so; the steps that were made.

    The commit itself first, then more of the target branch, then all of
    it. Only objects and tracking refs are added: no branch and no file of
    the user changes. Nothing happens in a clone that is not shallow.
    """
    steps: list[str] = []
    write = workspace.GitWrite(project, runner, env=workspace.no_hook_env())
    plans = (
        ("commit", [*_FETCH, remote, commit]),
        ("deepen", [*_FETCH, f"--deepen={workspace.DEEPEN_BY}", remote, target]),
        ("unshallow", [*_FETCH, "--unshallow", remote, target]),
    )
    failed: GitError | None = None
    for name, args in plans:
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


__all__ = [
    "METHODS", "Update", "complete_history", "compute", "conflicted", "fetch_branch", "is_ancestor", "is_shallow", "lay_out_conflict",
    "left_markers", "merge_base", "merge_started", "move_tree", "outside_conflict", "replace_branch", "staged",
]
