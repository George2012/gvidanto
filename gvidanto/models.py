"""The model policy of a run: which model a role is given, and when a model is passed over.

Pure rules, no input or output. The module cannot select or verify the
model of a session: it tells the Manager which model to pass to the agent
tool for a subagent, records what the Manager or a hook reported, and
decides from recorded facts alone. A recorded reset time makes a model
eligible again; it never proves that the model answers.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from gvidanto.clock import is_time, seconds_between, shifted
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
RECOVERY_DEFAULTS: dict[str, Any] = {"auto": True, "max_attempts": 3, "cooldown_minutes": 60}
RECOVERY_BOUNDS = {"max_attempts": (1, 10), "cooldown_minutes": (15, 1440)}
REPORT_DETAILS = ("brief", "standard", "detailed")
REPORT_DEFAULTS: dict[str, Any] = {"detail": "standard", "model_switches": True, "recovery_time": True}
#: A model identifier of the host that belongs to none of the families above.
OTHER = "other"
MANAGER_SOURCES = ("hook", "reported")

_POLICY_KEYS = {"models", "roles", "recovery", "reports", "review", "expert"}
_REVIEW_KEYS = {*REVIEW_DEFAULTS, "tiers", "basis"}
_MODELS_KEYS = {"mode", "priority", "return_preferred"}
_RECOVERY_KEYS = {"skipped", "attempts", "last_attempt_at", "exhausted", "manager", "last_models"}
_SKIP_KEYS = {"reason", "at", "until", "tries"}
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
        "recovery": dict(RECOVERY_DEFAULTS),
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
    }


def effective_priority(policy: Mapping[str, Any], role: str) -> list[str]:
    """The order a role selects from: the strict model alone, else its own list, else the run's."""
    models = policy["models"]
    if models["mode"] == "strict":
        return list(models["priority"][:1])
    own = policy["roles"].get(role)
    return list(own) if own else list(models["priority"])


def reset_over(policy: Mapping[str, Any], skip: Mapping[str, Any], now: str) -> bool:
    """Whether the usage limit of a passed-over model is over as far as it is recorded.

    At the recorded reset time; without one, after the cooldown, a bounded
    number of times. A model that is unavailable or needs paid credits never
    comes back by itself. A recorded time is when to try again, not proof.
    """
    if skip["reason"] != "limit":
        return False
    if skip["until"] is not None:
        return seconds_between(skip["until"], now) >= 0
    recovery = policy["recovery"]
    if skip["tries"] >= recovery["max_attempts"]:
        return False
    return seconds_between(shifted(skip["at"], recovery["cooldown_minutes"] * 60), now) >= 0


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

    ``reset``: the earliest time is a reset time somebody recorded.
    ``cooldown``: no reset time is known there, and the time is only when the
    module tries again; it is never shown as a reset. ``paid``: every model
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
    bounds = policy["recovery"]
    for name in order:
        skip = recovery["skipped"].get(name)
        if skip is None or skip["reason"] != "limit":
            continue
        if skip["until"] is not None:
            times.append((skip["until"], "reset"))
        elif skip["tries"] < bounds["max_attempts"]:
            times.append((shifted(skip["at"], bounds["cooldown_minutes"] * 60), "cooldown"))
    if not times:
        return "none", None
    at, kind = min(times)
    return kind, at


def _aliases(value: Any) -> bool:
    return (
        isinstance(value, list) and bool(value) and all(isinstance(item, str) and item in ALIASES for item in value)
        and len(set(value)) == len(value)
    )


def _whole(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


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
    if not _whole(value["attempts"]) or value["attempts"] < 0:
        problems.append(f"{where}.attempts: expected a whole number from 0")
    if value["last_attempt_at"] is not None and not is_time(value["last_attempt_at"]):
        problems.append(f"{where}.last_attempt_at: expected a UTC time or null")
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
    "ALIASES", "BUILTIN_PRIORITY", "EFFORTS", "EXPERT_BOUNDS", "EXPERT_DEFAULTS", "SPECIALIZATIONS", "expert_problems",
    "LIMIT_SCOPES", "LIMIT_SOURCES", "MANAGER_SOURCES", "MODES", "OTHER",
    "RECOVERY_BOUNDS", "RECOVERY_DEFAULTS", "REPORT_DEFAULTS", "REPORT_DETAILS", "REVIEW_BOUNDS", "REVIEW_DEFAULTS",
    "ROLES", "ROLE_DEFAULTS", "ROUTINGS", "SKIP_REASONS", "STYLE_WORDS", "SUGGESTION_WORDS", "TIER_BASES",
    "TIER_DEFAULTS", "choose", "default_policy", "default_review", "review_problems", "effective_priority", "eligible", "family_of", "new_recovery", "next_eligible_at",
    "parse_models", "retry", "policy_problems", "recovery_problems", "reset_over", "skip_over",
]
