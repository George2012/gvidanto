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
import re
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
    #: With a conflict: a commit of what Git put together by itself, conflict markers included. Every file
    #: outside the conflict has to come out of its resolution as it is there.
    automatic: str | None = None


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
    whole_message: str | None = None, runner: proc.Runner = proc.run,
) -> Update:
    """Bring ``head`` up to date with ``base`` in a throw-away clone; the project only gains the new commits.

    ``merge`` makes a merge commit. ``rebase`` puts the commits after
    ``old_base`` on top of ``base`` one by one, but only when none of them is
    a merge: Git leaves merge commits out, and with them whatever was changed
    in them. With a merge among them, or when the commits one by one do not
    give what the two sides give together, the whole change becomes one
    commit. In every case the files of the result are compared with an
    independent merge of ``head`` and ``base``, and a difference is an error
    and no result. No hook runs and no credential is handed down.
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
        replay = {key: value for key, value in env.items() if not key.startswith("GIT_AUTHOR_")}  # authors stay
        git, write = Git(str(box), runner=runner, env=env), workspace.GitWrite(box, runner, env=env)
        for commit in (base, old_base):
            if not git.read_raw(["cat-file", "-e", f"{commit}^{{commit}}"]).ok:
                write.run([*_FETCH, "--update-shallow", "origin", commit])

        def keep(commit: str) -> str:
            workspace.GitWrite(source, runner, env=workspace.no_hook_env()).run([*_FETCH, str(box), commit])
            return commit

        def together(start: str, args: list[str], text: str) -> tuple[str, bool]:
            """Merge at ``start`` and commit what came out; the commit, and whether the sides conflict."""
            write.run(["checkout", "--quiet", "--detach", start])
            try:
                write.run(["merge", "--quiet", "--no-commit", *args])
            except GitError:
                if not _unmerged(git):
                    raise
                write.run(["add", "-A"])
                write.run(["commit", "--quiet", "-F", "-"], input="gvidanto: both sides of a conflict")
                return workspace.head_sha(box, runner=runner), True
            if "--squash" in args and git.read_raw(["diff", "--cached", "--quiet"]).returncode == 0:
                return start, False
            write.run(["commit", "--quiet", "-F", "-"], input=text)
            return workspace.head_sha(box, runner=runner), False

        merged, conflict = together(head, ["--no-ff", base], message)
        if method == "merge" and conflict:
            return Update(None, "conflict", keep(merged))
        whole, whole_conflict = together(base, ["--squash", head], whole_message or message)
        if conflict or whole_conflict:
            return Update(None, "conflict", keep(whole))
        if _same_files(git, base, merged):
            return Update(None, "empty")
        made = merged if method == "merge" else whole
        merges = git.read(["rev-list", "--count", "--merges", f"{old_base}..{head}"]).strip()
        if method == "rebase" and merges == "0" and _is_ancestor(git, old_base, head):
            write.run(["checkout", "--quiet", "--detach", head])
            try:
                workspace.GitWrite(box, runner, env=replay).run(["rebase", "--quiet", "--onto", base, old_base])
                one_by_one = workspace.head_sha(box, runner=runner)
                if _same_files(git, one_by_one, merged):
                    made = one_by_one
            except GitError:
                pass  # single commits conflict where the whole change does not: it becomes one commit
        if not _same_files(git, made, merged):
            raise GitError("the updated files are not what the phase and the target give together")
        if not _is_ancestor(git, base, made):
            raise GitError("the updated branch does not contain the target branch")
        return Update(keep(made))
    finally:
        workspace.remove_tree(temporary)


def _same_files(git: Git, one: str, other: str) -> bool:
    done = git.read_raw(["diff", "--quiet", "--ignore-submodules=none", one, other, "--"])
    if done.returncode not in (0, 1):
        raise GitError("two commits could not be compared")
    return done.returncode == 0


def conflicted(worktree: os.PathLike[str] | str, *, runner: proc.Runner = proc.run) -> list[str]:
    """The files of the work tree both sides changed in ways Git could not put together."""
    return _unmerged(workspace.tree_reader(worktree, runner))


def _unmerged(git: Git) -> list[str]:
    out = git.read(["diff", "--name-only", "-z", "--diff-filter=U"])
    return sorted({path for path in out.split("\0") if path})


def move_tree(worktree: os.PathLike[str] | str, commit: str, *, runner: proc.Runner = proc.run) -> None:
    """Move the branch and the files of a phase work tree to ``commit``.

    Git refuses to overwrite a changed file. It would overwrite a file it
    was told to ignore, so a file in the way of a new one is refused here.
    """
    git = workspace.tree_reader(worktree, runner)
    added = git.read(["diff", "--name-only", "-z", "--no-renames", "--diff-filter=A", "HEAD", commit, "--"]).split("\0")
    in_the_way = [name for name in added if name and os.path.lexists(Path(worktree) / name)]
    if in_the_way and workspace.head_sha(worktree, runner=runner) != commit:
        raise GitError(f"files Git does not track are in the way: {', '.join(sorted(in_the_way)[:5])}")
    workspace.GitWrite(worktree, runner, env=workspace.checkout_env()).run(["reset", "--keep", "--quiet", commit])
    if workspace.head_sha(worktree, runner=runner) != commit:
        raise GitError(f"the phase work tree is not at {commit[:12]}")


def keep_commit(project: os.PathLike[str] | str, project_id: str, commit: str, *, runner: proc.Runner = proc.run) -> str:
    """Give a commit nobody else names a local branch of the run, so that Git never drops it; its name."""
    name = f"{workspace.BRANCH_PREFIX}{project_id}/kept-{commit[:12]}"
    if not Git(str(project), runner=runner).read_raw(["rev-parse", "--verify", "--quiet", f"refs/heads/{name}"]).ok:
        workspace.GitWrite(project, runner, env=workspace.no_hook_env()).run(["branch", "--no-track", name, commit])
    return name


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


def outside_conflict(
    worktree: os.PathLike[str] | str, files: list[str], automatic: str, *, runner: proc.Runner = proc.run
) -> list[str]:
    """Files that are not among ``files`` and differ from what Git put together by itself (``automatic``).

    The files as they are now count, whatever was staged or committed on the way.
    """
    git = workspace.tree_reader(worktree, runner)
    changed = {path for path in git.read(
        ["diff", "--name-only", "-z", "--no-renames", "--ignore-submodules=none", automatic, "--"]).split("\0") if path}
    changed |= {path for path in git.read(["ls-files", "-z", "--others", "--exclude-standard"]).split("\0") if path}
    return sorted(changed - set(files))


#: A line Git writes between the sides of a conflict: with the usual length, a longer one (nested conflicts) or
#: another one a repository set (``conflict-marker-size``).
_MARKER = re.compile(rb"^(?:<{3,}|\|{3,}|={3,}|>{3,})(?: .*)?\r?$")


def _marker_lines(data: bytes) -> dict[str, int]:
    found: dict[str, int] = {}
    for line in data.split(b"\n"):
        if _MARKER.match(line):
            text = line.rstrip(b"\r").decode("utf-8", errors="backslashreplace")
            found[text] = found.get(text, 0) + 1
    return found


def conflict_markers(
    worktree: os.PathLike[str] | str, files: list[str], sides: tuple[str, str], *, runner: proc.Runner = proc.run
) -> dict[str, dict[str, int]]:
    """The marker lines of the laid-out conflict in each file, with how often the sides themselves hold that line.

    A document may underline a heading with seven equals signs: such a line
    is no leftover as long as it is not there more often than both sides
    together had it.
    """
    git = Git(str(worktree), runner=runner)
    found: dict[str, dict[str, int]] = {}
    for name in files:
        path = Path(worktree) / name
        if path.is_symlink() or not path.is_file():
            continue
        own: dict[str, int] = {}
        for side in sides:
            try:
                there = _marker_lines(git.read_bytes(["cat-file", "-p", f"{side}:{name}"]))
            except GitError:
                there = {}  # the file is not on this side
            for line, count in there.items():
                own[line] = own.get(line, 0) + count
        laid_out = _marker_lines(path.read_bytes())
        found[name] = {line: own.get(line, 0) for line, count in laid_out.items() if count > own.get(line, 0)}
    return found


def left_markers(worktree: os.PathLike[str] | str, markers: Mapping[str, Mapping[str, int]]) -> list[str]:
    """The conflicted files that still hold a line Git wrote between the two sides."""
    found = []
    for name, lines in markers.items():
        path = Path(worktree) / name
        if path.is_symlink() or not path.is_file():
            continue
        now = _marker_lines(path.read_bytes())
        if any(now.get(line, 0) > allowed for line, allowed in lines.items()):
            found.append(name)
    return found


def lines_kept(
    project: os.PathLike[str] | str, base: str, head: str, later: str, path: str, *, runner: proc.Runner = proc.run
) -> bool:
    """Whether ``path`` at ``later`` still holds every line that ``head`` added to it, and dropped what it dropped.

    ``False`` for a file that is not text, or that cannot be read there.
    """
    git = Git(str(project), runner=runner)

    def lines(commit: str) -> dict[bytes, int]:
        try:
            data = git.read_bytes(["cat-file", "-p", f"{commit}:{path}"])
        except GitError:
            return {}
        if b"\0" in data:
            raise ValueError("not text")
        found: dict[bytes, int] = {}
        for line in data.split(b"\n"):
            if line.strip():
                found[line] = found.get(line, 0) + 1
        return found

    try:
        before, made, now = lines(base), lines(head), lines(later)
    except ValueError:
        return False
    for line in {*before, *made}:
        old, new, there = before.get(line, 0), made.get(line, 0), now.get(line, 0)
        if (new > old and there < new) or (new < old and there > new):
            return False
    return True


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
    "METHODS", "Update", "complete_history", "compute", "conflict_markers", "conflicted", "fetch_branch", "is_ancestor", "is_shallow",
    "keep_commit", "lay_out_conflict", "lines_kept",
    "left_markers", "merge_base", "merge_started", "move_tree", "outside_conflict", "replace_branch", "staged",
]
