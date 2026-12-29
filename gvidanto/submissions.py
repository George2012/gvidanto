"""What is handed to the engine from outside, checked before anything is stored.

The request of ``start`` with every optional field filled in, and the result
of an Implementer. Both are refused as a whole with every problem named;
nothing here reads or writes a file.
"""

from __future__ import annotations

import re
from typing import Any

from gvidanto import fileops, models, survey, zones
from gvidanto.errors import ValidationError
from gvidanto.gitio import is_branch_name
from gvidanto.state import (
    GRANT_DECISIONS,
    MERGE_METHODS,
    PLAN_MODES,
    PERMISSION_KINDS,
    TARGET_CHECKS,
    is_project_id,
    loop_limit_problems,
)
from gvidanto.state import loop_limits as state_loop_limits
from gvidanto.textutil import looks_secret, redact, secret_excerpt

_REQUEST_KEYS = {
    "text", "plan_file", "target", "project", "language", "plan_only", "simulate", "grants", "store", "store_public",
    "store_deploy_unknown", "merge_method", "loop", "target_checks", "model_priority", "model_strict", "recovery",
    "plan_mode",
    "history_public", "timezone",
}
#: How a request names recovery after a usage limit: within the wake-up agreement, or only by the owner.
RECOVERY_MODES = ("auto", "manual")
#: Where a run is kept: the directory of this checkout, or a service branch of the repository.
STORE_KINDS = ("local", "branch")
_GRANT_KEYS = {"kind", "decision", "quote"}
_RESULT_REQUIRED = {"summary"}
_RESULT_OPTIONAL = {"criteria", "findings", "proposed_checks", "blocked", "file_operations", "conflicts"}
#: What is kept of a file of a conflict that has no markers: a side, or the file as Git put it at a new place.
CONFLICT_SIDES = ("phase", "target", "merged")
_BLOCKED_KEYS = {"reason", "needs"}
_RESOLUTIONS = ("fixed", "disputed")

_LANGUAGE = re.compile(r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _clean(value: Any) -> Any:
    """A copy of ``value`` with token-like text masked in every string."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value


def _secret_places(value: Any, where: str) -> list[str]:
    """Every text inside ``value`` that holds something credential-shaped, as a problem line."""
    if isinstance(value, str):
        return [f"{where}: looks like a credential near {secret_excerpt(value)!r}"] if looks_secret(value) else []
    if isinstance(value, dict):
        return [line for key, item in value.items() for line in _secret_places(item, f"{where}.{key}")]
    if isinstance(value, list):
        return [line for index, item in enumerate(value) for line in _secret_places(item, f"{where}[{index}]")]
    return []


def validate_request(request: Any) -> dict[str, Any]:
    """The request of ``start`` with every optional field filled in."""
    if not isinstance(request, dict):
        raise ValidationError("the request is not a JSON object", problems=["request: expected an object"])
    problems: list[str] = []
    unknown = sorted(str(key) for key in set(request) - _REQUEST_KEYS)
    if unknown:
        problems.append(f"request: unknown {', '.join(unknown)}")
    if not _is_text(request.get("text")):
        problems.append("request.text: expected the request in the user's own words")
    for key in ("plan_file", "target", "project", "language"):
        value = request.get(key)
        if value is not None and not _is_text(value):
            problems.append(f"request.{key}: expected a text or null")
    for key in ("plan_only", "simulate", "store_public", "store_deploy_unknown", "history_public"):
        if not isinstance(request.get(key, False), bool):
            problems.append(f"request.{key}: expected true or false")
    if request.get("store", "local") not in STORE_KINDS:
        problems.append(f"request.store: expected {' or '.join(STORE_KINDS)}")
    if request.get("merge_method") is not None and request.get("merge_method") not in MERGE_METHODS:
        problems.append(f"request.merge_method: expected {', '.join(MERGE_METHODS)} or null")
    if request.get("target_checks") is not None and request.get("target_checks") not in TARGET_CHECKS:
        problems.append(f"request.target_checks: expected {' or '.join(TARGET_CHECKS)}")
    if request.get("plan_mode") is not None and request.get("plan_mode") not in PLAN_MODES:
        problems.append(f"request.plan_mode: expected {', '.join(PLAN_MODES)} or null")
    if request.get("loop") is not None:
        problems.extend(loop_limit_problems(request["loop"], "request.loop"))
    priority: list[str] | None = None
    strict: str | None = None
    if request.get("model_priority") is not None:
        try:
            priority = models.parse_models(request["model_priority"], where="request.model_priority")
        except ValidationError as error:
            problems.extend(error.problems)
    if request.get("model_strict") is not None:
        named = request["model_strict"]
        strict = named.strip().lower() if isinstance(named, str) else None
        if strict not in models.ALIASES:
            problems.append(f"request.model_strict: expected one of {', '.join(models.ALIASES)}")
    if request.get("model_priority") is not None and request.get("model_strict") is not None:
        problems.append(
            "request.model_strict: a run has an order of models or one strict model, not both; leave one out"
        )
    recovery = request.get("recovery")
    if recovery is not None and recovery not in RECOVERY_MODES:
        problems.append(f"request.recovery: expected {' or '.join(RECOVERY_MODES)}")
    target, project, language = request.get("target"), request.get("project"), request.get("language")
    if _is_text(target) and not is_branch_name(target):
        problems.append(f"request.target: not a valid branch name: {target!r}")
    if _is_text(project) and not is_project_id(project):
        problems.append("request.project: expected lower-case letters, digits and dashes")
    if _is_text(language) and (len(language) > 35 or not _LANGUAGE.match(language)):
        problems.append("request.language: expected a language tag such as en or pt-BR")
    if request.get("timezone") is not None and not zones.is_name(request["timezone"]):
        problems.append("request.timezone: expected the name of a time zone such as Europe/Berlin or UTC")
    if request.get("history_public") is True and request.get("store", "local") != "branch":
        problems.append("request.history_public: it is about a service branch; a local task publishes no history")
    grants = request.get("grants", [])
    seen: set[str] = set()
    if not isinstance(grants, list):
        problems.append("request.grants: expected a list")
        grants = []
    for index, item in enumerate(grants):
        place = f"request.grants[{index}]"
        if not isinstance(item, dict) or set(item) != _GRANT_KEYS:
            problems.append(f"{place}: expected exactly kind, decision and quote")
            continue
        if item["kind"] not in PERMISSION_KINDS:
            problems.append(f"{place}.kind: unknown right {item['kind']!r}")
        elif item["kind"] in seen:
            problems.append(f"{place}.kind: {item['kind']} is decided twice")
        else:
            seen.add(item["kind"])
        if item["decision"] not in GRANT_DECISIONS:
            problems.append(f"{place}.decision: expected granted or refused")
        if not _is_text(item["quote"]):
            problems.append(f"{place}.quote: the owner's own words are required")
    if problems:
        raise ValidationError("the request is not valid; nothing was started", problems=problems)
    # Only what the owner gave for this run: everything else comes from the saved settings or the defaults.
    explicit: dict[str, Any] = {}
    if priority is not None:
        explicit["models.priority"] = priority
    if strict is not None:
        explicit["models.strict"] = strict
    if recovery is not None:
        explicit["recovery.auto"] = recovery == "auto"
    if request.get("merge_method") is not None:
        explicit["workflow.merge_method"] = request["merge_method"]
    if request.get("plan_mode") is not None:
        explicit["plan.mode"] = request["plan_mode"]
    if request.get("target_checks") is not None:
        explicit["workflow.target_checks"] = request["target_checks"]
    for name, number in (request.get("loop") or {}).items():
        explicit[f"limits.{name}"] = number
    return {
        "text": request["text"],
        "plan_file": request.get("plan_file"),
        "target": target,
        "project": project,
        "language": language,
        "plan_only": request.get("plan_only", False),
        "simulate": request.get("simulate", False),
        "grants": [dict(item) for item in grants],
        "store": request.get("store", "local"),
        "store_public": request.get("store_public", False),
        "store_deploy_unknown": request.get("store_deploy_unknown", False),
        "merge_method": request.get("merge_method"),
        "target_checks": request.get("target_checks") or "auto",
        "loop": state_loop_limits(request.get("loop")),
        "model_priority": priority,
        "model_strict": strict,
        "recovery": recovery,
        "plan_mode": request.get("plan_mode"),
        "history_public": request.get("history_public", False),
        "timezone": request.get("timezone"),
        "explicit": explicit,
    }


def _relative_file(value: Any) -> str | None:
    """``value`` as a normal relative path with forward slashes, or ``None``."""
    if not _is_text(value) or _CONTROL.search(value):
        return None
    text = value.strip().replace("\\", "/")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        return None
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    return "/".join(parts)


def validate_implementation(
    obj: Any,
    *,
    criteria_ids: list[str],
    findings: list[dict[str, Any]],
    dispute_minor: bool = True,
    conflict: bool = False,
) -> dict[str, Any]:
    """A normalised copy of the Implementer's result, or every problem at once.

    ``findings`` are the review findings this result has to answer; it is
    empty for a first implementation and for a fix of failed checks. A
    result may report a block instead of a change (``blocked``): what stops
    the work inside the phase, and what would have to change outside it.
    Without ``dispute_minor`` only a blocking finding can be disputed: one
    that need not be fixed is no matter for an expert. With ``conflict`` the
    result resolves a conflict with the target branch and may say which side
    is kept of a file without markers.
    """
    if not isinstance(obj, dict):
        raise ValidationError("the result is not a JSON object", problems=["result: expected an object"])
    problems: list[str] = []
    missing = sorted(_RESULT_REQUIRED - set(obj))
    unknown = sorted(str(key) for key in set(obj) - _RESULT_REQUIRED - _RESULT_OPTIONAL)
    if missing:
        problems.append(f"result: missing {', '.join(missing)}")
    if unknown:
        problems.append(f"result: unknown {', '.join(unknown)}")
    if "summary" in obj and not _is_text(obj["summary"]):
        problems.append("result.summary: say what was changed")

    criteria: list[dict[str, str]] = []
    raw_criteria = obj.get("criteria", [])
    if not isinstance(raw_criteria, list):
        problems.append("result.criteria: expected a list")
        raw_criteria = []
    seen: set[str] = set()
    for index, item in enumerate(raw_criteria):
        place = f"result.criteria[{index}]"
        if not isinstance(item, dict) or set(item) != {"id", "how"}:
            problems.append(f"{place}: expected exactly id and how")
            continue
        if item["id"] not in criteria_ids:
            problems.append(f"{place}.id: {item['id']!r} is not a criterion of this phase")
        elif item["id"] in seen:
            problems.append(f"{place}.id: {item['id']} is listed twice")
        else:
            seen.add(item["id"])
        if not _is_text(item["how"]):
            problems.append(f"{place}.how: say how the criterion can be checked")
        else:
            criteria.append({"id": item["id"], "how": item["how"].strip()})

    known = {item["id"]: item for item in findings}
    answers: list[dict[str, Any]] = []
    raw_findings = obj.get("findings", [])
    if not isinstance(raw_findings, list):
        problems.append("result.findings: expected a list")
        raw_findings = []
    answered: set[str] = set()
    for index, item in enumerate(raw_findings):
        place = f"result.findings[{index}]"
        if not isinstance(item, dict) or not {"id", "resolution"} <= set(item):
            problems.append(f"{place}: expected id and resolution, optionally regression_test and note")
            continue
        extra = sorted(str(key) for key in set(item) - {"id", "resolution", "regression_test", "note", "new_evidence"})
        if extra:
            problems.append(f"{place}: unknown {', '.join(extra)}")
        identifier = item["id"]
        if not isinstance(identifier, str) or identifier not in known:
            problems.append(f"{place}.id: {identifier!r} is not an open finding of this phase")
        elif identifier in answered:
            problems.append(f"{place}.id: {identifier} is answered twice")
        else:
            answered.add(identifier)
        resolution = item["resolution"]
        if resolution not in _RESOLUTIONS:
            problems.append(f"{place}.resolution: expected one of {', '.join(_RESOLUTIONS)}")
        elif resolution == "disputed" and not dispute_minor and isinstance(identifier, str) and known.get(
            identifier, {"blocking": True}
        ).get("blocking") is not True:
            problems.append(f"{place}.resolution: {identifier} does not block; leave it out instead of disputing it")
        test = item.get("regression_test")
        if test is not None and _relative_file(test) is None:
            problems.append(f"{place}.regression_test: expected a file path relative to the work tree, or null")
        note = item.get("note")
        if note is not None and not isinstance(note, str):
            problems.append(f"{place}.note: expected a text or null")
        elif resolution == "disputed" and not _is_text(note):
            problems.append(f"{place}.note: a disputed finding needs the evidence against it")
        fresh = item.get("new_evidence")
        if fresh is not None and (not _is_text(fresh) or resolution != "disputed"):
            problems.append(f"{place}.new_evidence: expected a text, and only for a disputed finding")
        answers.append(
            {
                "id": identifier,
                "resolution": resolution,
                "regression_test": _relative_file(test) if test is not None else None,
                "note": note.strip() if isinstance(note, str) and note.strip() else None,
                **({"new_evidence": fresh.strip()} if _is_text(fresh) else {}),
            }
        )
    blocked: dict[str, str | None] | None = None
    raw_blocked = obj.get("blocked")
    if raw_blocked is not None:
        if not isinstance(raw_blocked, dict):
            problems.append("result.blocked: expected an object with reason, optionally needs")
        else:
            extra = sorted(str(key) for key in set(raw_blocked) - _BLOCKED_KEYS)
            if extra:
                problems.append(f"result.blocked: unknown {', '.join(extra)}")
            if not _is_text(raw_blocked.get("reason")):
                problems.append("result.blocked.reason: say what stops the work, with the evidence")
            needs = raw_blocked.get("needs")
            if needs is not None and not isinstance(needs, str):
                problems.append("result.blocked.needs: expected a text or null")
            if not problems:
                blocked = {
                    "reason": raw_blocked["reason"].strip(),
                    "needs": needs.strip() if isinstance(needs, str) and needs.strip() else None,
                }
    for identifier, finding in known.items():
        # A report of a block answers no finding: the owner decides first.
        if finding.get("blocking") is True and identifier not in answered and raw_blocked is None:
            problems.append(f"result.findings: the blocking finding {identifier} is not answered")
    operations = fileops.validate(obj.get("file_operations"), problems, criteria=criteria_ids, relative=_relative_file)
    if operations and (raw_blocked is not None or any(item["resolution"] == "disputed" for item in answers)):
        problems.append("result.file_operations: a result that disputes a finding or reports a block changes nothing")
    conflicts = _validate_conflicts(obj.get("conflicts"), problems, wanted=conflict and raw_blocked is None)
    checks = survey.validate_checks(obj.get("proposed_checks", []), problems=problems, where="result.proposed_checks")
    if problems:
        raise ValidationError("the result of the Implementer is not valid", problems=problems)
    return {
        "summary": obj["summary"].strip(),
        "criteria": criteria,
        "findings": answers,
        "proposed_checks": checks,
        "blocked": blocked,
        "file_operations": operations,
        "conflicts": conflicts,
    }


def _validate_conflicts(value: Any, problems: list[str], *, wanted: bool) -> list[dict[str, str]]:
    """Which side is kept of each file of a conflict that has no markers, in its normal form."""
    if value is None or value == []:
        return []
    if not wanted:
        problems.append("result.conflicts: only the resolution of a conflict with the target branch names files here")
        return []
    if not isinstance(value, list):
        problems.append("result.conflicts: expected a list")
        return []
    found: list[dict[str, str]] = []
    for index, item in enumerate(value):
        name = item["path"] if isinstance(item, dict) and set(item) == {"path", "keep"} else None
        if not _is_text(name) or item["keep"] not in CONFLICT_SIDES:
            problems.append(f"result.conflicts[{index}]: expected exactly path and keep ({', '.join(CONFLICT_SIDES)})")
        elif any(entry["path"] == name for entry in found):
            problems.append(f"result.conflicts[{index}].path: {name} is named twice")
        else:
            found.append({"path": name, "keep": item["keep"]})
    return found


__all__ = [
    "RECOVERY_MODES", "STORE_KINDS", "validate_implementation", "validate_request",
]
