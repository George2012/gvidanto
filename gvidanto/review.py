"""Strict validation of a review report (R-REVIEW-5).

A report counts only when it has exactly the agreed fields, is bound to the
phase, pull request, base, head and round it was requested for, judges
every criterion of the phase exactly once, and carries a verdict that its
own content supports. Nothing else in a report has any effect: a word such
as "APPROVED" in a text field is just text (R-GATE-7).
"""

from __future__ import annotations

import copy
import re
from typing import Any, Iterable

from gvidanto.errors import StateError, ValidationError
from gvidanto.textutil import fingerprint, normalize_output, squeeze

VERDICTS = ("PASS", "CHANGES_REQUESTED", "BLOCKED")
RESULTS = ("PASS", "FAIL", "UNVERIFIED")
SEVERITIES = ("critical", "major", "minor")

REPORT_KEYS = frozenset(
    {"phase_id", "pr", "base_sha", "head_sha", "round", "verdict", "criteria", "findings", "unverified"}
)
CRITERION_KEYS = frozenset({"id", "result", "evidence"})
FINDING_KEYS = frozenset({"id", "severity", "blocking", "path", "line", "impact", "reproduce", "expected"})

_FINDING_ID = re.compile(r"^R[1-9][0-9]{0,3}$")


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _keys(problems: list[str], where: str, value: dict[str, Any], expected: frozenset[str]) -> bool:
    missing = sorted(expected - set(value))
    unknown = sorted(str(key) for key in set(value) - expected)
    if missing:
        problems.append(f"{where}: missing {', '.join(missing)}")
    if unknown:
        problems.append(f"{where}: unknown {', '.join(unknown)}")
    return not missing and not unknown


def _expected_criteria(criteria: Iterable[Any]) -> dict[str, bool]:
    """Criterion id -> mandatory, from the plan of the phase."""
    wanted: dict[str, bool] = {}
    for item in criteria:
        identifier = item.get("id") if isinstance(item, dict) else item
        mandatory = item.get("mandatory", True) if isinstance(item, dict) else True
        if not isinstance(identifier, str) or not identifier or not isinstance(mandatory, bool):
            raise StateError("the criteria of the phase are damaged: a review cannot be checked against them")
        if identifier in wanted:
            raise StateError(f"the phase lists criterion {identifier} twice")
        wanted[identifier] = mandatory
    if not wanted:
        raise StateError("the phase has no criteria: a review cannot be checked against nothing")
    return wanted


def validate_report(
    obj: Any,
    *,
    phase_id: str,
    pr: int,
    base_sha: str,
    head_sha: str,
    round: int,
    criteria: Iterable[Any],
) -> dict[str, Any]:
    """A copy of a valid report; otherwise every problem at once.

    The keyword arguments are what the module asked the Reviewer to review;
    ``criteria`` are the criteria of the phase from the plan (objects with
    ``id`` and ``mandatory``).
    """
    wanted = _expected_criteria(criteria)
    if not isinstance(obj, dict):
        raise ValidationError("the review report is not a JSON object", problems=["report: expected an object"])
    problems: list[str] = []
    if not _keys(problems, "report", obj, REPORT_KEYS):
        raise ValidationError("the review report does not have exactly the agreed fields", problems=problems)

    # Binding: a report about anything else than what was asked is not a review of it.
    if obj["phase_id"] != phase_id or not isinstance(obj["phase_id"], str):
        problems.append(f"report.phase_id: the report is for phase {obj['phase_id']!r}, expected {phase_id!r}")
    if not _is_int(obj["pr"]) or obj["pr"] != pr:
        problems.append(f"report.pr: the report is for pull request {obj['pr']!r}, expected {pr!r}")
    if not isinstance(obj["base_sha"], str) or obj["base_sha"] != base_sha:
        problems.append(f"report.base_sha: the report is for base {obj['base_sha']!r}, expected {base_sha!r}")
    if not isinstance(obj["head_sha"], str) or obj["head_sha"] != head_sha:
        problems.append(f"report.head_sha: the report is for head {obj['head_sha']!r}, expected {head_sha!r}")
    if not _is_int(obj["round"]) or obj["round"] != round:
        problems.append(f"report.round: the report is for round {obj['round']!r}, expected {round!r}")

    verdict = obj["verdict"]
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        problems.append(f"report.verdict: {verdict!r} is not a verdict; expected one of {', '.join(VERDICTS)}")
        verdict = None

    results: dict[str, str] = {}
    complete = True
    if not isinstance(obj["criteria"], list):
        problems.append("report.criteria: expected a list")
        complete = False
    else:
        for index, item in enumerate(obj["criteria"]):
            place = f"report.criteria[{index}]"
            if not isinstance(item, dict):
                problems.append(f"{place}: expected an object")
                complete = False
                continue
            if not _keys(problems, place, item, CRITERION_KEYS):
                complete = False
                continue
            identifier = item["id"]
            if not isinstance(identifier, str) or identifier not in wanted:
                problems.append(f"{place}.id: {identifier!r} is not a criterion of phase {phase_id}")
                complete = False
                continue
            if identifier in results:
                problems.append(f"{place}.id: {identifier} is judged twice")
                complete = False
                continue
            if not isinstance(item["result"], str) or item["result"] not in RESULTS:
                expected = ", ".join(RESULTS)
                problems.append(f"{place}.result: {item['result']!r} is not a result; expected one of {expected}")
                complete = False
                results[identifier] = ""
            else:
                results[identifier] = item["result"]
            if not _is_text(item["evidence"]):
                problems.append(f"{place}.evidence: every result needs its evidence")
        for identifier in wanted:
            if identifier not in results:
                problems.append(f"report.criteria: criterion {identifier} is not judged")
                complete = False

    blocking: list[str] = []
    if not isinstance(obj["findings"], list):
        problems.append("report.findings: expected a list")
        complete = False
    else:
        seen: set[str] = set()
        for index, item in enumerate(obj["findings"]):
            place = f"report.findings[{index}]"
            if not isinstance(item, dict):
                problems.append(f"{place}: expected an object")
                complete = False
                continue
            if not _keys(problems, place, item, FINDING_KEYS):
                complete = False
                continue
            identifier = item["id"]
            if not isinstance(identifier, str) or not _FINDING_ID.match(identifier):
                problems.append(f"{place}.id: expected R and a number, such as R1")
            elif identifier in seen:
                problems.append(f"{place}.id: {identifier} is used twice")
            else:
                seen.add(identifier)
            if not isinstance(item["severity"], str) or item["severity"] not in SEVERITIES:
                problems.append(f"{place}.severity: expected one of {', '.join(SEVERITIES)}")
            if not isinstance(item["blocking"], bool):
                problems.append(f"{place}.blocking: expected true or false")
                complete = False
            elif item["blocking"]:
                blocking.append(str(identifier))
            if not isinstance(item["path"], str):
                problems.append(f"{place}.path: expected a text")
            if not _is_int(item["line"]) or item["line"] < 0:
                problems.append(f"{place}.line: expected a line number from 0")
            for key in ("impact", "reproduce", "expected"):
                if not _is_text(item[key]):
                    problems.append(f"{place}.{key}: expected a non-empty text")

    unverified = obj["unverified"]
    if not isinstance(unverified, list) or not all(_is_text(entry) for entry in unverified):
        problems.append("report.unverified: expected a list of non-empty texts")
        complete = False

    # The verdict must follow from the report itself. It is judged only when
    # the parts it rests on could be read.
    if verdict is not None and complete:
        failed = [identifier for identifier, result in results.items() if result == "FAIL"]
        if verdict == "PASS":
            for identifier, mandatory in wanted.items():
                if mandatory and results[identifier] == "FAIL":
                    problems.append(f"report.verdict: PASS with the mandatory criterion {identifier} failed")
                elif mandatory and results[identifier] == "UNVERIFIED":
                    problems.append(f"report.verdict: PASS with the mandatory criterion {identifier} unverified")
            if blocking:
                problems.append(f"report.verdict: PASS with blocking findings ({', '.join(blocking)})")
        elif verdict == "CHANGES_REQUESTED":
            if not blocking and not failed:
                problems.append("report.verdict: CHANGES_REQUESTED needs a blocking finding or a failed criterion")
        elif not unverified:
            problems.append("report.verdict: BLOCKED needs an entry in unverified that says what could not be checked")

    if problems:
        raise ValidationError("the review report is not valid", problems=problems)
    return copy.deepcopy({key: obj[key] for key in sorted(REPORT_KEYS)})


# -- the identity of a repeated error (R-WAIT-9) ------------------------------------

_FINDING_NAME = re.compile(r"\br[1-9][0-9]{0,3}\b")


def finding_fingerprint(finding: dict[str, Any]) -> str:
    """The identity of a blocking finding across rounds.

    A new round numbers its findings again and may point at another line,
    so neither counts: the file and the normalised text of what is expected
    make the identity.
    """
    path = str(finding.get("path") or "").replace("\\", "/").strip().lower()
    expected = _FINDING_NAME.sub("<finding>", normalize_output(str(finding.get("expected") or "")))
    return fingerprint("finding", path, expected)


def criterion_fingerprint(identifier: str) -> str:
    """The identity of a failed criterion: the criterion itself."""
    return fingerprint("criterion", identifier)


def errors_of(report: dict[str, Any]) -> list[dict[str, str]]:
    """The errors a report with changes requested names: blocking findings and failed criteria."""
    errors: list[dict[str, str]] = []
    for item in report.get("findings", []):
        if item.get("blocking") is True:
            place = str(item.get("path") or "") or "no file"
            errors.append({
                "fingerprint": finding_fingerprint(item),
                "label": f"finding {item.get('id')} ({place}): {squeeze(str(item.get('expected') or ''))[:120]}",
            })
    for item in report.get("criteria", []):
        if item.get("result") == "FAIL":
            errors.append({"fingerprint": criterion_fingerprint(str(item.get("id"))),
                           "label": f"criterion {item.get('id')} failed"})
    return errors
