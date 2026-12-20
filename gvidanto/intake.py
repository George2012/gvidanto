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
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from gvidanto import gitio, proc
from gvidanto.errors import GvidantoError, SourceMissing, ValidationError
from gvidanto.state import is_phase_id
from gvidanto.textutil import sha256_bytes, squeeze

#: Words that name a stage, each with the plurals accepted as a table header.
STAGE_WORDS: dict[str, tuple[str, ...]] = {
    "phase": ("phases", "phasen"),
    "stage": ("stages",),
    "step": ("steps",),
    "milestone": ("milestones",),
    "iteration": ("iterations",),
    "part": ("parts",),
    "этап": ("этапы",),
    "фаза": ("фазы",),
    "шаг": ("шаги",),
    "стадия": ("стадии",),
    "итерация": ("итерации",),
    "fase": ("fases", "fasi"),
    "etapa": ("etapas",),
    "paso": ("pasos",),
    "étape": ("étapes",),
    "schritt": ("schritte",),
    "阶段": (),
    "步骤": (),
    "フェーズ": (),
}

#: Words that introduce the acceptance criteria of a stage.
CRITERIA_WORDS = (
    "definition of done",
    "how to check",
    "done when",
    "acceptance",
    "criteria",
    "готово, когда",
    "как проверить",
    "критерии",
    "приёмка",
    "приемка",
    "приёмки",
    "приемки",
)

#: A label such as "Acceptance criteria for this phase:" is short. A longer
#: line that happens to contain one of the words is a sentence.
LABEL_WORD_LIMIT = 6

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
_REST = re.compile(r"^\s*(?P<delimiter>[:：]|[.)](?=\s|$)|[-–—](?=\s|$))?\s*(?P<title>.*)$")
_PLAIN_NUMBER = re.compile(rf"^(?P<number>{_NUMBER})\.?$")
_ANY_STAGE_WORD = re.compile(rf"(?<!\w)(?i:{_WORDS})(?!\w)")
_CRITERIA = re.compile("(?<!\\w)(?i:" + "|".join(re.escape(word) for word in CRITERIA_WORDS) + ")(?!\\w)")

_FENCE = re.compile(r"^\s*(```|~~~)")
_HEADING = re.compile(r"^ {0,3}(?P<marks>#{1,6})[ \t]+(?P<content>.*?)(?:[ \t]+#+)?[ \t]*$")
_LIST_ITEM = re.compile(r"^(?P<indent>[ \t]*)(?P<bullet>[-*+•]|[0-9]{1,3}[.)])[ \t]+(?P<content>\S.*)$")
_CHECKBOX = re.compile(r"^\[[ xX]\][ \t]+")
_BOLD = re.compile(r"^(\*\*|__)(.+?)\1(.*)$")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_CELL_SPLIT = re.compile(r"(?<!\\)\|")
_SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")

_KIND_NAMES = {"heading": "heading", "line": "line", "list": "list item", "table": "table row"}


@dataclass(frozen=True)
class Stage:
    """One stage of a supplied plan, as the source names it."""

    id: str
    label: str
    title: str
    body: str
    criteria: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "title": self.title, "criteria": list(self.criteria)}


@dataclass(frozen=True)
class Detection:
    """The input mode of a request and the reasons for it."""

    mode: str
    stages: list[Stage]
    evidence: list[str]
    ambiguous_order: bool

    def to_dict(self) -> dict[str, Any]:
        """What ``state["detection"]`` stores. The bodies stay in the request text."""
        return {
            "mode": self.mode,
            "evidence": list(self.evidence),
            "ambiguous_order": self.ambiguous_order,
            "stages": [stage.to_dict() for stage in self.stages],
        }


@dataclass(frozen=True)
class _Marker:
    kind: str  # "heading", "line", "list" or "table"
    level: int  # heading level, 0 for the other kinds
    family: str | None  # the stage word; None for a bare identifier
    id: str
    label: str
    title: str
    explicit: bool  # a stage word in a form that cannot be running prose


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
    cell: str | None = None  # the criteria cell of a table row
    shown: str | None = None  # a table row rewritten as "Header: cell" lines

    @property
    def body_text(self) -> str:
        return self.shown if self.shown is not None else self.raw.rstrip()


class _Draft:
    """A stage while its text is still being collected."""

    def __init__(self, marker: _Marker) -> None:
        self.id = marker.id
        self.label = marker.label
        self.title = marker.title
        self.explicit = False
        self.sections: list[list[_Line]] = []

    def open_section(self) -> list[_Line]:
        self.sections.append([])
        return self.sections[-1]

    def build(self) -> Stage:
        criteria: list[str] = []
        seen: set[str] = set()
        for section in self.sections:
            for item in _criteria_in(section):
                if item not in seen:
                    seen.add(item)
                    criteria.append(item)
        blocks = ["\n".join(line.body_text for line in section).strip("\n") for section in self.sections]
        body = "\n\n".join(block for block in blocks if block.strip())
        return Stage(self.id, self.label, self.title, body, criteria)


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
    rest = _REST.match(match.group("rest"))
    if rest is None:
        return None
    if not strong and match.group("rest").strip() and not rest.group("delimiter"):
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
    return family, identifier, squeeze(match.group("label")), _clean_title(rest.group("title"))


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
    if not first:
        return None
    others = [
        cell for index, cell in enumerate(cells) if index >= 1 and index != criteria_column and cell.strip()
    ]
    # A row that gives no title of its own is titled by its first other cell.
    fallback = _clean_title(others[0]) if others else ""

    def marker(stage_family: str | None, identifier: str, label: str, title: str, explicit: bool) -> _Marker:
        return _Marker("table", 0, stage_family, identifier, label, title or fallback, explicit)

    word = _word_marker(first, strong=True)
    if word is not None:
        return marker(*word, True)
    bare = _bare_marker(first)
    if bare is not None:
        return marker(family, *bare, family is not None)
    if family is None:
        return None
    number = _PLAIN_NUMBER.match(first)
    if number is not None:
        return marker(family, "P" + number.group("number"), first, "", True)
    if not numbered and is_phase_id(first):
        return marker(family, first, first, "", True)
    return None


def _classify(text: str) -> list[_Line]:
    lines = [_Line(number, raw) for number, raw in enumerate(text.split("\n"), start=1)]
    fenced = False
    for line in lines:
        if _FENCE.match(line.raw):
            fenced = not fenced
            line.kind = "code"
        elif fenced:
            line.kind = "code"
        elif not line.raw.strip():
            line.kind = "blank"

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
        criteria_column = next(
            (position for position, cell in enumerate(header) if position >= 1 and _CRITERIA.search(cell)), None
        )
        head.kind = rule.kind = "table"
        index += 2
        while index < len(lines) and lines[index].kind == "text" and "|" in lines[index].raw:
            row = lines[index]
            cells = _cells(row.raw)
            row.kind = "table"
            if criteria_column is not None and criteria_column < len(cells) and cells[criteria_column].strip():
                row.cell = squeeze(cells[criteria_column])
            pairs = [
                f"{name}: {cell}" if name else cell
                for name, cell in zip(header[1:], cells[1:])
                if cell.strip()
            ]
            row.marker = _table_row_marker(cells, header, family, numbered, criteria_column)
            if row.marker is not None:
                row.shown = "\n".join(pairs)
            index += 1

    for line in lines:
        if line.kind != "text":
            continue
        heading = _HEADING.match(line.raw)
        if heading is not None:
            line.kind = "heading"
            line.level = len(heading.group("marks"))
            line.content = heading.group("content").strip()
            content, _ = _unbold(line.content)
            word = _word_marker(content, strong=True)
            if word is not None:
                line.marker = _Marker("heading", line.level, *word, True)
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
            line.content = _CHECKBOX.sub("", item.group("content")).strip()
            content, bold = _unbold(line.content)
            word = _word_marker(content, strong=bold)
            if word is not None:
                line.marker = _Marker("list", 0, *word, True)
            continue
        line.indent = _indent(line.raw)
        line.content = line.raw.strip()
        content, bold = _unbold(line.content)
        word = _word_marker(content, strong=bold)
        if word is not None:
            line.marker = _Marker("line", 0, *word, bold)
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


def _criteria_in(section: list[_Line]) -> list[str]:
    """Criteria of one block of stage text, verbatim apart from white space.

    Every list item that follows a criteria label, up to the next blank
    line, is one criterion; so is the cell of a table column whose header
    is such a label.
    """
    found: list[str] = []
    index = 0
    while index < len(section):
        line = section[index]
        if line.kind == "table" and line.cell:
            found.append(line.cell)
        if not _is_label(line):
            index += 1
            continue
        cursor = index + 1
        while cursor < len(section) and section[cursor].kind == "blank":
            cursor += 1
        items: list[str] = []
        while cursor < len(section):
            entry = section[cursor]
            if entry.kind == "list":
                if _is_label(entry) or (line.kind == "list" and entry.indent <= line.indent):
                    break
                items.append(squeeze(entry.content))
            elif entry.kind == "text" and items and entry.indent > 0 and not _is_label(entry):
                items[-1] = squeeze(items[-1] + " " + entry.content)
            else:
                break
            cursor += 1
        found.extend(item for item in items if item)
        index = max(cursor, index + 1)
    return found


# -- the decision ---------------------------------------------------------------


def _normalise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    return unicodedata.normalize("NFC", text)


def detect(text: str, *, from_plan_flag: bool = False) -> Detection:
    """The input mode of ``text`` by fixed rules; see the module description.

    ``from_plan_flag`` says that the text came from a file named as a plan.
    It never turns a specification into a plan: only stage markers do.
    """
    if not isinstance(text, str):
        raise ValidationError("the request is not text")
    lines = _classify(_normalise(text))
    evidence: list[str] = []
    drafts: dict[str, _Draft] = {}
    primary: tuple[str, int] | None = None
    family: str | None = None
    current: list[_Line] | None = None
    current_level = 0

    for line in lines:
        marker = line.marker
        if marker is not None:
            compatible = marker.family is None or family is None or marker.family == family
            name = _KIND_NAMES[marker.kind]
            accepted = primary is None or ((marker.kind, marker.level) == primary and compatible)
            if accepted or (marker.id in drafts and compatible):
                if primary is None:
                    primary = (marker.kind, marker.level)
                if family is None:
                    family = marker.family
                draft = drafts.get(marker.id)
                if draft is None:
                    draft = drafts[marker.id] = _Draft(marker)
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
                else:
                    current = draft.open_section()
                    current_level = marker.level
                continue
            evidence.append(
                f"line {line.number}: {name} {marker.label!r} looks like a stage marker in another form "
                "than the stages of this text; it is kept as text"
            )
        if line.kind == "heading" and current is not None and (current_level == 0 or line.level <= current_level):
            current = None
        if current is not None:
            current.append(line)

    stages = [draft.build() for draft in drafts.values()]
    if len(stages) >= 2:
        return Detection("PLAN", stages, [f"{len(stages)} stages are marked explicitly", *evidence], False)
    reasons = ["no line marks a stage with a stage word and a number or with a stage identifier"]
    if len(stages) == 1:
        only = next(iter(drafts.values()))
        if only.explicit and any(character.isdigit() for character in only.id):
            return Detection("PLAN", stages, ["one stage is marked with a stage word and a number", *evidence], False)
        reasons = [
            f"only one line looks like a stage marker ({only.label!r}), and a single marker counts only with "
            "a stage word and a number in a heading, a list item, a bold line or a table"
        ]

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
    return Detection("GOAL", [], reasons, numbered >= 2)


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
