"""How a supplied plan was read, shown whole: what the owner confirms or corrects before anything is planned.

Every supplied plan is acted on only after the owner confirmed its reading.
This module does not decide what a phase is. It goes over the source line by
line and sorts out what the reading gives back: the title of a phase, one of
its criteria, the label in front of one. Every other line stands in the
question in its own words, with its number. Nothing is folded or left out,
so nothing :mod:`gvidanto.intake` failed to recognise is silent; a long list
of plain items shares one entry, with every item in it. What was recognised
only says which lines are marked "maybe a phase", and so what is recommended.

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
from gvidanto.criterion import CRITERIA, DIGITS, DIRECTION, split_tail
from gvidanto.stagewords import CRITERIA_WORDS, SECTIONS, STEP_WORDS, WHEN_WORDS
from gvidanto.textutil import one_break, redact, squeeze

#: A longer list of plain items stands in one entry of the question, with all of them in it.
RUN = 12
#: A longer line is cut in its middle, and the signs left out are counted; one that may name a phase never is.
LINE_LIMIT = 2000
#: The parts one entry of the check of the plan numbers; more of them make another entry.
PARTS = 60
TEXT_LIMIT = 20_000
#: Words of a plain line that may be a name.
NAME_WORDS = 8

_HEADING = re.compile(r"\s{0,3}(#{1,6})(?=\s|$)|\s*<h([1-6])\b", re.IGNORECASE)
_ITEM = re.compile(r"(?P<indent>\s*)(?:[-*+•–—]|(?:\d{1,3}|[^\W\d_])[.)])\s+\S")
_UNDER = re.compile(r"\s{0,3}(=+|-{2,})\s*$")
_BOLD_LINE = re.compile(r"(\*\*|__)[^*_]+\1[:：]?$|([*_])[^*_]+\2$")
_BOLD_LEAD = re.compile(r"(?:\*\*|__)\S")


#: "when" as a word of its own, in the languages the module knows, and the words English uses for it beside "done".
_WHEN = re.compile("(?<!\\w)(?i:" + "|".join(sorted(map(re.escape, WHEN_WORDS))) + ")(?!\\w)")
#: A sign that ends a sentence, with more behind it, or a break inside a line.
_FURTHER = re.compile(r"[.!?;。！？；]\s*[*_)\]]*\s+\S|(?<=[。！？；])\S|(?i:<br\s*/?>)|\s\|\s")
_TAIL = re.compile(rf"(?:{CRITERIA.pattern})(?:\s+(?i:criteria))?")
_SIGN = re.compile(r"\s*(?:>\s?)*(?P<sign>\d{1,3}[.)]|[^\W\d_][.)](?=\s)|#{1,6}|[-*+•–—])?\s*(?P<box>\[[ xX]?\])?\s*")


def _bare(text: str) -> str:
    """The letters, digits and pictures of a text: what two ways to write the same share."""
    return "".join(sign for sign in unicodedata.normalize("NFC", text).casefold()
                   if sign.isalnum() or unicodedata.category(sign) in ("So", "Sk") and sign not in "`^")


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
        return squeeze(self.raw)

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
    """Lines of the source that are neither a title nor a criterion, in their own words: one line, or a run of them."""

    line: int
    last: int
    texts: list[str]

    @property
    def text(self) -> str:
        return " | ".join(self.texts)


class Correction(ValueError):
    """The answer names a line that cannot become what it says; the message says what to do."""


def rows(text: str) -> list[Row]:
    """The lines of a source. A block of code that is never closed is none."""
    raws = one_break(text).split("\n")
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


@dataclass
class Given:
    """What a reading gives back of the lines of its source."""

    left: dict[int, str]  # the lines that say more, each with what is left of it (``_bare``)
    signs: dict[int, str]  # the number or the box in front of a title or a criterion: "3.", "[x]"
    names: dict[int, str]  # the label in front of a criterion on its line: "Done when:"
    labels: set[int]  # the lines that are only a label with criteria below it, and the heads of tables of phases


def _given(lines: list[Row], parts: list[Part]) -> Given:
    left = {row.number: _bare(row.raw) for row in lines if row.kind != "blank"}
    signs: dict[int, str] = {}
    judged = {line for part in parts for _, line in part.criteria}
    own = {part.line for part in parts} | judged
    for number in own:
        found = _SIGN.match(lines[number - 1].raw)
        sign = " ".join(filter(None, (found["sign"], found["box"]))) if found is not None else ""
        signs[number] = sign if _bare(sign) else ""
        left[number] = left.get(number, "").removeprefix(_bare(sign))
    for part in parts:
        said = left.get(part.line, "")
        whole, title, label = f"{_bare(part.label)}{_bare(part.title)}", _bare(part.title), _bare(part.label)
        for known in [whole] if said.startswith(whole) else [title] if said.startswith(title) else [label]:
            said = said.removeprefix(known) if known else said
        left[part.line] = said
    for part in parts:
        for text, line in part.criteria:
            rest = _bare(text)
            for number in range(line, len(lines) + 1):
                said = left.get(number, "")
                if not said:
                    if number == line:
                        break
                    continue
                if said.endswith(rest):
                    left[number], rest = said.removesuffix(rest), ""
                    break
                if number == line and rest in said:
                    head, _, tail = said.rpartition(rest)  # a cell between others, or a bracket that goes on behind it
                    left[number], rest = head + tail, ""
                    break
                size = next((size for size in range(min(len(said), len(rest)), 0, -1) if rest.startswith(said[-size:])), 0)
                if number > line and size < len(said) or not size:
                    break  # the criterion does not go on here
                left[number], rest = said[:-size], rest[size:]
    names = {}
    for number in own:
        label = next((found.group(0) for found in _TAIL.finditer(lines[number - 1].raw) if _bare(found.group(0)) == left.get(number)), "")
        if left.get(number) and label:
            left[number] = ""
            names[number] = f"{label}:"
    labels = set()
    for row in lines:  # "Done when:" with a criterion below it before the next line that says something else
        if row.kind == "blank" or left.get(row.number) not in _LABELS:
            continue
        below = next((later.number for later in lines[row.number:] if later.kind != "blank" and _bare(later.raw)), 0)
        if below in judged and below not in {part.line for part in parts}:
            labels.add(row.number)
            left[row.number] = ""
    tables = {row.number for row in lines if row.kind == "table"}
    for part in parts:  # the head of the table a phase stands in, and the same head again
        number = part.line
        while number - 1 in tables:
            number -= 1
        if number != part.line and not _bare(lines[number].raw):
            head = _bare(lines[number - 1].raw)
            while number in tables:
                if left.get(number) == head:
                    left[number] = ""
                    labels.add(number)
                number += 1
    return Given({number: text for number, text in left.items() if text}, signs, names, labels)


def _plain(row: Row) -> bool:
    """Whether an item says nothing that may be more than a task: no bold, no heading, no criterion, no stage."""
    return row.kind == "item" and not re.search(r"\*\*|__|<|#", row.raw) and not _WHEN.search(row.raw) and not (
        CRITERIA.search(row.raw) or numbered(row.raw) or len(row.raw) > LINE_LIMIT)


def _units(lines: list[Row], left: dict[int, str], holds: Iterable[int], marked: Iterable[int]) -> list[Unit]:
    """The lines among some that say more than the reading gives back. A long list of plain items is one of them."""
    mine, apart = set(holds) & set(left), set(marked)
    found: list[Unit] = []
    place = 0
    while place < len(lines):
        row = lines[place]
        if row.number not in mine:
            place += 1
            continue
        end = place
        sign = _SIGN.match(row.raw)
        while end < len(lines) and lines[end].number in mine and lines[end].number not in apart and _plain(lines[end]) and (
                lines[end].level == row.level and (other := _SIGN.match(lines[end].raw)) is not None and sign is not None
                and (other["sign"] or "")[-1:] == (sign["sign"] or "")[-1:]):
            end += 1
        end = end if end - place > RUN else place + 1
        found.append(Unit(row.number, lines[end - 1].number, [squeeze(item.raw) for item in lines[place:end]]))
        place = end
    return found


def numbered(text: str) -> bool:
    """Whether a line names a stage by a word and a number, or by a letter and a number ("P1", "M2")."""
    text = unformatted(text).translate(DIGITS)
    return intake._WORD_AND_NUMBER.search(text) is not None or re.search(r"(?<!\w)[PM][0-9]{1,2}(?!\w)", text) is not None


def unformatted(text: str) -> str:
    """The words of a line without the signs that hide how it begins: a quotation, an item, a box, a tag, a link, bold."""
    text = "".join(sign for sign in text if unicodedata.category(sign) != "Cf")
    text = re.sub(r"\[([^\[\]]*)\]\([^()\s]*\)", r"\1", re.sub(r"</?[A-Za-z][^<>]*>", " ", text))
    found = _SIGN.match(text)
    return squeeze(re.sub(r"\*\*|__|~~|`", "", text[found.end():] if found is not None else text)).lstrip("([ ")


def holds_more(text: str) -> bool:
    """Whether a title or a criterion may hold more than one: a numbered stage, a second "done when", another sentence."""
    return numbered(text) or CRITERIA.search(text) is not None or _WHEN.search(text) is not None or _FURTHER.search(text) is not None


@dataclass
class Reading:
    """The phases of a source, and which of its other lines may be one."""

    lines: list[Row]
    parts: list[Part]
    marked: dict[int, intake.Stage | None]
    notes: list[str]  # numbers of phases that are missing
    kept: list[dict[str, Any]]  # what the plan itself has to answer: lines among the criteria that are none, open cells
    source: str = ""
    group: list[int] = field(default_factory=list)  # where nothing was recognised: the lines of one form
    sections: set[int] = field(default_factory=set)  # marked only as headings beside the ones of the phases

    def units(self, given: Given | None = None) -> tuple[list[tuple[Part, list[Unit]]], list[Unit]]:
        """The lines of every phase that are neither title nor criterion, and the ones outside."""
        left = (given or _given(self.lines, self.parts)).left
        held: set[int] = set()
        inside = []
        for part in self.parts:
            inside.append((part, _units(self.lines, left, part.lines - held, self.marked)))
            held |= part.lines
        return inside, _units(self.lines, left, {row.number for row in self.lines} - held, self.marked)

    def judged(self, number: int) -> bool:
        """Whether a marked line has a criterion of its own, or says "when" of something."""
        stage = self.marked.get(number)
        return stage is not None and bool(stage.criteria) or _WHEN.search(self.lines[number - 1].raw) is not None or bool(
            intake.criteria_between(self.source, number, self._end(self.lines[number - 1]))[1]) or any(
                _WHEN.search(row.raw) for row in self.lines[number:self._end(self.lines[number - 1])])

    def offered(self) -> list[int]:
        """The lines ``split`` makes phases: the marked ones with a criterion of their own; without any such line all
        marked ones, as long as they are no more than the phases that were read. More of them are most likely tasks."""
        if not self.parts:
            return self.group
        strong = [number for number in sorted(self.marked) if self.judged(number)]
        return strong or (sorted(self.marked) if len(self.marked) <= len(self.parts) else [])

    def doubtful(self) -> bool:
        """Whether a title or a criterion may hold more than one phase or criterion."""
        return any(holds_more(text) for part in self.parts for text in (part.title, *(text for text, _ in part.criteria)))

    def above(self, given: Given) -> dict[int, int]:
        """For the line of a criterion the nearest line above it, or itself, that reads like a name and is not the title."""
        found = {}
        for part in self.parts:
            for _, line in part.criteria:
                if line == part.line:
                    continue
                own = self.lines[line - 1]
                for number in range(line, part.line, -1):
                    row = self.lines[number - 1]
                    if number not in given.left or number not in part.lines:
                        continue
                    if number == line or row.kind == "heading" or row.kind == "text" and (
                        _BOLD_LEAD.match(row.words) or _BOLD_LINE.match(row.words)
                        or len(row.words.split()) <= NAME_WORDS and row.words[-1:] not in ".!?,;"
                    ) or row.kind == "item" and row.level < own.level:
                        found[line] = number
                        break
        return found

    # -- corrections ----------------------------------------------------------------

    def correct(self, phases: Iterable[int], texts: Iterable[int], text: str) -> None:
        """Make text of phases, then phases of lines. ``text`` is the source."""
        for number in sorted(texts):
            row = self.row(number)
            place = next((place for place, part in enumerate(self.parts) if part.line == number), None)
            self.marked.pop(number, None)
            if place is None:
                continue
            gone = self.parts.pop(place)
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
        plain = intake._marks(unformatted(row.raw), strong=True, named=True) if known is None else None
        short = intake._bare_marker(unformatted(row.raw)) if known is None and plain is None else None
        label = known.label if known is not None else plain[0][2] if plain is not None else short[1] if short is not None else name
        title = known.title if known is not None else name
        if plain is not None or short is not None:
            title = plain[0][3] if plain is not None else short[2] if short is not None else ""
            found_tail = split_tail(title, item=True)
            title = found_tail.head if found_tail is not None else title
        given_id = plain[0][1] if plain is not None else short[0] if short is not None else ""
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
        made = known.id if known is not None and known.id else given_id or intake._name_id(name) or f"L{number}"
        made = made if made.casefold() not in ids else f"L{number}"
        self.parts.append(Part(made, label or f"line {number}", title, number, sorted(found, key=lambda item: item[1]), block))
        self.parts.sort(key=lambda part: part.line)
        before = max((part.line for part in self.parts if part.line < number), default=0)
        after = min((part.line for part in self.parts if part.line > number), default=0)
        self.kept = [item for item in self.kept if item["line"] not in block and not (
            item["kind"] == "section" and before and item["line"] == after)]  # the missing number stands there now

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
        """What the check of the plan has to answer: every line the question showed as text, by numbered parts; and
        what the plan has to answer itself."""
        inside, outside = self.units()
        found = list(self.kept)
        for part, units in inside:
            found += _entries(f"besides its title and criteria, phase {part.id} says", "besides", part.id, units)
        found += _entries("outside the phases the plan says", "outside", None, outside)
        return intake._numbered([{key: value for key, value in item.items() if key != "id"} for item in found])

    # -- the question -----------------------------------------------------------------

    def show(self, note: str = "") -> str:
        """The whole reading for the owner: what may be a phase first, then every phase, then what is outside of them."""
        given = _given(self.lines, self.parts)
        inside, outside = self.units(given)
        names = self.above(given)
        owner = {number: place for place, part in enumerate(self.parts, start=1) for number in part.lines}
        said = [f"Your plan was read as {'this phase' if len(self.parts) == 1 else f'these {len(self.parts)} phases'}. Is that right?"
                if self.parts else "No phase was recognised in your text. Is it a plan with phases? Its lines are below."]
        if note:
            said.append(note)
        if self.marked and self.parts:
            said.append("Maybe phases of their own, read as text now:")
            strong = {number: self.judged(number) for number in self.marked}
            for number, stage in sorted(self.marked.items(), key=lambda item: (not strong[item[0]], item[0])):
                where = f"now in phase {owner[number]}" if number in owner else "now in no phase"
                more = "".join(f"; its criterion {quoted(text)}" for text in (stage.criteria if stage else []))
                said.append(f"  line {number}: {quoted(self.lines[number - 1].raw)}{more} ({where})")
        said += [f"Note: {item}." for item in self.notes]
        for place, (part, units) in enumerate(inside, start=1):
            sign = given.signs.get(part.line, "")
            name = (f"{quoted(part.label)}, " if part.label and part.label != part.title else "") + f"line {part.line}" + (
                f", item {sign}" if sign else "")
            said.append(f"Phase {place} ({name}): {quoted(part.title) if part.title else 'without a name'}"
                        + (f" <- {MORE}" if holds_more(part.title) else ""))
            lines: list[tuple[int, int, str]] = []
            for text, line in part.criteria:
                before = " ".join(filter(None, ("" if line == part.line else given.signs.get(line), given.names.get(line))))
                above = names.get(line)
                stands = "" if above is None else f"  <- in line {line} beside a name of its own" if above == line else (
                    f"  <- stands below {quoted(self.lines[above - 1].raw)}, line {above}")
                lines.append((line, 1, f"  criterion (line {line}): {before + ' ' if before else ''}{quoted(text)}{stands}"
                              + (f" <- {MORE}" if holds_more(text) else "")))
            lines += [(number, 0, f"  label, line {number}: {quoted(self.lines[number - 1].raw)}") for number in given.labels & part.lines]
            lines += [(unit.line, 0, _listed("  text, ", unit, self.marked)) for unit in units]
            said += [text for _, _, text in sorted(lines, key=lambda item: item[:2])]
            said += ["  no criterion was read"] if not part.criteria else []
        if outside:
            said += ["Outside the phases:"] if self.parts else []
            said += [_listed("  ", unit, self.marked) for unit in outside]
        apart = given.labels - {number for part in self.parts for number in part.lines}
        said += [f"  label, line {number}: {quoted(self.lines[number - 1].raw)}" for number in sorted(apart)]
        return "\n".join(said + self._missing("\n".join(said)))

    def _missing(self, said: str) -> list[str]:
        """The lines with a word the question does not have so far. None is expected; one that is there is shown."""
        words = set(_WORD.findall(said.casefold()))
        return [f"  also in line {row.number}: {quoted(row.raw)}" for row in self.lines
                if not words.issuperset(_WORD.findall(redact(row.raw).casefold())) and len(row.raw) <= LINE_LIMIT]


#: What is said of a title or a criterion that may be several.
MORE = "may hold more than one"
_WORD = re.compile(r"[^\W_]+")


def quoted(text: str) -> str:
    """Words of the source, whole and as they stand, between quotation marks they cannot close."""
    text = squeeze(redact(text))
    return '"' + "".join("'" if sign == '"' else "?" if unicodedata.category(sign) == "Cc" else sign
                         for sign in DIRECTION.sub("", text)) + '"'


def _listed(head: str, unit: Unit, marked: Iterable[int]) -> str:
    """One line of the question for a line of the source, or for a long list of plain items with all of them in it."""
    if unit.line != unit.last:
        return f"{head}lines {unit.line} to {unit.last}, {len(unit.texts)} items: " + " ".join(map(quoted, unit.texts))
    text = unit.texts[0]
    if len(text) > LINE_LIMIT and not numbered(text) and not _WHEN.search(text) and not CRITERIA.search(text):
        gone = len(text) - 1200
        return f"{head}line {unit.line}: {quoted(text[:900])} ... {gone} characters are left out here ... {quoted(text[-300:])}"
    return f"{head}line {unit.line}{' (maybe a phase)' if unit.line in marked else ''}: {quoted(text)}"


def _entries(head: str, kind: str, stage: str | None, units: list[Unit]) -> list[dict[str, Any]]:
    found = []
    for place in range(0, len(units), PARTS):
        some = units[place:place + PARTS]
        more = " further" if place else ""
        found.append({"line": some[0].line, "kind": kind, "stage": stage, "parts": len(some), "last": some[-1].last,
                      "text": f"{head}{more}: " + "; ".join(f"({number}) {unit.text}" for number, unit in enumerate(some, start=1))})
    return found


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
        if row.number in stand or row.number not in left or row.words.startswith("</") or row.shape not in shapes or row.kind in ("heading", "table", "code"):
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


def read(text: str, *, file: bool, found: intake.Detection | None = None, proposed: bool = False) -> Reading:
    """The reading of a source by what :func:`gvidanto.intake.detect` recognises.

    ``proposed``: the text marks no phases for certain, and the reading is the one that takes every unsure place for one.
    """
    if found is None:
        found = intake.detect(text, from_plan_flag=file)
    base = found.alternative if proposed else found.stages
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
    kept = [item for item in (found.alternative_unread if proposed else found.unread) if item["kind"] in ("criteria", "cell")]
    for peer in found.peers:
        missing = peer.stage.label.endswith("which is missing")
        kept += [item for item in peer.unread if missing or item["kind"] in ("criteria", "cell")]
        if missing:
            notes.append(peer.why.partition(",")[0] + ("" if "no line is marked" in peer.why else ", and only the text of the first stands there"))
            seen = squeeze(peer.stage.text or peer.stage.body or "").partition(" | ")[0]
            row = next((row for row in lines if seen and squeeze(row.raw).startswith(seen) and row.number < peer.line), None)
            if peer.recommended == "phase" and row is not None and row.number not in starts:
                marked.setdefault(row.number, None)
        elif peer.recommended == "phase" and peer.line not in starts:
            marked[peer.line] = peer.stage if peer.stage.title and not re.fullmatch(r"L\d+(-x)?", peer.stage.id) else None
    made = Reading(lines, parts, marked, notes, kept, text)
    if not parts:
        made.group = _group(made)
        return made
    given = _given(lines, parts)
    if found.recommended == "phases" and not proposed:
        for number in _marks(lines, parts, given.left):
            marked.setdefault(number, None)
    known = {part.id for part in parts}
    families = {mark[0][0] for part in parts if (mark := intake._marks(unformatted(lines[part.line - 1].raw), strong=True, named=True))}
    for number in given.left:  # "Phase 4: Market" in a comment or in a block of code, whatever it stands in
        mark = intake._marks(unformatted(lines[number - 1].raw), strong=True, named=False)
        if not proposed and number not in starts and mark is not None and mark[0][0] in families and mark[0][1] not in known | {""} and (
                "." not in mark[0][1] or mark[0][1].partition(".")[0] not in known):
            marked.setdefault(number, None)
    for line, number in made.above(given).items():  # a name with a criterion below it that is not the title of the phase
        row = lines[number - 1]
        bold = re.match(r"(\*\*|__)(.+?)\1(.*)$", row.words)
        if bold is not None and bold[3].strip(" :") and bold[2].endswith((":", "：")) or bold is not None and bold[3].startswith(":") and (
                bold[3].strip(" :")):
            continue  # "**Goal:** grow." says something of the phase it stands in
        name = (bold[2] if bold is not None else row.words).strip("#*_: ")
        if number != line and row.kind in ("heading", "text") and name.casefold() not in SECTIONS and (
                CRITERIA.match(name) is None and _WHEN.search(name) is None):
            below = next((later.number for later in lines[number:] if later.kind != "blank"), 0)
            start = max((part.line for part in parts if part.line < number), default=0)
            if row.kind == "heading" and any(  # a group of the criteria below "### Acceptance criteria"
                    other.kind == "heading" and other.level < row.level and CRITERIA.match(other.words.strip("#*_ "))
                    for other in lines[start:number - 1]) or row.words.startswith(">"):
                continue
            told = below == line and given.names.get(line) or below in given.labels
            if row.kind == "heading" or _BOLD_LINE.match(row.words) and not row.words.rstrip("*_").endswith((":", "：")) or told:
                marked.setdefault(number, None)
    for number in _say_when(made, given):
        marked.setdefault(number, None)
    levels = {lines[number - 1].level for number in starts if lines[number - 1].kind == "heading"}
    for row in lines[min(starts):]:  # "## Harvest" beside "## Phase 2: Planting": a sibling, or a section nobody knows
        if row.kind == "heading" and row.level in levels and row.number not in starts | set(marked) and row.number in given.left:
            name = row.words.strip("#*_: ")
            if name and not intake.is_usual_section(name) and CRITERIA.match(name) is None:
                marked[row.number] = None
                made.sections.add(row.number)
    return made


def _say_when(made: Reading, given: Given) -> list[int]:
    """The lines of a phase that has a criterion of its own already, which name something and say "when" of it as well:
    "**Harvest.** Finished when it is in", or "Harvest" with such a line below it. Where every item says its own criterion
    and the phase none, the items are its tasks."""
    lines, found = made.lines, []
    judged = {line: part.line for part in made.parts for _, line in part.criteria if line not in given.left}
    owner = {number: part.line for part in made.parts for number in part.lines}
    text = False  # below a heading such as "Risks", in no phase
    for row in lines:
        number = row.number
        if row.kind == "heading":
            text = unformatted(row.raw).strip("#*_: ").casefold() in SECTIONS
        if text and number not in owner:
            continue
        if number not in given.left or row.kind not in ("text", "heading", "item") or row.level and row.kind == "text" or not any(
                owner.get(number) in (None, start) and line != number for line, start in judged.items()):
            continue
        words = unformatted(row.raw).strip("#*_ ")
        name = re.split(r"[.:;,：。；，]|\*\*|\s[-–—]\s", words, maxsplit=1)[0]
        if not name or len(name.split()) > NAME_WORDS or name[:1].islower() or name.strip("*_ ").casefold() in SECTIONS or CRITERIA.match(words):
            continue
        behind = _WHEN.search(words[len(name):])
        if behind is not None and len(words[len(name):len(name) + behind.start()].split()) <= 4:
            found.append(number)
            continue
        below = next((later for later in lines[number:] if later.kind != "blank"), None)
        when = _WHEN.search(below.words) if below is not None and below.kind == "text" and name == words.rstrip(":*_ ") else None
        if when is not None and below is not None and len(below.words[:when.start()].split()) <= 2:
            found.append(number)
    return found


def _group(made: Reading) -> list[int]:
    """In a text without a phase the lines of one form that may be the phases, if there are two or more of them."""
    lines = [row for row in made.lines if row.kind not in ("blank", "code") and _bare(row.raw)]
    count = [row.number for row in lines if numbered(row.raw) and (
        intake._marks(unformatted(row.raw), strong=True, named=True) or intake._bare_marker(unformatted(row.raw)))]
    named = [row for row in lines if row.words.strip("#*_: ").casefold() not in SECTIONS and CRITERIA.match(row.words.strip("#*_- ")) is None]
    shapes: dict[tuple[str, int], list[int]] = {}
    for row in named:
        if row.kind == "heading" or row.kind == "item" and not row.level or row.shape[0] == "text whole":
            shapes.setdefault(row.shape, []).append(row.number)
    groups = [group for group in (count, *shapes.values()) if len(group) >= 2]
    strong = [group for group in groups if sum(map(made.judged, group)) >= 2]
    return (strong or groups or [[]])[0]


def likely(made: Reading) -> bool:
    """Whether the lines of a text without a recognised phase read like phases: numbered as such, or with criteria."""
    return bool(made.group) and (sum(map(made.judged, made.group)) >= 2 or all(numbered(made.lines[number - 1].raw) for number in made.group))


def speaks_of_stages(text: str) -> bool:
    """Whether a request names numbered stages in two lines or more, wherever they stand in the line.

    The steps that reproduce a defect are none, and a sentence about one phase is no plan.
    """
    named = [row.raw for row in rows(text) if row.kind != "blank" and numbered(row.raw)]
    steps = intake.REPRODUCE.search(text) is not None or intake.EXPECTED.search(text) is not None and intake.ACTUAL.search(text) is not None
    if steps:
        named = [raw for raw in named if not any(word in unformatted(raw).casefold() for word in STEP_WORDS)]
    return len(named) >= 2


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
            raise Correction(f"the answer {quoted(text)} is not understood; {HELP}")
        found[match.group(1).casefold()] += [int(number) for number in re.findall(r"\d+", match.group(2))]
        place = match.end()
    if not found["phase"] and not found["text"] or set(found["phase"]) & set(found["text"]):
        raise Correction(f"the answer {quoted(text)} names no line, or one line twice; {HELP}")
    return list(dict.fromkeys(found["phase"])), list(dict.fromkeys(found["text"]))


__all__ = ["Correction", "HELP", "Reading", "likely", "parse", "read", "rows", "speaks_of_stages"]
