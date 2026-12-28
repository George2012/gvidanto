"""The offline acceptance command: every scenario reported, the network off (P4-AC7)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import unittest
import unittest.mock
from pathlib import Path
from typing import Mapping

from _support import ROOT

from gvidanto import acceptance, cli, proc

#: A child that tries the GitHub CLI and hides the refusal: the guard still records it.
SNEAKY = (
    "import sys; sys.path.insert(0, sys.argv[1]); from gvidanto import errors, proc\n"
    "try:\n    proc.run(['gh', 'api', 'user'])\nexcept errors.NetworkOff:\n    pass\n"
)


class AcceptanceRunTest(unittest.TestCase):
    def test_the_fast_run_reports_each_scenario_with_the_network_off(self) -> None:
        out = io.StringIO()
        report = acceptance.run(fast=True, only=["unit", "package"], out=out)
        text = out.getvalue()
        self.assertTrue(report.ok, text)
        data = report.to_dict()
        self.assertEqual((data["ok"], data["fast"], data["network"]), (True, True, "off"))
        self.assertEqual([item["name"] for item in data["scenarios"]], ["unit", "package"])
        for item in data["scenarios"]:
            with self.subTest(scenario=item["name"]):
                self.assertEqual(item["network_attempts"], [])
                self.assertEqual(item["covers"], acceptance.COVERS[item["name"]])
                self.assertIn(f"[PASS] {item['name']}", text)
        self.assertIn("test_definitions.py: Ran ", data["scenarios"][0]["detail"])
        self.assertIn("sha256 ", data["scenarios"][1]["detail"])
        self.assertIn("demo not run (fast)", data["scenarios"][1]["detail"])
        self.assertIn("network off, no key, no spending", text)
        self.assertTrue(text.rstrip().endswith("Result: OK (2 of 2 scenarios passed)"))

    def test_a_network_attempt_fails_a_scenario_that_says_it_passed(self) -> None:
        def sneaky(root: Path, env: Mapping[str, str], work: Path, fast: bool) -> tuple[bool, str]:
            done = proc.run([sys.executable, "-c", SNEAKY, str(ROOT)], env=dict(env), cwd=str(work))
            return done.ok, "everything is fine"

        out = io.StringIO()
        report = acceptance.run(only=["sneaky"], out=out, scenarios={"sneaky": sneaky})
        self.assertFalse(report.ok)
        (outcome,) = report.outcomes
        self.assertEqual(outcome.network, ["gh api user"])
        self.assertIn("a network attempt was recorded", outcome.detail)
        self.assertIn("[FAIL] sneaky", out.getvalue())
        self.assertIn("network attempt: gh api user", out.getvalue())
        self.assertIn("Result: FAILED (0 of 1 scenarios passed)", out.getvalue())

    def test_a_failed_or_broken_scenario_fails_the_run_and_the_others_still_run(self) -> None:
        seen: list[Path] = []

        def failed(root: Path, env: Mapping[str, str], work: Path, fast: bool) -> tuple[bool, str]:
            seen.append(work)
            return False, "the demo stopped early"

        def broken(root: Path, env: Mapping[str, str], work: Path, fast: bool) -> tuple[bool, str]:
            raise RuntimeError("no such file")

        def passed(root: Path, env: Mapping[str, str], work: Path, fast: bool) -> tuple[bool, str]:
            seen.append(work)
            return True, "fine"

        table = {"failed": failed, "broken": broken, "passed": passed}
        report = acceptance.run(out=io.StringIO(), scenarios=table)
        self.assertFalse(report.ok)
        self.assertEqual([(item.name, item.ok) for item in report.outcomes],
                         [("failed", False), ("broken", False), ("passed", True)])
        self.assertEqual(report.outcomes[1].detail, "RuntimeError: no such file")
        # Every scenario had its own folder, and nothing of them is left.
        self.assertEqual(len(set(seen)), 2)
        self.assertFalse(any(path.exists() for path in seen))
        with self.assertRaises(ValueError):
            acceptance.run(only=["nothing"], out=io.StringIO(), scenarios=table)
        self.assertFalse(acceptance.Report(fast=False).ok)

    def test_the_children_get_no_token_no_proxy_and_the_guard(self) -> None:
        base = {"GH_TOKEN": "x", "GITHUB_TOKEN": "y", "NO_PROXY": "*", "HTTPS_PROXY": "http://proxy.invalid:8080",
                "PATH": os.environ.get("PATH", "")}
        env = acceptance.guarded_env(Path("network.log"), Path("gh"), base)
        self.assertNotIn("GH_TOKEN", env)
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertNotIn("NO_PROXY", env)
        self.assertEqual(env["HTTPS_PROXY"], acceptance.CLOSED_PROXY)
        self.assertEqual((env[proc.OFFLINE_VARIABLE], env[proc.NETWORK_LOG_VARIABLE]), ("1", "network.log"))
        self.assertEqual((env["GIT_ALLOW_PROTOCOL"], env["GH_CONFIG_DIR"]), ("file", "gh"))
        # Neither the settings of whoever runs it nor a variable that names them reaches a child (F21).
        base["GVIDANTO_CONFIG_HOME"] = "/somebody/settings"
        env = acceptance.guarded_env(Path("network.log"), Path("gh"), base)
        self.assertEqual(env["GVIDANTO_CONFIG_HOME"], "gh-settings")


class AcceptanceCommandTest(unittest.TestCase):
    def call(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["acceptance", *args])
        return code, out.getvalue()

    def test_the_exit_code_follows_the_report(self) -> None:
        for ok, expected in ((True, cli.EXIT_OK), (False, cli.EXIT_BLOCKED)):
            report = acceptance.Report(fast=True, outcomes=[acceptance.Outcome("unit", ok, 1.0, "detail")])
            with self.subTest(ok=ok), unittest.mock.patch.object(acceptance, "run", return_value=report) as run:
                code, out = self.call("--fast", "--only", "unit", "--json")
                self.assertEqual(code, expected)
                self.assertEqual(json.loads(out)["ok"], ok)
                self.assertEqual(run.call_args.kwargs["only"], ["unit"])
                self.assertIs(run.call_args.kwargs["fast"], True)

    def test_an_unknown_scenario_is_a_usage_error(self) -> None:
        with unittest.mock.patch.object(acceptance, "run") as run:
            self.assertEqual(self.call("--only", "everything")[0], cli.EXIT_USAGE)
        run.assert_not_called()
        self.assertEqual(tuple(acceptance.SCENARIOS), cli.ACCEPTANCE_SCENARIOS)


if __name__ == "__main__":
    unittest.main()
