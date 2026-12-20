"""Reading what an agent or the owner handed back.

The answer of a subagent reaches the module as the text of a result file.
The text is untrusted: it is data, and only a single JSON object is taken
from it. The harness around an agent may add a marker line, a Markdown code
fence or a backslash after ``<``; exactly these are undone, and every repair
is reported so that it can be recorded with the event. Nothing else is
guessed: a result that is still not one JSON object is refused.
"""

from __future__ import annotations

import json
import re
from typing import Any

from gvidanto.errors import ValidationError

_FENCE = re.compile(r"^```[A-Za-z0-9_+.-]*$")


def _refuse(message: str, problem: str) -> ValidationError:
    return ValidationError(message, problems=[problem])


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """An object whose key appears twice has no single meaning."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"the key {key!r} appears twice")
        result[key] = value
    return result


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a JSON value")


def _decode(text: str) -> Any:
    """Strict JSON: no duplicate key, no ``NaN``; ``ValueError`` otherwise."""
    try:
        return json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except RecursionError:
        raise ValueError("the value is nested too deeply") from None


def _opens(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("{") or bool(_FENCE.match(stripped))


def _unwrap(text: str, notes: list[str]) -> str:
    """The part of ``text`` that should be the JSON object."""
    if text.startswith("\ufeff"):
        text = text[1:]
        notes.append("removed a byte order mark")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise _refuse("the result is not a JSON object", "the result is empty")

    lines = text.split("\n")
    following = [line for line in lines[1:] if line.strip()]
    if following and not _opens(lines[0]) and _opens(following[0]):
        notes.append(f"dropped a leading marker line ({len(lines[0])} characters)")
        lines = lines[1:]
        while not lines[0].strip():
            lines = lines[1:]
    if _FENCE.match(lines[0].strip()) and len(lines) > 1:
        lines = lines[1:]  # at least one line is left, and the text ends without a blank one
        if lines[-1].strip() == "```":
            lines.pop()
        notes.append("removed a Markdown code fence")
    body = "\n".join(lines).strip()

    if body.startswith("{") and body.endswith("}"):
        return body
    try:
        _decode(body)
    except ValueError:
        pass
    else:
        # A list, a text or a number: valid JSON, but not what was asked for.
        raise _refuse("the result is not a JSON object", "the result is another kind of JSON value")
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end < start:
        raise _refuse("the result is not a JSON object", "no JSON object was found")
    before, after = body[:start].strip(), body[end + 1 :].strip()
    if before:
        notes.append(f"ignored text before the JSON object ({len(before)} characters)")
    if after:
        notes.append(f"ignored text after the JSON object ({len(after)} characters)")
    return body[start : end + 1]


def parse_result(text: str) -> tuple[dict[str, Any], list[str]]:
    """The JSON object inside a result text, and the repairs that were needed.

    Raises :class:`ValidationError` when the text does not hold exactly one
    JSON object. The returned notes are empty for a clean result.
    """
    if not isinstance(text, str):
        raise _refuse("the result is not a JSON object", "the result is not text")
    notes: list[str] = []
    body = _unwrap(text, notes)
    try:
        value = _decode(body)
    except ValueError:
        # The harness may put a backslash after "<"; undo that, once. A text
        # without such a place fails again here, with the same reason.
        repaired = body.replace("<\\", "<")
        try:
            value = _decode(repaired)
        except ValueError as second:
            raise _refuse("the result is not a JSON object", str(second)) from None
        places = body.count("<\\")
        notes.append(f"removed a backslash after '<' ({places} {'place' if places == 1 else 'places'})")
    # The text starts with "{" and ends with "}": what was decoded is an object.
    return value, notes
