"""Loop protection of a phase (R-WAIT-9): counters, fingerprints and methods.

Every failure of a phase is recorded with the commit it happened on and the
fingerprints of its errors (``verify.failure_fingerprint``,
``review.finding_fingerprint``, ``review.criterion_fingerprint``). Three
limits of the run (``state["loop_limits"]``) decide what follows:

* ``same_error``: when the same fingerprint has been seen on that many heads
  in a row, the next fix gets another diagnostic method, named in its brief
  and recorded here. An error that does not come back ends its streak.
* ``fix_rounds``: after that many unsuccessful fix rounds a fresh expert
  analyses the failures (``ANALYZE``) before anything else is tried.
* ``after_analysis``: the fix rounds allowed after that analysis. When they
  are used up the run goes to the owner.

When the owner answers a stop with "fix" (P4-AC9), ``owner_rounds`` counts
the round granted and ``owner_extends`` records which limit it extends: the
one that applied when the owner answered (``fix_rounds`` before an analysis,
``after_analysis`` after one). It is added to that limit only, so that the
same stop comes back when that round fails as well, and a round granted
before an analysis does not raise the limit after it (review round 1 of P4,
F5).

A fix round is unsuccessful when the commit it made fails again (checks or
review), when an expert upholds a finding the Implementer disputed, or when
an expert rejected a finding and the updated review of the same commit
still requests changes: the dispute settled nothing. Any other failure on a
head that already failed (an updated review of the same commit) is not a
new attempt and is not counted again. No limit ever approves anything:
every outcome here is "fix", "analyse" or "stop".

Every function is pure: it changes the record it is given and returns what
happened, so that the engine can save it in the same change set.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

#: The diagnostic methods, in the order they are assigned. Each one is
#: another way of looking at the same failure than the one before it.
METHODS: tuple[tuple[str, str], ...] = (
    (
        "reproduce",
        "Write a minimal reproduction of this failure first: the smallest test or input that shows it on the "
        "current head. Fix only what that reproduction shows, and keep the reproduction as the regression test.",
    ),
    (
        "bisect",
        "Bisect: compare the last commit of this phase where this error did not occur (or the base) with the "
        "current head, change by change, and find the change that brought it. Fix that change, not its symptoms.",
    ),
    (
        "full_log",
        "Read the full output of the failing check or the whole finding and every file it names, not the summary "
        "or the excerpt. Write down each assumption your earlier fixes made and check each one against the code.",
    ),
)
METHOD_TEXT: Mapping[str, str] = dict(METHODS)

OUTCOME_FIX = "fix"
OUTCOME_ANALYZE = "analyze"
OUTCOME_STOP = "stop"

SOURCES = ("verify", "review", "dispute")


def _previous(loop: dict[str, Any]) -> dict[str, Any] | None:
    """The last failure that was observed on a head: checks or a review, not a dispute."""
    for entry in reversed(loop["failures"]):
        if entry["source"] != "dispute":
            return entry
    return None


def next_method(loop: dict[str, Any], fingerprint: str) -> str:
    """The method after the last one this error got; the first one for a new error."""
    used = [item["method"] for item in loop["methods"] if item["fingerprint"] == fingerprint]
    names = [name for name, _ in METHODS]
    if not used:
        return names[0]
    return names[(names.index(used[-1]) + 1) % len(names)]


def record_failure(
    loop: dict[str, Any],
    *,
    source: str,
    sha: str,
    errors: Sequence[Mapping[str, str]],
    fix: bool,
    same_error: int,
    now: str,
    round: int | None = None,
    after_rejection: bool = False,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Record one failure in ``loop``; the history entry and a newly assigned method, if any.

    ``fix`` says whether the failing head was made by a fix round. A dispute
    that was upheld is always an unsuccessful round and never a new head.
    ``after_rejection`` says that an expert rejected a finding on this head
    and the updated review still requests changes: that round is counted
    too, although the head is not new.
    """
    if source not in SOURCES:
        raise ValueError(f"unknown source of a failure: {source!r}")
    previous = _previous(loop)
    new_head = previous is None or previous["sha"] != sha
    counted = True if source == "dispute" or after_rejection else (fix and new_head)
    entry = {
        "n": len(loop["failures"]) + 1,
        "source": source,
        "sha": sha,
        "round": round,
        "at": now,
        "counted": counted,
        "errors": [{"fingerprint": str(item["fingerprint"]), "label": str(item["label"])} for item in errors],
    }
    if counted:
        loop["unsuccessful"] += 1
        if loop["analyses"]:
            loop["since_analysis"] += 1
    assigned: dict[str, Any] | None = None
    if source != "dispute":
        before = {item["fingerprint"] for item in previous["errors"]} if previous is not None else set()
        old = loop["streaks"]
        streaks: dict[str, Any] = {}
        grown: list[tuple[str, str]] = []
        for item in entry["errors"]:
            fingerprint = item["fingerprint"]
            if fingerprint in streaks:
                continue
            prior = old.get(fingerprint) if fingerprint in before else None
            if prior is None:
                count = 1
            elif new_head:
                count = prior["count"] + 1
                if count >= same_error:
                    grown.append((item["label"], fingerprint))
            else:
                count = prior["count"]
            streaks[fingerprint] = {"count": count, "label": item["label"], "sha": sha}
        loop["streaks"] = streaks
        if grown:
            label, fingerprint = sorted(grown)[0]
            assigned = {
                "fingerprint": fingerprint,
                "label": label,
                "method": next_method(loop, fingerprint),
                "count": streaks[fingerprint]["count"],
                "sha": sha,
                "at": now,
            }
            loop["methods"].append(assigned)
    loop["failures"].append(entry)
    return entry, assigned


def outcome(loop: dict[str, Any], limits: Mapping[str, int]) -> str:
    """What follows a failure: another fix, an independent analysis, or the owner.

    A fix round the owner granted adds one to the limit it extends
    (``owner_extends``); it never ends a stop by itself.
    """
    if loop["analyses"]:
        granted = owner_granted(loop, "after_analysis")
        return OUTCOME_STOP if loop["since_analysis"] >= limits["after_analysis"] + granted else OUTCOME_FIX
    if loop["unsuccessful"] >= limits["fix_rounds"] + owner_granted(loop, "fix_rounds"):
        return OUTCOME_ANALYZE
    return OUTCOME_FIX


def owner_granted(loop: Mapping[str, Any], limit: str) -> int:
    """The fix rounds the owner's answers added to ``limit`` (``fix_rounds`` or ``after_analysis``)."""
    extends = loop.get("owner_extends")
    return int(extends.get(limit, 0)) if isinstance(extends, Mapping) else 0


def history_lines(loop: dict[str, Any], *, limit: int = 12, label: Callable[[str], str] = str) -> list[str]:
    """The failures of a phase as lines with their commits and fingerprints, newest last.

    ``label`` shows the label of an error. A label can repeat what the
    Reviewer wrote (the expected behaviour of a finding), so a reader that
    passes it on to the Manager marks it as data (review round 3 of P3, F4).
    """
    lines = []
    for entry in loop["failures"][-limit:]:
        counted = "unsuccessful fix round" if entry["counted"] else "not counted as a fix round"
        head = f"failure {entry['n']} ({entry['source']}, {counted}) on {entry['sha']}"
        if not entry["errors"]:
            lines.append(f"{head}: no error was named")
        for error in entry["errors"]:
            lines.append(f"{head}: {label(error['label'])} [fingerprint {error['fingerprint']}]")
    return lines


__all__ = [
    "METHODS",
    "METHOD_TEXT",
    "OUTCOME_ANALYZE",
    "OUTCOME_FIX",
    "OUTCOME_STOP",
    "history_lines",
    "next_method",
    "outcome",
    "owner_granted",
    "record_failure",
]
