"""The model policy of a run: which model a role is given, and when a model is passed over.

Pure rules, no input or output. The module cannot select or verify the
model of a session: it tells the Manager which model to pass to the agent
tool for a subagent, records what the Manager or a hook reported, and
decides from recorded facts alone. A recorded reset time makes a model
eligible again; it never proves that the model answers.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from gvidanto.clock import is_time, parse_time, reached, seconds_between, shifted
from gvidanto.errors import ValidationError
from gvidanto.risk import RISKS

#: The aliases Claude Code documents for a model family. The agent tool takes an alias only.
ALIASES = ("fable", "opus", "sonnet", "haiku")
#: The built-in order of automatic selection. Haiku is used only when the owner names it.
BUILTIN_PRIORITY = ("fable", "opus", "sonnet")
MODES = ("auto", "strict", "custom")
ROLES = ("manager", "planner", "implementer", "reviewer", "expert")
#: The order each role has in a new run whose owner named none (P11). The Manager's is only what the run
#: prefers: the host decides which model a session runs on.
ROLE_DEFAULTS: dict[str, tuple[str, ...]] = {
    "manager": ("opus", "sonnet", "fable"),
    "planner": ("fable", "opus", "sonnet"),
    "implementer": ("opus", "fable", "sonnet"),
    "reviewer": ("fable", "opus", "sonnet"),
    "expert": ("fable", "opus", "sonnet"),
}
#: Who reviews: ``adaptive`` picks the order by the risk of the change, ``fixed`` keeps the Reviewer's order.
ROUTINGS = ("adaptive", "fixed")
#: The order of the Reviewer's models for each risk of a change (``gvidanto.risk``).
TIER_DEFAULTS: dict[str, tuple[str, ...]] = {
    "simple": ("sonnet", "opus", "fable"),
    "normal": ("opus", "fable", "sonnet"),
    "complex": ("fable", "opus", "sonnet"),
    "sensitive": ("fable", "opus", "sonnet"),
}
#: Where the order of a risk comes from: the built-in one, the owner's list for that risk, the owner's list
#: for the Reviewer, the owner's order of the run, the strict model, or fixed routing.
TIER_BASES = ("default", "owner", "reviewer_list", "run_order", "strict", "fixed")
SUGGESTION_WORDS = ("report", "ignore")
STYLE_WORDS = ("ignore", "report")
#: Completed review rounds a phase may have, and the last round whose minor findings go to the Implementer.
REVIEW_BOUNDS = {"max_rounds": (1, 31), "minor_rounds": (0, 31)}
REVIEW_DEFAULTS: dict[str, Any] = {
    "routing": "adaptive", "prefer_different": True, "second_pass": True, "max_rounds": 4, "minor_rounds": 2,
    "suggestions": "report", "style": "ignore",
}
#: How much an expert is asked to think: a level of the host, or ``inherit`` for the level of the session. The
#: module can only name it; whether the host offers it for a subagent is not known here.
EFFORTS = ("inherit", "low", "medium", "high", "xhigh", "max")
SPECIALIZATIONS = ("auto", "off")
EXPERT_BOUNDS = {"max_per_dispute": (1, 2), "experiment_minutes": (1, 15)}
EXPERT_DEFAULTS: dict[str, Any] = {
    "effort": "max", "specialization": "auto", "prefer_different": True, "max_per_dispute": 2,
    "experiments": True, "experiment_minutes": 15,
}
#: Why a model is passed over: its own usage limit, not offered to this account or host, or usable
#: only on paid credits.
SKIP_REASONS = ("limit", "unavailable", "paid")
#: What a recorded limit covers: not known, every model of the account, or one model.
LIMIT_SCOPES = ("unknown", "shared", "model")
LIMIT_SOURCES = ("owner", "hook")
#: When a usage limit is tried again. With a recorded reset time: ``reset_margin_minutes`` after it. With none:
#: after each of ``intervals`` in turn, then every ``long_interval_minutes``, until ``max_wait_days`` after
#: those regular tries began; then the owner decides. ``max_attempts`` and ``cooldown_minutes`` are the fixed rule of
#: the versions before 0.5.0: it holds where ``intervals`` is null (:func:`fixed_rule`).
RECOVERY_DEFAULTS: dict[str, Any] = {
    "auto": True, "max_attempts": 3, "cooldown_minutes": 60, "intervals": [30, 60, 90, 130],
    "long_interval_minutes": 300, "max_wait_days": 7, "reset_margin_minutes": 2,
}
RECOVERY_BOUNDS = {
    "max_attempts": (1, 10), "cooldown_minutes": (15, 1440), "long_interval_minutes": (15, 1440),
    "max_wait_days": (1, 14), "reset_margin_minutes": (0, 60),
}
#: The bounds of one interval in minutes, and how many a list may have.
INTERVAL_BOUNDS = (15, 1440)
INTERVALS_MOST = 12
REPORT_DETAILS = ("brief", "standard", "detailed")
REPORT_DEFAULTS: dict[str, Any] = {"detail": "standard", "model_switches": True, "recovery_time": True}
#: A model identifier of the host that belongs to none of the families above.
OTHER = "other"
MANAGER_SOURCES = ("hook", "reported")

_POLICY_KEYS = {"models", "roles", "recovery", "reports", "review", "expert"}
_REVIEW_KEYS = {*REVIEW_DEFAULTS, "tiers", "basis"}
_MODELS_KEYS = {"mode", "priority", "return_preferred"}
_RECOVERY_KEYS = {"skipped", "attempts", "last_attempt_at", "exhausted", "manager", "last_models", "since", "step",
                  "issue", "waited"}
_SKIP_KEYS = {"reason", "at", "until", "tries", "resets", "began", "regular", "waited"}
_ISSUE_KEYS = {"id", "count", "model", "at", "revision"}
_MANAGER_KEYS = {"model", "source", "session", "at"}


def parse_models(value: Any, *, where: str = "models") -> list[str]:
    """A list of aliases from a comma-separated text or a list: lower case, in order, without repeats."""
    if isinstance(value, str):
        items: list[Any] = value.split(",")
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        raise ValidationError(f"{where}: expected model aliases", problems=[f"{where}: expected a list of aliases"])
    found: list[str] = []
    for item in items:
        name = item.strip().lower() if isinstance(item, str) else ""
        if name not in ALIASES:
            raise ValidationError(
                f"{where}: not a supported model alias",
                problems=[f"{where}: expected one or more of {', '.join(ALIASES)}, separated by commas"],
            )
        if name not in found:
            found.append(name)
    if not found:
        raise ValidationError(f"{where}: the list is empty", problems=[f"{where}: name at least one model"])
    return found


def family_of(identifier: Any) -> str | None:
    """The alias of the family a model identifier of the host belongs to, ``other``, or ``None`` for no text."""
    if not isinstance(identifier, str) or not identifier.strip():
        return None
    name = identifier.strip().lower()
    for alias in ALIASES:
        if alias in name:
            return alias
    return OTHER


def default_policy() -> dict[str, Any]:
    """The policy of a run started with no configuration at all."""
    return {
        "models": {"mode": "auto", "priority": list(BUILTIN_PRIORITY), "return_preferred": True},
        "roles": {role: list(ROLE_DEFAULTS[role]) for role in ROLES},
        "recovery": {**RECOVERY_DEFAULTS, "intervals": list(RECOVERY_DEFAULTS["intervals"])},
        "reports": dict(REPORT_DEFAULTS),
        "review": default_review(),
        "expert": dict(EXPERT_DEFAULTS),
    }


def default_review() -> dict[str, Any]:
    """How reviews are routed and bounded when the owner set nothing."""
    return {
        **REVIEW_DEFAULTS,
        "tiers": {name: list(TIER_DEFAULTS[name]) for name in RISKS},
        "basis": {name: "default" for name in RISKS},
    }


def new_recovery() -> dict[str, Any]:
    """The runtime record of a run in which nothing was passed over yet."""
    return {
        "skipped": {}, "attempts": 0, "last_attempt_at": None, "exhausted": False, "manager": None,
        "last_models": {},
        # The row of limits of the whole run without a reset time since the last accepted result: how many
        # of its tries were used, and when its regular tries began, after the listed intervals.
        "since": None, "step": 0,
        # The agent action that is out as it was handed out last: with which model, when, and at which revision.
        "issue": None,
        # The seconds the run waited at limits, the waits that ended only (``waited_seconds``).
        "waited": 0,
    }


def fixed_rule(bounds: Mapping[str, Any]) -> bool:
    """Whether a policy tries an unknown reset the old way: one cooldown, a fixed number of times."""
    return bounds["intervals"] is None


def _interval(bounds: Mapping[str, Any], step: int) -> int:
    intervals = bounds["intervals"]
    return intervals[step] if step < len(intervals) else bounds["long_interval_minutes"]


def most_tries(bounds: Mapping[str, Any]) -> int:
    """How many tries of an unknown reset a row has at most: the listed ones, and the regular ones that fit."""
    return len(bounds["intervals"]) + bounds["max_wait_days"] * 24 * 60 // bounds["long_interval_minutes"]


def extended_since(bounds: Mapping[str, Any], *, step: int, since: str | None, now: str) -> str | None:
    """When the regular tries of a row began: with the record at which the listed intervals are used up."""
    if since is not None or fixed_rule(bounds) or step < len(bounds["intervals"]):
        return since
    return now


def next_try(
    bounds: Mapping[str, Any], *, at: str, until: str | None, step: int, since: str | None
) -> tuple[str, str] | None:
    """What a limit recorded at ``at`` waits for and when it may be tried: (``reset`` or ``cooldown``, time).

    ``step`` tries of the row were used up already, and its regular tries
    began at ``since`` (:func:`extended_since`): the days are counted from
    there. ``None`` when the row may not be longer. The time is computed from
    recorded facts and the snapshot of the policy alone, so every session
    and every restart finds the same one.
    """
    if until is not None:
        return "reset", shifted(until, bounds["reset_margin_minutes"] * 60)
    if fixed_rule(bounds):
        return ("cooldown", shifted(at, bounds["cooldown_minutes"] * 60)) if step < bounds["max_attempts"] else None
    if step >= most_tries(bounds):
        return None
    again = shifted(at, _interval(bounds, step) * 60)
    if since is not None and seconds_between(since, again) > bounds["max_wait_days"] * 86400:
        return None
    return "cooldown", again


def skip_try(policy: Mapping[str, Any], skip: Mapping[str, Any]) -> tuple[str, str] | None:
    """When a model passed over for its limit may be used again; ``None`` when nothing on record brings it back.

    The days of a row are days in which the run itself waited at a limit:
    ``waited`` is how long it had done so at this record, ``began`` and
    ``regular`` how long at the first record of the row and when its regular
    tries began. While the run works on with another model they stand still,
    and the number of tries bounds the row.

    Reset times the Manager reports one after the other, with no accepted
    result in between, are bounded the same way. A recorded time is waited
    for however far away it is, and so is the one of the next refusal; from
    the third record of a row on the days count.
    """
    if skip["reason"] != "limit":
        return None
    bounds = policy["recovery"]
    if not fixed_rule(bounds):
        most = bounds["max_wait_days"] * 86400
        if skip["until"] is not None:
            spent = skip["waited"] - skip["began"] if skip["began"] is not None else 0
            if skip["resets"] >= most_tries(bounds) or skip["resets"] > 1 and spent > most:
                return None
        elif skip["regular"] is not None and (
            skip["waited"] - skip["regular"] + _interval(bounds, skip["tries"]) * 60 > most
        ):
            return None
    return next_try(bounds, at=skip["at"], until=skip["until"], step=skip["tries"], since=None)


def new_skip(
    policy: Mapping[str, Any], known: Mapping[str, Any] | None, *, reason: str, until: str | None, now: str,
    over: bool = False, anew: bool = False, waited: int = 0,
) -> dict[str, Any]:
    """The record of a model that is passed over, after ``known``, the one there was.

    ``over``: the model was tried again since ``known`` and does not answer
    still, which uses up one try. ``anew``: the owner named a reset time, so
    the row ends. Every record of an unknown reset waits from itself: from
    an older one, made for another reason or with a time, its waiting time
    could be over already. ``waited``: the seconds the run waited at limits
    since it was started (:func:`waited_seconds`).
    """
    bounds = policy["recovery"]
    row = {"tries": 0, "resets": 0, "began": waited, "regular": None, "waited": waited}
    if reason == "paid":
        return {**row, "reason": "paid", "at": known["at"] if known is not None else now, "until": None,
                "tries": known["tries"] if known is not None else 0}
    unknown = reason == "limit" and until is None
    entry = {**row, "reason": reason, "at": now, "until": until}
    if known is None or (anew and not fixed_rule(bounds)):
        return entry
    entry["at"] = now if over or unknown else known["at"]
    if fixed_rule(bounds):
        entry["tries"] = known["tries"] + (1 if over else 0)
        return entry
    if known["began"] is None:
        return entry  # its row ended with a success
    entry.update({key: known[key] for key in ("tries", "resets", "began", "regular")})
    if over and known["reason"] == "limit":
        entry["tries" if known["until"] is None else "resets"] += 1
    if unknown and entry["regular"] is None and entry["tries"] >= len(bounds["intervals"]):
        entry["regular"] = waited
    return entry


def waited_seconds(recovery: Mapping[str, Any], limit: Mapping[str, Any] | None, now: str) -> int:
    """How long the run waited at limits since it was started, a wait that still lasts included."""
    lasting = seconds_between(limit["at"], now) if limit is not None else 0.0
    return int(recovery["waited"] + max(0.0, lasting))


def after_success(policy: Mapping[str, Any], recovery: dict[str, Any], model: str | None, issued_at: str) -> bool:
    """A result of ``model``, issued at ``issued_at``, was accepted: its row is over. Whether anything changed.

    Only when the model was issued after its limit was over as recorded: a
    result of an earlier issue says nothing about the time after the limit,
    whenever it comes in. Other models keep their rows. Where the owner
    switched the return to the preferred model off, the model stays marked
    as passed over, with a new row, because a role must not move back up its
    order for it.
    """
    skip = recovery["skipped"].get(model)
    if skip is None or not reset_over(policy, skip, issued_at):
        return False
    if policy["models"]["return_preferred"]:
        del recovery["skipped"][model]
        return True
    changed = skip["began"] is not None
    skip.update(tries=0, resets=0, began=None, regular=None)
    return changed


def effective_priority(policy: Mapping[str, Any], role: str) -> list[str]:
    """The order a role selects from: the strict model alone, else its own list, else the run's."""
    models = policy["models"]
    if models["mode"] == "strict":
        return list(models["priority"][:1])
    own = policy["roles"].get(role)
    return list(own) if own else list(models["priority"])


def reset_over(policy: Mapping[str, Any], skip: Mapping[str, Any], now: str) -> bool:
    """Whether the usage limit of a passed-over model is over as far as it is recorded.

    At the time of :func:`next_try`: after the recorded reset time, or after
    a waiting time, for a bounded while. A model that is unavailable or needs
    paid credits never comes back by itself. A recorded time is when to try
    again, not proof.
    """
    found = skip_try(policy, skip)
    return found is not None and reached(found[1], now)


def skip_over(policy: Mapping[str, Any], skip: Mapping[str, Any], now: str) -> bool:
    """Whether a passed-over model returns by itself while another model of the order is usable.

    Only with ``return_preferred`` on. With it off a model that was passed
    over stays passed over as long as the role has a model that never was
    (:func:`eligible` decides for a role that has none left).
    """
    return bool(policy["models"]["return_preferred"]) and reset_over(policy, skip, now)


def _order(policy: Mapping[str, Any], role: str, order: Sequence[str] | None) -> list[str]:
    return list(order) if order is not None else effective_priority(policy, role)


def _sticky(recovery: Mapping[str, Any], order: Sequence[str]) -> list[str]:
    """With ``return_preferred`` off: the models of the order that were never passed over."""
    return [name for name in order if name not in recovery["skipped"]]


def eligible(
    policy: Mapping[str, Any], recovery: Mapping[str, Any], role: str, now: str, *, order: Sequence[str] | None = None
) -> list[str]:
    """The models of the role's order that may be used now, in order.

    ``order`` is the order of one action when it is not the role's own: a
    review has one by the risk of its change (``gvidanto.routing``).

    With ``return_preferred`` on, a model whose limit is over as recorded
    is used again. With it off the role stays on the models that were never
    passed over, and does not move back up the order; only when none of
    those is left do the models whose limit is over as recorded count again,
    because a role without any model would otherwise wait for ever.
    """
    skipped = recovery["skipped"]
    order = _order(policy, role, order)
    if not policy["models"]["return_preferred"]:
        kept = _sticky(recovery, order)
        if kept:
            return kept
    return [name for name in order if name not in skipped or reset_over(policy, skipped[name], now)]


def choose(
    policy: Mapping[str, Any], recovery: Mapping[str, Any], role: str, now: str, *, order: Sequence[str] | None = None
) -> dict[str, Any]:
    """The model to issue for a role, and the ones to fall back to when the host refuses it."""
    order = _order(policy, role, order)
    usable = eligible(policy, recovery, role, now, order=order)
    preferred = order[0]
    if not usable:
        return {"model": None, "fallbacks": [], "preferred": preferred, "reason": "none_eligible"}
    strict = policy["models"]["mode"] == "strict"
    return {
        "model": usable[0],
        "fallbacks": [] if strict else usable[1:],
        "preferred": preferred,
        "reason": "preferred" if usable[0] == preferred else "fallback",
    }


def next_eligible_at(
    policy: Mapping[str, Any], recovery: Mapping[str, Any], role: str, now: str, *, order: Sequence[str] | None = None
) -> str | None:
    """The earliest time a passed-over model of the role's order may be tried again, when one is known.

    ``None`` when no time is on record, and also with ``return_preferred``
    off while the role still has a model that was never passed over: then
    nothing comes back by itself. ``now`` is not needed for it: the time may
    have passed already.
    """
    return retry(policy, recovery, role, order=order)[1]


def retry(
    policy: Mapping[str, Any], recovery: Mapping[str, Any], role: str, *, order: Sequence[str] | None = None
) -> tuple[str, str | None]:
    """What brings a model back to a role whose models are all passed over, from recorded facts alone.

    ``reset``: the earliest time follows a reset time somebody recorded, by
    the margin of the policy. ``cooldown``: no reset time is known there, and
    the time is only when the module tries again; it is never shown as a reset. ``paid``: every model
    needs paid credits, so nothing in this run brings one back. ``none``:
    nothing on record does, and the owner's ``resume`` clears what is not
    ``paid``.
    """
    order = _order(policy, role, order)
    if not policy["models"]["return_preferred"] and _sticky(recovery, order):
        return "none", None
    if all(recovery["skipped"].get(name, {}).get("reason") == "paid" for name in order):
        return "paid", None
    times: list[tuple[str, str]] = []
    for name in order:
        skip = recovery["skipped"].get(name)
        found = skip_try(policy, skip) if skip is not None else None
        if found is not None:
            times.append((found[1], found[0]))
    if not times:
        return "none", None
    at, kind = min(times, key=lambda item: (parse_time(item[0]), item[1]))
    return kind, at


def _aliases(value: Any) -> bool:
    return (
        isinstance(value, list) and bool(value) and all(isinstance(item, str) and item in ALIASES for item in value)
        and len(set(value)) == len(value)
    )


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_intervals(value: Any) -> bool:
    """Whether ``value`` is a list of waiting times in minutes, inside the bounds."""
    low, high = INTERVAL_BOUNDS
    return isinstance(value, list) and 1 <= len(value) <= INTERVALS_MOST and all(
        _whole(item) and low <= item <= high for item in value
    )


def policy_problems(value: Any, where: str = "policy") -> list[str]:
    """What is wrong with a stored policy snapshot; empty when it is valid."""
    if not isinstance(value, dict) or set(value) != _POLICY_KEYS:
        return [f"{where}: expected exactly {', '.join(sorted(_POLICY_KEYS))}"]
    problems: list[str] = []
    models = value["models"]
    if not isinstance(models, dict) or set(models) != _MODELS_KEYS:
        problems.append(f"{where}.models: expected exactly {', '.join(sorted(_MODELS_KEYS))}")
    else:
        if models["mode"] not in MODES:
            problems.append(f"{where}.models.mode: expected {', '.join(MODES)}")
        if not _aliases(models["priority"]):
            problems.append(f"{where}.models.priority: expected a list of model aliases without repeats")
        elif models["mode"] == "strict" and len(models["priority"]) != 1:
            problems.append(f"{where}.models.priority: a strict policy names exactly one model")
        elif models["mode"] == "auto" and models["priority"] != list(BUILTIN_PRIORITY):
            problems.append(f"{where}.models.priority: the automatic order is {', '.join(BUILTIN_PRIORITY)}")
        if not isinstance(models["return_preferred"], bool):
            problems.append(f"{where}.models.return_preferred: expected true or false")
    roles = value["roles"]
    if not isinstance(roles, dict) or set(roles) != set(ROLES):
        problems.append(f"{where}.roles: expected exactly {', '.join(ROLES)}")
    else:
        for role in ROLES:
            if roles[role] is not None and not _aliases(roles[role]):
                problems.append(f"{where}.roles.{role}: expected null or a list of model aliases without repeats")
    recovery = value["recovery"]
    if not isinstance(recovery, dict) or set(recovery) != set(RECOVERY_DEFAULTS):
        problems.append(f"{where}.recovery: expected exactly {', '.join(sorted(RECOVERY_DEFAULTS))}")
    else:
        if not isinstance(recovery["auto"], bool):
            problems.append(f"{where}.recovery.auto: expected true or false")
        for key, (low, high) in RECOVERY_BOUNDS.items():
            if not _whole(recovery[key]) or not low <= recovery[key] <= high:
                problems.append(f"{where}.recovery.{key}: expected a whole number from {low} to {high}")
        if recovery["intervals"] is not None and not is_intervals(recovery["intervals"]):
            problems.append(
                f"{where}.recovery.intervals: expected null or 1 to {INTERVALS_MOST} whole numbers from "
                f"{INTERVAL_BOUNDS[0]} to {INTERVAL_BOUNDS[1]}"
            )
    reports = value["reports"]
    if not isinstance(reports, dict) or set(reports) != set(REPORT_DEFAULTS):
        problems.append(f"{where}.reports: expected exactly {', '.join(sorted(REPORT_DEFAULTS))}")
    else:
        if reports["detail"] not in REPORT_DETAILS:
            problems.append(f"{where}.reports.detail: expected {', '.join(REPORT_DETAILS)}")
        for key in ("model_switches", "recovery_time"):
            if not isinstance(reports[key], bool):
                problems.append(f"{where}.reports.{key}: expected true or false")
    if value["review"] is not None:  # a run of an earlier version has none: it reviews as it was started
        problems.extend(review_problems(value["review"], f"{where}.review"))
    if value["expert"] is not None:  # neither has a run of version 0.4.0
        problems.extend(expert_problems(value["expert"], f"{where}.expert"))
    return problems


def expert_problems(value: Any, where: str = "expert") -> list[str]:
    """What is wrong with the expert part of a policy snapshot; empty when it is valid."""
    if not isinstance(value, dict) or set(value) != set(EXPERT_DEFAULTS):
        return [f"{where}: expected exactly {', '.join(sorted(EXPERT_DEFAULTS))}"]
    problems: list[str] = []
    for key, words in (("effort", EFFORTS), ("specialization", SPECIALIZATIONS)):
        if value[key] not in words:
            problems.append(f"{where}.{key}: expected {', '.join(words)}")
    for key in ("prefer_different", "experiments"):
        if not isinstance(value[key], bool):
            problems.append(f"{where}.{key}: expected true or false")
    for key, (low, high) in EXPERT_BOUNDS.items():
        if not _whole(value[key]) or not low <= value[key] <= high:
            problems.append(f"{where}.{key}: expected a whole number from {low} to {high}")
    return problems


def review_problems(value: Any, where: str = "review") -> list[str]:
    """What is wrong with the review part of a policy snapshot; empty when it is valid."""
    if not isinstance(value, dict) or set(value) != _REVIEW_KEYS:
        return [f"{where}: expected exactly {', '.join(sorted(_REVIEW_KEYS))}"]
    problems: list[str] = []
    for key, words in (("routing", ROUTINGS), ("suggestions", SUGGESTION_WORDS), ("style", STYLE_WORDS)):
        if value[key] not in words:
            problems.append(f"{where}.{key}: expected {', '.join(words)}")
    for key in ("prefer_different", "second_pass"):
        if not isinstance(value[key], bool):
            problems.append(f"{where}.{key}: expected true or false")
    for key, (low, high) in REVIEW_BOUNDS.items():
        if not _whole(value[key]) or not low <= value[key] <= high:
            problems.append(f"{where}.{key}: expected a whole number from {low} to {high}")
    tiers, basis = value["tiers"], value["basis"]
    if not isinstance(tiers, dict) or set(tiers) != set(RISKS) or not all(_aliases(item) for item in tiers.values()):
        problems.append(f"{where}.tiers: expected a list of model aliases for each of {', '.join(RISKS)}")
    if not isinstance(basis, dict) or set(basis) != set(RISKS) or not all(
        isinstance(item, str) and item in TIER_BASES for item in basis.values()
    ):
        problems.append(f"{where}.basis: expected one of {', '.join(TIER_BASES)} for each of {', '.join(RISKS)}")
    return problems


def recovery_problems(value: Any, where: str = "recovery") -> list[str]:
    """What is wrong with a stored runtime record; empty when it is valid."""
    if not isinstance(value, dict) or set(value) != _RECOVERY_KEYS:
        return [f"{where}: expected exactly {', '.join(sorted(_RECOVERY_KEYS))}"]
    problems: list[str] = []
    skipped = value["skipped"]
    if not isinstance(skipped, dict):
        problems.append(f"{where}.skipped: expected an object")
    else:
        for name, skip in skipped.items():
            place = f"{where}.skipped.{name}"
            if name not in ALIASES or not isinstance(skip, dict) or set(skip) != _SKIP_KEYS:
                problems.append(f"{place}: expected a model alias with exactly {', '.join(sorted(_SKIP_KEYS))}")
                continue
            if skip["reason"] not in SKIP_REASONS:
                problems.append(f"{place}.reason: expected {', '.join(SKIP_REASONS)}")
            if not is_time(skip["at"]):
                problems.append(f"{place}.at: expected a UTC time")
            if skip["until"] is not None and not is_time(skip["until"]):
                problems.append(f"{place}.until: expected a UTC time or null")
            if not _whole(skip["tries"]) or skip["tries"] < 0:
                problems.append(f"{place}.tries: expected a whole number from 0")
            for key in ("resets", "waited"):
                if not _whole(skip[key]) or skip[key] < 0:
                    problems.append(f"{place}.{key}: expected a whole number from 0")
            for key in ("began", "regular"):
                if skip[key] is not None and (not _whole(skip[key]) or skip[key] < 0):
                    problems.append(f"{place}.{key}: expected null or a whole number from 0")
    if not _whole(value["attempts"]) or value["attempts"] < 0:
        problems.append(f"{where}.attempts: expected a whole number from 0")
    if value["last_attempt_at"] is not None and not is_time(value["last_attempt_at"]):
        problems.append(f"{where}.last_attempt_at: expected a UTC time or null")
    if value["since"] is not None and not is_time(value["since"]):
        problems.append(f"{where}.since: expected a UTC time or null")
    for key in ("step", "waited"):
        if not _whole(value[key]) or value[key] < 0:
            problems.append(f"{where}.{key}: expected a whole number from 0")
    issue = value["issue"]
    if issue is not None and (
        not isinstance(issue, dict) or set(issue) != _ISSUE_KEYS or issue["model"] not in ALIASES
        or not isinstance(issue["id"], str) or not is_time(issue["at"])
        or not all(_whole(issue[key]) and issue[key] >= 0 for key in ("count", "revision"))
    ):
        problems.append(f"{where}.issue: expected null or exactly {', '.join(sorted(_ISSUE_KEYS))}")
    if not isinstance(value["exhausted"], bool):
        problems.append(f"{where}.exhausted: expected true or false")
    manager = value["manager"]
    if manager is not None:
        if not isinstance(manager, dict) or set(manager) != _MANAGER_KEYS:
            problems.append(f"{where}.manager: expected null or exactly {', '.join(sorted(_MANAGER_KEYS))}")
        else:
            if manager["model"] not in (*ALIASES, OTHER):
                problems.append(f"{where}.manager.model: expected a model alias or {OTHER}")
            if manager["source"] not in MANAGER_SOURCES:
                problems.append(f"{where}.manager.source: expected {' or '.join(MANAGER_SOURCES)}")
            if manager["session"] is not None and not isinstance(manager["session"], str):
                problems.append(f"{where}.manager.session: expected a text or null")
            if not is_time(manager["at"]):
                problems.append(f"{where}.manager.at: expected a UTC time")
    last = value["last_models"]
    if not isinstance(last, dict) or any(role not in ROLES or name not in ALIASES for role, name in last.items()):
        problems.append(f"{where}.last_models: expected roles with the model alias last issued for each")
    return problems


__all__ = [
    "ALIASES", "BUILTIN_PRIORITY", "INTERVALS_MOST", "INTERVAL_BOUNDS", "EFFORTS", "EXPERT_BOUNDS", "EXPERT_DEFAULTS", "SPECIALIZATIONS",
    "expert_problems",
    "LIMIT_SCOPES", "LIMIT_SOURCES", "MANAGER_SOURCES", "MODES", "OTHER",
    "RECOVERY_BOUNDS", "RECOVERY_DEFAULTS", "REPORT_DEFAULTS", "REPORT_DETAILS", "REVIEW_BOUNDS", "REVIEW_DEFAULTS",
    "ROLES", "ROLE_DEFAULTS", "ROUTINGS", "SKIP_REASONS", "STYLE_WORDS", "SUGGESTION_WORDS", "TIER_BASES",
    "TIER_DEFAULTS", "after_success", "choose", "default_policy", "default_review", "effective_priority", "eligible",
    "extended_since", "family_of", "fixed_rule", "is_intervals", "most_tries", "new_recovery", "new_skip", "next_eligible_at", "next_try",
    "parse_models", "retry", "policy_problems", "recovery_problems", "reset_over", "review_problems",
    "skip_over", "skip_try", "waited_seconds",
]
