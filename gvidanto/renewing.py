"""Giving a right that ended once more, on the owner's word. A part of the engine.

:class:`Renewing` is mixed into :class:`gvidanto.engine.Engine`. A right the
owner gave may carry an end, and work may outlast it. The owner can renew
exactly that right for exactly this run, its repository and its target
branch, in their own words. Nothing else can: no wake-up, no setting, no
agent and no text on GitHub reaches this code. A right that was refused, or
that nobody was asked about, is not added this way: that takes a new run
(D-131).
"""

from __future__ import annotations

import copy
from typing import Any

from gvidanto import agentio
from gvidanto import grants as rights
from gvidanto.blocks import block_for, is_stop
from gvidanto.clock import read_time, seconds_between
from gvidanto.errors import StaleRevision, StateError, ValidationError
from gvidanto.state import PERMISSION_KINDS, grant_for
from gvidanto.submissions import _is_text
from gvidanto.survey import grant_expiry
from gvidanto.textutil import redact

#: The stops a renewed right may end. The facts are read again afterwards, so a stop with another
#: reason beside the right comes back with that reason.
RENEWED_STOPS = ("right_ended", "merge_right", "gate_right", "gate_refused", "paid_push", "deploy_push", "update_right")

#: What stands for "no end" in a renewal. It has to be said: the right had an end before.
NO_END = "none"


def ended_rights(state: dict[str, Any], now: str) -> list[str]:
    """The rights the owner gave this run for its repository and branch, and whose time has passed."""
    repo = state["repo"]
    return [
        kind for kind in PERMISSION_KINDS
        if rights.permit(state, kind, repo=repo["slug"], branch=repo["target"], now=now).reason == rights.EXPIRED
    ]


class Renewing:
    """What :class:`gvidanto.engine.Engine` does with a right that is given again (see the module text)."""

    def renew(self, kind: Any, revision: Any, payload: Any) -> Any:
        """Record the owner's renewal of one ended right, then read every fact again.

        ``payload`` holds ``quote``, the owner's own words, and
        ``expires_at``: a new end, or the word ``none`` when the owner said
        that there is none. The right had an end, so its absence is never
        guessed. Whatever does not fit is refused before a
        byte changes: a right that is in force, refused, undecided or given
        for something else, a stale revision, a paused or limited run, and a
        run another manager holds.
        """
        if kind not in PERMISSION_KINDS:
            raise ValidationError(
                "the right is not one this version knows; nothing was recorded",
                problems=[f"right: expected one of {', '.join(PERMISSION_KINDS)}"],
            )
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise ValidationError("the revision is a whole number from 0")
        if isinstance(payload, str):
            payload, _ = agentio.parse_result(payload)
        if (
            not isinstance(payload, dict) or set(payload) != {"quote", "expires_at"} or not _is_text(payload["quote"])
        ):
            raise ValidationError(
                "the renewal is not valid; nothing was recorded",
                problems=["renewal: expected quote, with the owner's own words, and expires_at: the new end the owner "
                          f"named, or {NO_END} when the owner said that the right has no end"],
            )
        now = self.clock()
        end, problem = None, ""
        if payload["expires_at"] != NO_END:
            try:
                end = read_time(payload["expires_at"])
            except ValueError as error:
                problem = f": {error}"
            else:
                problem = "; this one has already passed" if seconds_between(now, end) <= 0 else ""
        if problem:
            raise ValidationError(
                "the renewal is not valid; nothing was recorded",
                problems=[f"expires_at: expected a time in the future such as 2030-01-01T00:00:00Z, or {NO_END}{problem}"],
            )
        state = self.store.load(self._active())
        self._refuse_strict(state)
        self._lease_free(state, now)  # refused while another manager holds the run
        if state["pause_requested"] or state["limit"] is not None:
            why = "paused" if state["pause_requested"] else "stopped at the Claude usage limit"
            raise StateError(f"the run is {why}; resume it first, then renew the right; nothing was recorded")
        if revision != state["revision"]:
            raise StaleRevision(
                f"the renewal was given for revision {revision}, but the run is at revision {state['revision']}; "
                "show the stop again and answer that one",
                detail={"expected": revision, "stored": state["revision"]},
            )
        repo = state["repo"]
        found = rights.permit(state, kind, repo=repo["slug"], branch=repo["target"], now=now)
        if found.reason != rights.EXPIRED:
            raise StateError(
                f"only a right that was given to this run and ended is renewed, and this one is not: {found.text}; "
                "nothing was recorded. A right that was never given needs a new run"
            )
        new = copy.deepcopy(state)
        earlier = grant_for(state, kind)
        granted = {
            **copy.deepcopy(earlier),
            "quote": redact(payload["quote"].strip()),
            "at": now,
            "expires_at": grant_expiry(kind, True, end, now),
        }
        new["grants"].append(granted)
        events: list[dict[str, Any]] = [
            {"event": "right_renewed", "kind": kind, "ended": earlier["expires_at"],
             "expires_at": granted["expires_at"], "quote": granted["quote"]}
        ]
        events += self._take_lease(new, now)
        wait = new["wait"]
        if is_stop(wait) and block_for(wait["observation"]) in self._stops_of_rights():
            new["wait"] = None
            new["counters"].pop("recheck", None)
        self._settle(new, now)
        events += self._hold_for_agent(new, now)
        self.store.save(new, expected_revision=state["revision"], events=events)
        return self._step({"renewed": kind, "renewed_until": granted["expires_at"] or NO_END})

    @staticmethod
    def _stops_of_rights() -> list[Any]:
        from gvidanto.blocks import BLOCKS

        return [BLOCKS[code] for code in RENEWED_STOPS]


__all__ = ["NO_END", "RENEWED_STOPS", "Renewing", "ended_rights"]
