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

import copy
import os
from typing import TYPE_CHECKING, Any

from gvidanto import ciwait, gate, gitupdate, journal, material, risk, routing, workspace
from gvidanto import grants as rights
from gvidanto.blocks import BLOCKS, _block, _data, _quoted, _short, is_stop
from gvidanto.errors import GitError, GitHubError, ProjectError, StateError, ToolTimeout, ValidationError
from gvidanto.gitio import Git
from gvidanto.state import MERGE_METHODS, TECHNICAL_CAUSES, WORKFLOW_DEFAULTS, phase_plan
from gvidanto.textutil import quoted_names, squeeze

if TYPE_CHECKING:
    from gvidanto.github import PullRequest

#: The stages in which a pull request exists and the run itself does not read it again before it goes on.
_WATCHED = ("IMPLEMENT", "VERIFY", "PR", "REVIEW", "FIX", "DISPUTE", "ANALYZE")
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


def answerable_again(wait: dict[str, Any]) -> bool:
    """Whether a stop still waits for its answer when the change that hid it is gone."""
    return any(wait["observation"].startswith(BLOCKS[code].reason)
               for code in ("loop", "dispute_unsettled", "update_conflict"))


def passed_at(record: dict[str, Any], head: str, *, any_plan: bool = False) -> bool:
    """Whether the latest complete review round of exactly ``head`` passed, with every review it needed.

    A report that was replaced because it could not judge does not count, and
    a round with a blocking finding of such a report has not passed. A round
    before the last change of the plan judged another plan: it counts only
    with ``any_plan``.
    """
    rounds: dict[int, list[dict[str, Any]]] = {}
    for entry in record["reviews"]:
        if entry["head_sha"] == head and (any_plan or not routing.is_void(record, entry["round"])):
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
        if routing.brought(record, number):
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
        scratch = self.store.run_dir(state["project_id"]) / "update"
        try:
            with self._held(state):  # a large repository takes long to copy and to merge
                found = gitupdate.compute(
                    self.project, scratch=scratch, head=active["from"],
                    old_base=active["base_from"], base=active["base"], method=active["method"],
                    branches=(target, record["branch"]),
                    message=f"{phase_id}: bring the branch up to date with {target}",
                    whole_message=squeeze(f"{phase_id}: {phase_plan(state, phase_id)['title']}"), runner=self.runner,
                )
        except (GitError, ProjectError, ToolTimeout) as error:
            return [_block(state, "update_stopped", now=now, detail=error.message, recheck=True)]
        if found.problem == "empty":
            detail = f"{target} at {_short(active['base'])} holds the whole change of the phase already"
            return [_block(state, "update_stopped", now=now, detail=detail, recheck=True)]
        record["updates"]["active"] = active
        active.update(automatic=found.automatic, files=list(found.files))
        if found.head is None:
            active["state"] = "laying"
            self._note_update(state, phase_id, now)
            return self._lay_out(state, phase_id, now)
        active.update(head=found.head, state="moving")
        self._note_update(state, phase_id, now)
        try:
            with self._held(state):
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
        lease = self._take_lease(state, self.clock())
        self.store.save(state, expected_revision=state["revision"], events=[*lease, event])
        self._stored_lease = state["lease"]

    def _interrupted_update(self, state: dict[str, Any], phase_id: str, now: str) -> list[dict[str, Any]] | None:
        """Go on with an update that was interrupted; ``None`` when nothing of it was done.

        What the work tree shows decides: as it was, finished, or where the
        conflict is laid out, which is repeated and refused by Git over a
        change somebody made. Anything else is not guessed at and not
        cleaned away: the run stops and names it.
        """
        record = state["execution"]["phases"][phase_id]
        active, worktree = record["updates"]["active"], self._worktree(record)
        here = workspace.head_sha(worktree, runner=self.runner)
        # Where Git was cut off while it wrote the files of a commit, what it wrote is taken back first.
        writing = active["head"] if active["state"] == "moving" else (
            active["base"] if active["method"] == "rebase" and here == active["from"] else active["automatic"])
        if writing is not None and active["state"] in ("moving", "laying"):
            gitupdate.undo_partial(worktree, writing, runner=self.runner)
        clean = not workspace.tree_reader(worktree, self.runner).dirty_paths()
        merging = gitupdate.merge_started(worktree, runner=self.runner)
        on_base = active["method"] == "rebase" and here == active["base"]
        if active["state"] == "again" and (here == active["from"] or on_base) and clean and merging is None:
            return self._lay_out_again(state, phase_id, now)
        if here == active["from"] and clean and merging is None:
            record["updates"]["active"] = None
            return None
        if active["state"] == "moving":
            if here == active["head"] and clean:
                return self._updated(state, phase_id, here, now)
        elif active["automatic"] is not None and (
            on_base or (active["method"] == "merge" and here == active["from"] and merging == active["base"])
        ):
            return self._lay_out(state, phase_id, now)
        detail = f"an update was interrupted, and the phase work tree at {_short(here)} is neither as before nor finished"
        return [_block(state, "update_stopped", now=now, detail=detail, recheck=True)]

    def _lay_out(self, state: dict[str, Any], phase_id: str, now: str) -> list[dict[str, Any]]:
        """Put both sides of a conflict into the phase work tree, for the Implementer."""
        record = state["execution"]["phases"][phase_id]
        active, worktree = record["updates"]["active"], self._worktree(record)
        try:
            with self._held(state):
                # Both moves are looked at before the first one is made.
                gitupdate.keep_untracked(worktree, active["automatic"], runner=self.runner)
                start = self._start_of(active)
                if workspace.head_sha(worktree, runner=self.runner) != start:
                    gitupdate.move_tree(worktree, start, runner=self.runner)
                gitupdate.lay_out_conflict(worktree, method=active["method"], start=start, base=active["base"],
                                           automatic=active["automatic"], runner=self.runner)
        except GitError as error:
            return [_block(state, "update_stopped", now=now, detail=error.message, recheck=True)]
        return self._conflict_laid_out(state, phase_id)

    @staticmethod
    def _start_of(active: dict[str, Any]) -> str:
        """The commit a conflict is laid out on, and its resolution is committed on."""
        return str(active["base"] if active["method"] == "rebase" else active["from"])

    def _update_message(self, state: dict[str, Any], phase_id: str) -> str:
        active = state["execution"]["phases"][phase_id]["updates"]["active"]
        if active["method"] == "merge":
            return f"{phase_id}: bring the branch up to date with {state['repo']['target']}"
        # The commits of the phase become one commit on the new base.
        return squeeze(f"{phase_id}: {phase_plan(state, phase_id)['title']}")

    def _conflict_laid_out(self, state: dict[str, Any], phase_id: str) -> list[dict[str, Any]]:
        record = state["execution"]["phases"][phase_id]
        active = record["updates"]["active"]
        worktree, earlier = self._worktree(record), record["pending_fix"] or {}
        files = active["files"]
        markers = gitupdate.conflict_markers(worktree, files, (active["from"], active["base"]), runner=self.runner)
        # Without a marker nothing in the file shows that it is open: the result has to say what became of it.
        silent = [name for name in files if not markers.get(name) and os.path.lexists(worktree / name)]
        active.update(state="conflict", markers=markers, silent=silent)
        # Laid out again (another checkout), the conflict keeps what an expert or the owner already said about it.
        said = {key: earlier[key] for key in ("analysis", "owner") if earlier.get("source") == "conflict" and key in earlier}
        record["pending_fix"] = {"source": "conflict", "sha": active["from"], "base": active["base"], "files": files,
                                 **said}
        record["stage"] = "FIX"
        # The same conflict in a work tree that lost it is no second conflict in the history of the run.
        name = "update_laid_out" if active.get("again") else "update_conflict"
        return [{"event": name, "phase": phase_id, "from": active["from"], "base": active["base"],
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
        active = {**record["updates"]["active"], "state": "laying", "files": [], "markers": {}, "automatic": None,
                  "again": True}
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
        old, old_base, base, files = active["from"], active["base_from"], active["base"], active["files"]
        if not self._in_history(state, phase_id, base, head):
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
        if result is not None:
            # Work nobody could make again: it is never dropped for a commit from outside, and the reviewer is told.
            record["commits"][-1]["conflict"] = {
                "files": files, "kept": result["conflicts"],
                "deleted": [item["path"] for item in result["file_operations"]],
            }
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
        start, here = self._start_of(active), workspace.head_sha(worktree, runner=self.runner)
        if self._conflict_gone(record, active):
            return self._given_up(state, phase_id, now)
        if not self._in_history(state, phase_id, start, here):
            raise StateError(f"the branch of phase {phase_id} is at {_short(here)}, not where the conflict began")
        merging = active["method"] == "merge" and not self._in_history(state, phase_id, active["base"], here)
        # What counts is what the files hold now, whoever staged or committed them on the way.
        try:
            changed = gitupdate.changed_since(worktree, active["automatic"], runner=self.runner)
        except GitError as error:
            raise StateError(f"the resolution could not be compared with the automatic merge: {error.message}") from None
        outside = sorted(changed - set(active["files"]))
        dropped = [item["path"] for item in result["file_operations"] if item["op"] == "delete"]
        sides = {"phase": active["from"], "target": active["base"]}
        chosen = {item["path"]: item["keep"] for item in result["conflicts"]}
        problems = [f"{name}: a conflict marker is left"
                    for name in gitupdate.left_markers(worktree, active["markers"]) if name not in dropped]
        problems += [f"{name}: not one of the files that conflict; undo the change there" for name in outside]
        problems += [f"file_operations: {item['op']} {item['path']}: here only a file that conflicts can be deleted"
                     for item in result["file_operations"] if item["op"] != "delete" or item["path"] not in active["files"]]
        problems += [f"{name}: it conflicts and has no markers; name it in conflicts with the side to keep, or in "
                     "file_operations to delete it" for name in active["silent"]
                     if name not in changed and name not in chosen and name not in dropped]
        for name, side in chosen.items():
            if name not in active["silent"] or name in dropped:
                problems.append(f"conflicts: {name}: only a file that conflicts, has no markers and is not deleted is "
                                "named here; edit any other file itself")
            elif (side == "merged") == any(
                gitupdate.has_file(self.project, sha, name, runner=self.runner) for sha in sides.values()
            ):
                # A side moved the directory: Git put a file where neither side has one.
                problems.append(f"conflicts: {name}: merged is for a file at a place where neither side has one, and "
                                "phase or target for any other")
            elif side == "merged" and name.endswith(("~HEAD", f"~{active['from']}", f"~{active['base']}")):
                problems.append(f"conflicts: {name}: this name is Git's, for a file whose place is a directory on the "
                                "other side; delete it, or report the conflict as blocked")
            elif side != "merged" and name in changed and name in gitupdate.changed_since(worktree, sides[side], runner=self.runner):
                problems.append(f"conflicts: {name}: it was changed in the work tree as well; do one of the two")
        problems += [f"{name}: a directory is not deleted here" for name in {*dropped, *chosen}
                     if (worktree / name).is_dir() and not (worktree / name).is_symlink()]
        if problems:
            raise ValidationError("the conflict is not resolved", problems=problems[:20])
        self._claim(state)  # the work tree is changed and committed now
        for name in dropped:  # one side deleted the file, and the resolution goes with it
            if os.path.lexists(worktree / name):
                os.unlink(worktree / name)
        for name, side in chosen.items():
            if side != "merged":
                gitupdate.put_side(worktree, sides[side], name, runner=self.runner)
        head = workspace.commit_all(worktree, self._update_message(state, phase_id), merging=merging, runner=self.runner)
        head = head or here
        if head == start:
            raise ValidationError("the conflict is not resolved", problems=["the result keeps nothing of the phase"])
        return self._updated(state, phase_id, head, now, result=result)

    def _conflict_gone(self, record: dict[str, Any], active: dict[str, Any]) -> bool:
        """Whether the phase work tree does not have the laid-out conflict (any more): put back, or another checkout."""
        worktree = self._worktree(record)
        here = workspace.head_sha(worktree, runner=self.runner)
        if active["method"] == "merge":
            return (gitupdate.merge_started(worktree, runner=self.runner) != active["base"]
                    and not gitupdate.is_ancestor(self.project, active["base"], here, branches=(record["branch"],),
                                                  runner=self.runner))
        if here == active["from"]:
            return True
        # The layout is staged. Where Git put nothing together by itself, the start is the layout.
        return (here == active["base"] and not gitupdate.staged(worktree, runner=self.runner)
                and not gitupdate.same_files(self.project, active["base"], active["automatic"], runner=self.runner))

    def _given_up(self, state: dict[str, Any], phase_id: str, now: str) -> list[dict[str, Any]]:
        """The Implementer put the conflict back: what is there is kept, and it is laid out once more.

        A commit now would lack one of the two sides. Done a second time, it
        counts as a conflict the Implementer could not resolve.
        """
        record = state["execution"]["phases"][phase_id]
        active, worktree = record["updates"]["active"], self._worktree(record)
        kept, start = self._keep(state, phase_id, worktree, None), self._start_of(active)
        if workspace.head_sha(worktree, runner=self.runner) != start:
            gitupdate.move_tree(worktree, start, runner=self.runner)
        active["given_up"] = active.get("given_up", 0) + 1
        if active["given_up"] > 1:
            blocked = {"reason": "put the conflict back instead of resolving it, more than once"}
            events = self._conflict_failed(state, phase_id, {"blocked": blocked}, now)
        else:
            events = self._ask_layout(record, phase_id)
        events[0]["kept"] = kept
        return events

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
            if self._put_back(record, updates["active"]):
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
            return self._remote_tip(state, hub, branch)

        there = remote()
        if there == old:
            stop = self._stopped_before(state, key)  # the run, the lock and the rights, with nothing after them
            if stop is not None:
                return [stop]
            try:
                with self._request(state, key, f"the replacement of {branch} by {_short(new)}") as said:
                    gitupdate.replace_branch(
                        self.project if rest else self._worktree(record), project_id=state["project_id"],
                        phase_id=phase_id, branch=branch, old=old, new=new, credentials=rest, runner=self.runner,
                    )
                    said("the remote took it")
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

    def _push_refused(
        self, state: dict[str, Any], phase_id: str, key: str, hub: Any, now: str
    ) -> list[dict[str, Any]] | None:
        """An ordinary push failed: what the branch holds now decides (D-136).

        ``None`` when the commit is there after all. When somebody pushed
        meanwhile, nothing of them or of the run is lost, and their commit is
        taken over or shown to the owner. Raises when the branch is as the
        run left it: the push failed for another reason and can be repeated.
        """
        record = state["execution"]["phases"][phase_id]
        branch, head = record["branch"], record["head_sha"]
        there = self._remote_tip(state, hub, branch)
        if there == head:
            return None
        if there is None or there in {commit["sha"] for commit in record["commits"]}:
            raise
        journal.fail(state, key, error=f"refused: {branch} is at {_short(there)}", now=now)
        if record["pr"] is not None:
            found = self._outside(state, phase_id, hub.get_pull(int(record["pr"])), now)
            if found is not None:
                return found
        detail = f"{branch} is at {_short(there)} on the remote, and the run did not make that commit"
        return [_block(state, "pr_head", now=now, detail=detail, recheck=True)]

    # -- what somebody else did to the pull request (D-136, D-137) ------------------------------

    def _outside_changes(self, state: dict[str, Any], now: str, *, stopped: bool = False) -> list[dict[str, Any]]:
        """Before a run goes on: whether its pull request was merged, closed or moved by somebody else.

        ``stopped`` is said of a run that stands at a stop for the owner: it
        goes on only from a change on GitHub, and stays where it is when
        there is none or GitHub cannot be read. The same holds while such a
        stop is kept behind another one (:meth:`_look_behind_stop`): it
        comes back when nothing is left of the change.
        """
        current = state["execution"]["current"]
        record = state["execution"]["phases"].get(current) if current is not None else None
        if record is None or record["pr"] is None or record["stage"] not in _WATCHED:
            return []
        fix, active, held = record["pending_fix"] or {}, record["updates"]["active"], record["updates"]["held"]
        waits = stopped or held is not None
        if not waits and record["stage"] == "FIX" and fix.get("source") == "conflict" and self._put_back(record, active):
            return self._ask_layout(record, str(current))
        try:
            pull = self._hub(state).get_pull(int(record["pr"]))
            found = self._outside(state, str(current), pull, now) or []
        except GitHubError:
            if record["stage"] == "REVIEW" and not waits:
                raise
            found = []  # read again before anything is sent
        if held is not None and not found and not stopped:
            state["wait"], record["updates"]["held"] = held, None
            found = [{"event": "stop_restored", "phase": current, "observation": held["observation"]}]
        return found

    def _look_behind_stop(
        self, state: dict[str, Any], now: str
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """What the owner did on GitHub while the run stands at a stop that is not read again by itself.

        The state to go on from and what happened; the same state and nothing
        when the pull request is as the run knows it. When the change ends in
        a stop of its own, the one that stood is kept: a pull request that is
        opened again, or a branch put back, answers no loop protection.
        """
        looked = copy.deepcopy(state)
        wait, looked["wait"] = looked["wait"], None
        found = self._outside_changes(looked, now, stopped=True)
        if not found or (is_stop(looked["wait"]) and looked["wait"]["observation"] == wait["observation"]):
            return state, []
        updates = looked["execution"]["phases"][looked["execution"]["current"]]["updates"]
        if is_stop(looked["wait"]) and updates["held"] is None and answerable_again(wait):
            updates["held"] = wait
        return looked, found

    def _changed_behind(self, state: dict[str, Any], phase_id: str, code: str, choice: str) -> tuple[str, str]:
        """What the owner did not see when they answered a stop, or nothing, and how the pull request is, in words."""
        record = state["execution"]["phases"][phase_id]
        if record["pr"] is None:
            return "", "no pull request was opened"
        number = int(record["pr"])
        try:
            pull = self._hub(state).get_pull(number)
        except GitHubError:
            return "", f"how pull request #{number} is now could not be read"
        updates = record["updates"]
        named = (updates["foreign"] or {}).get("sha")
        known = {commit["sha"] for commit in record["commits"]} | {record["head_sha"], updates["published"], named}
        words = "is merged" if pull.merged else "stays open" if pull.state == "open" else "is closed without a merge"
        changed = ""
        if pull.merged and code != "merged_unreviewed":
            changed = f"was merged at {_short(pull.head_sha)}" + (f" by {_names([pull.merged_by])}" if pull.merged_by else "")
        elif pull.head_sha not in known:
            changed = f"is at {_short(pull.head_sha)}, a commit the run does not know"
        elif pull.state != "open" and not pull.merged and choice != "stop-phase":
            changed = "was closed without a merge"
        return f"pull request #{number} {changed}" if changed else "", f"pull request #{number} {words}"

    def _put_back(self, record: dict[str, Any], active: dict[str, Any]) -> bool:
        """Whether the conflict is gone and nothing in the phase work tree would be lost by laying it out again."""
        worktree = self._worktree(record)
        return (
            self._conflict_gone(record, active)
            and workspace.head_sha(worktree, runner=self.runner) in (active["from"], self._start_of(active))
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
            if passed_at(record, pull.head_sha, any_plan=True):
                seen = "which was reviewed before the plan of the phase changed"
            detail = f"pull request #{pull.number} was merged{by} at {_short(pull.head_sha)}, {seen}"
            return [_block(state, "merged_unreviewed", now=now, detail=detail)]
        # A request of this run that was never confirmed may have arrived after the attempt was
        # closed: then the merge is the run's own, with its method (F7).
        entry = journal.find(state, journal.key_for("merge", phase_id, pull.head_sha))
        found = entry["intent"].get("unconfirmed_methods") if entry is not None else None
        earlier = [str(item) for item in found if item in MERGE_METHODS] if isinstance(found, list) else []
        if entry is not None and entry["status"] in (journal.INTENDED, journal.UNKNOWN):
            earlier.append(entry["intent"]["method"])  # it was never said what became of that request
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
        record["updates"].update(active=None, asked=None, foreign=None, published=None, unchanged=None,
                                 held=None)

    def _head_from_outside(
        self, state: dict[str, Any], phase_id: str, pull: PullRequest, now: str
    ) -> list[dict[str, Any]]:
        """Somebody pushed to the phase branch: take the commit over, or ask the owner about exactly it (D-136)."""
        record = state["execution"]["phases"][phase_id]
        sha, where = pull.head_sha, f"pull request #{pull.number} is at {_short(pull.head_sha)}"
        try:
            base = self._base_of(state, record, sha)
            why = self._not_ours_to_take(state, phase_id, sha, base)
        except GitError as error:
            detail = f"{where}, verified {_short(record['head_sha'])}; it could not be fetched and judged: {error.message}"
            return [_block(state, "pr_head", now=now, detail=detail, recheck=True)]
        if why:
            record["updates"]["foreign"] = {"sha": sha, "merged": False, "why": "; ".join(why)}
            return [_block(state, "head_unexpected", now=now, detail=f"{where}: {'; '.join(why)}", recheck=True)]
        return self._take_over(state, phase_id, sha, str(base), now, accepted=False)

    def _in_history(self, state: dict[str, Any], phase_id: str, older: str, newer: str) -> bool:
        """Whether ``older`` is in the history of ``newer``, commits of this phase or its target; raises when unproven."""
        branches = (state["execution"]["phases"][phase_id]["branch"], state["repo"]["target"])
        return gitupdate.is_ancestor(self.project, older, newer, branches=branches, runner=self.runner)

    def _not_ours_to_take(self, state: dict[str, Any], phase_id: str, sha: str, base: str | None) -> list[str]:
        """Why the run does not take over the commit ``sha`` from outside by itself; empty when it does."""
        record, published = state["execution"]["phases"][phase_id], self._last_published(state, phase_id)
        why = []
        if base is None:
            why.append(f"it has no commit in common with {state['repo']['target']}")
        elif not self._in_history(state, phase_id, published, sha):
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
            if any((item["kind"] != "update" or item.get("conflict")) and not self._in_history(
                state, phase_id, item["sha"], sha) for item in later):
                why.append("the run has a commit of its own that was not pushed and is not part of it")
        return why

    def _base_of(self, state: dict[str, Any], record: dict[str, Any], sha: str) -> str | None:
        """Where the commit ``sha`` of the phase branch left the target, both as the remote has them now.

        Raises when a boundary of a shallow clone could hide a newer common
        commit: an older one would bring back what the target took out since.
        """
        push, target = state["repo"]["push"], state["repo"]["target"]
        if push:
            gitupdate.fetch_branch(self.project, record["branch"], runner=self.runner)
        tip = workspace.target_commit(self.project, target, fetch=push, runner=self.runner)
        if not Git(str(self.project), runner=self.runner).read_raw(["cat-file", "-e", f"{sha}^{{commit}}"]).ok:
            raise GitError(f"the commit {_short(sha)} is not on the branch any more")
        return gitupdate.merge_base(self.project, sha, tip, branches=(target, record["branch"]), runner=self.runner)

    def _keep(self, state: dict[str, Any], phase_id: str, worktree: Any, sha: str | None) -> str | None:
        """Keep the work in the phase work tree that nothing else names, on a local branch; that branch, or ``None``.

        Uncommitted files become a commit first. Only what is part of the
        commit ``sha`` the phase goes on from, of the published commit or of
        the target needs no name: that a commit is recorded in the state
        keeps no object of Git. The branch is made before the work tree
        moves, so that no interruption leaves the work without a name.
        """
        self._claim(state)  # two sessions that keep and move at once would lose one of the two
        record = state["execution"]["phases"][phase_id]
        named = {sha, self._last_published(state, phase_id), record["base_sha"]}
        active = record["updates"]["active"]
        untouched = active is not None and active["state"] == "conflict" and (
            not self._conflict_gone(record, active)
            and not gitupdate.changed_since(worktree, active["automatic"], runner=self.runner)
        )
        merging = gitupdate.merge_started(worktree, runner=self.runner) is not None  # ended by the commit as well
        made = workspace.commit_all(worktree, f"{phase_id}: kept before the branch moved", merging=merging,
                                    runner=self.runner)
        here = made or workspace.head_sha(worktree, runner=self.runner)
        if active is not None:
            # What the module made itself and nobody touched can be made again.
            named |= {active["base"], active["head"], here if untouched else None}
        first = None
        # The recorded head as well: somebody may have moved the branch off it.
        for commit in dict.fromkeys((here, record["head_sha"])):
            # Where a shallow clone does not show it, the commit gets a name it may not need: nothing is lost by that.
            if any(gitupdate.seen_ancestor(self.project, commit, item, runner=self.runner) for item in named if item):
                continue
            name = gitupdate.keep_commit(self.project, state["project_id"], commit, runner=self.runner)
            named.add(commit)
            if name not in record["updates"]["kept"]:
                record["updates"]["kept"].append(name)
            first = first or name
        return first

    def _void_update(self, state: dict[str, Any], phase_id: str) -> None:
        """The plan of the phase changed: an update under way is given up, and the phase is at its recorded commit.

        What somebody worked on is kept by name. A review that passed
        measured the plan before, so the next one is no short one.
        """
        record = state["execution"]["phases"][phase_id]
        updates = record["updates"]
        updates["unchanged"] = None
        if updates["active"] is None:
            return
        worktree = self._worktree(record)
        try:
            self._keep(state, phase_id, worktree, None)
            gitupdate.move_tree(worktree, record["head_sha"], runner=self.runner)
        except GitError as error:
            raise StateError(
                f"the update of phase {phase_id} under way could not be taken back: {error.message}; the plan was not changed"
            ) from None
        updates.update(active=None, asked=None)
        record["pending_fix"] = None

    def _take_over(
        self, state: dict[str, Any], phase_id: str, sha: str, base: str, now: str, *, accepted: bool
    ) -> list[dict[str, Any]]:
        """Go on from a commit made outside: it is checked and reviewed like any other. Nothing is approved.

        Work in the phase work tree that nothing else names is kept on a
        local branch of its own first (:meth:`_keep`), so that nothing is lost.
        """
        record = state["execution"]["phases"][phase_id]
        routing.carry_on(record, [item["id"] for item in phase_plan(state, phase_id)["criteria"]])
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
        # What the plan asks for since it changed is still to be made.
        record.update(head_sha=sha, base_sha=base, stage="IMPLEMENT" if record["stage"] == "IMPLEMENT" else "VERIFY")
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
            self._measure_merged(state, record, pull, now)
            events = self._merged_found(state, phase_id, pull, now, external=True, method=None)
            events[0].update(merged_by=pull.merged_by, reviewed=False)
            return events
        base = self._base_of(state, record, named["sha"])
        if base is None:
            raise StateError(f"{_short(named['sha'])} has no commit in common with the target; nothing was recorded")
        return self._take_over(state, phase_id, named["sha"], base, now, accepted=True)

    def _measure_merged(self, state: dict[str, Any], record: dict[str, Any], pull: PullRequest, now: str) -> None:
        """Make the record name the change that was merged: what it needs as evidence is decided by its files."""
        head, base = pull.head_sha, None
        try:
            base = self._base_of(state, record, head)
        except GitError:
            pass  # the branch is gone after the merge, or a shallow clone cannot say where it began
        if base is None or gitupdate.seen_ancestor(self.project, head, base, runner=self.runner):
            # Merged with its own commit, the head is in the target itself, or it is not there to be read. Everything
            # the target gained since the phase began is more than the phase, and never less.
            tip = pull.merge_commit_sha
            if workspace.is_commit_sha(tip):  # behind the boundary of a shallow clone when the target went on
                workspace.recover_commit(self.project, str(tip), branches=(state["repo"]["target"],), runner=self.runner)
            if not workspace.is_commit_sha(tip) or not Git(str(self.project), runner=self.runner).read_raw(
                ["cat-file", "-e", f"{tip}^{{commit}}"]
            ).ok:
                raise StateError(f"the merged commit of pull request #{pull.number} could not be read; nothing was "
                                 "recorded. Fetch the target branch and answer again")
            head, base = str(tip), record["base_sha"]
        record.update(head_sha=head, base_sha=base)
        record["commits"].append({
            "sha": head, "kind": "owner", "at": now, "summary": "merged outside the run, not reviewed by it",
            "criteria": [], "fixes": [], "proposed_checks": [], "adopted": True,
        })

    def _left_to_remote(self, state: dict[str, Any], phase_id: str) -> bool:
        """Whether only a remote result can show that the code of a merge from outside works (F06).

        The gate asks for one before the run merges. A merge somebody else
        made did not pass the gate, so it is asked for after the merge.
        """
        record = state["execution"]["phases"][phase_id]
        if not record["merge"]["external"] or not state["planning"]["evidence"]:
            return False
        if any(check["argv"] in state["agreed_checks"] for check in phase_plan(state, phase_id)["checks"]):
            return False
        return bool(material.read_change(workspace.raw_changes(
            self.project, record["base_sha"], record["head_sha"], runner=self.runner)).automated())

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
            # A request went out and no answer came. It was counted before it was sent (:meth:`_count_request`),
            # and no second request follows in this step: that is for a later look.
            pass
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

    def _count_request(self, state: dict[str, Any], number: int, now: str) -> list[dict[str, Any]] | None:
        """Count a merge request before it is sent, or a stop when no further one may be sent.

        The count is stored with the intent of the request, so that it
        holds when the process dies before an answer. It counts from the
        first request, and in a run without the settings as well.
        """
        cause, chosen = "merge_unknown", state["workflow"]
        if self._counted == cause:
            return None  # the wake-up counted this attempt
        count = state["technical"].get(cause, 0)
        if count >= (1 if chosen is not None and not chosen["auto_recover"] else self._most(state)):
            detail = f"pull request #{number}: {count} requests to merge it were sent in a row, and none was confirmed"
            return [_block(state, cause, now=now, detail=detail, recheck=True)]
        state["technical"][cause] = count + 1
        self._counted = cause
        self._request_counted = True
        return None

    def _uncount_request(self, state: dict[str, Any]) -> None:
        """The request that was counted was not sent after all."""
        left = state["technical"].get("merge_unknown", 0) - 1
        self._counted = None
        if left > 0:
            state["technical"]["merge_unknown"] = left
        else:
            state["technical"].pop("merge_unknown", None)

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

    @classmethod
    def _technical_spent(cls, state: dict[str, Any]) -> str | None:
        """Why a wake-up may not try a technical fault again, or ``None``."""
        cause, chosen = cls._technical_cause(state), state["workflow"]
        if cause is None or (chosen is None and cause != "merge_unknown"):
            return None  # a run of an earlier version is looked at as before, but no merge is sent without end
        if chosen is not None and not chosen["auto_recover"]:
            return "automatic recovery from a technical fault is switched off for this run (workflow.auto_recover)"
        count = state["technical"].get(cause, 0)
        if count >= cls._most(state):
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

    def _owner_looks_again(self, state: dict[str, Any]) -> None:
        """The owner resumes: a new row of technical attempts, and of updates where the run stopped for them."""
        state["technical"] = {}
        self._owner_judged(state)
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
        return self._linked(merge_sha, target_sha, target)

    def _linked(self, older: str, later: str, branch: str) -> tuple[bool, list[str]]:
        """Whether ``older`` is in the history of ``later``, a commit of ``branch``, and what was fetched to know it.

        Where a shallow clone was cut off, a commit looks like the first one
        of all: that is completed before anything is said about the history,
        and this raises when it cannot be.
        """
        return workspace.ancestry(self.project, older, later, branches=(branch,), runner=self.runner)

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


__all__ = ["RETRY_PAUSE", "Updating", "answerable_again", "passed_at"]
