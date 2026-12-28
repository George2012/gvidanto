"""The fallback installation: the plugin's sources inside one project (R-COMPAT-2, P4-AC1).

Where the plugin system is not used (or cannot be), the same sources can be
installed into a project, where Claude Code loads the project's own skills
and agents:

``.claude/gvidanto/``
    The control module, with the files the package holds (the manifest, the
    module, the launcher, the skills, the agents, the template, the README
    and the licence). This is the explicit module location: every installed
    skill starts ``"${CLAUDE_PROJECT_DIR}/.claude/gvidanto/scripts/gvidanto.py"``.
    The plugin's ``hooks/`` directory is left out: Claude Code loads hooks
    from an installed plugin, not from this copy, so the file would sit
    there without effect. A fallback has no hooks; the diagnostics say so,
    and a usage limit is recorded by hand. An installation that an earlier
    run of this command made with the file loses it on the next run.
``.claude/gvidanto/fallback.json``
    The record of the installation: every file with its SHA-256 and the
    directories that the installation created. Nothing else writes it.
``.claude/skills/gvidanto-<name>/SKILL.md``
    Each skill, named ``gvidanto-<name>``: the command ``/gvidanto-<name>``
    matches the plugin's ``/gvidanto:<name>``.
``.claude/agents/gvidanto-<role>.md``
    Each role, named ``gvidanto-<role>``, which the module already names as
    the fallback of ``gvidanto:<role>``.

In a Git checkout of the plugin the files come from the commit ``HEAD``
names, as for the package: untracked, ignored and changed files are never
installed, and the changed and new ones are named (D-083).

The installation refuses to overwrite a file it did not write, and refuses
while the plugin is enabled for the project in a settings file it can read,
because two copies are never enabled at once. The removal deletes exactly
what the record names, refuses when one of those files was changed or when a
file it does not know lies in its directories, and leaves the project as it
was before the installation. Neither touches the run state in
``.gvidanto/``, Git or any setting.

Both change the files as a whole (:mod:`gvidanto.transaction`): a failure is
rolled back, and what a process that died left behind is finished or rolled
back by the next command. Git may rewrite the line ends of the installed
text files when the project commits them (``core.autocrlf``); a file that
differs in nothing else counts as unchanged.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from gvidanto import __version__, package, paths, proc, transaction
from gvidanto.errors import GvidantoError

#: The module copy inside the project, as a path relative to the project with ``/``.
MODULE_DIR = paths.FALLBACK_MODULE_DIR.as_posix()
#: The record of the installation, relative to the project.
RECORD = paths.FALLBACK_RECORD.as_posix()
SKILLS_DIR = ".claude/skills"
AGENTS_DIR = ".claude/agents"
#: The prefix of the installed skill and agent names: ``/gvidanto-start``, ``gvidanto-planner``.
PREFIX = "gvidanto-"
#: How an installed skill starts the module.
MODULE_ROOT = "${CLAUDE_PROJECT_DIR}/" + MODULE_DIR
#: The name the plugin has for itself in ``enabledPlugins`` (``gvidanto@<marketplace>``).
PLUGIN_NAME = "gvidanto"

_SCHEMA = 1
#: The directory of the plugin that the fallback does not install.
HOOKS_DIR = "hooks"
_PLUGIN_ROOT = "${CLAUDE_PLUGIN_ROOT}"
_NAMESPACED = re.compile(r"\bgvidanto:(?=[a-z<])")
_NAME_LINE = re.compile(r"^name: *([a-z0-9-]+) *$", re.MULTILINE)
#: Files Python may leave next to the module copy; they are removed with it.
_CACHE_PARTS = ("__pycache__",)


class FallbackRefused(GvidantoError):
    """The fallback was not installed or removed; nothing was changed."""

    code = "FALLBACK_REFUSED"

    def __init__(self, message: str, *, problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.problems = list(problems or [])


@dataclass
class Outcome:
    """What an installation or a removal did."""

    action: str
    project: Path
    written: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    agents: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: Where an installation took the plugin's files from: a commit, or the files on disk.
    source: str | None = None
    #: Packaged paths of the plugin's checkout that differ from that commit (not installed).
    uncommitted: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "action": self.action,
            "project": str(self.project),
            "module": MODULE_DIR,
            "launcher": f'python3 "{MODULE_ROOT}/scripts/gvidanto.py"',
            "written": list(self.written),
            "removed": list(self.removed),
            "skills": list(self.skills),
            "agents": list(self.agents),
            "notes": list(self.notes),
            "source": self.source,
            "uncommitted": list(self.uncommitted),
        }


_sha = transaction.sha


def skill_text(text: str, name: str) -> str:
    """A skill of the plugin as the fallback installs it.

    The name gets the prefix, the module is started from its explicit
    location in the project, and the plugin's namespaced names
    (``/gvidanto:resume``, ``gvidanto:expert``) become the installed ones.
    """
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        raise FallbackRefused(f"the skill {name} has no frontmatter; nothing was installed")
    head, body = text[4:].split("\n---\n", 1)
    head, count = _NAME_LINE.subn(f"name: {PREFIX}{name}", head, count=1)
    if count != 1:
        raise FallbackRefused(f"the skill {name} has no name line; nothing was installed")
    note = (
        f"> Installed by `gvidanto install-fallback` (Gvidanto {__version__}) into this project. Here the "
        f"commands are `/{PREFIX}<name>` and the agents `{PREFIX}<role>`: where the module names "
        "`/gvidanto:<name>` or `gvidanto:<role>`, use those."
    )
    rest = _NAMESPACED.sub(PREFIX, body).replace(_PLUGIN_ROOT, MODULE_ROOT)
    head = _NAMESPACED.sub(PREFIX, head).replace(_PLUGIN_ROOT, MODULE_ROOT)
    return f"---\n{head}\n---\n\n{note}\n{rest}"


def agent_text(text: str, name: str) -> str:
    """A role definition of the plugin as the fallback installs it: only its name changes."""
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        raise FallbackRefused(f"the agent {name} has no frontmatter; nothing was installed")
    head, body = text[4:].split("\n---\n", 1)
    head, count = _NAME_LINE.subn(f"name: {PREFIX}{name}", head, count=1)
    if count != 1:
        raise FallbackRefused(f"the agent {name} has no name line; nothing was installed")
    return f"---\n{head}\n---\n{body}"


def plugin_sources(root: Path, *, runner: proc.Runner = proc.run) -> tuple[dict[str, bytes], str | None, list[str]]:
    """The files of the plugin at ``root`` as the package holds them, the commit, and what is left out.

    In a Git checkout the files come from the commit ``HEAD`` names, as for
    ``package``: a file that is untracked, ignored or changed in the work
    tree is never installed (review round 2 of P4, N2); the changed and new
    ones are named. Outside Git (an unpacked package) the files on disk are
    used.
    """
    found = package._from_git(root, runner)
    if found is not None:
        return found
    return package._from_disk(root), None, []


def planned_files(root: Path, *, runner: proc.Runner = proc.run) -> dict[str, bytes]:
    """Every file the fallback writes, relative to the project, from the plugin at ``root``."""
    return _planned(plugin_sources(root, runner=runner)[0])


def _planned(sources: Mapping[str, bytes]) -> dict[str, bytes]:
    for needed in (paths.MANIFEST_RELATIVE.as_posix(), "scripts/gvidanto.py", "gvidanto/cli.py"):
        if needed not in sources:
            raise FallbackRefused(f"the plugin is incomplete: {needed} is missing; nothing was installed")
    # Without the hooks: they work only in an installed plugin (see the module's description).
    files = {f"{MODULE_DIR}/{name}": data for name, data in sources.items()
             if PurePosixPath(name).parts[0] != HOOKS_DIR}
    for name, data in sources.items():
        parts = PurePosixPath(name).parts
        if parts[0] == "skills" and len(parts) >= 3:
            skill = parts[1]
            target = f"{SKILLS_DIR}/{PREFIX}{skill}/" + "/".join(parts[2:])
            if parts[2:] == ("SKILL.md",):
                data = skill_text(data.decode("utf-8"), skill).encode("utf-8")
            files[target] = data
        elif parts[0] == "agents" and len(parts) == 2 and name.endswith(".md"):
            agent = PurePosixPath(name).stem
            files[f"{AGENTS_DIR}/{PREFIX}{agent}.md"] = agent_text(data.decode("utf-8"), agent).encode("utf-8")
    # Known text is written with LF, whatever a checkout of the plugin made of it: the record then names the
    # same bytes on every system.
    return {name: transaction.plain(name, data) for name, data in files.items()}


# -- whether the plugin is enabled as well ------------------------------------------


def config_dir() -> Path:
    """The user's Claude Code configuration directory: ``CLAUDE_CONFIG_DIR``, else ``~/.claude``."""
    given = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(given) if given else Path.home() / ".claude"


def enabled_plugin(project: Path, user_config: Path) -> list[str]:
    """Where the plugin ``gvidanto`` is enabled for ``project``, as far as settings files show it.

    The user settings, then the project's shared settings, then its local
    settings: a later file overrides an earlier one, as in Claude Code. A
    settings file that exists but cannot be read makes the answer unknown,
    which refuses as well. Managed settings, ``--plugin-dir`` and plugins
    added at claude.ai are not visible here.
    """
    sources = (
        (user_config / "settings.json", "user settings"),
        (project / ".claude" / "settings.json", "project settings"),
        (project / ".claude" / "settings.local.json", "local settings"),
    )
    found: dict[str, tuple[bool, str]] = {}
    for path, label in sources:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise FallbackRefused(
                f"the {label} cannot be read, so it is not known whether the plugin is enabled there; "
                "nothing was installed",
                problems=[str(path)],
            ) from None
        plugins = data.get("enabledPlugins") if isinstance(data, dict) else None
        if not isinstance(plugins, dict):
            continue
        for key, value in plugins.items():
            if isinstance(key, str) and key.split("@", 1)[0] == PLUGIN_NAME:
                found[key] = (value is True, f"{label}: {path}")
    return [f"{key} ({where})" for key, (on, where) in sorted(found.items()) if on]


def _session_plugin() -> str | None:
    """The plugin root of the session that runs this command, when it is Gvidanto."""
    given = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if not given:
        return None
    try:
        name = paths.read_manifest(Path(given)).get("name")
    except GvidantoError:
        return None
    return given if name == PLUGIN_NAME else None


# -- the record ---------------------------------------------------------------------


def _read_record(project: Path) -> dict[str, Any] | None:
    path = project / RECORD
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise FallbackRefused("the record of the installation cannot be read; nothing was changed",
                              problems=[RECORD]) from None
    ok = (
        isinstance(data, dict)
        and data.get("schema") == _SCHEMA
        and isinstance(data.get("files"), dict)
        and isinstance(data.get("previous", {}), dict)
        and isinstance(data.get("created_dirs"), list)
        and all(isinstance(k, str) and isinstance(v, str) for k, v in data["files"].items())
        and all(isinstance(k, str) and isinstance(v, str) for k, v in data.get("previous", {}).items())
        and all(isinstance(item, str) for item in data["created_dirs"])
    )
    names = list(data["files"]) + list(data.get("previous", {})) + list(data["created_dirs"]) if ok else []
    if not ok or not all(_own_path(name) for name in names):
        raise FallbackRefused("the record of the installation is not one this command wrote; nothing was changed",
                              problems=[RECORD])
    return data


def _own_path(name: str) -> bool:
    """Whether a recorded path is one the fallback may write: inside its own places, no dot segments."""
    parts = PurePosixPath(name).parts
    if not parts or any(part in ("", ".", "..") for part in parts) or "\\" in name or ":" in name:
        return False
    if name in (".claude", SKILLS_DIR, AGENTS_DIR):
        return True
    return (
        name == MODULE_DIR
        or name.startswith(MODULE_DIR + "/")
        or (name.startswith(SKILLS_DIR + "/" + PREFIX))
        or (name.startswith(AGENTS_DIR + "/" + PREFIX) and len(parts) == 3)
    )


def _record_bytes(record: Mapping[str, Any]) -> bytes:
    return (json.dumps(record, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _content(project: Path, name: str) -> bytes | None:
    path = project / name
    return path.read_bytes() if path.is_file() else None


def recover(project: Path, *, proven: bool = False) -> str | None:
    """Finish an installation or a removal that was interrupted here; what was done, ``None`` for nothing to do."""
    try:
        return transaction.recover(Path(project), allowed=_own_path, tidy=_remove_empty, proven=proven)
    except transaction.TransactionError as error:
        raise FallbackRefused(error.message, problems=error.problems) from None


def unfinished(project: Path) -> transaction.Found | None:
    """The interrupted installation or removal of this project, if any. Reads only."""
    return transaction.find(Path(project), _own_path)


def _change(project: Path, action: str, changes: list[tuple[str, bytes | None, bytes | None]],
            unwanted: set[str], record: Mapping[str, Any] | None) -> list[str]:
    """Make the change as a whole. A file edited since it was compared with the record refuses it."""
    edited = [name for name, old, _ in changes if old is not None and name != RECORD
              and (record is None or not _written(name, old, record))]
    if edited:
        raise FallbackRefused("a file was changed while the command was reading it; nothing was changed",
                              problems=[f"changed: {name}" for name in edited])
    try:
        return transaction.run(project, action, changes, unwanted=unwanted, tidy=_remove_empty)
    except transaction.TransactionError as error:
        raise FallbackRefused(error.message, problems=error.problems) from error


def _ours(project: Path, name: str, record: Mapping[str, Any]) -> bool:
    """Whether the file ``name`` is missing or holds what the installation wrote.

    Known text may have other line ends or a byte order mark by now: Git
    rewrites them in a checkout. Any other difference is somebody's edit.
    """
    path = project / name
    if not path.exists():
        return True
    if not path.is_file():
        return False
    return _written(name, path.read_bytes(), record)


def _written(name: str, data: bytes, record: Mapping[str, Any]) -> bool:
    recorded = {record["files"].get(name), record.get("previous", {}).get(name)}
    return bool(recorded & transaction.forms(name, data))


def _own_trees(record: Mapping[str, Any] | None, planned: Mapping[str, bytes] = {}) -> list[str]:
    """The directories whose whole content belongs to the installation."""
    names = set(planned) | (set(record["files"]) | set(record.get("previous", {})) if record else set())
    trees = {MODULE_DIR}
    for name in names:
        parts = PurePosixPath(name).parts
        if name.startswith(SKILLS_DIR + "/") and len(parts) >= 4:
            trees.add("/".join(parts[:3]))
    return sorted(trees)


def _strangers(project: Path, trees: list[str], known: set[str]) -> list[str]:
    """Files inside the installation's own directories that it does not know (caches aside)."""
    found = []
    for tree in trees:
        base = project / tree
        if not base.is_dir():
            continue
        for folder, subfolders, names in os.walk(base):
            subfolders[:] = sorted(item for item in subfolders if item not in _CACHE_PARTS)
            for item in names:
                relative = Path(folder, item).relative_to(project).as_posix()
                if relative not in known and relative != RECORD:
                    found.append(relative)
    return sorted(found)


# -- install and remove -------------------------------------------------------------


def _check_project(project: Path, root: Path) -> Path:
    project = Path(os.path.abspath(project))
    if not project.is_dir():
        raise FallbackRefused(f"the project directory does not exist: {project}")
    if paths.is_inside(project, root):
        raise FallbackRefused("the project is the plugin's own directory; the fallback goes into another project")
    if paths.is_inside(root, project):
        raise FallbackRefused(
            "the plugin runs from inside this project; run the command from the plugin you want to install, "
            "outside the project"
        )
    for name in (".claude", SKILLS_DIR, AGENTS_DIR):
        path = project / name
        if path.exists() and not path.is_dir():
            raise FallbackRefused(f"{name} in the project is not a directory; nothing was changed")
        if path.is_symlink():
            raise FallbackRefused(f"{name} in the project is a link; nothing was changed")
    return project


def install(project: os.PathLike[str] | str, *, root: Path | None = None,
            user_config: Path | None = None, runner: proc.Runner = proc.run) -> Outcome:
    """Install the fallback into ``project``, or bring an earlier one up to date."""
    source = Path(root) if root is not None else paths.plugin_root()
    target = _check_project(Path(project), source)
    session = _session_plugin()
    if session is not None:
        raise FallbackRefused(
            "this command runs in a Claude Code session that loaded the Gvidanto plugin; two copies are never "
            "enabled at once. Install the fallback where the plugin is not loaded, or keep using the plugin",
        )
    enabled = enabled_plugin(target, user_config if user_config is not None else config_dir())
    if enabled:
        raise FallbackRefused(
            "the Gvidanto plugin is enabled for this project; two copies are never enabled at once. Disable or "
            "uninstall the plugin first (claude plugin disable gvidanto@gvidanto), or keep using it",
            problems=enabled,
        )
    sources, commit, left_out = plugin_sources(source, runner=runner)
    planned = _planned(sources)
    recovered = recover(target)
    record = _read_record(target)
    if record is None:
        taken = [name for name in [MODULE_DIR, *_own_trees(None, planned)] if (target / name).exists()]
        taken += [name for name in planned if (target / name).exists()]
        if taken:
            raise FallbackRefused(
                "files that this command did not write are in the way; nothing was installed",
                problems=sorted(set(taken)),
            )
    else:
        changed = [name for name in sorted(set(record["files"]) | set(record.get("previous", {})))
                   if not _ours(target, name, record)]
        known = set(record["files"]) | set(record.get("previous", {}))
        strangers = _strangers(target, _own_trees(record), known)
        foreign = [name for name in planned if name not in known and (target / name).exists()]
        if changed or strangers or foreign:
            raise FallbackRefused(
                "the installed fallback was changed, or files this command did not write are in the way; "
                "nothing was changed",
                problems=[f"changed: {name}" for name in changed] + [f"not written by Gvidanto: {name}"
                                                                    for name in strangers + foreign],
            )
    previous_files = dict(record["files"]) if record else {}
    created = set(record["created_dirs"]) if record else set()
    wanted_dirs: set[str] = set()
    for name in planned:
        parent = PurePosixPath(name).parent
        while str(parent) not in ("", "."):
            wanted_dirs.add(parent.as_posix())
            parent = parent.parent
    created |= {name for name in wanted_dirs if not (target / name).exists()}
    hashes = {name: _sha(data) for name, data in planned.items()}
    outcome = Outcome("install-fallback", target)
    changes: list[tuple[str, bytes | None, bytes | None]] = []
    for name in sorted(planned):
        found = _content(target, name)
        if found is None or not transaction.same(name, found, planned[name]):
            # A file that differs in its line ends alone is left as Git checked it out.
            changes.append((name, found, planned[name]))
            outcome.written.append(name)
    for name in sorted(set(previous_files) - set(planned)):
        found = _content(target, name)
        if found is not None:
            changes.append((name, found, None))
            outcome.removed.append(name)
    fresh = _record_bytes({"schema": _SCHEMA, "version": __version__, "complete": True, "files": hashes,
                           "previous": {}, "created_dirs": sorted(created & wanted_dirs)})
    known_record = _content(target, RECORD)
    if known_record is None or not transaction.same(RECORD, known_record, fresh):
        changes.append((RECORD, known_record, fresh))
    if changes:
        _change(target, outcome.action, changes, created - wanted_dirs, record)
    outcome.skills = sorted(f"/{PurePosixPath(name).parts[2]}" for name in planned
                            if name.startswith(SKILLS_DIR + "/") and name.endswith("/SKILL.md"))
    outcome.agents = sorted(PurePosixPath(name).stem for name in planned if name.startswith(AGENTS_DIR + "/"))
    outcome.notes = [
        "Start a new Claude Code session in the project to load the skills and agents.",
        "The commands are /gvidanto-<name> and the agents gvidanto-<role>; the module's messages name "
        "/gvidanto:<name>, which means the same command here.",
        "The continuation handler (/gvidanto-continue) refuses in this installation: a wake-up takes its rules "
        "only from an installed plugin, never from the project (R-WAIT-7). Use the plugin for wake-ups.",
        "Never enable the plugin for this project as well. Remove the fallback with uninstall-fallback.",
    ]
    if commit is not None:
        outcome.notes.insert(0, f"Installed from commit {commit} of the plugin's checkout.")
    if left_out:
        shown = ", ".join(left_out[:10]) + (f" and {len(left_out) - 10} more" if len(left_out) > 10 else "")
        outcome.notes.insert(1, f"Not installed (changed or new in the plugin's work tree, not committed): {shown}.")
    if recovered is not None:
        outcome.notes.insert(0, f"Before that, this command {recovered}.")
    outcome.source = f"commit {commit}" if commit is not None else "files on disk (no Git checkout)"
    outcome.uncommitted = list(left_out)
    return outcome


def _remove_cache(cache: Path) -> None:
    """Remove Python's compiled files from a cache folder of the copy, and the folder once it is empty.

    Only ``*.pyc`` and ``*.pyo`` files are removed (review round 3 of P4, F4); a link, a subfolder or any
    other file stays, and so do the folder and the directory that holds it.
    """
    if cache.is_symlink() or not cache.is_dir():
        return
    for item in cache.iterdir():
        if item.is_file() and not item.is_symlink() and item.suffix in (".pyc", ".pyo"):
            item.unlink()
    try:
        cache.rmdir()
    except OSError:
        pass


def _remove_empty(project: Path, names: set[str]) -> list[str]:
    removed = []
    for name in sorted(names, key=lambda item: (-len(PurePosixPath(item).parts), item)):
        path = project / name
        if path.is_dir() and not path.is_symlink():
            for cache in _CACHE_PARTS:
                _remove_cache(path / cache)
            try:
                path.rmdir()
            except OSError:
                continue
            removed.append(name)
    return removed


def uninstall(project: os.PathLike[str] | str, *, root: Path | None = None) -> Outcome:
    """Remove the fallback from ``project``: exactly what its record names, and nothing else."""
    source = Path(root) if root is not None else paths.plugin_root()
    target = Path(os.path.abspath(project))
    if not target.is_dir():
        raise FallbackRefused(f"the project directory does not exist: {target}")
    if paths.is_inside(target, source):
        raise FallbackRefused("the project is the plugin's own directory; it holds no fallback")
    outcome = Outcome("uninstall-fallback", target)
    recovered = recover(target)
    record = _read_record(target)
    if record is None:
        present = [name for name in (MODULE_DIR,) if (target / name).exists()]
        present += sorted(path.relative_to(target).as_posix() for folder in (SKILLS_DIR, AGENTS_DIR)
                          if (target / folder).is_dir() for path in (target / folder).glob(PREFIX + "*"))
        if present:
            raise FallbackRefused(
                "there is no record of an installation by this command; what looks like Gvidanto was not "
                "installed by it and is left alone",
                problems=present,
            )
        outcome.notes.append("The fallback is not installed in this project; nothing was changed." if recovered is None
                             else f"This command {recovered}; the fallback is not installed in this project.")
        return outcome
    known = set(record["files"]) | set(record.get("previous", {}))
    changed = [name for name in sorted(known) if not _ours(target, name, record)]
    strangers = _strangers(target, _own_trees(record), known)
    if changed or strangers:
        raise FallbackRefused(
            "the installed fallback was changed or holds files this command did not write; nothing was removed",
            problems=[f"changed: {name}" for name in changed] + [f"not written by Gvidanto: {name}"
                                                                for name in strangers],
        )
    changes: list[tuple[str, bytes | None, bytes | None]] = [
        (name, found, None) for name in [*sorted(known), RECORD] if (found := _content(target, name)) is not None
    ]
    outcome.removed += [name for name, _, _ in changes]
    trees = set(_own_trees(record))
    dirs = set(record["created_dirs"]) | trees
    for tree in trees:
        base = target / tree
        if base.is_dir():
            for folder, _, _ in os.walk(base):
                dirs.add(Path(folder).relative_to(target).as_posix())
    outcome.removed += _change(target, outcome.action, changes, {name for name in dirs if _own_path(name)}, record)
    outcome.notes = [
        "The run state of Gvidanto in .gvidanto/, its branches and work trees, and every setting are left as "
        "they were.",
    ]
    if recovered is not None:
        outcome.notes.insert(0, f"Before that, this command {recovered}.")
    return outcome


def render(outcome: Outcome) -> str:
    lines = []
    if outcome.action == "install-fallback":
        lines.append(f"Installed the Gvidanto fallback into {outcome.project}")
        lines.append(f"Module: {MODULE_DIR} (launcher {outcome.to_dict()['launcher']})")
        lines.append("Skills: " + ", ".join(outcome.skills))
        lines.append("Agents: " + ", ".join(outcome.agents))
        lines.append(f"Files written: {len(outcome.written)}")
    else:
        lines.append(f"Removed the Gvidanto fallback from {outcome.project}" if outcome.removed
                     else f"Nothing to remove in {outcome.project}")
        lines.append(f"Files and directories removed: {len(outcome.removed)}")
    lines.extend(outcome.notes)
    return "\n".join(lines)


__all__ = ["FallbackRefused", "Outcome", "agent_text", "enabled_plugin", "install", "planned_files",
           "plugin_sources", "recover", "render", "skill_text", "unfinished", "uninstall"]
