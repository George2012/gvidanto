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
            if mark:
                (Path(argv[argv.index("--bind") + 1]) / "gvidanto-probe").write_text("", encoding="utf-8")
            return proc.Completed(tuple(argv), code, stdout, stderr)

        with mock.patch.object(experiments, "offered", return_value=True):
            return experiments.isolation_problem(self.work, runner=runner)

    GOOD = {"canary": False, "env": False, "network": False, "system": False, "work": True}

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
        self.assertEqual(line[cut + 1:], ["prog", "--unshare-all"])
        own = line[:cut]
        for part in ("--unshare-all", "--die-with-parent", "--new-session", "--clearenv"):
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
