"""The owner's settings: built-in defaults, user preferences and project overrides.

A setting is one key of a closed list with a value of a closed vocabulary:
model aliases, ``on``/``off``, a word of a short list, or a whole number
inside fixed bounds. No setting holds a command, a path, an address, a
credential or free text, so nothing stored here can be executed or followed.

The settings live in a private directory outside the project and outside the
plugin (:func:`home`): ``config.json`` is the user layer and
``projects/<digest>.json`` the layer of one project, bound to the identity of
that project. Reading never creates a file or a directory. A write takes an
exclusive lock, validates everything first and replaces the file in one step.

A setting is a preference for the *next* run: a run keeps the snapshot taken
at its start. A preference never grants a right and never weakens a rule of
the repository or of the host.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping

from gvidanto import locks, models, paths, proc, zones
from gvidanto.clock import Clock, is_time, parse_time, utc_now
from gvidanto.risk import RISKS
from gvidanto.errors import GvidantoError, ToolMissing, ToolTimeout, UsageError, ValidationError
from gvidanto.state import (
    HISTORY_DEFAULTS,
    HISTORY_DETAILS,
    LOOP_BOUNDS,
    LOOP_DEFAULTS,
    MERGE_METHODS,
    PLAN_MODES,
    RETENTION_BOUNDS,
    TARGET_CHECKS,
    UPDATE_METHODS,
    WORKFLOW_BOUNDS,
    WORKFLOW_DEFAULTS,
    workflow_problems,
)
from gvidanto.textutil import dump_json, replace_file, sha256_bytes, sha256_text

#: The newest schema of a layer file this version reads. A file is written in the oldest schema that has all its
#: keys, so settings an earlier version knows stay readable for it.
SCHEMA = 3
USER_FILE = "config.json"
PROJECTS_DIR = "projects"
LOCK_NAME = "config.lock"
LOCK_GUARD_NAME = "config.lock.break"
HOME_VARIABLE = "GVIDANTO_CONFIG_HOME"

#: The largest layer file that is read. A real one is a few hundred bytes.
MAX_FILE_BYTES = 64 * 1024
#: A lock whose writer cannot be asked (``gvidanto.locks``) and that is older than this was left behind.
LOCK_STALE_SECONDS = 60.0
#: How long a writer waits for another one before it gives up with ``CONFIG_CONFLICT``.
LOCK_WAIT_SECONDS = 15.0

LAYERS = ("user", "project")
#: ``derived``: the value follows from other settings, because nobody set it.
ORIGINS = ("default", "user", "project", "run", "derived")
AUTO = "auto"

UNREADABLE = "CONFIG_UNREADABLE"
INVALID = "CONFIG_INVALID"
CONFLICT = "CONFIG_CONFLICT"
REFUSED = "CONFIG_REFUSED"

_BINARY = getattr(os, "O_BINARY", 0)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_TOKEN = re.compile(r"\A[0-9a-f]{16}\Z")
_PLAIN_KEY = re.compile(r"\A[a-z][a-z_.]{0,39}\Z")
#: What a typed value may look like at all: one short word of letters, digits, commas and underscores.
_VALUE = re.compile(r"\A[A-Za-z0-9_,]{1,64}\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class ConfigError(GvidantoError):
    """The settings cannot be read, are not valid, changed underneath a writer, or a change was refused."""

    code = INVALID

    def __init__(self, code: str, message: str, *, problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.problems = list(problems) if problems else []

    def to_dict(self) -> dict[str, object]:
        data = super().to_dict()
        if self.problems:
            data["problems"] = list(self.problems)
        return data


# -- the closed list of settings ---------------------------------------------------------

#: The three keys that together say which models a run uses. A layer sets them as one choice.
MODEL_CHOICE = ("models.mode", "models.priority", "models.strict")
ROLE_KEYS = tuple(f"roles.{role}" for role in models.ROLES)
#: The order of the Reviewer's models for each risk of a change.
TIER_KEYS = {name: f"review.{name}" for name in RISKS}
MAX_ROUNDS = "review.max_rounds"

_SWITCH = ("on", "off")
_MERGE = (AUTO, *MERGE_METHODS)

#: key -> (kind, detail). Kinds: choice (detail: the words), models (a list of aliases),
#: model (one alias), switch (on/off), number (detail: the bounds).
SPEC: dict[str, tuple[str, Any]] = {
    "models.mode": ("choice", models.MODES),
    "models.priority": ("models", None),
    "models.strict": ("model", None),
    "models.return_preferred": ("switch", None),
    **{key: ("models", None) for key in ROLE_KEYS},
    "recovery.auto": ("switch", None),
    "recovery.max_attempts": ("number", models.RECOVERY_BOUNDS["max_attempts"]),
    "recovery.cooldown_minutes": ("number", models.RECOVERY_BOUNDS["cooldown_minutes"]),
    "recovery.intervals": ("minutes", (models.INTERVAL_BOUNDS, models.INTERVALS_MOST)),
    "recovery.long_interval_minutes": ("number", models.RECOVERY_BOUNDS["long_interval_minutes"]),
    "recovery.max_wait_days": ("number", models.RECOVERY_BOUNDS["max_wait_days"]),
    "recovery.reset_margin_minutes": ("number", models.RECOVERY_BOUNDS["reset_margin_minutes"]),
    "plan.mode": ("choice", PLAN_MODES),
    "plan.review": ("switch", None),
    "workflow.merge_method": ("choice", _MERGE),
    "workflow.target_checks": ("choice", TARGET_CHECKS),
    "workflow.auto_update": ("switch", None),
    "workflow.update_method": ("choice", UPDATE_METHODS),
    "workflow.max_updates": ("number", WORKFLOW_BOUNDS["max_updates"]),
    "workflow.auto_recover": ("switch", None),
    "workflow.max_recoveries": ("number", WORKFLOW_BOUNDS["max_recoveries"]),
    **{f"limits.{name}": ("number", bounds) for name, bounds in LOOP_BOUNDS.items()},
    "review.routing": ("choice", models.ROUTINGS),
    "review.prefer_different": ("switch", None),
    "review.second_pass": ("switch", None),
    **{key: ("models", None) for key in TIER_KEYS.values()},
    MAX_ROUNDS: ("number", models.REVIEW_BOUNDS["max_rounds"]),
    "review.minor_rounds": ("number", models.REVIEW_BOUNDS["minor_rounds"]),
    "review.suggestions": ("choice", models.SUGGESTION_WORDS),
    "review.style": ("choice", models.STYLE_WORDS),
    "expert.effort": ("choice", models.EFFORTS),
    "expert.specialization": ("choice", models.SPECIALIZATIONS),
    "expert.prefer_different": ("switch", None),
    "expert.max_per_dispute": ("number", models.EXPERT_BOUNDS["max_per_dispute"]),
    "expert.experiments": ("switch", None),
    "expert.experiment_minutes": ("number", models.EXPERT_BOUNDS["experiment_minutes"]),
    "reports.detail": ("choice", models.REPORT_DETAILS),
    "reports.model_switches": ("switch", None),
    "reports.recovery_time": ("switch", None),
    "reports.timezone": ("choice", zones.CHOICES),
    "history.retention_days": ("number", RETENTION_BOUNDS),
    "history.detail": ("choice", HISTORY_DETAILS),
}
KEYS = tuple(SPEC)
REVIEW_KEYS = tuple(key for key in KEYS if key.startswith("review."))
EXPERT_KEYS = tuple(key for key in KEYS if key.startswith("expert."))
#: The keys version 0.5.0 added: a layer that sets one of them is written in schema 3.
KEYS_SINCE_3: frozenset[str] = frozenset({
    "plan.mode", "plan.review",
    "recovery.intervals", "recovery.long_interval_minutes", "recovery.max_wait_days", "recovery.reset_margin_minutes",
    *(f"workflow.{name}" for name in WORKFLOW_DEFAULTS),
    *EXPERT_KEYS, "reports.timezone", "history.retention_days", "history.detail",
})
#: How a limit without a reset time is tried again: the intervals, or the one waiting time and count of the
#: versions before 0.5.0. The higher layer that sets one of either group decides, and within one layer the
#: intervals do, so that settings saved for an earlier version keep their meaning.
INTERVAL_KEYS = ("recovery.intervals", "recovery.long_interval_minutes", "recovery.max_wait_days")
FIXED_KEYS = ("recovery.max_attempts", "recovery.cooldown_minutes")
_RANK = {"default": 0, "derived": 0, "user": 1, "project": 2, "run": 3}

#: The value of every key when no layer sets it. ``None``: not set (no strict model). The role lists hold in
#: the automatic mode only: with an order of the owner a role without a list of its own inherits that order.
DEFAULTS: dict[str, Any] = {
    "models.mode": AUTO,
    "models.priority": list(models.BUILTIN_PRIORITY),
    "models.strict": None,
    "models.return_preferred": True,
    **{f"roles.{role}": list(models.ROLE_DEFAULTS[role]) for role in models.ROLES},
    "recovery.auto": models.RECOVERY_DEFAULTS["auto"],
    "recovery.max_attempts": models.RECOVERY_DEFAULTS["max_attempts"],
    "recovery.cooldown_minutes": models.RECOVERY_DEFAULTS["cooldown_minutes"],
    "recovery.intervals": list(models.RECOVERY_DEFAULTS["intervals"]),
    "recovery.long_interval_minutes": models.RECOVERY_DEFAULTS["long_interval_minutes"],
    "recovery.max_wait_days": models.RECOVERY_DEFAULTS["max_wait_days"],
    "recovery.reset_margin_minutes": models.RECOVERY_DEFAULTS["reset_margin_minutes"],
    "plan.mode": PLAN_MODES[0],
    "plan.review": True,
    "workflow.merge_method": AUTO,
    "workflow.target_checks": TARGET_CHECKS[0],
    **{f"workflow.{name}": value for name, value in WORKFLOW_DEFAULTS.items()},
    **{f"limits.{name}": value for name, value in LOOP_DEFAULTS.items()},
    **{f"review.{name}": value for name, value in models.REVIEW_DEFAULTS.items()},
    **{key: list(models.TIER_DEFAULTS[name]) for name, key in TIER_KEYS.items()},
    **{f"expert.{name}": value for name, value in models.EXPERT_DEFAULTS.items()},
    "reports.detail": models.REPORT_DEFAULTS["detail"],
    "reports.model_switches": models.REPORT_DEFAULTS["model_switches"],
    "reports.recovery_time": models.REPORT_DEFAULTS["recovery_time"],
    "reports.timezone": zones.CHOICES[0],
    "history.retention_days": HISTORY_DEFAULTS["retention_days"],
    "history.detail": HISTORY_DEFAULTS["detail"],
}

#: The numbered menu of the first screen: number -> (title, key, fixed value or None, hint).
MENU: dict[int, tuple[str, str | None, str | None, str]] = {
    1: ("Automatic model order", "models.mode", AUTO, "no value: every role has its built-in order"),
    2: ("Your own model order", "models.priority", None, "VALUE: aliases in order, such as opus,sonnet"),
    3: ("One model only (strict)", "models.strict", None, "VALUE: " + " | ".join(models.ALIASES)),
    4: ("Automatic recovery after a usage limit", "recovery.auto", None, "VALUE: on | off"),
    5: ("Merge method", "workflow.merge_method", None, "VALUE: " + " | ".join(_MERGE)),
    6: ("Report detail", "reports.detail", None, "VALUE: " + " | ".join(models.REPORT_DETAILS)),
    7: ("Advanced", None, None, "KEY VALUE; without them the list of the other settings"),
    8: ("Reset", None, None, "KEY; without it what can be reset"),
}
MENU_ADVANCED = 7
MENU_RESET = 8
ADVANCED_KEYS = tuple(
    key for key in KEYS
    if key not in MODEL_CHOICE and key not in ("recovery.auto", "workflow.merge_method", "reports.detail")
)

ADVANCED_SUMMARY = (
    "roles.<role> (" + ", ".join(models.ROLES) + "), models.return_preferred, recovery.intervals, "
    "recovery.long_interval_minutes, recovery.max_wait_days, recovery.reset_margin_minutes, recovery.max_attempts, "
    "recovery.cooldown_minutes, plan.mode, plan.review, workflow.target_checks, "
    + ", ".join(f"workflow.{name}" for name in WORKFLOW_DEFAULTS) + ", limits.same_error, limits.fix_rounds, "
    "limits.after_analysis, " + ", ".join((*REVIEW_KEYS, *EXPERT_KEYS)) + ", reports.model_switches, "
    "reports.recovery_time, reports.timezone, history.retention_days, history.detail"
)

_RIGHTS_NOTE = (
    "A preference never grants a right (push, pull request, merge, deployment, spending, unattended execution) "
    "and never weakens the rules of a repository."
)
_NEXT_RUN_NOTE = (
    "Settings take effect for the next run. An active run keeps the snapshot taken at its start; "
    "/gvidanto:pause stops a run at once."
)
_SCHEDULE_NOTE = (
    "Schedule: Gvidanto creates and controls no schedule, so there is no interval setting. "
    "templates/scheduled-task.md only recommends hourly checks; you create and remove the task."
)
_ORDER_NOTE = (
    "Built-in orders: "
    + "; ".join(f"{role} {' > '.join(order)}" for role, order in models.ROLE_DEFAULTS.items())
    + ". haiku is used only when you name it."
)
_REVIEW_NOTE = (
    "The risk of a change is read from the changed files and lines, never from what an agent says. It chooses who "
    "reviews; every review reads the whole change. No setting lets a critical, major, security, rights, data-loss or "
    "required-criterion finding pass, and reaching a limit never approves anything."
)
_EXPERT_NOTE = (
    "expert.effort is a request: the Manager passes it on where the host lets it choose the effort of a subagent, and "
    "says so where it does not. An expert's experiment runs an agreed check only, in a copy that is proven to be cut "
    "off from the network and from your files; where that cannot be proven, experts only read."
)
_MANAGER_NOTE = (
    "roles.manager: Gvidanto cannot switch the model of the Manager's session; the list is used to tell you when "
    "the session runs on another model"
)
TAKES_EFFECT = "next run"


def expected(key: str) -> str:
    """The values a key accepts, in words."""
    kind, detail = SPEC[key]
    if kind == "choice":
        return "one of " + ", ".join(detail)
    if kind == "models":
        return "one or more of " + ", ".join(models.ALIASES) + ", separated by commas"
    if kind == "model":
        return "one of " + ", ".join(models.ALIASES)
    if kind == "switch":
        return "on or off"
    if kind == "minutes":
        (low, high), most = detail
        return f"1 to {most} whole numbers from {low} to {high}, separated by commas"
    return f"a whole number from {detail[0]} to {detail[1]}"


def _typed_problem(key: str, value: Any) -> str | None:
    """Why ``value`` is not a stored value of ``key``; ``None`` when it is one."""
    kind, detail = SPEC[key]
    if kind == "choice":
        good = isinstance(value, str) and value in detail
    elif kind == "models":
        good = (
            isinstance(value, list) and bool(value) and len(set(map(str, value))) == len(value)
            and all(isinstance(item, str) and item in models.ALIASES for item in value)
        )
    elif kind == "model":
        good = isinstance(value, str) and value in models.ALIASES
    elif kind == "switch":
        good = isinstance(value, bool)
    elif kind == "minutes":
        good = models.is_intervals(value)
    else:
        good = isinstance(value, int) and not isinstance(value, bool) and detail[0] <= value <= detail[1]
    return None if good else f"{key}: expected {expected(key)}"


def parse_value(key: str, text: Any) -> Any:
    """The typed value of ``key`` from what was typed. The text itself is never repeated in an error."""
    if key not in SPEC:
        raise _unknown_key(key)
    problem = ConfigError(INVALID, f"{key}: not a valid value; nothing was changed", problems=[
        f"{key}: expected {expected(key)}"
    ])
    if not isinstance(text, str) or not _VALUE.match(text):
        raise problem
    kind, detail = SPEC[key]
    word = text.lower()
    if kind == "choice":
        if word not in detail:
            raise problem
        return word
    if kind == "models":
        try:
            return models.parse_models(word, where=key)
        except ValidationError:
            raise problem from None
    if kind == "model":
        if word not in models.ALIASES:
            raise problem
        return word
    if kind == "switch":
        if word not in _SWITCH:
            raise problem
        return word == "on"
    if kind == "minutes":
        parts = word.split(",")
        found = [int(part) for part in parts if part.isdigit() and len(part) <= 6]
        if len(found) != len(parts) or not models.is_intervals(found):
            raise problem
        return found
    if not word.isdigit() or len(word) > 6 or not detail[0] <= int(word) <= detail[1]:
        raise problem
    return int(word)


def _unknown_key(key: Any) -> ConfigError:
    shown = f" {key!r}" if isinstance(key, str) and _PLAIN_KEY.match(key) else ""
    return ConfigError(INVALID, f"unknown setting{shown}; nothing was changed", problems=[
        "the settings are: " + ", ".join(KEYS)
    ])


def format_value(value: Any) -> str:
    if value is None:
        return "not set"
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, list):
        return ",".join(map(str, value))
    return str(value)


def _settings_problems(settings: Any) -> list[str]:
    """What is wrong with the settings of one layer; empty when they are valid."""
    if not isinstance(settings, dict):
        return ["settings: expected an object"]
    problems: list[str] = []
    unknown = [key for key in settings if key not in SPEC]
    if unknown:
        problems.append(f"settings: {len(unknown)} unknown key(s); the settings are: " + ", ".join(KEYS))
    for key in KEYS:
        if key in settings:
            problem = _typed_problem(key, settings[key])
            if problem:
                problems.append(problem)
    if problems:
        return problems
    mode = settings.get("models.mode")
    has_priority, has_strict = "models.priority" in settings, "models.strict" in settings
    if mode is None and (has_priority or has_strict):
        problems.append("models.mode: missing beside models.priority or models.strict")
    elif mode == AUTO and (has_priority or has_strict):
        problems.append("models.mode: auto goes without models.priority and models.strict")
    elif mode == "strict" and (not has_strict or has_priority):
        problems.append("models.mode: strict goes with models.strict alone")
    elif mode == "custom" and (not has_priority or has_strict):
        problems.append("models.mode: custom goes with models.priority alone")
    return problems


# -- where the settings live ---------------------------------------------------------------


def home(env: Mapping[str, str] | None = None) -> Path:
    """The private directory of the settings. Nothing is created."""
    env = os.environ if env is None else env
    given = env.get(HOME_VARIABLE)
    if given:
        if _CONTROL.search(given) or not os.path.isabs(given):
            raise ConfigError(REFUSED, f"{HOME_VARIABLE} must be an absolute path of a directory")
        return Path(given)
    user_home = Path(env["HOME"]) if env.get("HOME") and os.path.isabs(env["HOME"]) else Path.home()
    if os.name == "nt":
        roaming = env.get("APPDATA")
        base = Path(roaming) if roaming and os.path.isabs(roaming) else user_home / "AppData" / "Roaming"
        return base / "gvidanto"
    if sys.platform == "darwin":
        return user_home / "Library" / "Application Support" / "gvidanto"
    xdg = env.get("XDG_CONFIG_HOME")
    if xdg and os.path.isabs(xdg) and not _CONTROL.search(xdg):
        return Path(xdg) / "gvidanto"
    return user_home / ".config" / "gvidanto"


_NO_REPOSITORY = "not a Git repository"


def _git_facts(project: Path, runner: proc.Runner) -> tuple[str | None, dict[str, str] | None, str | None]:
    """The real path of the Git top level, the identity of the project, and why there is none."""
    from gvidanto.ghapi import RepoRef
    from gvidanto.gitio import Git

    git = Git(str(project), runner=runner)
    try:
        top = git.toplevel()
        url = git.remote_url("origin") if top else None
    except ToolMissing:
        return None, None, "Git was not found"
    except (ToolTimeout, GvidantoError, OSError):
        return None, None, "Git could not be asked"
    if not top:
        return None, None, _NO_REPOSITORY
    top = os.path.realpath(top)
    if url:
        try:
            ref = RepoRef.from_remote(url)
        except UsageError:
            ref = None
        if ref is not None:
            return top, {"kind": "remote", "value": f"{ref.host}/{ref.owner}/{ref.name}".lower()}, None
    return top, {"kind": "path", "value": top}, None


def project_identity(project: Path, *, runner: proc.Runner = proc.run) -> tuple[dict[str, str] | None, str | None]:
    """What a project is recognised by, and why not when it has no identity.

    A repository whose origin is on GitHub is its ``host/owner/name``: every
    checkout that names this origin shares the project layer. The origin is
    the URL Git reports for this checkout; it is not checked against GitHub.
    Any other repository is the real path of its top level. A directory
    outside Git has no project layer.
    """
    _, identity, reason = _git_facts(project, runner)
    return identity, reason


def project_file(config_home: Path, identity: Mapping[str, str]) -> Path:
    return Path(config_home) / PROJECTS_DIR / (sha256_text(f"{identity['kind']}:{identity['value']}") + ".json")


@dataclass
class Layer:
    """One layer as it was found.

    ``status``: absent, ok, unavailable, or one of the three that stop a
    start (:data:`BLOCKING`): unreadable, foreign (a project file that names
    another project) or orphaned (an override saved for this checkout under
    an identity the project no longer has). ``remedy`` is what the owner
    can do about it, and it is a step that works for this very case.
    """

    name: str
    path: Path | None
    status: str
    settings: dict[str, Any] = field(default_factory=dict)
    revision: int = 0
    problems: list[str] = field(default_factory=list)
    digest: str | None = None
    note: str | None = None
    remedy: str | None = None
    #: For an orphaned override: whether other clones of the repository it was saved for may still use it.
    shared: bool = False

    @property
    def applied(self) -> bool:
        return self.status == "ok"

    @property
    def blocking(self) -> bool:
        return self.status in BLOCKING

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "path": str(self.path) if self.path is not None else None, "status": self.status,
            "settings": dict(self.settings), "revision": self.revision, "problems": list(self.problems),
            "note": self.note, "remedy": self.remedy,
        }


#: The states of a layer with which no run is started: the defaults are never taken in its place.
BLOCKING = ("unreadable", "foreign", "orphaned")
#: How many files of ``projects/`` are looked at for an override this checkout lost.
ORPHAN_SCAN_LIMIT = 500

_HOME_REMEDY = f"set {HOME_VARIABLE} to an absolute directory outside the project and the plugin, or unset it"


def _reset_remedy(name: str, again: bool = False) -> str:
    text = (
        f"see it with `config show`; remove the {name} layer with `config reset --{name}` "
        "(a preview, then the confirmation)"
    )
    return text + ("; then set the override again" if again else ", or correct the file by hand")


def _by_hand_remedy(path: Path) -> str:
    return f"this command does not remove it: correct or remove it by hand ({path})"


def remedies(layers: Mapping[str, "Layer"]) -> list[str]:
    """What to do about the layers that stop a start: each step once."""
    return list(dict.fromkeys(
        layers[name].remedy or _reset_remedy(name) for name in LAYERS if layers[name].blocking
    ))


def _is_link(path: Path) -> bool:
    try:
        return os.path.islink(path)
    except OSError:
        return True


def _read_file(path: Path) -> tuple[bytes | None, str | None]:
    """The bytes of a layer file, or why it is not read. A missing file is ``(None, None)``."""
    if _is_link(path) or _is_link(path.parent) and path.parent.name == PROJECTS_DIR:
        return None, "is a symbolic link; a settings file is never read through a link"
    try:
        handle = os.open(path, os.O_RDONLY | _BINARY | _NOFOLLOW)
    except FileNotFoundError:
        return None, None
    except NotADirectoryError:
        return None, None
    except OSError as error:
        return None, f"cannot be read ({error.strerror or type(error).__name__})"
    try:
        data = os.read(handle, MAX_FILE_BYTES + 1)
    except OSError as error:
        return None, f"cannot be read ({error.strerror or type(error).__name__})"
    finally:
        os.close(handle)
    if len(data) > MAX_FILE_BYTES:
        return None, f"is larger than {MAX_FILE_BYTES} bytes"
    return data, None


def _parse_layer(name: str, data: bytes) -> tuple[dict[str, Any] | None, list[str]]:
    try:
        value = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return None, ["is damaged: not JSON text"]
    if not isinstance(value, dict):
        return None, ["is damaged: not a JSON object"]
    schema = value.get("schema")
    if not isinstance(schema, int) or isinstance(schema, bool) or schema < 1:
        return None, ["schema: expected a whole number from 1"]
    if schema > SCHEMA:
        return None, [
            f"was written by a later version of Gvidanto (schema {schema}; this version reads schema {SCHEMA}): "
            "update the plugin, or reset the layer"
        ]
    allowed = {"schema", "revision", "updated_at", "settings"} | ({"identity"} if name == "project" else set())
    problems: list[str] = []
    # ``checkout``: the top level a project file was last written from. A file written before it
    # was recorded has none.
    if set(value) - ({"checkout"} if name == "project" else set()) != allowed:
        problems.append("expected exactly: " + ", ".join(sorted(allowed)))
        return None, problems
    if not isinstance(value.get("checkout", ""), str):
        problems.append("checkout: expected a path")
    revision = value["revision"]
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        problems.append("revision: expected a whole number from 1")
    if not is_time(value["updated_at"]):
        problems.append("updated_at: expected a UTC time")
    problems += _settings_problems(value["settings"])
    if name == "project":
        identity = value["identity"]
        if (
            not isinstance(identity, dict) or set(identity) != {"kind", "value"}
            or identity["kind"] not in ("remote", "path") or not isinstance(identity["value"], str)
        ):
            problems.append("identity: expected kind (remote or path) and value")
    return (None, problems) if problems else (value, [])


def _load_layer(name: str, path: Path, identity: Mapping[str, str] | None = None) -> Layer:
    data, trouble = _read_file(path)
    if trouble is not None:
        return Layer(name, path, "unreadable", problems=[f"the {name} layer {trouble}"],
                     remedy=_by_hand_remedy(path))
    if data is None:
        return Layer(name, path, "absent")
    digest = sha256_bytes(data)
    value, problems = _parse_layer(name, data)
    if value is None:
        return Layer(name, path, "unreadable", problems=[f"the {name} layer: {item}" for item in problems],
                     digest=digest, remedy=_reset_remedy(name))
    if name == "project" and value["identity"] != dict(identity or {}):
        return Layer(
            name, path, "foreign", revision=value["revision"], digest=digest,
            problems=["the project layer was stored for another project; it is not applied"],
            remedy=_reset_remedy(name, again=True),
        )
    return Layer(name, path, "ok", settings=dict(value["settings"]), revision=value["revision"], digest=digest)


def _orphan(place: "_Place") -> Layer | None:
    """An override that was saved from this checkout under an identity the project no longer has.

    Adding or changing the origin of a repository changes its identity, and
    the file of the old identity would silently stop applying. Each project
    file records the top level it was written from, so the files of
    ``projects/`` are looked through (a bounded number, each of bounded
    size; one that cannot be read is passed over) for one that names this
    top level and another identity. What this cannot find: a directory
    recognised by its path that was moved, and a renamed repository cloned
    anew elsewhere.
    """
    if place.home is None or place.identity is None or place.top is None:
        return None
    folder = place.home / PROJECTS_DIR
    own = place.path("project")
    try:
        if _is_link(folder) or not folder.is_dir():
            return None
        names = sorted(name for name in os.listdir(folder) if name.endswith(".json"))[:ORPHAN_SCAN_LIMIT]
    except OSError:
        return None
    for name in names:
        path = folder / name
        if path == own:
            continue
        data, trouble = _read_file(path)
        if data is None or trouble is not None:
            continue
        value, _ = _parse_layer("project", data)
        if value is None or value.get("checkout") != place.top or value["identity"] == place.identity:
            continue
        return Layer(
            "project", path, "orphaned", revision=value["revision"], digest=sha256_bytes(data),
            problems=[
                "a project override was saved from this checkout while the project had another identity (its "
                "origin was added, changed or renamed since); it no longer applies, and the defaults are not "
                "taken in its place"
            ],
            remedy=_reset_remedy("project", again=True), shared=value["identity"]["kind"] == "remote",
        )
    return None


@dataclass
class _Place:
    """Where the layers of one project are, and what stands in the way of using them."""

    home: Path | None
    identity: dict[str, str] | None
    no_project: str | None
    refused: str | None
    top: str | None = None
    bad_home: bool = False

    def path(self, name: str) -> Path | None:
        if self.home is None:
            return None
        if name == "user":
            return self.home / USER_FILE
        return project_file(self.home, self.identity) if self.identity is not None else None


def _place(project: Path, config_home: Path | None, runner: proc.Runner, plugin_root: Path | None) -> _Place:
    top, identity, no_project = _git_facts(project, runner)
    try:
        found = Path(config_home) if config_home is not None else home()
    except ConfigError as error:
        return _Place(None, identity, no_project, error.message, top, True)
    if not found.is_absolute() or _CONTROL.search(str(found)):
        return _Place(None, identity, no_project, "the settings directory must be an absolute path", top, True)
    root = plugin_root if plugin_root is not None else paths.plugin_root()
    refused = None
    # A directory outside Git, such as the home directory, is no project: the owner's own preferences are
    # looked at and changed from there although they lie below it (F39).
    around = [item for item in (top, project if no_project != _NO_REPOSITORY else None) if item is not None]
    if any(paths.is_inside(found, item) for item in around):
        refused = (
            "the settings directory lies inside the project; settings are kept outside it. Where the home directory "
            "itself is a Git repository, run this command from another directory"
        )
    elif paths.is_inside(found, root):
        refused = "the settings directory lies inside the plugin; settings are kept outside it"
    return _Place(found, identity, no_project, refused, top)


def read_layers(
    project: Path, *, home: Path | None = None, runner: proc.Runner = proc.run, plugin_root: Path | None = None
) -> tuple[dict[str, Layer], _Place]:
    """Both layers as they are found now. Reads only."""
    place = _place(Path(project), home, runner, plugin_root)
    layers: dict[str, Layer] = {}
    for name in LAYERS:
        path = place.path(name)
        if name == "project" and place.identity is None:
            layers[name] = Layer(name, None, "unavailable", note=f"not available: {place.no_project}")
        elif place.home is None or path is None:
            # The directory itself is not usable (a relative path in the environment): what it
            # may hold cannot be read, so the defaults are not taken in its place.
            layers[name] = Layer(name, None, "unreadable", note=f"not available: {place.refused}",
                                 problems=[f"the {name} layer is not read: {place.refused}"], remedy=_HOME_REMEDY)
        elif place.refused is not None:
            # Nothing is read from a directory that must not hold settings. Only a file found
            # there is a problem: with none, the defaults apply as on a clean installation.
            present = os.path.lexists(path)
            layers[name] = Layer(
                name, path, "unreadable" if present else "unavailable", note=f"not available: {place.refused}",
                problems=[f"the {name} layer is not read: {place.refused}"] if present else [],
                remedy=(
                    f"move the settings out of there: {_HOME_REMEDY}; the file found there ({path}) is yours to "
                    "move or remove by hand"
                ) if present else None,
            )
        else:
            layers[name] = _load_layer(name, path, place.identity)
            if name == "project" and layers[name].status == "absent":
                layers[name] = _orphan(place) or layers[name]
    return layers, place


# -- resolution ------------------------------------------------------------------------------


@dataclass
class Resolved:
    """What a new run would use: every key with its value and where the value comes from."""

    values: dict[str, Any]
    origins: dict[str, str]
    problems: list[str] = field(default_factory=list)
    layers: dict[str, Layer] = field(default_factory=dict)

    def policy(self) -> dict[str, Any]:
        """The model policy snapshot of a run (``state["policy"]``). Strict overrides the role lists."""
        values = self.values
        strict = values["models.mode"] == "strict"
        return {
            "review": self.review(),
            "expert": {name: values[f"expert.{name}"] for name in models.EXPERT_DEFAULTS},
            "models": {
                "mode": values["models.mode"],
                "priority": list(values["models.priority"]),
                "return_preferred": values["models.return_preferred"],
            },
            "roles": {
                role: None if strict or values[f"roles.{role}"] is None else list(values[f"roles.{role}"])
                for role in models.ROLES
            },
            "recovery": {
                **{name: values[f"recovery.{name}"] for name in models.RECOVERY_DEFAULTS},
                "intervals": None if self.fixed_recovery() else list(values["recovery.intervals"]),
            },
            "reports": {name: values[f"reports.{name}"] for name in models.REPORT_DEFAULTS},
        }

    def fixed_recovery(self) -> bool:
        """Whether an unknown reset is tried the way of the versions before 0.5.0, because the owner set that."""
        ranks = [max(_RANK[self.origins[key]] for key in keys) for keys in (FIXED_KEYS, INTERVAL_KEYS)]
        return ranks[0] > ranks[1]

    def tier_orders(self) -> dict[str, tuple[list[str], str]]:
        """The order of the Reviewer for each risk, with where it comes from (``models.TIER_BASES``).

        The owner's more specific word wins: a list for the Reviewer before
        a list for a risk, and both before the order of the run. Strict
        overrides everything, and fixed routing keeps one order for all.
        """
        values, origins = self.values, self.origins
        run_order = list(values["models.priority"])
        own = origins["roles.reviewer"] not in ("default", "derived")
        reviewer = list(values["roles.reviewer"] or run_order)
        found: dict[str, tuple[list[str], str]] = {}
        for name, key in TIER_KEYS.items():
            if values["models.mode"] == "strict":
                found[name] = run_order, "strict"
            elif own:
                found[name] = reviewer, "reviewer_list"
            elif values["review.routing"] == "fixed":
                found[name] = reviewer, "fixed"
            elif origins[key] != "default":
                found[name] = list(values[key]), "owner"
            elif values["models.mode"] == "custom":
                found[name] = run_order, "run_order"
            else:
                found[name] = list(values[key]), "default"
        return found

    def review(self) -> dict[str, Any]:
        """How a new run reviews (``state["policy"]["review"]``)."""
        orders = self.tier_orders()
        return {
            **{name: self.values[f"review.{name}"] for name in models.REVIEW_DEFAULTS},
            "tiers": {name: list(order) for name, (order, _) in orders.items()},
            "basis": {name: basis for name, (_, basis) in orders.items()},
        }

    def merge_method(self) -> str | None:
        found = self.values["workflow.merge_method"]
        return None if found == AUTO else found

    def planning(self) -> dict[str, Any]:
        """How a new run reads and checks its plan, and whether the run itself named the mode."""
        return {"mode": self.values["plan.mode"], "review": self.values["plan.review"],
                "explicit": self.origins["plan.mode"] == "run"}

    def target_checks(self) -> str:
        return self.values["workflow.target_checks"]

    def workflow(self) -> dict[str, Any]:
        """How a new run updates its phase branches and tries a technical fault again (``state["workflow"]``)."""
        return {name: self.values[f"workflow.{name}"] for name in WORKFLOW_DEFAULTS}

    def timezone(self) -> str | None:
        """The zone the owner's settings name for a run (``state["timezone"]``); ``None`` leaves it open."""
        return {"utc": "UTC", zones.LOCAL: zones.LOCAL}.get(self.values["reports.timezone"])

    def history(self) -> dict[str, Any]:
        """How the history of a run is kept (``state["history"]``). Where it goes is no setting: it is a consent."""
        return {"retention_days": self.values["history.retention_days"], "detail": self.values["history.detail"]}

    def loop(self) -> dict[str, int]:
        return {name: self.values[f"limits.{name}"] for name in LOOP_DEFAULTS}

    def to_dict(self) -> dict[str, Any]:
        return {key: {"value": self.values[key], "origin": self.origins[key]} for key in KEYS}


def _checked_explicit(explicit: Mapping[str, Any] | None) -> dict[str, Any]:
    if not explicit:
        return {}
    if not isinstance(explicit, Mapping):
        raise ConfigError(INVALID, "the options of the run are not valid", problems=["expected settings by key"])
    found: dict[str, Any] = {}
    problems: list[str] = []
    for key, value in explicit.items():
        if key not in SPEC:
            problems.append("unknown setting among the options of the run")
            continue
        if SPEC[key][0] == "models" and isinstance(value, (list, tuple)):
            with contextlib.suppress(ValidationError):
                value = models.parse_models(list(value), where=key)
        problem = _typed_problem(key, value)
        if problem:
            problems.append(problem)
        found[key] = value
    given = [key for key in MODEL_CHOICE if key in found]
    mode = found.get("models.mode")
    if not problems and given:
        if "models.priority" in found and "models.strict" in found:
            problems.append("models.priority and models.strict exclude each other: name one of them")
        elif mode == AUTO and len(given) > 1:
            problems.append("models.mode auto goes without models.priority and models.strict")
        elif mode == "strict" and "models.strict" not in found:
            problems.append("models.mode strict needs the model: give models.strict")
        elif mode == "custom" and "models.priority" not in found:
            problems.append("models.mode custom needs the order: give models.priority")
        elif mode == "strict" and "models.priority" in found or mode == "custom" and "models.strict" in found:
            problems.append("models.mode does not match the model option given with it")
    if problems:
        raise ConfigError(INVALID, "the options of the run are not valid", problems=problems)
    if "models.strict" in found:
        found["models.mode"] = "strict"
    elif "models.priority" in found:
        found["models.mode"] = "custom"
    return found


def _apply(values: dict[str, Any], origins: dict[str, str], settings: Mapping[str, Any], origin: str) -> None:
    for key, value in settings.items():
        if key in MODEL_CHOICE:
            continue
        values[key] = list(value) if isinstance(value, list) else value
        origins[key] = origin
    if "models.mode" in settings:
        mode = settings["models.mode"]
        strict = settings.get("models.strict")
        values["models.mode"] = mode
        values["models.strict"] = strict if mode == "strict" else None
        if mode == "strict":
            values["models.priority"] = [strict]
        elif mode == "custom":
            values["models.priority"] = list(settings["models.priority"])
        else:
            values["models.priority"] = list(models.BUILTIN_PRIORITY)
        for key in MODEL_CHOICE:
            origins[key] = origin


def resolve(
    project: Path,
    *,
    explicit: dict[str, Any] | None = None,
    home: Path | None = None,
    runner: proc.Runner = proc.run,
    plugin_root: Path | None = None,
    tolerant: bool = False,
) -> Resolved:
    """What a new run of ``project`` would use: defaults, then the user, the project and the run's own options.

    Reads only; with no file at all the built-in defaults come back. A layer
    that cannot be read, is not valid, names another project or was left
    behind by a change of the project's identity raises
    ``CONFIG_UNREADABLE``: going on with the defaults could quietly widen a
    strict or a manual policy.
    With ``tolerant`` such a layer is left out and named in ``problems``.
    """
    run_options = _checked_explicit(explicit)
    layers, _ = read_layers(Path(project), home=home, runner=runner, plugin_root=plugin_root)
    problems = [problem for name in LAYERS for problem in layers[name].problems]
    fatal = [problem for name in LAYERS if layers[name].blocking for problem in layers[name].problems]
    if fatal and not tolerant:
        raise ConfigError(
            UNREADABLE,
            "the saved settings cannot be used, and the defaults are not taken in their place: "
            + "; ".join(remedies(layers)),
            problems=fatal,
        )
    values: dict[str, Any] = {key: (list(value) if isinstance(value, list) else value)
                              for key, value in DEFAULTS.items()}
    origins = {key: "default" for key in KEYS}
    for name in LAYERS:
        if layers[name].applied:
            _apply(values, origins, layers[name].settings, name)
    _apply(values, origins, run_options, "run")
    _derive(values, origins)
    return Resolved(values, origins, problems, layers)


def builtin(project: Path, explicit: dict[str, Any] | None = None) -> Resolved:
    """The built-in defaults and the options of one run, without looking for any settings of the owner.

    For the offline demo, which behaves the same on every machine (F21).
    """
    values: dict[str, Any] = {key: (list(value) if isinstance(value, list) else value)
                              for key, value in DEFAULTS.items()}
    origins = {key: "default" for key in KEYS}
    _apply(values, origins, _checked_explicit(dict(explicit) if explicit else None), "run")
    _derive(values, origins)
    return Resolved(values, origins, [], {name: Layer(name, None, "unavailable", note="not read here")
                                          for name in LAYERS})


def _derive(values: dict[str, Any], origins: dict[str, str]) -> None:
    """The values that follow from what the owner did set, where they set nothing."""
    if values["models.mode"] != AUTO:
        for key in ROLE_KEYS:
            if origins[key] == "default":
                values[key] = None  # the owner's order of the run holds for the role
    needed = 1 + values["limits.fix_rounds"] + values["limits.after_analysis"]
    if origins[MAX_ROUNDS] == "default" and needed != values[MAX_ROUNDS]:
        # The first review, the fixes before the expert and the ones after: limits the owner chose for them,
        # also in an earlier version, stay reachable.
        values[MAX_ROUNDS], origins[MAX_ROUNDS] = needed, "derived"


def without_effect(values: Mapping[str, Any], origins: Mapping[str, str]) -> list[str]:
    """The settings somebody set that another setting leaves without any effect, each with the reason.

    A value that is only never reached, or that shortens something nobody
    set, is no conflict: :func:`coherence` notes it.
    """
    def chosen(key: str) -> bool:
        return origins.get(key) in ("user", "project", "run")

    found: list[str] = []

    def add(keys: list[str], why: str) -> None:
        if keys:
            found.append(f"without effect: {', '.join(keys)} ({why})")

    strict = values["models.mode"] == "strict"
    if strict:
        add([key for key in ROLE_KEYS if chosen(key)], "strict uses one model")
    tiers = [key for key in TIER_KEYS.values() if chosen(key)]
    if strict:
        add(tiers, "strict uses one model")
    elif chosen("roles.reviewer"):
        add(tiers, "roles.reviewer is set and comes first")
    elif values["review.routing"] == "fixed":
        add(tiers, "review.routing is fixed")
    most, fixes, after = values[MAX_ROUNDS], values["limits.fix_rounds"], values["limits.after_analysis"]
    if most <= fixes:
        add([key for key in ("limits.fix_rounds",) if chosen(key)], f"{MAX_ROUNDS} {most} ends a phase before it")
    if after and most <= fixes + 1:
        add([key for key in ("limits.after_analysis",) if chosen(key)],
            f"{MAX_ROUNDS} {most} ends a phase before the expert's analysis")
    return found


def coherence(values: Mapping[str, Any], origins: Mapping[str, str]) -> list[str]:
    """What the review settings mean together where one of them leaves another without effect."""
    found: list[str] = []
    most, fixes, after = values[MAX_ROUNDS], values["limits.fix_rounds"], values["limits.after_analysis"]
    if most <= fixes or most == fixes + 1 and after:
        # The review after the last fix before the analysis is the last one allowed: no fix could follow the expert.
        found.append(
            f"{MAX_ROUNDS} {most} ends a phase before the expert's analysis, which comes after {fixes} unsuccessful "
            f"fixes that were reviewed: raise it to {fixes + 1 + min(after, 1)} or more, or lower limits.fix_rounds"
        )
    elif most < 1 + fixes + after:
        found.append(f"{MAX_ROUNDS} {most} leaves fewer reviews after the analysis than limits.after_analysis {after}")
    elif most > 1 + fixes + after:
        found.append(
            f"limits.fix_rounds {fixes} and limits.after_analysis {after} usually end a phase after "
            f"{1 + fixes + after} review rounds, before {MAX_ROUNDS} {most}"
        )
    set_tiers = [key for key in TIER_KEYS.values() if origins[key] != "default"]
    if set_tiers:
        why = (
            "strict uses one model" if values["models.mode"] == "strict"
            else "roles.reviewer is set and comes first" if origins["roles.reviewer"] != "default"
            else "review.routing is fixed" if values["review.routing"] == "fixed" else None
        )
        if why is not None:
            found.append("without effect: " + ", ".join(set_tiers) + f" ({why})")
    return found


# -- writing ---------------------------------------------------------------------------------


def _create_exclusive(path: Path, data: bytes) -> bool:
    try:
        handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _BINARY, 0o600)
    except FileExistsError:
        return False
    try:
        os.write(handle, data)
    finally:
        os.close(handle)
    return True


def _remove(path: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)


def _bytes_of(path: Path) -> bytes | None:
    try:
        with open(path, "rb") as handle:
            return handle.read(4096)
    except OSError:
        return None


def _stale(path: Path) -> bool:
    """Whether the writer of a lock is gone: proven, or by the age of a lock nobody here can judge."""
    try:
        age = time.time() - os.lstat(path).st_mtime
        return locks.left_behind(locks.fields_of(_bytes_of(path)), age, LOCK_STALE_SECONDS)
    except OSError:
        return False


def _make_private(directory: Path) -> None:
    """Create a directory of the settings for its owner alone. An existing one is left as it is."""
    if _is_link(directory) and directory.name == PROJECTS_DIR:
        raise ConfigError(REFUSED, "the projects directory of the settings is a symbolic link; nothing was changed")
    if directory.is_dir():
        return
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        if os.name != "nt":
            os.chmod(directory, 0o700)
    except OSError as error:
        raise ConfigError(
            REFUSED, f"the settings directory cannot be created ({error.strerror or type(error).__name__})"
        ) from None


@contextlib.contextmanager
def _locked(config_home: Path) -> Iterator[None]:
    """Hold the exclusive lock of the settings directory.

    A second writer waits for the first; one that waits too long ends with
    ``CONFIG_CONFLICT`` and has changed nothing. A lock left behind by a
    writer that died is replaced, by one writer at a time.
    """
    _make_private(config_home)
    path = config_home / LOCK_NAME
    guard = config_home / LOCK_GUARD_NAME
    token = secrets.token_hex(8)
    data = json.dumps({**locks.stamp(), "token": token}).encode("utf-8")
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    pause = 0.01
    while True:
        try:
            if _create_exclusive(path, data):
                break
        except OSError as error:
            raise ConfigError(
                REFUSED, f"the settings directory cannot be written ({error.strerror or type(error).__name__})"
            ) from None
        if _stale(path):
            seen = _bytes_of(path)
            if _create_exclusive(guard, data):
                try:
                    if seen is not None and _bytes_of(path) == seen and _stale(path):
                        locks.remove_if(path, seen)
                finally:
                    _remove(guard)
                continue
            left = _bytes_of(guard)
            if left is not None and _stale(guard):
                locks.remove_if(guard, left)
        if time.monotonic() >= deadline:
            raise ConfigError(
                CONFLICT, "another writer holds the lock of the settings; nothing was changed, try again. It was "
                "taken by " + locks.describe(locks.fields_of(_bytes_of(path)))
            )
        time.sleep(pause)
        pause = min(pause * 2, 0.2)
    try:
        yield
    finally:
        found = _bytes_of(path)
        if found is not None and token.encode("utf-8") in found:
            _remove(path)


def _write_private(path: Path, text: str) -> None:
    """Replace ``path`` in one step with a file only its owner reads."""
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    handle = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _BINARY, 0o600)
    try:
        try:
            os.write(handle, text.encode("utf-8"))
            os.fsync(handle)
        finally:
            os.close(handle)
        replace_file(temporary, path)
    except BaseException:
        _remove(temporary)
        raise


@dataclass
class _Write:
    """One layer opened for a change, inside the lock."""

    name: str
    path: Path
    layer: Layer
    place: _Place
    layers: dict[str, Layer]


def _peek(
    name: str, project: Path, config_home: Path | None, runner: proc.Runner, plugin_root: Path | None
) -> _Write:
    """The layer as it is now, for a change that may follow. Reads only: nothing is created or locked."""
    if name not in LAYERS:
        raise ConfigError(INVALID, "unknown layer; the layers are user and project")
    place = _place(Path(project), config_home, runner, plugin_root)
    if place.home is None:
        raise ConfigError(REFUSED, f"{place.refused}; nothing was changed: {_HOME_REMEDY}")
    if place.refused is not None:
        raise ConfigError(REFUSED, f"{place.refused}; nothing was changed: {_HOME_REMEDY}")
    if name == "project" and place.identity is None:
        raise ConfigError(
            REFUSED,
            f"there is no project layer here ({place.no_project}); nothing was changed. "
            "Leave out --project to change your own preference",
        )
    if name == "project" and _is_link(place.home / PROJECTS_DIR):
        raise ConfigError(
            REFUSED,
            "the projects directory of the settings is a symbolic link; nothing was changed: remove the link by hand",
        )
    layers, _ = read_layers(Path(project), home=place.home, runner=runner, plugin_root=plugin_root)
    path = layers[name].path or place.path(name)
    assert path is not None
    if not paths.is_inside(path.parent, place.home):
        raise ConfigError(REFUSED, "the settings file would lie outside the settings directory")
    return _Write(name, path, layers[name], place, layers)


@contextlib.contextmanager
def _open_layer(
    name: str, project: Path, config_home: Path | None, runner: proc.Runner, plugin_root: Path | None
) -> Iterator[_Write]:
    """The layer inside the lock. Called only for a change that stores or removes something:
    taking the lock creates the settings directory."""
    first = _peek(name, project, config_home, runner, plugin_root)
    assert first.place.home is not None
    with _locked(first.place.home):
        if name == "project":
            _make_private(first.place.home / PROJECTS_DIR)
        yield _peek(name, project, config_home, runner, plugin_root)


def _oldest_schema(settings: Mapping[str, Any]) -> int:
    """The oldest schema that has every key of ``settings``."""
    if any(key in KEYS_SINCE_3 for key in settings):
        return 3
    return 2 if any(key in REVIEW_KEYS for key in settings) else 1


def _store(write: _Write, settings: dict[str, Any], clock: Clock) -> int:
    """Save the settings of the layer; an empty layer has no file. Returns the new revision."""
    problems = _settings_problems(settings)
    if problems:
        raise ConfigError(INVALID, "the change would leave the layer invalid; nothing was changed", problems=problems)
    again, trouble = _read_file(write.path)
    if trouble is not None or (sha256_bytes(again) if again is not None else None) != write.layer.digest:
        raise ConfigError(CONFLICT, "the settings changed while they were being written; nothing was changed, try again")
    if not settings:
        _remove(write.path)
        return 0
    revision = write.layer.revision + 1
    value: dict[str, Any] = {
        "schema": _oldest_schema(settings), "revision": revision, "updated_at": clock(),
        "settings": {key: settings[key] for key in KEYS if key in settings},
    }
    if write.name == "project":
        value["identity"] = dict(write.place.identity or {})
        # Where the override was saved from, so that it is found again when the identity of the
        # project changes (:func:`_orphan`). It stays in this private file.
        value["checkout"] = write.place.top
    try:
        _write_private(write.path, dump_json(value))
    except OSError as error:
        raise ConfigError(
            REFUSED, f"the settings file cannot be written ({error.strerror or type(error).__name__})"
        ) from None
    return revision


def _require_usable(write: _Write) -> None:
    if write.layer.blocking:
        raise ConfigError(
            UNREADABLE,
            f"the {write.name} layer cannot be changed as it is; nothing was changed: "
            + (write.layer.remedy or _reset_remedy(write.name)),
            problems=list(write.layer.problems),
        )


def _changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        {"key": key, "old": before.get(key), "new": after.get(key)}
        for key in KEYS if before.get(key) != after.get(key)
    ]


def _warnings(key: str, name: str, after: Resolved, changed: Mapping[str, Any]) -> list[str]:
    """What the owner should know before relying on the choice just made."""
    found: list[str] = []
    values = after.values
    strict = values["models.mode"] == "strict"
    set_roles = [role for role in models.ROLES if after.origins[f"roles.{role}"] != "default"]
    if key == "roles.manager" and key in changed:
        found.append(_MANAGER_NOTE)
    if key in ROLE_KEYS and key in changed and strict:
        found.append(f"{key} is ignored: strict overrides role lists")
    if key == "models.strict" and key in changed:
        found.append(
            f"strict never uses another model: while {changed[key]} is at its limit or not available, the run waits"
        )
        if set_roles:
            found.append("ignored while strict: " + ", ".join(f"roles.{role}" for role in set_roles))
    named = changed.get(key)
    if key in changed and (named == "haiku" or isinstance(named, list) and "haiku" in named):
        found.append("haiku is used because you named it; the automatic order never selects it")
    if key == "roles.reviewer" and key in changed and not strict and values["review.routing"] == "adaptive":
        found.append(
            "your list for the Reviewer is used as it is for every risk: the risk no longer reorders it (the second "
            "review of a sensitive change still prefers another model of the list)"
        )
    if key == "models.priority" and key in changed:
        found.append("roles without a list of their own use this order, the Reviewer included, whatever the risk")
    if key == "review.second_pass" and changed.get(key) is False:
        found.append("a sensitive change gets one review instead of two independent ones")
    if key in changed and (key in REVIEW_KEYS or key.startswith("limits.")):
        found += coherence(values, after.origins)
    if key == "workflow.update_method" and changed.get(key) == "merge":
        found.append("this is how a phase branch gets the changes of the target; the method of the final merge is "
                     "workflow.merge_method")
    if key in changed and key in FIXED_KEYS:
        found.append(
            "one fixed waiting time and count, as before 0.5.0, take the place of recovery.intervals for a limit "
            "without a reset time" if after.fixed_recovery()
            else f"without effect: {key} (recovery.intervals or a setting beside it comes first)"
        )
    if key in changed and key in INTERVAL_KEYS and after.fixed_recovery():
        found.append(f"without effect: {key} (a higher layer sets the fixed rule of recovery.cooldown_minutes)")
    if key == "recovery.auto" and changed.get(key) is False:
        found.append("after a usage limit the run waits for your /gvidanto:resume")
    if name == "user":
        hidden = [item for item in changed if after.origins.get(item) in ("project",)]
        if hidden:
            found.append(
                "the project layer overrides " + ", ".join(hidden) + " for this project: its value stays "
                + "; ".join(f"{item} = {format_value(values[item])}" for item in hidden)
            )
    return found


def _outcome(
    action: str, write: _Write, before: Mapping[str, Any], after: Mapping[str, Any], revision: int, key: str | None,
    project: Path, runner: proc.Runner, plugin_root: Path | None,
) -> dict[str, Any]:
    changes = _changes(before, after)
    resolved = resolve(project, home=write.place.home, runner=runner, plugin_root=plugin_root, tolerant=True)
    changed = {item["key"]: item["new"] for item in changes if item["new"] is not None}
    warnings = _warnings(key, write.name, resolved, changed) if key is not None and action == "set" else []
    result = {
        "ok": True, "action": action, "layer": write.name, "path": str(write.path), "changes": changes,
        "warnings": warnings, "takes_effect": TAKES_EFFECT, "revision": revision,
    }
    result["text"] = render_change(result)
    return result


def set_value(
    key: str,
    value: Any,
    *,
    layer: str = "user",
    project: Path,
    home: Path | None = None,
    runner: proc.Runner = proc.run,
    plugin_root: Path | None = None,
    clock: Clock = utc_now,
) -> dict[str, Any]:
    """Set one key of one layer from what was typed. Everything is checked before anything is written.

    The one function behind ``config set`` and behind a numbered menu choice.
    """
    typed = parse_value(key, value)

    def change(before: dict[str, Any]) -> dict[str, Any]:
        after = dict(before)
        if key not in MODEL_CHOICE:
            after[key] = typed
            return after
        if key == "models.mode" and typed != AUTO:
            # A mode other than auto is selected by naming its models; alone it is only a repetition.
            if before.get("models.mode") != typed:
                use = "config set models.strict MODEL" if typed == "strict" else "config set models.priority LIST"
                raise ConfigError(INVALID, f"models.mode {typed} needs its models; nothing was changed", problems=[
                    f"use `{use}`: it selects the mode {typed}"
                ])
            return after
        for item in MODEL_CHOICE:
            after.pop(item, None)
        if key == "models.mode":
            after["models.mode"] = AUTO
        elif key == "models.priority":
            after.update({"models.mode": "custom", "models.priority": typed})
        else:
            after.update({"models.mode": "strict", "models.strict": typed})
        return after

    return _change("set", key, layer, Path(project), home, runner, plugin_root, clock, change)


def _change(
    action: str, key: str, layer: str, project: Path, home: Path | None, runner: proc.Runner,
    plugin_root: Path | None, clock: Clock, change: Any,
) -> dict[str, Any]:
    """Apply ``change`` to the settings of one layer.

    The layer is read first without a lock: a refusal, and a change that
    changes nothing, create no directory and no file. Only a change that
    stores something takes the lock, reads again inside it and saves.
    """
    seen = _peek(layer, project, home, runner, plugin_root)
    _require_usable(seen)
    before = dict(seen.layer.settings)
    if change(before) == before:
        return _outcome(action, seen, before, before, seen.layer.revision, key, project, runner, plugin_root)
    with _open_layer(layer, project, home, runner, plugin_root) as write:
        _require_usable(write)
        before = dict(write.layer.settings)
        after = change(before)
        revision = write.layer.revision if after == before else _store(write, after, clock)
        return _outcome(action, write, before, after, revision, key, project, runner, plugin_root)


def reset_key(
    key: str,
    *,
    layer: str = "user",
    project: Path,
    home: Path | None = None,
    runner: proc.Runner = proc.run,
    plugin_root: Path | None = None,
    clock: Clock = utc_now,
) -> dict[str, Any]:
    """Remove one key of one layer, so that the layer below decides it again.

    The three keys of the model choice are one choice: resetting any of
    them removes the choice of that layer. Nothing else is touched.
    """
    if key not in SPEC:
        raise _unknown_key(key)

    def change(before: dict[str, Any]) -> dict[str, Any]:
        after = dict(before)
        for item in MODEL_CHOICE if key in MODEL_CHOICE else (key,):
            after.pop(item, None)
        return after

    return _change("reset", key, layer, Path(project), home, runner, plugin_root, clock, change)


def _shared(layer: Layer) -> bool:
    """Whether other checkouts may use this file: an override of a repository this checkout no longer names (F38).

    The file belongs to the repository, not to this checkout: every clone
    whose origin still names it goes on using it.
    """
    return layer.status == "orphaned" and layer.shared


def _detach(path: Path, data: bytes) -> None:
    """Take the name of this checkout out of an override that others may use; its settings stay as they are."""
    value, problems = _parse_layer("project", data)
    if value is None:
        raise ConfigError(CONFLICT, "the settings changed while they were being reset; nothing was changed",
                          problems=problems)
    value.pop("checkout", None)
    value["revision"] += 1
    try:
        _write_private(path, dump_json(value))
    except OSError as error:
        raise ConfigError(
            REFUSED, f"the settings file cannot be written ({error.strerror or type(error).__name__})"
        ) from None


def reset_layer(
    *,
    layer: str = "user",
    confirm: str | None = None,
    project: Path,
    home: Path | None = None,
    runner: proc.Runner = proc.run,
    plugin_root: Path | None = None,
) -> dict[str, Any]:
    """Remove every override of one layer: a preview first, the removal with the token of that preview.

    The token is the start of the SHA-256 of the layer's file. It is
    conflict detection, not a secret: it proves which content is removed (a
    layer that changed since the preview refuses it), not who asks; whoever
    can read the file can compute it. A damaged file, a file that names
    another project and an override the project's change of identity left
    behind are reset the same way. Only the one file of the one layer is
    removed: no run, no schedule and not the other layer. Without a file
    nothing is created, with or without a token.
    """
    if confirm is not None and not (isinstance(confirm, str) and _TOKEN.match(confirm)):
        raise ConfigError(CONFLICT, "not a confirmation token; nothing was removed. Run the reset without "
                                    "--confirm to see the preview and its token")

    def check(write: _Write) -> Layer:
        found = write.layer
        if found.digest is None and found.blocking:
            raise ConfigError(
                UNREADABLE, f"the {layer} layer cannot be read, and is not removed by this command: "
                + (found.remedy or _by_hand_remedy(write.path)), problems=list(found.problems),
            )
        if confirm is not None and found.digest is None:
            raise ConfigError(CONFLICT, f"the {layer} layer has no file (any more); nothing was removed")
        if confirm is not None and found.digest[:16] != confirm:
            raise ConfigError(
                CONFLICT,
                f"the {layer} layer changed since the preview, or the token is not its token; nothing was removed. "
                "Run the reset without --confirm to see it again",
            )
        return found

    seen = _peek(layer, Path(project), home, runner, plugin_root)
    found = check(seen)
    again = found.status in ("foreign", "orphaned")
    if confirm is None:
        result: dict[str, Any] = {
            "ok": True, "action": "reset-layer", "layer": layer, "path": str(seen.path), "preview": True,
            "removed": False, "detached": _shared(found), "exists": found.digest is not None, "damaged": found.status not in ("ok", "absent"),
            "state": found.status, "settings": dict(found.settings), "problems": list(found.problems),
            "token": found.digest[:16] if found.digest else None, "set_again": again,
        }
        result["command"] = f"config reset --{layer} --confirm {result['token']}" if result["token"] else None
        result["text"] = render_reset(result)
        return result
    with _open_layer(layer, Path(project), home, runner, plugin_root) as write:
        found = check(write)
        data, trouble = _read_file(write.path)
        if trouble is not None or data is None or sha256_bytes(data) != found.digest:
            raise ConfigError(CONFLICT, "the settings changed while they were being removed; nothing was removed")
        detached = _shared(found)
        if detached:
            _detach(write.path, data)
        else:
            _remove(write.path)
        result = {
            "ok": True, "action": "reset-layer", "layer": layer, "path": str(write.path), "preview": False,
            "removed": not detached, "detached": detached, "exists": detached, "damaged": found.status != "ok", "state": found.status,
            "settings": dict(found.settings), "problems": [], "token": None, "command": None,
            "takes_effect": TAKES_EFFECT, "set_again": again,
        }
        result["text"] = render_reset(result)
        return result


# -- the run of this checkout, read for the display ---------------------------------------


def _order_text(policy: Mapping[str, Any]) -> str:
    """The order of the run in words. An automatic run in which every role has a list uses no order of the run."""
    order = " > ".join(policy["models"]["priority"])
    if policy["models"]["mode"] != AUTO:
        return "your order " + order
    return "automatic, by role" if all(policy["roles"].values()) else "automatic order " + order


def review_text(review: Mapping[str, Any]) -> str:
    """The review part of a policy snapshot in one line of the closed vocabulary."""
    bases = set(review["basis"].values())
    if bases <= {"default", "owner"}:
        text = "adaptive by risk (" + "; ".join(f"{name} {' > '.join(review['tiers'][name])}" for name in RISKS) + ")"
        text += ", another model than the author's " + format_value(review["prefer_different"])
    else:
        words = {"reviewer_list": "your list for the Reviewer", "run_order": "your order of the run", "strict": "strict",
                 "fixed": "fixed order", "owner": "your order for the risk", "default": "built-in order for the risk"}
        shown = {name: f"{' > '.join(review['tiers'][name])} ({words[review['basis'][name]]})" for name in RISKS}
        same = len(set(shown.values())) == 1
        text = shown[RISKS[0]] if same else "; ".join(f"{name} {shown[name]}" for name in RISKS)
    text += ", second review of a sensitive change " + format_value(review["second_pass"])
    return text + (
        f", at most {review['max_rounds']} review rounds, minor findings fixed along up to round "
        f"{review['minor_rounds']}, suggestions: {review['suggestions']}, style: {review['style']}"
    )


def expert_text(expert: Mapping[str, Any]) -> str:
    """The expert part of a policy snapshot in one line of the closed vocabulary."""
    text = (f"effort {expert['effort']} (requested), specialization {expert['specialization']}, another model "
            f"{format_value(expert['prefer_different'])}, at most {expert['max_per_dispute']} in a dispute, experiments "
            f"{format_value(expert['experiments'])}")
    return text + (f" (at most {expert['experiment_minutes']} min each)" if expert["experiments"] else "")


def policy_line(policy: Mapping[str, Any]) -> str:
    """One line for a policy snapshot. Every part is of the closed vocabulary."""
    chosen = policy["models"]
    order = " > ".join(chosen["priority"])
    if chosen["mode"] == "strict":
        text = f"strict: {order} only"
    else:
        text = _order_text(policy)
        text += "; return to the preferred model " + format_value(chosen["return_preferred"])
    roles = [f"{role} {' > '.join(found)}" for role, found in policy["roles"].items() if found]
    if roles:
        text += "; roles: " + ", ".join(roles)
    if policy.get("review") is not None:
        text += "; reviews: " + review_text(policy["review"])
    if policy.get("expert") is not None:
        text += "; experts: " + expert_text(policy["expert"])
    recovery = policy["recovery"]
    text += "; automatic recovery " + format_value(recovery["auto"])
    if recovery["auto"]:
        text += f" ({recovery_text(recovery)})"
    return text


def workflow_text(workflow: Mapping[str, Any]) -> str:
    """How a run updates its phase branches and tries a technical fault again, in words."""
    text = "off" if not workflow["auto_update"] else (
        f"on, by {workflow['update_method']}, {workflow['max_updates']} in a row before an expert looks")
    again = "off" if not workflow["auto_recover"] else f"on, {workflow['max_recoveries']} attempts in a row"
    return f"automatic update of a phase branch {text}; technical recovery {again}"


def recovery_text(recovery: Mapping[str, Any]) -> str:
    """When a usage limit without a reset time is tried again, and the margin after a recorded one."""
    if models.fixed_rule(recovery):
        text = f"{recovery['max_attempts']} attempts, {recovery['cooldown_minutes']} min apart"
    else:
        text = (
            f"with no reset time after {', '.join(map(str, recovery['intervals']))} min, then every "
            f"{recovery['long_interval_minutes']} min for at most {recovery['max_wait_days']} days"
        )
    margin = recovery["reset_margin_minutes"]
    return text + (f"; {margin} min after a recorded reset" if margin else "")


def _loop_text(limits: Mapping[str, Any]) -> str:
    return ", ".join(f"{name.replace('_', ' ')} {limits[name]}" for name in LOOP_DEFAULTS)


def _policy_parts(policy: Mapping[str, Any]) -> dict[str, tuple[Any, str]]:
    """The parts of a policy snapshot, each as the value that is compared and the words that show it."""
    chosen, recovery, reports, review = policy["models"], policy["recovery"], policy["reports"], policy["review"]
    if chosen["mode"] == "strict":
        text = f"strict: {' > '.join(chosen['priority'])} only"
    else:
        text = _order_text(policy)
    text += "; return to the preferred model " + format_value(chosen["return_preferred"])
    roles = [f"{role} {' > '.join(found)}" for role, found in policy["roles"].items() if found]
    return {
        "models": (chosen, text),
        "roles": (policy["roles"], ", ".join(roles) if roles else "every role uses the order of the run"),
        "recovery": (recovery, f"automatic {format_value(recovery['auto'])}; {recovery_text(recovery)}"),
        "reports": (reports, f"detail {reports['detail']}; model switches "
                             f"{format_value(reports['model_switches'])}; recovery time "
                             f"{format_value(reports['recovery_time'])}"),
        "reviews": (review, review_text(review) if review is not None
                    else "as before 0.4.0: the Reviewer's order, one review a round, no limit of rounds of its own"),
        "experts": (policy.get("expert"), expert_text(policy["expert"]) if policy.get("expert") is not None
                    else "as before 0.5.0: one expert, a second one only when the first could not decide"),
    }


def _differences(state: Mapping[str, Any], resolved: Resolved) -> list[dict[str, str]]:
    """Every setting the run took at its start that a new run would get differently.

    Only what differs is listed, so no two lines say the same. A part of the
    run that is missing or not of the closed vocabulary is named as such
    and never printed.
    """
    found: list[dict[str, str]] = []

    def add(setting: str, this_run: tuple[Any, str] | None, next_run: tuple[Any, str]) -> None:
        if this_run is None:
            found.append({"setting": setting, "this_run": "cannot be shown; see /gvidanto:status",
                          "next_run": next_run[1]})
        elif this_run[0] != next_run[0]:
            found.append({"setting": setting, "this_run": this_run[1], "next_run": next_run[1]})

    upcoming = _policy_parts(resolved.policy())
    policy = state.get("policy")
    if policy is None:
        found.append({
            "setting": "model policy", "this_run": "started before 0.3.0: no model policy, manual recovery",
            "next_run": policy_line(resolved.policy()),
        })
    elif models.policy_problems(policy):
        found.append({"setting": "model policy", "this_run": "cannot be shown; see /gvidanto:status",
                      "next_run": policy_line(resolved.policy())})
    else:
        current = _policy_parts(policy)
        for name in upcoming:
            add(name, current[name], upcoming[name])
    request = state.get("request") if isinstance(state.get("request"), dict) else {}
    method = request.get("merge_method", "?")
    add("merge method", (method or AUTO, method or AUTO) if method is None or method in MERGE_METHODS else None,
        (resolved.values["workflow.merge_method"],) * 2)
    checks = request.get("target_checks")
    add("target checks", (checks, checks) if checks in TARGET_CHECKS else None,
        (resolved.target_checks(),) * 2)
    if "workflow" in state:
        updates = state["workflow"]
        if updates is None:  # started by an earlier version: neither happens by itself
            updates = {**WORKFLOW_DEFAULTS, "auto_update": False, "auto_recover": False}
        add("updates", None if workflow_problems(updates) else (dict(updates), workflow_text(updates)),
            (resolved.workflow(), workflow_text(resolved.workflow())))
    limits = state.get("loop_limits")
    good = isinstance(limits, dict) and set(limits) == set(LOOP_DEFAULTS) and all(
        isinstance(limits[name], int) and not isinstance(limits[name], bool)
        and LOOP_BOUNDS[name][0] <= limits[name] <= LOOP_BOUNDS[name][1] for name in LOOP_DEFAULTS
    )
    add("loop protection", (dict(limits), _loop_text(limits)) if good else None,
        (resolved.loop(), _loop_text(resolved.loop())))
    return found


def _sources(store: Any, active: str) -> dict[str, str] | None:
    """Which settings of the run were not built in, as the journal of its start names them; ``None`` when unknown."""
    try:
        event = next((item for item in store.events(active) if item.get("event") == "policy_recorded"), None)
    except (GvidantoError, OSError):
        return None
    origins = event.get("origins") if event is not None else None
    if not isinstance(origins, dict):
        return None
    return {key: origins[key] for key in KEYS if origins.get(key) in ("user", "project", "run")}


def run_view(project: Path, resolved: Resolved, *, clock: Clock = utc_now) -> dict[str, Any]:
    """What the active run of this checkout uses, beside what a new run would get. Never fails, reads only."""
    root = Path(project) / ".gvidanto"
    view: dict[str, Any] = {"visible": False, "note": "no run visible in this checkout"}
    try:
        if not root.is_dir():
            return view
        from gvidanto.store import LocalStore

        store = LocalStore(root, clock)
        active = store.read_only_index()["active"]
        if active is None:
            view["note"] = "no active run in this checkout"
            return view
        state = store.read_only_load(active)
    except GvidantoError as error:
        view["note"] = f"the run of this checkout cannot be read ({error.code}); see /gvidanto:status"
        return view
    except Exception as error:  # noqa: BLE001 - the display never fails because of a run
        view["note"] = f"the run of this checkout cannot be read ({type(error).__name__}); see /gvidanto:status"
        return view
    view = {"visible": True, "note": None, "sources": _sources(store, active)}
    view["differences"] = _differences(state, resolved)
    view["differs"] = bool(view["differences"])
    now = clock()
    grant = next(
        (item for item in reversed(state.get("grants") or [])
         if isinstance(item, dict) and item.get("kind") == "background"),
        None,
    )
    decision = grant.get("decision") if grant else None
    expires = grant.get("expires_at") if grant else None
    expires = expires if is_time(expires) else None
    if decision == "granted":
        if expires is None:
            text = "granted, with no end recorded"
        elif parse_time(now) < parse_time(expires):
            text = f"granted until {expires}"
        else:
            text = f"expired at {expires}"
    elif decision is None:
        text = "not decided"
    else:
        text = "refused"
    view["background"] = {"decision": decision if decision in ("granted", "refused") else None,
                          "expires_at": expires, "text": text}
    wakeups = state.get("wakeups") if isinstance(state.get("wakeups"), dict) else {}
    observed = wakeups.get("observed")
    observed = observed if isinstance(observed, int) and not isinstance(observed, bool) and observed >= 0 else 0
    last = wakeups.get("last_at") if is_time(wakeups.get("last_at")) else None
    view["wakeups"] = {"observed": observed, "last_at": last}
    return view


# -- display ---------------------------------------------------------------------------------


def _tag(resolved: Resolved, *keys: str) -> str:
    found = list(dict.fromkeys(resolved.origins[key] for key in keys))
    return "[" + "/".join(found) + "]"


def _group_lines(resolved: Resolved) -> list[str]:
    values = resolved.values
    mode = values["models.mode"]
    order = " > ".join(values["models.priority"])
    if mode == "strict":
        head = f"strict: {order} only, never another model {_tag(resolved, 'models.mode')}"
    else:
        head = ("automatic: every role has an order of its own" if mode == AUTO else "your order " + order)
        head += " " + _tag(resolved, "models.mode")
        head += "; return to the preferred model: " + format_value(values["models.return_preferred"])
        head += " " + _tag(resolved, "models.return_preferred")
    lines = ["Models           " + head]
    for key in ROLE_KEYS:
        if values[key] is not None:
            note = " (ignored: strict overrides role lists)" if mode == "strict" else ""
            lines.append(f"                 {key}: {' > '.join(values[key])} {_tag(resolved, key)}{note}")
    recovery = "automatic after a usage limit: " + format_value(values["recovery.auto"])
    recovery += " " + _tag(resolved, "recovery.auto")
    fixed = resolved.fixed_recovery()
    for key, label in (
        ("recovery.intervals", "minutes between tries"), ("recovery.long_interval_minutes", "then every, in minutes"),
        ("recovery.max_wait_days", "at most, in days"), ("recovery.reset_margin_minutes", "minutes after a reset"),
        ("recovery.max_attempts", "attempts"), ("recovery.cooldown_minutes", "minutes apart"),
    ):
        if resolved.origins[key] != "default":
            unused = key in INTERVAL_KEYS and fixed or key in FIXED_KEYS and not fixed
            recovery += f"; {label}: {format_value(values[key])} {_tag(resolved, key)}"
            recovery += " (without effect)" if unused else ""
    lines.append("Recovery         " + recovery)
    lines.append(
        "Workflow         merge method: " + values["workflow.merge_method"] + " "
        + _tag(resolved, "workflow.merge_method") + "; target checks: " + values["workflow.target_checks"] + " "
        + _tag(resolved, "workflow.target_checks")
    )
    keys = [f"workflow.{name}" for name in WORKFLOW_DEFAULTS]
    lines.append("Updates          " + workflow_text(resolved.workflow()) + " " + _tag(resolved, *keys))
    limits = [f"limits.{name}" for name in LOOP_DEFAULTS]
    lines.append(
        "Loop protection  " + ", ".join(f"{key.split('.')[1].replace('_', ' ')} {values[key]}" for key in limits)
        + " " + _tag(resolved, *limits)
    )
    lines += _review_lines(resolved)
    if any(resolved.origins[key] != "default" for key in EXPERT_KEYS):  # else the Advanced list shows them
        lines.append("Experts          " + "; ".join(
            f"{key.split('.')[1].replace('_', ' ')}: {format_value(values[key])} {_tag(resolved, key)}"
            for key in EXPERT_KEYS
        ))
    reports = "detail: " + values["reports.detail"] + " " + _tag(resolved, "reports.detail")
    for key, label in (("reports.model_switches", "model switches"), ("reports.recovery_time", "recovery time")):
        if resolved.origins[key] != "default":
            reports += f"; {label}: {format_value(values[key])} {_tag(resolved, key)}"
    if resolved.origins["reports.timezone"] != "default":
        reports += f"; times: {values['reports.timezone']} {_tag(resolved, 'reports.timezone')}"
    lines.append("Reports          " + reports)
    lines.append(
        f"History          a finished run is kept {values['history.retention_days']} days "
        f"{_tag(resolved, 'history.retention_days')}; detail: {values['history.detail']} "
        f"{_tag(resolved, 'history.detail')}"
    )
    return lines


def _review_lines(resolved: Resolved) -> list[str]:
    values, orders = resolved.values, resolved.tier_orders()
    adaptive = values["review.routing"] == "adaptive"
    head = "adaptive: the order follows the risk of the change" if adaptive else "fixed: the Reviewer's order"
    lines = [
        f"Reviews          {head} {_tag(resolved, 'review.routing')}; another model than the author's: "
        f"{format_value(values['review.prefer_different'])} {_tag(resolved, 'review.prefer_different')}; second "
        f"review of a sensitive change: {format_value(values['review.second_pass'])} "
        f"{_tag(resolved, 'review.second_pass')}"
    ]
    why = {"reviewer_list": "from roles.reviewer, which the risk does not reorder",
           "run_order": "from models.priority, which the risk does not reorder", "strict": "strict",
           "fixed": "fixed routing"}
    if len({(tuple(order), basis) for order, basis in orders.values()}) == 1 and next(iter(orders.values()))[1] in why:
        order, basis = next(iter(orders.values()))
        lines.append(f"                 every risk: {' > '.join(order)} ({why[basis]})")
    else:
        for name, (order, basis) in orders.items():
            note = f"({why[basis]})" if basis in why else _tag(resolved, TIER_KEYS[name])
            lines.append(f"                 {name}: {' > '.join(order)} {note}")
    lines.append(
        f"                 at most {values[MAX_ROUNDS]} completed review rounds a phase {_tag(resolved, MAX_ROUNDS)}; "
        f"minor findings go along with a fix up to round {values['review.minor_rounds']} "
        f"{_tag(resolved, 'review.minor_rounds')}; suggestions: {values['review.suggestions']} "
        f"{_tag(resolved, 'review.suggestions')}; style: {values['review.style']} {_tag(resolved, 'review.style')}"
    )
    lines += [f"                 note: {item}" for item in coherence(values, resolved.origins)]
    return lines


def _layer_line(layer: Layer) -> str:
    if layer.status == "unavailable":
        return f"  {layer.name}: {layer.note}"
    state = {
        "absent": "not created yet", "ok": f"{len(layer.settings)} setting(s)",
        "unreadable": "NOT READABLE", "foreign": "NOT APPLIED: stored for another project",
        "orphaned": "NOT APPLIED: saved under an earlier identity of this project",
    }[layer.status]
    return f"  {layer.name}: {layer.path if layer.path is not None else layer.note} ({state})"


def _run_lines(view: Mapping[str, Any]) -> list[str]:
    if not view["visible"]:
        return ["Active run: " + str(view["note"])]
    lines: list[str] = []
    if view["sources"] is not None:
        words = {"run": "the options of its start", "project": "your project override", "user": "your preference"}
        given = [f"{word}: {', '.join(keys)}" for origin, word in words.items()
                 if (keys := [key for key in KEYS if view["sources"].get(key) == origin])]
        lines.append("Active run - where its settings came from: " + "; ".join([*given, "everything else is built in"
                                                                                if given else "all are built in"]))
    if view["differs"]:
        lines.append("Active run - it keeps what it started with; a new run would differ in:")
        for item in view["differences"]:
            lines += [f"  {item['setting']} - this run: {item['this_run']}",
                      f"  {' ' * len(item['setting'])} - next run: {item['next_run']}"]
    else:
        lines.append("Active run: it uses what a new run would get.")
    wakeups = view["wakeups"]
    seen = f"{wakeups['observed']}" + (f" (last at {wakeups['last_at']})" if wakeups["last_at"] else "")
    lines.append(
        "  background authorisation of this run: " + view["background"]["text"]
        + "; observed wake-ups: " + seen + " (what was observed, not a schedule)"
    )
    return lines


def render_show(found: Mapping[str, Any], *, menu: bool) -> str:
    resolved: Resolved = found["resolved"]
    lines = [
        "Gvidanto settings - what the next run of this project would use",
        "(in brackets where a value comes from. The first of these that sets it decides: run = an option of the start,",
        " project = your override here, user = your preference for every project, default = built in)",
        "",
        *_group_lines(resolved),
        "",
        _ORDER_NOTE,
        _REVIEW_NOTE,
    ]
    if resolved.problems:
        lines += ["", "PROBLEMS - a new run is refused until they are solved:"]
        lines += [f"  - {problem}" for problem in resolved.problems]
        lines += ["  What to do: " + remedy for remedy in remedies(resolved.layers)]
    lines += ["", *_run_lines(found["run"])]
    if menu:
        lines += ["", "Menu - /gvidanto:config N [VALUE]; add --project to keep the choice for this project only"]
        lines += [f"  {number}  {title:<40}{hint}" for number, (title, _, _, hint) in MENU.items()]
        lines.append("  Advanced holds: " + ADVANCED_SUMMARY)
    lines += ["", "Files (private to you, outside the project):"]
    lines += [_layer_line(resolved.layers[name]) for name in LAYERS]
    lines += [_NEXT_RUN_NOTE, _RIGHTS_NOTE, _SCHEDULE_NOTE, "Diagnostics (read-only): /gvidanto:doctor"]
    return "\n".join(lines) + "\n"


def show(
    project: Path,
    *,
    home: Path | None = None,
    runner: proc.Runner = proc.run,
    plugin_root: Path | None = None,
    clock: Clock = utc_now,
    menu: bool = False,
) -> dict[str, Any]:
    """The effective settings with their origins, the layers, and the active run. Reads only."""
    resolved = resolve(Path(project), home=home, runner=runner, plugin_root=plugin_root, tolerant=True)
    view = run_view(Path(project), resolved, clock=clock)
    result: dict[str, Any] = {
        "ok": True, "action": "show", "settings": resolved.to_dict(),
        "layers": {name: resolved.layers[name].to_dict() for name in LAYERS},
        "problems": list(resolved.problems), "run": view, "takes_effect": TAKES_EFFECT,
        "builtin_priority": list(models.BUILTIN_PRIORITY),
    }
    if menu:
        result["menu"] = [
            {"number": number, "title": title, "key": key, "value": fixed, "hint": hint}
            for number, (title, key, fixed, hint) in MENU.items()
        ]
        result["advanced"] = list(ADVANCED_KEYS)
    result["text"] = render_show({"resolved": resolved, "run": view}, menu=menu)
    return result


def diff(
    project: Path, *, home: Path | None = None, runner: proc.Runner = proc.run, plugin_root: Path | None = None
) -> dict[str, Any]:
    """Only what differs from the built-in defaults, layer by layer. Reads only."""
    resolved = resolve(Path(project), home=home, runner=runner, plugin_root=plugin_root, tolerant=True)
    layers: dict[str, dict[str, Any]] = {}
    lines = ["Gvidanto settings that differ from the built-in defaults"]
    for name in LAYERS:
        layer = resolved.layers[name]
        differing = {key: layer.settings[key] for key in KEYS
                     if key in layer.settings and layer.settings[key] != DEFAULTS[key]}
        same = [key for key in KEYS if key in layer.settings and key not in differing]
        layers[name] = {"status": layer.status, "differs": differing, "same_as_default": same}
        lines.append(f"{name} layer" + (f" ({layer.note})" if layer.note else "") + ":")
        if layer.blocking:
            lines += [f"  - {problem}" for problem in layer.problems]
        elif not differing and not same:
            lines.append("  nothing")
        for key, value in differing.items():
            lines.append(f"  {key} = {format_value(value)}   (default: {format_value(DEFAULTS[key])})")
        for key in same:
            lines.append(f"  {key} = {format_value(layer.settings[key])}   (equals the default; still decides the key)")
    # A role without a list beside an order of the owner inherits it: that is no setting of its own.
    effective = {key: resolved.values[key] for key in KEYS
                 if resolved.values[key] != DEFAULTS[key] and not (key in ROLE_KEYS and resolved.values[key] is None)}
    lines.append("In effect for the next run: " + (
        ", ".join(f"{key} = {format_value(value)}" for key, value in effective.items()) or "the defaults"
    ))
    return {"ok": True, "action": "diff", "layers": layers, "effective": effective,
            "problems": list(resolved.problems), "text": "\n".join(lines) + "\n"}


def validate(
    project: Path, *, home: Path | None = None, runner: proc.Runner = proc.run, plugin_root: Path | None = None
) -> dict[str, Any]:
    """Check both layer files. ``ok`` is false when one cannot be read or is not valid. Reads only."""
    layers, _ = read_layers(Path(project), home=home, runner=runner, plugin_root=plugin_root)
    problems = [problem for name in LAYERS for problem in layers[name].problems]
    lines = ["Gvidanto settings check"]
    words = {"absent": "no file: the layer is empty", "ok": "valid", "unreadable": "NOT VALID",
             "foreign": "NOT APPLIED", "orphaned": "NOT APPLIED"}
    for name in LAYERS:
        layer = layers[name]
        lines.append(f"  {name}: " + (layer.note if layer.status == "unavailable" else words[layer.status]))
        lines += [f"    - {problem}" for problem in layer.problems]
        if layer.blocking:
            lines.append("    What to do: " + (layer.remedy or _reset_remedy(name)))
    notes: list[str] = []
    if not problems:
        resolved = resolve(Path(project), home=home, runner=runner, plugin_root=plugin_root, tolerant=True)
        notes = coherence(resolved.values, resolved.origins)
        lines += [f"  note: {item}" for item in notes]
    lines.append("Result: " + ("valid" if not problems else "not valid; a new run is refused until this is solved"))
    return {"ok": not problems, "action": "validate", "layers": {name: layers[name].to_dict() for name in LAYERS},
            "problems": problems, "notes": notes, "text": "\n".join(lines) + "\n"}


def advanced(
    project: Path, *, home: Path | None = None, runner: proc.Runner = proc.run, plugin_root: Path | None = None
) -> dict[str, Any]:
    """The settings of the Advanced menu entry with their values and what each accepts. Reads only."""
    resolved = resolve(Path(project), home=home, runner=runner, plugin_root=plugin_root, tolerant=True)
    entries = [
        {"key": key, "value": resolved.values[key], "origin": resolved.origins[key], "expected": expected(key)}
        for key in ADVANCED_KEYS
    ]
    lines = ["Advanced settings - /gvidanto:config set KEY VALUE [--project]"]
    lines += [
        f"  {item['key']:<28}{format_value(item['value'])} [{item['origin']}]   accepts {item['expected']}"
        for item in entries
    ]
    lines += [
        "With an order of your own (models.priority) a role without a list inherits it. " + _MANAGER_NOTE + ".",
        *(f"Note: {item}" for item in coherence(resolved.values, resolved.origins)),
        _REVIEW_NOTE, _EXPERT_NOTE, _NEXT_RUN_NOTE,
    ]
    return {"ok": True, "action": "advanced", "settings": entries, "text": "\n".join(lines) + "\n"}


def resettable(
    project: Path, *, home: Path | None = None, runner: proc.Runner = proc.run, plugin_root: Path | None = None
) -> dict[str, Any]:
    """What each layer overrides, with the commands that remove it. Reads only."""
    layers, _ = read_layers(Path(project), home=home, runner=runner, plugin_root=plugin_root)
    lines = ["What can be reset (a reset removes your override; the layer below decides again)"]
    for name in LAYERS:
        layer = layers[name]
        if layer.status == "unavailable":
            lines.append(f"  {name}: {layer.note}")
            continue
        if layer.blocking:
            lines.append(f"  {name}: cannot be used as it is. " + (layer.remedy or _reset_remedy(name)))
            continue
        if not layer.settings:
            lines.append(f"  {name}: nothing is set")
            continue
        lines.append(f"  {name}: " + ", ".join(f"{key} = {format_value(value)}" for key, value in layer.settings.items()))
        lines.append(f"    one key: config reset KEY --{name}; the whole layer: config reset --{name}")
    lines.append("A reset never removes a run, a schedule or the other layer.")
    return {"ok": True, "action": "resettable", "layers": {name: layers[name].to_dict() for name in LAYERS},
            "text": "\n".join(lines) + "\n"}


def render_change(result: Mapping[str, Any]) -> str:
    scope = "your preference for every project" if result["layer"] == "user" else "this project only"
    lines: list[str] = []
    if not result["changes"]:
        lines.append(f"Nothing changed: the {result['layer']} layer already says that.")
    for item in result["changes"]:
        lines.append(f"{item['key']}: {format_value(item['old'])} -> {format_value(item['new'])}")
    lines.append(f"Scope: {result['layer']} layer ({scope})")
    lines.append(f"Takes effect: {result['takes_effect']}. An active run keeps what it started with.")
    lines += [f"Note: {warning}" for warning in result["warnings"]]
    return "\n".join(lines) + "\n"


def render_reset(result: Mapping[str, Any]) -> str:
    name = result["layer"]
    again = (
        f" The override is gone: set it again for the project as it is now (config set KEY VALUE --{name})."
        if result.get("set_again") else ""
    )
    if result.get("detached") and not result["preview"]:
        return (
            f"This checkout no longer refers to the override {result['path']}. The file stays with its settings for "
            "other clones of the repository it was saved for. Takes effect: next run. No run, no schedule and not "
            f"the other layer was touched. Set the override again for the project as it is now (config set KEY VALUE "
            f"--{name}).\n"
        )
    if result["removed"]:
        return (
            f"Removed the {name} layer ({result['path']}). Takes effect: next run. "
            "No run, no schedule and not the other layer was touched." + again + "\n"
        )
    if not result["exists"]:
        return f"The {name} layer has no file: there is nothing to reset.\n"
    lines = [f"Preview - resetting the {name} layer would remove {result['path']}:"]
    if result.get("detached"):
        lines = [
            f"Preview - the override {result['path']} was saved for a repository this checkout no longer names. Other "
            "clones of that repository may use it, so its settings stay; the reset only ends the reference of this "
            "checkout to it:"
        ]
    if result["damaged"]:
        lines.append("  the file is not applied as it is, and its content is not listed:")
        lines += [f"  - {problem}" for problem in result["problems"]]
    lines += [f"  {key} = {format_value(value)}" for key, value in result["settings"].items()]
    lines += [
        "Nothing was removed. No run, no schedule and not the other layer would be touched.",
        f"To {'reset' if result.get('detached') else 'remove'} it, the owner confirms with: {result['command']}",
    ]
    if result.get("set_again"):
        lines.append("Afterwards the override is set again for the project as it is now.")
    return "\n".join(lines) + "\n"


__all__ = [
    "ADVANCED_KEYS", "ConfigError", "DEFAULTS", "EXPERT_KEYS", "KEYS", "LAYERS", "Layer", "MENU", "REVIEW_KEYS",
    "Resolved", "SCHEMA", "SPEC", "TIER_KEYS", "builtin", "coherence", "without_effect", "review_text",
    "advanced", "diff", "expected", "format_value", "home", "parse_value", "policy_line", "project_file",
    "project_identity", "read_layers", "reset_key", "reset_layer", "resettable", "resolve", "run_view", "set_value",
    "show", "validate",
]
