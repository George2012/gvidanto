"""Offline demo: one phase from a request to the merge gate, on this machine only.

The demo builds a fictional project with a local bare repository as its
``origin``, starts a run in it and plays every role with the scripted
stand-ins of :mod:`gvidanto.scripted`. The control module is the real one:
the same engine, store, work tree, verification and review validation as in
a run with agents. Pull requests are simulated in a file.

What the demo shows: a review finds a defect, the fix arrives in the same
pull request together with a regression test, and a second review run
checks the new commit. What it cannot show: how an agent behaves.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence, TextIO

from gvidanto import proc, scripted, workspace
from gvidanto.clock import Clock, utc_now
from gvidanto.engine import Engine
from gvidanto.errors import NotPermitted, StateError, UsageError
from gvidanto.textutil import redact

#: Identifier of the demo run.
PROJECT_ID = "demo"

#: No run of the demo needs more actions than this; more means a loop.
MAX_ACTIONS = 40

#: Arguments that would name a place outside this machine.
REMOTE_MARKS = ("http://", "https://", "ssh://", "git@")


class LocalOnly:
    """A runner that keeps the demo on this machine.

    The GitHub CLI and every command that names a remote address are
    refused before anything runs. The user's own Git configuration is
    switched off, so a signing key, a hook directory or an alias of the
    user plays no part in the sandbox.
    """

    def __init__(self, runner: proc.Runner = proc.run) -> None:
        self._runner = runner
        self.calls = 0

    def __call__(self, argv: Sequence[str], **options: Any) -> proc.Completed:
        parts = [str(part) for part in argv]
        program = os.path.basename(parts[0]).lower() if parts else ""
        if program in ("gh", "gh.exe"):
            raise NotPermitted("the offline demo never calls the GitHub CLI")
        for part in parts[1:]:
            if any(mark in part for mark in REMOTE_MARKS):
                raise NotPermitted(f"the offline demo never names a remote address: {redact(part)}")
        # The demo never reads the Git configuration of the user or the
        # machine, also when the module made the environment itself.
        env = dict(options["env"]) if options.get("env") is not None else proc.base_env()
        env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        options["env"] = env
        self.calls += 1
        return self._runner(parts, **options)


@dataclass
class DemoResult:
    """What one run of the demo did."""

    answers: str
    sandbox: Path
    kept: bool
    actions: list[dict[str, Any]] = field(default_factory=list)
    reviews: list[dict[str, Any]] = field(default_factory=list)
    state: dict[str, Any] = field(default_factory=dict)
    pulls: list[dict[str, Any]] = field(default_factory=list)
    criteria: list[dict[str, Any]] = field(default_factory=list)
    regression_test: str = ""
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
            "answers": self.answers,
            "sandbox": str(self.sandbox),
            "kept": self.kept,
            "actions": [dict(item) for item in self.actions],
            "criteria": [dict(item) for item in self.criteria],
            "reviews": [dict(item) for item in self.reviews],
            "pull_requests": [
                {key: item.get(key) for key in ("number", "head_ref", "base_ref", "state", "title")}
                for item in self.pulls
            ],
            "regression_test": self.regression_test,
            "stopped_at": {"action": last.get("action"), "reason": last.get("reason")},
            "commands": self.commands,
            "problems": list(self.problems),
        }


def _line(entry: dict[str, Any]) -> str:
    who = entry["actor"] if entry["role"] is None else f"{entry['actor']}: {entry['role']}"
    phase = entry["phase_id"] or "-"
    return f"{entry['n']:>2}. {entry['action']:<10} {who:<20} {phase:<3} rev {entry['revision']:<3} {entry['reason']}"


def _perform(result: Any, answers: str, criteria: Sequence[dict[str, Any]], reviews: list[dict[str, Any]]) -> Any:
    """What the Manager and the agents would do for one action, played from the script."""
    action = result.action
    name, inputs = action["action"], action["inputs"]
    if name == "SURVEY":
        return scripted.survey(inputs)
    if name == "ASK_OWNER":
        return scripted.owner_answers(inputs["questions"], answers)
    if name == "PLAN":
        return scripted.plan(inputs)
    if name == "SHOW_PLAN":
        return {}
    if name == "IMPLEMENT":
        return scripted.implement(inputs, criteria)
    if name == "REVIEW":
        report = scripted.Reviewer(str(inputs["review_run"])).review(inputs, criteria)
        reviews.append(
            {
                "round": inputs["round"],
                "review_run": inputs["review_run"],
                "pr": inputs["pr"],
                "base_sha": inputs["base_sha"],
                "head_sha": inputs["head_sha"],
                "verdict": report["verdict"],
                "findings": [item["id"] for item in report["findings"]],
                "snapshot_dir": str(inputs["snapshot_dir"]),
            }
        )
        return report
    raise StateError(f"the demo has no script for the action {name}")


def _submit(engine: Engine, result: Any, payload: Any) -> Any:
    """Hand a result in the way the Manager does: through the result file when the action names one."""
    action = result.action
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    target = action["inputs"].get("result_file")
    if isinstance(target, str) and target:
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text + "\n")
        text = path.read_text(encoding="utf-8")
    return engine.submit(action["action"], action["expected_revision"], text)


def _phase_criteria(engine: Engine, phase_id: str | None) -> list[dict[str, Any]]:
    state = engine.store.load(PROJECT_ID)
    for phase in (state.get("plan") or {}).get("phases", []):
        if phase.get("id") == phase_id:
            return [dict(item) for item in phase.get("criteria", [])]
    return []


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def check_claims(result: DemoResult, project: Path, runner: proc.Runner = proc.run) -> None:
    """Compare what happened with what the demo claims to show; every difference becomes a problem."""
    problems = result.problems
    names = [item["action"] for item in result.actions]
    if names.count("REVIEW") != 2 or len(result.reviews) != 2:
        problems.append(
            f"expected two reviews, saw {names.count('REVIEW')} review actions and {len(result.reviews)} reports"
        )
        return
    first, second = result.reviews
    if (first["verdict"], second["verdict"]) != ("CHANGES_REQUESTED", "PASS"):
        problems.append(f"expected a finding and then a pass, saw {first['verdict']} and {second['verdict']}")
    if first["review_run"] == second["review_run"]:
        problems.append("both reviews came from the same review run")
    if first["head_sha"] == second["head_sha"]:
        problems.append("the second review did not get a new commit")
    if first["pr"] != second["pr"] or len(result.pulls) != 1:
        problems.append("the fix did not stay in the one pull request of the phase")
    changed = workspace.changed_paths(project, first["head_sha"], second["head_sha"], runner=runner)
    name = result.regression_test.rsplit("::", 1)[-1]
    before = _read(Path(first["snapshot_dir"]) / "tree" / scripted.TEST_FILE)
    after = _read(Path(second["snapshot_dir"]) / "tree" / scripted.TEST_FILE)
    if scripted.TEST_FILE not in changed or name in before or name not in after:
        problems.append(f"the fix commit did not add the regression test {name}")
    record = result.state.get("execution", {}).get("phases", {}).get("P1", {})
    verified = {item.get("sha"): item.get("status") for item in record.get("verifications", [])}
    for review in result.reviews:
        if verified.get(review["head_sha"]) != "PASS":
            problems.append(f"the checks did not pass on the reviewed commit {review['head_sha'][:12]}")
    if names[-1] != "ESCALATE":
        problems.append(f"the run did not stop at the merge gate but at {names[-1]}")
    elif not str(result.actions[-1].get("reason", "")).startswith("the merge gate allows the merge"):
        problems.append(f"the merge gate did not allow the merge: {result.actions[-1].get('reason')}")


def _summary(result: DemoResult, project: Path) -> list[str]:
    lines = ["", "Summary (scripted roles: no agent was started, nothing left this machine)"]
    lines.append(f"  answers:          set {result.answers}")
    for item in result.criteria:
        lines.append(f"  {item['id']}:           {item['text']}")
    for pull in result.pulls:
        lines.append(
            f"  pull request:     #{pull.get('number')} (simulated), {pull.get('head_ref')} -> {pull.get('base_ref')}"
        )
    for review in result.reviews:
        found = f", findings: {', '.join(review['findings'])}" if review["findings"] else ""
        lines.append(
            f"  review round {review['round']}:   {review['verdict']} on {review['head_sha'][:12]} "
            f"by run {review['review_run']}{found}"
        )
    lines.append(f"  regression test:  {result.regression_test} (added by the fix commit)")
    if result.actions:
        last = result.actions[-1]
        lines.append(f"  stopped at:       {last['action']} - {last['reason']}")
    lines.append(f"  commands run:     {result.commands}, all on this machine")
    if result.kept:
        lines.append(f"  project:          {project}")
        lines.append(f"  documents:        {project / workspace.RUN_DIRECTORY / 'projects' / PROJECT_ID}")
    else:
        lines.append("  sandbox:          removed (use --keep DIR to look at it)")
    for problem in result.problems:
        lines.append(f"  PROBLEM:          {problem}")
    lines.append("Result: " + ("OK" if result.ok else "FAILED"))
    return lines


def run(
    dest: os.PathLike[str] | str | None = None,
    *,
    answers: str = "A",
    out: TextIO | None = None,
    runner: proc.Runner = proc.run,
    clock: Clock = utc_now,
    ids: Callable[[], str] | None = None,
) -> DemoResult:
    """Run the demo. ``dest`` (new or empty) keeps the sandbox; without it a temporary one is removed."""
    if answers not in scripted.ANSWER_SETS:
        raise UsageError(f"unknown answer set {answers!r}: expected A or B")
    stream = out if out is not None else sys.stdout
    kept = dest is not None
    top = Path(os.path.abspath(str(dest))) if kept else Path(tempfile.mkdtemp(prefix="gvidanto-demo-")).resolve()
    guard = LocalOnly(runner)
    result = DemoResult(answers=answers, sandbox=top, kept=kept)

    def say(text: str) -> None:
        stream.write(text + "\n")

    def engine(project: Path) -> Engine:
        # A new engine for every call, as every call of the command line makes one.
        return Engine(project, runner=guard, clock=clock, ids=ids)

    try:
        box = workspace.create_sandbox(top, scripted.BASE_FILES, runner=guard)
        say(f"Offline demo with {scripted.LABEL} roles, answer set {answers}. Nothing leaves this machine.")
        request = {"text": scripted.REQUEST, "simulate": True, "project": PROJECT_ID}
        step = engine(box.project).start(request, local_remote_push=True)
        criteria: list[dict[str, Any]] = []
        while True:
            action = step.action
            entry = {
                "n": len(result.actions) + 1,
                "action": action["action"],
                "actor": step.actor,
                "role": step.role,
                "phase_id": action["phase_id"],
                "revision": action["expected_revision"],
                "reason": action["reason"],
            }
            result.actions.append(entry)
            say(_line(entry))
            if step.actor == "owner" and action["action"] != "ASK_OWNER":
                break
            if len(result.actions) >= MAX_ACTIONS:
                result.problems.append(f"no end after {MAX_ACTIONS} actions")
                break
            if step.actor == "module":
                step = engine(box.project).step()
                continue
            if action["action"] in ("IMPLEMENT", "REVIEW") and not criteria:
                criteria = _phase_criteria(engine(box.project), action["phase_id"])
            payload = _perform(step, answers, criteria, result.reviews)
            step = _submit(engine(box.project), step, payload)

        current = engine(box.project)
        result.state = current.store.load(PROJECT_ID)
        result.criteria = criteria
        pulls = box.project / workspace.RUN_DIRECTORY / "sim" / "pulls.json"
        if pulls.is_file():
            result.pulls = json.loads(pulls.read_text(encoding="utf-8")).get("pulls", [])
        if criteria:
            result.regression_test = f"{scripted.TEST_FILE}::{scripted.regression_test(criteria)}"
        if not result.problems:
            check_claims(result, box.project, guard)
        result.commands = guard.calls
        for line in _summary(result, box.project):
            say(line)
        return result
    finally:
        if not kept:
            try:
                workspace.remove_tree(top)
            except OSError:
                pass
