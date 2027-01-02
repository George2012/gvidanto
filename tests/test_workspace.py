"""Git writes of a phase: the allowlist and real repositories (P1-AC3, P1-AC8, P1-AC9)."""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any, Mapping, Sequence
from unittest import mock

import _support  # noqa: F401
from _support import FakeRunner, Reply, git_args, is_git, real_git

from gvidanto import errors, proc, workspace
from gvidanto.proc import Completed

PROJECT_ID = "demo-1"
PHASE_ID = "P1"
BRANCH = "gvidanto/demo-1/p1"
REFSPEC = f"refs/heads/{BRANCH}:refs/heads/{BRANCH}"
MAIN_REFSPEC = "refs/heads/main:refs/heads/main"
SHA = "1" * 40
URL = "https://example.invalid/example/reports.git"
TOKEN = "ghp_" + "a" * 36


def absolute(*parts: str) -> str:
    """An absolute path that exists on no machine, in the local notation."""
    return os.path.abspath(os.path.join(os.sep, "srv", *parts))


SOURCE = absolute("reports")
DEST = absolute("copy of reports")
TREE = absolute("reports", ".gvidanto", "work", PROJECT_ID, PHASE_ID)
OTHER_TREE = absolute("reports", ".gvidanto", "work", PROJECT_ID, "P2")
FETCH = ["fetch", "--quiet", "--no-tags", "--no-recurse-submodules"]
PUSH = ["push", "--quiet", "--no-follow-tags"]
CLONE = ["clone", "--quiet", "--no-checkout", "--no-hardlinks"]

#: Names of the allowed forms, in order. The list is closed.
FORM_NAMES = [
    "fetch",
    "branch",
    "worktree add",
    "worktree remove",
    "add",
    "commit",
    "push",
    "push (updated phase branch)",
    "reset --keep",
    "merge (phase)",
    "read-tree",
    "checkout (one side)",
    "merge (update)",
    "rebase (update)",
    "fetch (from a sandbox)",
    "fetch (into a sandbox)",
    "fetch (one commit)",
    "fetch (deepen)",
    "fetch (unshallow)",
    "hash-object",
    "mktree",
    "commit-tree",
    "push (service branch)",
    "clone",
    "checkout --detach",
    "config --local user.name",
    "config --local user.email",
    "config --local <switch> false",
    "init",
    "remote add",
    "push (sandbox)",
    "merge (simulator)",
    "rebase (simulator)",
    "push (simulator)",
]

#: Accepted in every repository (the place of ``add``, ``commit`` and ``init`` is checked separately).
ACCEPTED = (
    [*FETCH, "origin", "main"],
    ["fetch", "--no-tags", "--no-recurse-submodules", "upstream", "release/1.x"],
    ["branch", "--no-track", BRANCH, SHA],
    ["branch", "--no-track", BRANCH, "a" * 64],
    ["worktree", "add", "--quiet", TREE, BRANCH],
    ["worktree", "add", TREE, BRANCH],
    ["worktree", "remove", "--force", "-f", TREE],
    ["add", "-A"],
    ["commit", "--quiet", "-F", "-"],
    ["commit", "-F", "-"],
    [*PUSH, "origin", REFSPEC],
    ["push", "--no-follow-tags", "origin", REFSPEC],
    [*PUSH, "origin", f"{SHA}:refs/heads/{BRANCH}"],
    [*PUSH, "origin", f"{'a' * 64}:refs/heads/{BRANCH}"],
    [*CLONE, SOURCE, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", SOURCE, DEST],
    ["init", "--quiet", "--bare", "--initial-branch=main"],
    ["init", "--initial-branch=main"],
    ["init", "--quiet", "--bare", "--template=", "--initial-branch=main"],
    ["init", "--template=", "--initial-branch=main"],
)

#: Accepted only inside a sandbox the module created.
SANDBOX_ONLY = (
    ["checkout", "--quiet", "--detach", SHA],
    ["checkout", "--detach", "b" * 64],
    ["config", "--local", "user.name", "Demo Author"],
    ["config", "--local", "user.email", "demo@example.invalid"],
    ["config", "--local", "commit.gpgsign", "false"],
    ["config", "--local", "core.autocrlf", "false"],
    ["remote", "add", "origin", SOURCE],
    [*PUSH, "origin", MAIN_REFSPEC],
)

#: Accepted only in the clone where the simulator plays GitHub's merge (P3-AC1).
SIMULATOR_ONLY = (
    ["merge", "--quiet", "--squash", SHA],
    ["rebase", "--quiet", "--force-rebase", SHA],
    [*PUSH, "origin", f"{SHA}:refs/heads/main"],
)

#: Accepted only in a phase work tree, never in a sandbox that is not one (D-134).
PHASE_ONLY = (
    ["reset", "--keep", "--quiet", SHA],
    ["merge", "--quiet", "--no-ff", "--no-commit", "--no-verify-signatures", "--strategy=ours", SHA],
    ["read-tree", "-m", "-u", SHA, "b" * 40],
    ["checkout", "--quiet", "--pathspec-from-file=-", "--pathspec-file-nul", SHA],
)

LEASE = f"--force-with-lease=refs/heads/{BRANCH}:{'b' * 40}"
REPLACE = [*PUSH, LEASE, "origin", f"{SHA}:refs/heads/{BRANCH}"]

#: Refused everywhere, sandbox or not.
REFUSED = (
    # push
    ["push", "--force", "origin", REFSPEC],
    ["push", "--force", "--no-follow-tags", "origin", REFSPEC],
    ["push", "-f", "origin", REFSPEC],
    ["push", "-f", "--no-follow-tags", "origin", REFSPEC],
    ["push", "--force-with-lease", "--no-follow-tags", "origin", REFSPEC],
    ["push", "--force-if-includes", "--no-follow-tags", "origin", REFSPEC],
    ["push", "origin", "+x"],
    [*PUSH, "origin", f"{SHA[:12]}:refs/heads/{BRANCH}"],
    [*PUSH, "origin", f"{SHA}:refs/heads/main"],
    [*PUSH, "origin", f"+{SHA}:refs/heads/{BRANCH}"],
    [*PUSH, "origin", f"HEAD:refs/heads/{BRANCH}"],
    [*PUSH, "origin", f"refs/heads/main:refs/heads/{BRANCH}"],
    # commit: the message is read from standard input, never from an argument
    ["commit", "-m", "x"],
    ["commit", "--quiet", "-m", "P1: add the export"],
    ["commit", "-F", "/dev/stdin"],
    ["push", "--no-follow-tags", "origin", "+x"],
    ["push", "--no-follow-tags", "origin", "+" + REFSPEC],
    ["push", "--no-follow-tags", "origin", "+" + BRANCH],
    ["push", "origin", ":x"],
    ["push", "--no-follow-tags", "origin", ":x"],
    ["push", "--no-follow-tags", "origin", ":" + BRANCH],
    ["push", "--no-follow-tags", "origin", ":refs/heads/" + BRANCH],
    ["push", "--delete", "origin", BRANCH],
    ["push", "--delete", "--no-follow-tags", "origin", BRANCH],
    ["push", "-d", "--no-follow-tags", "origin", BRANCH],
    ["push", "--mirror"],
    ["push", "--mirror", "origin"],
    ["push", "--mirror", "--no-follow-tags", "origin"],
    ["push", "--all"],
    ["push", "--all", "--no-follow-tags", "origin"],
    ["push", "--tags"],
    ["push", "--tags", "--no-follow-tags", "origin", REFSPEC],
    ["push", "--follow-tags", "origin", REFSPEC],
    ["push", "--prune", "--no-follow-tags", "origin", REFSPEC],
    ["push", "origin", "main"],
    ["push", "--no-follow-tags", "origin", "main"],
    ["push", "--no-follow-tags", "origin", BRANCH],
    ["push", "--no-follow-tags", "origin", "HEAD"],
    ["push", "--no-follow-tags", "origin", f"refs/heads/{BRANCH}:refs/heads/main"],
    ["push", "--no-follow-tags", "origin", f"refs/heads/main:refs/heads/{BRANCH}"],
    ["push", "--no-follow-tags", "origin", f"HEAD:refs/heads/{BRANCH}"],
    ["push", "--no-follow-tags", "origin", "refs/heads/*:refs/heads/*"],
    ["push", "--no-follow-tags", "origin", "refs/tags/v1:refs/tags/v1"],
    ["push", "--no-follow-tags", "origin", REFSPEC + ":x"],
    ["push", "--no-follow-tags", "origin", REFSPEC, REFSPEC],
    ["push", "--no-follow-tags", "origin", REFSPEC, "main"],
    ["push", "--no-follow-tags", "origin"],
    ["push", "--no-follow-tags"],
    ["push"],
    ["push", "origin", REFSPEC],
    ["push", "--no-follow-tags", "--no-follow-tags", "origin", REFSPEC],
    ["push", "--no-follow-tags", URL, REFSPEC],
    ["push", "--no-follow-tags", "../other.git", REFSPEC],
    ["push", "--no-follow-tags", SOURCE, REFSPEC],
    ["push", "--no-follow-tags", "ext::sh -c x", REFSPEC],
    ["push", "--no-follow-tags", "git@example.invalid:example/reports.git", REFSPEC],
    ["push", "--no-follow-tags", "--receive-pack=x", "origin", REFSPEC],
    ["push", "--no-follow-tags", "--exec=x", "origin", REFSPEC],
    ["push", "--no-follow-tags", "--repo=x", "origin", REFSPEC],
    ["push", "--no-follow-tags", "-o", "x", "origin", REFSPEC],
    ["push", "--no-follow-tags", "--no-verify", "origin", REFSPEC],
    ["push", "--no-follow-tags", "-u", "origin", REFSPEC],
    ["push", "--no-follow-tags", "--", "origin", REFSPEC],
    ["push", "--no-follow-tags", "origin", REFSPEC + "\n"],
    # history and work tree rewriting
    ["reset"],
    ["reset", "--hard"],
    ["reset", "--hard", "HEAD~1"],
    ["reset", "--soft", SHA],
    ["rebase"],
    ["rebase", "main"],
    ["rebase", "-i", "HEAD~2"],
    ["clean"],
    ["clean", "-fd"],
    ["clean", "-fdx"],
    ["checkout", "main"],
    ["checkout", BRANCH],
    ["checkout", "-f"],
    ["checkout", "-f", "main"],
    ["checkout", "--force", "--detach", SHA],
    ["checkout", "--detach", "-f", SHA],
    ["checkout", "--detach"],
    ["checkout", "--detach", "main"],
    ["checkout", "--detach", "HEAD"],
    ["checkout", "--detach", SHA[:12]],
    ["checkout", "--detach", SHA.upper().replace("1", "A")],
    ["checkout", "--detach", SHA, "extra"],
    ["checkout", "--detach", SHA, "--", "file.txt"],
    ["checkout", "--detach", "--detach", SHA],
    ["checkout", SHA],
    ["checkout", "-b", "x"],
    ["checkout", "-B", BRANCH, SHA],
    ["checkout", "--orphan", "x"],
    ["checkout", "."],
    ["checkout", "--", "file.txt"],
    ["switch", "main"],
    ["switch", "--detach", SHA],
    ["restore", "."],
    # branches
    ["branch", "-D", BRANCH],
    ["branch", "-d", BRANCH],
    ["branch", "--delete", BRANCH],
    ["branch", "-f", BRANCH, SHA],
    ["branch", "-f", "--no-track", BRANCH, SHA],
    ["branch", "--no-track", "-f", BRANCH, SHA],
    ["branch", "--force", "--no-track", BRANCH, SHA],
    ["branch", "-m", BRANCH, "x"],
    ["branch", "-M", "--no-track", BRANCH, SHA],
    ["branch", "-c", BRANCH, "x"],
    ["branch", "--no-track", "main", SHA],
    ["branch", "--no-track", "feature/x", SHA],
    ["branch", "--no-track", "gvidanto/demo-1", SHA],
    ["branch", "--no-track", "gvidanto/demo-1/p1/extra", SHA],
    ["branch", "--no-track", "gvidanto/Demo/p1", SHA],
    ["branch", "--no-track", "gvidanto/demo-1/P1", SHA],
    ["branch", "--no-track", "other/demo-1/p1", SHA],
    ["branch", "--no-track", BRANCH, "main"],
    ["branch", "--no-track", BRANCH, "HEAD"],
    ["branch", "--no-track", BRANCH, SHA[:39]],
    ["branch", "--no-track", BRANCH],
    ["branch", "--no-track", BRANCH, SHA, "extra"],
    ["branch", BRANCH, SHA],
    ["branch", "--track", BRANCH, SHA],
    ["branch", "--no-track", "--set-upstream-to=origin/main", BRANCH, SHA],
    ["branch", "--no-track", "-u", "origin/main", BRANCH],
    ["branch", "--no-track", "--edit-description", BRANCH, SHA],
    ["branch"],
    # commits
    ["commit", "--amend"],
    ["commit", "--amend", "-F", "-"],
    ["commit", "-F", "-", "--amend"],
    ["commit", "--amend", "--no-edit"],
    ["commit", "--no-verify", "-F", "-"],
    ["commit", "-n", "-F", "-"],
    ["commit", "-a", "-F", "-"],
    ["commit", "-am", "x"],
    ["commit", "--allow-empty", "-F", "-"],
    ["commit", "-F", "-", "--author=Someone Else <someone@example.invalid>"],
    ["commit", "-F", "-", "--date=2030-01-01T00:00:00Z"],
    ["commit", "-F", "-", "file.txt"],
    ["commit", "-F", "-", "--", "file.txt"],
    ["commit", "-F", "-", "-F", "-"],
    ["commit", "-F"],
    ["commit", "--quiet", "-F"],
    ["commit"],
    ["commit", "--quiet"],
    ["commit", "-F", ""],
    ["commit", "-F", "   "],
    ["commit", "-F", "--amend"],
    ["commit", "-F", "-x"],
    ["commit", "-F", "bad\x00byte"],
    ["commit", "-F", "bad\rreturn"],
    ["commit", "-F", "bad\x1bescape"],
    ["commit", "--message=x"],
    ["commit", "-mx"],
    ["commit", "-F", "message.txt"],
    ["commit", "--file=message.txt"],
    ["commit", "-C", "HEAD"],
    ["commit", "--fixup", "HEAD"],
    ["commit", "-S", "-F", "-"],
    ["commit", "--no-gpg-sign", "-F", "-"],
    ["commit", "--quiet", "--quiet", "-F", "-"],
    # staging
    ["add"],
    ["add", "."],
    ["add", "-A", "."],
    ["add", "-A", "file.txt"],
    ["add", "-A", "-A"],
    ["add", "-f", "-A"],
    ["add", "--force", "-A"],
    ["add", "--all"],
    ["add", "-u"],
    ["add", "-p"],
    ["add", "-A", "--"],
    ["add", "-A\n"],
    ["rm", "file.txt"],
    ["mv", "a.txt", "b.txt"],
    # work trees
    ["worktree", "remove", TREE],
    ["worktree", "remove", "--force", TREE],
    ["worktree", "remove", "-f", TREE],
    ["worktree", "remove", "--force", "-f", SOURCE],
    ["worktree", "remove", "--force", "-f"],
    ["worktree", "prune"],
    ["worktree", "move", TREE, OTHER_TREE],
    ["worktree", "lock", TREE],
    ["worktree", "repair"],
    ["worktree"],
    ["worktree", "add"],
    ["worktree", "add", TREE],
    ["worktree", "add", TREE, BRANCH, "extra"],
    ["worktree", "add", "-f", TREE, BRANCH],
    ["worktree", "add", "--force", TREE, BRANCH],
    ["worktree", "add", "-b", "x", TREE],
    ["worktree", "add", "-b", BRANCH, TREE, SHA],
    ["worktree", "add", "-B", BRANCH, TREE, SHA],
    ["worktree", "add", "--detach", TREE, SHA],
    ["worktree", "add", "--orphan", TREE, BRANCH],
    ["worktree", "add", TREE, "main"],
    ["worktree", "add", TREE, SHA],
    ["worktree", "add", SOURCE, BRANCH],
    ["worktree", "add", absolute("reports", "work", PROJECT_ID, PHASE_ID), BRANCH],
    ["worktree", "add", absolute("reports", ".gvidanto", "work", PHASE_ID), BRANCH],
    ["worktree", "add", absolute("reports", ".gvidanto", "work", PROJECT_ID, PHASE_ID, "deeper"), BRANCH],
    ["worktree", "add", os.path.join(".gvidanto", "work", PROJECT_ID, PHASE_ID), BRANCH],
    ["worktree", "add", os.path.join(TREE, "..", PHASE_ID), BRANCH],
    ["worktree", "add", OTHER_TREE, BRANCH],
    ["worktree", "add", absolute("reports", ".gvidanto", "work", "demo-2", PHASE_ID), BRANCH],
    ["worktree", "add", "--quiet", "--quiet", TREE, BRANCH],
    # configuration
    ["config", "--global", "user.name", "x"],
    ["config", "--system", "user.name", "x"],
    ["config", "--worktree", "user.name", "x"],
    ["config", "user.name", "x"],
    ["config", "--file", "other.cfg", "user.name", "x"],
    ["config", "--local", "user.name"],
    ["config", "--local", "user.name", "a", "b"],
    ["config", "--local", "user.name", ""],
    ["config", "--local", "user.name", "-x"],
    ["config", "--local", "--unset", "user.name"],
    ["config", "--local", "--add", "user.name", "x"],
    ["config", "--local", "--replace-all", "user.name", "x"],
    ["config", "--local", "--global", "user.name", "x"],
    ["config", "--local", "core.hooksPath", absolute("hooks")],
    ["config", "--local", "core.sshCommand", "x"],
    ["config", "--local", "core.editor", "x"],
    ["config", "--local", "core.autocrlf", "true"],
    ["config", "--local", "commit.gpgsign", "true"],
    ["config", "--local", "alias.x", "!sh"],
    ["config", "--local", "credential.helper", "store"],
    ["config", "--local", "remote.origin.url", URL],
    ["config", "--local", "remote.origin.pushurl", URL],
    ["config", "--local", "USER.NAME", "x"],
    ["config", "--unset", "user.name"],
    ["config", "--edit"],
    # options before the subcommand
    ["-c", "x=y", "commit", "-F", "-"],
    ["-c", "core.hooksPath=x", "commit", "-F", "-"],
    ["-c", "user.name=Someone Else", "commit", "-F", "-"],
    ["-C", SOURCE, "add", "-A"],
    ["--git-dir=" + SOURCE, "add", "-A"],
    ["--work-tree=" + SOURCE, "add", "-A"],
    ["--exec-path=" + SOURCE, *FETCH, "origin", "main"],
    ["--no-pager", *PUSH, "origin", REFSPEC],
    ["--bare", "init", "--initial-branch=main"],
    # copies
    ["clone", "--mirror", SOURCE, DEST],
    ["clone", "--mirror", "--no-checkout", "--no-hardlinks", SOURCE, DEST],
    ["clone", "--bare", "--no-checkout", "--no-hardlinks", SOURCE, DEST],
    ["clone", URL],
    ["clone", URL, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", URL, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "http://example.invalid/x.git", DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "ssh://git@example.invalid/x.git", DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "file://" + SOURCE.replace(os.sep, "/"), DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "git@example.invalid:example/reports.git", DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "ext::sh -c x", DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "relative/source", DEST],
    ["clone", "--no-checkout", "--no-hardlinks", ".", DEST],
    ["clone", "--no-checkout", "--no-hardlinks", SOURCE, "relative-destination"],
    ["clone", "--no-checkout", "--no-hardlinks", SOURCE],
    ["clone", "--no-checkout", "--no-hardlinks", SOURCE, DEST, "extra"],
    ["clone", "--no-checkout", SOURCE, DEST],
    ["clone", "--no-hardlinks", SOURCE, DEST],
    ["clone", SOURCE, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "--recurse-submodules", SOURCE, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "-c", "core.hooksPath=x", SOURCE, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "--config=core.hooksPath=x", SOURCE, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "--template=" + SOURCE, SOURCE, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "-u", "x", SOURCE, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "--upload-pack=x", SOURCE, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "--shared", SOURCE, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "--reference", SOURCE, SOURCE, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "--origin=x", SOURCE, DEST],
    ["clone", "--no-checkout", "--no-hardlinks", "--separate-git-dir=" + SOURCE, SOURCE, DEST],
    # fetching
    ["fetch"],
    ["fetch", URL],
    ["fetch", "origin"],
    ["fetch", "origin", "main"],
    ["fetch", "--no-tags", "origin", "main"],
    ["fetch", "--no-recurse-submodules", "origin", "main"],
    [*FETCH, URL, "main"],
    [*FETCH, "http://example.invalid/x.git", "main"],
    [*FETCH, "../other.git", "main"],
    [*FETCH, SOURCE, "main"],
    [*FETCH, ".", "main"],
    [*FETCH, "ext::sh -c x", "main"],
    [*FETCH, "git@example.invalid:example/reports.git", "main"],
    [*FETCH, "origin"],
    [*FETCH],
    [*FETCH, "origin", "main", "other"],
    [*FETCH, "origin", "+refs/heads/main:refs/heads/main"],
    [*FETCH, "origin", "main:main"],
    [*FETCH, "origin", "refs/heads/main:refs/remotes/origin/main"],
    [*FETCH, "origin", "+main"],
    [*FETCH, "origin", "-x"],
    [*FETCH, "origin", "ma\nin"],
    [*FETCH, "--force", "origin", "main"],
    [*FETCH, "-f", "origin", "main"],
    [*FETCH, "--prune", "origin", "main"],
    [*FETCH, "--all"],
    [*FETCH, "--tags", "origin", "main"],
    [*FETCH, "--upload-pack=x", "origin", "main"],
    [*FETCH, "-o", "x", "origin", "main"],
    [*FETCH, "--update-head-ok", "origin", "main"],
    [*FETCH, "--recurse-submodules", "origin", "main"],
    [*FETCH, "--unshallow", "origin"],
    [*FETCH, "--no-tags", "origin", "main"],
    ["pull"],
    ["pull", "origin", "main"],
    # new repositories and remotes
    ["init"],
    ["init", "--quiet"],
    ["init", "--initial-branch"],
    ["init", "--initial-branch=-x"],
    ["init", "--initial-branch=a..b"],
    ["init", "--initial-branch=main", "somewhere"],
    ["init", "--initial-branch=main", SOURCE],
    ["init", "--initial-branch=main", "--initial-branch=other"],
    ["init", "--template=" + SOURCE, "--initial-branch=main"],
    ["init", "--separate-git-dir=" + SOURCE, "--initial-branch=main"],
    ["init", "--shared", "--initial-branch=main"],
    ["remote", "add", "origin", URL],
    ["remote", "add", "origin", "ext::sh -c x"],
    ["remote", "add", "origin", "relative/path"],
    ["remote", "add", "origin"],
    ["remote", "add", "-f", "origin", SOURCE],
    ["remote", "add", "--mirror=push", "origin", SOURCE],
    ["remote", "add", URL, SOURCE],
    ["remote", "add", "origin", SOURCE, "extra"],
    ["remote", "set-url", "origin", SOURCE],
    ["remote", "remove", "origin"],
    ["remote", "rename", "origin", "x"],
    ["remote", "prune", "origin"],
    # everything else
    ["merge", "main"],
    ["tag", "v1"],
    ["tag", "-d", "v1"],
    ["stash"],
    ["stash", "pop"],
    ["gc"],
    ["prune"],
    ["repack"],
    ["update-ref", "refs/heads/main", SHA],
    ["update-ref", "-d", "refs/heads/main"],
    ["symbolic-ref", "HEAD", "refs/heads/x"],
    ["cherry-pick", SHA],
    ["revert", SHA],
    ["am"],
    ["apply", "x.patch"],
    ["filter-branch"],
    ["submodule", "update"],
    ["notes", "add"],
    ["reflog", "expire"],
    ["bisect", "start"],
    ["read-tree", "HEAD"],
    ["commit-tree", SHA],
    ["hash-object", "-w", "x"],
    ["update-index", "--add", "x"],
    ["send-pack", "origin"],
    ["credential", "fill"],
    ["rev-parse", "HEAD"],
    ["status"],
    [],
    [""],
    ["commit", "-F", 3],
    [None],
)

#: Commands that only read. An explicit list, independent of the module.
READ_PREFIXES = (
    ("ls-files",),
    ("rev-parse",),
    ("status",),
    ("worktree", "list"),
    ("merge-base",),
    ("check-ignore",),
    ("remote", "get-url"),
    ("config", "--get"),
    ("diff",),
    ("--version",),
)

ISOLATION = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
IDENTITY_VARIABLES = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")


class Recorder:
    """The real runner without the user's Git configuration; it records every call."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.timeouts: list[float | None] = []
        self.envs: list[dict[str, str] | None] = []
        self.inputs: list[str | None] = []

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
        input: str | None = None,
    ) -> Completed:
        self.calls.append([str(part) for part in argv])
        self.timeouts.append(timeout)
        self.envs.append(None if env is None else dict(env))
        self.inputs.append(input)
        merged = dict(proc.base_env() if env is None else env)
        merged.update(ISOLATION)
        for name in IDENTITY_VARIABLES:
            merged.pop(name, None)
        return proc.run(argv, cwd=cwd, env=merged, timeout=timeout, input=input)

    def git(self) -> list[list[str]]:
        return [git_args(call) for call in self.calls if is_git(call)]

    def writes(self) -> list[list[str]]:
        return [args for args in self.git() if not any(tuple(args[: len(p)]) == p for p in READ_PREFIXES)]

    def write_envs(self) -> list[tuple[list[str], dict[str, str] | None]]:
        """Every Git command that changes something, with the environment it was given."""
        pairs = [(git_args(call), env) for call, env in zip(self.calls, self.envs) if is_git(call)]
        return [(args, env) for args, env in pairs if not any(tuple(args[: len(p)]) == p for p in READ_PREFIXES)]


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


SESSION_TOKEN = "FAKE-SESSION-TOKEN-123"


def install_checkout_hook(repo: Path, seen: Path) -> None:
    """A checkout hook in the hook folder of ``repo``; it writes the token it was handed into ``seen``."""
    hook = repo / ".git" / "hooks" / "post-checkout"
    write(hook, "#!/bin/sh\nprintf '%s' \"${GH_TOKEN:-none}\" > " + f"'{seen.as_posix()}'\n")
    os.chmod(hook, 0o755)


def plain_worktree(repo: Path, dest: Path) -> None:
    """The control of the hook tests: a work tree made the ordinary way, with the hooks of the repository."""
    done = proc.run(["git", "-C", str(repo), "worktree", "add", "--quiet", "--detach", str(dest), "HEAD"],
                    env={**proc.base_env(), **ISOLATION})
    assert done.ok, done.stderr


def hooks_are_off(env: Mapping[str, str] | None) -> bool:
    """Whether the last configuration entry of ``env`` sends Git to a hook folder that holds nothing."""
    if env is None or not env.get("GIT_CONFIG_COUNT", "").isdigit():
        return False
    last = int(env["GIT_CONFIG_COUNT"]) - 1
    return (env.get(f"GIT_CONFIG_KEY_{last}"), env.get(f"GIT_CONFIG_VALUE_{last}")) == ("core.hooksPath", os.devnull)


def bare_git(repo: Path, *args: str) -> str:
    """Read a bare repository; naming it works whatever ``safe.bareRepository`` says."""
    return real_git(repo, f"--git-dir={repo}", *args)


def refs(repo: Path) -> dict[str, str]:
    run = real_git if (repo / ".git").exists() else bare_git
    lines = run(repo, "for-each-ref", "--format=%(refname) %(objectname)").splitlines()
    return dict(line.split(" ", 1) for line in lines)


def rev(repo: Path, name: str) -> str:
    return real_git(repo, "rev-parse", "--verify", name).strip()


def user_state(repo: Path) -> dict[str, Any]:
    """What belongs to the user in a work tree: HEAD, index, status and file bytes."""
    tracked = [name for name in real_git(repo, "ls-files", "-z").split("\0") if name]
    return {
        "index": (repo / ".git" / "index").read_bytes(),
        "head": real_git(repo, "rev-parse", "HEAD"),
        "branch": real_git(repo, "symbolic-ref", "HEAD"),
        "status": real_git(
            repo, "--no-optional-locks", "status", "--porcelain=v1", "-z", "--untracked-files=all"
        ),
        "files": {name: (repo / name).read_bytes() for name in tracked if (repo / name).is_file()},
    }


def repository_state(repo: Path) -> dict[str, Any]:
    state = user_state(repo)
    state["refs"] = refs(repo)
    state["worktrees"] = real_git(repo, "worktree", "list", "--porcelain")
    state["config"] = (repo / ".git" / "config").read_bytes()
    return state


def tree_bytes(top: Path) -> dict[str, bytes]:
    """Every file below ``top`` except the repository data."""
    found: dict[str, bytes] = {}
    for path in sorted(top.rglob("*")):
        relative = path.relative_to(top)
        if path.is_file() and relative.parts[0] != ".git":
            found[relative.as_posix()] = path.read_bytes()
    return found


class RepositoryCase(unittest.TestCase):
    """A project with a space and non-ASCII letters in its name, and a bare remote."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="gvidanto ws ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.origin = self.base / "origin repo.git"
        self.project = self.base / "reports проект with space"
        self.other = self.base / "other clone"
        self.origin.mkdir()
        self.project.mkdir()
        real_git(self.origin, "init", "--quiet", "--bare", "--initial-branch=main")
        real_git(self.project, "init", "--quiet", "--initial-branch=main")
        write(self.project / "README.md", "one\n")
        write(self.project / "src" / "app.py", "VALUE = 1\n")
        write(self.project / "src" / "old.py", "OLD = True\n")
        real_git(self.project, "add", "-A")
        real_git(self.project, "commit", "--quiet", "-m", "first")
        real_git(self.project, "remote", "add", "origin", str(self.origin))
        real_git(self.project, "push", "--quiet", "origin", "main")
        real_git(self.project, "config", "--local", "user.name", "Demo Author")
        real_git(self.project, "config", "--local", "user.email", "demo@example.invalid")
        self.first = rev(self.project, "HEAD")
        self.tree = self.project / ".gvidanto" / "work" / PROJECT_ID / PHASE_ID
        self.runner = Recorder()

    def advance_remote(self, name: str = "second.txt") -> str:
        """Somebody else pushes a commit to the target branch."""
        if not self.other.exists():
            real_git(self.base, "clone", "--quiet", str(self.origin), str(self.other))
        real_git(self.other, "pull", "--quiet", "--ff-only", "origin", "main")
        write(self.other / name, f"content of {name}\n")
        real_git(self.other, "add", "-A")
        real_git(self.other, "commit", "--quiet", "-m", f"add {name}")
        real_git(self.other, "push", "--quiet", "origin", "main")
        return rev(self.other, "HEAD")

    def prepare(self, **options: Any) -> workspace.PhaseWork:
        settings: dict[str, Any] = {"project_id": PROJECT_ID, "phase_id": PHASE_ID, "target": "main"}
        settings.update(options)
        return workspace.prepare_phase(self.project, runner=self.runner, **settings)

    def phase_with_commit(self) -> tuple[workspace.PhaseWork, str]:
        work = self.prepare()
        write(work.worktree / "src" / "app.py", "VALUE = 2\n")
        sha = workspace.commit_all(work.worktree, "P1: change the value", runner=self.runner)
        assert sha is not None
        return work, sha


class PlacesCase(unittest.TestCase):
    """Three directories that differ only in what Git writes may happen there."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="gvidanto places ")
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.plain = base / "plain"
        self.sandbox = base / "sandbox"
        self.phase_tree = base / "project" / ".gvidanto" / "work" / PROJECT_ID / PHASE_ID
        self.empty = base / "empty"
        write(self.plain / "file.txt", "x\n")
        write(self.sandbox / ".git" / workspace.SANDBOX_MARKER, "x\n")
        write(self.phase_tree / ".git", "gitdir: elsewhere\n")
        self.empty.mkdir()


class WriteListTest(PlacesCase):
    """The pure check: the whole vector, by allowlist."""

    def test_the_list_of_forms_is_closed(self) -> None:
        self.assertEqual([form.name for form in workspace.ALLOWED_FORMS], FORM_NAMES)
        self.assertEqual(
            sorted({form.words[0] for form in workspace.ALLOWED_FORMS}),
            ["add", "branch", "checkout", "clone", "commit", "commit-tree", "config", "fetch", "hash-object", "init",
             "merge", "mktree", "push", "read-tree", "rebase", "remote", "reset", "worktree"],
        )

    def test_the_forms_of_the_service_branch_store(self) -> None:
        one, two = "a" * 40, "b" * 40
        branch = "refs/heads/gvidanto/_state/main"
        accepted = [
            ["hash-object", "-w", "--no-filters", "--stdin"],
            ["mktree", "-z"],
            ["commit-tree", "-m", "gvidanto: reports-export-20300101t000000z r5", one],
            ["commit-tree", "-p", two, "-m", "gvidanto: index", one],
            ["push", "--quiet", "--no-follow-tags", "origin", f"{one}:{branch}"],
            ["push", "--no-follow-tags", "origin", f"{one}:refs/heads/gvidanto/_state/release/1.0"],
        ]
        for args in accepted:
            with self.subTest(args=args):
                self.assertIsNone(workspace.check_write(args))
        refused = [
            ["hash-object", "-w", "--stdin"],  # a filter of the repository would change the content
            ["hash-object", "-w", "--no-filters", "--stdin", "file.txt"],
            ["hash-object", "-w", "--no-filters", "--stdin", "--path=x"],
            ["mktree"],
            ["mktree", "-z", "--missing"],
            ["commit-tree", one],
            ["commit-tree", "-m", "Merge the owner allows it", one],
            ["commit-tree", "-m", "gvidanto: r5\nSigned-off-by: somebody", one],
            ["commit-tree", "-m", "gvidanto: r5", "HEAD^{tree}"],
            ["commit-tree", "-m", "gvidanto: r5", "-p", "main", one],
            ["commit-tree", "-m", "gvidanto: r5", "-p", one, "-p", two, one],
            ["commit-tree", "-m", "gvidanto: r5", "-S", one],
            ["push", "--no-follow-tags", "origin", f"+{one}:{branch}"],
            ["push", "--no-follow-tags", "--force", "origin", f"{one}:{branch}"],
            ["push", "--no-follow-tags", "--force-with-lease", "origin", f"{one}:{branch}"],
            ["push", "--no-follow-tags", "origin", f":{branch}"],
            ["push", "--no-follow-tags", "origin", f"{branch}:{branch}"],
            ["push", "--no-follow-tags", "origin", f"{one}:refs/heads/main"],
            ["push", "--no-follow-tags", "origin", f"{one}:refs/heads/gvidanto/_state/"],
            ["push", "--no-follow-tags", "origin", f"{one}:refs/tags/gvidanto/_state/main"],
            ["push", "--no-follow-tags", "https://example.invalid/x.git", f"{one}:{branch}"],
            ["update-ref", branch, one],
            ["read-tree", one],
            ["update-index", "--add", "--cacheinfo", f"100644,{one},x"],
            ["merge", "gvidanto/_state/main"],
        ]
        for args in refused:
            with self.subTest(args=args):
                self.assertIsNotNone(workspace.check_write(args))

    def test_the_service_branch_is_never_a_phase_branch(self) -> None:
        self.assertEqual(workspace.store_branch("main"), "gvidanto/_state/main")
        self.assertEqual(workspace.store_branch("release/1.0"), "gvidanto/_state/release/1.0")
        for name in ("gvidanto/_state/main", "gvidanto/_state/release/1.0"):
            self.assertTrue(workspace.is_store_branch(name))
            self.assertFalse(workspace.is_phase_branch(name))
        for name in ("gvidanto/_state/", "gvidanto/_state", "gvidanto/state/main", "main", "gvidanto/_state/a..b",
                     "gvidanto/_state/-x", "x/gvidanto/_state/main", None, 5):
            self.assertFalse(workspace.is_store_branch(name), name)
        self.assertFalse(workspace.is_store_branch(workspace.phase_branch("reports-export", "p1")))
        for bad in ("", "a b", "a..b", "-x", "x.lock", None):
            with self.subTest(bad=bad), self.assertRaises(errors.UsageError):
                workspace.store_branch(bad)  # type: ignore[arg-type]

    def test_accepted_forms(self) -> None:
        for args in ACCEPTED:
            with self.subTest(args=args):
                self.assertIsNone(workspace.check_write(args))
                self.assertIsNone(workspace.check_write(args, sandbox=True))

    def test_sandbox_forms_are_refused_outside_a_sandbox(self) -> None:
        for args in SANDBOX_ONLY:
            with self.subTest(args=args):
                self.assertIsInstance(workspace.check_write(args), str)
                self.assertIsNone(workspace.check_write(args, sandbox=True))

    def test_refused_forms(self) -> None:
        for args in REFUSED:
            with self.subTest(args=args):
                self.assertIsInstance(workspace.check_write(args), str)
                self.assertIsInstance(workspace.check_write(args, sandbox=True), str)

    def test_refused_forms_never_reach_the_runner(self) -> None:
        runner = FakeRunner()
        for directory in (self.plain, self.sandbox, self.phase_tree, self.empty):
            git = workspace.GitWrite(directory, runner)
            for args in REFUSED:
                with self.subTest(place=directory.name, args=args):
                    with self.assertRaises(errors.ReadOnlyViolation):
                        git.run(args)
        self.assertEqual(runner.calls, [])

    def test_the_simulator_s_merge_forms_are_refused_in_any_other_repository(self) -> None:
        for args in SIMULATOR_ONLY:
            with self.subTest(args=args):
                self.assertIsInstance(workspace.check_write(args), str)
                self.assertIsInstance(workspace.check_write(args, sandbox=True), str)
                self.assertIsInstance(workspace.check_write(args, simulator=True), str)
                self.assertIsNone(workspace.check_write(args, sandbox=True, simulator=True))
        runner = FakeRunner()
        for directory in (self.plain, self.sandbox, self.phase_tree, self.empty):
            git = workspace.GitWrite(directory, runner)
            for args in SIMULATOR_ONLY:
                with self.subTest(place=directory.name, args=args):
                    with self.assertRaises(errors.ReadOnlyViolation):
                        git.run(args)
        self.assertEqual(runner.calls, [])
        # Options the simulator does not use stay refused even there.
        for args in (["merge", "--quiet", "-X", "theirs", SHA], ["merge", "--quiet", "main"],
                     ["rebase", "--quiet", SHA], ["rebase", "--force-rebase", "--onto", SHA, SHA],
                     ["push", "--force", "--no-follow-tags", "origin", f"{SHA}:refs/heads/main"],
                     [*PUSH, "origin", f"+{SHA}:refs/heads/main"], [*PUSH, "origin", "main:refs/heads/main"]):
            with self.subTest(args=args):
                self.assertIsInstance(workspace.check_write(args, sandbox=True, simulator=True), str)

    def test_a_published_branch_is_replaced_only_with_an_exact_lease_on_a_phase_branch(self) -> None:
        self.assertIsNone(workspace.check_write(REPLACE))
        old, new, other = "b" * 40, SHA, "gvidanto/demo-1/p2"
        refspec = f"{new}:refs/heads/{BRANCH}"

        def lease(branch: str, commit: str) -> str:
            return f"--force-with-lease=refs/heads/{branch}:{commit}"

        for name, args in {
            "no commit in the lease": [*PUSH, f"--force-with-lease=refs/heads/{BRANCH}", "origin", refspec],
            "no value": [*PUSH, "--force-with-lease", "origin", refspec],
            "a short commit": [*PUSH, lease(BRANCH, old[:12]), "origin", refspec],
            "an empty commit": [*PUSH, lease(BRANCH, ""), "origin", refspec],
            "another branch in the lease": [*PUSH, lease(other, old), "origin", refspec],
            "the same commit": [*PUSH, lease(BRANCH, new), "origin", refspec],
            "the target branch": [*PUSH, lease("main", old), "origin", f"{new}:refs/heads/main"],
            "the service branch": [*PUSH, lease("gvidanto/_state/main", old), "origin",
                                   f"{new}:refs/heads/gvidanto/_state/main"],
            "a forced refspec": [*PUSH, lease(BRANCH, old), "origin", f"+{refspec}"],
            "a ref as the source": [*PUSH, lease(BRANCH, old), "origin", REFSPEC],
            "a deletion": [*PUSH, lease(BRANCH, old), "origin", f":refs/heads/{BRANCH}"],
            "a deletion by zeros": [*PUSH, lease(BRANCH, old), "origin", f"{'0' * 40}:refs/heads/{BRANCH}"],
            "a lease on nothing": [*PUSH, lease(BRANCH, "0" * 40), "origin", refspec],
            "a plain deletion by zeros": [*PUSH, "origin", f"{'0' * 40}:refs/heads/{BRANCH}"],
            "force beside it": [*PUSH, "--force", lease(BRANCH, old), "origin", refspec],
            "a second lease": [*PUSH, lease(BRANCH, old), lease(BRANCH, old), "origin", refspec],
            "a URL": [*PUSH, lease(BRANCH, old), URL, refspec],
            "tags": ["push", "--quiet", lease(BRANCH, old), "origin", refspec],
        }.items():
            for sandbox in (False, True):
                with self.subTest(name, sandbox=sandbox):
                    self.assertIsInstance(
                        workspace.check_write(args, sandbox=sandbox, simulator=sandbox, update=sandbox), str)

    def test_the_forms_of_an_update_run_where_they_belong_and_nowhere_else(self) -> None:
        runner = FakeRunner()
        for args in PHASE_ONLY:
            self.assertIsNone(workspace.check_write(args))
            for directory in (self.plain, self.sandbox, self.empty):
                with self.subTest(args=args, place=directory.name), self.assertRaises(errors.ReadOnlyViolation):
                    workspace.GitWrite(directory, runner).run(args)
        for args in (["rebase", "--quiet", "--onto", SHA, "b" * 40], ["merge", "--quiet", "--no-ff", "--no-commit", "--no-verify-signatures", SHA]):
            self.assertIsInstance(workspace.check_write(args, sandbox=True), str)
            self.assertIsInstance(workspace.check_write(args, sandbox=True, simulator=True) or
                                  (args[0] == "merge" and "x"), str)
            self.assertIsNone(workspace.check_write(args, sandbox=True, update=True))
        # The ref of a pull request can be fetched like a branch (D-183), and never written anywhere by it.
        self.assertIsNone(workspace.check_write([*FETCH, "origin", "refs/pull/7/head"]))
        self.assertIsInstance(workspace.check_write([*FETCH, "origin", "refs/pull/7/head:refs/heads/main"]), str)
        for args in (["reset", "--keep", "main"], ["reset", "--hard", SHA], ["reset", "--keep", "--hard", SHA],
                     ["rebase", "--onto", "main", SHA], ["rebase", "--onto", SHA], ["merge", "--squash", SHA],
                     ["merge", "--no-ff", SHA], ["merge", "--abort"], ["rebase", "--abort"],
                     ["merge", "--no-ff", "--no-commit", "--no-verify-signatures", "--strategy=theirs", SHA],
                     ["merge", "--no-ff", "--no-commit", "--strategy=ours", SHA], ["read-tree", SHA],
                     ["read-tree", "--reset", "-u", SHA, SHA], ["read-tree", "-m", "-u", "HEAD", SHA],
                     ["checkout", SHA, "--", "app.py"], ["checkout", "--pathspec-from-file=-", "--pathspec-file-nul", "main"],
                     ["checkout", "--pathspec-from-file=names", "--pathspec-file-nul", SHA],
                     [*FETCH, "--deepen=1", "origin", "main"], [*FETCH, "--unshallow", "origin"],
                     [*FETCH, self.plain.as_posix(), SHA]):
            with self.subTest(args=args):
                self.assertIsInstance(workspace.check_write(args), str)
                self.assertIsInstance(workspace.check_write(args, sandbox=True, update=True), str)
        self.assertEqual(runner.calls, [])

    def test_sandbox_forms_never_reach_the_runner_outside_a_sandbox(self) -> None:
        runner = FakeRunner()
        for directory in (self.plain, self.phase_tree, self.empty):
            git = workspace.GitWrite(directory, runner)
            for args in SANDBOX_ONLY:
                with self.subTest(place=directory.name, args=args):
                    with self.assertRaises(errors.ReadOnlyViolation):
                        git.run(args)
        self.assertEqual(runner.calls, [])

    def test_an_unknown_option_is_refused_at_every_position(self) -> None:
        for args in (*ACCEPTED, *SANDBOX_ONLY):
            first = 2 if args[0] in ("worktree", "config", "remote") else 1
            for position in range(first, len(args) + 1):
                for option in ("--force", "-f", "--", "--end-of-options", "-c", "--quiet=1"):
                    changed = [*args[:position], option, *args[position:]]
                    with self.subTest(args=changed):
                        self.assertIsInstance(workspace.check_write(changed, sandbox=True), str)

    def test_the_number_of_arguments_is_exact(self) -> None:
        for args in (*ACCEPTED, *SANDBOX_ONLY):
            with self.subTest(args=args):
                self.assertIsInstance(workspace.check_write(args[:-1], sandbox=True), str)
                self.assertIsInstance(workspace.check_write([*args, "extra"], sandbox=True), str)

    def test_every_safety_option_is_required(self) -> None:
        required = {
            "fetch": ["--no-tags", "--no-recurse-submodules"],
            "branch": ["--no-track"],
            "add": ["-A"],
            "push": ["--no-follow-tags"],
            "clone": ["--no-checkout", "--no-hardlinks"],
            "checkout": ["--detach"],
        }
        seen = set()
        for args in (*ACCEPTED, *SANDBOX_ONLY):
            for option in required.get(args[0], []):
                seen.add((args[0], option))
                without = [arg for arg in args if arg != option]
                with self.subTest(args=without):
                    self.assertIsInstance(workspace.check_write(without, sandbox=True), str)
        self.assertEqual(len(seen), sum(len(options) for options in required.values()))

    def test_phase_branch_names(self) -> None:
        for name in (BRANCH, "gvidanto/reports-20300101t000000z/p2", "gvidanto/a/m1.2_x"):
            with self.subTest(name=name):
                self.assertTrue(workspace.is_phase_branch(name))
        for name in (
            "main", "gvidanto", "gvidanto/", "gvidanto/demo-1", "gvidanto/demo-1/", "gvidanto/demo-1/p1/x",
            "gvidanto/Demo-1/p1", "gvidanto/demo-1/P1", "gvidanto/demo 1/p1", "gvidanto/demo-1/p1.lock",
            "gvidanto/demo-1/..", "gvidanto/-x/p1", "Gvidanto/demo-1/p1", "x/gvidanto/demo-1/p1",
            "refs/heads/" + BRANCH, "", None, 7,
        ):
            with self.subTest(name=name):
                self.assertFalse(workspace.is_phase_branch(name))

    def test_commit_names(self) -> None:
        for value in ("0" * 39 + "1", "abcdef0123456789" * 4, "f" * 64):
            with self.subTest(value=value):
                self.assertTrue(workspace.is_commit_sha(value))
        for value in ("0" * 39, "0" * 41, "0" * 63, "A" * 40, "g" * 40, "HEAD", "main", "-" + "0" * 39, "", None,
                      "0" * 40, "0" * 64, "0" * 40 + "\n", "0" * 40 + "^", "0" * 40 + "~1"):
            with self.subTest(value=value):
                self.assertFalse(workspace.is_commit_sha(value))


def answering(url: str | None = "elsewhere/origin.git", reply: Reply = Reply(0, "", "")) -> FakeRunner:
    """A runner that knows one remote address and answers every write with ``reply``."""

    def respond(argv: Sequence[str]) -> Reply:
        args = git_args(argv)
        if args[:2] == ["config", "--get"]:
            if args[2].endswith(".url") and url is not None:
                return Reply(0, url + "\n", "")
            return Reply(1, "", "")
        return reply

    return FakeRunner().on(is_git, respond)


class GitWriteTest(PlacesCase):
    """What is handed to the runner once a command is allowed."""

    def test_command_shape_and_environment(self) -> None:
        runner = answering()
        env = {"EXAMPLE": "1"}
        workspace.GitWrite(self.phase_tree, runner, env).run(["add", "-A"])
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(
            runner.calls[0].argv,
            ("git", "-C", str(self.phase_tree), "--no-optional-locks", "-c", "core.quotepath=false", "add", "-A"),
        )
        self.assertEqual(runner.calls[0].env, env)
        self.assertIsNone(runner.calls[0].cwd)

    def test_a_remote_is_looked_up_before_it_is_used(self) -> None:
        runner = answering()
        workspace.GitWrite(self.plain, runner).run([*PUSH, "origin", REFSPEC])
        self.assertEqual(
            [git_args(call.argv) for call in runner.calls],
            [
                ["config", "--get", "remote.origin.url"],
                ["config", "--get", "remote.origin.pushurl"],
                [*PUSH, "origin", REFSPEC],
            ],
        )

    def test_a_name_that_is_not_a_configured_remote_is_refused(self) -> None:
        for args in ([*PUSH, "backup", REFSPEC], [*FETCH, "backup", "main"]):
            runner = answering(url=None)
            with self.subTest(args=args[0]):
                with self.assertRaises(errors.ReadOnlyViolation) as caught:
                    workspace.GitWrite(self.plain, runner).run(args)
                self.assertIn("not a configured remote", caught.exception.message)
                self.assertEqual(
                    [git_args(call.argv) for call in runner.calls], [["config", "--get", "remote.backup.url"]]
                )

    def test_a_remote_that_runs_a_program_is_refused(self) -> None:
        runner = answering(url="ext::sh -c 'touch marker'")
        with self.assertRaises(errors.ReadOnlyViolation) as caught:
            workspace.GitWrite(self.plain, runner).run([*FETCH, "origin", "main"])
        self.assertIn("transport helper", caught.exception.message)
        self.assertEqual([git_args(call.argv)[0] for call in runner.calls], ["config"])

    def test_timeouts(self) -> None:
        seen: dict[str, float | None] = {}

        def runner(argv: Sequence[str], *, cwd: Any = None, env: Any = None, timeout: Any = None,
                   input: Any = None) -> Completed:
            args = git_args(argv)
            if args[:2] == ["config", "--get"]:
                return Completed(tuple(argv), 0 if args[2].endswith(".url") else 1, "elsewhere\n", "")
            seen[args[0]] = timeout
            return Completed(tuple(argv), 0, "", "")

        workspace.GitWrite(self.plain, runner).run([*FETCH, "origin", "main"])
        workspace.GitWrite(self.plain, runner).run([*PUSH, "origin", REFSPEC])
        workspace.GitWrite(self.plain, runner).run([*CLONE, SOURCE, DEST])
        workspace.GitWrite(self.plain, runner).run(["branch", "--no-track", BRANCH, SHA])
        workspace.GitWrite(self.plain, runner).run(["worktree", "add", TREE, BRANCH])
        workspace.GitWrite(self.phase_tree, runner).run(["add", "-A"])
        self.assertEqual(
            seen, {"fetch": 600.0, "push": 600.0, "clone": 600.0, "branch": 120.0, "worktree": 120.0, "add": 120.0}
        )
        workspace.GitWrite(self.phase_tree, runner).run(["commit", "-F", "-"], timeout=5)
        self.assertEqual(seen["commit"], 5)

    def test_a_failure_is_a_git_error_with_a_redacted_excerpt(self) -> None:
        runner = answering(reply=Reply(1, "", f"remote: denied for {TOKEN}\nfatal: rejected\n"))
        with self.assertRaises(errors.GitError) as caught:
            workspace.GitWrite(self.plain, runner).run([*PUSH, "origin", REFSPEC])
        message = caught.exception.message
        self.assertIn("git push failed with exit code 1", message)
        self.assertIn("fatal: rejected", message)
        self.assertIn("[redacted]", message)
        self.assertNotIn(TOKEN, message)
        self.assertEqual(caught.exception.detail, {"exit_code": 1})

    def test_a_refusal_does_not_repeat_a_secret(self) -> None:
        with self.assertRaises(errors.ReadOnlyViolation) as caught:
            workspace.GitWrite(self.plain, FakeRunner()).run(["push", f"https://user:{TOKEN}@example.invalid/x.git"])
        self.assertNotIn(TOKEN, caught.exception.message)

    def test_staging_and_committing_need_a_phase_work_tree(self) -> None:
        runner = FakeRunner()
        for directory in (self.plain, self.empty, self.phase_tree.parent, self.phase_tree / "deeper"):
            directory.mkdir(parents=True, exist_ok=True)
            for args in (["add", "-A"], ["commit", "-F", "-"]):
                with self.subTest(place=directory.name, args=args[0]):
                    with self.assertRaises(errors.ReadOnlyViolation):
                        workspace.GitWrite(directory, runner).run(args)
        self.assertEqual(runner.calls, [])

    def test_a_directory_without_a_git_file_is_not_a_phase_work_tree(self) -> None:
        (self.phase_tree / ".git").unlink()
        self.assertFalse(workspace.is_phase_tree(self.phase_tree))
        runner = FakeRunner()
        with self.assertRaises(errors.ReadOnlyViolation):
            workspace.GitWrite(self.phase_tree, runner).run(["add", "-A"])
        self.assertEqual(runner.calls, [])

    def test_init_needs_an_empty_directory(self) -> None:
        runner = FakeRunner()
        for directory in (self.plain, self.sandbox, self.phase_tree, self.empty / "missing"):
            with self.subTest(place=directory.name):
                with self.assertRaises(errors.ReadOnlyViolation):
                    workspace.GitWrite(directory, runner).run(["init", "--initial-branch=main"])
        self.assertEqual(runner.calls, [])
        accepting = answering()
        workspace.GitWrite(self.empty, accepting).run(["init", "--initial-branch=main"])
        self.assertEqual([git_args(call.argv) for call in accepting.calls], [["init", "--initial-branch=main"]])

    def test_a_sandbox_is_recognised_by_its_marker_only(self) -> None:
        self.assertTrue(workspace.is_sandbox(self.sandbox))
        for directory in (self.plain, self.phase_tree, self.empty, self.sandbox / ".git"):
            with self.subTest(place=directory.name):
                self.assertFalse(workspace.is_sandbox(directory))
        runner = answering()
        workspace.GitWrite(self.sandbox, runner).run(["checkout", "--detach", SHA])
        self.assertEqual([git_args(call.argv) for call in runner.calls], [["checkout", "--detach", SHA]])


class RealGuardTest(RepositoryCase):
    """The refused forms would change a real repository; none of them runs."""

    def setUp(self) -> None:
        super().setUp()
        real_git(self.project, "branch", "other")
        real_git(self.project, "branch", BRANCH)
        real_git(self.project, "push", "--quiet", "origin", "other")
        write(self.project / "README.md", "edited by the user\n")
        write(self.project / "notes заметки.txt", "untracked\n")

    def state(self) -> dict[str, Any]:
        return {"project": repository_state(self.project), "origin": refs(self.origin)}

    def test_no_refused_form_changes_anything(self) -> None:
        before = self.state()
        git = workspace.GitWrite(self.project, self.runner)
        for args in (*REFUSED, *SANDBOX_ONLY, ["add", "-A"], ["commit", "-F", "-"], ["init", "--initial-branch=x"]):
            with self.subTest(args=args):
                with self.assertRaises(errors.ReadOnlyViolation):
                    git.run(args)
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(self.state(), before)

    def test_the_comparison_would_notice_what_the_guard_prevents(self) -> None:
        """Run through plain Git, the same commands do change the repositories."""
        before = self.state()
        real_git(self.project, "push", "--quiet", "origin", ":other")
        self.assertNotEqual(self.state()["origin"], before["origin"])
        before = self.state()
        real_git(self.project, "branch", "-D", "other")
        self.assertNotEqual(self.state()["project"]["refs"], before["project"]["refs"])
        before = self.state()
        real_git(self.project, "add", "-A")
        self.assertNotEqual(self.state()["project"]["index"], before["project"]["index"])
        before = self.state()
        real_git(self.project, "config", "--local", "user.name", "Somebody Else")
        self.assertNotEqual(self.state()["project"]["config"], before["project"]["config"])

    def test_a_directory_cannot_stand_in_for_a_remote(self) -> None:
        backup = self.project / "backup"
        backup.mkdir()
        real_git(backup, "init", "--quiet", "--bare", "--initial-branch=main")
        before = self.state()
        with self.assertRaises(errors.ReadOnlyViolation):
            workspace.GitWrite(self.project, self.runner).run([*PUSH, "backup", REFSPEC])
        self.assertEqual(self.runner.writes(), [])
        self.assertEqual(refs(backup), {})
        self.assertEqual(self.state(), before)
        # Plain Git reads the same name as a path and pushes into it.
        real_git(self.project, "push", "--quiet", "backup", REFSPEC)
        self.assertEqual(refs(backup), {"refs/heads/" + BRANCH: self.first})

    def test_a_transport_helper_remote_is_never_contacted(self) -> None:
        marker = self.base / "marker"
        real_git(self.project, "remote", "add", "evil", f"ext::sh -c 'touch \"{marker.as_posix()}\"'")
        before = self.state()
        with self.assertRaises(errors.ReadOnlyViolation):
            workspace.GitWrite(self.project, self.runner).run([*FETCH, "evil", "main"])
        self.assertEqual(self.runner.writes(), [])
        self.assertFalse(marker.exists())
        self.assertEqual(self.state(), before)

    def test_the_main_branch_cannot_be_pushed_from_the_project(self) -> None:
        real_git(self.project, "commit", "--quiet", "-am", "local only")
        before = refs(self.origin)
        with self.assertRaises(errors.ReadOnlyViolation):
            workspace.GitWrite(self.project, self.runner).run([*PUSH, "origin", MAIN_REFSPEC])
        with self.assertRaises(errors.ReadOnlyViolation):
            workspace.push_branch(self.project, "main", runner=self.runner)
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(refs(self.origin), before)
        self.assertEqual(before["refs/heads/main"], self.first)


class EnsureExcludedTest(RepositoryCase):
    def setUp(self) -> None:
        super().setUp()
        self.exclude = self.project / ".git" / "info" / "exclude"

    def test_the_line_is_added_once(self) -> None:
        old = self.exclude.read_bytes() if self.exclude.exists() else b""
        write(self.project / ".gvidanto" / "gvidanto.json", "{}\n")
        self.assertIn("?? .gvidanto/", real_git(self.project, "status", "--porcelain"))
        self.assertIs(workspace.ensure_excluded(self.project, runner=self.runner), True)
        expected = old + (b"" if not old or old.endswith(b"\n") else b"\n") + b"/.gvidanto/\n"
        self.assertEqual(self.exclude.read_bytes(), expected)
        self.assertEqual(real_git(self.project, "status", "--porcelain"), "")
        self.assertIs(workspace.ensure_excluded(self.project, runner=self.runner), False)
        self.assertEqual(self.exclude.read_bytes(), expected)
        self.assertEqual([p.name for p in self.exclude.parent.iterdir() if p.name != "exclude"], [])

    def test_only_two_reads_are_run(self) -> None:
        workspace.ensure_excluded(self.project, runner=self.runner)
        self.assertEqual(
            self.runner.git(), [["check-ignore", "-q", ".gvidanto/"], ["rev-parse", "--git-common-dir"]]
        )
        self.assertEqual(self.runner.writes(), [])

    def test_it_works_before_the_directory_exists(self) -> None:
        self.assertFalse((self.project / ".gvidanto").exists())
        self.assertIs(workspace.ensure_excluded(self.project, runner=self.runner), True)
        self.assertIs(workspace.ensure_excluded(self.project, runner=self.runner), False)
        self.assertFalse((self.project / ".gvidanto").exists())

    def test_existing_content_is_kept_byte_for_byte(self) -> None:
        self.exclude.parent.mkdir(exist_ok=True)
        self.exclude.write_bytes(b"*.tmp\r\n# no newline at the end")
        self.assertIs(workspace.ensure_excluded(self.project, runner=self.runner), True)
        self.assertEqual(self.exclude.read_bytes(), b"*.tmp\r\n# no newline at the end\n/.gvidanto/\n")

    def test_a_missing_info_directory_is_created(self) -> None:
        shutil.rmtree(self.exclude.parent, ignore_errors=True)
        self.assertIs(workspace.ensure_excluded(self.project, runner=self.runner), True)
        self.assertEqual(self.exclude.read_bytes(), b"/.gvidanto/\n")

    def test_a_project_that_ignores_the_directory_itself_is_left_alone(self) -> None:
        write(self.project / ".gitignore", ".gvidanto/\n")
        old = self.exclude.read_bytes() if self.exclude.exists() else None
        self.assertIs(workspace.ensure_excluded(self.project, runner=self.runner), False)
        self.assertEqual(self.exclude.read_bytes() if self.exclude.exists() else None, old)

    def test_a_linked_work_tree_uses_the_shared_exclude_file(self) -> None:
        linked = self.base / "linked tree"
        real_git(self.project, "worktree", "add", "--quiet", "-b", "side", str(linked))
        self.assertIs(workspace.ensure_excluded(linked, runner=self.runner), True)
        self.assertTrue(self.exclude.read_bytes().endswith(b"/.gvidanto/\n"))
        self.assertIs(workspace.ensure_excluded(linked, runner=self.runner), False)
        self.assertIs(workspace.ensure_excluded(self.project, runner=self.runner), False)

    def test_the_user_work_tree_is_not_touched(self) -> None:
        write(self.project / "README.md", "edited by the user\n")
        before = user_state(self.project)
        workspace.ensure_excluded(self.project, runner=self.runner)
        self.assertEqual(user_state(self.project), before)

    def test_outside_a_repository_it_fails_and_writes_nothing(self) -> None:
        outside = self.base / "no repository"
        outside.mkdir()
        with self.assertRaises(errors.GitError):
            workspace.ensure_excluded(outside, runner=self.runner)
        self.assertEqual(list(outside.iterdir()), [])


class PreparePhaseTest(RepositoryCase):
    def test_the_branch_starts_at_the_fresh_remote_target(self) -> None:
        second = self.advance_remote()
        self.assertEqual(rev(self.project, "refs/heads/main"), self.first)
        self.assertEqual(rev(self.project, "refs/remotes/origin/main"), self.first)
        work = self.prepare()
        self.assertEqual(work, workspace.PhaseWork(BRANCH, self.tree, second, True))
        self.assertNotEqual(second, self.first)
        self.assertEqual(rev(self.project, "refs/heads/" + BRANCH), second)
        self.assertEqual(rev(self.project, "refs/heads/main"), self.first)
        self.assertEqual(rev(self.tree, "HEAD"), second)
        self.assertEqual(real_git(self.tree, "symbolic-ref", "HEAD").strip(), "refs/heads/" + BRANCH)
        self.assertEqual((self.tree / "second.txt").read_bytes(), b"content of second.txt\n")
        self.assertEqual(real_git(self.tree, "status", "--porcelain"), "")

    def test_no_hook_of_the_repository_runs_while_the_work_tree_is_made(self) -> None:
        """A checkout hook would run with the credentials of the session, so none runs (P9, review finding F1)."""
        seen = self.base / "hook saw.txt"
        install_checkout_hook(self.project, seen)
        with mock.patch.dict(os.environ, {"GH_TOKEN": SESSION_TOKEN}):
            plain_worktree(self.project, self.base / "control")
            self.assertTrue(seen.is_file(), "the control did not run the hook, so the test would prove nothing")
            self.assertEqual(seen.read_text(encoding="utf-8"), SESSION_TOKEN)
            seen.unlink()
            self.prepare()
        self.assertTrue((self.tree / "README.md").is_file())
        self.assertFalse(seen.exists(), "a hook of the repository ran while the phase work tree was made")
        made = [env for args, env in self.runner.write_envs() if args[0] in ("branch", "worktree")]
        self.assertEqual(len(made), 2)
        for env in made:
            self.assertTrue(hooks_are_off(env))

    def test_the_writes_are_exactly_these(self) -> None:
        second = self.advance_remote()
        self.prepare()
        self.assertEqual(
            self.runner.writes(),
            [
                [*FETCH, "origin", "main"],
                ["branch", "--no-track", BRANCH, second],
                ["worktree", "add", "--quiet", str(self.tree), BRANCH],
            ],
        )
        self.assertEqual(
            set(refs(self.project)),
            {"refs/heads/main", "refs/remotes/origin/main", "refs/heads/" + BRANCH},
        )
        self.assertNotIn("[branch", (self.project / ".git" / "config").read_text(encoding="utf-8"))

    def test_a_dirty_user_work_tree_stays_byte_identical(self) -> None:
        self.advance_remote()
        write(self.project / "README.md", "edited by the user\n")
        write(self.project / "src" / "app.py", "VALUE = 'staged'\n")
        real_git(self.project, "add", "src/app.py")
        write(self.project / "notes заметки.txt", "untracked\n")
        before = user_state(self.project)
        self.assertIn("README.md", before["status"])
        self.assertIn("notes заметки.txt", before["status"])
        self.prepare()
        self.assertEqual(user_state(self.project), before)
        self.assertEqual((self.project / "notes заметки.txt").read_bytes(), b"untracked\n")
        self.assertEqual((self.project / "README.md").read_bytes(), b"edited by the user\n")
        self.assertEqual(before["branch"].strip(), "refs/heads/main")
        self.assertEqual(before["head"].strip(), self.first)
        self.assertEqual((self.tree / "README.md").read_bytes(), b"one\n")

    def test_a_second_call_finds_everything_and_creates_nothing(self) -> None:
        second = self.advance_remote()
        first_call = self.prepare()
        before = repository_state(self.project)
        self.runner.calls.clear()
        again = self.prepare()
        self.assertEqual(again, workspace.PhaseWork(BRANCH, self.tree, second, False))
        self.assertEqual((again.branch, again.worktree, again.base_sha), (first_call.branch, first_call.worktree,
                                                                           first_call.base_sha))
        self.assertEqual(self.runner.writes(), [])
        self.assertEqual(repository_state(self.project), before)

    def test_a_later_call_keeps_the_base_when_the_target_moved_on(self) -> None:
        second = self.advance_remote()
        self.prepare()
        third = self.advance_remote("third.txt")
        write(self.tree / "work.txt", "in progress\n")
        before = repository_state(self.project)
        self.runner.calls.clear()
        again = self.prepare()
        self.assertEqual(again, workspace.PhaseWork(BRANCH, self.tree, second, False))
        self.assertNotEqual(third, second)
        self.assertEqual(self.runner.writes(), [])
        self.assertEqual(repository_state(self.project), before)
        self.assertEqual(rev(self.project, "refs/remotes/origin/main"), second)
        self.assertEqual((self.tree / "work.txt").read_bytes(), b"in progress\n")

    def test_the_base_survives_commits_on_the_phase_branch(self) -> None:
        work, sha = self.phase_with_commit()
        again = self.prepare()
        self.assertEqual(again.base_sha, self.first)
        self.assertEqual(rev(self.project, "refs/heads/" + BRANCH), sha)
        self.assertFalse(again.created)
        self.assertEqual(work.base_sha, self.first)

    def test_without_fetch_the_known_remote_state_is_used(self) -> None:
        self.advance_remote()
        work = self.prepare(fetch=False)
        self.assertEqual(work.base_sha, self.first)
        self.assertEqual(
            self.runner.writes(),
            [["branch", "--no-track", BRANCH, self.first], ["worktree", "add", "--quiet", str(self.tree), BRANCH]],
        )
        self.assertEqual(rev(self.project, "refs/remotes/origin/main"), self.first)

    def test_without_a_remote_the_local_target_is_used(self) -> None:
        real_git(self.project, "remote", "remove", "origin")
        write(self.project / "local.txt", "local\n")
        real_git(self.project, "add", "local.txt")
        real_git(self.project, "commit", "--quiet", "-m", "local")
        local = rev(self.project, "HEAD")
        work = self.prepare()
        self.assertEqual(work, workspace.PhaseWork(BRANCH, self.tree, local, True))
        self.assertEqual(
            self.runner.writes(),
            [["branch", "--no-track", BRANCH, local], ["worktree", "add", "--quiet", str(self.tree), BRANCH]],
        )

    def test_an_existing_branch_without_a_work_tree_is_reused(self) -> None:
        real_git(self.project, "branch", BRANCH, self.first)
        self.advance_remote()
        work = self.prepare()
        self.assertEqual(work, workspace.PhaseWork(BRANCH, self.tree, self.first, True))
        self.assertEqual(self.runner.writes(), [["worktree", "add", "--quiet", str(self.tree), BRANCH]])
        self.assertEqual(rev(self.project, "refs/heads/" + BRANCH), self.first)

    def test_an_occupied_directory_is_never_overwritten(self) -> None:
        write(self.tree / "kept.txt", "somebody's file\n")
        before = refs(self.project)
        with self.assertRaises(errors.ProjectError):
            self.prepare()
        self.assertEqual(self.runner.writes(), [])
        self.assertEqual(refs(self.project), before)
        self.assertEqual(tree_bytes(self.tree), {"kept.txt": b"somebody's file\n"})

    def test_a_work_tree_on_another_branch_is_refused(self) -> None:
        real_git(self.project, "worktree", "add", "--quiet", "-b", "something-else", str(self.tree), self.first)
        before = repository_state(self.project)
        with self.assertRaises(errors.ProjectError) as caught:
            self.prepare()
        self.assertIn(BRANCH, caught.exception.message)
        self.assertEqual(self.runner.writes(), [])
        self.assertEqual(repository_state(self.project), before)

    def test_a_target_that_the_remote_does_not_have(self) -> None:
        before = refs(self.project)
        with self.assertRaises(errors.GitError):
            self.prepare(target="release")
        self.assertEqual(refs(self.project), before)
        self.assertFalse(self.tree.exists())
        self.assertEqual(self.runner.writes(), [[*FETCH, "origin", "release"]])

    def test_a_fetch_that_leaves_the_tracking_branch_behind_is_an_error(self) -> None:
        real_git(self.project, "config", "remote.origin.fetch", "+refs/heads/other:refs/remotes/origin/other")
        self.advance_remote()
        with self.assertRaises(errors.GitError) as caught:
            self.prepare()
        self.assertIn("refs/remotes/origin/main", caught.exception.message)
        self.assertNotIn("refs/heads/" + BRANCH, refs(self.project))
        self.assertFalse(self.tree.exists())
        self.assertEqual(self.runner.writes(), [[*FETCH, "origin", "main"]])

    def test_only_the_top_directory_of_a_work_tree_is_a_project(self) -> None:
        outside = self.base / "no repository"
        outside.mkdir()
        for directory in (self.project / "src", outside):
            with self.subTest(directory=directory.name):
                with self.assertRaises(errors.ProjectError):
                    workspace.prepare_phase(
                        directory, project_id=PROJECT_ID, phase_id=PHASE_ID, target="main", runner=self.runner
                    )
        self.assertEqual(self.runner.writes(), [])
        self.assertFalse((self.project / "src" / ".gvidanto").exists())

    def test_malformed_names_stop_before_any_command(self) -> None:
        runner = FakeRunner()
        good = {"project_id": PROJECT_ID, "phase_id": PHASE_ID, "target": "main", "remote": "origin"}
        bad = (
            ("project_id", "Demo"), ("project_id", "../x"), ("project_id", ""), ("project_id", "a/b"),
            ("phase_id", "P1/.."), ("phase_id", ""), ("phase_id", "a b"), ("phase_id", ".."), ("phase_id", "p.lock"),
            ("target", "--upload-pack=x"), ("target", "a..b"), ("target", "main\n"), ("target", ""),
            ("target", "+main"), ("target", "main:main"),
            ("remote", URL), ("remote", "../x"), ("remote", "-x"), ("remote", "ext::sh"), ("remote", ""),
            ("remote", None),
        )
        for key, value in bad:
            with self.subTest(key=key, value=value):
                with self.assertRaises(errors.UsageError):
                    workspace.prepare_phase(self.project, runner=runner, **{**good, key: value})
        self.assertEqual(runner.calls, [])
        self.assertFalse((self.project / ".gvidanto").exists())

    def test_worktree_path(self) -> None:
        self.assertEqual(workspace.worktree_path(self.project, PROJECT_ID, PHASE_ID), self.tree)
        for project_id, phase_id in (("Demo", "P1"), ("demo-1", "a/b"), ("..", "P1"), ("demo-1", "..")):
            with self.subTest(project_id=project_id, phase_id=phase_id):
                with self.assertRaises(errors.UsageError):
                    workspace.worktree_path(self.project, project_id, phase_id)


class RestorePhaseTest(RepositoryCase):
    """P4-AC3: a fresh checkout gets the branch and the work tree of a phase back from the remote."""

    def pushed_phase(self) -> str:
        """The phase is prepared, committed and pushed here; then this checkout is replaced by a fresh clone."""
        _, sha = self.phase_with_commit()
        real_git(self.project, "push", "--quiet", "origin", f"{sha}:refs/heads/{BRANCH}")
        return sha

    def test_a_fresh_clone_restores_the_pushed_commit_and_nothing_else(self) -> None:
        sha = self.pushed_phase()
        fresh = workspace.fresh_checkout(self.origin, self.base / "fresh clone", runner=self.runner)
        self.assertTrue(workspace.is_sandbox(fresh))
        self.assertEqual(rev(fresh, "HEAD"), self.first)
        self.assertEqual(real_git(fresh, "status", "--porcelain"), "")
        self.runner.calls.clear()
        work = workspace.restore_phase(fresh, project_id=PROJECT_ID, phase_id=PHASE_ID, sha=sha, runner=self.runner)
        tree = fresh / ".gvidanto" / "work" / PROJECT_ID / PHASE_ID
        self.assertEqual(work, workspace.PhaseWork(BRANCH, tree, sha, True))
        self.assertEqual((rev(fresh, "refs/heads/" + BRANCH), rev(tree, "HEAD")), (sha, sha))
        self.assertEqual((tree / "src" / "app.py").read_bytes(), b"VALUE = 2\n")
        # The clone has the commit already: no fetch, one branch and one work tree.
        self.assertEqual(self.runner.writes(), [["branch", "--no-track", BRANCH, sha],
                                                ["worktree", "add", "--quiet", str(tree), BRANCH]])
        # Nothing is restored over what exists.
        before = (refs(fresh), real_git(fresh, "worktree", "list", "--porcelain"))
        with self.assertRaises(errors.ProjectError):
            workspace.restore_phase(fresh, project_id=PROJECT_ID, phase_id=PHASE_ID, sha=sha, runner=self.runner)
        self.assertEqual((refs(fresh), real_git(fresh, "worktree", "list", "--porcelain")), before)

    def test_no_hook_of_the_repository_runs_while_the_work_tree_is_restored(self) -> None:
        """The restored commit is work nobody reviewed yet, and the session's credentials are in reach."""
        sha = self.pushed_phase()
        fresh = workspace.fresh_checkout(self.origin, self.base / "fresh hooks", runner=self.runner)
        seen = self.base / "hook saw.txt"
        install_checkout_hook(fresh, seen)
        self.runner.calls.clear()
        self.runner.envs.clear()
        with mock.patch.dict(os.environ, {"GH_TOKEN": SESSION_TOKEN}):
            plain_worktree(fresh, self.base / "control")
            self.assertTrue(seen.is_file(), "the control did not run the hook, so the test would prove nothing")
            self.assertEqual(seen.read_text(encoding="utf-8"), SESSION_TOKEN)
            seen.unlink()
            work = workspace.restore_phase(fresh, project_id=PROJECT_ID, phase_id=PHASE_ID, sha=sha, runner=self.runner)
        self.assertEqual(rev(work.worktree, "HEAD"), sha)
        self.assertFalse(seen.exists(), "a hook of the repository ran while the phase work tree was restored")
        made = [env for args, env in self.runner.write_envs() if args[0] in ("branch", "worktree")]
        self.assertEqual(len(made), 2)
        for env in made:
            self.assertTrue(hooks_are_off(env))

    def test_a_commit_that_is_nowhere_is_not_guessed(self) -> None:
        sha = self.pushed_phase()
        fresh = workspace.fresh_checkout(self.origin, self.base / "fresh", runner=self.runner)
        missing = "e" * 40
        before = (refs(fresh), real_git(fresh, "worktree", "list", "--porcelain"))
        with self.assertRaises(errors.GitError) as caught:
            workspace.restore_phase(fresh, project_id=PROJECT_ID, phase_id=PHASE_ID, sha=missing, runner=self.runner)
        self.assertIn("neither in this checkout nor on origin", str(caught.exception))
        self.assertEqual((refs(fresh), real_git(fresh, "worktree", "list", "--porcelain")), before)
        self.assertNotIn("refs/heads/" + BRANCH, refs(fresh))
        self.assertNotEqual(sha, missing)

    def test_a_fresh_checkout_needs_a_new_directory(self) -> None:
        taken = self.base / "taken"
        taken.mkdir()
        with self.assertRaises(errors.ProjectError):
            workspace.fresh_checkout(self.origin, taken, runner=self.runner)
        with self.assertRaises(errors.GitError):
            workspace.fresh_checkout(self.origin, self.base / "no such branch", target="release", runner=self.runner)
        self.assertFalse((self.base / "no such branch").exists())


class CommitAllTest(RepositoryCase):
    def setUp(self) -> None:
        super().setUp()
        self.work = self.prepare()
        self.runner.calls.clear()

    def test_every_change_becomes_one_commit(self) -> None:
        write(self.tree / "README.md", "two\n")
        write(self.tree / "new file.txt", "new\n")
        write(self.tree / "отчёт файл.txt", "данные\n")
        (self.tree / "src" / "old.py").unlink()
        message = "P1: change the report\n\nSecond paragraph."
        sha = workspace.commit_all(self.tree, message, runner=self.runner)
        self.assertEqual(sha, rev(self.tree, "HEAD"))
        self.assertEqual(rev(self.project, "refs/heads/" + BRANCH), sha)
        self.assertEqual(rev(self.tree, "HEAD~1"), self.first)
        changed = real_git(self.tree, "-c", "core.quotepath=false", "show", "--name-status", "--format=", "HEAD")
        self.assertEqual(
            sorted(changed.splitlines()),
            ["A\tnew file.txt", "A\tотчёт файл.txt", "D\tsrc/old.py", "M\tREADME.md"],
        )
        self.assertEqual(real_git(self.tree, "log", "-1", "--format=%B").strip(), message)
        self.assertEqual(
            real_git(self.tree, "log", "-1", "--format=%an <%ae>|%cn <%ce>").strip(),
            "Demo Author <demo@example.invalid>|Demo Author <demo@example.invalid>",
        )
        self.assertEqual(real_git(self.tree, "status", "--porcelain"), "")
        self.assertEqual(self.runner.writes(), [["add", "-A"], ["commit", "--quiet", "-F", "-"]])

    def test_a_content_filter_never_sees_the_credentials_of_the_session(self) -> None:
        """P9, review finding G1: ``git status`` runs the clean filter too, on files the Implementer just wrote."""
        seen = self.base / "filter saw.txt"
        script = self.base / "probe filter.sh"
        write(script, "#!/bin/sh\nprintf '%s\\n' \"${GH_TOKEN:-none}\" >> " + f"'{seen.as_posix()}'\ncat\n")
        real_git(self.project, "config", "--local", "filter.probe.clean", f"sh '{script.as_posix()}'")
        write(self.tree / ".gitattributes", "src/app.py filter=probe\n")
        # The same size as before, so that Git has to read the content to tell whether it changed.
        write(self.tree / "src" / "app.py", "VALUE = 2\n")
        with mock.patch.dict(os.environ, {"GH_TOKEN": SESSION_TOKEN}):
            # The control: read the ordinary way, the status hands the filter the token.
            self.assertTrue(workspace.Git(str(self.tree), runner=self.runner).dirty_paths())
            self.assertIn(SESSION_TOKEN, seen.read_text(encoding="utf-8"))
            seen.unlink()
            sha = workspace.commit_all(self.tree, "P1: change the value", runner=self.runner)
        self.assertEqual(sha, rev(self.tree, "HEAD"))
        lines = seen.read_text(encoding="utf-8").split()
        self.assertTrue(lines, "the filter did not run, so the test would prove nothing")
        self.assertEqual(set(lines), {"none"})

    def test_the_engine_reads_a_phase_work_tree_only_through_the_reduced_environment(self) -> None:
        """The engine has no reader of its own for a work tree: it would hand a filter the session's credentials."""
        source = "".join((_support.ROOT / "gvidanto" / name).read_text(encoding="utf-8")
                         for name in ("engine.py", "merging.py", "rounds.py"))
        self.assertEqual(source.count("workspace.tree_reader("), 2)
        for line in source.splitlines():
            if "Git(" in line and "worktree" in line:
                self.fail("a plain Git reader on a work tree: " + line.strip())

    def test_the_message_is_never_an_argument(self) -> None:
        """What a plan calls a phase reaches Git on standard input only."""
        write(self.tree / "README.md", "two\n")
        message = "P1: $(id) `id` --amend ; rm -rf / && ZEBRAMARKER"
        workspace.commit_all(self.tree, message, runner=self.runner)
        self.assertEqual(real_git(self.tree, "log", "-1", "--format=%B").strip(), message)
        for call in self.runner.calls:
            self.assertFalse([part for part in call if "ZEBRAMARKER" in part or "$(id)" in part], call)
        self.assertEqual([text for text in self.runner.inputs if text is not None], [message])

    def test_a_hook_of_the_work_tree_gets_no_credential(self) -> None:
        """A hook can be a file the Implementer wrote a moment ago: it sees no token and no agent."""
        seen = self.base / "hook saw.txt"
        real_git(self.project, "config", "--local", "core.hooksPath", ".githooks")
        hook = self.tree / ".githooks" / "pre-commit"
        write(
            hook,
            "#!/bin/sh\n"
            "printf '%s|%s|%s|%s|%s|%s' \"${GH_TOKEN:-none}\" \"${GITHUB_TOKEN:-none}\" \"${SSH_AUTH_SOCK:-none}\" "
            "\"${DEPLOY_API_KEY:-none}\" \"${GIT_CONFIG_KEY_0:-none}\" \"${GIT_CONFIG_VALUE_0-unset}\" > "
            f"'{seen.as_posix()}'\n",
        )
        hook.chmod(0o755)
        write(self.tree / "README.md", "two\n")
        session = {
            "GH_TOKEN": "FAKE-SESSION-TOKEN-123",
            "GITHUB_TOKEN": "FAKE-SESSION-TOKEN-456",
            "SSH_AUTH_SOCK": "fake-agent-socket",
            "DEPLOY_API_KEY": "fake-deploy-key",
        }
        with mock.patch.dict(os.environ, session):
            sha = workspace.commit_all(self.tree, "P1: add a hook and a change", runner=self.runner)
        self.assertEqual(sha, rev(self.tree, "HEAD"))
        self.assertTrue(seen.is_file(), "the hook of the project did not run")
        self.assertEqual(seen.read_text(encoding="utf-8"), "none|none|none|none|credential.helper|")
        for env in self.runner.envs:
            if env is not None:
                self.assertFalse(set(session.values()) & set(env.values()))

    def test_the_environment_of_a_hook(self) -> None:
        session = {"GH_TOKEN": "t1", "GITHUB_TOKEN": "t2", "SSH_AUTH_SOCK": "s", "NPM_TOKEN": "n", "GIT_ASKPASS": "a"}
        with mock.patch.dict(os.environ, session):
            env = workspace.hook_env()
        self.assertFalse(set(session) & set(env))
        self.assertEqual(env["GH_CONFIG_DIR"], os.devnull)
        self.assertEqual(
            (env["GIT_CONFIG_COUNT"], env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_VALUE_0"]),
            ("1", "credential.helper", ""),
        )
        self.assertEqual(env["GCM_INTERACTIVE"], "never")
        # The identity and the signing of a commit come from the user's own configuration.
        self.assertNotIn("GIT_CONFIG_GLOBAL", {key for key in env if key not in os.environ})

    def test_nothing_changed_gives_none_and_no_commit(self) -> None:
        before = repository_state(self.project)
        index = (self.project / ".git" / "worktrees" / PHASE_ID / "index").read_bytes()
        self.assertIsNone(workspace.commit_all(self.tree, "nothing to say", runner=self.runner))
        self.assertEqual(self.runner.writes(), [])
        self.assertEqual(repository_state(self.project), before)
        self.assertEqual((self.project / ".git" / "worktrees" / PHASE_ID / "index").read_bytes(), index)
        self.assertEqual(rev(self.tree, "HEAD"), self.first)
        self.assertEqual(real_git(self.project, "rev-list", "--count", "--all").strip(), "1")

    def test_a_change_that_cancels_itself_gives_none(self) -> None:
        write(self.tree / "README.md", "two\n")
        sha = workspace.commit_all(self.tree, "P1: two", runner=self.runner)
        self.assertIsNotNone(sha)
        write(self.tree / "README.md", "two\n")
        self.assertIsNone(workspace.commit_all(self.tree, "P1: again", runner=self.runner))
        self.assertEqual(rev(self.tree, "HEAD"), sha)

    def test_the_user_work_tree_is_not_committed_from(self) -> None:
        write(self.project / "README.md", "edited by the user\n")
        write(self.project / "notes заметки.txt", "untracked\n")
        before = user_state(self.project)
        write(self.tree / "README.md", "two\n")
        sha = workspace.commit_all(self.tree, "P1: two", runner=self.runner)
        self.assertEqual(user_state(self.project), before)
        names = real_git(self.tree, "show", "--name-only", "--format=", str(sha)).split()
        self.assertEqual(names, ["README.md"])
        self.assertEqual(real_git(self.tree, "show", f"{sha}:README.md"), "two\n")

    def test_without_an_identity_nothing_is_staged_or_committed(self) -> None:
        real_git(self.project, "config", "--local", "--unset", "user.name")
        real_git(self.project, "config", "--local", "--unset", "user.email")
        write(self.tree / "README.md", "two\n")
        with self.assertRaises(errors.ProjectError) as caught:
            workspace.commit_all(self.tree, "P1: two", runner=self.runner)
        for expected in ("user.name", "user.email", "git config user.name", "git config user.email"):
            self.assertIn(expected, caught.exception.message)
        self.assertEqual(self.runner.writes(), [])
        self.assertEqual(real_git(self.tree, "diff", "--cached", "--name-only"), "")
        self.assertEqual(rev(self.tree, "HEAD"), self.first)

    def test_half_an_identity_is_not_enough(self) -> None:
        real_git(self.project, "config", "--local", "--unset", "user.email")
        write(self.tree / "README.md", "two\n")
        with self.assertRaises(errors.ProjectError) as caught:
            workspace.commit_all(self.tree, "P1: two", runner=self.runner)
        self.assertIn("(user.email missing)", caught.exception.message)
        self.assertEqual(self.runner.writes(), [])
        self.assertEqual(rev(self.tree, "HEAD"), self.first)

    def test_only_a_phase_work_tree_is_committed(self) -> None:
        write(self.project / "README.md", "edited by the user\n")
        plain = self.project / ".gvidanto" / "work" / PROJECT_ID / "P9"
        write(plain / "file.txt", "not a work tree\n")
        elsewhere = self.base / "linked tree"
        real_git(self.project, "worktree", "add", "--quiet", "-b", "side", str(elsewhere))
        write(elsewhere / "README.md", "changed\n")
        before = repository_state(self.project)
        for directory in (self.project, plain, elsewhere, self.tree / "src", self.project / ".gvidanto"):
            with self.subTest(directory=directory.name):
                with self.assertRaises(errors.ReadOnlyViolation):
                    workspace.commit_all(directory, "x", runner=self.runner)
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(repository_state(self.project), before)
        self.assertEqual(rev(elsewhere, "HEAD"), self.first)

    def test_a_message_that_git_could_misread_is_refused(self) -> None:
        write(self.tree / "README.md", "two\n")
        for message in ("", "   ", "--amend", "-m", "bad\x00byte", "bad\rreturn", None, 7):
            with self.subTest(message=message):
                with self.assertRaises(errors.UsageError):
                    workspace.commit_all(self.tree, message, runner=self.runner)  # type: ignore[arg-type]
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(rev(self.tree, "HEAD"), self.first)

    def test_a_hook_that_rejects_the_commit_is_reported_without_secrets(self) -> None:
        hook = self.project / ".git" / "hooks" / "pre-commit"
        write(hook, f"#!/bin/sh\necho \"policy says no {TOKEN}\" >&2\nexit 1\n")
        os.chmod(hook, 0o755)
        write(self.tree / "README.md", "two\n")
        with self.assertRaises(errors.GitError) as caught:
            workspace.commit_all(self.tree, "P1: two", runner=self.runner)
        message = caught.exception.message
        self.assertIn("git commit failed with exit code 1", message)
        self.assertIn("policy says no [redacted]", message)
        self.assertNotIn(TOKEN, message)
        self.assertEqual(rev(self.tree, "HEAD"), self.first)
        hook.unlink()
        sha = workspace.commit_all(self.tree, "P1: two", runner=self.runner)
        self.assertEqual(sha, rev(self.tree, "HEAD"))
        self.assertNotEqual(sha, self.first)


class PushBranchTest(RepositoryCase):
    def test_exactly_the_phase_branch_is_pushed(self) -> None:
        work, sha = self.phase_with_commit()
        self.assertEqual(refs(self.origin), {"refs/heads/main": self.first})
        self.runner.calls.clear()
        self.assertIsNone(workspace.push_branch(work.worktree, BRANCH, runner=self.runner))
        self.assertEqual(refs(self.origin), {"refs/heads/main": self.first, "refs/heads/" + BRANCH: sha})
        self.assertEqual(self.runner.writes(), [[*PUSH, "origin", REFSPEC]])
        self.assertEqual(self.runner.timeouts[-1], 600.0)
        self.assertEqual(rev(self.project, f"refs/remotes/origin/{BRANCH}"), sha)
        self.assertEqual(rev(self.project, "refs/heads/main"), self.first)

    def test_a_given_commit_is_pushed_whatever_the_branch_points_at(self) -> None:
        """The verified commit is published, not a commit somebody added after it."""
        work, sha = self.phase_with_commit()
        write(work.worktree / "src" / "app.py", "VALUE = 99\n")
        later = workspace.commit_all(work.worktree, "P1: not verified", runner=self.runner)
        self.assertNotEqual(later, sha)
        self.runner.calls.clear()
        workspace.push_branch(work.worktree, BRANCH, sha=sha, runner=self.runner)
        self.assertEqual(refs(self.origin), {"refs/heads/main": self.first, "refs/heads/" + BRANCH: sha})
        self.assertEqual(self.runner.writes(), [[*PUSH, "origin", f"{sha}:refs/heads/{BRANCH}"]])
        for bad in (sha[:12], "HEAD", "refs/heads/main", "", 7):
            with self.subTest(sha=bad):
                with self.assertRaises(errors.UsageError):
                    workspace.push_branch(work.worktree, BRANCH, sha=bad, runner=self.runner)  # type: ignore[arg-type]
        self.assertEqual(refs(self.origin), {"refs/heads/main": self.first, "refs/heads/" + BRANCH: sha})

    def test_a_fix_updates_the_same_branch(self) -> None:
        work, sha = self.phase_with_commit()
        workspace.push_branch(work.worktree, BRANCH, runner=self.runner)
        write(work.worktree / "src" / "app.py", "VALUE = 3\n")
        fix = workspace.commit_all(work.worktree, "P1: fix the value", runner=self.runner)
        workspace.push_branch(work.worktree, BRANCH, runner=self.runner)
        self.assertNotEqual(fix, sha)
        self.assertEqual(refs(self.origin), {"refs/heads/main": self.first, "refs/heads/" + BRANCH: fix})

    def test_other_branches_are_refused_before_any_command(self) -> None:
        work, _ = self.phase_with_commit()
        real_git(self.project, "branch", "feature/x", self.first)
        self.runner.calls.clear()
        for branch in ("main", "feature/x", "gvidanto/demo-1", "gvidanto/demo-1/p1/x", "+" + BRANCH, ":" + BRANCH,
                       REFSPEC, "refs/heads/" + BRANCH, "--all", "", None):
            with self.subTest(branch=branch):
                with self.assertRaises(errors.ReadOnlyViolation):
                    workspace.push_branch(work.worktree, branch, runner=self.runner)  # type: ignore[arg-type]
        for remote in (URL, "../other", str(self.origin), "-x", "", None):
            with self.subTest(remote=remote):
                with self.assertRaises(errors.UsageError):
                    workspace.push_branch(work.worktree, BRANCH, remote, runner=self.runner)  # type: ignore[arg-type]
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(refs(self.origin), {"refs/heads/main": self.first})

    def test_a_rewritten_branch_is_not_forced_onto_the_remote(self) -> None:
        work, sha = self.phase_with_commit()
        workspace.push_branch(work.worktree, BRANCH, runner=self.runner)
        real_git(work.worktree, "commit", "--quiet", "--amend", "-m", "rewritten")
        self.assertNotEqual(rev(work.worktree, "HEAD"), sha)
        with self.assertRaises(errors.GitError):
            workspace.push_branch(work.worktree, BRANCH, runner=self.runner)
        self.assertEqual(refs(self.origin), {"refs/heads/main": self.first, "refs/heads/" + BRANCH: sha})

    def test_tags_are_not_pushed_even_when_the_project_asks_for_it(self) -> None:
        work, sha = self.phase_with_commit()
        real_git(self.project, "config", "--local", "push.followTags", "true")
        real_git(work.worktree, "tag", "-a", "v-local", "-m", "a local tag")
        workspace.push_branch(work.worktree, BRANCH, runner=self.runner)
        self.assertEqual(refs(self.origin), {"refs/heads/main": self.first, "refs/heads/" + BRANCH: sha})

    def test_an_unknown_remote_name_pushes_nowhere(self) -> None:
        work, _ = self.phase_with_commit()
        self.runner.calls.clear()
        with self.assertRaises(errors.ReadOnlyViolation):
            workspace.push_branch(work.worktree, BRANCH, "upstream", runner=self.runner)
        self.assertEqual(self.runner.writes(), [])
        self.assertEqual(refs(self.origin), {"refs/heads/main": self.first})


class NoHookEnvTest(unittest.TestCase):
    """The environment of the commands that reach the remote from the user's checkout."""

    def env(self, **outside: str) -> dict[str, str]:
        clean = {key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG")}
        with mock.patch.dict(os.environ, {**clean, **outside}, clear=True):
            return workspace.no_hook_env()

    def test_the_hook_path_is_the_only_entry_when_there_is_none(self) -> None:
        env = self.env(GIT_CONFIG_KEY_3="core.hooksPath", GIT_CONFIG_VALUE_3="hooks")
        self.assertEqual(env["GIT_CONFIG_COUNT"], "1")
        self.assertEqual((env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_VALUE_0"]), ("core.hooksPath", os.devnull))
        self.assertNotIn("GIT_CONFIG_KEY_3", env)

    def test_entries_from_outside_stay_and_the_hook_path_comes_last(self) -> None:
        env = self.env(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="safe.bareRepository", GIT_CONFIG_VALUE_0="explicit")
        self.assertEqual(env["GIT_CONFIG_COUNT"], "2")
        self.assertEqual((env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_VALUE_0"]), ("safe.bareRepository", "explicit"))
        self.assertEqual((env["GIT_CONFIG_KEY_1"], env["GIT_CONFIG_VALUE_1"]), ("core.hooksPath", os.devnull))

    def test_settings_handed_down_by_git_c_are_dropped(self) -> None:
        env = self.env(GIT_CONFIG_PARAMETERS="'core.hookspath'='hooks'")
        self.assertNotIn("GIT_CONFIG_PARAMETERS", env)

    def test_a_count_that_is_not_a_number_is_read_as_none(self) -> None:
        env = self.env(GIT_CONFIG_COUNT="many", GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0="hooks")
        self.assertEqual(env["GIT_CONFIG_COUNT"], "1")
        self.assertEqual(env["GIT_CONFIG_VALUE_0"], os.devnull)


class CleanCheckoutTest(RepositoryCase):
    def setUp(self) -> None:
        super().setUp()
        write(self.project / "README.md", "two\n")
        write(self.project / "data файл.txt", "данные\n")
        real_git(self.project, "add", "-A")
        real_git(self.project, "commit", "--quiet", "-m", "second")
        self.second = rev(self.project, "HEAD")
        write(self.project / "README.md", "not committed\n")
        write(self.project / "untracked.txt", "not committed either\n")
        self.dest = self.base / "clean copy копия"
        self.first_files = {"README.md": b"one\n", "src/app.py": b"VALUE = 1\n", "src/old.py": b"OLD = True\n"}

    def test_no_hook_of_the_commit_runs_and_no_credential_is_handed_over(self) -> None:
        """A hook path of the user's own configuration must not run a file of a commit nobody reviewed."""
        seen = self.base / "hook saw.txt"
        hook = self.project / ".githooks" / "post-checkout"
        write(hook, "#!/bin/sh\nprintf '%s' \"${GH_TOKEN:-none}\" > " + f"'{seen.as_posix()}'\n")
        real_git(self.project, "add", ".githooks")
        real_git(self.project, "update-index", "--chmod=+x", ".githooks/post-checkout")
        real_git(self.project, "commit", "--quiet", "-m", "a hook in the tree")
        third = rev(self.project, "HEAD")
        home = self.base / "home"
        write(home / ".gitconfig", "[core]\n\thooksPath = .githooks\n")
        session = {"HOME": str(home), "USERPROFILE": str(home), "XDG_CONFIG_HOME": str(home / "xdg"),
                   "GH_TOKEN": "FAKE-SESSION-TOKEN-123"}
        with mock.patch.dict(os.environ, session):
            for name in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_CONFIG_COUNT"):
                os.environ.pop(name, None)
            # The control: called the ordinary way, Git runs the hook of the commit with the token.
            control = self.base / "control"
            proc.run(["git", "clone", "--quiet", "--no-checkout", str(self.project), str(control)])
            proc.run(["git", "-C", str(control), "checkout", "--quiet", "--detach", third])
            self.assertTrue(seen.is_file(), "the control did not run the hook, so the test would prove nothing")
            self.assertEqual(seen.read_text(encoding="utf-8"), "FAKE-SESSION-TOKEN-123")
            seen.unlink()
            for keep_git, name in ((False, "clean one"), (True, "clean two")):
                workspace.clean_checkout(self.project, third, self.base / name, keep_git=keep_git, runner=self.runner)
                self.assertTrue((self.base / name / ".githooks" / "post-checkout").is_file())
            self.assertFalse(seen.exists(), "a hook of the commit ran while the clean checkout was built")
        writes = [env for call, env in zip(self.runner.calls, self.runner.envs) if "clone" in call or "checkout" in call]
        self.assertEqual(len(writes), 4)
        for env in writes:
            self.assertIsNotNone(env)
            self.assertNotIn("FAKE-SESSION-TOKEN-123", env.values())
            self.assertEqual((env["GIT_CONFIG_COUNT"], env["GIT_CONFIG_KEY_1"], env["GIT_CONFIG_VALUE_1"]),
                             ("2", "core.hooksPath", os.devnull))

    def test_exactly_the_commit_without_repository_data(self) -> None:
        before = repository_state(self.project)
        found = workspace.clean_checkout(self.project, self.first, self.dest, keep_git=False, runner=self.runner)
        self.assertEqual(found, self.dest)
        self.assertEqual(tree_bytes(self.dest), self.first_files)
        self.assertFalse((self.dest / ".git").exists())
        self.assertEqual(repository_state(self.project), before)
        self.assertEqual(
            self.runner.writes(),
            [[*CLONE, str(self.project), str(self.dest)], ["checkout", "--quiet", "--detach", self.first]],
        )

    def test_newer_commits_and_uncommitted_changes_stay_out(self) -> None:
        workspace.clean_checkout(self.project, self.second, self.dest, keep_git=True, runner=self.runner)
        expected = dict(self.first_files)
        expected.update({"README.md": b"two\n", "data файл.txt": "данные\n".encode("utf-8")})
        self.assertEqual(tree_bytes(self.dest), expected)
        self.assertEqual((self.dest / ".git" / "HEAD").read_text(encoding="utf-8"), self.second + "\n")
        self.assertEqual(real_git(self.dest, "status", "--porcelain"), "")
        self.assertTrue(workspace.is_sandbox(self.dest))
        self.assertEqual((self.project / "README.md").read_bytes(), b"not committed\n")

    def test_a_phase_work_tree_can_be_the_source(self) -> None:
        work, sha = self.phase_with_commit()
        write(work.worktree / "src" / "app.py", "VALUE = 'not committed'\n")
        workspace.clean_checkout(work.worktree, sha, self.dest, keep_git=False, runner=self.runner)
        self.assertEqual(tree_bytes(self.dest)["src/app.py"], b"VALUE = 2\n")
        workspace.clean_checkout(self.project, sha, self.base / "second copy", keep_git=False, runner=self.runner)
        self.assertEqual(tree_bytes(self.base / "second copy"), tree_bytes(self.dest))

    def test_an_existing_destination_is_never_used(self) -> None:
        write(self.dest / "kept.txt", "kept\n")
        empty = self.base / "empty"
        empty.mkdir()
        for dest in (self.dest, empty):
            with self.subTest(dest=dest.name):
                with self.assertRaises(errors.ProjectError):
                    workspace.clean_checkout(self.project, self.first, dest, keep_git=False, runner=self.runner)
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(tree_bytes(self.dest), {"kept.txt": b"kept\n"})
        self.assertEqual(list(empty.iterdir()), [])

    def test_only_a_full_commit_name_is_accepted(self) -> None:
        for sha in (self.first[:12], "main", "HEAD", "-x", "--upload-pack=x", "", None, self.first + "^"):
            with self.subTest(sha=sha):
                with self.assertRaises(errors.UsageError):
                    workspace.clean_checkout(self.project, sha, self.dest, keep_git=False,  # type: ignore[arg-type]
                                             runner=self.runner)
        self.assertEqual(self.runner.calls, [])
        self.assertFalse(self.dest.exists())

    def test_an_unknown_commit_leaves_nothing_behind(self) -> None:
        before = repository_state(self.project)
        with self.assertRaises(errors.GitError):
            workspace.clean_checkout(self.project, "0" * 39 + "1", self.dest, keep_git=True, runner=self.runner)
        self.assertFalse(self.dest.exists())
        self.assertEqual(repository_state(self.project), before)

    def test_a_directory_that_is_no_repository_leaves_nothing_behind(self) -> None:
        plain = self.base / "plain"
        plain.mkdir()
        with self.assertRaises(errors.GitError):
            workspace.clean_checkout(plain, self.first, self.dest, keep_git=True, runner=self.runner)
        self.assertFalse(self.dest.exists())


class TargetCommitTest(RepositoryCase):
    """The commit a Planner reads and a phase starts from: the target, never the checkout (P8-AC7)."""

    def test_a_fetch_brings_the_commit_of_the_remote_and_leaves_the_checkout(self) -> None:
        pushed = self.advance_remote()
        real_git(self.project, "checkout", "--quiet", "-b", "scratch")
        write(self.project / "README.md", "unsaved\n")
        found = workspace.target_commit(self.project, "main", fetch=True, runner=self.runner)
        self.assertEqual(found, pushed)
        self.assertEqual(rev(self.project, "refs/remotes/origin/main"), pushed)
        self.assertEqual((rev(self.project, "HEAD"), rev(self.project, "refs/heads/main")), (self.first, self.first))
        self.assertEqual((self.project / "README.md").read_text(encoding="utf-8"), "unsaved\n")

    def test_without_a_fetch_it_is_the_branch_as_the_repository_has_it(self) -> None:
        self.advance_remote()
        found = workspace.target_commit(self.project, "main", fetch=False, runner=self.runner)
        self.assertEqual(found, self.first)
        self.assertEqual(self.runner.writes(), [])
        real_git(self.project, "remote", "remove", "origin")
        self.assertEqual(workspace.target_commit(self.project, "main", fetch=True, runner=self.runner), self.first)

    def test_a_target_that_cannot_be_read_is_an_error(self) -> None:
        with self.assertRaises(errors.GitError):
            workspace.target_commit(self.project, "absent", fetch=False, runner=self.runner)
        self.origin.rename(self.base / "moved away.git")
        with self.assertRaises(errors.GitError):
            workspace.target_commit(self.project, "main", fetch=True, runner=self.runner)


class ReadHelpersTest(RepositoryCase):
    def setUp(self) -> None:
        super().setUp()
        write(self.project / "README.md", "two\n")
        write(self.project / "data файл.txt", "данные\n")
        real_git(self.project, "mv", "src/old.py", "src/renamed.py")
        real_git(self.project, "add", "-A")
        real_git(self.project, "commit", "--quiet", "-m", "second")
        self.second = rev(self.project, "HEAD")

    def test_changed_paths(self) -> None:
        found = workspace.changed_paths(self.project, self.first, self.second, runner=self.runner)
        self.assertEqual(sorted(found), ["README.md", "data файл.txt", "src/old.py", "src/renamed.py"])
        self.assertEqual(workspace.changed_paths(self.project, self.second, self.second, runner=self.runner), [])
        self.assertEqual(self.runner.writes(), [])

    def test_diff_text(self) -> None:
        text = workspace.diff_text(self.project, self.first, self.second, runner=self.runner)
        for expected in ("diff --git a/README.md b/README.md", "-one", "+two", "+данные", "deleted file mode",
                         "+++ b/src/renamed.py"):
            self.assertIn(expected, text)
        self.assertEqual(workspace.diff_text(self.project, self.second, self.second, runner=self.runner), "")
        self.assertEqual(self.runner.writes(), [])
        for args in self.runner.git():
            self.assertEqual(args[:3], ["diff", "--no-ext-diff", "--no-textconv"])

    def test_raw_changes(self) -> None:
        """P11: the files with their modes and status, in the order of the patch; a rename is two files."""
        parts = workspace.raw_changes(self.project, self.first, self.second, runner=self.runner).split("\0")
        self.assertEqual(parts.pop(), "")
        entries = {name: meta.split(" ") for meta, name in zip(parts[::2], parts[1::2])}
        self.assertEqual({name: (meta[0], meta[1], meta[4]) for name, meta in entries.items()}, {
            "README.md": (":100644", "100644", "M"), "data файл.txt": (":000000", "100644", "A"),
            "src/old.py": (":100644", "000000", "D"), "src/renamed.py": (":000000", "100644", "A"),
        })
        patch = workspace.diff_text(self.project, self.first, self.second, runner=self.runner)
        self.assertEqual(patch.count("diff --git "), len(entries))
        self.assertEqual(workspace.raw_changes(self.project, self.second, self.second, runner=self.runner), "")
        self.assertEqual(self.runner.writes(), [])
        for args in self.runner.git():
            self.assertEqual(args[:3], ["diff", "--no-ext-diff", "--no-textconv"])
            self.assertIn("--no-renames", args)

    def test_only_full_commit_names_are_compared(self) -> None:
        runner = FakeRunner()
        for function in (workspace.changed_paths, workspace.diff_text, workspace.raw_changes):
            for base, head in (("main", self.second), (self.first, "HEAD"), ("--output=x", self.second),
                               (self.first[:10], self.second), (self.first, None)):
                with self.subTest(function=function.__name__, base=base, head=head):
                    with self.assertRaises(errors.UsageError):
                        function(self.project, base, head, runner=runner)
        self.assertEqual(runner.calls, [])

    def test_head_sha(self) -> None:
        self.assertEqual(workspace.head_sha(self.project, runner=self.runner), self.second)
        empty = self.base / "unborn"
        empty.mkdir()
        real_git(empty, "init", "--quiet", "--initial-branch=main")
        with self.assertRaises(errors.GitError):
            workspace.head_sha(empty, runner=self.runner)


class RemoveTreeTest(unittest.TestCase):
    def test_read_only_files_are_removed_and_a_missing_path_is_fine(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto rm ") as name:
            top = Path(name) / "tree with space"
            write(top / "a" / "locked.txt", "x\n")
            os.chmod(top / "a" / "locked.txt", 0o444)
            keep = Path(name) / "keep.txt"
            write(keep, "kept\n")
            workspace.remove_tree(top)
            self.assertFalse(top.exists())
            workspace.remove_tree(top)
            self.assertEqual(sorted(p.name for p in Path(name).iterdir()), ["keep.txt"])


class SandboxTest(unittest.TestCase):
    """The fictional project of the offline run, and one phase inside it."""

    FILES = {"reports/export.py": "def to_csv(rows, columns):\n    return ''\n", "README.md": "Reports\n"}

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="gvidanto box ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "sand box песочница"
        self.runner = Recorder()

    def test_a_sandbox_is_a_project_with_a_local_remote(self) -> None:
        box = workspace.create_sandbox(self.base, self.FILES, runner=self.runner)
        self.assertEqual((box.origin, box.project, box.target), (self.base / "origin.git", self.base / "project",
                                                                  "main"))
        self.assertEqual(box.base_sha, rev(box.project, "HEAD"))
        self.assertEqual(refs(box.origin), {"refs/heads/main": box.base_sha})
        self.assertEqual(bare_git(box.origin, "rev-parse", "--is-bare-repository").strip(), "true")
        self.assertEqual(real_git(box.project, "symbolic-ref", "HEAD").strip(), "refs/heads/main")
        self.assertEqual(tree_bytes(box.project), {name: text.encode("utf-8") for name, text in self.FILES.items()})
        self.assertEqual(
            real_git(box.project, "log", "-1", "--format=%an <%ae>|%cn <%ce>|%s").strip(),
            "Demo Author <demo@example.invalid>|Demo Author <demo@example.invalid>|Initial commit",
        )
        self.assertTrue(Path(real_git(box.project, "remote", "get-url", "origin").strip()).samefile(box.origin))
        self.assertTrue(workspace.is_sandbox(box.project))
        self.assertEqual(
            self.runner.writes(),
            [
                ["init", "--quiet", "--bare", "--template=", "--initial-branch=main"],
                ["init", "--quiet", "--template=", "--initial-branch=main"],
                ["config", "--local", "user.name", "Demo Author"],
                ["config", "--local", "user.email", "demo@example.invalid"],
                ["config", "--local", "commit.gpgsign", "false"],
                ["config", "--local", "core.autocrlf", "false"],
                ["remote", "add", "origin", str(box.origin)],
                ["add", "-A"],
                ["commit", "--quiet", "-F", "-"],
                [*PUSH, "origin", MAIN_REFSPEC],
            ],
        )

    def test_no_hook_runs_while_a_sandbox_is_made(self) -> None:
        """A hook of the user's configuration is no part of a fictional project: the pushing side runs none."""
        workspace.create_sandbox(self.base, self.FILES, runner=self.runner)
        writes = self.runner.write_envs()
        self.assertEqual(len(writes), 10)
        for args, env in writes:
            self.assertTrue(hooks_are_off(env), args)

    def test_no_hook_of_a_template_folder_reaches_a_sandbox(self) -> None:
        """P9, review finding G2: the origin runs its own hooks when it is pushed to, so it must hold none."""
        outside = Path(self.base).parent
        seen = outside / "hook saw.txt"
        template = outside / "template folder"
        for name in ("pre-receive", "update", "post-receive", "post-update", "reference-transaction", "pre-commit",
                     "pre-push", "post-checkout"):
            hook = template / "hooks" / name
            write(hook, "#!/bin/sh\nprintf '%s %s\\n' " + name + " \"${GH_TOKEN:-none}\" >> "
                  + f"'{seen.as_posix()}'\n")
            os.chmod(hook, 0o755)
        session = {"GIT_TEMPLATE_DIR": str(template), "GH_TOKEN": SESSION_TOKEN}
        with mock.patch.dict(os.environ, session):
            # The control: a repository made the ordinary way gets the hooks and runs them when it is pushed to.
            control = outside / "control.git"
            env = {**proc.base_env(), **ISOLATION}
            self.assertTrue(proc.run(["git", "init", "--quiet", "--bare", "--initial-branch=main", str(control)],
                                     env=env).ok)
            self.assertTrue((control / "hooks" / "pre-receive").is_file(),
                            "the control got no hook from the template, so the test would prove nothing")
            source = outside / "control source"
            for args in (["init", "--quiet", "--initial-branch=main", str(source)],
                         ["-C", str(source), "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit",
                          "--quiet", "--allow-empty", "--no-verify", "-m", "one"],
                         ["-C", str(source), "push", "--quiet", "--no-verify", str(control), "HEAD:refs/heads/main"]):
                done = proc.run(["git", *args], env=env)
                self.assertTrue(done.ok, done.stderr)
            self.assertIn("pre-receive " + SESSION_TOKEN, seen.read_text(encoding="utf-8"))
            seen.unlink()
            # The sandbox: made, committed and pushed by the module, and no hook anywhere, from its first command on.
            box = workspace.create_sandbox(self.base, self.FILES, runner=self.runner)
            self.assertFalse(seen.exists(), "a hook of the template folder ran while the sandbox was made")
            work = workspace.prepare_phase(
                box.project, project_id=PROJECT_ID, phase_id=PHASE_ID, target="main", runner=self.runner
            )
            write(work.worktree / "README.md", "Reports, second edition\n")
            sha = workspace.commit_all(work.worktree, "P1: edit", runner=self.runner)
            workspace.push_branch(work.worktree, BRANCH, sha=sha, runner=self.runner)
        self.assertEqual(refs(box.origin)["refs/heads/" + BRANCH], sha)
        for repo in (box.origin, box.project / ".git"):
            self.assertFalse((repo / "hooks").exists(), repo)
        self.assertFalse(seen.exists(), "a hook of the template folder ran in the sandbox")

    def test_no_command_names_an_address_outside_the_machine(self) -> None:
        workspace.create_sandbox(self.base, self.FILES, runner=self.runner)
        self.assertTrue(self.runner.calls)
        for call in self.runner.calls:
            self.assertEqual(os.path.basename(call[0]).lower().removesuffix(".exe"), "git")
            for part in call:
                for marker in ("http://", "https://", "ssh://", "git@"):
                    self.assertNotIn(marker, part)

    def test_one_phase_from_work_tree_to_pushed_branch(self) -> None:
        box = workspace.create_sandbox(self.base, self.FILES, runner=self.runner)
        work = workspace.prepare_phase(
            box.project, project_id=PROJECT_ID, phase_id=PHASE_ID, target="main", runner=self.runner
        )
        self.assertEqual(work.base_sha, box.base_sha)
        write(work.worktree / "reports" / "export.py", "def to_csv(rows, columns):\n    return ','.join(columns)\n")
        sha = workspace.commit_all(work.worktree, "P1: write the header", runner=self.runner)
        workspace.push_branch(work.worktree, work.branch, runner=self.runner)
        self.assertEqual(refs(box.origin), {"refs/heads/main": box.base_sha, "refs/heads/" + BRANCH: sha})
        self.assertEqual(workspace.changed_paths(box.project, box.base_sha, str(sha), runner=self.runner),
                         ["reports/export.py"])
        self.assertEqual(real_git(box.project, "status", "--porcelain"), "")
        with self.assertRaises(errors.ReadOnlyViolation):
            workspace.push_branch(box.project, "main", runner=self.runner)

    def test_an_occupied_directory_is_refused(self) -> None:
        write(self.base / "kept.txt", "kept\n")
        with self.assertRaises(errors.ProjectError):
            workspace.create_sandbox(self.base, self.FILES, runner=self.runner)
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(tree_bytes(self.base), {"kept.txt": b"kept\n"})

    def test_bad_input_is_refused_before_anything_is_created(self) -> None:
        cases: tuple[tuple[Mapping[str, str], str], ...] = (
            ({}, "main"),
            ({"../escape.txt": "x"}, "main"),
            ({os.path.abspath(os.path.join(os.sep, "srv", "x.txt")): "x"}, "main"),
            ({".git/hooks/pre-commit": "x"}, "main"),
            ({".gvidanto/state.json": "x"}, "main"),
            (self.FILES, "--upload-pack=x"),
            (self.FILES, "a..b"),
        )
        for files, target in cases:
            with self.subTest(files=sorted(files), target=target):
                with self.assertRaises(errors.UsageError):
                    workspace.create_sandbox(self.base, files, target=target, runner=self.runner)
        self.assertEqual(self.runner.calls, [])
        self.assertFalse(self.base.exists())


if __name__ == "__main__":
    unittest.main()
