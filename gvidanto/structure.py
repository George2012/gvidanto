"""Whether a text repeats a form, without knowing a single word of it (D-187).

A list of stage words cannot know what somebody calls the parts of a plan:
"Release 1", "Sürüm 1", "Toleo la kwanza". What they have in common is no
word but a repetition: one label with another number each time, headings side
by side that each hold something, one small label ("Tasks:") that comes back,
items that each hold items, the rows of a table. This module sees only that.
It does not say that such a text is a plan. It says that nobody but the owner
can tell, so they are asked (``planflow.with_reading``).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from typing import Any

#: The words a label may have in front of its number, and a small label at all.
LABEL_WORDS = 5
_ROMAN = re.compile(r"(?=[IVXLC])(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})")
_ORDINAL = re.compile(r"[\s>#*_]*(\d{1,3})[.)]\s")
#: A small label behind the name of a line, whatever stands in front of it.
_INSIDE = re.compile(r"\w[^\w:：]*(?:[.;,，；。—–(（\[*_]|\s-)\s*[*_]*([^\W\d_][\w'’ ]{0,40}?)\s*[:：][*_]*(?=\s|\w)")
_TOKEN = re.compile(r"\w+(?:\.\w+)*|\S")
#: Where the label of a line ends at the latest.
_ENDS = re.compile(r"[:：;；,，、。!?！？|(（\[]|\.(?=\s|$)|\s[-–—−]+\s")


def _value(sign: str) -> float | None:
    """The number one sign stands for, in any script: a digit, ``Ⅱ``, ``②``, ``三``."""
    return unicodedata.numeric(sign, None)


def counter(text: str) -> tuple[tuple[str, str], str] | None:
    """The label at the beginning of a line with its number taken out, and that number; ``None`` without both.

    ``text`` comes without the signs of a list or a heading. A number alone
    ("1. Open the page") has no label. One in front of its word ("1st
    release", "2 этап") has that word as its label.
    """
    end = _ENDS.search(text)
    head = text[:end.start()] if end is not None else text
    before: list[str] = []
    tokens = _TOKEN.findall(head)
    for place, token in enumerate(tokens[:LABEL_WORDS + 1]):
        signs = [index for index, sign in enumerate(token) if _value(sign) is not None]
        if signs:
            first, last = signs[0], signs[0]
            while last + 1 < len(token) and (_value(token[last + 1]) is not None or token[last + 1] == "." and last + 2 < len(token)):
                last += 1
            front, number, behind = token[:first], token[first:last + 1], token[last + 1:]
        elif before and (_ROMAN.fullmatch(token) or len(token) == 1 and token.isalpha() and token.upper() == token != token.lower()):
            front, number, behind = "", token, ""
        else:
            before.append(token.casefold())
            continue
        label = " ".join([*before, front.casefold()]).strip()
        if any(sign.isalpha() for sign in label):
            return (label, ""), number
        word = behind.casefold() if len(behind) and not behind.isascii() else next(
            (later.casefold() for later in tokens[place + 1:] if later[0].isalpha()), "")
        return (("", word), number) if word else None
    return None


def _ordinal(raw: str) -> tuple[tuple[str, str], str] | None:
    """The label behind a number with a full stop, where that makes an ordinal of it: "1. Sürüm: ...", "**2. Aşama** ..."."""
    found = _ORDINAL.match(raw)
    if found is None:
        return None
    rest = raw[found.end():]
    ends = [match for match in (re.search(r"\*\*|__", rest), _ENDS.search(rest)) if match is not None and match.start()]
    if not ends:
        return None
    label = rest[:min(match.start() for match in ends)].casefold().split()
    if not 0 < len(label) <= LABEL_WORDS or not any(sign.isalpha() for sign in "".join(label)):
        return None
    return ("", " ".join(label)), found[1]


def small_label(text: str) -> str | None:
    """A label at the beginning of a line that ends with a colon: "Tasks:", "Bitti sayılır: ..."."""
    found = re.match(r"([^:：]{1,60}?)\s*[:：](?=\s|$|\D)", text)
    if found is None or not any(sign.isalpha() for sign in found[1]) or len(found[1].split()) > LABEL_WORDS or "//" in text[:found.end() + 2]:
        return None
    return " ".join(found[1].casefold().split())


def repeated(
    rows: Sequence[Any], words: Callable[[str], str], usual: Callable[[str], bool], steps: Callable[[str], bool]
) -> list[int]:
    """The lines at which the repeated parts of a text begin, two or more of them; empty when nothing repeats.

    ``rows`` are the lines (``number``, ``raw``, ``kind``, ``level``),
    ``words`` takes the signs off one, ``usual`` knows the name of a section
    that is text ("Notes"), and ``steps`` a line that says steps to reproduce
    a defect follow: a flat series right below it is no part of a plan. A
    plain list, numbered or not, repeats nothing but its sign and is none.
    """
    lines = [row for row in rows if row.kind not in ("blank", "code") and any(map(str.isalnum, words(row.raw)))]
    place = {row.number: index for index, row in enumerate(lines)}

    def holds(row: Any, starts: set[int]) -> bool:
        index = place[row.number] + 1
        return index < len(lines) and lines[index].number not in starts

    # One label, another number each time.
    counted: dict[tuple[str, str], list[tuple[Any, str]]] = {}
    for row in lines:
        found = counter(words(row.raw)) if row.kind != "table" else None
        if found is None and row.kind != "table":
            found = _ordinal(row.raw)
        if found is not None:
            counted.setdefault(found[0], []).append((row, found[1]))
    groups = []
    for same in counted.values():
        if len({number for _, number in same}) < 2:
            continue
        forms: dict[tuple[str, int], list[tuple[Any, str]]] = {}
        for row, number in same:
            forms.setdefault(row.shape, []).append((row, number))
        whole = [form for form in forms.values() if len({number for _, number in form}) >= 2]
        if whole:  # an overview lists the parts and headings begin them: the ones that hold something count
            held = []
            for form in whole:
                starts = {row.number for row, _ in form}
                held.append(sum(holds(row, starts) for row, _ in form))
            same = whole[held.index(max(held))]
        starts = {row.number for row, _ in same}
        first = place[same[0][0].number]
        flat = not any(holds(row, starts) for row, _ in same[:-1])
        if flat and first and steps(lines[first - 1].raw):
            continue
        seen: set[str] = set()
        groups.append([row.number for row, number in same if not (number in seen or seen.add(number))])  # type: ignore[func-returns-value]
    if groups:
        return min(groups, key=lambda group: group[0])

    # One label with a number written as a word: "Primera entrega: ...", "Segunda entrega: ...".
    spelled: dict[tuple[int, int, tuple[str, ...]], list[tuple[int, str]]] = {}
    for index, row in enumerate(lines):
        text = words(row.raw)
        end = _ENDS.search(text)
        if row.kind == "table" or end is None and row.kind != "heading" and row.shape[0] != "text whole" or (
                index and steps(lines[index - 1].raw)):
            continue
        tokens = [token.casefold() for token in _TOKEN.findall(text[:end.start()] if end is not None else text)]
        if not 2 <= len(tokens) <= LABEL_WORDS:
            continue
        for at, token in enumerate(tokens):
            if len(tokens) > 2 or not at:  # "Fix search:" and "Fix pictures:" share a verb and no label
                spelled.setdefault((len(tokens), at, (*tokens[:at], *tokens[at + 1:])), []).append((row.number, token))
    for found in spelled.values():
        if len({token for _, token in found}) >= 2:
            return [number for number, _ in found]

    # Headings side by side that each hold something.
    shapes: dict[tuple[str, int], list[Any]] = {}
    for row in lines:
        if row.kind == "heading" or row.shape[0] == "text whole":
            shapes.setdefault(row.shape, []).append(row)
    for same in sorted(shapes.values(), key=lambda group: (group[0].kind != "heading", group[0].level)):
        starts = {row.number for row in same}
        named = [row.number for row in same if holds(row, starts) and not usual(words(row.raw).strip("*_: "))]
        if len(named) >= 2:
            return named

    # One small label that comes back: the parts begin where the paragraph or the item around it does.
    labels: dict[str, list[int]] = {}
    for row in lines:
        name = small_label(words(row.raw)) if row.kind in ("text", "item") else None
        if name is not None:
            labels.setdefault(name, []).append(row.number)
    for numbers in labels.values():
        if len(numbers) < 2:
            continue
        begins = []
        for number in numbers:
            row = rows[number - 1]
            start = number
            while start > 1 and rows[start - 2].kind != "blank" and (rows[start - 1].kind == "text" or rows[start - 1].level):
                start -= 1
            index = place.get(start, place[number])
            if start == number and index and lines[index - 1].number not in numbers and row.kind == "text":
                start = lines[index - 1].number  # a name on its own above the label
            begins.append(start)
        named = {small_label(words(rows[start - 1].raw)) or "" for start in begins}
        if len(set(begins)) >= 2 and not set(begins) & set(numbers) and (len(named) > 1 or named == {""}):
            return sorted(set(begins))  # "Error: ..." twice is a log, and "Q:" with "A:" below it no name

    # The same small label inside the lines: "Soil. Hotovo: dug", "Planting. Hotovo: sown".
    inside: dict[str, list[int]] = {}
    for row in lines:
        if row.kind == "table":
            continue
        for name in {" ".join(found.casefold().split()) for found in _INSIDE.findall(words(row.raw))}:
            inside.setdefault(name, []).append(row.number)
    for numbers in inside.values():
        if len(numbers) >= 2:
            return numbers

    # Items that each hold items, and the rows of a table.
    items = [row for row in lines if row.kind == "item" and not row.level]
    holding = [row.number for row in items if place[row.number] + 1 < len(lines) and lines[place[row.number] + 1].level > 0
               and lines[place[row.number] + 1].kind in ("item", "text")]
    if len(holding) >= 2:
        return [row.number for row in items]
    table = [row.number for row in lines if row.kind == "table"]
    return table[1:] if len(table) >= 3 else []


def sentences(text: str) -> list[str]:
    """The parts of one line: its sentences, and what a semicolon, an arrow or a bar keeps apart."""
    return [part for part in re.split(r"(?<=[.!?;])\s+|(?<=[。！？；])\s*|\s+(?:->|=>|[→|/])\s+", text) if any(map(str.isalnum, part))]


def on_one_line(text: str) -> bool:
    """Whether one line holds several parts of a counted series: "Release 1: Soil. Release 2: Planting."."""
    seen: dict[tuple[str, str], set[str]] = {}
    for part in sentences(text):
        found = counter(part)
        if found is not None:
            seen.setdefault(found[0], set()).add(found[1])
    return any(len(numbers) >= 2 for numbers in seen.values())


__all__ = ["counter", "on_one_line", "repeated", "sentences", "small_label"]
