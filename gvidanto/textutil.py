"""Small text and file helpers shared by the modules that store things."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import unicodedata
from bisect import bisect_right
from typing import Any, Callable, Iterable, Iterator

MASK = "[redacted]"

# Shapes of a credential. They are masked in what a program printed (the
# output of a check, an error text, an event). Text that a person or a role
# wrote (a request, a plan, a survey, an answer, a review report) is refused
# when it holds one, never rewritten: see :func:`looks_secret`.
#
# The recognised shapes are: a GitHub token by its prefix, an access key id of
# AWS, a value after the word "bearer" or "token", a value in an authorization
# header, and a credential inside a URL. A literal value assigned to a name
# such as "password" or "api_key" (``_ASSIGNED``) is masked as well, but refuses
# nothing: it may be an example. Other kinds of secret are not recognised.
#
# Prose must not match. After an authorization scheme a word counts when it
# looks like a value: it has a digit, a capital letter after a small one, or
# the padding of an encoded value. After the bare word "token" or "bearer",
# which people also use for the name of a setting, only a stronger shape
# counts: a digit together with small and capital letters, or six digits, or
# the padding of an encoded value.
_CHARS = r"[A-Za-z0-9._~+/=-]"
_VALUE = r"(?=[A-Za-z0-9._~+/=-]*(?:[0-9]|[a-z][A-Z]|[+=]))[A-Za-z0-9._~+/=-]"
_STRONG = (
    rf"(?=(?={_CHARS}*[0-9])(?={_CHARS}*[a-z])(?={_CHARS}*[A-Z])|(?:{_CHARS}*?[0-9]){{6}}|{_CHARS}*[+=])" + _CHARS
)
_SECRETS = (
    # The prefix counts wherever it stands. Right after a letter it may be the end of a name (``laughs_...``), or
    # the letter ends something written out (``\\n``, ``%2F``): there the value must look like one, with a digit
    # or both cases among its first characters.
    re.compile(
        r"gh[pousr]_(?:(?<![A-Za-z]....)|(?=[A-Za-z0-9]{0,15}[0-9])|(?=[A-Za-z0-9]{0,15}[a-z])(?=[A-Za-z0-9]{0,15}[A-Z]))"
        r"[A-Za-z0-9]{16,}[A-Za-z0-9_]*"
    ),
    re.compile(
        r"github_pat_(?:(?<![A-Za-z]...........)|(?=[A-Za-z0-9_]{0,19}[0-9])"
        r"|(?=[A-Za-z0-9_]{0,19}[a-z])(?=[A-Za-z0-9_]{0,19}[A-Z]))[A-Za-z0-9_]{20,}"
    ),
    # The id in the documentation of AWS ends with EXAMPLE and opens nothing. A sign written as ``%2F`` ends with a
    # capital letter or a digit, too.
    re.compile(r"(?:(?<![A-Za-z0-9])|(?<=\\[a-z])|(?<=%[0-9A-F]{2}))A(?:KIA|SIA)(?![A-Z0-9]{9}EXAMPLE)[A-Z0-9]{16}(?![A-Za-z0-9])"),
    # A group is the word that names the value; it stays, and what follows it is masked.
    re.compile(r"\b((?i:bearer|token))\s+" + _STRONG + r"{20,}"),
    re.compile(r"((?i:authorization\s*[:=]\s*(?:basic|bearer|token|digest)\s+))" + _VALUE + r"{8,}"),
    re.compile(r"((?i:authorization\s*[:=]\s*))" + _VALUE + r"{16,}"),
    re.compile(r"(?<=://)[^/\s:@\x00]+:[^/\s@\x00]+(?=@)"),
    re.compile(r"(?<=://)(?=[^/\s:@\x00]*[0-9])[^/\s:@\x00]{16,}(?=@)"),
)
_NAMES = (
    r"(?i:passw(?:or)?d|passphrase|api[_-]?key|secret[_-]?(?:access[_-]?)?key|client[_-]?secret|(?:access|auth)[_-]?token)"
)
#: What stands where a value belongs and is none: a place to fill in, a variable, a call, the name of a method to
#: store passwords, an address, a word that says so, a reference into a store of secrets; and, as the whole value, the
#: name of an algorithm for keys and signatures or a length (``8-64characters``).
_NO_VALUE = (
    r"(?![<$%{\[(/*]|https?:|(?i:(?:vault|ssm|arn):"
    r"|(?:(?:jwt[-_]?)?(?:hs|rs|es|ps)-?(?:256|384|512)|aes-?(?:128|192|256)(?:[-_]?(?:gcm|cbc|ctr|siv))?|(?:ed|x)25519|ed448"
    r"|[0-9]{1,4}(?:-[0-9]{1,4})?[-_]?(?:(?:hex|random|ascii|alphanumeric)[-_]?)?(?:char(?:acter)?s?|bytes?|bits?|digits?))"
    r"(?:[-_](?:hex|key|token|base64|long))?(?![^\s\"'\\,;]))"
    r"|(?i:argon2|sha-?[0-9]|pbkdf2|bcrypt|scrypt|md5|base64|oauth2|os\.|process\.)"
    r"|[^\s\"'\\]{0,200}(?:\$\{|\{\{|\(|\[|<|(?i:change[_-]?me|example|placeholder|redacted|your|x{4}|\*{4}|password|secret"
    r"|token|api_?key|environ|getenv)))"
)
#: Every look ahead is bounded: a long line without a space must not cost its square.
#: A literal value assigned to one of the names. In quotes it has a digit or a sign that words do not have. Without
#: them it has a digit and a letter, and after a colon, as people write in prose too, it ends the line.
_ASSIGNED = (
    re.compile(
        r"(" + _NAMES + r"(?:\\?[\"'])?[ \t]{0,3}(?::=|=>|[:=])[ \t]{0,3}\\?[\"'])" + _NO_VALUE
        + r"(?=[^\s\"'\\]{0,200}[0-9!@#^&+=?])[^\s\"'\\]{8,500}(?=\\?[\"'])"
    ),
    re.compile(
        r"(" + _NAMES + r"[ \t]{0,3}(?:=[ \t]{0,3}|:[ \t]{0,3}(?=[^\s\"'\\]{1,500}[ \t]{0,20}(?:$|\r?\n))))" + _NO_VALUE
        + r"(?![A-Za-z_][A-Za-z0-9_]{0,99}(?:\.[A-Za-z_][A-Za-z0-9_]{0,99}){1,9}(?![^\s,;]))"
        r"(?=[^\s\"'\\,;]{0,200}[0-9])(?=[^\s\"'\\,;]{0,200}[A-Za-z])[^\s\"'\\,;]{8,}"
    ),
)


# What a terminal obeys instead of showing: the escape sequences of ANSI (colours, cursor moves, a new
# window title, a link), whole, so that no part of one is left as text. A string sequence (a title) counts as
# one only when it ends on its line: without its end just the introducer goes, or it would take the text after
# it along (a single stray byte of a wrong encoding looks like one).
_SEQUENCE = re.compile(
    "\x1b\\[[0-?]*[ -/]*[@-~]|\x9b[0-?]*[ -/]*[@-~]"
    # The body holds no second introducer: many of them without an end would be read again and again.
    "|(?:\x1b[\\]PX^_]|[\x90\x98\x9d-\x9f])[^\x07\x1b\x90\x98\x9c-\x9f\r\n]*(?:\x07|\x1b\\\\|\x9c)"
    "|\x1b[ -/]*[0-~]?"
)
# Every other control character but tab, line feed and carriage return, and the characters of Unicode that
# show nothing and change how the text around them reads: the marks and overrides of the writing direction,
# line and paragraph separators, the zero-width space, word joiner and byte order mark. The two joiners that
# scripts and emoji need stay.
_UNSEEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200b\u200e\u200f\u2028-\u202e\u2060-\u206f\ufeff]")
# Everything that can stand inside a word without being seen: those, the joiners, the soft hyphen, variation
# selectors, fillers and tags. A credential is looked for with them taken out.
_HIDDEN = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\xad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u2028-\u202e"
    "\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb\U000e0000-\U000e0fff]"
)


# What is hidden as JSON and program text write it out: a colour (``\\u001b[31m``), and each character of
# ``_HIDDEN`` as ``\\x``, ``\\u`` (in JSON a tag is two of them) or ``\\U``. And a carriage return that is no line
# end: a terminal then writes on over the line, and a person reads the rest as its continuation.
_WRITTEN = re.compile(
    r"\\(?:u001[bB]|x1[bB]|033|e)\[[0-?]*[ -/]*[@-~]|\r(?!\n)"
    r"|\\(?:x|u00|U000000)(?:0[0-8bcefBCEF]|1[0-9a-fA-F]|7[fF]|[89][0-9a-fA-F]|[aA][dD])"
    r"|\\(?:u|U0000)(?:034[fF]|061[cC]|115[fF]|1160|17[bB][45]|180[b-fB-F]|200[b-fB-F]|202[89a-eA-E]|206[0-9a-fA-F]"
    r"|3164|[fF][eE]0[0-9a-fA-F]|[fF][eE][fF][fF]|[fF][fF][aA]0|[fF]{3}[9abAB])"
    r"|\\U000[eE]0[0-9a-fA-F]{3}|\\u[dD][bB]40\\u[dD][c-fC-F][0-9a-fA-F]{2}"
)
_MARKS = re.compile(f"{_HIDDEN.pattern}|{_WRITTEN.pattern}")
#: How much is judged at once without what is hidden, and what of the text before it is looked at again: longer
#: than any credential.
_BLOCK, _OVERLAP = 64 * 1024, 32 * 1024


def _spans(text: str, shapes: Iterable[re.Pattern[str]]) -> Iterator[tuple[int, int, bool]]:
    """Where ``text`` holds a value of these shapes, and whether an address says so.

    The word before a value (``bearer``) is no part of the place.
    """
    for pattern in shapes:
        for match in pattern.finditer(text):
            start = match.end(1) if pattern.groups else match.start()
            while start < match.end() and text[start].isspace():
                start += 1
            yield start, match.end(), "://" in pattern.pattern


def _without(text: str, patterns: Iterable[re.Pattern[str]], put: str) -> tuple[str, Callable[[int], int]]:
    """``text`` with every match of ``patterns`` replaced by ``put``, and how to find a character of it in ``text``.

    Only the places of the cuts are kept, not one number for each character.
    """
    maps: list[tuple[list[int], list[int]]] = []
    for pattern in patterns:
        parts: list[str] = []
        # From ``bare[n]`` on, a place of the new text lies ``shift[n]`` later in the one before.
        bare, shift = [0], [0]
        last = length = 0
        for match in pattern.finditer(text):
            parts += [text[last: match.start()], put]
            length += match.start() - last + len(put)
            last = match.end()
            bare.append(length)
            shift.append(last - length)
        if last:
            text = "".join([*parts, text[last:]])
            maps.append((bare, shift))

    def original(place: int) -> int:
        for bare, shift in reversed(maps):
            place += shift[bisect_right(bare, place) - 1]
        return place

    return text, original


def _blocks(text: str) -> Iterator[tuple[int, int]]:
    """The parts of ``text`` to judge without what is hidden: whole lines where they are not too long, each with
    some of what stands before it. A part in which nothing is hidden is left out.
    """
    start = 0
    while start < len(text):
        found = _MARKS.search(text, start)
        if found is None:
            return
        begin = max(0, found.start() - _OVERLAP)
        limit = found.start() + _BLOCK
        end = text.find("\n", limit, limit + _BLOCK)
        end = min(len(text), end + 1 if end >= 0 else limit + _BLOCK)
        # A value goes on in what follows: some of that is judged with it.
        yield begin, min(len(text), end + _OVERLAP)
        start = end


def _secret_places(text: str, shapes: tuple[re.Pattern[str], ...] = _SECRETS) -> list[tuple[int, int]]:
    """Every place of ``text`` that holds a credential, also one that something unseen divides or stands before.

    A colour before a token, or a zero-width space in the middle of one, is
    gone when the text is shown: what is then read as a whole is judged as a
    whole. The text is judged as it is, without its escape sequences and
    hidden characters, without the hidden characters alone (a sequence can
    carry a credential itself), and with a space for each of them. A NUL
    separates two values in the lists of programs: no address reaches over one.
    """
    found = [(start, end) for start, end, _ in _spans(text, shapes)]
    for begin, stop in _blocks(text):
        block = text[begin:stop]
        for patterns, put in (
            ((_WRITTEN, _SEQUENCE, _HIDDEN), ""), ((_HIDDEN,), ""), ((_WRITTEN, _SEQUENCE, _HIDDEN), " "),
        ):
            bare, original = _without(block, patterns, put)
            for start, end, address in _spans(bare, shapes):
                first, last = original(start), original(end - 1) + 1
                if not (address and "\0" in block[first:last]):
                    found.append((begin + first, begin + last))
    merged: list[tuple[int, int]] = []
    for start, end in sorted(found):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def redact(text: str) -> str:
    """Mask credential-shaped strings, credentials inside URLs and literal values of passwords and keys."""
    parts, last = [], 0
    for start, end in _secret_places(text, _SECRETS + _ASSIGNED):
        parts += [text[last:start], MASK]
        last = end
    return "".join([*parts, text[last:]]) if parts else text


def redact_apart(text: str) -> str:
    """The same for a whole document: two different values stay different, as ``[redacted 1]`` and ``[redacted 2]``.

    Two criteria that differ only in such a value would otherwise be one.
    """
    places = _secret_places(text, _SECRETS + _ASSIGNED)
    numbers = {value: number for number, value in enumerate(dict.fromkeys(text[start:end] for start, end in places), start=1)}
    parts, last = [], 0
    for start, end in places:
        parts += [text[last:start], MASK if len(numbers) == 1 else f"{MASK[:-1]} {numbers[text[start:end]]}]"]
        last = end
    return "".join([*parts, text[last:]])


def looks_secret(text: str) -> bool:
    """Whether ``text`` holds something with the shape of a credential.

    A value assigned to a name like ``password`` alone is not enough: it may
    be an example. :func:`redact` masks it all the same.
    """
    return bool(_secret_places(text))


def secret_excerpt(text: str, *, around: int = 30) -> str:
    """The surroundings of the first masked place of ``text``, with the mask in it."""
    places = _secret_places(text)
    if not places:
        return ""
    before = redact(text[: places[0][0]])
    masked, at = before + MASK + redact(text[places[0][1]:]), len(before)
    return squeeze(masked[max(0, at - around): at + len(MASK) + around])


#: What could end the quotation of a name or show it as something else: quotation marks, a backslash.
_QUOTES = frozenset("\"\\“”„‟«»‹›")


def _name_sign(sign: str) -> str:
    """A sign of a name as it may be shown: letters of every script stay, controls and signs of direction do not."""
    return "?" if sign in _QUOTES or unicodedata.category(sign)[0] == "C" or unicodedata.category(sign) in ("Zl", "Zp") else sign


def quoted_names(names: Iterable[Any], limit: int = 5, width: int = 60) -> str:
    """Names that GitHub or a supplied text gave, as data: quoted, cut to ``width`` signs, at most ``limit`` of them.

    Check, workflow and reviewer names are written by whoever can push to
    the repository; in a reason shown to the manager they must read as
    names, not as words addressed to it.
    """
    items = [str(name) for name in names]
    shown = [f'"{"".join(map(_name_sign, item[:width]))}"' for item in items[:limit]]
    more = f" and {len(items) - limit} more" if len(items) > limit else ""
    return ", ".join(shown) + more


def visible(text: str) -> str:
    """``text`` as it can be shown: nothing in it moves the cursor, hides a line or turns the text around."""
    return _UNSEEN.sub(" ", _SEQUENCE.sub("", text))


def escaped_json(text: str) -> str:
    """Printed JSON with every character :func:`visible` would take out written as an escape: the value stays."""
    return _UNSEEN.sub(lambda found: f"\\u{ord(found[0]):04x}", text)


#: A bracket that can close the text of a link, a picture or the name of a reference: the one before a parenthesis
#: or a colon, and the last sign of the text, behind which the words of the module follow. One that a backslash
#: already takes the effect from is left alone: a second backslash would give it back.
_CLOSES = re.compile(r"(?<!\\)((?:\\\\)*)\](?=[(:]|\Z)")
#: An exclamation mark at the end of a text that no backslash takes the effect from.
_MARK = re.compile(r"(?<!\\)(?:\\\\)*!\Z")


def markdown(text: str, *, keep: Iterable[str] = ()) -> str:
    """Text that others wrote, for a Markdown file: no tag, comment, picture or link of theirs takes effect.

    A tag or a comment cannot open, and no bracket closes in front of an
    address or a definition, so ``[text](address)``, ``![picture](address)``
    and ``[name]: address`` stay the words they are: a reader sees every sign
    that was written and follows no link made of them. A reference without a
    definition is none. Emphasis and other formatting stay. An address
    written out stays an address, which a viewer may make clickable; it
    leads where it says. ``keep`` names links the module made itself, which
    stand in the text between the words of others and are left as they are;
    an exclamation mark of others in front of one makes no picture of it.
    The stored text is never changed: this is for the file alone.
    """
    kept = sorted({link for link in keep if link}, key=len, reverse=True)
    if kept:
        parts = re.split("(" + "|".join(map(re.escape, kept)) + ")", text)
        made = [part if place % 2 else markdown(part) for place, part in enumerate(parts)]
        for place in range(0, len(made) - 1, 2):
            if _MARK.search(made[place]):
                made[place] = made[place][:-1] + "\\!"
        return "".join(made)
    text = re.sub(r"<(?=[A-Za-z/!?])", "&lt;", text).replace("![", "!\\[")
    return _CLOSES.sub(lambda found: found[1] + "\\]", text)


def table_cell(text: str) -> str:
    """One line of text inside a Markdown table: a ``|``, with or without backslashes before it, ends no cell."""
    return re.sub(r"(\\*)\|", lambda found: found[1] * 2 + "\\|", squeeze(text))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


# What changes between two runs of the same failing check without saying
# anything about the error: the summaries and progress lines of a test
# runner (a fix adds its regression test, so the counts change), commit
# hashes, times, durations, addresses, the directories of temporary copies
# and the line numbers of a traceback. The failing tests and their messages
# stay: they are the error.
_NOISE = (
    (re.compile(r"(?im)^ran \d+ tests? in .*$"), "ran <n> tests"),
    (re.compile(r"(?m)^(?:OK|FAILED)(?: \([^)\n]*\))?[ \t]*$"), "<result>"),
    (re.compile(r"(?m)^=+ \d+ [a-z]+(?:, \d+ [a-z]+)* in [^\n=]*=+[ \t]*$"), "<result>"),
    (re.compile(r"(?m)^[.FEsxu]+[ \t]*$"), "<progress>"),
    (re.compile(r"(?m)^(\S+\.py) [.FEsxX]+(?:[ \t]+\[ *\d+%\])?[ \t]*$"), r"\1 <progress>"),
    # Directories before the hashes and times: a temporary name such as ``verify-a1b2c3d4`` would
    # otherwise become ``verify-<sha>`` and split the path (found in the verification of review
    # round 4 of P4).
    (re.compile(r"(?:\b[A-Za-z]:)?(?:[\\/][^\\/\s\"'<>|*?]+)+[\\/]"), "<dir>/"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?"), "<time>"),
    (re.compile(r"\b\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\b"), "<time>"),
    (re.compile(r"\b0x[0-9A-Fa-f]+\b"), "<address>"),
    (re.compile(r"\b(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{7,64}\b"), "<sha>"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s|sec|secs|seconds)\b"), "<duration>"),
    (re.compile(r"\bline \d+"), "line <n>"),
)


def normalize_output(text: str) -> str:
    """``text`` without what differs between two runs of the same error.

    Used for fingerprints only: the count and progress lines of ``unittest``
    and ``pytest``, hashes, times, durations, memory addresses, the
    directory part of absolute paths (a temporary copy has a new name every
    time) and line numbers are replaced by placeholders, the case and the
    white space are made uniform.
    """
    for pattern, replacement in _NOISE:
        text = pattern.sub(replacement, text)
    return squeeze(text.lower())


def fingerprint(*parts: str) -> str:
    """A short stable identifier of the given texts."""
    return sha256_text("\x00".join(parts))[:16]


def one_break(text: str) -> str:
    """The text with every sign that ends a line in some editor as a plain line break, so that nothing hides behind one."""
    return re.sub("\r\n|[\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]", "\n", text)


def squeeze(text: str) -> str:
    """Collapse every run of white space, so that copies can be compared."""
    return " ".join(text.split())


def tail(text: str, *, lines: int = 40, limit: int = 4000) -> str:
    """The end of an output: at most ``lines`` lines and ``limit`` characters."""
    kept = "\n".join(text.splitlines()[-lines:])
    return kept[-limit:]


def ending(text: str, limit: int) -> str:
    """The last ``limit`` characters of a text, from the start of a line on where one lies in them."""
    if len(text) <= limit:
        return text
    kept = text[-limit:]
    cut = kept.find("\n") + 1
    return kept[cut:] if cut < len(kept) else kept


def write_text_atomic(path: os.PathLike[str] | str, text: str) -> None:
    """Write a UTF-8 file so that a reader never sees half of it, and an error leaves the old one (D-185)."""
    from gvidanto import writing  # it needs the start times of :mod:`gvidanto.proc`, which needs this module

    writing.replace(path, text.encode("utf-8"))


#: How long a replacement is retried while another program holds the target open (Windows only).
_REPLACE_TRIES = (0.05, 0.1, 0.2, 0.4, 0.8)


def replace_file(source: os.PathLike[str] | str, target: os.PathLike[str] | str) -> None:
    """``os.replace``, retried for a moment when Windows reports the target as in use.

    A virus scanner or a search indexer may open a file that was just
    written; Windows then refuses to replace it for a short while. Any
    other error, and the last refusal, is raised.
    """
    for pause in _REPLACE_TRIES if os.name == "nt" else ():
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(pause)
    os.replace(source, target)


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_json_atomic(path: os.PathLike[str] | str, value: Any) -> None:
    write_text_atomic(path, dump_json(value))


def read_json(path: os.PathLike[str] | str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)
