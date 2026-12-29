"""What a change of a plan means: a comparison of two valid plans, made by code and by nobody's word.

Every difference is a code of a closed list. The ones of ``FREE`` concern how
the work is done and need no decision of the owner; every other one removes,
adds or weakens something the owner was shown, or may cost something, and
takes effect only with the owner's own approval of exactly this change.
"""

from __future__ import annotations

from typing import Any, Mapping

from gvidanto.textutil import dump_json, sha256_text, squeeze

#: code -> what it says.
CODES: Mapping[str, str] = {
    "check_added": "a check is added",
    "check_details": "the name, the title or the time limit of a check changes",
    "subtasks": "the technical subtasks change",
    "dependency_added": "a phase depends on one more phase",
    "phases_reordered": "independent phases change their order",
    "coverage_details": "the map of requirements changes and covers what it covered",
    "check_after_added": "something to check after the merge is added",
    "condition_added": "a merge condition is added",
    "permission_removed": "a phase no longer names a right",
    "order_changed": "the order of a supplied plan changes",
    "phase_added": "a phase is added",
    "phase_removed": "a phase is removed",
    "scope": "the title, the result or the boundaries of a phase change",
    "goal": "the goal, what is included or what is excluded changes",
    "assumptions": "the assumptions change",
    "criterion_added": "a criterion is added",
    "criterion_removed": "a criterion is removed",
    "criterion_changed": "the text of a criterion changes",
    "criterion_weaker": "a mandatory criterion becomes optional",
    "check_removed": "a check is removed, or runs another command or in another directory",
    "dependency_removed": "a phase no longer depends on another one",
    "permission_added": "a phase needs one more right",
    "type_changed": "the type of a phase changes",
    "condition_removed": "a merge condition or a check after the merge is removed",
    "merge_method": "the merge method of a phase changes",
    "coverage_removed": "a requirement is no longer mapped",
    "coverage_changed": "a requirement is proven by other criteria or in another phase",
    "finding_dropped": "an open blocking finding of a review is about a removed criterion and falls with it",
    "origin_changed": "a criterion is marked as coming from the source, or no longer",
}
#: Changes of how the work is done: no decision of the owner.
FREE = frozenset({
    "check_added", "check_details", "subtasks", "dependency_added", "phases_reordered", "coverage_details",
    "check_after_added", "permission_removed",
})
#: Changes after which the work of a started phase has to be done again, not only checked again.
_NEW_WORK = frozenset({"scope", "criterion_added", "criterion_changed", "goal", "type_changed", "assumptions"})
#: Stages of a phase that is merged, being merged or stopped: nothing about it changes any more.
CLOSED_STAGES = ("MERGING", "POST_MERGE", "DONE", "STOPPED")


def digest(plan: Mapping[str, Any]) -> str:
    """The digest of the content of a plan."""
    return sha256_text(dump_json(plan))


def _by_id(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in items}


def identity(project_id: str, revision: int, before: Mapping[str, Any], after: Mapping[str, Any],
             impact: list[dict[str, Any]]) -> str:
    """What an approval names: this change of this run at this revision, as it was shown, and nothing else."""
    return sha256_text(dump_json({"project_id": project_id, "revision": revision, "before": digest(before),
                                  "after": digest(after), "impact": impact}))


def _proofs(coverage: list[dict[str, Any]]) -> dict[str, set[tuple[str, str]]]:
    """For every requirement the criteria that prove it, each with its phase."""
    found: dict[str, set[tuple[str, str]]] = {}
    for item in coverage:
        found.setdefault(squeeze(item["requirement"]), set()).update((item["phase"], name) for name in item["criteria"])
    return found


def _phase(before: dict[str, Any], after: dict[str, Any]) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for key in ("title", "result", "boundaries"):
        if squeeze(before[key]) != squeeze(after[key]):
            found.append(("scope", key))
    old, new = _by_id(before["criteria"]), _by_id(after["criteria"])
    found += [("criterion_removed", name) for name in old if name not in new]
    found += [("criterion_added", name) for name in new if name not in old]
    for name in old:
        if name in new:
            if squeeze(old[name]["text"]) != squeeze(new[name]["text"]):
                found.append(("criterion_changed", name))
            if old[name]["origin"] != new[name]["origin"]:
                found.append(("origin_changed", name))
            if old[name]["mandatory"] and not new[name]["mandatory"]:
                found.append(("criterion_weaker", name))
            elif new[name]["mandatory"] and not old[name]["mandatory"]:
                found.append(("criterion_added", name))
    ran, runs = ([(check["argv"], check.get("cwd", ".")) for check in phase["checks"]] for phase in (before, after))
    found += [("check_removed", check["id"]) for check, run in zip(before["checks"], ran) if run not in runs]
    found += [("check_added", check["id"]) for check, run in zip(after["checks"], runs) if run not in ran]
    if ran == runs and before["checks"] != after["checks"]:
        found.append(("check_details", ""))
    for key, added, removed in (
        ("depends_on", "dependency_added", "dependency_removed"),
        ("permissions", "permission_added", "permission_removed"),
        ("merge_conditions", "condition_added", "condition_removed"),
        ("post_merge", "check_after_added", "condition_removed"),
    ):
        found += [(added, item) for item in after[key] if item not in before[key]]
        found += [(removed, item) for item in before[key] if item not in after[key]]
    if before.get("subtasks", []) != after.get("subtasks", []):
        found.append(("subtasks", ""))
    if before.get("type") != after.get("type"):
        found.append(("type_changed", f"{before.get('type') or 'none'} to {after.get('type') or 'none'}"))
    if before.get("merge_method") != after.get("merge_method"):
        found.append(("merge_method", ""))
    return found


def compare(before: dict[str, Any], after: dict[str, Any], *, fixed: bool) -> list[dict[str, Any]]:
    """Every difference as ``{"code", "phase", "what", "owner"}``. ``fixed``: the order came from the owner."""
    old, new = _by_id(before["phases"]), _by_id(after["phases"])
    found: list[tuple[str, str | None, str]] = []
    if squeeze(before["goal"]) != squeeze(after["goal"]):
        found.append(("goal", None, "goal"))
    for key in ("included", "excluded"):
        if before[key] != after[key]:
            found.append(("goal", None, key))
    if before["assumptions"] != after["assumptions"]:
        found.append(("assumptions", None, ""))
    found += [("phase_removed", name, "") for name in old if name not in new]
    found += [("phase_added", name, "") for name in new if name not in old]
    if [name for name in old if name in new] != [name for name in new if name in old]:
        found.append(("order_changed" if fixed else "phases_reordered", None, " > ".join(new)))
    for name in old:
        if name in new:
            found += [(code, name, what) for code, what in _phase(old[name], new[name])]
    if before["coverage"] != after["coverage"]:
        proofs = _proofs(before["coverage"]), _proofs(after["coverage"])
        lost = [("coverage_changed" if name in proofs[1] else "coverage_removed", None, name)
                for name, proof in proofs[0].items() if not proof <= proofs[1].get(name, set())]
        found += lost or [("coverage_details", None, "")]
    return [{"code": code, "phase": phase, "what": what, "owner": code not in FREE} for code, phase, what in found]


def lines(impact: list[dict[str, Any]]) -> list[str]:
    """The differences in words, the ones for the owner marked."""
    return [
        (f"phase {item['phase']}: " if item["phase"] else "plan: ") + CODES[item["code"]]
        + (f" ({item['what']})" if item["what"] else "") + (" - needs the owner" if item["owner"] else "")
        for item in impact
    ]


def dependents(plan: dict[str, Any], changed: set[str]) -> list[str]:
    """The changed phases of ``plan`` and every phase that depends on one of them, in plan order."""
    affected = set(changed)
    for phase in plan["phases"]:
        if affected & set(phase["depends_on"]):
            affected.add(phase["id"])
    return [phase["id"] for phase in plan["phases"] if phase["id"] in affected]


def new_work(impact: list[dict[str, Any]], phase_id: str) -> bool:
    return any(item["code"] in _NEW_WORK and item["phase"] in (None, phase_id) for item in impact)


__all__ = ["CLOSED_STAGES", "CODES", "FREE", "compare", "dependents", "digest", "identity", "lines", "new_work"]
