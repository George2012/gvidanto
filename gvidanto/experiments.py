"""An experiment of an expert: one agreed check, in a copy that is proven to be cut off (R-EXPERT-4).

An expert may propose a test that would settle a dispute. The module runs
it, never the expert, and only as a check the owner agreed to word for word,
on the commit in dispute, with new files the expert wrote. Those files are
code nobody reviewed, so a clean copy and a reduced environment are not
enough (D-023): the check runs inside ``bwrap``, without a network, without
the user's files and with nothing writable but the copy. Whether that holds
on this machine is tried every time before it is relied on
(:func:`isolation_problem`). Where it does not hold nothing runs, and the
expert decides from what can be read.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from gvidanto import proc, quarantine, verify, workspace
from gvidanto.clock import Clock, utc_now
from gvidanto.errors import GvidantoError, ToolMissing, ToolTimeout
from gvidanto.fileops import unusable_name
from gvidanto.textutil import ending, redact, sha256_text, tail

SANDBOX = "bwrap"
ISOLATION = "bubblewrap"
#: How many experiments one expert may ask for at once, and what each may bring along.
MAX_EXPERIMENTS = 3
MAX_FILES = 5
MAX_FILE_CHARS = 64 * 1024
PROBE_SECONDS = 20.0

RAN = "ran"
REFUSED = "refused"
UNPROVEN = "isolation not proven"

_KEYS = frozenset({"finding", "check", "purpose", "files"})
_FILE_KEYS = frozenset({"path", "content"})
#: Where the copy lies inside the sandbox.
_WORK = "/work"
#: All that the sandbox program itself is started with. What clears the environment of the check does not clear
#: that of the program around it, so nothing of this session is handed to either.
_START_ENV = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
#: What one process inside may use, set by ``prlimit`` before the check starts: private memory, processes, the size
#: of one file, no memory dumps. The number and the sum of the files are not limited (``SECURITY.md``).
LIMITS = {"data": 4 * 1024**3, "nproc": 1024, "fsize": 1024**3, "core": 0}
#: The programs and libraries of the system; everything else of the machine does not exist inside.
_SYSTEM = ("/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32")
_ETC = ("/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/alternatives")

# What the probe finds out from inside. It prints one JSON object and touches nothing it could change.
_PROBE = """
import json, os, resource, sys
canary, network, name, size = sys.argv[1:]
found = {"canary": os.path.lexists(canary), "env": name in os.environ, "system": False, "work": False}
found["others"] = False
for entry in os.listdir("/proc"):
    if entry.isdigit():
        found["others"] = found["others"] or int(entry) != os.getpid()
        try:
            with open("/proc/" + entry + "/environ", "rb") as handle:
                found["env"] = found["env"] or name.encode() in handle.read()
        except OSError:
            pass
found["limits"] = resource.getrlimit(resource.RLIMIT_FSIZE)[1] == int(size)
names = {line.split(":")[0].strip() for line in open("/proc/net/dev") if ":" in line}
found["network"] = os.readlink("/proc/self/ns/net") == network or bool(names - {"lo"})
for key, path in (("system", "/usr/gvidanto-probe"), ("work", "/work/gvidanto-probe")):
    try:
        with open(path, "x"):
            found[key] = True
    except OSError:
        pass
print(json.dumps(found))
"""
_WANTED = {"canary": False, "env": False, "network": False, "system": False, "work": True, "others": False,
           "limits": True}


def _is_utf8(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def validate(
    value: Any, problems: list[str], *, checks: Sequence[str], findings: Sequence[str], relative: Any
) -> list[dict[str, Any]]:
    """The experiments of a report in their normal form; every problem is added to ``problems``."""
    where = "report.experiments"
    if not isinstance(value, list) or not value or len(value) > MAX_EXPERIMENTS:
        problems.append(f"{where}: expected a list of 1 to {MAX_EXPERIMENTS} experiments, or no such field")
        return []
    found: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        place = f"{where}[{index}]"
        if not isinstance(item, dict) or set(item) != _KEYS:
            problems.append(f"{place}: expected exactly {', '.join(sorted(_KEYS))}")
            continue
        if item["finding"] not in findings:
            problems.append(f"{place}.finding: not a finding of this dispute")
        if not isinstance(item["check"], str) or item["check"] not in checks:
            problems.append(f"{place}.check: expected the id of an agreed check ({', '.join(checks)}); an experiment "
                            "never brings a command of its own")
        if not isinstance(item["purpose"], str) or not item["purpose"].strip() or not _is_utf8(item["purpose"]):
            problems.append(f"{place}.purpose: say what the result would show")
        files: list[dict[str, str]] = []
        if not isinstance(item["files"], list) or len(item["files"]) > MAX_FILES:
            problems.append(f"{place}.files: expected a list of at most {MAX_FILES} new files")
        else:
            for number, one in enumerate(item["files"]):
                spot = f"{place}.files[{number}]"
                name = relative(one["path"]) if isinstance(one, dict) and set(one) == _FILE_KEYS else None
                if name is None or not isinstance(one["content"], str) or len(one["content"]) > MAX_FILE_CHARS:
                    problems.append(f"{spot}: expected exactly path, relative to the copy, and content, a text of at "
                                    f"most {MAX_FILE_CHARS} characters")
                elif unusable_name(name) or not _is_utf8(one["content"]):
                    problems.append(f"{spot}: {unusable_name(name) or 'the content is not text that UTF-8 can hold'}")
                elif ".git" in name.lower().split("/"):
                    problems.append(f"{spot}.path: the files of Git are not part of an experiment")
                elif any(name.lower() == other["path"].lower() for other in files):
                    problems.append(f"{spot}.path: {name} is written twice")
                else:
                    files.append({"path": name, "content": one["content"]})
        found.append({**{key: item[key] for key in ("finding", "check", "purpose")}, "files": files})
    return found


# -- the sandbox -------------------------------------------------------------------------


def sandbox_argv(copy: Path, directory: str, argv: Sequence[str]) -> list[str]:
    """``argv`` inside a copy of the system that has no network and can write to ``copy`` alone.

    The check is the first process of its own process space: there is no
    other one whose environment or command line it could read.
    """
    line = [
        SANDBOX, "--unshare-all", "--as-pid-1", "--die-with-parent", "--new-session", "--cap-drop", "ALL", "--clearenv",
        "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin", "--setenv", "HOME", "/tmp", "--setenv", "LANG", "C.UTF-8",
        "--setenv", "GIT_CONFIG_GLOBAL", "/dev/null", "--setenv", "GIT_CONFIG_NOSYSTEM", "1",
        "--ro-bind", "/usr", "/usr",
    ]
    for path in _SYSTEM:
        if os.path.islink(path):
            line += ["--symlink", os.readlink(path), path]
        elif os.path.isdir(path):
            line += ["--ro-bind", path, path]
    for path in _ETC:
        line += ["--ro-bind-try", path, path]
    inside = _WORK if directory == "." else f"{_WORK}/{directory}"
    return line + ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--bind", str(copy), _WORK,
                   "--chdir", inside, "--", "prlimit", *(f"--{name}={value}" for name, value in LIMITS.items()), "--", *argv]


def offered(runner_platform: str = sys.platform) -> bool:
    """Whether this machine may be able to isolate an experiment. Nothing is started; it is proven only on use."""
    if not runner_platform.startswith("linux"):
        return False
    return any(os.access(os.path.join(directory, SANDBOX), os.X_OK) for directory in proc.search_directories())


def isolation_problem(workdir: Path, *, runner: proc.Runner = proc.run) -> str | None:
    """Why code inside the sandbox is not proven to be cut off here; ``None`` when every probe held.

    A program inside tries to see a file of the user and to write to the
    system, looks for a made-up variable the sandbox program was started with in
    the environment of every process it can see, and has to fail at each. It has
    to be alone in its process space, under the limits, in another network than
    this process with nothing but its own loopback, and able to write to its copy.
    """
    if not offered():
        return f"{UNPROVEN}: this machine has no {SANDBOX}"
    workdir.mkdir(parents=True, exist_ok=True)
    area = quarantine.make("probe-", workdir)
    try:
        canary = area / "canary"
        canary.write_text("outside\n", encoding="utf-8")
        copy = area / "copy"
        copy.mkdir()
        name = f"GVIDANTO_PROBE_{secrets.token_hex(4).upper()}"
        argv = sandbox_argv(copy, ".", ["python3", "-I", "-c", _PROBE, str(canary), os.readlink("/proc/self/ns/net"),
                                        name, str(LIMITS["fsize"])])
        try:
            done = runner(argv, cwd=str(area), env={**_START_ENV, name: "1"}, timeout=PROBE_SECONDS)
        except (ToolMissing, ToolTimeout) as error:
            return f"{UNPROVEN}: {error.message}"
        if done.returncode != 0:
            return f"{UNPROVEN}: {tail(redact(done.stderr or done.stdout), lines=2, limit=300) or 'the probe failed'}"
        try:
            found = json.loads(done.stdout)
        except ValueError:
            found = None
        if found != _WANTED:
            wrong = [key for key in _WANTED if not isinstance(found, dict) or found.get(key) != _WANTED[key]]
            return f"{UNPROVEN}: the probe failed for {', '.join(wrong)}"
        if not (copy / "gvidanto-probe").is_file():
            return f"{UNPROVEN}: the probe did not run in its copy"
    except OSError as error:
        return f"{UNPROVEN}: {type(error).__name__}"
    finally:
        left = _removed(area)
    return None if left is None else f"{UNPROVEN}: the copy of the probe could not be removed"


def run(
    repo: Path, sha: str, check: Mapping[str, Any], files: Sequence[Mapping[str, str]], *, minutes: int, workdir: Path,
    runner: proc.Runner = proc.run, clock: Clock = utc_now, timer: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Run one agreed check with the files of an experiment and record what happened.

    The caller has proven the isolation. The copy is removed in every case,
    and a copy that could not be removed is named (``left_behind``); neither the
    checkout nor a work tree of the user is written to. Nothing an expert wrote
    raises: what cannot be tried is a refused record.
    """
    area = None
    try:
        workdir.mkdir(parents=True, exist_ok=True)
        area = quarantine.make("experiment-", workdir)
        record = _run(area, repo, sha, check, files, minutes=minutes, runner=runner, clock=clock, timer=timer)
    except (OSError, ValueError) as error:
        record = {**_record(check, [], clock), "reason": f"the experiment could not be set up: {type(error).__name__}"}
    finally:
        left = _removed(area) if area is not None else None
    return {**record, "left_behind": left is not None}


def _removed(area: Path) -> str | None:
    """Remove a copy and, once it is gone, the note that it was being made; otherwise the reason it stayed."""
    left = verify.remove(area)
    if left is None:
        quarantine.made(area)
    return left


def _record(check: Mapping[str, Any], files: Sequence[Mapping[str, str]], clock: Clock) -> dict[str, Any]:
    return {
        "status": REFUSED, "reason": None, "check": check["id"], "argv": list(check["argv"]), "cwd": check["cwd"],
        "files": [{"path": item["path"], "sha256": sha256_text(item["content"])} for item in files],
        "exit_code": None, "timed_out": False, "counts": None, "excerpt": "", "isolation": ISOLATION, "at": clock(),
        "duration_s": 0.0,
    }


def _run(
    area: Path, repo: Path, sha: str, check: Mapping[str, Any], files: Sequence[Mapping[str, str]], *, minutes: int,
    runner: proc.Runner, clock: Clock, timer: Callable[[], float],
) -> dict[str, Any]:
    record = _record(check, files, clock)
    begin = timer()
    try:
        copy = workspace.clean_checkout(repo, sha, area / "copy", keep_git=True, runner=runner)
        _forget_origin(copy)
        problem = _place_files(copy, files)
        if problem is None and not (copy / check["cwd"]).is_dir():
            problem = "the directory of the check does not exist inside the commit"
        if problem is not None:
            return {**record, "reason": problem}
        seconds = float(min(int(check.get("timeout", verify.DEFAULT_CHECK_TIMEOUT)), minutes * 60))
        try:
            done = runner(sandbox_argv(copy, check["cwd"], check["argv"]), cwd=str(area), env=dict(_START_ENV),
                          timeout=seconds)
        except ToolTimeout:
            return {**record, "status": RAN, "timed_out": True, "reason": f"stopped after {round(seconds)} s",
                    "duration_s": round(timer() - begin, 3)}
        except ToolMissing as error:
            return {**record, "reason": f"{UNPROVEN}: {redact(error.message)}"}
        output = "\n".join(ending(part, verify.OUTPUT_END) for part in (done.stdout, done.stderr) if part)
        if done.returncode != 0 and done.stderr.lstrip().startswith((f"{SANDBOX}: ", "prlimit: failed to execute")):
            # The sandbox itself could not start the program, for example one outside the system's directories.
            return {**record, "reason": "the check cannot run inside the isolated copy: "
                    + tail(redact(done.stderr), lines=1, limit=300)}
        return {**record, "status": RAN, "exit_code": done.returncode, "counts": verify.parse_counts(output),
                "excerpt": tail(redact(output), lines=40, limit=4000), "duration_s": round(timer() - begin, 3)}
    except GvidantoError as error:
        return {**record, "reason": redact(error.message)}


def _forget_origin(copy: Path) -> None:
    """Take out of the copy's Git directory where it was copied from, and by whom."""
    git = copy / ".git"
    config = git / "config"
    kept, inside = [], False
    for line in config.read_text(encoding="utf-8", errors="surrogateescape").splitlines(keepends=True):
        if line.lstrip().startswith("["):
            inside = line.lstrip()[1:].lower().startswith(("remote", "branch", "user", "url"))
        if not inside:
            kept.append(line)
    config.write_text("".join(kept), encoding="utf-8", errors="surrogateescape", newline="\n")
    workspace.remove_tree(git / "logs")
    for name in ("FETCH_HEAD", "objects/info/alternates"):
        (git / name).unlink(missing_ok=True)


def _place_files(copy: Path, files: Sequence[Mapping[str, str]]) -> str | None:
    """Write the new files of an experiment into the copy; the reason when one is not new there."""
    for item in files:
        current = copy
        parts = item["path"].split("/")
        for part in parts[:-1]:
            current = current / part
            if current.is_symlink() or os.path.lexists(current) and not current.is_dir():
                return f"{item['path']}: {part} is no directory of the commit"
        target = current / parts[-1]
        if os.path.lexists(target):
            return f"{item['path']} exists in the commit; an experiment adds files and changes none"
        current.mkdir(parents=True, exist_ok=True)
        with open(target, "x", encoding="utf-8", newline="\n") as handle:
            handle.write(item["content"])
    return None


__all__ = [
    "MAX_EXPERIMENTS", "MAX_FILES", "RAN", "REFUSED", "SANDBOX", "UNPROVEN", "isolation_problem", "offered", "run",
    "sandbox_argv", "validate",
]
