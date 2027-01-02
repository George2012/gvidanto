"""The public documentation names only commands, options and skills that exist (P4-AC5).

The README and the user guide are read as text. Every launcher command they
show (``scripts/gvidanto.py <command> --option``) must be a command of the
launcher with those options, every skill they name must be a skill of the
plugin, every agent name an agent; and every command of the launcher and
every skill must be documented.
"""

from __future__ import annotations

import argparse
import ast
import json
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
        for decision in ("| D-013 |", "| D-080 |", "| D-081 |", "| D-090 |", "| D-111 |", "| D-112 |"):
            self.assertIn(decision, decisions)

    def test_no_document_reads_the_withdrawn_authorisation_as_current(self) -> None:
        """D-112: wherever D-090 is named, the same paragraph or table row says it was withdrawn."""
        for name in ("README.md", "docs/GUIDE.md", "docs/PLAN.md", "docs/STATUS.md", "docs/DECISIONS.md",
                     ".claude/CLAUDE.md", "docs/VERIFICATION.md", "docs/CAPABILITIES.md", "docs/PRIVACY.md",
                     "SECURITY.md", "CONTRIBUTING.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for block in re.split(r"\n\s*\n|\n(?=\||- )", text):
                # D-111 (2) is the earlier wording of the approval gate: an approval is never named with it alone.
                if "D-090" in block or ("D-111" in block and "approv" in block):
                    with self.subTest(document=name, block=block[:80]):
                        self.assertIn("D-112", block)

    def test_the_coverage_of_0_5_0_names_every_finding_once_with_tests_that_exist(self) -> None:
        rows = [[cell.strip() for cell in line.strip("|").split(" | ")]
                for line in text_of("docs/COVERAGE-0.5.0.md").splitlines() if re.match(r"\| [A-Z]+\d* \| ", line)]
        rows = [row for row in rows if row[0] != "ID"]
        found = [row[0] for row in rows if re.fullmatch(r"F\d\d", row[0])]
        self.assertEqual(sorted(found), [f"F{number:02d}" for number in range(1, 44)])
        self.assertEqual(len({row[0] for row in rows}), len(rows))
        sources = {path.name: path.read_text(encoding="utf-8") for path in (ROOT / "tests").glob("*.py")}
        for row in rows:
            with self.subTest(finding=row[0]):
                self.assertIn(row[2], ("DONE", "PARTIAL"))
                files = re.findall(r"\b(test_\w+\.py)", row[3])
                self.assertTrue(files, row[3])
                self.assertEqual([name for name in files if name not in sources], [])
                everything = "".join(sources.values())
                named = [name for name in re.findall(r"`([A-Z]\w+Test|test_\w+)`", row[3])
                         if f"class {name}(" not in everything and f"def {name}(" not in everything]
                self.assertEqual(named, [])

    def test_every_decision_has_one_number_and_the_numbers_ascend(self) -> None:
        """Two lines of work numbered their decisions apart (D-105 to D-111, D-112 to D-116): no number twice."""
        numbers = [int(number) for number in
                   re.findall(r"^\| D-(\d{3}) \|", text_of("docs/DECISIONS.md"), flags=re.MULTILINE)]
        self.assertEqual(numbers, sorted(set(numbers)))
        for number in range(105, 117):
            with self.subTest(decision=number):
                self.assertIn(number, numbers)

    def test_the_listing_describes_a_second_start_as_the_module_behaves(self) -> None:
        """D-113, D-115: the texts written for the listing say what `start` and the stores do since 0.1.5."""
        readme = " ".join(text_of("README.md").split())
        for needed in ("`start` never continues a run", "`RUN_CONFLICT`", "Each task asks for the branch itself",
                       "it never continues it", "with the rights it was given"):
            with self.subTest(needed=needed):
                self.assertIn(needed, readme)
        for retired in ("or show the next step of the active one", "the Manager shows it and starts nothing new"):
            with self.subTest(retired=retired):
                self.assertNotIn(retired, readme)
        privacy = " ".join(text_of("docs/PRIVACY.md").split())
        self.assertIn("nothing a checkout did before selects the branch", privacy)
        guide = " ".join(text_of("docs/GUIDE.md").split())
        self.assertIn("0.1.5 and 0.2.0 share state schema 6", guide)

    def test_every_test_a_record_cites_exists(self) -> None:
        """A test renamed by one line of work stayed cited under its old name in the records of the other."""
        defined: set[str] = set()
        for path in (ROOT / "tests").glob("*.py"):
            defined.update(re.findall(r"def (test_\w+)", path.read_text(encoding="utf-8")))
        for name in DOCUMENTS + ("docs/STATUS.md", "docs/VERIFICATION.md", "docs/CAPABILITIES.md",
                                 "docs/DECISIONS.md", "docs/PRIVACY.md"):
            for cited in sorted(set(re.findall(r"`(test_[a-z0-9_]{12,})`", (ROOT / name).read_text(encoding="utf-8")))):
                with self.subTest(document=name, test=cited):
                    self.assertIn(cited, defined)

    def test_the_release_evidence_says_which_tree_it_is_of(self) -> None:
        """The checks of section 11 ran before the rebase onto 0.1.5: the records say so where they name them."""
        section = text_of("docs/VERIFICATION.md").split("\n## 11. ", 1)[1]
        flat = " ".join(section.split())
        self.assertIn("are of the phase branch before its rebase", flat)
        self.assertIn("they are not ancestors of the commit that is merged", flat)
        status = " ".join(text_of("docs/STATUS.md").split())
        for commit in ("`fdaa34f`", "`2d031c1`"):
            for block in re.split(r"\n\s*\n|\n(?=\||- )", text_of("docs/STATUS.md")):
                if commit in block:
                    with self.subTest(commit=commit, block=block[:60]):
                        self.assertRegex(" ".join(block.split()), r"before (it was rebased|its rebase)")
        self.assertIn("rebased onto version 0.1.5", status)
        for row in text_of("docs/CAPABILITIES.md").split("\n"):
            if "version 0.2.0" in row and "section 11" in row:
                with self.subTest(row=row[:60]):
                    self.assertIn("before its rebase onto version 0.1.5", row)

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
        for name in DOCUMENTS + ("docs/VERIFICATION.md", "docs/PRIVACY.md", "SECURITY.md", "CONTRIBUTING.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(document=name):
                self.assertIsNone(re.search(r"[A-Za-z]:[\\/](?:Users|tmp|github)", text))
                self.assertIsNone(re.search(r"/(?:home|Users)/[a-z]", text))
                self.assertEqual(re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", text), [])



class DataHandlingTest(unittest.TestCase):
    """P9-AC2, D-105: the privacy page, the security page and the README say what the code does."""

    #: Standard modules that open a connection. `urllib.parse` only takes addresses apart and is allowed.
    NETWORK_MODULES = ("asyncio", "ftplib", "http", "imaplib", "poplib", "smtplib", "socket", "socketserver", "ssl",
                       "telnetlib", "urllib.request", "webbrowser", "xmlrpc")

    def test_the_module_has_no_network_code_of_its_own(self) -> None:
        """ "The module opens no network connection itself": every import of every source says so."""
        sources = sorted([*(ROOT / "gvidanto").glob("*.py"), *(ROOT / "scripts").glob("*.py")])
        self.assertGreater(len(sources), 30)
        for path in sources:
            imported: set[str] = set()
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    imported.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    imported.add(node.module)
                    imported.update(f"{node.module}.{alias.name}" for alias in node.names)
            for name in sorted(imported):
                with self.subTest(source=path.name, module=name):
                    self.assertNotEqual(name, "urllib")
                    self.assertFalse(any(name == bad or name.startswith(bad + ".") for bad in self.NETWORK_MODULES))

    def test_the_readme_leads_to_privacy_security_and_support(self) -> None:
        readme = text_of("README.md")
        manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        for target in (manifest["privacyPolicyUrl"], manifest["supportUrl"], manifest["documentationUrl"],
                       REPOSITORY_FILES + "SECURITY.md"):
            with self.subTest(target=target):
                self.assertIn(f"]({target})", readme)
        self.assertTrue((ROOT / "SECURITY.md").is_file())

    def test_the_listing_sections_are_there(self) -> None:
        """P9-AC2: what a reader of the listing looks for, by heading."""
        headings = re.findall(r"^## (.+)$", text_of("README.md"), flags=re.MULTILINE)
        for expected in ("The first five minutes", "The problem it solves", "What you get", "How a run works",
                         "How autonomous it is, and what it costs", "Questions people ask", "Contributing",
                         "Requirements", "Where it was verified", "Three examples",
                         "What it runs, sends and stores", "Install", "Update, roll back, remove", "Troubleshooting",
                         "Support, privacy, security", "License"):
            with self.subTest(section=expected):
                self.assertIn(expected, headings)
        # The plan file of the third example has headings of its own, so the section ends at the next real one.
        examples = text_of("README.md").split("\n## Three examples\n", 1)[1]
        examples = examples.split("\n## What it runs, sends and stores\n", 1)[0]
        self.assertEqual(len(re.findall(r"^### \d\. ", examples, flags=re.MULTILINE)), 3)
        self.assertEqual(examples.count("Expected:"), 3)
        # Review finding J3: the listing itself names every program the plugin starts.
        runs = " ".join(text_of("README.md").split("\n## What it runs, sends and stores\n", 1)[1]
                        .split("\n- **Sends.**", 1)[0].split())
        for program in ("`git`", "`gh`", "`claude`", "`taskkill`", "further Python processes", "check commands"):
            with self.subTest(program=program):
                self.assertIn(program, runs)

    def test_the_limits_stand_beside_the_promises(self) -> None:
        """Review rounds 5 and 6 of P9 (D-111): the listing keeps its limits, and the retired claims stay out."""
        flat = " ".join(text_of("README.md").split())
        for needed in ("Nothing watches a run", "**Not yet seen live:** a fix and re-review round",
                       "or when it has to wait for something outside the run",
                       "only for a run started with `--store-branch`",
                       "in a checkout that already holds runs in the local store",
                       "If your Claude Code is billed by usage", "for at most two hours",
                       "is not in that figure", "a project has one run at a time",
                       "Claude Code's own permission prompts stay as you set them",
                       "not repeated with this one", "ran with scripted roles only"):
            with self.subTest(needed=needed):
                self.assertIn(needed, flat)
        for claim in ("only when a decision is yours", "every live review",
                      "needs no supervision", "fully autonomous", "or a fresh clone |"):
            with self.subTest(claim=claim):
                self.assertNotIn(claim, flat)
        # One list of checks before a pull request, in the three files that give one (finding L8).
        commands = ("python -m unittest discover -s tests\nclaude plugin validate .\n"
                    "python scripts/gvidanto.py doctor --allow-self\npython scripts/gvidanto.py demo\n")
        for name in ("README.md", "CONTRIBUTING.md", ".claude/CLAUDE.md"):
            with self.subTest(file=name):
                self.assertIn(commands, text_of(name))

    def test_the_privacy_page_names_the_limits_of_the_protections(self) -> None:
        """The sentences a reader must not miss are there, and the page promises no more than the code keeps."""
        flat = " ".join(text_of("docs/PRIVACY.md").split())
        for needed in ("no telemetry", "opens no network connection itself", "**not** run in a sandbox",
                       "commit hooks", "no other hook of your hooks folder runs", "a content filter",
                       "with the environment of your session", "reads the state of the work tree of a phase",
                       "a hook that is defined in the configuration itself", "`core.fsmonitor`",
                       "Git must be 2.32 or newer", "Only the doctor checks the version of Git",
                       "the kind of system", "A case to avoid", "`filter.<name>.smudge`",
                       "made without a template folder", "`taskkill`", "stores no token",
                       "Other kinds of secret are not recognised",
                       "`--store-branch`", "There is no expiry", "GUIDE.md#disabling-and-removal"):
            with self.subTest(needed=needed):
                self.assertIn(needed, flat)
        for claim in ("never leaves your machine", "all data stays local", "cannot access your credentials",
                      "are sandboxed", "only github.com", "no other hook of your repository runs", "no hook runs"):
            with self.subTest(claim=claim):
                self.assertNotIn(claim, flat.lower())
        self.assertIn("## Disabling and removal", text_of("docs/GUIDE.md"))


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


class HooksAndSettingsDisclosureTest(unittest.TestCase):
    """P10, D-120, D-121: the public pages say what the hooks, the settings and the skills really do."""

    PAGES = ("docs/PRIVACY.md", "SECURITY.md", "README.md", "docs/GUIDE.md")

    def test_no_public_page_says_the_plugin_has_no_hooks_or_approves_the_whole_launcher(self) -> None:
        """Sentences that were true before version 0.3.0 and are false since."""
        retired = (
            "ships no hooks",
            "has no hooks and",
            "pre-approves only its own launcher",
            "pre-approve only the launcher of the module",
            "pre-approve the commands of the module's own launcher",
            "The usage limit is not noticed by the module",
        )
        for name in self.PAGES:
            flat = " ".join(text_of(name).split())
            for phrase in retired:
                with self.subTest(page=name, phrase=phrase):
                    self.assertNotIn(phrase, flat)

    def test_the_privacy_page_names_both_hooks_what_they_use_and_what_they_never_store(self) -> None:
        import json

        declared = sorted(json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"])
        self.assertEqual(declared, ["SessionStart", "StopFailure"])
        privacy = text_of("docs/PRIVACY.md")
        self.assertIn("## The hooks", privacy)
        flat = " ".join(privacy.split())
        for event in declared:
            self.assertIn(f"`{event}`", flat)
        # The marks of a subagent or teammate are read and never stored; the text of an event is not read.
        from gvidanto import hooks

        for field in (*hooks.AGENT_FIELDS, "session_id", "cwd", "error_details", "last_assistant_message",
                      "transcript_path", "prompt_id"):
            with self.subTest(field=field):
                self.assertIn(f"`{field}`", flat)
        for needed in ("hooks/hooks.json", "service branch", "GVIDANTO_CONFIG_HOME", "lease"):
            with self.subTest(needed=needed):
                self.assertIn(needed, flat)

    def test_the_hook_reads_only_the_fields_the_privacy_page_says_it_uses(self) -> None:
        """Every key the handler takes from an event, by its source: nothing else of the host is read."""
        import re

        source = (ROOT / "gvidanto" / "hooks.py").read_text(encoding="utf-8")
        read = set(re.findall(r'event\.get\("([a-z_]+)"\)', source))
        self.assertEqual(read, {"hook_event_name", "session_id", "cwd", "error", "model"})
        self.assertIn("event.get(field)", source)  # the marks of an agent, from hooks.AGENT_FIELDS
        self.assertEqual(source.count("event.get("), len(read) + 1)
        self.assertNotIn("event[", source)

    def test_the_pages_say_where_the_settings_are_kept_and_how_to_remove_them(self) -> None:
        for name in ("docs/PRIVACY.md", "docs/GUIDE.md"):
            flat = " ".join(text_of(name).split())
            for needed in ("GVIDANTO_CONFIG_HOME", "config reset --user", "config reset --project"):
                with self.subTest(page=name, needed=needed):
                    self.assertIn(needed, flat)

    def test_a_table_of_the_verification_report_is_not_cut_by_an_empty_line(self) -> None:
        """A row after an empty line renders as plain text: every table starts with its heading and rule."""
        lines = text_of("docs/VERIFICATION.md").splitlines()
        for number, line in enumerate(lines[:-1]):
            if line.startswith("|") and (number == 0 or not lines[number - 1].startswith("|")):
                self.assertTrue(lines[number + 1].startswith("| ---"), f"line {number + 1}: {line[:60]}")

    def test_no_document_says_that_a_skill_approves_the_limit_command(self) -> None:
        for name in ("docs/DECISIONS.md", "docs/GUIDE.md", "docs/SPEC.md", "docs/STATUS.md", "docs/PRIVACY.md",
                     "SECURITY.md", "README.md"):
            flat = " ".join(text_of(name).split())
            for phrase in ("also approves `limit`", "now approves `limit`", "records it with `limit --model`"):
                with self.subTest(document=name, phrase=phrase):
                    self.assertNotIn(phrase, flat)

    def test_the_skills_approve_what_the_privacy_page_lists(self) -> None:
        """The page names the commands start and resume approve; the frontmatter is the fact."""
        flat = " ".join(text_of("docs/PRIVACY.md").split())
        for name, absent in (("start", ("config", "hook", "limit", "pause")),
                             ("resume", ("config", "hook", "limit", "pause")),
                             ("continue", ("config", "hook", "limit", "resume", "start"))):
            front = text_of(f"skills/{name}/SKILL.md").split("---")[1]
            approved = sorted(set(re_commands(front)))
            for command in approved:
                with self.subTest(skill=name, command=command):
                    self.assertIn(f"`{command}`", flat)
            for command in absent:
                with self.subTest(skill=name, absent=command):
                    self.assertNotIn(command, approved)

    def test_both_manifests_carry_one_description_that_names_fallback_and_recovery_without_a_promise(self) -> None:
        import json

        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        (entry,) = market["plugins"]
        self.assertEqual(plugin["description"], entry["description"])
        text = plugin["description"]
        self.assertIn("Autonomous multi-agent development manager", text)  # the positioning of D-111 stays
        # Both are qualified: neither is promised where the host does not offer it.
        self.assertIn("Supports model fallback and scheduled recovery where the host allows it.", text)
        for promise in ("guarantee", "unlimited", "always", "unattended"):
            self.assertNotIn(promise, text.lower())
        self.assertIn("/gvidanto:config", text_of("README.md").split("## ")[0])


def re_commands(front: str) -> list[str]:
    """The launcher subcommands a skill's frontmatter approves."""
    import re

    return re.findall(r'scripts/gvidanto\.py" ([a-z-]+) \*\)', front)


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
