"""Where a line names its own criterion, and what a cell or a criterion says that is still open.

A line such as "Harvest. Done when: the crop is in" says two things: a name
and a criterion. :func:`split_tail` takes them apart, whatever stands between
them (a full stop, a dash, a bracket, bold signs, nothing at all), so that
:mod:`gvidanto.intake` reads the line like a title with "Done when: ..." on a
line of its own below it. A name is never dropped here: a line whose label
says more than that a criterion follows gives that part back as its head.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from gvidanto.stagewords import CRITERIA_WORDS, NO_LABEL, PLACEHOLDERS, STAGE_WORDS, WHEN_WORDS
from gvidanto.textutil import squeeze

CRITERIA = re.compile("(?<!\\w)(?i:" + "|".join(re.escape(word) for word in CRITERIA_WORDS)
                      + ")(?!\\w)|验收标准|驗收標準|受け入れ基準|受入基準|完了条件|完成标准|完成条件")
_PARTS = frozenset(part.casefold() for word in CRITERIA_WORDS for part in re.findall(r"[^\W\d_]+", word)) | {"exit", "entry"}
#: What may stand between a name and the label of its criterion, read backwards from the label.
_BETWEEN = re.compile(r"(?:[.!?;,:/|。！？；，、：،؛؟۔)\]）】]|(?:(?<=\s)|(?<=^))[-–—‒―→~=]+(?=\s)|[-–—]+(?=\s)|[([（【]|\*\*|__|[*_])[\s*_]*$")
#: The rest of the label, its colon and the signs of emphasis around it: " criteria:** ".
_COLON = re.compile(r"(?P<rest>[^:：.!?;。；]{0,40}?)(?:[\s*_]*[:：][ \t]*(?:[*_]{1,3}(?=\s|$))?|[*_]*\s+[-–—]+(?=\s))\s*(?P<said>.*)$")
#: The words of a name in front of a label, where the line marks no stage.
HEAD_WORDS = 12
_OPEN = {"(": ")", "[": "]", "（": "）", "【": "】"}
_SIGNS = re.compile(r"[\s\-–—‒―?.…·_*]*")
#: The digits of other scripts, one for one.
DIGITS = {ord(sign): str(number) for row in ("٠١٢٣٤٥٦٧٨٩", "۰۱۲۳۴۵۶۷۸۹", "０１２３４５６７８９") for number, sign in enumerate(row)}
#: Signs that only turn the direction of a text. Two texts that differ in them alone read the same.
DIRECTION = re.compile("[\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]")


@dataclass(frozen=True)
class Tail:
    """A line taken apart: the name, the label word for word and the criterion (``""``: a list below holds them)."""

    head: str
    label: str
    said: str


def is_open(text: str) -> bool:
    """Whether a text is only a placeholder: nothing, dashes, "TBD", "n/a"."""
    plain = squeeze(text).strip("*_`()[]<>").strip()
    return _SIGNS.fullmatch(plain) is not None or plain.rstrip(".:?!").casefold() in PLACEHOLDERS or (
        plain.casefold() in PLACEHOLDERS)


def beyond_criteria(name: str) -> list[str]:
    """The words of a title that say more than that criteria follow."""
    return [word for word in re.findall(r"[^\W\d_]+", CRITERIA.sub(" ", name))
            if len(word) > 3 and word.casefold() not in _PARTS]


def _names(head: str) -> bool:
    """Whether words directly in front of a label are a name: "Harvest done when:", and not "Overall acceptance:"."""
    words = re.findall(r"[^\W\d_]+", CRITERIA.sub(" ", head))
    return any(word.casefold() not in NO_LABEL and word.casefold() not in _PARTS for word in words) or (
        re.search(r"\d", head) is not None and any(word.casefold() in STAGE_WORDS for word in words))


def _even(text: str) -> str:
    """The text with every sign of bold closed: the cut may have parted a pair."""
    text = text.strip()
    for sign in ("**", "__"):
        if text.count(sign) % 2:
            text = text + sign if text.startswith(sign) else text[:-2].rstrip() if text.endswith(sign) else text.replace(sign, "", 1)
    return text


def split_tail(text: str, *, item: bool = False) -> Tail | None:
    """The name of a line and the criterion behind it, or ``None`` where the line does not say both.

    A label with a colon counts behind any separator, and without one when
    a name stands directly in front of it. Without a colon only a label that
    ends like "done when" counts, behind a separator; a comma is one in an
    ``item`` and in a short line only, since a sentence has commas too.
    """
    for match in CRITERIA.finditer(text):
        before = text[:match.start()]
        if not any(sign.isalnum() for sign in before):
            return None  # the line begins with the label
        after = text[match.end():]
        between = _BETWEEN.search(before, max(0, len(before) - 16))
        name = before[:between.start()] if between is not None else before
        if not any(sign.isalnum() for sign in name) or CRITERIA.search(name) and not beyond_criteria(name):
            return None
        colon = _COLON.match(after)
        if colon is not None and (len(colon.group("rest").split()) > 3 or between is None and (
                not _names(before) or any(word.casefold() not in _PARTS for word in re.findall(r"\w+", colon.group("rest"))))):
            colon = None
        if colon is not None:
            said = colon.group("said")
        elif between is not None and after[:1].isspace() and match.group(0).split()[-1].casefold() in WHEN_WORDS and (
            not between.group(0).strip().startswith((",", "،", "，", "、")) or item or len(name.split()) <= 4
        ) and any(sign.isalnum() for sign in after):
            said = after.strip()
        else:
            continue
        signs = between.group(0).strip() if between is not None else ""
        rest = ""
        if signs[:1] in _OPEN:
            shut, depth = _OPEN[signs[0]], 1
            for place, sign in enumerate(said):
                depth += (sign == signs[0]) - (sign == shut)
                if not depth:
                    said, rest = said[:place], said[place + 1:]
                    break
        label = text[match.start():len(text) - len(after)] + (after[:colon.start("said")] if colon is not None else "")
        said = said.strip()
        for sign in ("**", "__"):
            if said.count(sign) % 2:
                said = said[:-2].rstrip() if said.endswith(sign) else said[2:].lstrip() if said.startswith(sign) else said
        if any(sign.isalnum() for sign in rest):
            name = f"{name.rstrip()} {rest.strip()}"
        return Tail(squeeze(_even(name)), squeeze(label).rstrip("*_ -–—"), squeeze(said))
    return None


__all__ = ["CRITERIA", "DIGITS", "DIRECTION", "HEAD_WORDS", "Tail", "beyond_criteria", "is_open", "split_tail"]
