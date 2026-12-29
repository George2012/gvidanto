"""When a supplied plan needs no question: every line of it has one certain role.

This is a closed grammar that is checked over the source alone. It does not
ask :mod:`gvidanto.intake` what it recognised, and nothing it does not know
is passed over: one other line anywhere and the plan is not exact, so its
reading is shown to the owner (:mod:`gvidanto.reading`). The lists of words
only say what a label is; they never make another line certain.

A plan is exact when it is, with blank lines anywhere between its parts, one
title line (``# ...``, may be absent) and then either

* two or more phases of one form (headings of one level, items with one sign,
  bold lines or plain lines), "Phase 1: Title" to "Phase n: Title" without a
  gap, with one stage word, each with at most one label of criteria: on the
  line of the title ("Phase 1: Soil. Done when: a"), on a line of its own, or
  with a flat list of one sign below it; or
* one table with nothing but the number, the title and the criterion of each
  phase, all of them said, numbered without a gap.
"""

from __future__ import annotations

import re

from gvidanto.criterion import CRITERIA, DIGITS, DIRECTION, is_open
from gvidanto.stagewords import STAGE_WORDS, TITLE_HEADERS
from gvidanto.textutil import squeeze

_WORDS = "|".join(sorted(map(re.escape, STAGE_WORDS), key=len, reverse=True))
#: A title that says nothing else: words, and no sign that parts one sentence from another.
_TITLE = r"[^\W_](?:[\w'’&+-]|(?<=\w) (?=[\w&]))*"
_PHASE = re.compile(rf"(?i:(?P<word>{_WORDS}))\s?(?P<number>[0-9]{{1,3}})\s?[:：]\s(?P<title>{_TITLE})(?P<rest>.*)$")
_LABEL = rf"(?:{CRITERIA.pattern})(?i: criteria)?"
#: ". Done when: a", " - Done when: a", " (Done when: a)" directly behind a title.
_BEHIND = re.compile(rf"(?:[.;,]|\s[-–—])\s(?P<label>{_LABEL})\s?[:：]\s(?P<said>\S.*)$|\s\((?P<inner>{_LABEL})\s?[:：]\s(?P<within>[^()]+)\)$")
_OWN = re.compile(rf"(?P<bold>\*\*)?(?P<label>{_LABEL})\s?(?:[:：](?(bold)\*\*)|(?(bold)\*\*[:：]))(?:\s(?P<said>\S.*))?$")
_HEADED = re.compile(rf"(?P<signs>#{{2,6}})\s(?P<label>{_LABEL})[:：]?$")
_ITEM = re.compile(r"(?P<indent> *)(?P<sign>[-*+]|[0-9]{1,3}[.)]) (?:\[[ xX]\] )?(?P<said>\S.*)$")
_RULE = re.compile(r"\|?(?:\s*:?-{3,}:?\s*\|)*\s*:?-{3,}:?\s*\|?$")
_NUMBERS = frozenset({"#", "№", "no", "no.", "nr", "nr.", "n"})


def _open(said: str) -> bool:
    return is_open(said) or not any(sign.isalnum() for sign in said)


def exact(text: str) -> list[tuple[str, list[str]]] | None:
    """The phases of a plan in which every line has a certain role, each with its title and its criteria; else ``None``."""
    text = DIRECTION.sub("", text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")).translate(DIGITS)
    lines = [line.rstrip() for line in text.split("\n")]
    if any("\t" in line for line in lines):
        return None
    lines = [line for line in lines if line]
    if lines and re.match(r"# \S", lines[0]) and _PHASE.match(lines[0][2:]) is None:
        lines = lines[1:]
    return _table(lines) if lines and "|" in lines[0] else _phases(lines)


def _phases(lines: list[str]) -> list[tuple[str, list[str]]] | None:
    found: list[tuple[str, list[str]]] = []
    form: tuple[str, str] | None = None  # the signs in front of a phase, and its word
    label = ""  # the criteria of the phase: "" for none so far, "list" while its items may follow, "done"
    flat: tuple[int, str] | None = None  # the indent and the sign of these items
    for line in lines:
        lead, said = _lead(line)
        bold = said.startswith("**") and said.endswith("**") and len(said) > 4 and "**" not in said[2:-2]
        match = _PHASE.match(said[2:-2] if bold else said)
        if match is not None and (form is None or form[0] == lead + "**" * bold):
            kind = (lead + "**" * bold, match["word"].casefold())
            if form not in (None, kind) or int(match["number"]) != len(found) + 1 or label == "list" and flat is None:
                return None
            form, flat, criteria = kind, None, []
            label = ""
            if match["rest"]:
                behind = _BEHIND.match(match["rest"])
                criterion = (behind["said"] or behind["within"]) if behind is not None else ""
                if _open(criterion):
                    return None
                criteria, label = [squeeze(criterion)], "done"
            if _open(match["title"]):
                return None
            found.append((squeeze(match["title"]), criteria))
            continue
        if form is None:
            return None
        inside = form[0].strip("*").strip() in ("-", "*", "+", "1.", "1)")
        indent = len(line) - len(line.lstrip(" "))
        if (indent < 2 if inside else indent and label != "list"):
            return None
        own, headed, item = _OWN.match(line.strip()), _HEADED.match(line), _ITEM.match(line)
        if label == "" and own is not None:
            if own["said"] is not None and _open(own["said"]):
                return None
            label = "done" if own["said"] is not None else "list"
            found[-1][1].extend([squeeze(own["said"])] if own["said"] is not None else [])
        elif label == "" and headed is not None and form[0].startswith("#") and len(headed["signs"]) > len(form[0].strip()):
            label = "list"
        elif label == "list" and item is not None:
            sign = (indent, item["sign"][-1])
            if flat not in (None, sign) or _open(item["said"]) or _PHASE.match(item["said"].strip("*_ ")) or (
                    CRITERIA.search(item["said"])):
                return None  # an item that names a phase or a criterion of its own may be more than a criterion
            flat = sign
            found[-1][1].append(squeeze(item["said"]))
        else:
            return None
    return found if len(found) >= 2 and not (label == "list" and flat is None) else None


def _lead(line: str) -> tuple[str, str]:
    """What stands in front of a phase: "## ", "- ", "1. " (every number is written as 1) or nothing."""
    heading = re.match(r"(#{1,6} )(\S.*)$", line)
    if heading is not None:
        return heading[1], heading[2]
    item = _ITEM.match(line)
    if item is not None and not item["indent"]:
        return ("1" + item["sign"][-1] if item["sign"][0].isdigit() else item["sign"]) + " ", item["said"]
    return "", line


def _table(lines: list[str]) -> list[tuple[str, list[str]]] | None:
    if len(lines) < 4 or not _RULE.match(lines[1]) or any(
        "\\" in line or not line.startswith("|") or not line.endswith("|") for line in lines
    ):
        return None
    head, _, *rows = [[squeeze(cell) for cell in line[1:-1].split("|")] for line in lines]
    names = [cell.casefold() for cell in head]
    count = next((place for place, name in enumerate(names) if name in _NUMBERS), None)
    stage = next((place for place, name in enumerate(names) if name in STAGE_WORDS), None)
    title = next((place for place, name in enumerate(names) if name in TITLE_HEADERS), None)
    judged = next((place for place, name in enumerate(names) if re.fullmatch(_LABEL, name)), None)
    number = count if count is not None else stage
    title = title if title is not None else stage
    if None in (number, title, judged, stage) or len(head) != len({number, title, judged, stage}) or judged in (number, title):
        return None
    found = []
    for place, row in enumerate(rows, start=1):
        if len(row) != len(head) or any(_open(cell) for cell in row):
            return None
        assert number is not None and title is not None and judged is not None
        name = row[title]
        if number == title:
            marked = _PHASE.fullmatch(name)
            if marked is None or marked["rest"] or int(marked["number"]) != place:
                return None
            name = marked["title"]
        elif not re.fullmatch(rf"(?:(?i:{_WORDS})\s)?{place}", row[number]):
            return None
        if not re.fullmatch(_TITLE, name):
            return None
        found.append((name, [row[judged]]))
    return found if len(found) >= 2 else None


__all__ = ["exact"]
