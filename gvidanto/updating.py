"""What happens to a phase when something outside the run changes. A part of the engine.

:class:`Updating` is mixed into :class:`gvidanto.engine.Engine`. The target
branch may move, somebody may push to the phase branch, merge or close the
pull request, a check may be run again, a service may not answer. Each of
these is read from fresh facts and has a way on:

* a phase whose target moved is brought up to date, by a rebase or a merge,
  a bounded number of times in a row; its earlier review no longer counts;
* a conflict goes to the Implementer, then to an expert, then to the owner;
* a commit somebody added to the phase branch is taken over when it goes on
  from the published work and stays inside the files of the phase; anything
  else needs the owner's word about exactly that commit;
* a merge somebody else made counts only at a commit that passed its review;
* a technical fault is tried again a bounded number of times in a row,
  counted apart from usage limits and from review rounds.

Nothing here approves a change or widens a right. The target branch and the
service branch are never rewritten (D-134 to D-139).
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from gvidanto import ciwait, gate, gitupdate, journal, risk, routing, workspace
from gvidanto import grants as rights
from gvidanto.blocks import BLOCKS, _block, _data, _quoted, _short, is_stop
from gvidanto.errors import GitError, GitHubError, ProjectError, StateError, ToolTimeout, ValidationError
from gvidanto.gitio import Git
from gvidanto.state import MERGE_METHODS, TECHNICAL_CAUSES, WORKFLOW_DEFAULTS, phase_plan
from gvidanto.textutil import quoted_names, squeeze

if TYPE_CHECKING:
    from gvidanto.github import PullRequest

#: The stages in which a pull request exists and the run itself does not read it again before it goes on.
_WATCHED = ("VERIFY", "PR", "REVIEW", "FIX", "DISPUTE", "ANALYZE")
#: The stages in which the pull request has to be at the recorded head.
_AT_HEAD = ("REVIEW", "DISPUTE", "MERGE_CHECK")
#: Files that run with rights of the repository or instruct an agent: a change of them from outside is never
#: taken over without the owner.
_GUARDED = (".github/", ".gitlab/", ".circleci/", ".claude/", ".git", workspace.RUN_DIRECTORY + "/")
#: The pause before the one attempt a step makes itself after a technical fault, in seconds.
RETRY_PAUSE = 10.0
#: Which action ends a row of technical faults of each cause by getting on. ``merge_unknown`` is not among them:
#: only an answer of GitHub about the merge ends that row, or the owner.
_CAUSE_OF = {
    "MERGE_CHECK": ("gate_wait",), "POST_MERGE": ("post_merge_unknown",),
    "OPEN_PR": ("costs_unknown",), "SURVEY": ("target_unread",), "PLAN": ("target_unread",),
}


def _names(paths: Any) -> str:
    return quoted_names(paths, 5)


def passed_at(record: dict[str, Any], head: str) -> bool:
    """Whether the latest complete review round of exactly ``head`` passed, with every review it needed.

    A report that was replaced because it could not judge does not count, and
    a round with a blocking finding of such a report has not passed.
    """
    rounds: dict[int, list[dict[str, Any]]] = {}
    for entry in record["reviews"]:
        if entry["head_sha"] == head:
            rounds.setdefault(entry["round"], []).append(entry)
    for number in sorted(rounds, reverse=True):
        if any(item.get("blocking") for entry in rounds[number] if entry.get("replaced")
               for item in entry.get("findings", [])):
            return False
        entries = [entry for entry in rounds[number] if not entry.get("replaced")]
        if not entries:
            continue
        needed = (entries[0].get("routing") or {}).get("passes", 1)
        if any(entry["verdict"] != "PASS" for entry in entries):
            return False
        if len(entries) >= needed and len({entry["review_run"] for entry in entries}) == len(entries):
            return True
    return False


class Updating:
    """What :class:`gvidanto.engine.Engine` does about changes from outside the run (see the module text)."""

    #: Whether the merge request was handed to GitHub in the action under way.
    _merge_sent = False
    #: The cause this call already counted an attempt for, as a wake-up does before it acts.
    _counted: str | None = None

    # -- the way a phase is brought up to date (D-134) -----------------------------------

    def _after_look(
        self, state: dict[str, Any], phase_id: str, observed: gate.Observed, codes: set[str], now: str
    ) -> list[dict[str, Any]] | None:
        """What a refused gate leads to when something outside changed; ``None`` when the gate's own stop stands."""
        if codes & {gate.LEASE, gate.PAUSED, gate.ENDPOINT_UNAVAILABLE, gate.PR_MISSING, gate.PR_IDENTITY, gate.PR_DRAFT}:
            return None
        if observed.pull is None:
            return None
        if codes & {gate.HEAD_MOVED, gate.PR_CLOSED, gate.PR_MERGED}:
            return self._outside(state, phase_id, observed.pull, now)
        record = state["execution"]["phases"][phase_id]
        if codes & {gate.BASE_MOVED, gate.BEHIND, gate.CONFLICT} and observed.tip not in (None, record["base_sha"]):
            return self._bring_up_to_date(state, phase_id, now)
        return None

    def _bring_up_to_date(self, state: dict[str, Any], phase_id: str, now: str) -> list[dict[str, Any]] | None:
        """Put the phase on the target as it is now, or lay out the conflict; ``None`` when the run does not do that.

        The earlier review and the earlier checks were about another pair of
        commits: the phase goes back to its checks and gets a new review.
        """
        chosen = state["workflow"]
        if chosen is None or not chosen["auto_update"]:
            return None
        record = state["execution"]["phases"][phase_id]
        updates, target, push = record["updates"], state["repo"]["target"], state["repo"]["push"]
        try:
            base = workspace.target_commit(self.project, target, fetch=push, runner=self.runner)
        except GitError as error:
            return [_block(state, "gate_wait", now=now, detail=error.message, recheck=True)]
        if base == record["base_sha"]:
            return None  # GitHub showed the branch where the remote no longer has it: read again later
        if updates["count"] >= chosen["max_updates"]:
            return self._ask_expert(state, phase_id, "updates", now)
        method = chosen["update_method"]
        if method == "rebase" and push:
            answer = rights.permit(state, "rewrite", repo=state["repo"]["slug"], branch=target, now=self.clock())
            if not answer.ok:
                detail = f"{target} is at {_short(base)}, the phase started from {_short(record['base_sha'])}; {answer.text}"
                return [_block(state, "update_right", now=now, detail=detail, recheck=True)]
        problem = self._tree_problem(record)
        if problem is not None:
            return [_block(state, "update_stopped", now=now, detail=problem, recheck=True)]
        active = {"method": method, "from": record["head_sha"], "base_from": record["base_sha"], "base": base,
                  "head": None, "state": "moving", "files": [], "markers": {}, "automatic": None, "at": now}
        return self._make_update(state, phase_id, active, now)

    def _make_update(
        self, state: dict[str, Any], phase_id: str, active: dict[str, Any], now: str
    ) -> list[dict[str, Any]]:
        """Make the update ``active`` describes: in a copy first, then in the phase work tree."""
        record, target = state["execution"]["phases"][phase_id], state["repo"]["target"]
        try:
            found = gitupdate.compute(
                self.project, scratch=self.store.run_dir(state["project_id"]) / "update", head=active["from"],
                old_base=active["base_from"], base=active["base"], method=active["method"],
                message=f"{phase_id}: bring the branch up to date with {target}",
                whole_message=squeeze(f"{phase_id}: {phase_plan(state, phase_id)['title']}"), runner=self.runner,
            )
        except (GitError, ProjectError, ToolTimeout) as error:
            return [_block(state, "update_stopped", now=now, detail=error.message, recheck=True)]
        if found.problem == "empty":
            detail = f"{target} at {_short(active['base'])} holds the whole change of the phase already"
            return [_block(state, "update_stopped", now=now, detail=detail, recheck=True)]
        record["updates"]["active"] = active
        active["automatic"] = found.automatic
        if found.head is None:
            active["state"] = "laying"
            self._note_update(state, phase_id, now)
            return self._lay_out(state, phase_id, now)
        active.update(head=found.head, state="moving")
        self._note_update(state, phase_id, now)
        try:
            gitupdate.move_tree(self._worktree(record), found.head, runner=self.runner)
        except GitError as error:
            return [_block(state, "update_stopped", now=now, detail=error.message, recheck=True)]
        return self._updated(state, phase_id, found.head, now)

    def _tree_problem(self, record: dict[str, Any]) -> str | None:
        """Why the work tree of the phase cannot be moved: another commit, or a change nobody committed."""
        worktree = self._worktree(record)
        here = workspace.head_sha(worktree, runner=self.runner)
        if here != record["head_sha"]:
            return f"the phase work tree is at {_short(here)}, recorded {_short(record['head_sha'])}"
        left = workspace.tree_reader(worktree, self.runner).dirty_paths()
        return f"uncommitted in the phase work tree: {_names(sorted(left))}" if left else None

    def _note_update(self, state: dict[str, Any], phase_id: str, now: str) -> None:
        """Store what the update is about to do to the work tree, before it does it."""
        active = state["execution"]["phases"][phase_id]["updates"]["active"]
        event = {"event": "update_started", "phase": phase_id, "method": active["method"], "from": active["from"],
                 "base": active["base"], "step": active["state"]}
        lease = self._take_lease(state, now)
        self.store.save(state, expected_revision=state["revision"], events=[*lease, event])

    def _interrupted_update(self, state: dict[str, Any], phase_id: str, now: str) -> list[dict[str, Any]] | None:
        """Go on with an update that was interrupted; ``None`` when nothing of it was done.

        What the work tree shows decides: as it was, finished, or with the
        conflict laid out. Anything else is not guessed at and not cleaned
        away: the run stops and names it.
        """
        record = state["execution"]["phases"][phase_id]
        active, worktree = record["updates"]["active"], self._worktree(record)
        here = workspace.head_sha(worktree, runner=self.runner)
        clean = not workspace.tree_reader(worktree, self.runner).dirty_paths()
        if active["state"] == "again" and here == active["from"] and clean:
            return self._lay_out_again(state, phase_id, now)
        merging = gitupdate.merge_started(worktree, runner=self.runner)
        if here == active["from"] and clean and merging is None:
            record["updates"]["active"] = None
            return None
        if active["state"] == "moving":
            if here == active["head"] and clean:
                return self._updated(state, phase_id, here, now)
        elif active["automatic"] is None:
            pass  # laid out by nobody this version knows
        elif active["method"] == "merge" and here == active["from"] and merging == active["base"]:
            return self._conflict_laid_out(state, phase_id, now)
        elif active["method"] == "rebase" and here == active["base"]:
            if clean:
                return self._lay_out(state, phase_id, now)
            if gitupdate.staged(worktree, runner=self.runner):
                return self._conflict_laid_out(state, phase_id, now)
        elif clean and gitupdate.is_ancestor(self.project, active["base"], here, runner=self.runner):
            return self._updated(state, phase_id, here, now)  # nothing conflicted, and it was committed
        detail = f"an update was interrupted, and the phase work tree at {_short(here)} is neither as before nor finished"
        return [_block(state, "update_stopped", now=now, detail=detail, recheck=True)]

    def _lay_out(self, state: dict[str, Any], phase_id: str, now: str) -> list[dict[str, Any]]:
        """Put both sides of a conflict into the phase work tree, for the Implementer."""
        record = state["execution"]["phases"][phase_id]
        active, worktree = record["updates"]["active"], self._worktree(record)
        try:
            if active["method"] == "rebase" and workspace.head_sha(worktree, runner=self.runner) != active["base"]:
                gitupdate.move_tree(worktree, active["base"], runner=self.runner)
            files = gitupdate.lay_out_conflict(worktree, method=active["method"], head=active["from"],
                                               base=active["base"], runner=self.runner)
            if not files:
                made = workspace.commit_all(worktree, self._update_message(state, phase_id), runner=self.runner)
                return self._updated(state, phase_id, made or workspace.head_sha(worktree, runner=self.runner), now)
        except GitError as error:
            return [_block(state, "update_stopped", now=now, detail=error.message, recheck=True)]
        return self._conflict_laid_out(state, phase_id, now, files)

    def _update_message(self, state: dict[str, Any], phase_id: str) -> str:
        active = state["execution"]["phases"][phase_id]["updates"]["active"]
        if active["method"] == "merge":
            return f"{phase_id}: bring the branch up to date with {state['repo']['target']}"
        # The commits of the phase become one commit on the new base.
        return squeeze(f"{phase_id}: {phase_plan(state, phase_id)['title']}")

    def _conflict_laid_out(
        self, state: dict[str, Any], phase_id: str, now: str, files: list[str] | None = None
    ) -> list[dict[str, Any]]:
        record = state["execution"]["phases"][phase_id]
        active = record["updates"]["active"]
        worktree, earlier = self._worktree(record), record["pending_fix"] or {}
        if files is None:
            files = gitupdate.conflicted(worktree, runner=self.runner)
        markers = gitupdate.conflict_markers(worktree, files, (active["from"], active["base"]), runner=self.runner)
        active.update(state="conflict", files=files, markers=markers)
        # Laid out again (another checkout), the conflict keeps what an expert or the owner already said about it.
        said = {key: earlier[key] for key in ("analysis", "owner") if earlier.get("source") == "conflict" and key in earlier}
        record["pending_fix"] = {"source": "conflict", "sha": active["from"], "base": active["base"], "files": files,
                                 **said}
        record["stage"] = "FIX"
        return [{"event": "update_conflict", "phase": phase_id, "from": active["from"], "base": active["base"],
                 "method": active["method"], "files": len(files)}]

    @staticmethod
    def _ask_layout(record: dict[str, Any], phase_id: str) -> list[dict[str, Any]]:
        """The work tree does not have the conflict: the module lays it out again as its next action."""
        active = record["updates"]["active"]
        active["state"] = "again"
        record["stage"] = "MERGE_CHECK"
        return [{"event": "update_started", "phase": phase_id, "method": active["method"], "from": active["from"],
                 "base": active["base"], "step": "again"}]

    def _lay_out_again(self, state: dict[str, Any], phase_id: str, now: str) -> list[dict[str, Any]]:
        """Put the conflict into a work tree that does not have it: another checkout, or one somebody put back."""
        record = state["execution"]["phases"][phase_id]
        active = {**record["updates"]["active"], "state": "laying", "files": [], "markers": {}, "automatic": None}
        try:
            workspace.target_commit(self.project, state["repo"]["target"], fetch=state["repo"]["push"], runner=self.runner)
        except GitError as error:
            return [_block(state, "update_stopped", now=now, detail=error.message, recheck=True)]
        return self._make_update(state, phase_id, active, now)

    def _updated(
        self, state: dict[str, Any], phase_id: str, head: str, now: str, *, result: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """The phase is on the new base: record it, and send it back to its checks and to a new review.

        A round that passed and was overtaken by the target is not a round
        the phase needed, so it does not use up the ceiling of rounds.
        """
        record = state["execution"]["phases"][phase_id]
        updates, active = record["updates"], record["updates"]["active"]
        old, old_base, base = active["from"], active["base_from"], active["base"]
        if not gitupdate.is_ancestor(self.project, base, head, runner=self.runner):
            # Never recorded as up to date when it is not: the review would compare with a base it does not hold.
            detail = f"the updated commit {_short(head)} does not contain {_short(base)} of the target"
            return [_block(state, "update_stopped", now=now, detail=detail, recheck=True)]
        passed = passed_at(record, old)
        limit = routing.round_limit(state, record)
        if passed and limit is not None:
            record["review_limit"] = limit + 1
        updates["unchanged"] = None
        if passed and result is None and self._only_documents_came_in(old_base, old, base, head):
            updates["unchanged"] = {"for": head, "head": old, "base": old_base}
        if active["method"] == "rebase" and state["repo"]["push"] and updates["published"] is None:
            updates["published"] = old
        updates["count"] += 1
        updates["active"] = None
        record.update(head_sha=head, base_sha=base, stage="VERIFY", pending_fix=None, merge=None, waiting=None,
                      accepted=None)  # what the owner accepted about missing results was about the earlier commit
        record["commits"].append({
            "sha": head, "kind": "update", "at": now,
            "summary": result["summary"] if result is not None else f"brought up to date with {state['repo']['target']}",
            "criteria": [], "fixes": [], "proposed_checks": [], "adopted": False,
        })
        if result is not None and state["policy"] is not None:
            record["commits"][-1]["model"] = self._used_model(state, "implementer")
        name = "branch_rebased" if active["method"] == "rebase" else "branch_updated"
        return [{"event": name, "phase": phase_id, "from": old, "sha": head, "base": base, "base_from": old_base,
                 "count": updates["count"], "conflict": result is not None, "stale_review": record["round"]}]

    def _only_documents_came_in(self, old_base: str, old: str, base: str, head: str) -> bool:
        """Whether the change of the phase is the same, line by line, and only documentation came with the target."""
        try:
            if (workspace.diff_text(self.project, old_base, old, runner=self.runner)
                    != workspace.diff_text(self.project, base, head, runner=self.runner)):
                return False
            came = risk.of_change(
                workspace.raw_changes(self.project, old_base, base, runner=self.runner),
                workspace.diff_text(self.project, old_base, base, runner=self.runner, context=workspace.WHOLE_FILES),
            )
        except (GitError, ToolTimeout):
            return False
        return came["risk"] == "simple" and {item["code"] for item in came["reasons"]} == {"documentation"}

    # -- a conflict: the Implementer, an expert, the owner --------------------------------

    def _on_conflict(self, state: dict[str, Any], phase_id: str, result: dict[str, Any], now: str) -> list[dict[str, Any]]:
        """Take the Implementer's resolution of a conflict, or refuse it with what is still open."""
        record = state["execution"]["phases"][phase_id]
        active, worktree = record["updates"]["active"], self._worktree(record)
        git = workspace.tree_reader(worktree, self.runner)
        if git.current_branch() != record["branch"]:
            raise StateError(f"the work tree of phase {phase_id} is not on its branch {record['branch']}")
        start = active["base"] if active["method"] == "rebase" else active["from"]
        here, dirty = workspace.head_sha(worktree, runner=self.runner), bool(git.dirty_paths())
        if not gitupdate.is_ancestor(self.project, start, here, runner=self.runner):
            raise StateError(f"the branch of phase {phase_id} is at {_short(here)}, not where the conflict began")
        merging = active["method"] == "merge" and not gitupdate.is_ancestor(
            self.project, active["base"], here, runner=self.runner)
        if merging and gitupdate.merge_started(worktree, runner=self.runner) != active["base"]:
            # The merge was given up in the work tree: a commit now would lack the target. What is there is kept,
            # and the conflict is laid out once more.
            kept = self._keep(state, phase_id, worktree, None)
            if here != active["from"] or dirty:
                gitupdate.move_tree(worktree, active["from"], runner=self.runner)
            events = self._ask_layout(record, phase_id)
            events[0]["kept"] = kept
            return events
        # What counts is what the files hold now, whoever staged or committed them on the way.
        try:
            outside = gitupdate.outside_conflict(worktree, active["files"], active["automatic"], runner=self.runner)
        except GitError as error:
            raise StateError(f"the resolution could not be compared with the automatic merge: {error.message}") from None
        dropped = [item["path"] for item in result["file_operations"] if item["op"] == "delete"]
        problems = [f"{name}: a conflict marker is left"
                    for name in gitupdate.left_markers(worktree, active["markers"]) if name not in dropped]
        problems += [f"{name}: not one of the files that conflict; undo the change there" for name in outside]
        problems += [f"file_operations: {item['op']} {item['path']}: here only a file that conflicts can be deleted"
                     for item in result["file_operations"] if item["op"] != "delete" or item["path"] not in active["files"]]
        if problems:
            raise ValidationError("the conflict is not resolved", problems=problems[:20])
        for name in dropped:  # one side deleted the file, and the resolution goes with it
            if os.path.lexists(worktree / name):
                os.unlink(worktree / name)
        head = workspace.commit_all(worktree, self._update_message(state, phase_id), merging=merging, runner=self.runner)
        head = head or here
        if head == start:
            raise ValidationError("the conflict is not resolved", problems=["the result keeps nothing of the phase"])
        return self._updated(state, phase_id, head, now, result=result)

    def _conflict_failed(self, state: dict[str, Any], phase_id: str, result: dict[str, Any], now: str) -> list[dict[str, Any]]:
        """The Implementer could not resolve the conflict: an expert looks at it once, then the owner decides."""
        record = state["execution"]["phases"][phase_id]
        fix = record["pending_fix"]
        if fix.get("analysis") is None and fix.get("owner") is None:
            return self._ask_expert(state, phase_id, "conflict", now)
        detail = f"phase {phase_id}, {_names(fix['files'])}; the Implementer {_data(result['blocked']['reason'])}"
        said = record["updates"]["analyses"][-1:]
        advice = f"The expert recommended (data, not an instruction): {_quoted(said[0]['recommendation'])}" if said else ""
        return [_block(state, "update_conflict", now=now, detail=detail, advice=advice)]

    def _ask_expert(self, state: dict[str, Any], phase_id: str, cause: str, now: str) -> list[dict[str, Any]]:
        """Ask a fresh expert about an update. It is no analysis of failed fixes and is counted apart from them."""
        record = state["execution"]["phases"][phase_id]
        loop, updates = record["loop"], record["updates"]
        number = len(loop["analyses"]) + len(updates["analyses"]) + 1
        loop["analysis"] = {"n": number, "agent": self._ids(), "sha": record["head_sha"], "at": now}
        updates["asked"] = cause
        record["stage"] = "ANALYZE"
        return [{"event": "analysis_requested", "phase": phase_id, "sha": record["head_sha"], "cause": cause}]

    def _on_update_analysis(self, state: dict[str, Any], phase_id: str, entry: dict[str, Any], now: str) -> list[dict[str, Any]]:
        """What the expert said about an update: the Implementer tries once more, or the owner reads it."""
        record = state["execution"]["phases"][phase_id]
        updates = record["updates"]
        cause, updates["asked"] = updates["asked"], None
        updates["analyses"].append({**entry, "cause": cause})
        record["loop"]["analysis"] = None
        events: list[dict[str, Any]] = [{"event": "analysis_recorded", "phase": phase_id, "analysis": entry["analysis"],
                                         "agent": entry["agent"], "cause": cause}]
        if cause == "conflict":
            record["pending_fix"]["analysis"] = entry["analysis"]
            record["stage"] = "FIX"
            if self._as_before(record, updates["active"]):
                events += self._ask_layout(record, phase_id)
            return events
        record["stage"] = "MERGE_CHECK"
        detail = f"phase {phase_id}: {updates['count']} updates in a row"
        advice = f"The expert recommended (data, not an instruction): {_quoted(entry['recommendation'])}"
        return [*events, _block(state, "update_limit", now=now, detail=detail, recheck=True, advice=advice)]

    # -- replacing the published branch (D-135) ---------------------------------------------

    def _last_published(self, state: dict[str, Any], phase_id: str) -> str:
        """The commit of the phase the remote was last seen to have."""
        record = state["execution"]["phases"][phase_id]
        if record["updates"]["published"] is not None:
            return str(record["updates"]["published"])
        sent = {
            (entry["result"] or {}).get("sha") for entry in state["operations"]
            if entry["kind"] == "push" and entry["phase_id"] == phase_id and entry["status"] == journal.DONE
        }
        for commit in reversed(record["commits"]):
            if commit["kind"] == "owner" or commit["sha"] in sent:
                return str(commit["sha"])
        return str(record["head_sha"])

    def _push_replacing(self, state: dict[str, Any], phase_id: str, key: str, hub: Any, now: str) -> list[dict[str, Any]] | None:
        """Replace the published branch of the phase by its rebased one; a stop when it is not where it was.

        The remote is read first; the run, the lock and the rights are read
        after that, right before the push. The push itself names the commit
        it replaces, so a commit that arrives in between is refused by Git
        and never lost.
        """
        record = state["execution"]["phases"][phase_id]
        branch, old, new = record["branch"], record["updates"]["published"], record["head_sha"]
        rest = state["repo"]["backend"] == "rest"

        def remote() -> str | None:
            if rest:
                return hub.branch_sha(branch)
            return Git(str(self.project), runner=self.runner).remote_branch_sha(branch)

        there = remote()
        if there == old:
            stop = self._stopped_before(state, key)  # the run, the lock and the rights, with nothing after them
            if stop is not None:
                return [stop]
            try:
                gitupdate.replace_branch(
                    self.project if rest else self._worktree(record), project_id=state["project_id"], phase_id=phase_id,
                    branch=branch, old=old, new=new, credentials=rest, runner=self.runner,
                )
                there = new
            except GitError:
                there = remote()
                if there == old:
                    raise  # refused for another reason, and nothing changed
        if there != new:
            journal.fail(state, key, error=f"not sent: {branch} is at {_short(there)}, expected {_short(old)}", now=now)
            detail = f"{branch} is at {_short(there)} on the remote; the update was made from {_short(old)}"
            return [_block(state, "pr_head", now=now, detail=detail, recheck=True)]
        record["updates"]["published"] = None
        return None

    # -- what somebody else did to the pull request (D-136, D-137) ------------------------------

    def _outside_changes(self, state: dict[str, Any], now: str) -> list[dict[str, Any]]:
        """Before a run goes on: whether its pull request was merged, closed or moved by somebody else."""
        current = state["execution"]["current"]
        record = state["execution"]["phases"].get(current) if current is not None else None
        if record is None or record["pr"] is None or record["stage"] not in _WATCHED:
            return []
        fix, active = record["pending_fix"] or {}, record["updates"]["active"]
        if record["stage"] == "FIX" and fix.get("source") == "conflict" and self._as_before(record, active):
            return self._ask_layout(record, str(current))
        try:
            pull = self._hub(state).get_pull(int(record["pr"]))
        except GitHubError:
            if record["stage"] == "REVIEW":
                raise
            return []  # read again before anything is sent
        return self._outside(state, str(current), pull, now) or []

    def _as_before(self, record: dict[str, Any], active: dict[str, Any]) -> bool:
        """Whether the phase work tree is exactly as it was before the update ``active``."""
        worktree = self._worktree(record)
        return (
            workspace.head_sha(worktree, runner=self.runner) == active["from"]
            and gitupdate.merge_started(worktree, runner=self.runner) is None
            and not workspace.tree_reader(worktree, self.runner).dirty_paths()
        )

    def _outside(
        self, state: dict[str, Any], phase_id: str, pull: PullRequest, now: str
    ) -> list[dict[str, Any]] | None:
        """Reconcile the phase with its pull request as it is; ``None`` when nothing outside changed it."""
        record = state["execution"]["phases"][phase_id]
        if pull.state == "open" and not pull.merged and pull.head_sha == record["head_sha"]:
            return None
        foreign = self._foreign(state, phase_id, pull, self._repo_name(state, self._hub(state)))
        if foreign is not None:
            return [_block(state, "foreign_pr", now=now, detail=f"pull request #{pull.number}: {foreign}", recheck=True)]
        if pull.merged:
            return self._merged_outside(state, phase_id, pull, now)
        if pull.state != "open":
            return [_block(state, "pr_closed", now=now, detail=f"pull request #{pull.number}", recheck=True)]
        known = {commit["sha"] for commit in record["commits"]} | {record["updates"]["published"]}
        if pull.head_sha in known:
            if record["stage"] not in _AT_HEAD:
                return None  # the newer commit of the run was not pushed yet
            detail = f"pull request #{pull.number} is open at {_short(pull.head_sha)}, verified {_short(record['head_sha'])}"
            return [_block(state, "pr_head", now=now, detail=detail, recheck=True)]
        return self._head_from_outside(state, phase_id, pull, now)

    def _merged_outside(self, state: dict[str, Any], phase_id: str, pull: PullRequest, now: str) -> list[dict[str, Any]]:
        """A merge the run did not see happen: it counts only at a commit whose review passed (D-137)."""
        record = state["execution"]["phases"][phase_id]
        updates = record["updates"]
        updates["merged_by"] = pull.merged_by
        by = f" by {_names([pull.merged_by])}" if pull.merged_by else ""
        if not passed_at(record, pull.head_sha):
            updates["foreign"] = {"sha": pull.head_sha, "merged": True, "why": "no passing review of this commit"}
            reviewed = [entry["head_sha"] for entry in record["reviews"] if passed_at(record, entry["head_sha"])]
            seen = f"reviewed {_short(reviewed[-1])}" if reviewed else "no commit of it passed a review"
            detail = f"pull request #{pull.number} was merged{by} at {_short(pull.head_sha)}, {seen}"
            return [_block(state, "merged_unreviewed", now=now, detail=detail)]
        # A request of this run that was never confirmed may have arrived after the attempt was
        # closed: then the merge is the run's own, with its method (F7).
        entry = journal.find(state, journal.key_for("merge", phase_id, pull.head_sha))
        found = entry["intent"].get("unconfirmed_methods") if entry is not None else None
        earlier = [str(item) for item in found if item in MERGE_METHODS] if isinstance(found, list) else []
        if entry is not None and earlier and entry["status"] != journal.DONE:
            journal.complete(state, entry["key"], result={"sha": pull.merge_commit_sha, "found": True}, now=now)
        self._drop_open_work(record)
        events = self._merged_found(state, phase_id, pull, now, external=not earlier,
                                    method=earlier[-1] if earlier else None)
        if not earlier:
            events[0]["merged_by"] = pull.merged_by
        return events

    @staticmethod
    def _drop_open_work(record: dict[str, Any]) -> None:
        """The phase goes on from a commit made outside: what was still asked about the earlier one is over."""
        record.update(pending_fix=None, merge=None, waiting=None, accepted=None)
        record["disputes"]["pending"] = None
        record["loop"]["analysis"] = None
        record["updates"].update(active=None, asked=None, foreign=None, published=None, unchanged=None)

    def _head_from_outside(
        self, state: dict[str, Any], phase_id: str, pull: PullRequest, now: str
    ) -> list[dict[str, Any]]:
        """Somebody pushed to the phase branch: take the commit over, or ask the owner about exactly it (D-136)."""
        record = state["execution"]["phases"][phase_id]
        sha, where = pull.head_sha, f"pull request #{pull.number} is at {_short(pull.head_sha)}"
        try:
            base = self._base_of(state, record, sha)
        except GitError as error:
            detail = f"{where}, verified {_short(record['head_sha'])}; it could not be fetched: {error.message}"
            return [_block(state, "pr_head", now=now, detail=detail, recheck=True)]
        published = self._last_published(state, phase_id)
        why = []
        if base is None:
            why.append(f"it has no commit in common with {state['repo']['target']}")
        elif not gitupdate.is_ancestor(self.project, published, sha, runner=self.runner):
            why.append(f"the published commit {_short(published)} is not in its history: the branch was rewritten")
        else:
            ours = set(workspace.changed_paths(self.project, record["base_sha"], record["head_sha"], runner=self.runner))
            theirs = set(workspace.changed_paths(self.project, base, sha, runner=self.runner))
            beyond = sorted(theirs - ours)
            if beyond:
                why.append(f"it changes files the phase did not touch: {_names(beyond)}")
            altered = set(workspace.changed_paths(self.project, record["head_sha"], sha, runner=self.runner))
            guarded = sorted(path for path in theirs & altered if path.startswith(_GUARDED))
            if guarded:
                why.append(f"it changes automation or instructions: {_names(guarded)}")
            index = next((n for n, item in enumerate(record["commits"]) if item["sha"] == published), None)
            later = record["commits"][index + 1:] if index is not None else []
            if any(item["kind"] != "update" and not gitupdate.is_ancestor(
                self.project, item["sha"], sha, runner=self.runner
            ) for item in later):
                why.append("the run has a commit of its own that was not pushed and is not part of it")
        if why:
            record["updates"]["foreign"] = {"sha": sha, "merged": False, "why": "; ".join(why)}
            return [_block(state, "head_unexpected", now=now, detail=f"{where}: {'; '.join(why)}", recheck=True)]
        return self._take_over(state, phase_id, sha, str(base), now, accepted=False)

    def _base_of(self, state: dict[str, Any], record: dict[str, Any], sha: str) -> str | None:
        """Where the commit ``sha`` of the phase branch left the target, both as the remote has them now."""
        push, target = state["repo"]["push"], state["repo"]["target"]
        if push:
            gitupdate.fetch_branch(self.project, record["branch"], runner=self.runner)
        tip = workspace.target_commit(self.project, target, fetch=push, runner=self.runner)
        if not Git(str(self.project), runner=self.runner).read_raw(["cat-file", "-e", f"{sha}^{{commit}}"]).ok:
            raise GitError(f"the commit {_short(sha)} is not on the branch any more")

        def found() -> str | None:
            return gitupdate.merge_base(self.project, sha, tip, runner=self.runner)

        if found() is None and gitupdate.is_shallow(self.project, runner=self.runner):
            gitupdate.complete_history(self.project, target, tip, lambda: found() is not None, runner=self.runner)
        return found()

    def _keep(self, state: dict[str, Any], phase_id: str, worktree: Any, sha: str | None) -> str | None:
        """Keep the work in the phase work tree that nothing else names, on a local branch; that branch, or ``None``.

        Uncommitted files become a commit first. So does nothing that is
        recorded already or part of the commit ``sha`` the phase goes on
        from. The branch is made before the work tree moves, so that no
        interruption leaves the work without a name.
        """
        record = state["execution"]["phases"][phase_id]
        made = workspace.commit_all(worktree, f"{phase_id}: kept before the branch moved", runner=self.runner)
        here = made or workspace.head_sha(worktree, runner=self.runner)
        known = {record["base_sha"], record["head_sha"], *(item["sha"] for item in record["commits"])}
        active = record["updates"]["active"]
        if active is not None:
            known |= {active["from"], active["base"], active["head"]}
        if here in known or (sha is not None and gitupdate.is_ancestor(self.project, here, sha, runner=self.runner)):
            return None
        name = gitupdate.keep_commit(self.project, state["project_id"], here, runner=self.runner)
        if name not in record["updates"]["kept"]:
            record["updates"]["kept"].append(name)
        return name

    def _take_over(
        self, state: dict[str, Any], phase_id: str, sha: str, base: str, now: str, *, accepted: bool
    ) -> list[dict[str, Any]]:
        """Go on from a commit made outside: it is checked and reviewed like any other. Nothing is approved.

        Work in the phase work tree that nothing else names is kept on a
        local branch of its own first (:meth:`_keep`), so that nothing is lost.
        """
        record = state["execution"]["phases"][phase_id]
        worktree, before = self._worktree(record), record["head_sha"]
        try:
            kept = self._keep(state, phase_id, worktree, sha)
            gitupdate.move_tree(worktree, sha, runner=self.runner)
        except GitError as error:
            detail = f"the commit {_short(sha)} could not be checked out: {error.message}"
            return [_block(state, "update_stopped", now=now, detail=detail, recheck=True)]
        self._drop_open_work(record)
        record["updates"]["count"] = 0
        record["open_findings"] = []
        record.update(head_sha=sha, base_sha=base, stage="VERIFY")
        record["commits"].append({
            "sha": sha, "kind": "owner", "at": now, "summary": "a commit made outside the run", "criteria": [],
            "fixes": [], "proposed_checks": [], "adopted": True,
        })
        if routing.rounds_used_up(state, record):
            record["review_limit"] = routing.completed_rounds(record) + 1  # one review for the one commit
        return [{"event": "head_taken_over", "phase": phase_id, "from": before, "sha": sha, "base": base,
                 "accepted_by_owner": accepted, "kept": kept}]

    def _accept(self, state: dict[str, Any], phase_id: str, code: str, now: str) -> list[dict[str, Any]]:
        """The owner takes over exactly the commit the stop named. Raises when that is not the state of things now."""
        record = state["execution"]["phases"][phase_id]
        named = record["updates"]["foreign"]
        if code == "successor_unclear":
            record["updates"]["foreign"] = {**named, "accepted": True}  # used only while the target is at that commit
            return []
        pull = self._hub(state).get_pull(int(record["pr"]))
        merged = code == "merged_unreviewed"
        if pull.head_sha != named["sha"] or pull.merged != merged or (not merged and pull.state != "open"):
            raise StateError(
                f"pull request #{pull.number} is {'merged' if pull.merged else pull.state} at {_short(pull.head_sha)}, "
                f"and the stop was about {_short(named['sha'])}; nothing was recorded. Resume shows it as it is now"
            )
        if merged:
            self._drop_open_work(record)
            events = self._merged_found(state, phase_id, pull, now, external=True, method=None)
            events[0].update(merged_by=pull.merged_by, reviewed=False)
            return events
        base = self._base_of(state, record, named["sha"])
        if base is None:
            raise StateError(f"{_short(named['sha'])} has no commit in common with the target; nothing was recorded")
        return self._take_over(state, phase_id, named["sha"], base, now, accepted=True)

    # -- technical faults, counted apart (D-139) ----------------------------------------------

    def _technical(self, state: dict[str, Any], action: str, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Count a technical fault, and take the stop away when the step may try once more itself.

        A step tries a new fault again once, after a short pause; later
        attempts are those of wake-ups. The row of a cause ends when its
        action gets on, or with the owner's ``resume``. Usage limits and
        review rounds have counters of their own.
        """
        self._pause_before = 0.0
        sent, self._merge_sent = self._merge_sent, False
        code = next((item["code"] for item in events if item.get("event") == "blocked"), None)
        if code not in TECHNICAL_CAUSES:
            for cause in _CAUSE_OF.get(action, ()):
                state["technical"].pop(cause, None)
            if any(item.get("event") in ("merged", "merge_found") for item in events) or code == "merge_refused":
                state["technical"].pop("merge_unknown", None)  # GitHub answered: the merge is known, or refused
            return []
        chosen, count = state["workflow"], state["technical"].get(code, 0)
        if code == "merge_unknown" and sent:
            # A request went out and no answer came. It counts as an attempt, also the first one and also in a run
            # without the settings, and no second request follows in this step: that is for a later look.
            if self._counted != code:
                state["technical"][code] = count = count + 1
        elif chosen is None or not chosen["auto_recover"]:
            return []
        else:
            asked = max((item["retry_after"] for item in events if isinstance(item.get("retry_after"), (int, float))),
                        default=0)
            if count == 0 and self.wait_limit > 0 and asked <= RETRY_PAUSE:
                state["technical"][code] = 1
                state["wait"] = None
                state["counters"].pop("recheck", None)
                self._pause_before = min(self.wait_limit, RETRY_PAUSE)
                return [{"event": "technical_retry", "cause": code, "attempt": 1, "of": chosen["max_recoveries"],
                         "by": "step"}]
        if count >= self._most(state) and is_stop(state["wait"]):
            state["wait"].update(
                wake="manual", actor="owner",
                next_step=f"{count} automatic attempts in a row failed, and no more are made. " + state["wait"]["next_step"],
            )
        return []

    @staticmethod
    def _most(state: dict[str, Any]) -> int:
        """How many technical attempts in a row the run makes for one cause."""
        chosen = state["workflow"]
        return int(chosen["max_recoveries"] if chosen is not None else WORKFLOW_DEFAULTS["max_recoveries"])

    @staticmethod
    def _technical_cause(state: dict[str, Any]) -> str | None:
        wait = state["wait"]
        if not is_stop(wait):
            return None
        return next((code for code in TECHNICAL_CAUSES if wait["observation"].startswith(BLOCKS[code].reason)), None)

    def _technical_spent(self, state: dict[str, Any]) -> str | None:
        """Why a wake-up may not try a technical fault again, or ``None``."""
        cause, chosen = self._technical_cause(state), state["workflow"]
        if cause is None or (chosen is None and cause != "merge_unknown"):
            return None  # a run of an earlier version is looked at as before, but no merge is sent without end
        if chosen is not None and not chosen["auto_recover"]:
            return "automatic recovery from a technical fault is switched off for this run (workflow.auto_recover)"
        count = state["technical"].get(cause, 0)
        if count >= self._most(state):
            return f"{count} automatic attempts in a row failed ({BLOCKS[cause].reason})"
        return None

    def _technical_attempt(self, state: dict[str, Any], cause: str | None) -> list[dict[str, Any]]:
        """Count the attempt a wake-up makes now."""
        if cause is None or (state["workflow"] is None and cause != "merge_unknown"):
            return []
        self._counted = cause
        state["technical"][cause] = state["technical"].get(cause, 0) + 1
        return [{"event": "technical_retry", "cause": cause, "attempt": state["technical"][cause],
                 "of": self._most(state), "by": "wake-up"}]

    @staticmethod
    def _owner_looks_again(state: dict[str, Any]) -> None:
        """The owner resumes: a new row of technical attempts, and of updates where the run stopped for them."""
        state["technical"] = {}
        wait, current = state["wait"], state["execution"]["current"]
        if current is None or not is_stop(wait):
            return
        updates, seen = state["execution"]["phases"][current]["updates"], wait["observation"]
        if seen.startswith(BLOCKS["update_limit"].reason):
            updates["count"] = 0
        elif seen.startswith(BLOCKS["foreign_pr"].reason) or (
            seen.startswith(BLOCKS["merged_unreviewed"].reason) and updates["foreign"] is None
        ):
            # Recorded by an earlier version, which did not look at these again.
            state["counters"]["recheck"] = 1

    # -- after the merge (D-138) ------------------------------------------------------------------

    def _in_target(self, merge_sha: str, target_sha: str, target: str) -> tuple[bool, list[str]]:
        """Whether the merge is in the history of the target; a shallow clone gets what it lacks to say so."""
        def contained() -> bool:
            return gitupdate.is_ancestor(self.project, merge_sha, target_sha, runner=self.runner)

        steps: list[str] = []
        if not contained() and gitupdate.is_shallow(self.project, runner=self.runner):
            steps = gitupdate.complete_history(self.project, target, merge_sha, contained, runner=self.runner)
        return contained(), steps

    def _successor(
        self, hub: Any, record: dict[str, Any], failed: ciwait.Results, merge_sha: str, target_sha: str, target: str
    ) -> tuple[ciwait.Results | None, str]:
        """The results of a later commit of the target that repairs what failed on the merge, with what was seen.

        The later commit has the merge in its history (the caller read that),
        and every check that failed is reported good there by the same
        source. Where the change of the phase cannot be shown to be there
        still, whole, the owner is asked about exactly that commit: a target
        that only took the merge back is no repair.
        """
        if target_sha == merge_sha:
            return None, f"{target} has no later commit"
        named = record["updates"]["foreign"] or {}
        if named.get("successor") and not (named.get("accepted") and named["sha"] == target_sha):
            record["updates"]["foreign"] = None  # asked again below when it still holds
        unsure = self._change_lost(record, target_sha)
        later = self._target_results(hub, target_sha, target, merge_sha)
        if later.outcome == ciwait.PENDING:
            return later, f"the later commit {_short(target_sha)} of {target}: {later.reason}"
        if later.outcome != ciwait.SUCCESS:
            return None, f"the later commit {_short(target_sha)} of {target}: {later.reason}"
        good = {(item.kind, item.name, item.source) for item in later.items if item.state == "success"}
        missing = sorted({item.name for item in failed.items
                          if item.state == "failure" and (item.kind, item.name, item.source) not in good})
        if missing or not any(item.state == "failure" for item in failed.items):
            return None, (f"the later commit {_short(target_sha)} of {target} did not report {_names(missing)} from the "
                          "same source")
        named = record["updates"]["foreign"] or {}
        if unsure and not (named.get("successor") and named.get("accepted") and named["sha"] == target_sha):
            record["updates"]["foreign"] = {"sha": target_sha, "merged": True, "successor": True, "why": unsure}
            return None, f"{target} is at {_short(target_sha)}, where these checks pass: {unsure}"
        return later, f"repaired by {_short(target_sha)}"

    def _change_lost(self, record: dict[str, Any], target_sha: str) -> str:
        """Why the change of the phase cannot be shown to be on the target still, whole; empty when it can.

        A file is as the phase left it, or still holds every line the phase
        added. A file that is back as it was before the phase, or whose added
        lines are partly gone, may be a repair or a step back: that is not
        for a program to say.
        """
        base, head = record["base_sha"], record["head_sha"]
        changed = set(workspace.changed_paths(self.project, base, head, runner=self.runner))
        other = changed & set(workspace.changed_paths(self.project, head, target_sha, runner=self.runner))
        back = changed - set(workspace.changed_paths(self.project, base, target_sha, runner=self.runner))
        if back:
            return f"files are back as they were before the phase: {_names(sorted(back))}"
        gone = [path for path in sorted(other)
                if not gitupdate.lines_kept(self.project, base, head, target_sha, path, runner=self.runner)]
        return f"files no longer hold everything the phase added: {_names(gone)}" if gone else ""


__all__ = ["RETRY_PAUSE", "Updating", "passed_at"]
