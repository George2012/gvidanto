"""Command-line interface of the control module.

Exit codes: ``0`` success, ``1`` a blocking problem was found, ``2`` wrong
usage, ``3`` unexpected internal error, ``130`` or ``143`` cancelled.

The commands of a run (``start``, ``step``, ``submit``, ``status``,
``pause``, ``limit``, ``resume``, ``continue``, ``answer``, ``renew``, ``order``, ``archive``) print one JSON object with
``--json``:
the next action, or ``{"ok": false, "error": {...}}`` when the module
refused. What the user wrote reaches them in files, never as an argument;
only ``start --text`` and ``answer --note`` take words, for use by hand.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

from gvidanto import __version__, actions, configcli, doctor, models, paths, proc
from gvidanto.errors import GvidantoError, ProjectError, SourceMissing, UsageError, ValidationError
from gvidanto.state import ANSWER_CHOICES, PERMISSION_KINDS
from gvidanto.textutil import escaped_json, visible

EXIT_OK = 0
EXIT_BLOCKED = 1
EXIT_USAGE = 2
EXIT_INTERNAL = 3

#: The largest request, result or order file that is read.
MAX_INPUT_BYTES = 4 * 1024 * 1024

#: The scenarios of ``acceptance``, in the order they run (see :mod:`gvidanto.acceptance`).
ACCEPTANCE_SCENARIOS = ("unit", "demo", "handover", "package")

#: How many runs ``history`` lists when it is not told, and the most it lists (``gvidanto.history``).
DEFAULT_HISTORY, MAX_HISTORY = 10, 100

#: Options of ``start`` that describe the request. They belong to ``--text``;
#: a request file carries them itself.
_REQUEST_OPTIONS = (
    "plan", "target", "project", "language", "plan_only", "simulate", "store", "store_public", "store_deploy_unknown",
    "merge_method", "plan_mode", "target_checks", "model_priority", "model_strict", "recovery", "history_public",
    "timezone",
)
#: The commands that take ``--manager-model``: those a Manager session calls while it drives a run.
_MANAGER_COMMANDS = ("start", "step", "submit", "resume", "continue")


_ALIASES = tuple(models.ALIASES)
_SKIP_REASONS = tuple(models.SKIP_REASONS)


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
        description="Report what this environment can do. Without --fix it changes nothing: only GET requests and "
        "read-only Git commands are used.",
    )
    cmd.add_argument(
        "--fix", action="store_true",
        help="first repair what interrupted commands of Gvidanto left behind, where that is safe, proven and can be "
        "undone; each repair is logged. Must come right after the word doctor",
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

    cmd = commands.add_parser(
        "version",
        help="print the version",
        description="Print the version of the plugin. Reads nothing of a project and changes nothing.",
    )
    cmd.add_argument("--json", action="store_true",
                     help="print JSON: the version, the state schema this version reads and writes, and a sentence")

    cmd = commands.add_parser(
        "observe",
        help="read the facts of one pull request on GitHub; changes nothing",
        description="Read-only: the pull request, the rules of its base, the automation, its reviews and the "
        "remote results of its head, as the merge gate reads them.",
    )
    cmd.add_argument("--repo", metavar="PATH", required=True, help="project directory whose origin is on GitHub")
    cmd.add_argument("--pr", metavar="N", required=True, type=_revision, help="number of the pull request")
    cmd.add_argument("--json", action="store_true", help="print JSON instead of text")

    cmd = _run_parser(
        commands,
        "start",
        "start a run, or show the active one",
        "Start a run in the project. A run already active is shown or refused, never continued.",
    )
    source = cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--request-json", metavar="FILE", help="the request as a JSON file inside the project")
    source.add_argument("--text", metavar="TEXT", help="the request in words (for use by hand)")
    cmd.add_argument("--plan", metavar="FILE", help="a plan file inside the project to carry out")
    cmd.add_argument("--target", metavar="BRANCH", help="target branch (default: the repository default branch)")
    cmd.add_argument("--project", metavar="ID", help="identifier of the run (default: made from the request)")
    cmd.add_argument("--language", metavar="TAG", help="language of the user, such as en or pt-BR")
    cmd.add_argument("--plan-only", action="store_true", help="plan only; nothing is implemented without an order")
    cmd.add_argument(
        "--simulate",
        action="store_true",
        help="simulate pull requests; nothing is pushed, so the run stops at the merge gate (only the demo merges)",
    )
    cmd.add_argument(
        "--store",
        choices=("local", "branch"),
        help="where this task is kept: in this checkout (local, the default) or on a service branch; a checkout "
        "that holds the runs of a service branch takes a new task only with branch",
    )
    cmd.add_argument(
        "--store-public",
        action="store_true",
        help="accept a service branch in a public repository (the memory of the run becomes public)",
    )
    cmd.add_argument(
        "--history-public",
        action="store_true",
        help="with --store branch in a public repository: accept that the history of the run (its summary, its "
        "report, its journal, the reviews and the experts' reports) is published on the service branch as well; "
        "without it the history stays in this checkout",
    )
    cmd.add_argument(
        "--timezone",
        metavar="NAME",
        help="the time zone the user reads times in, such as Europe/Berlin (default: the saved setting, else the "
        "zone of this computer, else UTC)",
    )
    cmd.add_argument(
        "--store-deploy-unknown",
        action="store_true",
        help="accept a service branch where environments and deployments cannot be read (a push to it may start "
        "a deployment this session cannot see)",
    )
    cmd.add_argument(
        "--merge-method",
        choices=("merge", "squash", "rebase"),
        help="how pull requests are merged when the repository allows it (default: squash, merge, rebase)",
    )
    cmd.add_argument(
        "--plan-mode",
        choices=("auto", "fixed", "generated"),
        help="how supplied stages are read: auto (default) by fixed rules, asking where they do not decide; fixed "
        "keeps their order, names and scope; generated takes them as input of a plan of its own",
    )
    cmd.add_argument(
        "--target-checks",
        choices=("auto", "required"),
        help="the remote checks of a merge commit on the target branch: auto (default) uses a result when one is "
        "reported; required waits for one and never takes silence for a pass",
    )
    cmd.add_argument(
        "--models",
        dest="model_priority",
        metavar="LIST",
        help="the order of models for this run, as aliases separated by commas (fable, opus, sonnet, haiku); "
        "default: the saved setting, else an order for each role: "
        + "; ".join(f"{role} {','.join(order)}" for role, order in models.ROLE_DEFAULTS.items())
        + " (a review follows the risk of the change)",
    )
    cmd.add_argument(
        "--strict-model",
        dest="model_strict",
        metavar="ALIAS",
        help="use only this model for this run and never another one; the run waits when it cannot be used",
    )
    cmd.add_argument(
        "--recovery",
        choices=("auto", "manual"),
        help="after a Claude usage limit: auto lets a wake-up within the agreement continue the run, manual "
        "leaves it to resume (default: the saved setting, else auto)",
    )
    cmd.add_argument(
        "--allow-self",
        action="store_true",
        help="accept the plugin's own repository as the project (for developing Gvidanto itself)",
    )

    _run_parser(
        commands,
        "step",
        "perform the module's own actions and print the next one",
        "Repeatable: without a submission the same action with the same revision is printed.",
    )

    cmd = _run_parser(
        commands,
        "submit",
        "hand in the result of the pending action",
        "The result must name the pending action and the revision it was issued for.",
    )
    cmd.add_argument("--action", metavar="NAME", required=True, help="the action the result answers")
    cmd.add_argument("--revision", metavar="N", required=True, type=_revision, help="the revision of that action")
    result = cmd.add_mutually_exclusive_group(required=True)
    result.add_argument("--result-file", metavar="FILE", help="the result as a file inside the project")
    result.add_argument("--empty", action="store_true", help="the action has no result (SHOW_PLAN)")
    cmd.add_argument(
        "--model",
        metavar="ALIAS",
        choices=_ALIASES,
        help="the model the agent of this action ran on, as the Manager reports it (" + ", ".join(_ALIASES)
        + "); leave it out when it is not known",
    )

    cmd = _run_parser(
        commands,
        "status",
        "show where the run stands",
        "Reads only: no file and no directory is created or changed.",
    )
    _add_run_branch(cmd)
    cmd = _run_parser(commands, "pause", "pause the run", "Nothing is closed, deleted or undone.")
    _add_run_branch(cmd)
    _add_store_public(cmd, "the run is then paused and nothing else happens")
    cmd = _run_parser(
        commands,
        "limit",
        "record that the Claude usage limit was reached",
        "Without --model the run waits in WAIT_LIMIT: nothing new is issued, and Gvidanto watches nothing. "
        "resume continues at any time; a wake-up the owner agreed to continues once the limit is over as "
        "recorded, when the run recovers automatically. With --model only that model is passed over: the run "
        "goes on with the next model of its policy and waits only when none is left.",
    )
    cmd.add_argument(
        "--until",
        metavar="TIME",
        help="when the limit resets, with its time zone: 2030-01-31T18:00:00Z or 2030-01-31T19:00+01:00; leave it out "
        "when it is unknown",
    )
    scope = cmd.add_mutually_exclusive_group()
    scope.add_argument(
        "--shared",
        action="store_true",
        help="the limit covers every model of the account (default: not known which)",
    )
    scope.add_argument(
        "--model",
        metavar="ALIAS",
        choices=_ALIASES,
        help="only this model cannot be used (" + ", ".join(_ALIASES) + ")",
    )
    cmd.add_argument(
        "--reason",
        choices=_SKIP_REASONS,
        help="with --model: limit (its usage limit, the default), unavailable (not offered to this account or "
        "host) or paid (usable only on paid usage credits, which Gvidanto never spends)",
    )
    cmd = _run_parser(
        commands,
        "model-report",
        "report that the host refused the model of the agent action that is out",
        "For the Manager, as the guide of an agent action names it; the owner records a limit with limit. It is "
        "taken only from the session that holds the run, for the agent action and revision that are out and the "
        "model that action was issued with. Only that model is passed over; the run goes on with the next model "
        "of its policy, or waits when none is left.",
    )
    cmd.add_argument("--action", metavar="NAME", required=True, help="the agent action that is out")
    cmd.add_argument("--revision", metavar="N", required=True, type=_revision, help="the revision of that action")
    cmd.add_argument("--model", metavar="ALIAS", required=True, choices=_ALIASES,
                     help="the model the action was issued with")
    cmd.add_argument("--reason", required=True, choices=_SKIP_REASONS,
                     help="limit (its usage limit), unavailable (not offered to this account or host) or paid "
                     "(usable only on paid usage credits, which Gvidanto never spends)")
    cmd.add_argument("--until", metavar="TIME",
                     help="with limit: when the host says it resets, as a UTC time such as 2030-01-31T18:00:00Z")
    cmd = _run_parser(
        commands,
        "resume",
        "continue the run from its stored state",
        "Continuing is not an answer: open questions are shown again, and no right is granted.",
    )
    _add_run_branch(cmd)
    cmd.add_argument(
        "--result-file",
        metavar="FILE",
        help='optional JSON file inside the project with the language the user writes in now, and, for a review that '
        'could not judge, the evidence the owner adds in their own words: {"language": "...", "evidence": "..."}, '
        "each optional",
    )
    _add_store_public(cmd, "the run then goes on")

    _run_parser(
        commands,
        "continue",
        "continue the run after a wake-up; never starts one",
        "The continuation handler of a scheduled wake-up. It goes on only with an active run of this repository "
        "that is in execution, not paused and not held by another session; a recorded usage limit is ended only "
        "when the run recovers automatically, the owner agreed to wake-ups and the limit may be tried again as "
        "recorded. Otherwise it changes nothing and says why. It takes no text of the event that woke it, never starts a run, never "
        "changes a right and answers no question of the owner.",
    )

    cmd = _run_parser(
        commands,
        "answer",
        "record the owner's answer to a stop that needs the owner",
        "For a run stopped by loop protection, or by a dispute or a conflict that could not be settled: fix gives the "
        "Implementer one more fix round for what is open, stop-phase ends the phase and leaves its pull request as it "
        "is. For a commit or a merge somebody else made: accept goes on from exactly the commit the stop names. For a "
        "merged phase whose checks of the target branch never came: accept-unconfirmed records it as done with that "
        "said, never over a failed check. For a reviewed pull request no remote check reported on: accept-unreported "
        "lets it be merged without a remote result, once, on its review and the agreed local checks, where the owner gave "
        "the right to merge. It is the only answer that allows a merge. No answer approves a change, drops a finding or grants a right.",
    )
    cmd.add_argument("choice", choices=ANSWER_CHOICES, help="what the owner decided")
    cmd.add_argument("--revision", metavar="N", required=True, type=_revision, help="the revision of the stop")
    words = cmd.add_mutually_exclusive_group(required=True)
    words.add_argument(
        "--result-file", metavar="FILE", help='a JSON file inside the project: {"quote": "the owner\'s words"}'
    )
    words.add_argument("--note", metavar="TEXT", help="the owner's words (for use by hand)")

    cmd = _run_parser(
        commands,
        "renew",
        "record that the owner gives a right again that ended",
        "Only a right the owner gave this run, for its repository and its target branch, and whose time has "
        "passed. A right that was refused or never asked about is not added: that needs a new run. Afterwards "
        "every fact is read again.",
    )
    cmd.add_argument("right", choices=PERMISSION_KINDS, help="the right that ended")
    cmd.add_argument("--revision", metavar="N", required=True, type=_revision, help="the revision of the stop")
    words = cmd.add_mutually_exclusive_group(required=True)
    words.add_argument(
        "--result-file", metavar="FILE",
        help='a JSON file inside the project: {"quote": "the owner\'s words", "expires_at": "the new end, or none"}',
    )
    words.add_argument("--note", metavar="TEXT", help="the owner's words (for use by hand, with --until)")
    cmd.add_argument("--until", metavar="TIME", help="with --note: the new end with its time zone (Z for UTC, or an offset such as +02:00), or none for no end")

    cmd = _run_parser(
        commands,
        "order",
        "record the owner's order to execute a plan",
        "For a run that was started for a plan only.",
    )
    cmd.add_argument("--execute", action="store_true", required=True, help="execute the plan that is ready")
    cmd.add_argument(
        "--result-file", metavar="FILE", required=True, help='a JSON file inside the project: {"quote": "..."}'
    )

    cmd = _run_parser(
        commands,
        "replan",
        "show the plan, or hand in a changed one with its reason",
        "The module compares the changed plan with the plan of the run. More checks, technical subtasks and another "
        "order of independent phases are taken at once; anything that removes, adds, weakens or may cost something "
        "is refused with its impact, and taken only with the owner's own words for exactly that change. A phase that "
        "is merged never changes. It grants no right.",
    )
    source = cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--show", action="store_true", help="print the plan, its revision and its identity; reads only")
    source.add_argument(
        "--result-file",
        metavar="FILE",
        help='a JSON file inside the project: {"reason": "...", "plan": {...}}, and for a change the owner approved '
        'also "quote" (their words) and "approves" (the identity the refusal named)',
    )
    cmd.add_argument("--revision", metavar="N", type=_revision, help="the revision --show printed; with --result-file")

    cmd = _run_parser(
        commands,
        "archive",
        "close the run, so that another one can be started",
        "Nothing is deleted: the branches, the work trees and the records of the run stay where they are.",
    )
    _add_run_branch(cmd)
    _add_store_public(cmd, "the run is then closed and nothing else happens")
    cmd.add_argument(
        "--result-file", metavar="FILE", required=True, help='a JSON file inside the project: {"quote": "..."}'
    )

    configcli.register(commands)

    cmd = commands.add_parser(
        "hook",
        help="take one event of a Claude Code hook from standard input",
        description="For the plugin's hooks (hooks/hooks.json). stop-failure records a usage limit when a turn "
        "of the session that holds the run ended with a rate limit, and only notes the kind of any other "
        "error; session-start keeps the family of that session's model. It does nothing for a session that "
        "does not hold the lease of an active run, prints nothing without --json and always ends with exit "
        "code 0.",
    )
    cmd.add_argument("event", metavar="EVENT", help="stop-failure or session-start")
    cmd.add_argument("--json", action="store_true", help="print what was done as JSON")

    cmd = commands.add_parser(
        "report",
        help="report what the runs of this project did; changes nothing",
        description="Read the records of the active run, or of the most recent archived one, and report what "
        "finished, what the checks and the reviews found, and what took time or the owner. Reads only: no lease "
        "is taken, no record is created or changed, nothing is uploaded and no model is asked. As status does, "
        "Git may ask the origin which branches it has, and a run kept on a service branch is read with a Git "
        "fetch.",
    )
    cmd.add_argument("--repo", metavar="PATH", required=True, help="project directory")
    cmd.add_argument("--last", metavar="N", type=_runs, default=1,
                     help="compare the newest N runs of this project, up to 10 (default: 1)")
    _add_run_branch(cmd)
    cmd.add_argument("--share", action="store_true",
                     help="print only the summary that can be shared: counts, fixed codes, version, duration "
                     "buckets; the summary is printed, never sent")
    cmd.add_argument("--at", metavar="TIME",
                     help="the time to measure open runs to, as a UTC time such as 2030-01-31T18:00:00Z "
                     "(default: now); the same records and time give the same report")
    cmd.add_argument("--json", action="store_true", help="print JSON instead of text")

    cmd = commands.add_parser(
        "history",
        help="list the runs of this project, or show one of them; changes nothing",
        description="List the newest runs of the project with their outcome, or show one run in full. It is made "
        "from the records of the runs, not from the folders under .gvidanto/history, which it only names. Reads "
        "only: nothing is created, changed, removed or uploaded, and no model is asked. As status does, Git may "
        "ask the origin which branches it has, and a run kept on a service branch is read with a Git fetch.",
    )
    cmd.add_argument("--repo", metavar="PATH", required=True, help="project directory")
    which = cmd.add_mutually_exclusive_group()
    which.add_argument("--last", metavar="N", type=_history_runs, default=None,
                       help=f"how many runs, newest first, up to {MAX_HISTORY} (default: {DEFAULT_HISTORY})")
    which.add_argument("--run", metavar="ID", type=_run_id, help="show this run in full")
    _add_run_branch(cmd)
    cmd.add_argument("--json", action="store_true", help="print JSON instead of text")

    cmd = commands.add_parser(
        "demo",
        help="run two phases offline with scripted roles",
        description="Build a fictional project in a sandbox with a local origin and carry two phases from a "
        "request to their merges: in the first a review finds a defect, the fix arrives in the same simulated "
        "pull request with a regression test, a second review run checks the new commit, and the module merges "
        "and checks the target; the second phase starts from that target. The roles are scripted: no agent is "
        "started, no GitHub request is made and nothing leaves this machine.",
    )
    cmd.add_argument("--keep", metavar="DIR", help="build the sandbox in this new or empty directory and keep it")
    cmd.add_argument("--answers", choices=("A", "B"), default="A", help="which fictional owner answers (default: A)")
    cmd.add_argument(
        "--handover",
        action="store_true",
        help="run the handover scenario instead: a run on a service branch goes on in a fresh clone with a new "
        "session after the first checkout was deleted",
    )
    cmd.add_argument("--json", action="store_true", help="print JSON instead of text")

    cmd = commands.add_parser(
        "package",
        help="build the installable plugin package as a local zip",
        description="Build a reproducible zip of the plugin: the manifest, the skills, the agents, the control "
        "module, the launcher, the wake-up template, the README and the licence, read from the commit HEAD names. "
        "It prints the SHA-256 and the file list. Nothing is uploaded, tagged or released.",
    )
    cmd.add_argument("--out", metavar="DIR", help="write the zip into this directory (default: ./dist)")
    cmd.add_argument("--json", action="store_true", help="print JSON instead of text")

    cmd = commands.add_parser(
        "acceptance",
        help="run the offline acceptance scenarios with the network switched off",
        description="Run the unit tests, the demo, the handover scenario and the package check, each in its own "
        "process with the network guard on, and report each scenario with the requirements it covers. A "
        "failed scenario or a recorded network attempt ends with exit code 1. No key is needed and nothing is "
        "paid for.",
    )
    cmd.add_argument("--fast", action="store_true", help="a short selection of the unit tests; for the tests")
    cmd.add_argument("--only", nargs="+", choices=ACCEPTANCE_SCENARIOS, metavar="NAME",
                     help="run only these scenarios: " + ", ".join(ACCEPTANCE_SCENARIOS))
    cmd.add_argument("--json", action="store_true", help="print JSON instead of text")

    cmd = commands.add_parser(
        "install-fallback",
        help="install the skills and agents into a project, without the plugin system",
        description="Install the same sources into the project: the module into .claude/gvidanto/, the skills "
        "into .claude/skills/gvidanto-<name>/ (commands /gvidanto-<name>) and the agents into "
        ".claude/agents/gvidanto-<role>.md. A file this command did not write is never overwritten, and nothing "
        "is installed while the Gvidanto plugin is enabled for the project: two copies are never enabled at "
        "once. Running it again brings an earlier installation up to date.",
    )
    cmd.add_argument("--project", metavar="DIR", required=True, help="the project directory to install into")
    cmd.add_argument("--json", action="store_true", help="print JSON instead of text")

    cmd = commands.add_parser(
        "uninstall-fallback",
        help="remove what install-fallback installed in a project",
        description="Remove exactly the files the installation recorded and the directories it created, so "
        "that the project is as it was before. A changed file or a file the installation did not write stops "
        "the removal before anything is deleted. The run state in .gvidanto/ and every setting stay.",
    )
    cmd.add_argument("--project", metavar="DIR", required=True, help="the project directory to remove it from")
    cmd.add_argument("--json", action="store_true", help="print JSON instead of text")
    return parser


def _revision(value: str) -> int:
    if not value.isascii() or not value.isdigit():
        raise argparse.ArgumentTypeError("expected a whole number from 0")
    return int(value)


def _runs(value: str) -> int:
    from gvidanto.report import MAX_RUNS

    number = _revision(value)
    if not 1 <= number <= MAX_RUNS:
        raise argparse.ArgumentTypeError(f"expected a number from 1 to {MAX_RUNS}")
    return number


def _history_runs(value: str) -> int:
    number = _revision(value)
    if not 1 <= number <= MAX_HISTORY:
        raise argparse.ArgumentTypeError(f"expected a number from 1 to {MAX_HISTORY}")
    return number


def _run_id(value: str) -> str:
    from gvidanto.state import is_project_id

    if not is_project_id(value):
        raise argparse.ArgumentTypeError("expected the identifier of a run, as the list of runs shows it")
    return value


def _add_run_branch(cmd: argparse.ArgumentParser) -> None:
    cmd.add_argument(
        "--target",
        metavar="BRANCH",
        help="in a checkout without a run of its own, where several service branches hold one: whose run is meant",
    )


def _add_store_public(cmd: argparse.ArgumentParser, then: str) -> None:
    cmd.add_argument(
        "--store-public",
        action="store_true",
        help="for a run on a service branch whose repository was made public since the start: accept that the "
        f"request, the plan and the reviews of this run are public; {then}. Without it nothing more is written there",
    )


def _run_parser(commands: Any, name: str, summary: str, description: str) -> argparse.ArgumentParser:
    """A subcommand that works on the run of one project."""
    cmd = commands.add_parser(name, help=summary, description=description)
    cmd.add_argument("--repo", metavar="PATH", required=True, help="project directory")
    cmd.add_argument(
        "--session",
        metavar="ID",
        help="identifier of the Claude Code session that manages the run; it holds the run's lease",
    )
    if name in _MANAGER_COMMANDS:
        cmd.add_argument(
            "--manager-model",
            metavar="MODEL",
            help="the model this session runs on, as the host names it; pass it only when it is stated, never "
            "a guess. Gvidanto records it as reported and cannot switch or verify it",
        )
    cmd.add_argument("--json", action="store_true", help="print JSON instead of text")
    return cmd


def _complain(text: str) -> None:
    """Say something on standard error: a message may quote a name or a text of somebody else."""
    sys.stderr.write(visible(text))


def _write(text: str) -> None:
    """Print an answer. Nothing in it reaches the terminal as a command, whoever wrote it."""
    text = visible(text)
    sys.stdout.write(text)
    if not text.endswith("\n"):
        sys.stdout.write("\n")


def _dump(data: Any) -> str:
    return escaped_json(json.dumps(data, ensure_ascii=False, indent=2))


def _cmd_doctor(args: argparse.Namespace) -> int:
    report = doctor.Doctor().run(
        args.repo,
        target=args.target,
        offline=args.offline,
        allow_self=args.allow_self,
        host=args.host,
        fix=args.fix,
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


# -- the commands of a run ---------------------------------------------------------


def _project(args: argparse.Namespace) -> Path:
    project = Path(os.path.abspath(args.repo))
    if not project.is_dir():
        raise ProjectError(f"the project directory does not exist: {args.repo}")
    return project


def _read_input(project: Path, name: str, what: str) -> str:
    """The text of a file the Manager wrote. It must lie inside the project."""
    path = Path(name)
    if not path.is_absolute():
        path = project / path
    if not paths.is_inside(path, project):
        raise ProjectError(f"the {what} must be inside the project directory: {name}")
    try:
        if path.stat().st_size > MAX_INPUT_BYTES:
            raise ValidationError(f"the {what} is larger than {MAX_INPUT_BYTES} bytes: {name}")
        data = path.read_bytes()
    except FileNotFoundError:
        raise SourceMissing(f"the {what} does not exist: {name}") from None
    except OSError as exc:
        raise SourceMissing(f"the {what} cannot be read: {name}: {exc.strerror or type(exc).__name__}") from exc
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValidationError(f"the {what} is not UTF-8 text: {name}") from None


def _engine(project: Path, args: argparse.Namespace) -> Any:
    # Imported here, so that the diagnostics start without the engine.
    from gvidanto.engine import Engine

    session = getattr(args, "session", None)
    if session is not None and not session.strip():
        # A skill that passes an empty value did not receive its session: two sessions
        # would then share the manager of the checkout and both hold the run.
        raise UsageError("--session is empty: the session identifier was not passed; leave the option out or name it")
    return Engine(project, session=session, manager_model=getattr(args, "manager_model", None))


def _request(args: argparse.Namespace, project: Path) -> Any:
    if args.request_json is not None:
        given = [name for name in _REQUEST_OPTIONS if getattr(args, name) not in (None, False)]
        if given:
            names = ", ".join("--" + name.replace("_", "-") for name in given)
            raise UsageError(f"a request file carries its own options; leave out {names}")
        from gvidanto import agentio

        request, _ = agentio.parse_result(_read_input(project, args.request_json, "request file"))
        return request
    return {
        "text": args.text,
        "plan_file": args.plan,
        "target": args.target,
        "project": args.project,
        "language": args.language,
        "plan_only": args.plan_only,
        "simulate": args.simulate,
        "store": args.store or "local",
        "store_public": args.store_public,
        "store_deploy_unknown": args.store_deploy_unknown,
        "merge_method": args.merge_method,
        "target_checks": args.target_checks,
        "plan_mode": args.plan_mode,
        "model_priority": args.model_priority,
        "model_strict": args.model_strict,
        "recovery": args.recovery,
        "history_public": args.history_public,
        "timezone": args.timezone,
    }


def _forget_request(project: Path, name: str) -> bool:
    """Remove the request file of a refused start, when it is the Manager's exchange file.

    The file is written before anything is checked, in a directory Git does
    not ignore yet. A request that was refused, for example because it holds
    a credential, must not stay there for the next ``git add``.
    """
    from gvidanto import workspace

    path = Path(name)
    if not path.is_absolute():
        path = project / path
    inbox = project / workspace.RUN_DIRECTORY / "run" / "inbox"
    if not paths.is_inside(path, inbox) or not path.is_file():
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def _run_start(args: argparse.Namespace, project: Path) -> Any:
    try:
        return _engine(project, args).start(_request(args, project), allow_self=args.allow_self)
    except GvidantoError as error:
        if args.request_json is not None and _forget_request(project, args.request_json):
            error.message += "; the request file was removed"
            error.args = (error.message,)
        raise


def _run_step(args: argparse.Namespace, project: Path) -> Any:
    return _engine(project, args).step()


def _run_submit(args: argparse.Namespace, project: Path) -> Any:
    payload: Any = {} if args.empty else _read_input(project, args.result_file, "result file")
    return _engine(project, args).submit(args.action, args.revision, payload, model=args.model)


def _run_status(args: argparse.Namespace, project: Path) -> Any:
    return _engine(project, args).status(args.target)


def _run_pause(args: argparse.Namespace, project: Path) -> Any:
    return _engine(project, args).pause(args.target, store_public=args.store_public)


def _run_limit(args: argparse.Namespace, project: Path) -> Any:
    return _engine(project, args).limit(args.until, shared=args.shared, model=args.model, reason=args.reason)


def _run_model_report(args: argparse.Namespace, project: Path) -> Any:
    return _engine(project, args).model_report(args.action, args.revision, args.model, args.reason, args.until)


def _run_resume(args: argparse.Namespace, project: Path) -> Any:
    payload = _read_input(project, args.result_file, "language file") if args.result_file else None
    return _engine(project, args).resume(payload, args.target, store_public=args.store_public)


def _run_answer(args: argparse.Namespace, project: Path) -> Any:
    payload: Any = (
        {"quote": args.note} if args.note is not None else _read_input(project, args.result_file, "answer file")
    )
    return _engine(project, args).answer(args.choice, args.revision, payload)


def _run_renew(args: argparse.Namespace, project: Path) -> Any:
    if (args.note is None) != (args.until is None):
        raise UsageError("--note and --until go together: a right that ended is given again with an end, or with none")
    payload: Any = (
        {"quote": args.note, "expires_at": args.until}
        if args.note is not None else _read_input(project, args.result_file, "renewal file")
    )
    return _engine(project, args).renew(args.right, args.revision, payload)


def _run_continue(args: argparse.Namespace, project: Path) -> Any:
    return _engine(project, args).continue_run()


def _run_order(args: argparse.Namespace, project: Path) -> Any:
    return _engine(project, args).order_execute(_read_input(project, args.result_file, "order file"))


def _run_replan(args: argparse.Namespace, project: Path) -> Any:
    engine = _engine(project, args)
    if args.show:
        return engine.plan_now()
    if args.revision is None:
        raise UsageError("a change of the plan names the revision it was made for: --revision N")
    return engine.replan(args.revision, _read_input(project, args.result_file, "the change of the plan"))


def _run_archive(args: argparse.Namespace, project: Path) -> Any:
    engine = _engine(project, args)
    engine.archive(_read_input(project, args.result_file, "order file"), args.target, store_public=args.store_public)
    return engine.status()


def _human(result: Any) -> str:
    action = result.action
    who = result.actor if result.role is None else f"{result.actor}: {result.role}"
    waiting = result.state.get("waiting")
    if result.actor == actions.ACTOR_OWNER and isinstance(waiting, dict) and waiting["next_actor"] != "owner":
        who = waiting["acts_next"]  # checks that run, or a review on GitHub: the owner has nothing to do now
    lines = [result.text.rstrip("\n"), "", f"Next: {action['action']} ({who}) - {action['reason']}"]
    return "\n".join(lines)


def _error(exc: GvidantoError) -> dict[str, Any]:
    problems = getattr(exc, "problems", None) or []
    return {"ok": False, "error": {"code": exc.code, "message": exc.message, "problems": list(problems)}}


def _cmd_run(call: Callable[[argparse.Namespace, Path], Any]) -> Callable[[argparse.Namespace], int]:
    """A command of a run: one answer on standard output, also for a refusal."""

    def command(args: argparse.Namespace) -> int:
        from gvidanto import recoverylog

        name = args.command
        try:
            project = _project(args)
            result = call(args, project)
            recoverylog.command(project, name, result)
        except UsageError:
            raise
        except GvidantoError as exc:
            recoverylog.command(Path(args.repo), name, error=exc.code)
            if args.json:
                _write(_dump(_error(exc)))
            else:
                _complain(f"gvidanto: {exc.code}: {exc.message}\n")
                for problem in getattr(exc, "problems", None) or []:
                    _complain(f"  - {problem}\n")
            return EXIT_BLOCKED
        if isinstance(result, dict):
            _write(_dump(result))  # data somebody goes on with, the same with and without --json
        else:
            _write(_dump(result.to_dict()) if args.json else _human(result))
        return EXIT_OK

    return command


def _cmd_report(args: argparse.Namespace) -> int:
    from gvidanto import report
    from gvidanto.clock import is_time, utc_now

    if args.at is not None and not is_time(args.at):
        raise UsageError("--at: expected a UTC time such as 2030-01-31T18:00:00Z")
    try:
        records = _engine(_project(args), args).run_records(args.last, args.target)
    except GvidantoError as exc:
        if args.json:
            _write(_dump(_error(exc)))
        else:
            _complain(f"gvidanto: {exc.code}: {exc.message}\n")
        return EXIT_BLOCKED
    found = report.build(records, now=args.at or utc_now(), version=__version__)
    if args.share:
        summary = report.share(found)
        if args.json:
            _write(_dump(summary))
        else:
            _write("Shareable summary (printed here and sent nowhere; share it only if you choose to):\n" + _dump(summary))
        return EXIT_OK
    _write(_dump({"ok": True, "report": found, "text": report.render(found)}) if args.json else report.render(found))
    return EXIT_OK


def _cmd_history(args: argparse.Namespace) -> int:
    from gvidanto import history, zones
    from gvidanto.clock import utc_now

    try:
        engine = _engine(_project(args), args)
        records = engine.run_records(args.last or DEFAULT_HISTORY, args.target, args.run)
    except GvidantoError as exc:
        if args.json:
            _write(_dump(_error(exc)))
        else:
            _complain(f"gvidanto: {exc.code}: {exc.message}\n")
        return EXIT_BLOCKED
    if args.run is not None:
        found = history.detail(records[0], now=utc_now())
        text = history.detail_text(found, zones.resolve(found["report"].get("timezone")))
        _write(_dump({"ok": True, "run": found, "text": text}) if args.json else text)
        return EXIT_OK
    rows = history.overview(records, now=utc_now(), root=engine.root)
    text = history.overview_text(rows)
    _write(_dump({"ok": True, "runs": rows, "text": text}) if args.json else text)
    return EXIT_OK


def _cmd_hook(args: argparse.Namespace) -> int:
    """One event of a hook, from standard input. Always exit code 0: a hook never breaks a session."""
    try:
        from gvidanto import hooks

        stream = getattr(sys.stdin, "buffer", sys.stdin)
        data = stream.read(hooks.MAX_INPUT_BYTES + 1)
        if isinstance(data, str):
            data = data.encode("utf-8", "replace")
        done = hooks.handle(args.event, data)
        if args.json:
            _write(_dump(done))
    except BaseException:  # noqa: BLE001 - whatever happens, the session goes on
        pass
    return EXIT_OK


def _cmd_demo(args: argparse.Namespace) -> int:
    # Imported here: the demo pulls in the whole engine, which no other command of this table needs at import.
    from gvidanto import demo

    if args.handover:
        from gvidanto import handover

        if args.answers != "A":
            raise UsageError("the handover scenario has one fictional owner; leave out --answers")
        if not args.json:
            return EXIT_OK if handover.run(args.keep).ok else EXIT_BLOCKED
        found = handover.run(args.keep, out=io.StringIO())
        _write(_dump(found.to_dict()))
        return EXIT_OK if found.ok else EXIT_BLOCKED
    if not args.json:
        return EXIT_OK if demo.run(args.keep, answers=args.answers).ok else EXIT_BLOCKED
    result = demo.run(args.keep, answers=args.answers, out=io.StringIO())
    _write(_dump(result.to_dict()))
    return EXIT_OK if result.ok else EXIT_BLOCKED


def _cmd_package(args: argparse.Namespace) -> int:
    from gvidanto import package

    built = package.build(args.out)
    _write(_dump(built.to_dict()) if args.json else package.render(built))
    return EXIT_OK


def _cmd_acceptance(args: argparse.Namespace) -> int:
    from gvidanto import acceptance

    if not args.json:
        return EXIT_OK if acceptance.run(fast=args.fast, only=args.only).ok else EXIT_BLOCKED
    report = acceptance.run(fast=args.fast, only=args.only, out=io.StringIO())
    _write(_dump(report.to_dict()))
    return EXIT_OK if report.ok else EXIT_BLOCKED


def _cmd_fallback(args: argparse.Namespace) -> int:
    from gvidanto import fallback

    try:
        if args.command == "install-fallback":
            outcome = fallback.install(args.project)
        else:
            outcome = fallback.uninstall(args.project)
    except UsageError:
        raise
    except GvidantoError as exc:
        if args.json:
            _write(_dump(_error(exc)))
        else:
            _complain(f"gvidanto: {exc.code}: {exc.message}\n")
            for problem in getattr(exc, "problems", None) or []:
                _complain(f"  - {problem}\n")
        return EXIT_BLOCKED
    _write(_dump(outcome.to_dict()) if args.json else fallback.render(outcome))
    return EXIT_OK


def _cmd_observe(args: argparse.Namespace) -> int:
    from gvidanto import ghapi, ghrest, observe
    from gvidanto.gitio import Git

    project = _project(args)
    url = Git(str(project)).remote_url("origin")
    if url is None:
        raise ProjectError("the project has no origin remote")
    try:
        ref = ghapi.RepoRef.from_remote(url)
    except UsageError as error:
        raise ProjectError(f"the origin of the project is not a repository on GitHub: {error.message}") from None
    github = ghrest.RestGitHub(ref, ghapi.GhTransport(ref.host))
    found = observe.facts(github, args.pr)
    _write(_dump(found) if args.json else observe.render(found))
    return EXIT_BLOCKED if found["errors"] else EXIT_OK


def _cmd_version(args: argparse.Namespace) -> int:
    if not args.json:
        _write(f"gvidanto {__version__}")
        return EXIT_OK
    from gvidanto import state

    # What a person needs to tell two copies apart: the version, and the schema of the runs it can
    # continue. Whether a newer version exists is not known here, and nothing is said about it.
    text = (
        f"Gvidanto {__version__}. It reads and writes runs of state schema {state.SCHEMA} and brings runs of an "
        "earlier schema forward when it loads them; a run saved by a later version is refused."
    )
    _write(_dump({"ok": True, "version": __version__, "state_schema": state.SCHEMA, "text": text}))
    return EXIT_OK


_COMMANDS: dict[str, Callable[[argparse.Namespace], int]] = {
    "version": _cmd_version,
    "doctor": _cmd_doctor,
    "actions": _cmd_actions,
    "start": _cmd_run(_run_start),
    "step": _cmd_run(_run_step),
    "submit": _cmd_run(_run_submit),
    "status": _cmd_run(_run_status),
    "pause": _cmd_run(_run_pause),
    "limit": _cmd_run(_run_limit),
    "model-report": _cmd_run(_run_model_report),
    "resume": _cmd_run(_run_resume),
    "continue": _cmd_run(_run_continue),
    "answer": _cmd_run(_run_answer),
    "renew": _cmd_run(_run_renew),
    "order": _cmd_run(_run_order),
    "replan": _cmd_run(_run_replan),
    "archive": _cmd_run(_run_archive),
    "report": _cmd_report,
    "history": _cmd_history,
    "hook": _cmd_hook,
    "config": configcli.run,
    "demo": _cmd_demo,
    "package": _cmd_package,
    "acceptance": _cmd_acceptance,
    "observe": _cmd_observe,
    "install-fallback": _cmd_fallback,
    "uninstall-fallback": _cmd_fallback,
}


def _configure_streams() -> None:
    """Emit UTF-8 regardless of the console code page."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _refused(args: argparse.Namespace | None, code: str, message: str, text: str, problems: Sequence[str] = ()) -> int:
    """A refusal no command answered itself: one JSON object where JSON was asked for, else a line of text."""
    if getattr(args, "json", False):
        try:
            _write(_dump({"ok": False, "error": {"code": code, "message": message, "problems": list(problems)}}))
            sys.stdout.flush()
            return EXIT_BLOCKED
        except OSError:
            pass  # the answer goes to the disk that is full: standard error is what is left
    try:
        _complain(text)
    except OSError:
        pass
    return EXIT_BLOCKED


def main(argv: Sequence[str] | None = None) -> int:
    from gvidanto import locks
    from gvidanto.store import LocalStore

    _configure_streams()
    LocalStore.landed = None
    try:
        with proc.cancellable():
            code = _main(argv)
            for path in locks.kept():  # the work is done and stored: this is no failure of the command
                _complain(
                    f"gvidanto: note: the lock file {path.name} could not be removed, because another program has it open or it "
                    "is protected. What this command did and answered stands, do not repeat it. The next command removes "
                    "the file; if it says that it cannot, close the program that holds it.\n"
                )
            return code
    except KeyboardInterrupt as exc:
        # Every program the command had started is stopped by now (gvidanto.proc). What was stored stays
        # as it was: the next call reads it again, as after any interruption.
        number = getattr(exc, "number", 2)
        _complain("gvidanto: cancelled; the programs this command had started were stopped\n")
        return 128 + number


def _main(argv: Sequence[str] | None) -> int:
    parser = build_parser()
    given = list(argv) if argv is not None else sys.argv[1:]
    args: argparse.Namespace | None = None
    try:
        args = parser.parse_args(given)
        if args.command is None:
            parser.print_help()
            return EXIT_USAGE
        if getattr(args, "fix", False) and given[:2] != ["doctor", "--fix"]:
            # The skill pre-approves "doctor --repo ...": an option that writes must not hide behind that.
            raise UsageError("--fix comes right after the word doctor: doctor --fix [--repo PATH] ...")
        command = _COMMANDS.get(args.command)
        if command is None:
            raise UsageError(f"unknown command: {args.command}")
        code = command(args)
        try:
            sys.stdout.flush()
        except BrokenPipeError:
            raise
        except OSError as exc:
            # The answer itself went to a disk that is full; what is left of it is dropped.
            with contextlib.suppress(OSError, ValueError):
                os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            return _refused(None, "FILE_SYSTEM", "", f"gvidanto: FILE_SYSTEM: {exc.strerror}; the answer is not whole\n")
        return code
    except UsageError as exc:
        _complain(f"gvidanto: {exc.message}\n")
        return EXIT_USAGE
    except GvidantoError as exc:
        return _refused(args, exc.code, exc.message, f"gvidanto: {exc.code}: {exc.message}\n",
                        getattr(exc, "problems", None) or [])
    except BrokenPipeError:
        return EXIT_OK
    except OSError as exc:
        # A full or read-only disk, a missing right: a fault of the place the module writes to, not of the module.
        # What was stored before it stays; the path is not named, as it may hold a private name.
        from gvidanto import writing

        from gvidanto.store import LocalStore

        saved = LocalStore.landed
        done = "nothing more was done" if saved is None else (
            f"the run was saved at revision {saved[1]} before that, and only what comes after it is missing. Look at the "
            "status before you repeat anything")
        message = f"{exc.strerror or type(exc).__name__}; {done}{writing.advice(exc)}"
        return _refused(args, "FILE_SYSTEM", message, f"gvidanto: FILE_SYSTEM: {message}\n")
    except Exception as exc:  # noqa: BLE001 - last line of defence for a CLI
        _complain(f"gvidanto: internal error: {type(exc).__name__}: {exc}\n")
        return EXIT_INTERNAL
