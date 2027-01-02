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
from gvidanto import plan as planning
from gvidanto.expert import OUTCOMES
from gvidanto.textutil import squeeze

VERDICTS = ("PASS", "GAPS")
STATUSES = ("covered", "excluded", "gap", "none")
SOURCES = ("request", "plan", "answer")
#: Corrections by the Planner before the Expert is asked, and the Expert before the owner.
MAX_CORRECTIONS = 2
#: Entries of one report beside three times the ones the module demands: a long list of its own is no check anybody follows.
MAX_ROWS = 500

_REPORT_KEYS = {"project_id", "plan_version", "verdict", "coverage", "gaps"}
_ROW_KEYS = {"requirement", "source", "status", "phase", "criteria", "checks", "note"}
_GAP_KEYS = {"id", "requirement", "problem", "correction"}
_SETTLED_KEYS = {"project_id", "plan_version", "results"}
_RESULT_KEYS = {"gap", "outcome", "explanation"}
_GAP_ID = re.compile(r"^G[1-9][0-9]{0,4}\Z")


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


def wanted(state: dict[str, Any]) -> list[dict[str, str]]:
    """What the module itself knows a plan has to cover: ``id``, ``source`` and ``text``, in the order of the text.

    The supplied stages (``P1``) and their criteria (``P1-C1``), what was not
    understood in the supplied text (``U1``), what the module read as text there or
    found in no phase (``U2``, with ``kind``) and the owner's answers (``Q1``).
    """
    found: list[dict[str, str]] = []
    besides = {item["stage"]: item["id"] for item in state["detection"].get("unread") or [] if item["kind"] == "besides"}
    for stage in state["detection"].get("stages") or []:
        found.append({"id": stage["id"], "source": "plan", "text": _stage_text(stage, besides.get(stage["id"]))})
        found += [{"id": f"{stage['id']}-C{number}", "source": "plan", "text": text}
                  for number, text in enumerate(stage["criteria"], start=1)]
    found += [{"id": item["id"], "source": "plan", "text": item["text"]} for item in planning.unread(state)]
    found += [{"id": item["id"], "source": "plan", "text": item["text"], "kind": item["kind"],
               **({"parts": item["parts"]} if "parts" in item else {})} for item in planning.read_as_text(state)]
    if state.get("plan"):
        made: dict[str, list[str]] = {}
        for phase, place in planning.from_source(state, state["plan"]).items():
            made.setdefault(place["entry"], []).append(phase)
        found = [{**item, "text": f"{item['text']} (the plan makes the phase{'s' if len(made[item['id']]) > 1 else ''} "
                                  f"{', '.join(made[item['id']])} of it)"} if item["id"] in made else item for item in found]
    questions = {item["id"]: item["text"] for item in state["questions"]}
    return [*found, *({"id": name, "source": "answer", "text": questions[name]} for name in answered(state))]


def _stage_text(stage: dict[str, Any], entry: str | None) -> str:
    """The name of a stage with its text, where no entry of its own is about that text."""
    name, text = stage["title"] or stage["label"], squeeze(stage.get("text") or "")
    if entry is not None:
        return name if stage["criteria"] else f"{name} (the source gives no criterion; its text is in {entry})"
    if not text:
        return name
    if stage["criteria"]:
        return f"{name} (one place of the source says more than the criteria: {text[:300]})"
    return f"{name} (the source gives no criterion; its text: {text})"


def _left_open(note: Any, parts: int) -> list[int]:
    """The numbered parts of a text a note does not name. "(2) to (4)", "2-4" and "2 bis 4" name three."""
    said = str(note or "")
    named = {int(number) for number in re.findall(r"(?<![\w-])\(?([0-9]{1,3})\)?(?!\w)", said)}
    for first, last in re.findall(r"(?<![\w-])\(?([0-9]{1,3})\)?\s*(?:[-–—~…至]|\.{2,3}|to|through|thru|until|bis|à|a|al|até|do|до|по)\s*\(?([0-9]{1,3})\)?(?!\w)", said):
        named.update(range(int(first), min(int(last), int(first) + 200) + 1))
    return [number for number in range(1, parts + 1) if number not in named]


def _begins(text: str, identifier: str) -> bool:
    return planning._starts_with_id(text, identifier)


def validate_review(obj: Any, *, state: dict[str, Any]) -> dict[str, Any]:
    """The report of the Reviewer in a normal form, or every problem at once."""
    problems: list[str] = []
    if not isinstance(obj, dict) or not _object(problems, "report", obj, _REPORT_KEYS):
        raise ValidationError("the plan check is not valid", problems=problems or ["report: expected an object"])
    _bound(problems, obj, state)
    if obj["verdict"] not in VERDICTS:
        problems.append(f"report.verdict: expected {' or '.join(VERDICTS)}")
    phases = {phase["id"]: phase for phase in state["plan"]["phases"]}
    limit = MAX_ROWS + 3 * len(wanted(state))
    parts = {item["id"]: item["parts"] for item in planning.read_as_text(state) if "parts" in item}
    decided, unclear = answered(state), [
        item["id"] for item in [*planning.unread(state), *planning.read_as_text(state)]]
    rows: list[dict[str, Any]] = []
    notes: dict[str, list[str | None]] = {}
    raw = obj["coverage"]
    if not isinstance(raw, list) or not raw or len(raw) > limit:
        problems.append(f"report.coverage: expected 1 to {limit} requirements")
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
        said = str(item["requirement"])
        if item["status"] == "excluded" and not any(_begins(str(item["note"] or ""), name) for name in decided):
            problems.append(f"{where}: only an answer of the owner excludes a requirement; begin the note with the id of "
                            "that question, or report a gap")
        if item["status"] == "none" and not (_is_text(item["note"]) and any(_begins(said, name) for name in unclear)):
            problems.append(f"{where}: the status none is for an entry of the supplied text (U and a number) that asks for "
                            "nothing, with a note that says why")
        entry = next((name for name in parts if _begins(said, name)), None)
        if entry is not None:
            notes.setdefault(entry, []).append(None if item["status"] == "gap" else str(item["note"] or ""))
        if len(problems) == before:
            rows.append({**item, "requirement": item["requirement"].strip(), "criteria": criteria, "checks": checks})
    for name, said_of in notes.items():
        if None in said_of:
            continue  # a gap: the Planner corrects it and the text is checked again
        open_parts = _left_open(" ; ".join(map(str, said_of)), parts[name])
        if open_parts:
            problems.append(f"report.coverage: the notes of the rows of {name} say for each part of its text where it goes (a "
                            f"phase, a criterion, or none and why); not named: "
                            f"{', '.join(f'({number})' for number in open_parts)}")
    for item in wanted(state):
        if not any(_begins(row["requirement"], item["id"]) for row in rows):
            what = "answer to" if item["source"] == "answer" else "requirement"
            what = {"section": "section", "cell": "missing cell", "unplaced": "part of the text in no phase",
                    "besides": "text of a phase", "outside": "text outside the phases"}.get(str(item.get("kind")), what)
            problems.append(f"report.coverage: the {what} {item['id']} is missing; start its row with {item['id']}")
    gaps = _gaps(problems, obj["gaps"], limit)
    marked = sum(1 for row in rows if row["status"] == "gap")
    if obj["verdict"] == "PASS" and (gaps or marked):
        problems.append("report.verdict: PASS does not go with a gap")
    if obj["verdict"] == "GAPS" and not gaps:
        problems.append("report.verdict: GAPS names at least one gap with its correction")
    if problems:
        raise ValidationError("the plan check is not valid", problems=problems)
    return {"verdict": obj["verdict"], "coverage": rows, "gaps": gaps}


def _gaps(problems: list[str], raw: Any, limit: int) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    if not isinstance(raw, list) or len(raw) > limit:
        problems.append(f"report.gaps: expected a list of at most {limit}")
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


__all__ = ["MAX_CORRECTIONS", "SOURCES", "STATUSES", "VERDICTS", "answered", "validate_review", "validate_settlement",
           "wanted"]
