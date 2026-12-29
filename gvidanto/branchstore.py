"""The store on a service branch: the memory of the runs, kept in the repository.

The files are the same as in the local store, and so is everything that
decides what they hold: this class changes only where a change set goes.
A change set becomes one commit on the commit that was read, and the remote
branch is moved to it by a plain push, which Git accepts only as a
fast-forward. A writer that was not first is refused by the remote, gets a
conflict, and reads again.

The directory in the project is a copy of the branch. It is brought up to
date before every read and every change set, and written only after the
push was accepted, so the branch is the record and a crash in between
loses nothing.

The commits are built from objects. No work tree, no index and no
checked-out branch is touched, and the branch shares no history with the
project: it cannot be merged into the target by accident, and nothing here
ever opens a pull request from it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import secrets
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from gvidanto import ghapi, history, proc, writing
from gvidanto.ciwait import asked_wait
from gvidanto.clock import Clock, utc_now
from gvidanto.errors import (
    GitError,
    GitHubError,
    GvidantoError,
    NoActiveRun,
    ProjectError,
    StateError,
    StoreConflict,
    ToolTimeout,
    ValidationError,
)
from gvidanto.gitio import Git
from gvidanto.state import is_project_id, upgrade
from gvidanto.store import (
    BRANCH_LOCK_STALE_SECONDS,
    BRANCH_MARKER_NAME,
    EVENTS_NAME,
    INDEX_NAME,
    RECORD_FOLDERS,
    STATE_NAME,
    LocalStore,
    _read_bytes,
)
from gvidanto.textutil import dump_json, replace_file, write_text_atomic
from gvidanto.workspace import REMOTE_TIMEOUT, GitWrite, is_ancestor, is_commit_sha, no_hook_env, store_branch

#: The file that says which commit of the service branch the directory holds.
MARKER_NAME = BRANCH_MARKER_NAME
#: Which store object made the copy, for as long as no other one has used it.
CLAIM_NAME = "branch-copy-claim"
MARKER_SCHEMA = 1
PROJECTS = "projects"

_FILE_MODE = "100644"
_TREE_MODE = "040000"
_SEGMENT = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,198}[A-Za-z0-9])?\Z")
#: Names that Windows reads as devices, with any extension.
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?\Z", re.IGNORECASE)
_FETCH = ("fetch", "--quiet", "--no-tags", "--no-recurse-submodules")


#: How often a change set is made again when another commit reached the branch between its read and its push.
_OVERTAKEN_TRIES = 6


class _Overtaken(StoreConflict):
    """Another commit reached the branch first. Whether it concerns this change is seen when it is made again."""


#: The name ``_write_bytes`` and the atomic writers give a file until it is complete.
_TEMPORARY = re.compile(r"\.[0-9]+\.tmp\Z")


def _safe_name(name: str) -> bool:
    """Whether a path of the branch may become a file below the store."""
    return all(_SEGMENT.match(part) and not _DEVICE.match(part) for part in name.split("/"))


def _blob_id(data: bytes, like: str) -> str:
    """The object name Git gives ``data`` as a blob, in the hash of ``like`` (SHA-1 or SHA-256)."""
    digest = hashlib.sha1 if len(like) == 40 else hashlib.sha256
    return digest(b"blob %d\0" % len(data) + data).hexdigest()


def _write_bytes(path: Path, data: bytes) -> None:
    writing.replace(path, data, move=replace_file)


class BranchArea:
    """The history on the service branch, as the change set of the store that is open will leave it."""

    atomic = True

    def __init__(self, store: "BranchStore") -> None:
        self._store = store
        self._blobs: dict[str, str] = {}
        if store._base is None:
            return
        for record in store._git.read(["ls-tree", "-r", "-z", store._base]).split("\0"):
            meta, tab, name = record.partition("\t")
            parts = meta.split(" ")
            if tab and len(parts) == 3 and parts[0] == _FILE_MODE and (
                    name == history.INDEX or name.startswith(history.FOLDER + "/")):
                self._blobs[name] = parts[2]

    def _all(self) -> set[str]:
        staged = self._store._open()
        return ({name for name in self._blobs if name not in staged}
                | {name for name, data in staged.items() if data is not None})

    def folders(self) -> list[str]:
        prefix = history.FOLDER + "/"
        return sorted({name.split("/")[1] for name in self._all() if name.startswith(prefix) and name.count("/") > 1})

    def linked(self) -> list[str]:
        return []  # only plain files of the branch are looked at

    def names(self, folder: str) -> list[str]:
        prefix = f"{history.FOLDER}/{folder}/"
        return sorted(name[len(prefix):] for name in self._all() if name.startswith(prefix))

    def read(self, name: str) -> bytes | None:
        staged = self._store._open()
        if name in staged:
            return staged[name]
        blob = self._blobs.get(name)
        return self._store._git.read_bytes(["cat-file", "blob", blob]) if blob is not None else None

    def write(self, name: str, data: bytes) -> None:
        if not _safe_name(name):
            raise ValidationError(f"not a file name of the store: {name!r}")
        self._store._open()[name] = data

    def remove(self, name: str) -> None:
        self._store._open()[name] = None


class BranchStore(LocalStore):
    """Runs kept on the service branch of one target branch.

    ``root`` is ``<project>/.gvidanto`` and ``project`` the user's own
    checkout: every command that talks to the remote runs there, never in
    the work tree of a phase.
    """

    #: The lock is held while Git talks to the remote, which may take long.
    lock_stale_seconds = BRANCH_LOCK_STALE_SECONDS
    #: A reader holds the lock as well, for a look at the remote.
    lock_patience = 10.0

    def __init__(
        self,
        root: Path,
        project: os.PathLike[str] | str,
        *,
        target: str,
        remote: str = "origin",
        clock: Clock = utc_now,
        runner: proc.Runner = proc.run,
        repo: tuple[str, str] | None = None,
        private: Callable[[dict[str, Any]], bool] | None = None,
    ) -> None:
        super().__init__(root, clock)
        self.project = str(project)
        #: Host and repository of the GitHub run this store belongs to, when it is known at the start.
        self.repo = repo
        #: Asks whether the repository of a run (``repo`` of its state) is private now, and raises the error of
        #: GitHub when that cannot be read. Without it, nothing is known and nothing is asked.
        self._private = private
        self._private_now: list[bool | None] = []
        self._unread: GvidantoError | None = None
        self.remote = remote
        self.branch = store_branch(target)
        self._runner = runner
        self._git = Git(self.project, runner=runner, timeout=REMOTE_TIMEOUT)
        # The store's pushes carry the user's credentials: the hooks folder is off for them (D-044).
        self._writer = GitWrite(self.project, runner, env=no_hook_env())
        #: The files of the open change set; ``None`` as content removes a file (only the history does).
        self._staged: dict[str, bytes | None] | None = None
        #: The histories to bring up to date in this checkout once the open change set is on the branch.
        self._local_history: list[tuple[str, dict[str, Any] | None, str | None]] = []
        #: The command the store works for, when a refusal has to name the one the owner may give.
        self.asked: str | None = None
        #: Whether this store has moved the branch of the remote.
        self.wrote = False
        #: What names this object in the claim on a copy it made, and the files it added there.
        self._claim = secrets.token_hex(8).encode("ascii")
        self._added: dict[str, bytes] = {}
        self._base: str | None = None
        #: The state the open change set stores, by run and revision; ``recorded`` once the branch has it.
        self._pending: tuple[str, int] | None = None
        #: The head every read-only call uses inside :meth:`read_only_pinned`.
        self._pinned: str | None = None

    @contextlib.contextmanager
    def _beginning(self, directory: Path, project_id: str) -> Iterator[None]:
        """A new run reaches the branch in one commit, so nothing here can be half of one."""
        yield

    # -- the three ways a file is written: all of them wait for the push -------

    def _name(self, path: Path) -> str:
        return Path(path).relative_to(self.root).as_posix()

    def _open(self) -> dict[str, bytes | None]:
        if self._staged is None:
            raise StateError("the service-branch store writes only inside a change set")
        return self._staged

    def _put(self, path: Path, text: str) -> None:
        self._open()[self._name(path)] = text.encode("utf-8")

    def _put_new(self, path: Path, data: bytes) -> bool:
        staged = self._open()
        name = self._name(path)
        if name in staged or os.path.lexists(path):
            return False
        staged[name] = data
        return True

    def _add(self, path: Path, data: bytes) -> None:
        staged = self._open()
        name = self._name(path)
        before = (staged[name] if name in staged else _read_bytes(Path(path))) or b""
        staged[name] = before + data

    def _current(self, path: Path) -> bytes:
        staged = self._open()
        name = self._name(path)
        return (staged[name] if name in staged else _read_bytes(Path(path))) or b""

    def _keep_history(self, now: str, index: dict[str, Any] | None, project_id: str | None = None) -> None:
        """The history goes to the branch in the same commit as the records, for the runs whose owner allowed it.

        In this checkout it is kept for every run, after the commit was
        accepted. What goes wrong with it is taken out of the change set.
        """
        staged = self._open()
        before = dict(staged)
        try:
            self._export(BranchArea(self), now, index, project_id, upload=True)
        except (OSError, GvidantoError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            staged.clear()
            staged.update(before)
        self._local_history.append((now, index, project_id))

    def _is_private(self, repo: Any) -> bool | None:
        """Whether the repository is private now, read once for each change set."""
        if not self._private_now:
            known, self._unread = None, None
            if self._private is not None and isinstance(repo, dict):
                try:
                    known = self._private(repo)
                except GvidantoError as error:
                    self._unread = error
            self._private_now.append(known)
        return self._private_now[0]

    def _may_upload(self, decided: dict[str, Any]) -> bool:
        """``private`` allows a history only while the repository is: read now, not remembered from the start."""
        if decided["upload"] == "consent":
            return True
        if decided["upload"] != "private":
            return False
        state = self._state_in(self._open())
        return state is not None and self._is_private(state["repo"]) is True

    def _state_in(self, staged: dict[str, bytes | None]) -> dict[str, Any] | None:
        """The state of the run a change set is about: the one whose files it holds, else the one it closes."""
        names = sorted({name.split("/")[1] for name in staged if name.startswith(PROJECTS + "/") and name.count("/") > 1})
        for project_id in names or [self._parse_index(_read_bytes(self.root / INDEX_NAME), self.branch)["active"]]:
            if project_id is None:
                continue
            name = f"{PROJECTS}/{project_id}/{STATE_NAME}"
            data = staged.get(name) or _read_bytes(self.root / name)
            try:
                state = upgrade(json.loads((data or b"").decode("utf-8")))
                if isinstance(state["repo"], dict) and isinstance(state["history"], dict):
                    return state
            except (ValueError, TypeError, KeyError, RecursionError):
                continue
        return None

    def _check_public(self, staged: dict[str, bytes | None]) -> None:
        """Refuse to write into a repository that is public now, unless the owner accepted that for the run (R-STORE-2).

        The start asked the same question once; a repository can be opened
        later. Nothing of the change is written then, here or there, as when
        the push itself fails: the run stands at its last saved step, and
        what was handed in can be handed in again. A visibility that cannot
        be read is refused as well: nobody knows then who would read it.
        """
        if self._private is None:
            return
        state = self._state_in(staged)
        if state is None or state["history"].get("records_public") is True:
            return
        private = self._is_private(state["repo"])
        if private is True:
            return
        lost = "nothing was written and nothing is lost, the run stands at its last saved step"
        own = {
            "pause": "pause the run with --store-public (/gvidanto:pause --store-public); it is then paused and "
            "nothing else happens",
            "archive": "close the run with archive --store-public; it is then closed and nothing else happens",
        }.get(str(self.asked))
        if private is None:
            error = self._unread
            said = f" ({error.message})" if error is not None else ""
            asked = asked_wait(error) if isinstance(error, GitHubError) else None
            again = "when GitHub answers" if asked is None else f"in {math.ceil(asked)} s, as GitHub asks"
            raise ProjectError(
                f"whether the repository is private could not be read{said}, so the records of this run on "
                f"{self.branch} might become public: {lost}. Run the command again {again}"
                + (f". Or accept that the request, the plan and the reviews may be public: {own}" if own else ""),
                detail={"problems": ["visibility: it could not be read"],
                        "retry_after": None if asked is None else math.ceil(asked)},
            )
        accept = own or (
            "resume the run with --store-public (/gvidanto:resume --store-public), which goes on with it; pause and "
            "archive take the same option and do nothing else")
        raise ProjectError(
            f"the repository is public now, and the records of this run on {self.branch} were not accepted there: "
            f"{lost}. Make the repository private again, or accept that the request, the plan and the reviews are "
            f"public: {accept}. What was pushed before is public already",
            detail={"problems": ["visibility: the repository is public"], "option": "--store-public"},
        )

    # -- a change set that was overtaken is made again (D-184) ----------------
    #
    # Every condition of a write (the revision, the generation of the lease,
    # the fence of a session) is read again on the branch as it is then. So a
    # commit that has nothing to do with it costs a second push, and one
    # that moved the run refuses it.

    @staticmethod
    def _again(change: Callable[[], Any]) -> Any:
        for left in reversed(range(_OVERTAKEN_TRIES)):
            try:
                return change()
            except _Overtaken:
                if not left:
                    raise

    def create(self, state: dict[str, Any], *, events: Iterable[dict[str, Any]] = (),
               plan_text: str | None = None) -> dict[str, Any]:
        given, first = list(events), super().create
        return self._again(lambda: first(state, events=given, plan_text=plan_text))

    def save(self, state: dict[str, Any], *, expected_revision: int, events: Iterable[dict[str, Any]] = (),
             closed: bool = False) -> dict[str, Any]:
        given, first = list(events), super().save
        return self._again(lambda: first(state, expected_revision=expected_revision, events=given, closed=closed))

    def archive(self, project_id: str) -> None:
        first = super().archive
        self._again(lambda: first(project_id))

    def append_event(self, project_id: str, event: dict[str, Any], **options: Any) -> None:
        first = super().append_event
        self._again(lambda: first(project_id, event, **options))

    def append_closing(self, project_id: str, event: dict[str, Any]) -> None:
        first = super().append_closing
        self._again(lambda: first(project_id, event))

    def write_source_plan(self, project_id: str, text: str, **options: Any) -> Path:
        first = super().write_source_plan
        return self._again(lambda: first(project_id, text, **options))

    def write_review(self, *args: Any, **options: Any) -> Path:
        first = super().write_review
        return self._again(lambda: first(*args, **options))

    def write_verification(self, *args: Any, **options: Any) -> Path:
        first = super().write_verification
        return self._again(lambda: first(*args, **options))

    def _stands(self, project_id: str, revision: int) -> None:
        self._pending = (project_id, revision)

    # -- one change set is one commit ----------------------------------------

    @contextlib.contextmanager
    def _locked(self) -> Iterator[str]:
        if self._pinned is not None:
            raise StateError("the service-branch store does not write while its head is pinned for reading")
        with super()._locked() as now:
            self._base = self._sync()
            self._staged = {}
            self._pending = None
            self._local_history = []
            self._private_now = []
            try:
                yield now
                staged = self._staged
            finally:
                self._staged = None
            if staged:
                self._publish(staged)
            waiting, self._local_history = self._local_history, []
            self._staged = {}  # nothing is staged: the export reads the records from the files just written
            try:
                for item in waiting:
                    super()._keep_history(*item)
            finally:
                self._staged = None

    def _publish(self, staged: dict[str, bytes | None]) -> None:
        self._check_public(staged)
        base = self._base
        before = self._tree_of(base) if base is not None else None
        tree = self._tree(before, staged)
        if tree == before:
            return  # every file already holds what was written
        # Two writers that say the same in the same second would make one commit, and both would take it for theirs.
        args = ["commit-tree", "-m", f"{self._message(staged)}\n\nwriter: {secrets.token_hex(8)}"]
        if base is not None:
            args += ["-p", base]
        commit = self._writer.run([*args, tree]).stdout.strip()
        if not is_commit_sha(commit):
            raise GitError("git commit-tree did not name a commit")
        self._check_push_target(staged)
        try:
            self._push(commit)
        except (GitError, ToolTimeout) as failure:
            if not self._arrived_at_remote(commit, base, failure):
                raise
        if self._pending is not None:
            self.recorded = self._pending
            if self._pending is not None:
                LocalStore.landed = self._pending
        for name, data in staged.items():
            # The history of this checkout is made after this, by the same rules as in a local store.
            if data is not None and name != history.INDEX and not name.startswith(history.FOLDER + "/"):
                _write_bytes(self.root / name, data)
        self._set_marker(commit)

    def _arrived_at_remote(self, commit: str, base: str | None, failure: GvidantoError) -> bool:
        """Whether a push that reported a failure arrived: what the remote holds now says it.

        Somebody may have written on top of it already. ``False`` when the
        branch is where it was; :class:`_Overtaken` when it holds something
        else; an error that says so when it cannot be read.
        """
        try:
            head = self._remote_head()
        except (GitError, ToolTimeout) as unread:
            raise GitError(
                f"{failure.message}; the service branch could not be read after it ({unread.message}), so it is not "
                "known whether this change was recorded: look at the run (/gvidanto:status) before anything is "
                "handed in again", detail=failure.detail,
            ) from None
        if head == base:
            return False
        if head is not None and (head == commit or self._continues(commit, head)):
            return True
        raise _Overtaken(
            "another writer changed the service branch first; read the state again and retry",
            detail={"read": base, "remote": head},
        ) from None

    def _run_repo(self, staged: dict[str, bytes | None]) -> tuple[str, str] | None:
        """Host and repository of the GitHub run this change set belongs to; ``None`` for a run off GitHub.

        The state of the run says it: the one in this change set, or the one
        the directory holds. A state that cannot be read is not taken as a
        run off GitHub.
        """
        if self.repo is not None:
            return self.repo
        projects = sorted({name.split("/")[1] for name in staged if name.startswith(PROJECTS + "/") and name.count("/") >= 2})
        for project_id in projects:
            name = f"{PROJECTS}/{project_id}/{STATE_NAME}"
            data = staged.get(name)
            if data is None:
                data = _read_bytes(self.root / name)
            if data is None:
                continue
            try:
                repo = json.loads(data.decode("utf-8"))["repo"]
                backend, host, slug = repo["backend"], repo["host"], repo["slug"]
            except (ValueError, TypeError, KeyError):
                raise ProjectError(
                    f"the state of {project_id} cannot be read, so where the service branch is pushed cannot be checked"
                ) from None
            if backend == "rest":
                return str(host), str(slug)
        return None

    def _check_push_target(self, staged: dict[str, bytes | None]) -> None:
        """Refuse the push unless every push URL of the remote is the repository of the GitHub run (D-053).

        The store's push carries the user's credentials, like the push of a
        phase branch, so it is held to the same check.
        """
        repo = self._run_repo(staged)
        if repo is None:
            return
        problem = ghapi.push_target_problem(self._git.push_urls(self.remote), *repo)
        if problem is not None:
            raise ProjectError(
                f"the service branch is not pushed: {problem}; fix the push URL of {self.remote} and retry",
                detail={"problem": problem},
            )

    def _push(self, commit: str) -> None:
        """Move the remote branch to ``commit``. Git accepts it only as a fast-forward."""
        self._writer.run(["push", "--quiet", "--no-follow-tags", self.remote, f"{commit}:refs/heads/{self.branch}"])
        self.wrote = True

    @staticmethod
    def _message(staged: dict[str, bytes | None]) -> str:
        projects = sorted({name.split("/")[1] for name in staged if name.startswith(PROJECTS + "/")})
        if len(projects) != 1 or not is_project_id(projects[0]):
            return "gvidanto: index"
        revision = None
        data = staged.get(f"{PROJECTS}/{projects[0]}/{STATE_NAME}")
        if data is not None:
            with contextlib.suppress(ValueError):
                revision = json.loads(data.decode("utf-8")).get("revision")
        if isinstance(revision, int) and not isinstance(revision, bool):
            return f"gvidanto: {projects[0]} r{revision}"
        return f"gvidanto: {projects[0]}"

    def _tree_of(self, commit: str) -> str:
        tree = self._git.read(["rev-parse", "--verify", "--quiet", f"{commit}^{{tree}}"]).strip()
        if not is_commit_sha(tree):
            raise GitError(f"commit {commit} of the service branch has no tree")
        return tree

    def _entries(self, tree: str | None) -> dict[str, tuple[str, str, str]]:
        entries: dict[str, tuple[str, str, str]] = {}
        if tree is None:
            return entries
        for record in self._git.read(["ls-tree", "-z", tree]).split("\0"):
            if not record:
                continue
            meta, tab, name = record.partition("\t")
            parts = meta.split(" ")
            if not tab or len(parts) != 3:
                raise GitError("git ls-tree answered in a form that cannot be read")
            entries[name] = (parts[0], parts[1], parts[2])
        return entries

    def _tree(self, tree: str | None, changes: dict[str, bytes | None]) -> str:
        """The tree that is ``tree`` with ``changes``; everything else in it stays. ``None`` removes a file."""
        return str(self._subtree(tree, changes, top=True))

    def _subtree(self, tree: str | None, changes: dict[str, bytes | None], *, top: bool = False) -> str | None:
        """One level of :meth:`_tree`; ``None`` for a folder that would be left empty, which Git does not keep."""
        entries = self._entries(tree)
        folders: dict[str, dict[str, bytes | None]] = {}
        for path, data in changes.items():
            head, slash, rest = path.partition("/")
            if not _safe_name(path):
                raise ValidationError(f"not a file name of the store: {path!r}")
            if slash:
                folders.setdefault(head, {})[rest] = data
            elif data is None:
                entries.pop(head, None)
            else:
                entries[head] = (_FILE_MODE, "blob", self._writer.hash_object(data))
        for name, inner in folders.items():
            found = entries.get(name)
            made = self._subtree(found[2] if found and found[1] == "tree" else None, inner)
            if made is None:
                entries.pop(name, None)
            else:
                entries[name] = (_TREE_MODE, "tree", made)
        if not entries and not top:
            return None
        # NUL ends an entry: on no system is a line end rewritten on the way in.
        listing = "".join(f"{mode} {kind} {sha}\t{name}\0" for name, (mode, kind, sha) in sorted(entries.items()))
        try:
            made = self._writer.run(["mktree", "-z"], input=listing).stdout.strip()
        except GitError:
            # A partial clone (``--filter``) lacks the files nobody read, and mktree does not fetch them; a read does.
            present = [self._git.read_raw(["cat-file", "-e", sha]).ok for _, _, sha in entries.values()]
            if not all(present):
                raise
            made = self._writer.run(["mktree", "-z"], input=listing).stdout.strip()
        if not is_commit_sha(made):
            raise GitError("git mktree did not name a tree")
        return made

    # -- the directory follows the branch -------------------------------------

    def _marker(self) -> dict[str, Any] | None:
        data = _read_bytes(self.root / MARKER_NAME)
        if data is None:
            return None
        try:
            value = json.loads(data.decode("utf-8"))
        except (ValueError, RecursionError) as error:
            raise ValidationError(f"{MARKER_NAME} is damaged", problems=[str(error)]) from None
        commit = value.get("commit") if isinstance(value, dict) else ""
        if (
            not isinstance(value, dict)
            or set(value) != {"schema", "remote", "branch", "commit"}
            or value["schema"] != MARKER_SCHEMA
            or not (commit is None or is_commit_sha(commit))
        ):
            raise ValidationError(f"{MARKER_NAME} is not valid", problems=["expected schema, remote, branch, commit"])
        if (value["remote"], value["branch"]) != (self.remote, self.branch):
            raise StoreConflict(
                "this checkout keeps the runs of another service branch",
                detail={"remote": value["remote"], "branch": value["branch"]},
            )
        return value

    def forget(self) -> str | None:
        """Take back the copy of the branch this object made. The branch itself is not touched.

        Only files this object added are removed, under the lock of the store,
        and only while its claim on the copy stands: no other one has used the
        copy since. Otherwise everything stays and the answer says why.
        ``None`` means that nothing of this object is left behind.
        """
        if _read_bytes(self.root / CLAIM_NAME) is None and not self._added:
            return None  # this object made no copy
        kept = "the copy of the service branch stays in this checkout, because "
        try:
            with LocalStore._locked(self):
                if _read_bytes(self.root / CLAIM_NAME) != self._claim:
                    return kept + "another session has used it since"
                if any(_read_bytes(self.root / name) not in (None, data) for name, data in self._added.items()):
                    return kept + "its files were changed since"
                for name in [*self._added, MARKER_NAME, CLAIM_NAME]:
                    writing.remove(self.root / name)
                self._added = {}
        except StoreConflict:
            return kept + "another session holds the lock of the store"
        return None

    def _check_place(self) -> None:
        """This store belongs in the copy of its branch; ``_sync`` checks which one."""

    def _set_marker(self, commit: str | None) -> None:
        value = {"schema": MARKER_SCHEMA, "remote": self.remote, "branch": self.branch, "commit": commit}
        write_text_atomic(self.root / MARKER_NAME, dump_json(value))

    def _has(self, commit: str) -> bool:
        return self._git.read_raw(["cat-file", "-e", f"{commit}^{{commit}}"]).ok

    def _remote_head(self) -> str | None:
        """The commit the remote branch points at now, present in this repository."""
        if self._pinned is not None:
            return self._pinned
        head = self._git.remote_branch_sha(self.branch, self.remote)
        if head is None:
            return None
        if not is_commit_sha(head):
            raise GitError("git ls-remote did not name a commit")
        if not self._has(head):
            self._writer.run([*_FETCH, self.remote, self.branch])
            if not self._has(head):
                raise GitError(f"git fetch did not bring commit {head} of {self.branch}")
        return head

    def _sync(self) -> str | None:
        """Bring the directory to the head of the service branch and return that head.

        ``None`` means the branch does not exist yet. A branch that lost
        commits this checkout has seen is reported, never followed.
        """
        marker = self._marker()
        if marker is None and os.path.lexists(self.root / INDEX_NAME):
            raise StoreConflict("this checkout keeps its runs in the local store; a service branch does not take them over")
        known = marker["commit"] if marker is not None else None
        claim = self.root / CLAIM_NAME
        if marker is not None and _read_bytes(claim) not in (None, self._claim):
            writing.remove(claim)  # used by a second object: the one that made the copy no longer removes it
        head = self._remote_head()
        if head == known:
            if head is not None:
                # The directory is a copy: what is read is what the branch holds, also after a change by hand (F1).
                self._materialize(head)
            if marker is None:
                self._refuse_foreign(self._local_names())
                _write_bytes(claim, self._claim)
                self._set_marker(None)
            return head
        if head is None:
            raise ValidationError(
                "the service branch is gone from the remote", problems=[f"{self.branch}: last seen at {known}"]
            )
        if known is not None and not self._continues(known, head):
            raise ValidationError(
                "the service branch was rewritten: it no longer holds what this checkout read",
                problems=[f"{self.branch}: {head} does not continue {known}"],
            )
        self._materialize(head, new=marker is None)
        self._set_marker(head)
        return head

    def _continues(self, known: str, head: str) -> bool:
        """Whether ``head`` has ``known`` in its history.

        In a shallow clone a commit whose parents were cut off looks like the
        first of its branch. That is no rewritten branch: the clone gets the
        history it lacks first, and only then it is judged (D-138, D-183).
        """
        return is_ancestor(self.project, known, head, branches=(self.branch,), remote=self.remote, runner=self._runner)

    def _refuse_foreign(self, names: list[str]) -> None:
        """Files the branch does not account for, in a checkout that holds no copy of it, are kept."""
        if names:
            raise StoreConflict(
                "this checkout holds files under .gvidanto/projects that are not a copy of the service branch; "
                "nothing was changed. Move them away, or use a separate clone",
                detail={"files": names[:20]},
            )

    def _materialize(self, commit: str, *, new: bool = False) -> None:
        """Make the files of the store in the directory exactly those of ``commit``, all or none.

        The whole tree is checked first and every file that differs is read
        before the first one is written: a tree the store refuses leaves
        nothing behind. A file of the store that the commit does not hold is
        removed, and one that differs from it is replaced, so that a read
        never sees what was written into the copy by hand (review round 1 of
        P4, F1). Files outside the store (the work trees, the exchange area)
        are not touched.
        """
        wanted: list[tuple[str, str]] = []
        for record in self._git.read(["ls-tree", "-r", "-z", commit]).split("\0"):
            if not record:
                continue
            meta, tab, name = record.partition("\t")
            parts = meta.split(" ")
            if not tab or len(parts) != 3:
                raise GitError("git ls-tree answered in a form that cannot be read")
            if name != INDEX_NAME and not name.startswith(PROJECTS + "/"):
                continue  # not a file of the store: it stays on the branch and is not copied
            if parts[0] != _FILE_MODE or parts[1] != "blob" or not _safe_name(name):
                raise ValidationError(
                    "the service branch holds something the store did not write",
                    problems=[f"{name!r}: {parts[1]} with mode {parts[0]}"],
                )
            wanted.append((name, parts[2]))
        stale = []
        for name, blob in wanted:
            found = _read_bytes(self.root / name)
            if found is None or _blob_id(found, blob) != blob:
                stale.append((name, blob))
        contents = [(name, self._git.read_bytes(["cat-file", "blob", blob])) for name, blob in stale]
        names = {name for name, _ in wanted}
        extra = [name for name in self._local_names() if name not in names]
        if new:
            # No copy was here: a file that would be replaced or removed belongs to someone else.
            self._refuse_foreign(extra + [name for name, _ in stale if os.path.lexists(self.root / name)])
            _write_bytes(self.root / CLAIM_NAME, self._claim)
            # Marked as a copy of this commit before its first file: a copy that stops partway is completed
            # by the next command, never taken for a local store or for a branch that does not exist yet.
            self._set_marker(commit)
        ours = _read_bytes(self.root / CLAIM_NAME) == self._claim
        for name, data in contents:
            if ours and (name in self._added or not os.path.lexists(self.root / name)):
                self._added[name] = data
            _write_bytes(self.root / name, data)
        for name in extra:
            writing.remove(self.root / name)
            self._added.pop(name, None)

    def _local_names(self) -> list[str]:
        """The files of the store in the directory, as paths of the branch."""
        found = [INDEX_NAME] if os.path.lexists(self.root / INDEX_NAME) else []
        top = self.root / PROJECTS
        if top.is_dir():
            for directory, _, files in os.walk(top):
                for name in files:
                    if not _TEMPORARY.search(name):  # an unfinished write is no file of the store
                        found.append((Path(directory) / name).relative_to(self.root).as_posix())
        return sorted(found)

    def _refresh(self) -> None:
        if self._staged is None:
            with super()._locked():
                self._base = self._sync()

    # -- reading: the branch first ---------------------------------------------

    def read_index(self) -> dict[str, Any]:
        self._refresh()
        return super().read_index()

    def exists(self, project_id: str) -> bool:
        self._refresh()
        return super().exists(project_id)

    def load(self, project_id: str) -> dict[str, Any]:
        self._refresh()
        return super().load(project_id)

    def events(self, project_id: str) -> list[dict[str, Any]]:
        self._refresh()
        return super().events(project_id)

    def entries(self, project_id: str) -> list[dict[str, Any] | None]:
        self._refresh()
        return super().entries(project_id)

    def _blob_at_head(self, name: str) -> bytes | None:
        """A file as the head of the remote branch holds it, or ``None``.

        Git may fetch the commit into its object store, which updates
        ``FETCH_HEAD`` and the remote-tracking branch; no file of the store
        and no branch or tag is created or changed.
        """
        head = self._remote_head()
        place = f"{head}:{name}"
        if head is None or not self._git.read_raw(["cat-file", "-e", place]).ok:
            return None
        return self._git.read_bytes(["cat-file", "blob", place])

    def read_only_index(self) -> dict[str, Any]:
        """The list of runs as the branch holds it now. No file of the store is created or changed."""
        return self._parse_index(self._blob_at_head(INDEX_NAME), self.branch)

    @contextlib.contextmanager
    def read_only_pinned(self) -> Iterator[None]:
        """Read-only calls inside read the head the branch had when it began: one commit for all of them.

        No change set may start inside: the pinned head is for reading only.
        """
        if self._pinned is not None:
            yield
            return
        self._pinned = self._remote_head()
        try:
            yield
        finally:
            self._pinned = None

    def read_only_run(self, project_id: str) -> dict[str, Any]:
        """Every record of one run as one commit of the branch holds it: one consistent snapshot.

        The head is read once and every file comes from that commit. No file
        of the store, no branch and no tag is created or changed; Git may
        fetch that commit, which updates ``FETCH_HEAD`` and the
        remote-tracking reference of the service branch, as ``status`` does.
        """
        if not is_project_id(project_id):
            raise ValidationError(f"not a project identifier: {project_id!r}")
        head = self._remote_head()
        prefix = f"{PROJECTS}/{project_id}/"
        if head is None:
            raise NoActiveRun(f"there is no stored run {project_id!r}")
        listing = self._git.read_bytes(["ls-tree", "-r", "-z", "--name-only", head, "--", prefix])
        files: dict[str, bytes] = {}
        records: list[str] = []
        for raw in listing.split(b"\0"):
            name = raw.decode("utf-8", "replace")
            if not name.startswith(prefix):
                continue
            relative = name[len(prefix):]
            if not _safe_name(name):
                continue
            if relative in (STATE_NAME, EVENTS_NAME):
                files[relative] = self._git.read_bytes(["cat-file", "blob", f"{head}:{name}"])
            elif relative.split("/", 1)[0] in RECORD_FOLDERS and relative.endswith(".json"):
                records.append(relative)  # counted by the report, not read
        if STATE_NAME not in files:
            raise NoActiveRun(f"there is no stored run {project_id!r}")
        return {"files": files, "records": sorted(records),
                "source": {"store": "branch", "branch": self.branch, "commit": head},
                "consistent": True}

    def read_only_load(self, project_id: str) -> dict[str, Any]:
        """The state as the branch holds it now. No file of the store is created or changed."""
        if not is_project_id(project_id):
            raise ValidationError(f"not a project identifier: {project_id!r}")
        with self.read_only_pinned():
            place = f"{PROJECTS}/{project_id}/"
            data, journal = self._blob_at_head(place + STATE_NAME), self._blob_at_head(place + EVENTS_NAME)
            if data is None and journal is None:
                self._refuse_gone(project_id, self._blob_at_head(INDEX_NAME))
            return self._checked(project_id, data, journal)

    def read_only_journal(self, project_id: str) -> bytes:
        if not is_project_id(project_id):
            raise ValidationError(f"not a project identifier: {project_id!r}")
        return self._blob_at_head(f"{PROJECTS}/{project_id}/{EVENTS_NAME}") or b""

    def _run_files(self, read_only: bool, skip: set[str]) -> dict[str, tuple[bytes, bytes]]:
        """The state and the journal of every run: of the head of the branch, or of the copy just brought to it."""
        if not read_only:
            return super()._run_files(read_only, skip)
        head = self._remote_head()
        if head is None:
            return {}
        found: dict[str, dict[str, bytes]] = {}
        for raw in self._git.read_bytes(["ls-tree", "-r", "-z", "--name-only", head, "--", PROJECTS + "/"]).split(b"\0"):
            parts = raw.decode("utf-8", "replace").split("/")
            if len(parts) == 3 and is_project_id(parts[1]) and parts[1] not in skip and parts[2] in (STATE_NAME, EVENTS_NAME):
                name = "/".join(parts)
                found.setdefault(parts[1], {})[parts[2]] = self._git.read_bytes(["cat-file", "blob", f"{head}:{name}"])
        return {name: (files.get(STATE_NAME, b""), files.get(EVENTS_NAME, b"")) for name, files in found.items()}

    def rebuild_index(self) -> dict[str, Any]:
        raise StateError(f"the list of runs lies on the service branch {self.branch}; it is put back there with a commit")
