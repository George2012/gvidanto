"""The single survey: questions of the Planner, rights, and the owner's answers.

Product decisions and rights are kept apart (R-SURVEY-2). The Planner
writes product questions; the questions about rights are written here, by
the module, so that their wording, their two options and their scope never
depend on a model. An answer changes the state only when the whole payload
is valid, a right is decided only by an explicit ``grant`` or ``refuse``,
and delegating technical decisions decides no right (R-SURVEY-3).
"""

from __future__ import annotations

import copy
import re
import shlex
from typing import Any, Iterable

from gvidanto.clock import is_time, reached, read_time, shifted
from gvidanto.errors import StateError, ValidationError
from gvidanto.state import MODES, PERMISSION_KINDS, grant_for
from gvidanto.textutil import looks_secret, redact, secret_excerpt, squeeze

GRANT = "grant"
REFUSE = "refuse"

#: Rights that only matter once phases are executed. A request for a plan
#: alone is never asked about them.
EXECUTION_KINDS = tuple(kind for kind in PERMISSION_KINDS if kind != "state_write")

#: How long an agreement to wake-ups lasts when the owner named no end (P8-AC2,
#: R-WAIT-8): a bound the owner did not have to think of, said in the question.
WAKEUP_AGREEMENT_DAYS = 7

DEFAULT_TIMEOUT = 600
MAX_TIMEOUT = 3600

#: Indentation of a command inside the text of the ``run_checks`` question.
COMMAND_INDENT = "    "

_QUESTION_ID = re.compile(r"^Q[1-9][0-9]{0,3}$")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
_LANGUAGE = re.compile(r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_DRIVE = re.compile(r"^[A-Za-z]:")

_SURVEY_REQUIRED = {"understanding", "questions"}
_SURVEY_OPTIONAL = {"facts", "risks", "permissions_needed", "proposed_checks"}
_QUESTION_REQUIRED = {"id", "text"}
_QUESTION_OPTIONAL = {"options", "recommended", "material", "reason"}
_OPTION_KEYS = {"id", "text", "consequence"}
_CHECK_REQUIRED = {"id", "title", "argv"}
_CHECK_OPTIONAL = {"cwd", "timeout"}
_ANSWER_REQUIRED = {"id", "quote"}
_ANSWER_OPTIONAL = {"choice", "text", "delegated", "expires_at"}

# Question, consequence of a grant, consequence of a refusal. ``{repo}`` and
# ``{branch}`` name what the right is for; ``{prefix}`` is the branch prefix
# of this run.
_RIGHTS: dict[str, tuple[str, str, str]] = {
    "state_write": (
        "Allow Gvidanto to store the plan, the decisions and the status of this run for {repo}, "
        "target branch {branch}?",
        "The run can be continued from the stored state in a new session.",
        "The state is kept only where it is already permitted; continuing elsewhere may be impossible.",
    ),
    "push": (
        "Allow Gvidanto to push its own phase branches ({prefix}...) to {repo}? "
        "The target branch {branch} is never pushed to.",
        "New branches named {prefix}<phase> appear in {repo}.",
        "Nothing is pushed; the work stops before a pull request.",
    ),
    "pull_request": (
        "Allow Gvidanto to open and update one pull request per phase in {repo} against {branch}?",
        "Pull requests from the phase branches into {branch} are created and updated in {repo}.",
        "No pull request is opened; the work stops after local verification.",
    ),
    "merge": (
        "Allow Gvidanto to merge a phase pull request into {branch} of {repo} once its review passed "
        "and the agreed checks succeeded?",
        "Reviewed changes reach {branch} of {repo} without a further question.",
        "Every pull request waits for you to merge it.",
    ),
    "comment": (
        "Allow Gvidanto to write a review summary as a comment in its own pull requests against {branch} "
        "in {repo}? This version writes no comment yet: the answer is recorded and changes nothing.",
        "Nothing yet: this version of Gvidanto writes no comment.",
        "No comment is written; the review stays in the records of the run.",
    ),
    "deploy": (
        "A push to {repo} or a merge into {branch} may start a deployment: the repository has environments or "
        "recorded deployments or publishes GitHub Pages, the plan names one, or those signs could not be read "
        "here and may exist. Allow pushes and merges that may deploy?",
        "A pushed or merged phase may be published from {repo}.",
        "The run stops before any push or merge that may deploy.",
    ),
    "paid": (
        "Allow actions for {repo} that may cost money, such as paid builds started by a push or a pull "
        "request against {branch}?",
        "Paid resources of {repo} may be used by this run.",
        "No action that may start a paid resource is taken; the run stops there.",
    ),
    "background": (
        "May a scheduled or background session continue this run for {repo}, target branch {branch}, while you "
        "are away? Gvidanto creates no schedule and cannot see one: you create it from "
        "templates/scheduled-task.md and disable it yourself.",
        "A wake-up may continue this run, and only this run, until the agreement ends: at the time you name, or "
        f"{WAKEUP_AGREEMENT_DAYS} days after your answer when you name none. To switch wake-ups off, disable the "
        "scheduled task you created; /gvidanto:pause keeps a wake-up from continuing the run at once.",
        "Manual operation: the run continues only when you start a session and run /gvidanto:resume. A wake-up "
        "continues nothing, so no scheduled task is needed.",
    ),
    "run_checks": (
        "Allow Gvidanto to run exactly these commands on this machine, in a clean copy of each phase "
        "commit of {repo} (target branch {branch})?",
        "These commands are run and their results are recorded as the verification of a phase.",
        "No check is run; the verification of a phase is recorded as absent.",
    ),
    "rewrite": (
        "When {branch} moves while a phase waits, may Gvidanto put the phase on top of it and replace its own "
        "published branch ({prefix}...) in {repo}? The branch is replaced only from exactly the commit Gvidanto read "
        "there, so a commit of somebody else is never overwritten.",
        "The commits of a branch named {prefix}<phase> may be replaced by rebased ones; {branch} and every other "
        "branch are never rewritten.",
        "No published branch is rewritten: when {branch} moved, the run stops and you bring the phase branch up to "
        "date yourself.",
    ),
}


#: What the question about wake-ups says about a Claude usage limit, by the policy of the run: added to
#: the question, to the consequence of a grant and to the consequence of a refusal. No second question
#: is asked, and no default is read as a permission: without the agreement nothing recovers by itself.
RECOVERY_AUTOMATIC = (
    "Within that agreement a wake-up also continues the run after a Claude usage limit, once the limit is over as "
    "recorded (automatic recovery: on by default for new runs; switch it off before a start with /gvidanto:config "
    "set recovery.auto off, or for one run with --recovery manual). It never uses paid usage credits and never "
    "uses a model outside the policy of this run.",
    "After a Claude usage limit, a wake-up within the agreement continues the run once the limit is over as "
    "recorded, a bounded number of times, never on paid usage credits and never on a model outside the policy "
    "of this run.",
    "This holds after a Claude usage limit as well: nothing recovers by itself, and you continue with "
    "/gvidanto:resume.",
)
RECOVERY_MANUAL = (
    "Recovery after a Claude usage limit is manual for this run: a wake-up never ends a limit, and you continue "
    "with /gvidanto:resume when it is over.",
    "A Claude usage limit is not ended by a wake-up in this run: recovery after a limit is manual, with "
    "/gvidanto:resume.",
    "After a Claude usage limit as well, you continue with /gvidanto:resume.",
)


def _recovery_text(state: dict[str, Any]) -> tuple[str, str, str]:
    policy = state.get("policy")
    automatic = isinstance(policy, dict) and policy["recovery"]["auto"] is True
    return RECOVERY_AUTOMATIC if automatic else RECOVERY_MANUAL


# -- small validators ---------------------------------------------------------


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _keys(problems: list[str], where: str, value: dict[str, Any], required: set[str], optional: set[str]) -> None:
    missing = sorted(required - set(value))
    unknown = sorted(str(key) for key in set(value) - required - optional)
    if missing:
        problems.append(f"{where}: missing {', '.join(missing)}")
    if unknown:
        problems.append(f"{where}: unknown {', '.join(unknown)}")


def text_list(value: Any, *, problems: list[str], where: str) -> list[str]:
    """A list of non-empty texts; anything else is reported in ``problems``."""
    if not isinstance(value, list):
        problems.append(f"{where}: expected a list of texts")
        return []
    found: list[str] = []
    for index, item in enumerate(value):
        if _is_text(item):
            found.append(item.strip())
        else:
            problems.append(f"{where}[{index}]: expected a non-empty text")
    return found


def kind_list(value: Any, *, problems: list[str], where: str) -> list[str]:
    """A list of known rights without repetitions, in the order given."""
    if not isinstance(value, list):
        problems.append(f"{where}: expected a list of rights")
        return []
    found: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or item not in PERMISSION_KINDS:
            problems.append(f"{where}[{index}]: unknown right {item!r}; known: {', '.join(PERMISSION_KINDS)}")
        elif item not in found:
            found.append(item)
    return found


def _argv_problem(argv: Any) -> str | None:
    if not isinstance(argv, list) or not argv:
        return "expected a command as a non-empty list of texts"
    if not all(isinstance(part, str) for part in argv):
        return "every part of a command is a text"
    if not argv[0].strip():
        return "the program name is empty"
    if any(_CONTROL.search(part) for part in argv):
        return "a command must not contain control characters"
    return None


def _cwd_problem(cwd: Any) -> str | None:
    if not isinstance(cwd, str) or not cwd.strip():
        return "expected a relative directory"
    if _CONTROL.search(cwd):
        return "a directory must not contain control characters"
    if cwd.startswith(("/", "\\")) or _DRIVE.match(cwd):
        return "the directory must be relative to the checkout"
    if ".." in re.split(r"[\\/]", cwd):
        return "the directory must not leave the checkout"
    return None


# -- what the Planner returns ---------------------------------------------------


def validate_questions(
    items: Any,
    *,
    problems: list[str],
    where: str,
    require_reason: bool = False,
    existing_ids: Iterable[str] = (),
    lines: bool = False,
) -> list[dict[str, Any]]:
    """Normalised product questions; every problem is added to ``problems``.

    ``lines``: a question may name a line of the supplied plan that begins a
    phase (``phase_line``); the module then shows the owner that reading.

    ``existing_ids`` are the identifiers already stored in the state: a new
    question must not reuse one, or an old answer would seem to answer it.
    """
    if not isinstance(items, list):
        problems.append(f"{where}: expected a list of questions")
        return []
    taken = set(existing_ids)
    seen: set[str] = set()
    found: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        place = f"{where}[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{place}: expected an object")
            continue
        before = len(problems)
        _keys(problems, place, item, _QUESTION_REQUIRED, _QUESTION_OPTIONAL | ({"phase_line"} if lines else set()))
        if lines and "phase_line" in item and (not _is_int(item["phase_line"]) or item["phase_line"] < 1):
            problems.append(f"{place}.phase_line: expected the number of a line of the supplied plan")
        identifier = item.get("id")
        if "id" in item:
            if not isinstance(identifier, str) or not _QUESTION_ID.match(identifier):
                problems.append(f"{place}.id: expected Q and a number, such as Q1")
            elif identifier in seen:
                problems.append(f"{place}.id: {identifier} is used twice")
            elif identifier in taken:
                problems.append(f"{place}.id: {identifier} is already a question of this run")
            else:
                seen.add(identifier)
        if "text" in item and not _is_text(item["text"]):
            problems.append(f"{place}.text: expected the text of the question")

        options: list[dict[str, str]] = []
        raw_options = item.get("options", [])
        readable = isinstance(raw_options, list)
        if not readable:
            problems.append(f"{place}.options: expected a list")
            raw_options = []
        elif len(raw_options) == 1:
            problems.append(f"{place}.options: one option is not a choice; give at least two or none")
        option_ids: list[str] = []
        for position, option in enumerate(raw_options):
            spot = f"{place}.options[{position}]"
            if not isinstance(option, dict) or set(option) != _OPTION_KEYS:
                problems.append(f"{spot}: expected exactly id, text and consequence")
                continue
            if not isinstance(option["id"], str) or not _NAME.match(option["id"]):
                problems.append(f"{spot}.id: expected a short name of letters, digits, dots, dashes or underscores")
            elif option["id"] in option_ids:
                problems.append(f"{spot}.id: {option['id']} is used twice")
            else:
                option_ids.append(option["id"])
            for key in ("text", "consequence"):
                if not _is_text(option[key]):
                    problems.append(f"{spot}.{key}: expected a non-empty text")
            if all(isinstance(option[key], str) for key in _OPTION_KEYS):
                options.append({key: option[key].strip() for key in ("id", "text", "consequence")})

        recommended = item.get("recommended")
        if readable and recommended is not None and (not isinstance(recommended, str) or recommended not in option_ids):
            problems.append(f"{place}.recommended: expected the id of one of the options, or null")
        material = item.get("material", True)
        if not isinstance(material, bool):
            problems.append(f"{place}.material: expected true or false")
        reason = item.get("reason")
        if reason is not None and not _is_text(reason):
            problems.append(f"{place}.reason: expected a non-empty text or null")
        elif require_reason and reason is None:
            problems.append(f"{place}.reason: a question of a new round says which gap, contradiction or risk needs it")

        if len(problems) == before:
            found.append(
                {
                    "id": identifier,
                    "text": item["text"].strip(),
                    "options": options,
                    "recommended": recommended,
                    "material": material,
                    "reason": reason.strip() if isinstance(reason, str) else None,
                    **({"phase_line": item["phase_line"]} if "phase_line" in item else {}),
                }
            )
    return found


def validate_checks(items: Any, *, problems: list[str], where: str) -> list[dict[str, Any]]:
    """Normalised check commands; every problem is added to ``problems``.

    A check is an argument vector, never a command line, and its directory
    stays inside the checkout it runs in.
    """
    if not isinstance(items, list):
        problems.append(f"{where}: expected a list of checks")
        return []
    seen: set[str] = set()
    found: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        place = f"{where}[{index}]"
        if not isinstance(item, dict):
            problems.append(f"{place}: expected an object")
            continue
        before = len(problems)
        _keys(problems, place, item, _CHECK_REQUIRED, _CHECK_OPTIONAL)
        identifier = item.get("id")
        if "id" in item:
            if not isinstance(identifier, str) or not _NAME.match(identifier):
                problems.append(f"{place}.id: expected a short name of letters, digits, dots, dashes or underscores")
            elif identifier in seen:
                problems.append(f"{place}.id: {identifier} is used twice")
            else:
                seen.add(identifier)
        if "title" in item and not _is_text(item["title"]):
            problems.append(f"{place}.title: expected a non-empty text")
        if "argv" in item:
            reason = _argv_problem(item["argv"])
            if reason is not None:
                problems.append(f"{place}.argv: {reason}")
        cwd = item.get("cwd", ".")
        reason = _cwd_problem(cwd)
        if reason is not None:
            problems.append(f"{place}.cwd: {reason}")
        timeout = item.get("timeout", DEFAULT_TIMEOUT)
        if not _is_int(timeout) or not 1 <= timeout <= MAX_TIMEOUT:
            problems.append(f"{place}.timeout: expected a whole number of seconds from 1 to {MAX_TIMEOUT}")
        if len(problems) == before:
            found.append(
                {
                    "id": identifier,
                    "title": item["title"].strip(),
                    "argv": list(item["argv"]),
                    "cwd": cwd.strip().replace("\\", "/"),
                    "timeout": timeout,
                }
            )
    return found


def validate_survey(obj: Any, *, mode: str, existing_ids: Iterable[str] = ()) -> dict[str, Any]:
    """A normalised copy of the Planner's survey result, or every problem at once."""
    if mode not in MODES:
        raise ValidationError(f"unknown input mode: {mode!r}")
    if not isinstance(obj, dict):
        raise ValidationError("the survey result is not a JSON object", problems=["survey: expected an object"])
    problems: list[str] = []
    _keys(problems, "survey", obj, _SURVEY_REQUIRED, _SURVEY_OPTIONAL)
    understanding = obj.get("understanding")
    if "understanding" in obj and not _is_text(understanding):
        problems.append("survey.understanding: say briefly how the goal was understood")
    facts = text_list(obj.get("facts", []), problems=problems, where="survey.facts")
    risks = text_list(obj.get("risks", []), problems=problems, where="survey.risks")
    questions: list[dict[str, Any]] = []
    if "questions" in obj:
        questions = validate_questions(
            obj["questions"], problems=problems, where="survey.questions", existing_ids=existing_ids
        )
        if mode == "GOAL" and obj["questions"] == []:
            problems.append(
                "survey.questions: a goal without stages needs at least one clarification question before planning"
            )
    kinds = kind_list(obj.get("permissions_needed", []), problems=problems, where="survey.permissions_needed")
    checks = validate_checks(obj.get("proposed_checks", []), problems=problems, where="survey.proposed_checks")
    if problems:
        raise ValidationError("the survey result is not valid", problems=problems)
    return {
        "understanding": understanding.strip(),
        "facts": facts,
        "risks": risks,
        "questions": questions,
        "permissions_needed": kinds,
        "proposed_checks": checks,
    }


# -- questions as they are stored -------------------------------------------------


def new_questions(items: list[dict[str, Any]], *, round: int) -> list[dict[str, Any]]:
    """Stored form of validated product questions: open, without an answer."""
    return [
        {
            "id": item["id"],
            "kind": "product",
            "permission": None,
            "text": item["text"],
            "options": copy.deepcopy(item["options"]),
            "recommended": item["recommended"],
            "material": item["material"],
            "round": round,
            "reason": item["reason"],
            "status": "open",
            "answer": None,
        }
        for item in items
    ]


def command_vectors(checks: Any) -> list[list[str]]:
    """Distinct argument vectors of ``checks``, in the order given.

    Each item is an argument vector or a check object with ``argv``.
    """
    if checks is None:
        return []
    if not isinstance(checks, (list, tuple)):
        raise ValidationError("the checks are not a list of commands")
    found: list[list[str]] = []
    for index, item in enumerate(checks):
        argv = item.get("argv") if isinstance(item, dict) else item
        argv = list(argv) if isinstance(argv, tuple) else argv
        reason = _argv_problem(argv)
        if reason is not None:
            raise ValidationError(f"checks[{index}]: {reason}")
        if argv not in found:
            found.append(list(argv))
    return found


def listed_commands(question: dict[str, Any]) -> list[list[str]]:
    """The commands a ``run_checks`` question showed to the owner.

    The text of the question is the record of what was asked, so the
    commands an answer agrees to are read from it and from nowhere else.
    """
    found: list[list[str]] = []
    for line in question["text"].split("\n"):
        if line.startswith(COMMAND_INDENT) and line.strip():
            found.append(shlex.split(line[len(COMMAND_INDENT):]))
    return found


def _repo_name(state: dict[str, Any]) -> str:
    # One line always: a name must not be able to add a line to a question.
    return squeeze(state["repo"]["slug"] or "") or "the local repository of this project"


def _question_id(state: dict[str, Any], kind: str) -> str:
    """``G-<kind>``, or ``G-<kind>-<n>`` when the right is asked about again."""
    taken = {item["id"] for item in state["questions"]}
    identifier = f"G-{kind}"
    number = 1
    while identifier in taken:
        number += 1
        identifier = f"G-{kind}-{number}"
    return identifier


def grant_expiry(kind: str, granted: bool, named: str | None, now: str) -> str | None:
    """When a decision about a right ends: the time the owner named, and a bound for wake-ups without one.

    A refusal never ends. An agreement to wake-ups (``background``) that
    names no end lasts ``WAKEUP_AGREEMENT_DAYS``: an open-ended one would
    outlive the owner's attention to the schedule behind it.
    """
    if not granted:
        return None
    if named is None and kind == "background":
        return shifted(now, WAKEUP_AGREEMENT_DAYS * 24 * 3600)
    return named


def permission_questions(
    state: dict[str, Any],
    kinds: Iterable[str],
    checks: Any,
    *,
    execution_ordered: bool = False,
    round: int | None = None,
) -> list[dict[str, Any]]:
    """The module's own questions about rights, ready to be stored.

    Nothing is asked twice: a right with an open question or with a decision
    is left out. ``run_checks`` is the exception that follows the commands:
    it is asked about the commands of ``checks`` that are not agreed yet,
    unless the owner refused to run checks. While the request is for a plan
    only (and ``execution_ordered`` is false), rights of execution are not
    asked about at all (R-SURVEY-2).
    """
    wanted = list(kinds)
    for kind in wanted:
        if kind not in PERMISSION_KINDS:
            raise ValidationError(f"unknown right: {kind!r}")
    vectors = command_vectors(checks)
    plan_only = bool(state["request"]["plan_only"]) and not execution_ordered
    asked = {
        item["permission"] for item in state["questions"] if item["kind"] == "permission" and item["status"] == "open"
    }
    number = state["counters"]["survey_rounds"] if round is None else round
    names = {
        "repo": _repo_name(state),
        "branch": squeeze(state["repo"]["target"]),
        "prefix": f"gvidanto/{state['project_id']}/",
    }
    found: list[dict[str, Any]] = []
    for kind in PERMISSION_KINDS:
        if kind not in wanted or kind in asked:
            continue
        if plan_only and kind in EXECUTION_KINDS:
            continue
        decision = grant_for(state, kind)
        question, granted, refused = (part.format(**names) for part in _RIGHTS[kind])
        if kind == "background":
            question, granted, refused = (
                f"{text} {more}" for text, more in zip((question, granted, refused), _recovery_text(state))
            )
        if kind == "run_checks":
            pending = [vector for vector in vectors if vector not in state["agreed_checks"]]
            if not pending or (decision is not None and decision["decision"] == "refused"):
                continue
            question = "\n".join([question, *[COMMAND_INDENT + shlex.join(vector) for vector in pending]])
        elif decision is not None:
            continue
        found.append(
            {
                "id": _question_id(state, kind),
                "kind": "permission",
                "permission": kind,
                "text": question,
                "options": [
                    {"id": GRANT, "text": "Allow", "consequence": granted},
                    {"id": REFUSE, "text": "Do not allow", "consequence": refused},
                ],
                "recommended": None,
                "material": True,
                "round": number,
                "reason": None,
                "status": "open",
                "answer": None,
            }
        )
    return found


# -- the owner's answers ------------------------------------------------------------


def apply_answers(
    state: dict[str, Any],
    payload: Any,
    *,
    now: str,
    checks: Any = None,
) -> list[dict[str, Any]]:
    """Record the owner's answers in ``state`` and return the new grants.

    The whole payload is validated before anything changes: one invalid
    answer leaves the state exactly as it was. A question about a right is
    decided only by the choice ``grant`` or ``refuse``; it is never decided
    by a delegation or by free text. With ``run_checks`` granted, the agreed
    commands are those the question listed; ``checks``, when given, selects
    among them and may not name any other command.
    """
    if not is_time(now):
        raise StateError(f"not a time: {now!r}")
    if not isinstance(payload, dict):
        raise ValidationError("the answers are not a JSON object", problems=["answers: expected an object"])
    problems: list[str] = []
    _keys(problems, "payload", payload, {"answers"}, {"language"})
    language = payload.get("language")
    if language is not None and (not isinstance(language, str) or len(language) > 35 or not _LANGUAGE.match(language)):
        problems.append("payload.language: expected a language tag such as en or pt-BR, or null")
    answers = payload.get("answers")
    if "answers" in payload and (not isinstance(answers, list) or not answers):
        problems.append("payload.answers: expected at least one answer; silence answers nothing")
    selected = command_vectors(checks) if checks is not None else None

    questions = {item["id"]: item for item in state["questions"]}
    resolved: list[tuple[dict[str, Any], dict[str, Any]]] = []
    grants: list[dict[str, Any]] = []
    agreed: list[list[str]] = []
    seen: set[str] = set()
    for index, answer in enumerate(answers if isinstance(answers, list) else []):
        place = f"payload.answers[{index}]"
        if not isinstance(answer, dict):
            problems.append(f"{place}: expected an object")
            continue
        before = len(problems)
        _keys(problems, place, answer, _ANSWER_REQUIRED, _ANSWER_OPTIONAL)
        identifier = answer.get("id")
        question = questions.get(identifier) if isinstance(identifier, str) else None
        if "id" in answer:
            if question is None:
                problems.append(f"{place}.id: {identifier!r} is not a question of this run")
            elif identifier in seen:
                problems.append(f"{place}.id: {identifier} is answered twice")
            elif question["status"] != "open":
                problems.append(f"{place}.id: {identifier} is already resolved")
            if isinstance(identifier, str):
                seen.add(identifier)
        quote = answer.get("quote")
        if "quote" in answer and not _is_text(quote):
            problems.append(f"{place}.quote: the owner's own words are required")
        choice = answer.get("choice")
        if choice is not None and not isinstance(choice, str):
            problems.append(f"{place}.choice: expected the id of an option or null")
            choice = None
        text = answer.get("text")
        if text is not None and not isinstance(text, str):
            problems.append(f"{place}.text: expected a text or null")
            text = None
        text = text.strip() if isinstance(text, str) and text.strip() else None
        delegated = answer.get("delegated", False)
        if not isinstance(delegated, bool):
            problems.append(f"{place}.delegated: expected true or false")
        expires = answer.get("expires_at")
        if expires is not None:
            try:
                expires = read_time(expires)
            except ValueError as error:
                problems.append(f"{place}.expires_at: expected a time such as 2030-01-01T00:00:00Z, or null: {error}")
                continue
            if reached(expires, now):
                problems.append(f"{place}.expires_at: the time has already passed")
            elif question is not None and (question["kind"] != "permission" or choice != GRANT):
                problems.append(f"{place}.expires_at: only a granted right can expire")
        if question is None or len(problems) != before:
            continue

        option_ids = [option["id"] for option in question["options"]]
        if question["kind"] == "permission":
            kind = question["permission"]
            if delegated:
                problems.append(
                    f"{place}: delegating technical decisions grants no right; "
                    f"{identifier} is decided only by the choice {GRANT} or {REFUSE}"
                )
            elif choice is None:
                problems.append(
                    f"{place}: a right is never decided by free text; "
                    f"{identifier} needs the choice {GRANT} or {REFUSE}"
                )
            elif choice not in (GRANT, REFUSE) or choice not in option_ids:
                problems.append(f"{place}.choice: {identifier} is decided only by {GRANT} or {REFUSE}")
            else:
                if kind == "run_checks" and choice == GRANT:
                    listed = listed_commands(question)
                    for vector in selected if selected is not None else listed:
                        if vector not in listed:
                            problems.append(
                                f"{place}: the command {shlex.join(vector)} was not shown in {identifier}, "
                                "so the owner did not agree to it"
                            )
                        elif vector not in agreed:
                            agreed.append(vector)
                grants.append(
                    {
                        "kind": kind,
                        "decision": "granted" if choice == GRANT else "refused",
                        "scope": {
                            "project_id": state["project_id"],
                            "repo": state["repo"]["slug"],
                            "branch": state["repo"]["target"],
                        },
                        "question_id": identifier,
                        "quote": redact(quote.strip()),
                        "at": now,
                        "expires_at": grant_expiry(kind, choice == GRANT, expires, now),
                    }
                )
        else:
            if delegated and choice is not None:
                problems.append(f"{place}: an answer is either a choice or a delegation, not both")
            elif choice is not None and choice not in option_ids:
                expected = ", ".join(option_ids) if option_ids else "no options: answer in words"
                problems.append(f"{place}.choice: {choice!r} is not an option of {identifier} ({expected})")
            elif choice is None and text is None and not delegated:
                problems.append(f"{place}: an empty answer; give a choice, a text or a delegation")
        for name, value in (("text", text), ("quote", quote)):
            if isinstance(value, str) and looks_secret(value):
                problems.append(
                    f"{place}.{name}: looks like it holds a credential ({secret_excerpt(value)}); an answer is "
                    "stored as it is given, so give it without the value"
                )
        if len(problems) == before:
            resolved.append(
                (
                    question,
                    {
                        "choice": choice,
                        "text": redact(text) if text is not None else None,
                        "delegated": delegated,
                        "quote": redact(quote.strip()),
                        "at": now,
                    },
                )
            )
    if problems:
        raise ValidationError("the answers are not valid; nothing was recorded", problems=problems)

    # Everything is valid: from here on nothing can fail half-way.
    for question, record in resolved:
        question["status"] = "resolved"
        question["answer"] = record
    state["grants"].extend(grants)
    for vector in agreed:
        if vector not in state["agreed_checks"]:
            state["agreed_checks"].append(list(vector))
    if language is not None:
        state["language"] = language
    return copy.deepcopy(grants)
