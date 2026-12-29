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
#: Events only a person sets off by hand, or that run inside another workflow, which counts itself. Every other
#: event may follow a merge without anybody deciding it: the push of the merge and of a tag or branch by a program
#: after it, the closing of the pull request and of issues it names, later pull requests, a schedule, a release,
#: a deployment, a package, a status, another workflow, a call from outside.
_BY_HAND = frozenset({
    "workflow_dispatch", "workflow_call", "issue_comment", "label", "milestone", "discussion", "discussion_comment",
    "watch", "fork", "gollum", "public", "member", "branch_protection_rule",
})
_WORKFLOW_FILE = re.compile(r"^\.github/workflows/[A-Za-z0-9._-]+\.ya?ml\Z")
_TOP_KEY = re.compile(r"^(?P<key>[A-Za-z_][A-Za-z0-9_-]*|\"[A-Za-z_-]+\"|'[A-Za-z_-]+')\s*:(?:\s+(?P<rest>.*))?$")
_KEY = re.compile(r"^(?P<key>[a-z_-]+)\s*:(?:\s+(?P<rest>.*))?$")
_PLAIN = re.compile(r"^[A-Za-z0-9_./][A-Za-z0-9_./*+?!-]*\Z")
#: The longest file that is read as a workflow, in characters.
MAX_FILE = 256 * 1024
#: Line breaks and controls some YAML readers know and others do not: with one of them a line may hide another.
_ODD_BREAK = re.compile("[\x00-\x08\x0b-\x1f\x7f\x85\u2028\u2029]")
#: Workflows GitHub defines itself that never run for a pull request. The list is closed: every other one,
#: code scanning for example, may.
_NEVER_FOR_PULLS = frozenset({"dynamic/dependabot/dependabot-updates", "dynamic/pages/pages-build-deployment"})
#: Events whose definition GitHub takes from the pushed commit or the pull request. For every other event,
#: ``pull_request_target`` included, it takes the file of the default branch.
_FROM_THE_COMMIT = frozenset({"push", "pull_request", "create", "delete", "merge_group"})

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
    """``line`` without its comment and its trailing spaces. A quote opens only where a value starts."""
    quote = ""
    for at, char in enumerate(line):
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'" and (at == 0 or (line[at - 1] in " \t[,{" and line[:at].rstrip()[-1:] in ("", ":", "-", "[", ",", "{"))):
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
    if not _PLAIN.match(text) or text in ("null", "Null", "NULL"):  # "~" is no plain text here either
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
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    if _ODD_BREAK.search(text):
        raise _Unclear
    lines = text.split("\n")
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


def _events(raw: list[str]) -> dict[str, dict[str, list[str]] | None] | None:
    """The events written below ``on:``, each with its filters."""
    if not raw or not _bare(raw[0]):
        return None
    level = _indent(raw[0])
    events: dict[str, dict[str, list[str]] | None] = {}
    if raw[0].strip().startswith("- "):
        for line in map(_bare, raw):
            if _indent(line) != level or not line.strip().startswith("- "):
                return None
            events[_scalar(line.strip()[2:])] = {}
        return events
    blocks: list[tuple[str, str, list[str]]] = []
    for line in raw:
        if _indent(line) > level and blocks:
            blocks[-1][2].append(line)
            continue
        bare = _bare(line)
        match = _KEY.match(bare.strip())
        if _indent(line) != level or "\t" in bare or match is None or any(match["key"] == name for name, _, _ in blocks):
            return None
        blocks.append((match["key"], (match["rest"] or "").strip(), []))
    for name, rest, below in blocks:
        if name in _ELSEWHERE:
            events[name] = {}  # whatever is written below it: the event starts nothing for this commit
            continue
        try:
            lines = [line for line in map(_bare, below) if line]
            if rest not in ("", "{}", "null", "~") or (rest and lines) or any("\t" in line for line in lines):
                raise _Unclear
            events[name] = _filters(lines)
        except _Unclear:
            events[name] = None
    return events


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
        return _events(raw)
    except _Unclear:
        return None


def _fits(pattern: str, name: str) -> str:
    """Whether one pattern, without its ``!``, fits a branch name."""
    if re.search(r"[?+\[\]!\\]", pattern):
        return MAYBE
    parts = re.split(r"(\*\*|\*)", pattern)
    if re.fullmatch("".join({"**": ".*", "*": "[^/]*"}.get(part, re.escape(part)) for part in parts), name):
        return YES
    # For GitHub "**/" may also stand for nothing: "**/main" is "main" too.
    return MAYBE if "**/" in pattern else NO


def _matches(patterns: Sequence[str], name: str) -> str:
    """Whether a list of patterns takes a branch name: the last pattern that fits decides, ``!`` takes it out."""
    answer = NO
    for pattern in patterns:
        out = pattern.startswith("!")
        fits = _fits(pattern[1:] if out else pattern, name)
        if fits == YES:
            answer = NO if out else YES
        elif fits == MAYBE and answer != (NO if out else YES):
            # It may change the answer so far; where it could only repeat it, nothing becomes unclear.
            answer = MAYBE
    return answer


def _left_out(patterns: Sequence[str], name: str) -> str:
    """Whether a list of patterns to ignore leaves a branch name in. What ``!`` means there is not documented."""
    if any(pattern.startswith("!") for pattern in patterns):
        return MAYBE
    return {YES: NO, NO: YES, MAYBE: MAYBE}[_matches(patterns, name)]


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
    if set(filters) - known or any(name in filters and f"{name}-ignore" in filters for name in ("branches", "tags", "paths")):
        return MAYBE  # GitHub refuses a filter together with its opposite: what it does then is not guessed
    answer = YES
    name = str(target) if pull else branch
    if "branches" in filters:
        # GitHub asks for at least one pattern without "!"; what it does without one is not guessed.
        alone = all(pattern.startswith("!") for pattern in filters["branches"])
        answer = MAYBE if alone else _matches(filters["branches"], name)
    elif "branches-ignore" in filters:
        answer = _left_out(filters["branches-ignore"], name)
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


def may_run_after_merge(text: str | None) -> bool:
    """Whether a workflow with this file may run, now or later, once it is on the target branch.

    This is the question about cost, not about results: a schedule never
    reports on the commit and starts paid minutes every night. No filter is
    looked at, and what is not understood may run.
    """
    if text == "":
        return False
    events = read(text) if text is not None else None
    return events is None or any(event not in _BY_HAND for event in events)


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
    base: str | None = None, target: str | None = None, default: Callable[[], str | None] | None = None,
) -> Scope:
    """What the ``workflows`` (name, path) mean for the commit ``head`` of ``branch``.

    With ``base`` and ``target`` the commit is the head of a pull request. A
    workflow is then excluded only when its file says so at the base as well:
    a change cannot take a check away from itself. ``default`` gives the tip
    of the default branch, or ``None`` when it cannot be read: GitHub takes
    ``pull_request_target``, and every event that is no push and no pull
    request, from the file there, whatever the target is.
    """
    expected: list[tuple[str, str]] = []
    possible: list[str] = []
    excluded: list[str] = []
    for name, path in workflows:
        if base is not None and path in _NEVER_FOR_PULLS:
            excluded.append(name)
            continue
        if not _WORKFLOW_FILE.match(path):
            possible.append(name)  # a workflow GitHub itself defines: its triggers are nowhere to be read
            continue
        where = {"branch": branch, "target": target}
        found = [_answers(read_file(head, path), lambda event: event != "pull_request_target", **where)]
        if base is not None:
            found.append(_answers(read_file(base, path), lambda event: event != "pull_request_target", **where))
        tip = default() if default is not None else None
        there = read_file(tip, path) if tip is not None else None
        found.append(_answers(there, lambda event: event not in _FROM_THE_COMMIT, **where))
        runs = [(path, event) for event, answer in (found[0] or {}).items() if answer == YES]
        if (found[-1] or {}).get("pull_request_target") == YES:
            runs.append((path, "pull_request_target"))
        if runs:
            expected += runs
        elif any(answers is None or any(answer != NO for answer in answers.values()) for answers in found):
            possible.append(name)
        else:
            excluded.append(name)
    return Scope(tuple(sorted(expected)), tuple(possible), tuple(excluded))


__all__ = ["MAYBE", "NO", "Scope", "YES", "may_run_after_merge", "read", "scope", "verdict"]
