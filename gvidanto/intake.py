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
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from gvidanto import gitio, proc
from gvidanto.criterion import CRITERIA as _CRITERIA, DIGITS, DIRECTION, HEAD_WORDS, Tail
from gvidanto.criterion import beyond_criteria as _beyond_criteria, is_open, split_tail
from gvidanto.errors import GvidantoError, SourceMissing, ValidationError
from gvidanto.stagewords import (
    ACTUAL,
    ALL,
    CJK_LAST,
    CJK_NUMBERS,
    CJK_WORDS,
    DEFECT,
    EXPECTED,
    HELD_WORDS,
    HOLDING_WORDS,
    LAST,
    NEGATIVE,
    NEUTRAL,
    NO_NAMES,
    ORDINALS,
    ORDINAL_WORDS,
    QUIET,
    REPRODUCE,
    SECTIONS,
    SHARED,
    STAGE_WORDS,
    STEP_WORDS,
    STRONG_NAMES,
    TASK_HEADERS,
    TITLE_HEADERS,
    TOTALS,
    WEAK_FAMILIES,
    WEAK_NAMES,
    cjk_number,
)
from gvidanto.state import is_phase_id
from gvidanto.textutil import one_break, sha256_bytes, squeeze

#: A label such as "Acceptance criteria for this phase:" is short. A longer
#: line that happens to contain one of the words is a sentence.
LABEL_WORD_LIMIT = 6

#: Entries of what is not understood that one plan has to answer.
MAX_UNREAD = 200
#: The characters of the text of a stage without a criterion, and of a section read as text, that are kept.
STAGE_TEXT = 500
#: The text of one stage that is kept word for word; a longer one says which lines are left out.
STAGE_BODY = 20_000
#: What the row about the text of a stage quotes in full; of a longer text every part gives its first line.
SAYS_FULL = 2000
SAYS_PARTS = 60
#: The words of a short line that may be a title, and the gaps in the numbers that are asked about.
TITLE_WORDS = 8
NAME_WORDS = 3
MAX_HOLES = 50
#: The entries only the check of the plan answers; more of them share one, with all their names.
MAX_SOFT = 60
_SENTENCE_END = ".!?,;:…。！？，；："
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
    rf"|(?i:{_ORDINAL})(?!\w)|[^\W\d_]{{2,20}}(?=\s*[:：])|(?:[?…]+|\.{{3}}|[-–—_]+|(?i:n/a|t\.b\.d\.?))(?=\s*[:：.]))(?P<rest>.*)$"
)
#: A stage word with something between it and a title that may be a placeholder for the number: "Phase `TBD`: Soil".
_OPEN_NUMBER = re.compile(
    rf"(?i:(?P<word>{'|'.join(sorted(map(re.escape, _HEADER_FAMILY), key=len, reverse=True))}))\s+(?P<count>[^:：]{{1,20}}?)\s*"
    r"(?=[:：])(?P<rest>.*)$")
#: "🚀 Phase 1", "1. Phase 1", "2.1) Phase 3": what may stand before a marker.
_NUMBERING = re.compile(r"^\d{1,3}(?:\.\d{1,3})*[.)]\s+")
#: More than one space says nothing in a line, and many of them make every pattern slow.
_SPACES = re.compile(r"[ \t]{2,}|\t")
_COUNTED = re.compile(r"^([0-9]{1,3})[.)]\s+(\S.*)$")
#: "AC1: the page loads", a criterion that says so by its own name.
_NAMED_CRITERION = re.compile(r"^(?:AC|KA|КП)[ -]?[0-9]{1,3}(?:\.[0-9]{1,3})*\s*[:.)–—-]\s*\S")
_ASIDE = re.compile(r"^\s*(\([^()]{1,60}\))\s*(?=[:：]|[-–—]\s|$)")
_FENCE_OPEN = re.compile(r"^\s*(?:(?:[-*+]|[0-9]{1,3}[.)])\s+)*(`{3,}|~{3,})(.*)$")
_REST = re.compile(r"^\s*(?P<delimiter>[:：]|[.)](?=\s|$)|[-–—](?=\s|$))?\s*(?P<title>.*)$")
_PLAIN_NUMBER = re.compile(rf"^(?P<number>{_NUMBER})\.?$")
_WORD_IN_TEXT = re.compile(rf"(?<!\w)(?i:{_WORDS})(?!\w)|[0-9]\s*(?:{'|'.join(CJK_WORDS)})|第")
_ANY_STAGE_WORD = re.compile(rf"(?<!\w)(?i:{_WORDS})(?!\w)")
_HEADER_WORD = re.compile("(?<!\\w)(?i:" + "|".join(
    sorted(map(re.escape, _HEADER_FAMILY), key=len, reverse=True)) + ")(?!\\w)")
#: "Week 1: Look", "1단계: 조사".
_ANY_COUNTED = re.compile(r"^(?:([^\W\d_]{2,20})\s+([0-9]{1,2})(?!\w)|([0-9]{1,2})([^\W\d_]{1,6})(?=\s*[:：.–—-]))")
#: The number of a row in a column for it: "3", "AC-3", "1.2".
_ROW_NUMBER = re.compile(r"[^\W\d_]{0,6}[-._ ]?[0-9]+(?:[-.][0-9]+)*[.)]?")
_TITLE_AND = re.compile(r"\s*(?:[,;/&+、，]|(?<!\w)(?:and|und|y|e|et|и|та|i|или|or)(?!\w))\s*")
#: What stands between the stages a cell names.
_LISTED = re.compile(r"\s*(?:[,;/&+、，]|(?<!\w)(?:and|und|y|e|et|и|та|i)(?!\w))\s*", re.IGNORECASE)
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*))?$")
#: "<h2>Phase 1</h2>" on one line, and "Phase 1" above a row of = or -.
_HTML_HEADING = re.compile(r"(?i)^ {0,3}<h([1-6])(?:\s[^<>]*)?>(.*)</h\1\s*>\s*$")
#: "<details><summary>Phase 1</summary>", a part of a page that opens, and "[Phase 1](a.md)" as a whole heading.
_SUMMARY = re.compile(r"(?i)^ {0,3}(?:<details(?:\s[^<>]*)?>\s*)?<summary(?:\s[^<>]*)?>(.*)</summary\s*>\s*$")
_LINKED = re.compile(r"^\[([^\[\]]+)\]\([^()\s]*\)$")
_HTML_TAG = re.compile(r"<[^<>]*>")
#: A line that is one emphasised phrase: "*Trial*", "<b>Trial</b>".
_WHOLE_LINE = re.compile(r"(?i)^(?:([*_])(?!\1)[^*_]{2,80}\1|<(b|strong|em|i)>[^<>]{2,80}</\2>)[:：]?$")
#: What may stand behind the bold words of a title: "**Trial** - two dry runs", "**Trial** (June)".
_BEHIND_BOLD = re.compile(r"^\s*[-–—:：,(\[→]")
_SPACE_SIGNS = re.compile("[\u00a0\u2007\u202f]")
_HTML_OPEN = re.compile(r"(?i)^\s*<h([1-6])(?:\s[^<>]*)?>(?!.*</h\1)")
_TIGHT_HEADING = re.compile(rf"^(\s{{0,3}}#{{1,6}})(?=(?i:{_WORDS})\s*[0-9])")
_QUOTED_STAGE = re.compile(rf"^\s*(?:> ?)+(?:[*_]{{1,2}}|[-*+] )?(?i:{_WORDS})\s*[0-9]")
#: "Phase 2", "этап 2", "第2阶段" anywhere in a line.
_WORD_AND_NUMBER = re.compile(
    rf"(?<!\w)(?i:{_WORDS})\s*[#№]?\s*[0-9]{{1,3}}(?![\w.,]?[0-9])|第\s*[0-9一二三四五六七八九十]{{1,3}}\s*(?:{'|'.join(CJK_WORDS)})")
_BR = re.compile(r"(?i)<br\s*/?>")
_NO_NAME = re.compile(
    r"^[./~]|[\\/`]|\w\.[A-Za-z][A-Za-z0-9]{0,4}$|^v?[0-9]+\.[0-9]+\.[0-9]+|^v[0-9]|^[0-9]{4}-[0-9]{2}|^--?\w|\w@\w")
#: The border of a table drawn with signs: "+----+----+", and below its head "+====+====+".
_GRID = re.compile(r"^\s*\+(?:[-=]+\+)+\s*$")
_QUOTED_HEADING = re.compile(r"^\s*(?:> ?)+#{1,6}\s+\S")
_UNDERLINE = re.compile(r"^ {0,3}(=+|-{2,})[ \t]*$")
#: "---" and "***" between two parts of a text.
_BREAK = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_LIST_ITEM = re.compile(r"^(?P<indent>[ \t]*)(?P<bullet>[-*+•–—]|\d{1,3}[.)]|[a-z][)])[ \t]+(?P<content>\S.*)$")
_CHECKBOX = re.compile(r"^\[[ xX]\][ \t]+")
_BOLD = re.compile(r"^(\*\*|__)(.+?)\1(.*)$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_CELL_SPLIT = re.compile(r"(?<!\\)\|")
_SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")

#: The kinds of ``unread`` that the check of the plan answers and the Planner need not.
SOFT = frozenset({"section", "cell", "unplaced", "besides", "outside"})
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
    text: str = ""  # what it says besides its title and its criteria, word for word and in its place among them
    says: dict[str, Any] | None = None  # the entry the check of the plan answers about that text
    held: tuple[int, ...] = ()  # the lines this entry quotes
    at: tuple[int, ...] = ()  # the line of each criterion
    lines: tuple[int, ...] = ()  # the lines it holds, its title and an overview of it included

    def to_dict(self) -> dict[str, Any]:
        """What the state keeps: the text as well, where it says more than the title and the criteria."""
        found = {"id": self.id, "label": self.label, "title": self.title, "criteria": list(self.criteria), "line": self.line}
        if self.criteria and len(self.at) == len(self.criteria):
            found["at"] = list(self.at)
        said = self.text or ("" if self.criteria else self.body)
        if self.title and said.partition(": ")[2] == self.title:
            said = ""  # the cell of a table that gave the title
        return {**found, "text": said} if said.strip() else found


@dataclass(frozen=True)
class Peer:
    """A section that stands beside the stages like one of them, and no rule reads as one: the owner is asked."""

    line: int
    why: str
    stage: Stage
    unread: tuple[dict[str, Any], ...]  # what the plan has to answer when it is no stage
    recommended: str = "phase"

    def to_dict(self) -> dict[str, Any]:
        """``inside`` is what the plan has to answer when it is a stage."""
        return {"line": self.line, "why": self.why, "stage": self.stage.to_dict(),
                "unread": [dict(item) for item in self.unread], "recommended": self.recommended,
                **({"inside": [dict(self.stage.says)]} if self.stage.says is not None else {})}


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
    #: only the check of the plan has to answer: ``section`` (a section read as text), ``cell`` (one that is missing) and
    #: ``unplaced`` (headings, rows, items and titles that are in none of all these, word for word).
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
    open: bool = False  # a placeholder ("TBD") or nothing stands where a table has the title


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
    table: int = 0  # the line of the head of the table a row stands in
    fallback: str = ""  # the name in a row of a table that is in no list of names
    counted: bool = False  # a row of a table that numbers its rows and has their names in the second column
    loose: bool = False  # a row without its number or without its name: it may be a stage or a row that was cut
    usual: bool = False  # a section beside the stages with the usual name of one, or "Launch phase"
    grouping: bool = False  # a row of a table of stages that only says a word in bold, where the others say more
    refers: bool = False  # a row of a table with a column of stages: it speaks about them
    missing: list[str] = field(default_factory=list)  # the columns a row of a table of stages says nothing for
    step: bool = False  # a step of a list that reproduces a defect
    whole: str = ""  # ``content`` with the criterion that was taken off it, where ``tail`` is set
    tail: Tail | None = None  # the criterion a line names behind its own title: "Harvest. Done when: it is in"
    holder: bool = False  # a milestone or a part that holds the phases of the text
    unnamed: bool = False  # a marker with a placeholder for its name
    within: int = -1  # the indent of the item a line of text belongs to
    overview: bool = False  # a row beside others that name the stages of the text: a table of times, most likely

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
        criteria: dict[str, int] = {}
        unread: list[dict[str, Any]] = []
        used: set[int] = set()
        for section, implied in self.sections:
            at: list[int] = []
            found, left = _read_criteria(section, implied, passed, used, at)
            for text, number in zip(found, at):
                criteria.setdefault(text, number)
            unread += [{"line": number, "kind": "criteria", "stage": self.id, "text": text} for number, text in left]
        blocks = ["\n".join(line.body_text for line in section).strip("\n") for section, _ in self.sections]
        body = "\n\n".join(block for block in blocks if block.strip())
        parts = [part for section, _ in self.sections for part in _parts_of(section, used)]
        kept = body
        if criteria and not parts and not unread and not any(_says_more(line, self) for section, _ in self.sections for line in section):
            kept = ""
        says, held = _says(self.id, parts, bool(criteria))
        return Stage(self.id, self.label, self.title, body, list(criteria), self.line, self._whole(kept), says, held, tuple(criteria.values()),
                     tuple(sorted({self.line, *(line.number for section, _ in self.sections for line in section)}))), unread

    def _whole(self, body: str) -> str:
        """The text as the state keeps it; a very long one names the lines that are left out."""
        if len(body) <= STAGE_BODY:
            return body
        kept = body[:STAGE_BODY].rpartition("\n")[0] or body[:STAGE_BODY]
        gone = body.count("\n") - kept.count("\n") or 1
        lines = [line for section, _ in self.sections for line in section]
        while lines[0].kind == "blank":
            lines.pop(0)
        while lines[-1].kind == "blank":
            lines.pop()
        size, first = 0, lines[-1].number
        for line in lines:
            size += len(line.body_text) + 1
            if size > len(kept) + 1:
                first = line.number
                break
        return f"{kept}\n[{gone} more lines of this phase, from line {first} to line {lines[-1].number} of the supplied document, are not shown here]"


@dataclass
class _Part:
    """A paragraph, a list, a block of code, a quotation or a table in the text of a stage that is no criterion."""

    kind: str
    lines: list[_Line]
    lead: bool = False  # it stands directly below the title of the stage

    @property
    def texts(self) -> list[str]:
        return [text for line in self.lines if (text := squeeze(line.raw)) and not (
            line.kind == "code" and _FENCE_OPEN.match(line.raw)) and any(sign.isalnum() for sign in text)]


def _says_more(line: _Line, draft: _Draft) -> bool:
    """Whether the row of a table says more about its stage than the title and the criteria."""
    said = {squeeze(cell) for cell in line.cells} | {draft.title, draft.label}
    return line.kind == "table" and line.table_row and any(
        _plain_cell(cell) not in said and cell not in said and not _no_cell(cell) for _, cell in line.fields)


def _parts_of(section: list[_Line], used: set[int]) -> list[_Part]:
    """What a stage says besides its criteria; a heading or a label goes with what it introduces."""
    parts: list[_Part] = []
    blank, first = True, True
    for line in section:
        said = line.kind != "blank" or line.passed is not None and any(sign.isalnum() for sign in line.raw)
        if not said:
            blank = True
            continue
        if line.number in used or line.shown is not None:  # a criterion, or the row that marks the stage
            blank, first = True, first and line.shown is not None
            continue
        kind = "text" if line.kind == "blank" else line.kind
        last = parts[-1] if parts and parts[-1].lines[-1].number == line.number - 1 or parts and blank else None
        title = kind == "heading" or kind == "text" and _BOLD.match(_bare_start(line.content)) is not None
        together = last is not None and (
            last.kind == kind and (not blank or kind == "list") and not title and not (
                kind == "text" and line.content.startswith(">") != last.lines[-1].content.startswith(">"))
            or last.kind == "heading" and len(last.lines) == 1 and kind != "heading"
            or kind == "list" and len(last.lines) == 1 and last.kind == "text" and _short_label(last.lines[0]) is not None
            or not blank and last.kind == "list" and kind == "text")
        if together and last is not None and all(number not in used for number in range(last.lines[-1].number, line.number)):
            last.lines.append(line)
            last.kind = kind if last.kind in ("heading", "text") else last.kind
        else:
            parts.append(_Part(kind, [line], lead=first))
        blank = first = False
    return [part for part in parts if part.texts]


def _says(stage: str, parts: list[_Part], judged: bool) -> tuple[dict[str, Any] | None, tuple[int, ...]]:
    """The entry about the text of a stage, and the lines it quotes; ``None`` where the title and the criteria are all.

    No entry is made for one plain paragraph directly below the title. A
    stage without a criterion has its text in its own row: a paragraph, a
    list or both need no second one.
    """
    if not parts:
        return None, ()
    lead = parts[0]
    plain = lead.lead and lead.kind == "text" and (
        (bold := _BOLD.match(_bare_start(lead.lines[0].content))) is None or is_usual_section(bold.group(2).rstrip(":： ")))
    size = sum(len(text) + 3 for part in parts for text in part.texts)
    if size <= SAYS_FULL and (
        plain and len(parts) == 1
        or not judged and (len(parts) == 1 or plain and len(parts) == 2 and parts[1].kind == "list"
                           and parts[1].lines[0].kind == "list")
    ):
        return None, ()
    return _quoted(f"besides its title and criteria, phase {stage} says", "besides", stage, parts)


def _quoted(head: str, kind: str, stage: str | None, parts: list[_Part]) -> tuple[dict[str, Any], tuple[int, ...]]:
    """An entry that quotes parts of the text by number, and the lines it stands for. Of a long text every part gives
    its first line; what is left out is counted."""
    size = sum(len(text) + 3 for part in parts for text in part.texts)
    quoted = []
    for number, part in enumerate(parts[:SAYS_PARTS], start=1):
        texts = part.texts
        if size > SAYS_FULL and len(texts) > 1:
            texts = [texts[0][:200], f"and {len(texts) - 1} more lines, up to line {part.lines[-1].number}"]
        quoted.append(f"({number}) " + " | ".join(texts if size <= SAYS_FULL else [text[:200] for text in texts]))
    if len(parts) > SAYS_PARTS:
        quoted.append(f"and {len(parts) - SAYS_PARTS} more parts, lines {parts[SAYS_PARTS].lines[0].number} to "
                      f"{parts[-1].lines[-1].number}")
    held = tuple(line.number for part in parts for line in part.lines)
    return {"line": held[0], "kind": kind, "stage": stage, "parts": min(len(parts), SAYS_PARTS), "last": held[-1],
            "text": f"{head}: " + "; ".join(quoted)}, held


def _outside(lines: list[_Line], covered: set[int], marks: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """The entries for the text that is in no phase and that nothing names yet: paragraphs, code, quotations.

    What stands between two phases (``marks``: their lines and names) has an
    entry of its own, the rest of the document shares one.
    """
    rest = [line for line in lines if line.number not in covered and not (line.kind == "code" and _FENCE_OPEN.match(line.raw))
            and not (_is_label(line) and not _beyond_criteria(line.content))]
    if not any(line.kind != "blank" or line.passed is not None for line in rest):
        return []
    spots = [line for line, _ in marks]
    groups: dict[int, list[_Line]] = {}
    for line in rest:
        place = bisect_left(spots, line.number)
        groups.setdefault(place if 0 < place < len(spots) else 0, []).append(line)
    entries = []
    for place, group in sorted(groups.items()):
        parts = _parts_of([replace(line, shown=None) if line.shown is not None else line for line in group], set())
        if parts:
            head = f"between the phases {marks[place - 1][1]} and {marks[place][1]}, in none of them, the plan says" if place else (
                "outside the phases the plan says")
            entries.append(_quoted(head, "outside", None, parts)[0])
    return entries


def _covered(
    lines: list[_Line], given: dict[int, str | None], told: set[int], entries: Iterable[dict[str, Any]]
) -> set[int]:
    """The lines a phase or an entry gives back. The head of a table goes with its rows."""
    said: dict[int, str] = {}
    for entry in entries:
        said[entry["line"]] = f"{said.get(entry['line'], '')} {entry['text']}"
    found = set(told)
    for line in lines:
        if line.kind == "table" and line.passed is not None and not line.table_row:
            found.add(line.number)
        if line.kind == "table" and not line.table_row and any(item.table_row for item in lines[line.number:line.number + 3]) or given.get(line.number, "") is None or (
            line.number in given or line.number in said
        ) and _spoken(line.raw) <= _spoken(f"{given.get(line.number) or ''} {said.get(line.number, '')}"):
            found.add(line.number)
    return found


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
    match = _WORD_MARKER.match(content.translate(DIGITS))
    if not match:
        return None
    tail, note = content[match.start("rest"):], ""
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
    return family, identifier, squeeze(content[:match.end("label")]), _clean_title(rest.group("title") + note)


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
        match = pattern.match(content.translate(DIGITS))
        if match is None:
            continue
        rest = _REST.match(content[match.start("rest"):])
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
    text = _BR.sub(" ", cell).strip().strip("*_`").strip()
    linked = _LINKED.match(text)
    return squeeze(linked.group(1) if linked is not None else text)


def _no_cell(cell: str) -> bool:
    """Whether a cell says nothing: empty, a dash, "TBD"."""
    return is_open(_plain_cell(cell))


def _implausible(name: str) -> bool:
    """Whether the first cell of a row names a file, a path, a command, a version or a date, and so no stage."""
    return _NO_NAME.search(name) is not None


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
    # "| Phase | Owner | Name |": the column that says it holds the names has the title, wherever it stands.
    called = next((index for index, name in enumerate(header) if index >= 1 and index != criteria_column
                   and _plain_cell(name).casefold() in TITLE_HEADERS), None)
    if called is not None:
        others = [cells[called] if called < len(cells) else ""]
    place = called if called is not None else next(
        (index for index, cell in enumerate(cells) if index >= 1 and index != criteria_column and cell.strip()), 0)
    heads = _plain_cell(header[place]).casefold() if 0 < place < len(header) else ""
    titled = heads in TITLE_HEADERS or _HEADER_WORD.search(heads) is not None
    # A row that gives no title of its own is titled by its first other cell.
    fallback = _clean_title(others[0]) if others else ""
    if not any(sign.isalpha() for sign in fallback) and any(sign.isalpha() for sign in first):
        fallback = first  # "| Launch | 2 |": the cell is a number, not a title

    def marker(stage_family: str | None, identifier: str, label: str, title: str, explicit: bool) -> _Marker:
        if is_open(title) and (is_open(fallback) if fallback else called is not None and len(cells) > 1):
            return _Marker("table", 0, stage_family, identifier, label, "", explicit, False, True)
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
    number = _PLAIN_NUMBER.match(first.translate(DIGITS))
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
    headed = False
    for place in range(start, len(lines) - 1):
        line, below = lines[place], lines[place + 1]
        headed = headed or line.kind == "text" and _HEADING.match(line.raw) is not None
        if line.kind != "text" or below.kind not in ("text", "blank") or place and lines[place - 1].kind == "text" or (
            _HEADING.match(line.raw) or _LIST_ITEM.match(line.raw) and not (
                _NUMBERING.match(line.raw) and below.raw.startswith("==")) or line.raw.lstrip().startswith((">", "|"))
        ):
            continue
        rule = _UNDERLINE.match(below.raw)
        if rule is not None:
            # Only the first heading of the document may be its title; every other one is on one level, however underlined.
            title = rule.group(1)[0] == "=" and not headed and (
                _marks(_bare_start(_unbold(line.raw.strip())[0]), strong=True, named=True) is None)
            found[line.number], headed = 1 if title else 2, True
            below.kind = "blank"
    return found


def _name_column(header: list[str], body: list[list[str]], counted: int) -> int | None:
    """The column with the names of the stages in a table whose column of stages stands behind it and holds numbers.

    ``None`` when that column has names itself, or a number twice: the rows are then parts of the stages.
    """
    numbers = [_plain_cell(cells[counted]).casefold() for cells in body if counted < len(cells) and not _no_cell(cells[counted])]
    bare = [text for text in numbers if _PLAIN_NUMBER.match(text) or (mark := _word_marker(text, strong=True)) is not None
            and not mark[3] or _ROW_NUMBER.fullmatch(text)]
    if not numbers or len(bare) < len(numbers) or len(set(numbers)) < len(numbers) or len(numbers) * 2 < len(body):
        return None
    fit = []
    for position, name in enumerate(header):
        cells = [_plain_cell(row[position]) for row in body if position < len(row) and not _no_cell(row[position])]
        if position != counted and not _CRITERIA.search(name) and _plain_cell(name).casefold() not in _NUMBER_HEADERS and (
            2 * len(cells) > len(body) and len({cell.casefold() for cell in cells}) == len(cells)
            and all(any(sign.isalpha() for sign in cell) for cell in cells)
        ):
            fit.append(position)
    return next((position for position in fit if _plain_cell(header[position]).casefold() in TITLE_HEADERS | TASK_HEADERS),
                fit[0] if fit else None)


def _column_order(header: list[str]) -> list[int]:
    """The columns of a table in the order they are read in: criteria in the first one go behind the stages."""
    order = list(range(len(header)))
    counts = any(_plain_cell(cell).casefold() in _NUMBER_HEADERS or _HEADER_WORD.search(cell) for cell in header[1:])
    return [*order[1:], 0] if counts and _CRITERIA.search(header[0]) and not _HEADER_WORD.search(header[0]) else order


def _no_row(cells: list[str], header: list[str]) -> str | None:
    """Why a line of a table is no row of it: its head again, as an export repeats it on every page, or its rule."""
    said = [_plain_cell(cell).casefold() for cell in cells]
    if any(said) and said == [_plain_cell(cell).casefold() for cell in header]:
        return "it repeats the head of its table"
    if any(cells) and all(re.fullmatch(r"[\s:=–—-]*", cell) for cell in cells):
        return "it is a line between the rows of a table"
    return None


def _new_head(lines: list[_Line], place: int, header: list[str], order: list[int]) -> bool:
    """Whether another table begins at a line without a blank line before it: a head of its own above a rule."""
    if place + 1 >= len(lines) or not _TABLE_RULE.match(lines[place + 1].raw) or "--" not in lines[place + 1].raw or (
            "|" not in lines[place].raw or _TABLE_RULE.match(lines[place].raw)):
        return False
    cells = [_plain_cell(cell).casefold() for cell in _cells(lines[place].raw)]
    if len(cells) < 2 or cells == [_plain_cell(header[order.index(position)]).casefold() for position in range(len(order))]:
        return False
    return any(cell in _HEADER_FAMILY or cell in _NUMBER_HEADERS for cell in cells)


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
            and ("|" in rule.raw and _TABLE_RULE.match(rule.raw) is not None or _GRID.match(rule.raw) is not None)
        )
        header = _cells(head.raw) if is_table else []
        if len(header) < 2:
            index += 1
            continue
        order = _column_order(header)
        header = [header[position] for position in order]

        def cells_of(raw: str, order: list[int] = order) -> list[str]:
            """The cells of a row in the order the table is read in."""
            cells = _cells(raw)
            if order[0] == 0:
                return cells
            cells += [""] * (len(order) - len(cells))
            return [*(cells[position] for position in order), *cells[len(order):]]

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
        ahead: list[str] = []
        body: list[list[str]] = []
        for place in range(index + 2, len(lines)):
            line = lines[place]
            if line.kind != "text" or "|" not in line.raw and _GRID.match(line.raw) is None or _new_head(lines, place, header, order):
                break
            if "|" in line.raw and _no_row(cells_of(line.raw), header) is None:
                body.append(cells_of(line.raw))
                ahead.append(_plain_cell(body[-1][0]))
        said = [cell for cell in ahead if not is_open(cell)]
        beside_name = _name_column(header, body, elsewhere) if elsewhere is not None else None
        if (family is not None or elsewhere is not None) and not numbered and (
            2 * sum(map(_implausible, said)) >= max(1, len(said)) if elsewhere is None else False
        ):
            family = elsewhere = None  # "| Part | Job |" about files: only the word in its head looks like a stage
        rows: list[_Line] = []
        columns = [position for position, cell in enumerate(header) if position >= 1 and _CRITERIA.search(cell)]
        criteria_column = columns[0] if columns else None
        # Where the first column holds numbers only, the next one that is no criterion holds the names.
        bare = [cell for cell in said if _PLAIN_NUMBER.match(cell) or (mark := _word_marker(cell, strong=True) or _ordinal_marker(
            cell)) is not None and not mark[3] or (single := _bare_marker(cell)) is not None and not single[2]]
        named_in = next((position for position in range(1, len(header)) if position not in columns
                         and _plain_cell(header[position]).casefold() in TITLE_HEADERS), None)
        named_in = named_in or next((position for position in range(1, len(header)) if position not in columns), None)
        if family is None or numbered or named_in is not None and not (
            _plain_cell(header[named_in]).casefold() in TITLE_HEADERS or 2 * len(bare) >= max(1, len(said))):
            named_in = None
        listed = 1 if family is None and elsewhere is None and second in TITLE_HEADERS | TASK_HEADERS and (
            first in _NUMBER_HEADERS or bool(said) and len(bare) == len(said)) else 0
        others: list[_Line] = []  # the rows whose names are in no list
        worded = 0
        seen: dict[str, int] = {}  # the named stages of this table and how often each began
        last = ""
        head.kind = rule.kind = "table"
        head.table = head.number
        index += 2
        while index < len(lines) and lines[index].kind == "text" and (
            "|" in lines[index].raw or _GRID.match(lines[index].raw) is not None
        ) and not _new_head(lines, index, header, order):
            row = lines[index]
            if "|" not in row.raw:
                row.kind = "table"
                index += 1
                continue
            cells = cells_of(row.raw)
            row.passed = _no_row(cells, header)
            if row.passed is not None:
                row.kind = "table"
                index += 1
                continue
            row.kind, row.table_row, row.table = "table", True, head.number
            if family is not None and _no_cell(cells[0]):
                cells[0] = ""
            if numbered and len(cells) > 1 and _no_cell(cells[1]):
                cells[1] = ""
            names = [*header, *[""] * (len(cells) - len(header))]  # a row may have more cells than the head
            row.cells = [squeeze(cells[column]) for column in columns if column < len(cells) and not is_open(cells[column])]
            own = [found for position in range(min(2, len(cells))) if family is not None and position not in columns
                   and (found := split_tail(cells[position], item=True)) is not None]
            for found in own:  # "| 1 | Harvest. Done when: it is in |"
                cells = [found.head if split_tail(cell, item=True) == found else cell for cell in cells]
                row.cells += [found.said] if not is_open(found.said) else []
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
            ] + [f"{found.label} {found.said}" for found in own]
            name = next((_plain_cell(cell).rstrip(":： ") for cell in cells if _plain_cell(cell)), "")
            if name.casefold() in TOTALS and (family is not None or elsewhere is not None) and not any(
                sign.isalnum() for cell in row.cells for sign in cell
            ):
                # A row of a table of stages that begins with this word, without a number or a criterion of its own.
                row.cells, row.passed = [], f"the row {name!r} adds up the others and is no stage"
                index += 1
                continue
            row.marker = _table_row_marker(cells, header, family, numbered, criteria_column)
            row.grouping = row.marker is not None and family is not None and sum(map(bool, map(str.strip, cells))) == 1 and (
                bool(cells[0].strip()) and _marks(_plain_cell(cells[0]), strong=True, named=True) is None
                and not _PLAIN_NUMBER.match(_plain_cell(cells[0]).translate(DIGITS))
                and _BOLD.match(cells[0]) is not None and any(
                    sum(1 for cell in other if cell.strip()) > 1 and _BOLD.match(other[0]) is None for other in body))
            if row.grouping:
                row.marker = None
            row.refers = family is not None or elsewhere is not None
            if row.marker is not None:
                row.missing = [name for position, name in enumerate(header) if name and position and (
                    position >= len(cells) or position in columns and is_open(cells[position]))]
            nameless = numbered and row.marker is not None and not (len(cells) > 1 and _plain_cell(cells[1])) and (
                _PLAIN_NUMBER.match(_plain_cell(cells[0])) is not None)
            nameless = nameless or row.marker is not None and row.marker.open
            if nameless:
                # "| 3 | | a page |": a number without a name may be a stage, or a row that was cut.
                row.candidate, row.marker, row.loose = replace(row.marker, title=""), None, True
            elif not cells[0] and named_in is not None and named_in < len(cells) and not _no_cell(cells[named_in]):
                # "| | Trial | it ran |": the number is missing and the name is there.
                name = _clean_title(_plain_cell(cells[named_in]))
                row.candidate = _Marker("table", 0, family, _name_id(name) or f"L{row.number}", name, name, False)
                row.loose, nameless = True, True
            if row.marker is not None and row.marker.id and not any(sign.isdigit() for sign in row.marker.id):
                # The same name again after another stage is another stage: Build, Test, Build.
                name = row.marker.id
                if name != last:
                    seen[name], last = seen.get(name, 0) + 1, name
                if seen[name] > 1:
                    row.marker = replace(row.marker, id=f"{name[:28]}-{seen[name]}")
            row.continues = family is not None and row.marker is None and not nameless and not row.grouping
            if row.marker is not None or row.continues or nameless:
                row.shown = "\n".join(pairs)
            place = elsewhere if elsewhere is not None and elsewhere < len(cells) else listed if listed < len(cells) else 0
            name = _plain_cell(cells[place])
            worded += family is None and row.marker is not None and row.marker.family is not None
            if beside_name is not None and beside_name < len(cells) and not _no_cell(cells[beside_name]):
                # "| Trial | 2 | it ran |": the number stands behind the name.
                number, name = name if not _no_cell(name) else "", _clean_title(_plain_cell(cells[beside_name]))
                mark = _table_row_marker([number], [""], _header_family(header, elsewhere), False, None) if number else None
                made = mark.id if mark is not None else _name_id(name) or f"L{row.number}"
                row.marker, row.loose = None, not number
                row.candidate = _Marker("table", 0, _header_family(header, elsewhere), made, number or name, name, False)
                rows.append(row)
            elif family is None and row.marker is None and name and not _no_cell(name) and not _implausible(name):
                row.row_name = _is_name(name, STRONG_NAMES)
                if elsewhere is not None or row.row_name or _is_name(name, WEAK_NAMES):
                    row.candidate = _Marker("table", 0, _header_family(header, elsewhere), _name_id(name), name, name, False)
                    rows.append(row)
                elif any(sign.isalpha() for sign in name):
                    others.append(row)
                    row.fallback, row.counted = name, listed == 1
            index += 1
        if elsewhere is None and (worded >= 2 or len(rows) >= 2 and any(row.row_name for row in rows)):
            # Some rows are stages by their words or their usual names: the others may be as well.
            for row in others:
                name = row.fallback
                row.candidate = _Marker("table", 0, None, _name_id(name) or f"L{row.number}", name, name, False)
            rows = sorted([*rows, *others], key=lambda row: row.number)
        if elsewhere is None and worded < 2 and (len(rows) < 2 or not any(row.row_name for row in rows)) or len(
            {row.candidate.label for row in rows if row.candidate is not None}
        ) != len(rows):
            for row in rows:
                row.candidate = None
        for row in rows:
            if row.candidate is not None:
                row.shown = "\n".join(
                    f"{name}: {cell}" if name else cell for name, cell in zip(header, cells_of(row.raw)) if cell.strip()
                )

    under = _underlined(lines)
    items: list[int] = []  # the indents of the items around a line
    for line in lines:
        if line.kind == "table":
            items = []
        if line.kind != "text":
            continue
        heading, html = _HEADING.match(line.raw), _HTML_HEADING.match(line.raw)
        folded = _SUMMARY.match(line.raw)
        if heading is not None or html is not None or folded is not None or line.number in under:
            line.kind, items = "heading", []
            if heading is not None:
                line.level, said = len(heading.group(1)), heading.group(2) or ""
            elif html is not None:
                line.level, said = int(html.group(1)), _HTML_TAG.sub("", html.group(2)).strip()
            elif folded is not None:
                line.level, said = 6, _HTML_TAG.sub("", folded.group(1)).strip()
            else:
                line.level, said = under[line.number], line.raw.strip()
            linked = _LINKED.match(said.strip())
            said = linked.group(1) if linked is not None else said
            line.content = heading_text(said)
            _take_tail(line)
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
            if line.indent - 1 in items:
                line.indent -= 1  # one space more nests nothing below "- "
            while items and items[-1] >= line.indent:
                items.pop()
            items.append(line.indent)
            line.numbered = item.group("bullet")[0].isdigit()
            line.content = _SPACES.sub(" ", _CHECKBOX.sub("", item.group("content"))).strip()
            _take_tail(line)
            content, bold = _unbold(_bare_start(line.content))
            mark = _marks(_bare_start(content), strong=bold, named=bold or line.numbered)
            if mark is not None:
                line.marker = _Marker("list", 0, *mark[0], mark[1])
            continue
        line.indent = _indent(line.raw)
        if not line.indent:
            items = []
        line.within = max((indent for indent in items if indent < line.indent), default=-1)
        line.content = _SPACES.sub(" ", line.raw).strip()
        _take_tail(line)
        content, bold = _unbold(_bare_start(line.content))
        if not bold and re.fullmatch(r"([*_])(?!\1)[^*_]{2,120}\1", content):
            content, bold = content[1:-1].strip(), True  # "*Phase 1: Soil*"
        mark = _marks(_bare_start(content), strong=bold, named=bold)
        if mark is not None:
            line.marker = _Marker("line", 0, *mark[0], bold and mark[1])
    for number in under:
        if lines[number - 1].level == 1 and (lines[number - 1].tail is not None or _names_a_criterion(lines, number)):
            lines[number - 1].level = 2  # it is no title of the document: it has criteria of its own, as a part has
    # "Phase 2: TBD" has no name yet: whether it is a phase, and which, is asked, unless another line names it.
    known = {line.marker.id for line in lines if line.marker is not None and not is_open(line.marker.title)}
    for line in lines:
        if line.marker is not None and line.kind != "table" and line.marker.title and is_open(line.marker.title):
            line.marker = replace(line.marker, title="")
            if line.marker.id not in known:
                line.candidate, line.marker, line.unnamed = line.marker, None, True
    return lines


def _take_tail(line: _Line) -> None:
    """Take the criterion off a line that names one behind its own title; ``content`` is the title then.

    "- Harvest. Done when: it is in" reads like "- Harvest" with "Done when: it is in" on the next line. A long
    line outside a list that marks no stage is a paragraph and stays whole.
    """
    if line.content.startswith((">", "|")):
        return
    found = split_tail(line.content, item=line.kind == "list")
    if found is None:
        return
    marked = _marks(_bare_start(_unbold(_bare_start(found.head))[0]), strong=True, named=True) is not None
    if marked or line.kind == "list" or len(found.head.split()) <= HEAD_WORDS:
        line.whole, line.content, line.tail = line.content, found.head, found


def _below(line: _Line) -> _Line:
    """The criterion of a line as the line below it that it stands for."""
    assert line.tail is not None
    label = line.tail.label if line.tail.label.endswith((":", "：")) else f"{line.tail.label}:"
    return _Line(line.number, squeeze(f"{line.tail.label} {line.tail.said}"), "text", indent=line.indent + 1,
                 content=squeeze(f"{label} {line.tail.said}"), within=line.indent if line.kind == "list" else -1)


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


def _shared_label(line: _Line) -> bool:
    """Whether the label of a criterion says that it is about all of the work."""
    label = line.content.replace("：", ":").partition(":")[0]
    return any(word in SHARED for word in re.findall(r"[^\W\d_]+", label.casefold()))


def _judges(line: _Line) -> bool:
    """Whether a line says that something is a criterion, for itself or for what follows."""
    return _is_label(line) or _inline_criterion(line) is not None or line.tail is not None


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
    if label.kind == "text" and line.kind == "list" and line.indent <= label.within:
        return False  # the label stands in an item, and this is the next one beside it
    return label.kind != "list" or line.indent > label.indent


class _Criteria:
    """The criteria of one block of text, and what stands among them and is not understood."""

    def __init__(self, implied: bool) -> None:
        self._found: list[list[str]] = []
        self.at: list[int] = []  # the line of each criterion
        self._unread: list[tuple[int, list[str]]] = []
        #: The line that introduced the criteria; the level of an implied one is above every heading.
        self.label: _Line | None = _Line(0, "", "heading") if implied else None
        self.outer: list[tuple[_Line, bool, str, str]] = []  # the labels around it, with what held below each
        self.sure = True  # an item is a criterion; otherwise it is only kept as not read
        self.quiet = ""  # the label that is certainly about something else and stands above the line
        self.group_of: list[str] | None = None  # the one entry of a group that is most likely about something else
        self.passed: list[tuple[int, str]] = []
        self.used: set[int] = set()  # the lines that are criteria, introduce them, or stand in an entry
        self.context = ""
        self.last: list[str] | None = None  # what a wrapped line goes on with
        self.items = 0
        self.said = False  # the label said its criterion on its own line: a list below it is no part of the criteria
        self.rows = False  # the items are the rows of the table that is being read

    def begin(self, line: _Line, *, sure: bool = True, context: str = "") -> None:
        if self.label is not None and _holds(self.label, line) and (line.kind == "list" or self.label.kind != line.kind):
            self.outer.append((self.label, self.sure, self.context, self.quiet))
        self.label, self.sure, self.context, self.last, self.items = line, sure, context, None, 0
        if line.kind != "heading" or not _beyond_criteria(line.content):
            self.used.add(line.number)
        self.quiet, self.group_of, self.rows, self.said = "", None, False, False

    def close(self, line: _Line) -> None:
        """End the labels that cannot hold the line; the one around them goes on."""
        while self.label is not None and not _holds(self.label, line):
            self.label, self.last, self.group_of, self.items, self.rows = None, None, None, 1, False
            self.said = False
            if self.outer:
                self.label, self.sure, self.context, self.quiet = self.outer.pop()

    def add(self, line: _Line, text: str) -> None:
        if not text.strip():
            return
        if self.sure and not self.quiet and is_open(text):  # "Done when: TBD" is a criterion that is missing
            self.leave(line, f"a criterion is still open: {text}")
        elif self.sure and not self.quiet:
            self.last = [text]
            self._found.append(self.last)
            self.at.append(line.number)
            self.used.add(line.number)
        else:
            self.leave(line, f"{self.context}: {text}" if self.context else text)
        self.items += 1

    def found(self, line: _Line, texts: list[str]) -> None:
        self._found += [[text] for text in texts]
        self.at += [line.number] * len(texts)

    def leave(self, line: _Line, text: str) -> None:
        if not text.strip():
            return
        if self.quiet:
            self.pass_over(line, f"stands under {self.quiet!r} among the criteria")
            return
        self.used.add(line.number)
        if self.group_of and sum(map(len, self.group_of)) < GROUP_SIZE:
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
    section: list[_Line], implied: bool = False, passed: list[tuple[int, str]] | None = None, used: set[int] | None = None,
    at: list[int] | None = None,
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
    ``passed`` with its line. ``at`` gets the line of each criterion.
    """
    state = _Criteria(implied)
    if at is not None:
        state.at = at
    if passed is not None:
        state.passed = passed
    if used is not None:
        state.used = used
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
                    state.used.update(item.number for item in section[index:end])
                state.last = before  # an item may go on after its code
            code = True
            continue
        code = False
        if line.kind != "table":
            table, state.rows = None, False
        state.close(line)
        if state.said and line.kind in ("list", "table") and state.label is not None:
            # "Done when: it is in" and a list below it: tasks, most likely. They are the text of the stage, or say it themselves.
            state.label, state.last, state.said = None, None, False
            if state.outer:
                state.label, state.sure, state.context, state.quiet = state.outer.pop()
                state.close(line)
        following = _next_line(section, index)
        listed = following is not None and following.kind == "list" and (
            line.kind != "list" or following.indent > line.indent
        )
        plain = line.content.strip("*_ ")
        inline = _inline_criterion(line)
        if line.tail is not None:
            if state.label is not None and line.kind == "list":
                state.add(line, line.whole)  # an item among criteria says all of it
                continue
            # A part of the text with a criterion of its own. Its name is no criterion: it stays in the text.
            before = line.number in state.used
            state.begin(line)
            state.add(line, line.tail.said)
            state.said = bool(line.tail.said)
            if not before:
                state.used.discard(line.number)
            continue
        whole = line.kind == "list" and listed and len(plain.split()) <= LABEL_WORD_LIMIT and _CRITERIA.search(plain)
        if inline is not None and not _is_label(line):
            state.begin(line)
            state.add(line, inline)
            state.said = True
            if _shared_label(line):
                state.used.discard(line.number)  # "Overall acceptance: ..." may be about more than this stage: a row says so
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
            state.found(line, line.cells)
            continue
        label = state.label
        if label is None:
            if line.kind in ("list", "text"):
                said = _unbold(line.content)[0]
                if _NAMED_CRITERION.match(said):
                    state.found(line, [said])
                    state.used.add(line.number)
                elif _CRITERIA.match(plain):  # "Done when the page loads": a sentence, and perhaps a criterion
                    state.leave(line, line.content)
                    state.last = None
            continue
        if line.kind == "heading":
            state.group(plain.rstrip(":： "), firm=True)
            if is_usual_section(plain.rstrip(":： ")) and not state.quiet:
                state.used.add(line.number)
        elif line.kind == "list":
            state.add(line, line.content)
        elif line.kind == "table":
            if not line.table_row:
                state.rows = False  # another table begins
            if not line.table_row and not state.quiet:
                state.used.add(line.number)
            if not line.fields or not line.table_row:
                continue
            text = line.fields[0][1] if len(line.fields) == 1 else "; ".join(
                f"{name}: {cell}" if name else cell for name, cell in line.fields)
            if table is None and state.sure and (not state.items or state.rows):
                state.add(line, text)
                state.rows, state.last = True, None
            elif table is not None:
                table.append("| " + text)
                state.used.add(line.number)
            else:
                before = state.last
                state.leave(line, f"table: {text}")
                table = state.last if state.last is not before else []
                state.last = None
        elif _short_label(line) is not None and line.indent == 0:
            state.group(str(_short_label(line)), firm=False)
            if listed and not state.quiet:
                state.used.add(line.number)  # the entries below it name it
        elif line.content.startswith(">"):
            state.leave(line, line.content.lstrip("> "))
            state.last = None
        elif state.last is not None and (not was_blank or line.indent > 0) and not (
                following is not None and following.indent <= line.indent and following.kind in ("text", "list")
                and _names_a_criterion([following], 0) and not line.content[:1].islower()
                and line.content[-1:] not in _SENTENCE_END and len(line.content.split()) <= TITLE_WORDS):
            state.last.append(line.content)
            state.used.add(line.number)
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
    text = DIRECTION.sub("", one_break(text).lstrip("\ufeff"))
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
    if not marked or not all(_is_step(line.marker) and line.kind not in ("heading", "table") for line in marked if line.marker):
        return evidence, []
    if EXPECTED.search(text) and ACTUAL.search(text):
        for line in marked:
            line.marker, line.step = None, True
        evidence.append("the text says what was expected and what happened: its steps reproduce a defect and are no "
                        "stages")
        return evidence, []
    return evidence, marked if DEFECT.search(text) else []


def _parents_of_steps(lines: list[_Line]) -> list[_Line]:
    """The headings of a text whose only marks are steps that count anew under each: "Task 1" with Step 1 to 5, "Task 2".

    The steps are parts of them and lose their marks. Nothing is done where
    another line marks a stage, or where the steps reproduce a defect.
    """
    marked = [line for line in lines if line.marker is not None]
    if not marked or any(
        line.marker is None or line.marker.family not in STEP_WORDS - {"stage", "part"} or line.kind == "table" for line in marked
    ):
        return []
    form = marked[0].kind, marked[0].level
    if any((line.kind, line.level) != form for line in marked):
        return []
    above: list[_Line] = []
    steps: dict[int, list[str]] = {}
    for line in lines:
        if line.marker is None and line.kind == "heading":
            above = [*(item for item in above if item.level < line.level), line]
        if line.marker is None:
            if REPRODUCE.search(line.content) and line.kind != "code":
                return []
            continue
        parent = next((item for item in reversed(above) if line.kind != "heading" or item.level < line.level), None)
        if parent is None:
            return []
        steps.setdefault(parent.number, []).append(line.marker.id)
    parents = [line for line in lines if line.number in steps]
    level = parents[0].level
    if len(parents) < 2 or any(line.level != level for line in parents) or len({found[0] for found in steps.values()}) > 1:
        return []
    for line in marked:
        line.marker, line.step = None, True
    chosen = [line for line in lines[parents[0].number - 1:parents[-1].number]
              if line.kind == "heading" and line.level == level and not is_usual_section(_name_of(line))]
    used: set[str] = set()
    for line in chosen:
        _mark_as_candidate(line, "heading")
        assert line.candidate is not None
        if line.candidate.id in used:
            line.candidate = replace(line.candidate, id=f"L{line.number}")
        used.add(line.candidate.id)
    return chosen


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
    #: The lines that mark a stage or name one again.
    marks: set[int]
    #: The stage each of these lines gave its name or its text to.
    where: dict[int, str]
    #: The lines of ``common`` that are criteria, introduce them, or stand in an entry.
    used: set[int] = field(default_factory=set)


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
    family: str | None = None  # the stage word of the first of them


def _set_unrelated_aside(lines: list[_Line]) -> None:
    """Take the marks from the rows of tables that only have a stage word in their head, where others are stages.

    "| Part | Job |" beside "## Phase 1" and "## Phase 2" is about
    something else. A table keeps its marks when a row has a stage word of
    its own, or when it speaks with the word of the stages.
    """
    said: dict[str, set[str]] = {}
    for line in lines:
        marker = line.marker
        if marker is not None and marker.kind != "table" and marker.family is not None:
            said.setdefault(marker.family, set()).add(marker.id or f"{marker.label} {marker.title}".casefold())
    strong = {family for family, names in said.items() if len(names) >= 2}
    tables: dict[int, list[_Line]] = {}
    for line in lines:
        if line.table and (line.marker is not None or line.candidate is not None or line.continues):
            tables.setdefault(line.table, []).append(line)
    families: dict[int, str | None] = {}
    for head, rows in tables.items():
        marks = [mark for row in rows if (mark := row.marker or row.candidate) is not None]
        own = any(_WORD_IN_TEXT.search(mark.label) for mark in marks)
        families[head] = None if own else next((mark.family for mark in marks if mark.family is not None), None)
    if not strong - WEAK_FAMILIES:
        # No line outside the tables says what the stages are: a table about parts or steps gives way to one of stages.
        better = {family for head, family in families.items() if family is not None and family not in WEAK_FAMILIES
                  and len(tables[head]) >= 2}
        better |= {mark.family for head, family in families.items() if family is None and len(tables[head]) >= 2
                   for row in tables[head] if (mark := row.marker) is not None and mark.family is not None}
        strong = strong or better
        if not better:
            strong = set() if not said else strong
    for head, family in families.items():
        if strong and family is not None and family not in strong:
            for row in tables[head]:
                row.marker = row.candidate = row.shown = None
                row.continues = row.loose = False
                row.missing = []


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
    if first.kind != "heading" and first.family in WEAK_FAMILIES:
        # Steps in a list before the phases of the plan say nothing about its form.
        names: dict[str, set[str]] = {}
        for marker in marked:
            if marker.kind == "heading" and marker.family is not None and marker.family not in WEAK_FAMILIES:
                names.setdefault(marker.family, set()).add(marker.id)
        first = next((marker for marker in marked if marker.kind == "heading" and marker.family is not None
                      and len(names.get(marker.family, ())) >= 2), first)
    if first.kind == "heading" and first.family in WEAK_FAMILIES:
        # "### Step 1" below a part without a mark, and later "## Phase 2": the steps are parts of the phases there too.
        first = next((marker for marker in marked if marker.kind == "heading" and marker.level < first.level
                      and marker.family in HELD_WORDS), first)
    if first.family in HOLDING_WORDS:
        # "# Milestone 2: Payments" above "## Phase 1" and "## Phase 2": the milestone holds the phases and is none.
        held: dict[str, set[tuple[str, str]]] = {}
        for marker in marked:
            if marker.family in HELD_WORDS and marker.family is not None:
                held.setdefault(marker.family, set()).add((marker.id, marker.title))
        first = next((marker for marker in marked if len(held.get(marker.family or "", ())) >= 2), first)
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
    family = next((marker.family for marker in marked if (marker.kind, marker.level) == choice and marker.family in (
        first.family, None)), None)
    return _Form(choice, frozenset(stages), titles, stages, places, parts, family)


def _set_holders_aside(lines: list[_Line], form: _Form | None) -> None:
    """Take the marks from the milestones and parts that hold the phases of the text: they are the sections around them.

    Without the mark a milestone is a section like any other: a row names it, and it is asked about when it has criteria
    of its own and no phase. Its number says nothing about the phase with the same one.
    """
    if form is None or form.family not in HELD_WORDS:
        return
    for line in lines:
        marker = line.marker
        if marker is not None and marker.family in HOLDING_WORDS and marker.kind in ("heading", "line") and (
            marker.kind != form.primary[0] or marker.level < form.primary[1]
        ):
            line.marker, line.holder = None, True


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
    _resolve_overviews(lines, form)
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


def _resolve_overviews(lines: list[_Line], form: _Form) -> None:
    """Let the rows of a table that name most of the stages in other words ("Discovery" for "Discovery (Week 1)") mean them.

    The names are compared in the order of the text: one holds all words of
    the other. What else stands in such a table is most likely no stage.
    """
    tables: dict[int, list[_Line]] = {}
    under: dict[int, str] = {}
    heading = ""
    for line in lines:
        if line.kind == "heading":
            heading = _name_of(line) if line.marker is None else ""
        elif line.table and (line.marker is not None or line.candidate is not None):
            tables.setdefault(line.table, []).append(line)
            under[line.table] = heading
    stages = [(name, _title_key(title), _words(title)) for name, title in form.names.items() if title]
    for head, rows in tables.items():
        if len(rows) > 2 * len(stages) + 20 or len(stages) > 500:
            continue  # no overview of these stages
        found: dict[int, str] = {}
        exact: set[str] = set()
        names: dict[int, str] = {}
        for row in rows:
            mark = row.marker or row.candidate
            assert mark is not None
            names[row.number] = mark.title if mark.title and mark.named and _PLAIN_NUMBER.match(mark.label) else mark.label
            known = _known_stages(mark.label, form)
            if known:
                found[row.number] = ""
                exact.update(known)
        after = 0
        for row in rows:
            said = _words(names[row.number])
            if row.number in found or not said:
                continue
            place = next((place for place in range(after, len(stages)) if stages[place][0] not in exact and (
                said <= stages[place][2] or stages[place][2] and stages[place][2] <= said)), None)
            if place is not None:
                found[row.number], after = stages[place][0], place + 1
        if 2 * len(found) < len(rows) or len(found) < 2:
            continue
        times = is_usual_section(under[head]) or _HEADER_WORD.search(under[head]) is not None or len(rows) == len(stages)
        for row in rows:
            mark = row.marker or row.candidate
            assert mark is not None
            if found.get(row.number):
                row.marker, row.candidate = replace(mark, id=found[row.number], family=None, title="", named=False), None
            elif row.number not in found and not any(sign.isdigit() for sign in mark.label):
                row.overview = times  # "Phase 3" that no other place has is no buffer


def _words(text: str) -> set[str]:
    return {word.casefold() for word in re.findall(r"[^\W\d_]{2,}", text)} or {text.casefold()} - {""}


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
    family = form.family if form is not None else None
    current: list[_Line] | None = None
    current_level = 0
    outer: tuple[list[_Line], int] | None = None  # the stage of a heading in which an item names another one
    row: _Draft | None = None
    repeated: list[_Line] = []
    common: list[_Line] = []
    marks: set[int] = set()
    where: dict[int, str] = {}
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
                marks.add(line.number)
                where[line.number] = marker.id
                waiting.setdefault(marker.id, []).append((section, shared is not None))
                if _another(line, marker, form.names.get(marker.id, ""), form):
                    repeated.append(line)
                evidence.append(f"line {line.number}: {name} {marker.label!r} names stage {marker.id}, which follows; its "
                                "text is added to that stage")
                if marker.kind == "table":
                    section.append(line)
                else:
                    if line.tail is not None:
                        section.append(_below(line))
                    outer = outer if current_level == 0 else (current, current_level) if current is not None else None
                    current, current_level = section, marker.level
                continue
            if accepted or (marker.id in drafts and compatible):
                marks.add(line.number)
                where[line.number] = marker.id
                if family is None:
                    family = marker.family
                if key is not None:
                    given[key] = marker.id
                draft = drafts.get(marker.id)
                if draft is not None and accepted and not chosen and (marker.kind != "table" or marker.named) and marker.title and (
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
                    if marker.kind == "heading":
                        outer = None
                    elif current_level:
                        outer = (current, current_level) if current is not None else None
                    current = draft.open_section(shared is not None)
                    current_level = marker.level
                    if line.tail is not None:
                        current.append(_below(line))
                continue
            left.append(line)
            evidence.append(
                f"line {line.number}: {name} {marker.label!r} looks like a stage marker in another form "
                "than the stages of this text; it is kept as text"
            )
            line = replace(line, shown=None)  # a table row with its first cell
        if (line.loose or line.grouping) and marker is None:
            row = None  # what continues it is not a part of the stage before
        if line.continues and row is not None:
            row.sections[-1][0].append(line)
            continue
        if line.kind == "heading" and current is not None and (current_level == 0 or line.level <= current_level):
            back = outer if current_level == 0 and outer is not None and line.level > outer[1] else None
            current, current_level = back if back is not None else (None, current_level)
            outer = None
        if line.shown is not None and marker is None and not line.continues:
            line = replace(line, shown=None)  # a row that marks nothing keeps its first cell
        if current is not None:
            current.append(line)
            continue
        if _is_label(line) and line.kind in ("heading", "text"):
            if shared is None:
                shared = line.level
            common.append(line)
        elif shared is not None or line.kind in ("list", "text") and _inline_criterion(line) is not None:
            common.append(line)
    for name, sections in waiting.items():
        if name in drafts:
            drafts[name].sections = [*sections, *drafts[name].sections]
    return _Found(drafts, evidence, left, family, primary, repeated, common, marks, where)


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
        if line.number in picked or line.marker is not None or line.step or not name or is_usual_section(name) or (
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
        and not is_usual_section(_clean_title(_NUMBERING.sub("", _bare_start(line.content))))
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

    chosen += [line for line in lines if line.unnamed and line.candidate is not None and line.candidate.id not in drafts]
    taken = {line.number for line in chosen}
    for line in lines:
        if line.marker is not None or line.unnamed or line.holder or line.step or line.number in taken or line.kind not in ("heading", "list", "text"):
            continue
        content, bold = _unbold(_bare_start(line.content))
        match = _LOOSE.match(_NUMBERING.sub("", content))
        if match is None:
            match = _OPEN_NUMBER.match(_NUMBERING.sub("", content))
            if match is None or not is_open(match.group("count")):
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
        if line.marker is not None or line.candidate is not None or line.holder or line.step or (
            line.kind not in ("heading", "list", "text")
        ):
            continue
        content, bold = _unbold(_bare_start(line.content))
        if line.kind == "text" and not bold:
            continue
        name = _name_of(line)
        if is_usual_section(name) and not _is_name(name, STRONG_NAMES | WEAK_NAMES):
            continue  # "Next steps" names no step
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
    chosen += [line for line in [*_unnamed(lines, found), *_counted_on(lines, found)] if line.number not in taken]
    chosen += [line for line in lines if line.kind == "table" and line.candidate is not None
               and not (drafts and not line.loose and (
                   line.candidate.id in drafts or line.candidate.family not in (None, found.family)))]
    for line in chosen:
        if line.loose and line.candidate is not None and line.candidate.id in drafts:
            line.candidate = replace(line.candidate, id=f"L{line.number}")
    return sorted({line.number: line for line in chosen}.values(), key=lambda line: line.number)


def _name_of(line: _Line) -> str:
    said = _HTML_TAG.sub("", line.content) if line.content.startswith("<") else line.content
    bold = _BOLD.match(said) if line.kind == "text" else None
    said = bold.group(2) if bold is not None else _unbold(said)[0]
    return _clean_title(_NUMBERING.sub("", _bare_start(said))).strip("*_").rstrip(":： ")


def _unnamed(lines: list[_Line], found: _Found) -> list[_Line]:
    """The items beside the stages of a list that no rule reads as a stage: between them, and before or behind them in
    the same list. What stands on the level of the stages is never the text of one of them without a question."""
    if found.primary is None or found.primary[0] != "list":
        return []
    chosen: list[_Line] = []
    held: list[_Line] = []  # the items since the last stage, or since the list began
    before: _Line | None = None
    joined = True  # no paragraph parts the last stage, or the beginning of the list, from here
    behind: list[_Line] = []  # the items of ``held`` that nothing parts from the last stage
    for line in [*lines, _Line(len(lines) + 1, "", "heading")]:
        if line.number in found.marks and line.kind == "list":
            if before is not None and line.indent == before.indent:
                chosen += held
            elif before is None:
                chosen += [item for item in behind if item.indent == line.indent and _beside_a_list(lines, item)]
            before, held, behind, joined = line, [], [], True
        elif line.kind == "heading" or line.kind in ("text", "table") and not line.indent and (
                line.number in found.marks or line.number == 1 or lines[line.number - 2].kind == "blank"):
            if before is not None:
                chosen += [item for item in behind if _beside_a_list(lines, item)]
            behind, joined = [], before is None
            if line.kind == "heading":
                before, held, joined = None, [], True
        elif line.kind == "list" and (before is None or line.indent == before.indent) and line.marker is None and (
            line.candidate is None and not line.step
        ):
            name = _name_of(line)
            if name and not _is_label(line) and _inline_criterion(line) is None and not REPRODUCE.search(name):
                if not is_usual_section(name) or line.tail is not None:
                    held.append(line)
                    behind += [line] if joined else []
    chosen = sorted({line.number: line for line in chosen}.values(), key=lambda line: line.number)
    for line in chosen:
        _mark_as_candidate(line, "list")
    return chosen


def _counted_on(lines: list[_Line], found: _Found) -> list[_Line]:
    """The numbered items with a criterion of their own that go on with the numbers of stages that are no items:
    "Phase 1", "Phase 2" and "3. Harvest"."""
    if found.primary is None or found.primary[0] not in ("heading", "line"):
        return []
    marks = [(line.number, int(line.marker.id[1:])) for line in lines if line.number in found.marks and line.marker is not None
             and re.fullmatch(r"P[0-9]{1,4}", line.marker.id)]
    spots = [number for number, _ in marks]
    chosen = []
    counts = {line.number: int(digits[1]) for line in lines if line.kind == "list" and line.numbered and not line.indent
              and (digits := re.match(r"\s*(\d+)", line.raw)) is not None}
    order = sorted(counts)
    after = {number: later for number, later in zip(order, order[1:]) if counts[later] == counts[number] + 1
             and bisect_left(spots, number) == bisect_left(spots, later)}  # a list of its own that counts
    for line in lines:
        if line.kind != "list" or not line.numbered or line.indent or line.marker is not None or line.candidate is not None or (
                line.step or line.number in after or line.number in after.values() or line.tail is None and not _names_a_criterion(lines, line.number)):
            continue
        place = bisect_left(spots, line.number)
        if place and marks[place - 1][1] == counts[line.number] - 1 or place < len(marks) and (
                marks[place][1] == counts[line.number] + 1):
            _mark_as_candidate(line, "line")
            chosen.append(line)
    return chosen


def _own_criteria(lines: list[_Line], line: _Line) -> bool:
    """Whether a criterion stands in what is nested below an item."""
    for below in map(lines.__getitem__, range(line.number, len(lines))):
        if below.kind != "blank" and (below.kind == "heading" or below.indent <= line.indent and below.kind != "code"):
            return False
        if below.kind in ("list", "text") and _judges(below):
            return True
    return False


def _beside_a_list(lines: list[_Line], line: _Line) -> bool:
    """Whether an item before or behind the stages of its list may be one: it has work of its own, or reads like a name."""
    if line.tail is not None:
        return True
    for below in map(lines.__getitem__, range(line.number, len(lines))):
        if below.kind == "heading" or below.kind == "list" and below.indent <= line.indent or (
                below.kind in ("text", "table") and not below.indent and lines[below.number - 2].kind == "blank"):
            break
        if below.kind != "code" and _judges(below) or below.kind == "list":
            return True
    name = _name_of(line)
    return len(name.split()) <= TITLE_WORDS and name[-1:] not in _SENTENCE_END


def _mark_as_candidate(line: _Line, kind: str) -> None:
    name = _name_of(line)
    head = re.split(r"[:：]", name, maxsplit=1)[0].strip()
    line.candidate = _Marker(kind, line.level, None, _name_id(head) or f"L{line.number}", head, "" if is_open(name) else name, False)


def is_usual_section(name: str) -> bool:
    """Whether a title is the usual name of a section of text: "Risks", "Goals and non-goals"."""
    folded = name.casefold().strip()
    return folded in SECTIONS or all(part in SECTIONS for part in _TITLE_AND.split(folded))


def _missing(before: _Line, after: _Line, names: set[str]) -> list[int]:
    """The numbers of stages that are nowhere in the text although the stages around them are ("P1", "P3")."""
    ids = [re.fullmatch(r"([A-Z])([0-9]{1,3})", line.marker.id) if line.marker is not None else None
           for line in (before, after)]
    if ids[0] is None or ids[1] is None or ids[0][1] != ids[1][1]:
        return []
    return [number for number in range(int(ids[0][2]) + 1, int(ids[1][2])) if f"{ids[0][1]}{number}" not in names]


@dataclass
class _Section:
    """A line that reads like the title of a part and marks no stage, with what stands directly below it."""

    line: _Line
    title: str
    lines: list[_Line]
    apart: bool  # it ends the stage before it, as a heading on the level of the stages does
    middle: bool  # it stands between the first and the last stage
    neutral: bool = False
    asked: str | None = None  # why it may be a stage
    inner: bool = False  # it stands below a stage of a heading

    @property
    def label(self) -> bool:
        """A line about criteria, whatever else it says ("Acceptance testing with growers")."""
        return _is_label(self.line)


def _names_a_criterion(lines: list[_Line], place: int) -> bool:
    """Whether a line is only the label of criteria, alone or with one: "Done when: it is in". Blank lines are passed over."""
    while place < len(lines) and lines[place].kind == "blank":
        place += 1
    return place < len(lines) and lines[place].tail is None and (
        _is_label(lines[place]) or _inline_criterion(lines[place]) is not None)


def _title_kind(lines: list[_Line], place: int, *, plain: bool, bold_too: bool) -> bool:
    """Whether a line reads like a title: a heading, a bold line of its own, or a short line that something follows.

    ``plain``: the stages are such short lines themselves, so text may follow directly.
    ``bold_too``: the stages are bold lines, so text may stand behind the bold words.
    """
    line = lines[place]
    if line.kind == "heading":
        return True
    if line.kind != "text" or line.indent or line.tail is None and _inline_criterion(line) is not None or _is_label(line) and len(_beyond_criteria(line.content)) < 2:
        return False
    content = line.content
    bold = _BOLD.match(content)
    if line.tail is not None and not (bold is not None and bold.group(3).strip(" :：")):
        return not content[:1].islower()  # "Harvest. Done when: it is in"
    if bold is not None:
        return not bold.group(3).strip(" :：") or bold_too and _BEHIND_BOLD.match(bold.group(3)) is not None
    if _WHOLE_LINE.match(content):
        return True
    content = content.rstrip(" :：")
    opening = re.match(r"[^\w<>|#*+=~`\[\]()\\/-]{0,4}\s?(?=\w)", content)  # an emoji, a quotation mark
    letters = [sign for sign in content if sign.isalpha()]
    if opening is None or not letters or letters[0].islower() and not content[opening.end():][:1].isdigit() or content[-1] in _SENTENCE_END or "|" in content or _implausible(content) or (
        len(content.split()) > TITLE_WORDS or len(content) > 80
    ):
        return False
    if place and lines[place - 1].kind not in ("blank", "heading") and not (
            (plain or bold_too) and _names_a_criterion(lines, place + 1)):
        return False
    after = next((item for item in lines[place + 1:place + 2]), None)
    if after is None:
        return False
    if after.kind != "blank":
        return after.kind in ("list", "code") or _is_label(after) or _inline_criterion(after) is not None or (
            plain and after.kind == "text")
    return any(item.kind not in ("blank", "heading") for item in lines[place + 2:place + 6])


def _pure_label(section: _Section) -> bool:
    """Whether a title only says that criteria follow, and they do."""
    rest = _beyond_criteria(section.title)
    first = next((line for line in section.lines if line.kind != "blank"), None)
    return section.label and not rest and (
        section.line.kind != "heading" or first is None or first.kind != "text" or _short_label(first) is not None)


def _sections(
    lines: list[_Line], found: _Found, taken: set[int], names: set[str], known: set[str]
) -> tuple[list[_Section], list[_Hole]]:
    """Every title that marks no stage, between the stages and beside them, and the numbers that are missing.

    The form of the stages does not matter: headings of any level, bold or
    plain lines, items, rows. What a section holds decides whether it is
    asked about, not its name: criteria, a list or a table of work, or a
    missing number around it. A usual name of a section of text (Risks,
    Background) needs criteria of its own for that. Below a stage a title is
    most likely a part of it, so only a missing number makes it a question.
    ``known`` are the titles that what was not read names already.
    """
    if found.primary is None or not found.marks:
        return [], []
    kind, level = found.primary
    stages = [line for line in lines if line.number in found.marks and (mark := line.marker or line.candidate) is not None
              and (mark.kind, mark.level) == found.primary]
    if not stages:
        return [], []
    first, last = stages[0].number, stages[-1].number
    plain = kind == "line" and any(_BOLD.match(line.content) is None for line in stages)
    places = [place for place, line in enumerate(lines) if line.number not in found.marks and line.number not in taken
              and not line.step and _title_kind(lines, place, plain=plain, bold_too=kind == "line" and not plain)]
    headings = [line for line in lines if line.kind == "heading"]
    parents = _containers(headings, found.marks)
    title = headings[0].number if headings and headings[0].number < first else 0
    stops = {lines[place].number for place in places} | found.marks | taken
    own = {line.number for line in stages}
    sections: list[_Section] = []
    outside: int | None = None  # the level of a section before or after the stages that is named already
    inside = False  # below a stage of a heading
    between: int | None = None  # the level of a section between the stages, until the next heading of that level
    order = iter([*places, len(lines)])
    ahead = next(order)
    for place, line in enumerate(lines):
        if line.number in found.marks and line.kind == "heading":
            inside, outside, between = kind == "heading", None, None
        elif line.kind == "heading" and kind == "heading" and line.level <= level:
            inside = False
        if place != ahead:
            continue
        ahead = next(order)
        middle = first < line.number < last
        heading = line.kind == "heading"
        if line.number == title and (heading and (kind != "heading" or line.level < level) or not (
                _direct(lines, place, own, floor=level))):
            continue
        if heading and line.number in parents and line.number < first:
            outside = None if outside is not None and line.level <= outside else outside
            continue  # the part of the document the stages stand in
        if not middle and not inside:
            if not heading and line.tail is None and not (kind != "heading" and _names_a_criterion(lines, place + 1)) and not (
                    kind == "line" and any(_judges(item) for item in _direct(lines, place, stops) if item.kind != "code")) and (
                    kind != "line" or line.number < first or _BOLD.match(line.content) is None):
                continue
            if heading and outside is not None and line.level > outside:
                continue  # below a section that is named
        if line.kind == "heading" and between is not None and line.level <= between:
            between = None
        # A part of a section between the stages, as it is of a stage: named and not asked about by itself.
        within = heading and between is not None
        name = _name_of(line)
        if not name or f"{name}:" in known and not heading:
            continue
        if heading and not middle and not inside:
            outside = line.level
        apart = heading and not inside and not within
        section = _Section(line, name, _direct(lines, place, own, floor=level if kind == "heading" else line.level) if heading else (
                               _direct(lines, place, stops)), apart, middle,
                           neutral=is_usual_section(name) or REPRODUCE.search(name) is not None, inner=inside)
        if _pure_label(section) or _inline_criterion(line) is not None:
            continue
        sections.append(section)
        if apart and middle and kind == "heading" and not section.neutral and line.level >= level:
            between = line.level
    titled: list[_Line] = []
    holes = _holes(lines, stages, sections, found, taken, names, titled)
    sections += [_Section(line, _name_of(line), [], False, True, asked="number missing") for line in titled]
    for section in sections:
        if section.asked is not None:
            continue
        bare = section.middle and not section.neutral and section.apart and kind == "heading" and all(
            line.kind == "blank" for line in section.lines) and any(
            all(item.kind == "blank" for item in _direct(lines, stage.number - 1, stops)) for stage in _around(stages, section))
        if section.line.usual and section.apart:
            section.asked = "it has the usual name of one"
        elif section.apart:
            section.asked = _holds_work(section, bare=bare)
        elif section.line.kind == "text" and not section.inner and (
                section.line.tail is not None or kind != "line" and _names_a_criterion(lines, section.line.number)):
            if not _describes(lines, section.line, found.marks):
                section.asked = "it has criteria of its own"
        elif kind == "line" and section.line.kind == "text":
            # A bold line between bold ones: a label of the stage before, unless it has criteria or a list of its own.
            named = any(entry.startswith(f"{section.title}:") for entry in known)
            why = _holds_work(section, bare=False)
            colon = section.line.content.rstrip("*_ ").endswith((":", "："))
            # Criteria behind a list are those of the stage: "Deliverables", its items, "Done when".
            first = next((item for item in section.lines if item.kind == "list" or _judges(item)), None)
            own_criteria = why is not None and "criteria" in why and first is not None and (
                first.kind != "list" or _judges(first)) and (
                not section.neutral or _names_a_criterion(lines, section.line.number))
            if own_criteria or why is not None and "criteria" not in why and not named and not colon:
                section.asked = why
    return sections, holes


def _describes(lines: list[_Line], line: _Line, marks: set[int]) -> bool:
    """Whether a paragraph with a criterion is the text of the stage above it, which has said nothing so far: "We dig the
    beds. Done when: they are dug". A few words after a blank line are a name all the same."""
    if line.tail is None:
        return False
    place = line.number - 2
    while place >= 0 and lines[place].kind == "blank":
        place -= 1
    return place >= 0 and lines[place].number in marks and lines[place].tail is None and (
        place == line.number - 2 or len(line.content.split()) > NAME_WORDS)


def _around(stages: list[_Line], section: _Section) -> list[_Line]:
    place = bisect_left([line.number for line in stages], section.line.number)
    return stages[max(0, place - 1):place + 1]


def _containers(headings: list[_Line], marks: set[int]) -> set[int]:
    """The headings that have a stage below them."""
    found: set[int] = set()
    path: list[_Line] = []
    for line in headings:
        while path and path[-1].level >= line.level:
            path.pop()
        if line.number in marks:
            found.update(item.number for item in path)
        path.append(line)
    return found


def _direct(lines: list[_Line], place: int, stops: set[int], *, floor: int = 0) -> list[_Line]:
    """What stands directly below a title: up to the next one.

    A heading (``floor`` above 0) keeps its sub-headings and labels as well,
    unless they are on level ``floor`` or higher, where the stages are;
    ``stops`` then holds the stages alone.
    """
    end, level = place + 1, max(lines[place].level, floor)
    while end < len(lines):
        line = lines[end]
        if line.kind == "heading" and line.level <= level or line.number in stops:
            break
        end += 1
    return lines[place + 1:end]


@dataclass
class _Hole:
    """Numbers of stages that are missing between two stages, where nothing stands that may be one."""

    line: int
    id: str
    numbers: str
    before: str
    after: str
    seen: list[str]  # the first lines of the parts that stand between them
    likely: bool


def _holes(
    lines: list[_Line], stages: list[_Line], sections: list[_Section], found: _Found, taken: set[int], names: set[str],
    titled: list[_Line],
) -> list[_Hole]:
    """Ask about what stands in a gap of the numbers; the gaps where nothing stands are returned.

    A paragraph there that begins with a title goes to ``titled``: it is asked about as a place of its own.
    """
    holes: list[_Hole] = []
    spots = [section.line.number for section in sections]
    chosen = sorted(taken)
    in_line = found.primary is not None and found.primary[0] in ("heading", "line")
    for before, after in zip(stages, stages[1:]):
        gone = _missing(before, after, names)
        if not gone:
            continue
        between = sections[bisect_left(spots, before.number):bisect_left(spots, after.number)]
        if not between and not in_line:
            between = [section for section in sections if section.apart and not section.neutral
                       and section.title.casefold() not in _HEADER_FAMILY]  # "## Phases" stands above them all
        between = [section for section in between if not section.label or section.apart]
        apart = [section for section in between if section.apart]
        open_places = [section for section in apart if not section.neutral] or [
            section for section in between if not section.neutral] or apart
        for section in open_places:
            section.asked = f"number {gone[0]} is missing between the stages around it"
        if not open_places and bisect_left(chosen, before.number) == bisect_left(chosen, after.number):
            spot = _named_line(lines, before, after)
            if spot is not None and len(gone) == 1:
                titled.append(spot)
                continue
            assert before.marker is not None and after.marker is not None
            holes.append(_Hole(after.number, f"{before.marker.id[:1]}{gone[0]}", ", ".join(map(str, gone)),
                               before.marker.label, after.marker.label, *_between_lines(lines, before, after)))
    return holes


def _named_line(lines: list[_Line], before: _Line, after: _Line) -> _Line | None:
    """The one paragraph between two stages that begins with a title of its own: "Barn rehearsal: Try it"."""
    if before.kind not in ("text", "heading"):
        return None
    found = [line for line in lines[before.number:after.number - 1]
             if line.kind == "text" and not line.indent and lines[line.number - 2].kind == "blank" and not line.content.startswith(">")
             and (said := re.match(r"([^:：.!?|]{2,80})[:：]\s*\S", line.content)) is not None and _inline_criterion(line) is None
             and len(said.group(1).split()) <= TITLE_WORDS and not is_usual_section(_clean_title(said.group(1)))]
    return found[0] if len(found) == 1 else None


def _between_lines(lines: list[_Line], before: _Line, after: _Line) -> tuple[list[str], bool]:
    """The first lines of the parts between two stages, and whether one of them may be a stage nobody marked.

    The first paragraph, the first list and the criteria are the text of the
    stage before. Where more stands there, that is given and not they.
    """
    found: list[str] = []
    own: list[str] = []
    judged = False
    listed = False  # the first list has begun
    first_list = True  # nothing but a paragraph stood before it
    for line in lines[before.number:after.number - 1]:
        text = squeeze(line.raw.strip())
        if re.fullmatch(r"> ?\[!\w+\]", text):
            continue  # the sign of a note; what it says stands below
        if line.kind == "blank":
            if line.passed is not None and len(text) > 7:
                own.append(text)
            continue
        first = lines[line.number - 2].kind == "blank" or "[!" in lines[line.number - 2].raw
        if line.kind == "list" and not judged and first_list:
            listed = True
            own.append(text)
            continue
        if listed and not (line.kind == "text" and (line.indent or not first)):
            first_list = False
        if _judges(line):
            judged = True
        elif line.kind == "text" and first and line.number > before.number + 2:
            (found if len(text.split()) <= 15 else own).append(text)
            first_list = judged = False
        elif line.kind == "list" and not judged and (first or line.indent) or line.table_row and (
            not lines[line.number - 2].table_row and not judged):
            found.append(text)
            first_list = False
    return [item[:100] for item in dict.fromkeys(found or own)][:4], bool(found)


def _holds_work(section: _Section, *, bare: bool) -> str | None:
    """Why a section may be a stage by what stands in it; ``None`` when it is prose or speaks about the stages."""
    if section.line.tail is not None or any(_judges(line) or line.kind in ("list", "text") and _NAMED_CRITERION.match(
            _unbold(line.content)[0]) for line in section.lines if line.kind != "code"):
        return "it has criteria of its own"
    if section.neutral or section.label:
        return None
    named: int | None = None  # the indent of an item that names a stage: what is nested below it speaks about that one
    usual = False  # below a usual name of a part that is text
    for line in section.lines:
        if line.kind == "heading" or line.kind == "text" and (_short_label(line) is not None or len(line.content) < 40):
            usual = is_usual_section(_name_of(line)) or usual and line.kind == "text"
        if usual:
            continue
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
    return "it stands between stages without a text, as they do" if bare else None


def _said(section: _Section, told: set[int] | None = None) -> str:
    """The beginning of a section on one line, its title first; the lines that are whole in it are added to ``told``."""
    bold = _BOLD.match(section.line.content) if section.line.kind == "text" else None
    behind = bold.group(3).strip(" :：-–—") if bold is not None else ""
    parts, size = [behind] if behind else [], len(section.title) + len(behind)
    told = told if told is not None else set()
    told.add(section.line.number)
    shown = [(line, text) for line in section.lines if line.kind != "blank" and (text := squeeze(line.raw.strip()))
             and not (line.kind == "table" and not line.table_row)]
    more = ""
    for place, (line, text) in enumerate(shown):
        size += len(text) + 3
        if size > STAGE_TEXT:
            if len(parts) < 2 and size - len(text) < STAGE_TEXT:
                parts.append(text[:STAGE_TEXT - size + len(text)])
            more = f" | and {len(shown) - place} more lines, up to line {shown[-1][0].number}"
            break
        parts.append(text)
        told.add(line.number)
    return f"{section.title}: {' | '.join(parts)}{more}" if parts or more else section.title


def _tidy(text: str) -> str:
    """The text without what an export leaves in it and what hides its headings. The lines keep their numbers.

    A quotation with headings or marked stages of its own is text like any
    other: it may be the whole plan. A hard space is a space, a sign that was
    escaped is itself, and a heading in HTML over several lines is on its first.
    """
    lines = _SPACE_SIGNS.sub(" ", text).split("\n")
    tight = any(_TIGHT_HEADING.match(line) for line in lines)  # "##Phase 1": the other headings lack the space as well
    quoted = sum(1 for line in lines if _QUOTED_STAGE.match(line)) >= 2
    place = 0
    while place < len(lines):
        end = place
        while end < len(lines) and lines[end].lstrip().startswith(">"):
            end += 1
        while any(line.lstrip().startswith(">") for line in lines[place:end]) and (
            any(_QUOTED_HEADING.match(line) for line in lines[place:end])
            or quoted and any(_QUOTED_STAGE.match(line) for line in lines[place:end])
        ):
            lines[place:end] = [re.sub(r"^\s*> ?", "", line) for line in lines[place:end]]
        if place < end:
            place = end
            continue
        line = lines[place]
        opened = _HTML_OPEN.match(line)
        if opened is not None:
            for last in range(place + 1, min(place + 6, len(lines))):
                if re.search(rf"(?i)</h{opened.group(1)}\s*>", lines[last]):
                    lines[place] = " ".join(part.strip() for part in lines[place:last + 1])
                    lines[place + 1:last + 1] = [""] * (last - place)
                    break
        elif line.lstrip().startswith("#"):
            line = re.sub(r"\\([\\`*_{}\[\]()#+.!:|-])", r"\1", line).rstrip()
            anchor = line.rfind("{#") if line.endswith("}") else -1
            line = line[:anchor] if anchor > 0 and " " not in line[anchor:] else line
            lines[place] = re.sub(r"^(\s{0,3}#{1,6})(?=[^#\s])", r"\1 ", line) if tight else line
        place += 1
    return "\n".join(lines)


def _recast(text: str) -> str:
    """A plan file in a form no rule reads, written as headings and tables: a fence, a page on one line, Jira."""
    text = re.sub(r"(?m)^[ \t]*(?:`{3,}|~{3,}).*$", "", text)
    text = re.sub(r"(?m)^(?:[ \t]{0,8}>)+ ?", "", text)
    text = re.sub(r"(?m)^[ \t]*h([1-6])\.[ \t]+", lambda found: "#" * int(found.group(1)) + " ", text)
    text = re.sub(r"(?m)^[ \t]*(#{1,6})(?=[^#\s])", r"\1 ", text)
    if re.search(r"(?i)<(?:h[1-6]|li|tr)\b", text):
        text = "\n".join(" ".join(line.split()) for line in text.split("\n"))
        text = re.sub(r" ?\n ?(?=</|[^<\n]*</(?:t[dh]|li|h[1-6])>)", " ", text)
        text = re.sub(r"(?i)</t[dh]>", " | ", text)
        text = re.sub(r"(?i)<t[dh](?:\s[^<>]*)?>", "", text)
        text = re.sub(r"(?i)<table(?:\s[^<>]*)?>\s{0,8}<tr(?:\s[^<>]*)?>([^<>]*)</tr>",
                      lambda found: f"\n\n| {found.group(1)}\n|{'---|' * max(1, found.group(1).count('|'))}", text)
        text = re.sub(r"(?i)\s{0,8}<tr(?:\s[^<>]*)?>", "\n| ", text)
        text = re.sub(r"(?i)<li(?:\s[^<>]*)?>", "\n- ", text)
        text = re.sub(r"(?i)<h([1-6])(?:\s[^<>]*)?>(.*?)</h\1\s*>",
                      lambda found: f"\n\n{'#' * int(found.group(1))} {found.group(2).strip()}\n\n", text)
        text = re.sub(r"(?i)</?(?:b|strong)>", "**", text)
        text = re.sub(r"(?i)</(?:p|li|ul|ol|div|table)>", "\n", _HTML_TAG.sub(
            lambda found: found.group(0) if re.match(r"(?i)</(?:p|li|ul|ol|div|table)>", found.group(0)) else "", text))
    made: list[str] = []
    for line in text.split("\n"):
        if line.lstrip().startswith("|") and not (made and "|" in made[-1]):
            width = max(1, len(_cells(line)))
            made += ["", "|" + " |" * width, "|" + "---|" * width] if _WORD_MARKER.match(_plain_cell(_cells(line)[0])) else []
        made.append(line)
    return "\n".join(made)


def _in_words(text: str) -> list[tuple[int, re.Match[str]]]:
    """Every place where a text says a stage word with a number, once for each number: line and match."""
    found: dict[str, tuple[int, re.Match[str]]] = {}
    for number, line in enumerate(text.split("\n"), start=1):
        for match in _WORD_AND_NUMBER.finditer(line):
            found.setdefault(match.group(0).casefold().replace(" ", ""), (number, match))
    return list(found.values())


def _in_the_source(
    text: str, stages: list[Stage], unread: list[dict[str, Any]]
) -> tuple[list[Stage], list[dict[str, Any]]]:
    """The same with the lines of the file as it is: rewriting it may have moved them."""
    lines = text.split("\n")
    at = 0

    def place(name: str, start: int) -> int:
        found = next((number for number in range(start, len(lines)) if name and name in lines[number]), None)
        return found if found is not None else start

    moved = []
    for stage in stages:
        at = place(stage.title.split(" ")[0] or stage.label, at)
        moved.append(replace(stage, line=at + 1))
    return moved, [{**item, "line": place(item["text"].partition(":")[0], 0) + 1, "last": len(lines), **{
        key: [[place(name, 0) + 1, name] for _, name in item[key]] for key in ("names", "barred") if key in item}} for item in unread]


def _unheard(units: list[_Unit], stages: list[Stage], entries: list[dict[str, Any]]) -> list[_Unit]:
    """The units whose text is in no stage and in no entry; for a text that was written anew, so its lines say nothing."""
    whole: set[str] = set()
    for text in [*(part for stage in stages for part in (stage.body, stage.title, stage.label, *stage.criteria)),
                 *(entry["text"] for entry in entries)]:
        for line in text.split("\n"):
            for part in (line, *re.split(r"\s*\|\s*|; |: ", line)):
                whole.add("".join(sign for sign in _NUMBERING.sub("", part.strip(" -*+")).casefold() if sign.isalnum()))
    left = []
    for unit in units:
        parts = [unit.text] if " | " not in unit.text else unit.text.split(" | ")
        parts += [part for part in re.split(r": ", unit.text) if len(parts) == 1]
        keys = ["".join(sign for sign in _NUMBERING.sub("", _HTML_TAG.sub("", part)).casefold() if sign.isalnum()) for part in parts]
        if not all(key in whole for key in keys if key) and not (" | " not in unit.text and (
            keys[0] in whole or len(keys) > 2 and all(key in whole for key in keys[1:] if key))):
            left.append(unit)
    return left


def _asked_as_a_whole(text: str, goal: Detection) -> Detection:
    """A plan file in a form no rule reads, or that only speaks about "Phase 1" and "Phase 2": asked about once."""
    read = detect(_recast(text), from_plan_flag=True, once_more=False)
    stages = read.alternative or read.stages
    unread = read.alternative_unread if read.alternative else read.unread
    for peer in read.peers:
        if peer.stage.title:
            stages = with_stage(stages, peer.stage)
    recommended = "phases"
    if len(stages) < 2 and len(said := _in_words(text)) < 2:
        return goal
    if len(stages) < 2:
        # No form at all: the places themselves, most likely sentences about phases.
        recommended, stages, unread = "text", [], []
        for place, (line, match) in enumerate(said):
            rest = _clean_title(re.split(r"(?<=\w)[.;!?](?:\s|$)", match.string[match.end():].strip(" :：-–—*_"), maxsplit=1)[0])[:80]
            stages.append(Stage(f"W{place + 1}", match.group(0), rest, squeeze(match.string)[:STAGE_TEXT], [], line))
        lines = text.split("\n")
        numbers = [0, *(line for line, _ in said), len(lines) + 1]
        unread = with_unread([], [
            {"line": first + 1, "kind": "section", "stage": None, "text": f"beside these places: {beside}"[:STAGE_TEXT]}
            for first, last in zip(numbers, numbers[1:])
            if (beside := squeeze(" | ".join(filter(str.strip, lines[first:last - 1]))))])
    if recommended == "phases":
        stages, unread = _in_the_source(text, stages, unread)
        unread = [item for item in unread if item["kind"] not in ("unplaced", "outside")]
    source = _classify(_tidy(text))
    unread = with_unread(unread, _net(_unheard(_units(source), stages, unread), set()))
    every = [_Unit(line.number, line.raw, 0) for line in source if line.kind != "blank" or line.passed is not None]
    left = {unit.line for unit in _unheard(every, stages, unread)}
    unread = with_unread(unread, _outside(source, {line.number for line in source if line.number not in left}, []))
    ambiguous = [{"line": stage.line, "label": stage.label, "title": stage.title,
                  **({"criteria": stage.criteria} if stage.criteria else {})} for stage in stages]
    # The parts of the file as it was written anew: a form no rule reads hides them from the rows of the file itself.
    parts = _unheard(_units(_classify(_tidy(_recast(text)))), [], goal.unread)
    _, more = _in_the_source(text, [], _net(parts, set()))
    goal = replace(goal, unread=with_unread(goal.unread, more))
    evidence = [*goal.evidence, "the plan file speaks about its stages in a form no rule reads: whether they are "
                                "phases is asked"]
    return replace(goal, evidence=evidence, ambiguous=ambiguous, alternative=stages, alternative_unread=unread,
        recommended=recommended)


def _plan_rows(lines: list[_Line]) -> list[_Line]:
    """The places of a plan file without a stage or numbered headings that are in a row like stages: asked about once.

    What stands below a heading "Phases" (sub-headings, items), bold lines
    with a number ("**1. Discovery**"), numbered items that begin with bold
    words, and a table that numbers its rows.
    """
    parts: list[list[_Line]] = []
    heads = [place for place, line in enumerate(lines) if line.kind == "heading"]
    for index, place in enumerate(heads):
        head = lines[place]
        last = _name_of(head).split()[-1:]
        if not last or last[0].casefold() not in _HEADER_FAMILY or " " in _name_of(head) and is_usual_section(_name_of(head)):
            continue  # "Next steps" is a section of text
        end = next((later for later in heads[index + 1:] if lines[later].level <= head.level), len(lines))
        if all(line.kind == "blank" for line in lines[place + 1:end]):  # nothing below it: the sections after it
            end = next((later for later in heads[index + 1:] if lines[later].level < head.level), len(lines))
        below = [line for line in lines[place + 1:end] if line.kind == "heading"]
        level = min((line.level for line in below), default=0)
        parts.append([line for line in below if line.level == level and not _is_label(line) and not is_usual_section(_name_of(line))])
        titles = [spot for spot in range(place + 1, end) if lines[spot].kind == "text" and not lines[spot].indent and (
            _title_kind(lines, spot, plain=True, bold_too=True))]
        items = [line for line in lines[place + 1:end] if line.kind == "list"]
        if not below and len(titles) >= 2:
            parts.append([lines[spot] for spot in titles])
        elif not below and items:
            indent = min(line.indent for line in items)
            parts.append([line for line in items if line.indent == indent])
    bold = [line for line in lines if line.kind == "text" and not line.indent and (
        found := _BOLD.match(_bare_start(line.content))) is not None and _NUMBERING.match(found.group(2))]
    parts.append(bold)
    parts.append([line for line in lines if line.kind == "list" and line.numbered and not line.indent and _BOLD.match(line.content)])
    # "1. Soil. Done when: it is dug": items of one list that say their criteria are more than a list of wishes.
    top = [line for line in lines if line.kind == "list" and not line.indent]
    judged = [line for line in top if line.tail is not None or _own_criteria(lines, line)]
    parts.append([line for line in top if len(judged) >= 2 and judged[0].number <= line.number <= judged[-1].number
                  and not _is_label(line) and _inline_criterion(line) is None])
    tables: dict[int, list[_Line]] = {}
    for line in lines:
        if line.fallback:
            tables.setdefault(line.table, []).append(line)
    parts += [rows for rows in tables.values() if all(row.counted for row in rows)]
    for row in parts:
        chosen = [line for line in row if line.marker is None and not line.step and (
            line.fallback or _name_of(line) and not is_usual_section(_name_of(line)))]
        if len(chosen) >= 2 and len({(line.fallback or _name_of(line)).casefold() for line in chosen}) == len(chosen):
            for line in chosen:
                if line.fallback:
                    name = line.fallback
                    line.candidate = _Marker("table", 0, None, _name_id(name) or f"L{line.number}", name, name, False)
                    line.shown = "\n".join(f"{head}: {cell}" if head else cell for head, cell in line.fields)
                else:
                    _mark_as_candidate(line, "line" if line.kind == "text" else line.kind)
            return chosen
    return []


def _plan_headings(lines: list[_Line], found: _Found) -> list[_Line]:
    """The headings of a plan file that marks fewer than two stages and has sections in a row that may be them.

    The sections of one level, without the usual names of text: numbered ones, ones that hold criteria each, or the ones beside
    the single stage that is marked.
    """
    headings = [line for line in lines if line.kind == "heading"]
    rows: dict[int, list[_Line]] = {}
    for line in headings:
        rows.setdefault(line.level, []).append(line)
    stops = {line.number for line in headings}
    for level, row in sorted(rows.items()):
        fit = [line for line in row if line.number in found.marks or line.marker is None and not line.step
               and _name_of(line) and not is_usual_section(_name_of(line)) and not _is_label(line)
               and not REPRODUCE.search(line.content)]
        if len(fit) < 2:
            continue
        numbered = [line for line in fit if _NUMBERING.match(_bare_start(line.content))]
        counted = [said.groups() for line in fit if (said := _ANY_COUNTED.match(_bare_start(line.content))) is not None]
        words = [before or behind for before, _, _, behind in counted]
        if any(words.count(word) >= 2 for word in set(words)):
            numbered = fit  # "Week 1" and "Week 2", also with a word of a language no list has
        judged = [line for line in fit if any(
            _judges(item)
            for item in _direct(lines, line.number - 1, stops, floor=level) if item.kind != "code")]
        beside = fit if any(line.number in found.marks for line in fit) else []
        chosen = max((beside, numbered, judged), key=len)
        if len(chosen) >= 2:
            chosen = [line for line in fit if chosen[0].number <= line.number <= chosen[-1].number]
            for line in chosen:
                if line.number not in found.marks:
                    _mark_as_candidate(line, "heading")
            return [line for line in chosen if line.number not in found.marks]
    return _plan_rows(lines) if not found.drafts else []


def _read_as_text(sections: list[_Section], evidence: list[str], told: set[int]) -> list[tuple[int, str, str, int]]:
    """The entries of the sections beside the stages nobody is asked about: line, kind, text and last line.

    The lines that stand in them as they are are added to ``told``. What
    stands below a stage is in the text of the stage, which has an entry of
    its own.
    """
    soft: list[tuple[int, str, str, int]] = []
    for section in sections:
        if section.asked is not None:
            continue
        evidence.append(f"line {section.line.number}: the section {section.title!r} "
                        + ("beside the stages" if section.apart else "below a stage")
                        + " is read as text; the check of the plan has to name it")
        if section.apart:
            last = max((line.number for line in section.lines if line.kind != "blank"), default=section.line.number)
            soft.append((section.line.number, "section", _said(section, told), last))
    return soft


def _peers(
    lines: list[_Line], form: _Form | None, sections: list[_Section], group: set[int], names: set[str],
    units: list[_Unit], held: set[int], *, one: bool
) -> tuple[list[Peer], list[dict[str, Any]]]:
    """The sections that may be stages, each with the stage it would be and what is left to answer when it is none.

    Beside them what stands among their criteria and is not understood: it
    has to be answered whatever the owner says. The lines the stages of the
    sections would hold are added to ``held``.
    """
    asked = [section for section in sections if section.asked is not None and section.apart]
    if not asked:
        return [], []
    used, count = set(names), dict[str, int]()
    level = form.primary if form is not None else None
    for section in asked:
        known = section.line.candidate if section.line.usual else None
        made = (known.id if known is not None else _name_id(section.title)) or f"L{section.line.number}"
        name = made
        while name in used:
            count[made] = count.get(made, 1) + 1
            name = f"{made[:27]}-{count[made]}"
        used.add(name)
        label, title = (known.label, known.title) if known is not None else (section.title, section.title)
        section.line.candidate = _Marker("heading", section.line.level, None, name, label, title, False)
    whole = _collect(lines, form, frozenset(group | {section.line.number for section in asked}))
    found: list[Peer] = []
    loose: list[dict[str, Any]] = []
    spots = [unit.line for unit in units]
    for section in asked:
        marker = section.line.candidate
        assert marker is not None and section.asked is not None
        if marker.id not in whole.drafts:
            continue
        stage, left = whole.drafts[marker.id].build([])
        held.add(section.line.number)
        held.update(line.number for part, _ in whole.drafts[marker.id].sections for line in part)
        number = section.line.number
        unread = [{"line": number, "kind": "criteria", "stage": None, "text": f"{section.title}: {text}"}
                  for text in stage.criteria]
        told: set[int] = set()
        entry = {"line": number, "kind": "section", "stage": None, "text": _said(section, told),
                 "last": max((line.number for line in section.lines if line.kind != "blank"), default=number)}
        mine = {line.number for part, _ in whole.drafts[marker.id].sections for line in part} | {number}
        rest = _not_placed([unit for unit in units[bisect_left(spots, number):bisect_left(spots, max(mine) + 1)]
                            if unit.line in mine], {}, told, [
            *unread, *({"line": number, "text": text} for text in stage.criteria)])
        loose += [{**item, "stage": None, "text": f"{section.title}: {item['text']}"} for item in left]
        unread += [entry, *_net(rest, set(), told)]
        body = lines[number - 1:max(mine)]
        unread += [{**more, "text": more["text"].replace("outside the phases the plan says", f"{section.title} says as well", 1)}
                   for more in _outside(body, _covered(body, {}, told, []), [])]
        if stage.says is not None:
            stage = replace(stage, says=_named_entries([stage.says], units, lines, spots)[0])
        found.append(Peer(number, section.asked, stage, tuple(_named_entries(unread, units, lines, spots)),
                          "phase" if section.middle or not section.neutral and (
                              one or level == ("heading", section.line.level) and "criteria" in section.asked) else "text"))
    return found, loose


def _hole_peers(holes: list[_Hole], names: set[str]) -> list[Peer]:
    """A question for each gap in the numbers in which nothing stands."""
    found = []
    for hole in holes[:MAX_HOLES]:
        why = f"number {hole.numbers} is missing between {hole.before!r} and {hole.after!r}, " + (
            "where no line is marked; these stand there: " + "; ".join(hole.seen) if hole.seen else
            "and between them stands only what belongs to the first")
        title = _clean_title(re.split(r"[:：](?:\s|$)", re.sub(r"^(?:(?:[-*+•>|]|[0-9]{1,3}[.)])\s*)+", "", hole.seen[0]).partition(" |")[0], maxsplit=1)[0]) if hole.likely and hole.seen else ""
        stage = Stage(hole.id, f"number {hole.numbers}, which is missing", title, " | ".join(hole.seen), [], hole.line - 1)
        entry = {"line": hole.line, "kind": "section", "stage": None, "text": why,
                 **({"names": [[hole.line, title]]} if title else {})}
        found.append(Peer(hole.line, why, stage, (entry,), "phase" if hole.likely else "text"))
        names.add(hole.id)
    return found


@lru_cache(maxsize=4)
def _lines_of(text: str) -> tuple[_Line, ...]:
    return tuple(_classify(_tidy(_normalise(text))))


def criteria_between(text: str, first: int, last: int) -> tuple[str, list[tuple[str, int]]]:
    """The name of the part of a text that begins at one line, and the criteria it holds up to another, with their lines."""
    head, *below = _lines_of(text)[first - 1:last]
    name = head.fallback or next((cell for _, cell in head.fields if any(sign.isalpha() for sign in cell) and squeeze(cell) not in head.cells), "")
    name = _clean_title(_plain_cell(name)) if head.kind == "table" else _name_of(head)
    at: list[int] = []
    section = [head, *below] if head.kind == "table" else [*([_below(head)] if head.tail is not None else []), *below]
    found, _ = _read_criteria(section, at=at)
    return "" if is_open(name) else name, list(zip(found, at))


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
    """The entries in the order of the text, each with the name by which a plan answers it.

    Many places share an entry. The names of sections stand in it all the
    same: none is lost in a number.
    """
    ordered = sorted(entries, key=lambda item: item["line"])
    soft = [item for item in ordered if item["kind"] in ("section", "cell")]
    parts = [item for item in ordered if item["kind"] == "unplaced"]
    whole = [item for item in ordered if item["kind"] in ("besides", "outside")]  # each part of these is answered
    if len(parts) > MAX_UNREAD:  # headings without end: a file that is no plan
        soft, parts = sorted([*soft, *parts], key=lambda item: item["line"]), []
    if len(soft) > MAX_SOFT:
        size = -(-len(soft) // MAX_SOFT)
        groups = [soft[place:place + size] for place in range(0, len(soft), size)]
        soft = [group[0] if len(group) == 1 else {
            "line": group[0]["line"], "stage": None, **_joined(group), "kind": "section", "last": group[-1].get("last", group[-1]["line"]), "text": f"{len(group)} places read as text: " + "; ".join(
                f"line {item['line']} {_title_part(item['text'])}" for item in group)} for group in groups]
    hard = [item for item in ordered if item["kind"] not in SOFT]
    if len(hard) > MAX_UNREAD:
        rest = hard[MAX_UNREAD - 1:]
        hard = [*hard[:MAX_UNREAD - 1], {
            "line": rest[0]["line"], "kind": rest[0]["kind"], "stage": None, **_joined(rest), "last": rest[-1]["line"], "text": (
            f"{len(rest)} more places from line {rest[0]['line']} to line {rest[-1]['line']} are not understood; read "
            "them in the text"
        )}]
    ordered = sorted([*hard, *soft, *parts, *whole], key=lambda item: item["line"])
    return [{"id": f"U{number}", **entry} for number, entry in enumerate(ordered, start=1)]


def _joined(group: list[dict[str, Any]]) -> dict[str, Any]:
    """The names of several entries that share one."""
    named = {key: [name for item in group for name in item.get(key, [])] for key in ("names", "barred")}
    return {key: found for key, found in named.items() if found}


def _title_part(text: str) -> str:
    return text if len(text) <= 80 else text.partition(": ")[0][:80]


@dataclass(frozen=True)
class _Unit:
    """A piece of a text that has a name: a heading, a row of a table, an item, a title. Prose is none."""

    line: int
    text: str
    block: int  # the line of the heading or of the table it stands under
    head: bool = False  # the head of a table: named with the rows below it that are in no stage
    barred: bool = False  # it stands under a heading that leaves it out of the work ("Non-goals")
    title: str = ""  # the name of a line that says its criterion as well

    @property
    def names(self) -> list[str]:
        """What a phase made of it may be called: the whole text, the words in bold, what stands before a colon or a
        dash, a cell. Never a part of these."""
        if self.head:
            return []
        said = [*([self.title] if self.title else []), self.text, *(self.text.split(" | ") if " | " in self.text else [])]
        bold = _BOLD.match(_bare_start(self.text))
        said += [bold.group(2)] if bold is not None else []
        said += [re.split(r"[:：]|\s[-–—]\s", _unbold(text)[0], maxsplit=1)[0] for text in list(said)]
        plain = [_clean_title(_NUMBERING.sub("", _bare_start(_CHECKBOX.sub("", text)))).rstrip(":： ") for text in said]
        return [name for name in dict.fromkeys(plain) if len(name) <= 120 and any(sign.isalpha() for sign in name)]


def _units(lines: list[_Line]) -> list[_Unit]:
    """Every heading, row, item of the two upper levels, line that begins in bold and short line, also in a comment.

    Short lines are units where a paragraph has no other: names below each other, columns split by tabs.

    This does not ask whether one is a stage. A line that only says that
    criteria follow is none: the criteria are.
    """
    found: list[_Unit] = []
    indents: list[int] = []
    heading = 0
    short: set[int] = set()  # the lines of paragraphs that hold nothing longer than a title
    run: list[_Line] = []
    for line in [*lines, _Line(0, "", "blank")]:
        if line.kind == "text":
            run.append(line)
            continue
        if all(len(item.content.split()) <= TITLE_WORDS and item.content[-1:] not in _SENTENCE_END for item in run):
            short.update(item.number for item in run)
        run = []
    for place, line in enumerate(lines):
        if line.kind == "table":
            indents = []
            if line.passed is not None and not line.table_row:
                continue
            if line.table_row:
                cells = [cell for cell in map(_plain_cell, _cells(line.raw)) if cell]
                found.append(_Unit(line.number, " | ".join(cells), line.table))
            elif not _TABLE_RULE.match(line.raw):
                cells = [cell for cell in map(_plain_cell, _cells(line.raw)) if cell]
                # A line of a table stands above it: it is a row of a table that was cut.
                cut = place > 0 and (
                    lines[place - 1].kind == "table" or lines[place - 1].raw.lstrip().startswith("|")
                    or "|" in lines[place - 1].raw and _TABLE_RULE.match(lines[place - 1].raw) is not None)
                cut = cut and line.table != line.number
                bodied = any(item.table_row for item in lines[place + 1:place + 4])
                found.append(_Unit(line.number, " | ".join(cells), line.number, bodied and not cut))
            continue
        if line.kind == "blank":
            said = squeeze(line.raw.replace("<!--", " ").replace("-->", " "))
            if line.passed is not None and any(sign.isalnum() for sign in said):
                found.append(_Unit(line.number, said, heading))
            continue
        if line.kind == "code":
            continue
        if line.kind == "heading":
            heading, indents = line.number, []
        elif line.kind == "list":
            while indents and indents[-1] >= line.indent:
                indents.pop()
            indents.append(line.indent)
            if len(indents) > 2:
                continue
        else:
            if not line.indent:
                indents = []
            if line.content.startswith("|") or "|" in line.content and place and (
                "|" in lines[place - 1].raw and _TABLE_RULE.match(lines[place - 1].raw) is not None
            ):  # a row of a table that lost its head
                said = " | ".join(cell for cell in map(_plain_cell, _cells(line.raw)) if cell)
                found.append(_Unit(line.number, said, heading))
                continue
            if line.number not in short and _BOLD.match(_bare_start(line.content)) is None and not (
                    _title_kind(lines, place, plain=True, bold_too=True)):
                continue
        if not _is_label(line) or _beyond_criteria(line.content):
            found.append(_Unit(line.number, squeeze(line.whole or line.content), heading, title=line.content if line.tail else ""))
    barred = _left_out(lines)
    return [replace(unit, barred=True) if unit.line in barred else unit
            for unit in found if any(sign.isalnum() for sign in unit.text)]


def _left_out(lines: list[_Line]) -> set[int]:
    """The lines under a heading or a label that says that something is no part of the work."""
    found: set[int] = set()
    level: int | None = None  # of the heading; 0 for a label, which holds the list below it
    for line in lines:
        if line.kind in ("blank", "code"):
            continue
        if line.kind == "heading":
            if level is None or not level or line.level <= level:
                level = line.level if _name_of(line).casefold() in NEGATIVE else None
        elif level in (None, 0) and line.kind == "text":
            name, _, rest = _unbold(line.content)[0].replace("：", ":").partition(":")
            if _clean_title(name).casefold() in NEGATIVE:
                level = 0 if not rest.strip(" *_") else None
                found.add(line.number)
                continue
            level = None
        if level is not None:
            found.add(line.number)
    return found


def _with_names(entry: dict[str, Any], units: Iterable[_Unit]) -> dict[str, Any]:
    """The entry with the names a phase may take from it, each with its line; ``barred``: only when the owner says so."""
    named = {key: [[unit.line, name] for unit in units if unit.barred == barred for name in unit.names]
             for key, barred in (("names", False), ("barred", True))}
    return {**entry, **{key: found for key, found in named.items() if found}}


def _spoken(text: str) -> set[str]:
    """The words of a text, or its numbers and signs where it has none."""
    folded = text.casefold()
    return set(re.findall(r"[^\W\d_]+", folded)) or set(re.findall(r"\w+", folded))


def _given_back(found: _Found) -> dict[int, str | None]:
    """What the stages of a reading give back of each line: ``None`` for all of it, else the text that they hold."""
    given: dict[int, str | None] = {}
    for draft in found.drafts.values():
        name = f"{draft.label} {draft.title}"
        for section, _ in draft.sections:
            for line in section:
                given[line.number] = None if line.shown is None and line.number not in found.where else (
                    f"{name} {line.shown or line.raw}")
    for number, stage in found.where.items():
        if stage in found.drafts:
            draft = found.drafts[stage]
            given[number] = given.get(number) or f"{draft.label} {draft.title}"
    return given


def _not_placed(
    units: Iterable[_Unit], given: dict[int, str | None], told: set[int], entries: Iterable[dict[str, Any]]
) -> list[_Unit]:
    """The units that no stage gives back and no entry names. ``told``: the lines the text of an entry holds."""
    said: dict[int, str] = {}
    whole: set[str] = set()
    for entry in entries:
        said[entry["line"]] = f"{said.get(entry['line'], '')} {entry['text']}"
        whole.update((_title_key(entry["text"]), _title_key(entry["text"].partition(": ")[2])))
    left = []
    for unit in units:
        if unit.line in told or given.get(unit.line, "") is None or _title_key(unit.text) in whole:
            continue
        if unit.head or not _spoken(unit.text) <= _spoken(f"{given.get(unit.line) or ''} {said.get(unit.line, '')}"):
            left.append(unit)
    return left


def _net(units: list[_Unit], above: set[int], told: set[int] | None = None) -> list[dict[str, Any]]:
    """An entry for each block with units in no stage, no question and no other entry; it names them word for word.

    ``above``: the headings the stages stand under and the title of the
    document. They share one entry. The lines that are named or counted are
    added to ``told``.
    """
    if told is not None:
        told.update(unit.line for unit in units)
    groups: list[tuple[str, list[_Unit]]] = []
    over = [unit for unit in units if unit.line in above]
    if over:
        groups.append(("above the phases", over))
    block = -1
    for unit in units:
        if unit.line in above:
            continue
        if unit.block != block or not groups or groups[-1][0] == "above the phases":
            groups.append(("in no phase", []))
            block = unit.block
        groups[-1][1].append(unit)
    entries = []
    for where, group in groups:
        if all(unit.head for unit in group):
            continue
        size = count = 0
        for unit in group:
            size += len(unit.text) + 2
            if count and size > GROUP_SIZE:
                break
            count += 1
        text = f"{where}: " + "; ".join(unit.text[:GROUP_SIZE] for unit in group[:count])
        if count < len(group):
            text += f"; and {len(group) - count} more from line {group[count].line} to line {group[-1].line}"
        entry = {"line": group[0].line, "kind": "unplaced", "stage": None, "text": text}
        entry = {**entry, "last": group[-1].line} if group[-1].line > group[0].line else entry
        entries.append(_with_names(entry, group[:count]) if where != "above the phases" else entry)
    return entries


def _named_entries(
    entries: Iterable[dict[str, Any]], units: list[_Unit], lines: list[_Line], spots: list[int] | None = None
) -> list[dict[str, Any]]:
    """The entries that quote lines, with the names a phase may take from them. ``spots``: the lines of the units."""
    spots = spots if spots is not None else [unit.line for unit in units]
    found = []
    for entry in entries:
        if "names" in entry or "barred" in entry or entry["kind"] in ("unplaced", "cell", "outside"):
            found.append(entry)
            continue
        number = entry["line"]
        mine = units[bisect_left(spots, number):bisect_left(spots, entry.get("last", number) + 1)]
        if entry["kind"] == "criteria":
            mark = lines[number - 1].candidate if entry["stage"] is None and lines[number - 1].loose else None
            found.append({**entry, "names": [[number, mark.title]]} if mark is not None and mark.title else entry)
            continue
        named = _with_names(entry, mine)
        if entry["kind"] in ("split", "stage"):  # "Phases 2 and 3: Notes, Launch"
            name = _name_of(lines[number - 1])
            parts = [name, *(part for text in (name, name.partition(":")[2]) for part in _TITLE_AND.split(text))]
            named["names"] = [*named.get("names", []), *([number, _clean_title(part)] for part in dict.fromkeys(parts)
                                                         if any(sign.isalpha() for sign in part))]
        found.append(named)
    return found


def _above(lines: list[_Line], marks: set[int]) -> set[int]:
    """The headings the marked lines stand under, and the title of the document."""
    headings = [line for line in lines if line.kind == "heading"]
    found, first = _containers(headings, marks), min(marks, default=0)
    under: list[_Line] = []
    for line in headings:
        if line.number >= first:
            break
        under = [*(item for item in under if item.level < line.level), line]
    found.update(item.number for item in under)
    if headings and headings[0].number < first and headings[0].level < min((line.level for line in headings[1:]), default=9):
        found.add(headings[0].number)
    return found - marks


def _built(
    found: _Found, passed: list[tuple[int, str]] | None = None
) -> tuple[list[Stage], list[dict[str, Any]]]:
    """The stages, and what among their criteria and among the shared ones is not read."""
    passed = passed if passed is not None else []
    built = [draft.build(passed) for draft in found.drafts.values()]
    unread = [entry for stage, left in built for entry in [*left, *([stage.says] if stage.says is not None else [])]]
    found.used = set()
    if built and found.common:
        shared, left = _read_criteria(found.common, passed=passed, used=found.used)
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


def _named_beside(lines: list[_Line], found: _Found, known: set[int], told: set[int]) -> list[dict[str, Any]]:
    """An entry for every title between and beside the stages a question is about."""
    marks = [mark for line in lines if line.number in found.marks and (mark := line.marker or line.candidate) is not None]
    if not marks:
        return []
    found = replace(found, primary=(marks[0].kind, marks[0].level))
    sections, _ = _sections(lines, found, set(), set(found.drafts), set())
    for section in sections:
        section.asked = None
    return [{"line": number, "kind": kind, "stage": None, "text": text, **({"last": last} if last > number else {})}
            for number, kind, text, last in _read_as_text(
                [section for section in sections if section.line.number not in known], [], told)]


def _rest_of(
    lines: list[_Line], units: list[_Unit], found: _Found, stages: list[Stage], told: set[int], entries: list[dict[str, Any]],
    asked: set[int], given: dict[int, str | None],
) -> list[dict[str, Any]]:
    """The entries for everything one reading leaves over: first what has a name, then the text."""
    named = told.union(asked, *(stage.held for stage in stages))
    net = _net(_not_placed([unit for unit in units if unit.line not in asked], given, named, entries),
               _above(lines, found.marks), named)
    marks = sorted((stage.line, stage.id) for stage in stages)
    return [*net, *_outside(lines, _covered(lines, given, named | found.used, entries), marks)]


def _whole_file(lines: list[_Line], units: list[_Unit]) -> list[dict[str, Any]]:
    """The entries of a plan file no stage gives anything back of."""
    told: set[int] = set()
    net = _net(units, set(), told)
    return [*net, *_outside(lines, _covered(lines, {}, told, []), [])]


def _defect(lines: list[_Line], found: _Found, doubtful: list[_Line], noted: list[str], *, named: bool) -> Detection:
    """Numbered steps in a text about a defect: they may reproduce it or say what to do, so the owner is asked.

    ``named``: the text is a plan file, so its parts have rows whatever the answer is.
    """
    stages, unread = _built(found)
    places = [{"line": line.number, "label": line.marker.label, "title": line.marker.title}
              for line in doubtful if line.marker is not None]
    evidence = [*noted, "the text is about a defect and numbers its steps: whether they are stages is asked"]
    told: set[int] = set()
    unread += _named_beside(lines, found, set(), told)
    units = _units(lines)
    unread += _rest_of(lines, units, found, stages, told, unread, set(), _given_back(found))
    return Detection("GOAL", [], evidence, False, places if len(stages) > 1 else [], stages if len(stages) > 1 else [],
                     unread=_numbered(_whole_file(lines, units)) if named else [],
                     alternative_unread=_numbered(_named_entries(unread, units, lines)),
                     recommended="text")


def detect(text: str, *, from_plan_flag: bool = False, once_more: bool = True) -> Detection:
    """The input mode of ``text`` by fixed rules; see the module description.

    ``from_plan_flag`` says that the text came from a file named as a plan.
    It never turns a specification into a plan: only stage markers do. A plan
    file that says "Phase 1" and "Phase 2" in a form no rule reads is asked
    about as a whole, unless ``once_more`` is false.
    """
    if not isinstance(text, str):
        raise ValidationError("the request is not text")
    source = _normalise(text)
    text = _tidy(source)
    lines = _classify(text)
    tasks = _parents_of_steps(lines)
    noted, doubtful = _skip_reproduction(lines, text)
    _set_unrelated_aside(lines)
    form = _main_form(lines)
    _set_holders_aside(lines, form)
    _resolve_rows(lines, form)
    found = _collect(lines, form)
    if doubtful:
        return _defect(lines, found, doubtful, noted, named=from_plan_flag)
    drafts, evidence = found.drafts, [*noted, *found.evidence]
    unsure = tasks or _candidates(lines, found)
    single = next(iter(drafts.values())) if len(drafts) == 1 else None
    plan = len(drafts) > 1 or single is not None and single.explicit and any(sign.isdigit() for sign in single.id)
    if not plan and from_plan_flag and not unsure:
        unsure = _plan_headings(lines, found)
        used: set[str] = set(drafts)
        for line in unsure:
            assert line.candidate is not None
            if line.candidate.id in used:
                line.candidate = replace(line.candidate, id=f"L{line.number}")
            used.add(line.candidate.id)
    names = {*drafts, *(mark.id for line in unsure if (mark := line.candidate or line.marker) is not None)}
    group = {line.number for line in unsure}
    known = {f"{item['text'].partition(':')[0]}:" for item in _built(found)[1] if item["stage"] is not None}
    sections, gaps = _sections(lines, found, group, names, known)
    for section in sections:
        if section.asked is not None and not section.apart:
            _mark_as_candidate(section.line, "heading" if section.line.kind == "heading" else "line")
            while section.line.candidate.id in names:
                section.line.candidate = replace(section.line.candidate, id=f"L{section.line.number}")
            names.add(section.line.candidate.id)
            unsure.append(section.line)
    unsure.sort(key=lambda line: line.number)
    group = {line.number for line in unsure}
    inside = {line.number for section in sections if section.asked is not None and section.apart for line in section.lines}
    found.common = [line for line in found.common if line.number not in inside]
    ambiguous: list[dict[str, Any]] = []
    alternative: list[Stage] = []
    passed = [(line.number, line.passed) for line in lines if line.passed is not None]
    stages, unread = _built(found, passed)
    evidence += _told(passed)
    told: set[int] = set()
    soft = _read_as_text(sections, evidence, told)
    silent = {stage.id for stage in stages if not stage.criteria}
    for line in lines:
        if line.kind == "table" and line.marker is not None and line.missing and line.marker.id in silent:
            text = f"the row {line.marker.label!r} says nothing for {', '.join(map(repr, line.missing))}"
            soft.append((line.number, "cell", text, line.number))
            evidence.append(f"line {line.number}: {text}")
    extra = [{"line": number, "kind": kind, "stage": None, "text": text, **({"last": last} if last > number else {})}
             for number, kind, text, last in soft]
    for line in unsure:
        if line.loose:
            place = line.number
            while place < len(lines) and lines[place].continues:
                told.add(lines[place].number)
                line.fields = [*line.fields, *lines[place].fields]
                place += 1
    unread += [{"line": line.number, "kind": "criteria", "stage": None,
                "text": f"row {line.candidate.label} without a {'number' if line.candidate.title else 'name'}: " + "; ".join(
                    f"{name}: {cell}" if name else cell for name, cell in line.fields)}
               for line in unsure if line.loose and line.candidate is not None]
    unread += extra
    units = _units(lines)
    held: set[int] = set()  # a section with a question of its own is in its stage or in the entries that take its place
    peers, loose = _peers(lines, form, sections, group, names, units, held, one=len(drafts) == 1)
    unread += loose
    extra += loose
    for peer in peers:
        evidence.append(f"line {peer.line}: the section {peer.stage.title!r} stands beside the stages and {peer.why}; the "
                        "owner is asked whether it is one")
    for peer in _hole_peers(gaps, names):
        evidence.append(f"line {peer.line}: {peer.why}; the owner is asked")
        peers.append(peer)
    peers.sort(key=lambda peer: peer.line)
    asked = held if plan else set()
    above = _above(lines, found.marks)
    if plan:
        own = [draft.line for draft in drafts.values()]
        passed_by = asked | group | above | found.marks
        if unsure:  # what stands below a place of the question is shown with it
            both = _collect(lines, form, frozenset(group))
            places = {both.where.get(number) for number in group}
            passed_by |= {line.number for name, draft in both.drafts.items() if name in places
                          for section, _ in draft.sections for line in section}
        for unit in _not_placed([unit for unit in units if min(own) < unit.line < max(own) and unit.line not in passed_by],
                                _given_back(found), told, unread):
            if unit.head or lines[unit.line - 1].passed is not None or is_usual_section(_name_of(lines[unit.line - 1])):
                continue
            # No rule knows this form, and it stands among the stages.
            made = f"L{unit.line}" if f"L{unit.line}" not in names else f"L{unit.line}-x"
            names.add(made)
            stage = Stage(made, unit.text[:80], unit.text[:STAGE_TEXT], "", [], unit.line)
            peers.append(Peer(unit.line, "it stands between two of them and in none", stage, tuple(_net([unit], set())),
                              "text" if lines[unit.line - 1].grouping else "phase"))
            evidence.append(f"line {unit.line}: {unit.text[:80]!r} stands between the stages and in none of them; the owner is "
                            "asked")
            asked.add(unit.line)
        peers.sort(key=lambda peer: peer.line)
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
            if not plan:
                other += _named_beside(lines, whole, {item["line"] for item in other}, told)
            other += _rest_of(lines, units, whole, alternative, told, other, asked, _given_back(whole))
    if plan:
        # A place the owner is asked about and calls text is named as well, wherever it stands: the answer may be wrong.
        given = {number: said for number, said in _given_back(found).items() if number not in group}
        unread += _rest_of(lines, units, found, stages, told, unread, asked, given)
    elif from_plan_flag:
        unread = _whole_file(lines, units)
    more = {"unread": _numbered(_named_entries(unread, units, lines)),
            "alternative_unread": _numbered(_named_entries(other, units, lines))}

    counted = [line for line in tasks if _ANY_COUNTED.match(said := _bare_start(line.content)) or _NUMBERING.match(said)]
    advice = "text" if ambiguous and (all(line.overview for line in unsure) or tasks and len(counted) < 2) else "phases"
    if plan and len(stages) >= 2:
        return Detection("PLAN", stages, [f"{len(stages)} stages are marked explicitly", *evidence], False, ambiguous,
                         alternative, peers=peers, recommended=advice, **more)
    reasons = ["no line marks a stage with a stage word and a number or with a stage identifier"]
    if len(stages) == 1:
        only = next(iter(drafts.values()))
        if plan:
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
    goal = Detection("GOAL", [], reasons, numbered >= 2, ambiguous, alternative, recommended=advice,
                     unread=more["unread"] if from_plan_flag else [], alternative_unread=more["alternative_unread"])
    return _asked_as_a_whole(source, goal) if from_plan_flag and once_more and not ambiguous and not noted else goal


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
