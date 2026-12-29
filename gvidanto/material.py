"""What the files of a change are, and the checks the module makes on the ones no command tests.

:func:`kind_of` sorts a changed file by its path and mode alone, as Git
reports them: what a plan says a phase is about decides nothing. Code and
settings need a command that checks them. Documents, translations and images
are read here with fixed rules, and a review judges their criteria:

* documents: readable text, closed code blocks, links inside the repository
  that lead to a file and to a heading;
* translations: a readable file, every text of the reference language, the
  same placeholders;
* images: the format the name says and dimensions that are not empty;
* anything else that is no program: a file that is there and can be read.

A fault that the base already had is not one of the change.
"""

from __future__ import annotations

import json
import posixpath
import re
import struct
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import unquote

from gvidanto import risk
from gvidanto.intake import heading_text

CODE, CONFIG, DOCS, TRANSLATION, IMAGES, OTHER = "code", "config", "docs", "translation", "images", "other"
KINDS = (CODE, CONFIG, DOCS, TRANSLATION, IMAGES, OTHER)
#: What only a command that runs can show to work.
AUTOMATED = (CODE, CONFIG)
#: The first word of the "command" of a check the module makes itself. No program has this name.
MODULE_CHECK = "gvidanto-module-check"

#: A larger file is not read: the fault says so instead.
MAX_BYTES = 20 * 1024 * 1024
#: The same for a file that is read as text, and for one text of a translation, in characters.
MAX_TEXT_BYTES = 2 * 1024 * 1024
MAX_TEXT = 100_000
#: How deep a file of texts may be nested, and how long a heading, a link or a tag may be that is looked at.
MAX_DEPTH = 64
MAX_PART = 2000
#: Faults one check lists.
SHOWN = 40

_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".avif", ".svg")
_CONFIG_SUFFIXES = (
    ".json", ".jsonc", ".json5", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".properties", ".env", ".xml",
    ".plist", ".lock", ".editorconfig",
)
_OTHER_SUFFIXES = (".csv", ".tsv", ".pdf", ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".mp4", ".wav")
#: Names of settings a program follows, wherever they lie.
_CONFIG_NAME = re.compile(
    r"^(?:[tj]sconfig(?:\.[\w-]+)?\.json|(?:composer|angular|firebase|vercel|turbo|nx|lerna|bower)\.json"
    r"|[\w.-]+\.(?:config|settings|schema|rc)\.json|\.[\w.-]*rc(?:\.json)?)$"
)
#: Names of settings that are names of parts of a program as well: in the directory of a language they hold its texts.
_COMMON_NAME = re.compile(r"^(?:manifest|app)\.json$")
_TRANSLATION_SUFFIXES = (".json", ".properties", ".po", ".strings", ".arb")
_TRANSLATION_PLACES = frozenset({
    "locale", "locales", "i18n", "l10n", "lang", "langs", "languages", "translation", "translations", "messages",
})
#: The languages with a code of two letters (ISO 639-1) and a few of three that file names use.
_LANGUAGES = frozenset(
    "aa ab ae af ak am an ar as av ay az ba be bg bh bi bm bn bo br bs ca ce ch co cr cs cu cv cy da de dv dz ee el en "
    "eo es et eu fa ff fi fj fo fr fy ga gd gl gn gu gv ha he hi ho hr ht hu hy hz ia id ie ig ii ik io is it iu ja jv "
    "ka kg ki kj kk kl km kn ko kr ks ku kv kw ky la lb lg li ln lo lt lu lv mg mh mi mk ml mn mr ms mt my na nb nd ne "
    "ng nl nn no nr nv ny oc oj om or os pa pi pl ps pt qu rm rn ro ru rw sa sc sd se sg si sk sl sm sn so sq sr ss st "
    "su sv sw ta te tg th ti tk tl tn to tr ts tt tw ty ug uk ur uz ve vi vo wa wo xh yi yo za zh zu fil haw ckb yue".split()
)
_LOCALE = re.compile(r"^([a-z]{2,3})(?:[-_][A-Za-z]{2,4}){0,2}$")
_LOCALE_END = re.compile(r"^(?:.*?[_.-])?([a-z]{2,3}(?:[-_](?:[A-Z]{2}|[A-Z][a-z]{3})){0,2})$")
_REFERENCES = ("en", "en-US", "en_US", "en-GB", "en_GB")


def _parts(path: str) -> tuple[list[str], str]:
    parts = path.lower().split("/")
    return parts, parts[-1]


def is_locale(name: str) -> bool:
    """Whether a file or a directory of this name is a language: ``de``, ``pt-BR``, ``zh_Hans``, ``fr.lproj``."""
    match = _LOCALE.match(name.removesuffix(".lproj"))
    return match is not None and match.group(1) in _LANGUAGES


def _in_language(path: str) -> bool:
    """Whether a file lies in the directory of a language inside a place for translations: ``locales/en/app.json``."""
    folders = path.split("/")[:-1]
    return any(
        is_locale(folder) and any(part.lower() in _TRANSLATION_PLACES for part in folders[:index])
        for index, folder in enumerate(folders)
    )


def _translates(path: str) -> bool:
    """Whether a file holds the texts of one language: its name ends with one, or one of its directories is one."""
    parts = path.split("/")
    name = parts[-1]
    if not name.lower().endswith(_TRANSLATION_SUFFIXES):
        return False
    stem = name.rpartition(".")[0]
    end = _LOCALE_END.match(stem)
    named = is_locale(stem) or end is not None and is_locale(end.group(1))
    if not named and not any(is_locale(part) for part in parts[:-1]):
        return False
    # A JSON or a properties file is a translation only where translations lie: "is.json" may be anything.
    return name.lower().endswith((".po", ".strings", ".arb")) or any(
        part.lower() in _TRANSLATION_PLACES for part in parts[:-1]
    )


def kind_of(path: str, mode: str = "100644") -> str:
    """The kind of a changed file. What is not known is code: it then needs a command that checks it.

    Files a program or an agent follows come first, whatever directory they
    lie in, so that no name of a place turns a manifest into a translation or
    an instruction into a document.
    """
    parts, name = _parts(path)
    if mode not in ("100644", "000000"):
        return CODE  # a link, a submodule or an executable file
    if (
        risk._dependencies(parts, name) or name in risk._BUILD_NAMES or name in risk._PIPELINE_NAMES
        or any(place in "/" + path.lower() for place in ("/" + item for item in risk._PIPELINE_PLACES))
        or name in risk._SECRET_NAMES or name.endswith(risk._SECRET_SUFFIXES + risk._INFRASTRUCTURE_SUFFIXES)
        or _CONFIG_NAME.match(name) or name.startswith(".env")
        or _COMMON_NAME.match(name) and not _in_language(path)
    ):
        return CONFIG
    if name.endswith(_IMAGE_SUFFIXES):
        return IMAGES
    if _translates(path):
        return TRANSLATION
    if risk._documentation(parts, name) or name.endswith(".pot"):
        return DOCS if not name.endswith(".pot") else OTHER
    if name.endswith((".md", ".markdown", ".rst", ".adoc", ".txt")) or name.endswith(_CONFIG_SUFFIXES):
        return CONFIG  # instructions of a program or an agent, a list a tool reads, settings
    if name.endswith((".po", ".strings", ".arb")):
        return CONFIG
    if name.endswith(_OTHER_SUFFIXES) or name in (".gitignore", ".gitkeep", ".mailmap"):
        return OTHER
    return CODE


@dataclass(frozen=True)
class Change:
    """The files of one change by kind."""

    files: tuple[tuple[str, str, str], ...]  # path, status (A, D, M, T), kind

    def of(self, kind: str) -> list[str]:
        return [path for path, _, found in self.files if found == kind]

    def kinds(self) -> list[str]:
        return [kind for kind in KINDS if self.of(kind)]

    def automated(self) -> list[str]:
        """The files only a command can check."""
        return [path for path, _, kind in self.files if kind in AUTOMATED]

    def there(self, kind: str) -> list[str]:
        return [path for path, status, found in self.files if found == kind and status != "D"]

    def gone(self) -> set[str]:
        return {path for path, status, _ in self.files if status == "D"}


def read_change(raw: str) -> Change:
    """From ``git diff --raw -z --no-renames``; :class:`ValueError` when a line is not in that form."""
    parts = raw.split("\0")
    if parts and parts[-1] == "":
        parts.pop()
    found = []
    for meta, path in zip(parts[::2], parts[1::2]):
        fields = meta.split(" ")
        if len(fields) != 5 or not fields[0].startswith(":") or not path:
            raise ValueError("a changed file is not in the expected form")
        status = fields[4][:1]
        old, new = kind_of(path, fields[0][1:]), kind_of(path, fields[1])
        found.append((path, status, CODE if CODE in (old, new) else new))
    if len(parts) % 2:
        raise ValueError("the list of changed files is not complete")
    return Change(tuple(found))


# -- reading -----------------------------------------------------------------------


def _data(root: Path, path: str) -> bytes:
    place = root / path
    if place.is_symlink() or not place.is_file():
        raise ValueError("is no ordinary file")
    if place.stat().st_size > MAX_BYTES:
        raise ValueError(f"is larger than {MAX_BYTES // (1024 * 1024)} MiB and was not read")
    return place.read_bytes()


def _text(root: Path, path: str) -> str:
    data = _data(root, path)
    if len(data) > MAX_TEXT_BYTES:
        raise ValueError(f"is larger than {MAX_TEXT_BYTES // (1024 * 1024)} MiB, too large to read as text")
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return data.decode("utf-16")
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("is not UTF-8 text") from None


# -- documents ------------------------------------------------------------------------

_FENCE = re.compile(r"^[ \t>]*(?:(?:[-*+]|[0-9]{1,9}[.)])[ \t]+)*(`{3,}|~{3,})(.*)$")
_TICKS = re.compile(r"`+")
_DEFINITION = re.compile(r"^ {0,3}\[(?!\^)[^\]\n]{1,500}\]:[ \t]*(<[^<>\n]{0,2000}>|\S{1,2000})", re.MULTILINE)
_SCHEME = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|//)")
_HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]+(.*))?$")
_UNDERLINE = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_TAG = re.compile(r"<[A-Za-z][^<>]{0,2000}>")
_ANCHOR = re.compile(r"\s(?:id|name)=[\"']([^\"']{1,500})[\"']", re.IGNORECASE)
_CONFLICT = re.compile(r"^(?:<{7} |>{7} |={7}$)", re.MULTILINE)


def _prose(text: str) -> tuple[list[str], bool]:
    """The lines outside code blocks (the others empty), and whether every block is closed."""
    lines: list[str] = []
    fence: str | None = None
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if fence is None:
            match = _FENCE.match(line)
            if match and not (match.group(1)[0] == "`" and "`" in match.group(2)):
                fence = match.group(1)
                lines.append("")
            else:
                lines.append(line)
            continue
        # The closing line may be indented like the list or the quote the block stands in.
        end = line.strip(" \t>")
        if len(end) >= len(fence) and not end.strip(fence[0]):
            fence = None
        lines.append("")
    return lines, fence is None


def _slug(heading: str) -> str:
    """The anchor GitHub makes of a heading."""
    text = re.sub(r"!?\[([^\[\]]*)\]\([^()]*\)", r"\1", heading[:MAX_PART])
    text = re.sub(r"<[^<>]+>", "", text).strip().lower()
    kept = [c for c in text if c in " -_" or unicodedata.category(c)[0] in "LNM"]
    return "".join(kept).replace(" ", "-")


def anchors(text: str) -> set[str]:
    lines, _ = _prose(text)
    found = {name for tag in _TAG.findall("\n".join(lines)) for name in _ANCHOR.findall(tag)}
    counted: dict[str, int] = {}
    for index, line in enumerate(lines):
        match = _HEADING.match(line)
        name = heading_text((match.group(1) or "")[:MAX_PART]) if match else None
        if name is None and line.strip() and index + 1 < len(lines) and _UNDERLINE.match(lines[index + 1]):
            name = line[:MAX_PART]
        if name is None:
            continue
        slug = _slug(re.sub(r"[`*]", "", name))
        number = counted.get(slug, 0)
        counted[slug] = number + 1
        found.add(slug if number == 0 else f"{slug}-{number}")
    return found


def _without_code(prose: str) -> str:
    """The text without its code spans. Each run of ticks is matched with the next one of its length, in one pass."""
    runs = [(match.start(), match.end()) for match in _TICKS.finditer(prose)]
    later: dict[int, list[int]] = {}
    for index in range(len(runs) - 1, -1, -1):
        later.setdefault(runs[index][1] - runs[index][0], []).append(index)
    kept, position, index = [], 0, 0
    while index < len(runs):
        start, end = runs[index]
        same = later[end - start]
        while same and same[-1] <= index:
            same.pop()
        if same:
            kept.append(prose[position:start])
            index = same[-1]
            position = runs[index][1]
        index += 1
    return "".join([*kept, prose[position:]])


def _target(prose: str, start: int) -> str | None:
    """The target of the inline link whose bracket opens before ``start``; ``None`` when it is no link."""
    part = prose[start:start + MAX_PART].partition("\n")[0].lstrip(" \t")
    if part.startswith("<"):
        target, closed, rest = part[1:].partition(">")
        return target if closed and rest.lstrip().startswith((")", '"', "'", "(")) else None
    depth = 0
    for index, sign in enumerate(part):
        if sign == "(":
            depth += 1
            if depth > 8:  # no real target nests deeper
                return None
        elif sign == ")":
            if depth == 0:
                return part[:index]
            depth -= 1
        elif sign in " \t":
            rest = part[index:].strip()
            title = rest[:1]
            if title == ")":
                return part[:index] if depth == 0 else None
            close = {'"': '"', "'": "'", "(": ")"}.get(title)
            end = rest.find(close, 1) if close and depth == 0 else -1
            return part[:index] if end > 0 and rest[end + 1:].lstrip().startswith(")") else None
    return None


def _links(text: str) -> list[str]:
    """The targets of the links of a document, each once. A footnote and code hold none."""
    prose = _without_code("\n".join(_prose(text)[0]))
    found: list[str] = []
    position = prose.find("](")
    while position >= 0:
        line = prose.rfind("\n\n", max(0, position - MAX_PART), position)
        opened = prose.rfind("[", max(0, position - MAX_PART, line), position)
        if opened >= 0 and not (opened and prose[opened - 1] == "\\"):
            target = _target(prose, position + 2)
            if target is not None:
                found.append(target)
        position = prose.find("](", position + 2)
    found += [match.group(1).strip("<>") for match in _DEFINITION.finditer(prose)]
    return list(dict.fromkeys(item.strip() for item in found if item.strip()))


def _document(root: Path, path: str, known: dict[str, set[str]] | None = None) -> list[str]:
    """The faults of a document. ``known`` keeps the anchors of the files that were read, each of them once."""
    known = {} if known is None else known
    text = _text(root, path)
    faults = []
    if not text.strip():
        faults.append("is empty")
    if _CONFLICT.search(text) and "<<<<<<< " in text:
        faults.append("holds the marks of an unresolved merge conflict")
    if not path.lower().endswith((".md", ".markdown")):
        return faults
    if not _prose(text)[1]:
        faults.append("a code block is not closed")
    for link in _links(text):
        if _SCHEME.match(link):
            continue
        target, _, fragment = unquote(link.partition("?")[0] if "?" in link and "#" not in link else link).partition("#")
        if target.startswith("/"):
            place = posixpath.normpath(target.lstrip("/"))
        else:
            place = posixpath.normpath(posixpath.join(posixpath.dirname(path), target)) if target else path
        if place.startswith(".."):
            continue  # outside the repository, for example a page of the hosting service
        found = root / place
        if place != "." and not found.exists():
            faults.append(f"the link {link} leads to no file")
        elif fragment and place.lower().endswith((".md", ".markdown")) and found.is_file():
            try:
                if place not in known:
                    known[place] = {item.lower() for item in anchors(text if place == path else _text(root, place))}
                if fragment.lower() not in known[place]:
                    faults.append(f"the link {link} leads to no heading")
            except ValueError:
                pass  # that file has its own fault
    return faults


def _broken_by_removal(
    root: Path, gone: set[str], checked: set[str], beat: Callable[[], None] = lambda: None
) -> list[str]:
    """Documents the change did not touch whose links led to a file it removed."""
    faults = []
    for found in sorted(root.rglob("*.md")):
        beat()
        path = found.relative_to(root).as_posix()
        if path in checked or path.startswith(".git/") or found.is_symlink():
            continue
        try:
            links = _links(_text(root, path))
        except (OSError, ValueError):
            continue
        for link in links:
            if _SCHEME.match(link) or link.startswith("#"):
                continue
            target = unquote(link).partition("#")[0]
            base = "" if target.startswith("/") else posixpath.dirname(path)
            if posixpath.normpath(posixpath.join(base, target.lstrip("/"))) in gone:
                faults.append(f"{path}: the link {link} leads to a file this change removes")
    return faults


# -- translations ------------------------------------------------------------------------

_PLACEHOLDER = re.compile(
    r"%%|%(?:\d{1,3}\$)?(?:\([^()%\n]{1,100}\))?[-+ #0]{0,5}\d{0,5}(?:\.\d{1,5})?(?:hh|h|ll|l|L|z|j|t)?[@sdifuxXoegGc]"
    r"|\{\{\s{0,9}[\w.]{1,100}\s{0,9}\}\}|\$\{\s{0,9}[\w.]{1,100}\s{0,9}\}|\{\s{0,9}[\w.]{1,100}\s{0,9}(?=[,}])"
    r"|\$t\([^()\n]{0,200}\)"
)


def placeholders(text: str) -> list[str]:
    """What a program fills in, each once and without its spaces, in a fixed order."""
    found = {re.sub(r"\s", "", item).rstrip("}") + ("}" if item.startswith(("{", "$")) else "")
             for item in _PLACEHOLDER.findall(text[:MAX_TEXT]) if item != "%%"}
    return sorted(found)


def _flat(value: Any) -> dict[str, str]:
    """The texts of nested objects and lists by their path; :class:`ValueError` when they are nested too deeply."""
    found: dict[str, str] = {}
    waiting: list[tuple[str, Any, int]] = [("", value, 0)]
    while waiting:
        prefix, item, depth = waiting.pop()
        if isinstance(item, (dict, list)):
            if depth >= MAX_DEPTH:
                raise ValueError("is nested too deeply")
            pairs = list(item.items() if isinstance(item, dict) else enumerate(item))
            waiting += [(f"{prefix}.{name}" if prefix else str(name), inner, depth + 1) for name, inner in reversed(pairs)]
        else:
            found[prefix] = item if isinstance(item, str) else json.dumps(item)
    return found


def _no_repeats(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    twice = sorted(name for name, times in Counter(name for name, _ in pairs).items() if times > 1)
    if twice:
        raise ValueError(f"names a text twice: {', '.join(twice[:3])}")
    return dict(pairs)


def _json_texts(text: str) -> dict[str, str]:
    try:
        value = json.loads(text, object_pairs_hook=_no_repeats)
    except RecursionError:
        raise ValueError("is nested too deeply") from None
    except json.JSONDecodeError as error:
        raise ValueError(f"is not valid JSON (line {error.lineno})") from None
    if not isinstance(value, dict):
        raise ValueError("is not a JSON object of texts")
    # Keys with @ describe a text (ARB) and are not one.
    return {key: item for key, item in _flat(value).items() if not key.startswith("@")}


def _property_texts(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    pending: list[str] = []
    for number, raw in enumerate(text.split("\n"), start=1):
        part = raw.strip()
        if not pending and (not part or part.startswith(("#", "!"))):
            continue
        if len(part) - len(part.rstrip("\\")) & 1:
            pending.append(part[:-1])
            continue
        line, pending = "".join([*pending, part]), []
        if not line:
            continue
        match = re.match(r"((?:\\.|[^\\\s=:])+)\s*(?:[=:]\s*|\s+|$)(.*)$", line)
        if match is None:
            raise ValueError(f"line {number} names no text")
        if match.group(1) in found:
            raise ValueError(f"names a text twice: {match.group(1)}")
        found[match.group(1)] = match.group(2)
    return found


_STRINGS_ENTRY = re.compile(r'\s*"((?:\\.|[^"\\])*)"\s*=\s*"((?:\\.|[^"\\])*)"\s*;', re.DOTALL)
_STRINGS_SPACE = re.compile(r"(?:\s+|/\*.*?\*/|//[^\n]*)*", re.DOTALL)


def _strings_texts(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    position = _STRINGS_SPACE.match(text).end()  # type: ignore[union-attr]
    while position < len(text):
        match = _STRINGS_ENTRY.match(text, position)
        if match is None:
            raise ValueError(f"line {text.count(chr(10), 0, position) + 1} is no entry of the form \"key\" = \"text\";")
        if match.group(1) in found:
            raise ValueError(f"names a text twice: {match.group(1)}")
        found[match.group(1)] = match.group(2)
        position = _STRINGS_SPACE.match(text, match.end()).end()  # type: ignore[union-attr]
    return found


def _po_faults(text: str) -> list[str]:
    """A PO file holds the original beside the translation, so it needs no reference."""
    faults: list[str] = []
    parts: dict[str, list[str]] = {}
    fuzzy = False
    key = ""
    any_entry = False

    def close() -> None:
        nonlocal parts, fuzzy
        entry = {field: "".join(texts) for field, texts in parts.items()}
        original = entry.get("msgid")
        if original:
            name = original[:40]
            if fuzzy:
                faults.append(f"{name!r} is marked fuzzy")
            for field, said in entry.items():
                if not field.startswith("msgstr"):
                    continue
                if not said:
                    faults.append(f"{name!r} has no translation")
                    continue
                wanted = set(placeholders(original)) | set(placeholders(entry.get("msgid_plural", "")))
                if (set(placeholders(said)) != set(placeholders(original))) if "msgid_plural" not in entry else (
                    not set(placeholders(said)) <= wanted
                ):
                    faults.append(f"{name!r} has other placeholders than its original")
        parts, fuzzy = {}, False

    for number, raw in enumerate(text.split("\n"), start=1):
        line = raw.strip()
        if not line:
            close()
            continue
        if line.startswith("#"):
            if line.startswith("#,") and "fuzzy" in line:
                if "msgstr" in parts:
                    close()
                fuzzy = True
            continue
        match = re.match(r'(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?)?\s*"((?:\\.|[^"\\])*)"$', line)
        if match is None or match.group(1) is None and not key:
            raise ValueError(f"line {number} is no part of an entry")
        if match.group(1):
            key = match.group(1)
            if key in ("msgctxt", "msgid") and any(field.startswith("msgstr") for field in parts):
                close()
            any_entry = True
            parts[key] = []
        parts.setdefault(key, []).append(match.group(2))
    close()
    if not any_entry:
        faults.append("holds no text")
    return faults


def _texts(path: str, text: str) -> dict[str, str]:
    name = path.lower()
    if name.endswith((".json", ".arb")):
        return _json_texts(text)
    return _property_texts(text) if name.endswith(".properties") else _strings_texts(text)


def reference_of(root: Path, path: str) -> str | None:
    """The same file in the reference language: English, or the one without a language."""
    parts = path.split("/")
    options: list[str] = []
    for index, part in enumerate(parts[:-1]):
        name = part[: -len(".lproj")] if part.endswith(".lproj") else part
        if is_locale(name):
            ending = ".lproj" if part.endswith(".lproj") else ""
            others = [*_REFERENCES, *(["Base"] if ending else [])]
            options += ["/".join([*parts[:index], other + ending, *parts[index + 1:]]) for other in others]
    stem, dot, suffix = parts[-1].partition(".")
    match = re.match(r"^(?:(?P<head>.*?)(?P<gap>[_.-]))?(?P<locale>[a-z]{2,3}(?:[-_][A-Za-z]{2,4}){0,2})$", stem)
    if match is not None and is_locale(match.group("locale")):
        head, gap = match.group("head") or "", match.group("gap") or ""
        options += ["/".join([*parts[:-1], f"{head}{gap}{other}{dot}{suffix}"]) for other in _REFERENCES]
        if head:
            options.append("/".join([*parts[:-1], f"{head}{dot}{suffix}"]))
    if path in options:
        return None  # it is the reference itself
    return next((item for item in options if (root / item).is_file()), None)


def _behind(root: Path, path: str, texts: dict[str, str]) -> list[str]:
    """What the translations of the reference ``path`` lack. Only what the change adds counts (see :func:`_faults`)."""
    faults = []
    parts = path.split("/")
    # The files of the other languages lie beside the reference, or in a directory beside the one of its language.
    depth = next((index for index, part in enumerate(parts[:-1]) if is_locale(part)), len(parts) - 1)
    top = root.joinpath(*parts[:depth])
    for other in sorted(top.glob("*" if depth == len(parts) - 1 else "/".join(["*", *parts[depth + 1:]])))[:500]:
        name = other.relative_to(root).as_posix()
        if name == path or not other.is_file() or other.is_symlink() or not _translates(name):
            continue
        if reference_of(root, name) != path:
            continue
        try:
            known = _texts(name, _text(root, name).replace("\r\n", "\n"))
        except ValueError:
            continue  # that file has its own fault
        faults += [f"the text {key} is missing in {name}" for key in texts if key not in known]
    return faults


def _translation(root: Path, path: str) -> list[str]:
    text = _text(root, path).replace("\r\n", "\n")
    if path.lower().endswith((".po", ".pot")):
        return _po_faults(text) if path.lower().endswith(".po") else []
    found = _texts(path, text)
    if not found:
        return ["holds no text"]
    if any(len(said) > MAX_TEXT for said in found.values()):
        return [f"holds a text of more than {MAX_TEXT} characters"]
    source = reference_of(root, path)
    if source is None:
        return _behind(root, path, found)
    try:
        wanted = _texts(source, _text(root, source).replace("\r\n", "\n"))
    except ValueError:
        return [f"the reference {source} cannot be read"]
    faults = [f"the text {key} of {source} is missing" for key in wanted if key not in found]
    faults += [f"the text {key} is not in {source}" for key in found if key not in wanted]
    for key, said in found.items():
        if key in wanted:
            if wanted[key].strip() and not said.strip():
                faults.append(f"the text {key} is empty")
            elif placeholders(said) != placeholders(wanted[key]):
                faults.append(f"the text {key} has other placeholders than {source}")
    return faults


# -- images -----------------------------------------------------------------------------


def image_facts(data: bytes) -> tuple[str, int, int]:
    """The format, the width and the height an image says it has; :class:`ValueError` when it is none."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR" and len(data) >= 24:
        if not data.rstrip(b"\0")[-8:-4] == b"IEND":
            raise ValueError("is a PNG file that ends too early")
        return ("png", *struct.unpack(">II", data[16:24]))
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        return ("gif", *struct.unpack("<HH", data[6:10]))
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        form = data[12:16]
        if form == b"VP8X":
            return "webp", int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
        if form == b"VP8L":
            bits = int.from_bytes(data[21:25], "little")
            return "webp", (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
        if form == b"VP8 ":
            width, height = struct.unpack("<HH", data[26:30])
            return "webp", width & 0x3FFF, height & 0x3FFF
    if data[:4] == b"\0\0\1\0" and len(data) >= 22:
        return "ico", data[6] or 256, data[7] or 256
    if data[:2] == b"\xff\xd8":
        position = 2
        while position + 9 <= len(data):
            if data[position] != 0xFF:
                break
            marker = data[position + 1]
            if marker == 0xFF:
                position += 1
                continue
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack(">HH", data[position + 5:position + 9])
                return "jpeg", width, height
            position += 2 if marker == 0x01 or 0xD0 <= marker <= 0xD8 else 2 + int.from_bytes(
                data[position + 2:position + 4], "big")
        raise ValueError("is a JPEG file without a size")
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        place = data.find(b"ispe")
        if place > 0 and len(data) >= place + 16:
            return ("avif", *struct.unpack(">II", data[place + 8:place + 16]))
    raise ValueError("is no image of a known format")


def _image(root: Path, path: str) -> tuple[list[str], str]:
    suffix = path.lower().rpartition(".")[2]
    data = _data(root, path)
    if suffix == "svg":
        text = _text(root, path)
        tag = re.search(r"<svg\b[^<>]{0,20000}>", text, re.IGNORECASE)
        if tag is None:
            return ["is no SVG image"], ""
        if re.search(r"<script\b|<foreignObject\b|\son\w{1,30}\s{0,9}=|javascript:|&#x?0*(?:106|6a|74|4a);", text, re.IGNORECASE):
            return ["holds a program"], ""
        size = re.search(r"viewBox\s{0,9}=\s{0,9}[\"']\s{0,9}[-\d.]{1,20}[\s,]{1,9}[-\d.]{1,20}[\s,]{1,9}([\d.]{1,20})[\s,]{1,9}([\d.]{1,20})", tag.group(0))
        if size is None and not re.search(r"\bwidth\s*=", tag.group(0)):
            return ["names neither a viewBox nor a size"], ""
        return [], f"svg {size.group(1)} x {size.group(2)}" if size else "svg"
    form, width, height = image_facts(data)
    faults = []
    if form != {"jpg": "jpeg"}.get(suffix, suffix):
        faults.append(f"is a {form} image under the name .{suffix}")
    if not width or not height:
        faults.append("has no width or no height")
    return faults, f"{form} {width} x {height}"


# -- the checks ----------------------------------------------------------------------------

_TITLES = {
    DOCS: "Documents: structure and links",
    TRANSLATION: "Translations: every text and its placeholders",
    IMAGES: "Images: format and dimensions",
    OTHER: "Other files: present and readable",
}


def _faults(
    root: Path, paths: Iterable[str], look: Callable[[Path, str], list[str]], unreadable: set[str] | None = None,
    beat: Callable[[], None] = lambda: None,
) -> dict[str, list[str]]:
    """The faults of each file. A file that cannot be read at all is also named in ``unreadable``."""
    found: dict[str, list[str]] = {}
    for path in paths:
        beat()  # outside of the handler below: what ends the work is no fault of a file
        try:
            found[path] = look(root, path)
        except Exception as error:  # noqa: BLE001 - whatever a file does to its reader is a fault of the file
            found[path] = [str(error) if type(error) is ValueError else f"cannot be read ({type(error).__name__})"]
            if unreadable is not None:
                unreadable.add(path)
    return found


def _other(root: Path, path: str) -> list[str]:
    data = _data(root, path)
    if path.lower().endswith((".gitkeep", ".gitignore")) or data:
        return []
    return ["is empty"]


def run(
    change: Change, tree: Path, base: Path | None, beat: Callable[[], None] = lambda: None
) -> list[dict[str, Any]]:
    """One result for each kind of material in ``change``: ``id``, ``title``, ``argv``, ``faults``, ``notes``, ``count``.

    ``beat`` is called before each file, so that a caller can keep what it holds during long work.
    """
    results = []
    read: dict[Path, dict[str, set[str]]] = {tree: {}, **({base: {}} if base is not None else {})}
    looks: dict[str, Callable[[Path, str], list[str]]] = {
        DOCS: lambda root, path: _document(root, path, read[root]), TRANSLATION: _translation, IMAGES: lambda root, path: _image(root, path)[0], OTHER: _other,
    }
    for kind, look in looks.items():
        if not change.of(kind):
            continue
        paths = change.there(kind)
        unreadable: set[str] = set()
        found = _faults(tree, paths, look, unreadable, beat)
        if base is not None:
            before = _faults(base, [path for path in paths if (base / path).is_file()], look, beat=beat)
            # A file the change wrote and nobody can read is its fault, whatever the base held.
            found = {path: [item for item in items if path in unreadable or item not in before.get(path, [])]
                     for path, items in found.items()}
        faults = [f"{path}: {item}" for path, items in found.items() for item in items]
        notes = []
        if kind == DOCS and change.gone():
            faults += _broken_by_removal(tree, change.gone(), set(paths), beat)
        if kind == IMAGES:
            for path in paths:
                beat()
                try:
                    notes.append(f"{path}: {_image(tree, path)[1]}")
                except Exception:  # noqa: BLE001 - the fault says it
                    pass
        if kind == TRANSLATION:
            notes = [f"{path}: compared with {source}" if source else f"{path}: no reference language to compare with"
                     for path in paths if not path.lower().endswith((".po", ".pot"))
                     for source in [reference_of(tree, path)]]
        results.append({"id": f"module-{kind}", "title": _TITLES[kind], "argv": [MODULE_CHECK, kind], "faults": faults,
                        "notes": notes, "count": len(change.of(kind))})
    return results


__all__ = [
    "AUTOMATED", "CODE", "CONFIG", "Change", "DOCS", "IMAGES", "KINDS", "MODULE_CHECK", "OTHER", "TRANSLATION",
    "anchors", "image_facts", "kind_of", "placeholders", "read_change", "reference_of", "run",
]
