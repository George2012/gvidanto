"""A run that is closed while one of its actions is under way. A part of the engine.

:class:`Closing` is mixed into :class:`gvidanto.engine.Engine`. The owner may
close a run from any session, also while a manager pushes, opens a pull
request or merges. From that moment nothing new is sent. What was sent
already cannot be called back: its result is written into the records of the
closed run as it happened, so that they never say "unknown" about something
GitHub answers, and never "done" about something nobody confirmed.
"""

from __future__ import annotations

import copy
from typing import Any

from gvidanto import actions, guide, journal, workspace
from gvidanto.blocks import _short
from gvidanto.errors import GvidantoError, StoreConflict
from gvidanto.gitio import Git

#: How often a record of a closed run is tried again when another writer was first.
_ATTEMPTS = 5

CLOSED_REASON = "the run was closed while its action was under way; nothing new is sent for it"


def _operation_line(entry: dict[str, Any]) -> str:
    """What became of one external write, in words of the module."""
    what = {"push": "the push of", "pull_request": "the pull request for", "merge": "the merge of"}.get(
        entry["kind"], f"the {entry['kind']} for"
    )
    intent = entry["intent"]
    commit = _short(intent.get("head") or intent.get("sha"))
    if entry["status"] == journal.DONE:
        number = (entry["result"] or {}).get("number", intent.get("pr"))
        return f"{what} {commit} was done" + (f" (pull request #{number})" if number else "")
    if entry["status"] == journal.FAILED:
        return f"{what} {commit} did not happen"
    return f"it is not known whether {what} {commit} happened: look at it on GitHub"


class Closing:
    """What :class:`gvidanto.engine.Engine` does for a run its owner closed (see the module text)."""

    def _closed_result(self, state: dict[str, Any]) -> Any:
        """The answer of a step whose run was closed: nothing to do, and what became of the last write."""
        from gvidanto.engine import Result, _summary

        action = actions.make_action(
            "NONE", CLOSED_REASON, phase_id=state["execution"]["current"], expected_revision=state["revision"],
            inputs={"closed": state["project_id"]},
        )
        last = state["operations"][-1:]
        text = (
            f"The run {state['project_id']!r} was closed while an action of it was under way. Nothing new is sent "
            "for it; its branches, pull requests and records stay as they are."
        )
        if last:
            text += f" The last write to the remote: {_operation_line(last[0])}."
        return Result(action, actions.ACTOR_NONE, None, guide.for_status(), text + "\n",
                      _summary(state, self.clock()))

    def _record_closed(self, new: dict[str, Any], events: list[dict[str, Any]]) -> None:
        """Keep in a closed run what an action under way did before it was stopped.

        ``new`` is the state the action left. Only what is a fact outside the
        run is taken from it: the entries of the external writes, and the
        pull request and the merge they made. Nothing is written when no
        write was under way.
        """
        now = self.clock()
        for _ in range(_ATTEMPTS):
            stored = self.store.load(new["project_id"])
            fresh = copy.deepcopy(stored)
            settled = []
            for entry in new["operations"]:
                known = journal.find(fresh, entry["key"])
                if known is None or known["attempts"] != entry["attempts"] or known["status"] in (
                    journal.DONE, journal.FAILED
                ):
                    continue
                if entry["status"] == known["status"]:
                    continue
                known.update(copy.deepcopy(entry))
                settled.append({"key": entry["key"], "status": entry["status"]})
                self._facts_of(fresh, new, entry)
            if not settled:
                return
            kept = [item for item in events if item["event"] in ("pr_opened", "pr_updated", "merged", "merge_found")]
            try:
                self.store.save(
                    fresh, expected_revision=stored["revision"], closed=True,
                    events=[*kept, {"event": "recorded_after_close", "operations": settled, "at_close": now}],
                )
                return
            except StoreConflict:
                continue

    @staticmethod
    def _facts_of(fresh: dict[str, Any], new: dict[str, Any], entry: dict[str, Any]) -> None:
        """Copy what a finished write means for its phase: the pull request, or the merge."""
        record = fresh["execution"]["phases"].get(entry["phase_id"])
        made = new["execution"]["phases"].get(entry["phase_id"])
        if entry["status"] != journal.DONE or record is None or made is None:
            return
        if entry["kind"] == "pull_request" and record["pr"] is None:
            record["pr"] = entry["result"]["number"]
        elif entry["kind"] == "merge" and made["merge"] is not None and made["merge"]["merge_sha"] is not None:
            record["merge"] = copy.deepcopy(made["merge"])
            record["stage"] = "POST_MERGE"

    def _stopped_by_close(self, new: dict[str, Any], *, error: BaseException, events: list[dict[str, Any]]) -> bool:
        """After an action ended with ``error``: whether its run is closed, with what it did recorded."""
        project_id = new["project_id"]
        if not self.store.is_closed(project_id):
            return False
        if getattr(error, "not_sent", False):
            # The intent was stored, and the check right before the request stopped it.
            for entry in journal.open_operations(new):
                if entry["key"] == error.key:
                    journal.fail(new, entry["key"], error="not sent: the run was closed", now=self.clock())
        self._record_closed(new, events)
        self._look_up_open(project_id)
        return True

    def _look_up_open(self, project_id: str) -> None:
        """Look up the writes of a closed run whose result was never stored; reads GitHub only.

        A write that is found is recorded as done. One that is not found may
        still be on its way, so it stays unknown and says what was seen.
        """
        if not journal.open_operations(self.store.load(project_id)):
            return
        new = copy.deepcopy(self.store.load(project_id))
        hub = self._hub(new)
        events: list[dict[str, Any]] = []
        for entry in journal.open_operations(new):
            try:
                found, seen, more = self._find_write(new, hub, entry)
            except GvidantoError as error:
                found, seen, more = None, f"it could not be looked up: {error.message}", []
            if found is not None:
                journal.complete(new, entry["key"], result=found, now=self.clock())
                events += more
            else:
                journal.lose(new, entry["key"], error=f"the run was closed; {seen}")
        self._record_closed(new, events)

    def _find_write(
        self, state: dict[str, Any], hub: Any, entry: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str, list[dict[str, Any]]]:
        """The result of one write as the remote shows it now, or what was seen instead."""
        intent, phase_id = entry["intent"], entry["phase_id"]
        if entry["kind"] == "push":
            if state["repo"]["backend"] == "rest":
                tip = hub.branch_sha(intent["branch"])
            else:
                # The simulator also knows branches that were never pushed: the origin itself is asked.
                tip = Git(str(self.project), runner=self.runner).remote_branch_sha(intent["branch"], "origin")
            if tip == intent["sha"]:
                return {"branch": intent["branch"], "sha": tip}, "", []
            return None, f"the branch is at {_short(tip)}" if tip else "the branch does not exist", []
        if entry["kind"] == "pull_request":
            pull = hub.find_pull(intent["branch"], intent["target"], closed=True)
            if pull is None or pull.head_sha != intent["head"]:
                return None, "no pull request of this commit was found", []
            return {"number": pull.number, "head": pull.head_sha, "created": True, "author": pull.author}, "", []
        if entry["kind"] == "merge":
            pull = hub.get_pull(int(intent["pr"]))
            if not (pull.merged and pull.head_sha == intent["sha"] and workspace.is_commit_sha(pull.merge_commit_sha)):
                return None, f"pull request #{pull.number} was {pull.state} and not merged", []
            events = self._merged_found(state, phase_id, pull, self.clock(), external=False, method=intent["method"])
            return {"sha": pull.merge_commit_sha, "found": True}, "", events
        return None, "this version does not look it up", []


__all__ = ["CLOSED_REASON", "Closing"]
