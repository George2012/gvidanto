"""An experiment of an expert runs only where it is proven to be cut off, and changes nothing (R-EXPERT-4)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from _engine_support import tree
from _support import real_git

from gvidanto import experiments, proc, workspace
from gvidanto.submissions import _relative_file

NEW = {"path": "tests/test_new.py", "content": "import unittest\n\n\nclass T(unittest.TestCase):\n"
       "    def test_it(self):\n        self.assertEqual(1, 2, 'SEEN')\n"}
CHECK = {"id": "unit", "title": "", "argv": ["python3", "-m", "unittest", "discover", "-s", "tests"], "cwd": "."}


def asked(**changes: Any) -> dict[str, Any]:
    return {"finding": "R1", "check": "unit", "purpose": "shows it", "files": [dict(NEW)], **changes}


class FormTest(unittest.TestCase):
    def problems(self, value: Any) -> list[str]:
        problems: list[str] = []
        experiments.validate(value, problems, checks=["unit"], findings=["R1"], relative=_relative_file)
        return problems

    def test_an_agreed_check_and_new_files_and_nothing_else(self) -> None:
        self.assertEqual(self.problems([asked()]), [])
        self.assertEqual(self.problems([asked(files=[])]), [])
        for value, part in (
            ([], "1 to 3"), ([asked()] * 4, "1 to 3"), ("python3 x.py", "1 to 3"),
            ([asked(argv=["sh", "-c", "id"])], "expected exactly"), ([asked(check="sh -c id")], "never brings a command"),
            ([asked(finding="R2")], "not a finding"), ([asked(purpose=" ")], "say what"),
            ([asked(files=[dict(NEW, path="../x")])], "relative to the copy"),
            ([asked(files=[dict(NEW, path=".git/hooks/x")])], "files of Git"),
            ([asked(files=[dict(NEW, content="x" * 70000)])], "at most"), ([asked(files=[NEW, NEW])], "written twice"),
            ([asked(files=[dict(NEW, path="tests/" + "x" * 300 + ".py")])], "longer than"),
            ([asked(files=[dict(NEW, content="\ud800")])], "UTF-8 can hold"),
            ([asked(files=[dict(NEW, path="\ud800.py")])], "UTF-8 cannot"), ([asked(purpose="\ud800")], "say what"),
            ([asked(files=[dict(NEW, path=".git /hooks/x")])], "another name"),
            ([asked(files=[dict(NEW, path="git~1/hooks/x")])], "another name"),
            ([asked(files=[NEW] * 6)], "at most 5"), ([asked(files=[dict(NEW, mode="x")])], "expected exactly path"),
        ):
            with self.subTest(part=part):
                found = self.problems(value)
                self.assertTrue(any(part in line for line in found), found)


class Isolated(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="gvidanto experiment é ")).resolve()
        self.addCleanup(workspace.remove_tree, self.base)
        self.work = self.base / "work"


class ProofTest(Isolated):
    """The isolation is a fact that is tried, never assumed."""

    def setUp(self) -> None:
        super().setUp()
        if not os.path.exists("/proc/self/ns/net"):
            self.skipTest("only Linux has what the proof compares")

    def problem(self, stdout: str = "", code: int = 0, stderr: str = "", mark: bool = True) -> str | None:
        def runner(argv: Any, *, cwd: str, env: Any, timeout: float) -> proc.Completed:
            self.argv = list(argv)
            # Only whether it is the fixed one and the names the module made up: nothing of the real one is kept.
            self.made_up = [name for name in env if name.startswith("GVIDANTO_PROBE_")]
            self.fixed = set(env) - set(self.made_up) == {"PATH", "LANG"}
            if mark:
                (Path(argv[argv.index("--bind") + 1]) / "gvidanto-probe").write_text("", encoding="utf-8")
            return proc.Completed(tuple(argv), code, stdout, stderr)

        with mock.patch.object(experiments, "offered", return_value=True):
            return experiments.isolation_problem(self.work, runner=runner)

    GOOD = {"canary": False, "env": False, "network": False, "system": False, "work": True,
            "others": False, "limits": True}

    def test_every_probe_has_to_hold(self) -> None:
        self.assertIsNone(self.problem(json.dumps(self.GOOD)))
        for key, value in self.GOOD.items():
            with self.subTest(key=key):
                found = self.problem(json.dumps({**self.GOOD, key: not value}))
                self.assertEqual(found, f"isolation not proven: the probe failed for {key}")
        for options in ({"stdout": "yes"}, {"stdout": json.dumps(self.GOOD), "mark": False},
                        {"code": 1, "stderr": "bwrap: No permissions to create new namespace"}):
            with self.subTest(options=options):
                self.assertTrue(str(self.problem(**options)).startswith("isolation not proven: "))
        self.assertEqual(list(self.work.iterdir()), [])

    def test_the_probe_compares_the_network_with_the_one_of_this_process(self) -> None:
        self.problem(json.dumps(self.GOOD))
        self.assertIn(os.readlink("/proc/self/ns/net"), self.argv)
        self.assertIn('os.readlink("/proc/self/ns/net") == network', experiments._PROBE)

    def test_the_sandbox_program_itself_is_started_with_nothing_of_this_session(self) -> None:
        """Review round 1 of 0.5.0: what clears the environment inside does not clear that of the program around it."""
        with mock.patch.dict(os.environ, {"GVIDANTO_MADE_UP": "1"}):
            self.problem(json.dumps(self.GOOD))
            self.assertEqual((self.fixed, len(self.made_up)), (True, 1))
            seen: list[bool] = []

            def runner(argv: Any, *, env: Any = None, **options: Any) -> proc.Completed:
                if argv[0] != "bwrap":
                    return proc.run(argv, env=env, **options)
                seen.append(set(env) == {"PATH", "LANG"})
                return proc.Completed(tuple(argv), 0, "", "")

            repo = self.base / "repo"
            repo.mkdir()
            real_git(repo, "init", "--quiet")
            real_git(repo, "commit", "--quiet", "--allow-empty", "-m", "one")
            experiments.run(repo, real_git(repo, "rev-parse", "HEAD").strip(), CHECK, [], minutes=1, workdir=self.work,
                            runner=runner)
        self.assertEqual(seen, [True])

    def test_what_an_expert_wrote_never_raises(self) -> None:
        """Whatever passes the form and fails in the file system is a refused record, so that the run goes on."""
        with mock.patch.object(experiments.workspace, "clean_checkout", side_effect=lambda *a, **k: self.base), \
                mock.patch.object(experiments, "_forget_origin"):
            for item in ({"path": "x" * 300, "content": "a"}, {"path": "a.py", "content": "\ud800"}):
                found = experiments.run(self.base, "a" * 40, CHECK, [item], minutes=1, workdir=self.work, runner=self.fail)
                self.assertEqual(found["status"], "refused")
                self.assertIn("could not be set up", found["reason"])

    def test_a_copy_that_stays_behind_is_named(self) -> None:
        with mock.patch.object(experiments.verify, "remove", return_value="busy"):
            self.assertIn("could not be removed", str(self.problem(json.dumps(self.GOOD))))
            with mock.patch.object(experiments.workspace, "clean_checkout", side_effect=OSError):
                found = experiments.run(self.base, "a" * 40, CHECK, [], minutes=1, workdir=self.work, runner=self.fail)
            self.assertTrue(found["left_behind"])

    def test_a_machine_without_the_program_or_another_system(self) -> None:
        for name in ("win32", "darwin"):
            self.assertFalse(experiments.offered(name))
        with mock.patch.object(experiments.proc, "search_directories", return_value=[str(self.base)]):
            self.assertFalse(experiments.offered("linux"))
            self.assertIn("isolation not proven: this machine has no bwrap",
                          str(experiments.isolation_problem(self.work, runner=self.fail)))

    def test_the_command_line(self) -> None:
        line = experiments.sandbox_argv(self.base, "sub", ["prog", "--unshare-all"])
        cut = line.index("--")
        self.assertEqual(line[cut + 1:][-3:], ["--", "prog", "--unshare-all"])
        self.assertEqual(line[cut + 1], "prlimit")
        own = line[:cut]
        for part in ("--unshare-all", "--as-pid-1", "--die-with-parent", "--new-session", "--clearenv"):
            self.assertIn(part, own)
        # One place can be written to; nothing else of the user is there at all.
        self.assertEqual([own[at + 1:at + 3] for at, part in enumerate(own) if part == "--bind"], [[str(self.base), "/work"]])
        shown = {own[at + 1] for at, part in enumerate(own) if part in ("--ro-bind", "--ro-bind-try")}
        self.assertTrue(all(path.startswith(("/usr", "/bin", "/sbin", "/lib", "/etc/ld.so", "/etc/alternatives"))
                            for path in shown), shown)
        self.assertNotIn("--share-net", line)


@unittest.skipUnless(experiments.offered(), "this machine has no bwrap: experiments are refused here")
class RealSandboxTest(Isolated):
    """With the real program: the proof, a run, and what a run cannot do."""

    def setUp(self) -> None:
        super().setUp()
        self.repo = self.base / "repo"
        (self.repo / "tests").mkdir(parents=True)
        (self.repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
        (self.repo / "tests" / "test_app.py").write_text(
            "import unittest\n\n\nclass A(unittest.TestCase):\n    def test_a(self):\n        pass\n", encoding="utf-8")
        real_git(self.repo, "init", "--quiet")
        real_git(self.repo, "add", "-A")
        real_git(self.repo, "commit", "--quiet", "-m", "one")
        self.sha = real_git(self.repo, "rev-parse", "HEAD").strip()
        self.before = tree(self.repo)
        problem = experiments.isolation_problem(self.work)
        if problem is not None:
            self.skipTest(problem)

    def run_it(self, content: str | None = None, **changes: Any) -> dict[str, Any]:
        files = [dict(NEW, content=content)] if content is not None else [dict(NEW)]
        found = experiments.run(self.repo, self.sha, changes.pop("check", CHECK), changes.pop("files", files), minutes=1,
                                workdir=self.work, **changes)
        self.assertEqual(tree(self.repo), self.before, "the repository of the user changed")
        self.assertEqual(list(self.work.iterdir()), [], "the copy was left behind")
        return found

    def test_the_new_test_runs_on_the_commit_and_its_output_comes_back(self) -> None:
        found = self.run_it()
        self.assertEqual((found["status"], found["exit_code"], found["counts"]),
                         ("ran", 1, {"passed": 1, "failed": 1, "skipped": 0}))
        self.assertIn("SEEN", found["excerpt"])
        self.assertEqual([item["path"] for item in found["files"]], ["tests/test_new.py"])

    def test_code_of_the_expert_reaches_nothing(self) -> None:
        secret = self.base / "secret.txt"
        secret.write_text("TOKEN-OF-THE-USER", encoding="utf-8")
        code = (
            "import os, socket\n"
            f"print('file', os.path.exists({str(secret)!r}), 'env', 'GVIDANTO_SEEN' in os.environ)\n"
            "try:\n    socket.create_connection(('192.0.2.1', 80), 1)\n    print('net True')\n"
            "except OSError:\n    print('net False')\n"
            "try:\n    open('/usr/x', 'w')\n    print('system True')\nexcept OSError:\n    print('system False')\n"
            "print('home', sorted(os.listdir('/')))\n"
        )
        with mock.patch.dict(os.environ, {"GVIDANTO_SEEN": "1"}):
            found = self.run_it(code)
        self.assertEqual(found["status"], "ran")
        for part in ("file False env False", "net False", "system False"):
            self.assertIn(part, found["excerpt"])
        self.assertNotIn("'home'", found["excerpt"])

    def test_no_process_inside_shows_where_it_was_started(self) -> None:
        """Only a made-up variable is looked for, in the environment of a sandbox started for this test alone."""
        code = (
            "import glob\n"
            "def holds(kind, text):\n    found = False\n    for name in glob.glob('/proc/[0-9]*/' + kind):\n"
            "        try:\n            found = found or text in open(name, 'rb').read()\n        except OSError:\n"
            "            pass\n    return found\n"
            "print('marker', holds('environ', b'MADE' + b'UPMARKER'), 'path', holds('cmdline', b'gvidanto ' + b'experiment'))\n"
            "import subprocess\n"
            "print('git', b'gvidanto ' + b'experiment' in b''.join(open(n, 'rb').read() for n in glob.glob('.git/*') if n[5:] "
            "in ('config', 'HEAD', 'packed-refs')), 'logs', bool(glob.glob('.git/logs/*')))\n"
            "print('works', subprocess.run(['git', 'status', '--porcelain'], capture_output=True).returncode)\n"
        )

        def marked(argv: Any, **options: Any) -> proc.Completed:
            if argv[0] == "bwrap":
                self.assertTrue(set(options["env"]) == {"PATH", "LANG"}, "not the fixed environment")
                options["env"] = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "MADEUPMARKER": "1"}
            return proc.run(argv, **options)

        found = self.run_it(code, runner=marked)
        for part in ("marker False path False", "git False logs False", "works 0"):
            self.assertIn(part, found["excerpt"])

    def test_the_proof_notices_a_process_that_shows_the_start(self) -> None:
        """The control: with the sandbox program inside as the first process, its start is there to be read."""
        def runner(argv: Any, **options: Any) -> proc.Completed:
            self.assertTrue(len(options["env"]) == 3, "not the fixed environment and the made-up variable")
            return proc.run([part for part in argv if part != "--as-pid-1"], **options)

        found = str(experiments.isolation_problem(self.work, runner=runner))
        self.assertIn("others", found)
        self.assertIn("env", found)

    def test_a_file_that_grows_without_end_is_stopped(self) -> None:
        with mock.patch.dict(experiments.LIMITS, {"fsize": 1000}):
            found = self.run_it("open('big', 'wb').write(b'x' * 5000)\n")
        self.assertIn("File too large", found["excerpt"])

    def test_the_proof_notices_what_is_shared(self) -> None:
        """The control: with one wall missing the probe says so, so that a proof means something."""
        def without(*extra: str) -> str | None:
            def runner(argv: Any, **options: Any) -> proc.Completed:
                cut = argv.index("--chdir")
                return proc.run([*argv[:cut], *extra, *argv[cut:]], **options)

            return experiments.isolation_problem(self.work, runner=runner)

        self.assertIn("failed for network", str(without("--share-net")))
        self.assertIn("failed for canary", str(without("--ro-bind", str(self.base), str(self.base))))

    def test_a_file_of_the_commit_is_never_replaced(self) -> None:
        found = self.run_it(files=[{"path": "app.py", "content": "VALUE = 2\n"}])
        self.assertEqual(found["status"], "refused")
        self.assertIn("app.py exists in the commit", found["reason"])

    def test_a_program_outside_the_system_and_a_check_that_does_not_end(self) -> None:
        outside = self.run_it(check={**CHECK, "argv": [str(self.base / "tool")]})
        self.assertEqual(outside["status"], "refused")
        self.assertIn("cannot run inside the isolated copy", outside["reason"])
        slow = self.run_it("import time\ntime.sleep(60)\n", check={**CHECK, "timeout": 2})
        self.assertEqual((slow["status"], slow["timed_out"], slow["reason"]), ("ran", True, "stopped after 2 s"))


if __name__ == "__main__":
    unittest.main()
