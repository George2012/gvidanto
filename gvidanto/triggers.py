"""Which workflows of a repository can report on one commit, read from their files.

A repository may have workflows that never run for a pull request: a release
workflow that starts on a tag, a nightly job. Waiting for their results
would never end, and reading their silence as "nothing failed" would be a
guess. So the triggers of every active workflow are read from its file at
the commit, and each workflow is one of three: *expected* (it runs for this
commit), *excluded* (it is proven that it does not) or *possible*
(everything else).

The standard library reads no YAML, and this module does not try to: it
understands the plain ways to write the ``on`` block and nothing more. What
it does not understand in full proves nothing, so the workflow stays
*possible*. Nothing here is taken from the text of a pull request, and a
workflow that the change itself stopped from running is never excluded.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

#: Events that never start a run for the commit of a pushed branch or of an open pull request.
_ELSEWHERE = frozenset({
    "schedule", "workflow_dispatch", "repository_dispatch", "workflow_call", "release", "issues", "issue_comment",
    "label", "milestone", "gollum", "watch", "fork", "delete", "discussion", "discussion_comment",
})
#: Kinds of pull-request activity that neither opens a pull request nor moves its head.
_SIDE_ACTIVITY = frozenset({
    "assigned", "unassigned", "labeled", "unlabeled", "closed", "converted_to_draft", "locked", "unlocked",
    "review_requested", "review_request_removed", "milestoned", "demilestoned",
})
_WORKFLOW_FILE = re.compile(r"^\.github/workflows/[A-Za-z0-9._-]+\.ya?ml\Z")
_TOP_KEY = re.compile(r"^(?P<key>[A-Za-z_][A-Za-z0-9_-]*|\"[A-Za-z_-]+\"|'[A-Za-z_-]+')\s*:(?:\s+(?P<rest>.*))?$")
_KEY = re.compile(r"^(?P<key>[a-z_-]+)\s*:(?:\s+(?P<rest>.*))?$")
_PLAIN = re.compile(r"^[A-Za-z0-9_./][A-Za-z0-9_./*+?!-]*\Z")
#: The longest file that is read as a workflow, in characters.
MAX_FILE = 256 * 1024

YES, NO, MAYBE = "yes", "no", "maybe"


@dataclass(frozen=True)
class Scope:
    """What the workflows of a repository mean for one commit."""

    #: ``(path, event)`` of every run that has to appear for the commit.
    expected: tuple[tuple[str, str], ...] = ()
    #: Names of workflows that may run for it; nobody can say from here.
    possible: tuple[str, ...] = ()
    #: Names of workflows proven not to run for it.
    excluded: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        """Whether any workflow may report for the commit."""
        return bool(self.expected or self.possible)


class _Unclear(Exception):
    """The text is not written in one of the plain ways this module understands."""


def _bare(line: str) -> str:
    """``line`` without its comment and its trailing spaces."""
    quote = ""
    for at, char in enumerate(line):
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char == "#" and (at == 0 or line[at - 1] in " \t"):
            line = line[:at]
            break
    if quote:
        raise _Unclear
    return line.rstrip()


def _scalar(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        inner = text[1:-1]
        if text[0] in inner or "\\" in inner:
            raise _Unclear
        return inner
    if not _PLAIN.match(text):
        raise _Unclear
    return text


def _values(text: str) -> list[str]:
    """A scalar or a one-line list."""
    text = text.strip()
    if text.startswith("["):
        if not text.endswith("]"):
            raise _Unclear
        inner = text[1:-1].strip()
        parts = [part for part in inner.split(",")]
        if parts and not parts[-1].strip():
            parts.pop()
        return [_scalar(part) for part in parts]
    return [_scalar(text)]


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _filters(lines: list[str]) -> dict[str, list[str]]:
    """The filters below one event: a name with a value, a one-line list or a list of lines."""
    found: dict[str, list[str]] = {}
    if not lines:
        return found
    level = _indent(lines[0])
    current: list[str] | None = None
    for line in lines:
        body = line.strip()
        if body.startswith("- "):
            if current is None or _indent(line) < level:
                raise _Unclear
            current.append(_scalar(body[2:]))
            continue
        match = _KEY.match(body)
        if _indent(line) != level or match is None or match["key"] in found:
            raise _Unclear
        current = found[match["key"]] = []
        if match["rest"]:
            current.extend(_values(match["rest"]))
            current = None
    if not all(found.values()):
        raise _Unclear  # a filter without a value means something this module does not decide
    return found


def _block(text: str) -> tuple[str, list[str]]:
    """What stands behind ``on:`` on its line, and the lines below it."""
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").split("\n")
    rest: str | None = None
    below: list[str] = []
    inside = began = False
    for raw in lines:
        stripped = raw.strip()
        if raw[:1] in (" ", "\t", "") or stripped.startswith("#"):
            if inside and stripped and not stripped.startswith("#"):
                below.append(raw)
            continue
        if stripped == "---" and not began:
            began = True
            continue
        began = True
        if raw.startswith("- ") and inside:
            below.append(raw)
            continue
        match = _TOP_KEY.match(_bare(raw))
        if match is None:
            raise _Unclear
        inside = match["key"].strip("\"'") == "on"
        if inside:
            if rest is not None:
                raise _Unclear
            rest = match["rest"] or ""
    if rest is None:
        raise _Unclear
    return rest, below


def read(text: str) -> dict[str, dict[str, list[str]] | None] | None:
    """The events of a workflow file with their filters, or ``None`` when they are not understood in full.

    The filters of one event are ``None`` when that event alone is unclear.
    """
    if len(text) > MAX_FILE:
        return None
    try:
        rest, raw = _block(text)
        if rest:
            if raw:
                return None
            return {name: {} for name in _values(rest)} or None
        if any("\t" in line for line in raw):
            return None
        lines = [line for line in (_bare(item) for item in raw) if line]
        if not lines:
            return None
        level = _indent(lines[0])
        events: dict[str, dict[str, list[str]] | None] = {}
        if lines[0].strip().startswith("- "):
            for line in lines:
                if _indent(line) != level or not line.strip().startswith("- "):
                    return None
                events[_scalar(line.strip()[2:])] = {}
            return events
        blocks: list[tuple[str, list[str]]] = []
        for line in lines:
            if _indent(line) == level:
                match = _KEY.match(line.strip())
                if match is None or match["rest"] or any(match["key"] == name for name, _ in blocks):
                    return None
                blocks.append((match["key"], []))
            elif _indent(line) < level:
                return None
            else:
                blocks[-1][1].append(line)
        for name, below in blocks:
            if name in _ELSEWHERE:
                events[name] = {}
                continue
            try:
                events[name] = _filters(below)
            except _Unclear:
                events[name] = None
        return events
    except _Unclear:
        return None


def _matches(patterns: Sequence[str], name: str) -> str:
    """Whether a branch name fits one of the patterns of a filter."""
    unclear = False
    for pattern in patterns:
        if re.search(r"[?+\[\]!\\]", pattern):
            unclear = True
            continue
        parts = re.split(r"(\*\*|\*)", pattern)
        regex = "".join({"**": ".*", "*": "[^/]*"}.get(part, re.escape(part)) for part in parts)
        if re.fullmatch(regex, name):
            # A later pattern may take the name out again; only "!" does that, and it is unclear above.
            return MAYBE if unclear or any("!" in item for item in patterns) else YES
    return MAYBE if unclear else NO


def verdict(event: str, filters: Mapping[str, Sequence[str]] | None, *, branch: str, target: str | None) -> str:
    """Whether ``event`` starts a run for a commit pushed to ``branch``; ``target`` is the base of its pull request."""
    if event in _ELSEWHERE:
        return NO
    pull = event in ("pull_request", "pull_request_target")
    if pull and target is None:
        return NO
    if filters is None or not (pull or event == "push"):
        return MAYBE
    known = {"branches", "branches-ignore", "paths", "paths-ignore", *(("types",) if pull else ("tags", "tags-ignore"))}
    if set(filters) - known:
        return MAYBE
    answer = YES
    name = str(target) if pull else branch
    if "branches" in filters:
        answer = _matches(filters["branches"], name)
    elif "branches-ignore" in filters:
        answer = {YES: NO, NO: YES, MAYBE: MAYBE}[_matches(filters["branches-ignore"], name)]
    elif not pull and ("tags" in filters or "tags-ignore" in filters):
        return NO  # a push of a branch starts nothing when only tags are named
    if "types" in filters:
        kinds = set(filters["types"])
        if kinds <= _SIDE_ACTIVITY:
            return NO
        if not {"opened", "synchronize"} <= kinds:
            answer = NO if answer == NO else MAYBE
    if answer == YES and ("paths" in filters or "paths-ignore" in filters):
        return MAYBE
    return answer


#: How a workflow file is read: its text, ``""`` when the commit has no such file, ``None`` when it could not be read.
Reader = Callable[[str, str], "str | None"]


def _answers(text: str | None, only: Callable[[str], bool], **where: Any) -> dict[str, str] | None:
    if text is None:
        return None
    if not text:
        return {}
    events = read(text)
    if events is None:
        return None
    return {event: verdict(event, filters, **where) for event, filters in events.items() if only(event)}


def scope(
    workflows: Sequence[tuple[str, str]], read_file: Reader, *, head: str, branch: str,
    base: str | None = None, target: str | None = None,
) -> Scope:
    """What the active ``workflows`` (name, path) mean for the commit ``head`` of ``branch``.

    With ``base`` and ``target`` the commit is the head of a pull request. A
    workflow is then excluded only when its file says so at the base as well:
    a change cannot take a check away from itself. ``pull_request_target``
    follows the file of the base, every other event the file of the head.
    """
    expected: list[tuple[str, str]] = []
    possible: list[str] = []
    excluded: list[str] = []
    for name, path in workflows:
        if not _WORKFLOW_FILE.match(path):
            possible.append(name)  # a workflow GitHub itself defines: its triggers are nowhere to be read
            continue
        texts = [read_file(head, path)] + ([read_file(base, path)] if base is not None else [])
        where = {"branch": branch, "target": target}
        at_head = _answers(texts[0], lambda event: event != "pull_request_target" or base is None, **where)
        at_base = _answers(texts[-1], lambda event: True, **where) if base is not None else at_head
        if at_head is None or at_base is None or not any(texts):
            possible.append(name)
            continue
        runs = [(path, event) for event, answer in at_head.items() if answer == YES]
        if base is not None and at_base.get("pull_request_target") == YES:
            runs.append((path, "pull_request_target"))
        expected += runs
        if any(answer != NO for answer in (*at_head.values(), *at_base.values())) and not runs:
            possible.append(name)
        elif not runs:
            excluded.append(name)
    return Scope(tuple(sorted(expected)), tuple(possible), tuple(excluded))


__all__ = ["MAYBE", "NO", "Scope", "YES", "read", "scope", "verdict"]
