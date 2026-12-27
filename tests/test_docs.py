"""The public documentation names only commands, options and skills that exist (P4-AC5).

The README and the user guide are read as text. Every launcher command they
show (``scripts/gvidanto.py <command> --option``) must be a command of the
launcher with those options, every skill they name must be a skill of the
plugin, every agent name an agent; and every command of the launcher and
every skill must be documented.
"""

from __future__ import annotations

import argparse
import re
import unittest
from pathlib import Path

import _support  # noqa: F401
from _support import ROOT

from gvidanto import cli

DOCUMENTS = ("README.md", "docs/GUIDE.md")
SKILLS = sorted(path.parent.name for path in ROOT.glob("skills/*/SKILL.md"))
AGENTS = sorted(path.stem for path in ROOT.glob("agents/*.md"))

_LAUNCHER = re.compile(r'gvidanto\.py"?\s+([a-z][a-z-]*)')
_OPTION = re.compile(r"(?<![\w-])--[a-z][a-z-]*")
_SKILL = re.compile(r"(?<![\w.])/gvidanto[:-]([a-z][a-z-]*)")
_AGENT = re.compile(r"`gvidanto[:-]([a-z]+)`")
_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)


def text_of(name: str) -> str:
    """The document with every inline code span on one line, so that a command never breaks.

    Outside fenced blocks the backticks of a paragraph pair up in order, as in Markdown.
    """
    text = (ROOT / name).read_text(encoding="utf-8").replace("\r\n", "\n")
    parts = re.split(r"(^```.*?^```$)", text, flags=re.DOTALL | re.MULTILINE)
    joined = []
    for number, part in enumerate(parts):
        if number % 2 == 0:
            part = "\n\n".join(re.sub(r"`[^`]*`", lambda match: match.group(0).replace("\n", " "), block)
                               for block in part.split("\n\n"))
        joined.append(part)
    return "".join(joined)


def paragraphs(text: str) -> list[str]:
    return [block for block in re.split(r"\n\s*\n", text) if block.strip()]


def subcommands() -> dict[str, argparse.ArgumentParser]:
    parser = cli.build_parser()
    (group,) = [action for action in parser._actions if isinstance(action, argparse._SubParsersAction)]
    return dict(group.choices)


def options_of(parser: argparse.ArgumentParser) -> set[str]:
    return {option for action in parser._actions for option in action.option_strings if option.startswith("--")}


def skill_hint(name: str) -> str:
    text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    match = _FRONTMATTER.match(text)
    assert match is not None
    for line in match.group(1).splitlines():
        if line.startswith("argument-hint:"):
            return line
    return ""


class DocumentedCommandsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.texts = {name: text_of(name) for name in DOCUMENTS}
        self.commands = subcommands()

    def test_every_launcher_command_shown_exists_with_its_options(self) -> None:
        seen = 0
        for name, text in self.texts.items():
            for number, line in enumerate(text.splitlines(), 1):
                match = _LAUNCHER.search(line)
                if match is None:
                    continue
                seen += 1
                command = match.group(1)
                with self.subTest(document=name, line=number, command=command):
                    self.assertIn(command, self.commands)
                    rest = line[match.end():]
                    unknown = set(_OPTION.findall(rest)) - options_of(self.commands[command])
                    self.assertEqual(unknown, set(), line)
        self.assertGreater(seen, 20)

    def test_every_launcher_command_is_documented(self) -> None:
        shown = {match.group(1) for text in self.texts.values() for match in _LAUNCHER.finditer(text)}
        self.assertEqual(set(cli._COMMANDS) - shown, set())
        self.assertEqual(set(self.commands), set(cli._COMMANDS))

    def test_every_skill_named_exists_and_every_skill_is_documented(self) -> None:
        for name, text in self.texts.items():
            for match in _SKILL.finditer(text):
                with self.subTest(document=name, skill=match.group(0)):
                    self.assertIn(match.group(1), SKILLS)
        both = "\n".join(self.texts.values())
        for skill in SKILLS:
            with self.subTest(skill=skill):
                self.assertIn(f"`/gvidanto:{skill}`", self.texts["README.md"])
                self.assertIn(f"/gvidanto-{skill}", self.texts["docs/GUIDE.md"])
                self.assertIn(f"/gvidanto:{skill}", both)

    def test_every_agent_named_exists(self) -> None:
        named = set()
        for name, text in self.texts.items():
            for match in _AGENT.finditer(text):
                named.add(match.group(1))
                with self.subTest(document=name, agent=match.group(0)):
                    self.assertIn(match.group(1), AGENTS)
        self.assertEqual(named, set(AGENTS))

    def test_options_given_to_a_skill_are_in_its_argument_hint(self) -> None:
        """A skill command with options, in code or in a paragraph "Options of `/gvidanto:<name>`"."""
        checked = 0
        for name, text in self.texts.items():
            uses = [(match.group(1), match.group(2)) for match in
                    re.finditer(r"`/gvidanto[:-]([a-z]+)([^`]*)`", text)]
            uses += [(match.group(1), match.group(2)) for match in
                     re.finditer(r"^/gvidanto[:-]([a-z]+)(.*)$", text, flags=re.MULTILINE)]
            uses += [(match.group(1), block) for block in paragraphs(text)
                     for match in [re.match(r"Options of `/gvidanto[:-]([a-z]+)`", block)] if match]
            for skill, rest in uses:
                options = set(_OPTION.findall(rest))
                if not options:
                    continue
                checked += 1
                with self.subTest(document=name, skill=skill, text=rest[:60]):
                    self.assertIn(skill, SKILLS)
                    hint = skill_hint(skill)
                    self.assertEqual({option for option in options if option not in hint}, set(), rest)
        self.assertGreater(checked, 2)


#: Where the documents the package does not hold are read: the repository on GitHub.
REPOSITORY_FILES = "https://github.com/George2012/gvidanto/blob/main/"


class PublicDocumentsTest(unittest.TestCase):
    def test_the_readme_links_the_guide_the_report_and_the_licence(self) -> None:
        readme = text_of("README.md")
        for target in ("docs/GUIDE.md", "docs/VERIFICATION.md", "docs/STATUS.md"):
            with self.subTest(target=target):
                self.assertIn(f"]({REPOSITORY_FILES}{target}", readme)
                self.assertTrue((ROOT / target).is_file())
        self.assertIn("](LICENSE)", readme)
        self.assertIn("## License", readme)
        flat = " ".join(readme.split())
        self.assertIn("no tag and no GitHub release", flat)

    def test_distribution_is_described_truthfully(self) -> None:
        """D-112: publication needs a fresh approval, the repository route always works, nothing is claimed early."""
        for name in ("README.md", "docs/GUIDE.md", ".claude/CLAUDE.md", "docs/PLAN.md", "docs/STATUS.md"):
            flat = " ".join(text_of(name).split())
            with self.subTest(document=name):
                self.assertIn("D-112", flat)
                self.assertIn("official Claude plugin directory", flat)
                self.assertNotIn("is authorised by the owner", flat)
                for claim in ("is listed in the", "has been published", "was approved", "is published in",
                              "available in the official", "now in the official"):
                    self.assertNotIn(claim, flat)
        for name in ("README.md", "docs/GUIDE.md"):
            with self.subTest(document=name):
                flat = " ".join(text_of(name).split())
                self.assertIn("claude plugin marketplace add George2012/gvidanto", flat)
                self.assertIn("gvidanto@gvidanto", flat)
        decisions = (ROOT / "docs/DECISIONS.md").read_text(encoding="utf-8")
        for decision in ("| D-013 |", "| D-080 |", "| D-081 |", "| D-090 |", "| D-112 |"):
            self.assertIn(decision, decisions)

    def test_no_document_reads_the_withdrawn_authorisation_as_current(self) -> None:
        """D-112: wherever D-090 is named, the same paragraph or table row says it was withdrawn."""
        for name in ("README.md", "docs/GUIDE.md", "docs/PLAN.md", "docs/STATUS.md", "docs/DECISIONS.md",
                     ".claude/CLAUDE.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for block in re.split(r"\n\s*\n|\n(?=\||- )", text):
                if "D-090" in block:
                    with self.subTest(document=name, block=block[:80]):
                        self.assertIn("D-112", block)

    def test_every_link_of_the_readme_works_in_the_package_too(self) -> None:
        """Review round 2 of P4, N3: the packaged README links only files the package holds, else the repository."""
        from gvidanto import package

        targets = re.findall(r"\]\(([^)\s]+)\)", text_of("README.md"))
        self.assertGreater(len(targets), 10)
        for target in targets:
            path = target.partition("#")[0]
            with self.subTest(target=target):
                if target.startswith(REPOSITORY_FILES):
                    self.assertTrue((ROOT / path[len(REPOSITORY_FILES):]).is_file())
                elif re.match(r"^https://", target):
                    continue
                else:
                    self.assertTrue(package.wanted(path), "a relative link to a file the package does not hold")
                    self.assertTrue((ROOT / path).is_file())

    def test_the_guide_covers_what_the_release_promises(self) -> None:
        """Section 13 of the specification and P4-AC5, in English (D-084)."""
        headings = re.findall(r"^## (.+)$", text_of("docs/GUIDE.md"), flags=re.MULTILINE)
        for expected in ("Installation", "Giving a task: the two input modes", "The first survey", "Architecture",
                         "The permission model", "Crash recovery and moving between sessions",
                         "Isolation between tasks", "Waiting states and wake-ups", "Known limitations",
                         "Disabling and removal"):
            with self.subTest(section=expected):
                self.assertIn(expected, headings)

    def test_installation_names_the_marketplace_and_the_plugin(self) -> None:
        for name in DOCUMENTS:
            text = text_of(name)
            with self.subTest(document=name):
                self.assertIn("/plugin marketplace add George2012/gvidanto", text)
                self.assertIn("/plugin install gvidanto@gvidanto", text)
                self.assertIn("claude plugin uninstall gvidanto@gvidanto", text)

    def test_no_document_promises_a_guide_in_another_language(self) -> None:
        for name in ("README.md", "docs/GUIDE.md", "docs/PLAN.md", "docs/SPEC.md", "docs/STATUS.md",
                     "docs/CAPABILITIES.md", ".claude/CLAUDE.md"):
            with self.subTest(document=name):
                self.assertFalse("russian guide" in (ROOT / name).read_text(encoding="utf-8").lower(), name)

    def test_no_local_path_or_address_in_the_public_documents(self) -> None:
        for name in DOCUMENTS + ("docs/VERIFICATION.md",):
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(document=name):
                self.assertIsNone(re.search(r"[A-Za-z]:[\\/](?:Users|tmp|github)", text))
                self.assertIsNone(re.search(r"/(?:home|Users)/[a-z]", text))
                self.assertEqual(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text), [])



class CapabilityStatusTest(unittest.TestCase):
    """Review round 5 of P4, F2: a row backed by an offline simulation does not read as a live result."""

    SIMULATED = (
        "Two phases offline with scripted roles",
        "Continuation handler refuses without authority",
        "Continuation in a fresh clone with a new session",
        "The owner answers a stop",
    )
    _ROW = re.compile(r"^\| ([^|]+?) \| ([^|]+?) \| ([^|]+?) \| (.*) \|$", re.MULTILINE)

    def rows(self) -> dict[str, tuple[str, str, str]]:
        text = (ROOT / "docs/CAPABILITIES.md").read_text(encoding="utf-8").replace("\r\n", "\n")
        table = text.split("## Table", 1)[1].split("\n## ", 1)[0]
        return {match[1]: (match[2], match[3], match[4]) for match in self._ROW.finditer(table)}

    def test_the_legend_defines_the_offline_simulation_status(self) -> None:
        text = (ROOT / "docs/CAPABILITIES.md").read_text(encoding="utf-8")
        self.assertIn("- `PASS (offline simulation)`", text)

    def test_simulated_rows_are_marked(self) -> None:
        rows = self.rows()
        for name in self.SIMULATED:
            matches = [key for key in rows if key.startswith(name)]
            with self.subTest(row=name):
                self.assertEqual(len(matches), 1, matches)
                self.assertEqual(rows[matches[0]][0], "PASS (offline simulation)")

    def test_no_plain_pass_rests_on_a_simulation_alone(self) -> None:
        for name, (local, cloud, note) in self.rows().items():
            for column in (local, cloud):
                with self.subTest(row=name):
                    if column == "PASS":
                        self.assertNotRegex(note, r"^(?:Simulated|Offline only)|\bOffline only\b")


class RetiredWordingTest(unittest.TestCase):
    """Review round 5 of P4, F3: ``owner_extends`` is named only where old states are refused and in history."""

    def test_owner_extends_appears_only_in_the_decision_history_and_the_refusal(self) -> None:
        allowed = {"docs/DECISIONS.md", "gvidanto/state.py", "tests/test_state.py", "tests/test_docs.py"}
        for path in sorted([*ROOT.glob("*.md"), *ROOT.glob("docs/*.md"), *ROOT.glob("gvidanto/*.py"),
                            *ROOT.glob("skills/*/SKILL.md"), *ROOT.glob("agents/*.md"), *ROOT.glob("tests/*.py")]):
            name = path.relative_to(ROOT).as_posix()
            with self.subTest(path=name):
                text = path.read_text(encoding="utf-8")
                if name not in allowed:
                    self.assertFalse("owner_extends" in text, name)

    def test_the_upgrade_describes_owner_since(self) -> None:
        from gvidanto import state

        doc = state.upgrade.__doc__ or ""
        self.assertIn("owner_since", doc)
        self.assertNotIn("limit extended", doc)
        self.assertEqual((ROOT / "gvidanto/state.py").read_text(encoding="utf-8").count("owner_extends"), 1)


if __name__ == "__main__":
    unittest.main()
