"""Diagnostics change nothing and never assume a right (P0-AC4, P0-AC7)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from typing import Any

import _support  # noqa: F401
from _support import (
    ROOT,
    FakeRunner,
    Reply,
    gh_method,
    gh_query,
    gh_reply,
    git_args,
    is_gh_api,
    is_git,
    route_gh,
)

from gvidanto import config, doctor, errors, workspace
from gvidanto.errors import UsageError
from gvidanto.gitio import is_read_only

SHA = "a" * 40
STATE_REFS = "repos/octo/demo/git/matching-refs/heads/gvidanto/_state"


def repo_info(**changes: Any) -> dict[str, Any]:
    info: dict[str, Any] = {
        "full_name": "octo/demo",
        "default_branch": "main",
        "visibility": "private",
        "archived": False,
        "fork": False,
        "has_pages": False,
        "permissions": {"pull": True, "push": True, "admin": False},
        "allow_squash_merge": True,
        "allow_merge_commit": False,
        "allow_rebase_merge": False,
    }
    info.update(changes)
    return info


def default_routes() -> dict[str, Any]:
    return {
        "user": gh_reply(200, {"login": "someone"}),
        "repos/octo/demo": gh_reply(200, repo_info()),
        "repos/octo/demo/branches/main": gh_reply(200, {"name": "main", "protected": False, "commit": {"sha": SHA}}),
        f"repos/octo/demo/commits/{SHA}/check-runs": gh_reply(200, {"total_count": 0, "check_runs": []}),
        f"repos/octo/demo/commits/{SHA}/status": gh_reply(200, {"state": "pending", "statuses": []}),
        "repos/octo/demo/pulls": gh_reply(200, []),
        "repos/octo/demo/branches/main/protection": gh_reply(404, {"message": "Branch not protected"}),
        "repos/octo/demo/rules/branches/main": gh_reply(200, []),
        "repos/octo/demo/actions/workflows": gh_reply(200, {"total_count": 0, "workflows": []}),
        "repos/octo/demo/deployments": gh_reply(200, []),
        "repos/octo/demo/environments": gh_reply(200, {"total_count": 0, "environments": []}),
        STATE_REFS: gh_reply(200, []),
    }


def is_python_probe(argv: tuple[str, ...]) -> bool:
    return argv[0] in ("python3", "python", "py")


class Scenario:
    """A fake environment: a project directory, Git answers and GitHub answers."""

    def __init__(self, test: unittest.TestCase) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="gvidanto doctor ")
        test.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name) / "my project"
        self.project.mkdir()
        # The Claude configuration of whoever runs the suite is never read: a plugin enabled there
        # would count as a second copy (found by the P6 pilot, which installed the plugin).
        config = Path(tmp.name) / "claude config"
        config.mkdir()
        environment = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)})
        environment.start()
        test.addCleanup(environment.stop)
        # Nor are the Gvidanto settings of whoever runs the suite: every scenario has a settings directory of
        # its own, which does not exist until a test makes it.
        self.base = Path(tmp.name)
        self.config_home = Path(tmp.name) / "gvidanto settings"
        self.python3: str | None = "/usr/bin/python3"
        self.routes = default_routes()
        self.remote_url: str | None = "https://github.com/octo/demo.git"
        self.toplevel: str | None = str(self.project)
        self.dirty = ""
        self.ls_remote: Any = Reply(0, f"{SHA}\trefs/heads/main\n", "")
        self.tools: dict[str, Any] = {
            "git": Reply(0, "git version 2.45.0\n", ""),
            "gh": Reply(0, "gh version 2.60.0 (2025-01-01)\nhttps://example.invalid\n", ""),
            "claude": Reply(0, "2.1.300 (Claude Code)\n", ""),
        }
        self.pythons: dict[str, Any] = {
            "python3": Reply(0, "3.12.1\n", ""), "python": errors.ToolMissing("program not found on PATH: python"),
            "py": errors.ToolMissing("program not found on PATH: py"),
        }
        self.runner = FakeRunner()
        self.runner.on(is_python_probe, lambda argv: self.pythons[argv[0]])
        self.runner.on(lambda argv: len(argv) == 2 and argv[1] == "--version", self._version)
        self.runner.on(is_gh_api, lambda argv: route_gh(self.routes)(argv))
        self.runner.on(is_git, self._git)

    def _version(self, argv: tuple[str, ...]) -> Any:
        return self.tools[argv[0]]

    def _git(self, argv: tuple[str, ...]) -> Reply:
        args = git_args(argv)
        if args[:2] == ["rev-parse", "--show-toplevel"]:
            return Reply(0, f"{self.toplevel}\n", "") if self.toplevel else Reply(128, "", "fatal: not a git repository\n")
        if args[:2] == ["rev-parse", "--verify"]:
            return Reply(0, "b" * 40 + "\n", "")
        if args[0] == "symbolic-ref":
            return Reply(0, "feature/x\n", "")
        if args[0] == "status":
            return Reply(0, self.dirty, "")
        if args[:2] == ["remote", "get-url"]:
            return Reply(0, f"{self.remote_url}\n", "") if self.remote_url else Reply(2, "", "error: No such remote\n")
        if args[0] == "ls-remote":
            return self.ls_remote
        raise AssertionError(f"unexpected git call: {args}")

    def run(self, env: dict[str, str] | None = None, plugin_root: Path | None = None, **options: Any) -> doctor.Report:
        instance = doctor.Doctor(
            runner=self.runner,
            env={config.HOME_VARIABLE: str(self.config_home), **(env or {})},
            plugin_root=plugin_root or ROOT,
            clock=lambda: "2026-01-01T00:00:00Z",
            python_version=(3, 12, 1),
            which=lambda name: self.python3,
        )
        return instance.run(str(self.project), **options)


def cap(report: doctor.Report, cap_id: str) -> doctor.Capability:
    for item in report.capabilities:
        if item.id == cap_id:
            return item
    raise AssertionError(f"capability {cap_id} is missing; have {[c.id for c in report.capabilities]}")


def limit_ids(report: doctor.Report) -> set[str]:
    return {item["id"] for item in report.limits}


#: Every Git command the diagnostics may issue, spelled out. This list is the
#: oracle of the no-mutation tests; it does not rely on the module's own guard.
EXPECTED_GIT_CALLS = (
    ["rev-parse", "--show-toplevel"],
    ["rev-parse", "--verify", "--quiet", "HEAD"],
    ["symbolic-ref", "--quiet", "--short", "HEAD"],
    ["status", "--porcelain=v1", "-z", "--untracked-files=normal"],
    ["remote", "get-url", "origin"],
    ["ls-remote", "--heads", "origin", "refs/heads/main"],
)


class NoMutationTest(unittest.TestCase):
    def assert_read_only(self, runner: FakeRunner) -> None:
        self.assertTrue(runner.calls)
        for call in runner.calls:
            argv = call.argv
            if len(argv) == 2 and argv[1] == "--version":
                self.assertIn(argv[0], ("git", "gh", "claude"))
            elif is_python_probe(argv):
                self.assertEqual(argv[-3:], ("-I", "-c", doctor.PYTHON_PROBE))
                self.assertIn(argv[:-3], doctor.PYTHON_COMMANDS)
            elif is_gh_api(argv):
                self.assertEqual(gh_method(argv), "GET", argv)
                self.assertNotIn("--input", argv)
                self.assertIsNone(call.input)
            elif is_git(argv):
                self.assertIn(git_args(argv), EXPECTED_GIT_CALLS, argv)
                self.assertTrue(is_read_only(git_args(argv)), argv)
                self.assertIn("--no-optional-locks", argv)
            else:
                self.fail(f"doctor started an unexpected program: {argv}")

    def test_children_run_without_prompts(self) -> None:
        scenario = Scenario(self)
        scenario.run()
        for call in scenario.runner.calls:
            with self.subTest(argv=call.argv[:3]):
                self.assertIsNotNone(call.env)
                self.assertEqual(call.env["GIT_TERMINAL_PROMPT"], "0")
                self.assertEqual(call.env["GH_PROMPT_DISABLED"], "1")
                self.assertEqual(call.env["GIT_OPTIONAL_LOCKS"], "0")

    def test_happy_path_sends_only_get_and_read_only_git(self) -> None:
        scenario = Scenario(self)
        report = scenario.run()
        self.assert_read_only(scenario.runner)
        self.assertEqual(report.blocking, [])
        self.assertEqual(report.to_dict()["mutations"], 0)
        self.assertGreaterEqual(len(scenario.runner.calls_to("gh")), 10)

    def test_no_fetch_and_no_file_is_written_into_the_project(self) -> None:
        scenario = Scenario(self)
        before = sorted(p.name for p in scenario.project.rglob("*"))
        scenario.run()
        self.assertEqual(sorted(p.name for p in scenario.project.rglob("*")), before)
        self.assertFalse(any(git_args(c.argv)[:1] == ["fetch"] for c in scenario.runner.calls if is_git(c.argv)))

    def test_read_only_in_every_degraded_scenario(self) -> None:
        def protected(s: Scenario) -> None:
            s.routes["repos/octo/demo/branches/main/protection"] = gh_reply(
                200, {"required_pull_request_reviews": {"required_approving_review_count": 1}}
            )

        def denied(s: Scenario) -> None:
            for key in list(s.routes):
                if key not in ("user", "repos/octo/demo"):
                    s.routes[key] = gh_reply(403, {"message": "Resource not accessible"})

        def limited(s: Scenario) -> None:
            s.routes["repos/octo/demo/pulls"] = gh_reply(429, {"message": "slow down"}, {"Retry-After": "5"})

        for change in (protected, denied, limited):
            scenario = Scenario(self)
            change(scenario)
            with self.subTest(change=change.__name__):
                scenario.run()
                self.assert_read_only(scenario.runner)

    def test_offline_sends_no_request_at_all(self) -> None:
        scenario = Scenario(self)
        report = scenario.run(offline=True)
        self.assertEqual([c for c in scenario.runner.calls if is_gh_api(c.argv)], [])
        self.assertFalse(any(git_args(c.argv)[:1] == ["ls-remote"] for c in scenario.runner.calls if is_git(c.argv)))
        self.assertEqual(cap(report, "github.offline").status, doctor.NOT_RUN)


def tree(base: Path) -> dict[str, bytes | None]:
    """Every directory (``None``) and every file (its bytes) below ``base``."""
    return {
        item.relative_to(base).as_posix(): (item.read_bytes() if item.is_file() else None)
        for item in sorted(base.rglob("*"))
    }


IDENTITY = {"kind": "remote", "value": "github.com/octo/demo"}
SECRET = "CANARY-do-not-repeat"
NEW_IDS = (
    "settings.home", "settings.user", "settings.project", "models.policy", "models.access", "recovery.hooks",
    "recovery.hooks_fired", "recovery.python3", "recovery.usage_credits", "recovery.manual",
)


def layer_text(settings: dict[str, Any], identity: dict[str, str] | None = None) -> str:
    value: dict[str, Any] = {"schema": 1, "revision": 1, "updated_at": "2030-01-01T00:00:00Z", "settings": settings}
    if identity is not None:
        value["identity"] = identity
    return json.dumps(value)


class SettingsTest(unittest.TestCase):
    """The private settings and the model policy of the next run: read, never created, never guessed."""

    def save(self, scenario: Scenario, name: str, text: str) -> Path:
        path = (scenario.config_home / config.USER_FILE if name == "user"
                else config.project_file(scenario.config_home, IDENTITY))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_without_any_file_the_defaults_apply_and_nothing_is_created(self) -> None:
        for options in ({}, {"offline": True}):
            scenario = Scenario(self)
            before = tree(scenario.base)
            report = scenario.run(**options)
            with self.subTest(options=options):
                self.assertEqual(tree(scenario.base), before)
                self.assertFalse(scenario.config_home.exists())
                home = cap(report, "settings.home")
                self.assertEqual((home.status, home.data), (doctor.PASS, {"path": str(scenario.config_home),
                                                                         "exists": False}))
                self.assertIn("not created yet", home.detail)
                for name in ("user", "project"):
                    layer = cap(report, f"settings.{name}")
                    self.assertEqual((layer.status, layer.data["layer"]), (doctor.PASS, "absent"))
                    self.assertIn("built-in defaults", layer.detail)
                policy = cap(report, "models.policy")
                self.assertEqual(policy.status, doctor.PASS)
                self.assertIn("automatic, by role", policy.detail)
                self.assertIn("manager opus > sonnet > fable, planner fable > opus > sonnet, implementer opus > fable > "
                              "sonnet, reviewer fable > opus > sonnet, expert fable > opus > sonnet", policy.detail)
                self.assertIn("reviews: adaptive by risk (simple sonnet > opus > fable; normal opus > fable > sonnet; "
                              "complex fable > opus > sonnet; sensitive fable > opus > sonnet)", policy.detail)
                self.assertIn("automatic recovery on (with no reset time after 30, 60, 90, 130 min, then every 300 min "
                              "for at most 7 days; 2 min after a recorded reset)", policy.detail)
                self.assertIn("cannot select or verify the model of a session", policy.detail)
                self.assertIn("records what the Manager or a hook reports", policy.detail)
                self.assertEqual(policy.data, {"mode": "auto", "priority": ["fable", "opus", "sonnet"],
                                               "return_preferred": True, "recovery": "auto", "ignored_roles": [],
                                               "unenforced_roles": ["manager"], "origins": {}})
                self.assertIn("the model list of the manager cannot be enforced", policy.detail)
                self.assertEqual(report.blocking, [])
                self.assertTrue(set(NEW_IDS) <= {item.id for item in report.capabilities})

    def test_the_new_checks_start_no_program_and_send_nothing(self) -> None:
        scenario = Scenario(self)
        report = scenario.run(offline=True)
        self.assertEqual([c for c in scenario.runner.calls if is_gh_api(c.argv)], [])
        for call in scenario.runner.calls:
            if len(call.argv) == 2 and call.argv[1] == "--version":
                self.assertIn(call.argv[0], ("git", "gh", "claude"))
            elif is_python_probe(call.argv):
                self.assertEqual(call.argv[-2:], ("-c", doctor.PYTHON_PROBE))
            else:
                self.assertTrue(is_git(call.argv), call.argv)
                self.assertIn(git_args(call.argv), EXPECTED_GIT_CALLS, call.argv)
                self.assertIn("--no-optional-locks", call.argv)
                self.assertEqual(call.env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(report.to_dict()["mutations"], 0)

    def test_a_setting_without_effect_is_a_finding_that_blocks_nothing(self) -> None:
        for settings, text in (
            ({}, None), ({"review.max_rounds": "10"}, None), ({"limits.after_analysis": "0"}, None),
            ({"review.max_rounds": "2"}, None),
            ({"review.max_rounds": "2", "limits.after_analysis": "3"}, "limits.after_analysis (review.max_rounds 2"),
            ({"review.max_rounds": "2", "limits.fix_rounds": "3"}, "limits.fix_rounds (review.max_rounds 2"),
            ({"review.routing": "fixed", "review.simple": "opus"}, "review.simple (review.routing is fixed)"),
            ({"models.strict": "opus", "roles.planner": "fable"}, "roles.planner (strict uses one model)"),
        ):
            with self.subTest(settings=settings):
                scenario = Scenario(self)
                for key, value in settings.items():
                    config.set_value(key, value, project=scenario.project, home=scenario.config_home,
                                     runner=scenario.runner)
                report = scenario.run(offline=True)
                found = cap(report, "settings.conflicts")
                self.assertEqual((found.status, found.blocking, report.blocking),
                                 (doctor.PASS if text is None else doctor.FAIL, False, []), found.detail)
                self.assertIn(text or "no setting you made is left without effect", found.detail)

    def test_saved_settings_are_read_from_both_layers(self) -> None:
        scenario = Scenario(self)
        self.save(scenario, "user", layer_text({"recovery.auto": False, "reports.detail": "brief"}))
        self.save(scenario, "project", layer_text(
            {"models.mode": "custom", "models.priority": ["opus", "haiku"], "roles.manager": ["opus"],
             "roles.reviewer": ["haiku"]}, IDENTITY))
        before = tree(scenario.base)
        report = scenario.run(offline=True)
        self.assertEqual(tree(scenario.base), before)
        self.assertIn("exists", cap(report, "settings.home").detail)
        user, project = cap(report, "settings.user"), cap(report, "settings.project")
        self.assertEqual((user.status, user.data["layer"]), (doctor.PASS, "ok"))
        self.assertIn("2 setting(s) saved, revision 1", user.detail)
        self.assertEqual((project.status, project.data["layer"]), (doctor.PASS, "ok"))
        policy = cap(report, "models.policy")
        self.assertEqual(policy.status, doctor.PASS)
        self.assertIn("your order opus > haiku", policy.detail)
        self.assertIn("reviewer haiku", policy.detail)
        self.assertIn("automatic recovery off", policy.detail)
        self.assertIn("the model list of the manager cannot be enforced", policy.detail)
        self.assertEqual((policy.data["mode"], policy.data["recovery"]), ("custom", "manual"))
        self.assertEqual((policy.data["ignored_roles"], policy.data["unenforced_roles"]), ([], ["manager"]))
        self.assertEqual(policy.data["origins"]["recovery.auto"], "user")
        self.assertEqual(policy.data["origins"]["models.priority"], "project")

    def test_a_strict_model_ignores_the_role_lists(self) -> None:
        scenario = Scenario(self)
        self.save(scenario, "user", layer_text(
            {"models.mode": "strict", "models.strict": "opus", "roles.manager": ["sonnet"],
             "roles.reviewer": ["haiku"]}))
        policy = cap(scenario.run(offline=True), "models.policy")
        self.assertEqual(policy.status, doctor.PASS)
        self.assertIn("strict: opus only", policy.detail)
        self.assertIn("the saved model lists of manager, reviewer are ignored under the strict model", policy.detail)
        self.assertEqual((policy.data["ignored_roles"], policy.data["unenforced_roles"]),
                         (["manager", "reviewer"], []))
        self.assertEqual(policy.data["priority"], ["opus"])

    def test_a_damaged_settings_file_fails_with_its_remedy_and_is_left_alone(self) -> None:
        cases = {
            "not JSON": "{not json " + SECRET,
            "not an object": json.dumps([SECRET]),
            "unknown key": layer_text({SECRET: "x"}),
            "bad value": layer_text({"models.strict": SECRET, "models.mode": "strict"}),
            "later schema": json.dumps({"schema": 99, "note": SECRET}),
        }
        for name in ("user", "project"):
            for label, text in cases.items():
                scenario = Scenario(self)
                if name == "project" and label in ("unknown key", "bad value"):
                    text = layer_text(json.loads(text)["settings"], IDENTITY)
                path = self.save(scenario, name, text)
                before = tree(scenario.base)
                report = scenario.run(offline=True)
                with self.subTest(layer=name, case=label):
                    self.assertEqual(tree(scenario.base), before)
                    self.assertEqual(path.read_text(encoding="utf-8"), text)
                    layer = cap(report, f"settings.{name}")
                    self.assertEqual((layer.status, layer.blocking, layer.data["layer"]),
                                     (doctor.FAIL, True, "unreadable"))
                    self.assertIn(f"config reset --{name}", layer.detail)
                    self.assertIn("A run is not started with it", layer.detail)
                    self.assertIn(f"settings.{name}", report.blocking)
                    other = cap(report, "settings.project" if name == "user" else "settings.user")
                    self.assertEqual(other.status, doctor.PASS)
                    policy = cap(report, "models.policy")
                    self.assertEqual(policy.status, doctor.NOT_RUN)  # never the defaults in its place
                    self.assertIn(f"{name} layer", policy.detail)
                    # What the file holds is data: none of it is repeated.
                    self.assertNotIn(SECRET, json.dumps(report.to_dict()))
                    self.assertNotIn(SECRET, doctor.render_text(report))

    def test_the_start_refuses_what_the_diagnostics_call_blocking(self) -> None:
        """The failure is not stricter than the module: the same file makes the settings unusable for a run."""
        scenario = Scenario(self)
        self.save(scenario, "user", "{")
        with self.assertRaises(config.ConfigError) as caught:
            config.resolve(scenario.project, home=scenario.config_home, runner=scenario.runner, plugin_root=ROOT)
        self.assertEqual(caught.exception.code, config.UNREADABLE)
        self.assertIn("settings.user", scenario.run(offline=True).blocking)

    def test_a_file_of_another_project_blocks_as_the_start_does(self) -> None:
        """Display, check, diagnostics and start agree: the file is not applied and a run is refused."""
        scenario = Scenario(self)
        self.save(scenario, "project", layer_text({"recovery.auto": False},
                                                  {"kind": "remote", "value": "github.com/octo/other"}))
        report = scenario.run(offline=True)
        project = cap(report, "settings.project")
        self.assertEqual((project.status, project.blocking, project.data["layer"]), (doctor.FAIL, True, "foreign"))
        self.assertIn("is not applied", project.detail)
        self.assertIn("`config reset --project` (a preview, then the confirmation); then set the override again",
                      project.detail)
        self.assertEqual(cap(report, "models.policy").status, doctor.NOT_RUN)
        self.assertEqual(report.blocking, ["settings.project"])
        with self.assertRaises(config.ConfigError):
            config.resolve(scenario.project, home=scenario.config_home, runner=scenario.runner, plugin_root=ROOT)

    def test_an_override_left_behind_by_a_new_identity_blocks(self) -> None:
        """A strict override saved before the origin changed is not replaced by the defaults in silence."""
        scenario = Scenario(self)
        old = {"kind": "path", "value": os.path.realpath(scenario.project)}
        value = json.loads(layer_text({"models.mode": "strict", "models.strict": "opus"}, old))
        value["checkout"] = os.path.realpath(scenario.project)
        path = config.project_file(scenario.config_home, old)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(value), encoding="utf-8")
        before = tree(scenario.base)
        report = scenario.run(offline=True)
        self.assertEqual(tree(scenario.base), before)
        project = cap(report, "settings.project")
        self.assertEqual((project.status, project.blocking, project.data["layer"]), (doctor.FAIL, True, "orphaned"))
        self.assertIn("while the project had another identity", project.detail)
        self.assertIn("`config reset --project`", project.detail)
        self.assertIn("then set the override again", project.detail)
        self.assertEqual(cap(report, "models.policy").status, doctor.NOT_RUN)
        self.assertIn("settings.project", report.blocking)

    def test_outside_a_repository_there_is_no_project_layer(self) -> None:
        scenario = Scenario(self)
        scenario.toplevel = None
        report = scenario.run()
        project = cap(report, "settings.project")
        self.assertEqual((project.status, project.blocking), (doctor.NOT_RUN, False))
        self.assertIn("not a Git repository", project.detail)
        self.assertEqual(cap(report, "settings.user").status, doctor.PASS)
        self.assertEqual(cap(report, "models.policy").status, doctor.PASS)

    def test_a_settings_directory_that_is_not_absolute_blocks(self) -> None:
        scenario = Scenario(self)
        report = scenario.run(env={config.HOME_VARIABLE: "relative/place"}, offline=True)
        home = cap(report, "settings.home")
        self.assertEqual((home.status, home.blocking), (doctor.FAIL, True))
        self.assertIn(config.HOME_VARIABLE, home.detail)
        self.assertEqual(cap(report, "models.policy").status, doctor.NOT_RUN)
        self.assertNotIn("settings.user", [item.id for item in report.capabilities])
        self.assertFalse((Path.cwd() / "relative").exists())

    def test_a_settings_directory_inside_the_project_is_not_read(self) -> None:
        scenario = Scenario(self)
        inside = scenario.project / "settings"
        report = scenario.run(env={config.HOME_VARIABLE: str(inside)}, offline=True)
        user = cap(report, "settings.user")
        self.assertEqual((user.status, user.blocking), (doctor.NOT_RUN, False))
        self.assertIn("inside the project", user.detail)
        self.assertEqual(cap(report, "models.policy").status, doctor.PASS)  # nothing there: the defaults apply
        self.assertFalse(inside.exists())
        inside.mkdir()
        (inside / config.USER_FILE).write_text(layer_text({"recovery.auto": False}), encoding="utf-8")
        report = scenario.run(env={config.HOME_VARIABLE: str(inside)}, offline=True)
        user = cap(report, "settings.user")
        self.assertEqual((user.status, user.blocking), (doctor.FAIL, True))
        self.assertIn("move the settings out of there", user.detail)  # the step that works here
        self.assertNotIn("config reset", user.detail)
        self.assertEqual(cap(report, "models.policy").status, doctor.NOT_RUN)

    def test_a_refused_target_reads_no_settings(self) -> None:
        scenario = Scenario(self)
        scenario.toplevel = str(ROOT)
        self.save(scenario, "user", "{")
        report = scenario.run()
        self.assertEqual(report.blocking, ["project.identity"])
        self.assertEqual(cap(report, "settings.home").status, doctor.NOT_RUN)
        self.assertEqual(cap(report, "models.policy").status, doctor.NOT_RUN)
        self.assertNotIn("settings.user", [item.id for item in report.capabilities])

    def test_whether_the_account_can_use_a_model_is_never_claimed(self) -> None:
        for options in ({}, {"offline": True}):
            access = cap(Scenario(self).run(**options), "models.access")
            self.assertEqual((access.status, access.unverified, access.blocking), (doctor.NOT_RUN, True, False))
            self.assertIn("diagnostics send none", access.detail)
            self.assertIn("cannot select or verify the model of a session", access.detail)


class RecoveryMeansTest(unittest.TestCase):
    """What recovery after a usage limit rests on: the hooks of this copy, python3, and the manual steps."""

    def plugin(self, scenario: Scenario, hooks: Any = "real", template: bool = True, fallback: bool = False) -> Path:
        root = scenario.base / "a plugin"
        (root / ".claude-plugin").mkdir(parents=True)
        (root / ".claude-plugin" / "plugin.json").write_text(
            json.dumps({"name": "gvidanto", "version": "0.1.0"}), encoding="utf-8")
        if hooks is not None:
            (root / "hooks").mkdir()
            text = (ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8") if hooks == "real" else hooks
            (root / "hooks" / "hooks.json").write_text(text, encoding="utf-8")
        if template:
            (root / "templates").mkdir()
            (root / "templates" / "scheduled-task.md").write_text("wake up\n", encoding="utf-8")
        if fallback:
            (root / "fallback.json").write_text("{}", encoding="utf-8")
        return root

    def test_the_shipped_hooks_are_found_and_never_said_to_fire(self) -> None:
        report = Scenario(self).run(offline=True)
        hooks = cap(report, "recovery.hooks")
        self.assertEqual((hooks.status, hooks.data), (doctor.PASS, {"events": ["StopFailure", "SessionStart"]}))
        self.assertIn("hooks/hooks.json names StopFailure and SessionStart", hooks.detail)
        fired = cap(report, "recovery.hooks_fired")
        self.assertEqual((fired.status, fired.unverified), (doctor.NOT_RUN, True))
        self.assertIn("never observed by the module", fired.detail)
        python = cap(report, "recovery.python3")
        self.assertEqual((python.status, python.data), (doctor.PASS, {"path": "/usr/bin/python3"}))
        self.assertIn("(Python 3.12.1)", python.detail)

    def test_missing_or_damaged_hooks_fail_without_blocking(self) -> None:
        one = json.dumps({"hooks": {"StopFailure": [{"hooks": [
            {"type": "command", "command": 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" hook stop-failure'}]}]}})
        other = json.dumps({"hooks": {
            "StopFailure": [{"hooks": [{"type": "command", "command": "python3 x hook stop-failure"}]}],
            "SessionStart": [{"hooks": [{"type": "command", "command": "sh something-else " + SECRET}]}]}})
        cases = {
            "missing": (None, "is missing from this copy", []),
            "not JSON": ("{" + SECRET, "is not JSON text", []),
            "not an object": (json.dumps([1, 2]), "does not start the module for StopFailure, SessionStart", []),
            "one event": (one, "does not start the module for SessionStart", ["StopFailure"]),
            "another command": (other, "does not start the module for SessionStart", ["StopFailure"]),
            "too large": (" " * (doctor.MAX_HOOKS_BYTES + 1), "is larger than", []),
        }
        for label, (text, expected, events) in cases.items():
            scenario = Scenario(self)
            root = self.plugin(scenario, hooks=text)
            before = tree(scenario.base)
            report = scenario.run(offline=True, plugin_root=root)
            with self.subTest(case=label):
                self.assertEqual(tree(scenario.base), before)
                hooks = cap(report, "recovery.hooks")
                self.assertEqual((hooks.status, hooks.blocking, hooks.data), (doctor.FAIL, False, {"events": events}))
                self.assertIn(expected, hooks.detail)
                self.assertIn("recorded by hand (`gvidanto limit`)", hooks.detail)
                self.assertNotIn("recovery.hooks", report.blocking)
                self.assertEqual(cap(report, "recovery.hooks_fired").status, doctor.NOT_RUN)
                self.assertNotIn(SECRET, doctor.render_text(report))

    def test_a_fallback_installation_has_no_hooks(self) -> None:
        scenario = Scenario(self)
        root = self.plugin(scenario, hooks=None, fallback=True)
        report = scenario.run(offline=True, plugin_root=root)
        hooks = cap(report, "recovery.hooks")
        self.assertEqual((hooks.status, hooks.blocking), (doctor.UNSUPPORTED, False))
        self.assertIn("a fallback installation has no hooks", hooks.detail)
        ids = [item.id for item in report.capabilities]
        self.assertNotIn("recovery.hooks_fired", ids)
        self.assertNotIn("recovery.python3", ids)
        self.assertEqual(cap(report, "recovery.usage_credits").status, doctor.NOT_RUN)
        self.assertIn("the host itself may go on past a limit at a cost", cap(report, "recovery.usage_credits").detail)
        manual = cap(report, "recovery.manual")
        self.assertEqual(manual.status, doctor.PASS)
        self.assertIn("a wake-up continues nothing in a fallback installation", manual.detail)
        self.assertNotIn("wakes the run", manual.detail)
        self.assertIn("wakes the run", cap(Scenario(self).run(offline=True), "recovery.manual").detail)

    def test_python3_missing_from_the_path_fails_without_blocking(self) -> None:
        scenario = Scenario(self)
        scenario.python3 = None
        report = scenario.run(offline=True)
        python = cap(report, "recovery.python3")
        self.assertEqual((python.status, python.blocking, python.data), (doctor.FAIL, False, {"path": None}))
        self.assertIn("the hook command fails and the host ignores it", python.detail)
        self.assertEqual(report.blocking, [])
        self.assertTrue(all(is_python_probe(c.argv) and c.argv[-1] == doctor.PYTHON_PROBE
                            for c in scenario.runner.calls if c.argv[0].startswith("py")))

    def test_python3_is_looked_up_with_the_lookup_of_the_module(self) -> None:
        from gvidanto import proc

        # No shell and no lookup in the current directory: the same function finds git and gh.
        self.assertIs(doctor.Doctor.__init__.__kwdefaults__["which"], proc.which)

    def test_usage_credits_are_never_read(self) -> None:
        for options in ({}, {"offline": True}):
            credits = cap(Scenario(self).run(**options), "recovery.usage_credits")
            self.assertEqual((credits.status, credits.unverified, credits.blocking), (doctor.NOT_RUN, True, False))
            self.assertIn("/usage-credits", credits.detail)
            self.assertIn("Gvidanto never enables, requests or spends paid credits", credits.detail)

    def test_the_manual_steps_are_named(self) -> None:
        manual = cap(Scenario(self).run(offline=True), "recovery.manual")
        self.assertEqual((manual.status, manual.data), (doctor.PASS, {"template": True}))
        for step in ("/gvidanto:resume", "gvidanto limit [--until TIME] [--shared | --model ALIAS]",
                     "templates/scheduled-task.md", "only the owner creates it"):
            self.assertIn(step, manual.detail)
        scenario = Scenario(self)
        report = scenario.run(offline=True, plugin_root=self.plugin(scenario, template=False))
        manual = cap(report, "recovery.manual")
        self.assertEqual((manual.status, manual.blocking, manual.data), (doctor.FAIL, False, {"template": False}))
        self.assertIn("/gvidanto:resume", manual.detail)
        self.assertIn("is missing from this copy", manual.detail)

    def test_the_text_form_shows_the_new_lines(self) -> None:
        text = doctor.render_text(Scenario(self).run(offline=True))
        for cap_id in NEW_IDS:
            self.assertIn(cap_id, text)
        self.assertIn("Nothing was changed.", text)


class PythonCommandTest(unittest.TestCase):
    """The commands of the skills are really run: a name on the path proves nothing (F40)."""

    def found(self, **pythons: Any) -> tuple[doctor.Report, doctor.Capability]:
        scenario = Scenario(self)
        scenario.pythons.update(pythons)
        report = scenario.run(offline=True)
        return report, cap(report, "env.python_command")

    def test_a_stand_in_of_the_store_is_no_python(self) -> None:
        store = Reply(9009, "", "Python was not found; run without arguments to install from the Microsoft Store\n")
        report, python = self.found(python3=store, python=store, py=Reply(0, "3.13.2\r\n", ""))
        self.assertEqual((python.status, python.data), (doctor.PASS, {"python3": None, "python": None, "py -3": "3.13.2"}))
        self.assertIn("python3: a stand-in that only names the Microsoft Store", python.detail)
        self.assertIn("The skills start the module with py -3, after python3 failed", python.detail)
        hook = cap(report, "recovery.python3")
        self.assertEqual((hook.status, hook.blocking), (doctor.FAIL, False))
        self.assertIn("a stand-in", hook.detail)
        self.assertEqual(report.blocking, [])

    def test_what_starts_no_usable_python_is_named(self) -> None:
        missing = errors.ToolMissing("program not found")
        for reply, text in (
            (Reply(0, "3.9.6\n", ""), "Python 3.9.6 is too old"),
            (Reply(0, "Python 3.12\n", ""), "starts no Python 3 (exit code 0)"),
            (Reply(1, "", "boom"), "starts no Python 3 (exit code 1)"),
            (errors.ToolTimeout("too slow"), "did not answer within 15 s"),
            (missing, "not on PATH"),
        ):
            with self.subTest(text=text):
                report, python = self.found(python3=reply)
                self.assertEqual((python.status, python.blocking), (doctor.FAIL, True))
                self.assertIn("python3: " + text, python.detail)
                self.assertEqual(report.blocking, ["env.python_command"])

    def test_asking_for_a_python_never_installs_one(self) -> None:
        with mock.patch.dict(os.environ, {"PYLAUNCHER_ALLOW_INSTALL": "1", "PYTHON_MANAGER_AUTOMATIC_INSTALL": "true"}):
            scenario = Scenario(self)
            scenario.run(offline=True)
        probes = [call for call in scenario.runner.calls if is_python_probe(call.argv)]
        self.assertEqual(len(probes), 3)
        for call in probes:
            self.assertFalse("PYLAUNCHER_ALLOW_INSTALL" in call.env, "the launcher may install")
            self.assertEqual(call.env.get("PYTHON_MANAGER_AUTOMATIC_INSTALL"), "false")

    def test_the_real_command_answers_with_its_version(self) -> None:
        version, text = doctor.Doctor()._python_command((sys.executable,))
        self.assertEqual(version, ".".join(str(part) for part in sys.version_info[:3]), text)


class ReportShapeTest(unittest.TestCase):
    def test_statuses_come_from_the_closed_set(self) -> None:
        report = Scenario(self).run()
        for item in report.capabilities:
            self.assertIn(item.status, doctor.STATUSES)
        self.assertEqual(sum(report.summary().values()), len(report.capabilities))
        ids = [item.id for item in report.capabilities]
        self.assertEqual(len(ids), len(set(ids)))

    def test_json_form(self) -> None:
        data = json.loads(json.dumps(Scenario(self).run().to_dict()))
        self.assertEqual(
            set(data),
            {"gvidanto", "environment", "generated_at", "project", "capabilities", "limits", "summary", "blocking", "mutations", "repairs"},
        )
        self.assertEqual(data["environment"], "local")
        self.assertEqual(data["project"]["repository"], "octo/demo")
        self.assertEqual(data["project"]["target_branch"], "main")
        self.assertEqual(data["project"]["target_sha"], SHA)
        for item in data["capabilities"]:
            self.assertEqual(
                set(item), {"id", "area", "title", "status", "detail", "blocking", "unverified", "data"}
            )

    def test_text_form_states_that_nothing_changed(self) -> None:
        text = doctor.render_text(Scenario(self).run())
        self.assertIn("Nothing was changed.", text)
        self.assertIn("github.write", text)
        self.assertIn("[unverified]", text)
        self.assertNotIn("Blocking:", text)

    def test_unknown_status_is_refused(self) -> None:
        report = doctor.Report(environment="local", generated_at="now")
        with self.assertRaises(ValueError):
            report.add(doctor.Capability("x", "y", "z", "MAYBE"))


class RightsAreNeverAssumedTest(unittest.TestCase):
    def test_reported_write_right_is_not_a_pass(self) -> None:
        item = cap(Scenario(self).run(), "github.write")
        self.assertEqual(item.status, doctor.NOT_RUN)
        self.assertTrue(item.unverified)
        self.assertIn("not exercised", item.detail)

    def test_write_right_is_never_pass_in_any_variant(self) -> None:
        variants = [
            {"pull": True, "push": True, "admin": True},
            {"pull": True, "push": False, "admin": False},
            None,
            "weird",
        ]
        for permissions in variants:
            scenario = Scenario(self)
            scenario.routes["repos/octo/demo"] = gh_reply(200, repo_info(permissions=permissions))
            with self.subTest(permissions=permissions):
                self.assertNotEqual(cap(scenario.run(), "github.write").status, doctor.PASS)

    def test_missing_push_right_limits_the_run_to_planning(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo"] = gh_reply(
            200, repo_info(permissions={"pull": True, "push": False, "admin": False})
        )
        report = scenario.run()
        self.assertEqual(cap(report, "github.write").status, doctor.FAIL)
        self.assertIn("rights.push", limit_ids(report))

    def test_unreadable_protection_is_unverified_not_absent(self) -> None:
        for reply in (
            gh_reply(403, {"message": "Resource not accessible by integration"}),
            gh_reply(404, {"message": "Not Found"}),
            gh_reply(500, {"message": "boom"}),
        ):
            scenario = Scenario(self)
            scenario.routes["repos/octo/demo/branches/main/protection"] = reply
            item = cap(scenario.run(), "github.protection")
            with self.subTest(reply=reply.stdout[:20]):
                self.assertEqual(item.status, doctor.NOT_RUN)
                self.assertTrue(item.unverified)

    def test_rules_a_private_repositorys_plan_does_not_offer_are_explained(self) -> None:
        """D-089: GitHub's plan refusal is named as such and stays unverified in diagnostics."""
        plan = gh_reply(403, {"message": "Upgrade to GitHub Pro or make this repository public to enable this feature."})
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo/branches/main/protection"] = plan
        scenario.routes["repos/octo/demo/rules/branches/main"] = plan
        report = scenario.run()
        for name in ("github.protection", "github.rules"):
            item = cap(report, name)
            with self.subTest(name=name):
                self.assertEqual(item.status, doctor.NOT_RUN)
                self.assertTrue(item.unverified)
                self.assertIn("not offered for a private repository on its owner's plan", item.detail)
                self.assertIn("if this repository is private, GitHub enforces none there", item.detail)

    def test_absent_protection_is_a_verified_fact(self) -> None:
        item = cap(Scenario(self).run(), "github.protection")
        self.assertEqual(item.status, doctor.PASS)
        self.assertFalse(item.unverified)
        self.assertEqual(item.data, {"present": False})

    def test_deployment_absence_is_always_unverified(self) -> None:
        item = cap(Scenario(self).run(), "github.deploy")
        self.assertTrue(item.unverified)
        self.assertIn("not visible by reading", item.detail)

    def test_subagents_are_left_to_the_manager_session(self) -> None:
        item = cap(Scenario(self).run(), "env.subagents")
        self.assertEqual(item.status, doctor.NOT_RUN)
        self.assertTrue(item.unverified)


class LimitsTest(unittest.TestCase):
    def test_required_approval_and_checks_are_limits(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo/branches/main/protection"] = gh_reply(
            200,
            {
                "required_pull_request_reviews": {"required_approving_review_count": 2},
                "required_status_checks": {"strict": True, "contexts": ["build", "lint"]},
                "enforce_admins": {"enabled": True},
                "required_conversation_resolution": {"enabled": True},
            },
        )
        report = scenario.run()
        item = cap(report, "github.protection")
        self.assertEqual(item.status, doctor.PASS)
        self.assertEqual(item.data["required_approvals"], 2)
        self.assertEqual(item.data["required_checks"], ["build", "lint"])
        self.assertTrue(item.data["up_to_date_required"])
        self.assertTrue(item.data["enforce_admins"])
        self.assertTrue(item.data["conversation_resolution"])
        self.assertLessEqual({"approval.required", "checks.required"}, limit_ids(report))

    def test_ruleset_approval_and_merge_queue_are_limits(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo/rules/branches/main"] = gh_reply(
            200,
            [
                {"type": "pull_request", "parameters": {"required_approving_review_count": 1}},
                {"type": "merge_queue", "parameters": {}},
                {"type": "deletion"},
            ],
        )
        report = scenario.run()
        self.assertEqual(cap(report, "github.rules").data["types"], ["deletion", "merge_queue", "pull_request"])
        self.assertLessEqual({"approval.required.ruleset", "merge_queue"}, limit_ids(report))

    def test_workflows_raise_the_cost_question(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo/actions/workflows"] = gh_reply(
            200,
            {
                "total_count": 2,
                "workflows": [
                    {"name": "CI", "path": ".github/workflows/ci.yml", "state": "active"},
                    {"name": "Old", "path": ".github/workflows/old.yml", "state": "disabled_manually"},
                ],
            },
        )
        report = scenario.run()
        item = cap(report, "github.workflows")
        self.assertEqual(item.data["workflows"], [".github/workflows/ci.yml"])
        self.assertTrue(item.unverified)
        self.assertIn("ci.workflows", limit_ids(report))

    def test_no_listed_workflow_is_not_proof_that_nothing_builds(self) -> None:
        report = Scenario(self).run()
        item = cap(report, "github.workflows")
        self.assertEqual(item.status, doctor.PASS)
        self.assertTrue(item.unverified)
        self.assertIn("not visible", item.detail)
        self.assertNotIn("ci.workflows", limit_ids(report))

    def test_deployment_check_without_a_successful_read_is_not_run(self) -> None:
        scenario = Scenario(self)
        denied = gh_reply(403, {"message": "Resource not accessible"})
        scenario.routes["repos/octo/demo/deployments"] = denied
        scenario.routes["repos/octo/demo/environments"] = denied
        report = scenario.run()
        item = cap(report, "github.deploy")
        self.assertEqual(item.status, doctor.NOT_RUN)
        self.assertTrue(item.unverified)
        # P7, cloud session (D-092): what cannot be read may exist, and the owner is told what follows.
        self.assertIn("deploy.unknown", limit_ids(report))
        (limit,) = [entry["text"] for entry in report.limits if entry["id"] == "deploy.unknown"]
        self.assertIn("--store-deploy-unknown", limit)
        self.assertEqual(report.blocking, [])

        partly = Scenario(self)
        partly.routes["repos/octo/demo/deployments"] = denied
        report = partly.run()
        item = cap(report, "github.deploy")
        self.assertEqual(item.status, doctor.PASS)
        self.assertTrue(item.unverified)
        self.assertEqual(len(item.data["unknown"]), 1)
        self.assertIn("deploy.unknown", limit_ids(report))
        self.assertNotIn("deploy.unknown", limit_ids(Scenario(self).run()))
        # Only a refusal is what a run reads as "may exist"; another failure gets no such advice.
        for reply in (gh_reply(502, {"message": "Bad gateway"}), gh_reply(404, {"message": "Not Found"})):
            broken = Scenario(self)
            broken.routes["repos/octo/demo/deployments"] = reply
            broken.routes["repos/octo/demo/environments"] = reply
            report = broken.run()
            self.assertEqual(cap(report, "github.deploy").status, doctor.NOT_RUN)
            self.assertNotIn("deploy.unknown", limit_ids(report))

    def test_deployment_signals_must_be_agreed(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo"] = gh_reply(200, repo_info(has_pages=True))
        scenario.routes["repos/octo/demo/deployments"] = gh_reply(200, [{"id": 1}])
        scenario.routes["repos/octo/demo/environments"] = gh_reply(
            200, {"total_count": 1, "environments": [{"name": "production"}]}
        )
        report = scenario.run()
        self.assertEqual(len(cap(report, "github.deploy").data["signals"]), 3)
        self.assertIn("deploy.possible", limit_ids(report))
        self.assertNotIn("deploy.unknown", limit_ids(report))

    def test_auto_merge_on_an_open_pull_request_is_reported(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo/pulls"] = gh_reply(
            200, [{"number": 4, "auto_merge": {"merge_method": "squash"}}, {"number": 5, "auto_merge": None}]
        )
        report = scenario.run()
        self.assertEqual(cap(report, "github.pulls").data, {"open": [4, 5], "auto_merge": [4]})
        self.assertIn("automation.auto_merge", limit_ids(report))

    def test_public_visibility_is_a_limit(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo"] = gh_reply(200, repo_info(visibility="public"))
        report = scenario.run()
        self.assertIn("visibility.public", limit_ids(report))
        self.assertNotIn("visibility.public", limit_ids(Scenario(self).run()))
        # The sentence names what is public and the option a public service branch needs (D-109).
        text = next(item["text"] for item in report.limits if item["id"] == "visibility.public")
        self.assertIn("visible to everyone", text)
        self.assertIn("--store-public", text)
        self.assertNotIn("never", text)

    def test_a_missing_state_branch_names_the_option_that_creates_it(self) -> None:
        item = cap(Scenario(self).run(), "github.state_branch")
        self.assertIn("does not exist yet", item.detail)
        self.assertIn("--store-branch", item.detail)
        self.assertNotIn("permission", item.detail)

    def test_existing_state_branch_is_recognised(self) -> None:
        scenario = Scenario(self)
        scenario.routes[STATE_REFS] = gh_reply(200, [{"ref": "refs/heads/gvidanto/_state/main"}])
        item = cap(scenario.run(), "github.state_branch")
        self.assertIn("can be resumed", item.detail)
        self.assertEqual(item.data["expected"], "gvidanto/_state/main")

    def test_target_option_selects_another_branch(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo/branches/release/1.x"] = gh_reply(
            200, {"name": "release/1.x", "protected": True, "commit": {"sha": SHA}}
        )
        scenario.routes["repos/octo/demo/branches/release/1.x/protection"] = gh_reply(404, {"message": "Branch not protected"})
        scenario.routes["repos/octo/demo/rules/branches/release/1.x"] = gh_reply(200, [])
        report = scenario.run(target="release/1.x")
        self.assertEqual(cap(report, "github.target").data["branch"], "release/1.x")
        self.assertEqual(cap(report, "github.state_branch").data["expected"], "gvidanto/_state/release/1.x")


class BlockingProblemsTest(unittest.TestCase):
    def test_old_python_blocks(self) -> None:
        scenario = Scenario(self)
        instance = doctor.Doctor(runner=scenario.runner, env={}, plugin_root=ROOT, python_version=(3, 10, 9))
        report = instance.run(str(scenario.project), offline=True)
        self.assertEqual(cap(report, "env.python").status, doctor.FAIL)
        self.assertIn("env.python", report.blocking)

    def test_missing_github_cli_blocks_and_skips_github(self) -> None:
        scenario = Scenario(self)
        scenario.tools["gh"] = errors.ToolMissing("program not found on PATH: gh")
        report = scenario.run()
        self.assertIn("env.gh", report.blocking)
        self.assertEqual(cap(report, "github.repo").status, doctor.NOT_RUN)
        self.assertEqual([c for c in scenario.runner.calls if is_gh_api(c.argv)], [])

    def test_a_git_that_ignores_the_protections_blocks(self) -> None:
        """P9, review finding H2: below 2.32 Git ignores the settings that switch hooks and helpers off."""
        for line, old in (("git version 2.30.2\n", True), ("git version 2.31.9.windows.1\n", True),
                          ("git version 2.32.0\n", False), ("git version 2.39.2.windows.1\n", False),
                          ("git version 3.0.0\n", False), ("some other output\n", False)):
            with self.subTest(line=line.strip()):
                scenario = Scenario(self)
                scenario.tools["git"] = Reply(0, line, "")
                report = scenario.run()
                item = cap(report, "env.git")
                if old:
                    self.assertEqual(item.status, doctor.FAIL)
                    self.assertIn("Git 2.32 or newer is required", item.detail)
                    self.assertIn("env.git", report.blocking)
                    self.assertEqual(cap(report, "project.repo").status, doctor.NOT_RUN)
                    self.assertIn("missing or too old", cap(report, "project.repo").detail)
                else:
                    self.assertEqual((item.status, item.detail), (doctor.PASS, line.strip()))
                    self.assertNotIn("env.git", report.blocking)

    def test_missing_git_blocks_and_skips_the_project(self) -> None:
        scenario = Scenario(self)
        scenario.tools["git"] = errors.ToolMissing("program not found on PATH: git")
        report = scenario.run()
        self.assertIn("env.git", report.blocking)
        self.assertEqual(cap(report, "project.repo").status, doctor.NOT_RUN)

    def test_missing_claude_cli_does_not_block(self) -> None:
        scenario = Scenario(self)
        scenario.tools["claude"] = errors.ToolMissing("program not found on PATH: claude")
        report = scenario.run()
        self.assertEqual(cap(report, "env.claude_cli").status, doctor.NOT_RUN)
        self.assertEqual(report.blocking, [])

    def test_unauthenticated_blocks_with_the_one_needed_action(self) -> None:
        scenario = Scenario(self)
        scenario.routes["user"] = gh_reply(401, {"message": "Bad credentials"})
        report = scenario.run()
        item = cap(report, "github.auth")
        self.assertEqual(item.status, doctor.FAIL)
        self.assertIn("gh auth login --hostname github.com --web", item.detail)
        self.assertIn("github.auth", report.blocking)

    def test_repository_not_visible_blocks(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo"] = gh_reply(404, {"message": "Not Found"})
        self.assertIn("github.repo", scenario.run().blocking)

    def test_archived_repository_blocks(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo"] = gh_reply(200, repo_info(archived=True))
        self.assertIn("github.repo", scenario.run().blocking)

    def test_missing_target_branch_blocks(self) -> None:
        scenario = Scenario(self)
        report = scenario.run(target="nope")
        self.assertIn("github.target", report.blocking)

    def test_no_origin_remote_blocks(self) -> None:
        scenario = Scenario(self)
        scenario.remote_url = None
        report = scenario.run()
        self.assertIn("project.remote", report.blocking)
        self.assertEqual(cap(report, "github.repo").status, doctor.NOT_RUN)

    def test_local_path_remote_is_not_a_github_repository(self) -> None:
        scenario = Scenario(self)
        scenario.remote_url = "/srv/git/demo.git"
        self.assertIn("project.remote", scenario.run().blocking)

    def test_host_option_must_match_the_remote(self) -> None:
        scenario = Scenario(self)
        report = scenario.run(host="ghe.example.com")
        self.assertIn("project.remote", report.blocking)
        self.assertEqual([c for c in scenario.runner.calls if is_gh_api(c.argv)], [])

    def test_relative_path_remote_is_not_read_as_a_repository(self) -> None:
        for url in ("backup/mirror.git", "some/dir", "../backup/mirror"):
            scenario = Scenario(self)
            scenario.remote_url = url
            report = scenario.run()
            with self.subTest(url=url):
                self.assertEqual(cap(report, "project.remote").status, doctor.FAIL)
                self.assertIn("project.remote", report.blocking)
                self.assertNotIn("repository", report.project)
                self.assertEqual([c for c in scenario.runner.calls if is_gh_api(c.argv)], [])

    def test_ssh_host_alias_needs_the_api_host(self) -> None:
        scenario = Scenario(self)
        scenario.remote_url = "git@github-work:octo/demo.git"
        report = scenario.run()
        self.assertEqual(cap(report, "project.remote").status, doctor.FAIL)
        self.assertIn("--host", cap(report, "project.remote").detail)
        self.assertIn("project.remote", report.blocking)
        self.assertEqual([c for c in scenario.runner.calls if is_gh_api(c.argv)], [])

    def test_host_option_names_the_api_host_of_an_ssh_remote(self) -> None:
        for url in ("git@github-work:octo/demo.git", "ssh://git@git.internal.example/octo/demo.git"):
            scenario = Scenario(self)
            scenario.remote_url = url
            report = scenario.run(host="github.com")
            with self.subTest(url=url):
                self.assertEqual(cap(report, "project.remote").status, doctor.PASS)
                self.assertIn("--host", cap(report, "project.remote").detail)
                self.assertEqual(report.project["host"], "github.com")
                self.assertEqual(report.project["repository"], "octo/demo")
                requests = [c.argv for c in scenario.runner.calls if is_gh_api(c.argv)]
                self.assertTrue(requests)
                for argv in requests:
                    self.assertEqual(argv[argv.index("--hostname") + 1], "github.com")

    def test_ssh_endpoint_on_port_443_is_the_main_host(self) -> None:
        scenario = Scenario(self)
        scenario.remote_url = "ssh://git@ssh.github.com:443/octo/demo.git"
        report = scenario.run()
        self.assertEqual(cap(report, "project.remote").status, doctor.PASS)
        self.assertEqual(report.project["host"], "github.com")

    def test_host_option_does_not_override_an_https_remote(self) -> None:
        scenario = Scenario(self)
        scenario.remote_url = "https://ghe.example.com/octo/demo.git"
        report = scenario.run(host="github.com")
        self.assertIn("project.remote", report.blocking)
        self.assertIn("ghe.example.com", cap(report, "project.remote").detail)
        self.assertEqual([c for c in scenario.runner.calls if is_gh_api(c.argv)], [])

    def test_blocking_problems_are_listed_in_text(self) -> None:
        scenario = Scenario(self)
        scenario.remote_url = None
        text = doctor.render_text(scenario.run())
        self.assertIn("Blocking: project.remote", text)
        self.assertIn("[blocking]", text)


class EnvironmentTest(unittest.TestCase):
    def test_cloud_session_is_detected_and_profile_gap_is_tolerated(self) -> None:
        scenario = Scenario(self)
        scenario.routes["user"] = gh_reply(403, {"message": "Forbidden by proxy"})
        report = scenario.run(env={"CLAUDE_CODE_REMOTE": "true"})
        self.assertEqual(report.environment, "cloud")
        self.assertEqual(cap(report, "env.graphql").status, doctor.UNSUPPORTED)
        auth = cap(report, "github.auth")
        self.assertEqual(auth.status, doctor.NOT_RUN)
        self.assertTrue(auth.unverified)
        self.assertEqual(report.blocking, [])
        self.assertEqual(cap(report, "github.repo").status, doctor.PASS)

    def test_local_session(self) -> None:
        report = Scenario(self).run(env={"CLAUDE_CODE_REMOTE": "false"})
        self.assertEqual(report.environment, "local")
        self.assertEqual(cap(report, "env.graphql").status, doctor.NOT_RUN)

    def test_outside_a_repository_project_checks_are_not_run(self) -> None:
        scenario = Scenario(self)
        scenario.toplevel = None
        report = scenario.run()
        self.assertEqual(cap(report, "project.repo").status, doctor.NOT_RUN)
        self.assertEqual(cap(report, "github.repo").status, doctor.NOT_RUN)
        self.assertEqual(report.blocking, [])

    def test_missing_directory_blocks(self) -> None:
        scenario = Scenario(self)
        instance = doctor.Doctor(runner=scenario.runner, env={}, plugin_root=ROOT)
        report = instance.run(str(scenario.project / "missing"), offline=True)
        self.assertIn("project.repo", report.blocking)

    def test_dirty_work_tree_is_reported_and_left_alone(self) -> None:
        scenario = Scenario(self)
        scenario.dirty = "?? notes.txt\0 M src/app.py\0"
        report = scenario.run(offline=True)
        item = cap(report, "project.state")
        self.assertEqual(item.status, doctor.PASS)
        self.assertIn("2 uncommitted path(s), left untouched", item.detail)

    def test_credentials_in_the_remote_url_never_reach_the_report(self) -> None:
        scenario = Scenario(self)
        scenario.remote_url = "https://someone:ghp_SECRETTOKEN@github.com/octo/demo.git"
        report = scenario.run()
        text = doctor.render_text(report) + json.dumps(report.to_dict())
        self.assertNotIn("ghp_SECRETTOKEN", text)
        self.assertEqual(cap(report, "project.remote").status, doctor.PASS)

    def test_unparseable_remote_is_shown_without_credentials(self) -> None:
        scenario = Scenario(self)
        scenario.remote_url = "https://someone:ghp_SECRETTOKEN@github.com/only-one-part"
        report = scenario.run()
        self.assertNotIn("ghp_SECRETTOKEN", doctor.render_text(report))
        self.assertIn("project.remote", report.blocking)


class PluginChecksTest(unittest.TestCase):
    def test_real_package_is_well_formed(self) -> None:
        report = Scenario(self).run(offline=True)
        self.assertEqual(cap(report, "plugin.manifest").status, doctor.PASS)
        self.assertIn("doctor", cap(report, "plugin.components").data["skills"])
        self.assertEqual(cap(report, "plugin.layout").status, doctor.PASS)

    def test_target_equal_to_plugin_is_refused_without_confirmation(self) -> None:
        scenario = Scenario(self)
        scenario.toplevel = str(ROOT)
        report = scenario.run()
        self.assertEqual(cap(report, "project.identity").status, doctor.FAIL)
        self.assertEqual(report.blocking, ["project.identity"])
        # Nothing else is read for a refused target: no request, no further Git command.
        self.assertEqual([c for c in scenario.runner.calls if is_gh_api(c.argv)], [])
        git_calls = [git_args(c.argv) for c in scenario.runner.calls if is_git(c.argv) and len(c.argv) > 2]
        self.assertEqual(git_calls, [["rev-parse", "--show-toplevel"]])
        self.assertEqual(cap(report, "github.repo").status, doctor.NOT_RUN)
        self.assertNotIn("project.state", [item.id for item in report.capabilities])

    def test_target_equal_to_plugin_is_accepted_when_confirmed(self) -> None:
        scenario = Scenario(self)
        scenario.toplevel = str(ROOT)
        confirmed = scenario.run(offline=True, allow_self=True)
        self.assertEqual(cap(confirmed, "project.identity").status, doctor.PASS)
        self.assertEqual(confirmed.blocking, [])

    def test_start_inside_the_plugin_is_refused_even_when_another_repository_encloses_it(self) -> None:
        for inside in (ROOT, ROOT / "skills"):
            scenario = Scenario(self)
            scenario.project = inside
            scenario.toplevel = str(ROOT.parent)
            report = scenario.run()
            with self.subTest(start=inside.name):
                self.assertEqual(cap(report, "project.identity").status, doctor.FAIL)
                self.assertEqual(report.blocking, ["project.identity"])
                self.assertEqual([c for c in scenario.runner.calls if is_gh_api(c.argv)], [])
                git_calls = [git_args(c.argv) for c in scenario.runner.calls if is_git(c.argv) and len(c.argv) > 2]
                self.assertEqual(git_calls, [["rev-parse", "--show-toplevel"]])
        confirmed = Scenario(self)
        confirmed.project = ROOT
        confirmed.toplevel = str(ROOT.parent)
        self.assertEqual(
            cap(confirmed.run(offline=True, allow_self=True), "project.identity").status, doctor.PASS
        )

    def test_ordinary_project_is_not_the_plugin(self) -> None:
        self.assertEqual(cap(Scenario(self).run(offline=True), "project.identity").status, doctor.PASS)

    def test_second_copy_in_the_project_blocks(self) -> None:
        scenario = Scenario(self)
        (scenario.project / ".claude" / "gvidanto").mkdir(parents=True)
        report = scenario.run(offline=True)
        self.assertEqual(cap(report, "plugin.copies").status, doctor.FAIL)
        self.assertIn("plugin.copies", report.blocking)

    def test_running_from_the_copy_inside_the_project_is_one_copy(self) -> None:
        scenario = Scenario(self)
        copy = scenario.project / ".claude" / "gvidanto"
        (copy / ".claude-plugin").mkdir(parents=True)
        (copy / ".claude-plugin" / "plugin.json").write_text(
            json.dumps({"name": "gvidanto", "version": "0.1.0"}), encoding="utf-8"
        )
        (copy / "skills" / "doctor").mkdir(parents=True)
        (copy / "skills" / "doctor" / "SKILL.md").write_text("---\nname: doctor\n---\n", encoding="utf-8")
        report = scenario.run(offline=True, plugin_root=copy)
        self.assertEqual(cap(report, "plugin.copies").status, doctor.PASS)

    def test_broken_manifest_blocks(self) -> None:
        scenario = Scenario(self)
        broken = scenario.project.parent / "broken plugin"
        (broken / ".claude-plugin").mkdir(parents=True)
        (broken / ".claude-plugin" / "plugin.json").write_text("{not json", encoding="utf-8")
        report = scenario.run(offline=True, plugin_root=broken)
        self.assertIn("plugin.manifest", report.blocking)

    def test_top_level_bin_directory_is_flagged(self) -> None:
        scenario = Scenario(self)
        plugin = scenario.project.parent / "plugin with bin"
        (plugin / ".claude-plugin").mkdir(parents=True)
        (plugin / ".claude-plugin" / "plugin.json").write_text(
            json.dumps({"name": "gvidanto", "version": "0.1.0"}), encoding="utf-8"
        )
        (plugin / "bin").mkdir()
        report = scenario.run(offline=True, plugin_root=plugin)
        self.assertEqual(cap(report, "plugin.layout").status, doctor.FAIL)
        self.assertEqual(cap(report, "plugin.components").status, doctor.FAIL)


class InputValidationTest(unittest.TestCase):
    def test_empty_project_value_is_a_usage_error(self) -> None:
        scenario = Scenario(self)
        instance = doctor.Doctor(runner=scenario.runner, env={}, plugin_root=ROOT)
        for value in ("", "   "):
            with self.subTest(value=value), self.assertRaises(errors.UsageError):
                instance.run(value)
        self.assertEqual(scenario.runner.calls, [])

    def test_target_must_be_a_branch_name(self) -> None:
        for target in ("../../../../repos/octo/other/branches/main", "...", "a b", "-x", "a..b", ""):
            scenario = Scenario(self)
            with self.subTest(target=target), self.assertRaises(errors.UsageError):
                scenario.run(target=target)
            self.assertEqual(scenario.runner.calls, [])

    def test_an_unusual_branch_name_keeps_the_report_and_names_the_store_s_branch(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo/branches/%2B"] = gh_reply(
            200, {"name": "+", "protected": False, "commit": {"sha": SHA}}
        )
        scenario.ls_remote = Reply(0, f"{SHA}\trefs/heads/+\n", "")
        report = scenario.run(target="+")
        self.assertEqual(cap(report, "github.target").status, doctor.PASS)
        item = cap(report, "github.state_branch")
        self.assertEqual(item.status, doctor.PASS)
        self.assertEqual(item.data["expected"], workspace.store_branch("+"))
        self.assertGreater(len(report.capabilities), 20)

    def test_a_name_the_store_refuses_is_a_failure(self) -> None:
        scenario = Scenario(self)
        with mock.patch.object(workspace, "store_branch", side_effect=UsageError("not a branch name: 'main'")):
            report = scenario.run()
        self.assertEqual(cap(report, "github.state_branch").status, doctor.FAIL)
        self.assertGreater(len(report.capabilities), 20)

    def test_remote_with_a_bad_port_is_reported_not_raised(self) -> None:
        scenario = Scenario(self)
        scenario.remote_url = "https://someone:ghp_SECRETTOKEN@github.com:abc/octo/demo.git"
        report = scenario.run()
        self.assertEqual(cap(report, "project.remote").status, doctor.FAIL)
        self.assertIn("project.remote", report.blocking)
        self.assertNotIn("ghp_SECRETTOKEN", doctor.render_text(report))


class UnansweredRequestTest(unittest.TestCase):
    """A request GitHub did not answer verifies nothing: NOT_RUN, never FAIL or PASS."""

    def test_pull_request_list(self) -> None:
        for reply, expected in (
            (gh_reply(429, {"message": "slow down"}, {"Retry-After": "5"}), doctor.NOT_RUN),
            (gh_reply(502, {"message": "Bad gateway"}), doctor.NOT_RUN),
            (Reply(1, "", "dial tcp: lookup failed\n"), doctor.NOT_RUN),
            (gh_reply(403, {"message": "Resource not accessible"}), doctor.FAIL),
        ):
            scenario = Scenario(self)
            scenario.routes["repos/octo/demo/pulls"] = reply
            item = cap(scenario.run(), "github.pulls")
            with self.subTest(expected=expected, detail=item.detail):
                self.assertEqual(item.status, expected)
                self.assertEqual(item.unverified, expected == doctor.NOT_RUN)

    def test_target_branch(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo/branches/main"] = gh_reply(500, {"message": "Server error"})
        report = scenario.run()
        self.assertEqual(cap(report, "github.target").status, doctor.NOT_RUN)
        self.assertIn("github.target", report.blocking)
        missing = Scenario(self)
        del missing.routes["repos/octo/demo/branches/main"]
        self.assertEqual(cap(missing.run(), "github.target").status, doctor.FAIL)

    def test_repository(self) -> None:
        scenario = Scenario(self)
        scenario.routes["repos/octo/demo"] = gh_reply(429, {"message": "slow down"}, {"Retry-After": "5"})
        report = scenario.run()
        self.assertEqual(cap(report, "github.repo").status, doctor.NOT_RUN)
        self.assertIn("github.repo", report.blocking)


class ReadDetailsTest(unittest.TestCase):
    """What exactly is read (each of these once regressed unnoticed in review)."""

    def test_pull_requests_are_filtered_by_the_target_branch(self) -> None:
        scenario = Scenario(self)
        scenario.run()
        calls = [c for c in scenario.runner.calls if is_gh_api(c.argv) and c.argv[-1].startswith("repos/octo/demo/pulls")]
        self.assertTrue(calls)
        for call in calls:
            query = gh_query(call.argv)
            self.assertEqual(query["base"], "main")
            self.assertEqual(query["state"], "open")

    def test_checks_are_read_for_the_commit_of_the_target_branch(self) -> None:
        scenario = Scenario(self)
        report = scenario.run()
        item = cap(report, "github.checks")
        self.assertEqual(item.status, doctor.PASS)
        self.assertIn(SHA[:7], item.detail)
        paths_read = [c.argv[-1].split("?", 1)[0] for c in scenario.runner.calls if is_gh_api(c.argv)]
        self.assertIn(f"repos/octo/demo/commits/{SHA}/check-runs", paths_read)
        self.assertIn(f"repos/octo/demo/commits/{SHA}/status", paths_read)
        self.assertFalse(any("commits/main/" in path for path in paths_read))

    def test_git_transport_found_missing_and_failing(self) -> None:
        found = Scenario(self)
        item = cap(found.run(), "github.git_read")
        self.assertEqual(item.status, doctor.PASS)
        self.assertIn("ls-remote", item.detail)
        calls = [git_args(c.argv) for c in found.runner.calls if is_git(c.argv)]
        self.assertIn(["ls-remote", "--heads", "origin", "refs/heads/main"], calls)

        missing = Scenario(self)
        missing.ls_remote = Reply(0, "", "")
        item = cap(missing.run(), "github.git_read")
        self.assertEqual(item.status, doctor.FAIL)
        self.assertIn("not found", item.detail)

        failing = Scenario(self)
        failing.ls_remote = Reply(128, "", "fatal: could not read from remote repository\n")
        report = failing.run()
        self.assertEqual(cap(report, "github.git_read").status, doctor.FAIL)
        self.assertIn("github.git_read", report.blocking)


if __name__ == "__main__":
    unittest.main()
