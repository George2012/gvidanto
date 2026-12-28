"""Building the installable package: reproducible, complete and runnable from anywhere (P4-AC6)."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest import mock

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
    ".claude/CLAUDE.md": "development notes\n",
    "gvidanto/__pycache__/cli.cpython-312.pyc": "compiled\n",
    "gvidanto/old.pyc": "compiled\n",
    ".gitignore": "",
}
PACKAGED = sorted(name for name in PLUGIN if not name.startswith(("tests/", "docs/", "CLAUDE", ".claude/", ".gitignore"))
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
                         [".claude-plugin", "agents", "gvidanto", "hooks", "scripts", "skills", "templates"])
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


def remove_tree(path: Path) -> None:
    """Remove a temporary tree, Git's read-only object files included; a failure is raised, not hidden."""
    if not path.exists():
        return
    for folder, folders, files in os.walk(path):
        for name in folders + files:
            entry = os.path.join(folder, name)
            if os.path.islink(entry):  # chmod follows a link: never change, or fail on, what it points to (F3)
                continue
            os.chmod(entry, stat.S_IREAD | stat.S_IWRITE | stat.S_IEXEC)
    shutil.rmtree(path)


def write_icon_plugin(target: Path, icon: bytes) -> None:
    """The synthetic PLUGIN of this module plus the approved icon's bytes: nothing else of the repository."""
    for name, text in {**PLUGIN, ".claude-plugin/icon.png": icon}.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))


class IconPackagingTest(unittest.TestCase):
    """The approved icon is in the package, once and unchanged, by both ways of building (review of PR #6).

    The expected bytes come from the source file itself, never from the packaging filters. The fixtures are
    the synthetic PLUGIN and the icon alone (review of PR #7, F1): the working repository is never copied.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="gvidanto icon "))
        cls.addClassCleanup(remove_tree, cls.tmp)  # before anything that can fail
        cls.icon = (ROOT / ".claude-plugin" / "icon.png").read_bytes()
        cls.on_disk = cls.tmp / "plugin without git"
        write_icon_plugin(cls.on_disk, cls.icon)
        cls.in_git = cls.tmp / "plugin in git"
        write_icon_plugin(cls.in_git, cls.icon)
        real_git(cls.in_git, "init", "--quiet", "--initial-branch=main")
        real_git(cls.in_git, "add", "--force", ".")
        # No automatic maintenance: a detached `git maintenance run --auto` races the cleanup on maintenance.lock (F4).
        real_git(cls.in_git, "-c", "maintenance.auto=false", "commit", "--quiet", "-m", "plugin")
        cls.head = real_git(cls.in_git, "rev-parse", "HEAD").strip()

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


    def test_the_fixtures_hold_the_synthetic_plugin_and_the_icon_and_nothing_else(self) -> None:
        expected = sorted([*PLUGIN, ".claude-plugin/icon.png"])
        on_disk = sorted(path.relative_to(self.on_disk).as_posix() for path in self.on_disk.rglob("*") if path.is_file())
        self.assertEqual(on_disk, expected)
        self.assertEqual(sorted(real_git(self.in_git, "ls-files", "-z").split("\0")[:-1]), expected)


class IconFixtureIsolationTest(unittest.TestCase):
    """Review of PR #7, F1: local files beside the plugin never reach the fixtures, and no setup leaves a folder."""

    def probe(self) -> type:
        return type("IconPackagingProbe", (IconPackagingTest,), {})

    def recorded_temporary_folders(self) -> list[str]:
        created: list[str] = []
        real = tempfile.mkdtemp

        def recording(*args, **kwargs):
            path = real(*args, **kwargs)
            created.append(path)
            return path

        patcher = mock.patch.object(tempfile, "mkdtemp", recording)
        patcher.start()
        self.addCleanup(patcher.stop)
        return created

    def test_unrelated_local_files_beside_the_icon_stay_out_of_the_fixtures(self) -> None:
        fake = Path(tempfile.mkdtemp(prefix="gvidanto fake root "))
        self.addCleanup(remove_tree, fake)
        (fake / ".claude-plugin").mkdir()
        (fake / ".claude-plugin" / "icon.png").write_bytes((ROOT / ".claude-plugin" / "icon.png").read_bytes())
        for name in (".gvidanto/runs/private.json", ".venv/Lib/site.py", "notes/secret.txt", ".env"):
            (fake / name).parent.mkdir(parents=True, exist_ok=True)
            (fake / name).write_text("private\n", encoding="utf-8")
        try:  # a broken link, where this system allows a link to be made
            os.symlink(fake / "no such target", fake / ".venv" / "broken")
        except OSError:
            pass
        probe = self.probe()
        with mock.patch(f"{__name__}.ROOT", fake), mock.patch.object(shutil, "copytree", side_effect=AssertionError(
                "the fixtures must not copy a tree")):
            probe.setUpClass()
        try:
            expected = sorted([*PLUGIN, ".claude-plugin/icon.png"])
            for folder in (probe.on_disk, probe.in_git):
                found = sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*")
                               if path.is_file() and ".git" not in path.relative_to(folder).parts)
                self.assertEqual(found, expected)
            self.assertEqual(sorted(real_git(probe.in_git, "ls-files", "-z").split("\0")[:-1]), expected)
        finally:
            probe.doClassCleanups()
        self.assertFalse(probe.tmp.exists())

    def test_a_setup_that_succeeds_leaves_no_folder_behind(self) -> None:
        created = self.recorded_temporary_folders()
        probe = self.probe()
        probe.setUpClass()
        self.assertTrue((probe.in_git / ".git").is_dir())  # Git wrote its read-only object files
        probe.doClassCleanups()
        self.assertEqual(len(created), 1)
        self.assertFalse(os.path.exists(created[0]))

    def test_a_setup_that_fails_leaves_no_folder_behind(self) -> None:
        created = self.recorded_temporary_folders()
        probe = self.probe()
        for label, target, error in (("Git fails", f"{__name__}.real_git", AssertionError("git failed")),
                                     ("the icon cannot be read", f"{__name__}.write_icon_plugin",
                                      OSError("disk full"))):
            with self.subTest(label):
                created.clear()
                result = unittest.TestResult()
                with mock.patch(target, side_effect=error):
                    unittest.TestLoader().loadTestsFromTestCase(probe).run(result)
                self.assertEqual(result.testsRun, 0)
                self.assertEqual(len(result.errors), 1)
                self.assertIn("setUpClass", str(result.errors[0][0]))
                self.assertEqual(len(created), 1)
                self.assertFalse(os.path.exists(created[0]), created[0])


#: Errors that mean this system cannot make a symbolic link at all, rather than that something went wrong.
NO_LINKS_WINERROR = 1314  # Windows: the account lacks the privilege to create symbolic links
NO_LINKS_ERRNO = {errno.EPERM, errno.ENOSYS, errno.EOPNOTSUPP, getattr(errno, "ENOTSUP", errno.EOPNOTSUPP)}


class RemoveTreeTest(unittest.TestCase):
    """Review of PR #7, F3: remove_tree removes links without following them, and still removes read-only files.

    Links are never followed: a broken link must not fail the cleanup, and a working link must not change
    the permissions of what it points to outside the tree. Only the tests that need a real symbolic link
    skip, and only where this system cannot make one.
    """

    def folder(self, prefix: str) -> Path:
        path = Path(tempfile.mkdtemp(prefix=prefix))
        self.addCleanup(remove_tree, path)
        return path

    def link(self, target: Path, link: Path, *, directory: bool = False) -> None:
        try:
            os.symlink(target, link, target_is_directory=directory)
        except NotImplementedError as error:
            self.skipTest(f"this system cannot make a symbolic link: {error}")
        except OSError as error:
            if getattr(error, "winerror", None) == NO_LINKS_WINERROR or error.errno in NO_LINKS_ERRNO:
                self.skipTest(f"this system cannot make a symbolic link: {error.strerror}")
            raise
        self.assertTrue(os.path.islink(link), link)

    def outside_target(self) -> tuple[Path, Path, Path]:
        """A read-only file in a read-only folder, outside the tree that is removed: (root, folder, file)."""
        root = self.folder("gvidanto outside ")
        folder = root / "kept folder"
        folder.mkdir()
        file = folder / "kept.txt"
        file.write_text("keep me\n", encoding="utf-8")
        os.chmod(file, stat.S_IREAD)
        os.chmod(folder, stat.S_IREAD | stat.S_IEXEC)
        return root, folder, file

    def assert_untouched(self, folder: Path, file: Path, modes: tuple[int, int]) -> None:
        self.assertTrue(folder.is_dir())
        self.assertEqual(file.read_text(encoding="utf-8"), "keep me\n")
        self.assertEqual((os.stat(folder).st_mode, os.stat(file).st_mode), modes)

    def assert_removed(self, tree: Path) -> None:
        self.assertFalse(os.path.lexists(tree), tree)

    def test_a_broken_file_link_is_removed(self) -> None:
        tree = self.folder("gvidanto tree ")
        (tree / "file.txt").write_text("x\n", encoding="utf-8")
        self.link(tree / "no such target", tree / "broken")
        remove_tree(tree)
        self.assert_removed(tree)

    def test_a_file_link_is_removed_and_its_outside_target_is_kept_unchanged(self) -> None:
        _, folder, file = self.outside_target()
        modes = (os.stat(folder).st_mode, os.stat(file).st_mode)
        tree = self.folder("gvidanto tree ")
        (tree / "sub").mkdir()
        self.link(file, tree / "sub" / "to file")
        remove_tree(tree)
        self.assert_removed(tree)
        self.assert_untouched(folder, file, modes)

    def test_a_folder_link_is_removed_and_its_outside_target_is_kept_unchanged(self) -> None:
        _, folder, file = self.outside_target()
        modes = (os.stat(folder).st_mode, os.stat(file).st_mode)
        tree = self.folder("gvidanto tree ")
        self.link(folder, tree / "to folder", directory=True)
        remove_tree(tree)
        self.assert_removed(tree)
        self.assert_untouched(folder, file, modes)

    def test_broken_file_and_folder_links_beside_read_only_git_objects_are_removed(self) -> None:
        _, folder, file = self.outside_target()
        modes = (os.stat(folder).st_mode, os.stat(file).st_mode)
        tree = self.folder("gvidanto tree ")
        write_icon_plugin(tree, b"icon")
        real_git(tree, "init", "--quiet", "--initial-branch=main")
        real_git(tree, "add", "--force", ".")
        # No automatic maintenance: a detached `git maintenance run --auto` races the cleanup on maintenance.lock (F4).
        real_git(tree, "-c", "maintenance.auto=false", "commit", "--quiet", "-m", "plugin")
        self.link(tree / "no such target", tree / "broken")
        self.link(file, tree / "agents" / "to file")
        self.link(folder, tree / "skills" / "to folder", directory=True)
        remove_tree(tree)
        self.assert_removed(tree)
        self.assert_untouched(folder, file, modes)

    def test_read_only_git_objects_files_and_folders_are_still_removed(self) -> None:
        tree = self.folder("gvidanto tree ")
        write_icon_plugin(tree, b"icon")
        real_git(tree, "init", "--quiet", "--initial-branch=main")
        real_git(tree, "add", "--force", ".")
        # No automatic maintenance: a detached `git maintenance run --auto` races the cleanup on maintenance.lock (F4).
        real_git(tree, "-c", "maintenance.auto=false", "commit", "--quiet", "-m", "plugin")
        objects = [path for path in (tree / ".git" / "objects").rglob("*") if path.is_file()]
        self.assertTrue(objects)
        self.assertTrue(any(not os.stat(path).st_mode & stat.S_IWRITE for path in objects),
                        "Git wrote no read-only object file, so this test would prove nothing")
        locked = tree / "locked"
        locked.mkdir()
        (locked / "read-only.txt").write_text("x\n", encoding="utf-8")
        os.chmod(locked / "read-only.txt", stat.S_IREAD)
        os.chmod(locked, stat.S_IREAD | stat.S_IEXEC)
        remove_tree(tree)
        self.assert_removed(tree)

    def test_an_entry_seen_as_a_link_is_never_chmodded(self) -> None:
        """Runs everywhere, links or not; a check of the rule itself, not a substitute for a real link."""
        tree = self.folder("gvidanto tree ")
        (tree / "plain.txt").write_text("x\n", encoding="utf-8")
        (tree / "seen as link").mkdir()
        (tree / "seen as link" / "inner.txt").write_text("x\n", encoding="utf-8")
        seen_as_link = os.path.join(tree, "seen as link")
        real_chmod, real_islink = os.chmod, os.path.islink
        changed: list[str] = []

        def recording_chmod(entry, mode, *args, **kwargs):
            changed.append(os.fspath(entry))
            return real_chmod(entry, mode, *args, **kwargs)

        with mock.patch.object(os, "chmod", recording_chmod), \
                mock.patch.object(os.path, "islink", lambda entry: entry == seen_as_link or real_islink(entry)):
            remove_tree(tree)
        self.assertNotIn(seen_as_link, changed)
        self.assertIn(os.path.join(tree, "plain.txt"), changed)
        self.assert_removed(tree)

    def test_a_cleanup_failure_is_raised_not_hidden(self) -> None:
        tree = self.folder("gvidanto tree ")
        (tree / "file.txt").write_text("x\n", encoding="utf-8")
        with mock.patch.object(shutil, "rmtree", side_effect=OSError("cannot remove")):
            with self.assertRaisesRegex(OSError, "cannot remove"):
                remove_tree(tree)
        self.assertTrue(tree.exists())  # the folder's own cleanup removes it afterwards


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
