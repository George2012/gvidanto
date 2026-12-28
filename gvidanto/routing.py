"""Who reviews a change, how often, and what a review round is: pure rules over the stored state.

A review round looks at one head and base commit of a phase. A sensitive
change is reviewed twice in its round, by two agents that do not know of
each other's result; every other change once. The round is complete when
every pass has its report, and it passes only when every one of them does.

The models are the ones the module *names* for an agent. What the agent
really ran on is only known as the Manager reported it, and a model that was
named but not reported is used here as what it is: an assumption.
"""

from __future__ import annotations

from typing import Any, Mapping

from gvidanto import models, review, risk

#: The families that are comparably able to review any change, the strongest first.
STRONG = ("fable", "opus")
#: The risks whose order depends on who wrote the change.
_BY_AUTHOR = ("normal", "complex")


def review_policy(state: Mapping[str, Any]) -> dict[str, Any] | None:
    """How this run reviews; ``None`` for a run an earlier version started, which reviews as it was started."""
    policy = state.get("policy")
    found = policy.get("review") if isinstance(policy, dict) else None
    return found if isinstance(found, dict) else None


def authors(record: Mapping[str, Any]) -> list[dict[str, str]]:
    """The model families that wrote the change of a phase, the latest first, each once.

    ``basis`` says how it is known: ``reported`` by the Manager with the
    result, or only ``named`` by the module for the agent. A commit with
    neither adds nothing.
    """
    found: list[dict[str, str]] = []
    for commit in reversed(record["commits"]):
        used = commit.get("model") or {}
        name, basis = (used["reported"], "reported") if used.get("reported") else (used.get("named"), "named")
        if name and all(item["model"] != name for item in found):
            found.append({"model": name, "basis": basis})
    return found


def plan_round(state: Mapping[str, Any], record: Mapping[str, Any], found: Mapping[str, Any]) -> dict[str, Any]:
    """The record of the review round that begins: its risk, the reasons, the passes and who wrote the change.

    ``found`` is the classification of the whole change from the base to the
    head. A phase that had a sensitive round stays sensitive: a fix does not
    take the second look away.
    """
    policy = review_policy(state)
    assert policy is not None
    earlier = record["routing"]
    level, reasons = found["risk"], list(found["reasons"])
    if earlier is not None and earlier["risk"] == "sensitive" and level != "sensitive":
        level, reasons = "sensitive", [{"code": "earlier_round", "files": [], "count": 0}, *reasons]
    return {
        "round": record["round"],
        "base_sha": record["base_sha"],
        "head_sha": record["head_sha"],
        "risk": level,
        "reasons": reasons,
        "files": found["files"],
        "lines": found["lines"],
        "passes": 2 if level == "sensitive" and policy["second_pass"] else 1,
        "authors": authors(record),
    }


def round_reviews(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The reports of the current round, in the order of their passes."""
    return [entry for entry in record["reviews"] if entry["round"] == record["round"]]


def passes(record: Mapping[str, Any]) -> int:
    """How many reports the current round needs."""
    plan = record.get("routing")
    return plan["passes"] if plan is not None else 1


def next_pass(record: Mapping[str, Any]) -> int:
    """The pass the current round waits for, from 1."""
    return min(len(round_reviews(record)) + 1, passes(record))


def completed_rounds(record: Mapping[str, Any]) -> int:
    """The rounds of a phase that have every report. An updated review of the same commit is a round of its own."""
    earlier = {entry["round"] for entry in record["reviews"] if entry["round"] < record["round"]}
    return len(earlier) + (1 if record["round"] and len(round_reviews(record)) >= passes(record) else 0)


def round_limit(state: Mapping[str, Any], record: Mapping[str, Any]) -> int | None:
    """How many completed review rounds the phase may have; ``None`` without a limit (an earlier version)."""
    policy = review_policy(state)
    if policy is None:
        return None
    granted = record["review_limit"]
    return max(policy["max_rounds"], granted) if granted is not None else policy["max_rounds"]


def rounds_used_up(state: Mapping[str, Any], record: Mapping[str, Any]) -> bool:
    limit = round_limit(state, record)
    return limit is not None and completed_rounds(record) >= limit


def passing_review(record: Mapping[str, Any]) -> dict[str, Any] | None:
    """The current round as one report, when it is complete and every pass passed on the same commits.

    ``None`` in every other case: a pass that is missing, that requested
    changes or that reviewed another head, base or pull request is never
    covered by the other one.
    """
    entries = round_reviews(record)
    if not entries or len(entries) != passes(record):
        return None
    first = entries[0]
    same = ("pr", "head_sha", "base_sha", "round")
    if any(entry["verdict"] != "PASS" or any(entry[key] != first[key] for key in same) for entry in entries):
        return None
    if len(entries) > 1 and (
        [entry.get("pass") for entry in entries] != list(range(1, len(entries) + 1))
        or len({entry["review_run"] for entry in entries}) != len(entries)
    ):
        return None
    plan = record.get("routing")
    if plan is not None and any(plan[key] != first[key] for key in ("round", "head_sha", "base_sha")):
        return None
    return {
        **{key: first[key] for key in same},
        "verdict": "PASS",
        "blocking": sum(1 for entry in entries for item in entry["findings"] if item.get("blocking")),
    }


def left_open(state: Mapping[str, Any], record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What the reviews found and nobody has to fix: minor findings and suggestions, for the report of the run.

    Those of the last complete round, and before them the ones of earlier
    rounds that the Implementer did not say it fixed and no later
    review named again: nobody confirmed that they are gone, so they carry
    ``from_round``. Suggestions and style are left out where the owner
    switched them off, whatever the Reviewer wrote. For display only: records
    of an unexpected form name nothing here, so that a status never fails.
    """
    try:
        return _left_open(state, record)
    except (AttributeError, KeyError, TypeError, ValueError):
        return []


def _left_open(state: Mapping[str, Any], record: Mapping[str, Any]) -> list[dict[str, Any]]:
    chosen, entries = review_policy(state), round_reviews(record)
    if chosen is None or not entries or len(entries) < passes(record):
        return []
    given = {item["id"] for item in record["open_findings"]}
    return [
        item for item in _unconfirmed(record) + review.left_open(entries)
        if ("from_round" in item or item["id"] not in given)
        and (item["severity"] != "suggestion"
             or chosen["style" if item["category"] == "style" else "suggestions"] == "report")
    ]


def _unconfirmed(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The findings of earlier rounds that did not block and were neither answered as fixed nor named again."""
    answered = {
        (commit.get("review_round"), fix.get("id"))
        for commit in record["commits"] for fix in commit.get("fixes") or [] if fix.get("resolution") == "fixed"
    }
    by_round: dict[int, list[dict[str, Any]]] = {}
    for entry in record["reviews"]:
        by_round.setdefault(entry["round"], []).append(entry)
    found: list[dict[str, Any]] = []
    for number in sorted(by_round):
        items = review.combine(by_round[number])["findings"]
        named = {review.finding_fingerprint(item) for item in items}
        found = [item for item in found if review.finding_fingerprint(item) not in named]  # the later review counts
        if number == record["round"]:
            break
        for item in items:
            if item.get("blocking") is not True and (
                number, item["id"]) not in answered:
                found.append({**item, "from_round": number})
    return found


def _by_author(order: list[str], names: list[str], basis: str) -> list[str]:
    """``order`` with the comparable families that did not write the change before the ones that did.

    Only the places of the comparable families change among themselves, so
    a weaker family is never moved forward to get another one. The built-in
    order then prefers the strongest of them; the owner's keeps its own.
    """
    strong = [name for name in (STRONG if basis == "default" else order) if name in STRONG and name in order]
    # Of the families that wrote it, the one that wrote last comes last.
    ranked = [name for name in strong if name not in names]
    ranked += sorted((name for name in strong if name in names), key=names.index, reverse=True)
    places = iter(ranked)
    return [next(places) if name in STRONG else name for name in order]


def reviewer_order(state: Mapping[str, Any], record: Mapping[str, Any] | None) -> list[str]:
    """The order of models for the review that is due, before anything is known about which can be used."""
    policy = state["policy"]
    own = models.effective_priority(policy, "reviewer")
    chosen = review_policy(state)
    plan = record.get("routing") if record is not None else None
    if chosen is None or plan is None:
        return own
    level, basis = plan["risk"], chosen["basis"][plan["risk"]]
    order = list(chosen["tiers"][level])
    if chosen["prefer_different"]:
        names = [item["model"] for item in plan["authors"]]
        judged = level in _BY_AUTHOR or level == "sensitive" and plan["passes"] == 1
        if names and judged and basis in ("default", "owner"):
            order = _by_author(order, names, basis)
        if next_pass(record) > 1:
            first = _ran_on(round_reviews(record)[0])
            if first in order:
                order = [name for name in order if name != first] + [first]
    return order


def _ran_on(entry: Mapping[str, Any]) -> str | None:
    used = entry.get("model") or {}
    return used.get("reported") or used.get("named")


def current_record(state: Mapping[str, Any]) -> dict[str, Any] | None:
    execution = state["execution"]
    return execution["phases"].get(execution["current"]) if execution["current"] is not None else None


def order_for(state: Mapping[str, Any], role: str) -> list[str]:
    """The order a role selects its model from now: the Reviewer's depends on the change it is asked to review."""
    if role != "reviewer":
        return models.effective_priority(state["policy"], role)
    return reviewer_order(state, current_record(state))


def reason_text(reasons: list[dict[str, Any]], *, name: Any = str) -> str:
    """The reasons in words. ``name`` shows the path of a file, which is data."""
    parts = []
    for item in reasons:
        text = risk.REASONS[item["code"]][1]
        if item["files"]:
            more = item["count"] - len(item["files"])
            text += " (" + ", ".join(name(path) for path in item["files"]) + (f" and {more} more" if more else "") + ")"
        parts.append(text)
    return "; ".join(parts)


_BASIS_TEXT = {
    "default": "the built-in order for this risk",
    "owner": "your order for this risk",
    "reviewer_list": "your list for the Reviewer, which the risk does not reorder",
    "run_order": "your order of the run, which the risk does not reorder",
    "strict": "the one model of a strict run",
    "fixed": "the Reviewer's order, because the routing is fixed",
}


def explain(state: Mapping[str, Any], record: Mapping[str, Any], *, name: Any = str) -> str:
    """Why the review that is due is asked for in this way, in one text."""
    chosen, plan = review_policy(state), record.get("routing")
    if chosen is None or plan is None:
        return ""
    level = plan["risk"]
    text = f"risk {level}: {reason_text(plan['reasons'], name=name)}. "
    if plan["passes"] > 1:
        text += (f"Review {next_pass(record)} of {plan['passes']} in this round: two independent reviews of the same "
                 "commit, and both have to pass. ")
    text += f"Order {' > '.join(reviewer_order(state, record))}, from {_BASIS_TEXT[chosen['basis'][level]]}"
    if chosen["prefer_different"] and plan["authors"] and chosen["basis"][level] in ("default", "owner"):
        wrote = ", ".join(
            item["model"] + (" as reported" if item["basis"] == "reported" else " as named, not reported")
            for item in plan["authors"]
        )
        text += f"; written by {wrote}"
    return text + "."


__all__ = [
    "STRONG", "authors", "completed_rounds", "current_record", "explain", "left_open", "next_pass", "order_for", "passes",
    "passing_review", "plan_round", "reason_text", "review_policy", "reviewer_order", "round_limit", "round_reviews",
    "rounds_used_up",
]
