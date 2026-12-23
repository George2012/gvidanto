"""Building the installable package: reproducible, complete and runnable from anywhere (P4-AC6)."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path

from _support import ROOT, real_git, run_launcher

from gvidanto import errors, package

#: A folder name with a space and letters outside ASCII.
AWKWARD = "plugin ü ж"

#: A small plugin: what belongs to the package, and what never does.
PLUGIN = {
    ".claude-plugin/plugin.json": '{"name": "gvidanto", "version": "9.8.7"}\n',
    "LICENSE": "MIT License\n",
    "README.md": "# Example\n",
    "agents/reviewer.md": "reviewer\n",
    "gvidanto/__init__.py": "",
    "gvidanto/cli.py": "print('cli')\n",
    "scripts/gvidanto.py": "print('launcher')\n",
    "skills/status/SKILL.md": "status\n",
    "templates/scheduled-task.md": "template\n",
    # Never packaged:
    "tests/test_x.py": "test\n",
    "docs/STATUS.md": "status of the work\n",
    "CLAUDE.md": "development notes\n",
    "gvidanto/__pycache__/cli.cpython-312.pyc": "compiled\n",
    "gvidanto/old.pyc": "compiled\n",
    ".gitignore": "",
}
PACKAGED = sorted(name for name in PLUGIN if not name.startswith(("tests/", "docs/", "CLAUDE", ".gitignore"))
                  and not name.endswith(".pyc"))


class BuildTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="gvidanto package "))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.plugin = self.tmp / "plugin"
        for name, text in PLUGIN.items():
            path = self.plugin / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))
        real_git(self.plugin, "init", "--quiet", "--initial-branch=main")
        real_git(self.plugin, "add", "--force", ".")
        real_git(self.plugin, "commit", "--quiet", "-m", "plugin")
        self.commit = real_git(self.plugin, "rev-parse", "HEAD").strip()

    def test_two_builds_are_the_same_byte_for_byte_and_hold_only_the_plugin(self) -> None:
        first = package.build(self.tmp / "first", root=self.plugin)
        second = package.build(self.tmp / AWKWARD, root=self.plugin)
        self.assertEqual(first.path.name, "gvidanto-9.8.7.zip")
        self.assertEqual(first.path.read_bytes(), second.path.read_bytes())
        self.assertEqual(first.sha256, hashlib.sha256(first.path.read_bytes()).hexdigest())
        self.assertEqual((first.sha256, first.source, first.commit), (second.sha256, f"commit {self.commit}",
                                                                        self.commit))
        self.assertEqual(first.files, PACKAGED)
        with zipfile.ZipFile(first.path) as archive:
            infos = archive.infolist()
            self.assertEqual([info.filename for info in infos], [f"gvidanto/{name}" for name in PACKAGED])
            for info in infos:
                with self.subTest(entry=info.filename):
                    self.assertEqual(info.date_time, package.FIXED_TIME)
                    self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
                    mode = (info.external_attr >> 16) & 0o777
                    self.assertEqual(mode, 0o755 if info.filename == "gvidanto/scripts/gvidanto.py" else 0o644)
            self.assertEqual(archive.read("gvidanto/gvidanto/cli.py"), b"print('cli')\n")
        listing = package.render(first)
        self.assertIn(f"SHA-256: {first.sha256}", listing)
        self.assertIn("  skills/status/SKILL.md", listing)
        self.assertIn("Nothing was uploaded, tagged or released.", listing)
        self.assertEqual(json.loads(json.dumps(first.to_dict()))["files"], PACKAGED)

    def test_uncommitted_changes_stay_out_and_are_named(self) -> None:
        clean = package.build(self.tmp / "clean", root=self.plugin)
        (self.plugin / "gvidanto" / "cli.py").write_text("print('changed')\n", encoding="utf-8")
        (self.plugin / "skills" / "new").mkdir()
        (self.plugin / "skills" / "new" / "SKILL.md").write_text("new\n", encoding="utf-8")
        (self.plugin / "tests" / "test_y.py").write_text("ignored\n", encoding="utf-8")
        dirty = package.build(self.tmp / "dirty", root=self.plugin)
        self.assertEqual(dirty.path.read_bytes(), clean.path.read_bytes())
        self.assertEqual(dirty.uncommitted, ["gvidanto/cli.py", "skills/new/SKILL.md"])
        self.assertIn("Not included (changed or new in the work tree, not committed):", package.render(dirty))

    def test_outside_git_the_files_on_disk_give_the_same_package(self) -> None:
        from_git = package.build(self.tmp / "git", root=self.plugin)
        copy = self.tmp / "copy without git"
        shutil.copytree(self.plugin, copy, ignore=shutil.ignore_patterns(".git"))
        from_disk = package.build(self.tmp / "disk", root=copy)
        self.assertEqual(from_disk.source, "files on disk (no Git checkout)")
        self.assertIsNone(from_disk.commit)
        self.assertEqual(from_disk.path.read_bytes(), from_git.path.read_bytes())

    def test_an_incomplete_plugin_or_a_packaged_target_builds_nothing(self) -> None:
        real_git(self.plugin, "rm", "--quiet", "scripts/gvidanto.py")
        real_git(self.plugin, "commit", "--quiet", "-m", "no launcher")
        with self.assertRaises(errors.ProjectError):
            package.build(self.tmp / "out", root=self.plugin)
        self.assertFalse((self.tmp / "out").exists())
        with self.assertRaises(errors.UsageError):
            package.build(ROOT / "gvidanto" / "dist", root=ROOT)
        self.assertFalse((ROOT / "gvidanto" / "dist").exists())

    def test_no_packaged_folder_and_nothing_inside_one_is_a_target(self) -> None:
        """Review round 4 of P4, F2: every folder the package holds is refused, also without Git."""
        copy = self.tmp / "unpacked"
        shutil.copytree(self.plugin, copy, ignore=shutil.ignore_patterns(".git"))
        self.assertEqual(sorted(package.INCLUDED_DIRECTORIES),
                         [".claude-plugin", "agents", "gvidanto", "scripts", "skills", "templates"])
        for root in (self.plugin, copy):
            for name in package.INCLUDED_DIRECTORIES:
                for target in (root / name, root / name / "dist", root / name / "a" / "b"):
                    with self.subTest(root=root.name, target=target.relative_to(root).as_posix()):
                        before = sorted(path.relative_to(root).as_posix() for path in root.rglob("*")
                                        if ".git" not in path.relative_to(root).parts)
                        with self.assertRaises(errors.UsageError) as caught:
                            package.build(target, root=root)
                        self.assertIn(f"({name}/)", str(caught.exception))
                        after = sorted(path.relative_to(root).as_posix() for path in root.rglob("*")
                                       if ".git" not in path.relative_to(root).parts)
                        self.assertEqual(after, before)  # nothing was written or created
        # A folder beside them is a target as before.
        built = package.build(copy / "dist", root=copy)
        self.assertEqual(built.path.parent, copy / "dist")


#: Where the approved icon must sit in every package (D-088).
ICON_ENTRY = "gvidanto/.claude-plugin/icon.png"


class IconPackagingTest(unittest.TestCase):
    """The approved icon is in the package, once and unchanged, by both ways of building (review of PR #6).

    The expected bytes come from the source file itself, never from the packaging filters.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="gvidanto icon "))
        cls.icon = (ROOT / ".claude-plugin" / "icon.png").read_bytes()
        # A copy of this plugin's files, so that both paths build what is on disk now.
        cls.on_disk = cls.tmp / "copy without git"
        shutil.copytree(ROOT, cls.on_disk, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"))
        cls.in_git = cls.tmp / "copy in git"
        shutil.copytree(cls.on_disk, cls.in_git)
        real_git(cls.in_git, "init", "--quiet", "--initial-branch=main")
        real_git(cls.in_git, "add", "--all")
        real_git(cls.in_git, "commit", "--quiet", "-m", "plugin")
        cls.head = real_git(cls.in_git, "rev-parse", "HEAD").strip()

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, True)

    def assert_icon_packaged(self, archive_path: Path) -> None:
        with zipfile.ZipFile(archive_path) as archive:
            names = [info.filename for info in archive.infolist()]
            self.assertEqual(names.count(ICON_ENTRY), 1, [name for name in names if "icon" in name])
            self.assertEqual(archive.read(ICON_ENTRY), self.icon)

    def test_the_icon_is_packaged_once_and_unchanged_from_git_head(self) -> None:
        built = package.build(self.tmp / "from git", root=self.in_git)
        self.assertEqual((built.source, built.commit), (f"commit {self.head}", self.head))
        self.assertEqual(built.uncommitted, [])
        self.assert_icon_packaged(built.path)

    def test_the_icon_is_packaged_once_and_unchanged_from_files_on_disk(self) -> None:
        built = package.build(self.tmp / "from disk", root=self.on_disk)
        self.assertEqual(built.source, "files on disk (no Git checkout)")
        self.assert_icon_packaged(built.path)

    def test_a_missing_renamed_duplicated_or_changed_icon_is_caught(self) -> None:
        built = package.build(self.tmp / "reference", root=self.on_disk)
        with zipfile.ZipFile(built.path) as archive:
            entries = [(info.filename, archive.read(info)) for info in archive.infolist()]
        self.assert_icon_packaged(built.path)  # the reference passes, so each failure below is its fault
        changed = self.icon[:100] + bytes([self.icon[100] ^ 1]) + self.icon[101:]
        variants = {
            "omitted": [(name, data) for name, data in entries if name != ICON_ENTRY],
            "renamed": [(name.replace("icon.png", "logo.png"), data) for name, data in entries],
            "duplicated": entries + [(ICON_ENTRY, self.icon)],
            "changed": [(name, changed if name == ICON_ENTRY else data) for name, data in entries],
        }
        for label, contents in variants.items():
            with self.subTest(label):
                path = self.tmp / f"{label}.zip"
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)  # zipfile warns about the duplicate name
                    with zipfile.ZipFile(path, "w") as archive:
                        for name, data in contents:
                            archive.writestr(name, data)
                with self.assertRaises(self.failureException):
                    self.assert_icon_packaged(path)


class UnpackedTest(unittest.TestCase):
    """The package of this plugin, unpacked into an awkward path, runs from there."""

    def test_the_unpacked_package_answers_help_and_runs_the_demo(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="gvidanto unpacked "))
        self.addCleanup(shutil.rmtree, tmp, True)
        # The files of the work tree, so that the test checks the code under test.
        data = package.archive_bytes(package._from_disk(ROOT))
        target = tmp / AWKWARD
        archive = tmp / "gvidanto.zip"
        archive.write_bytes(data)
        with zipfile.ZipFile(archive) as opened:
            opened.extractall(target)
        launcher = target / "gvidanto" / "scripts" / "gvidanto.py"
        self.assertFalse((target / "gvidanto" / "tests").exists())
        elsewhere = tmp / "elsewhere"
        elsewhere.mkdir()
        helped = run_launcher("--help", cwd=elsewhere, launcher=launcher)
        self.assertEqual(helped.returncode, 0, helped.stderr)
        text = helped.stdout.decode("utf-8")
        for command in ("package", "acceptance", "continue", "demo"):
            self.assertIn(command, text)
        demo = run_launcher("demo", "--json", cwd=elsewhere, launcher=launcher)
        self.assertEqual(demo.returncode, 0, demo.stderr.decode("utf-8", errors="replace")[-2000:])
        result = json.loads(demo.stdout.decode("utf-8"))
        self.assertIs(result["ok"], True)
        self.assertEqual([item["phase"] for item in result["merges"]], ["P1", "P2"])
        # Running wrote nothing into the unpacked plugin but Python's caches.
        written = [path for path in target.rglob("*") if path.is_file() and "__pycache__" not in path.parts]
        self.assertEqual(sorted(path.relative_to(target / "gvidanto").as_posix() for path in written),
                         sorted(package._from_disk(ROOT)))


if __name__ == "__main__":
    unittest.main()
