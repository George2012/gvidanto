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
#: What a finding is about, in a run that routes its reviews (P11). The first four always block: a broken
#: criterion or project requirement, security, a right that is used without being given, lost data.
CATEGORIES = ("criterion", "security", "rights", "data_loss", "defect", "style")
ALWAYS_BLOCKING = ("criterion", "security", "rights", "data_loss")
#: The severities of such a run: a suggestion is an idea for the report and is never fixed in the run.
ROUTED_SEVERITIES = (*SEVERITIES, "suggestion")

REPORT_KEYS = frozenset(
    {"phase_id", "pr", "base_sha", "head_sha", "round", "verdict", "criteria", "findings", "unverified"}
)
CRITERION_KEYS = frozenset({"id", "result", "evidence"})
FINDING_KEYS = frozenset({"id", "severity", "blocking", "path", "line", "impact", "reproduce", "expected"})
#: The fields of a report in a run that routes its reviews.
ROUTED_REPORT_KEYS = REPORT_KEYS | {"pass"}
ROUTED_FINDING_KEYS = FINDING_KEYS | {"category"}

#: What a Reviewer that is ``BLOCKED`` may say it needs, beside ``unverified`` (F08).
NEED_KINDS = ("evidence", "access", "tool", "decision")
_NEED_KEYS = frozenset({"kind", "what"})
_MAX_NEEDS = 20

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


def _weight_problems(place: str, item: dict[str, Any]) -> list[str]:
    """Why the severity, the category and ``blocking`` of a finding do not fit together (P11).

    The label never decides against the content: what is critical or major,
    and what breaks a requirement, security, a right or stored data, blocks.
    What is none of that never blocks, so it cannot keep a phase going.
    """
    severity, category, blocking = item["severity"], item["category"], item["blocking"]
    if not isinstance(category, str) or category not in CATEGORIES:
        return [f"{place}.category: expected one of {', '.join(CATEGORIES)}"]
    if severity not in ROUTED_SEVERITIES or not isinstance(blocking, bool):
        return []  # named already
    if category in ALWAYS_BLOCKING:
        if severity == "suggestion":
            return [f"{place}.severity: a finding of the category {category} is no suggestion"]
        return [] if blocking else [f"{place}.blocking: a finding of the category {category} always blocks"]
    if category == "style" and severity != "suggestion":
        return [
            f"{place}.severity: style alone is a suggestion; when a written requirement of the project is broken, the "
            "category is criterion"
        ]
    if severity in ("critical", "major"):
        return [] if blocking else [f"{place}.blocking: a {severity} finding always blocks"]
    if blocking:
        return [
            f"{place}.blocking: a {severity} finding of the category {category} does not block; when it must be fixed "
            "before a merge, its severity is major or critical, or its category names the requirement it breaks"
        ]
    return []


def _carried_answers(problems: list[str], value: Any, asked: list[str], *, needed: bool) -> list[str]:
    """The carried findings a report says still hold; every problem is added to ``problems``."""
    place = "report.carried"
    if not isinstance(value, list) or not all(
        isinstance(item, dict) and set(item) == {"id", "holds", "evidence"} and isinstance(item["holds"], bool)
        and _is_text(item["evidence"]) for item in value
    ):
        problems.append(f"{place}: expected a list of objects with exactly id, holds (true or false) and evidence")
        return []
    named = [item["id"] for item in value]
    problems += [f"{place}: {name!r} is no finding of the Reviewer before you, or is named twice" for index, name in
                 enumerate(named) if name not in asked or name in named[:index]]
    if needed:
        problems += [f"{place}: the finding {name} of the Reviewer before you is not answered" for name in asked
                     if name not in named]
    return [str(item["id"]) for item in value if item["holds"]]


def validate_report(
    obj: Any,
    *,
    phase_id: str,
    pr: int,
    base_sha: str,
    head_sha: str,
    round: int,
    criteria: Iterable[Any],
    review_pass: int | None = None,
    carried: Iterable[str] = (),
) -> dict[str, Any]:
    """A copy of a valid report; otherwise every problem at once.

    The keyword arguments are what the module asked the Reviewer to review;
    ``criteria`` are the criteria of the phase from the plan (objects with
    ``id`` and ``mandatory``). ``review_pass`` is the number of the review
    within its round in a run that routes its reviews: the report then names
    it, every finding has a category, and the severity, the category and
    ``blocking`` have to agree. ``None`` keeps the form of earlier runs.
    ``carried`` names the blocking findings of a Reviewer before this one that
    could not finish: the report says of each whether it holds (``carried``),
    and it cannot pass with one that does.
    """
    routed = review_pass is not None
    report_keys = ROUTED_REPORT_KEYS if routed else REPORT_KEYS
    severities = ROUTED_SEVERITIES if routed else SEVERITIES
    wanted = _expected_criteria(criteria)
    if not isinstance(obj, dict):
        raise ValidationError("the review report is not a JSON object", problems=["report: expected an object"])
    problems: list[str] = []
    asked, holds = sorted(carried), []
    answered = None
    if routed and "carried" in obj or asked:
        answered = obj.get("carried", [])
        obj = {key: value for key, value in obj.items() if key != "carried"}
        holds = _carried_answers(problems, answered, asked, needed=obj.get("verdict") != "BLOCKED")
    # ``needs`` is optional: a report without it is as complete as one of an earlier version.
    needs = obj.get("needs") if routed and isinstance(obj, dict) else None
    if routed and "needs" in obj:
        obj = {key: value for key, value in obj.items() if key != "needs"}
        if not isinstance(needs, list) or len(needs) > _MAX_NEEDS or not all(
            isinstance(item, dict) and set(item) == _NEED_KEYS and item["kind"] in NEED_KINDS
            and _is_text(item["what"]) for item in needs
        ):
            problems.append(
                f"report.needs: expected at most {_MAX_NEEDS} entries, each with exactly kind (one of "
                f"{', '.join(NEED_KINDS)}) and what, a non-empty text"
            )
    if not _keys(problems, "report", obj, report_keys):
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
    if routed and (not _is_int(obj["pass"]) or obj["pass"] != review_pass):
        problems.append(f"report.pass: the report is for review {obj['pass']!r} of the round, expected {review_pass!r}")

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
            if not _keys(problems, place, item, ROUTED_FINDING_KEYS if routed else FINDING_KEYS):
                complete = False
                continue
            identifier = item["id"]
            if not isinstance(identifier, str) or not _FINDING_ID.match(identifier):
                problems.append(f"{place}.id: expected R and a number, such as R1")
            elif identifier in seen:
                problems.append(f"{place}.id: {identifier} is used twice")
            else:
                seen.add(identifier)
            if not isinstance(item["severity"], str) or item["severity"] not in severities:
                problems.append(f"{place}.severity: expected one of {', '.join(severities)}")
            if not isinstance(item["blocking"], bool):
                problems.append(f"{place}.blocking: expected true or false")
                complete = False
            elif item["blocking"]:
                blocking.append(str(identifier))
            if routed:
                problems.extend(_weight_problems(place, item))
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
            if holds:
                problems.append(f"report.verdict: PASS although {', '.join(holds)} of the Reviewer before you holds")
        elif verdict == "CHANGES_REQUESTED":
            if routed and not blocking and not holds:
                # The Implementer fixes findings: a failed criterion without one would ask for nothing.
                problems.append(
                    "report.verdict: CHANGES_REQUESTED needs a blocking finding; a failed mandatory criterion is "
                    "written as a finding of the category criterion as well"
                )
            elif not blocking and not failed and not holds:
                problems.append("report.verdict: CHANGES_REQUESTED needs a blocking finding or a failed criterion")
        elif not unverified:
            problems.append("report.verdict: BLOCKED needs an entry in unverified that says what could not be checked")

    if problems:
        raise ValidationError("the review report is not valid", problems=problems)
    found = copy.deepcopy({key: obj[key] for key in sorted(report_keys)})
    if needs:
        found["needs"] = copy.deepcopy(needs)
    if answered:
        found["carried"] = copy.deepcopy(answered)
    return found


def report_of(entry: dict[str, Any]) -> dict[str, Any]:
    """The report itself from the stored entry of a review, without what the module added to it."""
    found = {key: entry[key] for key in sorted(ROUTED_REPORT_KEYS if "pass" in entry else REPORT_KEYS)}
    return {**found, **{key: entry[key] for key in ("needs", "carried") if key in entry}}


def combine(entries: list[dict[str, Any]], carried: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """The verdict and the findings of a review round from the reports of all its passes.

    The verdict is the worst one. With two reports every finding keeps the
    pass it came from in its id (``P1-R1``, ``P2-R1``), so the two ``R1`` of a
    round are never taken for each other, and none is dropped: two that
    name one defect become one finding that keeps both opinions (:func:`merged`).
    ``carried`` are blocking findings of a report that could not judge the
    whole change and was replaced: they stand, so such a round never passes.
    """
    verdict = max((entry["verdict"] for entry in entries), key=("PASS", "CHANGES_REQUESTED", "BLOCKED").index)
    findings: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for entry in entries:
        prefix = f"P{entry['pass']}-" if len(entries) > 1 else ""
        for item in entry["findings"]:
            findings.append({**copy.deepcopy(item), "id": prefix + item["id"], "_pass": entry.get("pass", 1)})
        failed += [item for item in entry.get("criteria", []) if item["result"] == "FAIL"]
    old = [{**copy.deepcopy(item), "_pass": item["id"].split("-")[0]} for item in carried]
    if old:
        findings = old + findings
        verdict = "CHANGES_REQUESTED" if verdict == "PASS" else verdict
    findings = merged(findings) if len(entries) > 1 or old else findings
    for item in findings:
        item.pop("_pass", None)
    return {
        "verdict": verdict, "findings": findings, "criteria": copy.deepcopy(failed),
        "unverified": [item for entry in entries for item in entry.get("unverified", [])],
    }


#: What one reviewer said about a defect both of them named, kept in ``opinions`` of the one finding.
OPINION_KEYS = ("id", "severity", "category", "blocking", "line", "impact", "reproduce", "expected")
#: How far apart two reviewers may place one defect, and how much of what they say has to agree.
_SAME_LINES = 3
_SAME_WORDS = 0.75
_SAME_IMPACT = 0.4
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_NEGATIONS = frozenset({"no", "not", "never", "without", "none", "nothing", "cannot", "neither", "nor"})
#: Words that say nothing about a defect: a difference in them alone is one of wording.
_SMALL_WORDS = frozenset(
    "a an the this that these those it its is are be been was were has have to of in on at by for and or as with each "
    "every all any must should shall will can may so then".split()
)
#: Names of code: with an underscore, a dot or a capital inside, called, or in backticks.
_NAME = re.compile(r"`([^`]+)`|\b([A-Za-z]\w*(?:[._]\w+)+|[a-z]+[A-Z]\w*|\w+(?=\())")


def plain_path(finding: Any) -> str:
    return str(finding.get("path") or "").replace("\\", "/").strip().lower()


def _words(finding: dict[str, Any], key: str) -> set[str]:
    found = _WORD.findall(normalize_output(str(finding.get(key) or "")).lower())
    return {word for word in found if word not in _SMALL_WORDS}


def alike(first: set[str], second: set[str], share: float) -> bool:
    return bool(first and second) and len(first & second) >= share * len(first | second)


def _names(finding: dict[str, Any]) -> set[str]:
    return {one or other for one, other in _NAME.findall(str(finding.get("expected") or ""))}


def same_words(first: dict[str, Any], second: dict[str, Any], share: float = _SAME_WORDS) -> bool:
    """Whether two findings expect the same, however they put it.

    One of them may say more; when each has a word of its own (``start``
    and ``end``, ``SQL`` and ``HTML``) they may mean two things. A number, a negation or a
    name of the code that differs always does.
    """
    one, two = _words(first, "expected"), _words(second, "expected")
    odd = one ^ two
    if one - two and two - one or odd & _NEGATIONS or any(any(char.isdigit() for char in word) for word in odd):
        return False
    return _names(first) == _names(second) and alike(one, two, share)


def same_impact(first: dict[str, Any], second: dict[str, Any]) -> bool:
    return alike(_words(first, "impact"), _words(second, "impact"), _SAME_IMPACT)


def same_defect(first: dict[str, Any], second: dict[str, Any]) -> bool:
    """Whether two reviewers name one defect: the same file and place, the same expectation and a like impact.

    Careful on purpose: two findings taken for one would hide a fault, two
    that stay apart are only fixed or disputed twice. A finding about no line
    is the same only when it expects the same word for word.
    """
    path = plain_path(first)
    if not path or path != plain_path(second) or not same_impact(first, second):
        return False
    lines = first.get("line") or 0, second.get("line") or 0
    if not lines[0] and not lines[1]:
        return finding_fingerprint(first) == finding_fingerprint(second)
    if not lines[0] or not lines[1] or abs(lines[0] - lines[1]) > _SAME_LINES:
        return False
    return same_words(first, second)


def merged(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The findings of a round with a defect both reviews named as one finding.

    It has the id, the words and the severity of the graver opinion (of the
    first review when both are alike), blocks when one of them does, and keeps
    both in ``opinions``. It stays one finding until it is fixed or one
    decision of an expert settles it for both.
    """
    found: list[dict[str, Any]] = []
    for item in findings:
        twin = next((other for other in found if other["_pass"] != item["_pass"] and "opinions" not in other
                     and same_defect(other, item)), None)
        if twin is None:
            found.append(item)
            continue
        opinions = [{key: copy.deepcopy(one[key]) for key in OPINION_KEYS if key in one} for one in (twin, item)]
        graver = min((twin, item), key=lambda one: (
            ROUTED_SEVERITIES.index(one["severity"]) if one["severity"] in ROUTED_SEVERITIES else 0,
            one.get("blocking") is not True,
        ))
        chosen = {**copy.deepcopy(graver), "blocking": any(one.get("blocking") is True for one in (twin, item)),
                  "opinions": opinions}
        strict = [one.get("category") for one in (graver, twin, item) if one.get("category") in ALWAYS_BLOCKING]
        if strict:
            chosen["category"] = strict[0]
        found[found.index(twin)] = chosen
    return found


def carried_from(entries: Iterable[dict[str, Any]], *, blocking: bool = True) -> list[dict[str, Any]]:
    """The findings of replaced reports of one round that block, or those that do not, as ``E1-R1`` and so on."""
    return [
        {**copy.deepcopy(item), "id": f"E{number}-{item['id']}"}
        for number, entry in enumerate(entries, start=1) for item in entry["findings"]
        if (item.get("blocking") is True) == blocking
    ]


def to_fix(findings: list[dict[str, Any]], *, with_minor: bool) -> list[dict[str, Any]]:
    """The findings a fix round is given: every blocking one, and the minor ones while they still go along."""
    return [
        item for item in findings
        if item.get("blocking") is True or with_minor and item.get("severity") == "minor"
    ]


def left_open(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The findings of a round that ask for no fix: minor ones and suggestions, with the ids of the round."""
    return [item for item in combine(entries)["findings"] if item.get("blocking") is not True] if entries else []


# -- the identity of a repeated error (R-WAIT-9) ------------------------------------

_FINDING_NAME = re.compile(r"\br[1-9][0-9]{0,3}\b")


def finding_fingerprint(finding: dict[str, Any]) -> str:
    """The identity of a blocking finding across rounds.

    A new round numbers its findings again and may point at another line,
    so neither counts: the file and the normalised text of what is expected
    make the identity.
    """
    path = plain_path(finding)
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
