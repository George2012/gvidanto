"""Deciding whether a request is a goal or a ready plan (R-ZERO-3, R-ZERO-4).

The decision follows fixed rules on the text and is never left to a model:
the same text always gives the same mode, and the evidence says why. A
request is a plan only when it marks its stages itself, with a stage word
and a number ("Phase 2", "Этап 2") or with a stage identifier ("P2"). A
numbered list of wishes is not a plan. When the rules do not apply, the
answer is ``GOAL``, which leads to questions instead of assumptions.

How stages are read:

* A marker is a heading, a list item, a bold or plain line, or a table row
  that *begins* with a stage word and a number or identifier. A heading or
  a table row may also begin with a bare identifier such as ``P1``.
* The first marker shows how the document marks its stages (the kind of
  line and the stage word). Lines of another form that look like markers
  are text, unless they name a stage that already exists: then their text
  is added to that stage.
* Two stages are a plan. One stage is a plan only when it is written with a
  stage word and a number in a form that cannot be running prose.
* An ordinal word counts like a number ("Final phase: Launch"), in the
  languages of :mod:`gvidanto.stagewords`. In a table with a column of
  stages every row is a stage, also one that only has a name.
* The steps that reproduce a defect are not stages.
* What may be a stage and may be text (a marker in another form than the
  rest, a section or a row with the usual name of a stage) is not decided
  here: ``Detection.ambiguous`` names it, ``Detection.alternative`` holds
  the stages as they are when it counts, and the owner is asked.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable

from gvidanto import gitio, proc
from gvidanto.errors import GvidantoError, SourceMissing, ValidationError
from gvidanto.stagewords import (
    ACTUAL,
    ALL,
    CJK_LAST,
    CJK_NUMBERS,
    CJK_WORDS,
    CRITERIA_WORDS,
    DEFECT,
    EXPECTED,
    LAST,
    NEUTRAL,
    NO_NAMES,
    ORDINALS,
    ORDINAL_WORDS,
    QUIET,
    REPRODUCE,
    STAGE_WORDS,
    STEP_WORDS,
    STRONG_NAMES,
    TITLE_HEADERS,
    TOTALS,
    WEAK_NAMES,
    cjk_number,
)
from gvidanto.state import is_phase_id
from gvidanto.textutil import sha256_bytes, squeeze

#: A label such as "Acceptance criteria for this phase:" is short. A longer
#: line that happens to contain one of the words is a sentence.
LABEL_WORD_LIMIT = 6

#: Entries of what is not understood that one plan has to answer.
MAX_UNREAD = 200
#: The characters of the text of a stage without a criterion, and of a section read as text, that are kept.
STAGE_TEXT = 500
#: The characters after which a group of lines goes on in another entry.
GROUP_SIZE = 1500

_HEADER_FAMILY = {word: word for word in STAGE_WORDS}
_HEADER_FAMILY.update({plural: word for word, plurals in STAGE_WORDS.items() for plural in plurals})

#: First header cell of a table that numbers its rows ("| # | Stage | ... |").
_NUMBER_HEADERS = frozenset({"#", "№", "no", "no.", "n", "id"})

# No stage word begins another one, so their order in the pattern does not matter.
_WORDS = "|".join(re.escape(word) for word in STAGE_WORDS)
_NUMBER = r"[0-9]{1,4}(?:\.[0-9]{1,4}){0,3}[a-z]?"
_CODE = r"[A-Za-z]{1,3}[0-9]{1,4}(?:\.[0-9]{1,4}){0,3}"
_LETTER = r"[IVX]{2,5}|[A-Z]"
# What may follow a stage number: the end, white space, a colon, or a full
# stop, bracket or dash that is itself followed by white space. "S3-ready"
# and "1.5x" are therefore not stage numbers.
_AFTER = r"(?=\s|$|[:：]|[.)](?:\s|$)|[-–—](?:\s|$))"

_WORD_MARKER = re.compile(
    rf"(?P<label>(?P<word>(?i:{_WORDS}))"
    rf"(?:\s*[#№]?\s*(?P<number>{_NUMBER})|\s+(?P<code>{_CODE})|\s+(?P<letter>{_LETTER})))"
    rf"{_AFTER}(?P<rest>.*)$"
)
# The letters are the initials of the stage words written in Latin script.
_BARE_MARKER = re.compile(rf"(?P<label>[PSMIFE][0-9]{{1,3}}(?:\.[0-9]{{1,3}}){{0,2}}){_AFTER}(?P<rest>.*)$")
_ORDINAL = "|".join(sorted(map(re.escape, ORDINAL_WORDS), key=len, reverse=True))
_CJK = "|".join(CJK_WORDS)
_CJK_DIGIT = "".join(CJK_NUMBERS)
#: "Final phase: Launch", "Fase final: Lanzamiento", "1. Phase: Analyse", "2-й этап", "第一阶段：设计".
_ORDINAL_MARKERS = tuple(re.compile(pattern) for pattern in (
    rf"(?P<label>(?i:(?P<ordinal>{_ORDINAL}))\s+(?i:(?P<word>{_WORDS}))){_AFTER}(?P<rest>.*)$",
    rf"(?P<label>(?i:(?P<word>{_WORDS}))\s+(?i:(?P<ordinal>{_ORDINAL}))){_AFTER}(?P<rest>.*)$",
    r"(?P<label>(?P<digits>[0-9]{1,2})(?:\.|[-‑]?(?i:st|nd|rd|th|й|я|ий|ый|ая|а|er|ère|re|ème|e|º|ª|°))?\s+"
    rf"(?i:(?P<word>{_WORDS}))){_AFTER}(?P<rest>.*)$",
    rf"(?P<label>第\s*(?:(?P<digits>[0-9]{{1,2}})|(?P<cjk>[{_CJK_DIGIT}]{{1,3}}))\s*(?P<word>{_CJK})){_AFTER}(?P<rest>.*)$",
    rf"(?P<label>(?P<word>{_CJK})\s*(?P<cjk>[{_CJK_DIGIT}]{{1,3}})){_AFTER}(?P<rest>.*)$",
    rf"(?P<label>(?P<last>{'|'.join(CJK_LAST)})(?P<word>{_CJK})){_AFTER}(?P<rest>.*)$",
))
#: "Phase: Launch", a stage word with a name and no number.
_NAMED_MARKER = re.compile(rf"(?P<label>(?i:(?P<word>{_WORDS})))\s*[:：]\s*(?P<title>\S.*)$")
#: "Discovery phase", "设计阶段".
_NAME_FIRST = re.compile(
    rf"(?P<title>[^\W\d_][^:：.!?|]{{1,40}}?)(?:\s+(?i:(?P<word>{_WORDS}))|(?P<cjk>{_CJK})){_AFTER}(?P<rest>.*)$"
)
#: A line that begins like a stage and may be written in a form no rule reads: "Phases 2 and 3", "Phase-9", "Phase 4/5".
_LOOSE = re.compile(
    rf"(?i:(?P<word>{'|'.join(sorted(map(re.escape, _HEADER_FAMILY), key=len, reverse=True))}))\s*[-#№]?\s*"
    rf"(?P<count>[0-9]{{1,4}}(?:\s*(?:[-–—/,&+]|and|und|et|bis|to|y|e|i|и|та|by)\s*[0-9]{{1,4}})*|[IVX]{{1,5}}(?!\w)"
    rf"|(?i:{_ORDINAL})(?!\w)|[^\W\d_]{{2,20}}(?=\s*[:：]))(?P<rest>.*)$"
)
#: "🚀 Phase 1", "1. Phase 1", "2.1) Phase 3": what may stand before a marker.
_NUMBERING = re.compile(r"^[0-9]{1,3}(?:\.[0-9]{1,3})*[.)]\s+")
#: More than one space says nothing in a line, and many of them make every pattern slow.
_SPACES = re.compile(r"[ \t]{2,}|\t")
_COUNTED = re.compile(r"^([0-9]{1,3})[.)]\s+(\S.*)$")
#: "AC1: the page loads", a criterion that says so by its own name.
_NAMED_CRITERION = re.compile(r"^(?:AC|KA|КП)[ -]?[0-9]{1,3}(?:\.[0-9]{1,3})*\s*[:.)–—-]\s*\S")
_ASIDE = re.compile(r"^\s*(\([^()]{1,60}\))\s*(?=[:：]|[-–—]\s|$)")
_FENCE_OPEN = re.compile(r"^\s*(?:(?:[-*+]|[0-9]{1,3}[.)])\s+)*(`{3,}|~{3,})(.*)$")
_REST = re.compile(r"^\s*(?P<delimiter>[:：]|[.)](?=\s|$)|[-–—](?=\s|$))?\s*(?P<title>.*)$")
_PLAIN_NUMBER = re.compile(rf"^(?P<number>{_NUMBER})\.?$")
_ANY_STAGE_WORD = re.compile(rf"(?<!\w)(?i:{_WORDS})(?!\w)")
_HEADER_WORD = re.compile("(?<!\\w)(?i:" + "|".join(
    sorted(map(re.escape, _HEADER_FAMILY), key=len, reverse=True)) + ")(?!\\w)")
#: The number of a row in a column for it: "3", "AC-3", "1.2".
_ROW_NUMBER = re.compile(r"[^\W\d_]{0,6}[-._ ]?[0-9]+(?:[-.][0-9]+)*[.)]?")
#: What stands between the stages a cell names.
_LISTED = re.compile(r"\s*(?:[,;/&+、，]|(?<!\w)(?:and|und|y|e|et|и|та|i)(?!\w))\s*", re.IGNORECASE)
_CRITERIA = re.compile("(?<!\\w)(?i:" + "|".join(re.escape(word) for word in CRITERIA_WORDS) + ")(?!\\w)|验收标准|驗收標準|受け入れ基準|受入基準|完了条件")

_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*))?$")
#: "<h2>Phase 1</h2>" on one line, and "Phase 1" above a row of = or -.
_HTML_HEADING = re.compile(r"(?i)^ {0,3}<h([1-6])(?:\s[^<>]*)?>(.*)</h\1\s*>\s*$")
_HTML_TAG = re.compile(r"<[^<>]*>")
_UNDERLINE = re.compile(r"^ {0,3}(=+|-{2,})[ \t]*$")
#: "---" and "***" between two parts of a text.
_BREAK = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_LIST_ITEM = re.compile(r"^(?P<indent>[ \t]*)(?P<bullet>[-*+•]|[0-9]{1,3}[.)])[ \t]+(?P<content>\S.*)$")
_CHECKBOX = re.compile(r"^\[[ xX]\][ \t]+")
_BOLD = re.compile(r"^(\*\*|__)(.+?)\1(.*)$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_CELL_SPLIT = re.compile(r"(?<!\\)\|")
_SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")

#: The kinds of ``unread`` that the check of the plan answers and the Planner need not.
SOFT = frozenset({"section", "cell"})
_KIND_NAMES = {"heading": "heading", "line": "line", "list": "list item", "table": "table row"}


@dataclass(frozen=True)
class Stage:
    """One stage of a supplied plan, as the source names it."""

    id: str
    label: str
    title: str
    body: str
    criteria: list[str] = field(default_factory=list)
    line: int = 0  # where it begins in the source

    def to_dict(self) -> dict[str, Any]:
        """What the state keeps. A stage without a criterion keeps the beginning of its text as well."""
        found = {"id": self.id, "label": self.label, "title": self.title, "criteria": list(self.criteria), "line": self.line}
        said = squeeze(self.body)[:STAGE_TEXT] if not self.criteria else ""
        if said.partition(": ")[2] == self.title:
            said = ""  # the cell of a table that gave the title
        return {**found, "text": said} if said else found


@dataclass(frozen=True)
class Peer:
    """A section that stands beside the stages like one of them, and no rule reads as one: the owner is asked."""

    line: int
    why: str
    stage: Stage
    unread: tuple[dict[str, Any], ...]  # what the plan has to answer when it is no stage
    recommended: str = "phase"

    def to_dict(self) -> dict[str, Any]:
        return {"line": self.line, "why": self.why, "stage": self.stage.to_dict(),
                "unread": [dict(item) for item in self.unread], "recommended": self.recommended}


@dataclass(frozen=True)
class Detection:
    """The input mode of a request and the reasons for it."""

    mode: str
    stages: list[Stage]
    evidence: list[str]
    ambiguous_order: bool
    #: What may be a stage of its own and is text in ``stages``: the label and the line of each place.
    ambiguous: list[dict[str, Any]] = field(default_factory=list)
    #: The stages when every place of ``ambiguous`` is one.
    alternative: list[Stage] = field(default_factory=list)
    #: What was not understood: ``id``, ``line``, ``kind``, ``stage``, ``text``. The kinds: ``criteria`` (it stands
    #: among them), ``stage`` (a section beside the stages), ``split`` (a stage that may name several), and the ones
    #: only the check of the plan has to answer: ``section`` (a section read as text) and ``cell`` (one that is missing).
    unread: list[dict[str, Any]] = field(default_factory=list)
    #: The same when every place of ``ambiguous`` is a stage.
    alternative_unread: list[dict[str, Any]] = field(default_factory=list)
    recommended: str = "phases"
    #: Sections beside the stages, each with a question of its own.
    peers: list[Peer] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """What ``state["detection"]`` stores. The bodies stay in the request text."""
        found = {
            "mode": self.mode,
            "evidence": list(self.evidence),
            "ambiguous_order": self.ambiguous_order,
            "stages": [stage.to_dict() for stage in self.stages],
        }
        if self.ambiguous:
            found["ambiguous"] = [dict(item) for item in self.ambiguous]
            found["alternative"] = [stage.to_dict() for stage in self.alternative]
            found["alternative_unread"] = [dict(item) for item in self.alternative_unread]
            found["recommended"] = self.recommended
        if self.peers:
            found["peers"] = [item.to_dict() for item in self.peers]
        if self.unread:
            found["unread"] = [dict(item) for item in self.unread]
        return found


@dataclass(frozen=True)
class _Marker:
    kind: str  # "heading", "line", "list" or "table"
    level: int  # heading level, 0 for the other kinds
    family: str | None  # the stage word; None for a bare identifier
    id: str
    label: str
    title: str
    explicit: bool  # a stage word in a form that cannot be running prose
    named: bool = True  # the title is one; in a table it may be the cell of another column, such as a state


@dataclass
class _Line:
    number: int
    raw: str
    kind: str = "text"  # "blank", "code", "heading", "list", "table" or "text"
    level: int = 0
    indent: int = 0
    content: str = ""
    numbered: bool = False
    marker: _Marker | None = None
    cells: list[str] = field(default_factory=list)  # the criteria cells of a table row
    fields: list[tuple[str, str]] = field(default_factory=list)  # a table row as (header, cell), without its number
    shown: str | None = None  # a table row rewritten as "Header: cell" lines
    candidate: _Marker | None = None  # what the line marks when the owner says that it is a stage
    row_name: bool = False  # a table row that begins with the usual name of a stage
    continues: bool = False  # a table row without a first cell: more of the row before it
    table_row: bool = False  # a row of a table, not its header
    passed: str | None = None  # why the line counts for nothing
    usual: bool = False  # a section beside the stages with the usual name of one, or "Launch phase"
    refers: bool = False  # a row of a table with a column of stages: it speaks about them
    missing: list[str] = field(default_factory=list)  # the columns a row of a table of stages says nothing for
    step: bool = False  # a step of a list that reproduces a defect

    @property
    def body_text(self) -> str:
        return self.shown if self.shown is not None else self.raw.rstrip()


class _Draft:
    """A stage while its text is still being collected."""

    def __init__(self, marker: _Marker, line: int) -> None:
        self.line = line
        self.id = marker.id
        self.label = marker.label
        self.title = marker.title
        self.kind = marker.kind
        self.explicit = False
        #: The blocks of its text; the second value: every item of the block is a criterion.
        self.sections: list[tuple[list[_Line], bool]] = []

    def open_section(self, implied: bool = False) -> list[_Line]:
        self.sections.append(([], implied))
        return self.sections[-1][0]

    def build(self, passed: list[tuple[int, str]]) -> tuple[Stage, list[dict[str, Any]]]:
        """The stage, and what stands among its criteria and could not be read as one."""
        criteria: dict[str, None] = {}
        unread: list[dict[str, Any]] = []
        for section, implied in self.sections:
            found, left = _read_criteria(section, implied, passed)
            criteria.update(dict.fromkeys(found))
            unread += [{"line": number, "kind": "criteria", "stage": self.id, "text": text} for number, text in left]
        blocks = ["\n".join(line.body_text for line in section).strip("\n") for section, _ in self.sections]
        body = "\n\n".join(block for block in blocks if block.strip())
        return Stage(self.id, self.label, self.title, body, list(criteria), self.line), unread


# -- reading one line ---------------------------------------------------------


def _unbold(content: str) -> tuple[str, bool]:
    """Text of a line without its leading bold span, and whether it had one."""
    match = _BOLD.match(content)
    if not match:
        return content, False
    return (match.group(2).strip() + " " + match.group(3).strip()).strip(), True


def _clean_title(text: str) -> str:
    return squeeze(text).strip("*_ ").strip()


def _word_marker(content: str, *, strong: bool) -> tuple[str, str, str, str] | None:
    """``(family, id, label, title)`` when ``content`` begins with a stage marker.

    In a weak position (a plain line or list item) the number must end the
    line or be followed by a delimiter: "Step 1 of the wizard fails" is a
    sentence, "Step 1: the wizard" is a marker.
    """
    match = _WORD_MARKER.match(content)
    if not match:
        return None
    tail, note = match.group("rest"), ""
    aside = _ASIDE.match(tail)
    if aside is not None:  # "Phase 3 (optional): Reports"
        tail, note = tail[aside.end():], " " + aside.group(1)
    rest = _REST.match(tail)
    if rest is None:
        return None
    if not strong and tail.strip() and not rest.group("delimiter"):
        return None
    if match.group("number"):
        identifier = "P" + match.group("number")
    elif match.group("code"):
        identifier = match.group("code")
    else:
        identifier = "P" + match.group("letter")
    if not is_phase_id(identifier):
        return None
    family = unicodedata.normalize("NFC", match.group("word")).casefold()
    return family, identifier, squeeze(match.group("label")), _clean_title(rest.group("title") + note)


def heading_text(text: str) -> str:
    """The text of a heading without the signs that may close it."""
    text = _SPACES.sub(" ", text).strip()
    bare = text.rstrip("#")
    return bare.rstrip() if bare != text and (not bare or bare[-1] in " \t") else text


def _bare_start(content: str) -> str:
    """``content`` without a sign or an emoji at its beginning."""
    while content and (content[0].isspace() or unicodedata.category(content[0]) in ("So", "Sk", "Cf", "Mn", "Me")):
        content = content[1:]
    return content


def _marks(content: str, *, strong: bool, named: bool) -> tuple[tuple[str, str, str, str], bool] | None:
    """The stage marker at the beginning of a line and whether its number was written with it."""
    word = _word_marker(content, strong=strong) or _word_marker(_NUMBERING.sub("", content), strong=strong)
    if word is not None:
        return word, True
    loose = _ordinal_marker(content) or (_named_marker(content) if named else None)
    return (loose, False) if loose is not None else None


def _ordinal_marker(content: str) -> tuple[str, str, str, str] | None:
    """The same for a stage that a word numbers: "First stage", "Final phase: Launch".

    The marker must end the line or be followed by a delimiter in every
    position: "Final phase of the project" is a title. The last stage and a
    stage without a number have the identifier ``""``, which :func:`_collect`
    replaces by the next free number.
    """
    for pattern in _ORDINAL_MARKERS:
        match = pattern.match(content)
        if match is None:
            continue
        rest = _REST.match(match.group("rest"))
        if rest is None or match.group("rest").strip() and not rest.group("delimiter"):
            continue
        parts = match.groupdict()
        number = LAST
        if parts.get("digits"):
            number = int(parts["digits"])
        elif parts.get("cjk"):
            number = cjk_number(parts["cjk"])
            if not number:
                continue
        elif parts.get("ordinal"):
            found = ORDINALS.get(parts["ordinal"].casefold())
            if found is None:
                continue
            number = found
        family = unicodedata.normalize("NFC", match.group("word")).casefold()
        identifier = "" if number == LAST else f"P{number}"
        return family, identifier, squeeze(match.group("label")), _clean_title(rest.group("title"))
    return None


def _named_marker(content: str) -> tuple[str, str, str, str] | None:
    match = _NAMED_MARKER.match(content)
    if match is None:
        return None
    family = unicodedata.normalize("NFC", match.group("word")).casefold()
    return family, "", squeeze(match.group("label")), _clean_title(match.group("title"))


def _is_name(text: str, names: frozenset[str]) -> bool:
    return squeeze(text).strip("*_`:： ").casefold() in names


def _name_id(name: str) -> str:
    """An identifier made of the name of a stage, or ``""`` when it has no Latin letters to make one of."""
    plain = "".join(c for c in unicodedata.normalize("NFD", name) if not unicodedata.combining(c))
    if any(c.isalpha() and not c.isascii() for c in plain):
        return ""
    made = re.sub(r"[^A-Za-z0-9]+", "-", plain).strip("-")[:32].strip("-")
    return made if is_phase_id(made) else ""


def _bare_marker(content: str) -> tuple[str, str, str] | None:
    """``(id, label, title)`` when ``content`` begins with a bare stage identifier."""
    match = _BARE_MARKER.match(content)
    if not match:
        return None
    label = match.group("label")
    if not is_phase_id(label):
        return None
    rest = _REST.match(match.group("rest"))
    return label, label, _clean_title(rest.group("title") if rest else "")


def _cells(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    return [squeeze(part.replace("\\|", "|")) for part in _CELL_SPLIT.split(text)]


def _plain_cell(cell: str) -> str:
    return cell.strip().strip("*_`").strip()


def _indent(text: str) -> int:
    expanded = text.expandtabs(4)
    return len(expanded) - len(expanded.lstrip(" "))


def _table_row_marker(cells: list[str], header: list[str], family: str | None, numbered: bool,
                      criteria_column: int | None) -> _Marker | None:
    """The stage a table row names, if it names one.

    ``family`` is the stage word of the header ("| Phase | ... |") and
    ``numbered`` marks a table whose first column only counts the rows
    ("| # | Stage | ... |").
    """
    first = _plain_cell(cells[0])
    if not first and not (numbered and len(cells) > 1 and _plain_cell(cells[1])):
        return None
    others = [
        cell for index, cell in enumerate(cells) if index >= 1 and index != criteria_column and cell.strip()
    ]
    place = next((index for index, cell in enumerate(cells) if index >= 1 and index != criteria_column and cell.strip()), 0)
    heads = _plain_cell(header[place]).casefold() if 0 < place < len(header) else ""
    titled = heads in TITLE_HEADERS or _HEADER_WORD.search(heads) is not None
    # A row that gives no title of its own is titled by its first other cell.
    fallback = _clean_title(others[0]) if others else ""
    if not any(sign.isalpha() for sign in fallback) and any(sign.isalpha() for sign in first):
        fallback = first  # "| Launch | 2 |": the cell is a number, not a title

    def marker(stage_family: str | None, identifier: str, label: str, title: str, explicit: bool) -> _Marker:
        return _Marker("table", 0, stage_family, identifier, label, title or fallback, explicit, bool(title) or titled)

    word = _word_marker(first, strong=True) or _ordinal_marker(first)
    if word is not None:
        return marker(*word, True)
    counted = _COUNTED.match(first)
    if family is not None and counted is not None:  # "1. Discovery"
        return marker(family, "P" + counted.group(1), first, counted.group(2), True)
    bare = _bare_marker(first)
    if bare is not None:
        return marker(family, *bare, family is not None)
    if family is None:
        return None
    number = _PLAIN_NUMBER.match(first)
    if number is not None:
        return marker(family, "P" + number.group("number"), first, "", True)
    if not numbered and is_phase_id(first):
        # A name is the title; what the other cells say is the text of the stage. "A-1" is only an identifier.
        own = heads not in TITLE_HEADERS and not any(sign.isdigit() for sign in first)
        return marker(family, first, first, first if own else "", True)
    # A row without a number, or with a name of several words, is a stage as well: none is lost.
    name = _plain_cell(cells[1]) if numbered and len(cells) > 1 else first
    ordinal = _ordinal_marker(name)
    if ordinal is not None:
        return marker(*ordinal, True)
    if not name:
        return None
    identifier = _name_id(name) if not numbered else first if is_phase_id(first) else ""
    return marker(family, identifier, first if numbered and first else name, name, True)


def _set_aside(lines: list[_Line]) -> None:
    """Mark blank lines, blocks of code, comments and the lines between two parts of a text.

    A block of code ends at a line of the same sign, at least as long, with
    nothing after it. One that never ends is no block, and neither is a
    comment that is never closed: it would hide the rest of the plan.
    """
    size = {sign: [0] * (len(lines) + 1) for sign in "`~"}  # the longest closing line from a place on
    ends: list[tuple[str, int] | None] = []
    for line in lines:
        text = line.raw.strip()
        ends.append((text[0], len(text)) if text[:3] in ("```", "~~~") and not text.strip(text[0]) else None)
    comment = [False] * (len(lines) + 1)
    for index in range(len(lines) - 1, -1, -1):
        for sign, longest in size.items():
            end = ends[index]
            longest[index] = max(longest[index + 1], end[1] if end is not None and end[0] == sign else 0)
        comment[index] = comment[index + 1] or "-->" in lines[index].raw
    position = 0
    while position < len(lines):
        line = lines[position]
        opened = _FENCE_OPEN.match(line.raw)
        if opened is not None and not (opened.group(1)[0] == "`" and "`" in opened.group(2)):
            sign, needed = opened.group(1)[0], len(opened.group(1))
            if size[sign][position + 1] >= needed:
                while True:
                    line.kind = "code"
                    position += 1
                    line, end = lines[position], ends[position]
                    if end is not None and end[0] == sign and end[1] >= needed:
                        break
                line.kind = "code"
                position += 1
                continue
        text = line.raw.strip()
        if text.startswith("<!--") and comment[position]:
            while "-->" not in lines[position].raw:
                lines[position].kind, lines[position].passed = "blank", "it is a comment"
                position += 1
            if not lines[position].raw.partition("-->")[2].strip():
                lines[position].kind, lines[position].passed = "blank", "it is a comment"
            position += 1
            continue
        if not text or _BREAK.match(line.raw):
            line.kind = "blank"
        position += 1


def _underlined(lines: list[_Line]) -> dict[int, int]:
    """The lines a row of ``=`` or ``-`` below them makes headings, with their level; that row is then no text."""
    found: dict[int, int] = {}
    start = 0
    if lines and lines[0].raw.strip() == "---":  # the settings of a page before its text
        start = next((place for place, line in enumerate(lines[1:], start=1) if line.raw.strip() == "---"), 0) + 1
    for place in range(start, len(lines) - 1):
        line, below = lines[place], lines[place + 1]
        if line.kind != "text" or below.kind not in ("text", "blank") or place and lines[place - 1].kind == "text" or (
            _HEADING.match(line.raw) or _LIST_ITEM.match(line.raw) or line.raw.lstrip().startswith((">", "|"))
        ):
            continue
        rule = _UNDERLINE.match(below.raw)
        if rule is not None:
            # One row of = is the title of the document; a stage below it is on the level of the others.
            title = rule.group(1)[0] == "=" and _marks(_bare_start(_unbold(line.raw.strip())[0]), strong=True, named=True) is None
            found[line.number] = 1 if title else 2
            below.kind = "blank"
    return found


def _header_family(header: list[str], column: int | None) -> str | None:
    match = _HEADER_WORD.search(header[column]) if column is not None else None
    return _HEADER_FAMILY.get(unicodedata.normalize("NFC", match.group(0)).casefold()) if match is not None else None


def _classify(text: str) -> list[_Line]:
    lines = [_Line(number, raw) for number, raw in enumerate(text.split("\n"), start=1)]
    _set_aside(lines)

    index = 0
    while index < len(lines) - 1:
        head, rule = lines[index], lines[index + 1]
        is_table = (
            head.kind == "text"
            and rule.kind == "text"
            and "|" in head.raw
            and "|" in rule.raw
            and _TABLE_RULE.match(rule.raw) is not None
        )
        header = _cells(head.raw) if is_table else []
        if len(header) < 2:
            index += 1
            continue
        first = _plain_cell(header[0]).casefold()
        second = _plain_cell(header[1]).casefold()
        family = _HEADER_FAMILY.get(first)
        numbered = family is None and first in _NUMBER_HEADERS and second in _HEADER_FAMILY
        if numbered:
            family = _HEADER_FAMILY[second]
        # "| Week | Phase | Result |": the stages are not in the first column, so they may be stages or references.
        elsewhere = None if family is not None else next(
            (position for position, cell in enumerate(header) if len(cell.split()) <= 3 and _HEADER_WORD.search(cell)),
            None,
        )
        if elsewhere == 0:
            family = unicodedata.normalize("NFC", _HEADER_WORD.search(header[0]).group(0)).casefold()
            family, elsewhere = _HEADER_FAMILY.get(family), None
        rows: list[_Line] = []
        columns = [position for position, cell in enumerate(header) if position >= 1 and _CRITERIA.search(cell)]
        criteria_column = columns[0] if columns else None
        seen: dict[str, int] = {}  # the named stages of this table and how often each began
        last = ""
        head.kind = rule.kind = "table"
        index += 2
        while index < len(lines) and lines[index].kind == "text" and "|" in lines[index].raw:
            row = lines[index]
            cells = _cells(row.raw)
            row.kind, row.table_row = "table", True
            names = [*header, *[""] * (len(cells) - len(header))]  # a row may have more cells than the head
            row.cells = [squeeze(cells[column]) for column in columns if column < len(cells) and cells[column].strip()]
            row.fields = [
                (name, squeeze(cell)) for position, (name, cell) in enumerate(zip(names, cells))
                if cell.strip() and not (position == 0 and (
                    _PLAIN_NUMBER.match(cell.strip())
                    or first in _NUMBER_HEADERS and _ROW_NUMBER.fullmatch(_plain_cell(cell))
                ))
            ]
            pairs = [
                f"{name}: {cell}" if name else cell
                for name, cell in zip(names[1:], cells[1:])
                if cell.strip()
            ]
            name = next((_plain_cell(cell).rstrip(":： ") for cell in cells if _plain_cell(cell)), "")
            if name.casefold() in TOTALS and (family is not None or elsewhere is not None) and not any(
                sign.isalnum() for cell in row.cells for sign in cell
            ):
                # A row of a table of stages that begins with this word, without a number or a criterion of its own.
                row.cells, row.passed = [], f"the row {name!r} adds up the others and is no stage"
                index += 1
                continue
            row.marker = _table_row_marker(cells, header, family, numbered, criteria_column)
            row.refers = family is not None or elsewhere is not None
            if row.marker is not None:
                row.missing = [name for position, name in enumerate(header) if name and position and (
                    position >= len(cells) or position in columns and not cells[position].strip())]
            nameless = numbered and row.marker is not None and not (len(cells) > 1 and _plain_cell(cells[1])) and (
                _PLAIN_NUMBER.match(_plain_cell(cells[0])) is not None)
            if nameless:
                # "| 3 | | a page |": a number without a name may be a stage, or a row that was cut.
                row.candidate, row.marker = replace(row.marker, title=""), None
            if row.marker is not None and row.marker.id and not any(sign.isdigit() for sign in row.marker.id):
                # The same name again after another stage is another stage: Build, Test, Build.
                name = row.marker.id
                if name != last:
                    seen[name], last = seen.get(name, 0) + 1, name
                if seen[name] > 1:
                    row.marker = replace(row.marker, id=f"{name[:28]}-{seen[name]}")
            row.continues = family is not None and row.marker is None and not nameless
            if row.marker is not None or row.continues or nameless:
                row.shown = "\n".join(pairs)
            name = _plain_cell(cells[elsewhere if elsewhere is not None and elsewhere < len(cells) else 0])
            if family is None and row.marker is None and name:
                row.row_name = _is_name(name, STRONG_NAMES)
                if elsewhere is not None or row.row_name or _is_name(name, WEAK_NAMES):
                    row.candidate = _Marker("table", 0, _header_family(header, elsewhere), _name_id(name), name, name, False)
                    rows.append(row)
            index += 1
        if elsewhere is None and (len(rows) < 2 or not any(row.row_name for row in rows)) or len(
            {row.candidate.label for row in rows if row.candidate is not None}
        ) != len(rows):
            for row in rows:
                row.candidate = None
        for row in rows:
            if row.candidate is not None:
                row.shown = "\n".join(
                    f"{name}: {cell}" if name else cell for name, cell in zip(header, _cells(row.raw)) if cell.strip()
                )

    under = _underlined(lines)
    for line in lines:
        if line.kind != "text":
            continue
        heading, html = _HEADING.match(line.raw), _HTML_HEADING.match(line.raw)
        if heading is not None or html is not None or line.number in under:
            line.kind = "heading"
            if heading is not None:
                line.level, said = len(heading.group(1)), heading.group(2) or ""
            elif html is not None:
                line.level, said = int(html.group(1)), _HTML_TAG.sub("", html.group(2)).strip()
            else:
                line.level, said = under[line.number], line.raw.strip()
            line.content = heading_text(said)
            content, _ = _unbold(_bare_start(line.content))
            mark = _marks(_bare_start(content), strong=True, named=True)
            if mark is not None:
                line.marker = _Marker("heading", line.level, *mark[0], mark[1])
            else:
                bare = _bare_marker(content)
                if bare is not None:
                    line.marker = _Marker("heading", line.level, None, *bare, False)
            continue
        item = _LIST_ITEM.match(line.raw)
        if item is not None:
            line.kind = "list"
            line.indent = _indent(item.group("indent"))
            line.numbered = item.group("bullet")[0].isdigit()
            line.content = _SPACES.sub(" ", _CHECKBOX.sub("", item.group("content"))).strip()
            content, bold = _unbold(_bare_start(line.content))
            mark = _marks(_bare_start(content), strong=bold, named=bold or line.numbered)
            if mark is not None:
                line.marker = _Marker("list", 0, *mark[0], mark[1])
            continue
        line.indent = _indent(line.raw)
        line.content = _SPACES.sub(" ", line.raw).strip()
        content, bold = _unbold(_bare_start(line.content))
        mark = _marks(_bare_start(content), strong=bold, named=bold)
        if mark is not None:
            line.marker = _Marker("line", 0, *mark[0], bold and mark[1])
    return lines


# -- criteria -----------------------------------------------------------------


def _is_label(line: _Line) -> bool:
    """Whether a line introduces acceptance criteria ("Done when:")."""
    if line.kind not in ("heading", "list", "text"):
        return False
    content = line.content.strip()
    bold = _BOLD.match(content) is not None and content.endswith(("**", "__"))
    plain = content.strip("*_ ").strip()
    if not (line.kind == "heading" or bold or plain.endswith((":", "："))):
        return False
    if len(plain.split()) > LABEL_WORD_LIMIT:
        return False
    return _CRITERIA.search(plain) is not None


def _inline_criterion(line: _Line) -> str | None:
    """The criterion a line names after its own label: "Done when: the page loads"."""
    if line.kind not in ("list", "text", "heading"):
        return None
    label, delimiter, text = line.content.replace("：", ":").partition(":")
    label, text = label.strip("*_ "), text.strip().removeprefix("**").removeprefix("__").strip()
    if not delimiter or not text or len(label.split()) > LABEL_WORD_LIMIT or _CRITERIA.search(label) is None:
        return None
    return squeeze(text)


def _short_label(line: _Line) -> str | None:
    """The text of a short line that introduces what follows ("Performance:", "**Security**")."""
    if line.kind != "text":
        return None
    content = line.content.strip()
    bold = _BOLD.match(content) is not None and content.endswith(("**", "__"))
    plain = content.strip("*_ ").strip()
    if len(plain.split()) > LABEL_WORD_LIMIT or not (bold or plain.endswith((":", "："))):
        return None
    return plain.rstrip(":： ")


def _next_line(section: list[_Line], index: int) -> _Line | None:
    for place in range(index + 1, len(section)):
        if section[place].kind != "blank":
            return section[place]
    return None


def _holds(label: _Line, line: _Line) -> bool:
    """Whether a line can belong to what the label introduced: a heading holds the most, a list item the least."""
    if line.kind == "heading":
        return label.kind == "heading" and line.level > label.level
    return label.kind != "list" or line.indent > label.indent


class _Criteria:
    """The criteria of one block of text, and what stands among them and is not understood."""

    def __init__(self, implied: bool) -> None:
        self._found: list[list[str]] = []
        self._unread: list[tuple[int, list[str]]] = []
        #: The line that introduced the criteria; the level of an implied one is above every heading.
        self.label: _Line | None = _Line(0, "", "heading") if implied else None
        self.outer: list[tuple[_Line, bool, str, str]] = []  # the labels around it, with what held below each
        self.sure = True  # an item is a criterion; otherwise it is only kept as not read
        self.quiet = ""  # the label that is certainly about something else and stands above the line
        self.group_of: list[str] | None = None  # the one entry of a group that is most likely about something else
        self.passed: list[tuple[int, str]] = []
        self.context = ""
        self.last: list[str] | None = None  # what a wrapped line goes on with
        self.items = 0
        self.rows = False  # the items are the rows of the table that is being read

    def begin(self, line: _Line, *, sure: bool = True, context: str = "") -> None:
        if self.label is not None and _holds(self.label, line) and (line.kind == "list" or self.label.kind != line.kind):
            self.outer.append((self.label, self.sure, self.context, self.quiet))
        self.label, self.sure, self.context, self.last, self.items = line, sure, context, None, 0
        self.quiet, self.group_of, self.rows = "", None, False

    def close(self, line: _Line) -> None:
        """End the labels that cannot hold the line; the one around them goes on."""
        while self.label is not None and not _holds(self.label, line):
            self.label, self.last, self.group_of, self.items, self.rows = None, None, None, 1, False
            if self.outer:
                self.label, self.sure, self.context, self.quiet = self.outer.pop()

    def add(self, line: _Line, text: str) -> None:
        if not text.strip():
            return
        if self.sure and not self.quiet:
            self.last = [text]
            self._found.append(self.last)
        else:
            self.leave(line, f"{self.context}: {text}" if self.context else text)
        self.items += 1

    def found(self, texts: list[str]) -> None:
        self._found += [[text] for text in texts]

    def leave(self, line: _Line, text: str) -> None:
        if not text.strip():
            return
        if self.quiet:
            self.pass_over(line, f"stands under {self.quiet!r} among the criteria")
        elif self.group_of and sum(map(len, self.group_of)) < GROUP_SIZE:
            self.group_of.append("| " + text.removeprefix(f"{self.context}: "))
            self.last = self.group_of
        else:
            self.last = [text]
            self._unread.append((line.number, self.last))
            if self.group_of is not None:
                self.group_of = self.last

    def pass_over(self, line: _Line, why: str) -> None:
        self.passed.append((line.number, why))
        self.last = None

    def group(self, name: str, *, firm: bool) -> None:
        """A sub-heading or a label inside the criteria.

        Under a sub-heading of a section of criteria its items are criteria.
        Under a short label they may be, so they are kept as not read; a group
        that is most likely about something else is kept as one entry. Notes
        and the like are passed over, and that is said.
        """
        self.last, self.items, self.rows, self.group_of = None, 0, False, None
        self.quiet = name if name.casefold() in QUIET else ""
        self.sure, self.context = firm, name
        if name.casefold() in NEUTRAL:
            self.sure, self.group_of = False, []

    def result(self) -> tuple[list[str], list[tuple[int, str]]]:
        return [squeeze(" ".join(parts)) for parts in self._found], [
            (number, squeeze(" ".join(parts))) for number, parts in self._unread
        ]


def _read_criteria(
    section: list[_Line], implied: bool = False, passed: list[tuple[int, str]] | None = None
) -> tuple[list[str], list[tuple[int, str]]]:
    """Criteria of one block of stage text, verbatim apart from white space, and what was not understood.

    Under a heading of criteria the items belong to them until a heading of
    the same or a higher level, nested ones and those under sub-headings as
    well. Under another label ("Done when:") the list belongs to them, over
    blank lines, code and wrapped lines, until a heading. A table counts only where it stands in
    place of the list. A paragraph, a quote, code, a table after the items,
    and what follows such a paragraph or a short label are no criterion and
    are not lost either: they come back with their line. What counts for
    nothing among the criteria (notes, a paragraph after the list) is named in
    ``passed`` with its line.
    """
    state = _Criteria(implied)
    if passed is not None:
        state.passed = passed
    blank = code = False
    table: list[str] | None = None  # the entry of the table that is being read
    for index, line in enumerate(section):
        if line.kind == "blank":
            blank = True
            continue
        was_blank, blank = blank, False
        if line.kind == "code":
            if state.label is not None and not code:
                end = index
                while end < len(section) and section[end].kind == "code":
                    end += 1
                body = [item.raw.strip() for item in section[index:end] if not _FENCE_OPEN.match(item.raw)]
                before = state.last
                if state.quiet:
                    for item in section[index:end]:
                        state.leave(item, "code")
                else:
                    state.leave(line, "code: " + " ".join(body))
                state.last = before  # an item may go on after its code
            code = True
            continue
        code = False
        if line.kind != "table":
            table, state.rows = None, False
        state.close(line)
        following = _next_line(section, index)
        listed = following is not None and following.kind == "list" and (
            line.kind != "list" or following.indent > line.indent
        )
        plain = line.content.strip("*_ ")
        inline = _inline_criterion(line)
        whole = line.kind == "list" and listed and len(plain.split()) <= LABEL_WORD_LIMIT and _CRITERIA.search(plain)
        if inline is not None and not _is_label(line):
            state.begin(line)
            state.add(line, inline)
            continue
        if _is_label(line) or whole:
            state.begin(line)
            continue
        if line.kind in ("text", "heading") and listed and _CRITERIA.search(plain) and (
            state.label is None or line.kind == "heading"
        ):
            state.begin(line, sure=False, context=plain.rstrip(":： "))  # a sentence about criteria before a list
            continue
        if line.kind == "table" and line.cells and (
            state.label is None or state.label.number == 0 and line.marker is not None
        ):
            state.found(line.cells)
            continue
        label = state.label
        if label is None:
            if line.kind in ("list", "text"):
                said = _unbold(line.content)[0]
                if _NAMED_CRITERION.match(said):
                    state.found([said])
                elif _CRITERIA.match(plain):  # "Done when the page loads": a sentence, and perhaps a criterion
                    state.leave(line, line.content)
                    state.last = None
            continue
        if line.kind == "heading":
            state.group(plain.rstrip(":： "), firm=True)
        elif line.kind == "list":
            state.add(line, line.content)
        elif line.kind == "table":
            if not line.table_row:
                state.rows = False  # another table begins
            if not line.fields or not line.table_row:
                continue
            text = line.fields[0][1] if len(line.fields) == 1 else "; ".join(
                f"{name}: {cell}" if name else cell for name, cell in line.fields)
            if table is None and state.sure and (not state.items or state.rows):
                state.add(line, text)
                state.rows, state.last = True, None
            elif table is not None:
                table.append("| " + text)
            else:
                before = state.last
                state.leave(line, f"table: {text}")
                table = state.last if state.last is not before else []
                state.last = None
        elif _short_label(line) is not None and line.indent == 0:
            state.group(str(_short_label(line)), firm=False)
        elif line.content.startswith(">"):
            state.leave(line, line.content.lstrip("> "))
            state.last = None
        elif state.last is not None and (not was_blank or line.indent > 0):
            state.last.append(line.content)
        elif state.items and label.kind != "heading":
            state.sure, state.context, state.group_of = False, "", None  # an ordinary paragraph after the list
            state.pass_over(line, "is a paragraph after the list of criteria")
        elif line.content.endswith((":", "：")) and listed:
            state.pass_over(line, "introduces the list below it")
        else:
            state.leave(line, line.content)
    return state.result()


# -- the decision ---------------------------------------------------------------


def _normalise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    return unicodedata.normalize("NFC", text)


def _is_step(marker: _Marker) -> bool:
    return marker.family in STEP_WORDS or marker.family is None and marker.id[:1] == "S"


def _skip_reproduction(lines: list[_Line], text: str) -> tuple[list[str], list[_Line]]:
    """Take the marks from the steps that reproduce a defect.

    The evidence for it, and the steps of a text that only looks like such a
    report: whether they are stages is asked. The steps end where a heading
    of the same level begins, where a marker has another form, and where the
    count starts again; what follows is read like any other text.
    """
    evidence: list[str] = []
    label: _Line | None = None
    form: str | None = None
    seen: set[str] = set()
    for line in lines:
        if line.kind in ("code", "blank"):
            continue
        plain = line.content.strip("*_ ")
        short = line.marker is None and len(plain.split()) <= LABEL_WORD_LIMIT + 2 and (
            line.kind == "heading" or plain.endswith((":", "："))
        )
        if short and REPRODUCE.search(plain):
            label, form, seen = line, None, set()
            evidence.append(f"line {line.number}: what follows reproduces a defect; its steps are not stages")
            continue
        if label is None:
            continue
        if line.kind == "heading" and (label.kind != "heading" or line.level <= label.level):
            label = None
            continue
        marker = line.marker
        if marker is None:
            if short and line.kind != "heading":
                label = None
            continue
        if not _is_step(marker) or form not in (None, marker.kind) or marker.id in seen:
            label = None
            continue
        form = marker.kind
        seen.add(marker.id)
        line.marker, line.step = None, True
    marked = [line for line in lines if line.marker is not None]
    if not marked or not all(_is_step(line.marker) and line.kind != "heading" for line in marked if line.marker):
        return evidence, []
    if EXPECTED.search(text) and ACTUAL.search(text):
        for line in marked:
            line.marker, line.step = None, True
        evidence.append("the text says what was expected and what happened: its steps reproduce a defect and are no "
                        "stages")
        return evidence, []
    return evidence, marked if DEFECT.search(text) else []


@dataclass
class _Found:
    """What one reading of the lines gave."""

    drafts: dict[str, _Draft]
    evidence: list[str]
    #: Lines that carry a marker in another form than the stages of the text.
    left: list[_Line]
    family: str | None
    primary: tuple[str, int] | None
    #: Lines that name a stage a second time with another title.
    repeated: list[_Line]
    #: The lines of criteria that belong to no single stage.
    common: list[_Line]


def _title_key(text: str) -> str:
    return squeeze(_NUMBERING.sub("", _bare_start(text))).strip("*_ ").casefold()


@dataclass(frozen=True)
class _Form:
    """The form in which a text marks its stages, with the stages it marks in that form."""

    primary: tuple[str, int]
    ids: frozenset[str]
    titles: dict[str, str]  # the title of each stage, folded, and its identifier
    names: dict[str, str]  # the title of each stage
    places: dict[str, int]  # the line of each stage
    parts: list[int]  # the headings above the level of the stages: each begins another part of the document


def _main_form(lines: list[_Line]) -> _Form | None:
    """How the text marks its stages.

    The first marker decides, except where an overview (a table, a list)
    stands before sections of the same stages: the sections then hold the
    titles and the text. A table or a list with more stages than there are
    sections stays the one that counts.
    """
    marked = [line.marker for line in lines if line.marker is not None]
    if not marked:
        return None
    first = marked[0]
    forms: dict[tuple[str, int], dict[str, str]] = {}
    for marker in marked:
        if marker.family in (None, first.family) or first.family is None:
            forms.setdefault((marker.kind, marker.level), {}).setdefault(marker.id, marker.title)
    choice = (first.kind, first.level)
    if first.kind != "heading":
        for form in sorted(forms, key=lambda item: (("heading", "line", "list", "table").index(item[0]), item[1])):
            stages = {name for name in forms[form] if any(sign.isdigit() for sign in name)}
            better = form[0] == "heading" or first.kind == "table" and form[0] != "table"
            if better and len(stages) > 1 and not stages < set(forms[choice]):
                choice = form
                break
    stages = {name: title for name, title in forms[choice].items() if name}
    titles: dict[str, str] = {}
    for name, title in stages.items():
        if title:
            titles.setdefault(_title_key(title), name)
    places: dict[str, int] = {}
    for line in lines:
        if line.marker is not None and (line.marker.kind, line.marker.level) == choice:
            places.setdefault(line.marker.id, line.number)
    parts = [line.number for line in lines if line.kind == "heading" and line.level < choice[1]]
    return _Form(choice, frozenset(stages), titles, stages, places, parts)


def _known_stages(text: str, form: _Form) -> list[str]:
    """The stages a cell names ("1", "P2", "Phase 1 and 2", "Setup, API", "all"); empty when one is not known."""
    if _title_key(text) in form.titles:
        return [form.titles[_title_key(text)]]
    words = _HEADER_WORD.sub(" ", text)
    if squeeze(words).casefold() in ALL:
        return sorted(form.ids)
    found: list[str] = []
    for part in _LISTED.split(words):
        name = _title_key(part)
        if not name:
            continue
        span = re.fullmatch(r"p?([0-9]{1,3})\s*[-–—]\s*p?([0-9]{1,3})", name)
        number = re.fullmatch(r"[#№]?\s*(p?[0-9]{1,4}(?:\.[0-9]{1,3}){0,2})", name)
        if span is not None and int(span[1]) <= int(span[2]) <= int(span[1]) + 50:
            names = [f"P{value}" for value in range(int(span[1]), int(span[2]) + 1)]
        elif number is not None:
            names = ["P" + number[1].removeprefix("p")]
        else:
            names = [form.titles.get(name, "")]
        if any(item not in form.ids for item in names):
            return []
        found += names
    return list(dict.fromkeys(found))


def _another(line: _Line, marker: _Marker, title: str, form: _Form) -> bool:
    """Whether a marker with the number of a stage names something else: its title shares no word with the title there.

    The cell of a table that is no title (a state, a goal) says so only when
    the sections stand in another part of the document than the table.
    """
    def words(text: str) -> set[str]:
        return {word.casefold() for word in re.findall(r"[^\W_]+", text) if any(sign.isalpha() for sign in word)}

    mine, other = words(marker.title), words(title)
    if not mine or not other or mine & other or any(a.startswith(b) or b.startswith(a) for a in mine for b in other):
        return False
    if marker.kind != "table" or marker.named:
        return True
    if form.primary[0] != "heading" or marker.id not in form.places:
        return False
    return bisect_left(form.parts, line.number) != bisect_left(form.parts, form.places[marker.id])


def _resolve_rows(lines: list[_Line], form: _Form | None) -> None:
    """Let the rows of a table that name a stage of the text, by its marker or its title, mean that stage."""
    if form is None or form.primary[0] == "table":
        return
    for line in lines:
        marker = line.marker or line.candidate
        if line.kind != "table" or marker is None or marker.id in form.ids and line.marker is not None:
            continue
        known = _known_stages(marker.label, form) or (
            [form.titles[_title_key(marker.title)]] if marker.named and _title_key(marker.title) in form.titles else [])
        if len(known) == 1:
            if line.marker is None:  # another column speaks about the stage: the row gives it no title
                marker = replace(marker, title="", named=False)
            line.marker, line.candidate = replace(marker, id=known[0], family=None), None
        elif known:  # it speaks about several stages and is none itself
            line.marker = line.candidate = None


class _Numbers:
    """Gives a stage without a number the one after every number the text uses."""

    def __init__(self, lines: list[_Line]) -> None:
        used = (line.marker.id for line in lines if line.marker is not None)
        self._last = max((int(name[1:]) for name in used if re.fullmatch(r"P[0-9]{1,4}", name)), default=0)

    def next(self) -> str:
        self._last += 1
        return f"P{self._last}"


def _collect(lines: list[_Line], form: _Form | None, promoted: frozenset[int] = frozenset()) -> _Found:
    """The stages of the text. A line whose number is in ``promoted`` marks one whatever its form is."""
    evidence: list[str] = []
    drafts: dict[str, _Draft] = {}
    left: list[_Line] = []
    given: dict[tuple[str, str], str] = {}
    primary = form.primary if form is not None else None
    numbers = _Numbers(lines)
    waiting: dict[str, list[tuple[list[_Line], bool]]] = {}  # the text of an overview before its stages
    family: str | None = None
    current: list[_Line] | None = None
    current_level = 0
    row: _Draft | None = None
    repeated: list[_Line] = []
    common: list[_Line] = []
    shared: int | None = None  # the level of a heading of criteria outside every stage, 0 for another label

    for line in lines:
        if line.kind == "heading" and shared is not None and line.level <= shared:
            shared = None
        chosen = line.number in promoted
        marker = (line.candidate or line.marker) if chosen else line.marker
        if marker is not None and not marker.id:
            # The last stage, or one that has only a name: the next number, and the same one when it is named again.
            key = (marker.label.casefold(), marker.title.casefold())
            marker = replace(marker, id=given.get(key) or numbers.next())
        else:
            key = None
        if marker is not None:
            compatible = marker.family is None or family is None or marker.family == family
            name = _KIND_NAMES[marker.kind]
            accepted = chosen or primary is None or ((marker.kind, marker.level) == primary and compatible)
            if not accepted and compatible and marker.id not in drafts and form is not None and marker.id in form.ids:
                section: list[_Line] = []
                waiting.setdefault(marker.id, []).append((section, shared is not None))
                if _another(line, marker, form.names.get(marker.id, ""), form):
                    repeated.append(line)
                evidence.append(f"line {line.number}: {name} {marker.label!r} names stage {marker.id}, which follows; its "
                                "text is added to that stage")
                if marker.kind == "table":
                    section.append(line)
                else:
                    current, current_level = section, marker.level
                continue
            if accepted or (marker.id in drafts and compatible):
                if family is None:
                    family = marker.family
                if key is not None:
                    given[key] = marker.id
                draft = drafts.get(marker.id)
                if draft is not None and accepted and not chosen and marker.kind != "table" and marker.title and (
                    draft.title and squeeze(marker.title).casefold() != squeeze(draft.title).casefold()
                ):
                    repeated.append(line)
                elif draft is not None and not accepted and form is not None and _another(line, marker, draft.title, form):
                    repeated.append(line)
                if draft is not None and marker.kind == "heading" and marker.title and draft.kind != "heading":
                    draft.title, draft.label, draft.kind = marker.title, marker.label, marker.kind
                if draft is None and marker.kind != "table":
                    shared = None
                if draft is None:
                    draft = drafts[marker.id] = _Draft(marker, line.number)
                    evidence.append(f"line {line.number}: {name} {marker.label!r} marks stage {marker.id}")
                else:
                    evidence.append(
                        f"line {line.number}: {name} {marker.label!r} names stage {marker.id} again; "
                        "its text is added to that stage"
                    )
                if accepted and marker.explicit:
                    draft.explicit = True
                if marker.kind == "table":
                    draft.open_section().append(line)
                    row = draft
                    if chosen:
                        current = None
                else:
                    current = draft.open_section(shared is not None)
                    current_level = marker.level
                continue
            left.append(line)
            evidence.append(
                f"line {line.number}: {name} {marker.label!r} looks like a stage marker in another form "
                "than the stages of this text; it is kept as text"
            )
            line = replace(line, shown=None)  # a table row with its first cell
        if line.continues and row is not None:
            row.sections[-1][0].append(line)
            continue
        if line.kind == "heading" and current is not None and (current_level == 0 or line.level <= current_level):
            current = None
        if current is not None:
            current.append(line)
            continue
        if _is_label(line) and line.kind in ("heading", "text"):
            if shared is None:
                shared = line.level
            common.append(line)
        elif shared is not None:
            common.append(line)
    for name, sections in waiting.items():
        if name in drafts:
            drafts[name].sections = [*sections, *drafts[name].sections]
    return _Found(drafts, evidence, left, family, primary, repeated, common)


def _nested(line: _Line, found: _Found) -> bool:
    """Whether a line stands below the form of the stages: a deeper heading, or anything under a stage of a heading."""
    if found.primary is None:
        return False
    kind, level = found.primary
    if line.kind == "heading":
        return kind != "heading" or line.level > level
    return kind == "heading"


def _siblings(lines: list[_Line], key: tuple[str, int]) -> list[_Line]:
    kind, level = key
    return [line for line in lines if (
        line.kind == "heading" and line.level == level if kind == "heading"
        else line.kind == ("list" if kind == "list" else "text") and line.indent == level
        and (kind == "list" or _BOLD.match(line.content) is not None)
    )]


def _between(lines: list[_Line], found: _Found, chosen: list[_Line], key: tuple[str, int]) -> list[_Line]:
    """The sections and items between places that may be stages: they are asked about with them."""
    picked = {line.number for line in chosen}
    row = _siblings(lines, key)
    marks = [place for place, line in enumerate(row) if line.number in picked or line.marker is not None]
    more = []
    for line in row[marks[0]:marks[-1] + 1] if marks else []:
        name = _clean_title(_NUMBERING.sub("", _bare_start(_unbold(line.content)[0])))
        if line.number in picked or line.marker is not None or line.step or not name or name.casefold() in NEUTRAL or (
            _CRITERIA.search(name) or REPRODUCE.search(name)
        ):
            continue
        head = re.split(r"[:：]", name, maxsplit=1)[0].strip()
        line.candidate = _Marker(key[0], line.level, None, _name_id(head), head, name, False)
        more.append(line)
    return more


def _beside(lines: list[_Line], unsure: list[_Line]) -> list[_Line]:
    """The sections beside places that may be stages which are not in the question themselves."""
    levels = {line.level for line in unsure if line.kind == "heading" and (line.candidate or line.marker)}
    picked = {line.number for line in unsure}
    return [
        line for line in lines
        if line.kind == "heading" and line.level in levels and line.level > 1 and line.marker is None
        and line.number not in picked and not _is_label(line) and not REPRODUCE.search(line.content)
        and _clean_title(_NUMBERING.sub("", _bare_start(line.content))).casefold() not in NEUTRAL
    ]


def _candidates(lines: list[_Line], found: _Found) -> list[_Line]:
    """The lines that may mark a stage of their own although nothing certain says so."""
    drafts = found.drafts
    chosen: list[_Line] = []
    times: dict[str, int] = {}
    for line in found.repeated:
        assert line.marker is not None
        name = line.marker.id
        times[name] = times.get(name, 1) + 1
        while f"{name}-{times[name]}" in drafts:
            times[name] += 1
        line.candidate = replace(line.marker, id=f"{name}-{times[name]}")
        chosen.append(line)
    nested = {line.number for line in lines if _nested(line, found)}
    for line in found.left:
        marker = line.marker
        assert marker is not None
        if marker.id in drafts or marker.family not in (None, found.family) and line.number in nested:
            continue
        if marker.id[:-1] in drafts and marker.id[-1:].isalpha() or any(
            marker.id[:place] in drafts for place, sign in enumerate(marker.id) if sign == "."
        ):
            continue  # a part of a stage that is marked
        if marker.family is None and marker.id[:1] not in {name[:1] for name in drafts}:
            continue
        chosen.append(line)

    taken = {line.number for line in chosen}
    for line in lines:
        if line.marker is not None or line.step or line.number in taken or line.kind not in ("heading", "list", "text"):
            continue
        content, bold = _unbold(_bare_start(line.content))
        match = _LOOSE.match(_NUMBERING.sub("", content))
        if match is None:
            continue
        family, count, rest = _HEADER_FAMILY.get(match.group("word").casefold()), match.group("count"), match.group("rest")
        numbers = [f"P{number}" for number in re.findall(r"[0-9]+", count)]
        if numbers and all(name in drafts for name in numbers) or line.number in nested and family != found.family:
            continue  # it speaks about stages that are there, or numbers the steps inside one
        delimiter = re.match(r"\s*(?:\([^()]*\)\s*)?(?:\+?\s*[:：,;→/–—-]|\+)", rest)
        if not numbers and (not drafts or family != found.family or delimiter is None):
            continue
        if not drafts and line.kind == "text" and not bold and delimiter is None:
            continue  # a sentence of a text without stages
        label = squeeze(match.group(0)[: match.end("count")] + (delimiter.group(0) if delimiter else "")).rstrip(" :：,;→–—-")
        title = _clean_title(rest[delimiter.end():] if delimiter else rest)
        identifier = numbers[0] if len(numbers) == 1 else _name_id(label)
        line.candidate = _Marker("heading" if line.kind == "heading" else "line", line.level, None, identifier, label,
                                 title or label, False)
        chosen.append(line)

    def named(line: _Line, content: str, kind: str) -> bool:
        """Whether the line begins with the name of a stage; ``line.candidate`` is then set."""
        first = _NAME_FIRST.match(content)
        if first is not None:
            rest = _REST.match(first.group("rest"))
            title = squeeze(first.group("title"))
            word = first.group("word") or first.group("cjk")
            wanted = found.family in (None, unicodedata.normalize("NFC", word).casefold())
            if wanted and rest is not None and title.split()[0].casefold() not in NO_NAMES and (
                not first.group("rest").strip() or rest.group("delimiter")
            ):
                label = squeeze(content[: first.start("rest")])
                line.candidate = _Marker(kind, line.level, None, _name_id(title), label,
                                         _clean_title(rest.group("title")) or title, False)
                return True
        head = re.split(r"[:：]|\s[-–—]\s", content, maxsplit=1)[0]
        head = re.sub(r"^[0-9]{1,2}[.)]\s+", "", head)
        if _is_name(head, STRONG_NAMES | WEAK_NAMES):
            name = _clean_title(head)
            line.candidate = _Marker(kind, line.level, None, _name_id(name), name,
                                     _clean_title(_NUMBERING.sub("", content)), False)
            line.row_name = _is_name(head, STRONG_NAMES)
        return False

    groups: dict[tuple[str, int], list[tuple[_Line, bool]]] = {}
    for line in lines:
        if line.marker is not None or line.candidate is not None or line.step or (
            line.kind not in ("heading", "list", "text")
        ):
            continue
        content, bold = _unbold(_bare_start(line.content))
        if line.kind == "text" and not bold:
            continue
        kind = "line" if line.kind == "text" else line.kind
        phrase = named(line, content, kind)
        if line.candidate is not None:
            groups.setdefault((kind, line.level or line.indent), []).append((line, phrase))
    promoted: list[tuple[str, int]] = []
    for key, members in groups.items():
        if found.primary is not None and key == found.primary:
            picked = [line for line, phrase in members if phrase or line.row_name]
            if key[0] == "heading":
                for line in picked:
                    line.usual = True  # asked about by itself (``_sections``)
                continue
            chosen += picked
            promoted += [key] if picked else []
        elif not drafts and (
            sum(1 for _, phrase in members if phrase) >= 2
            or len(members) >= 3 and any(line.row_name or phrase for line, phrase in members)
        ):
            chosen += [line for line, _ in members]
            promoted.append(key)
    for key in promoted:
        chosen += _between(lines, found, chosen, key)
    taken = {line.number for line in chosen}
    chosen += [line for line in _unnamed(lines, found) if line.number not in taken]
    chosen += [line for line in lines if line.kind == "table" and line.candidate is not None
               and not (drafts and (line.candidate.id in drafts or line.candidate.family not in (None, found.family)))]
    return sorted(chosen, key=lambda line: line.number)


def _name_of(line: _Line) -> str:
    return _clean_title(_NUMBERING.sub("", _bare_start(_unbold(line.content)[0]))).rstrip(":： ")


def _unnamed(lines: list[_Line], found: _Found) -> list[_Line]:
    """The items and the bold lines between stages in the same form that no rule reads as a stage.

    An item of the list of the stages counts always. A bold line counts only
    with criteria of its own, or where a number is missing: most of them
    are labels inside a stage.
    """
    if found.primary is None or found.primary[0] not in ("list", "line"):
        return []
    kind = found.primary[0]
    marked = [line for line in lines if line.kind in ("list", "text") and line.marker is not None
              and line.marker.kind == kind and line.marker.id in found.drafts]
    if len(marked) < 2:
        return []
    chosen: list[_Line] = []
    names = set(found.drafts)
    places = {line.number: place for place, line in enumerate(marked)}
    held: list[_Line] = []
    before: _Line | None = None
    for line in lines:
        if line.number in places:
            if before is not None and line.indent == before.indent:
                gap = bool(_missing(before, line, names))
                chosen += [item for item in held if kind == "list" or gap or _has_criteria(lines, item, line.number)]
            before, held = line, []
        elif line.kind == "heading":
            before, held = None, []
        elif before is not None and line.marker is None and line.candidate is None and not line.step and (
            line.indent == before.indent and line.kind == ("list" if kind == "list" else "text")
        ) and (kind == "list" or _BOLD.match(line.content) is not None and not _unbold(line.content)[0].endswith((":", "："))):
            name = _name_of(line)
            if name and name.casefold() not in NEUTRAL and not _is_label(line) and _inline_criterion(line) is None and (
                not REPRODUCE.search(name)
            ):
                held.append(line)
    for line in chosen:
        name = _name_of(line)
        head = re.split(r"[:：]", name, maxsplit=1)[0].strip()
        line.candidate = _Marker(kind, 0, None, _name_id(head), head, name, False)
    return chosen


def _has_criteria(lines: list[_Line], line: _Line, end: int) -> bool:
    """Whether a label of criteria stands below a bold line, before the next one and before line ``end``."""
    for item in lines[line.number:end - 1]:
        if _is_label(item) or _inline_criterion(item) is not None:
            return True
        if item.kind == "heading" or item.kind == "text" and _BOLD.match(item.content):
            return False
    return False


def _missing(before: _Line, after: _Line, names: set[str]) -> list[int]:
    """The numbers of stages that are nowhere in the text although the stages around them are ("P1", "P3")."""
    ids = [re.fullmatch(r"P([0-9]{1,3})", line.marker.id) if line.marker is not None else None for line in (before, after)]
    if ids[0] is None or ids[1] is None:
        return []
    return [number for number in range(int(ids[0][1]) + 1, int(ids[1][1])) if f"P{number}" not in names]


@dataclass
class _Section:
    """A heading of the level of the stages that marks none, with everything below it."""

    line: _Line
    title: str
    lines: list[_Line]
    asked: str | None = None  # why it may be a stage
    neutral: bool = False


def _sections(lines: list[_Line], found: _Found, taken: set[int], names: set[str]) -> tuple[list[_Section], list[tuple[int, str]]]:
    """The sections beside the stages, and the places where a number is missing and nothing stands there.

    Beside means the same level below the same parent. What a section holds
    decides, not its name: criteria, a list or a table of work make it a
    place that may be a stage; so does a missing number between the stages
    around it. A usual name of a section of text (Risks, Background) needs
    criteria of its own for that.
    """
    if found.primary is None or found.primary[0] != "heading":
        return [], []
    level = found.primary[1]
    left = {line.number for line in found.left}
    headings = [line for line in lines if line.kind == "heading" and line.level <= level]
    marked = {line.number for line in headings if line.level == level and line.marker is not None
              and line.number not in left}
    parents: dict[int, int] = {}
    path: list[_Line] = []
    for line in headings:
        while path and path[-1].level >= line.level:
            path.pop()
        parents[line.number] = path[-1].number if path else 0
        path.append(line)
    beside = {parents[number] for number in marked}
    ends = {line.number: following.number for line, following in zip(headings, headings[1:])}
    sections: list[_Section] = []
    row: list[_Line | _Section] = []
    for line in headings:
        if line.level != level or parents[line.number] not in beside:
            continue
        if line.number in marked:
            row.append(line)
        elif not line.step and line.number not in taken and not REPRODUCE.search(line.content):
            name = _name_of(line)
            section = _Section(line, name, lines[line.number:ends.get(line.number, len(lines) + 1) - 1],
                               neutral=name.casefold() in NEUTRAL)
            if name:
                sections.append(section)
                row.append(section)
    holes: list[tuple[int, str]] = []
    before: _Line | None = None
    between: list[_Section] = []
    for item in [*row, None]:
        if isinstance(item, _Section):
            between.append(item)
            continue
        gone = _missing(before, item, names) if before is not None and item is not None else []
        open_places = [section for section in between if not _is_label(section.line)]
        if gone and open_places:
            for section in [one for one in open_places if not one.neutral] or open_places:
                section.asked = f"number {gone[0]} is missing between the stages around it"
        elif gone and item is not None and not any(before.number < number < item.number for number in taken):
            holes.append((item.number, f"number {', '.join(map(str, gone))} is missing before {item.marker.label!r}"
                          if item.marker is not None else ""))
        if before is None or item is None:
            # The criteria all stages share are read by themselves; only among the stages the heading is one more place.
            shared = {section.line.number for section in between if _is_label(section.line)}
            sections = [section for section in sections if section.line.number not in shared]
        for section in between:
            if section.asked is not None or _is_label(section.line):
                continue
            if section.line.usual:
                section.asked = "it has the usual name of one"
                continue
            section.asked = _holds_work(section, bare=before is not None and item is not None and not section.neutral and (
                _is_empty(lines, before, ends) or _is_empty(lines, item, ends)))
        before, between = item, []
    return sections, holes


def _is_empty(lines: list[_Line], line: _Line, ends: dict[int, int]) -> bool:
    return all(item.kind == "blank" for item in lines[line.number:ends.get(line.number, len(lines) + 1) - 1])


def _holds_work(section: _Section, *, bare: bool) -> str | None:
    """Why a section may be a stage by what stands in it; ``None`` when it is prose or speaks about the stages."""
    if any(_is_label(line) or _inline_criterion(line) is not None for line in section.lines if line.kind != "code"):
        return "it has criteria of its own"
    if section.neutral:
        return None
    named: int | None = None  # the indent of an item that names a stage: what is nested below it speaks about that one
    for line in section.lines:
        if line.kind == "list":
            if line.marker is not None:
                named = line.indent
            elif named is None or line.indent <= named:
                return "it has a list of its own"
        elif line.kind == "table":
            if line.table_row and not line.refers and line.fields:
                return "it has a table of its own"
        elif line.kind == "heading":
            named = None
    if bare and all(line.kind == "blank" for line in section.lines):
        return "it stands between stages without a text, as they do"
    return None


def _said(section: _Section) -> str:
    """The beginning of a section on one line, its title first."""
    parts, size = [], 0
    for line in section.lines:
        text = squeeze(line.raw.strip()) if line.kind != "blank" else ""
        if text and not (line.kind == "table" and not line.table_row):
            parts.append(text)
            size += len(text)
            if size > STAGE_TEXT:
                break
    return f"{section.title}: {' | '.join(parts)}"[:STAGE_TEXT] if parts else section.title


def _peers(
    lines: list[_Line], form: _Form | None, sections: list[_Section], group: set[int], names: set[str]
) -> list[Peer]:
    """The sections that may be stages, each with the stage it would be and what is left to answer when it is none."""
    asked = [section for section in sections if section.asked is not None]
    if not asked:
        return []
    used = set(names)
    for section in asked:
        known = section.line.candidate if section.line.usual else None
        made = (known.id if known is not None else _name_id(section.title)) or f"L{section.line.number}"
        name, number = made, 2
        while name in used:
            name, number = f"{made[:28]}-{number}", number + 1
        used.add(name)
        label, title = (known.label, known.title) if known is not None else (section.title, section.title)
        section.line.candidate = _Marker("heading", section.line.level, None, name, label, title, False)
    whole = _collect(lines, form, frozenset(group | {section.line.number for section in asked}))
    found = []
    for section in asked:
        marker = section.line.candidate
        assert marker is not None and section.asked is not None
        if marker.id not in whole.drafts:
            continue
        stage, left = whole.drafts[marker.id].build([])
        number = section.line.number
        unread = [{"line": number, "kind": "criteria", "stage": None, "text": f"{section.title}: {text}"}
                  for text in stage.criteria]
        unread += [{**item, "stage": None, "text": f"{section.title}: {item['text']}"} for item in left]
        unread.append({"line": number, "kind": "section", "stage": None, "text": _said(section)})
        found.append(Peer(number, section.asked, stage, tuple(unread),
                          "text" if section.neutral else "phase"))
    return found


def with_stage(stages: list[Any], new: Any) -> list[Any]:
    """``stages`` with ``new`` at its place in the source. Both as :class:`Stage` or as the state keeps them."""
    def line(stage: Any) -> int:
        return stage["line"] if isinstance(stage, dict) else stage.line

    place = next((index for index, stage in enumerate(stages) if line(stage) > line(new)), len(stages))
    return [*stages[:place], new, *stages[place:]]


def with_unread(entries: list[dict[str, Any]], more: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The entries with some more, in the order of the text and numbered anew."""
    return _numbered([{key: value for key, value in item.items() if key != "id"} for item in [*entries, *more]])


def _numbered(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The entries in the order of the text, each with the name by which a plan answers it."""
    ordered = sorted(entries, key=lambda item: item["line"])
    if len(ordered) > MAX_UNREAD:
        rest = ordered[MAX_UNREAD - 1:]
        hard = next((item for item in rest if item["kind"] not in SOFT), rest[0])
        ordered = [*ordered[:MAX_UNREAD - 1], {**hard, "line": rest[0]["line"], "stage": None, "text": (
            f"{len(rest)} more places from line {rest[0]['line']} to line {rest[-1]['line']} are not understood; read "
            "them in the text"
        )}]
    return [{"id": f"U{number}", **entry} for number, entry in enumerate(ordered, start=1)]


def _built(
    found: _Found, passed: list[tuple[int, str]] | None = None
) -> tuple[list[Stage], list[dict[str, Any]]]:
    """The stages, and what among their criteria and among the shared ones is not read."""
    passed = passed if passed is not None else []
    built = [draft.build(passed) for draft in found.drafts.values()]
    unread = [entry for _, left in built for entry in left]
    if built and found.common:
        shared, left = _read_criteria(found.common, passed=passed)
        known = {item for stage, _ in built for item in stage.criteria}
        numbers = {squeeze(line.content): line.number for line in found.common}
        entries = [(numbers.get(text, found.common[0].number), text) for text in shared if text not in known]
        unread += [{"line": number, "kind": "criteria", "stage": None, "text": text} for number, text in [*entries, *left]]
    return [stage for stage, _ in built], unread


def _told(passed: list[tuple[int, str]]) -> list[str]:
    """What was passed over and why; lines that follow each other for one reason are told of once."""
    ranges: list[tuple[int, int, str]] = []
    for number, why in sorted(passed):
        if ranges and ranges[-1][1:] in ((number - 1, why), (number, why)):
            ranges[-1] = (ranges[-1][0], number, why)
        else:
            ranges.append((number, number, why))
    return [f"{f'line {first}' if first == last else f'lines {first} to {last}'}: passed over: {why}"
            for first, last, why in ranges]


def _defect(found: _Found, doubtful: list[_Line], noted: list[str]) -> Detection:
    """Numbered steps in a text about a defect: they may reproduce it or say what to do, so the owner is asked."""
    stages, unread = _built(found)
    places = [{"line": line.number, "label": line.marker.label, "title": line.marker.title}
              for line in doubtful if line.marker is not None]
    evidence = [*noted, "the text is about a defect and numbers its steps: whether they are stages is asked"]
    return Detection("GOAL", [], evidence, False, places if len(stages) > 1 else [], stages if len(stages) > 1 else [],
                     alternative_unread=_numbered(unread), recommended="text")


def detect(text: str, *, from_plan_flag: bool = False) -> Detection:
    """The input mode of ``text`` by fixed rules; see the module description.

    ``from_plan_flag`` says that the text came from a file named as a plan.
    It never turns a specification into a plan: only stage markers do.
    """
    if not isinstance(text, str):
        raise ValidationError("the request is not text")
    text = _normalise(text)
    lines = _classify(text)
    noted, doubtful = _skip_reproduction(lines, text)
    form = _main_form(lines)
    _resolve_rows(lines, form)
    found = _collect(lines, form)
    if doubtful:
        return _defect(found, doubtful, noted)
    drafts, evidence = found.drafts, [*noted, *found.evidence]
    unsure = _candidates(lines, found)
    names = {*drafts, *(line.candidate.id for line in unsure if line.candidate is not None)}
    group = {line.number for line in unsure}
    sections, holes = _sections(lines, found, group, names)
    inside = {line.number for section in sections if section.asked is not None for line in section.lines}
    found.common = [line for line in found.common if line.number not in inside]
    ambiguous: list[dict[str, Any]] = []
    alternative: list[Stage] = []
    passed = [(line.number, line.passed) for line in lines if line.passed is not None]
    stages, unread = _built(found, passed)
    evidence += _told(passed)
    soft = [(number, "section", text) for number, text in holes]
    for section in sections:
        if section.asked is None:
            soft.append((section.line.number, "section", _said(section)))
            evidence.append(f"line {section.line.number}: the section {section.title!r} beside the stages is read as text; "
                            "the check of the plan has to name it")
    evidence += [f"line {number}: {text}" for number, text in holes]
    silent = {stage.id for stage in stages if not stage.criteria}
    for line in lines:
        if line.kind == "table" and line.marker is not None and line.missing and line.marker.id in silent:
            text = f"the row {line.marker.label!r} says nothing for {', '.join(map(repr, line.missing))}"
            soft.append((line.number, "cell", text))
            evidence.append(f"line {line.number}: {text}")
    extra = [{"line": number, "kind": kind, "stage": None, "text": text} for number, kind, text in soft]
    nameless = [line for line in unsure if line.kind == "table" and line.candidate is not None and not line.candidate.title]
    unread += [{"line": line.number, "kind": "criteria", "stage": None,
                "text": f"row {line.candidate.label} without a name: " + "; ".join(
                    f"{name}: {cell}" if name else cell for name, cell in line.fields)}
               for line in nameless if line.candidate is not None]
    unread += extra
    peers = _peers(lines, form, sections, group, names)
    for peer in peers:
        evidence.append(f"line {peer.line}: the section {peer.stage.title!r} stands beside the stages and {peer.why}; the "
                        "owner is asked whether it is one")
    other: list[dict[str, Any]] = []
    if unsure:
        whole = _collect(lines, form, frozenset(line.number for line in unsure))
        if len(whole.drafts) >= max(2, len(drafts) + 1):
            alternative, other = _built(whole)
            said = {stage.id: stage.criteria for stage in alternative}
            for line in unsure:
                marker = line.candidate or line.marker
                assert marker is not None
                place = {"line": line.number, "label": marker.label, "title": marker.title}
                criteria = said.get(marker.id, [])
                ambiguous.append({**place, "criteria": criteria} if criteria else place)
                evidence.append(f"line {line.number}: {marker.label!r} may be a stage of its own; the owner is asked")
            for kind, places in (("split", unsure), ("stage", _beside(lines, unsure))):
                other += [{"line": line.number, "kind": kind, "stage": None, "text": squeeze(line.content)}
                          for line in places if line.content and not (
                              kind == "stage" and found.primary == ("heading", line.level))]
            other += extra
    more = {"unread": _numbered(unread), "alternative_unread": _numbered(other)}

    if len(stages) >= 2:
        return Detection("PLAN", stages, [f"{len(stages)} stages are marked explicitly", *evidence], False, ambiguous,
                         alternative, peers=peers, **more)
    reasons = ["no line marks a stage with a stage word and a number or with a stage identifier"]
    if len(stages) == 1:
        only = next(iter(drafts.values()))
        if only.explicit and any(character.isdigit() for character in only.id):
            return Detection("PLAN", stages, ["one stage is marked with a stage word and a number", *evidence], False,
                             ambiguous, alternative, peers=peers, **more)
        reasons = [
            f"only one line looks like a stage marker ({only.label!r}), and a single marker counts only with "
            "a stage word and a number in a heading, a list item, a bold line or a table"
        ]
    known = set(found.evidence)
    reasons += [line for line in evidence if line not in known]

    visible = [line for line in lines if line.kind not in ("code", "blank")]
    numbered = sum(1 for line in visible if line.kind == "list" and line.numbered)
    bulleted = sum(1 for line in visible if line.kind == "list" and not line.numbered)
    headings = sum(1 for line in visible if line.kind == "heading")
    if numbered >= 2:
        reasons.append(
            f"a numbered list of {numbered} items without stage words: whether the order is mandatory is not known"
        )
    elif bulleted >= 2:
        reasons.append(f"a list of {bulleted} items without stage words")
    if headings:
        reasons.append(f"{headings} heading(s), none of which marks a stage")
    if not drafts and any(_ANY_STAGE_WORD.search(line.raw) for line in visible):
        reasons.append("a stage word occurs in the text, but not as the marker of a stage")
    if from_plan_flag:
        reasons.append("the text was given as a plan but names no stages: it is treated as a specification")
    if not visible:
        reasons.append("the text is empty")
    return Detection("GOAL", [], reasons, numbered >= 2, ambiguous, alternative,
                     alternative_unread=more["alternative_unread"])


# -- a plan given as a file -----------------------------------------------------


def _last_commit(root: Path, relative: str, runner: proc.Runner) -> str | None:
    """The commit that last changed the file, when it describes what was read.

    ``None`` for a file Git does not track or one with uncommitted changes:
    a commit must not be named as the version of a text it does not hold.
    """
    git = gitio.Git(str(root), runner=runner, env=proc.base_env({"GIT_LITERAL_PATHSPECS": "1"}))
    try:
        if not git.read_raw(["ls-files", "--error-unmatch", "--", relative]).ok:
            return None
        status = git.read_raw(["status", "--porcelain", "--untracked-files=no", "--", relative])
        if not status.ok or status.stdout.strip():
            return None
        log = git.read_raw(["log", "-1", "--format=%H", "--", relative])
    except GvidantoError:
        return None
    sha = log.stdout.strip()
    return sha if log.ok and _SHA.match(sha) else None


def load_plan_file(project: Path, path: str, *, runner: proc.Runner = proc.run) -> tuple[str, dict[str, Any]]:
    """Text of a plan file inside the project, and where it came from.

    A file that cannot be read is a :class:`SourceMissing` that names the
    needed source. Nothing is ever returned in place of the real content.
    """
    if not isinstance(path, str) or not path.strip() or "\x00" in path:
        raise SourceMissing("no plan file was named: give the path of the plan inside the project")
    root = Path(project)
    hint = "Add the file to the project or give the plan as text; nothing is assumed about its content."
    try:
        base = root.resolve()
        candidate = Path(path)
        resolved = (candidate if candidate.is_absolute() else base / candidate).resolve()
    except (OSError, ValueError) as exc:
        raise SourceMissing(f"the plan file cannot be found: {path}. {hint}") from exc
    if not base.is_dir():
        raise SourceMissing(f"the project directory cannot be read, so the plan file is missing: {path}. {hint}")
    if base not in resolved.parents:
        raise SourceMissing(f"the plan file must be a file inside the project: {path}. {hint}")
    if not resolved.is_file():
        raise SourceMissing(f"the plan file was not found: {path}. {hint}")
    try:
        data = resolved.read_bytes()
    except OSError as exc:
        raise SourceMissing(f"the plan file cannot be read: {path}. {hint}") from exc
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SourceMissing(f"the plan file is not UTF-8 text: {path}. {hint}") from exc
    if not text.strip():
        raise SourceMissing(f"the plan file is empty: {path}. {hint}")
    relative = resolved.relative_to(base).as_posix()
    source = {"path": relative, "sha256": sha256_bytes(data), "commit": _last_commit(base, relative, runner)}
    return text.replace("\r\n", "\n").replace("\r", "\n"), source
