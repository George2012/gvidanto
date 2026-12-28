"""Tests for the ``config`` command: its forms, its answers and that it reads before it writes."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import stat
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import _support
from _support import real_git
from gvidanto import config, configcli
from gvidanto.errors import UsageError


def tree(top: Path) -> dict[str, Any]:
    """Every file and directory below ``top`` with its mode and content, Git's own files apart."""
    found: dict[str, Any] = {}
    for path in sorted(top.rglob("*")):
        name = path.relative_to(top).as_posix()
        if ".git/" in name + "/":
            continue
        found[name] = (stat.S_IMODE(path.lstat().st_mode), path.read_bytes() if path.is_file() else None)
    return found


class CliCase(unittest.TestCase):
    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory(prefix="gvidanto-configcli-")
        self.addCleanup(holder.cleanup)
        self.tmp = Path(os.path.realpath(holder.name))
        self.home = self.tmp / "settings"
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        real_git(self.repo, "init", "-q")
        patch = mock.patch.dict(os.environ, {config.HOME_VARIABLE: str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)

    def run_cli(self, *words: str, repo: Path | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = configcli.main(["config", *words, "--repo", str(repo or self.repo)])
        return code, out.getvalue(), err.getvalue()

    def json(self, *words: str, repo: Path | None = None, code: int = 0) -> dict[str, Any]:
        found, out, err = self.run_cli(*words, "--json", repo=repo)
        self.assertEqual(found, code, out + err)
        self.assertEqual(err, "")
        answer = json.loads(out)
        self.assertIsInstance(answer, dict)
        self.assertEqual(answer["ok"], code == 0)
        return answer

    def stored(self) -> dict[str, Any]:
        return json.loads((self.home / config.USER_FILE).read_text(encoding="utf-8"))["settings"]


class ReadOnlyFormsTest(CliCase):
    def test_the_bare_command_shows_the_settings_and_the_menu_and_creates_nothing(self) -> None:
        before = tree(self.tmp)
        code, out, err = self.run_cli()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Models           automatic: every role has an order of its own [default]", out)
        self.assertIn("Reviews          adaptive: the order follows the risk of the change [default]", out)
        self.assertIn("Menu - /gvidanto:config N [VALUE]", out)
        answer = self.json()
        self.assertEqual(answer["text"], out)
        self.assertEqual(len(answer["menu"]), 8)
        self.assertEqual(answer["takes_effect"], "next run")
        self.assertEqual(tree(self.tmp), before)
        self.assertFalse(self.home.exists())

    def test_show_diff_and_validate_never_write(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        for project in (self.repo, plain):
            before = tree(self.tmp)
            for word in ("show", "diff", "validate"):
                with self.subTest(word=word, project=project.name):
                    answer = self.json(word, repo=project)
                    self.assertEqual(answer["action"], word)
                    self.assertTrue(answer["text"])
                    self.assertEqual(self.run_cli(word, repo=project)[1], answer["text"])
                    self.assertEqual(tree(self.tmp), before)
        self.assertNotIn("menu", self.json("show"))
        self.assertIn("project: not available: not a Git repository", self.json("show", repo=plain)["text"])
        self.assertFalse(self.home.exists())
        self.assertFalse((self.repo / ".gvidanto").exists())

    def test_the_default_project_is_the_current_directory(self) -> None:
        out = io.StringIO()
        old = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, old)
        with contextlib.redirect_stdout(out):
            self.assertEqual(configcli.main(["config", "show", "--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["layers"]["project"]["status"], "absent")

    def test_the_preference_for_every_project_is_set_from_a_directory_that_is_no_project(self) -> None:
        elsewhere = self.home.parent
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = configcli.main(["config", "set", "reports.detail", "brief", "--global", "--repo", str(elsewhere),
                                   "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())["layer"], "user")
        self.assertEqual(self.json("show")["settings"]["reports.detail"], {"value": "brief", "origin": "user"})

    def test_a_change_that_stores_nothing_creates_nothing(self) -> None:
        """A refused or empty change on a clean installation leaves no settings directory behind."""
        before = tree(self.tmp)
        self.assertEqual(self.json("reset", "roles.reviewer")["changes"], [])
        self.assertEqual(self.json("reset", "roles.reviewer", "--project")["changes"], [])
        self.assertEqual(self.json("menu", "8", "limits.fix_rounds")["changes"], [])
        for words in (("reset", "--confirm", "0" * 16), ("reset", "--project", "--confirm", "0" * 16),
                      ("reset", "--confirm", "zz")):
            with self.subTest(words=words):
                self.assertEqual(self.json(*words, code=1)["error"]["code"], "CONFIG_CONFLICT")
        self.assertFalse(self.json("reset")["exists"])
        self.assertEqual(self.json("set", "models.mode", "strict", code=1)["error"]["code"], "CONFIG_INVALID")
        self.assertEqual(tree(self.tmp), before)
        self.assertFalse(self.home.exists())
        # With settings stored, repeating a value or resetting an unset key rewrites nothing.
        self.json("set", "reports.detail", "brief")
        before = tree(self.tmp)
        self.assertEqual(self.json("set", "reports.detail", "brief")["changes"], [])
        self.assertEqual(self.json("reset", "limits.fix_rounds")["changes"], [])
        self.assertEqual(self.json("reset", "limits.fix_rounds", "--project")["changes"], [])
        self.assertEqual(tree(self.tmp), before)
        self.assertFalse((self.home / config.PROJECTS_DIR).exists())

    def test_validate_ends_with_1_for_a_damaged_layer(self) -> None:
        self.home.mkdir()
        (self.home / config.USER_FILE).write_text("{ damaged", encoding="utf-8")
        answer = self.json("validate", code=1)
        self.assertEqual(answer["error"]["code"], "CONFIG_UNREADABLE")
        self.assertEqual(answer["error"]["problems"], ["the user layer: is damaged: not JSON text"])
        self.assertIn("config reset --user", answer["text"])
        code, out, _ = self.run_cli("validate")
        self.assertEqual(code, 1)
        self.assertIn("NOT VALID", out)
        # The display still works and names the problem; a change is refused with the same code.
        self.assertIn("the user layer: is damaged", self.json("show")["text"])
        self.assertEqual(self.json("set", "recovery.auto", "off", code=1)["error"]["code"], "CONFIG_UNREADABLE")
        # A later schema is reported the same way.
        (self.home / config.USER_FILE).write_text(json.dumps({"schema": 9}), encoding="utf-8")
        self.assertIn("later version of Gvidanto", self.json("validate", code=1)["error"]["problems"][0])


class ChangeFormsTest(CliCase):
    def test_every_documented_command_is_accepted(self) -> None:
        commands = (
            ("set", "models.priority", "opus,sonnet"),
            ("set", "models.strict", "fable"),
            ("set", "models.mode", "auto"),
            ("set", "models.return_preferred", "off"),
            ("set", "roles.reviewer", "opus,sonnet", "--project"),
            ("set", "recovery.auto", "off", "--project"),
            ("set", "workflow.merge_method", "squash", "--project"),
            ("set", "workflow.target_checks", "required", "--project"),
            ("set", "limits.fix_rounds", "4", "--project"),
            ("set", "reports.detail", "brief"),
            ("set", "reports.detail", "brief", "--user"),
            ("reset", "roles.reviewer", "--project"),
            ("reset", "--project"),
        )
        for words in commands:
            with self.subTest(command=" ".join(words)):
                answer = self.json(*words)
                self.assertEqual(answer["layer"], "project" if "--project" in words else "user")
        found = config.resolve(self.repo)
        self.assertEqual(found.values["models.mode"], "auto")
        self.assertIs(found.values["models.return_preferred"], False)
        self.assertEqual(found.merge_method(), "squash")
        self.assertEqual(found.target_checks(), "required")
        self.assertEqual(found.loop()["fix_rounds"], 4)
        self.assertEqual(found.origins["limits.fix_rounds"], "project")
        self.assertEqual((found.values["roles.reviewer"], found.origins["roles.reviewer"]),
                         (["fable", "opus", "sonnet"], "default"))

    def test_the_review_settings_from_the_command_line(self) -> None:
        """P11: set, menu 7, show, diff, validate and reset, as the documents name them."""
        for words in (
            ("set", "review.routing", "fixed"), ("set", "review.routing", "adaptive", "--project"),
            ("set", "review.prefer_different", "off"), ("set", "review.second_pass", "off", "--project"),
            ("set", "review.simple", "sonnet,opus"), ("set", "review.normal", "opus,fable"),
            ("set", "review.complex", "fable,opus"), ("set", "review.sensitive", "fable,opus", "--project"),
            ("set", "review.max_rounds", "3"), ("set", "review.minor_rounds", "0"),
            ("set", "review.suggestions", "ignore"), ("menu", "7", "review.style", "report"),
            ("menu", "7", "review.max_rounds", "5", "--project"),
        ):
            with self.subTest(command=" ".join(words)):
                answer = self.json(*words)
                self.assertEqual(answer["layer"], "project" if "--project" in words else "user")
                self.assertEqual(answer["takes_effect"], "next run")
                self.assertTrue(answer["changes"])
        shown = self.json("show")["settings"]
        self.assertEqual(shown["review.routing"], {"value": "adaptive", "origin": "project"})
        self.assertEqual(shown["review.max_rounds"], {"value": 5, "origin": "project"})
        self.assertEqual(shown["review.style"], {"value": "report", "origin": "user"})
        out = self.run_cli("diff")[1]
        self.assertIn("review.max_rounds = 3   (default: 4)", out)
        self.assertIn("review.second_pass = off   (default: on)", out)
        checked = self.json("validate")
        self.assertEqual(len(checked["notes"]), 1, checked["notes"])  # five rounds, and the limits end after four
        self.json("reset", "review.max_rounds", "--project")
        self.assertEqual(self.json("show")["settings"]["review.max_rounds"], {"value": 3, "origin": "user"})
        self.json("menu", "8", "review.max_rounds")
        self.assertEqual(self.json("show")["settings"]["review.max_rounds"], {"value": 4, "origin": "default"})
        for words in (("set", "review.max_rounds", "0"), ("set", "review.max_rounds", "none"),
                      ("menu", "7", "review.routing", "off"), ("set", "review.critical", "ignore"),
                      ("set", "review.sensitive", "none")):
            with self.subTest(refused=words):
                self.assertEqual(self.json(*words, code=1)["error"]["code"], "CONFIG_INVALID")

    def test_set_says_what_changed_where_and_when(self) -> None:
        answer = self.json("set", "limits.fix_rounds", "4")
        self.assertEqual(answer["action"], "set")
        self.assertEqual(answer["changes"], [{"key": "limits.fix_rounds", "old": None, "new": 4}])
        self.assertEqual((answer["layer"], answer["takes_effect"], answer["revision"]), ("user", "next run", 1))
        self.assertEqual(answer["path"], str(self.home / config.USER_FILE))
        code, out, _ = self.run_cli("set", "limits.fix_rounds", "5", "--project")
        self.assertEqual(code, 0)
        self.assertEqual(out.splitlines(), [
            "limits.fix_rounds: not set -> 5",
            "Scope: project layer (this project only)",
            "Takes effect: next run. An active run keeps what it started with.",
        ])
        code, out, _ = self.run_cli("set", "limits.fix_rounds", "6")
        self.assertIn("limits.fix_rounds: 4 -> 6", out)
        self.assertIn("Scope: user layer (your preference for every project)", out)
        self.assertIn("Note: the project layer overrides limits.fix_rounds for this project", out)
        # A complete command needs no second step: the value is stored.
        self.assertEqual(self.stored(), {"limits.fix_rounds": 6})

    def test_a_refusal_is_one_json_object_and_exit_1(self) -> None:
        for words in (("set", "limits.fix_rounds", "99"), ("set", "no.such", "1"), ("set", "models.mode", "strict"),
                      ("reset", "no.such"), ("set", "models.priority", "opus;id")):
            with self.subTest(words=words):
                answer = self.json(*words, code=1)
                self.assertEqual(set(answer), {"ok", "error"})
                self.assertEqual(set(answer["error"]), {"code", "message", "problems"})
                self.assertEqual(answer["error"]["code"], "CONFIG_INVALID")
                self.assertTrue(answer["error"]["problems"])
        code, out, err = self.run_cli("set", "limits.fix_rounds", "99")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("gvidanto: CONFIG_INVALID: limits.fix_rounds: not a valid value; nothing was changed", err)
        self.assertIn("  - limits.fix_rounds: expected a whole number from 1 to 20", err)
        self.assertFalse(self.home.exists())

    def test_project_writes_outside_git_are_refused(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        answer = self.json("set", "recovery.auto", "off", "--project", repo=plain, code=1)
        self.assertEqual(answer["error"]["code"], "CONFIG_REFUSED")
        self.assertIn("not a Git repository", answer["error"]["message"])
        self.assertEqual(self.json("reset", "--project", repo=plain, code=1)["error"]["code"], "CONFIG_REFUSED")
        self.assertFalse(self.home.exists())
        self.json("set", "recovery.auto", "off", repo=plain)
        self.assertEqual(self.stored(), {"recovery.auto": False})

    def test_a_project_directory_that_is_not_one_is_refused(self) -> None:
        (self.tmp / "file.txt").write_text("x", encoding="utf-8")
        for place in (self.tmp / "missing", self.tmp / "file.txt", Path(str(self.tmp) + "/a\nb")):
            with self.subTest(place=str(place)):
                answer = self.json("show", repo=place, code=1)
                self.assertEqual(answer["error"]["code"], "PROJECT")
                self.assertNotIn("\n", answer["error"]["message"])
        self.assertFalse(self.home.exists())

    def test_reset_of_a_layer_needs_the_token_of_its_preview(self) -> None:
        self.json("set", "limits.fix_rounds", "4")
        self.json("set", "reports.detail", "brief", "--project")
        preview = self.json("reset")
        self.assertTrue(preview["preview"])
        self.assertEqual(preview["layer"], "user")
        self.assertEqual(preview["settings"], {"limits.fix_rounds": 4})
        self.assertEqual(self.stored(), {"limits.fix_rounds": 4})
        self.assertEqual(self.json("reset", "--confirm", "0" * 16, code=1)["error"]["code"], "CONFIG_CONFLICT")
        self.assertEqual(self.json("reset", "--confirm", "x; rm", code=1)["error"]["code"], "CONFIG_CONFLICT")
        # The token of the user layer does not reset the project layer.
        self.assertEqual(self.json("reset", "--project", "--confirm", preview["token"], code=1)["error"]["code"],
                         "CONFIG_CONFLICT")
        self.assertEqual(preview["command"].split(), ["config", "reset", "--user", "--confirm", preview["token"]])
        done = self.json(*preview["command"].split()[1:])
        self.assertTrue(done["removed"])
        self.assertFalse((self.home / config.USER_FILE).exists())
        self.assertEqual(config.resolve(self.repo).values["reports.detail"], "brief")

    def test_wrong_usage_is_exit_2_and_changes_nothing(self) -> None:
        for words in (
            ("frobnicate",), ("set",), ("set", "limits.fix_rounds"), ("set", "limits.fix_rounds", "4", "5"),
            ("show", "more"), ("diff", "x"), ("validate", "x"), ("reset", "a", "b"), ("show", "--project"),
            ("--user",), ("diff", "--user"), ("set", "limits.fix_rounds", "4", "--project", "--user"),
            ("set", "limits.fix_rounds", "4", "--confirm", "0" * 16), ("reset", "limits.fix_rounds", "--confirm", "0" * 16),
            ("show", "--confirm", "0" * 16), ("menu",), ("menu", "9"), ("menu", "0"), ("menu", "x"),
            ("menu", "1", "auto"), ("menu", "2", "opus", "sonnet"), ("menu", "7", "limits.fix_rounds"),
            ("menu", "8", "a", "b"), ("set", "limits.fix_rounds", "4", "--force"), ("set", "--force", "4"),
        ):
            with self.subTest(words=words):
                code, out, err = self.run_cli(*words)
                self.assertEqual((code, out), (2, ""), err)
                self.assertTrue(err.startswith("gvidanto: "))
        self.assertFalse(self.home.exists())

    def test_run_raises_usage_errors_for_the_launcher_to_report(self) -> None:
        args = configcli.build_parser().parse_args(["config", "set", "--repo", str(self.repo)])
        with self.assertRaises(UsageError):
            configcli.run(args)

    def test_register_adds_the_command_to_any_parser(self) -> None:
        parser = argparse.ArgumentParser(prog="x")
        added = configcli.register(parser.add_subparsers(dest="command"))
        self.assertEqual({option for action in added._actions for option in action.option_strings},
                         {"-h", "--help", "--repo", "--project", "--user", "--global", "--confirm", "--json"})
        args = parser.parse_args(["config", "set", "reports.detail", "brief", "--repo", str(self.repo), "--json"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(configcli.run(args), 0)
        self.assertTrue(json.loads(out.getvalue())["ok"])
        # The form of the skill: the options after ``config`` and nothing else.
        args = parser.parse_args(["config", "--repo", str(self.repo), "--json"])
        self.assertEqual(args.words, [])


class DocumentedCommandsTest(CliCase):
    """The commands the README and the guide show, run one by one with the launcher in a process of its own."""

    LINE = re.compile(r"^/gvidanto:config(?P<words>(?: [A-Za-z0-9_.,-]+)*) *(?:#.*)?$", re.MULTILINE)

    def test_every_command_the_documents_show_is_accepted(self) -> None:
        seen: list[str] = []
        for name in ("README.md", "docs/GUIDE.md"):
            for found in self.LINE.finditer((_support.ROOT / name).read_text(encoding="utf-8")):
                if found["words"] not in seen:
                    seen.append(found["words"])
        self.assertTrue(any("review." in words for words in seen), seen)
        for line in seen:
            words = line.split()
            # The skill passes a number of the menu on as ``config menu N``.
            arguments = ["menu", *words] if words and words[0].isdigit() else words
            with self.subTest(command="/gvidanto:config" + line):
                done = _support.run_launcher("config", *arguments, "--repo", str(self.repo), "--json", cwd=self.tmp)
                self.assertEqual((done.returncode, done.stderr), (0, b""), done.stdout)
                answer = json.loads(done.stdout.decode("utf-8"))
                self.assertTrue(answer["ok"])
                if arguments[:1] == ["set"] or arguments[:1] == ["menu"] and len(arguments) > 2:
                    self.assertEqual((answer["action"], answer["takes_effect"]), ("set", "next run"))
        self.assertEqual(config.validate(self.repo)["problems"], [])


class MenuTest(CliCase):
    def test_a_menu_choice_and_the_direct_command_call_the_same_function(self) -> None:
        pairs = (
            (("menu", "1"), ("set", "models.mode", "auto")),
            (("menu", "2", "opus,sonnet"), ("set", "models.priority", "opus,sonnet")),
            (("menu", "3", "opus", "--project"), ("set", "models.strict", "opus", "--project")),
            (("menu", "4", "off"), ("set", "recovery.auto", "off")),
            (("menu", "5", "squash"), ("set", "workflow.merge_method", "squash")),
            (("menu", "6", "brief"), ("set", "reports.detail", "brief")),
            (("menu", "7", "limits.fix_rounds", "4", "--project"), ("set", "limits.fix_rounds", "4", "--project")),
        )
        for menu, direct in pairs:
            with self.subTest(menu=menu):
                with mock.patch.object(config, "set_value", return_value={"ok": True, "text": "x"}) as called:
                    self.assertEqual(self.run_cli(*menu)[0], 0)
                    self.assertEqual(self.run_cli(*direct)[0], 0)
                self.assertEqual(len(called.call_args_list), 2)
                self.assertEqual(called.call_args_list[0], called.call_args_list[1])
                self.assertEqual(called.call_args_list[0].args, (direct[1], direct[2]))
        with mock.patch.object(config, "reset_key", return_value={"ok": True, "text": "x"}) as called:
            self.run_cli("menu", "8", "limits.fix_rounds", "--project")
            self.run_cli("reset", "limits.fix_rounds", "--project")
        self.assertEqual(called.call_args_list[0], called.call_args_list[1])
        self.assertEqual(called.call_args_list[0].kwargs["layer"], "project")
        self.assertFalse(self.home.exists())

    def test_a_menu_choice_is_validated_like_the_command(self) -> None:
        self.assertEqual(self.json("menu", "3", "gpt", code=1), self.json("set", "models.strict", "gpt", code=1))
        self.assertEqual(self.json("menu", "7", "no.such", "1", code=1), self.json("set", "no.such", "1", code=1))
        self.assertEqual(self.json("menu", "7", "limits.fix_rounds", "99", code=1)["error"]["code"], "CONFIG_INVALID")
        self.assertEqual(self.json("menu", "8", "no.such", code=1)["error"]["code"], "CONFIG_INVALID")
        self.assertFalse(self.home.exists())
        answer = self.json("menu", "2", "opus,sonnet")
        self.assertEqual(answer["action"], "set")
        self.assertEqual(self.stored(), {"models.mode": "custom", "models.priority": ["opus", "sonnet"]})

    def test_a_choice_without_its_value_explains_and_changes_nothing(self) -> None:
        for number, key in ((2, "models.priority"), (3, "models.strict"), (4, "recovery.auto"),
                            (5, "workflow.merge_method"), (6, "reports.detail")):
            with self.subTest(number=number):
                answer = self.json("menu", str(number))
                self.assertTrue(answer["needs_value"])
                self.assertEqual(answer["key"], key)
                self.assertIn("nothing was changed", answer["text"])
                self.assertIn(config.expected(key), answer["text"])
        advanced = self.json("menu", "7")
        self.assertEqual([item["key"] for item in advanced["settings"]], list(config.ADVANCED_KEYS))
        self.assertIn("recovery.cooldown_minutes   60 [default]   accepts a whole number from 15 to 1440",
                      advanced["text"])
        self.assertIn("review.max_rounds           4 [default]   accepts a whole number from 1 to 31", advanced["text"])
        self.assertIn("No setting lets a critical, major, security, rights, data-loss or required-criterion finding "
                      "pass", advanced["text"])
        self.assertIn("cannot switch the model of the Manager's session", advanced["text"])
        resettable = self.json("menu", "8")
        self.assertIn("user: nothing is set", resettable["text"])
        self.assertIn("A reset never removes a run, a schedule or the other layer.", resettable["text"])
        self.assertFalse(self.home.exists())

    def test_the_menu_covers_every_key(self) -> None:
        direct = {key for _, key, _, _ in config.MENU.values() if key is not None}
        self.assertEqual(direct | set(config.ADVANCED_KEYS) | set(config.MODEL_CHOICE), set(config.KEYS))
        self.assertLessEqual(len(config.MENU), 8)
        self.assertEqual(sorted(config.MENU), list(range(1, len(config.MENU) + 1)))


class LauncherShapeTest(CliCase):
    def test_the_module_runs_in_a_child_interpreter_with_its_own_home(self) -> None:
        import subprocess
        import sys

        env = dict(os.environ, **{config.HOME_VARIABLE: str(self.tmp / "other")})
        code = "import sys; from gvidanto import configcli; sys.exit(configcli.main(sys.argv[1:]))"
        done = subprocess.run(
            [sys.executable, "-c", code, "config", "set", "reports.detail", "brief", "--repo", str(self.repo), "--json"],
            cwd=str(_support.ROOT), env=env, capture_output=True, check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(json.loads(done.stdout.decode("utf-8"))["ok"])
        self.assertTrue((self.tmp / "other" / config.USER_FILE).is_file())
        self.assertFalse(self.home.exists())


if __name__ == "__main__":
    unittest.main()
