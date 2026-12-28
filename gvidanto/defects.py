"""When a disputed finding was decided before, and what may open it again: pure rules (R-DISPUTE).

A decision of an expert is about one defect, in the code as it stood, on
the evidence that was given. It is looked up by these three, not by the
name of a finding: a review numbers and words its findings anew. The same
defect in the same code is asked about again only on new evidence that is
named as such, and never more experts are asked than the run allows.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from gvidanto import review
from gvidanto.textutil import fingerprint, normalize_output, sha256_bytes

#: How far apart two reviews may place one defect, in lines.
NEAR_LINES = 3
#: The lines around a finding that count as the code it is about.
WINDOW = 5
#: A rejection of such a finding by one expert needs a second, independent one.
GRAVE_CATEGORIES = ("security", "rights", "data_loss")


def fingerprints(finding: Mapping[str, Any]) -> list[str]:
    """Every identity of a finding: its own, and those of the opinions it was made of."""
    found = [review.finding_fingerprint(dict(finding))]
    for item in finding.get("opinions") or []:
        mark = review.finding_fingerprint({**finding, **item})
        if mark not in found:
            found.append(mark)
    return found


def grave(finding: Mapping[str, Any]) -> bool:
    return finding.get("severity") == "critical" or finding.get("category") in GRAVE_CATEGORIES


def code_of(data: bytes | None, line: int) -> dict[str, str | None]:
    """The code a finding is about: the whole file, and the lines around the place it names."""
    if data is None:
        return {"file": None, "near": None}
    near = None
    lines = data.splitlines()
    if 0 < line <= len(lines):
        near = sha256_bytes(b"\n".join(item.strip() for item in lines[max(0, line - 1 - WINDOW):line + WINDOW]))
    return {"file": sha256_bytes(data), "near": near}


def same_code(first: Mapping[str, Any] | None, second: Mapping[str, Any] | None) -> bool:
    """Whether the code did not change. What was not recorded, or is no file, counts as unchanged."""
    if not first or not second or first["file"] == second["file"]:
        return True
    return first["near"] is not None and first["near"] == second["near"]


def _place(finding: Mapping[str, Any]) -> tuple[str, int]:
    line = finding.get("line")
    return review.plain_path(finding), line if isinstance(line, int) and not isinstance(line, bool) else 0


def same_issue(finding: Mapping[str, Any], marks: Sequence[str], decision: Mapping[str, Any]) -> bool:
    """Whether ``decision`` was about this finding, also when a review worded it anew at the same place."""
    if set(marks) & {decision["fingerprint"], *(decision.get("also") or [])}:
        return True
    if "path" not in decision:
        return False
    (path, line), other = _place(finding), decision["line"]
    if path != review.plain_path(decision) or not line or not other or abs(line - other) > NEAR_LINES:
        return False
    # The same place is not enough: another fault can stand beside a decided one.
    return review.same_words(dict(finding), dict(decision), 0.5) or review.same_impact(dict(finding), dict(decision))


def decisions_on(
    finding: Mapping[str, Any], code: Mapping[str, Any], results: Iterable[Mapping[str, Any]]
) -> list[Mapping[str, Any]]:
    """What experts said about this defect in this code, the oldest first."""
    marks = fingerprints(finding)
    return [item for item in results if same_issue(finding, marks, item) and same_code(item.get("code"), code)]


def evidence_key(text: Any) -> str:
    """The identity of evidence: its words, without what changes from one telling to the next."""
    return fingerprint("evidence", normalize_output(str(text or "")))


def may_reopen(earlier: Sequence[Mapping[str, Any]], new_evidence: str | None, most: int) -> bool:
    """Whether a decided defect goes to another expert: evidence nobody gave before, and an expert is left."""
    if not new_evidence:
        return False
    if evidence_key(new_evidence) in {key for item in earlier for key in item.get("evidence_keys") or []}:
        return False
    return len({item["agent"] for item in earlier}) < most


def kept_without_evidence(finding: Mapping[str, Any], contested: Iterable[Mapping[str, Any]]) -> bool:
    """Whether a review repeats, word for word, a finding an expert rejected on the same commit."""
    said = evidence_key(f"{finding.get('reproduce')}\n{finding.get('impact')}")
    marks = set(fingerprints(finding))
    return any(item["fingerprint"] in marks and item.get("claim") == said for item in contested)


__all__ = [
    "NEAR_LINES", "code_of", "decisions_on", "evidence_key", "fingerprints", "grave", "kept_without_evidence",
    "may_reopen", "same_code", "same_issue",
]
