"""The package layout, the manifest and the sources (P0-AC2, P0-AC9)."""

from __future__ import annotations

import ast
import io
import json
import re
import sys
import tempfile
import token
import tokenize
import unittest
from pathlib import Path

import _support  # noqa: F401
from _support import ROOT

import gvidanto
from gvidanto import paths

FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)


def python_sources() -> list[Path]:
    files: list[Path] = []
    for folder in ("gvidanto", "scripts", "tests"):
        files += sorted(p for p in (ROOT / folder).rglob("*.py") if "__pycache__" not in p.parts)
    return files


def frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    match = FRONTMATTER.match(text)
    if not match:
        raise AssertionError(f"{path} has no frontmatter")
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if line.strip() and not line.startswith((" ", "\t", "-", "#")):
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip()
    return fields


def newer_fstring_syntax(source: str) -> list[str]:
    """Places where an f-string needs Python 3.12 or newer.

    Before 3.12 an f-string was first read as an ordinary string, so a
    replacement field could not reuse the quote of the string, contain a
    backslash or a comment, or span lines unless the string was triple-quoted.
    ``ast.parse(..., feature_version=(3, 11))`` does not check this. The
    check needs the f-string tokens that exist from 3.12 on; on 3.11 the
    interpreter itself refuses such a source.
    """
    start_type = getattr(token, "FSTRING_START", None)
    if start_type is None:
        return []
    middle_type, end_type = token.FSTRING_MIDDLE, token.FSTRING_END
    problems: list[str] = []
    open_quotes: list[str] = []
    for item in tokenize.generate_tokens(io.StringIO(source).readline):
        where = f"line {item.start[0]}"
        if item.type == start_type:
            quote = item.string.lstrip("rRbBfFuU")
            if open_quotes:
                outer = open_quotes[-1]
                if (len(outer) == 1 and quote[0] == outer) or (len(outer) == 3 and outer in quote):
                    problems.append(f"{where}: nested f-string reuses the outer quote")
            open_quotes.append(quote)
        elif item.type == end_type:
            open_quotes.pop()
        elif open_quotes and item.type != middle_type:
            outer = open_quotes[-1]
            if item.type == token.STRING:
                body = item.string.lstrip("rRbBuU")
                if (len(outer) == 1 and body[:1] == outer) or (len(outer) == 3 and outer in body):
                    problems.append(f"{where}: string in a replacement field reuses the outer quote")
            if "\\" in item.string:
                problems.append(f"{where}: backslash inside a replacement field")
            if item.type == token.COMMENT:
                problems.append(f"{where}: comment inside a replacement field")
            if item.type in (token.NL, token.NEWLINE) and len(outer) == 1:
                problems.append(f"{where}: replacement field spans lines")
    return problems


class ManifestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))

    def test_name_and_version(self) -> None:
        self.assertEqual(self.manifest["name"], "gvidanto")
        self.assertEqual(self.manifest["version"], gvidanto.__version__)
        self.assertRegex(self.manifest["version"], r"^\d+\.\d+\.\d+$")

    def test_fields_the_validator_warns_about_are_present(self) -> None:
        for key in ("description", "author"):
            self.assertTrue(self.manifest.get(key), key)
        self.assertTrue(self.manifest["author"].get("name"))

    def test_the_licence_is_mit_in_the_manifest_and_in_the_licence_file(self) -> None:
        """Owner decision D-080: MIT, held by the GitHub handle of the repository owner."""
        self.assertEqual(self.manifest["license"], "MIT")
        self.assertEqual([p.name for p in ROOT.glob("LICEN[CS]E*")], ["LICENSE"])
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        owner = self.manifest["repository"].rstrip("/").split("/")[-2]
        self.assertTrue(text.startswith("MIT License\n\nCopyright (c) 2026 " + owner + "\n"))
        self.assertIn("THE SOFTWARE IS PROVIDED \"AS IS\", WITHOUT WARRANTY OF ANY KIND", text)
        from gvidanto import package

        self.assertTrue(package.wanted("LICENSE"))

    def test_the_repository_is_a_marketplace_of_this_plugin_alone(self) -> None:
        """P4-AC1, R-COMPAT-2: installation straight from the repository, without a catalogue (D-081)."""
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(market["name"], "gvidanto")
        self.assertTrue(market["owner"]["name"])
        self.assertEqual(len(market["plugins"]), 1)
        entry = market["plugins"][0]
        self.assertEqual((entry["name"], entry["source"]), (self.manifest["name"], "./"))
        self.assertEqual(entry["description"], self.manifest["description"])
        # The version lives in plugin.json only, so the two can never disagree.
        self.assertNotIn("version", entry)

    def test_manifest_is_alone_in_its_directory_apart_from_known_files(self) -> None:
        names = {p.name for p in (ROOT / ".claude-plugin").iterdir()}
        self.assertLessEqual(names, {"plugin.json", "marketplace.json", "icon.png"})

    def test_the_icon_is_a_square_png_the_validator_accepts(self) -> None:
        """D-088: a square PNG of 512 to 2048 pixels under 2 MB, with no text or EXIF chunk."""
        data = (ROOT / ".claude-plugin" / "icon.png").read_bytes()
        self.assertLess(len(data), 2 * 1024 * 1024)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(data[12:16], b"IHDR")
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        self.assertEqual(width, height)
        self.assertTrue(512 <= width <= 2048, width)
        chunks, offset = [], 8
        while offset < len(data):
            length = int.from_bytes(data[offset:offset + 4], "big")
            chunks.append(data[offset + 4:offset + 8])
            offset += 12 + length
        self.assertEqual(chunks[-1], b"IEND")
        self.assertFalse({b"tEXt", b"zTXt", b"iTXt", b"eXIf"} & set(chunks), chunks)

    def test_read_manifest_helper(self) -> None:
        self.assertEqual(paths.read_manifest(ROOT)["name"], "gvidanto")
        self.assertTrue(paths.plugin_root().samefile(ROOT))


class LayoutTest(unittest.TestCase):
    def test_no_top_level_bin_directory(self) -> None:
        """claude.ai refuses a plugin with bin/, and that is the route into cloud sessions."""
        self.assertFalse((ROOT / "bin").exists())

    def test_every_skill_has_a_name_and_a_description(self) -> None:
        skills = sorted(ROOT.glob("skills/*/SKILL.md"))
        self.assertTrue(skills)
        for path in skills:
            with self.subTest(skill=path.parent.name):
                fields = frontmatter(path)
                self.assertEqual(fields.get("name"), path.parent.name)
                self.assertGreater(len(fields.get("description", "")), 40)

    def test_skills_start_the_module_from_the_plugin_root(self) -> None:
        for path in sorted(ROOT.glob("skills/*/SKILL.md")):
            with self.subTest(skill=path.parent.name):
                text = path.read_text(encoding="utf-8")
                self.assertIn('"${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py"', text)

    def test_doctor_skill_passes_the_project_separately(self) -> None:
        text = (ROOT / "skills" / "doctor" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn('--repo "${CLAUDE_PROJECT_DIR}"', text)
        self.assertIn("Change nothing", text)

    def test_line_endings_are_normalised(self) -> None:
        self.assertIn("eol=lf", (ROOT / ".gitattributes").read_text(encoding="utf-8"))


class SourceRulesTest(unittest.TestCase):
    def test_sources_parse_with_the_python_3_11_grammar(self) -> None:
        """Best effort: catches syntax newer than the supported minimum."""
        for path in python_sources():
            with self.subTest(file=str(path.relative_to(ROOT))):
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 11))

    def test_f_strings_avoid_syntax_newer_than_python_3_11(self) -> None:
        for path in python_sources():
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertEqual(newer_fstring_syntax(path.read_text(encoding="utf-8")), [])

    @unittest.skipUnless(hasattr(token, "FSTRING_START"), "needs the f-string tokens of Python 3.12+")
    def test_f_string_check_recognises_newer_syntax(self) -> None:
        quote, backslash = chr(34), chr(92)
        newer = (
            "x = f" + quote + "{" + quote + "a" + quote + "}" + quote,
            "x = f" + quote + "{f" + quote + "{1}" + quote + "}" + quote,
            "x = f" + quote + "{'" + backslash + "n'.join(y)}" + quote,
            "x = f" + quote + "{y +" + chr(10) + " 1}" + quote,
        )
        for source in newer:
            with self.subTest(source=source):
                self.assertNotEqual(newer_fstring_syntax(source + chr(10)), [])
        older = (
            "x = f" + quote + "{'a'} {y!r:>10} {{literal}}" + quote,
            "x = f" + quote * 3 + "{" + quote + "a" + quote + "}" + chr(10) + "{y}" + quote * 3,
            "x = f" + quote + "{d['key']}" + backslash + "n" + quote,
        )
        for source in older:
            with self.subTest(source=source):
                self.assertEqual(newer_fstring_syntax(source + chr(10)), [])

    def test_module_uses_the_standard_library_only(self) -> None:
        allowed = set(sys.stdlib_module_names) | {"gvidanto"}
        for path in python_sources():
            if path.parts[-2] == "tests":
                allowed_here = allowed | {"_support"}
            else:
                allowed_here = allowed
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module]
                for name in names:
                    with self.subTest(file=str(path.relative_to(ROOT)), module=name):
                        self.assertIn(name.split(".")[0], allowed_here)

    def test_no_shell_is_ever_requested(self) -> None:
        """External programs are started with argument vectors only."""
        for path in sorted((ROOT / "gvidanto").rglob("*.py")) + sorted((ROOT / "scripts").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                with self.subTest(file=str(path.relative_to(ROOT))):
                    if isinstance(node, ast.keyword) and node.arg == "shell":
                        self.assertIsInstance(node.value, ast.Constant)
                        self.assertIs(node.value.value, False)
                    if isinstance(node, ast.Attribute) and node.attr in ("system", "popen"):
                        self.fail(f"{path.name} uses os.{node.attr}")

    def test_only_proc_starts_programs(self) -> None:
        for path in sorted((ROOT / "gvidanto").rglob("*.py")):
            if path.name == "proc.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    modules = [node.module]
                else:
                    continue
                with self.subTest(file=path.name):
                    self.assertNotIn("subprocess", modules)

    def test_no_owner_or_repository_is_built_into_the_module(self) -> None:
        manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        repository = manifest.get("repository", "")
        owner = repository.rstrip("/").split("/")[-2] if repository.count("/") >= 4 else ""
        self.assertTrue(owner)
        for path in sorted((ROOT / "gvidanto").rglob("*.py")) + sorted(ROOT.glob("skills/*/SKILL.md")):
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertNotIn(owner, path.read_text(encoding="utf-8"))


class PathHelpersTest(unittest.TestCase):
    def test_is_inside(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto paths ") as name:
            base = Path(name)
            (base / "a" / "b").mkdir(parents=True)
            (base / "ab").mkdir()
            self.assertTrue(paths.is_inside(base / "a", base / "a"))
            self.assertTrue(paths.is_inside(base / "a" / "b", base / "a"))
            self.assertTrue(paths.is_inside(base / "a" / "b" / "not yet there", base))
            self.assertFalse(paths.is_inside(base / "a", base / "a" / "b"))
            self.assertFalse(paths.is_inside(base / "ab", base / "a"))

    def test_same_path(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto paths ") as name:
            base = Path(name)
            (base / "a").mkdir()
            self.assertTrue(paths.same_path(base / "a", base / "a" / ".." / "a"))
            self.assertFalse(paths.same_path(base / "a", base))


class NamingTest(unittest.TestCase):
    def test_state_branch_names(self) -> None:
        from gvidanto import workspace

        # doctor and the store name the same service branch (one definition, in workspace)
        self.assertEqual(workspace.store_branch("main"), "gvidanto/_state/main")
        self.assertEqual(workspace.store_branch("release/1.x"), "gvidanto/_state/release/1.x")
        self.assertFalse(hasattr(paths, "state_branch"))
        self.assertEqual(paths.target_id("feature/ünïcode name"), "feature-n-code-name")

    def test_empty_identifier_is_refused(self) -> None:
        from gvidanto.errors import ProjectError

        for name in ("", "///", " . "):
            with self.subTest(name=name), self.assertRaises(ProjectError):
                paths.target_id(name)


class DocumentsTest(unittest.TestCase):
    def test_phase_zero_documents_exist(self) -> None:
        for name in ("README.md", "CLAUDE.md", "docs/SPEC.md", "docs/PLAN.md", "docs/STATUS.md",
                     "docs/DECISIONS.md", "docs/CAPABILITIES.md"):
            with self.subTest(document=name):
                self.assertGreater((ROOT / name).stat().st_size, 200)

    def test_check_command_is_documented(self) -> None:
        command = "python -m unittest discover -s tests"
        for name in ("CLAUDE.md", "README.md"):
            with self.subTest(document=name):
                self.assertIn(command, (ROOT / name).read_text(encoding="utf-8"))

    def test_plan_criteria_are_unique_and_reference_known_requirements(self) -> None:
        plan = (ROOT / "docs" / "PLAN.md").read_text(encoding="utf-8")
        spec = (ROOT / "docs" / "SPEC.md").read_text(encoding="utf-8")
        criteria = re.findall(r"^\| (P\d-AC\d+) \|", plan, flags=re.MULTILINE)
        self.assertGreater(len(criteria), 40)
        self.assertEqual(len(criteria), len(set(criteria)))
        defined = set(re.findall(r"^\| (R-[A-Z]+-\d+) \|", spec, flags=re.MULTILINE))
        referenced = set(re.findall(r"R-[A-Z]+-\d+", plan))
        self.assertTrue(defined)
        self.assertEqual(referenced - defined, set())

    def test_capability_table_uses_only_the_four_statuses(self) -> None:
        text = (ROOT / "docs" / "CAPABILITIES.md").read_text(encoding="utf-8")
        cells = re.findall(r"\| (PASS|FAIL|NOT_RUN|UNSUPPORTED|[A-Z_]{4,}) \|", text)
        self.assertTrue(cells)
        self.assertLessEqual(set(cells), {"PASS", "FAIL", "NOT_RUN", "UNSUPPORTED"})


if __name__ == "__main__":
    unittest.main()
