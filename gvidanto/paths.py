"""Where the plugin lives and where the user's project lives.

The two are resolved independently. The plugin root comes from the location
of this package; the project comes from an explicit path or the current
directory. Nothing derives the project from the plugin location, so the
plugin cannot mistake its own repository for the target project.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from gvidanto.errors import ProjectError

MANIFEST_RELATIVE = Path(".claude-plugin") / "plugin.json"
STATE_BRANCH_PREFIX = "claude/gvidanto-state/"
FALLBACK_MODULE_DIR = Path(".claude") / "gvidanto"
#: The record that ``install-fallback`` writes into the module copy it installs.
FALLBACK_RECORD_NAME = "fallback.json"
FALLBACK_RECORD = FALLBACK_MODULE_DIR / FALLBACK_RECORD_NAME

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def plugin_root() -> Path:
    """Directory that contains this package, the skills and the manifest."""
    return Path(__file__).resolve().parent.parent


def is_fallback_copy(root: Path | None = None) -> bool:
    """Whether the plugin at ``root`` is a copy that ``install-fallback`` put into a project."""
    return ((root or plugin_root()) / FALLBACK_RECORD_NAME).is_file()


def read_manifest(root: Path | None = None) -> dict[str, Any]:
    """The plugin manifest. A missing or broken file is a :class:`ProjectError`."""
    path = (root or plugin_root()) / MANIFEST_RELATIVE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ProjectError(f"plugin manifest not found: {path}") from None
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectError(f"plugin manifest cannot be read: {path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("name"), str):
        raise ProjectError(f"plugin manifest has no name: {path}")
    return data


def same_path(first: str | os.PathLike[str], second: str | os.PathLike[str]) -> bool:
    """Whether two paths name the same existing directory."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


def is_inside(child: str | os.PathLike[str], parent: str | os.PathLike[str]) -> bool:
    """Whether ``child`` is ``parent`` or lies below it."""
    try:
        child_path = Path(child).resolve()
        parent_path = Path(parent).resolve()
    except OSError:
        return False
    return child_path == parent_path or parent_path in child_path.parents


def target_id(branch: str) -> str:
    """File- and ref-safe identifier of a target branch.

    ``release/1.x`` becomes ``release-1.x``. Used in the name of the service
    branch, so it must be a single ref component.
    """
    cleaned = _UNSAFE.sub("-", branch.strip()).strip("-.")
    if not cleaned:
        raise ProjectError(f"cannot derive an identifier from branch name {branch!r}")
    return cleaned


def state_branch(branch: str) -> str:
    """Name of the service branch that stores the run for ``branch``."""
    return STATE_BRANCH_PREFIX + target_id(branch)
