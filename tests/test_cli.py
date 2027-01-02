"""The launcher works from any directory, path and console encoding (P0-AC3, P0-AC8)."""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import _support  # noqa: F401
from _support import ROOT, real_git, run_launcher

from gvidanto import __version__, cli, models, scripted, workspace

PACKAGE_PARTS = (".claude-plugin", "agents", "gvidanto", "scripts", "skills")

#: Checks whose result depends on the tools installed on the test machine.
TOOL_CHECKS = {"env.git", "env.gh"}


def copy_package(destination: Path) -> Path:
    """Copy only what an installation contains, without caches."""
    for part in PACKAGE_PARTS:
        shutil.copytree(ROOT / part, destination / part, ignore=shutil.ignore_patterns("__pycache__"))
    return destination


class LauncherTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="gvidanto cli ")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_version_from_an_unrelated_directory(self) -> None:
        done = run_launcher("version", cwd=self.tmp)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.decode("utf-8").strip(), f"gvidanto {__version__}")

    def test_version_as_json_names_the_version_and_the_state_schema_and_reads_no_project(self) -> None:
        """The skill ``version``: what tells two copies of the plugin apart, from a folder that is no project."""
        from gvidanto import state

        done = run_launcher("version", "--json", cwd=self.tmp)
        self.assertEqual(done.returncode, 0, done.stderr)
        found = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual((found["ok"], found["version"], found["state_schema"]), (True, __version__, state.SCHEMA))
        for part in (f"Gvidanto {__version__}", f"state schema {state.SCHEMA}", "a later version is refused"):
            self.assertIn(part, found["text"])
        self.assertNotIn("latest", found["text"])
        self.assertEqual(sorted(found), ["ok", "state_schema", "text", "version"])
        self.assertEqual(list(self.tmp.iterdir()), [])  # nothing was written where it ran

    def test_a_disk_that_cannot_be_written_is_no_internal_error(self) -> None:
        said = io.StringIO()
        full = mock.Mock(side_effect=OSError(28, "No space left on device", "/somewhere/private"))
        with mock.patch.dict(cli._COMMANDS, {"version": full}), contextlib.redirect_stderr(said):
            self.assertEqual(cli.main(["version"]), 1)
        self.assertIn("FILE_SYSTEM: No space left on device", said.getvalue())
        self.assertNotIn("private", said.getvalue())

    def test_every_command_with_json_answers_a_disk_that_cannot_be_written_with_one_object(self) -> None:
        import argparse

        parser = cli.build_parser()
        commands = next(item for item in parser._actions if isinstance(item, argparse._SubParsersAction)).choices
        asked = [name for name, made in commands.items()
                 if name != "hook" and "--json" in made._option_string_actions]  # a hook never fails a session
        self.assertGreater(len(asked), 20)
        for name in asked:
            for number, words, advice in (
                (28, "No space left on device", "free some space there"),
                (30, "Read-only file system", "make the place writable"),
            ):
                with self.subTest(command=name, error=number):
                    out, said = io.StringIO(), io.StringIO()
                    given = argparse.Namespace(command=name, json=True)
                    full = mock.Mock(side_effect=OSError(number, words, "/somewhere/private"))
                    with mock.patch.object(argparse.ArgumentParser, "parse_args", return_value=given), \
                            mock.patch.dict(cli._COMMANDS, {name: full}), \
                            contextlib.redirect_stdout(out), contextlib.redirect_stderr(said):
                        self.assertEqual(cli.main([name, "--json"]), 1)
                    self.assertEqual(json.loads(out.getvalue()), {"ok": False, "error": {
                        "code": "FILE_SYSTEM", "message": f"{words}; nothing more was done; {advice} and run the command again",
                        "problems": []}})
                    self.assertEqual(said.getvalue(), "")

    @unittest.skipIf(os.name == "nt", "a limit on the size of a file is a POSIX matter")
    def test_a_real_process_that_can_write_no_file_answers_with_json(self) -> None:
        import resource

        from _support import real_git

        project = self.tmp / "project"
        project.mkdir()
        real_git(project, "init", "--quiet", "--initial-branch=main")
        done = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "gvidanto.py"), "config", "set", "reports.detail", "brief", "--json"],
            cwd=project, capture_output=True, timeout=60,
            env={**os.environ, "GVIDANTO_CONFIG_HOME": str(self.tmp / "settings"), "PYTHONDONTWRITEBYTECODE": "1"},
            preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0)),
        )
        self.assertEqual(done.returncode, 1, done.stderr)
        found = json.loads(done.stdout)
        self.assertFalse(found["ok"])
        self.assertNotIn(str(self.tmp), done.stdout.decode() + done.stderr.decode())
        self.assertNotIn("Traceback", done.stderr.decode())

    @unittest.skipUnless(os.path.exists("/dev/full"), "a full device exists on Linux only")
    def test_an_answer_that_goes_to_a_full_disk_ends_with_a_line_and_no_traceback(self) -> None:
        with open("/dev/full", "wb") as full:
            done = subprocess.run([sys.executable, str(ROOT / "scripts" / "gvidanto.py"), "version", "--json"],
                                  stdout=full, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertIn(b"FILE_SYSTEM: No space left on device", done.stderr)
        self.assertNotIn(b"Traceback", done.stderr)

    def test_version_flag(self) -> None:
        done = run_launcher("--version", cwd=self.tmp)
        self.assertEqual(done.returncode, 0)
        self.assertIn(__version__, done.stdout.decode("utf-8"))

    def test_actions_as_json(self) -> None:
        done = run_launcher("actions", "--json", cwd=self.tmp)
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual(data["fields"], ["action", "reason", "phase_id", "expected_revision", "inputs"])
        names = [item["action"] for item in data["actions"]]
        self.assertIn("MERGE_CHECK", names)
        self.assertEqual(len(names), len(set(names)))

    def test_no_command_and_unknown_command_are_usage_errors(self) -> None:
        self.assertEqual(run_launcher(cwd=self.tmp).returncode, cli.EXIT_USAGE)
        done = run_launcher("frobnicate", cwd=self.tmp)
        self.assertEqual(done.returncode, cli.EXIT_USAGE)
        self.assertIn(b"gvidanto:", done.stderr)
        self.assertEqual(run_launcher("doctor", "--no-such-flag", cwd=self.tmp).returncode, cli.EXIT_USAGE)

    def test_installed_copy_in_a_path_with_spaces_and_unicode(self) -> None:
        """The module is found relative to the launcher, not the current directory."""
        install = copy_package(self.tmp / "plug in каталог")
        project = self.tmp / "some project"
        project.mkdir()
        done = run_launcher(
            "doctor", "--offline", "--json", "--repo", str(project),
            cwd=self.tmp, launcher=install / "scripts" / "gvidanto.py",
        )
        data = json.loads(done.stdout.decode("utf-8"))
        # The exit code depends on which tools this machine has; the test is about the paths.
        self.assertLessEqual(set(data["blocking"]), TOOL_CHECKS, done.stderr.decode("utf-8", "replace"))
        self.assertEqual(done.returncode, cli.EXIT_BLOCKED if data["blocking"] else cli.EXIT_OK)
        manifest = next(item for item in data["capabilities"] if item["id"] == "plugin.manifest")
        self.assertEqual(manifest["status"], "PASS")
        self.assertTrue(Path(manifest["data"]["root"]).samefile(install))
        self.assertEqual(data["mutations"], 0)

    def test_running_writes_nothing_into_the_installation(self) -> None:
        install = copy_package(self.tmp / "installed")
        before = sorted(str(p.relative_to(install)) for p in install.rglob("*"))
        for arguments in (["version"], ["actions"], ["doctor", "--offline", "--repo", str(self.tmp)]):
            run_launcher(*arguments, cwd=self.tmp, launcher=install / "scripts" / "gvidanto.py")
        after = sorted(str(p.relative_to(install)) for p in install.rglob("*"))
        self.assertEqual(after, before)

    def test_current_directory_named_like_the_package_does_not_shadow_it(self) -> None:
        trap = self.tmp / "trap"
        (trap / "gvidanto").mkdir(parents=True)
        (trap / "gvidanto" / "__init__.py").write_text("raise RuntimeError('wrong package')\n", encoding="utf-8")
        (trap / "gvidanto.py").write_text("raise RuntimeError('wrong module')\n", encoding="utf-8")
        done = run_launcher("version", cwd=trap)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.decode("utf-8").strip(), f"gvidanto {__version__}")

    def test_output_is_utf8_even_with_a_legacy_console_encoding(self) -> None:
        project = self.tmp / "проект ü"
        project.mkdir()
        real_git(project, "init", "--quiet", "--initial-branch=main")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "ascii"
        env.pop("PYTHONUTF8", None)
        done = run_launcher("doctor", "--offline", "--repo", str(project), cwd=self.tmp, env=env)
        text = done.stdout.decode("utf-8")
        self.assertIn("проект ü", text)
        self.assertIn("·", text)

    def test_doctor_in_a_real_repository_without_remote_reports_a_blocker(self) -> None:
        project = self.tmp / "local only"
        project.mkdir()
        real_git(project, "init", "--quiet", "--initial-branch=main")
        (project / "a.txt").write_text("x\n", encoding="utf-8")
        real_git(project, "add", "a.txt")
        real_git(project, "commit", "--quiet", "-m", "first")
        done = run_launcher("doctor", "--offline", "--json", "--repo", str(project), cwd=self.tmp)
        self.assertEqual(done.returncode, cli.EXIT_BLOCKED)
        data = json.loads(done.stdout.decode("utf-8"))
        self.assertIn("project.remote", data["blocking"])
        self.assertLessEqual(set(data["blocking"]) - {"project.remote"}, TOOL_CHECKS)
        self.assertTrue(Path(data["project"]["root"]).samefile(project))

    def test_own_directory_is_refused_unless_confirmed(self) -> None:
        # A copy with its own repository, so that the test does not depend
        # on how the sources under test were obtained.
        plugin = copy_package(self.tmp / "own copy")
        real_git(plugin, "init", "--quiet", "--initial-branch=main")
        launcher = plugin / "scripts" / "gvidanto.py"
        done = run_launcher("doctor", "--offline", "--json", "--repo", str(plugin), cwd=self.tmp, launcher=launcher)
        self.assertEqual(done.returncode, cli.EXIT_BLOCKED, done.stderr)
        data = json.loads(done.stdout.decode("utf-8"))
        self.assertIn("project.identity", data["blocking"])
        confirmed = run_launcher(
            "doctor", "--offline", "--json", "--allow-self", "--repo", str(plugin), cwd=self.tmp, launcher=launcher
        )
        self.assertNotIn("project.identity", json.loads(confirmed.stdout.decode("utf-8"))["blocking"])

    def test_copy_inside_another_repository_is_refused_as_a_target(self) -> None:
        outer = self.tmp / "outer repo"
        outer.mkdir()
        real_git(outer, "init", "--quiet", "--initial-branch=main")
        plugin = copy_package(outer / "tools" / "plug in")
        launcher = plugin / "scripts" / "gvidanto.py"
        for start in (plugin, plugin / "skills"):
            done = run_launcher("doctor", "--offline", "--json", "--repo", str(start), cwd=self.tmp, launcher=launcher)
            with self.subTest(start=start.name):
                self.assertEqual(done.returncode, cli.EXIT_BLOCKED, done.stderr)
                data = json.loads(done.stdout.decode("utf-8"))
                self.assertIn("project.identity", data["blocking"])
                self.assertNotIn("project.state", [item["id"] for item in data["capabilities"]])
        # The enclosing project itself stays an ordinary target.
        whole = run_launcher("doctor", "--offline", "--json", "--repo", str(outer), cwd=self.tmp, launcher=launcher)
        self.assertNotIn("project.identity", json.loads(whole.stdout.decode("utf-8"))["blocking"])

    def test_empty_project_and_malformed_target_are_usage_errors(self) -> None:
        for arguments in (
            ["doctor", "--offline", "--repo", ""],
            ["doctor", "--offline", "--target", "../../../../repos/octo/other/branches/main"],
            ["doctor", "--offline", "--target", "..."],
        ):
            done = run_launcher(*arguments, cwd=self.tmp)
            with self.subTest(arguments=arguments):
                self.assertEqual(done.returncode, cli.EXIT_USAGE, done.stderr)
                self.assertEqual(done.stdout, b"")
                self.assertIn(b"gvidanto:", done.stderr)

    def test_decoy_tools_in_the_project_are_not_executed(self) -> None:
        """A file named like a tool in the current directory is repository content, not a program."""
        project = self.tmp / "decoy project"
        project.mkdir()
        marker = project / "EXECUTED.txt"
        if os.name == "nt":
            for name in ("gh.cmd", "git.bat", "claude.cmd"):
                (project / name).write_text(f'@echo off\r\necho run>>"{marker}"\r\necho fake 9.9.9\r\n', encoding="ascii")
        else:
            for name in ("gh", "git", "claude"):
                path = project / name
                path.write_text(f'#!/bin/sh\necho run >> "{marker}"\necho fake 9.9.9\n', encoding="ascii")
                path.chmod(0o755)
        env = dict(os.environ)
        env.pop("NoDefaultCurrentDirectoryInExePath", None)
        env["PATH"] = os.pathsep.join(["", ".", env.get("PATH", "")])
        done = run_launcher("doctor", "--offline", "--json", cwd=project, env=env)
        self.assertFalse(marker.exists(), "a decoy from the project directory was executed")
        self.assertNotIn(b"fake 9.9.9", done.stdout)

    def test_doctor_does_not_default_to_the_plugin_directory(self) -> None:
        """Without --repo the project is the current directory, never the plugin."""
        outside = self.tmp / "not a repo"
        outside.mkdir()
        done = run_launcher("doctor", "--offline", "--json", cwd=outside)
        data = json.loads(done.stdout.decode("utf-8"))
        project = next(item for item in data["capabilities"] if item["id"] == "project.repo")
        if project["status"] == "PASS":
            # The temporary directory may itself lie inside some repository.
            self.assertFalse(Path(data["project"]["root"]).samefile(ROOT))
        else:
            self.assertEqual(project["status"], "NOT_RUN")
            self.assertIsNone(data["project"])


class InProcessTest(unittest.TestCase):
    def test_a_message_names_only_options_the_launcher_takes(self) -> None:
        """``--store-branch`` belongs to the skill, which hands it on as ``--store branch``; the launcher ends with 2 on it."""
        with tempfile.TemporaryDirectory() as place:  # no repository: the launcher takes the option and stops later
            for option in (["--store-branch"], ["--store", "branch"]):
                with contextlib.redirect_stderr(io.StringIO()) as said, contextlib.redirect_stdout(io.StringIO()):
                    self.assertNotEqual(cli.main(["start", "--repo", place, "--text", "x", "--session", "s", *option]), 0)
                self.assertEqual("unrecognized arguments" in said.getvalue(), option == ["--store-branch"])
        named = []
        for path in sorted((ROOT / "gvidanto").glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and "--store-branch" in node.value:
                    named.append((path.name, node.value.strip()))
        self.assertEqual({name for name, _ in named}, {"doctor.py", "engine.py"})
        for name, text in named:
            with self.subTest(name):
                self.assertIn("--store branch (typed as /gvidanto:start --store-branch)", text)
                self.assertEqual(text.count("--store-branch"), 1)

    def test_the_help_of_answer_says_which_answer_allows_a_merge(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            cli.main(["answer", "--help"])
        text = " ".join(out.getvalue().split()).replace("accept- ", "accept-")
        self.assertIn("accept-unreported lets it be merged without a remote result, once", text)
        self.assertIn("the only answer that allows a merge", text)
        self.assertNotIn("allows a merge, drops", text)

    def test_main_returns_usage_code_without_raising(self) -> None:
        self.assertEqual(cli.main(["doctor", "--bogus"]), cli.EXIT_USAGE)

    def test_parser_lists_the_commands(self) -> None:
        text = cli.build_parser().format_help()
        for name in ("doctor", "actions", "version"):
            self.assertIn(name, text)


# -- the commands of a run ----------------------------------------------------------

#: Git settings that keep the user's and the machine's configuration out of a test.
ISOLATION = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}

REQUEST = "Add a farewell function next to greet"
FILES = {"README.md": "# Example reports\n", "app.py": "def greet(name):\n    return 'Hello, ' + name\n"}

SURVEY = {
    "understanding": "A farewell function is added next to greet.",
    "questions": [
        {
            "id": "Q1",
            "text": "Which farewell text is wanted?",
            "options": [
                {"id": "short", "text": "Bye", "consequence": "A short text."},
                {"id": "long", "text": "Goodbye", "consequence": "A longer text."},
            ],
        }
    ],
}
ANSWERS = {"answers": [{"id": "Q1", "quote": "the short one", "choice": "short"}], "language": "en"}
PLAN = {
    "goal": "The example app can say goodbye.",
    "phases": [
        {
            "id": "P1",
            "title": "Add the farewell",
            "result": "app.bye exists",
            "boundaries": "only app.py",
            "criteria": [{"id": "P1-AC1", "text": "bye(name) returns 'Bye, <name>'"}],
        }
    ],
    "coverage": [{"requirement": "Q1: the short text", "phase": "P1", "criteria": ["P1-AC1"]}],
}


def files_of(directory: Path) -> dict[str, bytes]:
    """Every file and directory below ``directory`` outside ``.git``."""
    found: dict[str, bytes] = {}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory)
        if relative.parts[0] == ".git":
            continue
        found[relative.as_posix()] = b"" if path.is_dir() else path.read_bytes()
    return found


class RunCommandTest(unittest.TestCase):
    """``start``, ``step``, ``submit``, ``status``, ``pause``, ``resume`` and ``order``.

    The commands run in this process, on a real Git project with a bare
    ``origin`` on this machine. Pull requests are simulated; nothing is sent.
    """

    def setUp(self) -> None:
        isolation = mock.patch.dict(os.environ, ISOLATION)
        isolation.start()
        self.addCleanup(isolation.stop)
        self._tmp = tempfile.TemporaryDirectory(prefix="gvidanto cli é ")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.project = workspace.create_sandbox(self.tmp / "box", FILES).project

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def call(self, command: str, *args: str) -> dict[str, Any]:
        """A command that must succeed; its JSON answer."""
        code, out, err = self.run_cli(command, "--repo", str(self.project), *args, "--json")
        self.assertEqual(code, cli.EXIT_OK, out + err)
        self.assertEqual(err, "")
        answer = json.loads(out)
        self.assertIs(answer["ok"], True)
        self.assertEqual(sorted(answer), ["action", "actor", "guide", "ok", "role", "state", "text"])
        return answer

    def refused(self, code_name: str, command: str, *args: str) -> dict[str, Any]:
        """A command the module must refuse: exit 1 and one JSON error on standard output."""
        code, out, err = self.run_cli(command, "--repo", str(self.project), *args, "--json")
        self.assertEqual(code, cli.EXIT_BLOCKED, out + err)
        self.assertEqual(err, "")
        answer = json.loads(out)
        self.assertIs(answer["ok"], False)
        self.assertEqual(sorted(answer), ["error", "ok"])
        self.assertEqual(sorted(answer["error"]), ["code", "message", "problems"])
        self.assertEqual(answer["error"]["code"], code_name)
        self.assertIsInstance(answer["error"]["problems"], list)
        return answer["error"]

    def write(self, relative: str, value: Any) -> str:
        path = self.project / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        text = value if isinstance(value, str) else json.dumps(value)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        return relative

    def hand_in(self, answer: dict[str, Any], payload: Any) -> dict[str, Any]:
        """Do what the guide says: write the result file, then run the issued arguments."""
        inputs = answer["action"]["inputs"]
        args = inputs["submit_args"]
        self.assertEqual(args[0], "submit")
        self.assertEqual(args[-1], "--json")
        if payload is not None:
            Path(inputs["result_file"]).write_text(json.dumps(payload), encoding="utf-8")
        return self.call(args[0], *args[1:-1])

    def start(self, *options: str) -> dict[str, Any]:
        return self.call("start", "--text", REQUEST, "--simulate", "--project", "demo-1", *options)

    def test_a_plan_only_run_through_every_command(self) -> None:
        def check_outcome(expected: str) -> None:
            for command in ("history", "report"):
                code, out, err = self.run_cli(command, "--repo", str(self.project), "--json")
                self.assertEqual(code, cli.EXIT_OK, out + err)
                result = json.loads(out)
                self.assertEqual(result.get("report", result)["runs"][0]["outcome"], expected)

        answer = self.start("--plan-only", "--language", "en")
        check_outcome("in_progress")
        self.assertEqual(answer["action"]["action"], "SURVEY")
        self.assertEqual((answer["actor"], answer["role"]), ("agent", "planner"))
        self.assertEqual(answer["state"]["project_id"], "demo-1")
        self.assertEqual(answer["state"]["language"], "en")
        self.assertTrue(any("exactly this command" in line for line in answer["guide"]))
        self.assertTrue(Path(answer["action"]["inputs"]["brief_file"]).is_file())

        # ``step`` and a second ``start`` repeat the action; they change nothing.
        before = files_of(self.project / ".gvidanto" / "projects")
        self.assertEqual(self.call("step")["action"], answer["action"])
        again = self.start("--plan-only", "--language", "en")
        self.assertEqual(again["action"]["expected_revision"], answer["action"]["expected_revision"])
        self.assertEqual(files_of(self.project / ".gvidanto" / "projects"), before)

        answer = self.hand_in(answer, SURVEY)
        self.assertEqual(answer["action"]["action"], "ASK_OWNER")
        self.assertEqual([item["id"] for item in answer["action"]["inputs"]["questions"]], ["Q1"])

        paused = self.call("pause")
        check_outcome("paused")
        self.assertEqual(paused["action"]["action"], "NONE")
        self.assertEqual(self.call("status")["action"]["action"], "NONE")
        resumed = self.call("resume")
        self.assertEqual(resumed["action"]["action"], "ASK_OWNER")
        self.assertEqual([item["id"] for item in resumed["action"]["inputs"]["questions"]], ["Q1"])
        # ``resume`` can carry the language the user writes in now, in a file, and nothing else.
        self.assertEqual(resumed["state"]["language"], "en")
        switched = self.call("resume", "--result-file", self.write("inbox/language.json", {"language": "pt-BR"}))
        self.assertEqual((switched["action"]["action"], switched["state"]["language"]), ("ASK_OWNER", "pt-BR"))
        refused = self.refused(
            "INVALID", "resume", "--result-file", self.write("inbox/language.json", {"language": "de", "quote": "yes"})
        )
        self.assertIn("language", refused["message"])
        resumed = self.call("resume")
        self.assertEqual(resumed["state"]["language"], "pt-BR")

        answer = self.hand_in(resumed, ANSWERS)
        self.assertEqual(answer["action"]["action"], "PLAN")
        answer = self.hand_in(answer, PLAN)
        self.assertEqual(answer["action"]["action"], "PLAN_REVIEW")
        answer = self.hand_in(answer, scripted.plan_review(answer["action"]["inputs"]))
        self.assertEqual(answer["action"]["action"], "SHOW_PLAN")
        check_outcome("in_progress")
        # The plan is read and changed by the command: a technical change is taken, another one needs the owner.
        code, out, _ = self.run_cli("replan", "--repo", str(self.project), "--show")
        found = json.loads(out)
        self.assertEqual((code, found["version"]), (0, 1))
        revision = str(found["revision"])
        found["plan"]["phases"][0]["subtasks"] = ["split the helper"]
        change = self.write("inbox/change.json", {"reason": "smaller steps", "plan": found["plan"]})
        answer = self.call("replan", "--revision", revision, "--result-file", change)
        self.assertEqual((answer["action"]["action"], answer["action"]["inputs"]["replanned"]), ("SHOW_PLAN", 2))
        found["plan"]["phases"][0]["title"] = "Another scope"
        change = self.write("inbox/change.json", {"reason": "another scope", "plan": found["plan"]})
        refused = self.refused("APPROVAL_NEEDED", "replan", "--revision", str(answer["action"]["expected_revision"]),
                               "--result-file", change)
        self.assertIn("needs the owner", refused["problems"][0])
        self.assertIn("--empty", answer["action"]["inputs"]["submit_args"])
        answer = self.hand_in(answer, None)
        self.assertEqual(answer["action"]["action"], "NONE")

        # Only a plan was asked for: the run waits for the owner's order.
        check_outcome("planned")
        order = answer["action"]["inputs"]["order_args"]
        self.assertEqual(order[:2], ["order", "--execute"])
        self.assertEqual(self.call("step")["action"]["action"], "NONE")
        Path(answer["action"]["inputs"]["result_file"]).write_text(
            json.dumps({"quote": "yes, carry the plan out"}), encoding="utf-8"
        )
        # Until the order, no branch and no work tree were made.
        self.assertEqual(real_git(self.project, "branch", "--list", "gvidanto/*").strip(), "")
        answer = self.call(order[0], *order[1:-1])
        # The order makes the run one that executes: manual operation or wake-ups is decided now (D-098).
        self.assertEqual(answer["action"]["action"], "ASK_OWNER")
        self.assertEqual([item["id"] for item in answer["action"]["inputs"]["questions"]], ["G-background"])
        self.assertEqual(real_git(self.project, "branch", "--list", "gvidanto/*").strip(), "")
        manual = {"answers": [{"id": "G-background", "quote": "I continue it myself", "choice": "refuse"}]}
        answer = self.hand_in(answer, manual)
        self.assertEqual((answer["action"]["action"], answer["action"]["phase_id"]), ("IMPLEMENT", "P1"))
        self.assertTrue(Path(answer["action"]["inputs"]["worktree"]).is_dir())
        self.assertIn("gvidanto/demo-1/p1", real_git(self.project, "branch", "--list", "gvidanto/*"))
        status = self.call("status")
        self.assertEqual(status["action"]["action"], "IMPLEMENT")
        self.assertIs(status["action"]["inputs"]["read_only"], True)
        self.assertNotIn("submit_args", status["action"]["inputs"])
        # A command line started by hand pushes nowhere: the bare origin has no new branch.
        origin = self.tmp / "box" / "origin.git"
        self.assertEqual(real_git(self.tmp, f"--git-dir={origin}", "branch", "--list", "gvidanto/*").strip(), "")

    def test_a_conflicting_start_names_the_differences(self) -> None:
        self.start()
        error = self.refused("RUN_CONFLICT", "start", "--text", REQUEST, "--plan-only")
        self.assertEqual([item.partition(":")[0] for item in error["problems"]], ["simulation", "plan only"])

    def test_the_session_that_started_a_run_holds_it(self) -> None:
        first = self.start("--session", "session-one")
        self.assertIn("--session session-one", " ".join(first["guide"]))
        error = self.refused("LEASE_HELD", "step", "--session", "session-two")
        self.assertIn("session-one", error["message"])
        self.assertEqual(self.call("step", "--session", "session-one")["action"], first["action"])
        # The owner may ask for a pause from any session; it is stored and the status is shown.
        paused = self.call("pause", "--session", "session-two")
        self.assertEqual((paused["action"]["action"], paused["state"]["wait"]), ("NONE", "PAUSED"))
        for bad in ("not valid", "", " ", "${CLAUDE_SESSION_ID}"):
            with self.subTest(bad=bad):
                code, out, err = self.run_cli("step", "--repo", str(self.project), "--session", bad, "--json")
                self.assertEqual(code, cli.EXIT_USAGE, out + err)

    def test_the_usage_limit_is_recorded_and_only_resume_continues(self) -> None:
        first = self.start("--session", "session-one")
        self.assertEqual(first["action"]["action"], "SURVEY")
        for bad in ("tomorrow", "2000-01-01T00:00:00Z"):
            with self.subTest(until=bad):
                self.refused("INVALID", "limit", "--until", bad)
        # The session at the limit gives the run back; nothing new is issued and nothing wakes the run.
        limited = self.call("limit", "--until", "2099-01-31T18:00:00Z", "--session", "session-one")
        self.assertEqual((limited["action"]["action"], limited["state"]["wait"]), ("NONE", "WAIT_LIMIT"))
        self.assertIn("2099-01-31T18:00:00Z", limited["text"])
        self.assertIn("/gvidanto:resume", limited["text"])
        self.assertEqual(self.call("step", "--session", "session-two")["action"]["action"], "NONE")
        resumed = self.call("resume", "--session", "session-two")
        self.assertEqual(resumed["action"]["action"], "SURVEY")
        self.assertNotEqual(resumed["state"]["wait"], "WAIT_LIMIT")

    def test_a_run_on_a_service_branch_needs_a_repository(self) -> None:
        error = self.refused("PROJECT", "start", "--text", REQUEST, "--simulate", "--store", "branch")
        self.assertIn("without store=branch", error["message"])
        self.assertFalse((self.project / ".gvidanto" / "branch-store.json").exists())

    def test_observe_reads_only_a_repository_on_github(self) -> None:
        code, out, err = self.run_cli("observe", "--repo", str(self.project), "--pr", "1", "--json")
        self.assertEqual(code, cli.EXIT_BLOCKED, out + err)
        self.assertEqual((json.loads(out)["ok"], json.loads(out)["error"]["code"], err), (False, "PROJECT", ""))
        code, out, err = self.run_cli("observe", "--repo", str(self.project), "--pr", "x")
        self.assertEqual(code, cli.EXIT_USAGE)

    def test_start_reads_the_request_from_a_file_of_the_project(self) -> None:
        request = {
            "text": REQUEST,
            "plan_file": None,
            "target": None,
            "plan_only": False,
            "simulate": True,
            "language": "pt-BR",
        }
        name = self.write(".gvidanto/run/inbox/request.json", request)
        answer = self.call("start", "--request-json", name)
        self.assertEqual(answer["action"]["action"], "SURVEY")
        self.assertEqual(answer["state"]["language"], "pt-BR")
        self.assertEqual(answer["state"]["mode"], "GOAL")
        # The same file by its absolute path, as a repeated start: the run is shown, not replaced.
        again = self.call("start", "--request-json", str(self.project / name))
        self.assertEqual(again["state"]["project_id"], answer["state"]["project_id"])
        self.assertEqual(again["action"]["expected_revision"], answer["action"]["expected_revision"])

    def test_a_refused_start_leaves_no_request_file_behind(self) -> None:
        """The file is written before any check, where Git does not ignore it yet."""
        token = "ghp_" + "a1B2" * 9
        name = self.write(".gvidanto/run/inbox/request.json", {"text": f"Add export with the token {token}", "simulate": True})
        error = self.refused("INVALID", "start", "--request-json", name)
        self.assertIn("looks like a credential", error["message"])
        self.assertIn("the request file was removed", error["message"])
        self.assertNotIn(token, json.dumps(error))
        self.assertFalse((self.project / name).exists())
        for path in self.project.rglob("*"):
            if path.is_file() and ".git" not in path.relative_to(self.project).parts:
                self.assertNotIn(token.encode(), path.read_bytes(), path)
        # A file of the user elsewhere in the project is never removed.
        own = self.write("notes/request.json", {"text": f"Add export with the token {token}", "simulate": True})
        error = self.refused("INVALID", "start", "--request-json", own)
        self.assertNotIn("was removed", error["message"])
        self.assertTrue((self.project / own).is_file())

    def test_a_request_file_with_a_byte_order_mark_or_inside_a_fence(self) -> None:
        body = json.dumps({"text": REQUEST, "simulate": True})
        name = self.write("request.json", "\ufeff```json\n" + body + "\n```\n")
        self.assertEqual(self.call("start", "--request-json", name)["action"]["action"], "SURVEY")

    def test_a_file_outside_the_project_is_refused_and_nothing_is_created(self) -> None:
        outside = self.tmp / "request.json"
        outside.write_text(json.dumps({"text": REQUEST, "simulate": True}), encoding="utf-8")
        before = files_of(self.project)
        for name in (str(outside), "../request.json", "../box/../request.json"):
            with self.subTest(name=name):
                error = self.refused("PROJECT", "start", "--request-json", name)
                self.assertIn("must be inside the project directory", error["message"])
        self.assertEqual(files_of(self.project), before)
        self.assertFalse((self.project / ".gvidanto").exists())

    def test_unreadable_input_is_refused_and_nothing_is_created(self) -> None:
        before = files_of(self.project)
        self.refused("SOURCE_MISSING", "start", "--request-json", "missing.json")
        (self.project / "latin.json").write_bytes(b'{"text": "caf\xe9"}')
        self.refused("INVALID", "start", "--request-json", "latin.json")
        self.write("not-json.json", "start the work, please")
        self.refused("INVALID", "start", "--request-json", "not-json.json")
        self.write("big.json", json.dumps({"text": "x" * 64, "simulate": True}))
        with mock.patch.object(cli, "MAX_INPUT_BYTES", 32):
            error = self.refused("INVALID", "start", "--request-json", "big.json")
        self.assertIn("larger than 32 bytes", error["message"])
        self.assertFalse((self.project / ".gvidanto").exists())
        self.assertEqual(
            {name for name in files_of(self.project) if name not in before},
            {"latin.json", "not-json.json", "big.json"},
        )

    def test_an_invalid_request_names_its_problems(self) -> None:
        name = self.write("request.json", {"text": "", "simulate": "yes", "surprise": 1})
        error = self.refused("INVALID", "start", "--request-json", name)
        self.assertGreaterEqual(len(error["problems"]), 2)
        self.assertFalse((self.project / ".gvidanto" / "projects").exists())

    def test_a_project_directory_that_does_not_exist(self) -> None:
        code, out, err = self.run_cli("status", "--repo", str(self.tmp / "nowhere"), "--json")
        self.assertEqual(code, cli.EXIT_BLOCKED)
        self.assertEqual(json.loads(out)["error"]["code"], "PROJECT")
        self.assertEqual(err, "")
        self.assertFalse((self.tmp / "nowhere").exists())

    def test_status_without_a_run_creates_nothing(self) -> None:
        before = files_of(self.project)
        answer = self.call("status")
        self.assertEqual(answer["action"]["action"], "NONE")
        self.assertIsNone(answer["state"]["project_id"])
        self.assertEqual(files_of(self.project), before)
        # The other commands need a run, and say so without creating one.
        self.refused("NO_ACTIVE_RUN", "step")
        self.refused("NO_ACTIVE_RUN", "pause")
        self.refused("NO_ACTIVE_RUN", "resume")
        self.refused("NO_ACTIVE_RUN", "submit", "--action", "SURVEY", "--revision", "0", "--empty")
        self.refused("NO_ACTIVE_RUN", "answer", "fix", "--revision", "0", "--note", "fix it")
        # P4-AC4: a wake-up without a run neither starts one nor writes a byte.
        error = self.refused("NOT_CONTINUED", "continue", "--session", "wake-up")
        self.assertIn("never starts one", error["message"])
        self.assertEqual(files_of(self.project), before)

    def test_a_refused_submission_changes_no_byte_of_the_run(self) -> None:
        answer = self.start()
        revision = answer["action"]["expected_revision"]
        result = self.write(".gvidanto/run/demo-1/results/mine.json", SURVEY)
        before = files_of(self.project / ".gvidanto" / "projects")

        error = self.refused("STALE_REVISION", "submit", "--action", "SURVEY", "--revision", str(revision + 1),
                             "--result-file", result)
        self.assertIn(str(revision), error["message"])
        self.refused("ACTION_MISMATCH", "submit", "--action", "PLAN", "--revision", str(revision),
                     "--result-file", result)
        self.refused("INVALID", "submit", "--action", "NO_SUCH_ACTION", "--revision", str(revision),
                     "--result-file", result)
        self.refused("SOURCE_MISSING", "submit", "--action", "SURVEY", "--revision", str(revision),
                     "--result-file", "nothing.json")
        self.refused("PROJECT", "submit", "--action", "SURVEY", "--revision", str(revision),
                     "--result-file", str(self.tmp / "elsewhere.json"))
        bad = self.write("bad.json", {"understanding": "x", "questions": []})
        error = self.refused("INVALID", "submit", "--action", "SURVEY", "--revision", str(revision),
                             "--result-file", bad)
        self.assertTrue(error["problems"])
        self.refused("INVALID", "submit", "--action", "SURVEY", "--revision", str(revision), "--empty")
        self.refused("INVALID", "order", "--execute", "--result-file", result)
        order = self.write("order.json", {"quote": "carry it out"})
        self.refused("STATE", "order", "--execute", "--result-file", order)
        # P4-AC9: an answer of the owner fits only a stop that asks for it.
        self.refused("STATE", "answer", "fix", "--revision", str(revision), "--note", "fix it")
        self.refused("STATE", "answer", "stop-phase", "--revision", str(revision), "--result-file", order)
        self.refused("INVALID", "answer", "fix", "--revision", str(revision), "--result-file", result)
        # Nothing changed but the journal, which counts the two refused results of the agent (P8-AC7).
        after = files_of(self.project / ".gvidanto" / "projects")
        refused = []
        for name, data in after.items():
            if name.endswith("events.jsonl"):
                lines = data.splitlines(keepends=True)
                refused += [line for line in lines if b'"event": "result_refused"' in line]
                after[name] = b"".join(line for line in lines if b'"event": "result_refused"' not in line)
        self.assertEqual(after, before)
        self.assertEqual(len(refused), 2)

        # The run is still where it was, and the right result is accepted.
        self.assertEqual(self.call("step")["action"]["expected_revision"], revision)
        accepted = self.call("submit", "--action", "SURVEY", "--revision", str(revision), "--result-file", result)
        self.assertEqual(accepted["action"]["action"], "ASK_OWNER")

    def test_wrong_usage_exits_with_2_and_prints_no_answer(self) -> None:
        repo = ["--repo", str(self.project)]
        submit = ["submit", *repo, "--action", "SURVEY"]
        cases = [
            ["start", "--text", REQUEST],
            ["step"],
            ["status", "--json"],
            ["start", *repo],
            ["start", *repo, "--text", REQUEST, "--request-json", "request.json"],
            [*submit, "--revision", "0"],
            [*submit, "--revision", "0", "--result-file", "r.json", "--empty"],
            [*submit, "--result-file", "r.json"],
            ["submit", *repo, "--revision", "0", "--empty"],
            [*submit, "--revision", "-1", "--empty"],
            [*submit, "--revision", "1.5", "--empty"],
            [*submit, "--revision", "one", "--empty"],
            [*submit, "--revision", "\u0663", "--empty"],
            ["order", *repo, "--result-file", "order.json"],
            ["order", *repo, "--execute"],
            ["pause", *repo, "--force"],
            ["resume", *repo, "extra"],
            ["continue", *repo, "extra"],
            ["continue", *repo, "--text", REQUEST],
            ["answer", *repo, "approve", "--revision", "0", "--note", "merge it"],
            ["answer", *repo, "fix", "--revision", "0"],
            ["answer", *repo, "fix", "--revision", "0", "--note", "x", "--result-file", "a.json"],
            ["answer", *repo, "--revision", "0", "--note", "x"],
        ]
        before = files_of(self.project)
        for arguments in cases:
            with self.subTest(arguments=arguments[:1] + arguments[3:]):
                code, out, err = self.run_cli(*arguments)
                self.assertEqual(code, cli.EXIT_USAGE)
                self.assertEqual(out, "")
                self.assertTrue(err.startswith("gvidanto: "))
        self.assertEqual(files_of(self.project), before)

    def test_accepting_unread_signs_of_a_deployment_is_part_of_the_request(self) -> None:
        """P7 (D-092): ``--store-deploy-unknown`` reaches the request, and without it the field is false."""
        from gvidanto.engine import Engine

        seen: list[dict[str, Any]] = []
        real = Engine.start

        def start(engine: Any, request: dict[str, Any], **options: Any) -> Any:
            seen.append(dict(request))
            return real(engine, request, **options)

        with mock.patch.object(Engine, "start", start):
            self.start("--store-deploy-unknown")
        self.assertIs(seen[-1]["store_deploy_unknown"], True)
        self.assertEqual(seen[-1]["store"], "local")
        # Asked again without the option, the same run is shown and the request says "no".
        with mock.patch.object(Engine, "start", start):
            self.start()
        self.assertIs(seen[-1]["store_deploy_unknown"], False)
        self.assertEqual(len(seen), 2)

    def test_the_merge_method_is_part_of_the_request(self) -> None:
        answer = self.start("--merge-method", "rebase")
        self.assertEqual(answer["action"]["action"], "SURVEY")
        state = json.loads((self.project / ".gvidanto" / "projects" / "demo-1" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["request"]["merge_method"], "rebase")
        code, out, err = self.run_cli("start", "--repo", str(self.project), "--text", REQUEST, "--simulate",
                                      "--merge-method", "fast-forward", "--json")
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertIn("--merge-method", err)

    def stored(self) -> dict[str, Any]:
        path = self.project / ".gvidanto" / "projects" / "demo-1" / "state.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def journal(self, name: str) -> list[dict[str, Any]]:
        path = self.project / ".gvidanto" / "projects" / "demo-1" / "events.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines()
        return [item for item in map(json.loads, lines) if item["event"] == name]

    def test_the_model_policy_is_part_of_the_request(self) -> None:
        answer = self.start("--models", "Opus, sonnet", "--recovery", "manual")
        self.assertEqual((answer["action"]["inputs"]["model"], answer["action"]["inputs"]["model_fallbacks"]),
                         ("opus", ["sonnet"]))
        policy = self.stored()["policy"]
        self.assertEqual((policy["models"]["mode"], policy["models"]["priority"], policy["recovery"]["auto"]),
                         ("custom", ["opus", "sonnet"], False))
        (recorded,) = self.journal("policy_recorded")
        self.assertEqual((recorded["mode"], recorded["recovery"], recorded["origins"]),
                         ("custom", "manual",
                          {"models.mode": "run", "models.priority": "run", "models.strict": "run", "recovery.auto": "run"}))
        self.assertIn("Models: custom order opus, sonnet.", answer["text"])

    def test_a_strict_model_is_part_of_the_request_and_excludes_an_order(self) -> None:
        both = self.refused("INVALID", "start", "--text", REQUEST, "--simulate", "--models", "opus,sonnet",
                            "--strict-model", "fable")
        self.assertIn("not both", " ".join(both["problems"]))
        for option, value in (("--models", "gpt"), ("--models", ""), ("--strict-model", "opus,sonnet")):
            with self.subTest(option=option, value=value):
                self.refused("INVALID", "start", "--text", REQUEST, "--simulate", option, value)
        code, out, err = self.run_cli("start", "--repo", str(self.project), "--text", REQUEST, "--simulate",
                                      "--recovery", "sometimes", "--json")
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertFalse((self.project / ".gvidanto" / "projects").exists())
        answer = self.start("--strict-model", "opus")
        self.assertEqual((answer["action"]["inputs"]["model"], answer["action"]["inputs"]["model_fallbacks"],
                          answer["action"]["inputs"]["model_policy"]), ("opus", [], "strict"))
        # A request file carries these options itself.
        self.usage("start", "--repo", str(self.project), "--request-json", "request.json", "--models", "opus")
        self.usage("start", "--repo", str(self.project), "--request-json", "request.json", "--strict-model", "opus")
        self.usage("start", "--repo", str(self.project), "--request-json", "request.json", "--recovery", "auto")

    def usage(self, *args: str) -> str:
        code, out, err = self.run_cli(*args, "--json")
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""), err)
        return err

    def test_a_model_is_recorded_as_limited_unavailable_or_paid_and_the_answer_goes_on(self) -> None:
        first = self.start("--session", "session-one")
        printed = first["action"]["inputs"]["model_report_args"]["limit"]
        # The command the guide printed: from another session it is refused, from the Manager's it is taken.
        self.refused("LEASE_HELD", *printed[:1], "--session", "session-two", *printed[1:-1])
        self.assertEqual(self.stored()["recovery"]["skipped"], {})
        on_opus = self.call(*printed[:1], "--session", "session-one", *printed[1:-1])
        self.assertEqual((on_opus["action"]["action"], on_opus["action"]["inputs"]["model"]), ("SURVEY", "opus"))
        on_sonnet = self.call("limit", "--session", "session-one", "--model", "opus", "--reason", "unavailable")
        self.assertEqual(on_sonnet["action"]["inputs"]["model"], "sonnet")
        waiting = self.call("limit", "--session", "session-one", "--model", "sonnet", "--reason", "paid")
        self.assertEqual((waiting["action"]["action"], waiting["state"]["wait"]), ("NONE", "WAIT_LIMIT"))
        self.assertEqual(waiting["state"]["waiting"]["limit_scope"], "model")
        skipped = self.stored()["recovery"]["skipped"]
        self.assertEqual({name: item["reason"] for name, item in skipped.items()},
                         {"fable": "limit", "opus": "unavailable", "sonnet": "paid"})
        # What the options do not allow together is refused before anything is read.
        for args in (("--model", "gpt"), ("--model", "opus", "--reason", "tired"), ("--shared", "--model", "opus")):
            self.usage("limit", "--repo", str(self.project), *args)
        self.refused("INVALID", "limit", "--reason", "paid")
        self.refused("INVALID", "limit", "--model", "opus", "--reason", "paid", "--until", "2099-01-31T18:00:00Z")

    def test_a_limit_of_every_model_is_recorded_as_shared(self) -> None:
        self.start("--session", "session-one")
        limited = self.call("limit", "--shared", "--until", "2099-01-31T18:00:00Z")
        self.assertEqual((limited["state"]["wait"], limited["state"]["waiting"]["limit_scope"]),
                         ("WAIT_LIMIT", "shared"))
        self.assertIn("The limit covers: every model of the account.", limited["text"])
        self.assertEqual(self.stored()["limit"]["source"], "owner")

    def test_the_result_of_an_agent_may_name_the_model_it_ran_on(self) -> None:
        first = self.start("--session", "session-one")
        result = self.project / ".gvidanto" / "run" / "inbox" / "survey.json"
        result.parent.mkdir(parents=True, exist_ok=True)
        result.write_text(json.dumps(SURVEY), encoding="utf-8")
        args = ["--session", "session-one", "--action", "SURVEY", "--revision",
                str(first["action"]["expected_revision"]), "--result-file", str(result)]
        self.usage("submit", "--repo", str(self.project), *args, "--model", "gpt")
        asked = self.call("submit", *args, "--model", "opus")
        self.assertEqual(asked["action"]["action"], "ASK_OWNER")
        (used,) = self.journal("model_used")
        self.assertEqual((used["action"], used["role"], used["requested"], used["model"], used["source"]),
                         ("SURVEY", "planner", "fable", "opus", "reported"))

    def test_the_manager_may_say_which_model_its_session_runs_on(self) -> None:
        first = self.start("--session", "session-one", "--manager-model", "claude-sonnet-5-6")
        self.assertIn("This session runs on sonnet", first["action"]["inputs"]["model_notice"])
        self.assertIn("inputs.model_notice", first["guide"][0])
        again = self.call("step", "--session", "session-one", "--manager-model", "claude-sonnet-5-6")
        self.assertNotIn("model_notice", again["action"]["inputs"])
        self.assertEqual(self.stored()["recovery"]["manager"]["model"], "sonnet")
        for command in ("resume", "continue", "submit"):
            self.assertIn("--manager-model", self.help_of(command))
        for command in ("status", "pause", "limit", "answer", "order", "archive"):
            self.assertNotIn("--manager-model", self.help_of(command))
        # What cannot be an identifier of a model is a wrong use of the command.
        self.usage("step", "--repo", str(self.project), "--manager-model", "the model; rm -rf /")

    def help_of(self, command: str) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.build_parser().parse_args([command, "--help"])
        return out.getvalue()

    def test_the_hook_command_ends_with_zero_and_says_only_what_json_asks_for(self) -> None:
        self.start("--session", "session-one")
        event = json.dumps({"session_id": "session-one", "cwd": str(self.project), "hook_event_name": "StopFailure",
                            "error": "server_error", "error_details": "do not keep this"})
        for args, expected in ((["hook", "stop-failure"], ""), (["hook", "no-such-event"], "")):
            with mock.patch("sys.stdin", io.StringIO(event)):
                code, out, err = self.run_cli(*args)
            self.assertEqual((code, out, err), (cli.EXIT_OK, expected, ""))
        with mock.patch("sys.stdin", io.StringIO(event)):
            code, out, err = self.run_cli("hook", "stop-failure", "--json")
        self.assertEqual((code, json.loads(out), err),
                         (cli.EXIT_OK, {"hook": "stop-failure", "done": "interruption_recorded"}, ""))
        self.assertEqual([item["kind"] for item in self.journal("interruption_recorded")],
                         ["server_error", "server_error"])
        self.assertIsNone(self.stored()["limit"])
        text = (self.project / ".gvidanto" / "projects" / "demo-1" / "events.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("do not keep this", text)

    def test_the_target_checks_are_part_of_the_request(self) -> None:
        answer = self.start("--target-checks", "required")
        self.assertEqual(answer["action"]["action"], "SURVEY")
        state = json.loads((self.project / ".gvidanto" / "projects" / "demo-1" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["request"]["target_checks"], "required")
        code, out, err = self.run_cli("start", "--repo", str(self.project), "--text", REQUEST, "--simulate",
                                      "--target-checks", "sometimes", "--json")
        self.assertEqual((code, out), (cli.EXIT_USAGE, ""))
        self.assertIn("--target-checks", err)

    def test_a_request_file_carries_its_own_options(self) -> None:
        name = self.write("request.json", {"text": REQUEST, "simulate": True})
        for option in (["--simulate"], ["--plan-only"], ["--target", "main"], ["--language", "en"], ["--plan", "p.md"],
                       ["--store-public"], ["--store-deploy-unknown"], ["--merge-method", "rebase"],
                       ["--target-checks", "required"]):
            with self.subTest(option=option[0]):
                code, out, err = self.run_cli(
                    "start", "--repo", str(self.project), "--request-json", name, *option, "--json"
                )
                self.assertEqual(code, cli.EXIT_USAGE)
                self.assertEqual(out, "")
                self.assertIn(f"leave out {option[0]}", err)
        self.assertFalse((self.project / ".gvidanto").exists())

    def test_without_json_a_person_can_read_the_answer(self) -> None:
        code, out, err = self.run_cli("status", "--repo", str(self.project))
        self.assertEqual((code, err), (cli.EXIT_OK, ""))
        self.assertIn("\nNext: NONE (none) - ", out)
        self.assertFalse(out.lstrip().startswith("{"))

        code, out, err = self.run_cli(
            "start", "--repo", str(self.project), "--text", REQUEST, "--simulate", "--project", "demo-1"
        )
        self.assertEqual((code, err), (cli.EXIT_OK, ""))
        self.assertIn("\nNext: SURVEY (agent: planner) - ", out)

        name = self.write("bad.json", {"understanding": "x", "questions": []})
        revision = str(self.call("step")["action"]["expected_revision"])
        code, out, err = self.run_cli(
            "submit", "--repo", str(self.project), "--action", "SURVEY", "--revision", revision, "--result-file", name
        )
        self.assertEqual(code, cli.EXIT_BLOCKED)
        self.assertEqual(out, "")
        self.assertTrue(err.startswith("gvidanto: INVALID: "))
        self.assertIn("\n  - ", err)

    def test_a_run_is_closed_only_with_the_owners_words_and_nothing_is_deleted(self) -> None:
        index = self.project / ".gvidanto" / "gvidanto.json"
        self.refused("NO_ACTIVE_RUN", "archive", "--result-file", self.write("close.json", {"quote": "Close it."}))
        self.assertFalse(index.exists())

        first = self.start()
        self.assertEqual(first["state"]["project_id"], "demo-1")
        run = self.project / ".gvidanto" / "projects" / "demo-1"
        before = {path.name: path.read_bytes() for path in run.iterdir() if path.is_file()}
        index_before = index.read_bytes()
        for wrong in ({}, {"quote": ""}, {"quote": "   "}, {"quote": 7}, {"quote": "Close it.", "also": 1}):
            error = self.refused("INVALID", "archive", "--result-file", self.write("close.json", wrong))
            self.assertEqual(error["problems"], ["archive: expected exactly quote, with the owner's own words"])
        for wrong in (["Close it."], "Close it.", "{ not json"):
            self.refused("INVALID", "archive", "--result-file", self.write("close.json", wrong))
        self.refused("PROJECT", "archive", "--result-file", str(self.tmp / "outside.json"))
        self.assertEqual(index.read_bytes(), index_before)
        self.assertEqual({path.name: path.read_bytes() for path in run.iterdir() if path.is_file()}, before)
        code, _, err = self.run_cli("archive", "--repo", str(self.project), "--json")
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertIn("--result-file", err)

        answer = self.call("archive", "--result-file", self.write("close.json", {"quote": "  Close it, I start over. "}))
        self.assertEqual((answer["action"]["action"], answer["actor"]), ("NONE", "none"))
        self.assertEqual(json.loads(index.read_text(encoding="utf-8"))["active"], None)
        self.assertEqual(json.loads(index.read_text(encoding="utf-8"))["archived"], ["demo-1"])
        journal = [json.loads(line) for line in (run / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual((journal[-1]["event"], journal[-1]["quote"]), ("archived", "Close it, I start over."))
        # The records of the closed run stay, apart from the journal that got its last entry.
        after = {path.name: path.read_bytes() for path in run.iterdir() if path.is_file()}
        self.assertEqual({name: data for name, data in after.items() if name != "events.jsonl"},
                         {name: data for name, data in before.items() if name != "events.jsonl"})

        # Now another run can start; the identifier of the closed one is not given out again.
        self.refused("NO_ACTIVE_RUN", "archive", "--result-file", "close.json")
        code, out, _ = self.run_cli(
            "start", "--repo", str(self.project), "--text", REQUEST, "--simulate", "--project", "demo-1", "--json"
        )
        self.assertEqual(code, cli.EXIT_BLOCKED, out)
        second = self.call("start", "--text", REQUEST, "--simulate", "--project", "demo-2")
        self.assertEqual((second["state"]["project_id"], second["action"]["action"]), ("demo-2", "SURVEY"))
        self.assertNotIn("resumed_existing", second["action"]["inputs"])

    def test_the_parser_lists_the_commands_of_a_run(self) -> None:
        text = cli.build_parser().format_help()
        for name in ("start", "step", "submit", "status", "pause", "limit", "resume", "order", "doctor", "actions",
                     "version", "demo", "archive", "answer", "continue", "package", "acceptance", "install-fallback",
                     "uninstall-fallback", "report", "hook", "history", "replan"):
            self.assertIn(name, text)
        self.assertEqual(sorted(cli._COMMANDS), sorted(
            ["acceptance", "actions", "answer", "archive", "config", "continue", "demo", "doctor", "history", "hook",
             "limit", "model-report", "observe", "order", "package", "pause", "renew", "replan", "report", "resume", "start",
             "status", "step", "submit", "version",
             "install-fallback", "uninstall-fallback"]
        ))

    def test_nothing_that_is_printed_reaches_the_terminal_as_a_command(self) -> None:
        bad = "x\x1b[2J\x1b]0;title\x07 \u202eevil\x9b1m"
        action = {"action": "ESCALATE", "reason": bad, "phase_id": "P1", "expected_revision": 3, "inputs": {}}
        from gvidanto.engine import Result
        from gvidanto.errors import ValidationError

        result = Result(action, "owner", None, [], bad, {})
        for call, code in ((lambda args, project: result, cli.EXIT_OK),
                           (mock.Mock(side_effect=ValidationError(bad, problems=[bad])), cli.EXIT_BLOCKED)):
            for as_json in (False, True):
                out, err = io.StringIO(), io.StringIO()
                args = mock.Mock(json=as_json, repo=str(self.project))
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(cli._cmd_run(call)(args), code)
                said = out.getvalue() + err.getvalue()
                self.assertFalse([char for char in said if char in "\x1b\x07\u202e\x9b"], said)
                self.assertIn("evil", said)
                if as_json:  # the data itself stays as it is
                    found = json.loads(said)
                    self.assertEqual(found["text"] if code == cli.EXIT_OK else found["error"]["message"], bad)

    def test_the_help_of_models_names_the_default_of_every_role(self) -> None:
        """F36: it named one order for every role, which was wrong for the Implementer since 0.4.0."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.build_parser().parse_args(["start", "--help"])
        text = "".join(out.getvalue().split())
        for role, order in models.ROLE_DEFAULTS.items():
            self.assertIn(role + ",".join(order), text)

    def test_a_wait_for_checks_does_not_name_the_owner_as_the_next(self) -> None:
        from gvidanto.engine import Result

        action = {"action": "ESCALATE", "reason": "checks run", "phase_id": "P1", "expected_revision": 3, "inputs": {}}
        waiting = {"next_actor": "checks", "acts_next": "the checks of the repository"}
        shown = cli._human(Result(action, "owner", None, [], "text", {"waiting": waiting}))
        self.assertIn("Next: ESCALATE (the checks of the repository) - checks run", shown)
        waiting.update(next_actor="owner", acts_next="owner")
        self.assertIn("ESCALATE (owner)", cli._human(Result(action, "owner", None, [], "text", {"waiting": waiting})))

    def test_the_launcher_answers_in_utf8_from_another_directory(self) -> None:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "ascii"
        env.pop("PYTHONUTF8", None)
        done = run_launcher("status", "--repo", str(self.project), "--json", cwd=self.tmp, env=env)
        self.assertEqual(done.returncode, cli.EXIT_OK, done.stderr)
        answer = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual(answer["action"]["action"], "NONE")
        self.assertIs(answer["ok"], True)
        missing = run_launcher("step", "--repo", str(self.project), "--json", cwd=self.tmp, env=env)
        self.assertEqual(missing.returncode, cli.EXIT_BLOCKED)
        self.assertEqual(json.loads(missing.stdout.decode("utf-8"))["error"]["code"], "NO_ACTIVE_RUN")
        self.assertEqual(missing.stderr, b"")


if __name__ == "__main__":
    unittest.main()
