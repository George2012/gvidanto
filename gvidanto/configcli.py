"""The ``config`` command: show the settings and change one of them.

    config                         the settings and a short numbered menu
    config show | diff | validate  read-only views
    config set KEY VALUE           one key of one layer
    config reset KEY               remove one key of one layer
    config reset                   a whole layer: a preview, then --confirm TOKEN
    config menu N [VALUE]          a choice of the numbered menu

Every form takes ``--repo``, ``--json`` and, where a layer is changed,
``--project`` or ``--user`` (the default). Options follow the words. A menu
choice ends in the same functions as ``set`` and ``reset``: there is one
validated way into the store.

:func:`register` adds the command to a parser, :func:`run` executes it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Sequence

from gvidanto import config
from gvidanto.errors import GvidantoError, ProjectError, UsageError
from gvidanto.textutil import escaped_json, visible

EXIT_OK = 0
EXIT_BLOCKED = 1
EXIT_USAGE = 2

ACTIONS = ("show", "diff", "validate", "set", "reset", "menu")
_READ_ONLY = ("show", "diff", "validate")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

_FORMS = (
    "config | config show | config diff | config validate | config set KEY VALUE [--project|--user] | "
    "config reset KEY [--project|--user] | config reset [--project|--user] [--confirm TOKEN] | "
    "config menu N [VALUE]"
)


def register(commands: Any) -> argparse.ArgumentParser:
    """Add the ``config`` command to the subcommands of a parser."""
    cmd = commands.add_parser(
        "config",
        help="show the settings, or change one; takes effect for the next run",
        description="Show what the next run of the project would use and where each value comes from (built-in "
        "default, your preference, your override for this project), or change one setting. Without words, show, "
        "diff and validate read only: no file and no directory is created. A setting is one key of a closed list "
        "with a value of a closed vocabulary; it takes effect for the next run, never grants a right and never "
        "starts, pauses or resumes a run. Forms: " + _FORMS + ". Options follow the words.",
    )
    cmd.add_argument(
        "words", nargs="*", metavar="WORD",
        help="nothing, or: show | diff | validate | set KEY VALUE | reset [KEY] | menu N [VALUE]",
    )
    cmd.add_argument("--repo", metavar="PATH", help="project directory (default: the current directory)")
    layer = cmd.add_mutually_exclusive_group()
    layer.add_argument("--project", action="store_true", help="change the override of this project only")
    layer.add_argument("--user", "--global", dest="user", action="store_true",
                       help="change your preference for every project (the default); works in any directory")
    cmd.add_argument(
        "--confirm", metavar="TOKEN",
        help="with reset of a whole layer: the token its preview printed; without it only the preview is shown",
    )
    cmd.add_argument("--json", action="store_true", help="print JSON instead of text")
    return cmd


def _project(args: argparse.Namespace) -> Path:
    given = args.repo if args.repo is not None else os.getcwd()
    if not given or _CONTROL.search(given):
        raise ProjectError("the project directory is not a usable path")
    project = Path(os.path.abspath(given))
    if not project.is_dir():
        raise ProjectError("the project directory does not exist or is not a directory")
    return project


def _layer(args: argparse.Namespace) -> str:
    return "project" if args.project else "user"


def _menu(words: Sequence[str], project: Path, layer: str) -> dict[str, Any]:
    """A numbered choice. With all it needs it ends in ``set_value`` or ``reset_key``; else it explains."""
    number_text = words[0] if words else ""
    if not (number_text.isascii() and number_text.isdigit() and len(number_text) <= 2
            and int(number_text) in config.MENU):
        raise UsageError(f"menu: expected a number from {min(config.MENU)} to {max(config.MENU)}")
    number = int(number_text)
    rest = list(words[1:])
    title, key, fixed, hint = config.MENU[number]
    if number == config.MENU_ADVANCED:
        if not rest:
            return config.advanced(project)
        if len(rest) != 2:
            raise UsageError(f"menu {number}: expected KEY VALUE")
        return config.set_value(rest[0], rest[1], layer=layer, project=project)
    if number == config.MENU_RESET:
        if not rest:
            return config.resettable(project)
        if len(rest) != 1:
            raise UsageError(f"menu {number}: expected one KEY")
        return config.reset_key(rest[0], layer=layer, project=project)
    assert key is not None
    if fixed is not None:
        if rest:
            raise UsageError(f"menu {number}: takes no value")
        return config.set_value(key, fixed, layer=layer, project=project)
    if not rest:
        text = (
            f"{number}  {title}: nothing was changed. Give the value - {hint}\n"
            f"({key} accepts {config.expected(key)}; add --project for this project only)\n"
        )
        return {"ok": True, "action": "menu", "number": number, "key": key, "needs_value": True,
                "expected": config.expected(key), "text": text}
    if len(rest) != 1:
        raise UsageError(f"menu {number}: expected one VALUE (a list is written with commas, without spaces)")
    return config.set_value(key, rest[0], layer=layer, project=project)


def execute(args: argparse.Namespace) -> dict[str, Any]:
    """Carry out the command and return its result. Raises for a refusal."""
    words = list(args.words)
    action = words[0] if words else ""
    if action and action not in ACTIONS:
        raise UsageError("config: unknown word; the forms are: " + _FORMS)
    if (args.project or args.user) and action not in ("set", "reset", "menu"):
        raise UsageError("--project and --user go with set, reset and menu")
    if args.confirm is not None and not (action == "reset" and len(words) == 1):
        raise UsageError("--confirm goes with the reset of a whole layer: config reset [--project|--user]")
    project = _project(args)
    if action in ("", "show"):
        if len(words) > 1:
            raise UsageError("config show takes no further word")
        return config.show(project, menu=not action)
    if action in ("diff", "validate"):
        if len(words) > 1:
            raise UsageError(f"config {action} takes no further word")
        return config.diff(project) if action == "diff" else config.validate(project)
    layer = _layer(args)
    if action == "set":
        if len(words) != 3:
            raise UsageError("expected: config set KEY VALUE (a list is written with commas, without spaces)")
        return config.set_value(words[1], words[2], layer=layer, project=project)
    if action == "reset":
        if len(words) > 2:
            raise UsageError("expected: config reset KEY, or config reset for a whole layer")
        if len(words) == 2:
            return config.reset_key(words[1], layer=layer, project=project)
        return config.reset_layer(layer=layer, confirm=args.confirm, project=project)
    return _menu(words[1:], project, layer)


def _dump(data: Any) -> str:
    return escaped_json(json.dumps(data, ensure_ascii=False, indent=2))


def _complain(text: str) -> None:
    """Say something on standard error: a message may quote a name or a text of somebody else."""
    sys.stderr.write(visible(text))


def _write(text: str) -> None:
    """Print an answer. Nothing in it reaches the terminal as a command, whoever wrote it."""
    text = visible(text)
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")


def run(args: argparse.Namespace) -> int:
    """Execute the parsed ``config`` command: 0 done, 1 refused or not valid. Wrong usage raises ``UsageError``."""
    try:
        result = execute(args)
    except UsageError:
        raise
    except GvidantoError as exc:
        problems = list(getattr(exc, "problems", None) or [])
        if args.json:
            _write(_dump({"ok": False, "error": {"code": exc.code, "message": exc.message, "problems": problems}}))
        else:
            _complain(f"gvidanto: {exc.code}: {exc.message}\n")
            for problem in problems:
                _complain(f"  - {problem}\n")
        return EXIT_BLOCKED
    if result["ok"]:
        _write(_dump(result) if args.json else result["text"])
        return EXIT_OK
    # Only ``validate`` answers without success: the layers are shown, and the exit code says so.
    code = config.UNREADABLE if any(
        layer["status"] == "unreadable" for layer in result["layers"].values()
    ) else config.INVALID
    if args.json:
        _write(_dump({
            "ok": False,
            "error": {"code": code, "message": "the saved settings are not valid", "problems": result["problems"]},
            "layers": result["layers"], "text": result["text"],
        }))
    else:
        _write(result["text"])
    return EXIT_BLOCKED


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # noqa: D401 - argparse API
        raise UsageError(message)


def build_parser() -> argparse.ArgumentParser:
    """A parser with the one command, for use without the launcher."""
    parser = _Parser(prog="gvidanto", description="The settings command of the Gvidanto control module.")
    register(parser.add_subparsers(dest="command", metavar="command"))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(list(argv) if argv is not None else None)
        if args.command != "config":
            raise UsageError("expected: config ...")
        return run(args)
    except UsageError as exc:
        _complain(f"gvidanto: {exc.message}\n")
        return EXIT_USAGE


__all__ = ["ACTIONS", "build_parser", "execute", "main", "register", "run"]
