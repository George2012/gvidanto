"""The fallback installation into a project's .claude/ directory (P4-AC1, P4-AC2, R-COMPAT-2)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from _support import ROOT, real_git, run_launcher

from gvidanto import cli, fallback, guide, locks, package, paths, transaction

#: A project folder with a space and letters outside ASCII.
AWKWARD = "project ü ж"

#: Files of the user that are already in the project and must never change.
FOREIGN = {
    "README.md": "# Example project\n",
    ".claude/settings.json": '{"permissions": {"allow": []}}\n',
    ".claude/skills/release/SKILL.md": "---\nname: release\ndescription: the user's own skill\n---\nbody\n",
    ".claude/agents/helper.md": "---\nname: helper\ndescription: the user's own agent\n---\nbody\n",
}

SKILLS = sorted(path.parent.name for path in ROOT.glob("skills/*/SKILL.md"))
AGENTS = sorted(path.stem for path in ROOT.glob("agents/*.md"))


def snapshot(directory: Path) -> dict[str, Any]:
    """Every file with its bytes and every directory, relative to ``directory``."""
    found: dict[str, Any] = {}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory).as_posix()
        if relative == ".git" or relative.startswith(".git/"):
            continue
        found[relative] = path.read_bytes() if path.is_file() else "<dir>"
    return found


class FallbackCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="gvidanto fallback ")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.project = self.tmp / AWKWARD
        self.project.mkdir()
        # The user's own configuration is never read by these tests.
        self.config = self.tmp / "config dir"
        self.config.mkdir()
        environment = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.config)})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("CLAUDE_PLUGIN_ROOT", None)

    def put(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))

    def install(self) -> fallback.Outcome:
        return fallback.install(self.project, root=ROOT, user_config=self.config)

    def refused(self, call: Any, *expected: str) -> fallback.FallbackRefused:
        before = snapshot(self.project)
        with self.assertRaises(fallback.FallbackRefused) as caught:
            call()
        self.assertEqual(snapshot(self.project), before, "a refusal changed the project")
        text = caught.exception.message + "\n" + "\n".join(caught.exception.problems)
        for part in expected:
            self.assertIn(part, text)
        return caught.exception


class InstallTest(FallbackCase):
    def test_the_same_sources_with_an_explicit_module_location_and_matching_names(self) -> None:
        self.put(FOREIGN)
        outcome = self.install()
        self.assertEqual(outcome.skills, [f"/gvidanto-{name}" for name in SKILLS])
        self.assertEqual(outcome.agents, [f"gvidanto-{name}" for name in AGENTS])
        # The module copy holds exactly the files of the package, byte for byte: in a checkout, those of HEAD.
        # The hooks are the exception: only an installed plugin runs them, so the copy has none.
        sources = fallback.plugin_sources(ROOT)[0]
        self.assertEqual(sorted(sources), sorted(package.build(self.tmp / "dist", root=ROOT).files))
        self.assertIn("hooks/hooks.json", sources)
        for name, data in sources.items():
            with self.subTest(file=name):
                if name.startswith("hooks/"):
                    continue
                self.assertEqual((self.project / ".claude" / "gvidanto" / name).read_bytes(), data)
        self.assertFalse((self.project / ".claude" / "gvidanto" / "hooks").exists())
        self.assertEqual([name for name in fallback.planned_files(ROOT) if "hooks" in name.split("/")], [])
        self.assertTrue(paths.is_fallback_copy(self.project / ".claude" / "gvidanto"))
        self.assertFalse(paths.is_fallback_copy(ROOT))
        for name in SKILLS:
            text = (self.project / ".claude" / "skills" / f"gvidanto-{name}" / "SKILL.md").read_text(encoding="utf-8")
            original = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            with self.subTest(skill=name):
                self.assertTrue(text.startswith(f"---\nname: gvidanto-{name}\n"))
                self.assertNotIn("CLAUDE_PLUGIN_ROOT", text)
                # Only the note of the installation mentions the plugin's form, as a pattern.
                self.assertEqual(re.findall(r"gvidanto:[a-z]", text), [])
                # Every start of the module names the copy in the project, as often as the plugin's skill does.
                self.assertEqual(text.count('"${CLAUDE_PROJECT_DIR}/.claude/gvidanto/scripts/gvidanto.py"'),
                                 original.count('"${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py"'))
                self.assertEqual("disable-model-invocation: true" in text,
                                 "disable-model-invocation: true" in original)
        for name in AGENTS:
            text = (self.project / ".claude" / "agents" / f"gvidanto-{name}.md").read_text(encoding="utf-8")
            original = (ROOT / "agents" / f"{name}.md").read_text(encoding="utf-8")
            with self.subTest(agent=name):
                self.assertEqual(text, original.replace(f"name: {name}\n", f"name: gvidanto-{name}\n", 1))
        # The user's files are untouched.
        for name, content in FOREIGN.items():
            with self.subTest(foreign=name):
                self.assertEqual((self.project / name).read_text(encoding="utf-8"), content)

    def test_untracked_ignored_and_changed_files_of_the_plugins_checkout_are_not_installed(self) -> None:
        """Review round 2 of P4, N2: from a Git checkout the fallback installs the files of HEAD, as the package."""
        source = self.tmp / "plugin checkout"
        for name, data in package._from_disk(ROOT).items():
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_bytes(data)
        (source / ".gitignore").write_bytes(b"gvidanto/local_settings.py\n")
        real_git(source, "init", "--quiet")
        real_git(source, "add", "--all")
        real_git(source, "commit", "--quiet", "-m", "the plugin")
        commit = real_git(source, "rev-parse", "HEAD").strip()
        committed_readme = (source / "README.md").read_bytes()
        untracked = {"skills/extra/SKILL.md": b"---\nname: extra\ndescription: not committed\n---\nbody\n",
                     "agents/stranger.md": b"---\nname: stranger\ndescription: not committed\n---\nbody\n",
                     "gvidanto/notes.py": b"TOKEN = 'not committed'\n"}
        for name, data in untracked.items():
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_bytes(data)
        (source / "gvidanto" / "local_settings.py").write_bytes(b"IGNORED = True\n")
        (source / "README.md").write_bytes(committed_readme + b"\nA line that was never committed.\n")
        self.assertIn("?? gvidanto/notes.py", real_git(source, "status", "--porcelain", "--untracked-files=all"))

        outcome = fallback.install(self.project, root=source, user_config=self.config)
        module = self.project / ".claude" / "gvidanto"
        for name in [*untracked, "gvidanto/local_settings.py"]:
            with self.subTest(left_out=name):
                self.assertFalse((module / name).exists())
        self.assertFalse((self.project / ".claude" / "skills" / "gvidanto-extra").exists())
        self.assertFalse((self.project / ".claude" / "agents" / "gvidanto-stranger.md").exists())
        self.assertEqual((module / "README.md").read_bytes(), committed_readme)
        self.assertEqual(outcome.skills, [f"/gvidanto-{name}" for name in SKILLS])
        self.assertEqual(outcome.agents, [f"gvidanto-{name}" for name in AGENTS])
        self.assertEqual(outcome.source, f"commit {commit}")
        self.assertEqual(outcome.uncommitted, sorted(["README.md", *untracked]))
        notes = "\n".join(outcome.notes)
        self.assertIn(f"Installed from commit {commit}", notes)
        self.assertIn("Not installed (changed or new in the plugin's work tree, not committed): README.md, "
                      "agents/stranger.md, gvidanto/notes.py, skills/extra/SKILL.md.", notes)
        self.assertNotIn("local_settings", notes)  # an ignored file is neither installed nor named
        record = json.loads((self.project / paths.FALLBACK_RECORD).read_text(encoding="utf-8"))
        self.assertFalse([name for name in record["files"] if "extra" in name or "stranger" in name
                          or name.endswith(("notes.py", "local_settings.py"))])

    def test_removal_leaves_the_project_as_it_was(self) -> None:
        self.put(FOREIGN)
        before = snapshot(self.project)
        self.install()
        self.assertNotEqual(snapshot(self.project), before)
        # Python may leave caches next to the module; they go with it.
        cache = self.project / ".claude" / "gvidanto" / "gvidanto" / "__pycache__"
        cache.mkdir()
        (cache / "cli.cpython-312.pyc").write_bytes(b"compiled")
        removed = fallback.uninstall(self.project, root=ROOT)
        self.assertIn(paths.FALLBACK_RECORD.as_posix(), removed.removed)
        self.assertEqual(snapshot(self.project), before)
        after = [name for name in snapshot(self.project) if "gvidanto" in name.lower()]
        self.assertEqual(after, [])

    def test_removal_keeps_a_file_it_did_not_write_in_a_cache_folder(self) -> None:
        """Review round 3 of P4, F4: only compiled files go with the copy's cache folders."""
        self.install()
        cache = self.project / ".claude" / "gvidanto" / "gvidanto" / "__pycache__"
        cache.mkdir()
        (cache / "cli.cpython-312.pyc").write_bytes(b"compiled")
        (cache / "notes.txt").write_text("the owner's", encoding="utf-8")
        fallback.uninstall(self.project, root=ROOT)
        self.assertFalse((cache / "cli.cpython-312.pyc").exists())
        self.assertEqual((cache / "notes.txt").read_text(encoding="utf-8"), "the owner's")

    def test_removal_from_an_empty_project_removes_the_claude_directory_it_made(self) -> None:
        self.install()
        fallback.uninstall(self.project, root=ROOT)
        self.assertEqual(snapshot(self.project), {})
        again = fallback.uninstall(self.project, root=ROOT)
        self.assertEqual(again.removed, [])
        self.assertIn("not installed", again.notes[0])

    def test_a_second_installation_brings_the_first_up_to_date(self) -> None:
        self.install()
        record = json.loads((self.project / paths.FALLBACK_RECORD).read_text(encoding="utf-8"))
        self.assertIs(record["complete"], True)
        self.assertEqual(record["previous"], {})
        again = self.install()
        self.assertEqual(again.written, [])
        # A file the plugin no longer has is taken away on the next installation.
        stale = ".claude/gvidanto/gvidanto/retired.py"
        (self.project / stale).write_bytes(b"old\n")
        record["files"][stale] = fallback._sha(b"old\n")
        (self.project / paths.FALLBACK_RECORD).write_text(json.dumps(record), encoding="utf-8")
        updated = self.install()
        self.assertEqual(updated.removed, [stale])
        self.assertFalse((self.project / stale).exists())

    def test_an_installation_that_still_holds_the_hooks_file_is_brought_up_to_date_and_removed(self) -> None:
        """An earlier run of this command copied ``hooks/hooks.json``; the next one takes it away again."""
        self.install()
        module = self.project / ".claude" / "gvidanto"
        record_path = module / "fallback.json"
        data = (ROOT / "hooks" / "hooks.json").read_bytes()

        def as_before() -> None:
            (module / "hooks").mkdir()
            (module / "hooks" / "hooks.json").write_bytes(data)
            record = json.loads(record_path.read_text(encoding="utf-8"))
            record["files"][".claude/gvidanto/hooks/hooks.json"] = hashlib.sha256(data).hexdigest()
            record["created_dirs"] = sorted(set(record["created_dirs"]) | {".claude/gvidanto/hooks"})
            record_path.write_text(json.dumps(record), encoding="utf-8")

        as_before()
        outcome = self.install()
        self.assertEqual(outcome.removed, [".claude/gvidanto/hooks/hooks.json"])
        self.assertFalse((module / "hooks").exists())
        self.assertNotIn(".claude/gvidanto/hooks", record_path.read_text(encoding="utf-8"))
        self.assertTrue(paths.is_fallback_copy(module))
        # Removal works from either state: with the file of the earlier installation, and without it.
        as_before()
        fallback.uninstall(self.project, root=ROOT)
        self.assertFalse((self.project / ".claude").exists())
        self.install()
        fallback.uninstall(self.project, root=ROOT)
        self.assertFalse((self.project / ".claude").exists())

    def test_an_interrupted_installation_is_still_its_own(self) -> None:
        self.install()
        record = json.loads((self.project / paths.FALLBACK_RECORD).read_text(encoding="utf-8"))
        # As if the process died after the record and before the files: some are missing, some are older.
        missing = ".claude/agents/gvidanto-planner.md"
        older = ".claude/gvidanto/README.md"
        (self.project / missing).unlink()
        (self.project / older).write_bytes(b"older\n")
        record.update(complete=False, previous={older: fallback._sha(b"older\n")})
        (self.project / paths.FALLBACK_RECORD).write_text(json.dumps(record), encoding="utf-8")
        outcome = self.install()
        self.assertEqual(sorted(outcome.written), sorted([missing, older]))
        fallback.uninstall(self.project, root=ROOT)
        self.assertEqual(snapshot(self.project), {})


    def older(self) -> None:
        """Make the installation look like one of an earlier version: one text differs, one file is no more there."""
        record_path = self.project / paths.FALLBACK_RECORD
        record = json.loads(record_path.read_text(encoding="utf-8"))
        for name in (".claude/gvidanto/README.md", ".claude/gvidanto/gvidanto/retired.py"):
            (self.project / name).write_bytes(b"older\n")
            record["files"][name] = fallback._sha(b"older\n")
        record["version"] = "0.0.1"
        record_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    def test_a_failed_upgrade_leaves_the_earlier_version_and_a_later_one_succeeds(self) -> None:
        self.put(FOREIGN)
        self.install()
        self.older()
        before = snapshot(self.project)
        original, seen = transaction._move, []

        def full(source: Path, target: Path) -> None:
            if target.name == "README.md":
                seen.append(target)
                raise OSError(28, "No space left on device")
            original(source, target)

        with mock.patch.object(transaction, "_move", full), self.assertRaises(fallback.FallbackRefused) as caught:
            self.install()
        self.assertTrue(seen)
        self.assertIn("rolled back", caught.exception.message)
        self.assertEqual(snapshot(self.project), before)
        self.install()
        self.assertNotIn(".claude/gvidanto/gvidanto/retired.py", snapshot(self.project))

    def test_an_upgrade_that_died_is_rolled_back_by_the_next_command(self) -> None:
        class Crash(BaseException):
            pass

        self.put(FOREIGN)
        self.install()
        self.older()
        before = snapshot(self.project)
        original = transaction._drop

        def died(path: Path) -> None:
            if path.name == "retired.py":
                raise Crash()
            original(path)

        for command in (self.install, lambda: fallback.uninstall(self.project, root=ROOT)):
            with mock.patch.object(transaction, "_drop", died), self.assertRaises(Crash):
                self.install()
            self.assertNotEqual(snapshot(self.project), before)
            with mock.patch.object(locks, "holder", return_value=locks.DEAD):
                outcome = command()
            self.assertIn("rolled the interrupted install-fallback back", outcome.notes[0])
            if command == self.install:
                self.older()
        self.assertEqual(snapshot(self.project), {**{name: text.encode() for name, text in FOREIGN.items()},
                                                 **{folder: "<dir>" for folder in (
                                                     ".claude", ".claude/agents", ".claude/skills",
                                                     ".claude/skills/release")}})


class LineEndsTest(FallbackCase):
    """The project commits the installation and Git rewrites the text files of a checkout (F20)."""

    def committed(self, setting: str) -> Path:
        """A fresh clone, checked out with ``core.autocrlf`` as given, of a project that holds the fallback."""
        origin = self.project
        real_git(origin, "init", "--quiet", "--initial-branch=main")
        for key, value in (("user.name", "Example Person"), ("user.email", "person@example.invalid"),
                           ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
            real_git(origin, "config", "--local", key, value)
        self.put({"README.md": "# Example project\n"})
        self.install()
        self.older()
        real_git(origin, "add", "-A", "-f")
        real_git(origin, "commit", "--quiet", "-m", "Keep the fallback in the project")
        clone = self.tmp / f"clone {setting}"
        real_git(self.tmp, "-c", f"core.autocrlf={setting}", "clone", "--quiet", str(origin), str(clone))
        real_git(clone, "config", "--local", "core.autocrlf", setting)
        shutil.rmtree(origin)
        origin.mkdir()
        return clone

    older = InstallTest.older  # type: ignore[assignment]

    def test_upgrade_and_removal_after_a_checkout_by_git(self) -> None:
        for setting, line_end in (("true", b"\r\n"), ("false", b"\n")):
            with self.subTest(autocrlf=setting):
                clone = self.committed(setting)
                launcher = clone / ".claude" / "gvidanto" / "scripts" / "gvidanto.py"
                self.assertEqual(b"\r\n" in launcher.read_bytes(), line_end == b"\r\n")
                first = fallback.install(clone, root=ROOT, user_config=self.config)
                self.assertEqual(first.written, [".claude/gvidanto/README.md"])
                self.assertEqual(first.removed, [".claude/gvidanto/gvidanto/retired.py"])
                self.assertEqual(fallback.install(clone, root=ROOT, user_config=self.config).written, [])
                changed = real_git(clone, "-c", f"core.autocrlf={setting}", "status", "--porcelain",
                                   "--untracked-files=all").splitlines()
                self.assertEqual(sorted(line[3:] for line in changed), [
                    ".claude/gvidanto/README.md", ".claude/gvidanto/fallback.json",
                    ".claude/gvidanto/gvidanto/retired.py",
                ])
                fallback.uninstall(clone, root=ROOT)
                self.assertEqual(set(snapshot(clone)), {"README.md"})

    def test_a_real_edit_is_protected_whatever_the_line_ends(self) -> None:
        clone = self.committed("true")
        skill = clone / ".claude" / "skills" / "gvidanto-status" / "SKILL.md"
        kept = skill.read_bytes()
        icon = clone / ".claude" / "gvidanto" / ".claude-plugin" / "icon.png"
        picture = icon.read_bytes()
        for path, data in ((skill, kept + b"mine\r\n"), (icon, picture.replace(b"\r\n", b"\n"))):
            with self.subTest(path=path.name):
                before = path.read_bytes()
                path.write_bytes(data)
                for call in (lambda: fallback.install(clone, root=ROOT, user_config=self.config),
                             lambda: fallback.uninstall(clone, root=ROOT)):
                    with self.assertRaises(fallback.FallbackRefused) as caught:
                        call()
                    self.assertEqual(caught.exception.problems, [f"changed: {path.relative_to(clone).as_posix()}"])
                    self.assertEqual(path.read_bytes(), data)
                path.write_bytes(before)

    def test_a_byte_order_mark_and_a_record_of_crlf_bytes_are_understood(self) -> None:
        """An earlier version installed from a copy with CRLF and recorded those bytes."""
        self.install()
        record_path = self.project / paths.FALLBACK_RECORD
        record = json.loads(record_path.read_text(encoding="utf-8"))
        name = ".claude/gvidanto/LICENSE"
        lf = (self.project / name).read_bytes()
        record["files"][name] = fallback._sha(lf.replace(b"\n", b"\r\n"))
        record_path.write_bytes(b"\xef\xbb\xbf" + json.dumps(record).encode("utf-8"))
        (self.project / name).write_bytes(b"\xef\xbb\xbf" + lf)
        self.assertEqual(self.install().written, [])
        self.assertEqual(json.loads(record_path.read_text(encoding="utf-8"))["files"][name], fallback._sha(lf))
        fallback.uninstall(self.project, root=ROOT)
        self.assertEqual(snapshot(self.project), {})


class RefusalTest(FallbackCase):
    def test_a_file_it_did_not_write_is_never_overwritten(self) -> None:
        for name in (".claude/skills/gvidanto-start/SKILL.md", ".claude/agents/gvidanto-planner.md",
                     ".claude/gvidanto/notes.txt"):
            with self.subTest(file=name):
                self.put({name: "mine\n"})
                self.refused(self.install, "did not write", name.rsplit("/", 1)[0] if "skills" in name or
                             "gvidanto/" in name else name)
                (self.project / name).unlink()
                shutil.rmtree(self.project / ".claude")

    def test_two_copies_are_never_enabled_at_once(self) -> None:
        enabled = {"enabledPlugins": {"gvidanto@gvidanto": True, "other@market": True}}
        cases = (
            (self.config / "settings.json", "user settings"),
            (self.project / ".claude" / "settings.json", "project settings"),
            (self.project / ".claude" / "settings.local.json", "local settings"),
        )
        for path, label in cases:
            with self.subTest(settings=label):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(enabled), encoding="utf-8")
                self.refused(self.install, "enabled for this project", "gvidanto@gvidanto", label)
                path.unlink()
        # A later scope turns it off: the local settings win over the project's.
        self.put({".claude/settings.json": json.dumps(enabled),
                  ".claude/settings.local.json": json.dumps({"enabledPlugins": {"gvidanto@gvidanto": False}})})
        self.install()
        fallback.uninstall(self.project, root=ROOT)

    def test_settings_that_cannot_be_read_refuse(self) -> None:
        self.put({".claude/settings.json": "{not json"})
        self.refused(self.install, "cannot be read", "settings.json")

    def test_a_session_that_loaded_the_plugin_refuses(self) -> None:
        with mock.patch.dict(os.environ, {"CLAUDE_PLUGIN_ROOT": str(ROOT)}):
            self.refused(self.install, "loaded the Gvidanto plugin")
        with mock.patch.dict(os.environ, {"CLAUDE_PLUGIN_ROOT": str(self.tmp)}):
            self.install()

    def test_the_plugin_itself_and_a_copy_inside_the_project_are_refused(self) -> None:
        self.refused(lambda: fallback.install(ROOT, root=ROOT, user_config=self.config), "own directory")
        self.refused(lambda: fallback.install(ROOT / "skills", root=ROOT, user_config=self.config), "own directory")
        self.install()
        copy = self.project / ".claude" / "gvidanto"
        self.refused(lambda: fallback.install(self.project, root=copy, user_config=self.config), "inside this project")
        self.refused(lambda: fallback.install(self.tmp / "absent", root=ROOT, user_config=self.config),
                     "does not exist")

    def test_a_changed_installation_is_neither_updated_nor_removed(self) -> None:
        self.install()
        skill = self.project / ".claude" / "skills" / "gvidanto-status" / "SKILL.md"
        skill.write_text(skill.read_text(encoding="utf-8") + "edited\n", encoding="utf-8")
        self.refused(self.install, "changed: .claude/skills/gvidanto-status/SKILL.md")
        self.refused(lambda: fallback.uninstall(self.project, root=ROOT), "changed: .claude/skills/gvidanto-status")
        skill.unlink()
        stranger = self.project / ".claude" / "gvidanto" / "gvidanto" / "local.py"
        stranger.write_text("mine\n", encoding="utf-8")
        self.refused(lambda: fallback.uninstall(self.project, root=ROOT),
                     "not written by Gvidanto: .claude/gvidanto/gvidanto/local.py")
        stranger.unlink()
        fallback.uninstall(self.project, root=ROOT)
        self.assertEqual(snapshot(self.project), {})

    def test_a_record_it_did_not_write_is_refused(self) -> None:
        for record in ('{"schema": 1, "files": {"../outside.txt": "x"}, "created_dirs": []}', "[]", "{broken"):
            with self.subTest(record=record):
                self.put({paths.FALLBACK_RECORD.as_posix(): record})
                self.refused(lambda: fallback.uninstall(self.project, root=ROOT), "record")
                self.refused(self.install, "record")
                shutil.rmtree(self.project / ".claude")

    def test_what_looks_like_gvidanto_without_a_record_is_left_alone(self) -> None:
        self.put({".claude/skills/gvidanto-start/SKILL.md": "mine\n"})
        self.refused(lambda: fallback.uninstall(self.project, root=ROOT), "no record",
                     ".claude/skills/gvidanto-start")


class LauncherTest(FallbackCase):
    def test_the_guide_names_the_launcher_of_the_installation(self) -> None:
        self.assertEqual(guide.launcher_for(ROOT), guide.DEFAULT_LAUNCHER)
        self.install()
        copy = self.project / ".claude" / "gvidanto"
        self.assertEqual(guide.launcher_for(copy), guide.FALLBACK_LAUNCHER)
        self.assertIn('"${CLAUDE_PROJECT_DIR}/.claude/gvidanto/scripts/gvidanto.py"', guide.FALLBACK_LAUNCHER)

    def test_the_installed_module_runs_a_project_and_refuses_a_wake_up(self) -> None:
        real_git(self.project, "init", "--quiet", "--initial-branch=main")
        self.put({"app.py": "print('hello')\n"})
        real_git(self.project, "add", "app.py")
        real_git(self.project, "-c", "user.name=Example", "-c", "user.email=person@example.invalid",
                 "commit", "--quiet", "-m", "start")
        self.install()
        launcher = self.project / ".claude" / "gvidanto" / "scripts" / "gvidanto.py"
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        started = run_launcher("start", "--repo", str(self.project), "--text", "Add a farewell function",
                               "--simulate", "--json", cwd=elsewhere, launcher=launcher)
        self.assertEqual(started.returncode, cli.EXIT_OK, started.stderr)
        answer = json.loads(started.stdout.decode("utf-8"))
        self.assertEqual(answer["action"]["action"], "SURVEY")
        self.assertIn(guide.FALLBACK_LAUNCHER + " submit ", "\n".join(answer["guide"]))
        self.assertNotIn("CLAUDE_PLUGIN_ROOT", "\n".join(answer["guide"]))
        woken = run_launcher("continue", "--repo", str(self.project), "--json", cwd=elsewhere, launcher=launcher)
        self.assertEqual(woken.returncode, cli.EXIT_BLOCKED)
        refusal = json.loads(woken.stdout.decode("utf-8"))["error"]
        self.assertEqual(refusal["code"], "NOT_CONTINUED")
        self.assertIn("inside the project", refusal["message"])
        # The run state stays when the fallback goes.
        fallback.uninstall(self.project, root=ROOT)
        self.assertFalse((self.project / ".claude").exists())
        self.assertTrue((self.project / ".gvidanto").is_dir())


    def test_doctor_of_the_copy_sees_the_plugin_enabled_as_well(self) -> None:
        real_git(self.project, "init", "--quiet", "--initial-branch=main")
        self.install()
        launcher = self.project / ".claude" / "gvidanto" / "scripts" / "gvidanto.py"
        env = dict(os.environ, CLAUDE_CONFIG_DIR=str(self.config))

        def copies() -> dict[str, Any]:
            done = run_launcher("doctor", "--repo", str(self.project), "--offline", "--json", cwd=self.tmp,
                                env=env, launcher=launcher)
            report = json.loads(done.stdout.decode("utf-8"))
            (item,) = [item for item in report["capabilities"] if item["id"] == "plugin.copies"]
            # The copy is still recognised as a fallback, and it has no hooks.
            (hooks,) = [found for found in report["capabilities"] if found["id"] == "recovery.hooks"]
            self.assertEqual(hooks["status"], "UNSUPPORTED")
            return item

        self.assertEqual(copies()["status"], "PASS")
        (self.config / "settings.json").write_text('{"enabledPlugins": {"gvidanto@gvidanto": true}}',
                                                   encoding="utf-8")
        item = copies()
        self.assertEqual(item["status"], "FAIL")
        self.assertIn("gvidanto@gvidanto (user settings", item["detail"])


class CommandTest(FallbackCase):
    def test_install_and_uninstall_from_the_command_line(self) -> None:
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        env = dict(os.environ, CLAUDE_CONFIG_DIR=str(self.config))
        done = run_launcher("install-fallback", "--project", str(self.project), "--json", cwd=elsewhere, env=env)
        self.assertEqual(done.returncode, cli.EXIT_OK, done.stderr)
        answer = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual((answer["ok"], answer["module"]), (True, ".claude/gvidanto"))
        self.assertIn("/gvidanto-start", answer["skills"])
        again = run_launcher("install-fallback", "--project", str(self.project), cwd=elsewhere, env=env)
        self.assertEqual(again.returncode, cli.EXIT_OK, again.stderr)
        self.assertIn("Files written: 0", again.stdout.decode("utf-8"))
        settings = self.project / ".claude" / "settings.local.json"
        settings.write_text('{"enabledPlugins": {"gvidanto@gvidanto": true}}', encoding="utf-8")
        refused = run_launcher("install-fallback", "--project", str(self.project), "--json", cwd=elsewhere, env=env)
        self.assertEqual(refused.returncode, cli.EXIT_BLOCKED)
        self.assertEqual(json.loads(refused.stdout.decode("utf-8"))["error"]["code"], "FALLBACK_REFUSED")
        text = run_launcher("install-fallback", "--project", str(self.project), cwd=elsewhere, env=env)
        self.assertEqual(text.returncode, cli.EXIT_BLOCKED)
        self.assertIn("gvidanto@gvidanto (local settings", text.stderr.decode("utf-8"))
        settings.unlink()
        removed = run_launcher("uninstall-fallback", "--project", str(self.project), "--json", cwd=elsewhere, env=env)
        self.assertEqual(removed.returncode, cli.EXIT_OK, removed.stderr)
        self.assertEqual(snapshot(self.project), {})
        usage = run_launcher("install-fallback", cwd=elsewhere, env=env)
        self.assertEqual(usage.returncode, cli.EXIT_USAGE)


if __name__ == "__main__":
    unittest.main()
