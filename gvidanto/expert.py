"""Strict validation of what a fresh expert returns (R-REVIEW-3, R-WAIT-9).

The expert is launched for two actions. ``DISPUTE`` settles a finding the
Implementer disputed: per finding it is ``upheld`` (the finding stands),
``rejected`` (with concrete evidence against it) or ``inconclusive``.
``ANALYZE`` looks at a phase that kept failing and returns a root-cause
hypothesis, its evidence and a recommendation.

A report counts only when it is bound to the run, the phase, the head and
the request it answers, and when it comes from the expert the module named
for it: the identity of the Reviewer or the Implementer of the round is
refused by name. Evidence of the kind ``check`` must be a check the module
itself ran on that head, quoting its recorded output (a whole line of it, or
at least ``MIN_QUOTE`` characters); the expert cannot run anything, so a check
it claims to have run is not evidence.
"""

from __future__ import annotations

import copy
from typing import Any, Mapping, Sequence

from gvidanto import experiments
from gvidanto.errors import ValidationError
from gvidanto.submissions import _relative_file
from gvidanto.textutil import squeeze

OUTCOMES = ("upheld", "rejected", "inconclusive")
EVIDENCE_KINDS = ("example", "check")

DISPUTE_KEYS = frozenset({"project_id", "phase_id", "pr", "head_sha", "round", "dispute", "agent", "results"})
RESULT_KEYS = frozenset({"finding", "outcome", "explanation", "evidence"})
EXAMPLE_KEYS = frozenset({"kind", "where", "input", "expected", "actual"})
CHECK_KEYS = frozenset({"kind", "check", "output"})
ANALYSIS_KEYS = frozenset(
    {"project_id", "phase_id", "head_sha", "analysis", "agent", "root_cause", "evidence", "recommendation"}
)

#: The most evidence entries one result or analysis may carry.
MAX_EVIDENCE = 20

#: A quote of a recorded check output shorter than this must be a whole line of it.
MIN_QUOTE = 20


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


def _identity(problems: list[str], agent: Any, expected: str, others: Mapping[str, Sequence[str | None]]) -> None:
    """The report must come from the expert this action was given to, and from nobody of the round."""
    if not isinstance(agent, str) or not agent:
        problems.append("report.agent: expected the identifier of the expert named in the brief")
        return
    for role, identities in others.items():
        if agent in [item for item in identities if item]:
            problems.append(
                f"report.agent: {agent!r} is the {role} of this phase; a dispute or an analysis is settled by a "
                "fresh expert, never by the Reviewer or the Implementer"
            )
            return
    if agent != expected:
        problems.append(f"report.agent: the report is from {agent!r}, but this action was given to {expected!r}")


def _bind(problems: list[str], obj: dict[str, Any], expected: Mapping[str, Any]) -> None:
    for key, value in expected.items():
        found = obj.get(key)
        same = found == value and type(found) is type(value)
        if not same:
            problems.append(f"report.{key}: the report is for {found!r}, expected {value!r}")


def _evidence_item(
    problems: list[str], where: str, item: Any, checks: Mapping[str, str]
) -> dict[str, str] | None:
    if not isinstance(item, dict) or item.get("kind") not in EVIDENCE_KINDS:
        problems.append(f"{where}: expected an object whose kind is example or check")
        return None
    if item["kind"] == "example":
        if not _keys(problems, where, item, EXAMPLE_KEYS):
            return None
        bad = [key for key in ("where", "input", "expected", "actual") if not _is_text(item[key])]
        if bad:
            problems.append(f"{where}: a minimal example names {', '.join(bad)}")
            return None
        if squeeze(item["expected"]) == squeeze(item["actual"]):
            problems.append(f"{where}: an example whose actual result equals the expected one shows nothing")
            return None
        return {key: item[key].strip() for key in sorted(EXAMPLE_KEYS)}
    if not _keys(problems, where, item, CHECK_KEYS):
        return None
    name, output = item["check"], item["output"]
    if not isinstance(name, str) or name not in checks:
        known = ", ".join(sorted(checks)) or "none"
        problems.append(
            f"{where}.check: {name!r} was not run by the module on this head (recorded checks: {known}); the "
            "expert cannot run a check, so only a recorded one is evidence"
        )
        return None
    if not _is_text(output) or squeeze(output) not in squeeze(checks[name]):
        problems.append(f"{where}.output: the quoted output is not in the recorded output of the check {name}")
        return None
    quote = squeeze(output)
    if len(quote) < MIN_QUOTE and quote not in {squeeze(line) for line in checks[name].splitlines()}:
        problems.append(
            f"{where}.output: a quote shorter than {MIN_QUOTE} characters must be a whole line of the recorded "
            f"output of the check {name}"
        )
        return None
    return {"kind": "check", "check": name, "output": output.strip()}


def _evidence(problems: list[str], where: str, value: Any, checks: Mapping[str, str]) -> list[dict[str, str]]:
    if not isinstance(value, list):
        problems.append(f"{where}: expected a list")
        return []
    if len(value) > MAX_EVIDENCE:
        problems.append(f"{where}: at most {MAX_EVIDENCE} entries")
    found = []
    for index, item in enumerate(value[:MAX_EVIDENCE]):
        checked = _evidence_item(problems, f"{where}[{index}]", item, checks)
        if checked is not None:
            found.append(checked)
    return found


def validate_dispute(
    obj: Any,
    *,
    binding: Mapping[str, Any],
    findings: Sequence[str],
    agent: str,
    others: Mapping[str, Sequence[str | None]],
    checks: Mapping[str, str],
    experiments_on: Sequence[str] | None = None,
) -> dict[str, Any]:
    """A copy of a valid dispute report; otherwise every problem at once.

    ``binding`` holds the values the report must repeat (project, phase,
    pull request, head, round, dispute); ``findings`` the disputed ids,
    each of which needs exactly one result; ``checks`` the recorded output
    of the checks the module ran on the head, by check id. ``experiments_on``
    are the agreed checks an experiment may use (``gvidanto.experiments``);
    ``None`` when this expert may ask for none. A report that asks for one
    decides nothing yet, so all its results are ``inconclusive``.
    """
    if not isinstance(obj, dict):
        raise ValidationError("the expert's report is not a JSON object", problems=["report: expected an object"])
    problems: list[str] = []
    asked: list[dict[str, Any]] = []
    if "experiments" in obj:
        if experiments_on is None:
            problems.append("report.experiments: this expert cannot ask for an experiment; decide from what the brief "
                            "names, or say inconclusive")
        else:
            asked = experiments.validate(obj["experiments"], problems, checks=experiments_on, findings=findings,
                                         relative=_relative_file)
        obj = {key: value for key, value in obj.items() if key != "experiments"}
    if not _keys(problems, "report", obj, DISPUTE_KEYS):
        raise ValidationError("the expert's report does not have exactly the agreed fields", problems=problems)
    _bind(problems, obj, binding)
    _identity(problems, obj["agent"], agent, others)
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    if not isinstance(obj["results"], list):
        problems.append("report.results: expected a list")
    else:
        for index, item in enumerate(obj["results"]):
            where = f"report.results[{index}]"
            if not isinstance(item, dict) or not _keys(problems, where, item, RESULT_KEYS):
                if not isinstance(item, dict):
                    problems.append(f"{where}: expected an object")
                continue
            identifier = item["finding"]
            if not isinstance(identifier, str) or identifier not in findings:
                problems.append(f"{where}.finding: {identifier!r} is not a finding of this dispute")
                continue
            if identifier in seen:
                problems.append(f"{where}.finding: {identifier} is judged twice")
                continue
            seen.add(identifier)
            outcome = item["outcome"]
            if outcome not in OUTCOMES:
                problems.append(f"{where}.outcome: expected one of {', '.join(OUTCOMES)}")
                continue
            if asked and outcome != "inconclusive":
                problems.append(f"{where}.outcome: a report that asks for an experiment is inconclusive; the decision "
                                "follows with its result")
            if not _is_text(item["explanation"]):
                problems.append(f"{where}.explanation: say why, in words")
            evidence = _evidence(problems, f"{where}.evidence", item["evidence"], checks)
            if outcome == "rejected" and not evidence:
                problems.append(
                    f"{where}.evidence: a rejected finding needs concrete evidence: a minimal example or a check the "
                    "module ran, with its output"
                )
            results.append({
                "finding": identifier,
                "outcome": outcome,
                "explanation": item["explanation"].strip() if _is_text(item["explanation"]) else "",
                "evidence": evidence,
            })
        for identifier in findings:
            if identifier not in seen and not any(identifier in line for line in problems):
                problems.append(f"report.results: the disputed finding {identifier} has no result")
    if problems:
        raise ValidationError("the expert's report is not valid", problems=problems)
    report = {key: copy.deepcopy(obj[key]) for key in sorted(DISPUTE_KEYS) if key != "results"}
    report["results"] = results
    if asked:
        report["experiments"] = asked
    return report


def validate_analysis(
    obj: Any,
    *,
    binding: Mapping[str, Any],
    agent: str,
    others: Mapping[str, Sequence[str | None]],
) -> dict[str, Any]:
    """A copy of a valid analysis report; otherwise every problem at once."""
    if not isinstance(obj, dict):
        raise ValidationError("the expert's analysis is not a JSON object", problems=["report: expected an object"])
    problems: list[str] = []
    if not _keys(problems, "report", obj, ANALYSIS_KEYS):
        raise ValidationError("the expert's analysis does not have exactly the agreed fields", problems=problems)
    _bind(problems, obj, binding)
    _identity(problems, obj["agent"], agent, others)
    for key in ("root_cause", "recommendation"):
        if not _is_text(obj[key]):
            problems.append(f"report.{key}: expected a non-empty text")
    evidence = obj["evidence"]
    if not isinstance(evidence, list) or not evidence or not all(_is_text(item) for item in evidence):
        problems.append("report.evidence: expected a list of at least one non-empty text: what supports the cause")
    elif len(evidence) > MAX_EVIDENCE:
        problems.append(f"report.evidence: at most {MAX_EVIDENCE} entries")
    if problems:
        raise ValidationError("the expert's analysis is not valid", problems=problems)
    return copy.deepcopy({key: obj[key] for key in sorted(ANALYSIS_KEYS)})


__all__ = ["EVIDENCE_KINDS", "OUTCOMES", "validate_analysis", "validate_dispute"]
