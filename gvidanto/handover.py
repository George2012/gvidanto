"""Offline scenario: a run continues in another checkout with a new Manager session (P4-AC3, R-GOAL-4, R-ACC-7).

The first session keeps its run on the service branch of a local bare
``origin`` and plays the run with the scripted roles up to the middle of
phase P1: the first review found a defect and the Implementer is asked for
the fix. Then the checkout of that session is deleted, with its run
directory, its work tree and its local branches; nothing of the old session
or its chat is kept. A fresh clone of the origin ("another environment")
and a second Manager session (/gvidanto:resume, which finds the run on the
service branch by itself) continue from what the service branch holds,
plus facts read fresh from the simulated GitHub, and carry both phases to
their merges.

The simulated GitHub keeps its pull requests in a directory outside both
checkouts, as GitHub keeps them outside any clone. At the end the origin and
the simulated pull requests are read back: exactly two pull requests, two
merges, the target and the phase branches and the service branch, nothing
twice.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, TextIO

from gvidanto import config, proc, scripted, workspace
from gvidanto.clock import Clock, shifted, utc_now
from gvidanto.demo import LocalOnly, _module_line, _perform, _submit
from gvidanto.engine import DONE_REASON, Engine
from gvidanto.errors import UsageError
from gvidanto.lease import AGENT_SECONDS
from gvidanto.sim import SimGitHub

#: Identifier of the run of this scenario.
PROJECT_ID = "handover"
FIRST_SESSION = "session-first"
SECOND_SESSION = "session-second"
#: No run of the scenario needs more actions than this; more means a loop.
MAX_ACTIONS = 40


@dataclass
class HandoverResult:
    """What the scenario did and what it found."""

    sandbox: Path
    kept: bool
    actions: list[dict[str, Any]] = field(default_factory=list)
    #: What the second session found on the service branch, one line each.
    carried: list[str] = field(default_factory=list)
    #: What the first session had and the second did not get.
    dropped: list[str] = field(default_factory=list)
    reconciled: list[str] = field(default_factory=list)
    state: dict[str, Any] = field(default_factory=dict)
    pulls: list[dict[str, Any]] = field(default_factory=list)
    commands: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        last = self.actions[-1] if self.actions else {}
        return {
            "ok": self.ok,
            "roles": scripted.LABEL,
            "scripted": True,
            "sandbox": str(self.sandbox),
            "kept": self.kept,
            "actions": [dict(item) for item in self.actions],
            "carried": list(self.carried),
            "dropped": list(self.dropped),
            "reconciled": list(self.reconciled),
            "pull_requests": [
                {key: item.get(key) for key in ("number", "head_ref", "state", "merged")} for item in self.pulls
            ],
            "stopped_at": {"action": last.get("action"), "reason": last.get("reason")},
            "commands": self.commands,
            "problems": list(self.problems),
        }


class _Later:
    """The clock of the second session: the lease of the first one has run out by then."""

    def __init__(self, clock: Clock, seconds: int) -> None:
        self._clock = clock
        self._seconds = seconds

    def __call__(self) -> str:
        return shifted(self._clock(), self._seconds)


def _criteria(state: dict[str, Any], phase_id: str | None) -> list[dict[str, Any]]:
    for phase in (state.get("plan") or {}).get("phases", []):
        if phase.get("id") == phase_id:
            return [dict(item) for item in phase.get("criteria", [])]
    return []


def _origin_git(origin: Path, runner: proc.Runner, *args: str) -> proc.Completed:
    return runner(["git", f"--git-dir={origin}", *args], cwd=str(origin.parent), env=workspace.no_hook_env())


def _carried(state: dict[str, Any]) -> list[str]:
    """What the service branch gave the second session, in words."""
    record = state["execution"]["phases"].get("P1") or {}
    findings = ", ".join(str(item.get("id")) for item in record.get("open_findings", [])) or "none"
    grants = ", ".join(sorted(f"{item['kind']}={item['decision']}" for item in state["grants"])) or "none"
    answered = sum(1 for item in state["questions"] if item.get("answer") is not None)
    return [
        f"run {state['project_id']} at revision {state['revision']}, store: service branch "
        f"{workspace.store_branch(state['repo']['target'])}",
        f"request, {answered} answered questions and the plan with {len(state['plan']['phases'])} phases",
        f"rights granted by the owner: {grants}",
        f"phase P1 at stage {record.get('stage')}, pull request #{record.get('pr')}, review round "
        f"{record.get('round')}, head {str(record.get('head_sha'))[:12]}",
        f"open findings of the review: {findings}",
        f"journal of external writes: {len(state['operations'])} entries, none open"
        if all(item["status"] == "done" for item in state["operations"])
        else f"journal of external writes: {len(state['operations'])} entries, some open",
    ]


def _check(result: HandoverResult, origin: Path, before: dict[str, Any], runner: proc.Runner) -> None:
    """Read the origin and the simulated pull requests back and compare them with the run."""
    problems = result.problems
    state = result.state
    phases = state.get("execution", {}).get("phases", {})
    one, two = phases.get("P1", {}), phases.get("P2", {})
    if result.actions and (result.actions[-1]["action"], result.actions[-1]["reason"]) != ("NONE", DONE_REASON):
        problems.append(f"the run did not end with every phase done: {result.actions[-1]['reason']}")
        return
    for phase_id, record in (("P1", one), ("P2", two)):
        if record.get("stage") != "DONE" or (record.get("post_merge") or {}).get("status") != "PASS":
            problems.append(f"phase {phase_id} is not merged and checked on the target")
    if problems:
        return
    if one.get("pr") != before.get("pr"):
        problems.append(f"phase P1 changed its pull request: #{before.get('pr')} before, #{one.get('pr')} after")
    pulls = sorted((item.get("number"), item.get("head_ref"), item.get("merged")) for item in result.pulls)
    wanted = sorted([(one.get("pr"), one.get("branch"), True), (two.get("pr"), two.get("branch"), True)])
    if pulls != wanted:
        problems.append(f"expected exactly the two pull requests of the phases, both merged; saw {pulls}")
    listed = _origin_git(origin, runner, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    branches = sorted(listed.stdout.split()) if listed.ok else []
    expected = sorted(["main", str(one.get("branch")), str(two.get("branch")), workspace.store_branch("main")])
    if branches != expected:
        problems.append(f"the origin has other branches than expected: {branches}")
    history = _origin_git(origin, runner, "rev-list", "--first-parent", f"{one.get('base_sha')}..main")
    merges = [one["merge"]["merge_sha"], two["merge"]["merge_sha"]]
    if (history.stdout.split() if history.ok else []) != [merges[1], merges[0]]:
        problems.append("the target branch of the origin does not end with the merge of P1 and then of P2")
    # Every external write was sent once: a pull request is opened, or moved to a new head, once per head,
    # and each phase is merged once.
    writes = [item for item in state.get("operations", []) if item.get("kind") in ("pull_request", "merge")]
    again = [item.get("key") for item in writes if item.get("status") != "done" or item.get("attempts") != 1]
    if again:
        problems.append(f"the journal shows writes that were not done exactly once: {again}")
    merges = sorted(str(item.get("phase_id")) for item in writes if item.get("kind") == "merge")
    if merges != ["P1", "P2"]:
        problems.append(f"the journal does not show one merge per phase: {merges}")
    if not problems:
        for phase_id, record in (("P1", one), ("P2", two)):
            result.reconciled.append(
                f"{phase_id}: pull request #{record['pr']} merged once ({record['merge']['method']}, "
                f"{record['merge']['merge_sha'][:12]}), on main of the origin"
            )


def run(
    dest: os.PathLike[str] | str | None = None,
    *,
    out: TextIO | None = None,
    runner: proc.Runner = proc.run,
    clock: Clock = utc_now,
    ids: Callable[[], str] | None = None,
) -> HandoverResult:
    """Run the scenario. ``dest`` (new or empty) keeps the sandbox; without it a temporary one is removed."""
    stream = out if out is not None else sys.stdout
    kept = dest is not None
    top = Path(os.path.abspath(str(dest))) if kept else Path(tempfile.mkdtemp(prefix="gvidanto-handover-")).resolve()
    if kept and top.exists() and any(top.iterdir()):
        raise UsageError(f"the scenario needs a new or empty directory, not {top}")
    guard = LocalOnly(runner)
    result = HandoverResult(sandbox=top, kept=kept)
    later = _Later(clock, AGENT_SECONDS + 60)
    pulls_file = top / "github" / "pulls.json"

    def say(text: str) -> None:
        stream.write(text + "\n")

    def engine(project: Path, session: str, when: Clock) -> Engine:
        # A new engine for every call, as every call of the command line makes one. "GitHub"
        # keeps its pull requests outside the checkout, as the real one does.
        return Engine(project, runner=guard, clock=when, ids=ids, session=session,
                      github=SimGitHub(pulls_file, project, guard), settings=config.builtin)

    request = {"text": scripted.REQUEST, "simulate": True, "project": PROJECT_ID, "store": "branch",
               "target": "main"}
    shown: dict[Path, int] = {}

    def drive(project: Path, session: str, when: Clock, step: Any, stop: Callable[[Any], bool]) -> Any:
        by_phase: dict[str, list[dict[str, Any]]] = {}
        while True:
            action = step.action
            entry = {"n": len(result.actions) + 1, "session": session, "action": action["action"],
                     "actor": step.actor, "role": step.role, "phase_id": action["phase_id"],
                     "revision": action["expected_revision"], "reason": action["reason"]}
            result.actions.append(entry)
            events = engine(project, session, when).store.events(PROJECT_ID)
            for event in events[shown.get(project, 0):]:
                line = _module_line(event)
                if line is not None:
                    say(line)
            shown[project] = len(events)
            who = entry["actor"] if entry["role"] is None else f"{entry['actor']}: {entry['role']}"
            say(f"{entry['n']:>2}. {entry['action']:<10} {who:<20} {entry['phase_id'] or '-':<3} "
                f"rev {entry['revision']:<3} {entry['reason']}")
            if stop(step) or action["action"] == "NONE" or (step.actor == "owner" and action["action"] != "ASK_OWNER"):
                return step
            if len(result.actions) >= MAX_ACTIONS:
                result.problems.append(f"no end after {MAX_ACTIONS} actions")
                return step
            if step.actor == "module":
                step = engine(project, session, when).step()
                continue
            phase_id = action["phase_id"]
            if phase_id is not None and phase_id not in by_phase:
                by_phase[phase_id] = _criteria(engine(project, session, when).store.load(PROJECT_ID), phase_id)
            payload = _perform(step, "A", by_phase.get(phase_id or "", []), [])
            step = _submit(engine(project, session, when), step, payload)

    try:
        box = workspace.create_sandbox(top / "first", scripted.BASE_FILES, runner=guard)
        say(f"Handover scenario with {scripted.LABEL} roles. Nothing leaves this machine.")
        say(f"Session one ({FIRST_SESSION}) works in {box.project.name}/ of the first environment; the run is kept "
            "on the service branch of the origin.")

        def middle_of_p1(step: Any) -> bool:
            return step.action["action"] == "IMPLEMENT" and step.action["inputs"].get("kind") == "fix"

        first = engine(box.project, FIRST_SESSION, clock).start(request, local_remote_push=True)
        step = drive(box.project, FIRST_SESSION, clock, first, middle_of_p1)
        if not middle_of_p1(step):
            result.problems.append(f"session one did not reach the fix of P1: {step.action['action']}")
            return result
        before = engine(box.project, FIRST_SESSION, clock).store.load(PROJECT_ID)["execution"]["phases"]["P1"]
        journal = len(engine(box.project, FIRST_SESSION, clock).store.events(PROJECT_ID))
        say("")
        say("Session one ends here, in the middle of phase P1. Its checkout is deleted: the run directory, the "
            "work tree, the local branches, the cached state and the chat are gone.")
        workspace.remove_tree(box.project)
        result.dropped = [
            "the checkout of session one with its run directory (.gvidanto/), its work tree and its local branches",
            "the chat of session one and the agent results it held",
        ]
        second = top / "second" / "project"
        shown[second] = journal  # what session one did was shown already
        workspace.fresh_checkout(box.origin, second, author_name="Demo Author",
                                 author_email="demo@example.invalid", runner=guard)
        say(f"Session two ({SECOND_SESSION}) starts in a fresh clone of the origin ({second.parent.name}/"
            f"{second.name}/), {(AGENT_SECONDS + 60) // 60} minutes later: the lease session one held while "
            "an agent worked has expired.")
        # The new session names nothing but the checkout: the run is found on the service branch of the origin.
        resumed = engine(second, SECOND_SESSION, later).resume()
        state = engine(second, SECOND_SESSION, later).store.load(PROJECT_ID)
        result.carried = _carried(state)
        say("Carried over from the service branch:")
        for line in result.carried:
            say(f"  - {line}")
        say("Not carried over:")
        for line in result.dropped:
            say(f"  - {line}")
        restored = [item for item in engine(second, SECOND_SESSION, later).store.events(PROJECT_ID)
                    if item.get("event") == "work_restored"]
        for item in restored:
            say(f"      module {item.get('phase'):<3} RESTORE      branch {item.get('branch')} at "
                f"{str(item.get('sha'))[:12]} and its work tree, from the origin")
        if not restored:
            result.problems.append("session two did not restore the branch and the work tree of P1")
        if not middle_of_p1(resumed):
            result.problems.append(f"session two was not asked for the fix of P1: {resumed.action['action']}")
        drive(second, SECOND_SESSION, later, resumed, lambda step: False)
        result.state = engine(second, SECOND_SESSION, later).store.load(PROJECT_ID)
        if pulls_file.is_file():
            result.pulls = json.loads(pulls_file.read_text(encoding="utf-8")).get("pulls", [])
        if not result.problems:
            _check(result, box.origin, before, guard)
        result.commands = guard.calls
        say("")
        say("Summary (scripted roles: no agent was started, nothing left this machine)")
        for line in result.reconciled:
            say(f"  origin:           {line}")
        say(f"  sessions:         {FIRST_SESSION} (checkout deleted), {SECOND_SESSION} (fresh clone)")
        say(f"  commands run:     {result.commands}, all on this machine")
        if kept:
            say(f"  sandbox:          {top}")
        else:
            say("  sandbox:          removed (use --keep DIR to look at it)")
        for problem in result.problems:
            say(f"  PROBLEM:          {problem}")
        say("Result: " + ("OK" if result.ok else "FAILED"))
        return result
    finally:
        if not kept:
            try:
                workspace.remove_tree(top)
            except OSError:
                pass


__all__ = ["HandoverResult", "PROJECT_ID", "run"]
