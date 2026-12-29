"""How a supplied plan was read, shown whole: what the owner confirms or corrects before anything is planned.

A plan that is not exact (:mod:`gvidanto.exactplan`) is acted on only after
the owner confirmed its reading. This module does not decide what a phase is.
It goes over the source line by line and sorts out what the reading gives
back: the title of a phase, one of its criteria, the label of criteria.
Everything else is a unit that the question names with its line, or counts
with its range of lines, so nothing :mod:`gvidanto.intake` failed to
recognise is silent. What it recognised only says which units are marked
"maybe a phase" and so what is recommended.

A correction names lines. A line that becomes a phase takes its block along,
up to the next line of the same or a higher level, with the criteria that
stand in it; a phase that becomes text goes to the phase before it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable

from gvidanto import intake
from gvidanto.criterion import CRITERIA, DIGITS
from gvidanto.exactplan import exact
from gvidanto.stagewords import CRITERIA_WORDS, SECTIONS
from gvidanto.textutil import quoted_names, redact, squeeze

#: The units of one phase, and of the text outside the phases, that are named one by one.
SHOWN = 12
#: The criteria of one phase that are shown one by one, and the signs of each; of a unit its first signs.
CRITERIA_SHOWN = 40
CRITERION_WIDTH = 2000
UNIT_WIDTH = 100
#: The parts an entry of the check of the plan numbers.
PARTS = 60
TEXT_LIMIT = 20_000
#: Words of a plain line that may be a name.
NAME_WORDS = 8

_HEADING = re.compile(r"\s{0,3}(#{1,6})(?=\s|$)|\s*<h([1-6])\b", re.IGNORECASE)
_ITEM = re.compile(r"(?P<indent>\s*)(?:[-*+•–—]|(?:\d{1,3}|[^\W\d_])[.)])\s+\S")
_UNDER = re.compile(r"\s{0,3}(=+|-{2,})\s*$")
_BOLD_LINE = re.compile(r"(\*\*|__)[^*_]+\1[:：]?$|([*_])[^*_]+\2$")
_BOLD_LEAD = re.compile(r"(?:\*\*|__)\S")


def _bare(text: str) -> str:
    """The letters and digits of a text: what two ways to write the same share."""
    return "".join(sign for sign in unicodedata.normalize("NFC", text).casefold() if sign.isalnum())


_LABELS = frozenset(map(_bare, CRITERIA_WORDS)) | {
    f"{word}criteria" for word in ("acceptance", "exit", "success", "entry", "completion")} | {"验收标准", "驗收標準"}


@dataclass
class Row:
    """A line of the source as this module sees it."""

    number: int
    raw: str
    kind: str  # "blank", "code", "heading", "item", "table" or "text"
    level: int = 0  # of a heading; the indent of every other line

    @property
    def words(self) -> str:
        return squeeze(re.sub(r"<[^<>]*>", " ", self.raw))

    @property
    def shape(self) -> tuple[str, int]:
        """What two lines of one form have in common."""
        text = self.words
        lead = "whole" if _BOLD_LINE.match(text) else "lead" if _BOLD_LEAD.match(text) else "plain"
        return f"{self.kind} {lead}" if self.kind == "text" else self.kind, self.level


@dataclass
class Part:
    """A phase of a reading, with the lines it holds."""

    id: str
    label: str
    title: str
    line: int
    criteria: list[tuple[str, int]] = field(default_factory=list)
    lines: set[int] = field(default_factory=set)
    text: str | None = None  # what the module that recognised it says about it, as long as nothing in it changed


@dataclass
class Unit:
    """Something in the source that is neither a title nor a criterion: its first line, the last one and its first words."""

    line: int
    last: int
    text: str
    count: int = 1


class Correction(ValueError):
    """The answer names a line that cannot become what it says; the message says what to do."""


def rows(text: str) -> list[Row]:
    """The lines of a source. A block of code that is never closed is none."""
    raws = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    found: list[Row] = []
    fence = ""
    for number, raw in enumerate(raws, start=1):
        sign = raw.strip()[:3]
        indent = len(raw.expandtabs(4)) - len(raw.expandtabs(4).lstrip())
        if fence:
            found.append(Row(number, raw, "code", indent))
            fence = "" if sign == fence and not raw.strip().strip(fence[0]) else fence
            continue
        if sign in ("```", "~~~") and any(later.strip().startswith(sign) for later in raws[number:]):
            fence = sign
            found.append(Row(number, raw, "code", indent))
            continue
        text = re.sub(r"^\s*(?:> ?)+", "", raw)
        heading, item = _HEADING.match(text), _ITEM.match(text)
        if not raw.strip():
            row = Row(number, raw, "blank")
        elif heading is not None:
            row = Row(number, raw, "heading", len(heading.group(1) or "") or int(heading.group(2)))
        elif "|" in raw and (raw.strip().startswith("|") or found and found[-1].kind == "table"
                             or number < len(raws) and re.fullmatch(r"[\s:|-]*-[\s:|-]*\|[\s:|-]*", raws[number])):
            row = Row(number, raw, "table")
        elif item is not None:
            row = Row(number, raw, "item", indent)
        else:
            row = Row(number, raw, "text", indent)
            if number < len(raws) and _UNDER.match(raws[number]) and (not found or found[-1].kind != "text"):
                row.kind, row.level = "heading", 1 if raws[number].strip()[0] == "=" else 2
        found.append(row)
    return found


# -- what the reading gives back ----------------------------------------------------


def _left(lines: list[Row], parts: list[Part]) -> dict[int, str]:
    """The lines that say more than the reading gives back, each with what is left of it (``_bare``)."""
    left = {row.number: _bare(row.words) for row in lines if row.kind != "blank"}
    for number in [number for number, text in left.items() if text in _LABELS]:
        left[number] = ""
    for part in parts:
        for text, line in part.criteria:
            rest = _bare(text)
            for number in range(line, len(lines) + 1):
                said = left.get(number, "")
                if not said:
                    if number == line:
                        break
                    continue
                if rest in said:
                    head, _, tail = said.rpartition(rest)  # it stands behind the title and its label
                    left[number], rest = head + tail, ""
                    break
                size = next((size for size in range(min(len(said), len(rest)), 0, -1) if rest.startswith(said[-size:])), 0)
                if number > line and size < len(said) or not size:
                    break  # the criterion does not go on here
                left[number], rest = said[:-size], rest[size:]
        said = left.get(part.line, "")
        whole, title, label = f"{_bare(part.label)}{_bare(part.title)}", _bare(part.title), _bare(part.label)
        for known in [whole] if whole in said else [title, label]:
            said = said.replace(known, "", 1) if known else said
        left[part.line] = said
    known_lines = {line for part in parts for line in (part.line, *(at for _, at in part.criteria))}
    for number, text in left.items():
        # What stands around a criterion on its line: its label, and the number of an item.
        plain = re.sub(r"^\d{1,3}", "", text)
        if number in known_lines and (plain in _LABELS or plain in ("", "x")):
            left[number] = ""
    heads = {row.number for row in lines if row.kind == "table"}
    for part in parts:  # the head of the table a phase stands in
        number = part.line - 1
        if part.line in heads:
            while number in heads:
                number -= 1
            if number + 1 != part.line and not _bare(lines[number + 1].raw):
                left[number + 1] = ""
    return {number: text for number, text in left.items() if text}


def _units(lines: list[Row], left: dict[int, str], holds: Iterable[int], marked: Iterable[int]) -> list[Unit]:
    """The units among some lines. What is nested below one, or goes on with it, is counted with it."""
    mine, apart = set(holds), set(marked)
    found: list[Unit] = []
    parent: Row | None = None  # the item or the paragraph the next lines may belong to
    before: Row | None = None
    for row in lines:
        if row.number not in mine or row.number not in left:
            if row.number in mine and row.kind == "blank" and parent is not None and parent.kind != "item":
                parent = None
            before = row
            continue
        goes_on = parent is not None and row.number not in apart and (
            row.kind != "heading" and row.kind != "table" and parent.kind == "item" and row.level > parent.level
            or row.kind == parent.kind in ("code", "table") and found and found[-1].last >= row.number - 2
            and before is not None and before.kind == row.kind
            or row.kind == parent.kind == "text" and before is not None and before.number == row.number - 1
            and len(before.raw) > 60 and not _BOLD_LEAD.match(row.words))
        if goes_on and found:
            found[-1].last, found[-1].count = row.number, found[-1].count + 1
        else:
            found.append(Unit(row.number, row.number, row.words))
            parent = row
        before = row
    return found


def _rows_beside(lines: list[Row], parts: list[Part]) -> set[int]:
    """The rows of the tables phases stand in: each is a unit of its own."""
    starts = {part.line for part in parts}
    found: set[int] = set()
    table: list[int] = []
    for row in [*lines, Row(0, "", "blank")]:
        if row.kind == "table":
            table.append(row.number)
            continue
        if starts & set(table):
            found.update(table)
        table = []
    return found


@dataclass
class Reading:
    """The phases of a source, and which of its other lines may be one."""

    lines: list[Row]
    parts: list[Part]
    marked: dict[int, intake.Stage | None]
    notes: list[str]  # numbers of phases that are missing
    kept: list[dict[str, Any]]  # the entries of the module that recognised it, for a reading nobody changed
    changed: bool = False

    def units(self) -> tuple[list[tuple[Part, list[Unit]]], list[Unit]]:
        """The units of every phase, and the ones outside."""
        left = _left(self.lines, self.parts)
        held: set[int] = set()
        inside = []
        apart = {*self.marked, *_rows_beside(self.lines, self.parts)}
        for part in self.parts:
            inside.append((part, _units(self.lines, left, part.lines - held, apart)))
            held |= part.lines
        return inside, _units(self.lines, left, {row.number for row in self.lines} - held, apart)

    # -- corrections ----------------------------------------------------------------

    def correct(self, phases: Iterable[int], texts: Iterable[int], text: str) -> None:
        """Make text of phases, then phases of lines. ``text`` is the source."""
        for number in sorted(texts):
            row = self.row(number)
            place = next((place for place, part in enumerate(self.parts) if part.line == number), None)
            self.marked.pop(number, None)
            if place is None:
                continue
            gone, self.changed = self.parts.pop(place), True
            into = None if row.kind == "table" or not place else self.parts[place - 1]
            if into is not None:
                into.lines |= gone.lines
                into.criteria += [item for item in gone.criteria if item[0] not in {text for text, _ in into.criteria}]
                into.text = None
            else:
                self.kept += [{"line": line, "kind": "criteria", "stage": None, "text": f"{gone.title or gone.label}: {said}"}
                              for said, line in gone.criteria]
        for number in sorted(phases):
            self._make(number, text)

    def row(self, number: int) -> Row:
        """The line an answer names; one that says nothing cannot be a phase or text."""
        if not 1 <= number <= len(self.lines) or not any(sign.isalnum() for sign in self.lines[number - 1].raw):
            raise Correction(f"line {number} of the plan says nothing; name the line of a unit that the question shows")
        return self.lines[number - 1]

    def _make(self, number: int, text: str) -> None:
        row = self.row(number)
        if any(part.line == number for part in self.parts):
            raise Correction(f"line {number} is the title of a phase already")
        last = self._end(row)
        known = self.marked.pop(number, None)
        name, criteria = intake.criteria_between(text, number, last)
        label = known.label if known is not None else name
        title = known.title if known is not None else name
        block = set(range(number, last + 1))
        moved: list[tuple[str, int]] = []
        for part in self.parts:
            if part.lines & block:
                part.text = None
            stay = []
            for said, line in part.criteria:
                if line in block:
                    moved.append((said, line))
                    continue
                cut = said.find(squeeze(row.raw)) if line < number else -1
                stay.append((said[:cut].rstrip(), line) if cut > 0 else (said, line))  # the line was read as more of it
            part.criteria = stay
            part.lines -= block
        found = [*criteria, *(item for item in moved if item[0] not in {said for said, _ in criteria})]
        ids = {part.id.casefold() for part in self.parts}
        made = known.id if known is not None and known.id else intake._name_id(name) or f"L{number}"
        made = made if made.casefold() not in ids else f"L{number}"
        self.parts.append(Part(made, label or f"line {number}", title, number, sorted(found, key=lambda item: item[1]), block))
        self.parts.sort(key=lambda part: part.line)
        self.kept = [item for item in self.kept if item["line"] not in block]
        self.changed = True

    def _end(self, row: Row) -> int:
        """The last line of the block of a line: up to the next one of its level, or up to the next phase."""
        starts = {part.line for part in self.parts} | set(self.marked) - {row.number}
        beside = any(self.lines[part.line - 1].shape == row.shape for part in self.parts)  # it stands beside the phases
        before = row
        for later in self.lines[row.number:]:
            if later.number in starts:
                break
            if later.kind == "blank":
                before = later
                continue
            if later.kind == "heading" and (row.kind != "heading" or later.level <= row.level):
                break
            if row.kind == "table" and (later.kind != "table" or later.raw.strip().strip("|").split("|")[0].strip()):
                break
            if row.kind == later.kind == "item" and later.level <= row.level and not (
                    CRITERIA.match(re.sub(r"^\S+\s+", "", later.words).strip("*_ "))):
                break  # an item "Done when: ..." on the same level is the criterion of the one before it
            if row.kind == "item" and not beside and later.kind in ("text", "table") and later.level <= row.level and (
                    before.kind == "blank"):
                break
            if row.kind == "text" and not beside and later.shape == row.shape and before.kind == "blank" and (
                    _bare(later.words) not in _LABELS and CRITERIA.match(later.words.strip("*_ ")) is None):
                break
            before = later
        else:
            later = Row(len(self.lines) + 1, "", "blank")
        last = later.number - 1
        while last > row.number and self.lines[last - 1].kind == "blank":
            last -= 1
        return last

    # -- what the run keeps ----------------------------------------------------------

    def stages(self) -> list[dict[str, Any]]:
        """The phases as the state keeps them."""
        found = []
        more = {part.id for part, units in self.units()[0] if units}
        for part in self.parts:
            said, whole = part.text, part.text is not None
            if not whole:
                said = "\n".join(self.lines[number - 1].raw.rstrip() for number in sorted(part.lines - {part.line})).strip("\n")
                said = said if part.id in more else ""
            if said and not whole and len(said) > TEXT_LIMIT:
                kept = said[:TEXT_LIMIT].rpartition("\n")[0] or said[:TEXT_LIMIT]
                said = f"{kept}\n[more lines of this phase, up to line {max(part.lines)} of the supplied document, are not shown here]"
            found.append({"id": part.id, "label": part.label, "title": part.title, "criteria": [text for text, _ in part.criteria],
                          "line": part.line, **({"at": [line for _, line in part.criteria]} if part.criteria else {}),
                          **({"text": said} if said else {})})
        return found

    def entries(self) -> list[dict[str, Any]]:
        """What the plan and its check have to answer: every unit, by numbered parts."""
        if not self.changed:
            return intake._numbered(self.kept)
        inside, outside = self.units()
        found = [item for item in self.kept if item["kind"] in ("criteria", "cell")]
        for part, units in inside:
            if units:
                found.append(_entry(f"besides its title and criteria, phase {part.id} says", "besides", part.id, units))
        if outside:
            found.append(_entry("outside the phases the plan says", "outside", None, outside))
        return intake._numbered([{key: value for key, value in item.items() if key != "id"} for item in found])

    # -- the question -----------------------------------------------------------------

    def show(self, note: str = "") -> str:
        """The whole reading for the owner: what may be a phase first, then every phase, then what is outside of them."""
        inside, outside = self.units()
        owner = {number: place for place, part in enumerate(self.parts, start=1) for number in part.lines}
        texts = {unit.line: unit for units in (*(units for _, units in inside), outside) for unit in units}
        said = [f"Your plan was read as {'this phase' if len(self.parts) == 1 else f'these {len(self.parts)} phases'}. Is that right?"]
        if note:
            said.append(note)
        if self.marked:
            said.append("Maybe phases of their own, read as text now:")
            for number, stage in sorted(self.marked.items()):
                where = f"now in phase {owner[number]}" if number in owner else "now in no phase"
                unit = texts.get(number, Unit(number, number, self.lines[number - 1].words))
                below = _below(unit)
                more = "".join(f"; its criterion {_words(text, CRITERION_WIDTH)}" for text in (stage.criteria if stage else [])[:CRITERIA_SHOWN])
                said.append(f"  line {number}: {_words(unit.text)}{more} ({where}){below}")
        said += [f"Note: {item}." for item in self.notes]
        for place, (part, units) in enumerate(inside, start=1):
            name = f"{_words(part.label)}, " if part.label and part.label != part.title else ""
            said.append(f"Phase {place} ({name}line {part.line}): {_words(part.title, CRITERION_WIDTH) if part.title else 'without a name'}")
            said += [f"  criterion (line {line}): {_words(text, CRITERION_WIDTH)}" for text, line in part.criteria[:CRITERIA_SHOWN]]
            if len(part.criteria) > CRITERIA_SHOWN:
                said.append(f"  and {len(part.criteria) - CRITERIA_SHOWN} more criteria, up to line {part.criteria[-1][1]}")
            said += ["  no criterion was read"] if not part.criteria else []
            said += _listed("  text, line", units, self.marked)
        if outside:
            said.append("Outside the phases:")
            said += _listed("  line", outside, self.marked)
        return "\n".join(said)


def _words(text: str, width: int = UNIT_WIDTH) -> str:
    return quoted_names([redact(squeeze(text))], width=width) + (" ..." if len(squeeze(text)) > width else "")


def _below(unit: Unit) -> str:
    return f" and {unit.count - 1} more line{'s' if unit.count > 2 else ''} below it, up to line {unit.last}" if unit.count > 1 else ""


def _listed(head: str, units: list[Unit], marked: Iterable[int]) -> list[str]:
    said = []
    plain = [unit for unit in units if unit.line not in marked]
    for unit in plain[:SHOWN]:
        said.append(f"{head} {unit.line}: {_words(unit.text)}{_below(unit)}")
    if len(plain) > SHOWN:
        rest = plain[SHOWN:]
        said.append(f"  and {len(rest)} more places, lines {rest[0].line} to {rest[-1].last}")
    return said


def _entry(head: str, kind: str, stage: str | None, units: list[Unit]) -> dict[str, Any]:
    quoted = [f"({number}) {unit.text[:300]}" + (f" | and {unit.count - 1} more lines, up to line {unit.last}" if unit.count > 1 else "")
              for number, unit in enumerate(units[:PARTS], start=1)]
    if len(units) > PARTS:
        quoted.append(f"and {len(units) - PARTS} more parts, lines {units[PARTS].line} to {units[-1].last}")
    return {"line": units[0].line, "kind": kind, "stage": stage, "parts": min(len(units), PARTS), "last": units[-1].last,
            "text": f"{head}: " + "; ".join(quoted)}


# -- from what was recognised ---------------------------------------------------------


def _marks(lines: list[Row], parts: list[Part], left: dict[int, str]) -> list[int]:
    """The lines in the form of the phases that are none, whatever they say about criteria: siblings of a phase."""
    stand = {part.line for part in parts}
    shapes = {lines[number - 1].shape for number in stand}
    found = []
    lists: dict[int, int] = {}
    run = 0  # the list each line is in: a heading or a paragraph of its own ends one
    for row in lines:
        if row.kind == "heading" or row.kind == "text" and not row.level and row.number > 1 and (
                lines[row.number - 2].kind == "blank" and CRITERIA.match(row.words.strip("*_ ")) is None):
            run += 1
        lists[row.number] = run
    same = {lists[number] for number in stand}
    for row in lines:
        if row.kind == "item" and lists[row.number] not in same:
            continue
        if row.number in stand or row.number not in left or row.shape not in shapes or row.kind in ("heading", "table", "code"):
            continue
        name = re.sub(r"^(?:[-*+•–—]|(?:\d{1,3}|[^\W\d_])[.)])\s+", "", row.words).strip("*_ ")
        head = re.split(r"[:：.]", name, maxsplit=1)[0].strip("*_ ")
        if head.casefold() in SECTIONS or CRITERIA.match(name) or not head:
            continue
        if row.shape[0] == "text plain" and (len(name.split()) > NAME_WORDS or name[-1:] in ".!?,;"
                                             or row.number > 1 and lines[row.number - 2].kind not in ("blank", "heading")):
            continue
        found.append(row.number)
    return found


def read(text: str, *, file: bool, stages: list[intake.Stage] | None = None, found: intake.Detection | None = None,
         proposed: bool = False) -> Reading:
    """The reading of a source by what :func:`gvidanto.intake.detect` recognises.

    ``proposed``: the text marks no phases for certain, and the reading is the one that takes every unsure place for one.
    """
    if found is None:
        found = intake.detect(text, from_plan_flag=file)
    base = stages if stages is not None else found.alternative if proposed else found.stages
    lines = rows(text)
    parts, taken = [], set[int]()
    order = sorted({stage.line for stage in base})
    for stage in base:
        later = next((line for line in order if line > stage.line), len(lines) + 1)
        held = set(stage.lines) or set(range(stage.line, later))
        at = stage.at if len(stage.at) == len(stage.criteria) else (stage.line,) * len(stage.criteria)
        parts.append(Part(stage.id, stage.label, stage.title, stage.line, list(zip(stage.criteria, at)), held - taken,
                          stage.to_dict().get("text", "")))
        taken |= held
    marked: dict[int, intake.Stage | None] = {}
    starts = {part.line for part in parts}
    if not proposed and found.recommended == "phases":
        named = {stage.line: stage for stage in found.alternative}
        marked = {item["line"]: named.get(item["line"]) for item in found.ambiguous if item["line"] not in starts}
    notes = []
    kept = [*(found.alternative_unread if proposed else found.unread)]
    for peer in found.peers:
        kept += list(peer.unread)
        if peer.stage.label.endswith("which is missing"):
            notes.append(peer.why.partition(",")[0] + ("" if "no line is marked" in peer.why else ", and only the text of the first stands there"))
            seen = squeeze(peer.stage.text or peer.stage.body or "").partition(" | ")[0]
            row = next((row for row in lines if seen and squeeze(row.raw).startswith(seen) and row.number < peer.line), None)
            if peer.recommended == "phase" and row is not None and row.number not in starts:
                marked.setdefault(row.number, None)
        elif peer.recommended == "phase" and peer.line not in starts:
            marked[peer.line] = peer.stage if peer.stage.title and not re.fullmatch(r"L\d+(-x)?", peer.stage.id) else None
    reading = Reading(lines, parts, marked, notes, kept)
    for number in _marks(lines, parts, _left(lines, parts)) if found.recommended == "phases" and not proposed else []:
        marked.setdefault(number, None)
    return reading


def is_exact(text: str, stages: list[intake.Stage]) -> bool:
    """Whether the closed grammar reads the text, and reads the same phases in it."""
    known = exact(text)
    return known is not None and known == [(stage.title, [squeeze(item) for item in stage.criteria]) for stage in stages]


# -- the answer in words ----------------------------------------------------------------

HELP = 'answer with "phase:" or "text:" and the numbers of lines the question shows, for example "phase: 7, 12; text: 9"'
_ORDER = re.compile(r"(?i)\s*(phase|text)s?\s*[:：]\s*(?:lines?\s*)?(\d{1,6}(?:\s*(?:,|and|\s)\s*\d{1,6})*)\s*(?:[;.\n]|$)")


def parse(text: str) -> tuple[list[int], list[int]]:
    """The lines an answer makes phases and the ones it makes text. The form is closed: anything else is refused."""
    text = text.translate(DIGITS)
    found: dict[str, list[int]] = {"phase": [], "text": []}
    place = 0
    while place < len(text) and text[place:].strip():
        match = _ORDER.match(text, place)
        if match is None or match.end() == place:
            raise Correction(f"the answer {_words(text)} is not understood; {HELP}")
        found[match.group(1).casefold()] += [int(number) for number in re.findall(r"\d+", match.group(2))]
        place = match.end()
    if not found["phase"] and not found["text"] or set(found["phase"]) & set(found["text"]):
        raise Correction(f"the answer {_words(text)} names no line, or one line twice; {HELP}")
    return list(dict.fromkeys(found["phase"])), list(dict.fromkeys(found["text"]))


__all__ = ["Correction", "HELP", "Reading", "is_exact", "parse", "read", "rows"]
