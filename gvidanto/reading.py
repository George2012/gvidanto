"""How a supplied plan was read, shown whole: what the owner confirms or corrects before anything is planned.

Every supplied plan is acted on only after the owner confirmed its reading.
This module does not decide what a phase is. It goes over the source line by
line and sorts out what the reading gives back: the title of a phase, one of
its criteria, the label in front of one. Every other line stands in the
question in its own words, with its number. Nothing is folded or left out,
so nothing :mod:`gvidanto.intake` failed to recognise is silent; a long list
of plain items shares one entry, with every item in it. What was recognised
only says which lines are marked "maybe a phase". That the reading is right is
recommended only where nothing else stands in the text. What the request says
beside a plan file is shown as well: the file alone is the source of phases.

A correction names lines. A line that becomes a phase takes its block along,
up to the next line of the same or a higher level, with the criteria that
stand in it; a phase that becomes text goes to the phase before it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable

from gvidanto import intake, structure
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
#: Words of a request that only orders a plan file to be carried out.
ORDER_WORDS = 12
#: The headings of one series, whose last one is the name of a usual section elsewhere.
_SERIES = ("now", "next", "later")

_HEADING = re.compile(r"\s{0,3}(#{1,6})(?=\s|$)|\s*<h([1-6])\b", re.IGNORECASE)
_ITEM = re.compile(r"(?P<indent>\s*)(?:[-*+•–—]|(?:\d{1,3}|[^\W\d_])[.)])\s+\S")
_UNDER = re.compile(r"\s{0,3}(=+|-{2,})\s*$")
_BOLD_LINE = re.compile(r"(\*\*|__)[^*_]+\1[:：]?$|([*_])[^*_]+\2$")
_BOLD_LEAD = re.compile(r"(?:\*\*|__)\S")


#: "when" as a word of its own, in the languages the module knows, and the words English uses for it beside "done".
_WHEN = re.compile("(?<!\\w)(?i:" + "|".join(sorted(map(re.escape, WHEN_WORDS))) + ")(?!\\w)")
#: A sign that ends a sentence, with more behind it, or a break inside a line.
_FURTHER = re.compile(r"[.!?;。！？；]\s*[*_)\]]*\s+\S|(?<=[。！？；])\S|(?i:<br\s*/?>)|\s\|\s")
#: A stage by a letter and a number.
_LETTER = re.compile(r"(?<!\w)[PM][0-9]{1,2}(?!\w)")
_TAIL = re.compile(rf"(?:{CRITERIA.pattern})(?:\s+(?i:criteria))?")
_SIGN = re.compile(r"\s*(?:>\s?)*(?P<sign>\d{1,3}[.)]|[^\W\d_][.)](?=\s)|#{1,6}|[-*+•–—])?\s*(?P<box>\[[ xX]?\])?\s*")


def _bare(text: str) -> str:
    """The letters, digits and pictures of a text: what two ways to write the same share."""
    return "".join(sign for sign in unicodedata.normalize("NFC", text).casefold()
                   if sign.isalnum() or unicodedata.category(sign) in ("So", "Sk") and sign not in "`^")


_LABELS = frozenset(map(_bare, CRITERIA_WORDS)) | {
    f"{word}criteria" for word in ("acceptance", "exit", "success", "entry", "completion")} | {"验收标准", "驗收標準"}


#: Usual sections that name work all the same: what stands there may be a phase.
_WORK = {"next steps", "later", "future work", "deliverables", "milestones", "out of scope"}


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
    for part in parts:  # "## 1. Discovery", "## 🚀 Phase 1: Soil", "## Discovery phase": every sign, the label and the title once
        rest, found = lines[part.line - 1].raw, []
        whole, title, label = f"{_bare(part.label)}{_bare(part.title)}", _bare(part.title), _bare(part.label)
        ways = []
        while True:
            said = _bare(rest)
            known = max((name for name in (whole, f"{title}{label}", title, label, "") if said.startswith(name)), key=len)
            ways.append((len(said) - len(known), " ".join(found), said.removeprefix(known)))
            sign = _SIGN.match(rest)
            picture = re.match(r"\s*[^\w\s]+(?=\s)", rest) if sign is None or not sign.group(0).strip() else None
            head = picture if picture is not None else sign
            if head is None or not head.group(0).strip():
                break
            found += [head.group(0).strip()] if _bare(head.group(0)) else []
            rest = rest[head.end():]
        _, signs[part.line], left[part.line] = min(ways, key=lambda way: way[0])
    for number in own - {part.line for part in parts}:
        found = _SIGN.match(lines[number - 1].raw)
        sign = " ".join(filter(None, (found["sign"], found["box"]))) if found is not None else ""
        signs[number] = sign if _bare(sign) else ""
        left[number] = left.get(number, "").removeprefix(_bare(sign))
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
    return bool(_numbers(text))


def _numbers(text: str) -> list[str]:
    """Every numbered stage a text names, in its words."""
    text = unformatted(text).translate(DIGITS)
    return [found.group(0) for sign in (intake._WORD_AND_NUMBER, _LETTER) for found in sign.finditer(text)]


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
        """The lines ``split`` makes phases: the marked ones with a criterion of their own and the ones of the same form;
        without any such line all marked ones, as long as they are no more than the phases that were read. More of them are
        most likely tasks."""
        if not self.parts:
            return self.group
        shapes = {self.lines[number - 1].shape for number in self.marked if self.judged(number)}
        strong = [number for number in sorted(self.marked) if self.lines[number - 1].shape in shapes]
        return strong or (sorted(self.marked) if len(self.marked) <= len(self.parts) else [])

    def labels(self, given: Given) -> list[int]:
        """The lines with a label of criteria, alone or in front of one, but for the line of a title."""
        titles, known = {part.line for part in self.parts}, given.labels | set(given.names)
        return [row.number for row in self.lines if row.kind != "table" and row.number not in titles and (
            row.number in known or given.left.get(row.number) in _LABELS)]

    def twice(self) -> bool:
        """Whether one phase has two labels of criteria: "Done when:", and further down another one."""
        labels = set(self.labels(_given(self.lines, self.parts)))
        return any(len(part.lines & labels) > 1 for part in self.parts)

    def others(self, given: Given | None = None) -> list[int]:
        """The lines only the owner can call text: all that is left, but the title of the document and the usual sections.

        A usual section with a list in it is no plain text: "Next steps" or "Risks" may name work.
        """
        starts = {part.line for part in self.parts}
        judged = {line for part in self.parts for _, line in part.criteria}
        level = min((self.lines[number - 1].level for number in starts if self.lines[number - 1].kind == "heading"), default=0)
        plain: set[int] = set()

        def says(row: Row) -> bool:
            return numbered(row.raw) or _WHEN.search(row.raw) is not None or CRITERIA.search(row.raw) is not None

        first = next((row for row in self.lines if row.kind != "blank"), None)
        if first is not None and first.kind == "heading" and first.number not in starts and first.level < (level or 2) and not says(first):
            plain.add(first.number)
        for row in self.lines:
            if row.kind != "heading" or row.number in starts or level and row.level > level or not (
                    intake.is_usual_section(row.words.strip("#*_: "))):
                continue
            block = [row]
            for later in self.lines[row.number:]:
                if later.number in starts or later.kind == "heading" and later.level <= row.level:
                    break
                block.append(later)
            if row.words.strip("#*_: ").casefold() in _WORK:
                continue
            if not any(item.number in judged or says(item) or item.kind in ("heading", "item") and item is not row for item in block):
                plain |= {item.number for item in block}
        return sorted(set((given or _given(self.lines, self.parts)).left) - plain)

    def shortened(self) -> bool:
        """Whether the question leaves out a part of a line."""
        inside, outside = self.units()
        return any(_long(text) for units in (*(units for _, units in inside), outside) for unit in units for text in unit.texts)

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

    def show(self, note: str = "", request: "Request | None" = None) -> str:
        """The whole reading for the owner: what the request says beside a plan file, what may be a phase, then every phase,
        then what is outside of them."""
        given = _given(self.lines, self.parts)
        inside, outside = self.units(given)
        names = self.above(given)
        owner = {number: place for place, part in enumerate(self.parts, start=1) for number in part.lines}
        said = [f"Your plan was read as {'this phase' if len(self.parts) == 1 else f'these {len(self.parts)} phases'}. Is that right?"
                if self.parts else "No phase was recognised in your text. Is it a plan with phases? Its lines are below."]
        if note:
            said.append(note)
        if self.parts and (count := len(self.others(given))):
            said.append(f"{count} other lines are read as text; only you know whether one of them is a phase." if count > 1 else
                        "1 other line is read as text; only you know whether it is a phase.")
        if request is not None and not request.beside:
            said += [_listed("Your request says: ", unit, (), place=False) for unit in request.units]
        elif request is not None:
            said += ["Your request also says:", *(_listed("  ", unit, (), place=False) for unit in request.units),
                     "Phases that stand only in the request are not part of the plan: put them into the plan file and start again, or "
                     "confirm that they are not meant as phases."]
            said += [] if self.parts else ["The plan file:"]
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


def _long(text: str) -> bool:
    """Whether the middle of a line is left out: a very long one without bold, a number of a stage, "when" or a criterion."""
    return len(text) > LINE_LIMIT and not numbered(text) and not _WHEN.search(text) and not CRITERIA.search(text) and not (
        re.search(r"\*\*|__|<(?i:b|strong|h[1-6])\b", text))


def _listed(head: str, unit: Unit, marked: Iterable[int], *, place: bool = True) -> str:
    """One line of the question for a line of the source, or for a long list of plain items with all of them in it.

    ``place`` is false for a line of the request: an answer names lines of the plan file only."""
    if unit.line != unit.last:
        where = f"lines {unit.line} to {unit.last}, " if place else ""
        return f"{head}{where}{len(unit.texts)} items: " + " ".join(map(quoted, unit.texts))
    text = unit.texts[0]
    where = f"line {unit.line}{' (maybe a phase)' if unit.line in marked else ''}: " if place else ""
    if _long(text):
        gone = len(text) - 1200
        return f"{head}{where}{quoted(text[:900])} ... {gone} characters are left out here ... {quoted(text[-300:])}"
    return f"{head}{where}{quoted(text)}"


# -- the request beside a plan file ----------------------------------------------------


@dataclass
class Request:
    """What a request says beside a plan file."""

    units: list[Unit]
    beside: bool  # it says more than the order to carry the file out
    named: set[str]  # the numbered stages of a short order, as "phase1"; empty when it says anything else

    def shortened(self) -> bool:
        """Whether the question leaves out a part of one of its lines."""
        return any(_long(text) for unit in self.units for text in unit.texts)

    def known(self, parts: list[Part]) -> bool:
        """Whether every stage it names is one of the plan file, and it says nothing else: "start with phase 1"."""
        return bool(self.named) and self.named <= {_bare(part.label) for part in parts}

    def entries(self) -> list[dict[str, Any]]:
        """What the check of the plan has to answer of it."""
        if not self.beside:
            return []
        found = _entries("beside the plan file the request says", "outside", None, self.units)
        return [{**item, "line": 0, "last": 0, "place": "request"} for item in found]


def goal_entries(text: str) -> list[dict[str, Any]]:
    """What the check of the plan has to answer of a request that is a goal: every line, when there are two or more.

    No rule can say that a request holds no plan. A plan that leaves a part
    of it out is found this way whatever the parts are called.
    """
    lines = rows(text)
    left = {row.number: _bare(row.raw) for row in lines if _bare(row.raw)}
    if len(left) == 1:  # all of it on one line: its sentences
        lines = rows("\n".join(structure.sentences(text)))
        left = {row.number: _bare(row.raw) for row in lines if _bare(row.raw)}
    if len(left) < 2:
        return []
    found = _entries("the request says", "outside", None, _units(lines, left, set(left), ()))
    return [{**item, "line": 0, "last": 0, "place": "request"} for item in found]


def request(text: str) -> Request:
    """The lines of a request that came with a plan file. They are never phases of the plan."""
    lines = rows(text)
    left = {row.number: _bare(row.raw) for row in lines if _bare(row.raw)}
    units = _units(lines, left, set(left), ())
    short = len(left) == 1 and all(
        len(row.words.split()) <= ORDER_WORDS and row.kind == "text" and not _FURTHER.search(row.words) and not re.search(
            r"[:;：；]\s*\S|\*\*|__", row.words) and not _WHEN.search(row.raw) and not CRITERIA.search(row.raw)
        for row in lines if row.number in left)
    names = set(_bare(name) for name in _numbers(text)) if short else set()
    return Request(units, not short or numbered(text), names)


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
        made.group = _group(made) if file else _repeated(lines) or _group(made)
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
    for number in _named_above(made, given):
        marked.setdefault(number, None)
    levels = {lines[number - 1].level for number in starts if lines[number - 1].kind == "heading"}
    for row in lines[min(starts):]:  # "## Harvest" beside "## Phase 2: Planting": a sibling, or a section nobody knows
        if row.kind == "heading" and row.level in levels and row.number not in starts | set(marked) and row.number in given.left:
            name = row.words.strip("#*_: ")
            if name and not intake.is_usual_section(name) and CRITERIA.match(name) is None:
                marked[row.number] = None
                made.sections.add(row.number)
    return made


def _named_above(made: Reading, given: Given) -> list[int]:
    """The names above a second label of criteria within one phase, and above a label outside the phases."""
    lines, found = made.lines, []
    judged = {line for part in made.parts for _, line in part.criteria}
    owner = {number: part.line for part in made.parts for number in part.lines}
    labels = set(made.labels(given))
    seen: set[int] = set()
    for number in sorted(labels):
        start = owner.get(number)
        if start is not None and start not in seen:
            seen.add(start)
            continue
        above = next((row for row in reversed(lines[:number - 1]) if row.kind != "blank"), None)
        if start is not None and above is not None and above.number in judged and above.number != start and above.number > 2 and (
                lines[number - 2].kind == lines[above.number - 2].kind == "blank" and lines[above.number - 3].number in judged):
            found.append(above.number)  # "- Harvest" on its own between the criteria of one phase and the next label
            continue
        for row in reversed(lines[:number - 1]):
            if row.number in judged or row.number in labels or row.number == start or owner.get(row.number) != start:
                break
            name = unformatted(row.raw).strip("#*_: ")
            if row.kind not in ("heading", "text") or row.number not in given.left or not name:
                continue
            if row.kind == "heading" or len(name.split()) <= NAME_WORDS and row.words[-1:] not in ".!?,;":
                if not intake.is_usual_section(name) and CRITERIA.match(name) is None:
                    found.append(row.number)
                break
    return found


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
        if below is not None and below.number in given.labels:
            continue  # "- Dig the beds" above the label of the phase is its task; a second label is :func:`_named_above`'s
        when = _WHEN.search(below.words) if below is not None and below.kind == "text" and name == words.rstrip(":*_ ") else None
        if when is not None and below is not None and len(below.words[:when.start()].split()) <= 2:
            found.append(number)
    return found


def _group(made: Reading) -> list[int]:
    """In a text without a phase the lines of one form that may be the phases, if there are two or more of them.

    A series is named whole or not at all: one with the name of a usual section among its lines is no group.
    """
    lines = [row for row in made.lines if row.kind not in ("blank", "code") and _bare(row.raw)]
    count = [row.number for row in lines if numbered(row.raw) and (
        intake._marks(unformatted(row.raw), strong=True, named=True) or intake._bare_marker(unformatted(row.raw)))]
    shapes: dict[tuple[str, int], list[Row]] = {}
    for row in lines:
        if row.kind == "heading" or row.kind == "item" and not row.level or row.shape[0] == "text whole":
            shapes.setdefault(row.shape, []).append(row)
    series = []
    for same in shapes.values():
        names = [unformatted(row.raw).strip("#*_: ").casefold() for row in same]
        usual = [(name in SECTIONS or CRITERIA.match(name) is not None) and not (name == _SERIES[2] and set(_SERIES[:2]) <= set(names))
                 for name in names]
        inner = usual if same[0].kind == "item" else usual[usual.index(False):len(usual) - usual[::-1].index(False)] if False in usual else [True]
        if not any(inner):
            series.append([row.number for row, other in zip(same, usual) if not other])
    if any(set(count) < {row.number for row in same} for same in shapes.values()):
        count = next((group for group in series if set(count) < set(group)), [])
    groups = [group for group in (count, *series) if len(group) >= 2]
    strong = [group for group in groups if sum(map(made.judged, group)) >= 2]
    return (strong or groups or [[]])[0]


def likely(made: Reading) -> bool:
    """Whether the lines of a text without a recognised phase read like phases: numbered as such, or with criteria."""
    return bool(made.group) and (sum(map(made.judged, made.group)) >= 2 or all(numbered(made.lines[number - 1].raw) for number in made.group))


def _begins_numbered(raw: str) -> bool:
    """Whether a line begins with a numbered stage, behind the signs of a list, a heading, a quotation, a cell or a picture."""
    text = re.sub(r"^(?:[\W_]+|(?:\d{1,3}[.)])+\s+)+", "", unformatted(raw).translate(DIGITS))
    return intake._WORD_AND_NUMBER.match(text) is not None or _LETTER.match(text) is not None


def speaks_of_stages(text: str) -> bool:
    """Whether a request may be a plan: two lines or more begin with a numbered stage, or parts of one form repeat.

    The form needs no word this module knows, so a stage may be called anything in any language. The steps that reproduce a defect are none, and a sentence about one phase is no plan.
    """
    lines = rows(text)
    named = [row.raw for row in lines if row.kind != "blank" and _begins_numbered(row.raw)]
    steps = intake.REPRODUCE.search(text) is not None or intake.EXPECTED.search(text) is not None and intake.ACTUAL.search(text) is not None
    if steps:
        named = [raw for raw in named if not any(word in unformatted(raw).casefold() for word in STEP_WORDS)]
    return len(named) >= 2 or bool(_repeated(lines, steps)) or not steps and crowded(lines)


def crowded(lines: list[Row]) -> bool:
    """Whether one line of a text holds several parts of a series, which no answer can take apart."""
    return any(structure.on_one_line(unformatted(row.raw)) for row in lines if row.kind in ("text", "item", "heading"))


def _repeated(lines: list[Row], steps: bool = False) -> list[int]:
    """The lines at which parts of one form begin, whatever they are called (:mod:`gvidanto.structure`)."""
    found = structure.repeated(
        lines, unformatted, lambda name: intake.is_usual_section(name) or CRITERIA.match(name) is not None,
        lambda raw: intake.REPRODUCE.search(raw) is not None)
    if steps and all(any(word in unformatted(lines[number - 1].raw).casefold() for word in STEP_WORDS) for number in found):
        return []
    return found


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


__all__ = ["Correction", "HELP", "Reading", "crowded", "goal_entries", "likely", "parse", "read", "request", "rows", "speaks_of_stages"]
