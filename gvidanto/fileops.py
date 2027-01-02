"""Renaming and deleting files for the Implementer, who has no tool for either (R-FILES).

The Implementer names each operation in a closed form; the module checks
all of them against the phase and the work tree before it changes one, and
does all of them or none. Nothing is unlinked: a deleted file is moved out
of the work tree and thrown away only when the commit exists, so that an
interruption at any point can be undone (:func:`undo`).

What is refused is told to the Implementer, who can correct the answer or
report the work as blocked: outside the work tree, a link on the way, a
file Git does not track, a place that is taken, a file the plan does not
speak of, a document that would keep a link to a file that is gone.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence
from urllib.parse import unquote

from gvidanto.errors import GitError, StateError, ValidationError
from gvidanto.textutil import dump_json, read_json, write_text_atomic

OPERATIONS = ("rename", "delete")
#: The most operations one result may ask for.
MAX_OPERATIONS = 50
JOURNAL_NAME = "file-operations.json"

#: No operation touches these, wherever they lie in the path.
_PROTECTED = frozenset({".git", ".gvidanto"})
#: The largest tracked file that is searched for the old path, and how many places are named.
_READ_LIMIT = 1_000_000
NAMED = 10
#: The longest name and path that is used, and the short forms of the protected names on Windows (``git~1``).
_NAME_BYTES = 240
_PATH_BYTES = 1000
_SHORT_NAME = re.compile(r"(?:git|gvidan)~[0-9]+(?:\.|$)", re.IGNORECASE)
#: The two joiners some scripts and symbols are written with. A file system may leave them out of a name.
_JOINERS = "\u200c\u200d"
_DOCUMENTS = (".md", ".markdown", ".html", ".htm")
_LINK = re.compile(r"""\]\(\s*<?([^)\s>]+)>?(?:\s+["'][^)]*)?\)|\b(?:href|src)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)


def unusable_name(name: str) -> str | None:
    """Why a new file does not get this name: another system reads it as a different one, or none can hold it."""
    if name.startswith("-"):
        return "the path begins with a dash"
    for part in name.split("/"):
        try:
            size = len(part.encode("utf-8"))
        except UnicodeEncodeError:
            return "the name holds a character that UTF-8 cannot"
        if size > _NAME_BYTES:
            return f"a name in the path is longer than {_NAME_BYTES} bytes"
        if part[-1] in " ." or part[0] == " " or ":" in part or _SHORT_NAME.match(part):
            return f"{part!r} is read as another name on some systems (a space or dot at its end, a colon, a short form)"
        plain = "".join(char for char in part if char not in _JOINERS)
        if any(unicodedata.category(char) in ("Cc", "Cf", "Cs") for char in plain) or (
            plain != part and plain.lower() in _PROTECTED
        ):
            return "the name holds an invisible character"
    return None if len(name.encode("utf-8")) <= _PATH_BYTES else f"the path is longer than {_PATH_BYTES} bytes"


def validate(value: Any, problems: list[str], *, criteria: Sequence[str], relative: Any) -> list[dict[str, Any]]:
    """The operations of a result in their normal form; every problem is added to ``problems``."""
    where = "result.file_operations"
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_OPERATIONS:
        problems.append(f"{where}: expected a list of at most {MAX_OPERATIONS} operations")
        return []
    found: list[dict[str, Any]] = []
    used: dict[str, str] = {}
    for index, item in enumerate(value):
        place = f"{where}[{index}]"
        if not isinstance(item, dict) or item.get("op") not in OPERATIONS:
            problems.append(f"{place}: expected an object whose op is rename or delete")
            continue
        wanted = {"op", "path", "criterion"} | ({"to"} if item["op"] == "rename" else set())
        if set(item) != wanted:
            problems.append(f"{place}: expected exactly {', '.join(sorted(wanted))}")
            continue
        names = {}
        for key in ("path", "to") if item["op"] == "rename" else ("path",):
            name = relative(item[key])
            if name is None:
                problems.append(f"{place}.{key}: expected the path of a file relative to the work tree")
            elif key == "to" and unusable_name(name) is not None:
                problems.append(f"{place}.{key}: {unusable_name(name)}")
            elif any("\ud800" <= char <= "\udfff" for char in name):
                problems.append(f"{place}.{key}: the name holds a character that UTF-8 cannot")
            elif _PROTECTED & {part.lower() for part in name.split("/")}:
                problems.append(f"{place}.{key}: {name} belongs to Git or to Gvidanto and is never touched")
            else:
                names[key] = name
                if used.setdefault(name, place) != place:
                    problems.append(f"{place}.{key}: {name} is named by two operations")
        if item["criterion"] not in criteria:
            problems.append(f"{place}.criterion: expected the criterion of this phase that asks for it")
        if item["op"] == "rename" and names.get("path") and names.get("path") == names.get("to"):
            problems.append(f"{place}.to: {names['to']} is where the file is already")
        if len(names) == len(wanted) - 2:
            found.append({"op": item["op"], **names, "criterion": item["criterion"]})
    return found


def facts(git: Any, recorded: str, base: str) -> tuple[set[str], set[str]]:
    """The files Git tracks at the recorded commit, and those of them this phase added since its base."""
    trees = []
    for commit in (recorded, base):
        done = git.read_raw(["ls-tree", "-r", "-z", "--name-only", "--full-tree", commit])
        if not done.ok:
            raise GitError(f"the files of commit {commit[:12]} could not be listed")
        trees.append({name for name in done.stdout.split("\0") if name})
    return trees[0], trees[0] - trees[1]


# -- the checks against the work tree -----------------------------------------------------


def _problem_of_place(tree: Path, name: str, *, exists: bool, same: Path | None = None) -> str | None:
    """Why ``name`` is no plain file of the tree (or no free place in it); links are never followed.

    ``same`` is the file itself in a change of case only: that it is there
    already is then no problem.
    """
    current = tree
    parts = name.split("/")
    for part in parts[:-1]:
        current = current / part
        if current.is_symlink():
            return f"{name}: {part} is a link"
        if os.path.lexists(current) and not current.is_dir():
            return f"{name}: {part} is a file"
    target = current / parts[-1]
    if exists:
        if target.is_symlink() or not target.is_file():
            return f"{name}: not a file of the work tree; directories and links are not supported"
    elif os.path.lexists(target) and not (
        same is not None and not target.is_symlink() and os.path.samefile(same, target)
    ):
        return f"{name}: something is there already, and nothing is overwritten"
    return None


def _spoken_of(name: str, texts: Sequence[str]) -> bool:
    """Whether the plan or a finding names the file, or a directory it lies in, with a slash at its end."""
    names = [name] + [name[: index + 1] for index, char in enumerate(name) if char == "/"]
    return any(
        re.search(r"(?<![\w./-])(?:\./)?" + re.escape(one) + (r"" if one.endswith("/") else r"(?![\w/-]|\.\w)"), text)
        for text in texts for one in names
    )


def check(
    tree: Path, operations: Sequence[Mapping[str, Any]], *, tracked: set[str], new: set[str],
    texts: Sequence[str],
) -> list[str]:
    """Why the operations cannot be done, all of them; nothing is changed.

    ``tracked`` are the files of the last recorded commit, ``new`` the ones this phase
    itself added. ``texts`` are what the criteria, the phase and the open
    findings say.
    """
    problems: list[str] = []
    gone = {item["path"] for item in operations}
    lower = {name.lower(): name for name in tracked}
    for item in operations:
        name = item["path"]
        if name not in tracked:
            found = f"{name}: Git tracks no such file, so it could not be brought back from the history"
        else:
            found = _problem_of_place(tree, name, exists=True)
        if found is None and item["op"] == "delete" and name not in new and not _spoken_of(name, texts):
            found = (f"{name}: neither the phase, its criteria nor an open finding names it, and this phase did not add "
                     "it; its content would be lost. Report the work as blocked when it has to go")
        if found is None and item["op"] == "rename":
            target = item["to"]
            case_only = target.lower() == name.lower()
            taken = lower.get(target.lower())
            found = _problem_of_place(tree, target, exists=False, same=tree / name if case_only else None)
            if found is None and taken is not None and taken != name and taken not in gone:
                found = f"{target}: differs from the tracked file {taken} only in the case of its letters"
        if found is not None:
            problems.append(f"{item['op']} {found}")
    return problems


# -- links and mentions --------------------------------------------------------------------


def _links(text: str) -> set[str]:
    """What a document links to inside the repository, as it is written there."""
    found = set()
    for match in _LINK.finditer(text):
        target = unquote((match.group(1) or match.group(2)).split("#", 1)[0].split("?", 1)[0])
        if target and "://" not in target and not target.startswith(("mailto:", "data:")):
            found.add(target)
    return found


def _resolve(name: str, link: str) -> str:
    """The path from the top that ``link`` means in the document ``name``."""
    base = [] if link.startswith("/") else name.split("/")[:-1]
    for part in link.strip("/").split("/"):
        if part == "..":
            base = base[:-1]
        elif part not in ("", "."):
            base.append(part)
    return "/".join(base)


def references(tree: Path, operations: Sequence[Mapping[str, Any]], names: Sequence[str]) -> tuple[list[str], list[str]]:
    """After the operations: links of documents that lead nowhere now, and other places that name an old path."""
    gone = {item["path"] for item in operations}
    moved = {item["to"]: item["path"] for item in operations if item["op"] == "rename"}
    broken: list[str] = []
    mentions: list[str] = []
    for name in sorted(names):
        path = tree / name
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > _READ_LIMIT:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if b"\0" in data:
            continue
        text = data.decode("utf-8", errors="replace")
        lost: set[str] = set()
        for link in _links(text) if name.lower().endswith(_DOCUMENTS) else ():
            now = _resolve(name, link)
            if os.path.lexists(tree / now):
                continue
            # A link that was broken before is no matter of these operations.
            before = _resolve(moved.get(name, name), link)
            if before in gone or os.path.lexists(tree / before):
                lost.add(before)
                broken.append(f"{name} links to {before}")
        mentions += [f"{name} names {old}" for old in sorted(gone - lost) if _names(text, old)]
    return sorted(broken), mentions


def _names(text: str, path: str) -> bool:
    return re.search(r"(?<![\w-])" + re.escape(path) + r"(?![\w-])", text) is not None


# -- doing them --------------------------------------------------------------------------


def _between(target: Path) -> Path:
    return target.with_name(f"{target.name}.gvidanto-case")


def _move(source: Path, target: Path) -> None:
    """Move a file to a free place; a change of case only goes through a name of its own."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(target):
        if not os.path.samefile(source, target):
            raise FileExistsError(f"{target.name} is there already")
        between = _between(target)
        os.rename(source, between)
        source = between
    os.rename(source, target)


def _drop_empty(directory: Path, tree: Path) -> None:
    while directory != tree and tree in directory.parents:
        try:
            directory.rmdir()
        except OSError:
            return
        directory = directory.parent


def undo(journal: Path, tree: Path) -> bool:
    """Take back what an interrupted :func:`applied` did; ``False`` when there is nothing to take back."""
    try:
        found = read_json(journal)
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        raise StateError(f"{journal.name} cannot be read: the state of the work tree is not known") from None
    for item in reversed(found["operations"]):
        source, target = tree / item["path"], Path(found["area"]) / item["kept"] if item["op"] == "delete" else tree / item["to"]
        if os.path.lexists(source) and not (item["op"] == "rename" and item["path"].lower() == item["to"].lower()):
            continue  # this one was not reached
        if not os.path.lexists(target) and item["op"] == "rename":
            target = _between(target)  # stopped in the middle of a change of case
        if not os.path.lexists(target):
            continue
        _move(target, source)
    for item in found["operations"]:
        if item["op"] == "rename":
            _drop_empty((tree / item["to"]).parent, tree)
    _forget(journal, Path(found["area"]))
    return True


def forget(journal: Path) -> None:
    """Throw away what a finished change left behind: its commit exists."""
    try:
        area = Path(read_json(journal)["area"])
    except (OSError, ValueError, KeyError, TypeError):
        area = journal.parent / "none"
    _forget(journal, area)


def _forget(journal: Path, area: Path) -> None:
    with contextlib.suppress(OSError):
        for item in area.iterdir():
            item.unlink()
        area.rmdir()
    journal.unlink(missing_ok=True)


@contextlib.contextmanager
def applied(tree: Path, operations: Sequence[Mapping[str, Any]], directory: Path) -> Iterator[None]:
    """Do all operations for the time of the block, and keep them when it ends well.

    An error inside the block, or in one of the operations, takes everything
    back. A process that dies leaves the journal in ``directory``, which the
    next result of the phase undoes first (:func:`undo`).
    """
    if not operations:
        yield
        return
    directory.mkdir(parents=True, exist_ok=True)
    journal = directory / JOURNAL_NAME
    area = Path(tempfile.mkdtemp(prefix="deleted-", dir=directory))
    planned = [{**item, "kept": str(index)} for index, item in enumerate(operations)]
    try:
        write_text_atomic(journal, dump_json({"area": str(area), "operations": planned}))
    except BaseException:
        area.rmdir()  # nothing was moved into it
        raise
    try:
        try:
            for item in planned:
                source = tree / item["path"]
                _move(source, area / item["kept"] if item["op"] == "delete" else tree / item["to"])
                _drop_empty(source.parent, tree)
        except OSError as error:
            # Two operations of one result can stand in each other's way, and a file system has rules of its own.
            refuse([f"the file system refuses {item['op']} {item['path']} ({type(error).__name__})"])
        yield
    except BaseException:
        undo(journal, tree)
        raise
    _forget(journal, area)


def ignored(git: Any, operations: Sequence[Mapping[str, Any]]) -> list[str]:
    """New places Git would ignore: a commit would then only show that the file is gone."""
    return [
        f"rename {item['path']}: Git ignores {item['to']}, so the file would be lost from the history"
        for item in operations
        if item["op"] == "rename" and git.read_raw(["check-ignore", "-q", item["to"]]).returncode != 1
    ]


def not_recorded(operations: Sequence[Mapping[str, Any]], names: set[str]) -> list[str]:
    """What the commit would not show, given the files Git is about to record: a move into a place Git ignores."""
    found = []
    for item in operations:
        if item["op"] == "rename" and item["to"] not in names:
            if item["path"] in names and item["path"].lower() == item["to"].lower():
                found.append(f"rename {item['path']}: only the case of the name changes, and Git does not tell that apart "
                             "in this repository (core.ignorecase); this is not supported here")
                continue
            found.append(f"rename {item['path']}: Git would not record {item['to']}, so the file would be lost from the "
                         "history")
        if item["path"] in names:
            found.append(f"{item['op']} {item['path']}: Git would still record it")
    return found


def refuse(problems: Sequence[str]) -> None:
    if problems:
        raise ValidationError("the file operations of the Implementer cannot be done; nothing was changed",
                              problems=[f"result.file_operations: {item}" for item in problems])


__all__ = [
    "JOURNAL_NAME", "MAX_OPERATIONS", "NAMED", "OPERATIONS", "applied", "check", "facts", "forget", "ignored", "not_recorded", "references", "refuse", "undo", "unusable_name", "validate",
]
