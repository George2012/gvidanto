"""What a hook of the host tells the module (``gvidanto hook``).

Claude Code runs the plugin's hooks (``hooks/hooks.json``) for every
session, whether it has anything to do with Gvidanto or not. So a hook does
nothing unless everything fits: the event names a session and a directory,
that directory lies in a project with a run directory Git does not track,
the project has an active run with a model policy, and the lease of that
run is in force and held by exactly the session of the event. An event the
host marks as coming from a subagent or a teammate (``agent_id``,
``teammate_name``) is ignored before anything of a run is read: such an agent
shares the session identifier of the Manager, and its failed turn is not the
Manager's. Then:

* ``stop-failure`` (``StopFailure``: a turn ended with an API error): a
  ``rate_limit`` is recorded as a usage limit of unknown scope; every other
  error only leaves its kind in the journal. It is no usage limit.
* ``session-start`` (``SessionStart``): the family of the session's model is
  kept for the status.

Whether the session holds the run is read from the files of the checkout
alone. Only for ``rate_limit``, and only when they say so, a run on a service
branch is then read from the branch, checked again there and saved with a
push. No other event, session or project makes Git contact a remote.

A hook never starts a run, grants nothing, clears no pause and touches no
other session's lease. Of the event only the session, the directory, the
marks of an agent, the kind of the error and the family of the model are
used: no text and no identifier of the host is stored beyond the session
that already holds the lease. The event carries no generation: a late copy
of an event of the session that holds the run again cannot be told from a
new one. The identifier of the prompt is not used for that: the host does
not say whether it stays the same when an event is delivered again or a
session goes on after a limit, and one prompt can meet more than one limit. Whatever happens, the caller ends with exit code 0: the host
ignores the output, and a hook must never break a session.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

from gvidanto import proc, workspace
from gvidanto.errors import ToolTimeout

#: The largest event that is read; a larger one is ignored.
MAX_INPUT_BYTES = 64 * 1024

#: Seconds all programs of one hook may take together, for each hook below the timeout ``hooks/hooks.json``
#: gives the host: a hook the host ends in the middle of a push would leave the lock of the store behind.
TIME_BUDGET = {"stop-failure": 40.0, "session-start": 5.0}

#: The events this module answers, by the name ``gvidanto hook`` takes, with the name the host gives them.
EVENTS = {"stop-failure": "StopFailure", "session-start": "SessionStart"}


def parse_event(data: bytes) -> dict[str, Any] | None:
    """The event as one JSON object, or ``None`` for anything else."""
    if len(data) > MAX_INPUT_BYTES:
        return None
    try:
        found = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    return found if isinstance(found, dict) else None


def find_project(cwd: Any) -> Path | None:
    """The nearest directory at or above ``cwd`` that holds a run directory, or ``None``."""
    if not isinstance(cwd, str) or not cwd or "\x00" in cwd:
        return None
    start = Path(cwd)
    if not start.is_absolute() or not start.is_dir():
        return None
    for directory in (start, *start.parents):
        if (directory / workspace.RUN_DIRECTORY).is_dir():
            return directory
    return None


#: Fields the host sets when a hook fires inside a subagent or an in-process teammate. ``agent_type``
#: alone is not one of them: the host also sets it for a main session started with an agent name.
AGENT_FIELDS = ("agent_id", "teammate_name")


def in_agent(event: dict[str, Any]) -> bool:
    """Whether the event says it comes from a subagent or teammate and not from the session's main thread.

    Any value but an absent, null or empty one counts, whatever its type:
    an event that marks itself in a way this version does not understand is
    not the Manager's either.
    """
    return any(event.get(field) not in (None, "") for field in AGENT_FIELDS)


def _ignored(name: str, reason: str) -> dict[str, Any]:
    return {"hook": name, "done": "ignored", "reason": reason}


def handle(name: str, data: bytes, *, engine: Callable[..., Any] | None = None) -> dict[str, Any]:
    """Act on one event; what was done, for ``--json``. Never raises."""
    try:
        return _handle(name, data, engine)
    except BaseException as error:  # noqa: BLE001 - a hook never breaks the session that ran it
        if isinstance(error, (KeyboardInterrupt, SystemExit)):
            return _ignored(name, "interrupted")
        return _ignored(name, "error")


def bounded(runner: proc.Runner, budget: float, clock: Callable[[], float] = time.monotonic) -> proc.Runner:
    """``runner`` with one time limit for everything it starts from now on."""
    end = clock() + budget

    def run(argv: Any, **options: Any) -> Any:
        left = end - clock()
        if left <= 0:
            raise ToolTimeout("the time of the hook is used up; nothing more is started")
        given = options.get("timeout")
        options["timeout"] = left if given is None else min(given, left)
        return runner(argv, **options)

    return run


def _handle(name: str, data: bytes, engine: Callable[..., Any] | None) -> dict[str, Any]:
    if name not in EVENTS:
        return _ignored(name, "unknown_event")
    event = parse_event(data)
    if event is None:
        return _ignored(name, "no_event")
    if event.get("hook_event_name") not in (None, EVENTS[name]):
        return _ignored(name, "other_event")
    if in_agent(event):
        # A subagent or teammate shares the session identifier of the Manager that started it. Its turn
        # is not the Manager's: nothing of the run is read for it, and nothing is written.
        return _ignored(name, "agent_event")
    session = event.get("session_id")
    project = find_project(event.get("cwd"))
    if not isinstance(session, str) or project is None:
        return _ignored(name, "no_run")
    if engine is None:
        from gvidanto.engine import Engine as engine  # imported here: most hooks end above this line

        # An identifier that cannot name a manager is refused by the engine; the caller answers "ignored".
        made = engine(project, session=session, runner=bounded(proc.run, TIME_BUDGET[name]))
    else:
        made = engine(project, session=session)
    from gvidanto import recoverylog
    from gvidanto.recovery import INTERRUPTION_KINDS

    made._hook_observation = None
    done = "error"
    error = event.get("error") if name == "stop-failure" else None
    try:
        if name == "stop-failure":
            done = made.hook_stop_failure(error)
        else:
            done = made.hook_session_start(event.get("model"))
    finally:
        if made._hook_observation is not None:
            kind = error if error in INTERRUPTION_KINDS else "unknown"
            recoverylog.observation(made, name, done, *made._hook_observation,
                                    kind=kind if name == "stop-failure" else None,
                                    lost=bool(getattr(made, "_hook_lost", False)))
    return {"hook": name, "done": done} if done != "ignored" else _ignored(name, "not_this_session")


__all__ = ["AGENT_FIELDS", "EVENTS", "MAX_INPUT_BYTES", "find_project", "handle", "in_agent", "parse_event"]
