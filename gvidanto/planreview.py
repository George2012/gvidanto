"""Validation of the independent check of a plan, and of the Expert who settles what it found.

A fresh Reviewer maps every requirement of the request, of the supplied plan
and of the owner's answers to the phases, criteria and checks of the plan. A
report counts only for the plan version it names, and every reference in it
must exist in that plan. The module decides nothing about the content: it
checks that the verdict and the rows agree, and that no answer of the owner
is left out.
"""

from __future__ import annotations

import re
from typing import Any

from gvidanto.errors import ValidationError
from gvidanto.expert import OUTCOMES

VERDICTS = ("PASS", "GAPS")
STATUSES = ("covered", "excluded", "gap")
SOURCES = ("request", "plan", "answer")
#: Corrections by the Planner before the Expert is asked, and the Expert before the owner.
MAX_CORRECTIONS = 2
#: Entries of one report. A longer list is no check a person could follow.
MAX_ROWS = 500

_REPORT_KEYS = {"project_id", "plan_version", "verdict", "coverage", "gaps"}
_ROW_KEYS = {"requirement", "source", "status", "phase", "criteria", "checks", "note"}
_GAP_KEYS = {"id", "requirement", "problem", "correction"}
_SETTLED_KEYS = {"project_id", "plan_version", "results"}
_RESULT_KEYS = {"gap", "outcome", "explanation"}
_GAP_ID = re.compile(r"^G[1-9][0-9]{0,2}\Z")


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _object(problems: list[str], where: str, value: Any, keys: set[str]) -> bool:
    if not isinstance(value, dict) or set(value) != keys:
        problems.append(f"{where}: expected exactly {', '.join(sorted(keys))}")
        return False
    return True


def _bound(problems: list[str], obj: dict[str, Any], state: dict[str, Any]) -> None:
    for key in ("project_id", "plan_version"):
        if obj[key] != state[key] or type(obj[key]) is not type(state[key]):
            problems.append(f"report.{key}: the report is for {obj[key]!r}, expected {state[key]!r}")


def _names(problems: list[str], where: str, value: Any, known: set[str], what: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        problems.append(f"{where}: expected a list of {what} identifiers")
        return []
    for item in value:
        if item not in known:
            problems.append(f"{where}: {item!r} is not a {what} of this phase")
    return list(dict.fromkeys(value))


def answered(state: dict[str, Any]) -> list[str]:
    """The product questions of the Planner the owner answered: each one is a requirement or excludes one."""
    asked = {item["id"] for item in state["planning"]["asked"]}
    return [
        item["id"] for item in state["questions"]
        if item["kind"] == "product" and item["status"] == "resolved" and item["id"] not in asked
    ]


def validate_review(obj: Any, *, state: dict[str, Any]) -> dict[str, Any]:
    """The report of the Reviewer in a normal form, or every problem at once."""
    problems: list[str] = []
    if not isinstance(obj, dict) or not _object(problems, "report", obj, _REPORT_KEYS):
        raise ValidationError("the plan check is not valid", problems=problems or ["report: expected an object"])
    _bound(problems, obj, state)
    if obj["verdict"] not in VERDICTS:
        problems.append(f"report.verdict: expected {' or '.join(VERDICTS)}")
    phases = {phase["id"]: phase for phase in state["plan"]["phases"]}
    rows: list[dict[str, Any]] = []
    raw = obj["coverage"]
    if not isinstance(raw, list) or not raw or len(raw) > MAX_ROWS:
        problems.append(f"report.coverage: expected 1 to {MAX_ROWS} requirements")
        raw = []
    for index, item in enumerate(raw):
        where = f"report.coverage[{index}]"
        if not _object(problems, where, item, _ROW_KEYS):
            continue
        before = len(problems)
        if not _is_text(item["requirement"]):
            problems.append(f"{where}.requirement: expected the requirement in words")
        if item["source"] not in SOURCES:
            problems.append(f"{where}.source: expected one of {', '.join(SOURCES)}")
        if item["status"] not in STATUSES:
            problems.append(f"{where}.status: expected one of {', '.join(STATUSES)}")
        if item["note"] is not None and not isinstance(item["note"], str):
            problems.append(f"{where}.note: expected a text or null")
        phase = phases.get(item["phase"]) if isinstance(item["phase"], str) else None
        if item["phase"] is not None and phase is None:
            problems.append(f"{where}.phase: {item['phase']!r} is not a phase of this plan")
        criteria = _names(problems, f"{where}.criteria", item["criteria"],
                          {entry["id"] for entry in phase["criteria"]} if phase else set(), "criterion")
        checks = _names(problems, f"{where}.checks", item["checks"],
                        {entry["id"] for entry in phase["checks"]} if phase else set(), "check")
        if item["status"] == "covered" and (phase is None or not criteria):
            problems.append(f"{where}: a covered requirement names its phase and at least one criterion")
        if item["status"] == "excluded" and not _is_text(item["note"]):
            problems.append(f"{where}.note: say where the owner or the plan excludes this requirement")
        if len(problems) == before:
            rows.append({**item, "requirement": item["requirement"].strip(), "criteria": criteria, "checks": checks})
    for identifier in answered(state):
        if not any(re.match(rf"\s*{re.escape(identifier)}(?![0-9A-Za-z_])", row["requirement"]) for row in rows):
            problems.append(f"report.coverage: the answer to {identifier} is missing; start its requirement with "
                            f"{identifier}")
    gaps = _gaps(problems, obj["gaps"])
    marked = sum(1 for row in rows if row["status"] == "gap")
    if obj["verdict"] == "PASS" and (gaps or marked):
        problems.append("report.verdict: PASS does not go with a gap")
    if obj["verdict"] == "GAPS" and not gaps:
        problems.append("report.verdict: GAPS names at least one gap with its correction")
    if problems:
        raise ValidationError("the plan check is not valid", problems=problems)
    return {"verdict": obj["verdict"], "coverage": rows, "gaps": gaps}


def _gaps(problems: list[str], raw: Any) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    if not isinstance(raw, list) or len(raw) > MAX_ROWS:
        problems.append("report.gaps: expected a list")
        return found
    for index, item in enumerate(raw):
        where = f"report.gaps[{index}]"
        if not _object(problems, where, item, _GAP_KEYS):
            continue
        if not isinstance(item["id"], str) or not _GAP_ID.match(item["id"]) or item["id"] in {g["id"] for g in found}:
            problems.append(f"{where}.id: expected G and a number, each once")
            continue
        empty = [key for key in ("requirement", "problem", "correction") if not _is_text(item[key])]
        if empty:
            problems.append(f"{where}: expected a text for {', '.join(empty)}")
            continue
        found.append({key: item[key].strip() for key in ("id", "requirement", "problem", "correction")})
    return found


def validate_settlement(obj: Any, *, state: dict[str, Any]) -> list[dict[str, str]]:
    """What the Expert decided about every open gap: ``upheld``, ``rejected`` or ``inconclusive``."""
    problems: list[str] = []
    if not isinstance(obj, dict) or not _object(problems, "report", obj, _SETTLED_KEYS):
        raise ValidationError("the Expert's report is not valid", problems=problems or ["report: expected an object"])
    _bound(problems, obj, state)
    wanted = [item["id"] for item in state["planning"]["gaps"]]
    found: list[dict[str, str]] = []
    raw = obj["results"] if isinstance(obj["results"], list) else []
    for index, item in enumerate(raw):
        where = f"report.results[{index}]"
        if not _object(problems, where, item, _RESULT_KEYS):
            continue
        if item["gap"] not in wanted or item["gap"] in {entry["gap"] for entry in found}:
            problems.append(f"{where}.gap: expected each open gap once ({', '.join(wanted)})")
            continue
        if item["outcome"] not in OUTCOMES:
            problems.append(f"{where}.outcome: expected one of {', '.join(OUTCOMES)}")
        if not _is_text(item["explanation"]):
            problems.append(f"{where}.explanation: expected the evidence, with the place in the plan or the request")
        else:
            found.append({"gap": item["gap"], "outcome": item["outcome"], "explanation": item["explanation"].strip()})
    if not problems and [name for name in wanted if name not in {entry["gap"] for entry in found}]:
        problems.append(f"report.results: expected a result for each open gap ({', '.join(wanted)})")
    if problems:
        raise ValidationError("the Expert's report is not valid", problems=problems)
    return found


__all__ = ["MAX_CORRECTIONS", "SOURCES", "STATUSES", "VERDICTS", "answered", "validate_review", "validate_settlement"]
