"""Command-line interface of the control module.

Exit codes: ``0`` success, ``1`` a blocking problem was found, ``2`` wrong
usage, ``3`` unexpected internal error.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Sequence

from gvidanto import __version__, actions, doctor
from gvidanto.errors import GvidantoError, UsageError

EXIT_OK = 0
EXIT_BLOCKED = 1
EXIT_USAGE = 2
EXIT_INTERNAL = 3


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # noqa: D401 - argparse API
        raise UsageError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="gvidanto",
        description="Control module of the Gvidanto plugin for Claude Code.",
    )
    parser.add_argument("--version", action="version", version=f"gvidanto {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")

    cmd = commands.add_parser(
        "doctor",
        help="read-only diagnostics of the environment and the project",
        description="Report what this environment can do. Changes nothing: only GET requests and "
        "read-only Git commands are used.",
    )
    cmd.add_argument("--repo", metavar="PATH", help="project directory (default: the current directory)")
    cmd.add_argument("--target", metavar="BRANCH", help="target branch (default: the repository default branch)")
    cmd.add_argument("--host", metavar="HOST", help="GitHub host the remote must point to")
    cmd.add_argument("--offline", action="store_true", help="skip every network request")
    cmd.add_argument(
        "--allow-self",
        action="store_true",
        help="accept the plugin's own repository as the target (for developing Gvidanto itself)",
    )
    cmd.add_argument("--json", action="store_true", help="print JSON instead of text")

    cmd = commands.add_parser(
        "actions",
        help="print the closed list of actions",
        description="Print the actions the module can return and who performs each of them.",
    )
    cmd.add_argument("--json", action="store_true", help="print JSON instead of text")

    commands.add_parser("version", help="print the version")
    return parser


def _write(text: str) -> None:
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _cmd_doctor(args: argparse.Namespace) -> int:
    report = doctor.Doctor().run(
        args.repo,
        target=args.target,
        offline=args.offline,
        allow_self=args.allow_self,
        host=args.host,
    )
    _write(_dump(report.to_dict()) if args.json else doctor.render_text(report))
    return EXIT_BLOCKED if report.blocking else EXIT_OK


def _cmd_actions(args: argparse.Namespace) -> int:
    listing = actions.describe()
    if args.json:
        _write(_dump({"fields": list(actions.ACTION_FIELDS), "actions": listing}))
        return EXIT_OK
    width = max(len(item["action"]) for item in listing)
    for item in listing:
        actor = item["actor"] if item["role"] is None else f"{item['actor']}: {item['role']}"
        _write(f"{item['action']:<{width}}  {actor:<18}  {item['summary']}")
    return EXIT_OK


def _configure_streams() -> None:
    """Emit UTF-8 regardless of the console code page."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: Sequence[str] | None = None) -> int:
    _configure_streams()
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
        if args.command is None:
            parser.print_help()
            return EXIT_USAGE
        if args.command == "version":
            _write(f"gvidanto {__version__}")
            return EXIT_OK
        if args.command == "doctor":
            return _cmd_doctor(args)
        if args.command == "actions":
            return _cmd_actions(args)
        raise UsageError(f"unknown command: {args.command}")
    except UsageError as exc:
        sys.stderr.write(f"gvidanto: {exc.message}\n")
        return EXIT_USAGE
    except GvidantoError as exc:
        sys.stderr.write(f"gvidanto: {exc.code}: {exc.message}\n")
        return EXIT_BLOCKED
    except BrokenPipeError:
        return EXIT_OK
    except Exception as exc:  # noqa: BLE001 - last line of defence for a CLI
        sys.stderr.write(f"gvidanto: internal error: {type(exc).__name__}: {exc}\n")
        return EXIT_INTERNAL
