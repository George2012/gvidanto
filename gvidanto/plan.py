"""Validation of the Planner's plan and the rights a plan needs.

A plan is accepted only as a whole. Every mandatory result maps to a phase
and a criterion (R-GOALMODE-4); a plan the user supplied keeps its stages,
their order and their criteria (R-PLANMODE-1); and the rights of every
phase, the last one included, are known before the first phase starts
(R-SURVEY-1).
"""

from __future__ import annotations

import re
from typing import Any, Callable, Sequence

from gvidanto import survey
from gvidanto.criterion import DIRECTION
from gvidanto.errors import StateError, ValidationError
from gvidanto.gitio import is_branch_name
from gvidanto.intake import SOFT
from gvidanto.state import PERMISSION_KINDS, grant_for, is_phase_id, phase_branch
from gvidanto.textutil import squeeze as _squeezed

#: Rounds of questions a run may have before it stops and says so.
MAX_SURVEY_ROUNDS = 3

ORIGINS = ("source", "added")

_PLAN_REQUIRED = {"goal", "phases"}
_PLAN_OPTIONAL = {"included", "excluded", "assumptions", "coverage", "questions"}
_PHASE_REQUIRED = {"id", "title", "result", "boundaries", "criteria"}
_PHASE_OPTIONAL = {
    "depends_on", "checks", "permissions", "merge_conditions", "post_merge", "merge_method", "type", "subtasks",
}
#: What a phase changes, as the Planner declares it. The files Git reports decide in the end (``gvidanto.material``).
PHASE_TYPES = ("code", "config", "docs", "translation", "images", "mixed")
#: Types whose phase needs a command that checks it.
AUTOMATED_TYPES = ("code", "config", "mixed")
#: How GitHub may merge the pull request of a phase (``gvidanto.github.MERGE_METHODS``).
MERGE_METHODS = ("merge", "squash", "rebase")
_CRITERION_REQUIRED = {"id", "text"}
_CRITERION_OPTIONAL = {"mandatory", "origin"}
_COVERAGE_KEYS = {"requirement", "phase", "criteria"}

_AC_NUMBER = re.compile(r"^[1-9][0-9]{0,3}$")


def squeeze(text: str) -> str:
    """A text for a comparison: white space and the signs that only turn its direction do not count."""
    return _squeezed(DIRECTION.sub("", text))


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _keys(problems: list[str], where: str, value: dict[str, Any], required: set[str], optional: set[str]) -> None:
    missing = sorted(required - set(value))
    unknown = sorted(str(key) for key in set(value) - required - optional)
    if missing:
        problems.append(f"{where}: missing {', '.join(missing)}")
    if unknown:
        problems.append(f"{where}: unknown {', '.join(unknown)}")


def _starts_with_id(text: str, identifier: str) -> bool:
    """Whether ``text`` begins with ``identifier`` as a whole word ("Q1: ...")."""
    return re.match(rf"\s*{re.escape(identifier)}(?![0-9A-Za-z_-]|\.[0-9])", text) is not None


def rounds_exhausted(state: dict[str, Any], *, limit: int = MAX_SURVEY_ROUNDS) -> bool:
    """Whether another round of questions would exceed the limit of rounds."""
    return state["counters"]["survey_rounds"] >= limit


# -- one phase ----------------------------------------------------------------


def _criteria(problems: list[str], where: str, raw: Any, phase_id: str | None, used: set[str]) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        problems.append(f"{where}: a phase needs at least one criterion")
        return []
    found: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        place = f"{where}[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{place}: expected an object")
            continue
        before = len(problems)
        _keys(problems, place, item, _CRITERION_REQUIRED, _CRITERION_OPTIONAL)
        identifier = item.get("id")
        if "id" in item:
            prefix = f"{phase_id}-AC" if phase_id is not None else None
            if not isinstance(identifier, str):
                problems.append(f"{place}.id: expected a text")
            elif prefix is not None and not (
                identifier.startswith(prefix) and _AC_NUMBER.match(identifier[len(prefix):])
            ):
                problems.append(f"{place}.id: expected {prefix} and a number, found {identifier!r}")
            elif identifier in used:
                problems.append(f"{place}.id: {identifier} is used twice")
            else:
                used.add(identifier)
        if "text" in item and not _is_text(item["text"]):
            problems.append(f"{place}.text: expected a verifiable criterion")
        mandatory = item.get("mandatory", True)
        if not isinstance(mandatory, bool):
            problems.append(f"{place}.mandatory: expected true or false")
        origin = item.get("origin", "added")
        if origin not in ORIGINS:
            problems.append(f"{place}.origin: expected one of {', '.join(ORIGINS)}")
        if len(problems) == before:
            found.append({"id": identifier, "text": item["text"].strip(), "mandatory": mandatory, "origin": origin})
    return found


def _phase_ids(raw_phases: list[Any], project_id: str) -> list[tuple[str | None, str | None]]:
    """For every phase its usable identifier, or why it has none.

    Read before anything else, so that a reference to a phase is judged
    against the real list and one unreadable phase does not make every
    reference to it look wrong as well.
    """
    found: list[tuple[str | None, str | None]] = []
    lowered: set[str] = set()
    for item in raw_phases:
        if not isinstance(item, dict) or "id" not in item:
            found.append((None, None))
            continue
        identifier = item["id"]
        if not is_phase_id(identifier) or not is_branch_name(phase_branch(project_id, identifier)):
            found.append((None, "invalid"))
        elif identifier.lower() in lowered:
            found.append((None, "repeated"))
        else:
            lowered.add(identifier.lower())
            found.append((identifier, None))
    return found


def _phase(
    problems: list[str],
    where: str,
    item: Any,
    *,
    ids: list[tuple[str | None, str | None]],
    index: int,
    used: set[str],
) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        problems.append(f"{where}: expected an object")
        return None
    before = len(problems)
    _keys(problems, where, item, _PHASE_REQUIRED, _PHASE_OPTIONAL)
    usable, trouble = ids[index]
    if trouble == "invalid":
        problems.append(
            f"{where}.id: expected a phase identifier of letters, digits, dots, dashes or underscores "
            "that can also name a branch"
        )
    elif trouble == "repeated":
        problems.append(f"{where}.id: {item['id']} is used twice (identifiers differ by more than case)")
    for key in ("title", "result", "boundaries"):
        if key in item and not _is_text(item[key]):
            problems.append(f"{where}.{key}: expected a non-empty text")

    earlier = [identifier for identifier, _ in ids[:index] if identifier is not None]
    others = [identifier for identifier, _ in ids[index:] if identifier is not None]
    unreadable_earlier = any(identifier is None for identifier, _ in ids[:index])
    depends: list[str] = []
    raw_depends = item.get("depends_on", [])
    if not isinstance(raw_depends, list):
        problems.append(f"{where}.depends_on: expected a list of phase identifiers")
    else:
        for position, other in enumerate(raw_depends):
            if isinstance(other, str) and other in earlier:
                if other not in depends:
                    depends.append(other)
            elif not isinstance(other, str) or other in others or not unreadable_earlier:
                problems.append(
                    f"{where}.depends_on[{position}]: {other!r} is not an earlier phase; "
                    "a phase depends only on phases before it"
                )

    criteria: list[dict[str, Any]] = []
    if "criteria" in item:
        raw_criteria = item["criteria"]
        criteria = _criteria(problems, f"{where}.criteria", raw_criteria, usable, used)
        readable = isinstance(raw_criteria, list) and len(criteria) == len(raw_criteria)
        if readable and criteria and not any(entry["mandatory"] for entry in criteria):
            problems.append(f"{where}.criteria: a phase needs at least one mandatory criterion")
    checks = survey.validate_checks(item.get("checks", []), problems=problems, where=f"{where}.checks")
    permissions = survey.kind_list(item.get("permissions", []), problems=problems, where=f"{where}.permissions")
    merge_conditions = survey.text_list(
        item.get("merge_conditions", []), problems=problems, where=f"{where}.merge_conditions"
    )
    post_merge = survey.text_list(item.get("post_merge", []), problems=problems, where=f"{where}.post_merge")
    method = item.get("merge_method")
    if "merge_method" in item and method not in MERGE_METHODS:
        problems.append(f"{where}.merge_method: expected one of {', '.join(MERGE_METHODS)}")
    kind = item.get("type")
    if "type" in item and kind not in PHASE_TYPES:
        problems.append(f"{where}.type: expected one of {', '.join(PHASE_TYPES)}")
    elif kind in AUTOMATED_TYPES and not checks and item.get("checks", []) == []:
        problems.append(f"{where}.checks: a phase of the type {kind} needs at least one command that checks it")
    subtasks = survey.text_list(item.get("subtasks", []), problems=problems, where=f"{where}.subtasks")
    if len(problems) != before or usable is None:
        return None
    extra: dict[str, Any] = {"merge_method": method} if "merge_method" in item else {}
    if "type" in item:
        extra["type"] = kind
    if subtasks:
        extra["subtasks"] = subtasks
    return {
        "id": usable,
        "title": item["title"].strip(),
        "result": item["result"].strip(),
        "boundaries": item["boundaries"].strip(),
        "depends_on": depends,
        "criteria": criteria,
        "checks": checks,
        "permissions": permissions,
        "merge_conditions": merge_conditions,
        "post_merge": post_merge,
        **extra,
    }


# -- the plan as a whole --------------------------------------------------------


def _source_stages(state: dict[str, Any]) -> list[dict[str, Any]]:
    stages = state["detection"].get("stages")
    if not isinstance(stages, list) or not stages:
        raise StateError("the run is in PLAN mode but records no stages of the supplied plan")
    for stage in stages:
        if (
            not isinstance(stage, dict)
            or not isinstance(stage.get("id"), str)
            or not isinstance(stage.get("criteria"), list)
            or not all(isinstance(entry, str) for entry in stage["criteria"])
        ):
            raise StateError("the recorded stages of the supplied plan are damaged")
    return stages


def _quotes(source: str, text: Any) -> bool:
    """Whether ``text`` stands word for word in ``source``."""
    said = squeeze(text) if isinstance(text, str) else ""
    return bool(said) and re.search(rf"(?<!\w){re.escape(said)}(?!\w)", squeeze(source)) is not None


def unread(state: dict[str, Any]) -> list[dict[str, Any]]:
    """The entries of the source nobody understood yet, which a plan has to answer by their names."""
    return [item for item in state["detection"].get("unread") or [] if item["kind"] not in ("split", *SOFT)]


def read_as_text(state: dict[str, Any]) -> list[dict[str, Any]]:
    """The sections beside the stages that were read as text, what is in no stage, and the cells that are missing.

    The Planner may take a phase from one; the check of the plan has to say what became of each.
    """
    return [item for item in state["detection"].get("unread") or [] if item["kind"] in SOFT]


def _places(item: dict[str, Any], title: Any) -> list[tuple[int, bool]]:
    """Where an entry holds a heading, an item, a row or a title with exactly these words: the line, and whether the
    owner has to agree because the source leaves it out of the work."""
    said = squeeze(title) if isinstance(title, str) else ""
    return [(line, key == "barred") for key in ("names", "barred") for line, name in item.get(key, []) if name == said]


#: The words an explicit yes begins with, in the languages of the module.
_YES = frozenset("yes y ja sí si sim sì oui tak да так 是 是的 对 はい".split())


def _owner_agreed(state: dict[str, Any], title: str) -> bool:
    """Whether the owner said yes to a question of the Planner that names this phase: by an option or in words that
    begin with yes. The last answer counts."""
    own = {item["id"] for item in state["planning"]["asked"]}
    agreed = False
    for item in state["questions"]:
        if item["kind"] != "product" or item["id"] in own or item["status"] != "resolved" or not _quotes(item["text"], title):
            continue
        answer = item["answer"]
        option = next((option for option in item["options"] if option["id"] == answer["choice"]), None)
        said = [option["id"], option["text"]] if option is not None else [answer["text"] or ""]
        agreed = not answer["delegated"] and any(
            (words := re.findall(r"[^\W\d_]+", text.casefold())) and words[0] in _YES for text in said)
    return agreed


def from_source(state: dict[str, Any], plan: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The phases of a plan that are no stage of the supplied document but stand in it: the entry and the line of each."""
    stages = {stage["id"] for stage in state["detection"].get("stages") or []}
    entries = state["detection"].get("unread") or []
    found = {}
    for phase in plan["phases"] if state["mode"] == "PLAN" else []:
        place = next(((item["id"], line) for item in entries for line, _ in _places(item, phase["title"])), None)
        if phase["id"] not in stages and place is not None:
            found[phase["id"]] = {"entry": place[0], "line": place[1]}
    return found


def source_text(state: dict[str, Any], phase: dict[str, Any]) -> str | None:
    """What the supplied document says about a phase besides its title and its criteria, word for word."""
    if state["mode"] != "PLAN":
        return None
    stage = next((stage for stage in state["detection"].get("stages") or [] if stage["id"] == phase["id"]), None)
    if stage is not None:
        return stage.get("text")
    entry = from_source(state, {"phases": [phase]}).get(phase["id"])
    return next((item["text"] for item in state["detection"]["unread"] if entry and item["id"] == entry["entry"]), None)


def _out_of_place(line: int, before: list[dict[str, Any]], after: list[dict[str, Any]]) -> bool:
    """Whether a phase taken from a line stands on the wrong side of a stage of the source."""
    return any(stage.get("line", 0) > line for stage in before) or any(0 < stage.get("line", 0) < line for stage in after)


def _belongs_to(
    stage: dict[str, Any], number: int, agreed: dict[str, tuple[str, int | None]], found: list[str], kept: set[str]
) -> tuple[str | None, bool]:
    """The phase of the owner's yes that a criterion of a stage belongs to, and whether it stands directly at its name.

    ``agreed`` has the title of each such phase and its line in the source,
    or ``None`` where nothing but the text of the stage names it. A criterion
    belongs to the last one that begins below the title of the stage and not
    below the criterion. Without a line only the phase right behind the stage
    (``found``: the phases in order) takes criteria, and only the last ones:
    none that stands before one that is ``kept``.
    """
    at = stage.get("at")
    lines = at if isinstance(at, list) and len(at) == len(stage["criteria"]) else None
    if lines is not None:
        above = [(line, name) for name, (_, line) in agreed.items() if line is not None and stage.get("line", 0) < line <= lines[number]]
        if above:
            line, name = max(above)
            return name, lines[number] - line <= 1
    behind = found[found.index(stage["id"]) + 1:][:1] if stage["id"] in found else []
    said = " ".join([str(stage.get("text") or ""), *stage["criteria"]])
    if behind and behind[0] in agreed:
        title, line = agreed[behind[0]]
        if (line is None or lines is None) and _quotes(said, title) and not any(
                squeeze(text) in kept for text in stage["criteria"][number:]):
            return behind[0], False
    return None, False


def _check_preservation(
    problems: list[str], stages: list[dict[str, Any]], raw_phases: list[Any], *, titles: bool = False,
    unread: Sequence[dict[str, Any]] = (), called_text: Sequence[str] = (), agreed: Callable[[str], bool] = lambda title: False,
) -> None:
    """A supplied plan keeps its stages, their order and their criteria; with ``titles`` (plan mode fixed) their names.

    ``unread`` is what the module did not understand in the source. A phase
    or a criterion the Planner takes from there word for word belongs to the
    source as well; everything else that was not supplied is refused. What
    the source leaves out of the work, and what the owner called text
    (``called_text``), becomes no phase unless the owner ``agreed``.
    """
    expected = [stage["id"] for stage in stages]
    split: dict[str, tuple[str, int | None]] = {}  # the phases the owner said yes to, which take their criteria along
    by_id: dict[str, dict[str, Any]] = {}
    found: list[str] = []
    for phase in raw_phases:
        if isinstance(phase, dict) and isinstance(phase.get("id"), str):
            found.append(phase["id"])
            by_id.setdefault(phase["id"], phase)
    for identifier in expected:
        if identifier not in found:
            problems.append(
                f"stage {identifier}: the supplied plan has this stage and the plan does not; "
                "stages are not dropped, merged or renamed without the owner"
            )
    for identifier in found:
        if identifier in expected:
            continue
        title = by_id[identifier].get("title")
        named = [(line, barred, "place" in item) for item in unread for line, barred in _places(item, title)]
        name, at = squeeze(str(title)), found.index(identifier)
        if isinstance(title, str) and agreed(name):
            split[identifier] = (name, next((line for line, _, free in named if not free), None))
        if named and (all(barred for _, barred, _ in named) or name in called_text) and not agreed(name):
            problems.append(
                f"stage {identifier}: {name!r} is no phase: "
                + ("the owner called it text" if name in called_text else "the supplied plan leaves it out of the work")
                + "; ask the owner about it by its name (questions, with the options yes and no) before you make a phase of it"
            )
        # The lines of another text have no order among these stages.
        if named and all(not free and _out_of_place(line, [stage for stage in stages if stage["id"] in found[:at]],
                                                    [stage for stage in stages if stage["id"] in found[at:]])
                         for line, _, free in named):
            problems.append(
                f"stage {identifier}: out of order; {name!r} stands at line {named[0][0]} of the supplied text, so the phase "
                "has its place among the stages there"
            )
        if not named and not agreed(name):
            problems.append(
                f"stage {identifier}: the supplied plan has no such stage; "
                "stages are not added, split or renamed without the owner"
            )
    kept = [identifier for identifier in found if identifier in expected]
    if sorted(kept) == sorted(expected) and kept != expected:
        moved = next(have for have, want in zip(kept, expected) if have != want)
        problems.append(
            f"stage {moved}: out of order; the supplied plan has {', '.join(expected)} "
            f"and the plan has {', '.join(kept)}"
        )

    def texts(phase: dict[str, Any], origin: str | None) -> set[str]:
        raw = phase.get("criteria")
        return {
            squeeze(entry["text"])
            for entry in (raw if isinstance(raw, list) else [])
            if isinstance(entry, dict)
            and isinstance(entry.get("text"), str)
            and (origin is None or entry.get("origin", "added") == origin)
        }

    for stage in stages:
        phase = by_id.get(stage["id"])
        if phase is None:
            continue
        name = squeeze(stage.get("title") or "")
        if titles and name and squeeze(str(phase.get("title") or "")) != name:
            problems.append(f"stage {stage['id']}: its title is {name!r}; the plan mode fixed keeps it as it is")
        wanted = [squeeze(entry) for entry in stage["criteria"]]
        mine = texts(phase, None)
        for number, text in enumerate(wanted):
            owner, directly = _belongs_to(stage, number, split, found, mine) if split else (None, False)
            if owner is not None and text in texts(by_id[owner], "source") and text not in mine:
                continue  # the owner said that this part of the stage is a phase: its criterion went with it
            if owner is not None and directly:
                problems.append(
                    f"stage {stage['id']}: the criterion {text!r} stands at {split[owner][0]!r} in the supplied text, which the "
                    f"owner called a phase; it belongs to the phase {owner} alone, with origin source"
                )
                continue
            if text in texts(phase, "source"):
                continue
            if text in texts(phase, None):
                problems.append(
                    f"stage {stage['id']}: the criterion {text!r} comes from the supplied plan "
                    "and must have origin source"
                )
                continue
            elsewhere = [other for other, entry in by_id.items() if other != stage["id"] and text in texts(entry, None)]
            if elsewhere:
                problems.append(
                    f"stage {stage['id']}: its criterion {text!r} was moved to phase {elsewhere[0]}; "
                    "criteria stay in their stage"
                )
            else:
                problems.append(
                    f"stage {stage['id']}: its criterion {text!r} is missing or reworded; copy it exactly"
                )
        raw = phase.get("criteria")
        for entry in raw if isinstance(raw, list) else []:
            if (
                isinstance(entry, dict)
                and entry.get("origin") == "source"
                and isinstance(entry.get("text"), str)
                and squeeze(entry["text"]) not in wanted
                and not any(item["kind"] == "criteria" and item["stage"] in (None, stage["id"])
                            and _quotes(item["text"], entry["text"]) for item in unread)
            ):
                problems.append(
                    f"stage {stage['id']}: criterion {entry.get('id')!r} has origin source, but the supplied "
                    "plan has no such criterion in this stage; mark it added or copy the source text exactly"
                )


def _check_taken(problems: list[str], stages: list[dict[str, Any]], phases: list[Any], unread: Sequence[dict[str, Any]],
                 agreed: Callable[[str], bool]) -> None:
    """A criterion of a phase taken from the text has origin source only when the source says it."""
    known = {stage["id"] for stage in stages}
    source = [text for stage in stages for text in (*stage["criteria"], str(stage.get("text") or ""))]
    source += [item["text"] for item in unread]
    for phase in phases:
        if not isinstance(phase, dict) or phase.get("id") in known or not isinstance(phase.get("criteria"), list) or not (
                isinstance(phase.get("title"), str) and (agreed(squeeze(phase["title"])) or any(
                    _places(item, phase["title"]) for item in unread))):
            continue
        for entry in phase["criteria"]:
            if isinstance(entry, dict) and entry.get("origin") == "source" and not any(
                    _quotes(text, entry.get("text")) for text in source):
                problems.append(
                    f"stage {phase.get('id')}: criterion {entry.get('id')!r} has origin source, but the supplied plan does not "
                    "say it; mark it added or copy the source text exactly"
                )


def validate_plan(
    obj: Any, *, state: dict[str, Any], keep_stages: bool = True
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """``(plan, [])`` for a valid plan, or ``(None, questions)`` for a new round.

    ``keep_stages`` is false for a change of a plan only: what it does to
    the stages of a supplied plan is then compared and approved.

    A result that carries questions asks them instead of planning: its plan
    body is ignored, and each question must give its reason. Every problem
    of a rejected result is reported at once.
    """
    if not isinstance(obj, dict):
        raise ValidationError("the plan is not a JSON object", problems=["plan: expected an object"])
    problems: list[str] = []
    unknown = sorted(str(key) for key in set(obj) - _PLAN_REQUIRED - _PLAN_OPTIONAL)
    if unknown:
        problems.append(f"plan: unknown {', '.join(unknown)}")
    raw_questions = obj.get("questions", [])
    if raw_questions != []:
        questions = survey.validate_questions(
            raw_questions,
            problems=problems,
            where="plan.questions",
            require_reason=True,
            existing_ids=[item["id"] for item in state["questions"]],
        )
        if problems:
            raise ValidationError("the questions of the Planner are not valid", problems=problems)
        return None, questions

    missing = sorted(_PLAN_REQUIRED - set(obj))
    if missing:
        problems.append(f"plan: missing {', '.join(missing)}")
    if "goal" in obj and not _is_text(obj["goal"]):
        problems.append("plan.goal: expected the goal in one or two sentences")
    included = survey.text_list(obj.get("included", []), problems=problems, where="plan.included")
    excluded = survey.text_list(obj.get("excluded", []), problems=problems, where="plan.excluded")
    assumptions = survey.text_list(obj.get("assumptions", []), problems=problems, where="plan.assumptions")

    raw_phases = obj.get("phases")
    phases: list[dict[str, Any]] = []
    phase_names: list[str] = []
    criteria_of: dict[str, set[str]] = {}
    # False when a phase could not be read: a reference to "some phase" is
    # then not judged, because the phase it names may be the unreadable one.
    phases_readable = False
    if "phases" in obj:
        if not isinstance(raw_phases, list) or not raw_phases:
            problems.append("plan.phases: a plan needs at least one phase")
            raw_phases = []
        else:
            ids = _phase_ids(raw_phases, state["project_id"])
            phase_names = [identifier for identifier, _ in ids if identifier is not None]
            phases_readable = len(phase_names) == len(raw_phases)
            used: set[str] = set()
            for index, item in enumerate(raw_phases):
                phase = _phase(problems, f"plan.phases[{index}]", item, ids=ids, index=index, used=used)
                if phase is not None:
                    phases.append(phase)
                    criteria_of[phase["id"]] = {entry["id"] for entry in phase["criteria"]}

    coverage: list[dict[str, Any]] = []
    raw_coverage = obj.get("coverage", [])
    if not isinstance(raw_coverage, list):
        problems.append("plan.coverage: expected a list")
        raw_coverage = []
    for index, item in enumerate(raw_coverage):
        place = f"plan.coverage[{index}]"
        if not isinstance(item, dict) or set(item) != _COVERAGE_KEYS:
            problems.append(f"{place}: expected exactly requirement, phase and criteria")
            continue
        before = len(problems)
        if not _is_text(item["requirement"]):
            problems.append(f"{place}.requirement: expected the requirement that is covered")
        if not isinstance(item["phase"], str):
            problems.append(f"{place}.phase: expected the identifier of a phase")
        elif phases_readable and item["phase"] not in phase_names:
            problems.append(f"{place}.phase: {item['phase']!r} is not a phase of this plan")
        if not isinstance(item["criteria"], list) or not item["criteria"]:
            problems.append(f"{place}.criteria: name at least one criterion that proves the requirement")
        else:
            known = criteria_of.get(item["phase"]) if isinstance(item["phase"], str) else None
            for position, identifier in enumerate(item["criteria"]):
                if not isinstance(identifier, str):
                    problems.append(f"{place}.criteria[{position}]: expected a criterion identifier")
                elif known is not None and identifier not in known:
                    problems.append(
                        f"{place}.criteria[{position}]: {identifier} is not a criterion of phase {item['phase']}"
                    )
        if len(problems) == before:
            coverage.append(
                {
                    "requirement": item["requirement"].strip(),
                    "phase": item["phase"],
                    "criteria": list(dict.fromkeys(item["criteria"])),
                }
            )

    # Every answer of the owner is visible in the plan (R-GOALMODE-4).
    requirements = [
        item["requirement"]
        for item in raw_coverage
        if isinstance(item, dict) and isinstance(item.get("requirement"), str)
    ]
    own = {item["id"] for item in state["planning"]["asked"]}  # the module's questions about the plan itself
    for question in state["questions"]:
        if question["kind"] != "product" or question["status"] != "resolved" or question["id"] in own:
            continue
        identifier = question["id"]
        if not any(_starts_with_id(text, identifier) for text in [*requirements, *excluded]):
            problems.append(
                f"plan.coverage: the answer to {identifier} is not covered; start a coverage requirement "
                f"with {identifier}, or an entry of excluded when the answer removed the work"
            )
        if question["answer"]["delegated"] and not any(_starts_with_id(text, identifier) for text in assumptions):
            problems.append(
                f"plan.assumptions: {identifier} was delegated; list the decision that was taken "
                f"as an assumption that starts with {identifier}"
            )

    for item in unread(state) if keep_stages else []:
        if not any(_starts_with_id(text, item["id"]) for text in [*requirements, *excluded, *assumptions]):
            problems.append(
                f"plan.coverage: line {item['line']} of the supplied text ({item['id']}) is not answered; start a coverage "
                f"requirement with {item['id']}, or an assumption that says what it is"
            )

    if state["mode"] == "PLAN" and keep_stages:
        def agreed(title: str) -> bool:
            return _owner_agreed(state, title)

        _check_preservation(problems, _source_stages(state), raw_phases if isinstance(raw_phases, list) else [],
                            titles=state["planning"]["mode"] == "fixed",
                            unread=state["detection"].get("unread") or [],
                            called_text=state["detection"].get("called_text") or [],
                            agreed=agreed)
        _check_taken(problems, _source_stages(state), raw_phases if isinstance(raw_phases, list) else [],
                     state["detection"].get("unread") or [], agreed)

    if problems:
        raise ValidationError("the plan is not valid", problems=problems)
    return (
        {
            "goal": obj["goal"].strip(),
            "included": included,
            "excluded": excluded,
            "assumptions": assumptions,
            "phases": phases,
            "coverage": coverage,
        },
        [],
    )


# -- what a plan needs ------------------------------------------------------------


def check_argvs(plan: dict[str, Any] | None) -> list[list[str]]:
    """Every distinct check command of every phase, in plan order."""
    found: list[list[str]] = []
    for phase in plan["phases"] if plan else []:
        for check in phase.get("checks", []):
            if check["argv"] not in found:
                found.append(list(check["argv"]))
    return found


def undecided_permissions(state: dict[str, Any]) -> list[str]:
    """Rights the plan needs and the owner has not decided, in a fixed order.

    The rights of all phases are collected, so that a decision of the last
    phase is asked before the first one starts. ``run_checks`` follows the
    commands rather than the lists: it is undecided while a check command of
    the plan is not agreed, unless the owner's latest word on running checks
    was a refusal.
    """
    plan = state["plan"]
    if not plan:
        return []
    needed: set[str] = set()
    for phase in plan["phases"]:
        needed.update(phase.get("permissions", []))
    needed.discard("run_checks")
    undecided = {kind for kind in needed if grant_for(state, kind) is None}
    latest = grant_for(state, "run_checks")
    refused = latest is not None and latest["decision"] == "refused"
    if not refused and any(argv not in state["agreed_checks"] for argv in check_argvs(plan)):
        undecided.add("run_checks")
    return [kind for kind in PERMISSION_KINDS if kind in undecided]
