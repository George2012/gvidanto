"""The package layout, the manifest and the sources (P0-AC2, P0-AC9)."""

from __future__ import annotations

import ast
import json
import re
import sys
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

    def test_no_license_is_claimed(self) -> None:
        self.assertNotIn("license", self.manifest)
        self.assertEqual([p.name for p in ROOT.glob("LICEN[CS]E*")], [])

    def test_manifest_is_alone_in_its_directory_apart_from_known_files(self) -> None:
        names = {p.name for p in (ROOT / ".claude-plugin").iterdir()}
        self.assertLessEqual(names, {"plugin.json", "marketplace.json"})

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


class NamingTest(unittest.TestCase):
    def test_state_branch_names(self) -> None:
        self.assertEqual(paths.state_branch("main"), "claude/gvidanto-state/main")
        self.assertEqual(paths.state_branch("release/1.x"), "claude/gvidanto-state/release-1.x")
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
