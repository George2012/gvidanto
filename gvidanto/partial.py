"""The work tree of a phase whose creation was interrupted (F17).

``git worktree add`` registers a work tree, then fills it file by file. When
it is stopped in between, some files are missing, and a later commit of that
tree would delete them from the project. Before the module makes a work
tree it writes a note beside its place (never inside it): which branch and
commit, and which process makes it. The note goes when the tree is whole.

A tree with a note is judged again before it is used:

* whole: the note goes, and whatever changed in the tree stays;
* a partial copy that holds nothing but the files of its commit, on a branch
  that did not move, made by a process that is gone: it is moved into the
  quarantine of the run directory and made anew;
* anything else: nothing is touched, and what is there is named.

"Gone" is about Git as well: when only the module was killed, its ``git``
and the filters that one started go on filling the tree. On Linux the module
looks for a process that works in the tree or a ``git`` that names it.
Elsewhere nothing may have changed there for a while, longer while an
``index.lock`` is there.

A partial tree without a note (made by an earlier version) proves nothing
about who made it: it is only named.
"""

from __future__ import annotations

import hashlib
import os
import stat
import sys
import time
from pathlib import Path
from typing import Any

from gvidanto import locks, proc, quarantine
from gvidanto.errors import GvidantoError, ProjectError
from gvidanto.gitio import Git
from gvidanto.paths import same_path
from gvidanto.textutil import dump_json, quoted_names, write_text_atomic

#: How old a note must be when nobody can say whether its process still runs, in seconds.
STALE_SECONDS = 1800.0
#: How many files that differ from their commit are looked at for a beginning of it before the copy counts as changed.
_CUT_LIMIT = 32
#: How long nothing may have changed when it cannot be seen whether Git still runs, in seconds: with an
#: ``index.lock``, which Git holds for the whole checkout, and without one.
QUIET_LOCKED_SECONDS = 600.0
QUIET_SECONDS = 10.0


def note_path(worktree: Path) -> Path:
    """Beside the work tree. A phase identifier never starts with a dot, so the name is no phase's."""
    return worktree.with_name(f".making-{worktree.name}.json")


def begin(worktree: Path, branch: str, sha: str) -> None:
    write_text_atomic(note_path(worktree), dump_json({**locks.stamp(), "branch": branch, "sha": sha}))


def failed(worktree: Path) -> None:
    """The creation ended with an error in this process: whatever is there may be judged at once."""
    note = noted(worktree)
    if note is not None:
        write_text_atomic(note_path(worktree), dump_json({**note, "failed": True}))


def end(worktree: Path) -> None:
    try:
        note_path(worktree).unlink()
    except FileNotFoundError:
        pass


def noted(worktree: Path) -> dict[str, Any] | None:
    """The note of a creation that did not end, or ``None``. A damaged note is an empty one."""
    path = note_path(worktree)
    try:
        return locks.fields_of(path.read_bytes())
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:
        return {}


def _workers(worktree: Path) -> bool | None:
    """Whether a process works in ``worktree`` or a ``git`` names it; ``None`` when this system does not say.

    Only the working directory of a process and, for a ``git``, its arguments
    are looked at, and neither is kept.
    """
    if not sys.platform.startswith("linux") or not os.path.exists("/proc/self/cwd"):
        return None
    place = os.fsencode(os.path.realpath(worktree))
    names = {place, os.fsencode(os.path.abspath(worktree))}
    # Twice: a process that starts another one and ends in between is seen the first or the second time.
    for _ in range(2):
        for pid in os.listdir("/proc"):
            if not pid.isdigit() or int(pid) == os.getpid():
                continue
            try:
                where = os.readlink(os.fsencode(f"/proc/{pid}/cwd"))
                if where == place or where.startswith(place + b"/"):
                    return True
                with open(f"/proc/{pid}/comm", "rb") as handle:
                    if handle.read().strip() != b"git":
                        continue
                with open(f"/proc/{pid}/cmdline", "rb") as handle:
                    if names & set(handle.read().split(b"\0")):
                        return True
            except OSError:
                continue  # it ended, or it is another user's: the Git of the module runs as this one
    return False


def _newest(top: Path) -> float:
    """The latest change in and below ``top``, in seconds since the epoch; 0 for nothing there."""
    latest, todo = 0.0, [top]
    while todo:
        path = todo.pop()
        try:
            latest = max(latest, path.lstat().st_mtime)
            if path.is_dir() and not path.is_symlink():
                todo += [Path(item.path) for item in os.scandir(path)]
        except OSError:
            continue
    return latest


def _git_at_work(admin: Path | None, worktree: Path) -> str | None:
    """Why Git may still be making the work tree although the module that started it is gone; else ``None``."""
    working = _workers(worktree)
    if working is not None:
        return "a process still works in it" if working else None
    locked = admin is not None and (admin / "index.lock").exists()
    quiet = QUIET_LOCKED_SECONDS if locked else QUIET_SECONDS
    latest = max([_newest(worktree), *([_newest(admin)] if admin is not None else [])])
    if time.time() - latest <= quiet:
        return (f"something changed there within the last {quiet:.0f} s, so the Git command that makes it may still be "
                "running")
    return None


def _registration(git: Git, project: str, worktree: Path) -> Path | None:
    """Git's own directory for the work tree at ``worktree``, also when the tree is damaged or gone."""
    common = Path(project) / git.read(["rev-parse", "--git-common-dir"]).strip()
    folder = common / "worktrees"
    if not folder.is_dir():
        return None
    for item in sorted(folder.iterdir()):
        try:
            place = (item / "gitdir").read_text(encoding="utf-8", errors="surrogateescape").strip()
        except OSError:
            continue
        if place and same_path(Path(place).parent, worktree):
            return item
    return None


def signs(git: Git, tree: Git, project: str, worktree: Path) -> list[str]:
    """What shows that the checkout of the work tree did not end; an empty list for a whole one.

    ``tree`` reads in the work tree. Changed and new files are no sign.
    """
    admin = _registration(git, project, worktree)
    if admin is None:
        return ["it is not registered as a work tree"]
    # Without its own .git file Git would answer for the repository around the tree.
    pointer = worktree / ".git"
    top = tree.toplevel() if pointer.is_file() and not pointer.is_symlink() else None
    if top is None or not same_path(top, worktree):
        return ["its .git file is missing or names another place"]
    found = []
    if (admin / "index.lock").exists():
        found.append("Git was interrupted while it wrote the index (index.lock)")
    if not (admin / "index").is_file():
        found.append("it has no index")
        return found
    done = tree.read_raw(["status", "--porcelain", "-z", "--no-renames", "--untracked-files=no"])
    if not done.ok:
        return [*found, "Git cannot read it"]
    gone = [item[3:] for item in done.stdout.split("\0") if len(item) > 3 and "D" in item[:2]]
    if gone:
        found.append(f"{len(gone)} file(s) of its commit are missing, such as {quoted_names(gone[:3])}")
    return found


def _is_copy(git: Git, data: bytes, blob: str, budget: list[int]) -> bool:
    """Whether ``data`` is the file ``blob``, with either line end, or the beginning of it (a write that was cut off)."""
    algorithm = "sha256" if len(blob) == 64 else "sha1"

    def name(content: bytes) -> str:
        return hashlib.new(algorithm, b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()

    if not data or name(data) == blob or name(data.replace(b"\r\n", b"\n")) == blob:
        return True
    if budget[0] <= 0:
        return False
    budget[0] -= 1
    whole = git.read_bytes(["cat-file", "-p", blob])
    return whole.startswith(data) or whole.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n").startswith(data)


def foreign_files(git: Git, worktree: Path, sha: str) -> list[str]:
    """Files in ``worktree`` that are not a copy, or the cut-off beginning of a copy, of a file of ``sha``."""
    known: dict[str, tuple[str, str]] = {}
    for entry in git.read(["ls-tree", "-r", "-z", "--full-tree", sha]).split("\0"):
        if entry:
            meta, _, name = entry.partition("\t")
            mode, kind, blob = meta.split()[:3]
            known[name] = (mode if kind == "blob" else "", blob)
    budget = [_CUT_LIMIT]
    found: list[str] = []
    todo = [worktree]
    while todo:
        with os.scandir(todo.pop()) as entries:
            for item in entries:
                name = Path(item.path).relative_to(worktree).as_posix()
                if name == ".git" and item.is_file(follow_symlinks=False):
                    continue
                if item.is_dir(follow_symlinks=False) and known.get(name, ("",))[0] == "":
                    todo.append(Path(item.path))
                    continue
                mode, blob = known.get(name, ("", ""))
                if mode and item.is_symlink():
                    data: bytes | None = os.fsencode(os.readlink(item.path)) if mode == "120000" else None
                elif mode and stat.S_ISREG(item.stat(follow_symlinks=False).st_mode):
                    data = Path(item.path).read_bytes()
                else:
                    data = None
                if data is None or not _is_copy(git, data, blob, budget):
                    found.append(name)
    return sorted(found)


def settle(project: str, worktree: Path, branch: str, runner: proc.Runner) -> dict[str, Any] | None:
    """Judge a work tree whose creation did not end; the note when it has to be made (again), else ``None``.

    ``None`` as well when there is no note, or when the tree turned out to
    be whole. :class:`ProjectError` when it cannot be made anew safely:
    nothing was touched then.
    """
    from gvidanto import workspace

    note = noted(worktree)
    if note is None:
        return None
    git = Git(project, runner=runner)
    tree = workspace.tree_reader(worktree, runner)
    where = f"the work tree {worktree.name} of this run"
    advice = (f". Nothing was changed. Look at {worktree}: keep what is yours, then move the directory away and "
              f"remove {note_path(worktree).name} beside it, and continue")
    who = locks.holder(note)
    try:
        noted_at = os.path.getmtime(note_path(worktree))
    except OSError:
        return None  # its maker finished just now
    if note.get("failed") is not True and not locks.left_behind(note, time.time() - noted_at, STALE_SECONDS):
        raise ProjectError(f"{where} is being made by {locks.describe(note)}; nothing was changed. Continue when it "
                           "is there" + ("" if who == locks.LIVE else f", or remove {note_path(worktree).name}"))
    admin = _registration(git, project, worktree)
    registered = admin is not None
    working = _git_at_work(admin, worktree)
    if working is not None:
        raise ProjectError(f"{where} is not ready: {working}; nothing was changed. Close every shell and program that is "
                           f"open in {worktree}, or wait until Git is done there, then continue")
    present = os.path.lexists(worktree)
    if present and (worktree.is_symlink() or not worktree.is_dir()):
        raise ProjectError(f"{where} is not a directory" + advice)
    if registered and present and not signs(git, tree, project, worktree):
        end(worktree)
        return None
    tip = git.read_raw(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}"]).stdout.strip()
    sha = note.get("sha")
    if note.get("branch") != branch or not workspace.is_commit_sha(sha) or tip not in ("", sha):
        raise ProjectError(f"{where} is incomplete, and its branch moved since it was made" + advice)
    if present:
        try:
            foreign = foreign_files(git, worktree, str(sha))
        except (OSError, GvidantoError) as error:
            raise ProjectError(f"{where} is incomplete and could not be compared with its commit "
                               f"({type(error).__name__})" + advice) from None
        if foreign:
            raise ProjectError(f"{where} is incomplete, and it holds files that are not of its commit: "
                               f"{quoted_names(foreign[:5])}" + advice)
        root = quarantine.run_root(worktree)
        assert root is not None
        try:
            quarantine.put_aside(root, worktree, "partial_worktree",
                                 "its creation was interrupted, and it held only files of its commit")
        except OSError as error:
            raise ProjectError(f"{where} is incomplete and could not be moved aside "
                               f"({error.strerror or type(error).__name__}); a program may have a file in it open"
                               + advice) from None
    if registered:
        workspace.GitWrite(project, runner, env=workspace.no_hook_env()).run(
            ["worktree", "remove", "--force", "-f", str(worktree)])
    return note


def refuse_partial(project: str, worktree: Path, runner: proc.Runner) -> None:
    """Refuse to hand out a work tree without a note that shows the signs of an interrupted checkout."""
    from gvidanto import workspace

    found = signs(Git(project, runner=runner), workspace.tree_reader(worktree, runner), project, worktree)
    if found:
        raise ProjectError(
            f"the work tree at {worktree} is incomplete ({'; '.join(found)}), and nothing shows that Gvidanto left it "
            "so: nothing was changed. When no Git command runs there, move the directory away, remove its "
            "registration with `git worktree prune`, and continue"
        )


__all__ = ["begin", "end", "failed", "foreign_files", "note_path", "noted", "refuse_partial", "settle", "signs"]
