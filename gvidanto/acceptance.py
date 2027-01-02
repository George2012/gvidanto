"""The offline acceptance suite in one command (P4-AC7).

``gvidanto.py acceptance`` runs, each in its own child process:

- ``unit``: the unit and integration tests of the checkout;
- ``demo``: the offline demo, two phases from a request to their merges;
- ``handover``: the continuation of a run in another checkout with a new
  Manager session, from the service branch alone (P4-AC3);
- ``package``: two builds of the installable package, compared byte for
  byte, checked for what must stay out, unpacked into a path with spaces and
  non-ASCII letters and run from there.

The network is switched off for all of them: the children get
``GVIDANTO_OFFLINE=1`` (the module then refuses to start ``gh`` and any
program that would talk to a remote, and records the attempt), Git may use
local paths only (``GIT_ALLOW_PROTOCOL=file``), the GitHub CLI gets an empty
configuration, no token is passed, and every proxy variable points at a
closed local port. A recorded network attempt fails the run, whatever the
scenario itself reported. No key is needed, no real pull request is made and
nothing is paid for.

``--fast`` runs a short selection of the unit tests and skips the demo run
from the unpacked package; it exists for the tests of this module.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, TextIO

from gvidanto import config, package, paths, proc, workspace

#: The requirements of the specification each scenario covers, offline.
COVERS: Mapping[str, str] = {
    "unit": "R-ACC-1 to R-ACC-6 and R-ACC-8 as far as they run offline (the test names say which)",
    "demo": "R-ACC-2 (two phases, a finding fixed with a regression test in the same pull request, two merges)",
    "handover": "R-ACC-7 and R-ACC-4 (a new session in another checkout continues from the service branch; "
                "no duplicate pull request, merge or branch)",
    "package": "P4-AC6 and R-ENV-3 (reproducible package; runs from a path with spaces and non-ASCII letters)",
}

#: The unit tests of ``--fast``: quick ones, enough to show the guard and the reporting work.
FAST_TESTS = ("test_state.py", "test_guide.py", "test_definitions.py")

#: Variables that carry a credential for GitHub; a child never gets them.
TOKEN_VARIABLES = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
#: A port nothing listens on: a request through the proxy fails at once.
CLOSED_PROXY = "http://127.0.0.1:9"

#: The folder the package is unpacked into: a space and letters outside ASCII.
UNPACK_NAME = "plugin unpacked \u00e4\u00f6\u00fc \u0436"


@dataclass
class Outcome:
    """What one scenario did."""

    name: str
    ok: bool
    seconds: float
    detail: str
    covers: str = ""
    network: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "seconds": round(self.seconds, 1), "detail": self.detail,
                "covers": self.covers, "network_attempts": list(self.network)}


@dataclass
class Report:
    """The whole run."""

    fast: bool
    outcomes: list[Outcome] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.outcomes) and all(item.ok for item in self.outcomes)

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "fast": self.fast, "network": "off", "scenarios": [item.to_dict() for item in self.outcomes]}


def guarded_env(log: Path, gh_config: Path, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment of every child: no network, no token, the attempts recorded in ``log``.

    The settings of the owner are neither read nor written: the children get
    an empty private directory beside the one of the GitHub CLI.
    """
    env = dict(os.environ if base is None else base)
    for key in (*TOKEN_VARIABLES, "NO_PROXY", "no_proxy", "GIT_PROXY_COMMAND"):
        env.pop(key, None)
    env.update({key: CLOSED_PROXY for key in PROXY_VARIABLES})
    env.update(
        {
            proc.OFFLINE_VARIABLE: "1",
            proc.NETWORK_LOG_VARIABLE: str(log),
            "GIT_ALLOW_PROTOCOL": "file",
            "GH_CONFIG_DIR": str(gh_config),
            config.HOME_VARIABLE: str(gh_config.with_name(gh_config.name + "-settings")),
            "GH_PROMPT_DISABLED": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return env


def _launcher(root: Path) -> Path:
    return root / "scripts" / "gvidanto.py"


def _tail(text: str, lines: int = 12) -> str:
    kept = [line for line in text.strip().splitlines() if line.strip()]
    return "\n".join(kept[-lines:])


def _child(argv: Sequence[str], env: Mapping[str, str], cwd: Path, timeout: float) -> proc.Completed:
    # The children are this interpreter and the launcher: argument vectors, no shell.
    return proc.run(list(argv), cwd=str(cwd), env=dict(env), timeout=timeout)


def _unit(root: Path, env: Mapping[str, str], work: Path, fast: bool) -> tuple[bool, str]:
    tests = root / "tests"
    if not tests.is_dir():
        return False, "the tests are not part of this installation; run acceptance from a checkout"
    patterns = FAST_TESTS if fast else ("test*.py",)
    summaries = []
    ok = True
    for pattern in patterns:
        done = _child([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", pattern], env, root, 7200)
        last = [line for line in done.stderr.strip().splitlines() if line.startswith(("Ran ", "OK", "FAILED"))]
        summaries.append(f"{pattern}: " + " ".join(last[-2:]) if last else f"{pattern}: no summary")
        if done.returncode != 0:
            ok = False
            summaries.append(_tail(done.stderr))
    return ok, "\n".join(summaries)


def _json_command(root: Path, args: Sequence[str], env: Mapping[str, str], cwd: Path) -> tuple[int, Any, str]:
    done = _child([sys.executable, str(_launcher(root)), *args], env, cwd, 1800)
    try:
        data = json.loads(done.stdout)
    except json.JSONDecodeError:
        data = None
    return done.returncode, data, done.stderr


def _demo(root: Path, env: Mapping[str, str], work: Path, fast: bool) -> tuple[bool, str]:
    code, data, errors = _json_command(root, ["demo", "--json"], env, work)
    if not isinstance(data, dict):
        return False, f"exit code {code}, no JSON answer: {_tail(errors)}"
    merges = ", ".join(f"{item['phase']} {item['method']} {str(item['merge_sha'])[:12]} after-merge "
                       f"{item['after_merge']}" for item in data.get("merges", []))
    detail = f"exit code {code}; merges: {merges}"
    if data.get("problems"):
        detail += "; problems: " + "; ".join(data["problems"])
    return code == 0 and bool(data.get("ok")), detail


def _handover(root: Path, env: Mapping[str, str], work: Path, fast: bool) -> tuple[bool, str]:
    code, data, errors = _json_command(root, ["demo", "--handover", "--json"], env, work)
    if not isinstance(data, dict):
        return False, f"exit code {code}, no JSON answer: {_tail(errors)}"
    detail = f"exit code {code}; carried over: " + "; ".join(data.get("carried", []))
    if data.get("problems"):
        detail += "; problems: " + "; ".join(data["problems"])
    return code == 0 and bool(data.get("ok")), detail


def _package(root: Path, env: Mapping[str, str], work: Path, fast: bool) -> tuple[bool, str]:
    builds = []
    for name in ("first", "second"):
        code, data, errors = _json_command(root, ["package", "--out", str(work / name), "--json"], env, work)
        if code != 0 or not isinstance(data, dict):
            return False, f"build {name}: exit code {code}: {_tail(errors)}"
        builds.append(data)
    first, second = builds
    problems = []
    same = Path(first["path"]).read_bytes() == Path(second["path"]).read_bytes()
    if not same or first["sha256"] != second["sha256"]:
        problems.append("two builds differ")
    with zipfile.ZipFile(first["path"]) as archive:
        names = archive.namelist()
        bad = [name for name in names if not package.wanted(name.partition("/")[2])]
        if bad:
            problems.append("files that must stay out: " + ", ".join(bad[:5]))
        unpacked = work / UNPACK_NAME
        archive.extractall(unpacked)
    copy = unpacked / "gvidanto"
    helped = _child([sys.executable, str(_launcher(copy)), "--help"], env, work, 120)
    if helped.returncode != 0 or "Control module of the Gvidanto plugin" not in helped.stdout:
        problems.append(f"--help from the unpacked package failed: {_tail(helped.stderr)}")
    ran = "not run (fast)"
    if not fast:
        code, data, errors = _json_command(copy, ["demo", "--json"], env, work)
        ran = "OK" if code == 0 and isinstance(data, dict) and data.get("ok") else "FAILED"
        if ran != "OK":
            problems.append(f"the demo from the unpacked package failed: exit code {code}: {_tail(errors)}")
    detail = (f"sha256 {first['sha256']} twice, {len(names)} files, built from {first['source']}; "
              f"unpacked into a folder named {UNPACK_NAME!r}: --help OK, demo {ran}")
    if problems:
        detail += "; problems: " + "; ".join(problems)
    return not problems, detail


Scenario = Callable[[Path, Mapping[str, str], Path, bool], "tuple[bool, str]"]

SCENARIOS: dict[str, Scenario] = {"unit": _unit, "demo": _demo, "handover": _handover, "package": _package}


def run(
    *,
    fast: bool = False,
    only: Sequence[str] | None = None,
    out: TextIO | None = None,
    root: Path | None = None,
    scenarios: Mapping[str, Scenario] | None = None,
) -> Report:
    """Run the scenarios with the network switched off and report each of them."""
    table = dict(scenarios if scenarios is not None else SCENARIOS)
    names = list(only) if only else list(table)
    unknown = [name for name in names if name not in table]
    if unknown:
        raise ValueError(f"unknown scenario: {', '.join(unknown)}")
    stream = out if out is not None else sys.stdout
    plugin = root if root is not None else paths.plugin_root()
    report = Report(fast=fast)
    stream.write(f"Gvidanto acceptance ({'fast' if fast else 'full'}), network off, no key, no spending.\n")
    top = Path(tempfile.mkdtemp(prefix="gvidanto-acceptance-")).resolve()
    try:
        for name in names:
            work = top / name
            work.mkdir()
            log = top / f"{name}-network.log"
            gh_config = top / f"{name}-gh"
            gh_config.mkdir()
            env = guarded_env(log, gh_config)
            began = time.monotonic()
            try:
                ok, detail = table[name](plugin, env, work, fast)
            except Exception as exc:  # noqa: BLE001 - one broken scenario is a failure, not the end of the report
                ok, detail = False, f"{type(exc).__name__}: {exc}"
            attempts = log.read_text(encoding="utf-8").splitlines() if log.is_file() else []
            if attempts:
                ok = False
                detail += "; a network attempt was recorded"
            outcome = Outcome(name, ok, time.monotonic() - began, detail, COVERS.get(name, ""), attempts)
            report.outcomes.append(outcome)
            stream.write(f"\n[{'PASS' if ok else 'FAIL'}] {name} ({outcome.seconds:.0f} s) - covers "
                         f"{outcome.covers or 'no requirement named'}\n")
            for line in detail.splitlines():
                stream.write(f"    {line}\n")
            for line in attempts:
                stream.write(f"    network attempt: {line}\n")
    finally:
        workspace.remove_tree(top)
    passed = sum(1 for item in report.outcomes if item.ok)
    stream.write(f"\nResult: {'OK' if report.ok else 'FAILED'} ({passed} of {len(report.outcomes)} scenarios passed)\n")
    return report


__all__ = ["COVERS", "Report", "SCENARIOS", "guarded_env", "run"]
