"""Models and usage limits of a run: the part of the engine that chooses, records and recovers.

:class:`Recovery` is mixed into :class:`gvidanto.engine.Engine`. It holds
what the engine does about the model policy of a run (which model an agent
action names, which model the Manager's session reported), about a recorded
usage limit (``limit``, ``model-report``, the hooks of the host) and about leaving one again
(a wake-up within the owner's agreement, the session that goes on by itself).
The rules themselves are pure and live in :mod:`gvidanto.models`.

Nothing here selects or verifies a model: the module names one for an agent,
records what the Manager or a hook reported, and decides from recorded facts
alone. A recorded reset time is when the module tries again, never proof
that the limit is over. Nothing here enables, spends or looks at paid usage.
"""

from __future__ import annotations

import contextlib
import copy
import re
import time
from dataclasses import replace
from typing import Any, Mapping

from gvidanto import actions, guide, limitnote, models, recoverylog, render, routing
from gvidanto import lease as leases
from gvidanto.blocks import is_stop
from gvidanto.branchstore import BranchStore
from gvidanto.clock import parse_time, reached, read_time, seconds_between, shifted
from gvidanto.errors import (
    ActionMismatch,
    GvidantoError,
    LeaseHeld,
    NotContinued,
    StaleRevision,
    StateError,
    StoreConflict,
    UsageError,
    ValidationError,
)
from gvidanto.state import grant_for
from gvidanto.store import LocalStore

#: What the Manager may pass as the model of its session: an identifier of the host, never free text.
MODEL_TEXT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\[\]-]{0,79}\Z")

#: The errors a ``StopFailure`` hook names (the Claude Code documentation); anything else is ``unknown``.
#: Only ``rate_limit`` is a usage limit. None of them carries a text of the host into the journal.
INTERRUPTION_KINDS = (
    "rate_limit", "authentication_failed", "oauth_org_not_allowed", "account_on_hold", "billing_error",
    "invalid_request", "model_not_found", "server_error", "max_output_tokens", "cloud_credential_error", "unknown",
)


#: The seconds a hook has for its tries to record a limit, pauses included: less than what its programs share
#: (``hooks.TIME_BUDGET``), which is less than what the host allows it.
HOOK_SECONDS = 30.0
#: The first and the longest pause between two tries.
HOOK_PAUSES = (0.05, 1.0)
#: How often a store that does not answer is asked again; a lock that is held is waited for as long as time lasts.
HOOK_FAILURES = 3


def held_from(state: dict[str, Any]) -> int | None:
    """The revision the action a run waits for was issued at, while a result for it can still be answered.

    A record that moves the revision without touching the work that is out
    keeps it: a pause, a limit, a model that is passed over, the model of the
    Manager's session. ``None`` when something else was saved since the first
    such record (the result is in already), or when no action was out.
    """
    counters = state["counters"]
    held = counters.get("held_from")
    if counters.get("held_at") != state["revision"] or isinstance(held, bool) or not isinstance(held, int):
        return None
    return held


def still_taken(state: dict[str, Any], revision: int) -> bool:
    """Whether a result made for ``revision`` belongs to the action that is out, though records were made since.

    Every save of an unbroken chain leaves the work alone, but one of them
    may issue the same action again, with the next model. The agent at work
    is then the one of that later revision, so every revision of the chain
    is answered, the first and the last one issued included. The first
    result taken ends the chain, so no second one is.
    """
    held = held_from(state)
    return held is not None and held <= revision < state["revision"]


def record_hold(new: dict[str, Any], state: dict[str, Any]) -> None:
    """Before a pause or limit record is saved: keep the revision the waited-for action was issued at.

    The first record keeps the stored revision. A later one keeps what the
    first kept, as long as every save since was such a record, whatever their
    order (a limit, its reset time, a pause, review round 2 of P3, F2).
    """
    counters = new["counters"]
    kept = held_from(state)
    if kept is not None:
        # A chain of such records that is still unbroken keeps its origin, also on a run that
        # is neither paused nor limited (a model was passed over while an agent worked).
        counters["held_from"] = kept
    elif not state["pause_requested"] and state["limit"] is None:
        counters["held_from"] = state["revision"]
    else:
        counters.pop("held_from", None)
    counters.pop("paused_from", None)
    counters["held_at"] = state["revision"] + 1


_SKIP_TEXT = {
    "limit": "its usage limit was reached",
    "unavailable": "not available to this account or host",
    "paid": "usable only on paid usage credits, which Gvidanto never spends",
}


def _wait_over(new: dict[str, Any], now: str) -> None:
    """End the recorded limit of ``new``; how long the run stood at it is added to the time it waited."""
    new["recovery"]["waited"] = models.waited_seconds(new["recovery"], new["limit"], now)
    new["limit"] = None


def _agent_roles(waited: str) -> list[str]:
    """The roles whose models the run needs for what comes next: the role of an agent action, otherwise none.

    An answer of the owner, a step of the module or a result on GitHub
    needs no model. When an agent action is due later and its role has no
    model then, the run begins to wait there (``_wait_for_models``).
    """
    spec = actions.spec_for(waited)
    if spec.actor == actions.ACTOR_AGENT and spec.role is not None:
        return [spec.role]
    return []


def models_ready(state: dict[str, Any], waited: str, now: str) -> tuple[bool, str | None]:
    """Whether a model of the run's policy can be used for the action ``waited`` (the one the run waits for).

    The second value is the recorded time from which one can, when known.

    A role selects from its own list when it has one (a strict policy
    overrides every list). A role whose list is passed over completely waits,
    even while the order of the run still has a model: the owner chose that
    list for the role, so nothing outside it is used. The time is the
    earliest recorded one at which every waited-for role has a model again;
    ``None`` when a role has none on record.
    """
    policy, recovery = state["policy"], state["recovery"]
    if policy is None:
        return True, None
    waiting = [
        role for role in _agent_roles(waited)
        if not models.eligible(policy, recovery, role, now, order=routing.order_for(state, role))
    ]
    if not waiting:
        return True, None
    times = [models.next_eligible_at(policy, recovery, role, now, order=routing.order_for(state, role))
             for role in waiting]
    return False, (
        max(times, key=parse_time) if all(item is not None for item in times) else None  # type: ignore[arg-type]
    )


def _passed_over(state: dict[str, Any], roles: list[str]) -> str:
    """The models these roles may use that are passed over, each with why, from recorded facts alone."""
    skipped = state["recovery"]["skipped"]
    order: list[str] = []
    for role in roles:
        order += [name for name in routing.order_for(state, role) if name not in order]
    parts = []
    for name in order:
        skip = skipped.get(name)
        if skip is None:
            continue
        text = _SKIP_TEXT[skip["reason"]]
        if skip["reason"] == "limit":
            text += f", reset at {skip['until']} as recorded" if skip["until"] is not None else ", reset time unknown"
        parts.append(f"{name} ({text})")
    return ", ".join(parts) or "none is recorded as passed over"


def _waited_roles(state: dict[str, Any]) -> list[str]:
    from gvidanto.engine import next_action  # the engine is made of this module

    return _agent_roles(next_action(state, ignore_pause=True).name)


def model_wait(state: dict[str, Any]) -> tuple[str, str | None]:
    """What ends a wait for models of the role that acts next: the word and time of :func:`models.retry`.

    ``free`` when what comes next needs no model. Everything a person reads
    about such a wait, and what the journal says of it, comes from here: a
    time the module chose itself is never taken for a reset time.
    """
    roles = _waited_roles(state)
    if not roles:
        return "free", None
    return models.retry(state["policy"], state["recovery"], roles[0], order=routing.order_for(state, roles[0]))


def limit_retry(state: dict[str, Any]) -> tuple[str, str | None]:
    """When the recorded limit may be tried again: the word and time of :func:`models.retry`.

    A limit of the whole run may lie on top of models that are all passed
    over. Both must be over: behind the limit the run would only wait for a
    model again, with an attempt used up and a result that is out given up.
    The later of the two times counts, and nothing does when the models have
    none. The wake-up and what a person reads both come from here.
    """
    limit, policy, recovery = state["limit"], state["policy"], state["recovery"]
    waited = model_wait(state)
    if limit["scope"] == "model":
        return waited
    since, last = limit["at"], recovery["last_attempt_at"]
    if last is not None and seconds_between(since, last) > 0:
        since = last
    # The fixed rule of earlier runs counts its attempts where they are made (``_recover``).
    step = 0 if models.fixed_rule(policy["recovery"]) else recovery["step"]
    whole = models.next_try(policy["recovery"], at=since, until=limit["until"], step=step, since=recovery["since"])
    if whole is None:
        return "none", None
    roles = _waited_roles(state)
    if not roles or any(name not in recovery["skipped"] for name in routing.order_for(state, roles[0])):
        return whole  # a model is there for what comes next
    if waited[1] is None:
        return waited
    return waited if seconds_between(whole[1], waited[1]) > 0 else whole


def models_back(state: dict[str, Any], now: str | None) -> tuple[bool, str | None]:
    """Whether the next step has a model, whatever limit is recorded, or the time from which it may have one.

    Without ``now`` a time on record is taken as still ahead.
    """
    skipped, roles = state["recovery"]["skipped"], _waited_roles(state)
    if not roles or any(name not in skipped for name in routing.order_for(state, roles[0])):
        return True, None
    at = model_wait(state)[1]
    return (at is not None and now is not None and reached(at, now)), at


def recorded_reset(state: dict[str, Any]) -> str | None:
    """The reset time of a wait for models, only when one was recorded for a model the run waits for."""
    kind, at = model_wait(state)
    if kind != "reset" or at is None:
        return None
    # The time of the next try is that time plus the margin of the policy.
    return shifted(at, -state["policy"]["recovery"]["reset_margin_minutes"] * 60)


def tries_used_up(state: dict[str, Any]) -> bool:
    """Whether a run stands at a limit without a reset time whose tries are all used up: now the owner decides.

    Only for the waiting times of version 0.5.0. A run with the fixed rule
    records this when the next wake-up comes (``_recover``).
    """
    policy, limit = state["policy"], state["limit"]
    if policy is None or limit is None or models.fixed_rule(policy["recovery"]):
        return False
    if limit_retry(state)[0] != "none":
        return False
    if limit["scope"] != "model" and limit["until"] is None and models.next_try(
        policy["recovery"], at=limit["at"], until=None, step=state["recovery"]["step"], since=state["recovery"]["since"]
    ) is None:
        return True
    skipped = state["recovery"]["skipped"]
    names = {name for role in _waited_roles(state) for name in routing.order_for(state, role)}
    return any(skipped[name]["reason"] == "limit" for name in names if name in skipped)


def used_up_text(state: dict[str, Any]) -> str:
    """How far automatic recovery went before it was given up, from the record alone."""
    recovery, policy = state["recovery"], state["policy"]
    if models.fixed_rule(policy["recovery"]):
        return f"automatic recovery was tried {recovery['attempts']} times without an accepted result"
    bounds = policy["recovery"]
    return (
        f"automatic recovery is used up for this wait ({recovery['attempts']} attempts; at most "
        f"{len(bounds['intervals'])} waiting times and {bounds['max_wait_days']} days of regular tries) without an "
        "accepted result"
    )


def owner_behind(state: dict[str, Any]) -> tuple[str, str] | None:
    """What the run needs from its owner behind a recorded limit, as (what stopped it, what it needs), or ``None``.

    The end of a limit answers no question and takes no decision, so
    whatever is said about such a run names this first, and nothing says
    that a wake-up goes on with it.
    """
    from gvidanto.engine import ORDER_REASON, _owner_need  # the engine is made of this module
    from gvidanto.updating import Updating

    probe = {**state, "limit": None, "pause_requested": False}
    if not is_stop(state["wait"]):
        probe["wait"] = None
    if probe["prep"] == "ORDER" and probe["wait"] is None:
        return ORDER_REASON, "the owner's order to execute the plan, given in a session"
    found = _owner_need(probe)
    if found is not None:
        return found
    spent = Updating._technical_spent(probe)
    return (spent, "the owner, who looks again with /gvidanto:resume") if spent is not None else None


def limit_state(state: dict[str, Any]) -> str:
    """The wait state of a run at a recorded limit: the owner's, once nothing tries it again or a decision is open."""
    if owner_behind(state) is not None:
        return "NEEDS_OWNER"
    return "NEEDS_OWNER" if _given_up(state) else "WAIT_LIMIT"


def _given_up(state: dict[str, Any]) -> bool:
    policy = state["policy"]
    return policy is not None and state["recovery"]["exhausted"] and not models.fixed_rule(policy["recovery"])


def limit_observation(state: dict[str, Any]) -> str:
    behind = owner_behind(state)
    if behind is not None:
        return f"the run waits for the owner: {behind[0]}; beside that, {_limit_seen(state)}"
    return _limit_seen(state)


def _limit_seen(state: dict[str, Any]) -> str:
    limit = state["limit"]
    until = limit["until"]
    if limit["scope"] == "model" and state["policy"] is not None:
        strict = state["policy"]["models"]["mode"] == "strict"
        kind = model_wait(state)[0]
        return (
            f"every model the next step may use is passed over: {_passed_over(state, _waited_roles(state))}; "
            + ("the policy is strict: no other model is used" if strict
               else "the policy of the run names no other one for it")
            + {"reset": f"; the earliest recorded reset is {recorded_reset(state)}, as recorded",
               "cooldown": "; no reset time is known there",
               "paid": f"; {render.PAID_WAIT}"}.get(kind, "")
            + (f"; {used_up_text(state)}: only the owner continues now" if _given_up(state) else "")
        )
    if until is not None:
        return f"the Claude usage limit was reached; it resets at {until} as recorded"
    text = "the Claude usage limit was reached; the time it resets is unknown"
    if _given_up(state):
        text += f"; {used_up_text(state)}: only the owner continues now"
    return text


class Recovery:
    """What :class:`gvidanto.engine.Engine` does about models and usage limits (see the module text).

    The engine supplies the rest: ``store``, ``clock``, ``next_action``,
    ``_settle``, ``_step``, ``status``, the lease helpers and ``_safe``.
    """

    #: Set while the owner resumes the run: a model stated with that command replaces an older observation.
    _owner_resumes = False

    def _models_ready(self, state: dict[str, Any], now: str) -> tuple[bool, str | None]:
        return models_ready(state, self.next_action(state, ignore_pause=True).name, now)

    def _resolve_settings(self, explicit: Mapping[str, Any]) -> Any:
        """The settings of a start: the options of this run over the saved preferences over the defaults."""
        if self._settings is not None:
            return self._settings(self.project, dict(explicit))
        from gvidanto import config

        return config.resolve(self.project, explicit=dict(explicit), runner=self.runner, plugin_root=self.plugin_root)

    @staticmethod
    def _choice(state: dict[str, Any], pending: Any, now: str) -> tuple[str, dict[str, Any]] | None:
        """The role of an agent action and the model the policy gives it now; ``None`` without a policy."""
        spec = actions.spec_for(pending.name)
        if state["policy"] is None or spec.actor != actions.ACTOR_AGENT or spec.role is None:
            return None
        order = routing.order_for(state, spec.role)
        return spec.role, models.choose(state["policy"], state["recovery"], spec.role, now, order=order)

    def _note_model(self, state: dict[str, Any], now: str) -> list[dict[str, Any]]:
        """Before a save: keep which model the agent action that comes next is issued with (``last_models``).

        The event when the model of a role changes: ``fallback`` when a
        model was passed over, ``returned`` when a model higher in the
        role's order can be used again. A paused or limited run issues
        nothing, so nothing is noted.
        """
        found = self._choice(state, self.next_action(state), now)
        if found is None or found[1]["model"] is None:
            return []
        role, choice = found
        last = state["recovery"]["last_models"]
        before, model = last.get(role), choice["model"]
        issued, issue = state["issued"], state["recovery"]["issue"]
        if issued is not None and (issue is None or (issue["id"], issue["count"], issue["model"]) != (
            issued["id"], issued["count"], model
        )):
            # Handed out anew: results made for an earlier revision are those of an earlier agent.
            state["recovery"]["issue"] = {"id": issued["id"], "count": issued["count"], "model": model, "at": now,
                                          "revision": state["revision"] + 1}
        if before == model:
            return []
        last[role] = model
        if before is None and model == choice["preferred"]:
            return []
        if role == "reviewer" and routing.review_policy(state) is not None:
            # Each review has an order of its own by the change it looks at: another model than for the last
            # one is no switch, only one the order did not prefer is.
            if model == choice["preferred"]:
                return []
            return [{"event": "model_switched", "role": role, "from": choice["preferred"], "to": model,
                     "reason": "fallback"}]
        order = models.effective_priority(state["policy"], role)
        was = before if before is not None else choice["preferred"]
        returned = was not in order or order.index(model) < order.index(was)
        return [{"event": "model_switched", "role": role, "from": was, "to": model,
                 "reason": "returned" if returned else "fallback"}]

    def _manager_seen(self, state: dict[str, Any]) -> tuple[str | None, str | None]:
        """The model family this session runs on as far as it is known, and who said so.

        What a hook saw for this session outranks what the Manager says,
        except when the owner resumes the run and the model is stated anew:
        a switch with ``/model`` need not start the session again, so no hook
        would correct the older observation. What was recorded for another
        session says nothing about this one.
        """
        if self._owner_resumes and self._manager_model is not None:
            return self._manager_model, "reported"
        stored = state["recovery"]["manager"]
        mine = stored is not None and self._session is not None and stored["session"] == self._session
        if mine and stored["source"] == "hook":
            return stored["model"], "hook"
        if self._manager_model is not None:
            return self._manager_model, "reported"
        if mine:
            return stored["model"], stored["source"]
        return None, None

    @staticmethod
    def _strict_text(strict: str, seen: str, *, started: bool = True) -> str:
        named = "a model outside the supported families" if seen == models.OTHER else seen
        return (
            f"the policy of this run is strict: only the model {strict} is used, and this session runs on {named}; "
            f"nothing was {'changed' if started else 'started'}. Gvidanto cannot switch the model of a session: "
            f"switch it yourself with /model {strict} and "
            + (f"run {render.RESUME_COMMAND}; when the refusal comes again because the session does not state its new "
               "model, resume in a new session" if started else "start again")
            + ", or start a run with another model policy"
        )

    def _strict_problem(self, state: dict[str, Any]) -> str | None:
        """Why this session may not move a run with a strict policy, or ``None``. An unknown model is not refused."""
        policy = state["policy"]
        if policy is None or policy["models"]["mode"] != "strict":
            return None
        seen, _ = self._manager_seen(state)
        strict = policy["models"]["priority"][0]
        if seen is None or seen == strict:
            return None
        return self._strict_text(strict, seen)

    def _refuse_strict(self, state: dict[str, Any]) -> None:
        problem = self._strict_problem(state)
        if problem is not None:
            raise StateError(problem)

    def _apply_manager(self, state: dict[str, Any], now: str) -> list[dict[str, Any]]:
        """Before a save: record the model the Manager named for its session, when it is news.

        Recorded as reported, never as verified. The notice is kept for the
        answer of this call only, and only when the model is not the one the
        run prefers for the Manager.
        """
        policy, model = state["policy"], self._manager_model
        if policy is None or model is None:
            return []
        stored = state["recovery"]["manager"]
        if stored is not None and stored["session"] == self._session and (
            stored["model"] == model
            or (stored["source"] == "hook" and self._session is not None and not self._owner_resumes)
        ):
            return []
        preferred = models.effective_priority(policy, "manager")[0]
        state["recovery"]["manager"] = {"model": model, "source": "reported", "session": self._session, "at": now}
        if model != preferred:
            named = "a model outside the supported families" if model == models.OTHER else model
            self._notice = (
                f"This session runs on {named}; the run prefers {preferred} for the Manager. Gvidanto cannot "
                f"switch the model of a session: the owner can, with /model {preferred}. The run continues on "
                f"{named}."
            )
        return [{"event": "manager_model", "model": model, "source": "reported", "preferred": preferred,
                 "applied": model == preferred}]

    def _record_manager(self, state: dict[str, Any], now: str) -> bool:
        """Save the model of the Manager's session by itself, when no other save of this call carried it."""
        new = copy.deepcopy(state)
        events = self._apply_manager(new, now)
        if not events:
            return False
        record_hold(new, state)  # a result that is out is still taken once
        self.store.save(new, expected_revision=state["revision"], events=events)
        return True

    def _model_inputs(self, choice: dict[str, Any], mode: str, action: str, revision: int) -> dict[str, Any]:
        """What an agent action says about its model: the one to pass, the fallbacks, and how to report a refusal."""
        return {
            "model": choice["model"],
            "model_fallbacks": list(choice["fallbacks"]),
            "model_policy": mode,
            "model_preferred": choice["preferred"],
            "model_report_args": {
                reason: self._safe(["model-report", "--action", action, "--revision", str(revision),
                                    "--model", choice["model"], "--reason", reason, "--json"])
                for reason in models.SKIP_REASONS
            },
        }

    def _wait_for_models(self, state: dict[str, Any], now: str) -> None:
        """No model of the policy can be used for the action that comes next: the run waits (``WAIT_LIMIT``)."""
        new = copy.deepcopy(state)
        if held_from(state) is not None:
            record_hold(new, state)  # an agent issued before is still out: its result is taken once
        else:
            for key in ("held_from", "held_at", "paused_from"):
                new["counters"].pop(key, None)
        until = recorded_reset(state)
        new["limit"] = {"at": now, "until": until, "revision": state["revision"], "scope": "model",
                        "source": "owner", "session": None}
        released = [*self._note_used_up(new), *self._give_back(new, now, "limit")]
        self._settle(new, now)
        event = {"event": "limit_recorded", "until": until, "scope": "model", "source": "owner", "derived": True}
        self.store.save(new, expected_revision=state["revision"], events=[event, *released])

    def _review_model_wait(self, new: dict[str, Any], now: str) -> list[dict[str, Any]]:
        """After a result came in during a wait for models: the wait was for the action that result answered.

        It is over when what comes next needs no model, or a role that has a
        model nobody passed over. A model that is back only by a recorded
        time ends no wait here: that stays with a wake-up or the owner.
        Otherwise the wait goes on for the role that is next, with its time.
        A limit of the account is not looked at.
        """
        limit = new["limit"]
        if limit is None or limit["scope"] != "model":
            return []
        skipped = new["recovery"]["skipped"]
        roles = _agent_roles(self.next_action(new, ignore_pause=True).name)
        if all(any(name not in skipped for name in routing.order_for(new, role)) for role in roles):
            _wait_over(new, now)
            return [{"event": "model_wait_ended"}]
        limit["until"] = recorded_reset(new)
        return self._note_used_up(new)

    @staticmethod
    def _note_used_up(new: dict[str, Any]) -> list[dict[str, Any]]:
        """Record, once, that nothing tries the limit of ``new`` again by itself; the event of the journal."""
        if new["limit"] is None or new["recovery"]["exhausted"] or not tries_used_up(new):
            return []
        new["recovery"]["exhausted"] = True
        return [{"event": "recovery_exhausted", "attempts": new["recovery"]["attempts"]}]

    @staticmethod
    def _note_success(new: dict[str, Any], model: str | None, revision: int) -> list[dict[str, Any]]:
        """An agent's result was accepted: the rows of failed tries it disproves end.

        What was counted for the whole run (a limit that is shared or of
        unknown reach) starts anew with any result. What was counted for one
        model starts anew only with a result of that model (the one the
        Manager reported, else the one the module named) made for the action
        as it was handed out last: a result of an earlier agent, still taken
        because only records were made since, may come from another model or
        from before the limit.
        """
        recovery = new["recovery"]
        recovery.update(attempts=0, exhausted=False, step=0, since=None)
        limit = new["limit"]
        if limit is not None and limit["scope"] != "model" and limit["until"] is None:
            recovery["since"] = models.extended_since(  # the wait that goes on is the first of a new row
                new["policy"]["recovery"], step=0, since=None, now=limit["at"])
        issue = recovery["issue"]
        if issue is None or revision < issue["revision"]:
            return []
        used = model if model is not None else issue["model"]
        if models.after_success(new["policy"], recovery, used, issue["at"]):
            return [{"event": "model_recovered", "model": used}]
        return []

    def _native_recovery(self, state: dict[str, Any], now: str) -> bool:
        """End a limit a hook recorded for this very session, which is running again (native continuation).

        The session calls the module, so its model answers. Only with
        automatic recovery on, never while paused, never for a run whose
        owner refused wake-ups (manual operation), never for another
        session, and bounded like every automatic recovery: after the
        attempts the policy allows the run stays limited for the owner.
        A result that was out when the turn ended is still taken once.
        While every model of the next step is passed over the record stays:
        the run could only wait for a model, with an attempt used up, and
        the session goes on once one can be used again.
        """
        limit, policy = state["limit"], state["policy"]
        if limit is None or policy is None:
            return False
        if limit["source"] != "hook" or self._session is None or limit["session"] != self._session:
            return False
        if state["pause_requested"]:
            recoverylog.observation(self, "native", "paused", state, now)
            return False
        recovery = state["recovery"]
        if not policy["recovery"]["auto"] or recovery["exhausted"]:
            recoverylog.observation(self, "native", "exhausted" if recovery["exhausted"] else "manual", state, now)
            return False
        decided = grant_for(state, "background")
        if decided is not None and decided["decision"] != "granted":
            # The owner chose manual operation and was told that nothing recovers by itself then.
            recoverylog.observation(self, "native", "wakeups_refused", state, now)
            return False
        if models.fixed_rule(policy["recovery"]) and recovery["attempts"] >= policy["recovery"]["max_attempts"]:
            recoverylog.observation(self, "native", "attempt_limit", state, now)
            return False
        if not self._models_ready(state, now)[0]:
            recoverylog.observation(self, "native", "models_unavailable", state, now)
            return False
        new = copy.deepcopy(state)
        record_hold(new, state)
        events = self._end_limit(new, now, "native")
        events += self._take_lease(new, now)
        self._settle(new, now)
        events += self._hold_for_agent(new, now)
        self.store.save(new, expected_revision=state["revision"], events=events)
        recoverylog.observation(self, "native", "recovered", state, now)
        return True

    @staticmethod
    def _end_limit(new: dict[str, Any], now: str, path: str) -> list[dict[str, Any]]:
        """Clear the recorded limit of ``new`` as an automatic recovery, counted; the event of the journal."""
        limit, recovery, wait = new["limit"], new["recovery"], new["wait"]
        since = wait["since"] if wait is not None and wait["state"] == "WAIT_LIMIT" else limit["at"]
        recovery["attempts"] += 1
        recovery["last_attempt_at"] = now
        if limit["scope"] != "model" and limit["until"] is None:
            recovery["step"] += 1  # the next record without a reset time waits for the next interval
        recovery["issue"] = None  # what goes on is handed out anew, also with the same model
        _wait_over(new, now)
        if new["wait"] is not None and new["wait"]["state"] == "WAIT_LIMIT":
            new["wait"] = None
        return [{
            "event": "limit_recovered", "path": path, "attempt": recovery["attempts"], "scope": limit["scope"],
            "source": limit["source"], "waited_seconds": max(0, int(seconds_between(since, now))),
            "until_recorded": limit["until"] is not None,
        }]

    def limit(self, until: Any = None, *, shared: bool = False, model: Any = None, reason: Any = None) -> Any:
        """Record that a Claude usage limit was reached, or that one model cannot be used.

        Like a pause it can be recorded from any session; nothing is closed,
        deleted or undone. ``until`` is the reset time when one is known, as
        text with a time zone (stored as UTC); without it the time is shown
        as unknown. A recorded time is when the module tries again, never proof
        that the limit is over.

        Without ``model`` the whole run waits (``WAIT_LIMIT``): the scope is
        not known, or every model of the account when ``shared``. With
        ``model`` only that model is passed over, for ``reason`` (its usage
        limit, not available to this account or host, usable only on paid
        credits): the run goes on with the next model of its policy and
        waits only when none is left.
        """
        if model is not None:
            if shared:
                raise ValidationError(
                    "a limit covers every model or one model; nothing was recorded",
                    problems=["give --shared or --model, not both"],
                )
            return self._limit_model(model, reason, until)
        if reason is not None:
            raise ValidationError(
                "a reason belongs to the record of one model; nothing was recorded",
                problems=["reason: give it together with --model, or leave it out"],
            )
        self._record_limit(until, scope="shared" if shared else "unknown", source="owner", session=None)
        return self.status()

    @staticmethod
    def _read_until(until: Any) -> str | None:
        """The reset time somebody typed, as the UTC text the state holds; ``None`` when none was given."""
        if until is None:
            return None
        try:
            return read_time(until)
        except ValueError as error:
            raise ValidationError(
                "the reset time is not valid; nothing was recorded",
                problems=["until: expected a UTC time such as 2030-01-31T18:00:00Z, or nothing when it is unknown: "
                          + str(error)],
            ) from None

    @staticmethod
    def _check_until(until: str | None, now: str) -> None:
        if until is not None and reached(until, now):
            raise ValidationError(
                "the reset time has passed; nothing was recorded",
                problems=[f"until: {until} is not after {now}; run resume instead"],
            )

    def _record_limit(
        self, until: Any, *, scope: str, source: str, session: str | None, generation: int | None = None,
        project: str | None = None, at: str | None = None,
    ) -> bool:
        """Store a limit of the whole run; ``False`` when the same one is recorded already.

        A hook names the run (``project``) and the ``generation`` of the lease its session held when the event came.
        ``at`` is the time a note gives for it: the wait counts from there, never from before the lease was taken
        or from a time ahead.
        """
        until = self._read_until(until)
        state = self.store.load(self._active())
        now = self.clock()
        self._check_until(until, now)
        if source == "hook":
            # Checked on the very state the record is saved on: a hook writes only while its own
            # session holds the lease it saw, and never ends another one, of that session either.
            if state["policy"] is None or session is None or generation is None or state["project_id"] != project:
                return False
            if not self._hook_may_record(state, session, generation):
                self._hook_lost = True
                return False
        start = now
        if at is not None and not reached(now, at):
            taken = state["lease"]["acquired_at"]
            start = at if reached(taken, at) else taken
        new = copy.deepcopy(state)
        earlier = state["limit"]
        again = limit_retry(state)[1] if earlier is not None and state["policy"] is not None else None
        # Its waiting time is over: exactly from the second a wake-up may try it again, the same record is news.
        due = again is not None and reached(again, now)
        if earlier is not None and (earlier["until"], earlier["scope"]) == (until, scope) and (
            until is not None or not due
        ):
            return False  # recorded already: nothing changes
        record_hold(new, state)
        if state["policy"] is not None:
            recovery = new["recovery"]
            if until is not None:
                # The owner named a reset time (no hook does): the row of unknown ones is over.
                recovery.update(since=None, step=0, exhausted=False)
            else:
                if due and earlier is not None and earlier["scope"] != "model" and earlier["until"] is None:
                    recovery["step"] += 1
                recovery["since"] = models.extended_since(
                    state["policy"]["recovery"], step=recovery["step"], since=recovery["since"], now=start)
        issued = new["counters"].get("held_from")
        begun = earlier["at"] if earlier is not None and (until is not None or state["policy"] is None) else start
        if state["policy"] is not None and begun == start:
            _wait_over(new, start)
        new["limit"] = {
            # Without a reset time the waiting time counts from this record, not from an older one.
            "at": begun,
            "until": until,
            "revision": issued if isinstance(issued, int) else state["revision"],
            "scope": scope,
            "source": source,
            "session": session,
        }
        # The session that reached the limit cannot give the run back itself,
        # and this command may be typed in a terminal: the lease ends whoever
        # holds it, so that after the reset any session continues (P7, D-095).
        released = [*self._note_used_up(new), *self._give_back(new, now, "limit")]
        self._settle(new, now)
        if new == state:
            return False
        events = [{"event": "limit_recorded", "until": until, "scope": scope, "source": source}, *released]
        self.store.save(new, expected_revision=state["revision"], events=events)
        return True

    def _hook_may_record(self, state: dict[str, Any], session: str, generation: int) -> bool:
        """Whether the session of a hook still holds the very lease, of ``generation``, that it held before."""
        return leases.generation(state) == generation and (
            leases.status(state, session, self.clock()) == leases.MINE
        )

    def _after_record(self) -> Any:
        """After a record about one model: the next step for the session that holds the run, else the status.

        The owner's record is made from any terminal. It must not take a
        free lease, hand an agent's action to that terminal or perform the
        module's own next action: only a session that manages the run already
        goes on with it.
        """
        state = self.store.load(self._active())
        if leases.status(state, self.owner, self.clock()) != leases.MINE:
            return self.status()
        return self._shown()

    def model_report(self, action_name: Any, expected_revision: Any, model: Any, reason: Any, until: Any = None) -> Any:
        """The Manager reports that the host refused the model an agent action was issued with (``model-report``).

        This is the one record about a model that a session makes without
        the owner, also a session a wake-up started, so it is bound to what
        the module handed out: the session must hold the lease of the run,
        the run must stand at the revision the action was issued at and wait
        for exactly that agent action, neither paused nor at a limit, and the
        model must be the one the action was issued with. Everything is
        checked on the state the record is saved against. Anything else is
        refused and nothing changes. ``limit`` stays the owner's own record.
        """
        if not isinstance(action_name, str):
            raise ValidationError("the action name is not a text")
        spec = actions.spec_for(action_name)
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise ValidationError("the revision is a whole number from 0")
        if self._session is None:
            raise UsageError("model-report needs --session: only the session that manages the run reports a model")
        state = self.store.load(self._active())
        now = self.clock()
        if state["policy"] is None:
            raise StateError("this run was started before model policies existed; nothing was recorded")
        if leases.status(state, self._session, now) != leases.MINE:
            raise LeaseHeld(
                "this session does not hold the run, so it reports nothing about its models; nothing was recorded"
            )
        self._refuse_strict(state)
        if state["pause_requested"] or state["limit"] is not None:
            raise ActionMismatch(
                "the run is paused or waits at a usage limit: no action is out, so no model of one is reported; "
                "nothing was recorded"
            )
        if expected_revision != state["revision"]:
            raise StaleRevision(
                f"the report was made for revision {expected_revision}, but the run is at revision "
                f"{state['revision']}; ask for the next step and follow that one",
                detail={"expected": expected_revision, "stored": state["revision"]},
            )
        pending = self.next_action(state)
        if pending.name != action_name or spec.actor != actions.ACTOR_AGENT or spec.role is None:
            raise ActionMismatch(
                f"the run waits for {pending.name}, not for an agent on {action_name}; nothing was recorded",
                detail={"pending": pending.name, "reported": action_name},
            )
        issued = state["recovery"]["last_models"].get(spec.role)
        if issued is None or model != issued:
            raise ValidationError(
                f"the {spec.role} was not issued with that model; nothing was recorded",
                problems=[f"model: expected {issued}" if issued is not None else "model: none was issued"],
            )
        result = self._limit_model(model, reason, until, state=state)
        # A report was recorded: when the run now waits, the Manager is told that, not that it only looked.
        return replace(result, guide=guide.for_wait()) if self.store.load(self._active())["limit"] else result

    def _limit_model(self, model: Any, reason: Any, until: Any, *, state: dict[str, Any] | None = None) -> Any:
        """Pass one model over; the run waits only when its policy has no other one.

        ``limit --model`` of the owner reads the run here. A report of the
        Manager hands in the ``state`` it was checked on; the save is refused
        when the stored run has moved since.
        """
        by = "owner" if state is None else "manager"
        alias = model.strip().lower() if isinstance(model, str) else None
        if alias not in models.ALIASES:
            raise ValidationError(
                "the model is not a supported alias; nothing was recorded",
                problems=[f"model: expected one of {', '.join(models.ALIASES)}"],
            )
        reason = "limit" if reason is None else reason
        if reason not in models.SKIP_REASONS:
            raise ValidationError(
                "the reason is not one a model is passed over for; nothing was recorded",
                problems=[f"reason: expected one of {', '.join(models.SKIP_REASONS)}"],
            )
        if until is not None and reason != "limit":
            raise ValidationError(
                "only a usage limit has a reset time; nothing was recorded",
                problems=["until: give it with --reason limit, or leave it out"],
            )
        until = self._read_until(until)
        if state is None:
            state = self.store.load(self._active())
        now = self.clock()
        self._check_until(until, now)
        policy = state["policy"]
        if policy is None:
            raise StateError(
                "this run was started before model policies existed, so it names no model; nothing was recorded. "
                "Record the limit without --model"
            )
        new = copy.deepcopy(state)
        skipped = new["recovery"]["skipped"]
        known = skipped.get(alias)
        if known is not None and known["reason"] == "paid" and reason != "paid":
            # A model that needs paid credits stays passed over for the whole run: no later record
            # of another kind brings it back into the reach of a reset time, a cooldown or resume.
            return self._after_record()
        # Whether the model was in use again: its limit was over as recorded and a role could select it.
        over = known is not None and (
            any(alias in models.eligible(policy, state["recovery"], role, now, order=routing.order_for(state, role))
                for role in models.ROLES)
            # Its waiting time is over but the owner switched the return off: the same record made now is
            # news as well, and not the old one that would bring the model back at once.
            or (known["until"] is None and models.reset_over(policy, known, now))
        )
        if known is not None and not over and (known["reason"], known["until"]) == (reason, until):
            return self._after_record()  # recorded already: nothing changes
        entry = skipped[alias] = models.new_skip(
            policy, known, reason=reason, until=until, now=now, over=over, anew=by == "owner" and until is not None,
            waited=models.waited_seconds(state["recovery"], state["limit"], now),
        )
        events: list[dict[str, Any]] = [
            {"event": "model_skipped", "model": alias, "reason": reason, "until": until, "tries": entry["tries"],
             "by": by}
        ]
        if reason == "limit" and models.skip_try(policy, entry) is None and (
            known is None or known["reason"] != "limit" or models.skip_try(policy, known) is not None
        ):
            # Said also when the run goes on with another model: this one comes back only by the owner's resume.
            events.append({"event": "model_given_up", "model": alias, "tries": entry["tries"] + entry["resets"]})
        record_hold(new, state)
        ready, _ = self._models_ready(new, now)
        again = recorded_reset(new)
        limit = new["limit"]
        # While the run goes on, the model of the action that is out stays the one it was issued with
        # (``last_models``): the switch is journalled when the action is issued with the next model, so
        # a result that still comes for the first one names what it really ran on.
        if limit is not None:
            # The run waits already: the model is recorded, and a wait for models gets its new time.
            if limit["scope"] == "model":
                limit["until"] = again
            if by == "owner" and until is not None:
                new["recovery"]["exhausted"] = False
            events += self._note_used_up(new)
        elif not ready:
            issued = new["counters"].get("held_from")
            new["limit"] = {
                "at": now, "until": again, "revision": issued if isinstance(issued, int) else state["revision"],
                "scope": "model", "source": "owner", "session": None,
            }
            waits = {"event": "limit_recorded", "until": again, "scope": "model", "source": "owner"}
            # The wait that follows from a report of the Manager is no record the owner made.
            events.append(waits if by == "owner" else {**waits, "derived": True})
            events += self._note_used_up(new)
            events += self._give_back(new, now, "limit")
        self._settle(new, now)
        self.store.save(new, expected_revision=state["revision"], events=events)
        return self._after_record()

    def _recovery_allowed(self, state: dict[str, Any], active: str, agreement: str) -> None:
        """:class:`NotContinued` unless a wake-up may end the recorded limit of this run at all.

        Automatic recovery is the owner's decision twice over: the policy
        the run was started with, and the recorded agreement to wake-ups. A
        run started before policies existed has neither, and no default is
        read as a permission.
        """
        policy = state["policy"]
        if policy is None:
            raise NotContinued(
                f"the run {active!r} waits for the Claude usage limit to reset; the owner continues it with "
                "/gvidanto:resume"
            )
        if not policy["recovery"]["auto"]:
            raise NotContinued(
                f"the run {active!r} waits at a Claude usage limit, and recovery is manual for this run: a "
                "wake-up continues nothing; the owner continues it with /gvidanto:resume"
            )
        if agreement != "agreed":
            raise NotContinued(
                f"the run {active!r} waits at a Claude usage limit, and no agreement to wake-ups is recorded for "
                "it: automatic recovery needs that agreement; the owner continues it with /gvidanto:resume"
            )
        if state["recovery"]["exhausted"]:
            raise NotContinued(
                f"the run {active!r} waits at a Claude usage limit, and {used_up_text(state)}: it is not tried "
                "again; only the owner continues the run, with /gvidanto:resume"
            )

    def _manager_problem(self, state: dict[str, Any], active: str) -> str | None:
        """Why the session of this wake-up does not drive the run, by its model; ``None`` when it may or is unknown."""
        policy = state["policy"]
        if policy is None:
            return None
        strict = self._strict_problem(state)
        if strict is not None:
            return f"nothing was continued: {strict}"
        seen, _ = self._manager_seen(state)
        order = models.effective_priority(policy, "manager")
        if seen is None or seen in order:
            return None
        named = "a model outside the supported families" if seen == models.OTHER else seen
        return (
            f"the session of this wake-up runs on {named}, which is not among the models of the run {active!r} "
            f"({', '.join(order)}); nothing was continued. Pin the scheduled task to one of them, or continue "
            "with /gvidanto:resume"
        )

    def _recovery_due(self, state: dict[str, Any], active: str, now: str) -> None:
        """:class:`NotContinued` while the recorded limit may not be tried yet; nothing is written.

        A recorded time is when the module tries again, never proof that
        the limit is over.
        """
        if model_wait(state)[0] == "paid":
            # Whatever the recorded limit covers: past it the run could only wait for these models, and the
            # wake-up would use up an attempt and give up a result that is still out.
            raise NotContinued(f"the run {active!r} waits for a model: {render.PAID_WAIT}: "
                               f"{render.paid_way_out(state)}; nothing was continued")
        kind, again = limit_retry(state)
        if state["limit"]["scope"] == "model":
            ready = self._models_ready(state, now)[0]
        else:
            ready = again is not None and reached(again, now)
        if not ready:
            margin = state["policy"]["recovery"]["reset_margin_minutes"]
            when = (
                f"it is tried again from {again}, "
                + (f"{margin} minutes after the reset time, " if margin else "")
                + "as recorded (a recorded time is when Gvidanto tries again, not proof that the limit is over)"
                if kind == "reset"
                else f"no reset time is known, and it is tried again from {again} (a waiting time, not a reset)"
                if again is not None
                else "no time is recorded at which it could be tried again"
            )
            raise NotContinued(
                f"the run {active!r} waits at a Claude usage limit: {when}; nothing was continued. The owner can "
                "continue at any time with /gvidanto:resume"
            )

    def _recover(self, state: dict[str, Any], new: dict[str, Any], active: str, now: str) -> list[dict[str, Any]]:
        """End the recorded limit in ``new``, counted as one automatic attempt; the event of the journal.

        With the fixed rule nothing is tried again after the attempts the
        policy allows: that is recorded once, :class:`NotContinued` is raised, and only the
        owner continues.
        """
        recovery, policy = state["recovery"], state["policy"]
        if models.fixed_rule(policy["recovery"]) and recovery["attempts"] >= policy["recovery"]["max_attempts"]:
            gave_up = copy.deepcopy(state)
            gave_up["recovery"]["exhausted"] = True
            record_hold(gave_up, state)  # the one result a limited run still takes stays taken once
            try:
                self.store.save(gave_up, expected_revision=state["revision"],
                                events=[{"event": "recovery_exhausted", "attempts": recovery["attempts"]}])
            except StoreConflict:
                pass  # another session saved first; what it wrote stands
            raise NotContinued(
                f"the run {active!r} waits at a Claude usage limit, and {used_up_text(state)}: it is not tried "
                "again; only the owner continues the run, with /gvidanto:resume"
            )
        for key in ("held_from", "held_at", "paused_from"):
            new["counters"].pop(key, None)
        return self._end_limit(new, now, "wake-up")

    # -- what a hook of the host reports -------------------------------------------

    _hook_observation: tuple[dict[str, Any], str] | None = None
    #: The session held the lease when the hook read the run and not any more when it wrote.
    _hook_lost = False

    def _hook_state(self) -> tuple[str, dict[str, Any]] | None:
        """The active run a hook of this session may write to, or ``None``.

        Only a run with a model policy whose lease is in force and held by
        exactly this session: a hook of an unrelated session, of a session
        whose lease ended or was taken over, or of another project changes
        nothing.
        """
        if self._session is None or self._refused():
            return None
        # The files of this checkout as they lie there. For a run on a service branch that is the copy: a
        # read through its own store would fetch, rewrite the copy and take the claim on it, for a session
        # that may have nothing to do with the run. Reading creates and changes nothing.
        local = LocalStore(self.root, self.clock)
        active = local.active_project()
        if active is None:
            return None
        state = local.load(active)
        now = self.clock()
        self._hook_observation = state, now
        if state["policy"] is None or leases.status(state, self._session, now) != leases.MINE:
            return None
        return active, state

    def hook_stop_failure(self, error: Any) -> str:
        """A turn of this session ended with an API error (``StopFailure``); what was done, as one word.

        ``rate_limit`` is recorded like ``limit`` without a scope: a
        refused request does not say which quota was used up. Every other
        error is no usage limit: its kind goes into the journal and nothing
        else changes. No text of the event is stored.
        """
        found = self._hook_state()
        if found is None:
            return "ignored"
        self.store.lock_patience = 0.0  # the hook has a time of its own for all its tries
        active, state = found
        if state["prep"] in ("ORDER", "DONE"):
            return "ignored"  # nothing of the run is going on: there is nothing a limit could hold up
        # The event is about the lease that was seen here: the run, the session and the generation together. A
        # lease the same session took later is another one, and nothing of this event is written under it.
        seen = leases.generation(state)
        kind = error if isinstance(error, str) and error in INTERRUPTION_KINDS else "unknown"
        if kind != "rate_limit":
            if isinstance(self.store, BranchStore):
                return "ignored"  # a note is not worth a fetch and a push
            # Read again just before the note: a session that lost the run meanwhile notes nothing.
            state = self.store.load(active)
            if state["policy"] is None:
                return "ignored"
            if not self._hook_may_record(state, str(self._session), seen):
                self._hook_lost = True
                return "ignored"
            # That read decides nothing: a limit the owner records, the end of the lease or another manager may come
            # before the line is added. The store compares the lease once more inside its lock (D-190).
            if not self._journal(state, {"event": "interruption_recorded", "kind": kind, "source": "hook"}, holding=True):
                self._hook_lost = True
                return "ignored"
            return "interruption_recorded"
        # From here on the report is never lost without a word: a note beside the store holds it until the run
        # does, also when this process ends or is ended by the host.
        session = str(self._session)
        noted = limitnote.write(self.root, project=active, session=session, generation=leases.generation(state),
                                at=self.clock())
        done = self._hook_limit(active, session, seen)
        if done != "limit_not_recorded":
            limitnote.remove(self.root, session)
            return done
        return "limit_noted" if noted else done

    def _hook_limit(self, project_id: str, session: str, seen: int) -> str:
        """Record the limit of a hook on what stands now, patiently: ``limit_recorded``, ``ignored`` or
        ``limit_not_recorded``.

        ``seen`` is the generation of the lease as the hook first read it, in
        the files of the checkout: on a service branch what the branch holds
        is compared with it as well, from the first fetch on.

        A save in between (the owner's pause, a command of this very session)
        does not make the limit untrue, and a writer that holds the lock of
        the store is waited for, on a service branch also through its push.
        All tries and pauses share ``HOOK_SECONDS``. What the event is about
        is the run, the session and the generation of its lease together:
        once one of them is another, nothing is written.
        """
        ends, pause, failed = time.monotonic() + HOOK_SECONDS, HOOK_PAUSES[0], 0
        while True:
            try:
                if self.store.active_project() != project_id:
                    return "ignored"
                state = self.store.load(project_id)
                if state["prep"] in ("ORDER", "DONE"):
                    return "ignored"
                limit = state["limit"]
                if limit is not None and (limit["source"], limit["session"]) == ("hook", session):
                    return "limit_recorded"  # by a command that found the note first, or by an answer that was lost
                if not self._hook_may_record(state, session, seen):
                    self._hook_lost = True  # it ended, was given back or was taken anew since the hook saw it
                    return "ignored"
                recorded = self._record_limit(None, scope="unknown", source="hook", session=session, generation=seen,
                                              project=project_id)
                return "limit_recorded" if recorded else "ignored"
            except StoreConflict:
                pass  # somebody saved first, or holds the lock
            except (GvidantoError, OSError):
                failed += 1  # the store or its remote does not answer
                if failed >= HOOK_FAILURES:
                    return "limit_not_recorded"
            if time.monotonic() + pause >= ends:
                return "limit_not_recorded"
            time.sleep(pause)
            pause = min(pause * 1.5, HOOK_PAUSES[1])

    def _take_up_note(self) -> None:
        """Turn the note of a hook that could not save into the record it was about, or drop it.

        A session that calls the module is at work again, so its own note is
        over. Another one records it only while the noted lease stands as it
        was: exactly what the hook would have written then, with the time of
        the note. What cannot be saved now stays noted; what does not stand
        any more is removed. That is told from the files of this checkout: a
        run on a service branch is fetched only for a note that may stand.
        """
        notes = limitnote.left(self.root)  # before the state: one that is written later is judged by the next command
        if not notes:
            return
        if self._session is not None:
            limitnote.remove(self.root, self._session)
        try:
            note = self._standing_note(LocalStore(self.root, self.clock))
        except (GvidantoError, OSError):
            return  # the command itself says what is wrong with the store
        limitnote.sweep(self.root, notes, note["session"] if note is not None else None)
        if note is None:
            return
        with contextlib.suppress(StoreConflict):
            if isinstance(self.store, BranchStore):
                note = self._standing_note(self.store)
            if note is not None:
                self._record_limit(None, scope="unknown", source="hook", session=note["session"],
                                   generation=note["generation"], project=note["project"], at=note["at"])
            limitnote.sweep(self.root, notes, None)

    def _standing_note(self, store: LocalStore) -> dict[str, Any] | None:
        """The note about the lease of the active run of ``store``, while a limit could still hold the run up."""
        active = store.active_project()
        state = store.load(active) if active is not None else None
        if state is None or state["prep"] in ("ORDER", "DONE"):
            return None
        return limitnote.standing(self.root, state, self.clock())

    def hook_session_start(self, model: Any) -> str:
        """A session started or resumed (``SessionStart``): keep the family of its model; what was done."""
        family = models.family_of(model) if isinstance(model, str) and MODEL_TEXT.match(model) else None
        found = self._hook_state()  # local snapshot only, including when no model was supplied
        if found is None or family is None or isinstance(self.store, BranchStore):
            return "ignored"
        active, state = found
        stored = state["recovery"]["manager"]
        if stored is not None and (stored["model"], stored["source"], stored["session"]) == (
            family, "hook", self._session
        ):
            return "unchanged"
        new = copy.deepcopy(state)
        now = self.clock()
        new["recovery"]["manager"] = {"model": family, "source": "hook", "session": self._session, "at": now}
        preferred = models.effective_priority(state["policy"], "manager")[0]
        record_hold(new, state)  # a result that is out is still taken once
        try:
            self.store.save(new, expected_revision=state["revision"], events=[
                {"event": "manager_model", "model": family, "source": "hook", "preferred": preferred,
                 "applied": family == preferred}
            ])
        except StoreConflict:
            # Saved on the state that was seen, or not at all. Whether the lease went with it is said apart
            # from a run that only moved, which stays the error it was.
            if not self._hook_may_record(self.store.load(active), str(self._session), leases.generation(state)):
                self._hook_lost = True
                return "ignored"
            raise
        return "manager_recorded"


__all__ = [
    "INTERRUPTION_KINDS", "MODEL_TEXT", "Recovery", "held_from", "limit_observation", "model_wait", "models_ready",
    "limit_retry", "limit_state", "models_back", "record_hold", "recorded_reset", "still_taken", "tries_used_up",
]
