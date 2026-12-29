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
    #: With a conflict: the files Git could not put together.
    files: tuple[str, ...] = ()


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

        def together(start: str, args: list[str], text: str) -> tuple[str, tuple[str, ...]]:
            """Merge at ``start`` and commit what came out; the commit, and the files that conflict."""
            write.run(["checkout", "--quiet", "--detach", start])
            try:
                write.run(["merge", "--quiet", "--no-commit", "--no-verify-signatures", *args])
            except GitError:
                files = tuple(_unmerged(git))
                if not files:
                    raise
                write.run(["add", "-A"])
                if "--squash" in args and git.read_raw(["diff", "--cached", "--quiet"]).returncode == 0:
                    return start, files  # Git left every conflicting file as it is at the start
                write.run(["commit", "--quiet", "-F", "-"], input="gvidanto: both sides of a conflict")
                return workspace.head_sha(box, runner=runner), files
            if "--squash" in args and git.read_raw(["diff", "--cached", "--quiet"]).returncode == 0:
                return start, ()
            write.run(["commit", "--quiet", "-F", "-"], input=text)
            return workspace.head_sha(box, runner=runner), ()

        merged, conflict = together(head, ["--no-ff", base], message)
        if method == "merge" and conflict:
            return Update(None, "conflict", keep(merged), conflict)
        whole, whole_conflict = together(base, ["--squash", head], whole_message or message)
        if conflict or whole_conflict:
            return Update(None, "conflict", keep(whole), whole_conflict or conflict)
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


def _unmerged(git: Git) -> list[str]:
    out = git.read(["diff", "--name-only", "-z", "--diff-filter=U"])
    return sorted({path for path in out.split("\0") if path})


def keep_untracked(worktree: os.PathLike[str] | str, commit: str, *, runner: proc.Runner = proc.run) -> None:
    """Raise when putting the files of ``commit`` into the work tree would overwrite something Git does not track.

    Git itself refuses to overwrite a changed file, but not one it was told
    to ignore. In the way of a new file can be a file or a link of its name,
    one that has the name of a directory on the way to it, and anything in a
    directory that has its name. Names are looked up on the disk, so that
    one that differs only in case is found where the disk does not tell them
    apart; a tracked file that only changes its case is not in the way, and
    neither is one that has the content it would get.
    """
    git, root = workspace.tree_reader(worktree, runner), Path(worktree)
    tracked = {name for name in git.read(["ls-files", "-z", "--cached"]).split("\0") if name}
    added = {name for name in git.read(
        ["diff", "--name-only", "-z", "--no-renames", "--diff-filter=A", "HEAD", commit, "--"]).split("\0") if name}
    folded: dict[str, list[str]] = {}
    for name in tracked:
        folded.setdefault(name.casefold(), []).append(name)

    def known(name: str) -> bool:
        if name in tracked:
            return True
        there = os.lstat(root / name)
        return any(os.path.lexists(root / other) and os.path.samestat(os.lstat(root / other), there)
                   for other in folded.get(name.casefold(), ()))

    found: set[str] = set()
    for name in added:
        parts = name.split("/")
        for depth in range(1, len(parts) + 1):
            place = "/".join(parts[:depth])
            path = root / place
            if not os.path.lexists(path):
                break
            if path.is_symlink() or not path.is_dir():
                if not known(place) and not (place == name and _is_from(git, path, commit, name)):
                    found.add(place)
                break
        else:  # a directory has the name of the new file
            for folder, folders, files in os.walk(root / name):
                inside = [*files, *(item for item in folders if os.path.islink(os.path.join(folder, item)))]
                names = [Path(folder, item).relative_to(root).as_posix() for item in inside]
                found.update(item for item in names if not known(item))
    if found:
        raise GitError(f"files Git does not track are in the way: {', '.join(sorted(found)[:5])}")


def _is_from(git: Git, path: Path, commit: str, name: str, *, cut_off: bool = False) -> bool:
    """Whether the file on the disk is ``name`` of ``commit``; with ``cut_off`` also the first part of it.

    Line ends may differ: Git writes them as the user's settings say.
    """
    try:
        wanted = git.read_bytes(["cat-file", "-p", f"{commit}:{name}"])
        there = os.fsencode(os.readlink(path)) if path.is_symlink() else path.read_bytes() if path.is_file() else None
    except (GitError, OSError):
        return False
    if there is None:
        return False
    plain, whole = there.replace(b"\r\n", b"\n"), wanted.replace(b"\r\n", b"\n")
    if cut_off:
        return wanted.startswith(there) or whole.startswith(plain[:-1] if plain.endswith(b"\r") else plain)
    return there == wanted or plain == whole


def undo_partial(worktree: os.PathLike[str] | str, commit: str, *, runner: proc.Runner = proc.run) -> bool:
    """Take back what Git had written of ``commit`` when it was cut off; whether the tree is as before again.

    Git writes the files first and its index last. Every changed file has to
    be one Git was writing or had removed: when one is anything else,
    somebody worked here, and nothing is touched.
    """
    git, root = workspace.tree_reader(worktree, runner), Path(worktree)
    start = workspace.head_sha(worktree, runner=runner)
    dirty = sorted(changed_since(worktree, start, runner=runner))  # each file of a new directory by itself
    if not dirty or staged(worktree, runner=runner):
        return False
    for name in dirty:
        path = root / name
        gone = not os.path.lexists(path) and not has_file(worktree, commit, name, runner=runner)
        if not gone and not _is_from(git, path, commit, name, cut_off=True):
            return False
    for name in dirty:
        put_side(worktree, start, name, runner=runner)
    return not git.dirty_paths()


def move_tree(worktree: os.PathLike[str] | str, commit: str, *, runner: proc.Runner = proc.run) -> None:
    """Move the branch and the files of a phase work tree to ``commit``; nothing Git does not track is overwritten."""
    keep_untracked(worktree, commit, runner=runner)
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
    """Whether the index of the work tree differs from its commit."""
    return workspace.tree_reader(worktree, runner).read_raw(["diff", "--cached", "--quiet"]).returncode == 1


def lay_out_conflict(
    worktree: os.PathLike[str] | str, *, method: str, start: str, base: str, automatic: str,
    runner: proc.Runner = proc.run,
) -> None:
    """Put what Git made of the two sides (``automatic``) into the phase work tree at ``start``, uncommitted.

    With ``merge`` the merge of the target is begun as well, so that its
    commit gets both parents. With ``rebase`` the whole change of the phase
    lies on top of the target as one change: a conflict is resolved once and
    not once for every commit. The sides are not merged a second time here:
    a merge driver or a recorded resolution of the user's repository, which
    the copy did not have, would give other files. It can be repeated after
    an interruption, and Git refuses it over a change somebody made.
    """
    keep_untracked(worktree, automatic, runner=runner)
    write = workspace.GitWrite(worktree, runner, env=workspace.checkout_env())
    if method == "merge" and merge_started(worktree, runner=runner) != base:
        write.run(["merge", "--quiet", "--no-ff", "--no-commit", "--no-verify-signatures", "--strategy=ours", base])
    write.run(["read-tree", "-m", "-u", start, automatic])


def same_files(project: os.PathLike[str] | str, one: str, other: str, *, runner: proc.Runner = proc.run) -> bool:
    """Whether two commits hold the same files."""
    return _same_files(Git(str(project), runner=runner), one, other)


def has_file(project: os.PathLike[str] | str, commit: str, path: str, *, runner: proc.Runner = proc.run) -> bool:
    return Git(str(project), runner=runner).read_raw(["cat-file", "-e", f"{commit}:{path}"]).ok


def put_side(worktree: os.PathLike[str] | str, commit: str, path: str, *, runner: proc.Runner = proc.run) -> None:
    """Give a file of the conflict the state it has in ``commit``, whole; it is deleted when it is not there."""
    if has_file(worktree, commit, path, runner=runner):
        env = {**workspace.checkout_env(), "GIT_LITERAL_PATHSPECS": "1"}
        workspace.GitWrite(worktree, runner, env=env).run(
            ["checkout", "--quiet", "--pathspec-from-file=-", "--pathspec-file-nul", commit], input=path + "\0")
    elif os.path.lexists(Path(worktree) / path):
        os.unlink(Path(worktree) / path)


def outside_conflict(
    worktree: os.PathLike[str] | str, files: list[str], automatic: str, *, runner: proc.Runner = proc.run
) -> list[str]:
    """Files that are not among ``files`` and differ from what Git put together by itself (``automatic``).

    The files as they are now count, whatever was staged or committed on the way.
    """
    return sorted(changed_since(worktree, automatic, runner=runner) - set(files))


def changed_since(worktree: os.PathLike[str] | str, commit: str, *, runner: proc.Runner = proc.run) -> set[str]:
    """The files of the work tree that are not as ``commit`` has them, those Git does not track yet included."""
    git = workspace.tree_reader(worktree, runner)
    changed = {path for path in git.read(
        ["diff", "--name-only", "-z", "--no-renames", "--ignore-submodules=none", commit, "--"]).split("\0") if path}
    return changed | {path for path in git.read(["ls-files", "-z", "--others", "--exclude-standard"]).split("\0") if path}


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
    "METHODS", "Update", "changed_since", "complete_history", "compute", "conflict_markers", "fetch_branch", "has_file",
    "is_ancestor", "is_shallow", "keep_commit", "keep_untracked", "lay_out_conflict", "left_markers", "lines_kept",
    "merge_base", "merge_started", "move_tree", "outside_conflict", "put_side", "replace_branch", "same_files", "staged",
    "undo_partial",
]
