"""Local diagnostic snapshots. Never read by the engine or included in a run."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from gvidanto import __version__, actions, config, paths, workspace, writing
from gvidanto.clock import is_time, utc_now

_OUTCOMES = {
    "stop-failure": {"limit_recorded", "limit_noted", "limit_not_recorded", "interruption_recorded"},
    "session-start": {"manager_recorded", "unchanged"},
    "native": {"paused", "manual", "exhausted", "wakeups_refused", "attempt_limit", "models_unavailable", "recovered"},
}


def _key(value: Path | str) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:16]


def _save(project: Path, event: str, slot: str, fields: dict[str, Any]) -> None:
    # Neither a project nor the plugin may supply a destination. Do not
    # follow a link in the diagnostic directory, even for a single file.
    home = config.home()
    folder = home / "recovery"
    if folder.is_symlink() or paths.is_inside(folder, project) or paths.is_inside(folder, paths.plugin_root()):
        return
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.mkdir(mode=0o700, exist_ok=True)
    target = folder / f"{_key(project.resolve())}-{event}-{slot}.json"
    if target.is_symlink():
        return
    data = {"at": utc_now(), "version": __version__, "event": event, **fields}
    writing.replace(target, (json.dumps(data, sort_keys=True) + "\n").encode(), mode=0o600)


def _checkout(directory: Path) -> Path:
    """The nearest directory at or above ``directory`` that holds a run directory, as a hook finds it; else itself."""
    start = Path(os.path.abspath(directory))
    for found in (start, *start.parents):
        if (found / workspace.RUN_DIRECTORY).is_dir():
            return found
    return start


def observation(engine: Any, event: str, outcome: str, state: dict[str, Any], now: str,
                *, kind: str | None = None, lost: bool = False) -> None:
    """Only a known session, including its expired lease or its own recorded limit.

    ``lost``: the session held the lease in ``state``, and the write that
    followed found that it did not any more.
    """
    try:
        lease = state["lease"] or {}
        limit = state["limit"] or {}
        session = engine._session
        if not session or state["policy"] is None:
            return
        if lease.get("owner") == session:
            ownership = "expired" if lease["expires_at"] <= now else "lost" if lost else "held"
        elif lease.get("owner") is None and limit.get("session") == session:
            ownership = "released"
        else:
            return
        expires = lease.get("expires_at")
        if outcome not in _OUTCOMES[event] | {"ignored", "error"}:
            return
        slot = outcome if outcome in ("ignored", "error") else "result"
        if event == "native" and outcome != "recovered":
            slot = "blocked"
        _save(engine.project, event, slot, {
            "run": _key(state["project_id"]), "revision": state["revision"], "lease": ownership,
            "generation": lease.get("generation"), "expires": expires if is_time(expires) else None,
            "observed_at": now, "limited": bool(limit), "attempts": state["recovery"]["attempts"],
            "outcome": outcome, "kind": kind,
        })
    except Exception:
        # Missing observations must never turn a successful save into a retry.
        pass


def command(project: Path, name: str, result: Any = None, *, error: str | None = None) -> None:
    """A baseline and the most recent progress, wake-up and manual resume, even when refused."""
    try:
        if name not in ("start", "step", "submit", "continue", "resume"):
            return
        if error is not None:
            if name in ("continue", "resume") and project.is_dir():
                # Named like every other file of the checkout, also when the command was given a directory in it.
                _save(_checkout(project), name, "refused", {"outcome": error})
            return
        state = result.state
        action = result.action["action"]
        if state["project_id"] and action in actions.ACTIONS:
            _save(project, name, "result", {
                "run": _key(state["project_id"]), "revision": state["revision"], "outcome": action,
            })
    except Exception:
        pass
