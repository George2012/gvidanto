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

import copy
import re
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
    """The reports of the current round, in the order of their passes, without the ones that were replaced."""
    return [entry for entry in record["reviews"] if entry["round"] == record["round"] and not entry.get("replaced")]


def carried(record: Mapping[str, Any], *, turn: int | None = None) -> list[dict[str, Any]]:
    """The blocking findings of reports of this round that could not judge the change and were replaced.

    They stand until they are fixed or experts decide them: the round cannot
    pass with one. Beside them stand the blocking findings a change of the plan
    took out of the round before (:func:`brought`). ``turn`` keeps those of one review of the round, for the Reviewer
    that makes it again; the other one judges blind (R-ROUTE-4). The first one
    is asked about what a change of the plan brought.
    """
    entries = [entry for entry in record["reviews"] if entry["round"] == record["round"] and entry.get("replaced")]
    found = review.carried_from(entries)
    if turn is None:
        return brought(record) + found
    if turn == 1:
        found = brought(record) + found
    mine = {item["id"].split("-")[0] for item in brought(record)} if turn == 1 else set()
    mine |= {f"E{number}" for number, entry in enumerate(entries, start=1) if entry.get("pass", 1) == turn}
    return [item for item in found if item["id"].split("-")[0] in mine]


def is_void(record: Mapping[str, Any], number: int) -> bool:
    """Whether a change of the plan came after review round ``number``: what it judged is not the plan of now."""
    voided = record.get("voided")
    return voided is not None and number <= voided["round"]


def waiting(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The findings the next round will be asked about, before it begins: every brief until then names them."""
    voided = record.get("voided")
    return copy.deepcopy(voided["findings"]) if voided is not None and voided["found"] == record["round"] else []


def carry_on(record: dict[str, Any], criteria: list[str]) -> None:
    """A commit from outside ends the round under way: its blocking findings go into the next one.

    So do those the Implementer has to fix or an expert looks at. They were
    asked for, so such a commit may be their fix (``given``): the next
    Reviewer has to answer each one, and may say with evidence that it does
    not hold any more. What an expert rejected is not asked again. No review
    becomes void by it.
    """
    found = open_blocking(record, criteria) + _given(record, criteria)
    if found:
        _number(found)
        record["voided"] = {**(record.get("voided") or {"round": 0, "free": 0}), "found": record["round"],
                            "findings": found}


def _given(record: Mapping[str, Any], criteria: list[str]) -> list[dict[str, Any]]:
    """The blocking findings of the last review that wait for a fix or for an expert."""
    fix = record["pending_fix"] or {}
    if record["stage"] not in ("FIX", "DISPUTE", "ANALYZE") or fix.get("source") != "review" or record["routing"] is None:
        return []  # a run of an earlier version asks its Reviewer about no finding by name
    wanted, disputes = fix.get("findings"), record["disputes"]
    decided = (disputes["pending"] or {}).get("decided", [])
    rejected = {item["finding"] for item in decided if item["outcome"] == "rejected"}
    rejected |= {item["finding"] for item in disputes["contested"] if item["sha"] == record["head_sha"]}
    return [
        {"sha": record["head_sha"], "about": _names(item, criteria) if _breaks_criterion(item) else [], "given": True,
         "finding": {key: copy.deepcopy(value) for key, value in item.items() if key != "checked"}}
        for item in record["open_findings"]
        if item.get("blocking") is True and item["id"] not in rejected and (
            wanted is None or item["id"] in wanted or record["stage"] == "DISPUTE")
    ]


def brought(record: Mapping[str, Any], number: int | None = None) -> list[dict[str, Any]]:
    """The blocking findings that were brought into round ``number`` (now: the current one), ``V1-R1`` first.

    A change of the plan brings them, and a commit from outside does.

    One stands until it is fixed or experts decide it, like one of a replaced
    report. Work the Implementer did on it is judged as a fix is: it falls
    when the Implementer made a commit after a brief that named it and the
    Reviewer that was asked says, with evidence, that it does not hold. With
    any other commit it goes to the Implementer, who can dispute it. One that
    was already with the Implementer or an expert may be fixed by a commit
    from outside as well.
    """
    voided = record.get("voided")
    number = record["round"] if number is None else number
    if voided is None or number != voided["found"] + 1:
        return []
    entries = [entry for entry in record["reviews"] if entry["round"] == number and not entry.get("replaced")]
    gone = {item["id"] for entry in entries[:1] for item in entry.get("carried") or [] if not item["holds"]}
    head = entries[0]["head_sha"] if entries else None
    return [
        copy.deepcopy(item["finding"]) for item in voided["findings"]
        if not (item["finding"]["id"] in gone and _worked_on(record, item, head))
    ]


def _worked_on(record: Mapping[str, Any], item: Mapping[str, Any], head: str | None) -> bool:
    """Whether a commit up to ``head`` can be the fix of the finding ``item``.

    One of the Implementer after a brief that named it, or, when it had been
    given out for a fix, one from outside.
    """
    since = item["sha"]
    names = [commit["sha"] for commit in record["commits"]]
    if since not in names or head not in names:
        return False
    # The same commit may be recorded twice: the last place counts for the start.
    first, last = len(names) - names[::-1].index(since), len(names) - names[::-1].index(head)
    return any((commit["kind"] in ("implement", "fix") and not commit["adopted"]
                and item["finding"]["id"] in commit.get("told", ()))
               or (item["given"] and commit["kind"] == "owner")
               for commit in record["commits"][first:last])


def open_blocking(record: Mapping[str, Any], criteria: list[str]) -> list[dict[str, Any]]:
    """The blocking findings that a change of the plan or of the commit would take out of the review now.

    Nobody has settled them.

    In a review: those of every report of the round and those that stand
    beside them. Before the round after an earlier change: the ones that
    change left. In every other stage the findings are with the Implementer,
    whose fix is reviewed, or there are none. ``about`` names the criteria
    (of ``criteria``) a finding is about, as far as its report says.
    """
    voided = record.get("voided")
    if record["stage"] != "REVIEW":
        return waiting(record)
    entries = [entry for entry in record["reviews"] if entry["round"] == record["round"]]
    standing = {item["id"] for item in brought(record)}
    found = [copy.deepcopy(item) for item in (voided or {}).get("findings", []) if item["finding"]["id"] in standing]
    answered = {item["id"]: entry["head_sha"] for entry in entries for item in entry.get("carried") or []}
    for item in found:
        # A Reviewer judged it at that commit: only work after it can settle it.
        item["sha"] = answered.get(item["finding"]["id"], item["sha"])
    for entry in entries:
        failed = [item["id"] for item in entry["criteria"] if item["result"] == "FAIL"]
        broken = [item for item in entry["findings"] if item.get("blocking") is True and _breaks_criterion(item)]
        for item in entry["findings"]:
            if item.get("blocking") is not True:
                continue
            about = _names(item, criteria)
            if not about and _breaks_criterion(item) and len(failed) == len(broken) == 1:
                about = failed
            found.append({"sha": entry["head_sha"], "about": about if _breaks_criterion(item) else [],
                          "given": False, "finding": copy.deepcopy(item)})
    _number(found)
    return found


def _number(found: list[dict[str, Any]]) -> None:
    for number, item in enumerate(found, start=1):
        item["finding"]["id"] = f"V{number}-{item['finding']['id'].split('-')[-1]}"


def _names(finding: Mapping[str, Any], criteria: list[str]) -> list[str]:
    """The criteria the words of a finding name."""
    said = " ".join(str(finding.get(key) or "") for key in ("impact", "expected", "reproduce"))
    return [name for name in criteria if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", said)]


def _breaks_criterion(finding: Mapping[str, Any]) -> bool:
    return finding.get("category") == "criterion"


#: How many replacements in a row may fail for one review before the owner is asked (F08).
TECHNICAL_RETRIES = 2


def technical(record: Mapping[str, Any]) -> dict[str, Any]:
    """The technical attempts at the review that is due; a fresh record when there was none.

    They belong to one review of one round and are no review round: a
    Reviewer that could not work judged nothing (R-REVIEW-9).
    """
    found = record.get("technical")
    due = {"round": record["round"], "pass": next_pass(record)}
    if found is not None and all(found[key] == value for key, value in due.items()):
        return dict(found, avoid=list(found["avoid"]))
    return {**due, "asked": 0, "failures": 0, "avoid": [], "evidence": None}


def passes(record: Mapping[str, Any]) -> int:
    """How many reports the current round needs."""
    plan = record.get("routing")
    return plan["passes"] if plan is not None else 1


def next_pass(record: Mapping[str, Any]) -> int:
    """The pass the current round waits for, from 1."""
    return min(len(round_reviews(record)) + 1, passes(record))


def completed_rounds(record: Mapping[str, Any]) -> int:
    """The rounds of a phase that have every report. An updated review of the same commit is a round of its own.

    A report that could not judge the change (``BLOCKED``) completes nothing.
    """
    judged = [entry for entry in record["reviews"] if entry["verdict"] != "BLOCKED"]
    earlier = {entry["round"] for entry in judged if entry["round"] < record["round"]}
    now = [entry for entry in judged if entry["round"] == record["round"]]
    return len(earlier) + (1 if record["round"] and len(now) >= passes(record) else 0)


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
    if not entries or len(entries) != passes(record) or carried(record) or is_void(record, record["round"]):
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
        item for item in _unconfirmed(record) + _of_replaced(
            [entry for entry in record["reviews"] if entry["round"] == record["round"]], review.combine(entries)["findings"]
        ) + review.left_open(entries)
        if ("from_round" in item or item["id"] not in given)
        and (item["severity"] != "suggestion"
             or chosen["style" if item["category"] == "style" else "suggestions"] == "report")
    ]


def _of_replaced(entries: list[dict[str, Any]], named: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the replaced reports of one round found without blocking, unless a report that counts names it as well."""
    known = {review.finding_fingerprint(item) for item in named}
    found = review.carried_from([entry for entry in entries if entry.get("replaced")], blocking=False)
    return [item for item in found if review.finding_fingerprint(item) not in known]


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
        counted = [entry for entry in by_round[number] if not entry.get("replaced")]
        items = review.combine(counted)["findings"] if counted else []
        items += _of_replaced(by_round[number], items)
        named = {review.finding_fingerprint(item) for item in items}
        found = [item for item in found if review.finding_fingerprint(item) not in named]  # the later review counts
        if number == record["round"]:
            break
        for item in items:
            names = {item["id"], *(one["id"] for one in item.get("opinions") or [])}
            if item.get("blocking") is not True and not any((number, name) in answered for name in names):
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
    order = _routed_order(chosen, plan, record)
    # A model whose review could not be used is asked last: the replacement is another one where there is one.
    avoid = technical(record)["avoid"]
    return [name for name in order if name not in avoid] + [name for name in order if name in avoid]


def _routed_order(chosen: Mapping[str, Any], plan: Mapping[str, Any], record: Mapping[str, Any]) -> list[str]:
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
    if role == "expert":
        return expert_order(state, current_record(state))
    if role != "reviewer":
        return models.effective_priority(state["policy"], role)
    return reviewer_order(state, current_record(state))


def expert_policy(state: Mapping[str, Any]) -> dict[str, Any] | None:
    """How this run asks experts; ``None`` for a run an earlier version started."""
    policy = state.get("policy")
    found = policy.get("expert") if isinstance(policy, dict) else None
    return found if isinstance(found, dict) else None


def expert_order(state: Mapping[str, Any], record: Mapping[str, Any] | None) -> list[str]:
    """The order of models for the expert that is due.

    The first expert comes from a comparable family that did not write the
    change, when the role has its built-in order. The second one of a dispute
    comes from another comparable family than the first ran on; a weaker family is never
    moved ahead for the sake of a difference.
    """
    policy = state["policy"]
    order = models.effective_priority(policy, "expert")
    chosen = expert_policy(state)
    if chosen is None or not chosen["prefer_different"] or record is None:
        return order
    if policy["models"]["mode"] == "auto" and order == list(models.ROLE_DEFAULTS["expert"]):
        names = [item["model"] for item in authors(record)]
        if names:
            order = _by_author(order, names, "default")
    pending = record["disputes"]["pending"]
    ran = [_ran_on(item) for item in record["disputes"]["results"] if pending and item["n"] == pending["n"]]
    if ran and ran[-1] in STRONG and ran[-1] in order:
        order = _by_author(order, [ran[-1]], "owner")
    return order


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
    "STRONG", "TECHNICAL_RETRIES", "authors", "brought", "carried", "carry_on", "completed_rounds", "current_record", "expert_order", "expert_policy", "explain", "is_void", "left_open", "next_pass", "open_blocking", "order_for", "passes",
    "passing_review", "plan_round", "reason_text", "review_policy", "reviewer_order", "round_limit", "round_reviews",
    "rounds_used_up", "technical", "waiting",
]
