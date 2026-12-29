"""Diagnostics that change nothing.

``doctor`` reports what the environment can do. It sends only ``GET``
requests, runs only read-only Git commands, never fetches, and writes no
file. A right that cannot be proven by reading is reported as unverified
instead of being assumed.

The private settings, the model policy of the next run and the means of
recovery after a usage limit are read the same way: no directory or file
is created, no model is asked, no hook is started, and nothing about
billing is read. What only a request or a real limit would show is
``NOT_RUN``.

Statuses:

``PASS``         verified by an actual read or program run
``FAIL``         verified negative; ``blocking`` says whether work can start
``NOT_RUN``      not exercised here (for example a write right)
``UNSUPPORTED``  the environment does not offer it

With ``fix`` (``doctor --fix``, typed by the owner) the repairs of
:mod:`gvidanto.repair` come first: only leftovers of interrupted commands,
moved aside and logged. The diagnostics after them still change nothing.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from gvidanto import __version__, config, experiments, models, paths, proc, repair, workspace
from gvidanto.errors import (
    Forbidden,
    GitError,
    GitHubError,
    GvidantoError,
    MalformedResponse,
    NotFound,
    ProjectError,
    RateLimited,
    ServerError,
    ToolMissing,
    ToolTimeout,
    TransportError,
    Unauthorized,
    UsageError,
)
from gvidanto.ghapi import (
    DEFAULT_HOST,
    PLAN_UNAVAILABLE,
    GhTransport,
    GitHubReader,
    RepoRef,
    is_ssh_remote,
    redact_url,
)
from gvidanto.gitio import Git, is_branch_name

PASS = "PASS"
FAIL = "FAIL"
NOT_RUN = "NOT_RUN"
UNSUPPORTED = "UNSUPPORTED"

STATUSES = (PASS, FAIL, NOT_RUN, UNSUPPORTED)

MIN_PYTHON = (3, 11)

#: The oldest Git the module's protections work with. The settings that switch the hooks folder
#: and the credential helper off travel in ``GIT_CONFIG_COUNT`` (Git 2.31), and the demo and the
#: checks are kept apart from the user's configuration with ``GIT_CONFIG_GLOBAL`` (Git 2.32).
#: An older Git ignores both without a word.
MIN_GIT = (2, 32)
_GIT_VERSION = re.compile(r"\bgit version (\d+)\.(\d+)")
INSTRUCTION_FILES = ("CLAUDE.md", "AGENTS.md")

#: The hooks the plugin ships and the command of the module each one must start.
HOOKS_FILE = Path("hooks") / "hooks.json"
HOOK_EVENTS = {"StopFailure": "hook stop-failure", "SessionStart": "hook session-start"}
HOOK_PROGRAM = "python3"
#: How the skills start the module, in this order; the hooks know the first only.
PYTHON_COMMANDS = (("python3",), ("python",), ("py", "-3"))
#: What is run to see that such a command starts a Python: isolated, so that no file of a project is loaded.
PYTHON_PROBE = "import sys; print('.'.join(str(part) for part in sys.version_info[:3]))"
PYTHON_TIMEOUT = 15.0
_PLAIN_VERSION = re.compile(r"\A(\d+)\.(\d+)\.(\d+)\Z")
MAX_HOOKS_BYTES = 64 * 1024
SCHEDULE_TEMPLATE = Path("templates") / "scheduled-task.md"
#: Said wherever a model is named: the module issues and records, it never selects or verifies.
MODEL_SENTENCE = (
    "Gvidanto cannot select or verify the model of a session: it tells the Manager which model to pass to a "
    "subagent and records what the Manager or a hook reports"
)


@dataclass
class Capability:
    """One line of the diagnostic report."""

    id: str
    area: str
    title: str
    status: str
    detail: str = ""
    blocking: bool = False
    unverified: bool = False
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Report:
    """Collected capabilities plus the limits to agree before the first phase."""

    environment: str
    generated_at: str
    project: dict[str, Any] | None = None
    capabilities: list[Capability] = field(default_factory=list)
    limits: list[dict[str, str]] = field(default_factory=list)
    #: What ``doctor --fix`` did before the checks; ``None`` when it was not asked for.
    repairs: list[repair.Repaired] | None = None

    def add(self, capability: Capability) -> Capability:
        if capability.status not in STATUSES:
            raise ValueError(f"unknown status {capability.status!r}")
        self.capabilities.append(capability)
        return capability

    def limit(self, limit_id: str, text: str) -> None:
        self.limits.append({"id": limit_id, "text": text})

    @property
    def blocking(self) -> list[str]:
        """Mandatory checks that failed, or that could not be carried out."""
        return [cap.id for cap in self.capabilities if cap.blocking and cap.status in (FAIL, NOT_RUN)]

    def summary(self) -> dict[str, int]:
        counts = {status: 0 for status in STATUSES}
        for cap in self.capabilities:
            counts[cap.status] += 1
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "gvidanto": __version__,
            "environment": self.environment,
            "generated_at": self.generated_at,
            "project": self.project,
            "capabilities": [cap.to_dict() for cap in self.capabilities],
            "limits": list(self.limits),
            "summary": self.summary(),
            "blocking": self.blocking,
            "mutations": sum(1 for item in self.repairs or [] if item.done),
            "repairs": [item.to_dict() for item in self.repairs] if self.repairs is not None else None,
        }


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _short(sha: str | None) -> str:
    return sha[:7] if sha else "unknown"


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


def _github_problem(exc: GitHubError) -> str:
    """Short, non-sensitive description of a GitHub failure."""
    if isinstance(exc, RateLimited):
        wait = f"; retry after {exc.retry_after} s" if exc.retry_after is not None else ""
        return f"rate limited{wait}"
    if isinstance(exc, Unauthorized):
        return "not authenticated (HTTP 401)"
    if isinstance(exc, Forbidden):
        if PLAN_UNAVAILABLE in " ".join(exc.message.lower().split()):
            # D-089: the merge gate reads this as no rule from that source for a private repository.
            # The visibility is not checked here, so the text does not claim that GitHub enforces none
            # (review round 1 of P5, note 7); the item stays unverified either way.
            return ("not offered for a private repository on its owner's plan (HTTP 403); "
                    "if this repository is private, GitHub enforces none there")
        return "access denied (HTTP 403)"
    if isinstance(exc, NotFound):
        return "not found, or hidden from this account (HTTP 404)"
    if isinstance(exc, TransportError):
        return exc.message
    status = f" (HTTP {exc.status})" if exc.status else ""
    return f"{exc.message}{status}"


def _no_answer(exc: GitHubError) -> bool:
    """Whether the request failed without GitHub answering the question.

    A rate limit, a server error or a broken connection verifies nothing,
    so the check counts as not run. "Not found" and "forbidden" are answers.
    """
    return isinstance(exc, (RateLimited, ServerError, TransportError, MalformedResponse))


def _no_install(env: Mapping[str, str]) -> dict[str, str]:
    """``env`` in which no launcher of Windows installs a Python because one is asked for."""
    kept = {key: value for key, value in env.items()
            if key.upper() not in ("PYLAUNCHER_ALLOW_INSTALL", "PYLAUNCHER_ALWAYS_INSTALL",
                                   "PYTHON_MANAGER_AUTOMATIC_INSTALL")}
    return {**kept, "PYTHON_MANAGER_AUTOMATIC_INSTALL": "false"}


class Doctor:
    """Builds a :class:`Report`. All collaborators can be replaced in tests."""

    def __init__(
        self,
        *,
        runner: proc.Runner = proc.run,
        env: Mapping[str, str] | None = None,
        plugin_root: Path | None = None,
        clock: Callable[[], str] = _utc_now,
        python_version: tuple[int, int, int] | None = None,
        which: Callable[[str], str | None] = proc.which,
    ) -> None:
        self._which = which
        self._runner = runner
        self._env = dict(env) if env is not None else dict(os.environ)
        self._plugin_root = plugin_root or paths.plugin_root()
        self._clock = clock
        self._python = python_version or (sys.version_info[0], sys.version_info[1], sys.version_info[2])
        self._child_env = proc.base_env()
        #: The version python3 answered with, or ``None``, and what happened.
        self._python3: tuple[str | None, str] = (None, "not started")

    # -- public ------------------------------------------------------------

    def run(
        self,
        project: str | None = None,
        *,
        target: str | None = None,
        offline: bool = False,
        allow_self: bool = False,
        host: str | None = None,
        fix: bool = False,
    ) -> Report:
        if project is not None and not str(project).strip():
            raise UsageError("--repo was given an empty value; pass the project directory")
        if target is not None and not is_branch_name(target):
            raise UsageError(f"--target is not a valid branch name: {target!r}")
        cloud = self._env.get("CLAUDE_CODE_REMOTE", "").strip().lower() == "true"
        report = Report(environment="cloud" if cloud else "local", generated_at=self._clock())
        self._check_environment(report, cloud)
        self._check_plugin(report)
        git_ok = not any(cap.id == "env.git" and cap.status == FAIL for cap in report.capabilities)
        gh_ok = not any(cap.id == "env.gh" and cap.status == FAIL for cap in report.capabilities)

        root: str | None = None
        repo: RepoRef | None = None
        if git_ok:
            root, repo = self._check_project(report, project, allow_self, host)
        else:
            self._skip(report, "project.repo", "project", "Git work tree", "Git is missing or too old")

        refused = any(cap.id == "project.identity" and cap.status == FAIL for cap in report.capabilities)
        if refused:
            for cap_id, area, title in (
                ("settings.home", "settings", "Private settings directory"),
                ("models.policy", "models", "Model policy of the next run"),
            ):
                self._skip(report, cap_id, area, title, "the target project was refused")
        else:
            self._check_leftovers(report, root, fix)
            self._check_settings(report, root or project or os.getcwd())
        self._check_model_access(report)
        self._check_recovery(report)
        self._check_experts(report)
        if refused:
            self._skip(report, "github.repo", "github", "Repository access", "the target project was refused")
        elif offline:
            self._skip(report, "github.offline", "github", "GitHub checks", "offline mode: no request was sent")
        elif repo is None:
            self._skip(report, "github.repo", "github", "Repository access", "no GitHub repository was determined")
        elif not gh_ok:
            self._skip(report, "github.repo", "github", "Repository access", "GitHub CLI is not available")
        else:
            self._check_github(report, repo, root, target, cloud)
        return report

    # -- helpers -----------------------------------------------------------

    def _skip(self, report: Report, cap_id: str, area: str, title: str, reason: str) -> None:
        report.add(Capability(cap_id, area, title, NOT_RUN, reason))

    def _tool_version(self, name: str, args: list[str]) -> str:
        done = self._runner([name, *args], env=self._child_env, timeout=20.0)
        if not done.ok:
            raise GitError(f"{name} {' '.join(args)} exited with {done.returncode}")
        return _first_line(done.stdout) or _first_line(done.stderr)

    # -- environment -------------------------------------------------------

    def _check_environment(self, report: Report, cloud: bool) -> None:
        kind = "cloud session (CLAUDE_CODE_REMOTE=true)" if cloud else "local session"
        report.add(Capability("env.kind", "environment", "Session kind", PASS, kind))

        version = ".".join(str(part) for part in self._python)
        if self._python[:2] >= MIN_PYTHON:
            report.add(Capability("env.python", "environment", "Python 3.11+", PASS, f"Python {version}"))
        else:
            report.add(
                Capability(
                    "env.python",
                    "environment",
                    "Python 3.11+",
                    FAIL,
                    f"Python {version} is too old; 3.11 or newer is required",
                    blocking=True,
                )
            )

        self._check_python_commands(report)

        for cap_id, title, name, args, blocking, hint in (
            ("env.git", "Git", "git", ["--version"], True, "install Git and put it on PATH"),
            ("env.gh", "GitHub CLI", "gh", ["--version"], True, "install the GitHub CLI (gh) and sign in"),
        ):
            try:
                found = self._tool_version(name, args)
            except (ToolMissing, ToolTimeout, GitError) as exc:
                report.add(
                    Capability(cap_id, "environment", title, FAIL, f"{exc.message}; {hint}", blocking=blocking)
                )
                continue
            number = _GIT_VERSION.search(found) if name == "git" else None
            if number is not None and (int(number[1]), int(number[2])) < MIN_GIT:
                wanted = ".".join(str(part) for part in MIN_GIT)
                report.add(
                    Capability(
                        cap_id, "environment", title, FAIL,
                        f"{found} is too old; Git {wanted} or newer is required: an older Git ignores the settings "
                        "with which Gvidanto switches hooks and credential helpers off",
                        blocking=blocking,
                    )
                )
            else:
                report.add(Capability(cap_id, "environment", title, PASS, found))

        try:
            detail = self._tool_version("claude", ["--version"])
            report.add(Capability("env.claude_cli", "environment", "Claude Code CLI", PASS, detail))
        except (ToolMissing, ToolTimeout, GitError):
            report.add(
                Capability(
                    "env.claude_cli",
                    "environment",
                    "Claude Code CLI",
                    NOT_RUN,
                    "the claude command is not on PATH here; `claude plugin validate` and "
                    "`--plugin-dir` checks need a local CLI",
                )
            )

        report.add(
            Capability(
                "env.subagents",
                "environment",
                "Subagents and per-role model settings",
                NOT_RUN,
                "the Python module cannot see session tools; the Manager session confirms that the "
                "agent tool works and reports whether per-role model and effort are honoured",
                unverified=True,
            )
        )
        report.add(
            Capability(
                "env.graphql",
                "environment",
                "GraphQL, `gh pr`, `gh issue`",
                UNSUPPORTED if cloud else NOT_RUN,
                "rejected by the cloud GitHub proxy; Gvidanto uses REST through `gh api` only"
                if cloud
                else "not used: Gvidanto uses REST through `gh api` only, so the same calls work in a cloud session",
            )
        )

    def _python_command(self, command: tuple[str, ...]) -> tuple[str | None, str]:
        """The version of the Python a command starts, or ``None``, and what happened.

        The command is really run: on Windows ``python3`` and ``python`` may
        be stand-ins that only name the Microsoft Store, and a found name
        proves nothing.
        """
        try:
            done = self._runner([*command, "-I", "-c", PYTHON_PROBE], env=_no_install(self._child_env),
                                timeout=PYTHON_TIMEOUT)
        except ToolMissing:
            return None, "not on PATH"
        except ToolTimeout:
            return None, f"did not answer within {PYTHON_TIMEOUT:.0f} s"
        except (GvidantoError, OSError) as exc:
            return None, f"could not be started ({type(exc).__name__})"
        text = done.stdout.strip()
        if done.ok and _PLAIN_VERSION.match(text):
            return text, f"Python {text}"
        if done.returncode in (9009, 49) or "Microsoft Store" in done.stdout + done.stderr:
            return None, "a stand-in that only names the Microsoft Store, not a Python"
        return None, f"starts no Python 3 (exit code {done.returncode})"

    def _check_python_commands(self, report: Report) -> None:
        """Whether the commands of the skills and hooks really start a Python that is new enough (F40)."""
        found = {}
        for command in PYTHON_COMMANDS:
            version, text = self._python_command(command)
            if version is not None and tuple(int(part) for part in version.split("."))[:2] < MIN_PYTHON:
                version, text = None, f"{text} is too old; 3.11 or newer is required"
            found[" ".join(command)] = (version, text)
        good = [name for name, (version, _) in found.items() if version is not None]
        self._python3 = found[HOOK_PROGRAM]
        detail = "; ".join(f"{name}: {text}" for name, (_, text) in found.items())
        if good:
            detail += f". The skills start the module with {good[0]}"
            if found[good[0]][0] is not None and good[0] != HOOK_PROGRAM:
                detail += f", after {HOOK_PROGRAM} failed"
        else:
            detail += ". No command of the skills starts a Python 3.11 or newer in this environment"
        report.add(Capability(
            "env.python_command", "environment", "The Python commands of the skills", PASS if good else FAIL, detail,
            blocking=not good, data={name: version for name, (version, _) in found.items()},
        ))

    # -- leftovers, installation, settings that conflict -----------------------------

    def _check_leftovers(self, report: Report, root: str | None, fix: bool) -> None:
        """What interrupted commands left, the installation and its line ends. Repairs only with ``fix``."""
        try:
            home: Path | None = config.home(self._env)
        except GvidantoError:
            home = None

        def scan() -> list[repair.Finding]:
            return repair.scan(Path(root) if root is not None else None, settings=home, runner=self._with_env)

        try:
            findings = scan()
            if fix:
                report.repairs = repair.apply(findings)
                findings = scan()
        except (GvidantoError, OSError) as exc:
            message = exc.message if isinstance(exc, GvidantoError) else type(exc).__name__
            for cap_id, title in (("state.locks", "Locks"), ("state.recovery", "Interrupted commands"),
                                  ("state.records", "Records of the runs")):
                self._skip(report, cap_id, "state", title, f"could not be read: {message}")
            return
        for cap_id, title, mine, nothing in (
            ("state.locks", "Locks", [item for item in findings if item.code == repair.LOCK],
             "no lock was left behind"),
            ("state.recovery", "Interrupted commands", [item for item in findings if item.code not in (repair.LOCK, *repair.RECORDS)],
             "nothing was left behind by an interrupted command"),
            ("state.records", "Records of the runs", [item for item in findings if item.code in repair.RECORDS],
             "the list of runs, the state and the journal agree"),
        ):
            if not mine and root is None and cap_id != "state.locks":
                self._skip(report, cap_id, "state", title, "no project was determined")
                continue
            if not mine:
                report.add(Capability(cap_id, "state", title, PASS, nothing))
                continue
            repairable = any(item.repair is not None for item in mine)
            report.add(Capability(
                cap_id, "state", title, FAIL,
                "; ".join(f"{item.where}: {item.detail} ({item.advice})" for item in mine)
                + ("" if not repairable else ". `doctor --fix` moves the old list aside and makes it again from the runs"
                   if cap_id == "state.records" else
                   ". `doctor --fix` repairs what is named here as interrupted or left over and logs it; a start or a "
                   "resume does the same where the process is proven to have ended"),
                data={"findings": [item.to_dict() for item in mine]},
            ))
        if root is not None:
            self._check_installation(report, root)

    def _check_installation(self, report: Report, root: str) -> None:
        """The version of the fallback copy in the project, and what Git does to line ends there."""
        from gvidanto import fallback, transaction

        record = None
        if (Path(root) / paths.FALLBACK_RECORD).is_file():
            try:
                record = fallback._read_record(Path(root))
            except GvidantoError as exc:
                report.add(Capability("plugin.fallback", "plugin", "Fallback installation in the project", FAIL,
                                      "; ".join([exc.message, *exc.problems])))
        if record is None:
            return
        version = str(record.get("version"))
        changed = [name for name in sorted(record["files"]) if not fallback._ours(Path(root), name, record)]
        missing = [name for name in sorted(record["files"]) if not (Path(root) / name).exists()]
        if changed or missing or record.get("complete") is not True:
            shown = ", ".join((changed + missing)[:5])
            status, detail = FAIL, (
                f"version {version}; {len(changed)} file(s) changed and {len(missing)} missing"
                + (f": {shown}" if shown else "; an earlier version of install-fallback was interrupted")
                + ". An upgrade or a removal refuses while a file is changed; install-fallback puts missing ones back")
        elif version != __version__:
            status, detail = PASS, (
                f"version {version}; this copy of the module is {__version__}. install-fallback, run from the newer "
                "one, brings it up to date")
        else:
            status, detail = PASS, f"version {version}, every file as it was installed"
        report.add(Capability("plugin.fallback", "plugin", "Fallback installation in the project", status, detail,
                              data={"version": version, "changed": changed, "missing": missing}))
        try:
            done = Git(root, runner=self._runner, env=self._child_env).read_raw(["config", "--get", "core.autocrlf"])
        except (GvidantoError, OSError):
            self._skip(report, "plugin.line_endings", "plugin", "Line ends of the fallback", "Git could not be asked")
            return
        setting = done.stdout.strip().lower() if done.ok else ""
        setting = setting if setting in ("true", "false", "input") else "not set"
        crlf = sum(
            1 for name in record["files"]
            if transaction.is_text(name) and (Path(root) / name).is_file()
            and b"\r\n" in (Path(root) / name).read_bytes()
        )
        report.add(Capability(
            "plugin.line_endings", "plugin", "Line ends of the fallback", PASS,
            f"core.autocrlf is {setting}; {crlf} installed text file(s) have CRLF. Line ends and a byte order mark in "
            "known text files are no change for install-fallback and uninstall-fallback; every other file is "
            "compared byte for byte", data={"autocrlf": setting, "crlf_files": crlf},
        ))

    # -- plugin ------------------------------------------------------------

    def _check_plugin(self, report: Report) -> None:
        root = self._plugin_root
        try:
            manifest = paths.read_manifest(root)
        except ProjectError as exc:
            report.add(Capability("plugin.manifest", "plugin", "Plugin manifest", FAIL, exc.message, blocking=True))
            return
        name = manifest.get("name")
        version = manifest.get("version", "unversioned")
        report.add(
            Capability(
                "plugin.manifest",
                "plugin",
                "Plugin manifest",
                PASS,
                f"{name} {version} at {root}",
                data={"name": name, "version": version, "root": str(root)},
            )
        )
        if version != __version__:
            report.add(
                Capability(
                    "plugin.version",
                    "plugin",
                    "Manifest and module versions agree",
                    FAIL,
                    f"manifest says {version}, module says {__version__}",
                )
            )
        skills = sorted(p.parent.name for p in root.glob("skills/*/SKILL.md"))
        agents = sorted(p.stem for p in root.glob("agents/*.md"))
        report.add(
            Capability(
                "plugin.components",
                "plugin",
                "Skills and agents in the package",
                PASS if skills else FAIL,
                f"skills: {', '.join(skills) or 'none'}; agents: {', '.join(agents) or 'none'}",
                data={"skills": skills, "agents": agents},
            )
        )
        if (root / "bin").is_dir():
            report.add(
                Capability(
                    "plugin.layout",
                    "plugin",
                    "Layout accepted by claude.ai",
                    FAIL,
                    "a top-level bin/ directory prevents installation through claude.ai, "
                    "which is the plugin route into cloud sessions",
                )
            )
        else:
            report.add(
                Capability(
                    "plugin.layout",
                    "plugin",
                    "Layout accepted by claude.ai",
                    PASS,
                    "no top-level bin/ directory; the module is started from scripts/",
                )
            )

    # -- settings and the model policy -----------------------------------------

    def _with_env(self, argv: Any, **options: Any) -> Any:
        """The runner for the settings module: its Git reads run like every other child of the diagnostics."""
        if options.get("env") is None:
            options["env"] = self._child_env
        return self._runner(argv, **options)

    def _check_settings(self, report: Report, project: str) -> None:
        """Where the private settings are, whether each layer can be used, and what the next run would get.

        Reads only: a missing directory or file is not created. A layer
        that cannot be read or is not valid fails, because ``start``
        refuses to go on with the defaults in its place.
        """
        try:
            home = config.home(self._env)
            resolved = config.resolve(Path(project), home=home, runner=self._with_env,
                                      plugin_root=self._plugin_root, tolerant=True)
        except (GvidantoError, OSError) as exc:
            message = exc.message if isinstance(exc, GvidantoError) else type(exc).__name__
            report.add(Capability(
                "settings.home", "settings", "Private settings directory", FAIL,
                f"{message}; a run is not started until this is corrected ({config.HOME_VARIABLE} must name an "
                "absolute directory outside the project and the plugin, or be unset)", blocking=True,
            ))
            self._skip(report, "models.policy", "models", "Model policy of the next run",
                       "the settings directory cannot be used")
            return
        exists = os.path.isdir(home)
        report.add(Capability(
            "settings.home", "settings", "Private settings directory", PASS,
            f"{home} ({'exists' if exists else 'not created yet: it is made only when a setting is saved'}); "
            "outside the project and the plugin, never committed",
            data={"path": str(home), "exists": exists},
        ))
        unreadable = []
        for name in config.LAYERS:
            layer = resolved.layers[name]
            title = "User settings" if name == "user" else "Project settings of this user"
            data = {"layer": layer.status, "path": str(layer.path) if layer.path is not None else None}
            if layer.status == "ok":
                status, detail = PASS, f"{len(layer.settings)} setting(s) saved, revision {layer.revision}"
            elif layer.status == "absent":
                status, detail = PASS, "no file: the built-in defaults apply"
            elif layer.status == "unavailable":
                status, detail = NOT_RUN, layer.note or "not available here"
            else:
                # Not readable, stored for another project, or left behind by a change of the project's
                # identity: ``start`` refuses each of them, so each fails here, with the step that works.
                unreadable.append(name)
                status = FAIL
                detail = (
                    "; ".join(layer.problems or [layer.note or f"the {name} layer cannot be used"])
                    + ". A run is not started with it: the defaults are never taken in its place. What to do: "
                    + (layer.remedy or f"remove the layer with `config reset --{name}`")
                    + " (`/gvidanto:config`)"
                )
            report.add(Capability(f"settings.{name}", "settings", title, status, detail,
                                  blocking=status == FAIL, data=data))
        if unreadable:
            self._skip(report, "models.policy", "models", "Model policy of the next run",
                       "not resolved: the saved settings cannot be used (" + ", ".join(unreadable) + " layer)")
            return
        values = resolved.values
        conflicts = config.without_effect(values, resolved.origins)
        notes = [item for item in config.coherence(values, resolved.origins) if item not in conflicts]
        report.add(Capability(
            "settings.conflicts", "settings", "Every setting has an effect", FAIL if conflicts else PASS,
            "; ".join(conflicts) + ". A run starts all the same: the combination is valid" if conflicts
            else "; ".join(["no setting you made is left without effect", *(f"note: {item}" for item in notes)]),
            data={"conflicts": conflicts, "notes": notes},
        ))
        policy = resolved.policy()
        strict = values["models.mode"] == "strict"
        listed = [role for role in models.ROLES if values[f"roles.{role}"] is not None]
        ignored = listed if strict else []
        unenforced = ["manager"] if "manager" in listed and not strict else []
        detail = "next run: " + config.policy_line(policy)
        if ignored:
            detail += "; the saved model lists of " + ", ".join(ignored) + " are ignored under the strict model"
        if unenforced:
            detail += ("; the model list of the manager cannot be enforced: the owner chooses the model of the "
                       "Manager's session, and a session on another model is told so once")
        detail += ". " + MODEL_SENTENCE + "."
        report.add(Capability(
            "models.policy", "models", "Model policy of the next run", PASS, detail,
            data={
                "mode": values["models.mode"],
                "priority": list(policy["models"]["priority"]),
                "return_preferred": bool(policy["models"]["return_preferred"]),
                "recovery": "auto" if policy["recovery"]["auto"] else "manual",
                "ignored_roles": ignored,
                "unenforced_roles": unenforced,
                "origins": {key: origin for key, origin in sorted(resolved.origins.items()) if origin != "default"},
            },
        ))

    def _check_model_access(self, report: Report) -> None:
        report.add(Capability(
            "models.access", "models", "Models this account can use", NOT_RUN,
            "not read: whether the account or its organisation offers each model, and how much of a usage limit "
            "is left, shows only when a request is sent, and diagnostics send none. A model the host refuses is "
            "passed over when the Manager reports it for the action that is out (`model-report`). " + MODEL_SENTENCE + ".",
            unverified=True,
        ))

    # -- recovery ----------------------------------------------------------------

    def _hooks(self) -> tuple[list[str], str | None]:
        """The hook events of the shipped file that start the module, and what is wrong with the file."""
        path = self._plugin_root / HOOKS_FILE
        try:
            with open(path, "rb") as handle:
                data = handle.read(MAX_HOOKS_BYTES + 1)
        except FileNotFoundError:
            return [], f"{HOOKS_FILE.as_posix()} is missing from this copy"
        except OSError as exc:
            return [], f"{HOOKS_FILE.as_posix()} cannot be read ({exc.strerror or type(exc).__name__})"
        if len(data) > MAX_HOOKS_BYTES:
            return [], f"{HOOKS_FILE.as_posix()} is larger than {MAX_HOOKS_BYTES} bytes"
        try:
            value = json.loads(data.decode("utf-8"))
        except (ValueError, RecursionError):
            return [], f"{HOOKS_FILE.as_posix()} is not JSON text"
        declared = value.get("hooks") if isinstance(value, dict) else None
        found = []
        for event, command in HOOK_EVENTS.items():
            groups = declared.get(event) if isinstance(declared, dict) else None
            commands = [
                hook.get("command")
                for group in (groups if isinstance(groups, list) else [])
                if isinstance(group, dict) and isinstance(group.get("hooks"), list)
                for hook in group["hooks"]
                if isinstance(hook, dict) and hook.get("type") == "command"
            ]
            if any(isinstance(text, str) and text.startswith(HOOK_PROGRAM + " ") and text.endswith(command)
                   for text in commands):
                found.append(event)
        missing = [event for event in HOOK_EVENTS if event not in found]
        return found, (f"{HOOKS_FILE.as_posix()} does not start the module for " + ", ".join(missing)) if missing else None

    def _check_experts(self, report: Report) -> None:
        """What an expert can count on here. Nothing is started: the isolation is proven only on use."""
        title = "Isolated copy for an expert's experiment"
        if experiments.offered():
            report.add(Capability(
                "experts.isolation", "experts", title, NOT_RUN,
                f"{experiments.SANDBOX} was found and not started; before every experiment a probe has to show that the "
                "copy is cut off, otherwise nothing runs", unverified=True,
            ))
        else:
            report.add(Capability(
                "experts.isolation", "experts", title, UNSUPPORTED,
                f"no {experiments.SANDBOX} on Linux here: an expert's experiment is refused, and experts decide from what "
                "they can read",
            ))
        report.add(Capability(
            "experts.effort", "experts", "The effort of an expert", NOT_RUN,
            "the module names the effort of the settings to the Manager and cannot see whether the host offers it for a "
            "subagent; without that choice an expert runs at the effort of the session", unverified=True,
        ))

    def _check_recovery(self, report: Report) -> None:
        """What recovery after a usage limit can rest on here. Nothing is started and nothing is asked."""
        manual = (
            "By hand: `/gvidanto:resume` continues at any time; `gvidanto limit [--until TIME] [--shared | --model "
            "ALIAS]` records a limit; "
        )
        fallback = paths.is_fallback_copy(self._plugin_root)
        manual += (
            "a wake-up continues nothing in a fallback installation: scheduled recovery needs the installed plugin"
            if fallback else
            "a scheduled task made from templates/scheduled-task.md wakes the run, and only the owner creates it"
        )
        title = "Recovery hooks in this copy"
        if fallback:
            report.add(Capability(
                "recovery.hooks", "recovery", title, UNSUPPORTED,
                "a fallback installation has no hooks: a usage limit is recorded by hand (`gvidanto limit`), and the "
                "model of the session is known only as the Manager reports it",
                data={"events": []},
            ))
        else:
            found, problem = self._hooks()
            if problem is None:
                report.add(Capability(
                    "recovery.hooks", "recovery", title, PASS,
                    f"{HOOKS_FILE.as_posix()} names " + " and ".join(found) + f"; each starts `{HOOK_PROGRAM} "
                    "scripts/gvidanto.py hook ...`, which acts only for the session that holds the run",
                    data={"events": found},
                ))
            else:
                report.add(Capability(
                    "recovery.hooks", "recovery", title, FAIL,
                    problem + ": a usage limit is then recorded by hand (`gvidanto limit`)", data={"events": found},
                ))
            report.add(Capability(
                "recovery.hooks_fired", "recovery", "The host runs the hooks", NOT_RUN,
                "never observed by the module: whether this host fires StopFailure and SessionStart for a plugin, "
                "and for which kinds of session, shows only in a live session. A limit can always be recorded by "
                "hand (`gvidanto limit`)",
                unverified=True,
            ))
            try:
                program = self._which(HOOK_PROGRAM)
            except OSError:
                program = None
            if program and self._python3[0] is not None:
                report.add(Capability(
                    "recovery.python3", "recovery", "python3 for the hook command", PASS,
                    f"{program} ({self._python3[1]}); the session of the host may see another PATH",
                    data={"path": program},
                ))
            elif program:
                report.add(Capability(
                    "recovery.python3", "recovery", "python3 for the hook command", FAIL,
                    f"{program} was started: {self._python3[1]}. The hook command fails and the host ignores it, so "
                    "nothing is recorded automatically. A usage limit is then recorded by hand (`gvidanto limit`)",
                    data={"path": program},
                ))
            else:
                report.add(Capability(
                    "recovery.python3", "recovery", "python3 for the hook command", FAIL,
                    f"no program named {HOOK_PROGRAM} on PATH: the hook command fails and the host ignores it, so "
                    "nothing is recorded automatically. A usage limit is then recorded by hand (`gvidanto limit`)",
                    data={"path": None},
                ))
        report.add(Capability(
            "recovery.usage_credits", "recovery", "Paid usage credits", NOT_RUN,
            "not readable by a plugin: whether extra usage is switched on is the owner's setting (Claude settings, "
            "Usage; `/usage-credits` in Claude Code). Warning: while it is on, the host itself may go on past a "
            "limit at a cost, and Gvidanto neither sees nor stops that; switch it off there before a run works "
            "unattended. Gvidanto never enables, requests or spends paid credits, and a "
            "model that would need them is passed over for the rest of the run when it is recorded (`limit --model "
            "ALIAS --reason paid`)",
            unverified=True,
        ))
        template = self._plugin_root / SCHEDULE_TEMPLATE
        if template.is_file():
            report.add(Capability("recovery.manual", "recovery", "Manual recovery steps", PASS,
                                  manual + " (the template is in this copy)", data={"template": True}))
        else:
            report.add(Capability(
                "recovery.manual", "recovery", "Manual recovery steps", FAIL,
                manual + f"; {SCHEDULE_TEMPLATE.as_posix()} is missing from this copy, the two commands work without it",
                data={"template": False},
            ))

    # -- project -----------------------------------------------------------

    def _check_project(
        self, report: Report, project: str | None, allow_self: bool, host: str | None
    ) -> tuple[str | None, RepoRef | None]:
        start = project or os.getcwd()
        if not os.path.isdir(start):
            report.add(
                Capability(
                    "project.repo", "project", "Git work tree", FAIL, f"not a directory: {start}", blocking=True
                )
            )
            return None, None
        git = Git(start, runner=self._runner, env=self._child_env)
        try:
            root = git.toplevel()
        except (ToolMissing, ToolTimeout) as exc:
            report.add(Capability("project.repo", "project", "Git work tree", FAIL, exc.message, blocking=True))
            return None, None
        if root is None:
            report.add(
                Capability(
                    "project.repo",
                    "project",
                    "Git work tree",
                    NOT_RUN,
                    f"{start} is not inside a Git work tree; pass --repo with the project path",
                )
            )
            return None, None
        report.project = {"root": root}
        report.add(Capability("project.repo", "project", "Git work tree", PASS, root))

        # The plugin directory itself, also as a copy without its own
        # repository that lies inside another one, is never a silent target.
        if paths.same_path(root, self._plugin_root) or paths.is_inside(start, self._plugin_root):
            if allow_self:
                report.add(
                    Capability(
                        "project.identity",
                        "project",
                        "Project is not the plugin itself",
                        PASS,
                        "the target is the plugin's own repository, confirmed with --allow-self",
                    )
                )
            else:
                report.add(
                    Capability(
                        "project.identity",
                        "project",
                        "Project is not the plugin itself",
                        FAIL,
                        "the target project is the plugin's own directory; this is right only when "
                        "developing Gvidanto itself (confirm with --allow-self). Nothing else was read "
                        "for this target.",
                        blocking=True,
                    )
                )
                return root, None
        else:
            report.add(
                Capability(
                    "project.identity",
                    "project",
                    "Project is not the plugin itself",
                    PASS,
                    f"project {root}; plugin {self._plugin_root}",
                )
            )

        fallback = Path(root) / paths.FALLBACK_MODULE_DIR
        enabled_too: list[str] = []
        if fallback.is_dir() and paths.is_inside(self._plugin_root, fallback):
            # Running from the fallback copy: the plugin must not be enabled for the project as well.
            from gvidanto import fallback as installation

            try:
                enabled_too = installation.enabled_plugin(Path(root), installation.config_dir())
            except GvidantoError as error:
                enabled_too = [error.message]
        if fallback.is_dir() and not paths.is_inside(self._plugin_root, fallback):
            report.add(
                Capability(
                    "plugin.copies",
                    "plugin",
                    "Only one copy of Gvidanto is active",
                    FAIL,
                    f"the project also contains a copy at {fallback}; enable only one of them",
                    blocking=True,
                )
            )
        elif enabled_too:
            report.add(
                Capability(
                    "plugin.copies",
                    "plugin",
                    "Only one copy of Gvidanto is active",
                    FAIL,
                    "running from the copy inside the project while the plugin is enabled as well: "
                    + "; ".join(enabled_too) + ". Disable the plugin for this project or remove the copy "
                    "(uninstall-fallback)",
                    blocking=True,
                )
            )
        else:
            report.add(
                Capability(
                    "plugin.copies",
                    "plugin",
                    "Only one copy of Gvidanto is active",
                    PASS,
                    "running from the copy inside the project" if fallback.is_dir() else "no second copy in the project",
                )
            )

        repo: RepoRef | None = None
        try:
            branch = git.current_branch()
            head = git.head_sha()
            dirty = git.dirty_paths()
            url = git.remote_url("origin")
        except (GvidantoError, OSError) as exc:
            message = exc.message if isinstance(exc, GvidantoError) else str(exc)
            report.add(Capability("project.state", "project", "Work tree state", FAIL, message))
            return root, None
        report.project.update({"branch": branch, "head": head, "dirty_paths": len(dirty)})
        state = f"branch {branch or '(detached)'} at {_short(head)}"
        state += f"; {len(dirty)} uncommitted path(s), left untouched" if dirty else "; clean"
        report.add(Capability("project.state", "project", "Work tree state", PASS, state))

        if not url:
            report.add(
                Capability(
                    "project.remote",
                    "project",
                    "GitHub remote",
                    FAIL,
                    "no remote named origin; a GitHub repository is needed for pull requests",
                    blocking=True,
                )
            )
            return root, None
        try:
            repo = RepoRef.from_remote(url, default_host=host or DEFAULT_HOST)
        except UsageError:
            report.add(
                Capability(
                    "project.remote",
                    "project",
                    "GitHub remote",
                    FAIL,
                    f"origin is not a GitHub-style repository URL: {redact_url(url)}",
                    blocking=True,
                )
            )
            return root, None
        note = ""
        if is_ssh_remote(url):
            # An SSH host can be an alias from the user's SSH configuration.
            # The API host cannot be derived from it, only stated.
            if host and repo.host != host:
                note = f" (SSH host {repo.host} of origin, API host given with --host)"
                repo = RepoRef(host=host, owner=repo.owner, name=repo.name)
            elif not host and "." not in repo.host:
                report.add(
                    Capability(
                        "project.remote",
                        "project",
                        "GitHub remote",
                        FAIL,
                        f"origin uses the SSH host alias {repo.host}; pass --host with the name of the "
                        "GitHub host so that the API can be reached",
                        blocking=True,
                    )
                )
                return root, None
        if host and repo.host != host:
            report.add(
                Capability(
                    "project.remote",
                    "project",
                    "GitHub remote",
                    FAIL,
                    f"origin points to {repo.host}, expected {host}",
                    blocking=True,
                )
            )
            return root, None
        report.project.update({"host": repo.host, "repository": repo.slug})
        report.add(
            Capability("project.remote", "project", "GitHub remote", PASS, f"{repo.slug} on {repo.host}{note}")
        )
        return root, repo

    # -- GitHub ------------------------------------------------------------

    def _check_github(
        self, report: Report, repo: RepoRef, root: str | None, target: str | None, cloud: bool
    ) -> None:
        reader = GitHubReader(repo, GhTransport(repo.host, runner=self._runner, env=self._child_env, timeout=30.0))

        try:
            user = reader.get_user()
            report.add(Capability("github.auth", "github", "Authenticated account", PASS, f"signed in as {user['login']}"))
        except Unauthorized as exc:
            report.add(
                Capability(
                    "github.auth",
                    "github",
                    "Authenticated account",
                    FAIL,
                    _github_problem(exc) + "; run `gh auth login --hostname " + repo.host + " --web`",
                    blocking=True,
                )
            )
            return
        except GitHubError as exc:
            report.add(
                Capability(
                    "github.auth",
                    "github",
                    "Authenticated account",
                    NOT_RUN,
                    "the profile request is unavailable (" + _github_problem(exc) + "); "
                    "this is expected behind the cloud GitHub proxy" + ("" if cloud else " but not locally"),
                    unverified=True,
                )
            )

        try:
            info = reader.get_repo()
        except GitHubError as exc:
            report.add(
                Capability(
                    "github.repo",
                    "github",
                    "Repository access",
                    NOT_RUN if _no_answer(exc) else FAIL,
                    _github_problem(exc),
                    blocking=True,
                    unverified=_no_answer(exc),
                )
            )
            return
        default_branch = str(info.get("default_branch"))
        branch = target or default_branch
        visibility = info.get("visibility") or ("private" if info.get("private") else "public")
        facts = f"{info.get('full_name')}: {visibility}, default branch {default_branch}"
        if info.get("fork"):
            facts += ", fork"
        if report.project is not None:
            report.project.update({"visibility": visibility, "default_branch": default_branch, "target_branch": branch})
        if info.get("archived"):
            report.add(
                Capability(
                    "github.repo",
                    "github",
                    "Repository access",
                    FAIL,
                    facts + "; the repository is archived and read-only",
                    blocking=True,
                )
            )
            return
        report.add(Capability("github.repo", "github", "Repository access", PASS, facts))
        if visibility == "public":
            report.limit(
                "visibility.public",
                "The repository is public: the branches and pull requests Gvidanto writes are visible to "
                "everyone, and so is a run kept on a service branch, which is refused here unless the start "
                "names --store-public. Keep confidential material out of a task for this repository.",
            )

        self._check_target(report, reader, branch)
        self._check_git_transport(report, root, branch)
        self._check_pulls(report, reader, branch)
        self._check_protection(report, reader, branch)
        self._check_rules(report, reader, branch)
        self._check_merge_methods(report, info)
        self._check_workflows(report, reader)
        self._check_deployment(report, reader, info)
        self._check_write_rights(report, info)
        self._check_state_branch(report, reader, branch)

    def _check_target(self, report: Report, reader: GitHubReader, branch: str) -> None:
        try:
            data = reader.get_branch(branch)
        except GitHubError as exc:
            report.add(
                Capability(
                    "github.target",
                    "github",
                    "Target branch",
                    NOT_RUN if _no_answer(exc) else FAIL,
                    f"{branch}: {_github_problem(exc)}",
                    blocking=True,
                    unverified=_no_answer(exc),
                )
            )
            return
        sha = data["commit"]["sha"]
        if report.project is not None:
            report.project["target_sha"] = sha
        protected = "protected" if data.get("protected") else "not protected"
        report.add(
            Capability(
                "github.target",
                "github",
                "Target branch",
                PASS,
                f"{branch} at {_short(sha)}, {protected}",
                data={"branch": branch, "sha": sha, "protected": bool(data.get("protected"))},
            )
        )
        try:
            runs = reader.list_check_runs(sha)
            status = reader.get_combined_status(sha)
            statuses = status.get("statuses")
            count = len(statuses) if isinstance(statuses, list) else 0
            detail = f"{len(runs.items)} check run(s) and {count} commit status(es) visible on {_short(sha)}"
            if not runs.complete:
                detail += "; the list is incomplete"
            report.add(Capability("github.checks", "github", "Check results can be read", PASS, detail))
        except GitHubError as exc:
            report.add(
                Capability(
                    "github.checks",
                    "github",
                    "Check results can be read",
                    NOT_RUN,
                    "check results could not be read: " + _github_problem(exc),
                    unverified=True,
                )
            )

    def _check_git_transport(self, report: Report, root: str | None, branch: str) -> None:
        if root is None:
            return
        git = Git(root, runner=self._runner, env=self._child_env, timeout=30.0)
        try:
            sha = git.remote_branch_sha(branch)
        except (GvidantoError, OSError) as exc:
            message = exc.message if isinstance(exc, GvidantoError) else str(exc)
            report.add(
                Capability(
                    "github.git_read",
                    "github",
                    "Git transport can read the remote",
                    FAIL,
                    message,
                    blocking=True,
                )
            )
            return
        detail = f"{branch} at {_short(sha)} through `git ls-remote`" if sha else f"{branch} was not found on origin"
        report.add(
            Capability(
                "github.git_read", "github", "Git transport can read the remote", PASS if sha else FAIL, detail
            )
        )

    def _check_pulls(self, report: Report, reader: GitHubReader, branch: str) -> None:
        try:
            pulls = reader.list_pulls(state="open", base=branch)
        except GitHubError as exc:
            report.add(
                Capability(
                    "github.pulls",
                    "github",
                    "Open pull requests can be read",
                    NOT_RUN if _no_answer(exc) else FAIL,
                    _github_problem(exc),
                    unverified=_no_answer(exc),
                )
            )
            return
        numbers = [item.get("number") for item in pulls.items if isinstance(item, dict)]
        automerge = [
            item.get("number") for item in pulls.items if isinstance(item, dict) and item.get("auto_merge")
        ]
        detail = f"{len(numbers)} open against {branch}"
        if not pulls.complete:
            detail += " (list incomplete)"
        report.add(
            Capability(
                "github.pulls",
                "github",
                "Open pull requests can be read",
                PASS,
                detail,
                data={"open": numbers, "auto_merge": automerge},
            )
        )
        if automerge:
            report.limit(
                "automation.auto_merge",
                "Auto-merge is enabled on pull request(s) "
                + ", ".join(f"#{n}" for n in automerge)
                + ": another mechanism may merge them. One pull request must have one performer.",
            )

    def _check_protection(self, report: Report, reader: GitHubReader, branch: str) -> None:
        try:
            data = reader.get_branch_protection(branch)
        except NotFound as exc:
            if "not protected" in exc.message.lower():
                report.add(
                    Capability(
                        "github.protection",
                        "github",
                        "Classic branch protection",
                        PASS,
                        f"{branch} has no classic protection rule",
                        data={"present": False},
                    )
                )
            else:
                report.add(
                    Capability(
                        "github.protection",
                        "github",
                        "Classic branch protection",
                        NOT_RUN,
                        "protection settings are not visible to this account",
                        unverified=True,
                    )
                )
            return
        except GitHubError as exc:
            report.add(
                Capability(
                    "github.protection",
                    "github",
                    "Classic branch protection",
                    NOT_RUN,
                    "protection settings could not be read: " + _github_problem(exc),
                    unverified=True,
                )
            )
            return
        reviews = data.get("required_pull_request_reviews")
        approvals = 0
        if isinstance(reviews, dict):
            count = reviews.get("required_approving_review_count")
            approvals = count if isinstance(count, int) and not isinstance(count, bool) else 0
        checks = data.get("required_status_checks")
        contexts: list[str] = []
        strict = False
        if isinstance(checks, dict):
            raw = checks.get("contexts")
            contexts = [str(item) for item in raw] if isinstance(raw, list) else []
            strict = bool(checks.get("strict"))

        def enabled(key: str) -> bool:
            value = data.get(key)
            return bool(isinstance(value, dict) and value.get("enabled"))

        summary = {
            "present": True,
            "required_approvals": approvals,
            "required_checks": contexts,
            "up_to_date_required": strict,
            "enforce_admins": enabled("enforce_admins"),
            "conversation_resolution": enabled("required_conversation_resolution"),
            "linear_history": enabled("required_linear_history"),
        }
        parts = [f"{approvals} required approval(s)", f"{len(contexts)} required check(s)"]
        if strict:
            parts.append("branch must be up to date")
        if summary["conversation_resolution"]:
            parts.append("conversations must be resolved")
        report.add(
            Capability(
                "github.protection",
                "github",
                "Classic branch protection",
                PASS,
                f"{branch}: " + ", ".join(parts),
                data=summary,
            )
        )
        if approvals:
            report.limit(
                "approval.required",
                f"{branch} requires {approvals} approving review(s) from another account. Gvidanto never "
                "approves its own pull request; a merge waits for that approval.",
            )
        if contexts:
            report.limit(
                "checks.required",
                f"{branch} requires these checks before a merge: " + ", ".join(contexts) + ".",
            )

    def _check_rules(self, report: Report, reader: GitHubReader, branch: str) -> None:
        try:
            rules = reader.list_branch_rules(branch)
        except GitHubError as exc:
            report.add(
                Capability(
                    "github.rules",
                    "github",
                    "Repository rulesets",
                    NOT_RUN,
                    "rules could not be read: " + _github_problem(exc),
                    unverified=True,
                )
            )
            return
        types = sorted({str(item.get("type")) for item in rules.items if isinstance(item, dict)})
        report.add(
            Capability(
                "github.rules",
                "github",
                "Repository rulesets",
                PASS,
                f"{branch}: " + (", ".join(types) if types else "no active rule"),
                data={"types": types},
            )
        )
        for item in rules.items:
            if not isinstance(item, dict):
                continue
            params = item.get("parameters") if isinstance(item.get("parameters"), dict) else {}
            if item.get("type") == "pull_request":
                count = params.get("required_approving_review_count")
                if isinstance(count, int) and not isinstance(count, bool) and count > 0:
                    report.limit(
                        "approval.required.ruleset",
                        f"A ruleset on {branch} requires {count} approving review(s) from another account.",
                    )
            if item.get("type") == "merge_queue":
                report.limit(
                    "merge_queue",
                    f"A merge queue is active on {branch}. Entering the queue is not a completed merge.",
                )

    def _check_merge_methods(self, report: Report, info: Mapping[str, Any]) -> None:
        methods = [
            name
            for name, key in (
                ("merge", "allow_merge_commit"),
                ("squash", "allow_squash_merge"),
                ("rebase", "allow_rebase_merge"),
            )
            if info.get(key) is True
        ]
        known = any(key in info for key in ("allow_merge_commit", "allow_squash_merge", "allow_rebase_merge"))
        if not known:
            report.add(
                Capability(
                    "github.merge_methods",
                    "github",
                    "Merge methods",
                    NOT_RUN,
                    "the repository settings do not expose merge methods to this account",
                    unverified=True,
                )
            )
        elif methods:
            report.add(
                Capability(
                    "github.merge_methods",
                    "github",
                    "Merge methods",
                    PASS,
                    "allowed: " + ", ".join(methods),
                    data={"methods": methods},
                )
            )
        else:
            report.add(
                Capability("github.merge_methods", "github", "Merge methods", FAIL, "no merge method is allowed")
            )

    def _check_workflows(self, report: Report, reader: GitHubReader) -> None:
        try:
            workflows = reader.list_workflows()
        except GitHubError as exc:
            report.add(
                Capability(
                    "github.workflows",
                    "github",
                    "Hosted CI workflows",
                    NOT_RUN,
                    "workflows could not be read: " + _github_problem(exc),
                    unverified=True,
                )
            )
            return
        active = [
            str(item.get("path") or item.get("name"))
            for item in workflows.items
            if isinstance(item, dict) and item.get("state", "active") == "active"
        ]
        if active:
            report.add(
                Capability(
                    "github.workflows",
                    "github",
                    "Hosted CI workflows",
                    PASS,
                    f"{len(active)} active workflow(s)",
                    unverified=True,
                    data={"workflows": active},
                )
            )
            report.limit(
                "ci.workflows",
                f"{len(active)} workflow(s) exist. Pushing branches and opening pull requests may start "
                "runs. Whether they consume paid minutes cannot be determined by reading; agree on this "
                "before the first phase.",
            )
        else:
            report.add(
                Capability(
                    "github.workflows",
                    "github",
                    "Hosted CI workflows",
                    PASS,
                    "no active GitHub Actions workflow is listed; builds started by external "
                    "applications or webhooks are not visible by reading",
                    unverified=True,
                    data={"workflows": []},
                )
            )

    def _check_deployment(self, report: Report, reader: GitHubReader, info: Mapping[str, Any]) -> None:
        signals: list[str] = []
        unknown: list[str] = []
        refused = False
        if info.get("has_pages"):
            signals.append("GitHub Pages is enabled")
        try:
            if reader.list_deployments(limit=1).items:
                signals.append("deployment records exist")
        except GitHubError as exc:
            unknown.append("deployments: " + _github_problem(exc))
            refused = refused or isinstance(exc, Forbidden)
        try:
            environments = reader.list_environments()
            names = [str(item.get("name")) for item in environments.items if isinstance(item, dict)]
            if names:
                signals.append("environments: " + ", ".join(names))
        except GitHubError as exc:
            unknown.append("environments: " + _github_problem(exc))
            refused = refused or isinstance(exc, Forbidden)
        note = "webhooks and external apps are not visible by reading"
        if refused and not signals:
            # A refused read (HTTP 403) is what a run treats as "may exist" (D-092): the owner is told
            # before the first phase. Any other failure stays a failure for a run and is not advised on.
            report.limit(
                "deploy.unknown",
                "Environments or deployments could not be read here, so a push or a merge may publish something "
                "this session cannot see. The right to deploy is asked with the other rights before the first "
                "phase, and a run kept on a service branch has to be started with --store-deploy-unknown.",
            )
        if signals:
            report.add(
                Capability(
                    "github.deploy",
                    "github",
                    "Automatic deployment signals",
                    PASS,
                    "; ".join(signals) + "; " + note,
                    unverified=True,
                    data={"signals": signals, "unknown": unknown},
                )
            )
            report.limit(
                "deploy.possible",
                "A merge may publish something (" + "; ".join(signals) + "). The exact repository, branch, "
                "environment, kind of publication and phase coverage must be agreed once before the first phase.",
            )
        elif len(unknown) == 2:
            report.add(
                Capability(
                    "github.deploy",
                    "github",
                    "Automatic deployment signals",
                    NOT_RUN,
                    "deployments and environments could not be read (" + "; ".join(unknown) + "); " + note,
                    unverified=True,
                    data={"signals": [], "unknown": unknown},
                )
            )
        else:
            detail = "no deployment signal found; " + note
            if unknown:
                detail += " (" + "; ".join(unknown) + ")"
            report.add(
                Capability(
                    "github.deploy",
                    "github",
                    "Automatic deployment signals",
                    PASS,
                    detail,
                    unverified=True,
                    data={"signals": [], "unknown": unknown},
                )
            )

    def _check_write_rights(self, report: Report, info: Mapping[str, Any]) -> None:
        permissions = info.get("permissions")
        if not isinstance(permissions, dict):
            report.add(
                Capability(
                    "github.write",
                    "github",
                    "Rights to push, open and merge pull requests",
                    NOT_RUN,
                    "the API does not report permissions for this account; nothing was written to find out",
                    unverified=True,
                )
            )
            return
        push = bool(permissions.get("push"))
        reported = ", ".join(f"{key}={str(bool(permissions.get(key))).lower()}" for key in ("pull", "push", "admin"))
        if push:
            report.add(
                Capability(
                    "github.write",
                    "github",
                    "Rights to push, open and merge pull requests",
                    NOT_RUN,
                    f"reported by the API ({reported}); not exercised, because diagnostics never write",
                    unverified=True,
                    data={"permissions": {key: bool(value) for key, value in permissions.items()}},
                )
            )
        else:
            report.add(
                Capability(
                    "github.write",
                    "github",
                    "Rights to push, open and merge pull requests",
                    FAIL,
                    f"the API reports no push right ({reported}); only planning is possible",
                    data={"permissions": {key: bool(value) for key, value in permissions.items()}},
                )
            )
            report.limit("rights.push", "This account cannot push to the repository: only planning is possible.")

    def _check_state_branch(self, report: Report, reader: GitHubReader, branch: str) -> None:
        try:
            name = workspace.store_branch(branch)
        except (ProjectError, UsageError) as exc:
            report.add(
                Capability(
                    "github.state_branch", "github", "Service branch for project memory", FAIL, exc.message
                )
            )
            return
        try:
            refs = reader.list_matching_refs("heads/" + workspace.STORE_BRANCH_PREFIX)
        except GitHubError as exc:
            report.add(
                Capability(
                    "github.state_branch",
                    "github",
                    "Service branch for project memory",
                    NOT_RUN,
                    "refs could not be listed: " + _github_problem(exc),
                    unverified=True,
                )
            )
            return
        existing = sorted(
            str(item.get("ref", ""))[len("refs/heads/") :] for item in refs.items if isinstance(item, dict)
        )
        if name in existing:
            detail = f"{name} exists: an earlier run can be resumed"
        else:
            detail = f"{name} does not exist yet; it is created only by a run started with --store branch (typed as /gvidanto:start --store-branch)"
        report.add(
            Capability(
                "github.state_branch",
                "github",
                "Service branch for project memory",
                PASS,
                detail,
                data={"expected": name, "existing": existing},
            )
        )


def render_text(report: Report) -> str:
    """Human-readable report. The wording is English; the Manager translates."""
    data = report.to_dict()
    lines = [f"Gvidanto doctor {__version__} · {report.environment} session · {report.generated_at}"]
    project = report.project or {}
    if project.get("root"):
        where = project.get("repository")
        suffix = f" ({where} → {project.get('target_branch')})" if where and project.get("target_branch") else ""
        lines.append(f"Project: {project['root']}{suffix}")
    lines.append("")
    width = max((len(cap.id) for cap in report.capabilities), default=10)
    for cap in report.capabilities:
        marks = []
        if cap.status == FAIL and cap.blocking:
            marks.append("blocking")
        if cap.unverified:
            marks.append("unverified")
        mark = f" [{', '.join(marks)}]" if marks else ""
        lines.append(f"  {cap.status:<11} {cap.id:<{width}}  {cap.title}{mark}")
        if cap.detail:
            lines.append(f"  {'':<11} {'':<{width}}  {cap.detail}")
    if report.limits:
        lines.append("")
        lines.append("Limits to agree on before the first phase:")
        for limit in report.limits:
            lines.append(f"  - {limit['text']}")
    counts = data["summary"]
    lines.append("")
    lines.append(
        "Summary: "
        + ", ".join(f"{counts[status]} {status}" for status in STATUSES)
        + ("." if report.repairs else ". Nothing was changed.")
    )
    for item in report.repairs or []:
        lines.append(f"{'Repaired' if item.done else 'Not repaired'}: {item.where}: {item.text}")
    if report.repairs:
        lines.append("Each repair is logged in repairs.jsonl beside what was repaired (.gvidanto/ or the settings "
                     "directory), with the way back.")
    elif report.repairs is not None:
        lines.append("There was nothing to repair.")
    if data["blocking"]:
        lines.append("Blocking: " + ", ".join(data["blocking"]))
    return "\n".join(lines) + "\n"
