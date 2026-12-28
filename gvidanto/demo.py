"""Offline demo: two phases from a request to their merges, on this machine only.

The demo builds a fictional project with a local bare repository as its
``origin``, starts a run in it and plays every role with the scripted
stand-ins of :mod:`gvidanto.scripted`. The control module is the real one:
the same engine, store, work tree, verification and review validation as in
a run with agents. Pull requests are simulated in a file.

What the demo shows: a review finds a defect, the fix arrives in the same
pull request together with a regression test, a second review run checks
the new commit, and the module merges it and checks the target branch. The
second phase starts from the updated target, passes its first review and is
merged too. At the end the demo reads the simulated origin and reconciles
it with what the run recorded. What it cannot show: how an agent behaves.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence, TextIO

from gvidanto import config, proc, scripted, workspace
from gvidanto.clock import Clock, utc_now
from gvidanto.engine import DONE_REASON, Engine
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
    #: The criteria of the first phase, the one with the fix round.
    criteria: list[dict[str, Any]] = field(default_factory=list)
    #: The criteria of every phase, by phase.
    phase_criteria: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    regression_test: str = ""
    #: The merges as the simulated origin shows them, one line each, after the run.
    reconciled: list[str] = field(default_factory=list)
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
                {key: item.get(key) for key in ("number", "head_ref", "base_ref", "state", "merged", "title")}
                for item in self.pulls
            ],
            "merges": [
                {"phase": phase_id, **{key: (record.get("merge") or {}).get(key) for key in ("method", "merge_sha")},
                 "after_merge": (record.get("post_merge") or {}).get("status")}
                for phase_id, record in sorted(self.state.get("execution", {}).get("phases", {}).items())
            ],
            "reconciled": list(self.reconciled),
            "regression_test": self.regression_test,
            "stopped_at": {"action": last.get("action"), "reason": last.get("reason")},
            "commands": self.commands,
            "problems": list(self.problems),
        }


def _line(entry: dict[str, Any]) -> str:
    who = entry["actor"] if entry["role"] is None else f"{entry['actor']}: {entry['role']}"
    phase = entry["phase_id"] or "-"
    return f"{entry['n']:>2}. {entry['action']:<11} {who:<20} {phase:<3} rev {entry['revision']:<3} {entry['reason']}"


def _module_line(event: dict[str, Any]) -> str | None:
    """One line for an action the module performed itself, from the event it recorded; ``None`` for the rest."""
    kind, phase = event.get("event"), event.get("phase") or "-"
    sha = str(event.get("head_sha") or event.get("sha") or "")[:12]
    texts = {
        "phase_prepared": lambda: f"PREPARE_PHASE branch {event.get('branch')} from {str(event.get('base_sha'))[:12]}",
        "verified": lambda: f"VERIFY       checks {event.get('status')} on {sha}",
        "pr_opened": lambda: f"OPEN_PR      pull request #{event.get('pr')} at {sha}",
        "pr_updated": lambda: f"OPEN_PR      pull request #{event.get('pr')} now at {sha}",
        "gate_checked": lambda: (f"MERGE_CHECK  pull request #{event.get('pr')}: "
                                 + ("allowed" if event.get("allowed") else "refused")),
        "merged": lambda: (f"MERGE        pull request #{event.get('pr')} at {sha}, {event.get('method')}, "
                           f"merge commit {str(event.get('merge_sha'))[:12]}"),
        "merge_found": lambda: f"MERGE        pull request #{event.get('pr')} was merged outside the run",
        "post_merge_checked": lambda: (f"POST_MERGE   checks {event.get('status')} on the target at "
                                       f"{str(event.get('target_sha'))[:12]}"),
    }
    text = texts.get(str(kind))
    return f"      module {phase:<3} {text()}" if text is not None else None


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
    if name == "PLAN_REVIEW":
        return scripted.plan_review(inputs)
    if name == "SHOW_PLAN":
        return {}
    if name == "IMPLEMENT":
        return scripted.implement(inputs, criteria)
    if name == "REVIEW":
        report = scripted.Reviewer(str(inputs["review_run"])).review(inputs, criteria)
        reviews.append(
            {
                "phase_id": action["phase_id"],
                "round": inputs["round"],
                "pass": inputs["pass"],
                "passes": inputs["passes"],
                "risk": inputs["risk"],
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
    rounds: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for item in result.reviews:
        rounds.setdefault((item.get("phase_id", "P1"), item["round"]), []).append(item)
    if names.count("REVIEW") != len(result.reviews) or sorted(rounds) != [("P1", 1), ("P1", 2), ("P2", 1)]:
        problems.append(
            f"expected three review rounds, two of P1 and one of P2; saw {names.count('REVIEW')} review actions and "
            f"{len(result.reviews)} reports in the rounds {sorted(rounds)}"
        )
        return
    for (phase_id, number), entries in sorted(rounds.items()):
        # A sensitive change is reviewed twice in its round, on the same commit, by two runs.
        wanted = 2 if entries[0].get("risk") == "sensitive" else 1
        if [item.get("pass") for item in entries] != list(range(1, wanted + 1)):
            problems.append(f"round {number} of {phase_id} did not get its {wanted} review(s)")
        if len({(item["head_sha"], item["base_sha"], item["pr"]) for item in entries}) != 1:
            problems.append(f"the reviews of round {number} of {phase_id} looked at different commits")
        if len({item["verdict"] for item in entries}) != 1:
            problems.append(f"the scripted reviews of round {number} of {phase_id} do not agree")
    (first, *_), (second, *_), (third, *_) = (rounds[key] for key in sorted(rounds))
    if (first["verdict"], second["verdict"]) != ("CHANGES_REQUESTED", "PASS"):
        problems.append(f"expected a finding and then a pass, saw {first['verdict']} and {second['verdict']}")
    if len({item["review_run"] for item in result.reviews}) != len(result.reviews):
        problems.append("two reviews came from the same review run")
    if first["head_sha"] == second["head_sha"]:
        problems.append("the second review did not get a new commit")
    if first["pr"] != second["pr"] or len([pull for pull in result.pulls if pull.get("number") == first["pr"]]) != 1:
        problems.append("the fix did not stay in the one pull request of the phase")
    if third.get("verdict") != "PASS" or third.get("round") != 1:
        problems.append(f"expected the second phase to pass its first review, saw {third.get('verdict')}")
    changed = workspace.changed_paths(project, first["head_sha"], second["head_sha"], runner=runner)
    name = result.regression_test.rsplit("::", 1)[-1]
    before = _read(Path(first["snapshot_dir"]) / "tree" / scripted.TEST_FILE)
    after = _read(Path(second["snapshot_dir"]) / "tree" / scripted.TEST_FILE)
    if scripted.TEST_FILE not in changed or name in before or name not in after:
        problems.append(f"the fix commit did not add the regression test {name}")
    phases = result.state.get("execution", {}).get("phases", {})
    for review in result.reviews:
        record = phases.get(review.get("phase_id", "P1"), {})
        verified = {item.get("sha"): item.get("status") for item in record.get("verifications", [])}
        if verified.get(review["head_sha"]) != "PASS":
            problems.append(f"the checks did not pass on the reviewed commit {review['head_sha'][:12]}")
    if names[-1] != "NONE":
        problems.append(f"the run did not end with every phase merged but stopped at {names[-1]}")
    elif result.actions[-1].get("reason") != DONE_REASON:
        problems.append(f"the run did not end with every phase done: {result.actions[-1].get('reason')}")
    reconcile(result, project, runner)


def _origin_git(origin: Path, runner: proc.Runner, *args: str) -> proc.Completed:
    return runner(["git", f"--git-dir={origin}", *args], cwd=str(origin.parent), env=workspace.no_hook_env())


def reconcile(result: DemoResult, project: Path, runner: proc.Runner = proc.run) -> None:
    """Read the simulated origin and compare it with the run: both merges on the target, nothing twice (P3-AC8)."""
    problems: list[str] = []
    try:
        _reconcile(result, project, runner, problems)
    finally:
        result.problems.extend(problems)
        if not problems:
            for phase_id in ("P1", "P2"):
                merge = result.state["execution"]["phases"][phase_id]["merge"]
                result.reconciled.append(
                    f"{phase_id}: {merge.get('method')} merge {str(merge.get('merge_sha'))[:12]} is on main of the origin"
                )


def _reconcile(result: DemoResult, project: Path, runner: proc.Runner, problems: list[str]) -> None:
    origin = project.parent / "origin.git"
    phases = result.state.get("execution", {}).get("phases", {})
    one, two = phases.get("P1", {}), phases.get("P2", {})
    if not one or not two:
        problems.append("the run has no record of both phases")
        return
    merges = [(phase_id, record.get("merge") or {}) for phase_id, record in (("P1", one), ("P2", two))]
    for phase_id, record in (("P1", one), ("P2", two)):
        merge, after = record.get("merge") or {}, record.get("post_merge") or {}
        if record.get("stage") != "DONE" or not merge.get("merge_sha") or after.get("status") != "PASS":
            problems.append(f"phase {phase_id} is not merged and checked on the target")
    if problems:
        return
    # The target gained exactly two commits since the run started: the merge of P1, then the one of P2.
    first_parents = _origin_git(origin, runner, "rev-list", "--first-parent", f"{one.get('base_sha')}..main")
    history = first_parents.stdout.split() if first_parents.ok else []
    shas = [merge["merge_sha"] for _, merge in merges]
    if history != [shas[1], shas[0]]:
        problems.append("the target branch of the origin does not end with the merge of P1 and then of P2")
    if two.get("base_sha") != shas[0]:
        problems.append("phase P2 did not start from the target with the merge of P1 on it")
    contains = _origin_git(origin, runner, "merge-base", "--is-ancestor", shas[0], f"refs/heads/{two.get('branch')}")
    if not contains.ok:
        problems.append("the branch of phase P2 does not contain the merge of P1")
    listed = _origin_git(origin, runner, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    branches = sorted(listed.stdout.split()) if listed.ok else []
    if branches != sorted(["main", str(one.get("branch")), str(two.get("branch"))]):
        problems.append(f"the origin has other branches than the target and the two phase branches: {branches}")
    pulls = [(pull.get("number"), pull.get("head_ref"), pull.get("state"), pull.get("merged")) for pull in result.pulls]
    wanted = [(one.get("pr"), one.get("branch"), "closed", True), (two.get("pr"), two.get("branch"), "closed", True)]
    if sorted(pulls, key=str) != sorted(wanted, key=str):
        problems.append(f"expected exactly the two pull requests of the phases, both merged; saw {pulls}")
    operations = [entry for entry in result.state.get("operations", []) if entry.get("kind") == "merge"]
    if [(entry.get("phase_id"), entry.get("status"), entry.get("attempts")) for entry in operations] != [
        ("P1", "done", 1), ("P2", "done", 1)
    ]:
        problems.append("the journal does not show one merge request for each phase")


def _summary(result: DemoResult, project: Path) -> list[str]:
    lines = ["", "Summary (scripted roles: no agent was started, nothing left this machine)"]
    lines.append(f"  answers:          set {result.answers}")
    for item in result.criteria:
        lines.append(f"  {item['id']}:           {item['text']}")
    for pull in result.pulls:
        lines.append(
            f"  pull request:     #{pull.get('number')} (simulated), {pull.get('head_ref')} -> {pull.get('base_ref')}, "
            + ("merged" if pull.get("merged") else str(pull.get("state")))
        )
    for review in result.reviews:
        found = f", findings: {', '.join(review['findings'])}" if review["findings"] else ""
        lines.append(
            f"  {review.get('phase_id', 'P1')} review {review['round']}:    "
            + (f"{review['pass']} of {review['passes']} ({review['risk']} change), " if review.get("passes", 1) > 1
               else "")
            + f"{review['verdict']} on "
            f"{review['head_sha'][:12]} by run {review['review_run']}{found}"
        )
    lines.append(f"  regression test:  {result.regression_test} (added by the fix commit)")
    for line in result.reconciled:
        lines.append(f"  origin:           {line}")
    if result.actions:
        last = result.actions[-1]
        lines.append(f"  ended at:         {last['action']} - {last['reason']}")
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
        return Engine(project, runner=guard, clock=clock, ids=ids, settings=config.builtin)

    try:
        box = workspace.create_sandbox(top, scripted.BASE_FILES, runner=guard)
        say(f"Offline demo with {scripted.LABEL} roles, answer set {answers}. Nothing leaves this machine.")
        request = {"text": scripted.REQUEST, "simulate": True, "project": PROJECT_ID}
        step = engine(box.project).start(request, local_remote_push=True)
        shown = 0

        def show_module_actions() -> None:
            # What the module did on its own since the last line: read back from its event log.
            nonlocal shown
            events = engine(box.project).store.events(PROJECT_ID)
            for event in events[shown:]:
                line = _module_line(event)
                if line is not None:
                    say(line)
            shown = len(events)

        by_phase: dict[str, list[dict[str, Any]]] = {}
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
            show_module_actions()
            say(_line(entry))
            if action["action"] == "NONE" or (step.actor == "owner" and action["action"] != "ASK_OWNER"):
                break
            if len(result.actions) >= MAX_ACTIONS:
                result.problems.append(f"no end after {MAX_ACTIONS} actions")
                break
            if step.actor == "module":
                step = engine(box.project).step()
                continue
            phase_id = action["phase_id"]
            if action["action"] in ("IMPLEMENT", "REVIEW") and phase_id not in by_phase:
                by_phase[phase_id] = _phase_criteria(engine(box.project), phase_id)
            payload = _perform(step, answers, by_phase.get(phase_id, []), result.reviews)
            step = _submit(engine(box.project), step, payload)

        current = engine(box.project)
        result.state = current.store.load(PROJECT_ID)
        criteria = by_phase.get("P1", [])
        result.criteria = criteria
        result.phase_criteria = by_phase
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
