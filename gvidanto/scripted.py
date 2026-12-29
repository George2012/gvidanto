"""Scripted stand-ins for the roles of a run.

The offline demo and its tests need a Planner, an owner, an Implementer and
a Reviewer that answer the same way every time and start no agent. The
functions here play these roles for ONE fictional project, "reports", after
the worked example of the specification (section 6.4).

They are stand-ins. A run that uses them shows how the control module
behaves; it shows nothing about an agent. Whatever they produce passes
through the same validation as the result of an agent, and the Reviewer
here reads its snapshot as a real Reviewer would: files only, no command.
"""

from __future__ import annotations

import ast
import copy
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from gvidanto.errors import UsageError

#: Marks every output that comes from these stand-ins.
LABEL = "scripted"

#: The request of the demo run, in the words of the fictional owner.
REQUEST = "Add report export (offline demo with scripted roles)"

EXPORT_FILE = "reports/export.py"
TEST_FILE = "tests/test_export.py"
#: The second phase: the report screen offers the exported file.
DOWNLOAD_FILE = "reports/download.py"
DOWNLOAD_TEST_FILE = "tests/test_download.py"

_SCREEN = '''"""The report screen: rows and their filter (fictional example project)."""


def filtered(rows, owner=None):
    """The rows of the screen that match the filter."""
    return [row for row in rows if owner is None or row["owner"] == owner]
'''

_SCREEN_TEST = '''import unittest

from reports import screen


class ScreenTest(unittest.TestCase):
    def test_the_filter_keeps_the_rows_of_one_owner(self):
        rows = [{"owner": "ada"}, {"owner": "bob"}]
        self.assertEqual(screen.filtered(rows, owner="ada"), [{"owner": "ada"}])
'''

#: The fictional project before the run: a report screen without an export.
BASE_FILES: dict[str, str] = {
    "README.md": "# Example reports\n\nA fictional project for the offline demo of Gvidanto.\n",
    "reports/__init__.py": '"""Fictional example project: reports."""\n',
    "reports/screen.py": _SCREEN,
    "tests/test_screen.py": _SCREEN_TEST,
}

#: The four questions of the worked example, asked together.
QUESTIONS: tuple[dict[str, Any], ...] = (
    {
        "id": "Q1",
        "text": "Who needs the export?",
        "options": [
            {
                "id": "everyone",
                "text": "Everyone who can already view the report",
                "consequence": "Each user exports the rows they may see.",
            },
            {"id": "admins", "text": "Administrators only", "consequence": "Any other user is refused."},
        ],
        "recommended": "everyone",
        "material": True,
    },
    {
        "id": "Q2",
        "text": "Which rows are exported?",
        "options": [
            {
                "id": "all_pages",
                "text": "All rows that match the current filters, including other pages",
                "consequence": "A large report gives a large file.",
            },
            {
                "id": "current_page",
                "text": "Only the open page",
                "consequence": "A file never holds more than one page.",
            },
        ],
        "recommended": "all_pages",
        "material": True,
    },
    {
        "id": "Q3",
        "text": "Which format: CSV, XLSX or both?",
        "options": [
            {"id": "csv", "text": "CSV", "consequence": "Simple for integrations."},
            {"id": "xlsx", "text": "XLSX", "consequence": "Keeps formatting and needs a library."},
            {"id": "both", "text": "Both", "consequence": "Two formats to build and to test."},
        ],
        "recommended": "csv",
        "material": True,
    },
    {
        "id": "Q4",
        "text": "What happens when there is no data?",
        "options": [
            {
                "id": "header",
                "text": "A file with the header row",
                "consequence": "An integration always gets a file.",
            },
            {
                "id": "message",
                "text": "A message and no file",
                "consequence": "Nobody downloads an empty file.",
            },
        ],
        "recommended": "header",
        "material": True,
    },
)

#: Two owners who answer differently: question -> (choice, their words).
ANSWER_SETS: dict[str, dict[str, tuple[str, str]]] = {
    "A": {
        "Q1": ("everyone", "Everyone with access to the report."),
        "Q2": ("all_pages", "All pages by filter."),
        "Q3": ("csv", "CSV only."),
        "Q4": ("header", "Keep the headers when the result is empty."),
    },
    "B": {
        "Q1": ("admins", "Administrators only."),
        "Q2": ("current_page", "Only the page that is open."),
        "Q3": ("csv", "CSV only."),
        "Q4": ("message", "Show a message, do not make a file."),
    },
}


@dataclass(frozen=True)
class Rule:
    """What one answer means for the first phase."""

    criterion: str
    text: str
    #: The test of the fictional project that shows the criterion.
    test: str


#: (question, choice) -> the criterion of phase P1 that follows from it.
RULES: dict[tuple[str, str], Rule] = {
    ("Q1", "everyone"): Rule(
        "P1-AC1",
        "Every user who may view the report may export it; rows of other users are left out.",
        "test_rows_of_other_users_are_left_out",
    ),
    ("Q1", "admins"): Rule(
        "P1-AC1",
        "Only an administrator may export; any other user is refused.",
        "test_only_an_administrator_may_export",
    ),
    ("Q2", "all_pages"): Rule(
        "P1-AC2",
        "The export holds all rows that match the filters, across all pages.",
        "test_all_pages_are_exported",
    ),
    ("Q2", "current_page"): Rule(
        "P1-AC2",
        "The export holds only the rows of the open page.",
        "test_only_the_open_page_is_exported",
    ),
    ("Q3", "csv"): Rule(
        "P1-AC3",
        "The export is CSV text that starts with one header row.",
        "test_the_file_starts_with_one_header_row",
    ),
    ("Q4", "header"): Rule(
        "P1-AC4",
        "An empty result gives a file that holds only the header row.",
        "test_empty_result_keeps_header",
    ),
    ("Q4", "message"): Rule(
        "P1-AC4",
        "An empty result gives no file: the export answers 'No data to export'.",
        "test_empty_result_gives_message",
    ),
}

_ORDER = ("Q1", "Q2", "Q3", "Q4")
_TOPIC = {"Q1": "who may export", "Q2": "which rows", "Q3": "the format", "Q4": "an empty result"}
#: The question whose criterion the first pass of the Implementer misses.
EMPTY_QUESTION = "Q4"


def check(python: str | None = None) -> dict[str, Any]:
    """The one check of the fictional project: its unit tests."""
    return {
        "id": "unit",
        "title": "Unit tests",
        "argv": [python or sys.executable, "-m", "unittest", "discover", "-s", "tests"],
    }


# -- the Planner --------------------------------------------------------------------


def survey(inputs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Result of SURVEY: everything that can be asked in advance, in one round."""
    return {
        "understanding": "The report screen gets an export of the rows it shows.",
        "questions": copy.deepcopy(list(QUESTIONS)),
        "facts": ["reports/screen.py holds the rows and their filter", "there is no export yet"],
        "risks": ["an export can show rows a user may not see"],
        "permissions_needed": ["push", "pull_request", "merge"],
        "proposed_checks": [check()],
    }


def _chosen(answers: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    given = {str(item.get("id")): item.get("choice") for item in answers}
    chosen: dict[str, str] = {}
    for question in _ORDER:
        choice = given.get(question)
        if not isinstance(choice, str) or (question, choice) not in RULES:
            raise UsageError(
                f"the scripted Planner has no plan for the answer {choice!r} to {question}; "
                "it knows the answer sets A and B"
            )
        chosen[question] = choice
    return chosen


def download_criteria(chosen: Mapping[str, str]) -> list[dict[str, Any]]:
    """The criteria of phase P2, which follow from the answers to Q1 and Q2."""
    rows = "all pages" if chosen["Q2"] == "all_pages" else "the open page"
    refused = "a user who is not an administrator" if chosen["Q1"] == "admins" else "a user without access"
    return [
        {"id": "P2-AC1", "text": f"The downloaded file equals the expected data of {rows}."},
        {"id": "P2-AC2", "text": f"The download refuses {refused}."},
    ]


def plan(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Result of PLAN: two phases whose criteria follow from the answers."""
    chosen = _chosen(inputs.get("answers", []))
    rules = [RULES[(question, chosen[question])] for question in _ORDER]
    return {
        "goal": "The report can be exported as a CSV file.",
        "assumptions": [],
        "phases": [
            {
                "id": "P1",
                "title": "CSV generation",
                "result": f"{EXPORT_FILE} builds the CSV text of a report honouring rights, filters and pages",
                "boundaries": f"only {EXPORT_FILE} and its tests",
                "criteria": [{"id": rule.criterion, "text": rule.text} for rule in rules],
                "checks": [check()],
                "permissions": ["push", "pull_request", "merge"],
            },
            {
                "id": "P2",
                "title": "Download from the report screen",
                "result": "the report screen offers the exported file",
                "boundaries": "only the screen and its tests",
                "depends_on": ["P1"],
                "criteria": download_criteria(chosen),
                "checks": [check()],
                "permissions": ["push", "pull_request", "merge"],
            },
        ],
        "coverage": [
            {"requirement": f"{question}: {_TOPIC[question]}", "phase": "P1", "criteria": [rule.criterion]}
            for question, rule in zip(_ORDER, rules)
        ],
    }


def plan_review(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """Result of PLAN_REVIEW: the map of the requirements of a plan this script wrote.

    It reads the plan like a Reviewer: a requirement no coverage entry, no
    phase and no criterion names is a gap.
    """
    phases = inputs["plan"]["phases"]
    named = inputs["plan"].get("coverage", [])
    rows: list[dict[str, Any]] = []
    gaps: list[dict[str, str]] = []

    def row(requirement: str, source: str, phase: Mapping[str, Any] | None, criteria: list[str]) -> None:
        rows.append({
            "requirement": requirement, "source": source, "status": "covered" if phase else "gap",
            "phase": phase["id"] if phase else None, "criteria": criteria,
            "checks": [check["id"] for check in phase["checks"]] if phase else [], "note": None,
        })
        if phase is None:
            gaps.append({"id": f"G{len(gaps) + 1}", "requirement": requirement, "problem": "nothing covers this",
                         "correction": "map it to a criterion"})

    for item in inputs.get("requirements", []):
        entry = next((found for found in named if found["requirement"].startswith(f"{item['id']}:")), None)
        phase, criteria = None, []
        if entry is not None:
            phase, criteria = next(found for found in phases if found["id"] == entry["phase"]), list(entry["criteria"])
        else:
            for found in phases:
                proofs = [entry["id"] for entry in found["criteria"] if entry["text"] == item["text"]]
                if found["id"] == item["id"] or proofs:
                    phase, criteria = found, proofs or [entry["id"] for entry in found["criteria"]]
                    break
        if phase is None and item.get("kind"):
            # A section read as text: this script wrote no plan with work in one.
            rows.append({"requirement": f"{item['id']}: {item['text']}", "source": item["source"], "status": "none",
                         "phase": None, "criteria": [], "checks": [],
                         "note": "it asks for nothing of its own" + (f": (1) to ({item['parts']})" if "parts" in item else "")})
            continue
        row(f"{item['id']}: {item['text']}", item["source"], phase, criteria)
    for phase in phases:
        row(phase["title"], "request", phase, [item["id"] for item in phase["criteria"]])
    return {"project_id": inputs["project_id"], "plan_version": inputs["plan_version"],
            "verdict": "GAPS" if gaps else "PASS", "coverage": rows, "gaps": gaps}


# -- the owner -----------------------------------------------------------------------


def owner_answers(questions: Sequence[Mapping[str, Any]], answers: str = "A") -> dict[str, Any]:
    """Result of ASK_OWNER: the fictional owner answers every open question.

    A right is granted in so many words, for the sandbox only.
    """
    if answers not in ANSWER_SETS:
        raise UsageError(f"unknown answer set {answers!r}: expected A or B")
    chosen = ANSWER_SETS[answers]
    given: list[dict[str, Any]] = []
    for question in questions:
        identifier = str(question.get("id"))
        if question.get("kind") == "permission":
            right = question.get("permission")
            if right == "background":
                # The demonstration runs in one go: its owner chooses manual operation (D-098).
                words = "No scheduled session: I continue this sandbox run myself."
                given.append({"id": identifier, "choice": "refuse", "quote": words})
                continue
            given.append({"id": identifier, "choice": "grant", "quote": f"Yes, {right} is allowed in this sandbox."})
        elif identifier in chosen:
            choice, words = chosen[identifier]
            given.append({"id": identifier, "choice": choice, "quote": words})
        else:
            raise UsageError(f"the scripted owner has no answer to the question {identifier}")
    return {"answers": given}


# -- the Implementer -----------------------------------------------------------------


def choices_of(criteria: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """The answers a phase was planned for, read back from its criteria."""
    by_text = {rule.text: key for key, rule in RULES.items()}
    chosen: dict[str, str] = {}
    for criterion in criteria:
        key = by_text.get(str(criterion.get("text")))
        if key is not None:
            chosen[key[0]] = key[1]
    missing = [question for question in _ORDER if question not in chosen]
    if missing:
        raise UsageError(
            "the scripted roles only know the phases of the scripted plan; no criterion for "
            + ", ".join(missing)
        )
    return chosen


def download_choices(criteria: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """The answers phase P2 was planned for, read back from its criteria."""
    texts = [str(item.get("text")) for item in criteria]
    for who in ("everyone", "admins"):
        for rows in ("all_pages", "current_page"):
            chosen = {"Q1": who, "Q2": rows}
            if [item["text"] for item in download_criteria(chosen)] == texts:
                return chosen
    raise UsageError("the scripted roles only know the phases of the scripted plan; these criteria are not P2's")


def phase_of(criteria: Sequence[Mapping[str, Any]]) -> str:
    """P1 or P2: the phase of the scripted plan these criteria belong to."""
    ids = {str(item.get("id", "")).split("-", 1)[0] for item in criteria}
    if ids == {"P2"}:
        download_choices(criteria)
        return "P2"
    choices_of(criteria)
    return "P1"


_HEAD = '''"""CSV export of a report (fictional example project)."""

import csv
import io

COLUMNS = ("id", "owner", "amount")
PAGE_SIZE = 2
NO_DATA = "No data to export"


class NoData(Exception):
    """There is nothing to export."""
'''

_ROWS_FOR = {
    "everyone": '''

def rows_for(user, rows):
    """The rows a user may export: their own, an administrator all of them."""
    if user.get("admin"):
        return list(rows)
    return [row for row in rows if row["owner"] == user["name"]]
''',
    "admins": '''

def rows_for(user, rows):
    """Only an administrator may export."""
    if not user.get("admin"):
        raise PermissionError("only an administrator may export")
    return list(rows)
''',
}

_SELECT = {
    "all_pages": '''

def select(rows, page):
    """All rows that match, whatever page is open."""
    return list(rows)
''',
    "current_page": '''

def select(rows, page):
    """Only the rows of the open page."""
    start = (page - 1) * PAGE_SIZE
    return list(rows)[start:start + PAGE_SIZE]
''',
}

#: What ``to_csv`` does without rows. ``None`` is the first pass: its defect.
_EMPTY = {
    None: '    if not rows:\n        return ""\n',
    "header": "",
    "message": "    if not rows:\n        raise NoData(NO_DATA)\n",
}

_TO_CSV = '''

def to_csv(rows, columns=COLUMNS):
    """CSV text: one header row, then one line for each row."""
    rows = list(rows)
{empty}    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([row[name] for name in columns])
    return out.getvalue()


def export(user, rows, page=1, columns=COLUMNS):
    """What the user downloads from the report screen."""
    return to_csv(select(rows_for(user, rows), page), columns)
'''

_TEST_HEAD = '''import unittest

from reports import export

ROWS = [
    {"id": 1, "owner": "ada", "amount": 10},
    {"id": 2, "owner": "bob", "amount": 20},
    {"id": 3, "owner": "ada", "amount": 30},
    {"id": 4, "owner": "ada", "amount": 40},
]
ADA = {"name": "ada", "admin": False}
ROOT = {"name": "root", "admin": True}


class ExportTest(unittest.TestCase):
'''

_TESTS = {
    "test_the_file_starts_with_one_header_row": '''    def test_the_file_starts_with_one_header_row(self):
        text = export.export(ROOT, ROWS)
        self.assertEqual(text.splitlines()[0], "id,owner,amount")
        self.assertEqual(text.count("id,owner,amount"), 1)
''',
    "test_rows_of_other_users_are_left_out": '''    def test_rows_of_other_users_are_left_out(self):
        self.assertEqual(export.export(ADA, ROWS), "id,owner,amount\\n1,ada,10\\n3,ada,30\\n4,ada,40\\n")
''',
    "test_only_an_administrator_may_export": '''    def test_only_an_administrator_may_export(self):
        with self.assertRaises(PermissionError):
            export.export(ADA, ROWS)
''',
    "test_all_pages_are_exported": '''    def test_all_pages_are_exported(self):
        self.assertEqual(len(export.export(ROOT, ROWS, page=2).splitlines()), 5)
''',
    "test_only_the_open_page_is_exported": '''    def test_only_the_open_page_is_exported(self):
        self.assertEqual(export.export(ROOT, ROWS, page=2), "id,owner,amount\\n3,ada,30\\n4,ada,40\\n")
''',
    "test_empty_result_keeps_header": '''    def test_empty_result_keeps_header(self):
        self.assertEqual(export.to_csv([]), "id,owner,amount\\n")
''',
    "test_empty_result_gives_message": '''    def test_empty_result_gives_message(self):
        with self.assertRaises(export.NoData) as caught:
            export.to_csv([])
        self.assertEqual(str(caught.exception), "No data to export")
''',
}


def export_source(chosen: Mapping[str, str], *, fixed: bool) -> str:
    """The export module. The first pass (``fixed`` false) forgets the empty result."""
    empty = _EMPTY[chosen[EMPTY_QUESTION] if fixed else None]
    return _HEAD + _ROWS_FOR[chosen["Q1"]] + _SELECT[chosen["Q2"]] + _TO_CSV.replace("{empty}", empty)


def test_source(chosen: Mapping[str, str], *, fixed: bool) -> str:
    """The tests of the export. The first pass has no test without rows."""
    names = [RULES[(question, chosen[question])].test for question in _ORDER]
    if not fixed:
        names.remove(RULES[(EMPTY_QUESTION, chosen[EMPTY_QUESTION])].test)
    return _TEST_HEAD + "\n".join(_TESTS[name] for name in names)


def regression_test(criteria: Sequence[Mapping[str, Any]]) -> str:
    """Name of the test that the fix pass adds."""
    chosen = choices_of(criteria)
    return RULES[(EMPTY_QUESTION, chosen[EMPTY_QUESTION])].test


_DOWNLOAD = '''"""The download of the report screen (fictional example project)."""

from reports import export, screen

FILENAME = "report.csv"


def download(user, rows, owner=None, page=1):
    """What the screen offers: the name of the file and its bytes."""
    if user is None:
        raise PermissionError("no access to the report")
    shown = screen.filtered(rows, owner=owner)
    return FILENAME, export.export(user, shown, page=page).encode("utf-8")
'''

#: The rows of the tests of the second phase; the same as those of the export.
_ROWS = (
    {"id": 1, "owner": "ada", "amount": 10},
    {"id": 2, "owner": "bob", "amount": 20},
    {"id": 3, "owner": "ada", "amount": 30},
    {"id": 4, "owner": "ada", "amount": 40},
)
DOWNLOAD_TESTS = ("test_the_file_equals_the_expected_data", "test_the_download_refuses_a_user")


def expected_download(chosen: Mapping[str, str]) -> bytes:
    """The bytes the screen must offer for page 2, worked out here and written into the test as a literal."""
    rows = [row for row in _ROWS if chosen["Q1"] == "admins" or row["owner"] == "ada"]
    if chosen["Q2"] == "current_page":
        rows = rows[2:4]
    lines = ["id,owner,amount"] + [f"{row['id']},{row['owner']},{row['amount']}" for row in rows]
    return ("\n".join(lines) + "\n").encode("utf-8")


def download_test_source(chosen: Mapping[str, str]) -> str:
    """The tests of the download, with the expected bytes written out."""
    user = "ROOT" if chosen["Q1"] == "admins" else "ADA"
    refused = "ADA" if chosen["Q1"] == "admins" else "None"
    return (
        _TEST_HEAD.replace("from reports import export", "from reports import download")
        .replace("class ExportTest", "class DownloadTest")
        + f'''    def {DOWNLOAD_TESTS[0]}(self):
        self.assertEqual(download.download({user}, ROWS, page=2), ("report.csv", {expected_download(chosen)!r}))

    def {DOWNLOAD_TESTS[1]}(self):
        with self.assertRaises(PermissionError):
            download.download({refused}, ROWS)
'''
    )


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def implement(inputs: Mapping[str, Any], criteria: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Do the work of IMPLEMENT in the phase work tree and return its result.

    The first pass builds the export with one planted defect: without rows
    the result is an empty text, and no test notices. A fix pass removes the
    defect and adds the regression test.
    """
    worktree = Path(str(inputs["worktree"]))
    if phase_of(criteria) == "P2":
        # The second phase has no planted defect: its first pass is meant to pass its review.
        _write(worktree / DOWNLOAD_FILE, _DOWNLOAD)
        _write(worktree / DOWNLOAD_TEST_FILE, download_test_source(download_choices(criteria)))
        return {
            "summary": f"{DOWNLOAD_FILE} offers the export; {DOWNLOAD_TEST_FILE} tests it",
            "criteria": [
                {"id": str(item["id"]), "how": f"{DOWNLOAD_TEST_FILE}::{name}"}
                for item, name in zip(criteria, DOWNLOAD_TESTS)
            ],
        }
    chosen = choices_of(criteria)
    rules = [RULES[(question, chosen[question])] for question in _ORDER]
    if inputs.get("kind") == "fix":
        _write(worktree / EXPORT_FILE, export_source(chosen, fixed=True))
        _write(worktree / TEST_FILE, test_source(chosen, fixed=True))
        name = RULES[(EMPTY_QUESTION, chosen[EMPTY_QUESTION])].test
        return {
            "summary": f"to_csv now handles a result without rows; {name} was added",
            "findings": [
                {
                    "id": str(finding["id"]),
                    "resolution": "fixed",
                    "regression_test": TEST_FILE,
                    "note": f"{name} fails on the commit before this one",
                }
                for finding in inputs.get("findings", [])
            ],
        }
    _write(worktree / EXPORT_FILE, export_source(chosen, fixed=False))
    _write(worktree / TEST_FILE, test_source(chosen, fixed=False))
    return {
        "summary": f"{EXPORT_FILE} builds the CSV text; {TEST_FILE} tests it",
        "criteria": [{"id": rule.criterion, "how": f"{TEST_FILE}: see the tests of {EXPORT_FILE}"} for rule in rules],
    }


# -- the Reviewer --------------------------------------------------------------------


def _parse(path: Path) -> ast.Module | None:
    try:
        return ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return None


def test_names(path: Path) -> set[str]:
    """Names of the test methods a file defines; nothing is run."""
    module = _parse(path)
    if module is None:
        return set()
    return {
        node.name
        for owner in module.body
        if isinstance(owner, ast.ClassDef)
        for node in owner.body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test")
    }


def empty_text_line(path: Path) -> int | None:
    """Line of a ``return ""`` inside ``to_csv``: the mark of the planted defect."""
    module = _parse(path)
    if module is None:
        return None
    for node in module.body:
        if isinstance(node, ast.FunctionDef) and node.name == "to_csv":
            for inner in ast.walk(node):
                if isinstance(inner, ast.Return) and isinstance(inner.value, ast.Constant) and inner.value.value == "":
                    return inner.lineno
    return None


class Reviewer:
    """One review run. It knows only what its snapshot shows.

    A new object is made for every round, and nothing is kept between
    rounds: the verdict follows from the files of the reviewed commit, so
    the same commit always gets the same verdict.
    """

    def __init__(self, run: str) -> None:
        self.run = run

    def review(self, inputs: Mapping[str, Any], criteria: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        snapshot = Path(str(inputs["snapshot_dir"]))
        tree = snapshot / "tree"
        head = str(inputs["head_sha"])
        phase_id = phase_of(criteria)
        report: dict[str, Any] = {
            "phase_id": phase_id,
            "pr": inputs["pr"],
            "base_sha": inputs["base_sha"],
            "head_sha": head,
            "round": inputs["round"],
            "pass": inputs["pass"],
        }
        try:
            checks = json.loads((snapshot / "checks.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            checks = {}
        if not isinstance(checks, dict) or checks.get("status") != "PASS" or checks.get("sha") != head:
            report.update(
                {
                    "verdict": "BLOCKED",
                    "criteria": [
                        {"id": str(item["id"]), "result": "UNVERIFIED", "evidence": "checks.json"} for item in criteria
                    ],
                    "findings": [],
                    "unverified": ["the checks of the reviewed commit are missing or did not pass"],
                }
            )
            return report

        if phase_id == "P2":
            report.update(self._review_download(tree, head, criteria))
            return report
        chosen = choices_of(criteria)
        tests = test_names(tree / TEST_FILE)
        defect = empty_text_line(tree / EXPORT_FILE)
        results: list[dict[str, Any]] = []
        findings: list[dict[str, Any]] = []
        for question in _ORDER:
            rule = RULES[(question, chosen[question])]
            broken = question == EMPTY_QUESTION and defect is not None
            if rule.test in tests and not broken:
                evidence = f"{TEST_FILE}::{rule.test} is part of the checks that pass on {head[:12]}"
                results.append({"id": rule.criterion, "result": "PASS", "evidence": evidence})
                continue
            identifier = f"R{len(findings) + 1}"
            if broken:
                finding = {
                    "category": "criterion",
                    "path": EXPORT_FILE,
                    "line": defect,
                    "impact": "Without rows to_csv returns an empty text, so the criterion is not met.",
                    "reproduce": f"Read to_csv in {EXPORT_FILE}; no test in {TEST_FILE} calls it without rows.",
                    "expected": f"{rule.text} A regression test ({rule.test}) shows it.",
                }
            else:
                finding = {
                    "category": "criterion",
                    "path": TEST_FILE,
                    "line": 1,
                    "impact": f"Nothing shows that the criterion {rule.criterion} is met.",
                    "reproduce": f"Read {TEST_FILE}: there is no test {rule.test}.",
                    "expected": f"A test that shows: {rule.text}",
                }
            findings.append({"id": identifier, "severity": "major", "blocking": True, **finding})
            results.append(
                {"id": rule.criterion, "result": "FAIL", "evidence": f"{finding['path']}:{finding['line']} ({identifier})"}
            )
        report.update(
            {
                "verdict": "CHANGES_REQUESTED" if findings else "PASS",
                "criteria": results,
                "findings": findings,
                "unverified": [],
            }
        )
        return report

    @staticmethod
    def _review_download(tree: Path, head: str, criteria: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Phase P2: each criterion needs its test, and the test must expect what the answers ask for."""
        chosen = download_choices(criteria)
        names = test_names(tree / DOWNLOAD_TEST_FILE)
        try:
            source = (tree / DOWNLOAD_TEST_FILE).read_text(encoding="utf-8")
        except OSError:
            source = ""
        has_module = _parse(tree / DOWNLOAD_FILE) is not None and (tree / DOWNLOAD_FILE).is_file()
        results: list[dict[str, Any]] = []
        findings: list[dict[str, Any]] = []
        for criterion, name in zip(criteria, DOWNLOAD_TESTS):
            ok = has_module and name in names
            if ok and name == DOWNLOAD_TESTS[0]:
                ok = repr(expected_download(chosen)) in source
            if ok:
                evidence = f"{DOWNLOAD_TEST_FILE}::{name} is part of the checks that pass on {head[:12]}"
                results.append({"id": str(criterion["id"]), "result": "PASS", "evidence": evidence})
                continue
            identifier = f"R{len(findings) + 1}"
            findings.append({
                "id": identifier, "severity": "major", "category": "criterion", "blocking": True,
                "path": DOWNLOAD_TEST_FILE, "line": 1,
                "impact": f"Nothing shows that the criterion {criterion['id']} is met.",
                "reproduce": f"Read {DOWNLOAD_TEST_FILE}: there is no test {name} with the expected data.",
                "expected": f"A test that shows: {criterion['text']}",
            })
            results.append({"id": str(criterion["id"]), "result": "FAIL",
                            "evidence": f"{DOWNLOAD_TEST_FILE}:1 ({identifier})"})
        return {
            "verdict": "CHANGES_REQUESTED" if findings else "PASS",
            "criteria": results,
            "findings": findings,
            "unverified": [],
        }
